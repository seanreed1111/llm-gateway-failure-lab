"""The words every part of the gateway shares."""

import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from pydantic import BaseModel


@dataclass(frozen=True)
class Target:
    """One model at one provider."""

    provider: str
    model: str


@dataclass
class Attempt:
    """One request that left the building, whether it worked or not."""

    target: Target
    result: str
    cost: int  # micro-dollars: 1,000,000 = $1
    tokens_in: int
    tokens_out: int
    seconds: float
    model_answered: str | None = None


@dataclass
class Trace:
    """What happened to one ask. Layers write here, the record layer reads it."""

    attempts: list[Attempt] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # never customer text
    failed_checks: list[str] = field(default_factory=list)  # may quote the answer
    on_attempt: Callable[[Attempt], None] | None = None

    def add(self, attempt: Attempt) -> None:
        self.attempts.append(attempt)
        if self.on_attempt:
            self.on_attempt(attempt)

    @property
    def cost(self) -> int:
        return sum(a.cost for a in self.attempts)


@dataclass(frozen=True)
class Call:
    """One ask on its way through the layers. Layers pass on changed copies."""

    request_id: str
    tenant: str
    task: "Task"
    message: str  # written by a stranger: never trusted
    facts: dict[str, Any]  # from the shop's own database: trusted
    target: Target
    trace: Trace
    deadline: float | None = None  # a time.monotonic() value
    marks_untrusted: bool = False

    def but(self, **changes: Any) -> "Call":
        return replace(self, **changes)

    def seconds_left(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - time.monotonic()


@dataclass(frozen=True)
class Answer:
    text: str
    model: str
    target: Target  # the model we asked. `model` is the name it gave, which can be longer
    output: BaseModel | None = None
    from_cache: bool = False


@dataclass(frozen=True)
class Piece:
    """Some text from the model. Empty text is only a sign of life."""

    text: str = ""


@dataclass(frozen=True)
class Done:
    """The last event. No Done means the answer was cut, and `stop` says whether it ended normally."""

    model: str
    stop: str
    tokens_in: int
    tokens_out: int
    tokens_cached: int = 0


class Provider(Protocol):
    def stream(self, call: Call) -> AsyncIterator[Piece | Done]: ...
    async def close(self) -> None: ...


Next = Callable[[Call], Awaitable[Answer]]


class Layer(Protocol):
    async def __call__(self, call: Call, next: Next) -> Answer: ...


class Task(Protocol):
    """What the app team tells the gateway about one kind of ask."""

    name: str
    prompt_version: str
    facts: type[BaseModel]
    output: type[BaseModel]
    max_output: int
    may_be_cached: bool

    def instructions(self, tenant: str) -> str: ...
    def problems(self, call: Call, output: BaseModel) -> list[str]: ...
    def looks_hard(self, call: Call) -> bool: ...
    def allowed_links(self, tenant: str) -> set[str]: ...
