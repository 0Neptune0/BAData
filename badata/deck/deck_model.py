"""BAData battlegroup drafts; IDs refer to the selected game data snapshot."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DeckCard:
    unit_id: int
    count: int = 1
    transport_id: int | None = None
    transport_count: int = 0
    option_ids: tuple[int, ...] = ()
    transport_option_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Deck:
    name: str
    country_id: int
    specialization_ids: tuple[int, ...] = ()
    cards: tuple[DeckCard, ...] = ()
    data_source: str | None = None
