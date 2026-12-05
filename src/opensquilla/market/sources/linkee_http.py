"""One-shot Linkee capability-detail fetch (SPEC-002 amendment, t5).

Linkee's user agreement forbids bulk crawling, so this module only ever
talks to **one** documented endpoint for **one** capability at a time::

    GET https://linkee.ac.cn/api/capabilities/detail?id=<uuid>&locale=zh-CN

Callers must pass an explicit capability UUID (or a detail URL that names
one); ``list`` / ``search`` / ``facets`` / ``releases`` / ``package`` are
never built here, and there is no pagination or enumeration helper.  Like
:mod:`.github_transport`, importing the module is inert: the HTTP getter is
an injectable ``http_get(url) -> (body, error)`` callable and the surfaces
layer decides whether to inject a real transport.

The response is normalised into the flat snapshot stored in
``sources.json`` and consumed offline at index-build time.  Every failure
mode is a fixed, token-free label (``http-404 (not found)``,
``invalid-json``, ``missing-fields:name,summary`` …) so diagnostics never
echo a response body, a header, or a URL query.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid as uuid_module
from typing import Any, Callable, Mapping

__all__ = [
    "DEFAULT_LOCALE",
    "DEFAULT_TIMEOUT_SECONDS",
    "DETAIL_ENDPOINT",
    "LINKEE_HOSTS",
    "MAX_RESPONSE_BYTES",
    "USER_AGENT",
    "default_https_get",
    "detail_url",
    "fetch_detail",
    "fetch_detail_via_https",
    "normalize_detail",
    "parse_capability_ref",
]

DETAIL_ENDPOINT = "https://linkee.ac.cn/api/capabilities/detail"
"""The only Linkee endpoint this module may request."""

DEFAULT_LOCALE = "zh-CN"
"""The locale sent for the one detail request (the snapshot keeps i18n)."""

DEFAULT_TIMEOUT_SECONDS = 15.0
"""Socket timeout; a detail fetch may never hang the registering command."""

MAX_RESPONSE_BYTES = 256 * 1024
"""Hard cap on one detail body; larger payloads report a truncated response."""

USER_AGENT = "opensquilla-market/0.5"
"""Stable User-Agent for the one explicit detail request."""

LINKEE_HOSTS = frozenset({"linkee.ac.cn", "www.linkee.ac.cn"})
"""Detail URLs must live on Linkee itself (no redirect or look-alike host)."""

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
_LOCALE_RE = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{2,8})*$")
_TAG_SPLIT_RE = re.compile(r"[,;，；、\s]+")
_MAX_TEXT = 4096
_MAX_NAME = 128
_MAX_SUMMARY = 1024
_MAX_TAGS = 24
_MAX_TAG_LENGTH = 64
_MAX_VERSION = 32

HttpGetter = Callable[[str], tuple[bytes, str]]
"""``http_get(url) -> (body_bytes, error)``; an empty error means success."""


# ---------------------------------------------------------------------------
# reference parsing (single capability only)
# ---------------------------------------------------------------------------


def parse_capability_ref(raw: object) -> tuple[str, str]:
    """Return ``(uuid, "")`` for one bare UUID or detail URL, else ``("", error)``.

    Accepted spellings: a canonical UUID, or an ``https`` URL on
    :data:`LINKEE_HOSTS` that carries exactly one ``id`` query parameter (or
    names the UUID as its last path segment).  A list, a comma/whitespace
    concatenation, a non-Linkee host, or a plain ``http`` URL is rejected:
    to honour the user agreement's ban on bulk crawling, only explicit
    single-capability lookups are accepted here.
    """

    if not isinstance(raw, str):
        return "", "expected a Linkee UUID or https://linkee.ac.cn detail URL"
    text = raw.strip()
    if not text:
        return "", "empty capability reference"
    if len(text) > 2048:
        return "", "capability reference is too long"
    if any(char.isspace() for char in text) or "," in text or "\u3001" in text:
        return "", "expected exactly one capability id (no lists)"

    low = text.lower()
    if low.startswith("uuid:"):
        text = text[5:].strip()
        low = text.lower()
    is_url = "://" in text
    if not is_url:
        candidate = _canonical_uuid(text)
        if candidate is None:
            return "", "not a Linkee capability UUID"
        return candidate, ""
    if not low.startswith("https://"):
        return "", "detail URL must use https"
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return "", "unparseable detail URL"
    if parts.scheme != "https":
        return "", "detail URL must use https"
    if parts.username or parts.password:
        return "", "detail URL must not carry credentials"
    host = (parts.hostname or "").lower()
    if host not in LINKEE_HOSTS:
        return "", "detail URL must point at linkee.ac.cn"
    query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    ids = query.get("id", [])
    if len(ids) > 1:
        return "", "detail URL must name exactly one capability id"
    if ids:
        candidate = _canonical_uuid(ids[0].strip())
        if candidate is None:
            return "", "detail URL carries a malformed capability id"
        return candidate, ""
    segment = parts.path.rstrip("/").rsplit("/", 1)[-1]
    candidate = _canonical_uuid(segment)
    if candidate is None:
        return "", "detail URL carries no capability id"
    return candidate, ""


def _canonical_uuid(raw: str) -> str | None:
    value = (raw or "").strip().lower()
    if not _UUID_RE.fullmatch(value):
        return None
    try:
        parsed = uuid_module.UUID(value)
    except (ValueError, AttributeError):
        return None
    if parsed.variant != uuid_module.RFC_4122:
        return None
    return str(parsed)


def detail_url(uuid: str) -> str:
    """The canonical human-facing detail page for one capability UUID."""

    return "https://linkee.ac.cn/capabilities/{}".format(uuid)


# ---------------------------------------------------------------------------
# the single request
# ---------------------------------------------------------------------------


def fetch_detail(
    uuid: str,
    http_get: HttpGetter,
    *,
    locale: str = DEFAULT_LOCALE,
    fetched_at: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """Fetch and normalise exactly one capability detail.

    Returns ``(snapshot, "")`` on success, else ``(None, error_label)``.
    Exactly one ``http_get`` call is made, and only to
    :data:`DETAIL_ENDPOINT` with one ``id`` and one ``locale`` parameter.
    The response body is capped, decoded as UTF-8 and parsed as JSON; missing
    optional fields fall back deterministically while ``missingFields``
    records what the upstream detail did not provide.
    """

    canonical = _canonical_uuid(str(uuid or ""))
    if canonical is None:
        return None, "invalid-id (expected a canonical Linkee UUID)"
    if not callable(http_get):
        raise TypeError("http_get must be callable")
    if not isinstance(locale, str) or not _LOCALE_RE.fullmatch(locale.strip()):
        return None, "invalid-locale"
    url = "{}?id={}&locale={}".format(
        DETAIL_ENDPOINT,
        urllib.parse.quote(canonical),
        urllib.parse.quote(locale.strip()),
    )
    body, error = http_get(url)
    if error:
        return None, _map_transport_error(str(error))
    if not isinstance(body, (bytes, bytearray)):
        return None, "invalid-response (expected bytes)"
    if len(body) > MAX_RESPONSE_BYTES:
        return None, "invalid-response (too large)"
    try:
        text = bytes(body).decode("utf-8")
    except UnicodeDecodeError:
        return None, "invalid-encoding (expected UTF-8)"
    try:
        payload = json.loads(text)
    except ValueError:
        return None, "invalid-json"
    if not isinstance(payload, Mapping):
        return None, "invalid-payload (expected a JSON object)"
    return normalize_detail(
        payload, canonical, locale=locale.strip(), fetched_at=fetched_at
    )


def fetch_detail_via_https(
    uuid: str,
    *,
    locale: str = DEFAULT_LOCALE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    http_get: HttpGetter | None = None,
    fetched_at: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """``fetch_detail`` wired to the stdlib HTTPS getter (the CLI default).

    Surfaces inject this explicitly; constructing the module never performs
    I/O.  Tests inject their own ``http_get`` (or ``fetch_detail`` directly)
    and never touch a socket.
    """

    getter = http_get if callable(http_get) else default_https_get(timeout=timeout)
    return fetch_detail(uuid, getter, locale=locale, fetched_at=fetched_at)


def default_https_get(*, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> HttpGetter:
    """Build the HTTPS getter used by ``sq market add-linkee``.

    Fixed labels only (``http-404``, ``network-error (TimeoutError)`` …), no
    request headers echoed, and no token: the detail endpoint is public and
    the market layer has nothing to authenticate.
    """

    if not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout must be a positive number")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    def http_get(url: str) -> tuple[bytes, str]:
        if not isinstance(url, str) or not url.startswith("https://"):
            return b"", "invalid-request (transport fetches https only)"
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            return b"", "http-{}".format(exc.code)
        except urllib.error.URLError as exc:
            return b"", "network-error ({})".format(type(exc.reason).__name__)
        except Exception as exc:  # noqa: BLE001 - the getter contract never raises
            return b"", "network-error ({})".format(type(exc).__name__)
        if len(body) > MAX_RESPONSE_BYTES:
            return b"", "invalid-response (truncated)"
        return body, ""

    return http_get


def _map_transport_error(error: str) -> str:
    """Fold transport labels into stable, user-locatable diagnostics."""

    text = error.strip()
    low = text.lower()
    if "403" in low:
        return "http-403 (forbidden)"
    if "404" in low:
        return "http-404 (not found)"
    if "429" in low:
        return "http-429 (rate limited)"
    if "5" in low and "http-5" in low:
        return "http-5xx (server error)"
    if "timeout" in low or "timed out" in low:
        return "network-timeout"
    if "truncated" in low or "too large" in low:
        return "invalid-response (too large)"
    if "invalid-request" in low:
        return "invalid-request (transport fetches https only)"
    return "transport-error ({})".format(text.split(" ", 1)[0] or "unknown")


# ---------------------------------------------------------------------------
# normalisation into the offline snapshot
# ---------------------------------------------------------------------------


def normalize_detail(
    payload: Mapping[str, Any],
    uuid: str,
    *,
    locale: str = DEFAULT_LOCALE,
    fetched_at: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """Flatten one detail payload into the snapshot stored in ``sources.json``.

    The upstream shape is defensive here: ``name`` / ``summary`` /
    ``description`` / ``latestVersion`` / ``catalogMetadata.tags`` /
    ``category|division|industry`` and a small ``i18n`` table are all read
    with fallbacks.  A payload carrying none of those identity fields is
    rejected as ``missing-fields`` rather than stored as an empty snapshot.
    """

    if not isinstance(payload, Mapping):
        return None, "invalid-payload (expected a JSON object)"

    raw_kind = _text(payload.get("kind"))
    if raw_kind and raw_kind.casefold() != "skill":
        return None, "invalid-kind (expected skill)"

    table = _i18n_fields(payload, locale)
    name = (
        _text(payload.get("name"))
        or _text(table.get("name"))
        or _text(payload.get("displayName"))
        or _text(payload.get("key"))
    )
    summary = _text(payload.get("summary")) or _text(table.get("summary"))
    description = _text(payload.get("description")) or _text(table.get("description"))
    raw_fields = [name, summary, description]
    if not any(raw_fields):
        return None, "missing-fields:name,summary,description"

    fallback_name = "Linkee skill {}".format(uuid[:8])
    name = _clip(name or summary or description or fallback_name, _MAX_NAME)
    if not summary:
        summary = description or name
    summary = _clip(summary, _MAX_SUMMARY)
    description = _clip(description or summary, _MAX_TEXT)

    version = _version(payload)
    tags = _tags(payload, locale)
    category = _first_text(
        payload.get("category"),
        payload.get("categories"),
        payload.get("division"),
        payload.get("industry"),
        _nested(payload, "catalogMetadata", "category"),
        _nested(payload, "catalogMetadata", "categories"),
        _nested(payload, "catalogMetadata", "division"),
        _nested(payload, "catalogMetadata", "industry"),
    )
    author = _author(payload.get("author"))

    missing: list[str] = []
    if not _text(payload.get("name")) and not _text(table.get("name")):
        missing.append("name")
    if not _text(payload.get("summary")) and not _text(table.get("summary")):
        missing.append("summary")
    if not _text(payload.get("description")) and not _text(table.get("description")):
        missing.append("description")
    if not version:
        missing.append("version")
    if not tags:
        missing.append("tags")
    if not category:
        missing.append("category")

    i18n = _snapshot_i18n(payload, locale, name, summary, description)
    snapshot: dict[str, Any] = {
        "uuid": uuid,
        "locale": locale,
        "fetchedAt": fetched_at,
        "name": name,
        "summary": summary,
        "description": description,
        "version": version,
        "tags": tags,
        "category": category,
        "author": author,
        "homepage": detail_url(uuid),
        "i18n": i18n,
        "missingFields": missing,
    }
    return snapshot, ""


def _i18n_fields(payload: Mapping[str, Any], locale: str) -> dict[str, str]:
    """Best-effort flat ``{name, summary, description}`` for one locale.

    The requested locale wins, then the payload's declared default locale,
    then ``en`` (and its regional variants), then the first well-formed
    translation table.  Fields are filled per field, so a locale that only
    translates ``summary`` does not hide the name from the next candidate.
    """

    raw = payload.get("i18n")
    out: dict[str, str] = {}
    if isinstance(raw, Mapping):
        translations = raw.get("translations")
        pools: list[Mapping[str, Any]] = []
        if isinstance(translations, Mapping):
            pools.append(translations)
        pools.append(raw)
        default = _text(raw.get("defaultLocale")) or _text(raw.get("default"))

        def table_for(tag: str) -> Mapping[str, Any] | None:
            if not tag or not _LOCALE_RE.fullmatch(tag):
                return None
            for pool in pools:
                value = pool.get(tag)
                if isinstance(value, Mapping):
                    return value
            return None

        def fill(table: Mapping[str, Any]) -> None:
            for field in ("name", "summary", "description"):
                if field not in out:
                    text = _text(table.get(field))
                    if text:
                        out[field] = text

        order: list[str] = []
        for tag in (locale, default, "en"):
            if isinstance(tag, str) and tag and tag not in order:
                order.append(tag)
        for pool in pools:
            for key in pool:
                if isinstance(key, str) and key.casefold().startswith("en-"):
                    if key not in order:
                        order.append(key)

        for tag in order:
            table = table_for(tag)
            if table is not None:
                fill(table)
            if len(out) == 3:
                break
        if len(out) < 3:
            for pool in pools:
                for key, value in pool.items():
                    if (
                        isinstance(key, str)
                        and _LOCALE_RE.fullmatch(key)
                        and isinstance(value, Mapping)
                    ):
                        fill(value)
                    if len(out) == 3:
                        break
                if len(out) == 3:
                    break
        if out:
            return out
    for field in ("name", "summary", "description"):
        localized = payload.get("{}En".format(field)) or payload.get(
            "{}_{}".format(field, "en")
        )
        text = _text(localized)
        if text:
            out[field] = text
    return out


def _snapshot_i18n(
    payload: Mapping[str, Any],
    locale: str,
    name: str,
    summary: str,
    description: str,
) -> dict[str, dict[str, str]]:
    """At least ``zh-CN`` + ``en`` name/summary entries (ADR 0005 shape)."""

    raw = payload.get("i18n")
    tables = raw.get("translations") if isinstance(raw, Mapping) else None
    source = tables if isinstance(tables, Mapping) else raw
    result: dict[str, dict[str, str]] = {}

    if isinstance(source, Mapping):
        for tag, value in source.items():
            if not isinstance(tag, str) or not _LOCALE_RE.fullmatch(tag):
                continue
            if not isinstance(value, Mapping):
                continue
            fields: dict[str, str] = {}
            i18n_name = _clip(_text(value.get("name")), _MAX_NAME)
            i18n_summary = _clip(
                _text(value.get("summary")) or _text(value.get("description")),
                _MAX_SUMMARY,
            )
            if i18n_name:
                fields["name"] = i18n_name
            if i18n_summary:
                fields["summary"] = i18n_summary
            if fields:
                result[tag] = fields

    base_name = _clip(name, _MAX_NAME)
    base_summary = _clip(summary, _MAX_SUMMARY)
    if locale not in result:
        fields = {}
        if base_name:
            fields["name"] = base_name
        if base_summary:
            fields["summary"] = base_summary
        if fields:
            result[locale] = fields
    if "en" not in result:
        english_name = _clip(_text(payload.get("nameEn")), _MAX_NAME) or base_name
        english_summary = (
            _clip(_text(payload.get("summaryEn")), _MAX_SUMMARY) or base_summary
        )
        fields = {}
        if english_name:
            fields["name"] = english_name
        if english_summary:
            fields["summary"] = english_summary
        if fields:
            result["en"] = fields
    return result


def _version(payload: Mapping[str, Any]) -> str:
    for key in ("latestVersion", "version"):
        raw = payload.get(key)
        if isinstance(raw, Mapping):
            raw = raw.get("version") or raw.get("value")
        text = _clip(_text(raw), _MAX_VERSION)
        if text:
            return text
    return ""


def _tags(payload: Mapping[str, Any], locale: str) -> list[str]:
    values: list[Any] = []
    for container in (payload, payload.get("catalogMetadata")):
        if not isinstance(container, Mapping):
            continue
        raw = container.get("tags") or container.get("keywords")
        if isinstance(raw, str):
            values.extend(raw.split())
        elif isinstance(raw, (list, tuple)):
            values.extend(raw)
    out: list[str] = []
    for value in values:
        text = _clip(_text(value), _MAX_TAG_LENGTH)
        if text and text not in out:
            out.append(text)
        if len(out) >= _MAX_TAGS:
            break
    return out


def _author(raw: Any) -> str:
    if isinstance(raw, Mapping):
        return _clip(
            _text(raw.get("name")) or _text(raw.get("displayName")), _MAX_NAME
        )
    return _clip(_text(raw), _MAX_NAME)


def _nested(payload: Mapping[str, Any], *keys: str) -> Any:
    value: Any = payload
    for key in keys:
        if not isinstance(value, Mapping):
            return ""
        value = value.get(key)
    return value


def _first_text(*values: Any) -> str:
    for value in values:
        text = _text(value)
        if text:
            return text
    return ""


def _text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, (list, tuple)):
        for item in value:
            text = _text(item)
            if text:
                return text
    return ""


def _clip(value: str, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]
