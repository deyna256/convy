"""The `convy` command: `init`, `run`, `resume` and `export`. It prints and
picks the exit code."""

import asyncio
import io
import secrets
import sys
from collections.abc import Mapping
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path

from msgspec import Struct
from pydantic import BaseModel, Field, ValidationError
from pydantic_settings import (
    BaseSettings,
    CliApp,
    CliPositionalArg,
    CliSubCommand,
    SettingsConfigDict,
)

from convy.agent import Agent, NoUsage, TimeLimited, Usage
from convy.bench import (
    CONVY,
    AttemptKey,
    Bench,
    Finished,
    Journal,
    RunInUse,
    RunJournal,
    RunSpec,
)
from convy.dialog import Failed, ModelJudge, NoVerdict, Verdict
from convy.fakes import FakeModel, FakeUser, MemoryJournal
from convy.model import Participants
from convy.project import Project
from convy.runs import Run, Runs
from convy.scenario import Outcome, Requirement, Scenario
from convy.tables import Tables

SMOKE = Scenario(
    id="smoke",
    max_turns=2,
    instructions="Greet the assistant and ask what it can help with, then thank it.",
    claims=(Requirement("The agent answered the greeting"),),
)


class ProgressJournal(Struct, frozen=True):
    """A journal that also prints each outcome using the run's scoring policy."""

    journal: Journal
    spec: RunSpec

    def record(self, outcome: Outcome) -> None:
        self.journal.record(outcome)
        note = ""
        match outcome.verdict:
            case Verdict() as verdict:
                scenario = next(s for s in self.spec.scenarios if s.id == outcome.scenario)
                score = scenario.score(verdict, threshold=self.spec.claim_threshold)
                mark = "✓" if score.passed else "✗"
                note = f"  {score.held}/{score.total} claims ({score.fraction:.1%})"
                if score.required_failed:
                    note += "; required claims failed: " + ", ".join(
                        map(str, score.required_failed)
                    )
                if score.fraction < score.threshold:
                    note += f"; below {score.threshold:.10g} claim threshold"
            case Failed():
                mark = "✗"
            case NoVerdict():
                mark = "?"
        seconds = sum(turn.seconds for turn in outcome.transcript.turns)
        line = (
            f"  {mark} {outcome.agent}: {outcome.scenario} #{outcome.attempt}"
            f"  {seconds:.1f} s  {outcome.stop}"
        )
        print(line + note)


class Invalid(Struct, frozen=True):
    """Settings that failed validation, as the command shows them: where and what, never the
    values read, since they may be keys."""

    error: ValidationError

    def show(self) -> None:
        for found in self.error.errors(include_input=False, include_url=False):
            field = ".".join(str(part) for part in found["loc"])
            print(f"error: {self.error.title}: {field}: {found['msg']}", file=sys.stderr)


class Recorded(Struct, frozen=True):
    """A run played into its folder, as the command shows it: on Ctrl+C it says what was
    recorded and how to continue, and exits with 130; a run another process
    plays is an error, exit 2."""

    journal: RunJournal

    def outcomes(
        self, bench: Bench, agents: Mapping[str, Agent], done: frozenset[AttemptKey] = frozenset()
    ) -> tuple[Outcome, ...]:
        try:
            progress = ProgressJournal(self.journal, self.journal.spec)
            return asyncio.run(self.journal.play(bench, agents, progress, done))
        except KeyboardInterrupt:
            spec = self.journal.spec
            run = Runs(self.journal.directory).read(self.journal.folder())
            print(f"interrupted: {len(run.done())} of {len(spec.keys())} attempts recorded")
            print(f"resume with: convy resume {spec.short()}")
            print(f"results: {self.journal.folder()}")
            raise SystemExit(130) from None
        except RunInUse as error:
            print(f"error: {error}", file=sys.stderr)
            raise SystemExit(2) from None


