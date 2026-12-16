"""Hermetic tests for the one-shot Linkee detail fetch (t5).

Every test injects an ``http_get`` and asserts the *exact* URL it received:
the user agreement only permits one explicit capability lookup, so a second
call, a ``list``/``search``/``facets``/``package`` path, or a retry would be a
compliance regression rather than a flaky test.
"""

from __future__ import annotations

import json

import pytest

from opensquilla.market.sources import linkee_http

_UUID = "6f1c2b3a-1111-4222-8333-944455556666"
_ENDPOINT = linkee_http.DETAIL_ENDPOINT


def _body(**values: object) -> bytes:
    return json.dumps(values).encode("utf-8")


def _getter(body: bytes, error: str = "", calls: list[str] | None = None):
    def http_get(url: str) -> tuple[bytes, str]:
        if calls is not None:
            calls.append(url)
        return body, error

    return http_get


# ---------------------------------------------------------------------------
# parse_capability_ref: exactly one capability
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (_UUID, _UUID),
        (_UUID.upper(), _UUID),
        (f"uuid:{_UUID}", _UUID),
        (f"  {_UUID}  ", _UUID),
        (f"https://linkee.ac.cn/capabilities/{_UUID}", _UUID),
        (f"https://www.linkee.ac.cn/capabilities/{_UUID}/", _UUID),
        (f"https://linkee.ac.cn/capabilities/{_UUID}?locale=zh-CN", _UUID),
        (f"https://linkee.ac.cn/api/capabilities/detail?id={_UUID}", _UUID),
        (f"https://linkee.ac.cn/?id={_UUID}", _UUID),
    ],
)
def test_parse_capability_ref_accepts_one_uuid_or_detail_url(raw: str, expected: str) -> None:
    uuid, error = linkee_http.parse_capability_ref(raw)

    assert error == ""
    assert uuid == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (None, "expected a Linkee UUID"),
        ("", "empty capability reference"),
        ("not-a-uuid", "not a Linkee capability UUID"),
        (f"{_UUID},{_UUID}", "expected exactly one capability id"),
        (f"{_UUID} {_UUID}", "expected exactly one capability id"),
        (f"http://linkee.ac.cn/capabilities/{_UUID}", "must use https"),
        (f"https://evil.example/capabilities/{_UUID}", "must point at linkee.ac.cn"),
        (f"https://user:pass@linkee.ac.cn/capabilities/{_UUID}", "must not carry credentials"),
        (f"https://linkee.ac.cn/capabilities/{_UUID}?id={_UUID}&id={_UUID}", "exactly one"),
        ("https://linkee.ac.cn/capabilities/not-a-uuid", "no capability id"),
        ("x" * 2049, "too long"),
    ],
)
def test_parse_capability_ref_rejects_anything_but_one_capability(raw, message: str) -> None:
    uuid, error = linkee_http.parse_capability_ref(raw)

    assert uuid == ""
    assert message in error


def test_parse_capability_ref_rejects_non_rfc4122_uuid() -> None:
    # Variant nibble 0 marks an invalid RFC-4122 variant; the module refuses it
    # rather than canonicalising a look-alike id.
    uuid, error = linkee_http.parse_capability_ref(
        "6f1c2b3a-1111-4222-0333-944455556666"
    )

    assert uuid == ""
    assert "not a Linkee capability UUID" in error


# ---------------------------------------------------------------------------
# fetch_detail: one request, fixed target, fixed error labels
# ---------------------------------------------------------------------------


def test_fetch_detail_requests_exactly_one_detail_url() -> None:
    calls: list[str] = []
    body = _body(name="AI Research Radar", summary="Tracks research.")
    snapshot, error = linkee_http.fetch_detail(_UUID, _getter(body, calls=calls))

    assert error == ""
    assert calls == [f"{_ENDPOINT}?id={_UUID}&locale=zh-CN"]
    assert snapshot is not None
    assert snapshot["uuid"] == _UUID
    assert snapshot["name"] == "AI Research Radar"
    assert snapshot["homepage"] == f"https://linkee.ac.cn/capabilities/{_UUID}"


def test_fetch_detail_sends_the_requested_locale_and_never_retries() -> None:
    calls: list[str] = []
    snapshot, error = linkee_http.fetch_detail(
        _UUID, _getter(_body(name="Radar"), calls=calls), locale="en-US"
    )

    assert error == ""
    assert snapshot is not None
    assert calls == [f"{_ENDPOINT}?id={_UUID}&locale=en-US"]


