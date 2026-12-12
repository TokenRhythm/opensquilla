"""Bounded HTTPS client for the official SkillHub cloud market (SPEC-002 addendum).

SkillHub (``https://skillhub.cn``) publishes a public JSON API that the
OpenSquilla market reads directly, without the vendor CLI:

* ``GET /api/skills?page=1&pageSize=100&sortBy=score[&category=<key>]`` — the
  paginated listing (``data.skills`` + ``data.total``), the same data the
  website renders.
* ``GET /api/v1/skills/{slug}`` — one skill's detail document.
* ``GET /api/v1/categories`` — the official category taxonomy.
* ``GET /api/v1/download?slug={slug}`` — a 302 to the versioned zip.  Index
  builds never call this: package bodies are only fetched by the explicit
  ``sq market install-skillhub`` path through the frozen hub source, so the
  digest/redirect/size policy stays in one place.

Everything here is deliberately boring and testable: the transport is an
injectable ``http_get(url) -> (body, error)`` callable (the same shape the
Linkee client uses), HTTPS-only with a host allowlist, a hard response cap, a
timeout, and JSON/schema parsing that raises :class:`SkillHubHttpError` with a
machine-readable code instead of leaking bodies or headers.  Diagnostics quote
the error label only.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ALLOWED_HOSTS",
    "BASE_URL",
    "CATEGORIES_PATH",
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SORT_BY",
    "DEFAULT_TIMEOUT_SECONDS",
    "DETAIL_PATH",
    "DOWNLOAD_PATH",
    "HttpGetter",
    "LIST_PATH",
    "ListPage",
    "MAX_DETAIL_BYTES",
    "MAX_LIST_BYTES",
    "MAX_PAGE_SIZE",
    "SkillHubHttpError",
    "api_detail_url",
    "categories_url",
    "default_https_get",
    "detail_url",
    "download_url",
    "fetch_categories",
    "fetch_detail",
    "fetch_list_page",
    "list_url",
    "normalize_detail",
    "normalize_row",
    "parse_list_page",
]

BASE_URL = "https://api.skillhub.cn"
"""Official API origin (HTTPS only)."""

MARKET_HOMEPAGE = "https://skillhub.cn"
"""Human-facing market origin; a skill's page is ``/skills/<slug>``."""

ALLOWED_HOSTS = frozenset({"api.skillhub.cn"})
"""Hosts the default transport will talk to.  A registry-supplied base URL is
still validated against this set before a request leaves the process."""

LIST_PATH = "/api/skills"
DETAIL_PATH = "/api/v1/skills/{slug}"
DOWNLOAD_PATH = "/api/v1/download"
CATEGORIES_PATH = "/api/v1/categories"

DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_PAGE_SIZE = 100
MAX_PAGE_SIZE = 100
"""The API's page ceiling; asking for more is a mistake, not a quota risk."""

DEFAULT_SORT_BY = "score"

MAX_LIST_BYTES = 8 * 1024 * 1024
"""A 100-row page carries long descriptions; 8 MiB is a generous ceiling."""

MAX_DETAIL_BYTES = 4 * 1024 * 1024

USER_AGENT = "opensquilla-market/0.6"

#: ``slug`` shape the API uses: one path-safe segment, never a slash.
SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

#: BCP-47-ish locale tags the listing i18n block accepts.
LOCALE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")

#: Field ceilings (kept small enough for a card, large enough for a paragraph).
MAX_NAME = 200
MAX_SUMMARY = 600
MAX_DESCRIPTION = 4096
MAX_TAG_LENGTH = 40
MAX_TAGS = 12
MAX_VERSION = 64

#: ``http_get(url) -> (body, error)``; ``error`` is a short label, never a body.
HttpGetter = Callable[[str], tuple[bytes, str]]


