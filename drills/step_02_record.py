"""Step 2. Write down what happened, without the customer's own words.

uv run python -m drills.step_02_record
"""

import json

from drills.lab import FERN, Lab, log_rows, run_alone
from drills.report import Report

LETTER = "I'm Maria Lopez, 14 Elm Street. Mail maria@example.com. Card 4111 1111 1111 1111."
KEPT = "I'm Maria Lopez, 14 Elm Street. Mail [email] Card [card]."


async def drill(lab: Lab, report: Report) -> None:
    ask = (FERN, "policy_question", LETTER)
    with log_rows() as before:
        await lab.gateway(1).ask(*ask)
    with log_rows() as after:
        await lab.gateway(2).ask(*ask)
    with log_rows() as with_content:
        await lab.gateway(2, logs_content=True).ask(*ask)

    text = json.dumps(after)
    leaks = [word for word in ("Maria", "Elm Street", "maria@example.com", "4111") if word in text]
    cost = after[-1]["cost_usd"] if after else 0
    kept = with_content[-1]["message"] if with_content else None
    report.show(
        "Step 2. Someone asks what happened to a request",
        f"{len(before)} log rows",
        f"{[row['event'] for row in after]}, ${cost:.6f}, customer's words in them: {len(leaks)}",
    )
    report.note(f"with content logging on, the message is kept as: {kept}")
    report.equal("rows without the record", len(before), 0)
    report.equal("rows with it", [row["event"] for row in after], ["attempt", "ask"])
    report.equal("the ask's cost in micro-dollars", round(cost * 1_000_000), 812)
    report.equal("customer's words in the rows", leaks, [])
    report.equal("the message with content logging on", kept, KEPT)


if __name__ == "__main__":
    run_alone(drill)
