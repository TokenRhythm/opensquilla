"""Pinned session schemas and migration ledgers for release gates (standard library only)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[2] / "tests/fixtures/upgrade-v054"
SOURCE_SHA = "3877f9668c527a2a74c9b72bab160155669b040d"
FIXTURE_V058 = FIXTURE.with_name("upgrade-v058")
SOURCE_SHA_V058 = "e41d20356bf41053f5c3f65aa95ca537ccc2d6dc"


def manifest() -> dict:
    result = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
    if result["source_sha"] != SOURCE_SHA or len(result["ledger"]) != 41:
        raise ValueError("v0.5.4 baseline provenance or complete ledger is invalid")
    return result


def schema_sql() -> str:
    payload = (FIXTURE / "sessions.sql").read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest()["sql_sha256"]:
        raise ValueError("v0.5.4 baseline SQL digest mismatch")
    return payload.decode("utf-8")


def manifest_v058() -> dict:
    base = manifest()
    result = json.loads((FIXTURE_V058 / "manifest.json").read_text(encoding="utf-8"))
    if result["source_sha"] != SOURCE_SHA_V058 or result["base_sql_sha256"] != base["sql_sha256"]:
        raise ValueError("v0.5.8 baseline provenance is invalid")
    for key in ("ledger", "migration_files"):
        if base[key].keys() & result[key].keys():
            raise ValueError("v0.5.8 inventory overrides a pinned v0.5.4 migration")
        result[key] = {**base[key], **result[key]}
        if len(result[key]) != 51:
            raise ValueError("v0.5.8 baseline inventory is incomplete")
    return result


def _compose_schema_v058(replaced: list[str], delta: str, ledger: dict[str, str]) -> str:
    # Reuse only unchanged DDL. Never inherit v0.5.4 audit IDs, dates or rows.
    with closing(sqlite3.connect(":memory:")) as base:
        base.executescript(schema_sql())
        shared = [
            sql + ";" for table, sql in base.execute(
                "SELECT tbl_name, sql FROM sqlite_master WHERE sql IS NOT NULL "
                "AND name NOT GLOB 'sqlite_*' ORDER BY rowid"
            ) if table not in replaced
        ]
    return "\n".join([
        "BEGIN;", *shared, delta,
        "INSERT INTO _yoyo_version(version) VALUES (2);",
        "INSERT INTO _yoyo_migration(migration_id, migration_hash) VALUES",
        ",\n".join(f"('{key}', '{digest}')" for key, digest in sorted(ledger.items())) + ";",
        "INSERT INTO _yoyo_log(id, migration_hash, migration_id, operation) "
        "SELECT substr(migration_hash, 1, 32), migration_hash, migration_id, 'apply' "
        "FROM _yoyo_migration;",
        "INSERT INTO usage_billing_receipt_state VALUES (1, 0, 1);",
        "INSERT INTO usage_accounting_state VALUES (1, 0);",
        "COMMIT;", "",
    ])


def schema_sql_v058() -> str:
    spec = manifest_v058()
    delta = (FIXTURE_V058 / "sessions.delta.sql").read_bytes().decode("utf-8")
    sql = _compose_schema_v058(spec["replaced_tables"], delta, spec["ledger"])
    if hashlib.sha256(sql.encode()).hexdigest() != spec["sql_sha256"]:
        raise ValueError("v0.5.8 baseline SQL digest mismatch")
    return sql


def read_ledger(database: Path) -> dict[str, str]:
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        return dict(connection.execute(
            "SELECT migration_id, migration_hash FROM _yoyo_migration ORDER BY migration_id"
        ))


def verify_ledger(database: Path, *, exact: bool = False) -> dict[str, str]:
    return _verify_ledger(database, manifest(), exact)


def verify_ledger_v058(database: Path, *, exact: bool = False) -> dict[str, str]:
    return _verify_ledger(database, manifest_v058(), exact)


def _verify_ledger(database: Path, spec: dict, exact: bool) -> dict[str, str]:
    expected = spec["ledger"]
    actual = read_ledger(database)
    changed = sorted(key for key, value in expected.items() if actual.get(key) != value)
    if changed or (exact and actual != expected):
        version = spec["baseline_version"]
        raise AssertionError(
            f"v{version} migration ledger was not retained: {changed or 'extra IDs'}"
        )
    return actual
