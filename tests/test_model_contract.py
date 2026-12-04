"""The promises every `Model` keeps, checked on each implementation convy ships."""

import httpx2
import pytest

from convy.busy import Busy
from convy.fakes import FakeModel
from convy.http import JsonEndpoint
from convy.model import ChatCompletionsModel, Model, ModelFailure

CHAT = {"choices": [{"message": {"content": "hi"}}]}


def chat_completions(status: int = 200) -> ChatCompletionsModel:
    service = httpx2.MockTransport(lambda request: httpx2.Response(status, json=CHAT))
    return ChatCompletionsModel(
        JsonEndpoint("https://llm.test/chat/completions", transport=service), "gpt"
    )


MODELS = {
    "ChatCompletionsModel": chat_completions,
    "FakeModel": lambda: FakeModel("hi"),
}
FAILING = {
    "ChatCompletionsModel": lambda: chat_completions(status=401),
    "FakeModel": lambda: FakeModel(ModelFailure("down")),
}
BUSY = {
    "ChatCompletionsModel": lambda: chat_completions(status=429),
    "FakeModel": lambda: FakeModel(Busy("slow down", 1)),
}


@pytest.mark.parametrize("make", MODELS.values(), ids=MODELS)
async def test_reply_is_text_and_name_is_set(make):
    model: Model = make()
    assert await model.reply([{"role": "user", "content": "hello"}]) == "hi"
    assert model.name


@pytest.mark.parametrize("make", FAILING.values(), ids=FAILING)
async def test_failure_is_model_failure(make):
    with pytest.raises(ModelFailure):
        await make().reply([{"role": "user", "content": "hello"}])


@pytest.mark.parametrize("make", BUSY.values(), ids=BUSY)
async def test_a_busy_service_is_busy(make):
    """A reply the service refused because it is busy raises `Busy`, which convy waits on; one
    that waited as long as it may gives up with `Busy` too."""
    with pytest.raises(Busy):
        await make().reply([{"role": "user", "content": "hello"}])
