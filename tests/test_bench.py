import asyncio
import errno
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from itertools import pairwise

import msgspec
import pytest

from convy import AgentSpec, Requirement
from convy.agent import AgentFailure, Answer, Message, TimeLimited
from convy.bench import (
    CONVY,
    Bench,
    Finished,
    Interrupted,
    Limits,
    RunFile,
    RunInUse,
    RunJournal,
    Running,
    RunSpec,
)
from convy.busy import Busy, Patience
from convy.dialog import (
    Claim,
    ModelJudge,
    NoReason,
    NoVerdict,
    Reason,
    Transcript,
    UserFinished,
    Verdict,
)
from convy.fakes import FakeAgent, FakeJudge, FakeModel, FakeUser, MemoryJournal
from convy.model import Participants
from convy.scenario import Outcome, Scenario

PARTICIPANTS = Participants(
    user=FakeUser("hi"), judge=ModelJudge(FakeModel('{"claims": [{"pass": true}]}'))
)
SCENARIOS = tuple(Scenario(name, 1, "Say hi.", (Requirement("greets"),)) for name in ("a", "b"))
STARTED = datetime(2026, 10, 6, 14, 5, tzinfo=UTC)
SPEC = RunSpec(
    id="2026-10-06T14-05-00_a3f9",
    agents=(AgentSpec("bot", "1"),),
    user="fake",
    judge="fake",
    k=2,
    turn_timeout=600,
    scenarios=SCENARIOS,
    started=STARTED,
)


async def test_every_scenario_is_played_attempts_times():
    journal = MemoryJournal()
    outcomes = await Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot"),), attempts=3).run(
        {"bot": FakeAgent("hello")}, journal
    )
    assert [(o.scenario, o.attempt) for o in outcomes] == [
        ("a", 1),
        ("a", 2),
        ("a", 3),
        ("b", 1),
        ("b", 2),
        ("b", 3),
    ]
    assert sorted(journal.outcomes, key=lambda o: (o.scenario, o.attempt)) == list(outcomes)


async def test_each_participant_does_at_most_its_limit_at_once():
    agent = FakeAgent("hello", delay=0.01)
    user = FakeUser("hi", delay=0.01)
    judge = FakeJudge((Claim(True, NoReason()),), delay=0.01)
    limits = Limits(user=2, judge=1)
    await Bench(
        SCENARIOS, Participants(user, judge), (AgentSpec("bot", parallel=3),), 4, limits
    ).run({"bot": agent}, MemoryJournal())
    assert agent.opened == 8
    assert (agent.peak, user.peak, judge.peak) == (3, 2, 1)


async def test_fake_users_and_judges_count_calls_under_way_even_without_a_delay():
    user, judge = FakeUser("hi"), FakeJudge((Claim(True, NoReason()),))
    await asyncio.gather(*(user.next(Transcript(), "Say hi") for _ in range(3)))
    await asyncio.gather(*(judge.decide(Transcript(), ("greets",)) for _ in range(3)))
    assert (user.peak, judge.peak) == (3, 3)


async def test_the_judge_does_not_hold_the_agent_place():
    """With one conversation at a time and a slow judge, the next conversation opens while the
    judge decides the last one, so both decisions in the round are under way at once."""
    judge = FakeJudge((Claim(True, NoReason()),), delay=0.1)
    bench = Bench(
        SCENARIOS, Participants(FakeUser("hi"), judge), (AgentSpec("bot", parallel=1),), 2, Limits()
    )
    await bench.run({"bot": FakeAgent("hello")}, MemoryJournal())
    assert judge.peak == 2


async def test_waiting_for_a_place_is_not_answer_time():
    """Six answers of 0.05 s, one conversation at a time: a wait counted in would make the last
    answers take 0.1 s to 0.3 s."""
    bench = Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot", parallel=1),), 3, Limits())
    outcomes = await bench.run({"bot": FakeAgent("hello", delay=0.05)}, MemoryJournal())
    assert max(turn.seconds for o in outcomes for turn in o.transcript.turns) < 0.2


