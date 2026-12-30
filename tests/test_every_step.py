"""Promises that hold at every step built so far, and the promise that a drill can fail."""

import json
from importlib import import_module

import pytest

from drills.__main__ import step_modules
from drills.lab import REFUND, Lab, open_lab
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


def test_every_step_has_its_drill():
    assert [name[:7] for name in step_modules()] == [f"step_{n:02}" for n in range(1, LATEST_STEP + 1)]


class WrongNumber(Exception):
    pass


class StopsAtTheFirstWrongNumber(Report):
    def count(self, what: str, detail: str, *, is_right: bool) -> None:
        super().count(what, detail, is_right=is_right)
        if not is_right:
            raise WrongNumber(what)


@pytest.mark.parametrize("name", step_modules()[1:])
async def test_the_drill_fails_when_its_step_is_missing(name: str):
    async with open_lab(missing_step=int(name[5:7])) as lab:
        with pytest.raises(WrongNumber):
            await import_module(f"drills.{name}").drill(lab, StopsAtTheFirstWrongNumber())
