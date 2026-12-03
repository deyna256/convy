"""Saved runs: their original specification, status and recorded attempts."""

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Literal

import msgspec
from msgspec import Struct

from convy.bench import Pair, RunFile, RunSpec, Status
from convy.dialog import Failed, NoVerdict, Verdict
from convy.scenario import Outcome

UNREADABLE = (msgspec.DecodeError, OSError)  # ValidationError is a DecodeError


class RunFormat(Struct, frozen=True):
    """Check the format before decoding a specification with a different schema."""

    format: int

    def __post_init__(self) -> None:
        if self.format != 10:
            raise ValueError(f"unsupported run format {self.format}; expected 10; start a new run")


class Run(Struct, frozen=True):
    """A run's folder read back: where it is under the results directory, its specification and
    status, the outcomes it could read, how many lines it could not, and the format it was written
    in."""

    path: Path
    spec: RunSpec
    status: Status
    outcomes: tuple[Outcome, ...]
    unreadable: int = 0
    format: Literal[10] = 10

    def done(self) -> frozenset[Pair]:
        """The attempts the run has recorded."""
        return frozenset((outcome.scenario, outcome.attempt) for outcome in self.outcomes)


class Runs(Struct, frozen=True):
    """Every run under a results directory, `<agent>/<id>/`. Iterating skips a run whose
    `run.json` cannot be read and the attempt lines that cannot; `broken` lists the runs with
    either. Paths in both are relative to the directory."""

    directory: Path

    def __iter__(self) -> Iterator[Run]:
        for folder in self.folders():
            try:
                yield self.read(folder)
            except UNREADABLE:
                continue

    def broken(self, read: Iterable[Run]) -> tuple[Path, ...]:
        """The runs that could not be read whole, given the runs iterating read: the folders
        missing from them, and those with unreadable lines."""
        whole = {run.path for run in read if not run.unreadable}
        found = (folder.relative_to(self.directory) for folder in self.folders())
        return tuple(path for path in found if path not in whole)

    def run(self, wanted: str) -> Run:
        """The run whose id is `wanted`, or ends with `_<wanted>`: its random part."""
        found = [run for run in self if wanted in (run.spec.id, run.spec.short())]
        if not found:
            for folder in self.folders():
                if wanted in (folder.name, folder.name.rpartition("_")[2]):
                    try:
                        self.read(folder)
                    except UNREADABLE as error:
                        raise ValueError(f"{folder}: {error}") from error
            raise ValueError(f"no run {wanted!r} in {self.directory}")
        if len(found) > 1:
            names = ", ".join(run.path.as_posix() for run in found)
            raise ValueError(f"{wanted!r} names several runs: {names}; give the whole id")
        return found[0]

    def folders(self) -> list[Path]:
        return sorted(path.parent for path in self.directory.glob("*/*/run.json"))

    def read(self, folder: Path) -> Run:
        raw = (folder / "run.json").read_bytes()
        msgspec.json.decode(raw, type=RunFormat)
        file = msgspec.json.decode(raw, type=RunFile)
        attempts = folder / "attempts.jsonl"
        lines = attempts.read_bytes().splitlines() if attempts.exists() else []
        claims = {scenario.id: len(scenario.claims) for scenario in file.spec.scenarios}
        outcomes: dict[Pair, Outcome] = {}
        unreadable = 0
        for line in lines:
            try:
                outcome = msgspec.json.decode(line, type=Outcome)
            except UNREADABLE:  # a line cut short by a crash, say
                unreadable += 1
                continue
            match outcome.verdict:  # explained by the run's snapshot of its scenarios?
                case Verdict(claims=decided):
                    fits = len(decided) == claims.get(outcome.scenario)
                case Failed() | NoVerdict():
                    fits = outcome.scenario in claims
            if not fits:
                unreadable += 1
                continue
            # two processes resumed one run: the first line of an attempt counts
            outcomes.setdefault((outcome.scenario, outcome.attempt), outcome)
        return Run(
            folder.relative_to(self.directory),
            file.spec,
            file.status,
            tuple(outcomes.values()),
            unreadable,
            file.format,
        )
