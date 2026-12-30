"""One gateway with Parcel Desk's jobs, as a container runs it. Its settings are in the environment.

uvicorn --factory parcel_desk.service:gateway_app
"""

from fastapi import FastAPI

from gateway.app import create_app
from gateway.settings import Settings
from parcel_desk.tasks import TASKS


def gateway_app() -> FastAPI:
    return create_app(Settings(), TASKS)  # type: ignore[call-arg]  # pydantic-settings fills them in
