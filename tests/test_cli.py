"""The `convy` command, run in a fresh project from the template. No network: agents are fakes."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import msgspec
import pytest
import time_machine

from convy.bench import CONVY, Finished, Interrupted, Limits, RunFile, RunJournal, Running
from convy.cli import main
from convy.project import Project
from convy.scenario import Outcome

# Every scenario of the template has two claims, so the fake judge decides two.
FAKE_MODELS = """
from convy import ChatJudge, Models, UserFinished
from convy.fakes import FakeModel, FakeUser

models = Models(
    user=FakeUser("Hello!", UserFinished()),
    judge=ChatJudge(
        FakeModel('{"claims": [{"pass": true, "reason": "ok"}, {"pass": true, "reason": "ok"}]}')
    ),
)
"""

UNAUTHORIZED = """
import httpx2
from convy import JsonAgent, JsonEndpoint

locked = httpx2.MockTransport(lambda request: httpx2.Response(401, text="bad token"))
agent = JsonAgent(JsonEndpoint("https://bot.test", transport=locked), {"q": "{text}"}, "a")
"""


def runs(project: Path, agent: str) -> list[Path]:
    """The folders of the agent's runs, oldest first; each folder holds its journal."""
    return sorted(path for path in (project / "results" / agent).iterdir() if path.is_dir())


def convy(*argv: str) -> int:
    try:
        main(list(argv))
    except SystemExit as exit:
        return int(exit.code or 0)
    return 0


def comparison_runs(
    project: Path,
    old_models: str,
    new_models: str,
    k: int = 10,
    scenario_id: str = "clarify-backup",
    options: tuple[str, ...] = (),
) -> tuple[str, ...]:
    for i, models in enumerate((old_models, new_models)):
        (project / "models.py").write_text(models)
        selected, extra = "clarify-backup", ()
        if i == 1:
            scenario = project / "scenarios" / "clarify-backup.yaml"
            scenario.write_text(scenario.read_text().replace("clarify-backup", scenario_id))
            selected, extra = scenario_id, options
        with time_machine.travel(f"2026-10-13 10:00:0{i}+00:00", tick=False):
            assert convy("run", "echo", "--scenarios", selected, "-k", str(k), *extra) == 0
    return tuple(folder.name.rpartition("_")[2] for folder in runs(project, "echo"))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main(["init", str(tmp_path)])
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_init_creates_the_template_and_keeps_existing_files(tmp_path: Path, capsys):
    (tmp_path / "models.py").write_text("# mine\n")
    main(["init", str(tmp_path)])
    assert (tmp_path / "models.py").read_text(encoding="utf-8") == "# mine\n"
    for name in (".env.example", ".gitignore", "agents/echo.py", "scenarios/clarify-backup.yaml"):
        assert (tmp_path / name).is_file()
    main(["init", str(tmp_path)])
    assert "nothing to create" in capsys.readouterr().out


def test_smoke_on_echo_works(project: Path, capsys):
    (project / "models.py").unlink()
    assert convy("run", "echo", "--smoke") == 0
    out = capsys.readouterr().out
    assert "agent (" in out and "Hello! What can you help me with?" in out
    assert "connection works" in out
    assert not (project / "results").exists()


def test_smoke_on_an_agent_that_rejects_us_fails(project: Path, capsys):
    (project / "agents" / "locked.py").write_text(UNAUTHORIZED)
    assert convy("run", "locked", "--smoke") == 1
    assert "connection failed: [agent error: AgentFailure: POST" in capsys.readouterr().out


def test_a_run_writes_its_journal_without_generating_html(project: Path, capsys):
    (project / "models.py").write_text(FAKE_MODELS)
    with time_machine.travel("2026-10-06 14:05:00+00:00", tick=False):
        assert convy("run", "echo", "--scenarios", "c*", "-k", "2") == 0
    (folder,) = runs(project, "echo")
    assert folder.name.startswith("2026-10-06T")
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.id == folder.name
    assert (file.spec.agent, file.spec.k, len(file.spec.pairs())) == ("echo", 2, 6)
    assert file.spec.files == Project(project).files("echo")
    assert file.spec.convy == CONVY
    assert isinstance(file.status, Finished)
    assert len((folder / "attempts.jsonl").read_bytes().splitlines()) == 6
    assert not list((project / "results").rglob("*.html"))
    out = capsys.readouterr().out
    assert f"echo: run {folder.name}, 3 scenarios, 2 attempts each" in out
    assert out.count("✓") == 6
    assert out.endswith(f"results: {folder.relative_to(project)}\n")


