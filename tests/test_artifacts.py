from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pptx import Presentation

from opensquilla.artifacts import (
    ARTIFACT_OWNERSHIP_MARKER_NAME,
    DEFAULT_ARTIFACT_DISK_BUDGET_BYTES,
    DEFAULT_ARTIFACT_MAX_BYTES,
    INSTALLER_ARTIFACT_MAX_BYTES,
    ArtifactBudgetError,
    ArtifactBundle,
    ArtifactBundleSourceFile,
    ArtifactIntegrityError,
    ArtifactNotFoundError,
    ArtifactSource,
    ArtifactStore,
    artifact_bundle_manifest,
    artifact_cursor,
    artifact_marker,
    artifact_payload,
    strip_artifact_markers_from_text,
)
from opensquilla.contracts.attachments import XLSX_MIME
from opensquilla.engine.artifact_delivery import auto_publish_omitted_workspace_artifacts
from opensquilla.engine.types import ToolCall
from opensquilla.paths import native_io_path
from opensquilla.tools.builtin.artifacts import publish_artifact
from opensquilla.tools.dispatch import build_tool_handler
from opensquilla.tools.registry import ToolRegistry, get_default_registry
from opensquilla.tools.types import (
    CallerKind,
    RetryableToolInputError,
    ToolContext,
    ToolError,
    ToolSpec,
    current_tool_context,
)

PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def test_publish_artifact_schema_distinguishes_single_file_and_directory_modes() -> None:
    definition = next(
        tool
        for tool in get_default_registry().to_tool_definitions(
            ToolContext(
                is_owner=True,
                caller_kind=CallerKind.AGENT,
                allowed_tools={"publish_artifact"},
            )
        )
        if tool.name == "publish_artifact"
    )

    assert "set bundle='none' and omit bundle_root" in definition.description
    assert "bundle_root is valid only with bundle='directory'" in definition.description
    bundle_schema = definition.input_schema.properties["bundle"]
    assert bundle_schema["enum"] == ["auto", "directory", "none"]
    assert "Use none for exactly one file" in bundle_schema["description"]
    assert "directory requires bundle_root" in bundle_schema["description"]
    bundle_root_description = definition.input_schema.properties["bundle_root"]["description"]
    assert "Required only when bundle=directory" in bundle_root_description
    assert "Invalid when bundle is auto or none" in bundle_root_description


def _valid_pptx_bytes(title: str = "Validated deliverable") -> bytes:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    assert slide.shapes.title is not None
    slide.shapes.title.text = title
    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


