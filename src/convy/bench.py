"""Scenario rounds for named agents, with a shared user, judge and run journal."""

import asyncio
import os
import sys
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Literal, Protocol

import msgspec
from msgspec import Struct

from convy.agent import Agent, QueuedAgent
from convy.busy import Patience, Places
from convy.dialog import Failed, NoVerdict, PatientJudge, PatientUser, Verdict
from convy.model import Participants
from convy.scenario import Outcome, Scenario

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

type AttemptKey = tuple[str, str, int]  # agent, scenario, attempt
type AgentMode = Literal["sequential", "concurrent"]

CONVY = metadata.version("convy")


class AgentSpec(Struct, frozen=True):
    """An agent's saved identity and resolved limits; no live implementation."""

    name: str
    version: str = ""
    fingerprint: str = ""
    parallel: int = 4
    per_minute: float = 0

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("an agent name must not be empty")
        if self.parallel < 1:
            raise ValueError("the agent's limit must be at least 1")
        if not self.per_minute >= 0:
            raise ValueError("the agent's limit per minute must be at least 0")


class Limits(Struct, frozen=True, kw_only=True):
    """Shared user and judge request limits; 0 requests per minute means unlimited."""

    user: int = 4
    judge: int = 4
    user_per_minute: float = 0
    judge_per_minute: float = 0

    def __post_init__(self) -> None:
        for name in ("user", "judge"):
            if getattr(self, name) < 1:
                raise ValueError(
                    f"the {name}'s limit must be at least 1, got {getattr(self, name)}"
                )
            value = getattr(self, f"{name}_per_minute")
            if not value >= 0:
                raise ValueError(f"the {name}'s limit per minute must be at least 0, got {value}")


class RunSpec(Struct, frozen=True, kw_only=True):
    """The saved, ordered plan and initial conditions of one run."""

    id: str
    agents: tuple[AgentSpec, ...]
    user: str
    judge: str
    k: int
    turn_timeout: float
    scenarios: tuple[Scenario, ...]
    started: datetime
    convy: str = CONVY
    models_file: str = ""
    claim_threshold: float = 1.0
    limits: Limits = Limits()
    agent_mode: AgentMode = "sequential"

    def __post_init__(self) -> None:
        if not 0 <= self.claim_threshold <= 1:
            raise ValueError(f"claim_threshold must be from 0 to 1, got {self.claim_threshold}")
        if not self.turn_timeout > 0:
            raise ValueError("turn_timeout must be positive")
        if not self.agents or len({a.name for a in self.agents}) != len(self.agents):
            raise ValueError("agents must be nonempty and have unique names")
        if not self.scenarios or len({s.id for s in self.scenarios}) != len(self.scenarios):
            raise ValueError("scenarios must be nonempty and have unique ids")
        if self.k < 1:
            raise ValueError("k must be at least 1")
        if self.agent_mode not in ("sequential", "concurrent"):
            raise ValueError("agent_mode must be sequential or concurrent")

    def code_changes(
        self, fingerprints: dict[str, str], models: str, convy: str
    ) -> tuple[str, ...]:
        found = [
            f"agents/{a.name}.py changed since the run started"
            for a in self.agents
            if fingerprints.get(a.name) != a.fingerprint
        ]
        if models != self.models_file:
            found.append("models.py changed since the run started")
        if convy != self.convy:
            found.append(
                f"convy is {convy}, the run started on {self.convy}"
                if self.convy
                else f"convy is {convy}, the run does not say which convy started it"
            )
        return tuple(found)

    def label_changes(self, versions: dict[str, str], user: str, judge: str) -> tuple[str, ...]:
        found = [
            f"{a.name}: the agent's version is {versions.get(a.name)!r}, the run has {a.version!r}"
            for a in self.agents
            if versions.get(a.name) != a.version
        ]
        if user != self.user:
            found.append(f"the user is {user!r}, the run has {self.user!r}")
        if judge != self.judge:
            found.append(f"the judge model is {judge!r}, the run has {self.judge!r}")
        return tuple(found)

    def accepts(self, outcome: Outcome) -> bool:
        """Whether the identity and decisions belong to this saved plan."""
        if outcome.agent not in {a.name for a in self.agents} or not 1 <= outcome.attempt <= self.k:
            return False
        scenario = next((s for s in self.scenarios if s.id == outcome.scenario), None)
        if scenario is None:
            return False
        match outcome.verdict:
            case Verdict(claims=claims):
                return len(claims) == len(scenario.claims)
            case Failed() | NoVerdict():
                return True

    def short(self) -> str:
        return self.id.rpartition("_")[2]

    def keys(self) -> tuple[AttemptKey, ...]:
        return tuple(
            key
            for scenario in self.scenarios
            for key in Round(scenario, self.k).keys(tuple(a.name for a in self.agents))
        )