def test_a_custom_users_name_goes_into_the_run(project: Path):
    (project / "models.py").write_text(
        "from convy import Claim, Models, UserFinished\n"
        "from convy.fakes import FakeJudge\n"
        "class Custom:\n"
        "    name = 'custom-v1'\n"
        "    async def next(self, transcript, instructions):\n"
        "        return UserFinished()\n"
        "models = Models(Custom(), FakeJudge((Claim(True), Claim(True))))\n"
    )
    assert convy("run", "echo", "--scenarios", "clarify-*") == 0
    (folder,) = runs(project, "echo")
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.user == "custom-v1"


@pytest.mark.parametrize(
    "argv",
    [
        ("run", "nobody", "--smoke"),
        ("run", "echo", "--scenarios", "nothing*"),
        ("run", "echo", "-k", "0"),
    ],
)
def test_a_project_that_cannot_run_exits_with_2(project: Path, argv: tuple[str, ...], capsys):
    (project / "models.py").write_text(FAKE_MODELS)
    assert convy(*argv) == 2
    assert capsys.readouterr().err.startswith("error: ")


def test_an_agent_with_a_body_without_the_message_exits_with_2(project: Path, capsys):
    (project / "agents" / "fixed.py").write_text(UNAUTHORIZED.replace("{text}", "hello"))
    assert convy("run", "fixed", "--smoke") == 2
    assert capsys.readouterr().err == 'error: the body has neither "{text}" nor "{history}"\n'


def test_smoke_on_several_agents_greets_each(project: Path, capsys):
    assert convy("run", "echo", "echo", "--smoke") == 0
    assert capsys.readouterr().out.count("Hello! What can you help me with?") == 2


def test_each_agent_gets_models_of_its_own(project: Path):
    (project / "models.py").write_text(FAKE_MODELS)
    assert convy("run", "echo", "echo", "--scenarios", "clarify-*") == 0
    folders = runs(project, "echo")
    assert len(folders) == 2
    for folder in folders:
        line = (folder / "attempts.jsonl").read_bytes().splitlines()[0]
        assert len(msgspec.json.decode(line, type=Outcome).transcript.turns) == 1


def test_a_missing_setting_does_not_show_the_keys(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    monkeypatch.delenv("GW_BASE_URL", raising=False)
    monkeypatch.delenv("GW_API_KEY", raising=False)
    (project / ".env").write_text("GW_API_KEY=sk-SECRET123\n")
    assert convy("run", "echo") == 2
    out, err = capsys.readouterr()
    assert "sk-SECRET123" not in out + err
    assert "error: GatewayEnv: base_url: Field required" in err


def test_a_run_leaves_unrelated_broken_runs_untouched(project: Path, capsys):
    (project / "models.py").write_text(FAKE_MODELS)
    (project / "results" / "x" / "broken").mkdir(parents=True)
    (project / "results" / "x" / "broken" / "run.json").write_text("oops\n")
    assert convy("run", "echo", "--scenarios", "clarify-*") == 0
    err = capsys.readouterr().err
    assert err == ""
    assert (project / "results" / "x" / "broken" / "run.json").read_text() == "oops\n"


SLOW = """
import os
import signal
from contextlib import asynccontextmanager
from pathlib import Path

from convy.fakes import FakeAgent


class Stopping:
    \"\"\"A fake agent, slowed by SLOW. With STOP set, it presses Ctrl+C when its second
    conversation opens, as a person would. With PEAK set, it writes there the most conversations
    it has had open at once.\"\"\"

    def __init__(self):
        self.agent = FakeAgent("hello", delay=float(os.environ.get("SLOW", "0")))

    @asynccontextmanager
    async def conversation(self):
        if os.environ.get("STOP") and self.agent.opened:
            signal.raise_signal(signal.SIGINT)
        async with self.agent.conversation() as conversation:
            if peak := os.environ.get("PEAK"):
                Path(peak).write_text(str(self.agent.peak))
            yield conversation


agent = Stopping()
version = "1"
"""

# The user talks until the turns run out, so every attempt reaches the agent, even after a stop.
TALKATIVE = FAKE_MODELS.replace('FakeUser("Hello!", UserFinished())', 'FakeUser("Hello!")')


def started_run(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    models: str = TALKATIVE,
    options: tuple[str, ...] = (),
    attempts: int = 3,
) -> Path:
    """Run the slow agent on one scenario, one attempt at a time; it presses Ctrl+C when its
    second attempt opens. Return the run's folder. `asyncio.run` handles the signal as a real
    Ctrl+C."""
    (project / "models.py").write_text(models)
    (project / "agents" / "slow.py").write_text(SLOW)
    argv = ["run", "slow", "--scenarios", "clarify-*", "-k", str(attempts), *options]
    monkeypatch.setenv("CONVY_AGENT_PARALLEL", "1")  # one attempt at a time, for resume too
    with monkeypatch.context() as stopping:
        stopping.setenv("STOP", "1")
        assert convy(*argv) == 130
    (folder,) = runs(project, "slow")
    return folder


def recorded(folder: Path) -> int:
    return len((folder / "attempts.jsonl").read_bytes().splitlines())


def status(folder: Path) -> object:
    return msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile).status


