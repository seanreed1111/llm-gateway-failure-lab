"""Puts the layers in order. The order is the architecture."""

import uuid
from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any

from gateway.attempt import OneAttempt
from gateway.layers.budget import Budget, FairShare
from gateway.layers.cache import Cache
from gateway.layers.checks import Check
from gateway.layers.fallback import Breaker, Fallback
from gateway.layers.guard import Guard
from gateway.layers.record import Record
from gateway.layers.retries import Retries
from gateway.layers.routing import Route
from gateway.layers.time_limits import Deadline
from gateway.settings import BACKUP_FOR, CHEAP, STRONG, Settings
from gateway.stores import Stores, stores_for
from gateway.types import Answer, Call, Layer, Next, Provider, Task, Trace


def chain(layers: Sequence[Layer], innermost: Next) -> Next:
    """Wrap from the inside out, so layers[0] sees the ask first and the answer last."""
    following = innermost
    for layer in reversed(layers):
        following = partial(layer, next=following)
    return following


def build_layers(settings: Settings, stores: Stores, step: int) -> list[Layer]:
    """(step that adds it, layer), listed from the outside in."""
    route = [CHEAP, STRONG] if step >= 9 else [STRONG]
    everything: list[tuple[int, Layer]] = [
        (2, Record(logs_content=settings.logs_content)),
        (3, Deadline(settings.time_limits.total)),
        (8, Cache(stores.answers, settings.cache_seconds, route)),
        (6, FairShare(stores.places)),
        (9, Route(route)),
        (7, Check()),
        (10, Guard()),
        (5, Fallback(BACKUP_FOR)),
        (4, Retries(settings.retry)),
        (6, Budget(stores.ledger, settings.daily_budget_usd)),
        (5, Breaker(settings.breaker)),
    ]
    return [layer for added_in, layer in everything if added_in <= step]


class Gateway:
    def __init__(self, settings: Settings, providers: Mapping[str, Provider], tasks: Mapping[str, Task]):
        self.tasks = tasks
        self.providers = providers
        self.stores = stores_for(settings)
        self.layers = build_layers(settings, self.stores, settings.lab_step)
        limits = settings.time_limits if settings.lab_step >= 3 else None
        self.innermost = OneAttempt(providers, limits)
        self.run = chain(self.layers, self.innermost)

    async def close(self) -> None:
        for provider in self.providers.values():
            await provider.close()
        for layer in self.layers:
            if isinstance(layer, Budget):
                await layer.close()
        await self.stores.close()

    async def ask(
        self,
        tenant: str,
        task: str,
        message: str,
        facts: dict[str, Any] | None = None,
        trace: Trace | None = None,
    ) -> Answer:
        return await self.run(
            Call(
                request_id=uuid.uuid4().hex[:12],
                tenant=tenant,
                task=self.tasks[task],
                message=message,
                facts=facts or {},
                target=STRONG,
                trace=trace if trace is not None else Trace(),
            )
        )
