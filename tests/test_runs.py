"""Saved run data and the command-line regression check."""

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path

import msgspec
import pytest

from convy.agent import Answer, Call, Message, Reported, Thought, Usage
from convy.bench import CONVY, Finished, Limits, RunJournal, RunSpec
from convy.comparison import Comparison, Evidence, Tally
from convy.dialog import Claim, Failed, NoVerdict, Transcript, Turn, Verdict
from convy.runs import Run, Runs
from convy.scenario import Outcome, Requirement, Scenario

DAY = datetime(2026, 10, 6, tzinfo=UTC)
DEFAULT_LIMITS = Limits()
PASSED = Verdict((Claim(True),))
FAILED = Verdict((Claim(False),))


def outcome(
    scenario: str,
    verdict: Verdict | Failed | NoVerdict,
    text: str = "hello",
    tokens: int = 10,
    attempt: int = 1,
) -> Outcome:
    turn = Turn(Message("hi"), Answer(text, Usage(tokens, tokens)), 2.0)
    match verdict:
        case NoVerdict():
            stop = "model_failure"
        case Failed():
            stop = "agent_failure"
        case _:
            stop = "max_turns"
    return Outcome(scenario, attempt, Transcript((turn,)), verdict, stop)


def journal(
    directory: Path,
    agent: str,
    version: str,
    scenarios: int,
    *outcomes: Outcome,
    started: datetime | None = None,
    models: tuple[str, str] = ("fake", "fake"),
    id: str = "",
    k: int = 1,
    asks: str = "Say hi.",
    claims: tuple[Requirement, ...] = (Requirement("greets"),),
    claim_threshold: float = 1.0,
    convy: str = CONVY,
    limits: Limits = DEFAULT_LIMITS,
) -> RunJournal:
    """A run of `scenarios` scenarios, `a`, `b`, …, `k` attempts each, holding `outcomes`."""
    started = started or datetime.now(UTC)
    played = tuple(Scenario(chr(97 + i), 1, asks, claims) for i in range(scenarios))
    user, judge = models
    spec = RunSpec(
        id=id or f"{started:%Y-%m-%dT%H-%M-%S}_{secrets.token_hex(2)}",
        agent=agent,
        version=version,
        user=user,
        judge=judge,
        k=k,
        turn_timeout=600,
        scenarios=played,
        started=started,
        claim_threshold=claim_threshold,
        convy=convy,
        limits=limits,
    )
    written = RunJournal(directory, spec)
    written.create()
    for item in outcomes:
        written.record(item)
    return written


@pytest.mark.parametrize("format", [1, 2, 3, 4, 5, 6, 7, 8, 10, 11])
def test_unsupported_runs_are_rejected_without_changing_their_files(tmp_path, format):
    written = journal(tmp_path, "bot", "1", 1, outcome("a", PASSED))
    folder = written.folder()
    path = folder / "run.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "format": format}))
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    with pytest.raises(ValueError, match="start a new run"):
        Runs(tmp_path).read(folder)
    assert list(Runs(tmp_path)) == []
    assert Runs(tmp_path).broken([]) == (folder.relative_to(tmp_path),)
    assert {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()} == before


def test_runs_read_back_what_journals_wrote(tmp_path):
    steps = (
        Thought("plan"),
        Call(kind="tool", name="search", started=DAY, seconds=1.5, received=Reported("")),
    )
    turn = Turn(
        Message("hi"), Answer("hello", Usage(10, 5, cache_read=4), steps, steps_complete=True), 2.0
    )
    written = Outcome("a", 1, Transcript((turn,)), NoVerdict("judge down"), "model_failure")
    run_journal = journal(tmp_path, "bot", "1", 1, written)
    run_journal.write(Finished(datetime.now(UTC)))
    (run,) = Runs(tmp_path)
    assert run.outcomes == (written,)
    assert run.spec == run_journal.spec
    assert isinstance(run.status, Finished)
    assert run.done() == set(run.spec.pairs()) == {("a", 1)}
    assert Runs(tmp_path).broken([run]) == ()


