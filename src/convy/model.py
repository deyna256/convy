"""The models convy itself uses: the simulated user's and the judge's."""

from typing import TYPE_CHECKING, Annotated, Protocol

import msgspec
from msgspec import Meta, Struct

from convy.http import HttpFailure, JsonEndpoint

if TYPE_CHECKING:  # dialog.py imports this module
    from convy.dialog import Judge, User


class ModelFailure(Exception):
    """One of convy's models failed, not the agent."""


class Model(Protocol):
    """A chat model. `messages` use the OpenAI Chat Completions format."""

    @property
    def name(self) -> str:
        """The model's name, written to journals instead of the model itself."""
        ...

    async def reply(self, messages: list[dict[str, str]]) -> str:
        """Reply to the messages, or raise `ModelFailure`."""
        ...


class ChatMessage(Struct, frozen=True):
    content: str


class Choice(Struct, frozen=True):
    message: ChatMessage


class Completion(Struct, frozen=True):
    """The part of an OpenAI chat completion convy reads."""

    choices: Annotated[tuple[Choice, ...], Meta(min_length=1)]


class ChatCompletionsModel(Struct, frozen=True):
    """A model behind an OpenAI Chat Completions API; `endpoint` points to `…/chat/completions`."""

    endpoint: JsonEndpoint
    name: str

    async def reply(self, messages: list[dict[str, str]]) -> str:
        try:
            data = await self.endpoint.post({"model": self.name, "messages": messages})
        except HttpFailure as failure:
            raise ModelFailure(f"{self.name}: {failure}") from failure
        try:
            text = msgspec.convert(data, Completion).choices[0].message.content
        except msgspec.ValidationError as error:
            raise ModelFailure(
                f"{self.name}: the reply is not a chat completion: {error}"
            ) from None
        try:
            text.encode()  # a lone surrogate, half an emoji, would break the journal
        except UnicodeEncodeError:
            raise ModelFailure(f"{self.name}: the reply is not valid Unicode") from None
        return text


class Participants(Struct, frozen=True):
    """The simulated user and the judge."""

    user: "User"
    judge: "Judge"
