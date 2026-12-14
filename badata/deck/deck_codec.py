"""Versioned BAData JSON interchange and explicit native v6 save codecs."""

import json
from dataclasses import asdict
from secrets import token_bytes

from badata.deck.deck_model import Deck, DeckCard
from badata.deck.deck_validation import DeckRules

FORMAT = "BAData deck"
VERSION = 1
MAX_BYTES = 1_048_576


class DeckFormatError(ValueError):
    """Input cannot be decoded or represented in the requested deck format."""


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DeckFormatError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise DeckFormatError(f"Invalid JSON constant: {value}")


def _fields(value, keys, path):
    if type(value) is not dict or value.keys() != keys:
        raise DeckFormatError(f"Invalid fields at {path}")


def _int(value, path, minimum=1):
    if type(value) is not int or not minimum <= value <= 2_147_483_647:
        raise DeckFormatError(f"Invalid integer at {path}")
    return value


def _ids(value, path, limit):
    if not isinstance(value, (list, tuple)) or len(value) > limit:
        raise DeckFormatError(f"Invalid ID list at {path}")
    return tuple(_int(item, f"{path}[{i}]") for i, item in enumerate(value))


def _text(value, path, limit):
    if type(value) is not str or len(value) > limit or any(
        ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value
    ):
        raise DeckFormatError(f"Invalid text at {path}")
    return value


def _decode(value):
    if not isinstance(value, dict) or value.get("format") != FORMAT:
        raise DeckFormatError("Not a BAData deck JSON document")
    if type(value.get("version")) is not int or value["version"] != VERSION:
        raise DeckFormatError("Unsupported BAData deck JSON version")
    _fields(value, {"format", "version", "name", "country_id", "specialization_ids", "cards", "data_source"}, "deck")
    name = _text(value["name"], "name", 512)
    country = _int(value["country_id"], "country_id", minimum=0)
    specs = _ids(value["specialization_ids"], "specialization_ids", 2)
    source = value["data_source"]
    if source is not None:
        source = _text(source, "data_source", 1024)
    cards = value["cards"]
    if not isinstance(cards, (list, tuple)) or len(cards) > 512:
        raise DeckFormatError("Invalid list at cards")
    result = []
    for i, card in enumerate(cards):
        path = f"cards[{i}]"
        _fields(card, {"unit_id", "count", "transport_id", "transport_count", "option_ids", "transport_option_ids"}, path)
        transport_id = card["transport_id"]
        if transport_id is not None:
            transport_id = _int(transport_id, f"{path}.transport_id")
        result.append(DeckCard(_int(card["unit_id"], f"{path}.unit_id"),
                               _int(card["count"], f"{path}.count", minimum=0), transport_id,
                               _int(card["transport_count"], f"{path}.transport_count", minimum=0),
                               _ids(card["option_ids"], f"{path}.option_ids", 128),
                               _ids(card["transport_option_ids"], f"{path}.transport_option_ids", 128)))
    return Deck(name, country, specs, tuple(result), source)


def _check_size(text):
    if type(text) is not str or len(text) > MAX_BYTES:
        raise DeckFormatError("Invalid or oversized BAData deck JSON document")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError as exc:
        raise DeckFormatError("BAData deck JSON must be valid UTF-8") from exc
    if size > MAX_BYTES:
        raise DeckFormatError("Oversized BAData deck JSON document")


def dumps(deck: Deck) -> str:
    value = {"format": FORMAT, "version": VERSION, **asdict(deck)}
    _decode(value)
    text = json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    _check_size(text)
    return text


_NATIVE_CATEGORIES = ("Recon", "Infantry", "GroundCombatVehicles", "Support", "Logistic", "Helicopters", "Aircrafts")


def _encode_native_options(rules, unit_id, option_ids):
    result = []
    for option_id in option_ids:
        rows = rules.selected_option(unit_id, option_id)
        if rows is None:
            raise DeckFormatError(f"Native option {option_id} does not belong to unit {unit_id}")
        mod, option = rows
        path = f"native option {option_id}"
        # DeckModData(mod, opt) uses the active rows, with null names made empty.
        run = option.get("ReplaceUnitName")
        cwun = option.get("ConcatenateWithUnitName")
        if any(value is not None and type(value) is not str for value in (run, cwun)):
            raise DeckFormatError(f"Invalid display metadata at {path}")
        result.append({"modId": _int(mod["Id"], path), "optId": option_id,
                       "cost": _int(option.get("Cost"), path, -(2**31)),
                       "run": run or "", "cwun": cwun or "", "type": _int(mod.get("Type"), path, 0)})
    return result


