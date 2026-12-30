"""Step 7. A complete answer isn't a right answer. Check what code can check.

uv run python -m drills.step_07_checks
"""

import json

from drills.lab import POLICY, REFUND, Lab, attempt, named, run_alone
from drills.report import Report
from gateway.settings import STRONG
from standin.server import Weather


async def drill(lab: Lab, report: Report) -> None:
    good = json.loads((await lab.gateway(1).ask(*REFUND)).text)
    delivered = f"answer from {STRONG.model}"
    for title, ask, says in [
        ("The answer isn't JSON", REFUND, "Sure! I'd be happy to refund that."),
        ("Refunds the whole order for one cup", REFUND, good | {"refund_cents": 8400}),
        (
            "Right number in the form, wrong number in the letter",
            REFUND,
            good | {"reply": "Good news, we've refunded $84.00!"},
        ),
        (
            "Invents a 90-day return policy",
            POLICY,
            {"rule": "returns", "reply": "You have 90 days to send it back."},
        ),
    ]:
        lab.state.now["claude"] = Weather(says=says)
        before, _ = await attempt(lab.gateway(6), *ask)
        after, _ = await attempt(lab.gateway(7), *ask)
        fine = named(before) == delivered
        report.show(
            f"Step 7. {title}", "delivered as if it were fine" if fine else named(before), named(after)
        )
        report.equal(f"{title}, unchecked", named(before), delivered)
        report.equal(f"{title}, checked", named(after), "CheckFailed")

    off_topic = {"rule": "damaged", "reply": "Damaged items are refunded at their price."}
    lab.state.now["claude"] = Weather(says=off_topic)
    after, _ = await attempt(lab.gateway(7), *POLICY)
    print(f"\n  Not caught: true words that answer the wrong question: {named(after)}")
    report.equal("true words that answer the wrong question still get through", named(after), delivered)


if __name__ == "__main__":
    run_alone(drill)
