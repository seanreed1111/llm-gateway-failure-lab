"""Run the gateway and the stand-in together, to try them by hand.

GATEWAY_LAB_STEP=10 uv run python -m drills.serve
"""

import asyncio

import uvicorn

from drills.lab import lab_settings
from gateway.app import create_app
from parcel_desk.tasks import TASKS
from standin.server import Standin, running


async def main() -> None:
    async with running(Standin()) as url:
        settings = lab_settings(url, None)
        print(f"step {settings.lab_step}, gateway on http://127.0.0.1:8000, stand-in on {url}")
        app = create_app(settings, TASKS)
        await uvicorn.Server(uvicorn.Config(app, port=8000, log_level="warning")).serve()


if __name__ == "__main__":
    asyncio.run(main())