@pytest.mark.parametrize(
    ("error_label", "expected"),
    [
        ("http-403", "http-403 (forbidden)"),
        ("http-404", "http-404 (not found)"),
        ("http-429", "http-429 (rate limited)"),
        ("http-500", "http-5xx (server error)"),
        ("network-error (TimeoutError)", "network-timeout"),
        ("invalid-response (truncated)", "invalid-response (too large)"),
        ("invalid-request (transport fetches https only)", "invalid-request"),
        ("boom", "transport-error (boom)"),
    ],
)
def test_fetch_detail_maps_failures_to_stable_labels(error_label: str, expected: str) -> None:
    snapshot, error = linkee_http.fetch_detail(_UUID, _getter(b"", error_label))

    assert snapshot is None
    assert error.startswith(expected)


def test_fetch_detail_rejects_bad_uuid_without_calling_the_getter() -> None:
    calls: list[str] = []
    snapshot, error = linkee_http.fetch_detail("nope", _getter(b"{}", calls=calls))

    assert snapshot is None
    assert error.startswith("invalid-id")
    assert calls == []


def test_fetch_detail_rejects_bad_locale_without_calling_the_getter() -> None:
    calls: list[str] = []
    snapshot, error = linkee_http.fetch_detail(
        _UUID, _getter(b"{}", calls=calls), locale="not a locale"
    )

    assert snapshot is None
    assert error == "invalid-locale"
    assert calls == []


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b"not json", "invalid-json"),
        (b"\xff\xfe", "invalid-encoding"),
        (b'["not", "an", "object"]', "invalid-payload"),
    ],
)
def test_fetch_detail_rejects_malformed_bodies(body: bytes, expected: str) -> None:
    snapshot, error = linkee_http.fetch_detail(_UUID, _getter(body))

    assert snapshot is None
    assert error.startswith(expected)


def test_fetch_detail_rejects_oversized_body() -> None:
    body = b"x" * (linkee_http.MAX_RESPONSE_BYTES + 1)
    snapshot, error = linkee_http.fetch_detail(_UUID, _getter(body))

    assert snapshot is None
    assert error == "invalid-response (too large)"


def test_fetch_detail_rejects_non_bytes_body() -> None:
    snapshot, error = linkee_http.fetch_detail(_UUID, lambda _url: ("not-bytes", ""))  # type: ignore[arg-type]

    assert snapshot is None
    assert error.startswith("invalid-response")


def test_fetch_detail_rejects_getter_that_is_not_callable() -> None:
    with pytest.raises(TypeError):
        linkee_http.fetch_detail(_UUID, None)  # type: ignore[arg-type]


def test_fetch_detail_reads_name_and_summary_from_i18n_table() -> None:
    body = _body(i18n={"zh-CN": {"name": "研究雷达"}})
    snapshot, error = linkee_http.fetch_detail(_UUID, _getter(body))

    assert error == ""
    assert snapshot is not None
    assert snapshot["name"] == "研究雷达"
    assert snapshot["summary"] == "研究雷达"


# ---------------------------------------------------------------------------
# normalize_detail: deterministic fallbacks + missingFields
# ---------------------------------------------------------------------------


def test_normalize_detail_reads_upstream_shape() -> None:
    snapshot, error = linkee_http.normalize_detail(
        {
            "key": "ai-research-radar",
            "kind": "skill",
            "name": "AI Research Radar",
            "summary": "Tracks new AI research.",
            "description": "Longer text.",
            "latestVersion": "1.0.2",
            "catalogMetadata": {"tags": ["成长", "查询"], "category": "research"},
            "author": {"name": "Linkee"},
            "i18n": {"defaultLocale": "zh-CN"},
        },
        _UUID,
        fetched_at="2026-12-04T00:00:00Z",
    )

    assert error == ""
    assert snapshot is not None
    assert snapshot["name"] == "AI Research Radar"
    assert snapshot["summary"] == "Tracks new AI research."
    assert snapshot["description"] == "Longer text."
    assert snapshot["version"] == "1.0.2"
    assert snapshot["tags"] == ["成长", "查询"]
    assert snapshot["category"] == "research"
    assert snapshot["author"] == "Linkee"
    assert snapshot["fetchedAt"] == "2026-12-04T00:00:00Z"
    assert snapshot["missingFields"] == []
    assert snapshot["i18n"]["zh-CN"]["name"] == "AI Research Radar"
    assert snapshot["i18n"]["en"]["name"] == "AI Research Radar"


def test_normalize_detail_prefers_the_requested_locale_over_insertion_order() -> None:
    """A translations table is a map, not a priority list: the requested
    locale must win even when another language is inserted first."""

    payload = {
        "key": "ai-research-radar",
        "kind": "skill",
        "i18n": {
            "defaultLocale": "zh-CN",
            "translations": {
                "zh-CN": {"name": "研究雷达", "summary": "追踪研究。"},
                "en-US": {"name": "Research Radar", "summary": "Tracks research."},
            },
        },
    }
    snapshot, error = linkee_http.normalize_detail(payload, _UUID, locale="en-US")
    assert error == ""
    assert snapshot is not None
    assert snapshot["name"] == "Research Radar"
    assert snapshot["summary"] == "Tracks research."

    # When the requested locale is absent the declared default takes over.
    fallback, error = linkee_http.normalize_detail(payload, _UUID, locale="fr-FR")
    assert error == ""
    assert fallback is not None
    assert fallback["name"] == "研究雷达"