class SkillHubHttpError(Exception):
    """A SkillHub request failed in a way the caller must report, not crash.

    ``code`` is machine-readable (``invalid-url``, ``http-error``,
    ``invalid-json``, ``invalid-schema``, ``payload-too-large``, ``timeout``);
    ``label`` is the transport's short failure label (``http-429 (too many
    requests)``).  Neither ever contains a response body.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        path: str = "",
        hint: str = "",
        label: str = "",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.hint = hint
        self.label = label

    def as_details(self) -> dict[str, Any]:
        details: dict[str, Any] = {"error": self.code}
        if self.label:
            details["transport"] = self.label
        return details


@dataclass(frozen=True)
class ListPage:
    """One parsed list page."""

    rows: list[dict[str, Any]]
    total: int
    page: int
    page_size: int
    category: str = ""

    @property
    def exhausted(self) -> bool:
        """True when this page was the last one the API had to offer."""

        if not self.rows:
            return True
        if self.total > 0:
            return self.page * self.page_size >= self.total
        # No usable total: an under-full page is the only stop signal.
        return len(self.rows) < self.page_size


# ---------------------------------------------------------------------------
# URLs
# ---------------------------------------------------------------------------


def _origin(base_url: str) -> str:
    base = (base_url or BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "https":
        raise SkillHubHttpError(
            "invalid-url",
            "SkillHub requests must use https",
            hint="set the source base URL to https://api.skillhub.cn",
        )
    host = (parsed.hostname or "").casefold()
    if host not in ALLOWED_HOSTS:
        raise SkillHubHttpError(
            "invalid-url",
            "SkillHub requests must target api.skillhub.cn",
            hint="custom SkillHub mirrors are not supported",
            label=host,
        )
    return base


def list_url(
    *,
    base_url: str = BASE_URL,
    category: str = "",
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    sort_by: str = DEFAULT_SORT_BY,
) -> str:
    """Build one listing URL; ``page``/``page_size`` are clamped to sane bounds."""

    query: dict[str, str] = {
        "page": str(max(1, int(page))),
        "pageSize": str(max(1, min(int(page_size), MAX_PAGE_SIZE))),
    }
    if sort_by:
        query["sortBy"] = str(sort_by)
    if category:
        query["category"] = str(category)
    return _origin(base_url) + LIST_PATH + "?" + urllib.parse.urlencode(query)


def api_detail_url(slug: str, *, base_url: str = BASE_URL) -> str:
    """The JSON detail endpoint for one slug."""

    if not SLUG_RE.fullmatch(slug):
        raise SkillHubHttpError(
            "invalid-url",
            f"{slug!r} is not a valid SkillHub slug",
            hint="use the slug shown on skillhub.cn/skills/<slug>",
        )
    return _origin(base_url) + DETAIL_PATH.format(slug=urllib.parse.quote(slug))


def detail_url(slug: str) -> str:
    """The human-facing market page — the listing homepage, never an API URL."""

    return f"{MARKET_HOMEPAGE}/skills/{urllib.parse.quote(str(slug))}"


def download_url(slug: str, *, base_url: str = BASE_URL, version: str = "") -> str:
    """The archive endpoint (302 -> versioned zip); install path uses the hub."""

    if not SLUG_RE.fullmatch(slug):
        raise SkillHubHttpError(
            "invalid-url", f"{slug!r} is not a valid SkillHub slug"
        )
    query: dict[str, str] = {"slug": slug}
    if version:
        query["version"] = str(version)
    return _origin(base_url) + DOWNLOAD_PATH + "?" + urllib.parse.urlencode(query)


def categories_url(*, base_url: str = BASE_URL) -> str:
    return _origin(base_url) + CATEGORIES_PATH


# ---------------------------------------------------------------------------
# Default transport
# ---------------------------------------------------------------------------


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects on JSON reads so a 302 can never hop hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def default_https_get(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_LIST_BYTES,
) -> tuple[bytes, str]:
    """Fetch one SkillHub JSON document, returning ``(body, error_label)``.

    Only https, only :data:`ALLOWED_HOSTS`, no redirect traversal, a socket
    timeout and a hard byte cap.  Failures become short labels (``timeout``,
    ``http-429 (...).``) — callers report the label, never the body.
    """

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https":
        return b"", "invalid-url (https required)"
    if (parsed.hostname or "").casefold() not in ALLOWED_HOSTS:
        return b"", "invalid-url (host not allowed)"
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:  # status codes, incl. a refused 3xx
        reason = " ".join(str(exc.reason or "").split())[:120]
        return b"", f"http-{int(exc.code)} ({reason})" if reason else f"http-{int(exc.code)}"
    except TimeoutError:
        return b"", "timeout"
    except urllib.error.URLError as exc:  # DNS/TLS/socket level
        reason = " ".join(str(exc.reason or "").split())[:120]
        return b"", f"network-error ({reason})" if reason else "network-error"
    except OSError as exc:  # pragma: no cover - defensive
        return b"", f"network-error ({type(exc).__name__})"
    if len(body) > max_bytes:
        return b"", "payload-too-large"
    return body, ""


def _read_json(
    url: str,
    http_get: HttpGetter,
    *,
    max_bytes: int,
    path: str,
) -> Any:
    body, error = http_get(url)
    if error:
        raise SkillHubHttpError(
            "timeout" if error == "timeout" else "http-error",
            f"SkillHub request failed: {error}",
            path=path,
            hint="retry later; a 429 means the public rate limit was hit",
            label=error,
        )
    if len(body) > max_bytes:
        raise SkillHubHttpError(
            "payload-too-large",
            f"SkillHub response exceeded {max_bytes} bytes",
            path=path,
            hint="the upstream document is larger than a market listing allows",
        )
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SkillHubHttpError(
            "invalid-json",
            "SkillHub returned a non-JSON document",
            path=path,
            hint="the API may be behind a captive portal or maintenance page",
            label=type(exc).__name__,
        ) from exc


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def _version_value(value: Any) -> str:
    """Read a version from a plain string or the API's ``{version: ...}`` object."""

    if isinstance(value, Mapping):
        return _text(value.get("version"))
    return _text(value)