async def test_waiting_for_a_place_is_not_against_the_time_limit():
    """Each answer fits its 0.15 s limit; the wait for the one place, up to 0.25 s, must not
    count against it."""
    agent = TimeLimited(FakeAgent("hello", delay=0.05), 0.15)
    outcomes = await Bench(
        SCENARIOS, PARTICIPANTS, (AgentSpec("bot", parallel=1),), 3, Limits()
    ).run({"bot": agent}, MemoryJournal())
    assert [o.stop for o in outcomes] == ["max_turns"] * 6


async def test_a_failed_attempt_does_not_stop_the_others():
    agent = FakeAgent(AgentFailure("down"))
    outcomes = await Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot"),), attempts=2).run(
        {"bot": agent}, MemoryJournal()
    )
    assert [o.stop for o in outcomes] == ["agent_failure"] * 4


async def test_every_participant_waits_for_its_busy_service():
    user = FakeUser(Busy("429", 0.05), "hi")
    judge = FakeJudge(Busy("429", 0.05), (Claim(True, NoReason()),))
    agent = FakeAgent(Busy("429", 0.05), "hello")
    bench = Bench(
        SCENARIOS, Participants(user, judge), (AgentSpec("bot"),), patience=Patience(first=0.01)
    )
    outcomes = await bench.run({"bot": agent}, MemoryJournal())
    assert [o.stop for o in outcomes] == ["max_turns"] * 2
    assert all(isinstance(o.verdict, Verdict) for o in outcomes)


async def test_a_user_who_stays_busy_leaves_no_verdict():
    participants = Participants(FakeUser(Busy("429")), FakeJudge((Claim(True),)))
    bench = Bench(SCENARIOS, participants, (AgentSpec("bot"),), patience=Patience(seconds=0))
    outcomes = await bench.run({"bot": FakeAgent("hello")}, MemoryJournal())
    assert [o.stop for o in outcomes] == ["model_failure"] * 2
    assert all(isinstance(o.verdict, NoVerdict) for o in outcomes)
    assert all("fake: Busy: 429" in str(o.verdict) for o in outcomes)


class Replayed:
    name = "replayed"

    async def next(self, transcript: Transcript, instructions: str) -> Message | UserFinished:
        messages = ("first", "second")
        turn = len(transcript.turns)
        return Message(messages[turn]) if turn < len(messages) else UserFinished()


async def test_a_transcript_driven_user_replays_each_concurrent_attempt():
    scenario = Scenario("replay", 4, "Follow the script", (Requirement("works"),))
    participants = Participants(Replayed(), FakeJudge((Claim(True),)))
    outcomes = await Bench((scenario,), participants, (AgentSpec("bot"),), 5).run(
        {"bot": FakeAgent("hello")}, MemoryJournal()
    )
    assert [o.stop for o in outcomes] == ["user_stop"] * 5
    assert all(
        [turn.message.text for turn in outcome.transcript.turns] == ["first", "second"]
        for outcome in outcomes
    )


class Crowded:
    """An agent whose service refuses the first message of its first four conversations as busy.
    It keeps how many conversations were open once the fifth opened, the first after them."""

    def __init__(self) -> None:
        self.opened = 0
        self.open = 0
        self.open_with_the_fifth = 0

    @asynccontextmanager
    async def conversation(self):
        self.opened += 1
        self.open += 1
        if self.opened == 5:
            self.open_with_the_fifth = self.open
        try:
            yield CrowdedConversation(self, refuses=self.opened <= 4)
        finally:
            self.open -= 1


class CrowdedConversation:
    def __init__(self, agent: Crowded, refuses: bool):
        self.agent = agent
        self.refuses = refuses

    async def answer(self, message: Message) -> Answer:
        await asyncio.sleep(0.02)
        if self.refuses:
            self.refuses = False
            raise Busy("429", 0.05)
        return Answer("hello")


