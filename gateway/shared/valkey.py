"""Cached answers that several copies of the gateway share."""

import math

from valkey.asyncio import Valkey
from valkey.asyncio.retry import Retry
from valkey.backoff import NoBackoff


class ValkeyAnswers:
    """Valkey drops an answer when its time is up. What it does when it's full is set in compose.yaml."""

    def __init__(self, url: str, patience: float = 0.5):
        # Short waits and no second try: asking a model again beats waiting for a cache.
        self.client = Valkey.from_url(
            url,
            decode_responses=True,
            socket_timeout=patience,
            socket_connect_timeout=patience,
            retry=Retry(NoBackoff(), 0),
        )

    async def get(self, key: str) -> str | None:
        return await self.client.get(f"answer:{key}")

    async def put(self, key: str, answer: str, keep_seconds: float) -> None:
        await self.client.set(f"answer:{key}", answer, px=max(1, math.ceil(keep_seconds * 1000)))

    async def close(self) -> None:
        await self.client.aclose()