def test_runs_skip_and_list_a_broken_run(tmp_path):
    journal(tmp_path, "bot", "1", 1, outcome("a", PASSED))
    (tmp_path / "bot" / "broken").mkdir()
    (tmp_path / "bot" / "broken" / "run.json").write_text("not json\n")
    (tmp_path / "bot" / "older").mkdir()
    (tmp_path / "bot" / "older" / "run.json").write_text('{"format": 1}\n')  # another format
    read = list(Runs(tmp_path))
    assert len(read) == 1
    assert Runs(tmp_path).broken(read) == (Path("bot/broken"), Path("bot/older"))


def test_runs_keep_the_lines_they_can_read(tmp_path):
    good = outcome("a", PASSED)
    written = journal(tmp_path, "bot", "1", 2, good, outcome("b", PASSED))
    attempts = written.folder() / "attempts.jsonl"
    attempts.write_bytes(attempts.read_bytes()[:-20])  # the last line cut short, as by a crash
    (run,) = Runs(tmp_path)
    assert run.outcomes == (good,)
    assert (run.unreadable, run.done() == set(run.spec.pairs())) == (1, False)
    assert Runs(tmp_path).broken([run]) == (run.path,) == (written.folder().relative_to(tmp_path),)


def test_runs_count_a_line_the_scenarios_cannot_explain_as_unreadable(tmp_path):
    good = outcome("a", PASSED)
    two = Verdict((Claim(True), Claim(True)))  # scenario a has one claim
    written = journal(
        tmp_path, "bot", "1", 1, good, outcome("zzz", PASSED), outcome("a", two, attempt=2), k=2
    )
    (run,) = Runs(tmp_path)
    assert run.outcomes == (good,)
    assert run.unreadable == 2
    assert Runs(tmp_path).broken([run]) == (written.folder().relative_to(tmp_path),)


def test_runs_read_an_attempt_written_twice_once(tmp_path):
    first = outcome("a", PASSED)
    journal(tmp_path, "bot", "1", 1, first, outcome("a", FAILED))
    (run,) = Runs(tmp_path)
    assert run.outcomes == (first,)


def test_a_run_without_attempts_is_read(tmp_path):
    journal(tmp_path, "bot", "1", 2)
    (run,) = Runs(tmp_path)
    assert run.outcomes == ()


def test_old_journals_are_not_runs(tmp_path):
    (tmp_path / "runs" / "bot").mkdir(parents=True)
    (tmp_path / "runs" / "bot" / "2026-10-06T14-05-00.000000.jsonl").write_text("{}\n")
    assert list(Runs(tmp_path)) == []
    assert Runs(tmp_path).broken([]) == ()


def test_a_run_is_found_by_its_id_or_its_random_part(tmp_path):
    written = journal(tmp_path, "bot", "1", 1)
    other = journal(tmp_path, "other", "1", 1)
    spec = written.spec
    assert Runs(tmp_path).run(spec.id).spec == spec
    assert Runs(tmp_path).run(spec.short()).spec == spec
    assert Runs(tmp_path).run(other.spec.id).spec == other.spec


def test_a_run_that_is_not_there_or_not_one_is_an_error(tmp_path):
    journal(tmp_path, "bot", "1", 1, id="2026-10-06T14-05-00_a3f9")
    journal(tmp_path, "bot", "1", 1, id="2026-10-07T09-30-00_a3f9")
    with pytest.raises(ValueError, match="no run 'nope'"):
        Runs(tmp_path).run("nope")
    with pytest.raises(ValueError, match="'a3f9' names several runs"):
        Runs(tmp_path).run("a3f9")


def at(day: int) -> datetime:
    return DAY.replace(day=day)


def both(directory: Path) -> tuple[Run, Run]:
    """The two runs under `directory`, oldest first."""
    first, second = sorted(Runs(directory), key=lambda run: run.spec.started)
    return first, second