def clip(value: Any, limit: int) -> str:
    return _text(value)[:limit]


def _rows(payload: Mapping[str, Any]) -> Any:
    """The listing array under the API envelope (tolerates the documented shapes)."""

    data = payload.get("data")
    if isinstance(data, Mapping):
        for key in ("skills", "items", "list", "results"):
            rows = data.get(key)
            if isinstance(rows, (list, tuple)):
                return rows
        return None
    for key in ("skills", "items", "list", "results"):
        rows = payload.get(key)
        if isinstance(rows, (list, tuple)):
            return rows
    return None


def _total(payload: Mapping[str, Any]) -> int:
    data = _mapping(payload.get("data"))
    for source in (data, payload):
        for key in ("total", "totalCount", "count"):
            value = source.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return int(value)
    return 0


def _page_from_payload(
    payload: Any,
    *,
    category: str,
    page: int,
    page_size: int,
    path: str,
) -> ListPage:
    if not isinstance(payload, Mapping):
        raise SkillHubHttpError(
            "invalid-schema", "SkillHub listing page is not an object", path=path
        )
    rows = _rows(payload)
    if rows is None:
        raise SkillHubHttpError(
            "invalid-schema",
            "SkillHub listing page has no skills array",
            path=path,
            hint="the API returned an unexpected envelope",
        )
    return ListPage(
        rows=[dict(row) for row in rows if isinstance(row, Mapping)],
        total=_total(payload),
        page=max(1, int(page)),
        page_size=max(1, int(page_size)),
        category=category,
    )