class InitCommand(BaseModel):
    path: CliPositionalArg[Path] = Path(".")

    def cli_cmd(self) -> None:
        created = Project(self.path).init()
        for path in created:
            print(f"created {path}")
        print(
            "nothing to create: every file exists"
            if not created
            else "next: convy run echo --smoke"
        )


class RunCommand(BaseModel):
    agents: CliPositionalArg[list[str]]
    k: int = Field(1, ge=1, description="attempts per scenario")
    scenarios: str = Field("*", description="only scenarios whose id matches this mask")
    turn_timeout: float = Field(
        600,
        gt=0,
        description=(
            "seconds the agent has to open a conversation, to answer each turn, and to close it"
        ),
    )
    claim_threshold: float = Field(
        1.0,
        ge=0,
        le=1,
        description="fraction of all claims that must hold, in addition to every required claim",
    )
    fail_under: float | None = Field(
        None, ge=0, le=1, description="exit with 3 when a pass rate is below this, from 0 to 1"
    )
    smoke: bool = Field(False, description="check the connection to the agent; no models called")

    def cli_cmd(self) -> None:
        if self.smoke and self.fail_under is not None:
            print("error: --fail-under needs a run; --smoke plays none", file=sys.stderr)
            raise SystemExit(2)
        project = Project(Path())
        try:
            if not self.agents or len(set(self.agents)) != len(self.agents):
                raise ValueError("agents must be nonempty and have unique names")
            loaded = [project.agent(name) for name in self.agents]
            settings = project.settings()
            if self.smoke:
                participants = Participants(
                    FakeUser("Hello! What can you help me with?"),
                    ModelJudge(FakeModel('{"claims": [{"pass": true, "reason": "smoke"}]}')),
                )
                scenarios = (SMOKE,)
            else:
                scenarios = tuple(s for s in project.scenarios() if fnmatch(s.id, self.scenarios))
                if not scenarios:
                    raise ValueError(f"no scenario matches {self.scenarios!r}")
                participants = project.participants()
            specs = tuple(
                settings.agent_spec(
                    a.name,
                    a.version,
                    "" if self.smoke else project.fingerprint(project.agent_file(a.name)),
                )
                for a in loaded
            )
            started = datetime.now().astimezone()
            spec = RunSpec(
                id=f"{started:%Y-%m-%dT%H-%M-%S}_{secrets.token_hex(2)}",
                agents=specs,
                user=participants.user.name,
                judge=participants.judge.name,
                k=1 if self.smoke else self.k,
                turn_timeout=self.turn_timeout,
                scenarios=scenarios,
                started=started,
                claim_threshold=self.claim_threshold,
                models_file=""
                if self.smoke
                else project.fingerprint(project.directory / "models.py"),
                limits=settings.limits(),
                agent_mode=settings.agent_mode,
            )
            bench = Bench(
                spec.scenarios,
                participants,
                spec.agents,
                spec.k,
                spec.limits,
                agent_mode=spec.agent_mode,
            )
            agents = {a.name: TimeLimited(a.agent, spec.turn_timeout) for a in loaded}
        except ValidationError as error:
            Invalid(error).show()
            raise SystemExit(2) from None
        except Exception as error:
            print(f"error: {error}", file=sys.stderr)
            raise SystemExit(2) from None
        if self.smoke:
            outcomes = asyncio.run(bench.run(agents, MemoryJournal()))
            for outcome in outcomes:
                self.smoked(outcome)
            below = False
        else:
            journal = RunJournal(project.results(), spec)
            journal.create()
            print(
                f"run {spec.id}: {', '.join(agents)}, "
                f"{len(spec.scenarios)} scenarios, {spec.k} attempts each"
            )
            outcomes = Recorded(journal).outcomes(bench, agents)
            print(f"results: {journal.folder()}")
            below = self.fail_under is not None and self.below(self.fail_under, journal)
        failed = any(outcome.failed() for outcome in outcomes)
        raise SystemExit(1 if failed else 3 if below else 0)

    def below(self, bar: float, journal: RunJournal) -> bool:
        """Apply the pass-rate threshold separately to every agent, without changing raw data."""
        run = Runs(journal.directory).read(journal.folder())
        scenarios = {s.id: s for s in run.spec.scenarios}
        below = False
        for agent in run.spec.agents:
            passed, judged = 0, 0
            for outcome in run.outcomes:
                if outcome.agent != agent.name:
                    continue
                match outcome.verdict:
                    case Verdict() as verdict:
                        passed += (
                            scenarios[outcome.scenario]
                            .score(verdict, threshold=run.spec.claim_threshold)
                            .passed
                        )
                        judged += 1
                    case Failed():
                        judged += 1
            rate = passed / judged if judged else None
            low = rate is None or rate < bar
            seen = (
                "no attempt judged"
                if rate is None
                else f"pass rate {passed} of {judged} ({rate:.1%})"
            )
            print(f"{agent.name}: {seen}, {'below' if low else 'at least'} {bar * 100:.10g}%")
            below |= low
        return below

    def smoked(self, outcome: Outcome) -> None:
        print(f"{outcome.agent}: checking the connection")
        for turn in outcome.transcript.turns:
            match turn.answer.usage:
                case Usage(input=spent, output=produced):
                    tokens = f", {spent} / {produced} tokens"
                case NoUsage():
                    tokens = ""
            print(f"  agent ({turn.seconds:.1f} s{tokens}): {turn.answer.text[:200]}")
        match outcome.verdict:
            case Failed(reason=reason):
                print(f"connection failed: {reason}")
            case _:
                print("connection works")


