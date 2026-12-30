"""Promises that hold at every step built so far, and the promise that a drill can fail."""

import json

import pytest

from drills.lab import REFUND, Lab
from drills.report import Report
from gateway.settings import LATEST_STEP


@pytest.mark.parametrize("step", range(1, LATEST_STEP + 1))
async def test_every_step_answers_on_a_clear_day(lab: Lab, step: int):
    answer = await lab.gateway(step).ask(*REFUND)
    assert json.loads(answer.text)["refund_cents"] == 1900


def test_a_wrong_number_fails_the_drill():
    report = Report()
    report.equal("requests", 3, 3)
    assert report.exit_code() == 0
    report.equal("requests", 4, 3)
    assert report.exit_code() == 1


def test_a_drill_that_checks_nothing_fails():
    assert Report().exit_code() == 1
