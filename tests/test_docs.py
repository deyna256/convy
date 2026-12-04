"""The docs' examples run as written."""

import asyncio
import re
from importlib.metadata import version
from pathlib import Path

import msgspec
import pytest

import convy
from convy.bench import RunFile
from convy.fakes import Echo, MemoryJournal

PYTHON = (Path(__file__).parents[1] / "docs" / "python.md").read_text(encoding="utf-8")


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