class ResumeCommand(BaseModel):
    run: CliPositionalArg[str] = Field(description="the run's id, or its random part")

    def cli_cmd(self) -> None:
        project = Project(Path())
        try:
            run = Runs(project.results()).run(self.run)
            spec = run.spec
            match run.status:
                case Finished():
                    raise ValueError(f"run {spec.id} is finished; there is nothing to resume")
            fingerprints = {
                a.name: project.fingerprint(project.agent_file(a.name)) for a in spec.agents
            }
            models_file = project.fingerprint(project.directory / "models.py")
            if changes := spec.code_changes(fingerprints, models_file, CONVY):
                raise ValueError(f"run {self.run} cannot resume: {'; '.join(changes)}")
            loaded = [project.agent(a.name) for a in spec.agents]
            participants = project.participants()
            if changes := spec.label_changes(
                {a.name: a.version for a in loaded}, participants.user.name, participants.judge.name
            ):
                raise ValueError(f"run {self.run} cannot resume: {'; '.join(changes)}")
            settings = project.settings()
            current = tuple(
                settings.agent_spec(a.name, a.version, a.fingerprint) for a in spec.agents
            )
            limits = settings.limits()
        except ValidationError as error:  # settings in the project's files
            Invalid(error).show()
            raise SystemExit(2) from None
        except Exception as error:  # anything else wrong in the run or the project's files
            print(f"error: {error}", file=sys.stderr)
            raise SystemExit(2) from None
        print(f"resuming run {spec.id}: {len(run.done())} of {len(spec.keys())} attempts recorded")
        for initial, now in zip(spec.agents, current, strict=True):
            for name, value, before in (
                ("limit", now.parallel, initial.parallel),
                ("limit per minute", now.per_minute, initial.per_minute),
            ):
                if value != before:
                    print(
                        f"{now.name}: the agent's {name} is {value:g}, "
                        f"the run started with {before:g}; its answer times will mix two loads",
                        file=sys.stderr,
                    )
        if limits != spec.limits or settings.agent_mode != spec.agent_mode:
            print(
                "shared limits or agent execution mode changed; "
                "measurements will mix different loads",
                file=sys.stderr,
            )
        bench = Bench(
            spec.scenarios, participants, current, spec.k, limits, agent_mode=settings.agent_mode
        )
        agents = {a.name: TimeLimited(a.agent, spec.turn_timeout) for a in loaded}
        journal = RunJournal(project.results(), spec)
        outcomes = Recorded(journal).outcomes(bench, agents, run.done())
        print(f"results: {journal.folder()}")
        raise SystemExit(int(any(outcome.failed() for outcome in outcomes)))