def test_ctrl_c_interrupts_a_run_and_resume_plays_the_rest(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    folder = started_run(project, monkeypatch)
    short = folder.name.rpartition("_")[2]
    before = recorded(folder)
    assert 0 < before < 3
    out = capsys.readouterr().out
    assert f"interrupted: {before} of 3 attempts recorded\n" in out
    assert f"resume with: convy resume {short}\n" in out
    assert isinstance(status(folder), Interrupted)
    assert convy("resume", short) == 0
    assert isinstance(status(folder), Finished)
    lines = (folder / "attempts.jsonl").read_bytes().splitlines()
    assert sorted(msgspec.json.decode(line, type=Outcome).attempt for line in lines) == [1, 2, 3]
    out = capsys.readouterr().out
    assert f"slow: resuming run {folder.name}, {before} of 3 attempts recorded" in out
    assert out.count("✓") == 3 - before
    assert f"results: {folder.relative_to(project)}\n" in out
    assert not list((project / "results").rglob("*.html"))


def test_a_finished_run_is_not_resumed(project: Path, capsys):
    (project / "models.py").write_text(FAKE_MODELS)
    assert convy("run", "echo", "--scenarios", "clarify-*") == 0
    (folder,) = runs(project, "echo")
    assert convy("resume", folder.name) == 2
    assert (
        capsys.readouterr().err
        == f"error: run {folder.name} is finished; there is nothing to resume\n"
    )


def test_a_run_another_process_plays_is_not_resumed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    folder = started_run(project, monkeypatch)
    before = recorded(folder)
    capsys.readouterr()
    spec = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile).spec
    with RunJournal(project / "results", spec).held():
        assert convy("resume", folder.name) == 2
    assert (
        capsys.readouterr().err == f"error: run {folder.name} is being played by another process\n"
    )
    assert recorded(folder) == before
    assert isinstance(status(folder), Interrupted)


def test_a_run_whose_process_died_is_resumed(project: Path, monkeypatch: pytest.MonkeyPatch):
    folder = started_run(project, monkeypatch)
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    left = msgspec.structs.replace(file, status=Running())  # as `kill -9` leaves it
    (folder / "run.json").write_bytes(msgspec.json.encode(left))
    assert convy("resume", folder.name) == 0
    assert isinstance(status(folder), Finished)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (("agents/slow.py", SLOW + "# edited\n"), "agents/slow.py changed since the run started"),
        (("models.py", TALKATIVE + "# edited\n"), "models.py changed since the run started"),
    ],
)
def test_a_run_resumes_only_unchanged(
    project: Path, monkeypatch: pytest.MonkeyPatch, change: tuple[str, str], error: str, capsys
):
    folder = started_run(project, monkeypatch)
    capsys.readouterr()
    path, text = change
    (project / path).write_text(text)
    short = folder.name.rpartition("_")[2]
    assert convy("resume", short) == 2
    assert capsys.readouterr().err == f"error: run {short} cannot resume: {error}\n"
    assert isinstance(status(folder), Interrupted)


def test_a_run_whose_agent_is_gone_is_not_resumed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    folder = started_run(project, monkeypatch)
    capsys.readouterr()
    (project / "agents" / "slow.py").unlink()
    assert convy("resume", folder.name) == 2
    assert capsys.readouterr().err == (
        f"error: no agent 'slow': there is no {Path('agents', 'slow.py')}\n"
    )
    assert isinstance(status(folder), Interrupted)


def test_a_run_of_an_older_format_is_not_resumed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """Resuming would write the new format over a folder whose lines are in the old one."""
    folder = started_run(project, monkeypatch)
    before = recorded(folder)
    capsys.readouterr()
    data = json.loads((folder / "run.json").read_text())
    older = {**data, "format": 8}
    (folder / "run.json").write_text(json.dumps(older))
    assert convy("resume", folder.name) == 2
    assert capsys.readouterr().err == (
        f"error: {folder.relative_to(project)}: unsupported run format 8; "
        "expected 9; start a new run\n"
    )
    assert recorded(folder) == before
    assert json.loads((folder / "run.json").read_text())["format"] == 8


