"""Round barriers through the public runner, journal and saved observations."""

import asyncio
from datetime import UTC, datetime

import msgspec
import pytest

from convy import (
    AgentFailure,
    AgentSpec,
    Bench,
    Claim,
    Failed,
    Finished,
    Interrupted,
    Limits,
    Message,
    NoVerdict,
    Outcome,
    Participants,
    Requirement,
    RunJournal,
    Runs,
    RunSpec,
    Scenario,
    Tables,
    Transcript,
)
from convy.fakes import FakeAgent, FakeJudge, FakeUser, MemoryJournal

SCENARIOS = tuple(Scenario(s, 1, s, (Requirement("answers"),)) for s in ("first", "second"))
AGENTS = (AgentSpec("a", parallel=2), AgentSpec("b", parallel=3))


class Asked:
    name = "asked"

    async def next(self, transcript, instructions):
        return Message(instructions)


@pytest.mark.parametrize("mode,waiting", [("sequential", 3), ("concurrent", 6)])
async def test_round_waits_for_all_k_attempts_including_the_judge(mode, waiting):
    entered, release = asyncio.Event(), asyncio.Event()
    seen = []

    class Judge:
        name = "gated"

        async def decide(self, transcript, claims):
            seen.append(transcript)
            if transcript.turns[0].message.text == "first":
                if len(seen) == waiting:
                    entered.set()
                await release.wait()
            return (Claim(True),)

    journal = MemoryJournal()
    agents = {name: FakeAgent(name) for name in ("a", "b")}
    bench = Bench(
        SCENARIOS, Participants(Asked(), Judge()), AGENTS, 3, Limits(judge=10), agent_mode=mode
    )
    task = asyncio.create_task(bench.run(agents, journal))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert journal.outcomes == []
        assert all(t.turns[0].message.text == "first" for t in seen)
        assert agents["b"].opened == (0 if mode == "sequential" else 3)
    finally:
        release.set()
        outcomes = await task
    assert len(outcomes) == 12
    assert [o.scenario for o in journal.outcomes] == ["first"] * 6 + ["second"] * 6
    assert len({o.key() for o in outcomes}) == 12


@pytest.mark.parametrize("mode", ["sequential", "concurrent"])
async def test_limits_are_shared_and_each_agent_keeps_its_own_limit(mode):
    user, judge = FakeUser("hi", delay=0.005), FakeJudge((Claim(True),), delay=0.005)
    agents = {name: FakeAgent(name, delay=0.005) for name in ("a", "b")}
    bench = Bench(
        SCENARIOS, Participants(user, judge), AGENTS, 4, Limits(user=1, judge=1), agent_mode=mode
    )
    outcomes = await bench.run(agents, MemoryJournal())
    assert len(outcomes) == 16
    assert (user.peak, judge.peak) == (1, 1)
    assert (agents["a"].peak, agents["b"].peak) == (2, 3)


async def test_journal_failure_does_not_start_the_next_scenario():
    agents = {name: FakeAgent(name) for name in ("a", "b")}

    class Broken:
        def record(self, outcome):
            raise OSError("disk full")

    bench = Bench(
        SCENARIOS,
        Participants(FakeUser("hi"), FakeJudge((Claim(True),))),
        AGENTS,
        3,
        agent_mode="concurrent",
    )
    with pytest.raises(ExceptionGroup, match="TaskGroup"):
        await bench.run(agents, Broken())
    assert all(agent.opened == 3 for agent in agents.values())


