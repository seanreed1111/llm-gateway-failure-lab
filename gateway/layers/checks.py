"""Step 7: a complete answer isn't a right answer. Check what code can check."""

from dataclasses import replace

from pydantic import ValidationError

from gateway.errors import CheckFailed
from gateway.types import Answer, Call, Next


class Check:
    async def __call__(self, call: Call, next: Next) -> Answer:
        answer = await next(call)
        try:
            output = call.task.output.model_validate_json(answer.text)
        except ValidationError as error:
            raise CheckFailed([f"wrong shape: {error.error_count()} problems"]) from None
        if problems := call.task.problems(call, output):
            call.trace.failed_checks += problems
            raise CheckFailed(problems)
        return replace(answer, output=output)
