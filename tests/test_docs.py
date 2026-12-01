"""The docs' examples run as written."""

import re
from importlib.metadata import version
from pathlib import Path

import msgspec
import pytest

import convy
from convy.bench import RunFile

PYTHON = (Path(__file__).parents[1] / "docs" / "python.md").read_text(encoding="utf-8")


def test_run_from_python_example_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    found = re.search(r"```python\n(.*?)```", PYTHON, re.DOTALL)
    assert found is not None
    monkeypatch.chdir(tmp_path)
    exec(found[1], {})
    page = (tmp_path / "results" / "echo" / "first" / "report.html").read_text(encoding="utf-8")
    assert '"agent":"echo"' in page
    workspace = (tmp_path / "results" / "index.html").read_text(encoding="utf-8")
    assert "echo/first/report.html" in workspace
    written = (tmp_path / "results" / "echo" / "first" / "run.json").read_bytes()
    assert msgspec.json.decode(written, type=RunFile).spec.convy == version("convy")


def test_running_from_python_is_public_api():
    names = {"Bench", "Scenario", "Scenarios", "Matching", "Outcome", "Verdict", "NoVerdict"}
    names |= {"Claim", "Failed", "Transcript", "Turn", "Journal", "RunJournal", "RunSpec"}
    names |= {"Files", "Running", "Finished", "Interrupted", "Run", "Runs", "Report"}
    names |= {"Comparison", "Index", "Requirement", "Score"}
    names |= {"Judge", "ChatJudge", "User", "SimulatedUser", "UserFinished"}
    names |= {"Confidence", "NoConfidence"}
    names |= {"Thought", "Call", "Reported", "NotReported"}
    names |= {"Reason", "NoReason"}
    names |= {"TokenPaths"}
    names |= {"Tables", "Table", "RunRow", "ScenarioRow", "ClaimRow", "AttemptRow"}
    names |= {"DecisionRow", "AnswerRow", "StepRow"}
    assert names <= set(convy.__all__)
    assert all(hasattr(convy, name) for name in convy.__all__)