def test_artifact_store_round_trips_metadata_and_bytes(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)

    ref = store.publish_bytes(
        b"hello\n",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    path = store.path_for(ref)

    assert ref.kind == "artifact_ref"
    assert ref.name == "report.txt"
    assert ref.size == 6
    assert ref.download_url == "/api/v1/artifacts/" + ref.id
    assert path.read_bytes() == b"hello\n"

    resolved_ref, resolved_path = store.resolve_for_download(ref.id, session_id="session-1")
    assert resolved_ref == ref
    assert resolved_path == path


def _set_artifact_created_at(store: ArtifactStore, ref, created_at: str):
    updated = replace(ref, created_at=created_at)
    meta_path = store.path_for(ref).parent / "meta.json"
    meta_path.write_text(
        json.dumps(updated.to_dict(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    return updated


def test_artifact_store_lists_stable_backwards_pages_and_gets_metadata(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "session-1"
    session_key = "agent:main:webchat:session-1"
    refs = [
        store.publish_bytes(
            f"payload-{index}".encode(),
            session_id=session_id,
            session_key=session_key,
            name=f"report-{index}.txt",
            mime="text/plain",
            source="publish_artifact",
        )
        for index in range(3)
    ]
    refs = [
        _set_artifact_created_at(store, ref, f"2026-01-0{index + 1}T00:00:00Z")
        for index, ref in enumerate(refs)
    ]

    newest = store.list_refs(session_id=session_id, limit=2)

    assert newest.refs == tuple(refs[1:])
    assert newest.has_more is True
    assert newest.total_count == 3
    assert store.get_ref(session_id=session_id, artifact_id=refs[2].id) == refs[2]

    older = store.list_refs(
        session_id=session_id,
        limit=2,
        before=artifact_cursor(newest.refs[0]),
    )

    assert older.refs == (refs[0],)
    assert older.has_more is False
    assert older.total_count == 3


def test_internal_revision_is_resolvable_but_not_listed_or_forked(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    internal = store.publish_bytes(
        b"draft revision",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="draft.html",
        mime="text/html",
        source="artifact_revision",
        visibility="internal",
    )

    resolved, path = store.resolve_for_download(internal.id, session_id="session-1")
    assert resolved.id == internal.id
    assert path.read_bytes() == b"draft revision"
    assert store.list_refs(session_id="session-1", limit=10).refs == ()
    assert (
        store.copy_session_artifacts(
            source_session_id="session-1",
            target_session_id="session-2",
            target_session_key="agent:main:session-2",
        )
        == 0
    )


def test_delete_ref_removes_only_the_requested_artifact(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    first = store.publish_bytes(
        b"first",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="first.txt",
        mime="text/plain",
        source="artifact_revision",
        visibility="internal",
    )
    second = store.publish_bytes(
        b"second",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="second.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    assert store.delete_ref(session_id="session-1", artifact_id=first.id) is True
    assert store.delete_ref(session_id="session-1", artifact_id=first.id) is False
    assert store.resolve_for_download(second.id, session_id="session-1")[0] == second


def test_preallocated_artifact_id_is_exclusive_and_restart_deletable(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    artifact_id = store.allocate_artifact_id()
    ref = store.publish_bytes(
        b"candidate",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="candidate.html",
        mime="text/html",
        source="publish_artifact",
        visibility="internal",
        artifact_id=artifact_id,
    )

    assert ref.id == artifact_id
    assert (
        store.path_for(ref).parent / ARTIFACT_OWNERSHIP_MARKER_NAME
    ).read_text(encoding="ascii").strip() == artifact_id
    with pytest.raises(FileExistsError):
        store.publish_bytes(
            b"must-not-overwrite",
            session_id="session-1",
            session_key="agent:main:session-1",
            name="collision.html",
            mime="text/html",
            source="publish_artifact",
            artifact_id=artifact_id,
        )
    assert (
        store.resolve_for_download(artifact_id, session_id="session-1")[1].read_bytes()
        == b"candidate"
    )
    assert store.delete_reserved_bucket(
        session_id="session-1",
        artifact_id=artifact_id,
    ) is True
    assert store.delete_reserved_bucket(
        session_id="session-1",
        artifact_id=artifact_id,
    ) is False


def test_reserved_bucket_cleanup_fails_closed_without_ownership_proof(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    artifact_id = store.allocate_artifact_id()
    ref = store.publish_bytes(
        b"candidate",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="candidate.html",
        mime="text/html",
        source="publish_artifact",
        artifact_id=artifact_id,
    )
    marker = store.path_for(ref).parent / ARTIFACT_OWNERSHIP_MARKER_NAME
    marker.write_text(store.allocate_artifact_id() + "\n", encoding="ascii")

    with pytest.raises(ArtifactIntegrityError, match="marker mismatches"):
        store.delete_reserved_bucket(session_id="session-1", artifact_id=artifact_id)
    assert store.path_for(ref).read_bytes() == b"candidate"


def test_publish_bytes_rejects_invalid_explicit_artifact_id(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    with pytest.raises(ValueError, match="artifact id is invalid"):
        store.publish_bytes(
            b"candidate",
            session_id="session-1",
            session_key="agent:main:session-1",
            name="candidate.html",
            mime="text/html",
            source="publish_artifact",
            artifact_id="../candidate",
        )


def test_artifact_store_metadata_listing_skips_invalid_refs_without_reading_material(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "session-1"
    session_key = "agent:main:webchat:session-1"
    good = store.publish_bytes(
        b"good",
        session_id=session_id,
        session_key=session_key,
        name="good.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    corrupt = store.publish_bytes(
        b"corrupt metadata",
        session_id=session_id,
        session_key=session_key,
        name="corrupt.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    non_object = store.publish_bytes(
        b"non-object metadata",
        session_id=session_id,
        session_key=session_key,
        name="non-object.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    missing = store.publish_bytes(
        b"missing material",
        session_id=session_id,
        session_key=session_key,
        name="missing.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    wrong_session = store.publish_bytes(
        b"wrong session metadata",
        session_id=session_id,
        session_key=session_key,
        name="wrong-session.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    (store.path_for(corrupt).parent / "meta.json").write_text("{", encoding="utf-8")
    (store.path_for(non_object).parent / "meta.json").write_text("[]", encoding="utf-8")
    store.path_for(missing).unlink()
    wrong_session_meta = store.path_for(wrong_session).parent / "meta.json"
    wrong_session_meta.write_text(
        json.dumps(
            replace(wrong_session, session_id="session-2").to_dict(),
            ensure_ascii=False,
            sort_keys=True,
        ),
        encoding="utf-8",
    )

    def _unexpected_material_read(_path: Path) -> bytes:
        raise AssertionError("artifact metadata listing must not read material bytes")

    monkeypatch.setattr(Path, "read_bytes", _unexpected_material_read)

    page = store.list_refs(session_id=session_id, limit=20)

    assert page.refs == (good,)
    assert page.total_count == 1
    assert store.get_ref(session_id=session_id, artifact_id=good.id) == good
    for invalid_ref in (corrupt, non_object, missing):
        with pytest.raises(ArtifactNotFoundError):
            store.get_ref(session_id=session_id, artifact_id=invalid_ref.id)
    with pytest.raises(ArtifactNotFoundError):
        store.get_ref(session_id="session-2", artifact_id=good.id)


@pytest.mark.parametrize("invalid_field", ["id", "session_id"])
def test_artifact_store_validates_metadata_identity_before_material_lookup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    invalid_field: str,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "session-1"
    ref = store.publish_bytes(
        b"material",
        session_id=session_id,
        session_key="agent:main:webchat:session-1",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    invalid_ref = replace(
        ref,
        **(
            {"id": "art-other-session-artifact"}
            if invalid_field == "id"
            else {"session_id": "session-2"}
        ),
    )
    (store.path_for(ref).parent / "meta.json").write_text(
        json.dumps(invalid_ref.to_dict(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )

    def _unexpected_material_lookup(_ref):
        raise PermissionError("another session must not be inspected")

    monkeypatch.setattr(
        store,
        "_preferred_material_path_for_ref",
        _unexpected_material_lookup,
    )

    page = store.list_refs(session_id=session_id, limit=10)

    assert page.refs == ()
    with pytest.raises(ArtifactNotFoundError):
        store.get_ref(session_id=session_id, artifact_id=ref.id)


def test_artifact_store_listing_propagates_directory_io_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ArtifactStore(tmp_path)

    def _unreadable_directory(_session_id: str):
        raise OSError("artifact directory is unreadable")

    monkeypatch.setattr(
        store,
        "_iter_session_meta_paths_for_listing",
        _unreadable_directory,
    )

    with pytest.raises(OSError, match="artifact directory is unreadable"):
        store.list_refs(session_id="session-1", limit=20)


def test_artifact_store_rejects_invalid_or_unknown_list_cursor(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)

    with pytest.raises(ValueError, match="artifact id is invalid"):
        store.list_refs(session_id="session-1", limit=20, before="not-a-cursor")
    with pytest.raises(ValueError, match="artifact cursor not found"):
        store.list_refs(session_id="session-1", limit=20, before="art-missing")


@pytest.mark.parametrize("layout", ["current", "legacy-short", "legacy-plain"])
def test_artifact_store_list_reads_every_supported_layout(
    tmp_path: Path,
    layout: str,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    ref = store.publish_bytes(
        b"layout material",
        session_id=session_id,
        session_key="agent:main:webchat:layout",
        name="layout.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    current_dir = store.path_for(ref).parent
    if layout == "legacy-short":
        session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
        artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
        target_dir = tmp_path / "artifacts" / "s" / session_token / artifact_token
        target_dir.parent.mkdir(parents=True)
        current_dir.rename(target_dir)
    elif layout == "legacy-plain":
        from opensquilla.artifacts import _safe_token

        target_dir = tmp_path / "artifacts" / _safe_token(session_id) / ref.id
        target_dir.mkdir(parents=True)
        (current_dir / "data").rename(target_dir / ref.sha256)
        (current_dir / "meta.json").rename(target_dir / "meta.json")

    page = store.list_refs(session_id=session_id, limit=10)

    assert page.refs == (ref,)
    assert store.get_ref(session_id=session_id, artifact_id=ref.id) == ref


def test_artifact_store_list_prefers_current_duplicate_and_sorts_equal_times(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    session_key = "agent:main:webchat:duplicates"
    first = store.publish_bytes(
        b"first",
        session_id=session_id,
        session_key=session_key,
        name="current.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    second = store.publish_bytes(
        b"second",
        session_id=session_id,
        session_key=session_key,
        name="second.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    first_dir = store.path_for(first).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(first.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    shutil.copytree(first_dir, legacy_dir)
    legacy_ref = replace(first, name="legacy-duplicate.txt")
    (legacy_dir / "meta.json").write_text(
        json.dumps(legacy_ref.to_dict(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    same_time = "2026-03-01T00:00:00Z"
    first = _set_artifact_created_at(store, first, same_time)
    second = _set_artifact_created_at(store, second, same_time)

    page = store.list_refs(session_id=session_id, limit=10)

    assert [ref.id for ref in page.refs] == sorted([first.id, second.id])
    assert page.total_count == 2
    selected_first = next(ref for ref in page.refs if ref.id == first.id)
    assert selected_first.name == "current.txt"


def test_artifact_store_list_uses_preferred_meta_with_split_material_layout(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    ref = store.publish_bytes(
        b"current material",
        session_id=session_id,
        session_key="agent:main:webchat:mixed-layout",
        name="current.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    current_dir = store.path_for(ref).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    shutil.copytree(current_dir, legacy_dir)

    legacy_bytes = b"legacy material"
    legacy_ref = replace(
        ref,
        sha256=hashlib.sha256(legacy_bytes).hexdigest(),
        name="legacy.txt",
        size=len(legacy_bytes),
    )
    (legacy_dir / "data").write_bytes(legacy_bytes)
    (legacy_dir / "meta.json").write_text(
        json.dumps(legacy_ref.to_dict(), ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    (current_dir / "data").unlink()

    page = store.list_refs(session_id=session_id, limit=10)

    assert page.refs == (ref,)
    assert store.get_ref(session_id=session_id, artifact_id=ref.id) == ref
    with pytest.raises(ArtifactIntegrityError):
        store.resolve_for_download(ref.id, session_id=session_id)


def test_artifact_store_split_layout_with_matching_material_remains_downloadable(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    ref = store.publish_bytes(
        b"shared material",
        session_id=session_id,
        session_key="agent:main:webchat:split-layout",
        name="current.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    current_dir = store.path_for(ref).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    shutil.copytree(current_dir, legacy_dir)
    (current_dir / "data").unlink()

    page = store.list_refs(session_id=session_id, limit=10)
    fetched = store.get_ref(session_id=session_id, artifact_id=ref.id)
    resolved_ref, resolved_path = store.resolve_for_download(ref.id, session_id=session_id)

    assert page.refs == (ref,)
    assert fetched == ref
    assert resolved_ref == ref
    assert resolved_path == legacy_dir / "data"
    assert resolved_path.read_bytes() == b"shared material"


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink regression")
@pytest.mark.parametrize("component", ["root", "meta", "material"])
def test_artifact_store_list_and_get_never_follow_symlink_targets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    component: str,
) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "session-links"
    ref = store.publish_bytes(
        b"material",
        session_id=session_id,
        session_key="agent:main:webchat:links",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    artifact_dir = store.path_for(ref).parent
    root = store._artifact_session_roots(session_id)[0]
    selected_path = {
        "root": root,
        "meta": artifact_dir / "meta.json",
        "material": artifact_dir / "data",
    }[component]
    target = tmp_path / f"outside-{component}"
    selected_path.rename(target)
    selected_path.symlink_to(target, target_is_directory=component == "root")

    original_stat = Path.stat

    def _reject_follow(
        path: Path,
        *,
        follow_symlinks: bool = True,
    ):
        if path == selected_path and follow_symlinks:
            raise AssertionError("artifact listing followed a symlink target")
        return original_stat(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", _reject_follow)

    page = store.list_refs(session_id=session_id, limit=10)

    assert page.refs == ()
    with pytest.raises(ArtifactNotFoundError):
        store.get_ref(session_id=session_id, artifact_id=ref.id)


def test_artifact_copy_keeps_using_the_existing_metadata_iterator(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = ArtifactStore(tmp_path)
    scanned: list[str] = []

    def _existing_iterator(session_id: str):
        scanned.append(session_id)
        return iter(())

    def _listing_iterator(_session_id: str):
        raise AssertionError("fork copy must not use the list-only iterator")

    monkeypatch.setattr(store, "_iter_session_meta_paths", _existing_iterator)
    monkeypatch.setattr(
        store,
        "_iter_session_meta_paths_for_listing",
        _listing_iterator,
    )

    assert (
        store.copy_session_artifacts(
            source_session_id="source",
            target_session_id="target",
            target_session_key="agent:main:webchat:target",
        )
        == 0
    )
    assert scanned == ["source"]


def test_artifact_store_finds_existing_session_deliverable_by_name_and_sha(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    ref = store.publish_bytes(
        b"pptx bytes",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="brief.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        source="publish_artifact",
    )

    found = store.find_existing_ref(
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        sha256=ref.sha256,
        name="brief.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )

    assert found == ref
    assert (
        store.find_existing_ref(
            session_id="session-2",
            session_key="agent:main:webchat:session-2",
            sha256=ref.sha256,
            name="brief.pptx",
            mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
        is None
    )


def test_artifact_store_skips_existing_deliverable_with_bad_material(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    ref = store.publish_bytes(
        b"pptx bytes",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="brief.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        source="publish_artifact",
    )
    store.path_for(ref).write_bytes(b"corrupt")

    assert (
        store.find_existing_ref(
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            sha256=ref.sha256,
            name="brief.pptx",
            mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
        is None
    )


def test_artifact_store_uses_short_material_paths_for_uuid_sessions(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    long_root = tmp_path / ("deep-root-" + ("x" * 80))
    store = ArtifactStore(long_root)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"

    ref = store.publish_bytes(
        b"pptx",
        session_id=session_id,
        session_key="agent:main:webchat:default",
        name="北京2027房价预测分析报告.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        source="publish_artifact",
    )

    material_path = store.path_for(ref)
    assert material_path.name == "data"
    assert session_id not in str(material_path)
    assert len(str(material_path)) < 260
    resolved_ref, resolved_path = store.resolve_for_download(ref.id, session_id=session_id)
    assert resolved_ref == ref
    assert resolved_path == material_path


def test_artifact_store_resolves_legacy_short_material_paths(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"

    ref = store.publish_bytes(
        b"pptx",
        session_id=session_id,
        session_key="agent:main:webchat:default",
        name="brief.pptx",
        mime="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        source="publish_artifact",
    )

    current_dir = store.path_for(ref).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    legacy_dir.parent.mkdir(parents=True)
    current_dir.rename(legacy_dir)

    resolved_ref, resolved_path = store.resolve_for_download(ref.id, session_id=session_id)

    assert resolved_ref == ref
    assert resolved_path == legacy_dir / "data"


def test_artifact_store_resolves_legacy_short_thumbnail_paths(tmp_path: Path) -> None:
    from PIL import Image

    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color="red").save(out, format="PNG")

    ref = store.publish_bytes(
        out.getvalue(),
        session_id=session_id,
        session_key="agent:main:webchat:default",
        name="chart.png",
        mime="image/png",
        source="publish_artifact",
    )
    assert ref.has_thumbnail is True

    current_dir = store.path_for(ref).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    legacy_dir.parent.mkdir(parents=True)
    current_dir.rename(legacy_dir)

    thumbnail = store.resolve_thumbnail_for_download(ref.id, session_id=session_id)

    assert thumbnail is not None
    resolved_ref, thumbnail_path = thumbnail
    assert resolved_ref == ref
    assert thumbnail_path == legacy_dir / "thumb.webp"


def test_artifact_payload_omits_session_key_and_query_token(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    ref = store.publish_bytes(
        b"hello\n",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    payload = artifact_payload(ref)

    assert "session_key" not in payload
    assert "sessionKey" not in json.dumps(payload)
    assert payload["download_url"] == f"/api/v1/artifacts/{ref.id}"


def test_artifact_payload_keeps_thumbnail_url_across_persist_and_replay() -> None:
    # Live event carries the internal has_thumbnail boolean; the public payload
    # exposes only the reconstructed thumbnail_url string.
    live = artifact_payload(
        SimpleNamespace(
            id="art-bmYMIceM2Ddx3rkFM4BOmZ7A",
            kind="artifact_ref",
            sha256="a" * 64,
            name="chart.png",
            mime="image/png",
            size=954199,
            session_id="session-1",
            source="publish_artifact",
            created_at="2026-06-13T00:00:00Z",
            store="artifacts",
            download_url="/api/v1/artifacts/art-bmYMIceM2Ddx3rkFM4BOmZ7A",
            has_thumbnail=True,
        )
    )
    assert "has_thumbnail" not in live
    assert live["thumbnail_url"] == "/api/v1/artifacts/art-bmYMIceM2Ddx3rkFM4BOmZ7A?variant=thumb"

    # Replaying the persisted public payload (which no longer carries the boolean)
    # must rebuild the same thumbnail_url instead of falling back to the full file.
    persisted = json.loads(json.dumps(live))
    replayed = artifact_payload(persisted)
    assert replayed["thumbnail_url"] == live["thumbnail_url"]


def test_artifact_payload_omits_thumbnail_url_without_thumbnail() -> None:
    no_thumb = artifact_payload(
        SimpleNamespace(
            id="art-NoThumbXXXXXXXXXXXXXXXXX",
            kind="artifact_ref",
            sha256="b" * 64,
            name="doc.pdf",
            mime="application/pdf",
            size=1000,
            session_id="session-1",
            source="publish_artifact",
            created_at="2026-06-13T00:00:00Z",
            store="artifacts",
            download_url="/api/v1/artifacts/art-NoThumbXXXXXXXXXXXXXXXXX",
            has_thumbnail=False,
        )
    )
    assert "thumbnail_url" not in no_thumb
    replayed = artifact_payload(json.loads(json.dumps(no_thumb)))
    assert "thumbnail_url" not in replayed


def test_artifact_store_preserves_unicode_filename_and_normalizes_mime_params(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)

    ref = store.publish_bytes(
        b"hello\n",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="记忆修补师.txt",
        mime="text/plain; charset=utf-8",
        source="publish_artifact",
    )

    assert ref.name == "记忆修补师.txt"
    assert ref.mime == "text/plain"


def test_artifact_store_rejects_hash_mismatch(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    ref = store.publish_bytes(
        b"hello",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    store.path_for(ref).write_bytes(b"tampered")

    with pytest.raises(ArtifactIntegrityError):
        store.resolve_for_download(ref.id, session_id="session-1")


def test_artifact_store_enforces_per_file_and_disk_budgets(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)

    with pytest.raises(ArtifactBudgetError):
        store.publish_bytes(
            b"abcdef",
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            name="too-big.txt",
            mime="text/plain",
            source="publish_artifact",
            max_bytes=5,
        )

    assert not list((tmp_path / "artifacts").rglob("too-big.txt"))

    store.publish_bytes(
        b"abc",
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name="ok.txt",
        mime="text/plain",
        source="publish_artifact",
        disk_budget_bytes=6,
    )
    with pytest.raises(ArtifactBudgetError):
        store.publish_bytes(
            b"defg",
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            name="over-budget.txt",
            mime="text/plain",
            source="publish_artifact",
            disk_budget_bytes=6,
        )


def test_publish_file_streams_large_material_and_download_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "generated.mp4"
    material_size = DEFAULT_ARTIFACT_MAX_BYTES + 1024
    with source.open("wb") as output:
        output.seek(material_size - 1)
        output.write(b"v")

    def forbid_read_bytes(_path: Path) -> bytes:
        raise AssertionError("large artifact material must be streamed")

    monkeypatch.setattr(Path, "read_bytes", forbid_read_bytes)
    store = ArtifactStore(tmp_path / "media")
    ref = store.publish_file(
        source,
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        mime="video/mp4",
        source="video_generate",
        max_bytes=material_size,
    )
    resolved_ref, material_path = store.resolve_for_download(ref.id, session_id="session-1")

    assert resolved_ref == ref
    assert ref.name == "generated.mp4"
    assert ref.size == material_size
    assert ref.has_thumbnail is False
    assert material_path.stat().st_size == material_size
    with material_path.open("rb") as material_file:
        assert material_file.read(1) == b"\x00"
        material_file.seek(-1, os.SEEK_END)
        assert material_file.read(1) == b"v"


@pytest.mark.parametrize(
    ("max_bytes", "disk_budget_bytes", "message"),
    [
        (4, None, "per-file budget"),
        (None, 4, "disk budget"),
    ],
)
def test_publish_file_checks_known_size_before_creating_artifact(
    tmp_path: Path,
    max_bytes: int | None,
    disk_budget_bytes: int | None,
    message: str,
) -> None:
    source = tmp_path / "large.mp4"
    source.write_bytes(b"abcde")
    store = ArtifactStore(tmp_path / "media")

    with pytest.raises(ArtifactBudgetError, match=message):
        store.publish_file(
            source,
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            mime="video/mp4",
            source="video_generate",
            max_bytes=max_bytes,
            disk_budget_bytes=disk_budget_bytes,
        )

    assert not (tmp_path / "media" / "artifacts").exists()


@pytest.mark.parametrize(
    ("max_bytes", "disk_budget_bytes", "message"),
    [
        (4, None, "per-file budget"),
        (None, 4, "disk budget"),
    ],
)
def test_publish_file_rejects_growth_and_removes_partial_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    max_bytes: int | None,
    disk_budget_bytes: int | None,
    message: str,
) -> None:
    source = tmp_path / "growing.mp4"
    source.write_bytes(b"abc")
    original_open = Path.open

    class GrowingReader:
        def __init__(self, file: io.BufferedReader) -> None:
            self.file = file
            self.chunks = iter((b"abc", b"def", b""))

        def __enter__(self) -> GrowingReader:
            self.file.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self.file.__exit__(*args)

        def fileno(self) -> int:
            return self.file.fileno()

        def read(self, _size: int) -> bytes:
            return next(self.chunks)

    def open_with_growth(path: Path, *args: object, **kwargs: object):
        file = original_open(path, *args, **kwargs)
        return GrowingReader(file) if path == native_io_path(source) else file

    monkeypatch.setattr(Path, "open", open_with_growth)
    store = ArtifactStore(tmp_path / "media")
    with pytest.raises(ArtifactBudgetError, match=message):
        store.publish_file(
            source,
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            mime="video/mp4",
            source="video_generate",
            max_bytes=max_bytes,
            disk_budget_bytes=disk_budget_bytes,
        )

    artifact_root = tmp_path / "media" / "artifacts"
    assert not any(path.is_file() for path in artifact_root.rglob("*"))


def test_publish_file_cleans_material_when_metadata_write_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import opensquilla.artifacts as artifacts_module

    source = tmp_path / "generated.mp4"
    source.write_bytes(b"video")
    write_bytes = artifacts_module._atomic_write_bytes

    def fail_metadata(path: Path, data: bytes) -> None:
        if path.name == "meta.json":
            raise OSError("metadata write failed")
        write_bytes(path, data)

    monkeypatch.setattr(artifacts_module, "_atomic_write_bytes", fail_metadata)
    store = ArtifactStore(tmp_path / "media")
    with pytest.raises(OSError, match="metadata write failed"):
        store.publish_file(
            source,
            session_id="session-1",
            session_key="agent:main:webchat:session-1",
            mime="video/mp4",
            source="video_generate",
        )

    artifact_root = tmp_path / "media" / "artifacts"
    assert not any(path.is_file() for path in artifact_root.rglob("*"))


def test_publish_file_preserves_image_thumbnail(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "chart.png"
    Image.new("RGB", (8, 8), color="red").save(source)
    store = ArtifactStore(tmp_path / "media")

    ref = store.publish_file(
        source,
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        mime="image/png",
        source="image_generate",
    )

    assert ref.has_thumbnail is True
    assert store.resolve_thumbnail_for_download(ref.id, session_id="session-1") is not None


def test_artifact_budget_defaults_are_open_source_sized() -> None:
    assert DEFAULT_ARTIFACT_MAX_BYTES == 30 * 1024 * 1024
    assert DEFAULT_ARTIFACT_DISK_BUDGET_BYTES == 512 * 1024 * 1024
    assert INSTALLER_ARTIFACT_MAX_BYTES == DEFAULT_ARTIFACT_DISK_BUDGET_BYTES


@pytest.mark.asyncio
async def test_publish_artifact_tool_allows_workspace_file_only(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "report.txt"
    output.write_text("ready", encoding="utf-8")
    ctx = ToolContext(
        is_owner=True,
        caller_kind=CallerKind.WEB,
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(path="report.txt", name="final.txt", mime="text/plain")
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)
    assert payload["status"] == "published"
    assert payload["artifact"]["name"] == "final.txt"
    assert payload["artifact"]["mime"] == "text/plain"
    assert payload["artifact"]["session_id"] == "session-1"
    assert "session_key" not in payload["artifact"]
    assert "sessionKey" not in json.dumps(payload["artifact"])
    # The LLM-facing artifact has no URL — models tend to fabricate a host
    # when shown a relative URL ending in /api/v1/artifacts/...
    assert "download_url" not in payload["artifact"]
    assert payload["artifact"]["workspace_path"] == "report.txt"
    assert payload["artifact"]["local_path"] == str(output.resolve())
    assert "note" in payload
    assert "local_path" in payload["note"]
    assert "registered for the current surface" in payload["note"]
    assert "already sees" not in payload["note"]
    assert "Do not run more tools" not in payload["note"]
    assert "Send the final response now" not in payload["note"]
    assert "unchanged file does not need to be published again" in payload["note"]
    assert list(ctx.artifact_source_paths.values()) == [
        ArtifactSource(str(output.resolve()), artifact_id=payload["artifact"]["id"])
    ]
    # The frontend event path still gets the full payload (with download_url).
    assert len(ctx.published_artifacts) == 1
    full_artifact = ctx.published_artifacts[0]
    assert full_artifact["download_url"] == f"/api/v1/artifacts/{full_artifact['id']}"
    llm_artifact = {
        k: v
        for k, v in payload["artifact"].items()
        if k not in {"workspace_path", "local_path"}
    }
    assert {
        k: v for k, v in full_artifact.items() if k not in {"download_url", "publication_id"}
    } == llm_artifact
    assert "publication_id" not in payload["artifact"]


@pytest.mark.asyncio
@pytest.mark.parametrize("run_status", ["running", "completed", "paused", "blocked", "cancelled"])
async def test_publish_artifact_uses_normal_validation_without_plan_mutations(
    tmp_path: Path, run_status: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "report.txt"
    output.write_text("Verified synthetic result", encoding="utf-8")

    class PlanStorage:
        async def get_plan_run(self, run_id: str):
            raise AssertionError("Publication must not read Plan execution policy")

        async def update_task_progress(self, *args, **kwargs):
            raise AssertionError("Publication must not change progress")

    ctx = ToolContext(
        workspace_dir=str(workspace), artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1", task_id="task-1", plan_run_id="run-1",
        session_key="agent:main:webchat:session-1",
        plan_storage=PlanStorage(), plan_run=SimpleNamespace(status=run_status),
    )
    token = current_tool_context.set(ctx)
    try:
        result = json.loads(await publish_artifact(path="report.txt"))
        assert result["status"] == "published"
        assert len(ctx.published_artifacts) == 1
        with pytest.raises(ToolError, match="not found"):
            await publish_artifact(path="missing.txt")
    finally:
        current_tool_context.reset(token)


@pytest.mark.asyncio
async def test_publish_artifact_tool_allows_large_installer_artifact(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "OpenSquilla-0.4.0-arm64.dmg"
    with output.open("wb") as handle:
        handle.seek(DEFAULT_ARTIFACT_MAX_BYTES + 1)
        handle.write(b"x")
    ctx = ToolContext(
        is_owner=True,
        caller_kind=CallerKind.WEB,
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(path=output.name)
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)
    assert payload["status"] == "published"
    assert payload["artifact"]["name"] == output.name
    assert payload["artifact"]["size"] > DEFAULT_ARTIFACT_MAX_BYTES
    assert payload["artifact"]["mime"] == "application/x-apple-diskimage"


@pytest.mark.asyncio
async def test_publish_artifact_tool_preserves_source_extension_for_display_name(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "generated-chart.png"
    output.write_bytes(b"\x89PNG\r\n\x1a\nimage bytes")
    ctx = ToolContext(
        is_owner=True,
        caller_kind=CallerKind.WEB,
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(
            path="generated-chart.png",
            name="Friendly Chart",
        )
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)

    assert payload["status"] == "published"
    assert payload["artifact"]["name"] == "Friendly Chart.png"
    assert payload["artifact"]["mime"] == "image/png"
    assert ctx.published_artifacts[0]["name"] == "Friendly Chart.png"
    assert ctx.published_artifacts[0]["mime"] == "image/png"


@pytest.mark.asyncio
async def test_publish_artifact_tool_keeps_download_name_mime_when_source_is_generic(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "payload.bin"
    output.write_bytes(b"image bytes")
    ctx = ToolContext(
        is_owner=True,
        caller_kind=CallerKind.WEB,
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(
            path="payload.bin",
            name="Friendly Chart.png",
        )
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)

    assert payload["artifact"]["name"] == "Friendly Chart.png"
    assert payload["artifact"]["mime"] == "image/png"


@pytest.mark.parametrize(
    ("source_name", "artifact_name", "mime"),
    [
        ("broken.PPTX", "download.bin", "application/octet-stream"),
        ("broken.bin", "download.PPTX", "application/octet-stream"),
        ("broken.bin", "download.bin", PPTX_MIME),
    ],
)
@pytest.mark.asyncio
async def test_publish_artifact_tool_rejects_invalid_pptx_from_any_format_signal(
    tmp_path: Path,
    source_name: str,
    artifact_name: str,
    mime: str,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / source_name
    output.write_bytes(b"not a zip package")
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(RetryableToolInputError) as exc_info:
            await publish_artifact(path=source_name, name=artifact_name, mime=mime)
    finally:
        current_tool_context.reset(token)

    assert exc_info.value.user_message
    assert str(output.resolve()) not in exc_info.value.user_message
    assert not ctx.published_artifacts
    assert not list(media_root.rglob("meta.json"))


@pytest.mark.asyncio
async def test_publish_artifact_invalid_pptx_dispatch_is_safe_and_retryable(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "brief.pptx"
    output.write_bytes(b"not a zip package")
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="publish_artifact",
            description="Publish a generated artifact.",
            parameters={
                "path": {"type": "string"},
                "name": {"type": "string"},
                "mime": {"type": "string"},
            },
            required=["path"],
        ),
        publish_artifact,
    )
    handler = build_tool_handler(registry, ctx)

    result = await handler(
        ToolCall(
            tool_use_id="tc-invalid-pptx",
            tool_name="publish_artifact",
            arguments={"path": output.name, "mime": PPTX_MIME},
        )
    )

    envelope = json.loads(result.content)
    assert result.is_error is True
    assert set(envelope) == {
        "status",
        "tool",
        "error_class",
        "user_message",
        "retry_allowed",
    }
    assert envelope["status"] == "error"
    assert envelope["tool"] == "publish_artifact"
    assert envelope["error_class"] == "RetryableToolInputError"
    assert envelope["retry_allowed"] is True
    assert envelope["user_message"]
    assert "regenerate" in envelope["user_message"].lower()
    assert "not a zip package" not in envelope["user_message"]
    assert str(output.resolve()) not in envelope["user_message"]
    assert result.artifacts == []
    assert not ctx.published_artifacts
    assert not list(media_root.rglob("meta.json"))


@pytest.mark.asyncio
async def test_publish_artifact_preflights_pptx_budget_before_read_or_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import opensquilla.tools.builtin.artifacts as artifacts_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "brief.pptx"
    output.write_bytes(_valid_pptx_bytes("Validated before budget"))
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
        artifact_max_bytes=4,
    )

    validation_calls = 0
    def unexpected_validation(*args: object, **kwargs: object) -> None:
        nonlocal validation_calls
        validation_calls += 1

    def unexpected_read(*args: object, **kwargs: object) -> None:
        pytest.fail("oversized PPTX must be rejected before read_bytes")

    monkeypatch.setattr(
        artifacts_module,
        "validate_artifact_for_delivery",
        unexpected_validation,
    )
    monkeypatch.setattr(artifacts_module.Path, "read_bytes", unexpected_read)
    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(ToolError, match="artifact exceeds per-file budget"):
            await publish_artifact(path=output.name, mime=PPTX_MIME)
    finally:
        current_tool_context.reset(token)

    assert validation_calls == 0
    assert not ctx.published_artifacts
    assert not list(media_root.rglob("meta.json"))


@pytest.mark.asyncio
async def test_publish_artifact_rejects_oversized_pptx_before_historical_dedupe(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    payload = _valid_pptx_bytes("Historical valid deck")
    output = workspace / "brief.pptx"
    output.write_bytes(payload)
    media_root = tmp_path / "media"
    store = ArtifactStore(media_root)
    store.publish_bytes(
        payload,
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name=output.name,
        mime=PPTX_MIME,
        source="legacy",
        max_bytes=None,
    )
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
        artifact_max_bytes=4,
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(ToolError, match="artifact exceeds per-file budget"):
            await publish_artifact(path=output.name, mime=PPTX_MIME)
    finally:
        current_tool_context.reset(token)

    assert ctx.published_artifacts == []


@pytest.mark.asyncio
async def test_publish_artifact_validates_pptx_before_current_turn_dedupe(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    invalid_payload = b"not a zip package"
    output = workspace / "brief.pptx"
    output.write_bytes(invalid_payload)
    previous = {
        "id": "art-existing",
        "sha256": hashlib.sha256(invalid_payload).hexdigest(),
        "name": "brief.pptx",
        "mime": PPTX_MIME,
    }
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
        published_artifacts=[previous],
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(RetryableToolInputError):
            await publish_artifact(path=output.name, name=output.name, mime=PPTX_MIME)
    finally:
        current_tool_context.reset(token)

    assert ctx.published_artifacts == [previous]
    assert not list(media_root.rglob("meta.json"))


@pytest.mark.asyncio
async def test_publish_artifact_validates_pptx_before_persisted_dedupe(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    invalid_payload = b"not a zip package"
    output = workspace / "brief.pptx"
    output.write_bytes(invalid_payload)
    media_root = tmp_path / "media"
    store = ArtifactStore(media_root)
    historical = store.publish_bytes(
        invalid_payload,
        session_id="session-1",
        session_key="agent:main:webchat:session-1",
        name=output.name,
        mime=PPTX_MIME,
        source="legacy_publish_artifact",
    )
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(RetryableToolInputError):
            await publish_artifact(path=output.name, name=output.name, mime=PPTX_MIME)
    finally:
        current_tool_context.reset(token)

    assert not ctx.published_artifacts
    assert [path.parent for path in media_root.rglob("meta.json")] == [
        store.path_for(historical).parent
    ]


@pytest.mark.asyncio
async def test_publish_artifact_allows_valid_retry_after_invalid_pptx_is_replaced(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "brief.pptx"
    output.write_bytes(b"not a zip package")
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(RetryableToolInputError):
            await publish_artifact(path=output.name, mime=PPTX_MIME)
        valid_payload = _valid_pptx_bytes("Retry succeeded")
        output.write_bytes(valid_payload)
        result = json.loads(await publish_artifact(path=output.name, mime=PPTX_MIME))
    finally:
        current_tool_context.reset(token)

    assert result["status"] == "published"
    assert len(ctx.published_artifacts) == 1
    _, material_path = ArtifactStore(media_root).resolve_for_download(
        result["artifact"]["id"],
        session_id="session-1",
    )
    assert material_path.read_bytes() == valid_payload


@pytest.mark.asyncio
async def test_publish_artifact_stores_the_exact_pptx_bytes_that_were_validated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import opensquilla.tools.builtin.artifacts as artifacts_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    validated_payload = _valid_pptx_bytes("Validated version")
    replacement_payload = _valid_pptx_bytes("Replacement version")
    output = workspace / "brief.pptx"
    output.write_bytes(validated_payload)
    media_root = tmp_path / "media"
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )
    validate = artifacts_module.validate_artifact_for_delivery

    def validate_then_replace(*args: object, **kwargs: object) -> object:
        report = validate(*args, **kwargs)
        output.write_bytes(replacement_payload)
        return report

    monkeypatch.setattr(
        artifacts_module,
        "validate_artifact_for_delivery",
        validate_then_replace,
    )

    token = current_tool_context.set(ctx)
    try:
        result = json.loads(await publish_artifact(path=output.name, mime=PPTX_MIME))
    finally:
        current_tool_context.reset(token)

    _, material_path = ArtifactStore(media_root).resolve_for_download(
        result["artifact"]["id"],
        session_id="session-1",
    )
    assert output.read_bytes() == replacement_payload
    assert material_path.read_bytes() == validated_payload


@pytest.mark.asyncio
async def test_publish_artifact_tool_hides_local_path_from_non_owner_channel(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "report.txt"
    output.write_text("ready", encoding="utf-8")
    ctx = ToolContext(
        is_owner=False,
        caller_kind=CallerKind.CHANNEL,
        channel_kind="feishu",
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:feishu:direct:u1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(path="report.txt", name="final.txt", mime="text/plain")
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)
    assert payload["status"] == "published"
    assert "download_url" not in payload["artifact"]
    assert "local_path" not in payload["artifact"]
    assert "workspace_path" not in payload["artifact"]
    assert "local_path" not in payload["note"]
    assert "Send the final response now" not in payload["note"]
    assert list(ctx.artifact_source_paths.values()) == [
        ArtifactSource(str(output.resolve()), artifact_id=payload["artifact"]["id"])
    ]


@pytest.mark.parametrize(
    ("suffix", "payload"),
    [
        ("pdf", b"<html>export failed: missing %PDF-1.4</html>"),
        ("pdf", b"%PDF-failed\n"),
        ("pdf", b"\n" * 1024 + b"%PDF-1.4\n"),
        ("xlsx", b""),
        ("json", b"<html>export failed</html>"),
        ("json", b'{"result":NaN}'),
        ("json", b"[Infinity]"),
        ("json", b"-Infinity"),
    ],
)
@pytest.mark.parametrize("auto", [True, False])
async def test_publish_checks_generated_formats_before_delivery(tmp_path, suffix, payload, auto):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / f"report.{suffix}"
    target.write_bytes(payload)
    if suffix == "xlsx":
        with zipfile.ZipFile(target, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
    ctx = ToolContext(
        workspace_dir=str(workspace), artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="s1", session_key="agent:main:webchat:s1",
    )
    ctx.workspace_file_writes.append({
        "created": True, "path": str(target), "relative_path": target.name, "name": target.name,
    })
    token = current_tool_context.set(ctx)
    try:
        if auto:
            failed = auto_publish_omitted_workspace_artifacts(ctx, final_text=target.name)
            assert not failed.artifacts and len(failed.failure_summaries) == 1
        else:
            with pytest.raises(RetryableToolInputError, match=suffix.upper()):
                await publish_artifact(path=target.name)
        assert not ctx.published_artifacts

        if suffix == "xlsx":
            with zipfile.ZipFile(target, "a") as archive:
                archive.writestr("xl/workbook.xml", "<workbook/>")
        elif suffix == "pdf":
            target.write_bytes(b" " * 1000 + b"\r\n%PDF-1.4\n%%EOF\n")
        else:
            # A valid integer beyond Python's default limit for conversion to int.
            target.write_bytes(b'{"result":' + b"1" * 5000 + b"}")
        if auto:
            result = auto_publish_omitted_workspace_artifacts(ctx, final_text=target.name)
            assert len(result.artifacts) == 1 and not result.failure_summaries
        else:
            assert json.loads(await publish_artifact(path=target.name))["status"] == "published"
    finally:
        current_tool_context.reset(token)


@pytest.mark.parametrize(
    ("source", "name", "mime", "error"),
    [
        ("report.tmp", None, "Application/PDF; charset=binary", "PDF"),
        ("report.tmp", None, "application/json", "JSON"),
        ("report.tmp", None, XLSX_MIME, "XLSX"),
        ("report.PDF", "download.json", None, "conflicting formats"),
        ("report.json", None, XLSX_MIME, "conflicting formats"),
        ("report.tmp", "download.PDF", PPTX_MIME, "conflicting formats"),
    ],
)
async def test_publish_checks_mime_and_rejects_conflicting_formats(
    tmp_path: Path, source: str, name: str | None, mime: str | None, error: str,
) -> None:
    (tmp_path / source).write_bytes(b"export failed")
    ctx = ToolContext(
        workspace_dir=str(tmp_path), artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="s1", session_key="agent:main:webchat:s1",
    )
    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(RetryableToolInputError, match=error):
            await publish_artifact(path=source, name=name, mime=mime)
        assert not ctx.published_artifacts
    finally:
        current_tool_context.reset(token)


def test_auto_publish_handles_conflicting_mime_as_validation_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "report.json"
    target.write_bytes(b'{"ok":true}')
    ctx = ToolContext(
        workspace_dir=str(tmp_path), artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="s1", session_key="agent:main:webchat:s1",
    )
    ctx.workspace_file_writes.append({
        "created": True, "path": str(target), "relative_path": target.name, "name": target.name,
    })
    monkeypatch.setattr(
        "opensquilla.engine.artifact_delivery.artifact_mime_for_name", lambda _: "application/pdf",
    )
    result = auto_publish_omitted_workspace_artifacts(ctx, final_text=target.name)
    assert not result.artifacts and not ctx.published_artifacts
    assert len(result.failure_summaries) == 1
    assert result.failure_summaries[0].startswith("auto-publish rejected report.json")
    assert "conflicting formats" in result.failure_summaries[0]


@pytest.mark.asyncio
async def test_publish_artifact_tool_accepts_workspace_alias(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "paper.pdf"
    output.write_bytes(b"%PDF-1.5\nready")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        result = await publish_artifact(
            path="/workspace/paper.pdf",
            name="paper.pdf",
            mime="application/pdf",
        )
    finally:
        current_tool_context.reset(token)

    payload = json.loads(result)
    assert payload["status"] == "published"
    assert payload["artifact"]["name"] == "paper.pdf"
    assert len(ctx.published_artifacts) == 1


@pytest.mark.asyncio
async def test_publish_artifact_tool_is_idempotent_for_existing_turn_artifact(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "generated-image.png"
    output.write_bytes(b"\x89PNG\r\n\x1a\nsame image")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:feishu:direct:u1",
    )

    token = current_tool_context.set(ctx)
    try:
        first = json.loads(
            await publish_artifact(
                path="generated-image.png",
                name="generated-image.png",
                mime="image/png",
            )
        )
        second = json.loads(
            await publish_artifact(
                path="generated-image.png",
                name="OpenSquilla-Mascot.png",
                mime="image/png",
            )
        )
    finally:
        current_tool_context.reset(token)

    assert first["status"] == "published"
    assert second["status"] == "already_published"
    assert second["artifact"]["id"] == first["artifact"]["id"]
    assert second["artifact"]["name"] == "generated-image.png"
    assert "already registered" in second["note"]
    assert len(ctx.published_artifacts) == 1


@pytest.mark.asyncio
async def test_publish_artifact_tool_reuses_existing_session_deliverable_across_contexts(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "brief.pptx"
    output.write_bytes(_valid_pptx_bytes())
    media_root = tmp_path / "media"

    ctx1 = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )
    token = current_tool_context.set(ctx1)
    try:
        first = json.loads(
            await publish_artifact(
                path="brief.pptx",
                name="brief.pptx",
                mime=PPTX_MIME,
            )
        )
    finally:
        current_tool_context.reset(token)

    ctx2 = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(media_root),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )
    token = current_tool_context.set(ctx2)
    try:
        second = json.loads(
            await publish_artifact(
                path="brief.pptx",
                name="brief.pptx",
                mime=PPTX_MIME,
            )
        )
    finally:
        current_tool_context.reset(token)

    assert first["status"] == "published"
    assert second["status"] == "already_published"
    assert second["artifact"]["id"] == first["artifact"]["id"]
    assert len(ctx1.published_artifacts) == 1
    assert len(ctx2.published_artifacts) == 1
    assert ctx2.published_artifacts[0]["id"] == first["artifact"]["id"]


@pytest.mark.parametrize(
    ("caller_kind", "is_owner", "tracks_sources"),
    [
        (CallerKind.WEB, True, True),
        (CallerKind.CLI, True, True),
        (CallerKind.WEB, False, False),
        (CallerKind.CHANNEL, True, False),
    ],
)
async def test_publish_tracks_checked_source_paths_for_new_and_reused_refs(
    tmp_path: Path, caller_kind: CallerKind, is_owner: bool, tracks_sources: bool,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    original = workspace / "original.txt"
    duplicate = workspace / "duplicate.txt"
    original.write_text("same synthetic bytes", encoding="utf-8")
    duplicate.write_bytes(original.read_bytes())
    options = {
        "is_owner": is_owner, "caller_kind": caller_kind,
        "workspace_dir": str(workspace), "artifact_media_root": str(tmp_path / "media"),
        "artifact_session_id": "synthetic-session", "session_key": "agent:main:webchat:synthetic",
    }
    first_ctx = ToolContext(**options)
    token = current_tool_context.set(first_ctx)
    try:
        first = json.loads(await publish_artifact(path=original.name))
        reused = json.loads(await publish_artifact(path=duplicate.name))
    finally:
        current_tool_context.reset(token)
    artifact_id = first["artifact"]["id"]
    assert reused["status"] == "already_published"
    assert reused["artifact"]["id"] == artifact_id
    assert len(first_ctx.published_artifacts) == 1
    assert set(first_ctx.artifact_source_paths.values()) == {
        ArtifactSource(str(original.resolve()), artifact_id=artifact_id),
        ArtifactSource(str(duplicate.resolve()), artifact_id=artifact_id),
    }
    assert ("local_path" in first["artifact"]) is tracks_sources
    next_ctx = ToolContext(**options)
    token = current_tool_context.set(next_ctx)
    try:
        existing = json.loads(await publish_artifact(path=original.name))
    finally:
        current_tool_context.reset(token)
    assert existing["status"] == "already_published"
    assert existing["artifact"]["id"] == artifact_id
    assert list(next_ctx.artifact_source_paths.values()) == [
        ArtifactSource(str(original.resolve()), artifact_id=artifact_id)
    ]


@pytest.mark.asyncio
async def test_publish_artifact_runs_pptx_read_and_validation_off_the_event_loop(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    import opensquilla.tools.builtin.artifacts as artifacts_module

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "brief.pptx"
    output.write_bytes(_valid_pptx_bytes("Loop-friendly deck"))
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    validation_threads: list[threading.Thread] = []
    real_validate = artifacts_module.validate_artifact_for_delivery

    def recording_validate(*args: object, **kwargs: object) -> None:
        validation_threads.append(threading.current_thread())
        real_validate(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        artifacts_module,
        "validate_artifact_for_delivery",
        recording_validate,
    )
    loop_thread = threading.current_thread()
    token = current_tool_context.set(ctx)
    try:
        result = json.loads(await publish_artifact(path=output.name, mime=PPTX_MIME))
    finally:
        current_tool_context.reset(token)

    assert result["status"] == "published"
    assert validation_threads
    assert all(thread is not loop_thread for thread in validation_threads)


@pytest.mark.asyncio
async def test_publish_artifact_tool_republishes_changed_bytes_at_same_path(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "report.txt"
    output.write_text("first", encoding="utf-8")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        first = json.loads(await publish_artifact(path="report.txt", mime="text/plain"))
        output.write_text("second", encoding="utf-8")
        second = json.loads(await publish_artifact(path="report.txt", mime="text/plain"))
    finally:
        current_tool_context.reset(token)

    assert first["status"] == "published"
    assert second["status"] == "published"
    assert second["artifact"]["id"] != first["artifact"]["id"]
    assert len(ctx.published_artifacts) == 2


@pytest.mark.asyncio
async def test_publish_artifact_tool_reports_storage_write_failure(
    monkeypatch, tmp_path: Path
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    output = workspace / "report.txt"
    output.write_text("ready", encoding="utf-8")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    def fail_publish_file(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("media temp path unavailable")

    monkeypatch.setattr(ArtifactStore, "publish_file", fail_publish_file)
    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(ToolError, match="artifact storage path is unavailable"):
            await publish_artifact(path="report.txt", name="final.txt", mime="text/plain")
    finally:
        current_tool_context.reset(token)


@pytest.mark.asyncio
async def test_publish_artifact_tool_missing_file_reports_workspace_candidates(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    reports = workspace / "reports"
    reports.mkdir(parents=True)
    candidate = reports / "AI Agent Comparison 2026.pptx"
    candidate.write_bytes(b"pptx")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(ToolError) as exc_info:
            await publish_artifact(path="AI_Agent_Comparison_2026.pptx")
    finally:
        current_tool_context.reset(token)

    message = str(exc_info.value)
    assert "artifact file not found" in message
    assert f"active workspace: {workspace.resolve()}" in message
    assert "resolved path:" in message
    assert "candidate files:" in message
    assert "reports/AI Agent Comparison 2026.pptx" in message.replace("\\", "/")


@pytest.mark.asyncio
async def test_publish_artifact_rejects_foreign_posix_target_with_workspace_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import opensquilla.tools.builtin.artifacts as artifacts_module

    monkeypatch.setattr(artifacts_module, "os", SimpleNamespace(name="nt"), raising=False)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    actual = workspace / "report.pptx"
    actual.write_bytes(b"pptx")
    ctx = ToolContext(
        workspace_dir=str(workspace),
        artifact_media_root=str(tmp_path / "media"),
        artifact_session_id="session-1",
        session_key="agent:main:webchat:session-1",
    )

    token = current_tool_context.set(ctx)
    try:
        with pytest.raises(ToolError) as exc_info:
            await publish_artifact(path="/Users/a1/Desktop/report.pptx")
    finally:
        current_tool_context.reset(token)

    message = str(exc_info.value)
    assert "foreign_host_path" in message
    assert "requested path is from another host/platform" in message
    assert "report.pptx" in message
    assert "D:\\Users" not in message
    assert not ctx.published_artifacts


@pytest.mark.asyncio
async def test_publish_artifact_tool_rejects_missing_workspace_and_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("no", encoding="utf-8")

    token = current_tool_context.set(
        ToolContext(
            artifact_media_root=str(tmp_path / "media"),
            artifact_session_id="session-1",
            session_key="agent:main:webchat:session-1",
        )
    )
    try:
        with pytest.raises(ToolError):
            await publish_artifact(path=str(outside))
    finally:
        current_tool_context.reset(token)

    token = current_tool_context.set(
        ToolContext(
            workspace_dir=str(workspace),
            artifact_media_root=str(tmp_path / "media"),
            artifact_session_id="session-1",
            session_key="agent:main:webchat:session-1",
        )
    )
    try:
        with pytest.raises(ToolError):
            await publish_artifact(path="../outside.txt")
    finally:
        current_tool_context.reset(token)


def test_copy_session_artifacts_rebinds_to_child_and_preserves_isolation(
    tmp_path: Path,
) -> None:
    store = ArtifactStore(tmp_path)
    ref = store.publish_bytes(
        b"deliverable bytes",
        session_id="parent-1",
        session_key="agent:main:webchat:parent-1",
        name="report.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    # Before the copy the child cannot see the parent's artifact.
    with pytest.raises(ArtifactNotFoundError):
        store.resolve_for_download(ref.id, session_id="child-1")

    copied = store.copy_session_artifacts(
        source_session_id="parent-1",
        target_session_id="child-1",
        target_session_key="agent:main:webchat:child-1",
    )
    assert copied == 1

    child_ref, child_path = store.resolve_for_download(ref.id, session_id="child-1")
    assert child_path.read_bytes() == b"deliverable bytes"
    assert child_ref.id == ref.id  # stable id keeps the transcript/URL linkage valid
    assert child_ref.session_id == "child-1"
    assert child_ref.session_key == "agent:main:webchat:child-1"
    assert child_ref.sha256 == ref.sha256
    child_page = store.list_refs(session_id="child-1", limit=10)
    assert [listed.id for listed in child_page.refs] == [ref.id]

    # The parent still owns its copy and an unrelated session stays blocked.
    parent_ref, _ = store.resolve_for_download(ref.id, session_id="parent-1")
    assert parent_ref.session_id == "parent-1"
    with pytest.raises(ArtifactNotFoundError):
        store.resolve_for_download(ref.id, session_id="stranger")

    # Re-copying is idempotent: nothing new is materialized.
    assert (
        store.copy_session_artifacts(
            source_session_id="parent-1",
            target_session_id="child-1",
            target_session_key="agent:main:webchat:child-1",
        )
        == 0
    )


def test_copy_session_artifacts_carries_thumbnail(tmp_path: Path) -> None:
    from PIL import Image

    store = ArtifactStore(tmp_path)
    out = io.BytesIO()
    Image.new("RGB", (8, 8), color="red").save(out, format="PNG")
    ref = store.publish_bytes(
        out.getvalue(),
        session_id="parent-1",
        session_key="agent:main:webchat:parent-1",
        name="chart.png",
        mime="image/png",
        source="publish_artifact",
    )
    assert ref.has_thumbnail is True

    store.copy_session_artifacts(
        source_session_id="parent-1",
        target_session_id="child-1",
        target_session_key="agent:main:webchat:child-1",
    )

    thumbnail = store.resolve_thumbnail_for_download(ref.id, session_id="child-1")
    assert thumbnail is not None
    _, thumb_path = thumbnail
    assert thumb_path.exists()


def test_copy_session_artifacts_reads_legacy_short_layout(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    session_id = "532d5065-abce-499f-97b0-bbf2a067d5ab"
    ref = store.publish_bytes(
        b"legacy material",
        session_id=session_id,
        session_key="agent:main:webchat:legacy",
        name="old.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    # Relocate the artifact into the 16-char legacy session/artifact layout.
    current_dir = store.path_for(ref).parent
    legacy_session_token = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    legacy_artifact_token = hashlib.sha256(ref.id.encode("utf-8")).hexdigest()[:16]
    legacy_dir = tmp_path / "artifacts" / "s" / legacy_session_token / legacy_artifact_token
    legacy_dir.parent.mkdir(parents=True)
    current_dir.rename(legacy_dir)

    copied = store.copy_session_artifacts(
        source_session_id=session_id,
        target_session_id="child-1",
        target_session_key="agent:main:webchat:child-1",
    )
    assert copied == 1
    _, child_path = store.resolve_for_download(ref.id, session_id="child-1")
    assert child_path.read_bytes() == b"legacy material"


def test_copy_session_artifacts_reads_legacy_plain_layout(tmp_path: Path) -> None:
    from opensquilla.artifacts import _safe_token

    store = ArtifactStore(tmp_path)
    session_id = "plain-session"
    ref = store.publish_bytes(
        b"plain layout material",
        session_id=session_id,
        session_key="agent:main:webchat:plain",
        name="legacy.txt",
        mime="text/plain",
        source="publish_artifact",
    )

    # Relocate into the oldest "plain" layout where the material file is named by the
    # sha (not "data"): artifacts/<safe_token(session)>/<artifact-id>/<sha256>.
    current_dir = store.path_for(ref).parent
    plain_dir = tmp_path / "artifacts" / _safe_token(session_id) / ref.id
    plain_dir.mkdir(parents=True)
    (current_dir / "data").rename(plain_dir / ref.sha256)
    (current_dir / "meta.json").rename(plain_dir / "meta.json")

    copied = store.copy_session_artifacts(
        source_session_id=session_id,
        target_session_id="child-1",
        target_session_key="agent:main:webchat:child-1",
    )
    assert copied == 1
    _, child_path = store.resolve_for_download(ref.id, session_id="child-1")
    assert child_path.read_bytes() == b"plain layout material"


def test_copy_session_artifacts_skips_artifact_with_missing_material(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path)
    good = store.publish_bytes(
        b"good bytes",
        session_id="parent-1",
        session_key="agent:main:webchat:parent-1",
        name="good.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    bad = store.publish_bytes(
        b"vanishing bytes",
        session_id="parent-1",
        session_key="agent:main:webchat:parent-1",
        name="bad.txt",
        mime="text/plain",
        source="publish_artifact",
    )
    # Drop the bad artifact's material, leaving its meta.json behind.
    store.path_for(bad).unlink()

    copied = store.copy_session_artifacts(
        source_session_id="parent-1",
        target_session_id="child-1",
        target_session_key="agent:main:webchat:child-1",
    )
    assert copied == 1  # only the artifact with intact material is carried
    _, child_path = store.resolve_for_download(good.id, session_id="child-1")
    assert child_path.read_bytes() == b"good bytes"
    with pytest.raises(ArtifactNotFoundError):
        store.resolve_for_download(bad.id, session_id="child-1")


def test_strip_artifact_markers_preserves_surrounding_whitespace() -> None:
    marker = "[generated artifact omitted: report.html (text/html)]"

    assert strip_artifact_markers_from_text(f"line1\n{marker}\nline2") in (
        "line1\nline2",
        "line1\n\nline2",
    )
    assert (
        strip_artifact_markers_from_text(f"Here is the summary. {marker} Let me know.")
        == "Here is the summary. Let me know."
    )


def test_strip_artifact_markers_handles_bracket_in_name() -> None:
    marker = artifact_marker({"name": "weird].html", "mime": "text/html"})
    assert marker == "[generated artifact omitted: weird].html (text/html)]"

    cleaned = strip_artifact_markers_from_text(f"Done!\n{marker}\nAnything else?")
    assert "]" not in cleaned
    assert ".html" not in cleaned


@pytest.fixture
def html_evidence_export(tmp_path: Path):
    script = (
        Path(__file__).resolve().parents[1]
        / "desktop/electron/scripts/live_html_evidence.py"
    )
    spec = importlib.util.spec_from_file_location("html_evidence_export", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    profile = tmp_path / "profile"
    home = profile / "opensquilla"
    database = home / "state/sessions.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE sessions(session_id TEXT PRIMARY KEY);
            INSERT INTO sessions VALUES ('session-1');
            CREATE TABLE artifact_documents(
                document_id TEXT PRIMARY KEY,session_id TEXT,head_revision_id TEXT
            );
            CREATE TABLE artifact_revisions(
                revision_id TEXT PRIMARY KEY,document_id TEXT,artifact_id TEXT
            );
        """)
    return SimpleNamespace(
        module=module,
        profile=profile,
        database=database,
        store=ArtifactStore(home / "media"),
        output=tmp_path / "evidence",
        run_root=tmp_path,
    )


@pytest.fixture
def html_evidence_timeline(html_evidence_export):
    fixture = html_evidence_export
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("""
        CREATE TABLE transcript_entries(
            id INTEGER PRIMARY KEY,message_id TEXT,created_at INTEGER,role TEXT,
            tool_call_id TEXT,tool_calls TEXT,content TEXT,reasoning_content TEXT
        )
    """)

    def export(*turns):
        for index, segments in enumerate(turns, 1):
            connection.execute(
                "INSERT INTO transcript_entries VALUES (?,?,?,'assistant',NULL,?,?,?)",
                (index, f"message-{index}", index, json.dumps(segments),
                 "PRIVATE_MESSAGE_SENTINEL", "PRIVATE_THOUGHT_SENTINEL"),
            )
        def forbid_message_reads(action, table, column, _database, _source):
            if action == sqlite3.SQLITE_READ and table == "transcript_entries" and column in {
                "content", "reasoning_content",
            }:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        connection.set_authorizer(forbid_message_reads)
        try:
            return fixture.module.safe_sqlite_timeline(connection, {"transcript_entries"})
        finally:
            connection.set_authorizer(None)

    yield SimpleNamespace(connection=connection, export=export)
    connection.close()


@pytest.mark.parametrize("failure,expected", [
    ("missing", "exact_text_missing"),
    ("multiple", "exact_text_multiple"),
    ("patch-context", "patch_context_mismatch"),
    ("patch-format", "patch_format"),
    ("schema", "schema"),
    ("permission", "permission"),
])
def test_html_evidence_classifies_persisted_production_tool_failures(
    html_evidence_timeline, failure, expected,
) -> None:
    from opensquilla.engine.runtime import _persisted_tool_result_segment
    from opensquilla.engine.types import ToolResultEvent
    from opensquilla.tools.builtin.filesystem import _apply_edit_replacements, _EditReplacement
    from opensquilla.tools.builtin.patch import Hunk, _apply_update_content, _parse_patch
    from opensquilla.tools.envelope import build_tool_failure_envelope
    from opensquilla.tools.types import InvalidToolArgumentsError

    name = "edit_file"
    try:
        if failure in {"missing", "multiple"}:
            _apply_edit_replacements(
                "visible visible", [_EditReplacement(
                    old_text="absent" if failure == "missing" else "visible",
                    new_text="PRIVATE_REPLACEMENT_SENTINEL", label="old_text",
                )], path="/private/tool-path-sentinel.html",
            )
        elif failure == "patch-context":
            name = "apply_patch"
            _apply_update_content("actual\n", [Hunk(1, 1, 1, 1, ["-expected", "+replacement"])])
        elif failure == "patch-format":
            name = "apply_patch"
            _parse_patch("PRIVATE_PATCH_SENTINEL")
        elif failure == "schema":
            raise InvalidToolArgumentsError("PRIVATE_ARGUMENT_SENTINEL")
        else:
            raise PermissionError("PRIVATE_PERMISSION_SENTINEL")
    except (RetryableToolInputError, PermissionError) as error:
        payload = json.dumps(build_tool_failure_envelope(error, name))
    else:
        pytest.fail("The production tool must reject this synthetic input")
    segment = _persisted_tool_result_segment(ToolResultEvent(
        tool_use_id="call-1", tool_name=name, result=payload, is_error=True,
    ))
    start = {"type": "tool_use", "tool_use_id": "call-1", "name": name,
             "input": {"private": "PRIVATE_ARGUMENT_SENTINEL"}}
    result = html_evidence_timeline.export([start, segment])

    assert len(result["toolCalls"]) == len(result["toolResults"]) == 1
    assert result["toolResults"][0]["is_error"] is True
    assert result["toolResults"][0]["diagnostic_class"] == expected
    serialized = json.dumps(result)
    assert "PRIVATE_" not in serialized
    assert "tool-path-sentinel" not in serialized
    assert "user_message" not in serialized
    assert "reasoning_content" not in serialized


def test_html_evidence_filters_segments_and_deduplicates_within_each_turn(
    html_evidence_timeline,
) -> None:
    use = {"type": "tool_use", "tool_use_id": "same-id", "name": "read_file",
           "input": {"path": "PRIVATE_PATH_SENTINEL"}}
    outcome = {"type": "tool_result", "tool_use_id": "same-id", "name": "read_file",
               "result": "PRIVATE_OUTPUT_SENTINEL", "is_error": False}
    result = html_evidence_timeline.export([
        None, "PRIVATE_TEXT_SENTINEL", 12, {"type": "text", "text": "PRIVATE_TEXT_SENTINEL",
        "name": "read_file", "tool_use_id": "not-a-tool"}, use, use, outcome, outcome,
        {**outcome, "name": "PRIVATE_UNKNOWN_TOOL_SENTINEL", "tool_use_id": "unknown"},
    ], [use, outcome])

    assert len(result["toolCalls"]) == len(result["toolResults"]) == 2
    assert [item["transcript_id"] for item in result["toolResults"]] == [1, 2]
    assert all(item["diagnostic_class"] == "none" for item in result["toolResults"])
    assert "PRIVATE_" not in json.dumps(result)


@pytest.mark.parametrize("payload", [
    "PRIVATE_RAW_SENTINEL",
    {"error_class": "PRIVATE_ERROR_SENTINEL", "user_message": "PRIVATE_MESSAGE_SENTINEL"},
    {"error_class": {"secret": "PRIVATE_NESTED_SENTINEL"}},
    {"error_class": "RetryableToolInputError", "user_message": {
        "secret": "PRIVATE_NESTED_SENTINEL",
    }},
    {"error_class": "RetryableToolInputError", "user_message":
     "Unrecognized failure containing edit_file could not find old_text in PRIVATE_SENTINEL"},
    {"cause": {"error_class": "PermissionError", "secret": "PRIVATE_NESTED_SENTINEL"}},
])
def test_html_evidence_unknown_failures_never_export_payloads(
    html_evidence_timeline, payload,
) -> None:
    result = html_evidence_timeline.export([{
        "type": "tool_result", "name": "edit_file", "tool_use_id": "call-1",
        "is_error": True, "result": payload if isinstance(payload, str) else json.dumps(payload),
        "execution_status": {"reason": {"secret": "PRIVATE_EXECUTION_SENTINEL"}},
    }])

    assert result["toolResults"][0]["diagnostic_class"] == "unknown"
    assert "PRIVATE_" not in json.dumps(result)


def test_html_evidence_filters_metadata_and_requires_boolean_error_flags(
    html_evidence_timeline,
) -> None:
    connection = html_evidence_timeline.connection
    connection.execute(
        "INSERT INTO transcript_entries VALUES (20,?,?, 'assistant',NULL,?,NULL,NULL)",
        ("PRIVATE MESSAGE SENTINEL", "PRIVATE TIMESTAMP SENTINEL", json.dumps([{
            "type": "tool_result", "name": "edit_file", "tool_use_id": "call-1",
            "is_error": "PRIVATE ERROR FLAG SENTINEL", "result": "PRIVATE OUTPUT SENTINEL",
        }, {"type": "tool_result", "name": "edit_file", "tool_use_id": "PRIVATE ID SENTINEL",
            "is_error": True, "result": "PRIVATE OUTPUT SENTINEL"}])),
    )
    result = html_evidence_timeline.export()

    outcome, = result["toolResults"]
    assert outcome["is_error"] is None
    assert outcome["diagnostic_class"] == "unknown"
    assert "message_id" not in outcome
    assert "created_at" not in outcome
    assert "PRIVATE" not in json.dumps(result)


def test_html_evidence_preserves_truncation_scope_and_legacy_unknown_status(
    html_evidence_timeline,
) -> None:
    from opensquilla.engine.runtime import _persisted_tool_result_segment
    from opensquilla.engine.types import ToolResultEvent

    segment = _persisted_tool_result_segment(ToolResultEvent(
        tool_use_id="read-1", tool_name="read_file", result="PRIVATE_OUTPUT_SENTINEL" * 20,
        is_error=False,
    ), max_chars=24)
    html_evidence_timeline.connection.execute(
        "INSERT INTO transcript_entries VALUES (10,'legacy-message',10,'tool',"
        "'legacy-call',NULL,'PRIVATE_LEGACY_OUTPUT_SENTINEL',NULL)"
    )
    result = html_evidence_timeline.export([segment, {
        "type": "tool_result", "name": "read_file", "tool_use_id": "read-2",
        "result": "PRIVATE_OUTPUT_SENTINEL", "is_error": False,
        "execution_status": {"truncated": True, "secret": "PRIVATE_EXECUTION_SENTINEL"},
    }])

    persisted, execution, legacy = result["toolResults"]
    assert persisted["persisted_result_truncated"] is True
    assert "execution_status_truncated" not in persisted
    assert persisted["diagnostic_class"] == execution["diagnostic_class"] == "none"
    assert execution["execution_status_truncated"] is True
    assert "persisted_result_truncated" not in execution
    assert legacy["tool_call_id"] == "legacy-call"
    assert legacy["is_error"] is None
    assert legacy["diagnostic_class"] == "unknown"
    assert "PRIVATE_" not in json.dumps(result)


def test_html_evidence_exports_only_public_and_persisted_revision_bundles(
    html_evidence_export,
) -> None:
    fixture = html_evidence_export
    public = fixture.store.publish_bytes(
        b"<!doctype html><h1>Public</h1>",
        session_id="session-1",
        session_key="agent:main:session-1",
        name="public.html",
        mime="text/html",
        source="publish_artifact",
    )
    revisions = []
    for label in ("history", "head", "unreferenced"):
        bundle = ArtifactBundle(
            entrypoint="index.html",
            files=(
                ArtifactBundleSourceFile(
                    "index.html", "text/html", f"<!doctype html><h1>{label}</h1>".encode()
                ),
                ArtifactBundleSourceFile("assets/style.css", "text/css", label.encode()),
            ),
        )
        ref = fixture.store.publish_bundle(
            bundle,
            session_id="session-1",
            session_key="agent:main:session-1",
            name="index.html",
            mime="text/html",
            source="artifact_revision",
            visibility="internal",
        )
        revisions.append((ref, bundle))
    history, head, unreferenced = (item[0] for item in revisions)
    with sqlite3.connect(fixture.database) as connection:
        connection.execute(
            "INSERT INTO artifact_documents VALUES ('document-1','session-1','revision-head')"
        )
        connection.executemany(
            "INSERT INTO artifact_revisions VALUES (?,'document-1',?)",
            [("revision-history", history.id), ("revision-head", head.id)],
        )
    assert [ref.id for ref in fixture.store.list_refs(session_id="session-1", limit=20).refs] == [
        public.id
    ]

    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root
    )

    assert result["complete"] is True
    assert result["errors"] == []
    exported = {item["artifactId"]: item for item in result["published"]}
    assert set(exported) == {public.id, history.id, head.id}
    assert unreferenced.id not in exported
    assert exported[history.id]["headDocumentIds"] == []
    assert exported[head.id]["headDocumentIds"] == ["document-1"]
    for ref, bundle in revisions[:2]:
        item = exported[ref.id]
        assert item["bundleDigest"] == artifact_bundle_manifest(bundle).bundle_digest
        assert {file["path"]: file["sha256"] for file in item["files"]} == {
            file.path: hashlib.sha256(file.data).hexdigest() for file in bundle.files
        }
        for file in bundle.files:
            assert (fixture.run_root / item["directory"] / file.path).read_bytes() == file.data


@pytest.mark.parametrize("include_owning_session", [False, True])
def test_html_evidence_rejects_cross_session_revision_reference(
    html_evidence_export, include_owning_session: bool
) -> None:
    fixture = html_evidence_export
    foreign = fixture.store.publish_bytes(
        b"<!doctype html><h1>Other session</h1>",
        session_id="session-2",
        session_key="agent:main:session-2",
        name="foreign.html",
        mime="text/html",
        source="artifact_revision",
        visibility="internal",
    )
    with sqlite3.connect(fixture.database) as connection:
        connection.execute(
            "INSERT INTO artifact_documents VALUES ('document-1','session-1','revision-1')"
        )
        connection.execute(
            "INSERT INTO artifact_revisions VALUES ('revision-1','document-1',?)", (foreign.id,)
        )
        if include_owning_session:
            connection.execute("INSERT INTO sessions VALUES ('session-2')")
            connection.execute(
                "INSERT INTO artifact_documents VALUES ('document-2','session-2','revision-2')"
            )
            connection.execute(
                "INSERT INTO artifact_revisions VALUES ('revision-2','document-2',?)", (foreign.id,)
            )

    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root
    )

    assert result["complete"] is False
    assert {"artifactId": foreign.id, "errorClass": "ArtifactNotFoundError"} in result["errors"]
    if include_owning_session:
        assert len(result["published"]) == 1
        assert result["published"][0]["artifactId"] == foreign.id
        assert result["published"][0]["headDocumentIds"] == ["document-2"]
    else:
        assert result["published"] == []
        assert not (fixture.output / "published" / foreign.id).exists()
    assert result["rescue"]["files"]


@pytest.mark.parametrize("failure", ["public-list", "revision-query"])
def test_html_evidence_read_errors_keep_raw_rescue(
    html_evidence_export, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    fixture = html_evidence_export
    payload = b"<!doctype html><h1>Preserve this material</h1>"
    fixture.store.publish_bytes(
        payload,
        session_id="session-1",
        session_key="agent:main:session-1",
        name="recover.html",
        mime="text/html",
        source="publish_artifact",
    )
    if failure == "public-list":
        def unavailable(self, **kwargs):
            raise OSError("private read diagnostic must not be exported")

        monkeypatch.setattr(ArtifactStore, "list_refs", unavailable)
        error_class = "OSError"
    else:
        with sqlite3.connect(fixture.database) as connection:
            connection.execute(
                "ALTER TABLE artifact_revisions RENAME COLUMN document_id TO unavailable_column"
            )
        error_class = "OperationalError"

    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root
    )

    assert result["complete"] is False
    assert any(item["errorClass"] == error_class for item in result["errors"])
    assert "private read diagnostic" not in json.dumps(result)
    rescued = result["rescue"]
    expected_sha = hashlib.sha256(payload).hexdigest()
    copied = next(file for file in rescued["files"] if file["sha256"] == expected_sha)
    assert (fixture.run_root / rescued["directory"] / copied["path"]).read_bytes() == payload


@pytest.fixture
def html_evidence_source(html_evidence_export):
    fixture = html_evidence_export
    fixture.workspace = fixture.profile / "opensquilla/workspace"
    fixture.workspace.mkdir(parents=True)
    fixture.source = fixture.workspace / "index.html"
    fixture.payload = (
        b'<!doctype html><link rel="stylesheet" href="styles.css">'
        b'<h1>Registration fixture</h1><script src="script.js"></script>'
    )
    fixture.source.write_bytes(fixture.payload)
    (fixture.workspace / "styles.css").write_text('body { color: blue }')
    (fixture.workspace / "script.js").write_text('document.title = "Synthetic registration";')
    (fixture.workspace / "MEMORY.md").write_text("PRIVATE_MEMORY_SENTINEL")
    (fixture.workspace / "unrelated.html").write_text("UNRELATED_SOURCE_SENTINEL")
    fixture.ref = fixture.store.publish_bytes(
        fixture.payload, session_id="session-1", session_key="agent:main:session-1",
        name="index.html", mime="text/html", source="publish_artifact",
    )
    fixture.call = {"id": "publish-1", "name": "publish_artifact", "arguments": {
        "path": "index.html", "bundle": "none",
    }}
    with sqlite3.connect(fixture.database) as connection:
        connection.executescript("""
            CREATE TABLE transcript_entries(
                id INTEGER PRIMARY KEY,session_id TEXT,message_id TEXT,
                created_at INTEGER,role TEXT,tool_call_id TEXT,tool_calls TEXT,content TEXT
            );
        """)
        connection.execute(
            "INSERT INTO transcript_entries VALUES (1,'session-1','message-1',1,'assistant',"
            "NULL,?,'PRIVATE_THOUGHT_SENTINEL')", (json.dumps([fixture.call]),),
        )
    return fixture


@pytest.mark.parametrize("argument_shape", ["native", "function-json", "input"])
def test_html_evidence_marks_missing_references_and_preserves_exact_source_dependencies(
    html_evidence_source, argument_shape: str,
) -> None:
    fixture = html_evidence_source
    call = fixture.call
    if argument_shape == "function-json":
        call = {"id": "publish-1", "function": {
            "name": "publish_artifact", "arguments": json.dumps(call["arguments"]),
        }}
    elif argument_shape == "input":
        call = {"id": "publish-1", "name": "publish_artifact", "input": call["arguments"]}
    with sqlite3.connect(fixture.database) as connection:
        connection.execute("UPDATE transcript_entries SET tool_calls=?", (json.dumps([call]),))
    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root,
    )
    assert result["complete"] is False
    published, = result["published"]
    assert published["storageEvidenceComplete"] is True
    assert published["projectEvidence"] == {
        "complete": False, "warningCodes": ["missing_dependency"],
        "missingPaths": ["script.js", "styles.css"],
    }
    assert [item["path"] for item in published["files"]] == ["index.html"]
    recovered, = result["unpublishedDependencies"]
    assert recovered["identityProof"] == "same_session_publish_path_and_entry_sha256"
    assert recovered["complete"] is True
    assert recovered["sourceLocator"] == "index.html"
    assert {item["path"] for item in recovered["files"]} == {
        "index.html", "styles.css", "script.js",
    }
    for item in recovered["files"]:
        data = (fixture.run_root / recovered["directory"] / item["path"]).read_bytes()
        assert data == (fixture.workspace / item["path"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == item["sha256"]
    for path in fixture.output.rglob("*"):
        if path.is_file():
            assert not any(marker in path.read_bytes() for marker in (
                b"PRIVATE_MEMORY_SENTINEL", b"UNRELATED_SOURCE_SENTINEL",
                b"PRIVATE_THOUGHT_SENTINEL",
            ))
    # The immutable publication has not been expanded to the recovered source bundle.
    assert fixture.store.describe_preview_bundle(fixture.ref.id, session_id="session-1") is None


@pytest.mark.parametrize("reason", [
    "foreign-session", "changed-entry", "wrong-tool", "missing-locator", "missing-source",
    "escaping-source", "symlink-source", "malformed-arguments",
])
def test_html_evidence_dependency_recovery_rejects_unproven_sources(
    html_evidence_source, reason: str,
) -> None:
    fixture = html_evidence_source
    call = fixture.call
    if reason == "changed-entry":
        fixture.source.write_bytes(fixture.payload + b"<!-- different version -->")
    elif reason == "missing-source":
        fixture.source.unlink()
    elif reason == "wrong-tool":
        call["name"] = "read_file"
    elif reason == "missing-locator":
        call["arguments"].pop("path")
    elif reason == "escaping-source":
        outside = fixture.run_root / "outside.html"
        outside.write_bytes(fixture.payload)
        call["arguments"]["path"] = str(outside)
    elif reason == "symlink-source":
        target = fixture.workspace / "actual.html"
        fixture.source.rename(target)
        try:
            fixture.source.symlink_to(target)
        except OSError:
            pytest.skip("test host cannot create symlinks")
    elif reason == "malformed-arguments":
        call["arguments"] = "not json"
    with sqlite3.connect(fixture.database) as connection:
        connection.execute("UPDATE transcript_entries SET tool_calls=?", (json.dumps([call]),))
        if reason == "foreign-session":
            connection.execute("UPDATE transcript_entries SET session_id='session-2'")
    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root,
    )
    assert result["complete"] is False
    assert len(result["published"]) == 1
    assert result["unpublishedDependencies"] == []
    assert not (fixture.output / "unpublished-dependencies").exists()


def test_html_evidence_dependency_recovery_excludes_sensitive_and_escaping_references(
    html_evidence_source,
) -> None:
    fixture = html_evidence_source
    css = b'@import "MEMORY.md"; @import "../outside.css"; body { color: blue; }'
    (fixture.workspace / "styles.css").write_bytes(css)
    (fixture.workspace.parent / "outside.css").write_text("PRIVATE_OUTSIDE_SENTINEL")
    from opensquilla.artifacts import _read_regular_bundle_file

    with patch(
        "opensquilla.artifacts._read_regular_bundle_file", wraps=_read_regular_bundle_file,
    ) as reads:
        result = fixture.module.export_html_evidence(
            fixture.profile, fixture.output, fixture.run_root,
        )
    assert not any(
        call.args[0] in {fixture.workspace / "MEMORY.md", fixture.workspace.parent / "outside.css"}
        for call in reads.call_args_list
    )
    recovered, = result["unpublishedDependencies"]
    assert recovered["complete"] is False
    assert "outside_or_unsafe_dependency" in recovered["warningCodes"]
    assert {item["path"] for item in recovered["files"]} == {
        "index.html", "styles.css", "script.js",
    }
    for path in fixture.output.rglob("*"):
        if path.is_file():
            assert b"PRIVATE_MEMORY_SENTINEL" not in path.read_bytes()
            assert b"PRIVATE_OUTSIDE_SENTINEL" not in path.read_bytes()


@pytest.mark.parametrize("locator", ["MEMORY.md", "index.json", "memory/index.html"])
def test_html_evidence_rejects_private_source_locator_before_read(
    html_evidence_source, monkeypatch: pytest.MonkeyPatch, locator: str,
) -> None:
    fixture = html_evidence_source
    private = fixture.workspace / locator
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_bytes(fixture.payload)
    fixture.call["arguments"]["path"] = locator
    with sqlite3.connect(fixture.database) as connection:
        connection.execute(
            "UPDATE transcript_entries SET tool_calls=?", (json.dumps([fixture.call]),),
        )
    read_bytes = Path.read_bytes

    def guarded_read(path: Path):
        assert path != private, "excluded source locator must not be opened even for hashing"
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    result = fixture.module.export_html_evidence(
        fixture.profile, fixture.output, fixture.run_root,
    )
    assert result["complete"] is False
    assert result["unpublishedDependencies"] == []
