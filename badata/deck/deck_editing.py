"""Pure candidate and specialization-impact helpers for editing a deck draft."""

from dataclasses import replace

from badata.deck.deck_model import Deck, DeckCard
from badata.deck.deck_validation import DeckIssue, DeckReport, DeckRules


_SPECIALIZATION_ISSUE_CODES = frozenset({
    "specialization_count",
    "duplicate_specialization",
    "invalid_specialization",
    "unit_unavailable",
    "unknown_availability",
    "availability_exceeded",
    "transport_unavailable",
    "missing_category_margin",
    "missing_category_budget",
    "category_slots_exceeded",
    "category_points_exceeded",
})


def card_candidate(deck: Deck, index: int | None, card: DeckCard) -> Deck:
    """Replace a card at a zero-based index, or append at None or len(cards)."""
    if index is None:
        index = len(deck.cards)
    if not 0 <= index <= len(deck.cards):
        raise IndexError("deck card index out of range")
    return replace(deck, cards=deck.cards[:index] + (card,) + deck.cards[index + 1:])


def card_preview(rules: DeckRules, deck: Deck, index: int | None, card: DeckCard, before: DeckReport):
    """Return candidate card points, change, and remaining category/deck points."""
    report = rules.validate(card_candidate(deck, index, card))
    position = len(deck.cards) if index is None else index
    current = report.cards[position]
    previous = before.cards[position].points if position < len(deck.cards) else 0
    category = report.categories[current.category] if current.category is not None else None

    def difference(a, b):
        return a - b if a is not None and b is not None else None

    return (current.points, difference(current.points, previous),
            difference(category.max_points, category.points) if category else None,
            difference(report.max_points, report.points))


def specialization_impact(rules: DeckRules, before: Deck, after: Deck) -> tuple[DeckIssue, ...]:
    """Return new or changed specialization-related issues in validation order.

    Compare drafts with identical non-specialization fields. An issue whose
    code, card index, and details are unchanged is not part of the impact.
    """
    if before.specialization_ids == after.specialization_ids:
        return ()
    previous = rules.validate(before).issues
    return tuple(issue for issue in rules.validate(after).issues
                 if issue.code in _SPECIALIZATION_ISSUE_CODES and issue not in previous)
