"""Puts the layers in order. The order is the architecture."""

import uuid
from collections.abc import Mapping, Sequence
from functools import partial
from typing import Any

from gateway.attempt import OneAttempt
from gateway.layers.record import Record
from gateway.layers.retries import Retries
from gateway.layers.time_limits import Deadline
from gateway.settings import STRONG, Settings
from gateway.types import Answer, Call, Layer, Next, Provider, Task, Trace


def chain(layers: Sequence[Layer], innermost: Next) -> Next:
    """Wrap from the inside out, so layers[0] sees the ask first and the answer last."""
    following = innermost
    for layer in reversed(layers):
        following = partial(layer, next=following)
    return following


def build_layers(settings: Settings, step: int) -> list[Layer]:
    """(step that adds it, layer), listed from the outside in."""
    everything: list[tuple[int, Layer]] = [
        (2, Record(logs_content=settings.logs_content)),
        (3, Deadline(settings.time_limits.total)),
        (4, Retries(settings.retry)),
    ]
    return [layer for added_in, layer in everything if added_in <= step]


class Gateway:
    def __init__(self, settings: Settings, providers: Mapping[str, Provider], tasks: Mapping[str, Task]):
        self.tasks = tasks
        self.providers = providers
        self.layers = build_layers(settings, settings.lab_step)
        limits = settings.time_limits if settings.lab_step >= 3 else None
        self.innermost = OneAttempt(providers, limits)
        self.run = chain(self.layers, self.innermost)

    async def close(self) -> None:
        for provider in self.providers.values():
            await provider.close()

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
