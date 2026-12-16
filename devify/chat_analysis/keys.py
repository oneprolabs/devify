"""Stable keys for chat analysis resources.

Event keys come from an LLM, so the same matter can arrive as
``evt_inc13442_hcs_block_storage`` in one chunk and
``INC13442-2026-08-12`` in the next. Canonicalising the key on the server is
what lets ``Event`` stay one row per matter instead of one row per extraction.
"""

import re
import unicodedata

_SEPARATORS = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_REPEATED_DASHES = re.compile(r"-{2,}")
_PREFIXES = re.compile(r"^(?:evt|event|e)[-_]+")
_DATE_TOKEN = re.compile(
    r"(?<![0-9a-z])"
    r"(?:(?:19|20)\d{2}[-_]?\d{2}[-_]?\d{2}|(?:19|20)\d{6})"
    r"(?![0-9a-z])"
)
ENTITY_PREFIX = r"(?:inc|case|ticket|order|project)"
ENTITY_SEPARATOR = r"[-_ \t]*"
ENTITY_LEFT = r"(?<![a-z0-9])"
ENTITY_RIGHT = r"(?![a-z0-9])"
_INCIDENT = re.compile(
    rf"{ENTITY_LEFT}({ENTITY_PREFIX}){ENTITY_SEPARATOR}"
    rf"([0-9]{{3,}}){ENTITY_RIGHT}",
    re.IGNORECASE | re.ASCII,
)
_LOCAL_ENTITY = re.compile(
    rf"(工单|订单|项目)(?:编号|号)?{ENTITY_SEPARATOR}"
    rf"([0-9]{{3,}}){ENTITY_RIGHT}"
)
_LOCAL_NAMESPACES = {"工单": "ticket", "订单": "order", "项目": "project"}
_MAX_KEY_LENGTH = 200


def slugify_key(value, *, limit=_MAX_KEY_LENGTH):
    """Normalise arbitrary text into a lowercase dash-separated key."""
    text = unicodedata.normalize("NFKC", str(value or "")).strip().lower()
    text = _SEPARATORS.sub("-", text)
    text = _REPEATED_DASHES.sub("-", text)
    return text.strip("-")[:limit].strip("-")


def canonical_event_key(raw_key, *, title=""):
    """Return a stable key for an event.

    Dates and extractor-specific prefixes are dropped because they change on
    every run, while the matter itself does not. The title is only used when
    the raw key carries no usable token.
    """
    key = slugify_key(raw_key)
    while _PREFIXES.match(key):
        key = _PREFIXES.sub("", key)
    key = _DATE_TOKEN.sub("-", key)
    key = slugify_key(key)
    if key:
        return key
    return slugify_key(title)


def canonical_entity_key(value):
    """Return a grouping key such as ``inc14419`` or ``antel``."""
    return slugify_key(value, limit=80)


def entity_from_text(*values):
    """Return an entity only if the input identifies a single one."""
    keys = entities_from_text(*values)
    return next(iter(keys)) if len(keys) == 1 else ""


def entities_from_text(*values):
    """Keep identifiers distinct across namespaces and adjacent CJK text."""
    keys = set()
    for value in values:
        text = unicodedata.normalize("NFKC", str(value or ""))
        keys.update(
            f"{match[1].lower()}{match[2]}"
            for match in _INCIDENT.finditer(text)
        )
        keys.update(
            f"{_LOCAL_NAMESPACES[match[1]]}{match[2]}"
            for match in _LOCAL_ENTITY.finditer(text)
        )
    return keys


def entity_lookup_keys(keys):
    """Include legacy INC projections for retrieval, not identity proof."""
    keys = set(keys)
    all_keys = keys | {
        f"inc{match[1]}" for key in keys
        if (match := re.fullmatch(r"(?:case|ticket)([0-9]+)", key))
    }
    return all_keys | {
        f"{match[1]}-{match[2]}" for key in all_keys
        if (match := re.fullmatch(rf"({ENTITY_PREFIX})([0-9]+)", key))
    }
