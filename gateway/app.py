"""Step 1: the one door. The tenant comes from the key, and provider errors never leave."""

import hmac
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field, ValidationError

from gateway.errors import (
    BadRequest,
    BudgetSpent,
    CheckFailed,
    Declined,
    GatewayError,
    LedgerDown,
    Suspicious,
    TooBusy,
)
from gateway.providers import ClaudeProvider, MistralProvider
from gateway.settings import Settings
from gateway.stack import Gateway
from gateway.types import Provider, Task


class AskBody(BaseModel):
    task: str
    message: str = Field(max_length=20_000)
    facts: dict[str, Any] = Field(default_factory=dict)


class AskReply(BaseModel):
    status: Literal["answered", "needs_person", "try_later", "over_budget"]
    output: dict[str, Any] | None = None
    text: str | None = None
    model: str | None = None
    from_cache: bool = False
    reason: str | None = None


def real_providers(settings: Settings) -> dict[str, Provider]:
    return {
        "claude": ClaudeProvider(settings.claude_key.get_secret_value(), settings.claude_url),
        "mistral": MistralProvider(settings.mistral_key.get_secret_value(), settings.mistral_url),
    }


def create_app(settings: Settings, tasks: Mapping[str, Task]) -> FastAPI:
    gateway = Gateway(settings, real_providers(settings), tasks)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        yield
        await gateway.close()

    app = FastAPI(title="LLM gateway failure lab", lifespan=lifespan)
    app.state.gateway = gateway

    def tenant_for(authorization: str) -> str:
        given = authorization.removeprefix("Bearer ").encode()
        for tenant, key in settings.tenant_keys.items():
            if hmac.compare_digest(given, key.get_secret_value().encode()):
                return tenant
        raise HTTPException(401, "unknown key")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """For a load balancer. It doesn't look at Postgres: without it, cached answers can still go out."""
        return {"status": "alive"}

    @app.post("/v1/ask")
    async def ask(body: AskBody, response: Response, authorization: str = Header("")) -> AskReply:
        tenant = tenant_for(authorization)
        if body.task not in tasks:
            raise HTTPException(404, "unknown task")
        try:
            facts = tasks[body.task].facts.model_validate(body.facts).model_dump()
        except ValidationError as error:
            raise HTTPException(422, f"facts: {error.error_count()} problems") from None
        try:
            answer = await gateway.ask(tenant, body.task, body.message, facts)
        except (CheckFailed, Suspicious, Declined) as error:
            return AskReply(status="needs_person", reason=type(error).__name__)
        except BudgetSpent:
            response.status_code = 429
            return AskReply(status="over_budget", reason="the daily budget is spent")
        except TooBusy:
            response.status_code = 429
            response.headers["Retry-After"] = "5"
            return AskReply(status="try_later", reason="this shop has too many asks waiting")
        except LedgerDown:
            response.status_code = 503
            return AskReply(status="try_later", reason="the budget can't be read")
        except BadRequest as error:
            raise HTTPException(500, "the gateway sent a bad request") from error
        except GatewayError:
            response.status_code = 503
            response.headers["Retry-After"] = "30"
            return AskReply(status="try_later", reason="no model is available")
        return AskReply(
            status="answered",
            output=answer.output.model_dump() if answer.output else None,
            text=None if answer.output else answer.text,
            model=answer.model,
            from_cache=answer.from_cache,
        )

    return app