async def test_a_busy_agent_service_gets_fewer_conversations_at_once():
    agent = Crowded()
    bench = Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot"),), 6, Limits(), Patience(first=0.01))
    outcomes = await bench.run({"bot": agent}, MemoryJournal())
    assert [o.stop for o in outcomes] == ["max_turns"] * 12
    # Without fewer places, the fifth would open as soon as one of the four closed.
    assert agent.open_with_the_fifth < 4


class Clock:
    """When each request of a participant was sent."""

    def __init__(self) -> None:
        self.times: list[float] = []

    def tick(self) -> None:
        self.times.append(asyncio.get_running_loop().time())

    def gaps(self) -> list[float]:
        return [later - earlier for earlier, later in pairwise(sorted(self.times))]


class ClockedUser(Clock):
    name = "clocked"

    async def next(self, transcript: Transcript, instructions: str) -> Message:
        self.tick()
        return Message("hi")


class ClockedJudge(Clock):
    name = "clocked"

    async def decide(self, transcript: Transcript, claims: tuple[str, ...]) -> tuple[Claim, ...]:
        self.tick()
        return tuple(Claim(True, NoReason()) for _ in claims)


class ClockedAgent(Clock):
    @asynccontextmanager
    async def conversation(self):
        yield self

    async def answer(self, message: Message) -> Answer:
        self.tick()
        return Answer("hello")


@pytest.mark.looptime  # the event loop's time goes on at once over every wait
@pytest.mark.parametrize("participant", ["agent", "user", "judge"])
async def test_a_participant_keeps_to_its_limit_per_minute(participant: str):
    """Only one participant is limited, so the others do not space its requests for it."""
    clocks = {"agent": ClockedAgent(), "user": ClockedUser(), "judge": ClockedJudge()}
    limits = Limits(**{f"{participant}_per_minute": 60}) if participant != "agent" else Limits()
    agents = (
        AgentSpec("bot", per_minute=60 if participant == "agent" else 0),
    )  # one request a second
    participants = Participants(clocks["user"], clocks["judge"])
    await Bench(SCENARIOS, participants, agents, 2, limits).run(
        {"bot": clocks["agent"]}, MemoryJournal()
    )
    gaps = clocks[participant].gaps()
    assert gaps == pytest.approx([1, 1, 1])


def test_a_bench_rejects_fewer_than_one_attempt():
    with pytest.raises(ValueError, match="attempts must be at least 1, got 0"):
        Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot"),), attempts=0)


@pytest.mark.parametrize("name", ["user", "judge"])
def test_a_limit_below_1_is_rejected(name: str):
    with pytest.raises(ValueError, match=f"the {name}'s limit must be at least 1, got 0"):
        Limits(**{name: 0})


@pytest.mark.parametrize("name", ["user", "judge"])
def test_a_limit_per_minute_below_0_is_rejected(name: str):
    with pytest.raises(
        ValueError, match=f"the {name}'s limit per minute must be at least 0, got -1"
    ):
        Limits(**{f"{name}_per_minute": -1})


def outcome(verdict: Verdict | NoVerdict, scenario: str = "a") -> Outcome:
    return Outcome(scenario, 1, Transcript(), verdict, "max_turns", agent="bot")


def status(journal: RunJournal) -> object:
    return msgspec.json.decode((journal.folder() / "run.json").read_bytes(), type=RunFile).status


def lines(journal: RunJournal) -> list[bytes]:
    return (journal.folder() / "attempts.jsonl").read_bytes().splitlines()


async def test_only_the_attempts_not_done_are_played():
    outcomes = await Bench(SCENARIOS, PARTICIPANTS, (AgentSpec("bot"),), attempts=2).run(
        {"bot": FakeAgent("hello")},
        MemoryJournal(),
        done=frozenset({("bot", "a", 1), ("bot", "b", 2)}),
    )
    assert [(o.scenario, o.attempt) for o in outcomes] == [("a", 2), ("b", 1)]


def test_a_spec_lists_every_attempt_of_the_run():
    assert SPEC.keys() == (("bot", "a", 1), ("bot", "a", 2), ("bot", "b", 1), ("bot", "b", 2))


