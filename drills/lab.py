"""Settings and helpers for the drills. Waits are short, so a drill takes seconds."""

import asyncio
import logging
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, MutableMapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any

import structlog
from fastapi import FastAPI
from pydantic import SecretStr
from structlog.testing import capture_logs

from drills.report import Report
from gateway.app import create_app, real_providers
from gateway.errors import GatewayError
from gateway.settings import BreakerRules, RetryRules, Settings, TimeLimits
from gateway.stack import Gateway
from gateway.types import Answer, Trace
from parcel_desk.shops import ORDER, SHOPS
from parcel_desk.tasks import TASKS
from standin.server import Standin, running

FERN, BIKES, PAPER = SHOPS
CHIPPED = "My order came over a week late and one of the blue cups is chipped. What can you do?"
RETURNS = "What is your return policy?"
REFUND = (FERN, "refund_request", CHIPPED, ORDER)
POLICY = (FERN, "policy_question", RETURNS)
IMPATIENT = TimeLimits(first_sign=0.3, gap=0.3, total=2)  # for the drills and tests about waiting


def lab_settings(url: str, step: int | None, **changes: Any) -> Settings:
    """step=None leaves the step to the environment variable GATEWAY_LAB_STEP."""
    values: dict[str, Any] = {
        "claude_key": SecretStr("claude-FAKEFAKEFAKE"),
        "claude_url": url,
        "mistral_key": SecretStr("mistral-FAKEFAKEFAKE"),
        "mistral_url": url,
        "tenant_keys": {name: SecretStr(f"{name}-FAKEFAKEFAKE") for name in SHOPS},
        "daily_budget_usd": dict.fromkeys(SHOPS, 5.0),
        "ledger_path": ":memory:",
        "time_limits": TimeLimits(first_sign=2, gap=2, total=10),
        "retry": RetryRules(first_wait=0.05, longest_wait=0.5),
        "breaker": BreakerRules(failures=5, rest_seconds=0.5),
    }
    if step is not None:
        values["lab_step"] = step
    return Settings(**(values | changes))


@dataclass
class Lab:
    """A stand-in to upset, and gateways built up to any step."""

    state: Standin
    url: str
    missing_step: int | None = None  # a test leaves one step out, to prove that its drill notices
    opened: list[Gateway] = field(default_factory=list)

    def settings(self, step: int, **changes: Any) -> Settings:
        return lab_settings(self.url, step, **changes)

    def gateway(self, step: int, **changes: Any) -> Gateway:
        if step == self.missing_step:
            step -= 1
        settings = self.settings(step, **changes)
        self.opened.append(Gateway(settings, real_providers(settings), TASKS))
        return self.opened[-1]

    def app(self, step: int) -> FastAPI:
        app = create_app(self.settings(step), TASKS)
        self.opened.append(app.state.gateway)
        return app

    async def close(self) -> None:
        for gateway in self.opened:
            await gateway.close()


@asynccontextmanager
async def open_lab(missing_step: int | None = None) -> AsyncIterator[Lab]:
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))
    logging.getLogger("asyncio").setLevel(logging.ERROR)  # hang-ups by impatient clients are part of a drill
    state = Standin()
    async with running(state) as url:
        lab = Lab(state, url, missing_step)
        try:
            yield lab
        finally:
            await lab.close()  # a forgotten connection can disturb a later one


@contextmanager
def log_rows() -> Iterator[list[MutableMapping[str, Any]]]:
    """Collect the log's rows, which the lab hides the rest of the time."""
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.INFO))
    try:
        with capture_logs() as rows:
            yield rows
    finally:
        structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING))


async def attempt(gateway: Gateway, *ask: Any) -> tuple[Answer | str, Trace]:
    """The answer, or the name of the error, with the trace."""
    trace = Trace()
    try:
        return await gateway.ask(*ask, trace=trace), trace
    except GatewayError as error:
        return type(error).__name__, trace


async def timed[T](awaitable: Awaitable[T]) -> tuple[T, float]:
    started = time.monotonic()
    result = await awaitable
    return result, time.monotonic() - started


def named(result: Answer | str) -> str:
    return result if isinstance(result, str) else f"answer from {result.model}"


def results(trace: Trace) -> list[str]:
    return [a.result for a in trace.attempts]


Drill = Callable[[Lab, Report], Awaitable[None]]


def run_alone(*drills: Drill) -> None:
    """Run some drills, and leave with exit code 1 if any number is wrong."""

    async def run() -> int:
        report = Report()
        for drill in drills:
            async with open_lab() as lab:
                await drill(lab, report)
        return report.exit_code()

    sys.exit(asyncio.run(run()))
