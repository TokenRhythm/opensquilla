"""Offline Linkee source: metadata-only skill listings (SPEC-002 amendment, t5).

The user registers **one** capability at a time with ``sq market add-linkee``;
the CLI performs the single detail request and stores the normalised snapshot
in ``<home>/market/sources.json`` under the ``linkee`` table.  Index builds
never touch the network for Linkee: this adapter only reads those snapshots
and emits one ``kind=skill`` listing per UUID.

A Linkee listing is deliberately **not installable**: to honour the user
agreement's ban on bulk crawling, this integration only performs explicit
single-detail requests and never downloads package bodies automatically, so
no artifact is fabricated (``artifact=None`` ⇒ ``installable=False``).
``source.adapter``
is ``cite`` and ``identifier`` is ``linkee:<uuid>``; the homepage is the
capability's detail page, never a guessed package URL.

Category handling reuses the one taxonomy gate
(:func:`opensquilla.market.categories.normalize_category`): an absent
category becomes ``90-Uncategorized`` and an unknown/free-text value becomes
``91-Other`` exactly like every other skill source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from opensquilla.market import categories, contracts
from opensquilla.market.contracts import Artifact, Diagnostic, ListingKind
from opensquilla.market.sources import local_filters as lf
from opensquilla.market.sources.base import (
    DiscoveryResult,
    DraftRecord,
    ListingDraft,
    normalize_id,
)
from opensquilla.market.sources.linkee_http import (
    _LOCALE_RE,
    _MAX_NAME,
    _MAX_SUMMARY,
    _MAX_TAG_LENGTH,
    _MAX_TAGS,
    _MAX_VERSION,
    detail_url,
    parse_capability_ref,
)

__all__ = ["LINKEE_ADAPTER", "LinkeeSource"]

LINKEE_ADAPTER = "linkee"
"""Adapter column for explicit Linkee detail snapshots."""

_MAX_DESCRIPTION = 4096
_SOURCE_FILE = "sources.json#linkee"


@dataclass(frozen=True)
class _Snapshot:
    uuid: str
    snapshot: Mapping[str, Any]


class LinkeeSource:
    """Read-only adapter over explicit Linkee snapshots (default off).

    ``entries`` is the registry's ``linkee`` table (``{uuid: snapshot}``).
    An empty table constructs no adapter at all — ``configured_sources``
    only sees Linkee when the user registered a capability — and a bad
    snapshot is reported as a diagnostic instead of aborting the build.
    """

    def __init__(self, entries: Mapping[str, Any] | None = None) -> None:
        self.id = LINKEE_ADAPTER
        self._entries: list[_Snapshot] = []
        self._invalid: list[tuple[str, str]] = []
        if not isinstance(entries, Mapping):
            return
        for key, entry in sorted(entries.items(), key=lambda item: str(item[0])):
            canonical, error = parse_capability_ref(str(key))
            if error:
                canonical, error = parse_capability_ref(
                    str(entry.get("uuid") or "") if isinstance(entry, Mapping) else ""
                )
            if error or not isinstance(entry, Mapping):
                self._invalid.append((str(key), error or "snapshot must be an object"))
                continue
            snapshot = dict(entry)
            snapshot.setdefault("uuid", canonical)
            self._entries.append(_Snapshot(canonical, snapshot))

    @property
    def entries(self) -> list[_Snapshot]:
        return list(self._entries)

    def discover(self) -> list[ListingDraft]:
        return self.discover_result().drafts

    def discover_result(self) -> DiscoveryResult:
        drafts: list[ListingDraft] = []
        notes: list[Diagnostic] = []
        for key, error in self._invalid:
            notes.append(
                Diagnostic(
                    "LINKEE_SNAPSHOT_INVALID",
                    f"linkee snapshot {key!r} is not usable: {error}",
                    severity="warning",
                    phase="SOURCE",
                    path=f"linkee:{key}",
                    blocking=False,
                    hint="re-run `sq market add-linkee <uuid|url>` to refresh it",
                )
            )
        for position, item in enumerate(self._entries):
            try:
                payload = _payload_from_snapshot(item.uuid, item.snapshot)
                listing, problems = contracts.Listing.try_from_payload(payload)
            except Exception as exc:  # noqa: BLE001 - one bad snapshot must not fail the source
                notes.append(
                    Diagnostic(
                        "LINKEE_SNAPSHOT_INVALID",
                        f"linkee snapshot {item.uuid} could not be normalised: "
                        f"{type(exc).__name__}",
                        severity="warning",
                        phase="SOURCE",
                        path=f"linkee:{item.uuid}",
                        blocking=False,
                        hint="re-run `sq market add-linkee <uuid|url>` to refresh it",
                    )
                )
                continue
            if listing is None or listing.kind is not ListingKind.SKILL:
                notes.append(
                    Diagnostic(
                        "LINKEE_SNAPSHOT_INVALID",
                        f"linkee snapshot {item.uuid} does not yield a valid skill listing",
                        severity="warning",
                        phase="SOURCE",
                        path=f"linkee:{item.uuid}",
                        blocking=False,
                        details={"problems": [note.code for note in problems]},
                    )
                )
                continue
            missing = item.snapshot.get("missingFields")
            if isinstance(missing, (list, tuple)) and missing:
                notes.append(
                    Diagnostic(
                        "LINKEE_SNAPSHOT_PARTIAL",
                        "linkee snapshot {} reused deterministic fallbacks for: {}".format(
                            item.uuid, ", ".join(str(field) for field in missing)
                        ),
                        severity="info",
                        phase="SOURCE",
                        path=f"linkee:{item.uuid}",
                        blocking=False,
                    )
                )
            record = DraftRecord(
                source_file=_SOURCE_FILE,
                row=position,
                view=lf.RowView(
                    row_id=listing.id,
                    kind="skill",
                    display_id=item.uuid,
                    category=str(payload.get("extra", {}).get("category") or ""),
                ),
                payload=payload,
            )
            drafts.append(ListingDraft(listing=listing, record=record))
        registered = len(self._entries) + len(self._invalid)
        audit = {
            "registered": registered,
            "listed": len(drafts),
            # Invalid snapshots and entries rejected while building payloads
            # both count as skipped, so registered == listed + skipped.
            "skipped": registered - len(drafts),
        }
        return DiscoveryResult(self.id, drafts, audit, notes, ok=True, partial=False)

    def materialize(self, draft: ListingDraft) -> Artifact:
        raise ValueError(
            "Linkee listings are metadata-only: to honour the user agreement's "
            "ban on bulk crawling, package bodies are not downloaded "
            "automatically, so there is no artifact to materialize"
        )


def _payload_from_snapshot(uuid: str, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Build the SPEC-001 listing payload from one stored snapshot."""

    name = _clip(_text(snapshot.get("name")), _MAX_NAME) or "Linkee skill {}".format(
        uuid[:8]
    )
    summary = _clip(_text(snapshot.get("summary")), _MAX_SUMMARY) or name
    description = _clip(
        _text(snapshot.get("description")), _MAX_DESCRIPTION
    ) or summary
    version = _clip(_text(snapshot.get("version")), _MAX_VERSION)
    tags = _tags(snapshot.get("tags"))
    category_raw = _text(snapshot.get("category"))
    category_code = categories.resolve_skill_category(
        category=category_raw,
        name=name,
        summary=summary,
        description=description,
        tags=tags,
    )
    i18n = _i18n(snapshot.get("i18n"), name, summary, _text(snapshot.get("locale")))
    missing = _missing_fields(snapshot.get("missingFields"))
    payload: dict[str, Any] = {
        "id": normalize_id("skill", "linkee-{}".format(uuid)),
        "kind": "skill",
        "name": name,
        "summary": summary,
        "source": {
            "adapter": "cite",
            "identifier": "linkee:{}".format(uuid),
            "homepage": detail_url(uuid),
            "metadataOnly": True,
        },
        "version": version,
        "tags": tags,
        "i18n": i18n,
        "extra": {
            "category": category_code,
            "description": description,
            "linkee": {
                "uuid": uuid,
                "locale": _text(snapshot.get("locale")),
                "fetchedAt": _text(snapshot.get("fetchedAt")),
                "missingFields": missing,
            },
        },
    }
    return payload