class Running(Struct, frozen=True, tag="running"):
    """The run is being played, or its process died before it could say otherwise."""


class Finished(Struct, frozen=True, tag="finished"):
    """Every attempt of the run was played."""

    ended: datetime


class Interrupted(Struct, frozen=True, tag="interrupted"):
    """The run was stopped before its end; `convy resume` plays the rest."""

    ended: datetime


type Status = Running | Finished | Interrupted


class RunFile(Struct, frozen=True):
    """What `run.json` holds."""

    format: Literal[12]
    spec: RunSpec
    status: Status


class RunInUse(Exception):
    """Another process is playing the run."""


class Journal(Protocol):
    """Where outcomes go as soon as they are ready."""

    def record(self, outcome: Outcome) -> None: ...


class Round(Struct, frozen=True):
    """One scenario, all attempts of all agents, finished only after recording them."""

    scenario: Scenario
    attempts: int

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError(f"attempts must be at least 1, got {self.attempts}")

    def keys(self, agents: tuple[str, ...]) -> tuple[AttemptKey, ...]:
        return tuple(
            (name, self.scenario.id, attempt)
            for name in agents
            for attempt in range(1, self.attempts + 1)
        )

    async def run(
        self,
        agents: Mapping[str, Agent],
        participants: Participants,
        places: dict[str, Places],
        journal: Journal,
        done: frozenset[AttemptKey],
        mode: AgentMode,
    ) -> tuple[Outcome, ...]:
        batches = ((name,) for name in agents) if mode == "sequential" else (tuple(agents),)
        outcomes = []
        for batch in batches:
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(
                        self.played(
                            name, attempt, agents[name], participants, places[name], journal
                        )
                    )
                    for name, _, attempt in self.keys(batch)
                    if (name, self.scenario.id, attempt) not in done
                ]
            outcomes.extend(task.result() for task in tasks)
        return tuple(outcomes)

    async def played(
        self,
        name: str,
        attempt: int,
        agent: Agent,
        participants: Participants,
        places: Places,
        journal: Journal,
    ) -> Outcome:
        outcome = await self.scenario.outcome(agent, participants, attempt, places, name=name)
        journal.record(outcome)
        return outcome


class Bench(Struct, frozen=True):
    """Ordered scenarios played by named agents with shared test participants."""

    scenarios: tuple[Scenario, ...]
    participants: Participants
    agents: tuple[AgentSpec, ...]
    attempts: int = 1
    limits: Limits = Limits()
    patience: Patience = Patience()
    agent_mode: AgentMode = "sequential"

    def __post_init__(self) -> None:
        if not self.agents or len({a.name for a in self.agents}) != len(self.agents):
            raise ValueError("agents must be nonempty and have unique names")
        if not self.scenarios or len({s.id for s in self.scenarios}) != len(self.scenarios):
            raise ValueError("scenarios must be nonempty and have unique ids")
        if self.attempts < 1:
            raise ValueError(f"attempts must be at least 1, got {self.attempts}")
        if self.agent_mode not in ("sequential", "concurrent"):
            raise ValueError("agent_mode must be sequential or concurrent")

    async def run(
        self,
        agents: Mapping[str, Agent],
        journal: Journal,
        done: frozenset[AttemptKey] = frozenset(),
    ) -> tuple[Outcome, ...]:
        names = tuple(a.name for a in self.agents)
        if set(agents) != set(names):
            raise ValueError("agent implementations must match the planned agent names")
        expected = {key for s in self.scenarios for key in Round(s, self.attempts).keys(names)}
        if not done <= expected:
            raise ValueError("completed attempts do not belong to this plan")
        places = {a.name: Places(a.parallel, self.patience, a.per_minute) for a in self.agents}
        queued = {name: QueuedAgent(agents[name], places[name]) for name in names}
        limits = self.limits
        participants = Participants(
            PatientUser(
                self.participants.user, Places(limits.user, self.patience, limits.user_per_minute)
            ),
            PatientJudge(
                self.participants.judge,
                Places(limits.judge, self.patience, limits.judge_per_minute),
            ),
        )
        outcomes = []
        for scenario in self.scenarios:
            outcomes.extend(
                await Round(scenario, self.attempts).run(
                    queued, participants, places, journal, done, self.agent_mode
                )
            )
        return tuple(outcomes)


