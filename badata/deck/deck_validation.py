"""Validate BAData battlegroups against one active Broken Arrow data snapshot."""

from collections import defaultdict
from dataclasses import dataclass
from math import isfinite
from struct import pack, unpack

from badata.deck.deck_model import Deck

# Numeric CategoryType values match Deck.GetCategories and native v6 slots.
CATEGORIES = ("Recon", "Infantry", "Combat", "Support", "Logistics", "Helicopters", "Air")


@dataclass(frozen=True, slots=True)
class DeckIssue:
    code: str
    card_index: int | None
    details: dict


@dataclass(frozen=True, slots=True)
class CategoryUsage:
    category: int
    points: int | None
    max_points: int | None
    slots: int
    max_slots: int | None
    base_points: int | None


@dataclass(frozen=True, slots=True)
class CardUsage:
    category: int | None
    points: int | None
    max_count: int | None


@dataclass(frozen=True, slots=True)
class DeckReport:
    issues: tuple[DeckIssue, ...]
    categories: tuple[CategoryUsage, ...]
    points: int | None
    max_points: int | None
    cards: tuple[CardUsage, ...]
    non_full: bool | None

    @property
    def valid(self) -> bool:
        """All implemented checks pass; not a lobby, DLC or server guarantee."""
        return not self.issues


def _nonnegative(value):
    return type(value) is int and value >= 0


def _f32(value):
    return unpack("<f", pack("<f", value))[0]