@pytest.mark.parametrize("kind", ["plugin", "expert", "team"])
def test_normalize_detail_rejects_non_skill_kind(kind: str) -> None:
    snapshot, error = linkee_http.normalize_detail(
        {"kind": kind, "name": "Something", "summary": "A capability."}, _UUID
    )

    assert snapshot is None
    assert error == "invalid-kind (expected skill)"


def test_normalize_detail_accepts_skill_kind_case_insensitively() -> None:
    snapshot, error = linkee_http.normalize_detail(
        {"kind": "SKILL", "name": "Radar", "summary": "Tracks research."}, _UUID
    )

    assert error == ""
    assert snapshot is not None
    assert snapshot["name"] == "Radar"


def test_normalize_detail_never_guesses_a_package_url() -> None:
    snapshot, error = linkee_http.normalize_detail({"name": "Radar"}, _UUID)

    assert error == ""
    assert snapshot is not None
    assert snapshot["homepage"] == f"https://linkee.ac.cn/capabilities/{_UUID}"
    assert "sourceUrl" not in snapshot
    assert "url" not in snapshot


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"key": "ai-research-radar"}, {"name": "ai-research-radar"}),
        ({"summary": "Only a summary."}, {"name": "Only a summary.", "summary": "Only a summary."}),
        ({"description": "Only a description."}, {"summary": "Only a description."}),
    ],
)
def test_normalize_detail_falls_back_deterministically(payload, expected) -> None:
    snapshot, error = linkee_http.normalize_detail(payload, _UUID)

    assert error == ""
    assert snapshot is not None
    for key, value in expected.items():
        assert snapshot[key] == value
    assert "name" in snapshot["missingFields"]
    assert "category" in snapshot["missingFields"]


def test_normalize_detail_requires_at_least_one_identity_field() -> None:
    snapshot, error = linkee_http.normalize_detail({"kind": "skill"}, _UUID)

    assert snapshot is None
    assert error == "missing-fields:name,summary,description"


def test_normalize_detail_clips_name_summary_and_tags() -> None:
    snapshot, error = linkee_http.normalize_detail(
        {
            "name": "n" * 300,
            "summary": "s" * 2000,
            "tags": ["t" * 100, "ok", "ok"],
            "description": "d" * 6000,
        },
        _UUID,
    )

    assert error == ""
    assert snapshot is not None
    assert len(snapshot["name"]) <= linkee_http._MAX_NAME
    assert len(snapshot["summary"]) <= linkee_http._MAX_SUMMARY
    assert len(snapshot["tags"]) <= linkee_http._MAX_TAGS
    assert snapshot["tags"][1] == "ok"
    assert snapshot["tags"].count("ok") == 1
    assert len(snapshot["description"]) <= 4096


def test_normalize_detail_accepts_division_and_industry_category_sources() -> None:
    snapshot, error = linkee_http.normalize_detail(
        {"name": "Radar", "division": "engineering"}, _UUID
    )

    assert error == ""
    assert snapshot is not None
    assert snapshot["category"] == "engineering"


def test_normalize_detail_accepts_categories_list() -> None:
    snapshot, error = linkee_http.normalize_detail(
        {"name": "Radar", "categories": ["design", "media"]}, _UUID
    )

    assert error == ""
    assert snapshot is not None
    assert snapshot["category"] == "design"


def test_normalize_detail_rejects_non_mapping() -> None:
    snapshot, error = linkee_http.normalize_detail(["not", "a", "mapping"], _UUID)  # type: ignore[arg-type]

    assert snapshot is None
    assert error.startswith("invalid-payload")


# ---------------------------------------------------------------------------
# default_https_get: inert construction, https-only
# ---------------------------------------------------------------------------


def test_default_https_get_rejects_non_https_without_network() -> None:
    http_get = linkee_http.default_https_get(timeout=0.01)

    body, error = http_get("http://linkee.ac.cn/api/capabilities/detail?id=x")

    assert body == b""
    assert error.startswith("invalid-request")


@pytest.mark.parametrize("timeout", [0, -1, "15"])
def test_default_https_get_requires_a_positive_timeout(timeout) -> None:
    with pytest.raises(ValueError):
        linkee_http.default_https_get(timeout=timeout)  # type: ignore[arg-type]


def test_fetch_detail_via_https_uses_injected_getter() -> None:
    calls: list[str] = []
    snapshot, error = linkee_http.fetch_detail_via_https(
        _UUID, http_get=_getter(_body(name="Radar"), calls=calls)
    )

    assert error == ""
    assert snapshot is not None
    assert calls == [f"{_ENDPOINT}?id={_UUID}&locale=zh-CN"]
