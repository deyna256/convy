"""Print the first attempt with a failed claim, directly from its saved run."""

import argparse
from pathlib import Path

from convy import Reason, Runs, Verdict

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("run", help="the saved run ID or its unique suffix")
args = parser.parse_args()
run = Runs(Path("results")).run(args.run)
scenarios = {scenario.id: scenario for scenario in run.spec.scenarios}

for attempt in run.outcomes:
    match attempt.verdict:
        case Verdict(claims=claims) if any(not claim.passed for claim in claims):
            print(f"{attempt.agent}: {attempt.scenario} #{attempt.attempt}")
            print(attempt.transcript.as_text())
            for requirement, claim in zip(scenarios[attempt.scenario].claims, claims, strict=True):
                if not claim.passed:
                    print("Failed:", requirement.text)
                    match claim.reason:
                        case Reason(text=reason):
                            print("Reason:", reason)
            break
else:
    print("No failed claims in the recorded attempts.")
