"""Server-side identities and the scoped data shown on a driver's screen."""

from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, Field

from apps.api.schemas import Confidence, DriverCommand, Position, RunStatus, VehicleState

SESSION_COOKIE = "akzhar_session"
SESSION_SECONDS = 12 * 60 * 60
DRIVER_BUSES = {"driver-01": "bus-01", "driver-02": "bus-02"}
PASSWORD_SETTINGS = {
    "dispatcher": "AKZHAR_DISPATCHER_PASSWORD",
    "driver-01": "AKZHAR_DRIVER_01_PASSWORD",
    "driver-02": "AKZHAR_DRIVER_02_PASSWORD",
}


def token_hash(token: str) -> str:
    return sha256(token.encode()).hexdigest()


class Credentials(BaseModel):
    username: str = Field(max_length=32)
    password: str = Field(max_length=256)


class Identity(BaseModel):
    username: str
    role: Literal["dispatcher", "driver"]


def identity(username: str) -> Identity:
    return Identity(username=username, role="driver" if username in DRIVER_BUSES else "dispatcher")


class AssignmentRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=80)


class PeerPosition(BaseModel):
    vehicle_id: str
    position: Position
    position_quality: Confidence


class DriverView(BaseModel):
    vehicle_id: str
    run_id: str | None = None
    status: RunStatus | None = None
    route_id: str | None = None
    vehicle: VehicleState | None = None
    peers: list[PeerPosition] = Field(default_factory=list)
    commands: list[DriverCommand] = Field(default_factory=list)
