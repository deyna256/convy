"""Saved run data."""

import json
import secrets
from datetime import UTC, datetime
from pathlib import Path

import msgspec
import pytest

from convy import AgentSpec
from convy.agent import Answer, Call, Message, Thought, Usage
from convy.bench import Finished, RunJournal, RunSpec
from convy.dialog import Claim, Failed, NoVerdict, Transcript, Turn, Verdict
from convy.runs import Runs
from convy.scenario import Outcome, Requirement, Scenario

DAY = datetime(2026, 10, 6, tzinfo=UTC)
PASSED = Verdict((Claim(True),))
FAILED = Verdict((Claim(False),))


def outcome(
    scenario: str,
    verdict: Verdict | Failed | NoVerdict,
    attempt: int = 1,
) -> Outcome:
    turn = Turn(Message("hi"), Answer("hello", Usage(10, 10)), 2.0)
    match verdict:
        case NoVerdict():
            stop = "model_failure"
        case Failed():
            stop = "agent_failure"
        case _:
            stop = "max_turns"
    return Outcome(scenario, attempt, Transcript((turn,)), verdict, stop, agent="bot")


def journal(
    directory: Path,
    agent: str,
    version: str,
    scenarios: int,
    *outcomes: Outcome,
    started: datetime | None = None,
    id: str = "",
    k: int = 1,
    claim_threshold: float = 1.0,
) -> RunJournal:
    """A run of `scenarios` scenarios, `a`, `b`, …, `k` attempts each, holding `outcomes`."""
    started = started or datetime.now(UTC)
    played = tuple(
        Scenario(chr(97 + i), 1, "Say hi.", (Requirement("greets"),)) for i in range(scenarios)
    )
    spec = RunSpec(
        id=id or f"{started:%Y-%m-%dT%H-%M-%S}_{secrets.token_hex(2)}",
        agents=(AgentSpec(agent, version),),
        user="fake",
        judge="fake",
        k=k,
        turn_timeout=600,
        scenarios=played,
        started=started,
        claim_threshold=claim_threshold,
    )
    written = RunJournal(directory, spec)
    written.create()
    for item in outcomes:
        written.record(item)
    return written


@pytest.mark.parametrize("format", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13])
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
        Call(kind="tool", name="search", started=DAY, seconds=1.5, received=""),
    )
    turn = Turn(
        Message("hi"), Answer("hello", Usage(10, 5, cache_read=4), steps, steps_complete=True), 2.0
    )
    written = Outcome(
        "a", 1, Transcript((turn,)), NoVerdict("judge down"), "model_failure", agent="bot"
    )
    run_journal = journal(tmp_path, "bot", "1", 1, written)
    run_journal.write(Finished(datetime.now(UTC)))
    (run,) = Runs(tmp_path)
    assert run.outcomes == (written,)
    assert run.spec == run_journal.spec
    assert isinstance(run.status, Finished)
    assert run.done() == set(run.spec.keys()) == {("bot", "a", 1)}
    assert Runs(tmp_path).broken([run]) == ()


def test_runs_skip_and_list_a_broken_run(tmp_path):
    journal(tmp_path, "bot", "1", 1, outcome("a", PASSED))
    (tmp_path / "bot" / "broken").mkdir(parents=True)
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
    assert (run.unreadable, run.done() == set(run.spec.keys())) == (1, False)
    assert Runs(tmp_path).broken([run]) == (run.path,) == (written.folder().relative_to(tmp_path),)


def test_runs_count_a_line_the_scenarios_cannot_explain_as_unreadable(tmp_path):
    good = outcome("a", PASSED)
    two = Verdict((Claim(True), Claim(True)))  # scenario a has one claim
    written = journal(tmp_path, "bot", "1", 1, good, k=2)
    with (written.folder() / "attempts.jsonl").open("ab") as file:
        for invalid in (outcome("zzz", PASSED), outcome("a", two, attempt=2)):
            file.write(msgspec.json.encode(invalid) + b"\n")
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


def test_runs_preserve_claim_threshold_precision(tmp_path):
    thresholds = (0.6666666, 0.6666667)
    for day, threshold in enumerate(thresholds, 5):
        journal(tmp_path, "bot", "1", 1, started=DAY.replace(day=day), claim_threshold=threshold)
    runs = sorted(Runs(tmp_path), key=lambda run: run.spec.started)
    assert tuple(run.spec.claim_threshold for run in runs) == thresholds


@pytest.mark.parametrize(
    "change", [{"agent": "other"}, {"scenario": "missing"}, {"attempt": 0}, {"attempt": 2}]
)
def test_out_of_plan_attempts_are_rejected_on_write_and_ignored_on_read(tmp_path, change):
    written = journal(tmp_path, "bot", "1", 1)
    invalid = msgspec.structs.replace(outcome("a", PASSED), **change)
    with pytest.raises(ValueError, match="run plan"):
        written.record(invalid)
    attempts = written.folder() / "attempts.jsonl"
    assert not attempts.exists()
    attempts.write_bytes(msgspec.json.encode(invalid) + b"\n")
    run = Runs(tmp_path).run(written.spec.id)
    assert run.outcomes == ()
    assert run.unreadable == 1


def test_an_old_folder_is_discovered_and_reports_its_format(tmp_path):
    folder = tmp_path / "bot" / "2026-10-01_old"
    folder.mkdir(parents=True)
    path = folder / "run.json"
    path.write_text('{"format": 11}')
    with pytest.raises(ValueError, match="unsupported run format 11; expected 12"):
        Runs(tmp_path).run("old")
    assert Runs(tmp_path).broken([]) == (folder.relative_to(tmp_path),)
    assert path.read_text() == '{"format": 11}'
