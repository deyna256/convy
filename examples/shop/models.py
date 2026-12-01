"""The models that play the user and judge the dialogue."""

from convy import ChatJudge, Models, OpenAiModel, SimulatedUser

from gateway import MODEL, gateway

models = Models(
    user=SimulatedUser(OpenAiModel(gateway, MODEL)),
    judge=ChatJudge(OpenAiModel(gateway, MODEL)),
)
