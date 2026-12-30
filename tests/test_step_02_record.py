"""Every ask leaves a row, and no row holds a customer's words."""

import asyncio
import json

from drills.lab import FERN, POLICY, Lab, attempt, log_rows
from gateway.layers.record import redact
from gateway.settings import LATEST_STEP
from standin.server import Weather


def test_redaction_catches_patterns_and_misses_names():
    kept = redact("Maria Lopez, 14 Elm Street, maria@example.com, 4111 1111 1111 1111")
    assert kept == "Maria Lopez, 14 Elm Street, [email], [card]"


async def test_no_customer_words_in_the_log(lab: Lab):
    lab.state.now["claude"] = Weather(
        says={"rule": "returns", "reply": "Your card 4111111111111111 is fine."}
    )
    with log_rows() as rows:
        await attempt(lab.gateway(LATEST_STEP), FERN, "policy_question", "My card is 4111111111111111")
    assert "4111" not in json.dumps(rows)
    assert {row["event"] for row in rows} == {"attempt", "ask"}


async def test_a_failure_leaves_its_name(lab: Lab):
    lab.state.now["claude"] = Weather(status=401)
    with log_rows() as rows:
        await attempt(lab.gateway(2), *POLICY)
    assert [row["log_level"] for row in rows] == ["error", "info"]  # a revoked key needs a person
    assert rows[-1]["outcome"] == "AccountProblem"


async def test_a_cost_is_logged_even_when_the_customer_hangs_up(lab: Lab):
    lab.state.now["claude"] = Weather(works_for=0.05)
    with log_rows() as rows:
        ask = asyncio.create_task(lab.gateway(LATEST_STEP).ask(*POLICY))
        await asyncio.sleep(0.03)
        ask.cancel()
        await asyncio.sleep(0.4)  # the question is still answered for the others
    attempts = [row for row in rows if row["event"] == "attempt"]
    assert len(attempts) == 1 and attempts[0]["cost_usd"] > 0
