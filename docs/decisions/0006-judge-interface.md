# 6. Let projects supply their own judge

**Status:** Accepted

## Context

Projects need to choose how claims are evaluated, including chat models and deterministic checks.
A decision needs a reason so a reader can understand why the attempt passed or failed.

## Decision

A judge has a `name` and an async `decide(transcript, claims)` method. It returns one `Claim`
per claim text, with a yes/no decision and an optional reason. The built-in `ChatJudge(model)`
asks a chat model to evaluate the dialogue. convy [removes answer steps](0010-answer-steps.md)
before calling any judge.

Scoring uses the returned decisions directly. A custom judge applies any service-specific
acceptance rule before returning them. The journal preserves decisions and reasons.
A judge that fails or returns invalid decisions leaves the attempt without a verdict.
See [attempt scoring](0012-claim-scoring.md).

## Alternatives and consequences

- A universal confidence threshold requires calibration specific to each judge. Its absence
  was accepted even with a positive threshold, and the built-in judge did not supply it.
  Removing this policy keeps decisions explainable as yes/no claims with reasons.
- An integration with a particular scoring service would tie all projects to one method.
  The judge interface lets each project choose and test its own.

Removing `trust`, `Confidence`, `NoConfidence` and `Claim.confidence` changes the public API and
export columns. Format 10 prevents earlier confidence-based runs from being silently rescored.
See [run compatibility](0005-runs.md).