class RunJournal(Struct, frozen=True):
    """A run's folder, `<directory>/<id>/`: `run.json` with the specification and the
    status, rewritten whole, and `attempts.jsonl`, a line per attempt, only appended to."""

    directory: Path
    spec: RunSpec

    def folder(self) -> Path:
        return self.directory / self.spec.id

    def create(self) -> None:
        """Make the folder of a new run; an existing one is an error, never written over."""
        self.folder().mkdir(parents=True, exist_ok=False)
        self.write(Running())

    @contextmanager
    def held(self) -> Generator[None, None, None]:
        """Hold the run's folder for this process through `run.lock`, or raise `RunInUse`; a
        file system without locks holds nothing. The system lets the lock go when the process
        ends, however it ends, so the folder of a run whose process died can be held again."""
        with (self.folder() / "run.lock").open("a+b") as file:  # made when missing, never cut
            file.seek(0)  # a Windows lock starts at the file's position
            locked = True
            try:
                if sys.platform == "win32":
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except (BlockingIOError, PermissionError):  # taken: EWOULDBLOCK, or EACCES on Windows
                raise RunInUse(f"run {self.spec.id} is being played by another process") from None
            except OSError:  # ponytail: a file system without locks plays unguarded, as before
                locked = False
            try:
                yield
            finally:
                if sys.platform == "win32" and locked:  # Windows frees a closed file's locks late
                    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def write(self, status: Status) -> None:
        temporary = self.folder() / "run.json.tmp"
        temporary.write_bytes(msgspec.json.encode(RunFile(12, self.spec, status)))
        temporary.replace(self.folder() / "run.json")  # never half-written

    def record(self, outcome: Outcome) -> None:
        if not self.spec.accepts(outcome):
            raise ValueError(f"outcome {outcome.key()} does not belong to the run plan")
        line = msgspec.json.encode(outcome) + b"\n"
        with (self.folder() / "attempts.jsonl").open("a+b") as file:
            if file.seek(0, os.SEEK_END) > 0:
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":  # the last line was cut short, by a crash say
                    line = b"\n" + line
            file.write(line)

    async def play(
        self,
        bench: Bench,
        agents: Mapping[str, Agent],
        journal: Journal,
        done: frozenset[AttemptKey] = frozenset(),
    ) -> tuple[Outcome, ...]:
        """Play the run's attempts not in `done` into `journal` — this one, or one that wraps it —
        and keep the status: running while it plays, then finished, or interrupted when anything
        stops it. A run another process plays is `RunInUse`, and nothing is played or written."""
        if (
            bench.scenarios != self.spec.scenarios
            or bench.attempts != self.spec.k
            or tuple((a.name, a.version, a.fingerprint) for a in bench.agents)
            != tuple((a.name, a.version, a.fingerprint) for a in self.spec.agents)
        ):
            raise ValueError("bench does not match the saved run plan")
        with self.held():
            self.write(Running())
            try:
                outcomes = await bench.run(agents, journal, done)
                if done | {o.key() for o in outcomes} != set(self.spec.keys()):
                    raise ValueError("the run did not complete its saved plan")
            except BaseException:  # Ctrl+C cancels the bench; a bug in convy stops it too
                self.write(Interrupted(datetime.now().astimezone()))
                raise
            self.write(Finished(datetime.now().astimezone()))
            return outcomes
