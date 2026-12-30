"""The app's own checks decide, and their reasons stay out of the log."""

import json

from drills.lab import POLICY, REFUND, Lab, attempt, log_rows
from gateway.settings import LATEST_STEP
from gateway.types import Answer
from parcel_desk.tasks import PolicyReply
from standin.server import Weather


async def test_a_checked_answer_arrives_as_an_object(lab: Lab):
    result, _ = await attempt(lab.gateway(7), *POLICY)
    assert isinstance(result, Answer) and isinstance(result.output, PolicyReply)


async def test_a_refund_for_another_order_is_stopped(lab: Lab):
    good = json.loads((await lab.gateway(1).ask(*REFUND)).text)
    lab.state.now["claude"] = Weather(says=good | {"order_id": "FK-9999"})
    result, trace = await attempt(lab.gateway(7), *REFUND)
    assert result == "CheckFailed" and trace.failed_checks == ["wrong order"]


async def test_the_reasons_can_quote_the_answer_so_they_are_not_logged(lab: Lab):
    lab.state.now["claude"] = Weather(says={"rule": "returns", "reply": "Call 5550199 within 30 days."})
    with log_rows() as rows:
        result, trace = await attempt(lab.gateway(LATEST_STEP), *POLICY)
    assert result == "CheckFailed" and "5550199" in trace.failed_checks[0]
    assert "5550199" not in json.dumps(rows)
