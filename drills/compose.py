"""Starts, breaks and removes the containers in compose.yaml, for the drill and the tests that need them."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).parent.parent
SHARED = ("compose.yaml", "compose.drill.yaml")
SEPARATE = ("compose.yaml", "compose.separate-stores.yaml", "compose.drill.yaml")


class ComposeFailed(Exception):
    """Docker's own words are the message."""


class Containers:
    """A project of its own, so it never touches containers that someone started by hand."""

    def __init__(self, name: str):
        self.name = name
        self.files = SHARED

    async def compose(self, *words: str) -> str:
        files = [part for file in self.files for part in ("-f", file)]
        process = await asyncio.create_subprocess_exec(
            "docker",
            "compose",
            "-p",
            self.name,
            *files,
            *words,
            cwd=ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await process.communicate()
        if process.returncode:
            raise ComposeFailed(f"docker compose {' '.join(words)}\n{err.decode()}")
        return out.decode()

    async def up(self, *services: str, files: tuple[str, ...] = SHARED) -> None:
        """Return once every service says that it's healthy."""
        self.files = files
        await self.compose("up", "--build", "--detach", "--wait", "--wait-timeout", "180", *services)

    async def back_up(self, service: str) -> None:
        """Start one service again and leave the others alone."""
        await self.compose("up", "--no-deps", "--no-recreate", "--detach", "--wait", service)

    async def kill(self, service: str) -> None:
        """As a crash would: no goodbye, no cleaning up."""
        await self.compose("kill", service)

    async def address(self, service: str, port: int) -> str:
        """Where to reach a service from this machine, such as 127.0.0.1:49153."""
        return (await self.compose("port", service, str(port))).strip()

    async def what_happened(self) -> str:
        """For someone who has to find out why something went wrong, when the containers are gone."""
        looks = (("version",), ("ps", "--all"), ("logs", "--no-color", "--tail", "40"))
        return "\n".join([await self.compose(*look) for look in looks])

    async def down(self) -> None:
        await self.compose("down", "--volumes", "--timeout", "1")


@asynccontextmanager
async def containers(name: str) -> AsyncIterator[Containers]:
    ours = Containers(name)
    await ours.down()  # whatever an interrupted run left behind
    try:
        yield ours
    except Exception:
        print(await ours.what_happened())
        raise
    finally:
        await ours.down()