@pytest.mark.parametrize("mode", ["sequential", "concurrent"])
async def test_resume_fills_only_missing_agent_keys_and_exports_them(tmp_path, mode):
    participants = Participants(FakeUser("hi"), FakeJudge((Claim(True),)))
    spec = RunSpec(
        id="group",
        agents=AGENTS,
        user="fake",
        judge="fake",
        k=3,
        scenarios=SCENARIOS,
        turn_timeout=600,
        started=datetime.now(UTC),
        agent_mode=mode,
    )
    journal = RunJournal(tmp_path, spec)
    journal.create()
    saved = (
        Outcome("first", 1, Transcript(), Failed("down"), "agent_failure", "a"),
        Outcome("first", 2, Transcript(), NoVerdict("judge down"), "model_failure", "b"),
        Outcome("second", 3, Transcript(), Failed("down"), "agent_failure", "a"),
    )
    for outcome in saved:
        journal.record(outcome)
    journal.write(Interrupted(datetime.now(UTC)))
    before = Runs(tmp_path).run("group")
    bench = Bench(spec.scenarios, participants, spec.agents, spec.k, agent_mode=mode)
    outcomes = await journal.play(
        bench, {name: FakeAgent(name) for name in ("a", "b")}, journal, before.done()
    )
    assert len(outcomes) == 9
    run = Runs(tmp_path).run("group")
    assert isinstance(run.status, Finished)
    assert run.done() == set(spec.keys())
    assert run.outcomes[:3] == saved
    assert len(run.outcomes) == 12
    assert [o.scenario for o in outcomes] == ["first"] * 4 + ["second"] * 5
    tables = Tables((run,))
    assert len(tables.runs().rows) == 1
    assert {row.agent for row in tables.agents().rows} == {"a", "b"}
    assert len({(r.run, r.agent, r.scenario, r.attempt) for r in tables.attempts().rows}) == 12
    assert {(r.agent, r.scenario, r.attempt) for r in tables.decisions().rows} == {
        o.key() for o in outcomes
    }


@pytest.mark.parametrize(
    "change",
    [
        {"attempts": 2},
        {"scenarios": SCENARIOS[::-1]},
        {"agents": AGENTS[::-1]},
        {"agents": (AGENTS[0], msgspec.structs.replace(AGENTS[1], version="changed"))},
        {"agents": (AGENTS[0], msgspec.structs.replace(AGENTS[1], fingerprint="changed"))},
    ],
)
async def test_a_mismatching_bench_starts_nothing(tmp_path, change):
    participants = Participants(FakeUser("hi"), FakeJudge((Claim(True),)))
    spec = RunSpec(
        id="group",
        agents=AGENTS,
        user="fake",
        judge="fake",
        k=3,
        scenarios=SCENARIOS,
        turn_timeout=600,
        started=datetime.now(UTC),
    )
    journal = RunJournal(tmp_path, spec)
    journal.create()
    original = (journal.folder() / "run.json").read_bytes()
    bench = msgspec.structs.replace(Bench(SCENARIOS, participants, AGENTS, 3), **change)
    agents = {name: FakeAgent(name) for name in ("a", "b")}
    with pytest.raises(ValueError, match="saved run plan"):
        await journal.play(bench, agents, journal)
    assert all(a.opened == 0 for a in agents.values())
    assert not (journal.folder() / "attempts.jsonl").exists()
    assert (journal.folder() / "run.json").read_bytes() == original


@pytest.mark.parametrize(
    "agents,scenarios,k",
    [
        ((), SCENARIOS, 1),
        (AGENTS + AGENTS, SCENARIOS, 1),
        (AGENTS, (), 1),
        (AGENTS, SCENARIOS + SCENARIOS, 1),
        (AGENTS, SCENARIOS, 0),
    ],
)
def test_invalid_plans_are_rejected_for_memory_and_saved_runs(agents, scenarios, k):
    with pytest.raises(ValueError):
        Bench(scenarios, Participants(FakeUser("hi"), FakeJudge((Claim(True),))), agents, k)
    with pytest.raises(ValueError):
        RunSpec(
            id="group",
            agents=agents,
            user="fake",
            judge="fake",
            k=k,
            scenarios=scenarios,
            turn_timeout=600,
            started=datetime.now(UTC),
        )


@pytest.mark.parametrize("mode", ["sequential", "concurrent"])
async def test_one_agents_failure_keeps_all_other_attempts_running(mode):
    participants = Participants(FakeUser("hi"), FakeJudge((Claim(True),)))
    bench = Bench(SCENARIOS, participants, AGENTS, 3, agent_mode=mode)
    outcomes = await bench.run(
        {"a": FakeAgent(AgentFailure("down")), "b": FakeAgent("ok")}, MemoryJournal()
    )
    assert len(outcomes) == 12
    assert all(o.stop == ("agent_failure" if o.agent == "a" else "max_turns") for o in outcomes)
