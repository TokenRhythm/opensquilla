"""Regenerate the v0.5.8 schema from its pinned release, including storage startup."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github/scripts"))
import upgrade_baseline as baseline  # noqa: E402


def _initialize(work: Path) -> None:
    """Run both migration and first connect exclusively against the tag's Python sources."""
    from opensquilla.persistence import migrator
    from opensquilla.session import storage

    for module in (migrator, storage):
        assert Path(module.__file__).resolve().is_relative_to(work / "src")
        print(module.__file__)
    database = str(work / "sessions.db")
    if Path(database).exists():
        raise FileExistsError("Fixture generation requires a fresh temporary database")
    applied = migrator.apply_pending(database, work / "migrations")
    assert len(applied) == 51

    async def connect() -> None:
        instance = await storage.SessionStorage.open(database)
        await instance.close()

    asyncio.run(connect())


def _catalog(db: sqlite3.Connection) -> dict[str, tuple[str, str, str]]:
    return {
        name: (kind, table, sql)
        for name, kind, table, sql in db.execute(
            "SELECT name, type, tbl_name, sql FROM sqlite_master "
            "WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' "
            "AND NOT (type='table' AND name GLOB 'transcript_fts_*') "
            "ORDER BY CASE type WHEN 'table' THEN 1 WHEN 'index' THEN 2 ELSE 3 END, name"
        )
    }


def build(work: Path) -> None:
    env = dict(
        os.environ, GIT_LFS_SKIP_SMUDGE="1", PYTHONPATH=str(work / "src"),
        HOME=str(work), USERPROFILE=str(work), OPENSQUILLA_HOME=str(work / "home"),
        OPENSQUILLA_USER_STATE_DIR=str(work / "state"), OPENSQUILLA_TEST_PROFILE_LOCK_ROOT="1",
    )
    with subprocess.Popen(
        ["git", "archive", baseline.SOURCE_SHA_V058, "src/opensquilla/*.py", "migrations/*.py"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE,
    ) as archive:
        with tarfile.open(fileobj=archive.stdout, mode="r|") as files:
            files.extractall(work, filter="data")
        if archive.wait():
            raise RuntimeError("Cannot extract pinned OpenSquilla sources")
    subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve()), "--initialize"],
        cwd=work, env=env, check=True,
    )
    with closing(sqlite3.connect(":memory:")) as previous:
        previous.executescript(baseline.schema_sql())
        old = _catalog(previous)
    with closing(sqlite3.connect(work / "sessions.db")) as fresh:
        new = _catalog(fresh)
        assert "transcript_fts" in new
        assert fresh.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    replaced = sorted({
        table for name, (_, table, _) in old.items() if old[name] != new.get(name)
    })
    delta = "".join(
        sql + ";\n" for name, (_, table, sql) in new.items()
        if old.get(name) != new[name] or table in replaced
    )
    ledger = baseline.read_ledger(work / "sessions.db")
    sql = baseline._compose_schema_v058(replaced, delta, ledger)
    with closing(sqlite3.connect(":memory:")) as replay:
        replay.executescript(sql)
        assert _catalog(replay) == new
        assert replay.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    base = baseline.manifest()
    spec = {
        "baseline_version": "0.5.8",
        "source_sha": baseline.SOURCE_SHA_V058,
        "base_sql_sha256": base["sql_sha256"],
        "storage_source_sha256": digest(work / "src/opensquilla/session/storage.py"),
        "migrator_source_sha256": digest(work / "src/opensquilla/persistence/migrator.py"),
        "sql_sha256": hashlib.sha256(sql.encode()).hexdigest(),
        "replaced_tables": replaced,
    }
    inventory = {p.name: digest(p) for p in sorted((work / "migrations").glob("V*.py"))}
    for key, values in (("migration_files", inventory), ("ledger", ledger)):
        assert len(values) == 51 and base[key].items() <= values.items()
        spec[key] = {k: v for k, v in values.items() if k not in base[key]}
    output = baseline.FIXTURE_V058
    output.mkdir(parents=True, exist_ok=True)
    (output / "sessions.delta.sql").write_bytes(delta.encode())
    (output / "manifest.json").write_bytes((json.dumps(spec, indent=2) + "\n").encode())


if __name__ == "__main__":
    if sys.argv[1:] == ["--initialize"]:
        _initialize(Path.cwd())
    else:
        with tempfile.TemporaryDirectory(prefix="opensquilla-v058-") as temp:
            build(Path(temp).resolve())