def dumps_native(deck: Deck, rules: DeckRules) -> bytes:
    """Encode a nonempty deck validated against active rules as a native v6 .dek.

    Does not read or write any files. Raises DeckFormatError for invalid decks.
    Native order is category-first, preserving card order within each category.
    """
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from badata.data.database_decoder import DATABASE_KEY, MARKER

    if not isinstance(deck, Deck):
        raise DeckFormatError("Expected a BAData deck")
    deck = _decode({"format": FORMAT, "version": VERSION, **asdict(deck)})
    report = rules.validate(deck)
    if not report.valid:
        issues = ", ".join(dict.fromkeys(issue.code for issue in report.issues))
        raise DeckFormatError(f"Deck did not pass active rules: {issues}")
    if not deck.cards:
        raise DeckFormatError("Native export requires at least one card")
    country = _int(deck.country_id, "country")
    buckets = [[] for _ in _NATIVE_CATEGORIES]
    for card, usage in zip(deck.cards, report.cards, strict=True):
        cat = usage.category
        slots = buckets[cat]
        slot = {"unitId": card.unit_id, "cat": cat, "slot": len(slots)}
        if card.transport_id is not None:
            slot["tranId"] = card.transport_id
        slot["modList"] = _encode_native_options(rules, card.unit_id, card.option_ids)
        slot["modListTr"] = _encode_native_options(rules, card.transport_id, card.transport_option_ids)
        slot["count"] = card.count
        if card.transport_id is not None:
            slot["tranCount"] = card.transport_count
        slots.append(slot)
    for usage, slots in zip(report.categories, buckets, strict=True):
        for index in range(len(slots), usage.max_slots):
            slots.append({"cat": usage.category, "slot": index, "modList": [], "modListTr": []})
    value = {"set2": dict(zip(_NATIVE_CATEGORIES, buckets, strict=True)), "v": 6, "name": deck.name,
             "spec1": deck.specialization_ids[0], "spec2": deck.specialization_ids[1], "country": country}
    try:
        plaintext = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except UnicodeError as exc:
        raise DeckFormatError("Native deck must be valid UTF-8") from exc
    block_size = 16
    padded_size = (len(plaintext) // block_size + 1) * block_size
    if len(MARKER) + block_size + padded_size > MAX_BYTES:
        raise DeckFormatError("Oversized Broken Arrow .dek save")
    iv = token_bytes(block_size)
    pad = padding.PKCS7(128).padder()
    encoder = Cipher(algorithms.AES(DATABASE_KEY), modes.CBC(iv)).encryptor()
    return MARKER + iv + encoder.update(pad.update(plaintext) + pad.finalize()) + encoder.finalize()


def _native_options(values, path):
    if not isinstance(values, list) or len(values) > 128:
        raise DeckFormatError(f"Invalid native option list at {path}")
    result = []
    for value in values:
        _fields(value, {"modId", "optId", "cost", "run", "cwun", "type"}, path)
        _int(value["modId"], path)
        # The active database determines modification ownership and cost.
        result.append(_int(value["optId"], path))
    return tuple(result)


def loads_native(data: bytes) -> Deck:
    """Import observed v6 .dek save structure, not game clipboard/share codes."""
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from badata.data.database_decoder import DATABASE_KEY, MARKER

    iv_offset = len(MARKER)
    body_offset = iv_offset + 16
    if (type(data) is not bytes or not body_offset + 16 <= len(data) <= MAX_BYTES
            or (len(data) - body_offset) % 16 or not data.startswith(MARKER)):
        raise DeckFormatError("Not a supported Broken Arrow .dek save")
    try:
        decoder = Cipher(algorithms.AES(DATABASE_KEY), modes.CBC(data[iv_offset:body_offset])).decryptor()
        unpad = padding.PKCS7(128).unpadder()
        plaintext = unpad.update(decoder.update(data[body_offset:]) + decoder.finalize()) + unpad.finalize()
        value = json.loads(plaintext.decode("utf-8-sig"), object_pairs_hook=_object, parse_constant=_invalid_constant)
        _fields(value, {"set2", "v", "name", "spec1", "spec2", "country"}, "native deck")
        if type(value["v"]) is not int or value["v"] != 6:
            raise DeckFormatError("Unsupported Broken Arrow .dek version (expected v6)")
        _fields(value["set2"], set(_NATIVE_CATEGORIES), "set2")
        cards = []
        for category, name in enumerate(_NATIVE_CATEGORIES):
            slots = value["set2"][name]
            if not isinstance(slots, list) or len(slots) > 512:
                raise DeckFormatError(f"Invalid native slots at {name}")
            for index, slot in enumerate(slots):
                path = f"{name}[{index}]"
                required = {"cat", "slot", "modList", "modListTr"}
                optional = {"unitId", "unitSkinId", "count", "tranId", "tranSkinId", "tranCount"}
                if (not isinstance(slot, dict) or not required <= slot.keys() <= required | optional
                        or _int(slot["slot"], path, 0) != index):
                    raise DeckFormatError(f"Invalid native slot at {path}")
                opts = _native_options(slot["modList"], path)
                tr_opts = _native_options(slot["modListTr"], path)
                cat = _int(slot["cat"], path, 0)
                if "unitId" not in slot:
                    if slot.keys() != required or opts or tr_opts or cat not in (0, category):
                        raise DeckFormatError(f"Invalid empty native slot at {path}")
                    continue
                if cat != category or len(cards) >= 512:
                    raise DeckFormatError(f"Invalid occupied native slot at {path}")
                for skin in ("unitSkinId", "tranSkinId"):
                    if skin in slot:
                        _int(slot[skin], f"{path}.{skin}", 0)
                tr_id = slot.get("tranId")
                if "tranId" in slot:
                    tr_id = _int(tr_id, path)
                elif "tranCount" in slot:
                    raise DeckFormatError(f"Missing native transport at {path}")
                # The game can retain obsolete transport options after clearing a transport.
                cards.append(DeckCard(_int(slot["unitId"], path), _int(slot.get("count"), path), tr_id,
                                      _int(slot.get("tranCount", 0), path, 0), opts, tr_opts if tr_id is not None else ()))
        return Deck(_text(value["name"], "name", 512), _int(value["country"], "country"),
                    (_int(value["spec1"], "spec1"), _int(value["spec2"], "spec2")), tuple(cards))
    except DeckFormatError:
        raise
    except (ValueError, RecursionError) as exc:
        raise DeckFormatError("Malformed Broken Arrow .dek save") from exc


def loads(text: str) -> Deck:
    _check_size(text)
    try:
        return _decode(json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant))
    except DeckFormatError:
        raise
    except (ValueError, RecursionError) as exc:
        raise DeckFormatError("Invalid BAData deck JSON document") from exc
