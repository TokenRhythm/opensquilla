"""SkillHub official cloud-market source: the priority skill index (SPEC-002 addendum).

SkillHub (``https://skillhub.cn``) is OpenSquilla's **priority cloud market**:
index builds read its public HTTPS API directly (never the vendor CLI) and emit
one ``kind=skill`` listing per skill, grouped under SkillHub's official 13
categories.  Listings are **metadata-only citations**:

* ``source.adapter`` is ``cite``, ``identifier`` is ``skillhub:<slug>`` and the
  homepage is the skill's page on skillhub.cn, so the GUI can show, search and
  cite a row without fabricating an artifact.  The strict
  ``contracts.is_installable`` stays false (``metadataOnly=True``), but the
  read surface reports the row as *operationally* installable: the catalog
  ``market.install`` entry point routes a ``skillhub:`` row through the hub's
  ``skillhub`` source, the same lazy download path the explicit
  ``sq market install-skillhub <slug>`` command uses;
* package bytes are only fetched by that install path, which rides the frozen
  hub source transaction (versioned resolution, redirect/size/digest checks,
  scan gate, journaled staging, lockfile) — an index build never downloads zips.

Indexing is **bounded by default**: the top :data:`DEFAULT_PER_CATEGORY` (100)
skills of each official category at the API's maximum page size, one page deep
(``per_category=100, page_size=100, max_pages=1`` ⇒ 13 requests).  The registry
table ``skillhub`` may override ``enabled``, ``priority``, ``per_category``,
``page_size``, ``max_pages``, ``sort_by`` and ``categories``.  A value of ``0``
disables that particular bound (unbounded per-category count, API-maximum page
size with continued paging, or no page cap) and must be an explicit config
choice: the hard caps in this module still apply, so a runaway build degrades
to a warning-sized index instead of an infinite crawl.

Failure isolation: a bad page (403/404/429/5xx/timeout/non-JSON/bad schema)
becomes a ``SKILLHUB_PAGE_FAILED`` warning and the next category continues; a
bad row is counted and skipped with one aggregate ``SKILLHUB_ROW_SKIPPED``
diagnostic; duplicate slugs are counted (first category in official order wins)
and reported once.  Only a build with zero listings and at least one failure
marks the source unavailable, so a partial outage never zeroes the catalog
silently.

The SkillHub API publishes no license field today: ``extra.skillhub.license``
stays empty and the listing flags ``licenseUnknown`` — a package's own LICENSE
is authoritative, and neither the index nor the CLI may imply an upstream
endorsement.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from opensquilla.market import categories, contracts
from opensquilla.market.contracts import Artifact, Diagnostic, ListingKind
from opensquilla.market.sources import local_filters as lf
from opensquilla.market.sources.base import (
    DiscoveryResult,
    DraftRecord,
    ListingDraft,
    normalize_id,
)
from opensquilla.market.sources.skillhub_http import (
    BASE_URL,
    DEFAULT_PAGE_SIZE,
    DEFAULT_SORT_BY,
    MAX_DESCRIPTION,
    MAX_NAME,
    MAX_SUMMARY,
    SLUG_RE,
    HttpGetter,
    SkillHubHttpError,
    clip,
    default_https_get,
    detail_url,
    fetch_list_page,
    normalize_row,
)

__all__ = [
    "DEFAULT_MAX_PAGES",
    "DEFAULT_PER_CATEGORY",
    "HARD_MAX_PAGES",
    "HARD_MAX_ROWS_PER_CATEGORY",
    "SKILLHUB_ADAPTER",
    "SkillHubOptions",
    "SkillHubSource",
]

SKILLHUB_ADAPTER = "skillhub"
"""Adapter column for SkillHub cloud-market listings."""

DEFAULT_PRIORITY = 100
"""Display/index priority: SkillHub ranks above every other source."""

DEFAULT_PER_CATEGORY = 100
DEFAULT_MAX_PAGES = 1
HARD_MAX_PAGES = 100
HARD_MAX_ROWS_PER_CATEGORY = 5000

_SOURCE_FILE = "skillhub@api.skillhub.cn"


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        folded = value.strip().casefold()
        if folded in ("1", "true", "yes", "on"):
            return True
        if folded in ("0", "false", "no", "off"):
            return False
    if isinstance(value, int):
        return bool(value)
    return default


def _as_int(value: Any, default: int, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= minimum else default


@dataclass(frozen=True)
class SkillHubOptions:
    """Registry-configurable bounds for one index build (all values are safe).

    ``enabled``/``priority`` decide whether and how prominently the source is
    wired; ``per_category`` (rows), ``page_size`` (rows per request) and
    ``max_pages`` (pages per category) are the three bounds.  ``0`` means "no
    bound from this knob" and is only honoured when written explicitly — the
    module hard caps still apply.
    """

    enabled: bool = True
    priority: int = DEFAULT_PRIORITY
    per_category: int = DEFAULT_PER_CATEGORY
    page_size: int = DEFAULT_PAGE_SIZE
    max_pages: int = DEFAULT_MAX_PAGES
    sort_by: str = DEFAULT_SORT_BY
    categories: tuple[str, ...] = categories.SKILL_CATEGORY_CODES
    base_url: str = BASE_URL

    @classmethod
    def from_mapping(cls, raw: object) -> SkillHubOptions:
        """Parse the registry's ``skillhub`` table tolerantly.

        Unknown keys are ignored, malformed numbers fall back to the defaults
        and a category list is intersected with the official taxonomy, so a
        typo can never index an arbitrary API category or crash the build.
        """

        entry = raw if isinstance(raw, Mapping) else {}
        requested = entry.get("categories")
        if isinstance(requested, (list, tuple)):
            wanted = {str(item).strip() for item in requested if str(item).strip()}
            selected = tuple(
                code for code in categories.SKILL_CATEGORY_CODES if code in wanted
            )
            category_tuple = selected or categories.SKILL_CATEGORY_CODES
        else:
            category_tuple = categories.SKILL_CATEGORY_CODES
        base_url = entry.get("base_url")
        base_text = str(base_url).strip() if isinstance(base_url, str) else ""
        return cls(
            enabled=_as_bool(entry.get("enabled"), True),
            priority=_as_int(entry.get("priority"), DEFAULT_PRIORITY),
            per_category=_as_int(entry.get("per_category"), DEFAULT_PER_CATEGORY),
            page_size=_as_int(entry.get("page_size"), DEFAULT_PAGE_SIZE),
            max_pages=_as_int(entry.get("max_pages"), DEFAULT_MAX_PAGES),
            sort_by=str(entry.get("sort_by") or DEFAULT_SORT_BY).strip()
            or DEFAULT_SORT_BY,
            categories=category_tuple,
            base_url=base_text or BASE_URL,
        )


class SkillHubSource:
    """Read-only index adapter over the official SkillHub HTTPS API.

    ``http_get`` is the same injectable transport the Linkee client uses:
    ``http_get(url) -> (body, error_label)``.  Tests inject a fixture map and
    exercise every failure shape without touching the network.
    """

    def __init__(
        self,
        options: SkillHubOptions | None = None,
        *,
        http_get: HttpGetter | None = None,
        fetched_at: str = "",
    ) -> None:
        self.id = SKILLHUB_ADAPTER
        self.options = options or SkillHubOptions()
        self.priority = self.options.priority
        self._http_get: HttpGetter = http_get or default_https_get
        self._fetched_at = str(fetched_at or "")
        # The build path probes every source once and then discovers it again;
        # the bounded index is the expensive part, so the second call reuses the
        # first result instead of re-paging the whole market.
        self._result: DiscoveryResult | None = None

    @classmethod
    def from_registry(
        cls,
        entry: object = None,
        *,
        http_get: HttpGetter | None = None,
        fetched_at: str = "",
    ) -> SkillHubSource:
        """Build from the registry's ``skillhub`` table (missing table = defaults)."""

        return cls(
            SkillHubOptions.from_mapping(entry),
            http_get=http_get,
            fetched_at=fetched_at,
        )

    @property
    def enabled(self) -> bool:
        return self.options.enabled

    # -- discovery ---------------------------------------------------------

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self) -> DiscoveryResult:
        if self._result is None:
            self._result = self._discover_once()
        return self._result

    def _discover_once(self) -> DiscoveryResult:
        options = self.options
        if not options.enabled:
            return DiscoveryResult(
                self.id,
                [],
                {"enabled": False, "categories": 0, "requests": 0, "listed": 0},
                [],
                ok=True,
                partial=False,
            )
        drafts: list[ListingDraft] = []
        notes: list[Diagnostic] = []
        seen: dict[str, str] = {}
        duplicates: list[str] = []
        requests = 0
        pages = 0
        rows_seen = 0
        invalid_rows = 0
        failures = 0
        request_page_size = options.page_size if options.page_size > 0 else DEFAULT_PAGE_SIZE
        row_budget = (
            options.per_category if options.per_category > 0 else HARD_MAX_ROWS_PER_CATEGORY
        )
        for category_key in options.categories:
            page = 1
            category_rows = 0
            while True:
                if options.max_pages > 0 and page > options.max_pages:
                    break
                if page > HARD_MAX_PAGES:
                    break
                try:
                    requests += 1
                    page_result = fetch_list_page(
                        base_url=options.base_url,
                        category=category_key,
                        page=page,
                        page_size=request_page_size,
                        sort_by=options.sort_by,
                        http_get=self._http_get,
                    )
                except SkillHubHttpError as exc:
                    failures += 1
                    notes.append(
                        Diagnostic(
                            "SKILLHUB_PAGE_FAILED",
                            f"SkillHub category {category_key!r} page {page} "
                            f"could not be read: {exc.message}",
                            severity="warning",
                            phase="SOURCE",
                            path=f"{_SOURCE_FILE}#{category_key}",
                            blocking=False,
                            hint="the rest of the market still builds; retry later",
                            details={
                                **exc.as_details(),
                                "category": category_key,
                                "page": page,
                            },
                        )
                    )
                    break
                pages += 1
                if not page_result.rows:
                    break
                for row in page_result.rows:
                    if category_rows >= row_budget:
                        break
                    rows_seen += 1
                    payload = self._payload(row, category_key)
                    if payload is None:
                        invalid_rows += 1
                        continue
                    slug = str(payload["extra"]["skillhub"]["slug"])
                    if slug in seen:
                        duplicates.append(slug)
                        continue
                    try:
                        listing, _problems = contracts.Listing.try_from_payload(payload)
                    except Exception:  # noqa: BLE001 - one bad row must not fail the source
                        invalid_rows += 1
                        continue
                    if listing is None or listing.kind is not ListingKind.SKILL:
                        invalid_rows += 1
                        continue
                    seen[slug] = category_key
                    record = DraftRecord(
                        source_file=_SOURCE_FILE,
                        row=len(drafts),
                        view=lf.RowView(
                            row_id=listing.id,
                            kind="skill",
                            display_id=slug,
                            category=str(payload["extra"].get("category") or ""),
                        ),
                        payload=payload,
                    )
                    drafts.append(ListingDraft(listing=listing, record=record))
                    category_rows += 1
                if page_result.exhausted or category_rows >= row_budget:
                    break
                page += 1
        if invalid_rows:
            notes.append(
                Diagnostic(
                    "SKILLHUB_ROW_SKIPPED",
                    f"{invalid_rows} SkillHub row(s) were skipped as unreadable",
                    severity="warning",
                    phase="SOURCE",
                    path=_SOURCE_FILE,
                    blocking=False,
                    hint="the upstream row shape may have changed",
                    details={"count": invalid_rows},
                )
            )
        if duplicates:
            notes.append(
                Diagnostic(
                    "SKILLHUB_DUPLICATE_SLUG",
                    f"{len(duplicates)} duplicate SkillHub slug(s) were collapsed",
                    severity="info",
                    phase="SOURCE",
                    path=_SOURCE_FILE,
                    blocking=False,
                    details={"count": len(duplicates), "samples": duplicates[:5]},
                )
            )
        ok = True
        if not drafts and failures:
            ok = False
            notes.append(
                Diagnostic(
                    "SKILLHUB_UNAVAILABLE",
                    "SkillHub API returned no usable listings "
                    f"({failures} failed request(s))",
                    severity="error",
                    phase="SOURCE",
                    path=_SOURCE_FILE,
                    blocking=True,
                    hint="check network/rate limit; `--no-skillhub` builds "
                    "without the cloud market",
                    details={"failedRequests": failures},
                )
            )
        audit: dict[str, Any] = {
            "enabled": True,
            "categories": len(options.categories),
            "requests": requests,
            "pages": pages,
            "rows": rows_seen,
            "listed": len(drafts),
            "skipped": invalid_rows,
            "duplicates": len(duplicates),
            "failedRequests": failures,
            "bounds": {
                "perCategory": options.per_category,
                "pageSize": options.page_size,
                "maxPages": options.max_pages,
            },
        }
        return DiscoveryResult(
            self.id,
            drafts,
            audit,
            notes,
            ok=ok,
            partial=bool(failures) and ok,
        )

    def materialize(self, draft: ListingDraft) -> Artifact:
        raise ValueError(
            "SkillHub listings are metadata-only citations: package bodies are "
            "installed through the hub transaction by "
            "`sq market install-skillhub <slug>`, so an index build never "
            "downloads a zip"
        )

    # -- mapping -----------------------------------------------------------

    def _payload(
        self, row: Mapping[str, Any], category_key: str
    ) -> dict[str, Any] | None:
        """Map one API row onto the SPEC-001 listing payload, or ``None``."""

        normalized = normalize_row(row)
        slug = str(normalized.get("slug") or "").strip()
        if not slug or not SLUG_RE.fullmatch(slug):
            return None
        name = clip(normalized.get("name"), MAX_NAME) or f"SkillHub skill {slug}"
        summary = (
            clip(normalized.get("summary"), MAX_SUMMARY)
            or clip(normalized.get("description"), MAX_SUMMARY)
            or name
        )
        description = clip(normalized.get("description"), MAX_DESCRIPTION) or summary
        tags = list(normalized.get("tags") or [])
        sub_categories = list(normalized.get("sub_categories") or [])
        category_code = categories.resolve_skill_category(
            category=normalized.get("category") or category_key,
            name=name,
            summary=summary,
            description=description,
            tags=tags,
            sub_categories=sub_categories,
        )
        i18n: dict[str, dict[str, str]] = {}
        description_zh = clip(normalized.get("description_zh"), MAX_SUMMARY)
        if description_zh:
            i18n["zh-CN"] = {"name": name, "summary": description_zh}
        i18n.setdefault("zh-CN", {"name": name, "summary": summary})
        i18n.setdefault("en", {"name": name, "summary": summary})
        homepage = detail_url(slug)
        license_text = str(normalized.get("license") or "").strip()
        skillhub_meta: dict[str, Any] = {
            "slug": slug,
            "category": str(normalized.get("category") or ""),
            "indexedCategory": category_key,
            "subCategories": sub_categories,
            "author": normalized.get("author") or {},
            "version": str(normalized.get("version") or ""),
            "downloads": int(normalized.get("downloads") or 0),
            "score": int(normalized.get("score") or 0),
            "homepage": homepage,
            "fetchedAt": self._fetched_at,
            # The public API publishes no license field: never imply one.  The
            # listing-level ``license`` stays "unknown" in that case, so the
            # read surface and the web UI can show the same disclaimer.
            "license": license_text,
            "licenseUnknown": not bool(license_text),
        }
        return {
            "id": normalize_id("skill", f"skillhub-{slug}"),
            "kind": "skill",
            "name": name,
            "summary": summary,
            "source": {
                "adapter": "cite",
                "identifier": f"skillhub:{slug}",
                "homepage": homepage,
                "metadataOnly": True,
            },
            "license": license_text or "unknown",
            "version": str(normalized.get("version") or ""),
            "tags": tags,
            "i18n": i18n,
            "extra": {
                "category": category_code,
                "description": description,
                "skillhub": skillhub_meta,
            },
        }