def test_a_new_run_gets_its_folder_and_never_overwrites_one(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    assert journal.folder() == tmp_path / "2026-10-06T14-05-00_a3f9"
    file = msgspec.json.decode((journal.folder() / "run.json").read_bytes(), type=RunFile)
    assert file == RunFile(12, SPEC, Running())
    assert not (journal.folder() / "run.json.tmp").exists()
    with pytest.raises(FileExistsError):
        journal.create()


def test_attempts_are_appended_a_line_each(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    journal.record(outcome(Verdict((Claim(True, Reason("fine")),))))
    journal.record(outcome(NoVerdict("judge down")))
    assert [msgspec.json.decode(line, type=Outcome).verdict for line in lines(journal)] == [
        Verdict((Claim(True, Reason("fine")),)),
        NoVerdict("judge down"),
    ]


def test_an_attempt_after_a_line_cut_short_starts_on_a_new_line(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    (journal.folder() / "attempts.jsonl").write_bytes(b'{"scenario": "a", "att')
    journal.record(outcome(NoVerdict("down")))
    cut, written = lines(journal)
    assert cut == b'{"scenario": "a", "att'
    assert msgspec.json.decode(written, type=Outcome) == outcome(NoVerdict("down"))


async def test_a_played_run_is_finished(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    outcomes = await journal.play(
        Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2), {"bot": FakeAgent("hello")}, journal
    )
    assert len(outcomes) == len(lines(journal)) == 4
    assert isinstance(status(journal), Finished)


class Broken:
    """A journal that fails, as a bug in convy would."""

    def record(self, outcome: Outcome) -> None:
        raise RuntimeError("disk full")


async def test_a_run_stopped_by_an_error_is_interrupted_and_keeps_its_attempts(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    journal.record(outcome(NoVerdict("down")))
    with pytest.raises(ExceptionGroup):
        await journal.play(
            Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2),
            {"bot": FakeAgent("hello")},
            Broken(),
        )
    assert isinstance(status(journal), Interrupted)
    assert len(lines(journal)) == 1


async def test_a_cancelled_run_is_interrupted(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    playing = asyncio.create_task(
        journal.play(
            Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2),
            {"bot": FakeAgent("hello", delay=10)},
            journal,
        )
    )
    await asyncio.sleep(0.01)
    playing.cancel()  # what asyncio.run does on Ctrl+C
    with pytest.raises(asyncio.CancelledError):
        await playing
    assert isinstance(status(journal), Interrupted)


async def test_a_run_another_process_plays_is_not_played_or_written(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    journal.write(Interrupted(STARTED))
    journal.record(outcome(NoVerdict("down")))
    agent = FakeAgent("hello")
    with journal.held(), pytest.raises(RunInUse, match="is being played by another process"):
        await journal.play(Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2), {"bot": agent}, journal)
    assert agent.opened == 0
    assert status(journal) == Interrupted(STARTED)
    assert len(lines(journal)) == 1


HOLDER = """
import sys
import time
from pathlib import Path

import msgspec

from convy.bench import RunFile, RunJournal

folder = Path(sys.argv[1])
file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
with RunJournal(folder.parent, file.spec).held():
    print("held", flush=True)
    time.sleep(60)
"""


async def test_a_run_whose_process_died_is_played(tmp_path):
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    with subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(journal.folder())], stdout=subprocess.PIPE, text=True
    ) as holder:
        try:
            out = holder.stdout
            assert out is not None
            assert out.readline() == "held\n"
            with pytest.raises(RunInUse), journal.held():
                pass
        finally:
            holder.kill()  # as a crash would end it, without a word
    deadline = time.monotonic() + 5  # Windows frees a dead process's locks soon, not at once
    while True:
        try:
            with journal.held():
                break
        except RunInUse:
            assert time.monotonic() < deadline, "the lock outlived its process"
            time.sleep(0.05)
    await journal.play(
        Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2), {"bot": FakeAgent("hello")}, journal
    )
    assert isinstance(status(journal), Finished)


