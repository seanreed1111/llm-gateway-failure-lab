"""Step 2: write down what happened, and be careful with what people wrote."""

import re
import time
from functools import partial

import structlog

from gateway.types import Answer, Attempt, Call, Next

HIDE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[card]"),
    (re.compile(r"\+?\d[\d ()-]{7,}\d"), "[phone]"),
]


def redact(text: str) -> str:
    """Catches patterns, not people. Names and street addresses get through."""
    for pattern, label in HIDE:
        text = pattern.sub(label, text)
    return text


class Record:
    """One "attempt" row as each attempt ends, and one "ask" row at the end."""

    def __init__(self, *, logs_content: bool, log=None):
        self.logs_content = logs_content
        self.log = log or structlog.get_logger()

    async def __call__(self, call: Call, next: Next) -> Answer:
        started, outcome, answer = time.monotonic(), "ok", None
        call.trace.on_attempt = partial(self._attempt, call.request_id, call.tenant)
        try:
            answer = await next(call)
            return answer
        except BaseException as error:
            outcome = type(error).__name__
            raise
        finally:
            row = {
                "request_id": call.request_id,
                "tenant": call.tenant,
                "task": call.task.name,
                "prompt_version": call.task.prompt_version,
                "outcome": outcome,
                "from_cache": bool(answer and answer.from_cache),
                "seconds": round(time.monotonic() - started, 3),
                "cost_usd": call.trace.cost / 1_000_000,
                "attempts": len(call.trace.attempts),
                "notes": call.trace.notes,
            }
            if self.logs_content:  # off unless someone turns it on
                row["message"] = redact(call.message)
                row["answer"] = redact(answer.text) if answer else None
                row["failed_checks"] = [redact(problem) for problem in call.trace.failed_checks]
            self.log.info("ask", **row)

    def _attempt(self, request_id: str, tenant: str, attempt: Attempt) -> None:
        # A revoked key or a spend cap needs a person today, even though the backup hides it.
        write = self.log.error if attempt.result == "AccountProblem" else self.log.info
        write(
            "attempt",
            **{
                "request_id": request_id,
                "tenant": tenant,
                "gen_ai.request.model": attempt.target.model,
                "gen_ai.response.model": attempt.model_answered,
                "gen_ai.usage.input_tokens": attempt.tokens_in,
                "gen_ai.usage.output_tokens": attempt.tokens_out,
                "result": attempt.result,
                "cost_usd": attempt.cost / 1_000_000,
                "seconds": round(attempt.seconds, 3),
            },
        )
