"""The participants that play the user and judge the dialogue."""

from convy import ModelJudge, Participants, ChatCompletionsModel, ModelUser

from gateway import gateway

participants = Participants(
    user=ModelUser(ChatCompletionsModel(gateway, "gpt-4.1-mini")),
    judge=ModelJudge(ChatCompletionsModel(gateway, "gpt-4.1-mini")),
)
