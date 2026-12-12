"""SkillHub official API source: HTTPS URL builders, bounded pages, diagnostics.

Everything here runs against an injected ``http_get``/``fetcher`` so the suite
never touches the network; the same seam the runtime uses to pass
``default_https_get``.  The failure matrix pins the properties the market
builder relies on: one bad page/row never aborts the whole source, and a
completely unreachable SkillHub is an explicit failure instead of a silently
empty catalog.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_spec_004 import skill_listing  # noqa: E402

from opensquilla.market import categories, contracts, read_surface  # noqa: E402
from opensquilla.market.sources import skillhub_http  # noqa: E402
from opensquilla.market.sources.skillhub import (  # noqa: E402
    DEFAULT_HIDDEN_SLUGS,
    DEFAULT_MAX_DETAIL_REQUESTS,
    HARD_MAX_DETAIL_REQUESTS,
    HARD_MAX_PAGES,
    SHORT_SUMMARY_MAX_CHARS,
    SkillHubOptions,
    SkillHubSource,
)
from opensquilla.market.sources.skillhub_http import (  # noqa: E402
    MAX_PAGE_SIZE,
    SkillHubHttpError,
    api_detail_url,
    categories_url,
    detail_url,
    download_url,
    fetch_categories,
    fetch_detail,
    fetch_list_page,
    list_url,
    normalize_detail,
    normalize_row,
    parse_list_page,
)

OFFICIAL = categories.SKILL_CATEGORY_CODES
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    return tmp_path


def _row(slug: str, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "slug": slug,
        "displayName": slug.replace("-", " ").title(),
        "summary": f"summary for {slug}",
        "tags": ["demo"],
        "version": "1.0.0",
    }
    row.update(overrides)
    return row


def _page(rows: list[Mapping[str, Any]], total: int | None = None) -> bytes:
    payload: dict[str, Any] = {"data": {"skills": [dict(row) for row in rows]}}
    if total is not None:
        payload["data"]["total"] = total
    return json.dumps(payload).encode("utf-8")


def _detail(slug: str, **fields: Any) -> bytes:
    """One detail document in the live flat shape (with a nested ``skill``)."""

    payload: dict[str, Any] = {"slug": slug, **fields}
    payload.setdefault("skill", {"slug": slug})
    return json.dumps(payload).encode("utf-8")


class _Transport:
    """Records every URL and answers pages from a ``(category, page)`` map.

    Detail URLs (``/api/v1/skills/<slug>``) are answered from ``details``;
    an unlisted slug is a missing detail (404) so the suite exercises the
    fallback path by default and opts in to enrichment explicitly.
    """

    def __init__(
        self,
        pages: Mapping[tuple[str, int], Any],
        *,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        self.pages = dict(pages)
        self.details = dict(details or {})
        self.urls: list[str] = []
        self.detail_urls: list[str] = []

    def __call__(self, url: str) -> tuple[bytes, str]:
        if "/api/v1/skills/" in url:
            self.detail_urls.append(url)
            slug = url.rsplit("/", 1)[-1]
            answer = self.details.get(slug, (b"", "http-404 (not found)"))
            if isinstance(answer, tuple):
                return answer
            if callable(answer):
                return answer(slug)
            return (answer if isinstance(answer, bytes) else _detail(slug, **answer)), ""
        self.urls.append(url)
        query = url.split("?", 1)[1] if "?" in url else ""
        params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
        category = params.get("category", "")
        page = int(params.get("page", "1"))
        answer = self.pages.get((category, page), self.pages.get((category, -1), _page([])))
        if isinstance(answer, tuple):
            return answer
        if callable(answer):
            return answer(category, page)
        return (answer if isinstance(answer, bytes) else _page(answer), "")


def _source(transport: _Transport, **option_kwargs: Any) -> SkillHubSource:
    options = SkillHubOptions(
        categories=option_kwargs.pop("categories", OFFICIAL),
        **option_kwargs,
    )
    return SkillHubSource(options, http_get=transport, fetched_at="2026-12-05T00:00:00+00:00")


# ---------------------------------------------------------------------------
# options / registry table
# ---------------------------------------------------------------------------


def test_options_defaults_pin_the_official_market_bounds() -> None:
    options = SkillHubOptions()
    assert options.enabled is True
    assert options.priority == 100
    assert options.per_category == 100
    assert options.page_size == 100
    assert options.max_pages == 1
    assert options.sort_by == "score"
    assert options.categories == OFFICIAL
    assert len(options.categories) == 13
    assert "[[:punct:]]" not in str(options)


def test_from_mapping_reads_the_registry_table_and_clamps_categories() -> None:
    options = SkillHubOptions.from_mapping(
        {
            "enabled": "false",
            "priority": "7",
            "per_category": "250",
            "page_size": 1000,
            "max_pages": "0",
            "categories": ["ai-agent", "bogus", "education"],
        }
    )
    assert options.enabled is False
    assert options.priority == 7
    assert options.per_category == 250
    assert options.page_size == 1000
    assert options.max_pages == 0
    # only the official keys survive, in official order.
    assert options.categories == ("ai-agent", "education")

    defaults = SkillHubOptions.from_mapping("not-a-mapping")
    assert defaults == SkillHubOptions()
    tolerant = SkillHubOptions.from_mapping({"priority": "abc", "page_size": -3})
    assert tolerant.priority == 100 and tolerant.page_size == 100


def test_from_registry_missing_table_uses_defaults_and_disabled_skips_io() -> None:
    transport = _Transport({})
    assert SkillHubSource.from_registry(None, http_get=transport).options == SkillHubOptions()
    disabled = SkillHubSource.from_registry({"enabled": False}, http_get=transport)
    result = disabled.discover_result()
    assert result.ok is True and result.partial is False
    assert result.drafts == [] and transport.urls == []


# ---------------------------------------------------------------------------
# URL builders and HTTPS-only rule
# ---------------------------------------------------------------------------


def test_urls_are_the_official_endpoints() -> None:
    assert list_url(category="ai-agent", page=2, page_size=50).startswith(
        "https://api.skillhub.cn/api/skills?"
    )
    assert "category=ai-agent" in list_url(category="ai-agent")
    assert "sortBy=score" in list_url()
    assert api_detail_url("excel-helper") == "https://api.skillhub.cn/api/v1/skills/excel-helper"
    assert detail_url("excel-helper") == "https://skillhub.cn/skills/excel-helper"
    assert download_url("excel-helper") == (
        "https://api.skillhub.cn/api/v1/download?slug=excel-helper"
    )
    assert "version=1.2.3" in download_url("excel-helper", version="1.2.3")
    assert categories_url() == "https://api.skillhub.cn/api/v1/categories"


def test_page_size_is_clamped_to_the_public_maximum() -> None:
    assert f"pageSize={MAX_PAGE_SIZE}" in list_url(page_size=10_000)
    assert "pageSize=1" in list_url(page_size=0)


@pytest.mark.parametrize(
    "base_url",
    ["http://api.skillhub.cn", "https://evil.example.com", "https://api.skillhub.cn.evil.example"],
)
def test_non_official_or_plain_http_origins_are_refused(base_url: str) -> None:
    with pytest.raises(SkillHubHttpError) as caught:
        list_url(base_url=base_url)
    assert caught.value.code == "invalid-url"
    assert caught.value.message


@pytest.mark.parametrize("slug", ["", "bad slug", "../escape", "x" * 200])
def test_invalid_slugs_never_become_urls(slug: str) -> None:
    for builder in (api_detail_url, download_url):
        with pytest.raises(SkillHubHttpError) as caught:
            builder(slug)  # type: ignore[arg-type]
        assert caught.value.code == "invalid-url"


# ---------------------------------------------------------------------------
# transport failures and broken envelopes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "code"),
    [
        ("http-403 (forbidden)", "http-error"),
        ("http-404 (not found)", "http-error"),
        ("http-429 (too many requests)", "http-error"),
        ("http-500 (internal server error)", "http-error"),
        ("timeout", "timeout"),
    ],
)
def test_transport_labels_become_explicit_http_errors(label: str, code: str) -> None:
    with pytest.raises(SkillHubHttpError) as caught:
        fetch_list_page(http_get=lambda url: (b"", label))
    error = caught.value
    assert error.code == code
    assert label in error.message
    assert error.as_details()["transport"] == label


def test_broken_pages_are_explained_never_parsed_silently() -> None:
    with pytest.raises(SkillHubHttpError) as caught:
        fetch_list_page(http_get=lambda url: (b"<html>maintenance</html>", ""))
    assert caught.value.code == "invalid-json"

    with pytest.raises(SkillHubHttpError) as caught:
        fetch_list_page(http_get=lambda url: (b'{"data": {"skills": "nope"}}', ""))
    assert caught.value.code == "invalid-schema"

    with pytest.raises(SkillHubHttpError) as caught:
        fetch_list_page(http_get=lambda url: (b"[]", ""))
    assert caught.value.code == "invalid-schema"


def test_oversized_documents_are_refused_before_parse() -> None:
    body = b'{"data": {"skills": [], "total": 0}}' + b" " * (skillhub_http.MAX_LIST_BYTES + 1)
    with pytest.raises(SkillHubHttpError) as caught:
        fetch_list_page(http_get=lambda url: (body, ""))
    assert caught.value.code == "payload-too-large"


def test_parse_list_page_stops_on_total_or_short_page() -> None:
    first = parse_list_page(_page([_row("a"), _row("b")], total=5), page=1, page_size=2)
    assert first.exhausted is False and first.total == 5
    last = parse_list_page(_page([_row("e")], total=5), page=3, page_size=2)
    assert last.exhausted is True
    untotalled = parse_list_page(_page([_row("a")]), page=1, page_size=2)
    assert untotalled.total == 0 and untotalled.exhausted is True


# ---------------------------------------------------------------------------
# row/detail normalization
# ---------------------------------------------------------------------------


def test_normalize_row_is_defensive_and_keeps_the_chinese_fields() -> None:
    normalized = normalize_row(
        {
            "slug": "excel-helper",
            "displayName": "Excel 表格助手",
            "summary": "build spreadsheets",
            "descriptionZh": "生成与整理表格",
            "category": {"key": "office-efficiency", "label": "办公效率"},
            "subCategories": ["数据分析", "报表"],
            "tags": "表格，excel；报表",
            "version": "2.1.0",
            "author": {"name": "秋酿"},
            "downloads": "123",
            "verified": "true",
        }
    )
    assert normalized["name"] == "Excel 表格助手"
    assert normalized["description_zh"] == "生成与整理表格"
    assert normalized["category"] == "office-efficiency"
    assert normalized["sub_categories"] == ["数据分析", "报表"]
    assert normalized["tags"] == ["表格", "excel", "报表"]
    assert normalized["downloads"] == 123 and normalized["verified"] is True


def test_detail_and_categories_normalize_the_current_envelopes() -> None:
    detail_transport = _Transport({})
    body = json.dumps(
        {"data": {"skill": {"slug": "dev-god", "displayName": "Dev God", "version": "1.2.4"}}}
    ).encode()
    info = fetch_detail("dev-god", http_get=lambda url: (body, ""))
    assert info["slug"] == "dev-god" and info["version"] == "1.2.4"

    categories_body = json.dumps(
        {"data": [{"key": "ai-agent", "label": "AI Agent", "labelZh": "智能体"}]}
    ).encode()
    rows = fetch_categories(http_get=lambda url: (categories_body, ""))
    assert rows == [{"key": "ai-agent", "label": "AI Agent", "label_zh": "智能体"}]
    assert detail_transport.urls == []

    with pytest.raises(SkillHubHttpError) as caught:
        normalize_detail("not-an-envelope")
    assert caught.value.code == "invalid-schema"


# ---------------------------------------------------------------------------
# bounded, resumable discovery
# ---------------------------------------------------------------------------


def test_one_bounded_page_per_category_is_the_default() -> None:
    transport = _Transport(
        {("office-efficiency", 1): _page([_row(f"pack-{i}") for i in range(100)], total=500)}
    )
    source = _source(transport, categories=("office-efficiency",))
    result = source.discover_result()
    assert len(result.drafts) == 100
    assert len(transport.urls) == 1
    assert "category=office-efficiency" in transport.urls[0]
    assert result.audit["requests"] == 1 and result.audit["bounds"]["maxPages"] == 1


def test_pagination_honours_per_category_and_max_pages() -> None:
    pages = {
        ("data-analysis", 1): _page([_row(f"d-{i}") for i in range(100)], total=250),
        ("data-analysis", 2): _page([_row(f"d-{i}") for i in range(100, 200)], total=250),
        ("data-analysis", 3): _page([_row(f"d-{i}") for i in range(200, 250)], total=250),
    }
    transport = _Transport(pages)
    source = _source(
        transport, categories=("data-analysis",), per_category=250, page_size=100, max_pages=3
    )
    result = source.discover_result()
    assert len(result.drafts) == 250
    assert result.audit["requests"] == 3 and result.audit["pages"] == 3
    assert [url.split("page=")[1].split("&")[0] for url in transport.urls] == ["1", "2", "3"]


def test_zero_bounds_mean_no_knob_but_the_hard_caps_stay() -> None:
    transport = _Transport({("education", -1): _page([_row("edu-1")])})
    source = _source(
        transport, categories=("education",), per_category=0, page_size=0, max_pages=0
    )
    result = source.discover_result()
    assert result.ok and len(result.drafts) == 1
    # one short page is a natural stop: no extra requests, no hard-cap scan.
    assert len(transport.urls) == 1
    assert result.audit["bounds"] == {"perCategory": 0, "pageSize": 0, "maxPages": 0}
    assert HARD_MAX_PAGES > 0


def test_a_bad_page_does_not_kill_the_source() -> None:
    transport = _Transport(
        {
            ("ai-agent", 1): _page([_row("agent-helper")]),
            ("design-media", 1): (b"", "http-429 (too many requests)"),
        }
    )
    source = _source(transport, categories=("ai-agent", "design-media"))
    result = source.discover_result()
    assert result.ok is True and result.partial is True
    assert [draft.listing.source.identifier for draft in result.drafts] == [
        "skillhub:agent-helper"
    ]
    failed = [note for note in result.diagnostics if note.code == "SKILLHUB_PAGE_FAILED"]
    assert len(failed) == 1
    assert failed[0].severity == "warning" and failed[0].blocking is False
    assert failed[0].details["category"] == "design-media"
    assert "429" in failed[0].message


def test_an_unreachable_market_is_an_explicit_failure() -> None:
    transport = _Transport({("pay-skill", 1): (b"", "timeout")})
    source = _source(transport, categories=("pay-skill",))
    result = source.discover_result()
    assert result.ok is False and result.partial is False
    assert result.drafts == []
    blocking = [note for note in result.diagnostics if note.code == "SKILLHUB_UNAVAILABLE"]
    assert blocking and blocking[0].blocking is True
    assert "no-skillhub" in blocking[0].hint


def test_bad_rows_and_duplicates_are_counted_not_fatal() -> None:
    # Raw JSON because one row is deliberately not an object at all.
    page = json.dumps(
        {
            "data": {
                "skills": [
                    _row("good-one"),
                    {"displayName": "no slug"},
                    _row("bad slug"),
                    _row("good-one"),
                    "not-a-mapping",
                ],
                "total": 5,
            }
        }
    ).encode("utf-8")
    transport = _Transport({("life-service", 1): page})
    source = _source(transport, categories=("life-service",))
    result = source.discover_result()
    assert result.ok is True
    assert [draft.listing.source.identifier for draft in result.drafts] == [
        "skillhub:good-one"
    ]
    skipped = next(note for note in result.diagnostics if note.code == "SKILLHUB_ROW_SKIPPED")
    assert skipped.details["count"] == 2
    duplicates = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_DUPLICATE_SLUG"
    )
    assert duplicates.details == {"count": 1, "samples": ["good-one"]}
    assert result.audit["skipped"] == 2 and result.audit["duplicates"] == 1


def test_duplicate_slugs_across_categories_collapse_to_one_listing() -> None:
    transport = _Transport(
        {
            ("ai-agent", 1): _page([_row("shared-slug")]),
            ("education", 1): _page([_row("shared-slug")]),
        }
    )
    source = _source(transport, categories=("ai-agent", "education"))
    result = source.discover_result()
    assert len(result.drafts) == 1
    assert result.drafts[0].listing.extra["skillhub"]["indexedCategory"] == "ai-agent"


def test_discover_result_is_memoised_for_the_probe_then_build_cycle() -> None:
    transport = _Transport({("professional", 1): _page([_row("legal-helper")])})
    source = _source(transport, categories=("professional",))
    first = source.discover_result()
    second = source.discover_result()
    assert first is second and len(transport.urls) == 1


# ---------------------------------------------------------------------------
# payload contract (metadata-only citation + official taxonomy)
# ---------------------------------------------------------------------------


def test_payload_is_a_metadata_only_official_citation() -> None:
    transport = _Transport(
        {
            ("office-efficiency", 1): _page(
                [
                    _row(
                        "excel-helper",
                        displayName="Excel 表格助手",
                        summary="生成与整理表格",
                        descriptionZh="按你的需求生成与整理表格",
                        category="office-efficiency",
                        version="2.1.0",
                        author={"name": "秋酿"},
                    )
                ]
            )
        }
    )
    listing = _source(transport, categories=("office-efficiency",)).discover()[0].listing
    assert listing.id == "skill.skillhub-excel-helper"
    assert listing.source.adapter.value == "cite"
    assert listing.source.identifier == "skillhub:excel-helper"
    assert listing.source.homepage == "https://skillhub.cn/skills/excel-helper"
    assert listing.source.extra["metadataOnly"] is True
    assert listing.artifact is None
    # Strict contract: no artifact ⇒ not installable by SPEC-001 §4.  The
    # install entry point still fulfils the row through the hub's skillhub
    # source, so the read surface reports it as operationally installable.
    assert listing.installable is False
    assert contracts.is_operationally_installable(listing) is True
    assert contracts.skillhub_slug(listing) == "excel-helper"
    assert listing.license == "unknown"
    assert listing.extra["category"] == "office-efficiency"
    assert listing.extra["skillhub"]["licenseUnknown"] is True
    assert listing.i18n["zh-CN"]["summary"] == "按你的需求生成与整理表格"
    assert listing.i18n["en"]["summary"] == "生成与整理表格"


def test_missing_category_is_classified_and_misfits_fall_to_other() -> None:
    transport = _Transport(
        {
            ("education", 1): _page(
                [
                    # No category from the API: the row's own text classifies.
                    _row("slides-for-class", displayName="课堂讲义生成", summary="生成课件与教案"),
                    # An explicit but unrecognizable category is not silently
                    # replaced by the indexed hint: the row's own category is
                    # the strongest signal, and when it cannot be folded the
                    # row is honestly reported as 91-Other.
                    _row(
                        "opaque",
                        displayName="Opaque Utility",
                        summary="does many things",
                        category="30-Unknown-Public-Bucket",
                    ),
                ]
            )
        }
    )
    by_slug = {
        draft.listing.source.identifier: draft.listing
        for draft in _source(transport, categories=("education",)).discover()
    }
    assert by_slug["skillhub:slides-for-class"].extra["category"] == "education"
    assert by_slug["skillhub:opaque"].extra["category"] == "91-Other"
    # The retired 90 bucket never comes back for an unclassifiable row.
    for listing in by_slug.values():
        assert "90-Uncategorized" not in str(listing.extra["category"])


def test_materialize_refuses_to_download_at_index_time() -> None:
    transport = _Transport({("ai-agent", 1): _page([_row("agent-helper")])})
    source = _source(transport, categories=("ai-agent",))
    draft = source.discover()[0]
    with pytest.raises(ValueError) as caught:
        source.materialize(draft)
    assert "install-skillhub" in str(caught.value)


# ---------------------------------------------------------------------------
# short-summary enrichment (detail document) and the local denylist
# ---------------------------------------------------------------------------


def test_short_list_summaries_are_enriched_from_the_detail_document() -> None:
    transport = _Transport(
        {
            ("office-efficiency", 1): _page(
                [
                    _row("named-only", displayName="Named Only", summary="Named Only"),
                    _row("teaser", displayName="Teaser", summary="表格"),
                    _row(
                        "already-rich",
                        displayName="Already Rich",
                        summary="already a long enough market summary",
                    ),
                ]
            )
        },
        details={
            "named-only": _detail(
                "named-only", summary_zh="生成与整理表格，支持批量排版与导出报告"
            ),
            "teaser": _detail("teaser", description_zh="按需生成表格并整理成可交付的报表"),
        },
    )
    result = _source(transport, categories=("office-efficiency",)).discover_result()
    by_id = {draft.listing.source.identifier: draft.listing for draft in result.drafts}
    assert by_id["skillhub:named-only"].summary == (
        "生成与整理表格，支持批量排版与导出报告"
    )
    assert by_id["skillhub:teaser"].summary == "按需生成表格并整理成可交付的报表"
    # A summary that is already rich enough never pays for a detail request.
    assert by_id["skillhub:already-rich"].summary == "already a long enough market summary"
    assert [url.rsplit("/", 1)[-1] for url in transport.detail_urls] == [
        "named-only",
        "teaser",
    ]
    assert result.audit["detailRequests"] == 2
    assert result.audit["detailEnhanced"] == 2
    assert result.audit["detailFailures"] == 0
    # The Chinese card surface follows the enriched summary.
    assert by_id["skillhub:named-only"].i18n["zh-CN"]["summary"] == (
        "生成与整理表格，支持批量排版与导出报告"
    )


def test_detail_fields_are_tried_in_the_documented_summary_priority() -> None:
    transport = _Transport(
        {
            ("data-analysis", 1): _page(
                [
                    _row("zh-summary", summary="短摘要"),
                    _row("zh-description", summary="短摘要"),
                    _row("en-description", summary="short"),
                    _row("en-summary", summary="short"),
                ]
            )
        },
        details={
            "zh-summary": _detail(
                "zh-summary",
                summary_zh="中文摘要优先",
                description_zh="中文描述兜底",
                description="english description",
            ),
            "zh-description": _detail(
                "zh-description",
                description_zh="中文描述兜底",
                description="english description",
            ),
            "en-description": _detail(
                "en-description", description="a longer English description from detail"
            ),
            "en-summary": _detail(
                "en-summary", summary="a longer summary from the detail document"
            ),
        },
    )
    result = _source(transport, categories=("data-analysis",)).discover_result()
    by_id = {draft.listing.source.identifier: draft.listing for draft in result.drafts}
    assert by_id["skillhub:zh-summary"].summary == "中文摘要优先"
    assert by_id["skillhub:zh-description"].summary == "中文描述兜底"
    assert by_id["skillhub:en-description"].summary == (
        "a longer English description from detail"
    )
    assert by_id["skillhub:en-summary"].summary == (
        "a longer summary from the detail document"
    )
    assert result.audit["detailEnhanced"] == 4


def test_detail_failures_keep_the_list_summary_and_never_retry() -> None:
    transport = _Transport(
        {
            ("ai-agent", 1): _page(
                [
                    _row("gone", displayName="Gone", summary="Gone"),
                    _row("slow", displayName="Slow", summary="Slow"),
                    _row("mangled", displayName="Mangled", summary="Mangled"),
                ]
            )
        },
        details={
            "gone": (b"", "http-404 (not found)"),
            "slow": (b"", "timeout"),
            "mangled": b"<html>not json</html>",
        },
    )
    result = _source(transport, categories=("ai-agent",)).discover_result()
    assert result.ok is True and result.partial is False
    assert [draft.listing.summary for draft in result.drafts] == [
        "Gone",
        "Slow",
        "Mangled",
    ]
    # One attempt per row: a failure never multiplies the request count.
    assert len(transport.detail_urls) == 3
    assert len(set(transport.detail_urls)) == 3
    assert result.audit["detailRequests"] == 3
    assert result.audit["detailFailures"] == 3
    assert result.audit["detailEnhanced"] == 0
    failed = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_DETAIL_FAILED"
    )
    assert failed.severity == "warning" and failed.blocking is False
    assert failed.details["count"] == 3
    assert failed.details["codes"] == {
        "http-error": 1,
        "timeout": 1,
        "invalid-json": 1,
    }
    assert [note for note in result.diagnostics if note.blocking] == []


def test_a_sparse_detail_document_does_not_degrade_the_list_summary() -> None:
    transport = _Transport(
        {
            ("education", 1): _page(
                [_row("sparse", displayName="Sparse", summary="Sparse")]
            )
        },
        details={"sparse": _detail("sparse")},
    )
    result = _source(transport, categories=("education",)).discover_result()
    assert result.drafts[0].listing.summary == "Sparse"
    assert result.audit["detailRequests"] == 1
    assert result.audit["detailEnhanced"] == 0
    assert result.audit["detailFailures"] == 0


def test_a_duplicated_short_row_is_enriched_once_across_categories() -> None:
    transport = _Transport(
        {
            ("ai-agent", 1): _page([_row("short-one", summary="短")]),
            ("education", 1): _page([_row("short-one", summary="短")]),
        },
        details={"short-one": _detail("short-one", summary_zh="一份跨分类的富摘要")},
    )
    result = _source(transport, categories=("ai-agent", "education")).discover_result()
    assert len(result.drafts) == 1
    assert result.drafts[0].listing.summary == "一份跨分类的富摘要"
    assert len(transport.detail_urls) == 1
    assert result.audit["detailRequests"] == 1 and result.audit["duplicates"] == 1


def test_detail_requests_are_capped_and_audited() -> None:
    rows = [_row(f"short-{i}", summary=f"short {i}") for i in range(6)]
    transport = _Transport(
        {("engineering", 1): _page(rows)},
        details={f"short-{i}": (b"", "http-429 (slow down)") for i in range(6)},
    )
    result = _source(
        transport, categories=("engineering",), max_detail_requests=3
    ).discover_result()
    assert len(result.drafts) == 6
    assert len(transport.detail_urls) == 3
    assert result.audit["detailRequests"] == 3
    assert result.audit["detailFailures"] == 3
    assert result.audit["detailBudget"] == 3
    limit = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_DETAIL_LIMIT"
    )
    assert limit.details == {"count": 3, "budget": 3}


def test_a_failed_list_page_makes_no_detail_requests() -> None:
    transport = _Transport({("pay-skill", 1): (b"", "http-429 (slow down)")})
    result = _source(transport, categories=("pay-skill",)).discover_result()
    assert result.ok is False
    assert transport.detail_urls == []
    assert result.audit["detailRequests"] == 0


def test_detail_budget_defaults_are_bounded() -> None:
    assert DEFAULT_MAX_DETAIL_REQUESTS == 200
    assert HARD_MAX_DETAIL_REQUESTS == 500
    assert HARD_MAX_DETAIL_REQUESTS > DEFAULT_MAX_DETAIL_REQUESTS
    assert SHORT_SUMMARY_MAX_CHARS == 12
    options = SkillHubOptions()
    assert options.max_detail_requests == DEFAULT_MAX_DETAIL_REQUESTS
    assert SkillHubOptions.from_mapping({"max_detail_requests": "12"}).max_detail_requests == 12
    # ``0`` means "no knob" and falls back to the hard cap, never unbounded.
    zero = SkillHubOptions.from_mapping({"max_detail_requests": 0})
    assert zero.max_detail_requests == 0
    assert SkillHubOptions.from_mapping({"max_detail_requests": -1}).max_detail_requests == 200


def test_a_registry_detail_budget_above_the_hard_cap_is_clamped() -> None:
    row_count = HARD_MAX_DETAIL_REQUESTS + 5
    rows = [
        _row(f"short-{i:03d}", displayName=f"Skill {i}", summary=f"t{i}")
        for i in range(row_count)
    ]
    transport = _Transport(
        {("education", 1): _page(rows)},
        details={
            f"short-{i:03d}": _detail(
                f"short-{i:03d}", summary_zh=f"一段更完整的技能摘要 {i}"
            )
            for i in range(row_count)
        },
    )
    options = SkillHubOptions.from_mapping(
        {
            "categories": ["education"],
            "per_category": 0,
            "page_size": 1000,
            "max_pages": 1,
            "max_detail_requests": 550,
        }
    )
    # The registry value is parsed as written; the hard cap is enforced when the
    # discovery loop spends it, so a stray 550 can never multiply traffic.
    assert options.max_detail_requests == 550
    result = SkillHubSource(options, http_get=transport).discover_result()
    assert result.ok is True
    assert len(result.drafts) == row_count
    assert result.audit["detailBudget"] == HARD_MAX_DETAIL_REQUESTS
    assert result.audit["detailRequests"] == HARD_MAX_DETAIL_REQUESTS
    assert result.audit["detailEnhanced"] == HARD_MAX_DETAIL_REQUESTS
    assert len(transport.detail_urls) == HARD_MAX_DETAIL_REQUESTS
    limit = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_DETAIL_LIMIT"
    )
    assert limit.details == {"count": 5, "budget": HARD_MAX_DETAIL_REQUESTS}


def test_the_placeholder_skill_is_hidden_by_default_and_never_listed() -> None:
    assert DEFAULT_HIDDEN_SLUGS == frozenset({"123"})
    assert SkillHubOptions().hidden_slugs == DEFAULT_HIDDEN_SLUGS
    transport = _Transport(
        {
            ("life-service", 1): _page(
                [
                    _row("123", displayName="测试", summary="测试"),
                    _row("real-skill"),
                ]
            )
        }
    )
    result = _source(transport, categories=("life-service",)).discover_result()
    assert [draft.listing.source.identifier for draft in result.drafts] == [
        "skillhub:real-skill"
    ]
    # Neither the catalog nor the detail budget is spent on a hidden row.
    assert transport.detail_urls == []
    hidden = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_HIDDEN_SLUG"
    )
    assert hidden.severity == "info" and hidden.blocking is False
    assert hidden.details["count"] == 1 and hidden.details["samples"] == ["123"]
    assert result.audit["hidden"] == 1 and result.audit["skipped"] == 1
    assert result.audit["rows"] == 2
    assert (
        result.audit["listed"] + result.audit["skipped"] + result.audit["duplicates"]
        == result.audit["rows"]
    )


def test_registry_hidden_slugs_append_or_replace_the_default() -> None:
    appended = SkillHubOptions.from_mapping(
        {"hidden_slugs": ["trash-1", " 456 ", "bad slug", 789]}
    )
    assert appended.hidden_slugs == frozenset({"123", "trash-1", "456", "789"})
    single = SkillHubOptions.from_mapping({"hidden_slugs": "single-slug"})
    assert single.hidden_slugs == frozenset({"123", "single-slug"})
    malformed = SkillHubOptions.from_mapping({"hidden_slugs": "not a list"})
    assert malformed.hidden_slugs == DEFAULT_HIDDEN_SLUGS
    replaced = SkillHubOptions.from_mapping(
        {"hidden_slugs": ["junk"], "hidden_slugs_mode": "replace"}
    )
    assert replaced.hidden_slugs == frozenset({"junk"})
    assert SkillHubOptions.from_mapping(
        {"hidden_slugs": ["junk"], "hidden_slugs_mode": "REPLACE"}
    ).hidden_slugs == frozenset({"junk"})
    # An unknown mode is not guessed: it falls back to the protective default.
    unknown = SkillHubOptions.from_mapping(
        {"hidden_slugs": ["junk"], "hidden_slugs_mode": "sometimes"}
    )
    assert unknown.hidden_slugs == frozenset({"123", "junk"})
    # The built-in entry survives the default (append) mode even when the
    # registry config is otherwise unrelated.
    assert SkillHubOptions.from_mapping({"enabled": True}).hidden_slugs == frozenset({"123"})


def test_configured_hidden_slugs_filter_rows_and_are_audited() -> None:
    transport = _Transport(
        {
            ("ai-agent", 1): _page(
                [_row("trash-1"), _row("123"), _row("keeper")]
            )
        }
    )
    source = _source(
        transport,
        categories=("ai-agent",),
        hidden_slugs=frozenset({"123", "trash-1"}),
    )
    result = source.discover_result()
    assert [draft.listing.source.identifier for draft in result.drafts] == [
        "skillhub:keeper"
    ]
    assert result.audit["hidden"] == 2 and result.audit["skipped"] == 2
    assert result.audit["invalid"] == 0
    hidden = next(
        note for note in result.diagnostics if note.code == "SKILLHUB_HIDDEN_SLUG"
    )
    assert hidden.details["count"] == 2


def test_normalize_detail_keeps_summary_zh_as_its_own_field() -> None:
    detail = normalize_detail(
        {"slug": "dev-god", "summary_zh": "中文摘要", "description_zh": "中文描述"}
    )
    assert detail["summary_zh"] == "中文摘要"
    assert detail["description_zh"] == "中文描述"
    # A detail that only publishes summary_zh still fills the legacy zh field.
    only_zh = normalize_detail({"data": {"skill": {"slug": "x", "summary_zh": "只有摘要"}}})
    assert only_zh["summary_zh"] == "只有摘要"
    assert only_zh["description_zh"] == "只有摘要"


# ---------------------------------------------------------------------------
# read surface: priority + selection + report
# ---------------------------------------------------------------------------


def test_skillhub_rows_report_their_own_source_and_sort_first() -> None:
    helper = skill_listing(
        sha256="0" * 64,
        id="skill.skillhub-excel-helper",
        kind="skill",
        name="Excel Helper",
        summary="alpha spreadsheet",
        source={
            "adapter": "cite",
            "identifier": "skillhub:excel-helper",
            "homepage": "https://skillhub.cn/skills/excel-helper",
            "metadataOnly": True,
        },
        artifact=None,
    )
    tap = skill_listing(
        sha256="0" * 64,
        id="skill.aaa",
        kind="skill",
        name="AAA",
        summary="alpha spreadsheet",
    )
    # The official market is promoted by default (SOURCE_PRIORITIES)...
    promoted = read_surface.search_listings("alpha", limit=-1, listings=[helper, tap])
    assert [row["id"] for row in promoted.data] == [
        "skill.skillhub-excel-helper",
        "skill.aaa",
    ]
    assert promoted.data[0]["adapter"] == "skillhub"
    # The card/detail surfaces gate the install action on this flag: a
    # metadata-only SkillHub row is installable through the hub's skillhub
    # source, so the GUI must offer the button.
    assert promoted.data[0]["installable"] is True
    info = read_surface.info_listing(
        "skill.skillhub-excel-helper", listings=[helper, tap]
    )
    assert info.data[0]["installable"] is True
    assert info.data[0]["riskMarkers"] == ["T3:download-install"]
    preview = info.data[0]["sourceResolution"]
    assert preview["source"] == "skillhub"
    assert preview["identifier"] == "excel-helper"
    # ...and a registry overlay can demote it back to the stable id order.
    demoted = read_surface.search_listings(
        "alpha", limit=-1, listings=[helper, tap], priorities={"skillhub": 0}
    )
    assert [row["id"] for row in demoted.data] == [
        "skill.aaa",
        "skill.skillhub-excel-helper",
    ]

    assert contracts.source_priority("skillhub") == 100
    assert contracts.source_priority("tap") == 0
    assert contracts.source_priority("tap", priorities={"tap": 5}) == 5
    assert contracts.select_source(helper) == ("skillhub", "excel-helper")


def test_sources_report_names_skillhub_as_the_priority_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    report = read_surface.sources_report(registry={})
    rows = {row["id"]: row for row in report.data}
    skillhub_row = rows["skillhub"]
    assert skillhub_row["adapter"] == "skillhub"
    assert skillhub_row["registered"] is True and skillhub_row["available"] is True
    assert "priority 100" in skillhub_row["detail"]
    assert "13 categories" in skillhub_row["detail"]
    assert "tap:anthropics/skills" in rows

    disabled = read_surface.sources_report(registry={"skillhub": {"enabled": False}})
    disabled_row = {row["id"]: row for row in disabled.data}["skillhub"]
    assert disabled_row["registered"] is False
    assert "disabled in registry" in disabled_row["detail"]