class ExportCommand(BaseModel):
    targets: CliPositionalArg[list[str]] = Field(
        default=[], description="runs, by id or random part, or folders inside results/"
    )

    def cli_cmd(self) -> None:
        project = Project(Path())
        try:
            chosen, broken = self.chosen(project.results())
            for path in broken:
                print(
                    f"skipped unreadable lines or a whole run: {project.results() / path}",
                    file=sys.stderr,
                )
            folder = project.export(Tables(chosen))
        except (ValueError, OSError) as error:  # nothing to export, or its files cannot be written
            print(f"error: {error}", file=sys.stderr)
            raise SystemExit(2) from None
        print(f"export: {folder}")

    def chosen(self, results: Path) -> tuple[tuple[Run, ...], tuple[Path, ...]]:
        """The runs the targets name, each once, and those of them, or of the named folders, that
        could not be read whole. A target is a folder when it is a folder inside `results`, else a
        run. A folder with no readable runs is an error that names the runs it could not read."""
        if not self.targets:
            raise ValueError("name the runs or a folder to export")
        runs = Runs(results)
        read = list(runs)
        unread = runs.broken(read)
        root = results.resolve()
        found: dict[Path, Run] = {}
        broken: list[Path] = []
        for target in self.targets:
            folder = Path(target).resolve()
            if folder.is_dir() and folder.is_relative_to(root):
                inside = [run for run in read if (root / run.path).is_relative_to(folder)]
                skipped = [p for p in unread if (root / p).is_relative_to(folder)]
                if not inside:
                    error = f"no runs in {target}"
                    if skipped:
                        error += "; cannot read " + ", ".join(str(results / p) for p in skipped)
                    raise ValueError(error)
                found.update((run.path, run) for run in inside)
                broken += skipped
                continue
            try:
                run = runs.run(target)
            except ValueError:
                if folder.is_dir():
                    raise ValueError(f"{target} is not inside results") from None
                raise
            found[run.path] = run
            if run.unreadable:
                broken.append(run.path)
        return tuple(found.values()), tuple(dict.fromkeys(broken))


class Convy(BaseSettings):
    """Check conversational agents with a simulated user and a judge."""

    model_config = SettingsConfigDict(
        cli_prog_name="convy",
        cli_kebab_case=True,
        cli_implicit_flags=True,
        cli_enforce_required=True,
        cli_hide_none_type=True,
    )
    init: CliSubCommand[InitCommand] = Field(description="create a project with examples")
    run: CliSubCommand[RunCommand] = Field(description="play scenarios against agents")
    resume: CliSubCommand[ResumeCommand] = Field(
        description="play the rest of a run that was stopped, as it started"
    )
    export: CliSubCommand[ExportCommand] = Field(
        description="write runs as tables to results/export/: CSV and JSON Lines"
    )

    def cli_cmd(self) -> None:
        CliApp.run_subcommand(self)


def main(argv: list[str] | None = None) -> None:
    """The command's entry point."""
    for stream in (sys.stdout, sys.stderr):  # a pipe or a file on Windows is not UTF-8 by default
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    given = sys.argv[1:] if argv is None else argv
    if any(arg.partition("=")[0] == "--parallel" for arg in given):
        print(
            "error: --parallel is gone: set agent_parallel, user_parallel and judge_parallel "
            "under [tool.convy] in pyproject.toml, or CONVY_AGENT_PARALLEL and the like",
            file=sys.stderr,
        )
        raise SystemExit(2)
    try:
        CliApp.run(Convy, cli_args=argv)  # None: sys.argv[1:]
    except ValidationError as error:
        Invalid(error).show()
        raise SystemExit(2) from None
