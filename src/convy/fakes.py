"""Simple working stand-ins for convy's interfaces, for tests: yours and convy's own."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager

from msgspec import Struct

from convy.agent import Answer, Conversation, Message, Usage
from convy.busy import Busy
from convy.dialog import Claim, Transcript, UserFinished
from convy.model import ModelFailure
from convy.scenario import Outcome

type Step = str | Answer | BaseException


class FakeAgent:
    """An agent that answers from a list of steps.

    A step is a string, an `Answer`, or an exception to raise on that turn. After the last step the
    agent repeats it. Every conversation starts the list over. Each answer takes `delay` seconds.
    `opened` counts the conversations opened, `peak` the most that were open at once.
    """

    def __init__(self, *steps: Step, delay: float = 0):
        if not steps:
            raise ValueError("FakeAgent needs at least one step")
        self.steps = steps
        self.delay = delay
        self.opened = 0
        self.peak = 0
        self.open = 0

    @asynccontextmanager
    async def conversation(self) -> AsyncGenerator[Conversation, None]:
        self.opened += 1
        self.open += 1
        self.peak = max(self.peak, self.open)
        try:
            yield FakeConversation(self.steps, self.delay)
        finally:
            self.open -= 1


class FakeConversation:
    """A conversation of `FakeAgent`."""

    def __init__(self, steps: Sequence[Step], delay: float):
        self.steps = steps
        self.delay = delay
        self.turns = 0

    async def answer(self, message: Message) -> Answer:
        step = self.steps[min(self.turns, len(self.steps) - 1)]
        self.turns += 1
        await asyncio.sleep(self.delay)  # even at 0, other conversations get to run
        match step:
            case BaseException():
                raise step
            case str():
                return Answer(step)
            case Answer():
                return step


class Echo(Struct, frozen=True):
    """An agent that answers with the user's message; its tokens are the message's length."""

    @asynccontextmanager
    async def conversation(self) -> AsyncGenerator[Conversation, None]:
        yield EchoConversation()


class EchoConversation(Struct, frozen=True):
    """A conversation of `Echo`."""

    async def answer(self, message: Message) -> Answer:
        length = len(message.text)
        return Answer(message.text, Usage(input=length, output=length))


class FakeModel:
    """A model that replies from a list: a step is a string, or `ModelFailure` or `Busy` to raise.

    The list runs across all calls, and the last step repeats. Its `name` is `"fake"`. Each reply
    takes `delay` seconds; `peak` is the most replies that were under way at once.
    """

    name = "fake"

    def __init__(self, *steps: str | ModelFailure | Busy, delay: float = 0):
        if not steps:
            raise ValueError("FakeModel needs at least one step")
        self.steps = steps
        self.delay = delay
        self.calls: list[list[dict[str, str]]] = []
        self.peak = 0
        self.busy = 0

    async def reply(self, messages: list[dict[str, str]]) -> str:
        step = self.steps[min(len(self.calls), len(self.steps) - 1)]
        self.calls.append(list(messages))
        self.busy += 1
        self.peak = max(self.peak, self.busy)
        try:
            await asyncio.sleep(self.delay)  # even at 0, other calls get to run
        finally:
            self.busy -= 1
        match step:
            case ModelFailure() | Busy():
                raise step
            case str():
                return step


class FakeUser:
    """A user that answers from a list of messages, finishes or raises a listed exception.

    The list runs across all calls, and the last step repeats. Its `name` is `"fake"`. Each call
    takes `delay` seconds; `peak` is the most calls under way at once.
    """

    name = "fake"

    def __init__(
        self,
        *steps: str | Message | UserFinished | ModelFailure | Busy,
        delay: float = 0,
    ):
        if not steps:
            raise ValueError("FakeUser needs at least one step")
        self.steps = steps
        self.delay = delay
        self.calls: list[tuple[Transcript, str]] = []
        self.peak = 0
        self.busy = 0

    async def next(self, transcript: Transcript, instructions: str) -> Message | UserFinished:
        step = self.steps[min(len(self.calls), len(self.steps) - 1)]
        self.calls.append((transcript, instructions))
        self.busy += 1
        self.peak = max(self.peak, self.busy)
        try:
            await asyncio.sleep(self.delay)  # even at 0, other conversations get to run
        finally:
            self.busy -= 1
        match step:
            case ModelFailure() | Busy():
                raise step
            case str():
                return Message(step)
            case Message() | UserFinished():
                return step


class FakeJudge:
    """A judge that decides from a list: a step is the claims to return, or `ModelFailure` or `Busy`
    to raise.

    The list runs across all calls, and the last step repeats. Its `name` is `"fake"`. Each
    decision takes `delay` seconds; `peak` is the most decisions that were under way at once.
    """

    name = "fake"

    def __init__(
        self,
        *steps: tuple[Claim, ...] | ModelFailure | Busy,
        delay: float = 0,
    ):
        if not steps:
            raise ValueError("FakeJudge needs at least one step")
        self.steps = steps
        self.delay = delay
        self.calls: list[tuple[Transcript, tuple[str, ...]]] = []
        self.peak = 0
        self.busy = 0

    async def decide(self, transcript: Transcript, claims: tuple[str, ...]) -> tuple[Claim, ...]:
        step = self.steps[min(len(self.calls), len(self.steps) - 1)]
        self.calls.append((transcript, claims))
        self.busy += 1
        self.peak = max(self.peak, self.busy)
        try:
            await asyncio.sleep(self.delay)  # even at 0, other calls get to run
        finally:
            self.busy -= 1
        match step:
            case ModelFailure() | Busy():
                raise step
            case tuple():
                return step


class MemoryJournal:
    """A journal that keeps outcomes in memory, in `outcomes`."""

    def __init__(self) -> None:
        self.outcomes: list[Outcome] = []

    def record(self, outcome: Outcome) -> None:
        self.outcomes.append(outcome)
