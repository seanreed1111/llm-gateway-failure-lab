import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass

import pytest

from drills.compose import Containers
from drills.lab import Lab, open_lab
from drills.two_copies import TwoCopies, seen_from_outside
from gateway.shared.postgres import Postgres, PostgresLedger


@pytest.fixture
async def lab() -> AsyncIterator[Lab]:
    async with open_lab() as opened:
        yield opened


@dataclass
class Running:
    """The containers. A port can change when a service starts again, so ask for it each time."""

    ours: Containers

    async def postgres_url(self) -> str:
        return (
            f"postgresql://gateway:gateway-FAKEFAKEFAKE@{await self.ours.address('postgres', 5432)}/gateway"
        )

    async def valkey_url(self) -> str:
        return f"valkey://{await self.ours.address('valkey', 6379)}/0"

    async def spent_today(self, shop: str) -> int:
        postgres = Postgres(await self.postgres_url())
        try:
            return await PostgresLedger(postgres, 60).spent_today(shop)
        finally:
            await postgres.close()

    def system(self) -> AbstractAsyncContextManager[TwoCopies]:
        return seen_from_outside(self.ours)


@pytest.fixture(scope="session")
def running_containers(request: pytest.FixtureRequest) -> Iterator[Running]:
    ours = Containers("gateway-lab-tests")
    asyncio.run(ours.down())
    try:
        asyncio.run(ours.up())
        yield Running(ours)
        if request.session.testsfailed:
            print(asyncio.run(ours.what_happened()))
    finally:
        asyncio.run(ours.down())
