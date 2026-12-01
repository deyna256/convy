"""The promises every `User` keeps, checked on each implementation convy ships."""

import pytest

from convy.agent import Message
from convy.busy import Busy, Patience, Places
from convy.dialog import PatientUser, SimulatedUser, Transcript, User, UserFinished
from convy.fakes import FakeModel, FakeUser
from convy.model import ModelFailure

USERS = {
    "SimulatedUser": lambda: SimulatedUser(FakeModel("hi")),
    "FakeUser": lambda: FakeUser("hi"),
    "PatientUser": lambda: PatientUser(FakeUser("hi"), Places(1, Patience())),
}
FAILING = {
    "SimulatedUser": lambda: SimulatedUser(FakeModel(ModelFailure("down"))),
    "FakeUser": lambda: FakeUser(ModelFailure("down")),
    "PatientUser": lambda: PatientUser(FakeUser(ModelFailure("down")), Places(1, Patience())),
}
BUSY = {
    "SimulatedUser": lambda: SimulatedUser(FakeModel(Busy("slow down"))),
    "FakeUser": lambda: FakeUser(Busy("slow down")),
    "PatientUser": lambda: PatientUser(FakeUser(Busy("slow down")), Places(1, Patience(seconds=0))),
}


@pytest.mark.parametrize("make", USERS.values(), ids=USERS)
async def test_next_is_a_message_and_name_is_set(make):
    user: User = make()
    assert await user.next(Transcript(), "Say hi") == Message("hi")
    assert user.name


FINISHING = {
    "SimulatedUser": lambda: SimulatedUser(FakeModel("###STOP###")),
    "FakeUser": lambda: FakeUser(UserFinished()),
    "PatientUser": lambda: PatientUser(FakeUser(UserFinished()), Places(1, Patience())),
}


@pytest.mark.parametrize("make", FINISHING.values(), ids=FINISHING)
async def test_a_user_can_finish(make):
    assert await make().next(Transcript(), "Say hi") == UserFinished()


@pytest.mark.parametrize("make", FAILING.values(), ids=FAILING)
async def test_failure_is_model_failure(make):
    with pytest.raises(ModelFailure):
        await make().next(Transcript(), "Say hi")


@pytest.mark.parametrize("make", BUSY.values(), ids=BUSY)
async def test_a_busy_service_is_busy(make):
    """A request the service refused because it is busy stays `Busy` for convy to retry."""
    with pytest.raises(Busy):
        await make().next(Transcript(), "Say hi")