async def test_a_file_system_without_locks_plays_as_before(tmp_path, monkeypatch):
    def no_locks(*args: object) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(
        "convy.bench.msvcrt.locking" if sys.platform == "win32" else "convy.bench.fcntl.flock",
        no_locks,
    )
    journal = RunJournal(tmp_path, SPEC)
    journal.create()
    await journal.play(
        Bench(SCENARIOS, PARTICIPANTS, SPEC.agents, 2), {"bot": FakeAgent("hello")}, journal
    )
    assert isinstance(status(journal), Finished)


def test_a_run_unchanged_has_no_reasons_to_stop():
    assert SPEC.code_changes({"bot": ""}, "", CONVY) == ()
    assert SPEC.label_changes({"bot": "1"}, "fake", "fake") == ()


@pytest.mark.parametrize(
    ("files", "models", "convy", "reason"),
    [
        ({"bot": "new"}, "", CONVY, "agents/bot.py changed since the run started"),
        ({"bot": ""}, "new", CONVY, "models.py changed since the run started"),
        ({"bot": ""}, "", "9.9.9", f"convy is 9.9.9, the run started on {CONVY}"),
    ],
)
def test_changed_code_is_a_reason_not_to_resume(
    files: dict[str, str], models: str, convy: str, reason: str
):
    assert SPEC.code_changes(files, models, convy) == (reason,)


def test_a_run_that_does_not_say_its_convy_is_not_resumed():
    spec = msgspec.structs.replace(SPEC, convy="")
    reason = f"convy is {CONVY}, the run does not say which convy started it"
    assert spec.code_changes({"bot": ""}, "", CONVY) == (reason,)


@pytest.mark.parametrize(
    ("now", "reason"),
    [
        (("2", "fake", "fake"), "bot: the agent's version is '2', the run has '1'"),
        (("1", "gpt", "fake"), "the user is 'gpt', the run has 'fake'"),
        (("1", "fake", "gpt"), "the judge model is 'gpt', the run has 'fake'"),
    ],
)
def test_a_changed_label_is_a_reason_not_to_resume(now: tuple[str, str, str], reason: str):
    assert SPEC.label_changes({"bot": now[0]}, now[1], now[2]) == (reason,)


@pytest.mark.parametrize("threshold", [-0.01, 1.01, float("nan"), float("inf"), -float("inf")])
def test_a_run_rejects_a_nonfinite_or_out_of_range_claim_threshold(threshold):
    with pytest.raises(ValueError, match="claim_threshold must be from 0 to 1"):
        msgspec.structs.replace(SPEC, claim_threshold=threshold)


@pytest.mark.parametrize("threshold", [0, 0.5, 1])
def test_a_run_preserves_its_claim_threshold_and_requirements_in_its_snapshot(tmp_path, threshold):
    scenario = msgspec.structs.replace(SCENARIOS[0], claims=(Requirement("greets", True),))
    spec = msgspec.structs.replace(SPEC, scenarios=(scenario,), claim_threshold=threshold)
    run = RunJournal(tmp_path, spec)
    run.create()
    stored = msgspec.json.decode((run.folder() / "run.json").read_bytes(), type=RunFile)
    assert stored.spec == spec
    assert stored.format == 12
    assert SPEC.claim_threshold == 1


@pytest.mark.looptime
@pytest.mark.parametrize("participant", ["user", "judge"])
async def test_shared_request_spacing_survives_agents_and_rounds(participant):
    clocks = {"user": ClockedUser(), "judge": ClockedJudge()}
    specs = (AgentSpec("a"), AgentSpec("b"))
    limits = Limits(**{f"{participant}_per_minute": 60})
    bench = Bench(
        SCENARIOS,
        Participants(clocks["user"], clocks["judge"]),
        specs,
        2,
        limits,
        agent_mode="concurrent",
    )
    await bench.run({"a": FakeAgent("a"), "b": FakeAgent("b")}, MemoryJournal())
    assert clocks[participant].gaps() == pytest.approx([1] * 7)
