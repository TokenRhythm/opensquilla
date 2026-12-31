from __future__ import annotations

import os
from pathlib import Path

import pytest

from opensquilla.memory.sync_manager import MemorySyncManager


class NoopStore:
    def __init__(self) -> None:
        self.indexed: list[str] = []
        self.removed: list[str] = []

    async def index_file(self, *, path: str, content: str, source: object) -> int:
        self.indexed.append(path)
        return 1

    async def remove_file(self, path: str) -> None:
        self.removed.append(path)
        return None


def test_sync_manager_scans_archive_as_curated_memory_subdir(tmp_path):
    workspace = tmp_path / "workspace"
    memory = workspace / "memory"
    archive = memory / "archive"
    hidden = memory / ".private"
    archive.mkdir(parents=True)
    hidden.mkdir(parents=True)
    (workspace / "MEMORY.md").write_text("root\n", encoding="utf-8")
    (memory / "a.md").write_text("a\n", encoding="utf-8")
    (memory / ".hidden.md").write_text("hidden file\n", encoding="utf-8")
    (archive / "x.md").write_text("archive is curated if user-created\n", encoding="utf-8")
    (hidden / "x.md").write_text("hidden\n", encoding="utf-8")

    manager = MemorySyncManager(
        store=NoopStore(),
        workspace_dir=workspace,
        memory_dir=memory,
    )

    assert sorted(manager._scan_files()) == [
        "MEMORY.md",
        "memory/a.md",
        "memory/archive/x.md",
    ]


@pytest.mark.parametrize(
    ("blocked", "error"),
    [
        ("MEMORY.md", PermissionError),
        ("memory", PermissionError),
        ("memory/notes", PermissionError),
        ("memory/notes", OSError),
        ("memory/notes/a.md", PermissionError),
    ],
)
async def test_incomplete_scan_preserves_index_and_retries_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str, error: type[OSError],
) -> None:
    memory = tmp_path / "memory"
    notes = memory / "notes"
    notes.mkdir(parents=True)
    (tmp_path / "MEMORY.md").write_text("root", encoding="utf-8")
    (notes / "a.md").write_text("keep", encoding="utf-8")
    store = NoopStore()
    manager = MemorySyncManager(store, tmp_path, memory)
    await manager.sync("manual")
    initial = dict(manager._mtimes)
    (memory / "new.md").write_text("added", encoding="utf-8")
    denied = tmp_path / blocked

    def deny_access(original):
        def check(path, *args, **kwargs):
            if not isinstance(path, int) and Path(path) == denied:
                raise error("unavailable")
            return original(path, *args, **kwargs)
        return check

    with monkeypatch.context() as patch:
        if blocked == "memory/notes":
            patch.setattr(os, "scandir", deny_access(os.scandir))
        else:
            # Python 3.14 path predicates return False even for access errors.
            predicate = "is_dir" if blocked == "memory" else "is_file"
            original = getattr(Path, predicate)
            patch.setattr(Path, predicate, lambda p: p != denied and original(p))
            patch.setattr(Path, "stat", deny_access(Path.stat))
        await manager.warm_session("session")
        assert manager._mtimes == initial
        assert not store.removed
        assert len(store.indexed) == 2

    await manager.warm_session("session")
    assert sorted(store.indexed) == ["MEMORY.md", "memory/new.md", "memory/notes/a.md"]
    assert not store.removed
    (notes / "a.md").unlink()
    await manager.sync("manual")
    assert store.removed == ["memory/notes/a.md"]


@pytest.mark.parametrize("error", [PermissionError, OSError])
async def test_failed_initial_memory_scan_can_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[OSError],
) -> None:
    memory = tmp_path / "memory"
    memory.mkdir()
    (memory / "a.md").write_text("note", encoding="utf-8")
    store = NoopStore()
    manager = MemorySyncManager(store, tmp_path, memory)
    original = Path.stat

    def deny(path, *args, **kwargs):
        if path == memory:
            raise error("unavailable")
        return original(path, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(Path, "stat", deny)
            await manager.start()
            assert manager._running and not manager._index_paths_reconciled
            assert not store.indexed and not store.removed
        await manager.warm_session("session")
        assert store.indexed == ["memory/a.md"]
        assert manager._index_paths_reconciled
    finally:
        await manager.stop()


@pytest.mark.skipif(os.name == "nt", reason="Windows symlink privilege is not assumed")
def test_scan_limits_symlinks_to_regular_files_within_memory(tmp_path: Path) -> None:
    memory = tmp_path / "memory"
    archive = memory / "archive"
    archive.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    (other / "hidden.md").write_text("outside", encoding="utf-8")
    (memory / "external").symlink_to(other, target_is_directory=True)
    (memory / "loop").symlink_to(memory, target_is_directory=True)
    (memory / "self.md").symlink_to(memory / "self.md")
    (memory / "link.md").symlink_to(memory / "real.md")
    (memory / "real.md").write_text("note", encoding="utf-8")
    (archive / "outside.md").symlink_to(other / "hidden.md")
    assert sorted(MemorySyncManager(NoopStore(), tmp_path, memory)._scan_files()) == [
        "memory/link.md", "memory/real.md",
    ]


@pytest.mark.asyncio
async def test_sync_force_rescans_unchanged_memory_sources(tmp_path):
    workspace = tmp_path / "workspace"
    memory = workspace / "memory"
    memory.mkdir(parents=True)
    (workspace / "MEMORY.md").write_text("root\n", encoding="utf-8")
    (memory / "a.md").write_text("a\n", encoding="utf-8")
    store = NoopStore()
    manager = MemorySyncManager(store=store, workspace_dir=workspace, memory_dir=memory)

    await manager.sync(reason="manual")
    first_indexed = list(store.indexed)
    await manager.sync(reason="manual")
    second_indexed = store.indexed[len(first_indexed) :]
    await manager.sync(reason="manual", force=True)
    forced_indexed = store.indexed[len(first_indexed) + len(second_indexed) :]

    assert sorted(first_indexed) == ["MEMORY.md", "memory/a.md"]
    assert second_indexed == []
    assert sorted(forced_indexed) == ["MEMORY.md", "memory/a.md"]


@pytest.mark.asyncio
async def test_sync_force_overrides_search_clean_fast_path(tmp_path):
    workspace = tmp_path / "workspace"
    memory = workspace / "memory"
    memory.mkdir(parents=True)
    (workspace / "MEMORY.md").write_text("root\n", encoding="utf-8")
    store = NoopStore()
    manager = MemorySyncManager(store=store, workspace_dir=workspace, memory_dir=memory)

    await manager.sync(reason="manual")
    first_count = len(store.indexed)
    sync_calls: list[dict[str, object]] = []

    async def fake_do_file_sync(**kwargs: object) -> set[str]:
        sync_calls.append(kwargs)
        return set()

    manager._do_file_sync = fake_do_file_sync  # type: ignore[method-assign]
    await manager.sync(reason="search")
    await manager.sync(reason="search:tool")
    await manager.sync(reason="search:admin")
    search_count = len(store.indexed)
    await manager.sync(reason="search:tool", force=True)

    assert first_count == 1
    assert search_count == first_count
    assert sync_calls == [{"force": True}]