def test_after_an_upgrade_resume_says_so_without_running_the_project(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    """0.3.0 changes `models.py`, so after an upgrade it may not load: resume must not need it, or
    the agent's file, to say that the run cannot go on."""
    folder = started_run(project, monkeypatch)
    before = recorded(folder)
    capsys.readouterr()
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    older = msgspec.structs.replace(file, spec=msgspec.structs.replace(file.spec, convy="0.1.0"))
    (folder / "run.json").write_bytes(msgspec.json.encode(older))

    def broken(self: Project, path: Path) -> object:
        raise AssertionError(f"resume ran {path}")

    monkeypatch.setattr(Project, "module", broken)  # what both the agent and models.py go through
    assert convy("resume", folder.name) == 2
    assert capsys.readouterr().err == (
        f"error: run {folder.name} cannot resume: convy is {CONVY}, the run started on 0.1.0\n"
    )
    assert recorded(folder) == before


def test_resume_keeps_the_turn_timeout_of_the_run(project: Path, monkeypatch: pytest.MonkeyPatch):
    folder = started_run(project, monkeypatch)
    before = recorded(folder)
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    spec = msgspec.structs.replace(file.spec, turn_timeout=0.05)
    (folder / "run.json").write_bytes(msgspec.json.encode(msgspec.structs.replace(file, spec=spec)))
    monkeypatch.setenv("SLOW", "0.2")
    assert convy("resume", folder.name) == 1
    lines = (folder / "attempts.jsonl").read_bytes().splitlines()
    played = [msgspec.json.decode(line, type=Outcome) for line in lines][before:]
    assert len(played) == 3 - before
    for outcome in played:
        assert outcome.stop == "agent_failure"
        assert "no answer in 0.05 s" in str(outcome.verdict)


def test_an_unknown_run_is_not_resumed(project: Path, capsys):
    assert convy("resume", "nope") == 2
    assert capsys.readouterr().err.startswith("error: no run 'nope' in ")


def test_compare_prints_the_two_runs_pass_rates(project: Path, capsys):
    (project / "models.py").write_text(FAKE_MODELS)
    assert convy("run", "echo", "echo", "--scenarios", "clarify-*") == 0
    before, after = (folder.name.rpartition("_")[2] for folder in runs(project, "echo"))
    capsys.readouterr()
    main(["compare", before, after])
    assert capsys.readouterr().out == "pass rate 100% → 100%: same\n"
    assert not (project / "results" / "compare").exists()


def test_compare_names_a_run_it_cannot_find(project: Path, capsys):
    assert convy("compare", "nope", "nada") == 2
    assert capsys.readouterr().err.startswith("error: no run 'nope' in ")


UNSURE_MODELS = """
from convy import Claim, Confidence, Models, Reason, UserFinished
from convy.fakes import FakeJudge, FakeUser

unsure = Claim(True, Reason("ok"), Confidence(0.5))
models = Models(user=FakeUser("Hello!", UserFinished()), judge=FakeJudge((unsure, unsure)))
"""


def test_trust_goes_into_the_run_and_fails_unsure_decisions(project: Path, capsys):
    (project / "models.py").write_text(UNSURE_MODELS)
    assert convy("run", "echo", "--scenarios", "clarify-*", "--trust", "0.8") == 0
    (folder,) = runs(project, "echo")
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.trust == 0.8
    out = capsys.readouterr().out
    assert "✗ clarify-backup #1" in out
    assert out.count("confidence below trust counts as failed") == 1


def test_a_trust_outside_0_to_1_exits_with_2(project: Path, capsys):
    assert convy("run", "echo", "--trust", "1.5") == 2
    assert "trust" in capsys.readouterr().err


def test_resume_keeps_the_scoring_settings_of_the_run(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    talkative = UNSURE_MODELS.replace('FakeUser("Hello!", UserFinished())', 'FakeUser("Hello!")')
    folder = started_run(
        project, monkeypatch, talkative, ("--trust", "0.8", "--claim-threshold", "0.5")
    )
    before = recorded(folder)
    capsys.readouterr()
    assert convy("resume", folder.name) == 0
    assert capsys.readouterr().out.count("confidence below trust counts as failed") == 3 - before
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.trust == 0.8
    assert file.spec.claim_threshold == 0.5


def test_resume_plays_with_the_current_limits(
    project: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    folder = started_run(project, monkeypatch, attempts=5)  # at most 2 recorded: 3 or more left
    peak = tmp_path / "peak"
    monkeypatch.setenv("CONVY_AGENT_PARALLEL", "2")
    monkeypatch.setenv("SLOW", "0.05")  # so that conversations overlap
    monkeypatch.setenv("PEAK", str(peak))
    assert convy("resume", folder.name) == 0
    assert peak.read_text() == "2"
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.limits.agent == 1  # the run keeps the limits it started with


@pytest.mark.parametrize(
    ("variable", "value", "change"),
    [
        ("CONVY_AGENT_PARALLEL", "2", "limit is 2, the run started with 1"),
        ("CONVY_AGENT_PER_MINUTE", "6000", "limit per minute is 6000, the run started with 0"),
    ],
)
def test_resume_says_when_an_agent_limit_changed(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys, variable: str, value: str, change: str
):
    folder = started_run(project, monkeypatch)
    capsys.readouterr()
    monkeypatch.setenv(variable, value)
    assert convy("resume", folder.name) == 0
    assert capsys.readouterr().err == (
        f"slow: the agent's {change}; its answer times will mix two loads\n"
    )


def test_resume_with_the_same_agent_limit_says_nothing_of_it(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    folder = started_run(project, monkeypatch)
    capsys.readouterr()
    monkeypatch.setenv("CONVY_JUDGE_PARALLEL", "2")  # only the agent's limit changes its times
    assert convy("resume", folder.name) == 0
    assert capsys.readouterr().err == ""


def test_a_wrong_limit_resumes_nothing(project: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    folder = started_run(project, monkeypatch)
    before = recorded(folder)
    capsys.readouterr()
    monkeypatch.setenv("CONVY_JUDGE_PARALLEL", "0")
    assert convy("resume", folder.name) == 2
    assert "error: CONVY_* variables: Expected `int` >= 1" in capsys.readouterr().err
    assert recorded(folder) == before
    assert isinstance(status(folder), Interrupted)


def test_each_agent_of_a_command_runs_with_its_own_limit(project: Path):
    (project / "models.py").write_text(FAKE_MODELS)
    (project / "agents" / "other.py").write_text((project / "agents" / "echo.py").read_text())
    with (project / "pyproject.toml").open("a") as file:
        file.write("\n[tool.convy.agents.echo]\nparallel = 2\n")
        file.write("\n[tool.convy.agents.other]\nparallel = 3\n")
    assert convy("run", "echo", "other", "--scenarios", "clarify-*") == 0
    limits = [
        msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile).spec.limits
        for agent in ("echo", "other")
        for folder in runs(project, agent)
    ]
    assert limits == [Limits(agent=2), Limits(agent=3)]


@pytest.mark.parametrize("given", [("--parallel", "2"), ("--parallel=2",)])
def test_parallel_is_gone_and_the_command_says_where_limits_are(
    project: Path, capsys, given: tuple[str, ...]
):
    assert convy("run", "echo", *given) == 2
    assert "error: --parallel is gone: set agent_parallel" in capsys.readouterr().err
    assert not (project / "results").exists()


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("0", "error: CONVY_* variables: Expected `int` >= 1 - at `$.judge_parallel`\n"),
        ("many", "error: CONVY_* variables: judge_parallel: Input should be a valid integer, "),
    ],
)
def test_a_wrong_limit_runs_nothing(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys, value: str, error: str
):
    (project / "models.py").write_text(FAKE_MODELS)
    monkeypatch.setenv("CONVY_JUDGE_PARALLEL", value)
    assert convy("run", "echo") == 2
    assert capsys.readouterr().err.startswith(error)
    assert not (project / "results").exists()


def test_a_run_prints_through_a_pipe(project: Path):
    """convy's output read through a pipe, as `convy run … | tee log` does: on Windows a pipe is
    not UTF-8 unless convy makes it so."""
    (project / "models.py").write_text(FAKE_MODELS)
    command = [sys.executable, "-c", "from convy.cli import main; main()"]
    done = subprocess.run(
        [*command, "run", "echo", "--scenarios", "clarify-*"],
        cwd=project,
        capture_output=True,
        env={k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")},
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    assert "✓ clarify-backup #1" in done.stdout.decode("utf-8")


FAILING_MODELS = FAKE_MODELS.replace('"pass": true', '"pass": false')


@pytest.mark.parametrize(
    ("models", "bar", "code", "line"),
    [
        (FAKE_MODELS, "0.9", 0, "echo: pass rate 1 of 1 (100.0%), at least 90%\n"),
        (FAKE_MODELS, "1", 0, "echo: pass rate 1 of 1 (100.0%), at least 100%\n"),  # at the bar
        (FAILING_MODELS, "0.9", 3, "echo: pass rate 0 of 1 (0.0%), below 90%\n"),
    ],
)
def test_a_run_exits_by_its_pass_rate_bar(
    project: Path, capsys, models: str, bar: str, code: int, line: str
):
    (project / "models.py").write_text(models)
    assert convy("run", "echo", "--scenarios", "clarify-*", "--fail-under", bar) == code
    assert line in capsys.readouterr().out


def test_low_confidence_attempts_are_failures_below_the_bar(project: Path, capsys):
    (project / "models.py").write_text(UNSURE_MODELS)  # every decision fails at --trust 0.8
    argv = ("run", "echo", "--scenarios", "clarify-*", "--trust", "0.8", "--fail-under", "0.5")
    assert convy(*argv) == 3
    assert "echo: pass rate 0 of 1 (0.0%), below 50%\n" in capsys.readouterr().out


def test_an_agent_error_wins_over_the_bar(project: Path):
    (project / "models.py").write_text(FAKE_MODELS)
    (project / "agents" / "locked.py").write_text(UNAUTHORIZED)
    assert convy("run", "locked", "--scenarios", "clarify-*", "--fail-under", "0.9") == 1


BY_ANSWER_MODELS = """
from convy import Claim, Models, UserFinished
from convy.fakes import FakeUser


class ByAnswer:
    name = "by-answer"

    async def decide(self, transcript, claims):
        return tuple(Claim("good" in transcript.as_text()) for _ in claims)


models = Models(user=FakeUser("Hello!", UserFinished()), judge=ByAnswer())
"""


def test_each_agent_is_checked_against_the_bar(project: Path, capsys):
    (project / "models.py").write_text(BY_ANSWER_MODELS)  # passes an answer saying "good"
    (project / "agents" / "good.py").write_text(
        'from convy.fakes import FakeAgent\n\nagent = FakeAgent("good")\n'
    )
    # the first agent is below: the second must still say where it stands
    assert convy("run", "echo", "good", "--scenarios", "clarify-*", "--fail-under", "0.9") == 3
    out = capsys.readouterr().out
    assert "good: pass rate 1 of 1 (100.0%), at least 90%\n" in out
    assert "echo: pass rate 0 of 1 (0.0%), below 90%\n" in out


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (("--fail-under", "90"), "less than or equal to 1"),
        (("--fail-under", "-0.1"), "greater than or equal to 0"),
        (("--fail-under", "0.9", "--smoke"), "--fail-under needs a run; --smoke plays none"),
    ],
)
def test_a_wrong_bar_runs_nothing(project: Path, capsys, argv: tuple[str, ...], error: str):
    (project / "models.py").write_text(FAKE_MODELS)
    assert convy("run", "echo", *argv) == 2
    assert error in capsys.readouterr().err
    assert not (project / "results" / "echo").exists()


@pytest.mark.parametrize(
    ("old_models", "new_models", "code", "expected"),
    [
        (FAKE_MODELS, FAILING_MODELS, 3, "pass rate 100% → 0%: worse"),
        (FAILING_MODELS, FAKE_MODELS, 0, "pass rate 0% → 100%: better"),
        (FAKE_MODELS, FAKE_MODELS, 0, "pass rate 100% → 100%: same"),
    ],
    ids=["worse", "better", "same"],
)
def test_compare_can_fail_ci_on_a_regression(
    project: Path, capsys, old_models: str, new_models: str, code: int, expected: str
):
    before, after = comparison_runs(project, old_models, new_models)
    capsys.readouterr()
    assert convy("compare", before, after, "--fail-on-regression") == code
    out = capsys.readouterr().out
    assert expected in out
    assert not (project / "results" / "compare").exists()


def test_compare_still_succeeds_on_regression_without_the_flag(project: Path):
    before, after = comparison_runs(project, FAKE_MODELS, FAILING_MODELS)
    assert convy("compare", before, after) == 0


def test_compare_lists_a_noisy_drop_without_failing_ci(project: Path, capsys):
    before, after = comparison_runs(project, FAKE_MODELS, FAILING_MODELS, k=1)
    capsys.readouterr()
    assert convy("compare", before, after, "--fail-on-regression") == 0
    out = capsys.readouterr().out
    assert "pass rate 100% → 0%: may be chance" in out
    assert "lower pass rate: clarify-backup" in out
    assert "regressed" not in out


@pytest.mark.parametrize(
    ("new_models", "scenario_id", "options"),
    [
        (FAILING_MODELS, "changed-backup", ()),
        (UNSURE_MODELS, "clarify-backup", ("--trust", "0.8")),
        (FAKE_MODELS, "clarify-backup", ("--claim-threshold", "0.5")),
    ],
)
def test_compare_refuses_a_ci_verdict_when_nothing_can_be_compared(
    project: Path, capsys, new_models: str, scenario_id: str, options: tuple[str, ...]
):
    before, after = comparison_runs(
        project, FAKE_MODELS, new_models, scenario_id=scenario_id, options=options
    )
    capsys.readouterr()
    assert convy("compare", before, after, "--fail-on-regression") == 3
    captured = capsys.readouterr()
    reason = "different trust or claim threshold" if options else "no scenario can be compared"
    assert reason in captured.out
    assert captured.err == ""


@pytest.mark.parametrize("status", ["running", "interrupted"])
@pytest.mark.parametrize("run_index", [0, 1], ids=["before", "after"])
def test_compare_refuses_unfinished_runs(project: Path, capsys, status: str, run_index: int):
    before, after = comparison_runs(project, FAKE_MODELS, FAKE_MODELS)
    path = runs(project, "echo")[run_index] / "run.json"
    data = json.loads(path.read_text())
    data["status"]["type"] = status
    path.write_text(json.dumps(data))
    capsys.readouterr()
    assert convy("compare", before, after, "--fail-on-regression") == 3
    assert "both runs must be finished" in capsys.readouterr().out
    assert convy("compare", before, after) == 0


def two_runs(project: Path) -> tuple[str, str]:
    """Two runs of echo: their ids, oldest first."""
    comparison_runs(project, FAKE_MODELS, FAKE_MODELS, k=1)
    first, second = (folder.name for folder in runs(project, "echo"))
    return first, second


def exported(project: Path) -> list[str]:
    path = project / "results" / "export" / "runs.jsonl"
    return [json.loads(line)["run"] for line in path.read_text(encoding="utf-8").splitlines()]


def test_export_writes_the_named_runs_once(project: Path, capsys):
    first, second = two_runs(project)
    capsys.readouterr()
    assert convy("export", second.rpartition("_")[2], second, first) == 0
    assert capsys.readouterr().out == f"export: {Path('results', 'export')}\n"
    assert exported(project) == [first, second]


@pytest.mark.parametrize("folder", ["results", "results/echo"])
def test_export_writes_the_runs_of_a_folder(project: Path, folder: str):
    first, second = two_runs(project)
    assert convy("export", folder) == 0
    assert exported(project) == [first, second]


def test_export_of_a_run_folder_writes_that_run(project: Path):
    first, _ = two_runs(project)
    assert convy("export", f"results/echo/{first}") == 0
    assert exported(project) == [first]


def test_export_of_a_folder_and_a_run_in_it_writes_the_run_once(project: Path):
    first, second = two_runs(project)
    assert convy("export", "results", first) == 0
    assert exported(project) == [first, second]


def test_export_of_a_folder_keeps_two_agents_runs_of_the_same_id(project: Path):
    first, second = two_runs(project)
    shutil.copytree(project / "results" / "echo" / first, project / "results" / "copy" / first)
    assert convy("export", "results") == 0
    assert sorted(exported(project)) == [first, first, second]


def test_a_folder_outside_results_does_not_hide_a_run_of_its_name(project: Path):
    first, _ = two_runs(project)
    short = first.rpartition("_")[2]
    (project / short).mkdir()
    assert convy("export", short) == 0
    assert exported(project) == [first]


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        ((), "error: name the runs or a folder to export\n"),
        (("nope",), "error: no run 'nope' in results\n"),
        (("scenarios",), "error: scenarios is not inside results\n"),
        (("results/compare",), "error: no runs in results/compare\n"),
    ],
    ids=["nothing", "unknown run", "folder outside results", "folder without runs"],
)
def test_export_refuses_what_it_cannot_export_and_writes_nothing(
    project: Path, capsys, argv, error
):
    (project / "results" / "compare").mkdir(parents=True)
    assert convy("export", *argv) == 2
    assert capsys.readouterr().err == error
    assert not (project / "results" / "export").exists()