def parse_list_page(
    body: bytes,
    *,
    category: str = "",
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    path: str = LIST_PATH,
) -> ListPage:
    """Parse and validate one listing page (raises on a broken envelope)."""

    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SkillHubHttpError(
            "invalid-json",
            "SkillHub listing page is not JSON",
            path=path,
            label=type(exc).__name__,
        ) from exc
    return _page_from_payload(
        payload, category=category, page=page, page_size=page_size, path=path
    )


def _category_value(value: Any) -> str:
    """A category may arrive as a key string or as ``{key,label}``."""

    if isinstance(value, str):
        return _text(value)
    if isinstance(value, Mapping):
        for key in ("key", "slug", "code", "id", "label", "name"):
            text = _text(value.get(key))
            if text:
                return text
    return ""


def _tag_names(value: Any) -> list[str]:
    """Tag list, or the string values of the API's tag dictionary."""

    if isinstance(value, Mapping):
        return _tags([item for key, item in value.items() if key != "latest"])
    return _tags(value)


def _tags(value: Any) -> list[str]:
    values: list[Any]
    if isinstance(value, (list, tuple)):
        values = list(value)
    elif isinstance(value, str):
        values = re.split(r"[,，;；|/]+", value)
    else:
        values = []
    out: list[str] = []
    for item in values:
        text = _text(item if isinstance(item, str) else _mapping(item).get("name"))
        if text and text not in out:
            out.append(text[:MAX_TAG_LENGTH])
        if len(out) >= MAX_TAGS:
            break
    return out


def _author(value: Any) -> dict[str, str]:
    if isinstance(value, Mapping):
        return {
            "name": clip(value.get("displayName") or value.get("name"), MAX_NAME),
            "username": clip(value.get("username") or value.get("slug"), MAX_NAME),
        }
    text = clip(value, MAX_NAME)
    return {"name": text, "username": ""} if text else {}


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().casefold() in ("1", "true", "yes")
    return False


