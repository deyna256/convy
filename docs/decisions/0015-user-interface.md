# 15. Let projects replace the simulated user

**Status:** Accepted

## Context

`Models.user` currently accepts a chat `Model`. `Scenario` wraps it in convy's own
`SimulatedUser`, which fixes the role-playing prompt, opening message, OpenAI chat-message history
and `###STOP###` marker. A project can replace the agent and judge, but cannot supply a scripted
user, replay a recorded dialogue, change the user policy or use a simulator with another API.

Issue [#19](https://github.com/deyna256/convy/issues/19) requires a replaceable simulated user,
unchanged behavior from the built-in implementation, fakes that do not depend on the stop marker,
and user failures that leave an attempt without a verdict instead of blaming the agent.

The replaceable judge in [decision 6](0006-judge-interface.md) is the precedent: a small contract,
a built-in implementation, a working fake, boundary validation and a contract test. The user needs
one new contract, not a family of public decorators.

## Decision

### One public contract

Add a public `User` protocol:

```python
class User(Protocol):
    @property
    def name(self) -> str: ...

    async def next(self, transcript: Transcript, instructions: str) -> Message | UserFinished: ...
```

This is a `typing.Protocol`: it describes the required methods for type checking and documentation.
Custom classes satisfy it without inheritance, registration or a runtime wrapper.

`instructions` is the scenario's `user` text. A user determines the next visible message from these
instructions and the current transcript. It does not receive the judge's claims, an attempt number,
a conversation lifecycle or scenario-specific framework hooks.

`name` identifies the user's behavior in the existing run specification. It must change when a
change could alter the dialogue, including a change to a script or replay source.

Add `UserFinished` as a public immutable record with no fields. It means that the simulated user has
nothing more to say. The existing public `Finished` continues to mean a finished run. Returning
`None`, an empty string or the stop marker is not the custom user contract.

`Models.user` becomes `User`. `User`, `SimulatedUser` and `UserFinished` join `convy.__all__`;
`FakeUser` is available from `convy.fakes`, like the other fakes.

### The built-in user keeps its behavior

`SimulatedUser` becomes the built-in `User` implementation and takes only `model` when constructed.
The scenario instructions move from its constructor to `next`. Its `name` delegates to the model's
name.

Its prompt, opening message and chat history stay unchanged: user messages remain `assistant`
messages and agent answers remain `user` messages in that history. It continues to strip model
output, treat `###STOP###` occurring anywhere in that output as the end of the dialogue, return a
nonempty `Message` otherwise, and fail on an empty reply. The current substring check is preserved,
not replaced with an exact-match rule.

A project configures it explicitly:

```python
models = Models(
    user=SimulatedUser(OpenAiModel(gateway, "gpt-4.1-mini")),
    judge=ChatJudge(OpenAiModel(gateway, "gpt-4.1-mini")),
)
```

Project loading checks that `user` has a nonempty string `name` and a callable `next`. An invalid
object is rejected with an error that names `models.py` and shows `user=SimulatedUser(model)` as the
built-in example. There is no adapter for the old `Model` field.

### Orchestration and failures stay outside the contract

`Bench` gives the user its own `Places`, using the existing `user` concurrency and
requests-per-minute settings. Each call to `User.next` is one user request, with the existing
pacing and concurrency adaptation. Retry adapters remain internal orchestration.

Before every call, `Scenario` passes `transcript.without_steps()`, so no user implementation
receives agent thoughts or calls. Turn durations and reported usage remain available, as they are
for a custom judge.

The boundary handles the result as follows:

- `UserFinished()` ends the dialogue with the existing stop reason `user_stop`.
- A valid `Message` has non-whitespace text and survives the journal's JSON round trip. Its text is
  sent to the agent as returned; custom messages are not stripped.
- Invalid results and unexpected exceptions become `ModelFailure`. An exception message includes
  the user's name and the original exception type and message; secrets remain the implementation's
  responsibility, as they are for custom judges.
- `ModelFailure` remains an evaluation-model failure. `Busy` bypasses this conversion so `Places`
  can retry it; only a `Busy` that remains after retry exhaustion becomes `ModelFailure`.

A user failure produces `NoVerdict` with stop reason `model_failure`, skips the judge and excludes
the attempt from the pass rate. Agent errors, agent-busy outcomes, exit codes and scoring rules stay
unchanged. Dialogue and model-input behavior remain compatible with the old built-in user.

### A fake speaks the public contract

Add `FakeUser` with the same step sequencing, repeat-last behavior, optional delay and concurrency
observation as `FakeModel`. A step is a string, `Message`, `UserFinished`, `ModelFailure` or `Busy`;
a string becomes a `Message`. Calls record the transcript and instructions through the public
contract.

```python
user = FakeUser("Hello!", "Thank you!", UserFinished())
```

`FakeUser` finishes with `UserFinished()` and never interprets `###STOP###`. Only model fakes used
by focused `SimulatedUser` compatibility tests need the marker.

### Data and documentation

The existing journal and export fields already hold the configured user's `name`, so this change
needs no new run or outcome fields.

Update the affected template, shop example, `docs/python.md`, ARCHITECTURE and CONTRIBUTING. Add
`docs/users.md` for the contract, scripted users, replay, stopping, failures, `Busy`, naming and
concurrent-attempt state, and link it from README's documentation table. Add one `19.added.md`
changelog fragment covering custom users and the `SimulatedUser(model)` configuration.

## Alternatives and consequences

- **Expose only prompt, opening and stop settings.** This cannot provide scripted users,
  real-dialogue replay or non-chat simulators, so it does not solve the issue.
- **Give each user an async conversation lifecycle.** This would support stateful remote simulators,
  but adds session setup, cleanup and another contract before a concrete requirement exists.
- **Use `None`, a string sentinel or the run's `Finished`.** These would weaken the domain result or
  confuse two different lifecycle events. `UserFinished` keeps the change local.

Custom users are shared across scenarios and attempts, just as the current user model is. Mutable
per-dialogue state in one shared user can mix concurrent conversations; implementations should
derive dialogue state from the supplied transcript. External replay files still need an appropriate
`name`, because convy does not fingerprint their content.

## Acceptance checks

- A `User` contract test applies to `SimulatedUser`, `FakeUser` and internal shipped adapters: a
  nonempty name, valid next results, `ModelFailure` on failure and `Busy` preservation where
  applicable.
- Focused tests prove unchanged built-in model input and dialogue behavior, including the opening,
  role order, prompt, substring stop rule, stripping, empty replies and hidden answer steps.
- A scripted custom user and a replay user work through `Scenario` and `Bench`. Independent
  concurrent attempts using transcript-derived scripts produce the same intended messages.
- Custom user exceptions, invalid result types, empty messages and invalid Unicode produce
  `NoVerdict`, not `Failed`, with stop reason `model_failure`; the judge is not called and the
  attempt is excluded from the pass rate.
- A custom user's `Busy` is retried, and exhaustion produces `NoVerdict`. Existing user concurrency
  and per-minute tests exercise `User` rather than the old `Model` interface.
- Project loading accepts a duck-typed custom user, rejects invalid user objects with the built-in
  example in the error, and records the custom name in the run. A changed name prevents resume.
- The executable Python documentation uses `FakeUser` without the stop marker. Template and demo
  configurations use `SimulatedUser` explicitly.