def test_export_of_a_folder_skips_and_names_a_broken_run_inside_it(project: Path, capsys):
    first, second = two_runs(project)
    (project / "results" / "echo" / first / "run.json").write_text("{")
    capsys.readouterr()
    assert convy("export", "results") == 0
    assert exported(project) == [second]
    broken = Path("results", "echo", first)
    assert capsys.readouterr().err == f"skipped unreadable lines or a whole run: {broken}\n"


def test_export_of_a_folder_of_only_broken_runs_names_them(project: Path, capsys):
    first, second = two_runs(project)
    for run in (first, second):
        (project / "results" / "echo" / run / "run.json").write_text("{")
    capsys.readouterr()
    assert convy("export", "results") == 2
    broken = f"{Path('results', 'echo', first)}, {Path('results', 'echo', second)}"
    assert capsys.readouterr().err == f"error: no runs in results; cannot read {broken}\n"


def test_export_does_not_name_a_broken_run_outside_the_folder(project: Path, capsys):
    first, second = two_runs(project)
    (project / "results" / "echo" / first / "run.json").write_text("{")
    capsys.readouterr()
    assert convy("export", f"results/echo/{second}") == 0
    assert capsys.readouterr().err == ""


def test_export_of_a_named_run_with_unreadable_lines_names_it(project: Path, capsys):
    first, _ = two_runs(project)
    with (project / "results" / "echo" / first / "attempts.jsonl").open("a") as lines:
        lines.write("{\n")
    capsys.readouterr()
    assert convy("export", first) == 0
    broken = Path("results", "echo", first)
    assert capsys.readouterr().err == f"skipped unreadable lines or a whole run: {broken}\n"


