import asyncio
import math
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import msgspec
import pytest

from convy import Requirement
from convy.agent import (
    AgentFailure,
    Answer,
    Call,
    Conversation,
    Message,
    NotReported,
    NoUsage,
    QueuedAgent,
    Thought,
    TimeLimited,
    Usage,
)
from convy.busy import Busy, Patience, Places
from convy.dialog import ModelJudge
from convy.fakes import Echo, EchoConversation, FakeAgent, FakeModel, FakeUser
from convy.model import Participants
from convy.scenario import Scenario


class Slow:
    """An agent whose conversation takes `opening` seconds to open and `closing` to close."""

    def __init__(self, opening: float, closing: float):
        self.opening = opening
        self.closing = closing

    @asynccontextmanager
    async def conversation(self) -> AsyncGenerator[Conversation, None]:
        await asyncio.sleep(self.opening)
        try:
            yield EchoConversation()
        finally:
            await asyncio.sleep(self.closing)


SLOW = [Slow(opening=1, closing=0), Slow(opening=0, closing=1)]


@pytest.mark.parametrize("agent", SLOW)
async def test_time_limited_fails_a_slow_opening_or_closing(agent: Slow):
    with pytest.raises(AgentFailure, match=r"did not open or close in 0\.05 s"):
        async with TimeLimited(agent, 0.05).conversation() as conversation:
            await conversation.answer(Message("hello"))


@pytest.mark.parametrize("agent", SLOW)
async def test_a_slow_opening_or_closing_fails_the_attempt(agent: Slow):
    scenario = Scenario("greet", 1, "Say hi.", (Requirement("greets"),))
    participants = Participants(
        user=FakeUser("hi"), judge=ModelJudge(FakeModel('{"claims": [{"pass": true}]}'))
    )
    outcome = await scenario.outcome(
        TimeLimited(agent, 0.05), participants, attempt=1, places=Places(1, Patience()), name="bot"
    )
    assert outcome.stop == "agent_failure"


async def test_time_limited_gives_turns_their_own_limit():
    agent = Slow(opening=0.03, closing=0.03)
    async with TimeLimited(agent, 0.05).conversation() as conversation:
        await asyncio.sleep(0.1)  # time between turns is not limited
        assert await conversation.answer(Message("hi")) == Answer("hi", Usage(2, 2))


async def test_time_limited_passes_an_error_of_the_body():
    with pytest.raises(KeyError, match="mine"):
        async with TimeLimited(Echo(), 5).conversation():
            raise KeyError("mine")


async def test_time_limited_fails_a_slow_turn():
    async with TimeLimited(FakeAgent("late", delay=1), 0.05).conversation() as conversation:
        with pytest.raises(AgentFailure, match=r"no answer in 0\.05 s"):
            await conversation.answer(Message("hello"))


async def test_time_limited_passes_a_timeout_of_the_agent_itself():
    async with TimeLimited(FakeAgent(TimeoutError("inner")), 5).conversation() as conversation:
        with pytest.raises(TimeoutError, match="inner"):
            await conversation.answer(Message("hello"))


async def test_answer_without_usage_has_no_usage():
    assert Answer("hi").usage == NoUsage()


async def test_echo_answers_with_the_message_and_its_length():
    async with Echo().conversation() as conversation:
        assert await conversation.answer(Message("hello")) == Answer("hello", Usage(5, 5))


async def test_fake_agent_repeats_its_last_step_and_starts_over_per_conversation():
    agent = FakeAgent("one", "two")
    async with agent.conversation() as conversation:
        texts = [(await conversation.answer(Message("?"))).text for _ in range(3)]
    async with agent.conversation() as conversation:
        texts.append((await conversation.answer(Message("?"))).text)
    assert texts == ["one", "two", "two", "one"]
    assert agent.opened == 2


def test_fake_agent_needs_a_step():
    with pytest.raises(ValueError, match="at least one step"):
        FakeAgent()


@pytest.mark.parametrize("thinking", [-1, 31])
def test_thinking_tokens_are_part_of_the_output(thinking: int):
    with pytest.raises(ValueError, match="thinking tokens must be from 0 to the output's 30"):
        Usage(10, 30, thinking)