def _i18n(
    raw: Any, name: str, summary: str, locale: str
) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    if isinstance(raw, Mapping):
        for tag, fields in raw.items():
            if not isinstance(tag, str) or not _LOCALE_RE.fullmatch(tag):
                continue
            if not isinstance(fields, Mapping):
                continue
            entry: dict[str, str] = {}
            i18n_name = _clip(_text(fields.get("name")), _MAX_NAME)
            i18n_summary = _clip(
                _text(fields.get("summary")) or _text(fields.get("description")),
                _MAX_SUMMARY,
            )
            if i18n_name:
                entry["name"] = i18n_name
            if i18n_summary:
                entry["summary"] = i18n_summary
            if entry:
                result[tag] = entry
    base_locale = locale if _LOCALE_RE.fullmatch(locale) else "zh-CN"
    for tag in (base_locale, "en"):
        result.setdefault(tag, {"name": name, "summary": summary})
    return result


def _tags(raw: Any) -> list[str]:
    values = raw if isinstance(raw, (list, tuple)) else []
    out: list[str] = []
    for value in values:
        text = _clip(_text(value), _MAX_TAG_LENGTH)
        if text and text not in out:
            out.append(text)
        if len(out) >= _MAX_TAGS:
            break
    return out


def _missing_fields(raw: Any) -> list[str]:
    """Return only the string fields of a stored ``missingFields`` value.

    Snapshots are hand-editable files, so a malformed value (int/dict/str) is
    treated as "no recorded fields" rather than crashing the whole source.
    """

    if not isinstance(raw, (list, tuple)):
        return []
    return [field for field in raw if isinstance(field, str) and field]


def _text(value: Any) -> str:
    if isinstance(value, str):
        return " ".join(value.split())
    return ""


def _clip(value: str, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]
