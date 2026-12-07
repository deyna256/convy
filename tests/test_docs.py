"""The docs' examples run as written."""

import asyncio
import re
import subprocess
import sys
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import httpx2
import msgspec
import pytest

import convy
from convy.bench import RunFile
from convy.fakes import Echo, MemoryJournal
from convy.project import Project

PYTHON = (Path(__file__).parents[1] / "docs" / "python.md").read_text(encoding="utf-8")


async def test_shop_builds_keep_their_own_prompts_and_histories(monkeypatch: pytest.MonkeyPatch):
    shop = Path(__file__).parents[1] / "examples" / "shop"
    requests = []

    def reply(request: httpx2.Request) -> httpx2.Response:
        requests.append(msgspec.json.decode(request.content))
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": "Hello"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
            },
        )

    endpoint = convy.JsonEndpoint("https://shop.test/chat", transport=httpx2.MockTransport(reply))
    monkeypatch.setitem(sys.modules, "gateway", SimpleNamespace(MODEL="test", gateway=endpoint))
    monkeypatch.syspath_prepend(str(shop))
    monkeypatch.setenv("SHOP_BOT_BUILD", "1.0")
    project = Project(shop)
    monkeypatch.setitem(sys.modules, "agents.shop_bot", project.module(shop / "agents/shop_bot.py"))
    baseline = project.agent("baseline")
    candidate = project.agent("candidate")
    assert (baseline.version, candidate.version) == ("1.0", "1.1")

    async with baseline.agent.conversation() as first, candidate.agent.conversation() as second:
        await first.answer(convy.Message("Hello"))
        await second.answer(convy.Message("Hello"))
        await first.answer(convy.Message("Again"))

    assert "EU only" in requests[0]["messages"][0]["content"]
    assert "EU only" not in requests[1]["messages"][0]["content"]
    assert requests[2]["messages"][0] == requests[0]["messages"][0]
    assert [len(request["messages"]) for request in requests] == [2, 2, 4]


@pytest.mark.parametrize("passed", [True, False])
def test_shop_failure_reader_uses_saved_results(tmp_path: Path, passed):
    scenario = convy.Scenario("delivery", 2, "Ask about Canada", (convy.Requirement("EU only"),))
    spec = convy.RunSpec(
        id="example",
        agents=(convy.AgentSpec("candidate"),),
        user="script",
        judge="test",
        k=1,
        turn_timeout=10,
        scenarios=(scenario,),
        started=datetime.now().astimezone(),
    )
    journal = convy.RunJournal(tmp_path / "results", spec)
    journal.create()
    transcript = convy.Transcript((convy.Turn(convy.Message("Canada?"), convy.Answer("Yes"), 1),))
    verdict = convy.Verdict((convy.Claim(passed, convy.Reason("The bot offered delivery")),))
    journal.record(convy.Outcome("delivery", 1, transcript, verdict, "user_stop", "candidate"))
    script = Path(__file__).parents[1] / "examples" / "shop" / "show_failure.py"
    output = subprocess.run(
        [sys.executable, str(script), "example"],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    if passed:
        assert "No failed claims" in output
    else:
        assert "candidate: delivery #1" in output
        assert "User: Canada?\nAgent: Yes" in output
        assert "Failed: EU only\nReason: The bot offered delivery" in output


@pytest.mark.parametrize("mode", ["sequential", "concurrent"])
def test_run_from_python_example_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode):
    found = re.search(r"```python\n(.*?)```", PYTHON, re.DOTALL)
    assert found is not None
    monkeypatch.chdir(tmp_path)
    namespace = {}
    exec(found[1], namespace)
    (run,) = convy.Runs(tmp_path / "results")
    assert run.spec.agents[0].name == "echo"
    assert len(run.outcomes) == 1
    assert run.outcomes[0].transcript.turns[0].answer.text == "Hello!"
    assert not list((tmp_path / "results").rglob("*.html"))
    written = (tmp_path / "results" / "first" / "run.json").read_bytes()
    assert msgspec.json.decode(written, type=RunFile).spec.convy == version("convy")
    bench = convy.Bench(
        run.spec.scenarios,
        namespace["participants"],
        (convy.AgentSpec("echo"), convy.AgentSpec("other")),
        attempts=2,
        agent_mode=mode,
    )
    outcomes = asyncio.run(bench.run({"echo": Echo(), "other": Echo()}, MemoryJournal()))
    assert {outcome.key() for outcome in outcomes} == {
        (agent, "greet", attempt) for agent in ("echo", "other") for attempt in (1, 2)
    }
    assert all(outcome.stop == "user_stop" for outcome in outcomes)
    assert all(
        [turn.message.text for turn in outcome.transcript.turns] == ["Hello!", "Thank you!"]
        for outcome in outcomes
    )


def test_running_from_python_is_public_api():
    names = {"Bench", "Scenario", "Scenarios", "Outcome", "Verdict", "NoVerdict"}
    names |= {"Claim", "Failed", "Transcript", "Turn", "Journal", "RunJournal", "RunSpec"}
    names |= {"AgentSpec", "Round", "AgentRow", "Running", "Finished", "Interrupted", "Run", "Runs"}
    names |= {"Requirement", "Score"}
    names |= {"Judge", "ModelJudge", "User", "ModelUser", "UserFinished"}
    names |= {"Thought", "Call", "NotReported"}
    names |= {"Reason", "NoReason"}
    names |= {"TokenPaths", "Participants", "ChatCompletionsModel"}
    names |= {"Tables", "Table", "RunRow", "ScenarioRow", "ClaimRow", "AttemptRow"}
    names |= {"DecisionRow", "AnswerRow", "StepRow"}
    assert names <= set(convy.__all__)
    assert all(hasattr(convy, name) for name in convy.__all__)
    assert not hasattr(convy, "Report")
    assert not hasattr(convy, "Index")
    assert not hasattr(convy, "Comparison")


@pytest.mark.parametrize(
    "name", ["Matching", "Reported", "Models", "SimulatedUser", "ChatJudge", "OpenAiModel"]
)
def test_removed_public_names_are_absent(name):
    assert name not in convy.__all__
    assert not hasattr(convy, name)
