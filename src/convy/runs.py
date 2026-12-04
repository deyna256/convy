"""Saved runs: their original specification, status and recorded attempts."""

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Literal

import msgspec
from msgspec import Struct

from convy.bench import AttemptKey, RunFile, RunSpec, Status
from convy.scenario import Outcome

UNREADABLE = (msgspec.DecodeError, OSError)  # ValidationError is a DecodeError


class RunFormat(Struct, frozen=True):
    """Check the format before decoding a specification with a different schema."""

    format: int

    def __post_init__(self) -> None:
        if self.format != 12:
            raise ValueError(f"unsupported run format {self.format}; expected 12; start a new run")


class Run(Struct, frozen=True):
    """A run's folder read back: where it is under the results directory, its specification and
    status, the outcomes it could read, how many lines it could not, and the format it was written
    in."""

    path: Path
    spec: RunSpec
    status: Status
    outcomes: tuple[Outcome, ...]
    unreadable: int = 0
    format: Literal[12] = 12

    def done(self) -> frozenset[AttemptKey]:
        """The attempts the run has recorded."""
        return frozenset(outcome.key() for outcome in self.outcomes)


class Runs(Struct, frozen=True):
    """Runs under `<id>/`, discovering old `<agent>/<id>/` folders for diagnostics too.
    Iteration skips unreadable headers and attempt lines; `broken` lists the runs with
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
        return sorted(
            {
                path.parent
                for pattern in ("*/run.json", "*/*/run.json")
                for path in self.directory.glob(pattern)
            }
        )

    def read(self, folder: Path) -> Run:
        raw = (folder / "run.json").read_bytes()
        msgspec.json.decode(raw, type=RunFormat)
        file = msgspec.json.decode(raw, type=RunFile)
        attempts = folder / "attempts.jsonl"
        lines = attempts.read_bytes().splitlines() if attempts.exists() else []
        outcomes: dict[AttemptKey, Outcome] = {}
        unreadable = 0
        for line in lines:
            try:
                outcome = msgspec.json.decode(line, type=Outcome)
            except UNREADABLE:  # a line cut short by a crash, say
                unreadable += 1
                continue
            if not file.spec.accepts(outcome):
                unreadable += 1
                continue
            # two processes resumed one run: the first line of an attempt counts
            outcomes.setdefault(outcome.key(), outcome)
        return Run(
            folder.relative_to(self.directory),
            file.spec,
            file.status,
            tuple(outcomes.values()),
            unreadable,
            file.format,
        )
