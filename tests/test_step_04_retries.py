"""Retry what a short wait can fix, and nothing else."""

from collections import deque

import pytest

from drills.lab import REFUND, Lab, attempt, results
from gateway.layers.retries import Retries
from gateway.providers import seconds
from gateway.settings import RetryRules
from standin.server import Weather


async def test_a_failed_attempt_still_costs_money(lab: Lab):
    lab.state.queue["claude"] = deque([Weather(cuts_off=True)])
    _, trace = await attempt(lab.gateway(4), *REFUND)
    assert results(trace) == ["CutOff", "ok"]
    assert trace.attempts[0].cost > 0


async def test_what_waiting_cannot_fix_is_not_retried(lab: Lab):
    for weather in (Weather(status=401), Weather(status=404), Weather(stop="max_tokens")):
        lab.state.now["claude"] = weather
        _, trace = await attempt(lab.gateway(4), *REFUND)
        assert len(trace.attempts) == 1


async def test_a_wait_that_does_not_fit_is_not_started(lab: Lab):
    lab.state.now["claude"] = Weather(status=429, retry_after=60)
    result, trace = await attempt(lab.gateway(4), *REFUND)
    assert result == "RateLimited" and len(trace.attempts) == 1


@pytest.mark.parametrize("header", [None, "", "soon", "nan", "inf", "-5"])
def test_a_senseless_retry_after_counts_as_none(header: str | None):
    assert seconds(header) is None


def test_waits_differ_so_that_a_crowd_does_not_come_back_together():
    waits = {Retries(RetryRules(first_wait=1, longest_wait=8))._wait(3, None) for _ in range(20)}
    assert len(waits) > 10 and all(0 <= wait <= 4 for wait in waits)