def test_a_run_rate_and_its_evidence_must_agree_to_fail_ci(tmp_path):
    def attempts(scenario: str, verdict: Verdict | NoVerdict, count: int) -> list[Outcome]:
        return [outcome(scenario, verdict, attempt=n) for n in range(1, count + 1)]

    # a to e go from failing to passing; f, played k times, loses half its passes
    k = 20
    journal(tmp_path, "bot", "1", 6, *[outcome(s, FAILED) for s in "abcde"],
            *attempts("f", PASSED, k), k=k, started=at(4))  # fmt: skip
    journal(tmp_path, "bot", "1", 6, *[outcome(s, PASSED) for s in "abcde"],
            *attempts("f", PASSED, 10), *attempts("f", FAILED, k)[10:], k=k,
            started=at(5))  # fmt: skip
    # a falls from 20/20 to 12/20; b fails 20 times, then gets no verdict, so it leaves the rate
    journal(tmp_path, "mixed", "1", 2, *attempts("a", PASSED, k), *attempts("b", FAILED, k),
            k=k, started=at(4))  # fmt: skip
    journal(tmp_path, "mixed", "1", 2, *attempts("a", PASSED, 12), *attempts("a", FAILED, k)[12:],
            *attempts("b", NoVerdict("down"), k), k=k, started=at(5))  # fmt: skip
    runs = [
        msgspec.structs.replace(run, status=Finished(at(6)))
        for run in sorted(Runs(tmp_path), key=lambda run: (run.spec.agent, run.spec.started))
    ]
    assert Comparison(runs[0], runs[1]).check() == (
        "pass rate 80% → 60%: may be chance\nlower pass rate: f",
        False,
    )
    assert Comparison(runs[2], runs[3]).check() == (
        "pass rate 50% → 60%: may be chance\nlower pass rate: a",
        False,
    )


def evidence(*scenarios: tuple[tuple[int, int], tuple[int, int]]) -> Evidence:
    """Evidence from ((held, judged) before, (held, judged) after), one pair per scenario."""
    return Evidence(tuple((Tally(*before), Tally(*after)) for before, after in scenarios))


@pytest.mark.parametrize(
    ("scenarios", "chance"),
    [
        ([((0, 1), (1, 1))] * 3, 0.25),  # three from fail to pass, one attempt each: 1 in 4
        ([((3, 3), (0, 3))], 0.1),  # 3/3 to 0/3: 1 in 20 each way
        ([((2, 3), (2, 3))], 1.0),  # no change
        ([], 1.0),  # nothing in common
        ([((0, 19), (1, 1))], 0.05),  # unequal attempts between the runs: 1 in 20
        ([((0, 1), (1, 3)), ((0, 1), (2, 4))], 1.0),  # floats that should be equal count as equal
    ],
)
def test_evidence_counts_the_chance_of_a_change_by_hand(scenarios: list, chance: float):
    assert evidence(*scenarios).chance() == pytest.approx(chance)


@pytest.mark.parametrize(
    ("scenarios", "shows"),
    [
        ([((0, 19), (1, 1))], None),  # exactly 5%: not below it
        ([((0, 1), (1, 1))] * 6, "better"),  # the same change over six: 1 in 32
        ([((10, 40), (8, 10))], "better"),  # fewer attempts after, more of them passed
        ([((20, 20), (10, 20))] + [((20, 20), (20, 20))] * 5, "worse"),  # many attempts
        ([((1, 1), (0, 1))] + [((1, 1), (1, 1))] * 5, None),  # the same fall, one attempt
    ],
)
def test_evidence_shows_a_change_only_when_the_attempts_support_it(scenarios: list, shows):
    assert evidence(*scenarios).shows() == shows


def test_changing_only_a_required_flag_changes_the_scenario_for_comparison(tmp_path):
    journal(tmp_path, "bot", "1", 1, outcome("a", PASSED), started=at(5))
    journal(
        tmp_path,
        "bot",
        "1",
        1,
        outcome("a", PASSED),
        started=at(6),
        claims=(Requirement("greets", True),),
    )
    before, after = (msgspec.structs.replace(r, status=Finished(at(7))) for r in both(tmp_path))
    assert Comparison(before, after).check() == ("no scenario can be compared", True)


def test_threshold_changes_preserve_precision_that_can_change_acceptance(tmp_path):
    verdict = Verdict((Claim(True), Claim(True), Claim(False)))
    for hour, value in ((5, 0.6666666), (6, 0.6666667)):
        journal(
            tmp_path,
            "bot",
            "1",
            1,
            outcome("a", verdict),
            started=at(hour),
            claims=tuple(Requirement(str(i)) for i in range(3)),
            claim_threshold=value,
        )
    assert [run.spec.claim_threshold for run in both(tmp_path)] == [0.6666666, 0.6666667]
    assert Comparison(*both(tmp_path)).check() == (
        "Quality not compared: different trust or claim threshold.",
        True,
    )