def normalize_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Flatten one API row into the fields the market payload uses.

    Defensive by design: unknown shapes degrade to empty strings, never raise.
    ``slug`` is the only hard requirement and is validated by the caller.

    The API publishes no license field today; ``license`` stays empty and the
    listing says so explicitly (the package's own LICENSE is authoritative).
    """

    category_raw = _category_value(row.get("category") or row.get("categoryKey"))
    sub_categories = _tags(row.get("subCategories") or row.get("sub_categories"))
    return {
        "slug": _text(row.get("slug")),
        "name": clip(
            row.get("displayName") or row.get("name") or row.get("title"), MAX_NAME
        ),
        "summary": clip(
            row.get("summary") or row.get("shortDescription") or row.get("description"),
            MAX_SUMMARY,
        ),
        "description": clip(
            row.get("description") or row.get("content") or row.get("summary"),
            MAX_DESCRIPTION,
        ),
        # ``summary_zh`` stays a field of its own: the list endpoint normally
        # only exposes the (often English) ``summary``, while the detail
        # endpoint publishes the richer Chinese text the catalog card wants.
        # Falling back to ``summary`` here would make "is a Chinese summary
        # available?" unanswerable for callers, so only explicit keys count.
        "summary_zh": clip(
            row.get("summaryZh") or row.get("summary_zh") or row.get("zhSummary"),
            MAX_SUMMARY,
        ),
        "description_zh": clip(
            row.get("descriptionZh")
            or row.get("description_zh")
            or row.get("zhDescription")
            or row.get("summaryZh")
            or row.get("summary_zh"),
            MAX_SUMMARY,
        ),
        "category": category_raw,
        "sub_categories": sub_categories,
        "tags": _tag_names(row.get("tags")),
        "version": clip(
            _version_value(row.get("version"))
            or _version_value(row.get("latestVersion"))
            or _version_value(_mapping(row.get("tags")).get("latest")),
            MAX_VERSION,
        ),
        "author": _author(row.get("author") or row.get("owner")),
        "downloads": _int(row.get("downloads") or row.get("installCount")),
        "score": _int(row.get("score") or row.get("stars")),
        "license": clip(row.get("license") or row.get("licenseName"), MAX_VERSION),
        "verified": _bool(row.get("verified") or row.get("official")),
    }


def normalize_detail(payload: Any) -> dict[str, Any]:
    """Normalize a detail/document envelope onto the list-row field names."""

    if not isinstance(payload, Mapping):
        raise SkillHubHttpError(
            "invalid-schema", "SkillHub detail document is not an object"
        )
    document: dict[str, Any] = dict(payload)
    data = payload.get("data")
    if isinstance(data, Mapping):
        document.update(data)
    # The live detail document is flat (``slug``, ``latestVersion``,
    # ``skill``...); older envelopes wrap it in ``data``.  Either way the
    # nested ``skill`` object carries the row fields, so merge it last.
    document.update(_mapping(payload.get("skill")))
    if isinstance(data, Mapping):
        document.update(_mapping(data.get("skill")))
    normalized = normalize_row(document)
    fallback_source = payload
    for key in (
        "slug",
        "name",
        "summary",
        "description",
        "version",
        "summary_zh",
        "description_zh",
    ):
        if normalized.get(key):
            continue
        fallback = _text(fallback_source.get(key))
        if not fallback and isinstance(data, Mapping):
            fallback = _text(data.get(key))
        if fallback:
            limit = MAX_DESCRIPTION if key == "description" else MAX_SUMMARY
            normalized[key] = fallback[:limit]
    return normalized


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def fetch_list_page(
    *,
    base_url: str = BASE_URL,
    category: str = "",
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
    sort_by: str = DEFAULT_SORT_BY,
    http_get: HttpGetter = default_https_get,
) -> ListPage:
    """Fetch and parse one listing page."""

    url = list_url(
        base_url=base_url,
        category=category,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
    )
    payload = _read_json(url, http_get, max_bytes=MAX_LIST_BYTES, path=LIST_PATH)
    return _page_from_payload(
        payload,
        category=category,
        page=page,
        page_size=page_size,
        path=LIST_PATH,
    )


def fetch_detail(
    slug: str,
    *,
    base_url: str = BASE_URL,
    http_get: HttpGetter = default_https_get,
) -> dict[str, Any]:
    """Fetch one skill's detail document and normalize it."""

    url = api_detail_url(slug, base_url=base_url)
    payload = _read_json(url, http_get, max_bytes=MAX_DETAIL_BYTES, path=DETAIL_PATH)
    detail = normalize_detail(payload)
    if not detail.get("slug"):
        detail["slug"] = slug
    return detail


def fetch_categories(
    *,
    base_url: str = BASE_URL,
    http_get: HttpGetter = default_https_get,
) -> list[dict[str, str]]:
    """Fetch the official taxonomy as ``[{key,label}]`` in the published order."""

    url = categories_url(base_url=base_url)
    payload = _read_json(
        url, http_get, max_bytes=MAX_DETAIL_BYTES, path=CATEGORIES_PATH
    )
    rows: Any = payload
    if isinstance(payload, Mapping):
        data = payload.get("data")
        rows = data if isinstance(data, (list, tuple)) else _rows(payload)
    if not isinstance(rows, (list, tuple)):
        raise SkillHubHttpError(
            "invalid-schema", "SkillHub taxonomy has no category array"
        )
    out: list[dict[str, str]] = []
    for row in rows:
        if isinstance(row, Mapping):
            key = _category_value(row.get("key") or row.get("slug") or row.get("code"))
            if key:
                out.append(
                    {
                        "key": key,
                        "label": clip(row.get("label") or row.get("name"), MAX_NAME),
                        "label_zh": clip(
                            row.get("labelZh") or row.get("nameZh"), MAX_NAME
                        ),
                    }
                )
        elif isinstance(row, str) and row.strip():
            out.append({"key": row.strip(), "label": "", "label_zh": ""})
    return out
