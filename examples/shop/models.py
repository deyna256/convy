"""The participants that play the user and judge the dialogue."""

from convy import ModelJudge, Participants, ChatCompletionsModel, ModelUser

from gateway import MODEL, gateway

participants = Participants(
    user=ModelUser(ChatCompletionsModel(gateway, MODEL)),
    judge=ModelJudge(ChatCompletionsModel(gateway, MODEL)),
)