class DeckRules:
    """Capture the current rules; make a new instance when the data source changes."""

    def __init__(self, data_manager):
        tables = data_manager.raw_data
        self._missing_tables = tuple(name for name in (
            "Countries", "Specializations", "Units", "SpecializationAvailabilities",
            "TransportAvailabilities", "Options", "Modifications",
        ) if name not in tables or (name != "TransportAvailabilities" and not tables[name]))
        self._countries = {row["Id"]: row for row in tables.get("Countries", ()) if not row.get("Hidden", True)}
        self._specs = {row["Id"]: row for row in tables.get("Specializations", ()) if row.get("ShowInHangar")}
        self._units = {row["Id"]: row for row in tables.get("Units", ())}
        self._availability = defaultdict(dict)
        for row in tables.get("SpecializationAvailabilities", ()):
            self._availability[row["SpecializationId"]].setdefault(row["UnitId"], []).append(row)
        self._transports = defaultdict(set)
        for row in tables.get("TransportAvailabilities", ()):
            self._transports[row["SpecializationAvailabilityId"]].add(row["UnitId"])
        self._modifications = {row["Id"]: row for row in tables.get("Modifications", ())}
        self._options = defaultdict(dict)
        for option in tables.get("Options", ()):
            modification = self._modifications.get(option["ModificationId"])
            if modification is not None:
                self._options[modification["UnitId"]][option["Id"]] = option
        fields = getattr(data_manager, "unit_common_configs", {}).get("GameConfig", {}).get("fields", {})
        margin = fields.get("DeckCategoryValueMargin")
        self._margin = _f32(margin) if type(margin) in (float, int) and isfinite(margin) and 0 <= margin <= 1 else None

    def countries(self):
        return tuple(self._countries.values())

    def specializations(self, country_id):
        return tuple(spec for spec in self._specs.values() if spec.get("CountryId") == country_id)

    def _spec_ids(self, deck):
        return tuple(dict.fromkeys(sid for sid in deck.specialization_ids
                                   if sid in self._specs and self._specs[sid].get("CountryId") == deck.country_id))

    def _availability_rows(self, deck, unit_id):
        return [row for sid in self._spec_ids(deck) for row in self._availability[sid].get(unit_id, ())]

    def max_count(self, deck, unit_id):
        rows = self._availability_rows(deck, unit_id)
        limits = {row.get("MaxAvailabilityXp0") for row in rows}
        # The inspected vanilla table has exactly one row per unit. Do not guess
        # how a mod with conflicting rows combines availability.
        if len(limits) != 1:
            return None
        limit = next(iter(limits))
        return limit if _nonnegative(limit) else None

    def available_units(self, deck):
        ids = dict.fromkeys(uid for sid in self._spec_ids(deck) for uid in self._availability[sid])
        return tuple(self._units[uid] for uid in ids if uid in self._units and self.max_count(deck, uid) != 0)

    def _transport_ids(self, deck, unit_id):
        return set().union(*(self._transports[row["Id"]] for row in self._availability_rows(deck, unit_id)))

    def available_transports(self, deck, unit_id):
        return tuple(self._units[uid] for uid in sorted(self._transport_ids(deck, unit_id)) if uid in self._units)

    def card_options(self, unit_id):
        return tuple(self._options.get(unit_id, {}).values())

    def selected_option(self, unit_id, option_id):
        """Return the active (modification, option) rows, or None if not owned by the unit."""
        option = self._options.get(unit_id, {}).get(option_id)
        return None if option is None else (self._modifications[option["ModificationId"]], option)

    def _unit_cost(self, unit_id, option_ids, add, role):
        unit = self._units[unit_id]
        options = self._options.get(unit_id, {})
        cost = unit.get("Cost")
        if not _nonnegative(cost):
            add("unknown_cost", unit_id=unit_id, role=role)
            return None
        seen = set()
        known = True
        for option_id in option_ids:
            choice = options.get(option_id)
            if choice is None:
                add("invalid_option", unit_id=unit_id, option_id=option_id, role=role)
                known = False
                continue
            mod = choice["ModificationId"]
            if mod in seen:
                add("conflicting_options", unit_id=unit_id, modification_id=mod, role=role)
                known = False
                continue
            seen.add(mod)
            delta = choice.get("Cost")
            if type(delta) is int:
                cost += delta
            else:
                add("unknown_cost", unit_id=unit_id, option_id=option_id, role=role)
                known = False
        if known and cost < 0:
            add("unknown_cost", unit_id=unit_id, role=role)
            return None
        return cost if known else None

    def validate(self, deck: Deck) -> DeckReport:
        issues = []

        def add(code, card_index=None, **details):
            issues.append(DeckIssue(code, card_index, details))

        if self._missing_tables:
            add("missing_rule_data", tables=self._missing_tables)
        if not deck.name.strip():
            add("empty_name")
        country = self._countries.get(deck.country_id)
        country_cap = country.get("MaxPoints") if country else None
        if country is None:
            add("invalid_country", country_id=deck.country_id)
        elif not _nonnegative(country_cap):
            add("missing_country_budget", country_id=deck.country_id)
            country_cap = None
        specs = self._spec_ids(deck)
        if len(deck.specialization_ids) != 2:
            add("specialization_count", count=len(deck.specialization_ids))
        if len(set(deck.specialization_ids)) != len(deck.specialization_ids):
            add("duplicate_specialization")
        for sid in dict.fromkeys(deck.specialization_ids):
            if sid not in specs:
                add("invalid_specialization", specialization_id=sid, country_id=deck.country_id)
        if specs and self._margin is None:
            add("missing_category_margin")

        slots = [0] * len(CATEGORIES)
        costs = [0] * len(CATEGORIES)
        assessments = []
        seen_units = set()
        unclassified = False
        for index, card in enumerate(deck.cards):
            def card_issue(code, **details):
                add(code, index, **details)

            if card.unit_id in seen_units:
                card_issue("duplicate_unit", unit_id=card.unit_id)
            seen_units.add(card.unit_id)
            unit = self._units.get(card.unit_id)
            limit = self.max_count(deck, card.unit_id)
            category = unit.get("CategoryType") if unit else None
            category_known = type(category) is int and category in range(len(CATEGORIES))
            if unit is None:
                card_issue("unknown_unit", unit_id=card.unit_id)
            elif not category_known:
                card_issue("invalid_category", unit_id=card.unit_id, category=category)
            if not category_known:
                unclassified = True
                category = None
            elif deck.specialization_ids and not self._availability_rows(deck, card.unit_id):
                card_issue("unit_unavailable", unit_id=card.unit_id)
            elif specs and limit is None:
                card_issue("unknown_availability", unit_id=card.unit_id)
            if not _nonnegative(card.count) or card.count == 0:
                card_issue("invalid_count", count=card.count)
            elif limit is not None and card.count > limit:
                card_issue("availability_exceeded", unit_id=card.unit_id, count=card.count, maximum=limit)
            if not _nonnegative(card.transport_count) or card.transport_count > card.count:
                card_issue("invalid_transport_count", count=card.transport_count, maximum=card.count)
            unit_cost = self._unit_cost(card.unit_id, card.option_ids, card_issue, "unit") if unit else None
            transport_cost = 0
            if card.transport_id is None:
                if card.transport_count or card.transport_option_ids:
                    card_issue("transport_required")
            elif card.transport_id not in self._units:
                card_issue("unknown_transport", unit_id=card.transport_id)
                transport_cost = None
            else:
                if specs and card.transport_id not in self._transport_ids(deck, card.unit_id):
                    card_issue("transport_unavailable", unit_id=card.unit_id, transport_id=card.transport_id)
                transport_cost = self._unit_cost(card.transport_id, card.transport_option_ids, card_issue, "transport")
            points = None if unit_cost is None or transport_cost is None else (
                unit_cost * card.count + transport_cost * card.transport_count)
            assessments.append(CardUsage(category, points, limit))
            if category is not None:
                slots[category] += 1
                aggregate = costs[category]
                costs[category] = None if aggregate is None or points is None else aggregate + points

        categories = []
        for category, prefix in enumerate(CATEGORIES):
            spec_slots = [self._specs[sid].get(f"{prefix}Slots") for sid in specs]
            spec_points = [self._specs[sid].get(f"{prefix}Points") for sid in specs]
            cap_slots = min(7, sum(spec_slots)) if specs and all(map(_nonnegative, spec_slots)) else None
            base_points = sum(spec_points) if specs and all(map(_nonnegative, spec_points)) else None
            if specs and (cap_slots is None or base_points is None):
                add("missing_category_budget", category=category)
            cap_points = None if base_points is None or self._margin is None else (
                base_points + int(_f32(_f32(base_points) * self._margin)))
            points = costs[category]
            if cap_slots is not None and slots[category] > cap_slots:
                add("category_slots_exceeded", category=category, slots=slots[category], maximum=cap_slots)
            if cap_points is not None and points is not None and points > cap_points:
                add("category_points_exceeded", category=category, points=points, maximum=cap_points)
            categories.append(CategoryUsage(category, points, cap_points, slots[category], cap_slots, base_points))
        total = None if unclassified or None in costs else sum(costs)
        non_full = None
        if total is not None and country_cap is not None:
            if total > country_cap:
                add("total_points_exceeded", points=total, maximum=country_cap)
            non_full = _f32(total) < _f32(_f32(country_cap) * _f32(0.95))
        return DeckReport(tuple(issues), tuple(categories), total, country_cap, tuple(assessments), non_full)
