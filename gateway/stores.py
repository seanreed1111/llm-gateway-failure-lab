"""Where budgets, places in line and cached answers are kept: in this process, or shared by several copies."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from gateway.layers.budget import Ledger, MemoryPlaces, Places, SqliteLedger
from gateway.layers.cache import AnswerStore, MemoryAnswers
from gateway.settings import Settings
from gateway.shared.postgres import Postgres, PostgresLedger, PostgresPlaces
from gateway.shared.valkey import ValkeyAnswers


@dataclass
class Stores:
    ledger: Ledger
    places: Places
    answers: AnswerStore
    to_close: list[Callable[[], Awaitable[None]]] = field(default_factory=list)

    async def close(self) -> None:
        for close in self.to_close:
            await close()


def stores_for(settings: Settings) -> Stores:
    at_once, hold_seconds = settings.asks_at_once_per_tenant, settings.hold_seconds
    if settings.postgres_url:
        postgres = Postgres(settings.postgres_url.get_secret_value())
        ledger = PostgresLedger(postgres, hold_seconds)
        places = PostgresPlaces(postgres, at_once, hold_seconds)
        stores = Stores(ledger, places, MemoryAnswers(), [ledger.close, places.close, postgres.close])
    else:
        stores = Stores(
            SqliteLedger(settings.ledger_path, hold_seconds), MemoryPlaces(at_once), MemoryAnswers()
        )
    if settings.valkey_url:
        shared = ValkeyAnswers(settings.valkey_url.get_secret_value())
        stores.answers = shared
        stores.to_close.append(shared.close)
    return stores
