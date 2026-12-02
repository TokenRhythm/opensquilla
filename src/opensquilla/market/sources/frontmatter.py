"""YAML-ish frontmatter reader shared by the market source adapters.

The market layer stays stdlib-only on purpose (SPEC-000 V5): a new source
format must not drag the hub loader or a YAML engine into the indexer.  This
module therefore implements the small, forgiving subset that the shipped
skill packages and agent mono-repos actually use:

* a fenced block that starts on the first line with three or more dashes
  (the corpus also contains ``------`` fences) and closes on the next
  dash-only line;
* indentation-based nesting (mappings and ``- `` lists) parsed tolerantly:
  unknown nested structures are kept as plain values and never fail a
  package when the top-level keys we consume are intact;
* folded (``>``/``>-``) and literal (``|``/``|-``) block scalars, quoted
  scalars, and inline ``[a, b]`` lists;
* plain scalars continued on indented lines (a common export style).

Only structural damage that would make the metadata ambiguous raises
:class:`FrontmatterError`: an unterminated fence, a top-level line that is
not ``key: value``, or a duplicate top-level key.  Adapters turn that error
into a diagnostic and skip the package instead of crashing a whole scan.
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "FrontmatterError",
    "parse_markdown_frontmatter",
    "split_markdown_frontmatter",
]

_FENCE_RE = re.compile(r"^[ \t]*-{3,}[ \t]*$")
_KEY_RE = re.compile(
    r"^(?P<key>[A-Za-z0-9_][A-Za-z0-9_.-]*)[ \t]*:[ \t]*(?P<value>.*?)[ \t]*$"
)
_ITEM_RE = re.compile(r"^[ \t]*-[ \t]*(?P<value>.*?)[ \t]*$")
_BOM = "\ufeff"
_BLOCK_MARKERS = {">", ">-", ">+", "|", "|-", "|+"}


class FrontmatterError(ValueError):
    """Raised when a frontmatter block is structurally unusable."""


def split_markdown_frontmatter(markdown: str) -> tuple[dict[str, Any], str]:
    """Return ``(metadata, body)`` for a markdown document.

    Documents without a leading fence yield ``({}, markdown)``; a fence that
    is never closed raises :class:`FrontmatterError`.
    """

    text = markdown.lstrip(_BOM)
    lines = text.splitlines()
    if not lines or not _FENCE_RE.match(lines[0]):
        return {}, text
    closing = None
    for index in range(1, len(lines)):
        if _FENCE_RE.match(lines[index]):
            closing = index
            break
    if closing is None:
        raise FrontmatterError("unterminated frontmatter block")
    metadata = _parse_top_level(lines[1:closing])
    return metadata, "\n".join(lines[closing + 1 :])


def parse_markdown_frontmatter(markdown: str) -> dict[str, Any]:
    """Parse only the frontmatter block; returns ``{}`` when there is none."""

    metadata, _body = split_markdown_frontmatter(markdown)
    return metadata


# ---------------------------------------------------------------------------
# block parsing
# ---------------------------------------------------------------------------


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _parse_top_level(block: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    index = 0
    total = len(block)
    while index < total:
        line = block[index]
        stripped = line.strip()
        index += 1
        if not stripped or stripped.startswith("#"):
            continue
        if _indent(line) != 0:
            raise FrontmatterError(
                f"frontmatter line {index + 1}: unexpected indentation"
            )
        match = _KEY_RE.match(line)
        if match is None:
            raise FrontmatterError(
                f"frontmatter line {index + 1}: expected 'key: value'"
            )
        key = match.group("key")
        if key in result:
            raise FrontmatterError(f"duplicate frontmatter key {key!r}")
        value = match.group("value")
        open_quote = _opens_quote(value)
        chunk: list[str] = []
        while index < total:
            following = block[index]
            stripped_following = following.strip()
            if not stripped_following:
                chunk.append(following)
                index += 1
                continue
            if _indent(following) == 0:
                if _KEY_RE.match(following):
                    break
                if not (
                    _ITEM_RE.match(following)
                    or open_quote
                    or stripped_following in {"'", '"'}
                ):
                    break
                if open_quote and _closes_quote(stripped_following):
                    open_quote = False
            chunk.append(following)
            index += 1
        result[key] = _parse_value(value, chunk)
    return result


def _parse_value(value: str, chunk: list[str]) -> Any:
    text = value.strip()
    if text in _BLOCK_MARKERS:
        return _block_scalar(chunk, folded=text.startswith(">"))
    if text == "":
        return _nested_block(chunk)
    return _scalar_with_continuation(text, chunk)


def _block_scalar(chunk: list[str], *, folded: bool) -> str:
    lines = [line for line in chunk if line.strip()]
    if not lines:
        return ""
    indent = min(_indent(line) for line in lines)
    cleaned = [line[indent:] if len(line) >= indent else "" for line in chunk]
    while cleaned and not cleaned[0].strip():
        cleaned.pop(0)
    while cleaned and not cleaned[-1].strip():
        cleaned.pop()
    if folded:
        parts: list[str] = []
        for line in cleaned:
            if not line.strip():
                if parts:
                    parts.append("")
                continue
            parts.append(line.strip())
        return " ".join(part for part in parts if part != "").strip()
    return "\n".join(cleaned).strip()


def _scalar_with_continuation(text: str, chunk: list[str]) -> Any:
    continuation = [line.strip() for line in chunk if line.strip()]
    if text.startswith("[") and text.endswith("]") and not continuation:
        return _inline_list(text)
    joined = " ".join([text, *continuation]).strip()
    return _unquote(joined)


def _opens_quote(text: str) -> bool:
    value = text.strip()
    return len(value) >= 1 and value[0] in "\"'" and not _closes_quote(value)


def _closes_quote(text: str) -> bool:
    value = text.strip()
    return len(value) >= 1 and value[-1] in "\"'"


def _unquote(text: str) -> str:
    value = text.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == '"':
            return inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner.replace("''", "'")
    return value


def _inline_list(text: str) -> list[str]:
    inner = text[1:-1].strip()
    if not inner:
        return []
    items: list[str] = []
    current: list[str] = []
    quote = ""
    for char in inner:
        if quote:
            current.append(char)
            if char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            current.append(char)
            continue
        if char == ",":
            items.append("".join(current))
            current = []
            continue
        current.append(char)
    items.append("".join(current))
    return [_unquote(item) for item in items if item.strip()]


def _nested_block(chunk: list[str]) -> Any:
    """Best-effort nested value; nested content is never load-bearing.

    Adapters consume top-level keys only, so ambiguity below the top level is
    tolerated (it must not fail an otherwise usable package).  A list block
    yields its scalar items; a mapping block yields its top-level scalars and
    ignores deeper levels.
    """

    lines = [line for line in chunk if line.strip()]
    if not lines:
        return None
    indent = min(_indent(line) for line in lines)
    cleaned = [line[indent:] for line in lines if line.strip()]
    if cleaned[0].startswith("- "):
        items: list[str] = []
        for line in cleaned:
            match = _ITEM_RE.match(line)
            if match is None:
                continue
            item = match.group("value").strip()
            if item:
                items.append(_unquote(item))
        return items
    mapping: dict[str, Any] = {}
    for line in cleaned:
        if _indent(line) != 0:
            continue
        match = _KEY_RE.match(line)
        if match is None:
            continue
        mapping[match.group("key")] = _unquote(match.group("value"))
    return mapping