def test_export_that_cannot_write_its_files_says_so(project: Path, capsys):
    two_runs(project)
    (project / "results" / "export").write_text("a file, not a folder")
    capsys.readouterr()
    assert convy("export", "results") == 2
    assert capsys.readouterr().err.startswith("error: ")  # the OS's own words differ by system


@pytest.mark.parametrize("threshold", ["-0.1", "1.1", "nan", "inf", "-inf"])
def test_an_invalid_claim_threshold_starts_no_run(project: Path, capsys, threshold):
    assert convy("run", "echo", "--claim-threshold", threshold) == 2
    assert "claim" in capsys.readouterr().err
    assert not (project / "results" / "echo").exists()


@pytest.mark.parametrize(
    ("threshold", "required", "passed"),
    [("0.5", False, True), ("0.51", False, False), ("0.5", True, False)],
)
def test_claim_threshold_and_required_flags_agree_in_progress_and_ci(
    project: Path, capsys, threshold, required, passed
):
    (project / "models.py").write_text(
        "from convy import Claim, Models\n"
        "from convy.fakes import FakeJudge, FakeUser\n"
        'models = Models(FakeUser("hi"), FakeJudge((Claim(True), Claim(False))))\n'
    )
    (project / "scenarios" / "scoring.yaml").write_text(
        "id: scoring\nmax_turns: 1\nuser: Ask.\njudge:\n"
        f"  - first\n  - claim: second\n    required: {str(required).lower()}\n"
    )
    assert convy(
        "run",
        "echo",
        "--scenarios",
        "scoring",
        "--claim-threshold",
        threshold,
        "--fail-under",
        "1",
    ) == (0 if passed else 3)
    output = capsys.readouterr().out
    assert f"{'✓' if passed else '✗'} scoring #1" in output
    assert "1/2 claims (50.0%)" in output
    if required:
        assert "required claims failed: 2" in output
    (folder,) = runs(project, "echo")
    file = msgspec.json.decode((folder / "run.json").read_bytes(), type=RunFile)
    assert file.spec.claim_threshold == float(threshold)
    assert file.spec.scenarios[0].claims[1].required is required


def test_the_removed_report_command_is_rejected(project: Path, capsys):
    assert convy("report") == 2
    assert "invalid choice" in capsys.readouterr().err
    assert not (project / "results").exists()


@pytest.mark.parametrize(
    ("decisions", "summary"),
    [
        (
            '(Claim(True), Claim(True)), ModelFailure("judge down")',
            "pass rate 1 of 1 (100.0%), at least 100%",
        ),
        ('ModelFailure("judge down")', "no attempt judged, below 100%"),
    ],
)
def test_the_pass_rate_bar_excludes_attempts_without_a_verdict(
    project: Path, capsys, decisions, summary
):
    (project / "models.py").write_text(
        "from convy import Claim, ModelFailure, Models\n"
        "from convy.fakes import FakeJudge, FakeUser\n"
        f'models = Models(FakeUser("Hello!"), FakeJudge({decisions}))\n'
    )
    assert convy("run", "echo", "--scenarios", "clarify-*", "-k", "2", "--fail-under", "1") == 1
    assert f"echo: {summary}\n" in capsys.readouterr().out
