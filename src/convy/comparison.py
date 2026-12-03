"""The command-line check for pass-rate regressions between two runs."""

from math import comb
from typing import Literal

from msgspec import Struct

from convy.bench import Finished
from convy.dialog import Failed, Verdict
from convy.runs import Run
from convy.scenario import Scenario


class Tally(Struct, frozen=True):
    """How many counted attempts of a scenario passed."""

    held: int
    judged: int


class Tallies(Struct, frozen=True):
    """The counted results shared by the two built-in CLI checks."""

    run: Run

    def scenarios(self) -> dict[Scenario, Tally]:
        """Judged attempts by the full scenario definition, so edits cannot supply evidence."""
        spec = self.run.spec
        scenarios = {s.id: s for s in spec.scenarios}
        judged: dict[Scenario, list[bool]] = {s: [] for s in spec.scenarios}
        for outcome in self.run.outcomes:
            scenario = scenarios[outcome.scenario]
            match outcome.verdict:
                case Verdict() as verdict:
                    judged[scenario].append(
                        scenario.score(verdict, spec.trust, spec.claim_threshold).passed
                    )
                case Failed():
                    judged[scenario].append(False)
        return {s: Tally(sum(passed), len(passed)) for s, passed in judged.items()}


class Evidence(Struct, frozen=True):
    """What the scenarios both runs played unchanged say about a change: each scenario's tally
    before and after."""

    scenarios: tuple[tuple[Tally, Tally], ...]

    def shows(self) -> Literal["better", "worse"] | None:
        """The change the evidence shows: where the passes moved against what chance expects;
        None when `chance()` is 5% or more."""
        if self.chance() >= 0.05:
            return None
        return "better" if self.seen() > self.expected() else "worse"

    def chance(self) -> float:
        """How often chance alone — the same agent on the same scenarios — gives a result as
        unlikely as this one or more: the exact two-sided test over the scenarios' attempts."""
        totals = self.totals()
        limit = totals[self.seen()] * (1 + 1e-7)  # floats that should be equal, as R allows
        return min(1.0, sum(p for p in totals.values() if p <= limit))

    def totals(self) -> dict[int, float]:
        """How the after run's passes add up over the scenarios, if nothing changed."""
        # ponytail: the work grows with scenarios times attempts (200 scenarios of 50 attempts
        # take up to ~18 s); use the CMH chi-square past that size
        totals = {0: 1.0}
        for before, after in self.scenarios:
            law = self.law(before, after)
            sums: dict[int, float] = {}
            for total, p in totals.items():
                for passes, q in law.items():
                    sums[total + passes] = sums.get(total + passes, 0.0) + p * q
            totals = sums
        return totals

    def law(self, before: Tally, after: Tally) -> dict[int, float]:
        """How the after run's passes of one scenario fall if nothing changed: drawn from the
        scenario's attempts and passes, a hypergeometric law."""
        attempts, passes = before.judged + after.judged, before.held + after.held
        drawn = after.judged
        ways = comb(attempts, drawn)
        return {
            x: comb(passes, x) * comb(attempts - passes, drawn - x) / ways
            for x in range(max(0, drawn - (attempts - passes)), min(passes, drawn) + 1)
        }

    def seen(self) -> int:
        return sum(after.held for _, after in self.scenarios)

    def expected(self) -> float:
        return sum(
            after.judged * (before.held + after.held) / (before.judged + after.judged)
            for before, after in self.scenarios
        )


class Comparison(Struct, frozen=True):
    """The pass-rate regression check on two runs."""

    before: Run
    after: Run

    def check(self) -> tuple[str, bool]:
        """The terminal summary and whether the CI check fails."""
        was, now = self.before.spec, self.after.spec
        if was.trust != now.trust or was.claim_threshold != now.claim_threshold:
            return "Quality not compared: different trust or claim threshold.", True
        if not isinstance(self.before.status, Finished) or not isinstance(
            self.after.status, Finished
        ):
            return "both runs must be finished to check for regression", True

        before, after = Tallies(self.before).scenarios(), Tallies(self.after).scenarios()
        common = sorted(before.keys() & after.keys(), key=lambda scenario: scenario.id)
        pairs = {
            s.id: (before[s], after[s]) for s in common if before[s].judged and after[s].judged
        }
        if not pairs:
            return "no scenario can be compared", True

        # The displayed rates use all judged attempts. Only unchanged scenarios supply evidence.
        old = sum(t.held for t in before.values()) / sum(t.judged for t in before.values())
        new = sum(t.held for t in after.values()) / sum(t.judged for t in after.values())
        points = round((new - old) * 100, 6)
        verdict = "same"
        if points:
            direction = "better" if points > 0 else "worse"
            verdict = (
                direction
                if Evidence(tuple(pairs.values())).shows() == direction
                else "may be chance"
            )
        text = f"pass rate {old:.0%} → {new:.0%}: {verdict}"
        lower = [id for id, (a, b) in pairs.items() if b.held / b.judged < a.held / a.judged]
        if lower:
            text += f"\nlower pass rate: {', '.join(lower)}"
        return text, verdict == "worse"