@pytest.mark.parametrize(
    ("counts", "error"),
    [
        ({"input": -1, "output": 5}, "input tokens cannot be below 0, got -1"),
        ({"input": 5, "output": -1}, "output tokens cannot be below 0, got -1"),
        (
            {"input": 5, "output": 5, "cache_read": -1},
            "cache_read tokens cannot be below 0, got -1",
        ),
        ({"input": 5, "output": 5, "cache_write": -1}, "cache_write tokens cannot be below 0"),
        (
            {"input": 10, "output": 5, "cache_read": 8, "cache_write": 3},
            "8 read from the cache and 3 written to it are more than the input's 10",
        ),
    ],
)
def test_usage_refuses_counts_it_cannot_hold(counts: dict, error: str):
    with pytest.raises(ValueError, match=re.escape(error)):
        Usage(**counts)


def test_usage_takes_thinking_equal_to_output():
    assert Usage(10, 5, 5) == Usage(10, 5, thinking=5)


def test_usage_takes_cached_tokens_equal_to_input():
    usage = Usage(10, 5, cache_read=4, cache_write=6)
    assert (usage.cache_read, usage.cache_write) == (4, 6)


def test_a_count_not_reported_is_none_spent_for_the_checks():
    assert Usage(5, 5, cache_read=5).cache_write == NotReported()
    assert Usage(0, 0).thinking == NotReported()


@pytest.mark.parametrize(
    ("counts", "name"),
    [
        ({"thinking": None}, "thinking"),
        ({"cache_read": 3.0}, "cache_read"),
        ({"cache_write": "2"}, "cache_write"),
    ],
)
def test_usage_refuses_a_count_that_is_neither_a_number_nor_not_reported(counts: dict, name: str):
    with pytest.raises(ValueError, match=f"{name} tokens: give a count or NotReported"):
        Usage(10, 5, **counts)


WHEN = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("text", ["", "  "])
def test_a_thought_needs_text(text: str):
    with pytest.raises(ValueError, match="a thought needs text"):
        Thought(text)


@pytest.mark.parametrize("name", ["", "  "])
def test_a_call_needs_a_name(name: str):
    with pytest.raises(ValueError, match="a call needs a name"):
        Call(kind="tool", name=name, started=WHEN, seconds=1)


@pytest.mark.parametrize("seconds", [-1, math.nan, math.inf])
def test_a_call_lasts_0_seconds_or_more(seconds: float):
    with pytest.raises(
        ValueError, match="call 'search': seconds must be a finite number, 0 or more"
    ):
        Call(kind="tool", name="search", started=WHEN, seconds=seconds)


def test_a_call_starts_at_a_time_with_a_zone():
    with pytest.raises(ValueError, match="call 'search': started needs a time zone"):
        Call(kind="tool", name="search", started=datetime(2026, 10, 20, 12, 0), seconds=1)


async def test_an_agent_busy_when_a_conversation_opens_gets_fewer_conversations():
    class Full:
        def conversation(self):
            raise Busy("no free session")

    places = Places(4, Patience())
    with pytest.raises(Busy):
        async with QueuedAgent(Full(), places).conversation():
            pass
    assert places.allowed == 2
    assert places.taken == 0


def test_a_stored_call_requires_an_explicit_kind():
    written = msgspec.to_builtins(Call(kind="tool", name="search", started=WHEN, seconds=1))
    del written["kind"]
    with pytest.raises(msgspec.ValidationError, match="missing required field `kind`"):
        msgspec.json.decode(msgspec.json.encode(written), type=Call)


@pytest.mark.parametrize("text", ["", "payload", NotReported()])
def test_call_text_round_trips_without_wrappers(text: str | NotReported):
    call = Call(kind="tool", name="search", started=WHEN, seconds=0, sent=text, received=text)
    stored = msgspec.json.decode(msgspec.json.encode(call), type=Call)
    assert stored.sent == stored.received == text


@pytest.mark.parametrize("text", [None, 42, {"type": "reported", "text": "old"}])
def test_stored_call_text_rejects_non_strings_and_old_wrappers(text):
    written = msgspec.to_builtins(Call(kind="tool", name="search", started=WHEN, seconds=0))
    written["sent"] = text
    with pytest.raises(msgspec.ValidationError):
        msgspec.json.decode(msgspec.json.encode(written), type=Call)
