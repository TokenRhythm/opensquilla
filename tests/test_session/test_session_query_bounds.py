"""Result and work bounds for session summaries shared by multiple callers."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from opensquilla.gateway.rpc_sessions import _list_task_rows_by_session, _list_transcript_titles
from opensquilla.gateway.session_view import build_session_view_item
from opensquilla.gateway.subagent_announce import _list_latest_task_rows_for_sessions
from opensquilla.session import storage as storage_module
from opensquilla.session.models import SessionNode, TranscriptEntry
from opensquilla.session.recovery_reads import recovery_read_scope
from opensquilla.session.storage import SessionStorage, StorageBusyError
from opensquilla.tools.builtin.session_search import create_session_search_tool
from opensquilla.tools.registry import ToolRegistry


async def seed_tasks(storage, keys, count):
    # The production connection uses autocommit. Seed the same ordered fixture
    # in one transaction, then exercise the read bounds after it commits.
    await storage.conn.execute("BEGIN")
    try:
        await storage.conn.executemany(
            """INSERT INTO agent_tasks
            (task_id, session_key, source_kind, queue_mode, status, created_at, updated_at, details)
            VALUES (?, ?, 'webui', 'followup', ?, ?, ?, ?)""",
            [
                (f"{key}-{index:04d}", key, "failed" if index == count - 1 else "succeeded",
                 index // 3, index // 3, '{"evidence":"exact-only"}')
                for key in keys for index in range(count)
            ],
        )
        await storage.conn.commit()
    except BaseException:
        await storage.conn.rollback()
        raise


@pytest.mark.asyncio
async def test_task_summary_bounds_rows_before_python_and_matches_old_order(tmp_path, monkeypatch):
    keys = [f"agent:main:webchat:bounded-{i}" for i in range(10)]
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        await seed_tasks(storage, keys, 1000)
        async with storage.conn.execute(
            "SELECT task_id, session_key FROM agent_tasks "
            "ORDER BY session_key ASC, created_at DESC, rowid DESC"
        ) as cursor:
            oracle = await cursor.fetchall()
            cursor_class = type(cursor)
        expected = {key: [] for key in keys}
        for row in oracle:
            if len(expected[row["session_key"]]) < 100:
                expected[row["session_key"]].append(row["task_id"])

        fetched, constructed = [], []
        fetchall = cursor_class.fetchall
        deserialize = storage_module._deserialize_row

        async def counted_fetchall(cursor):
            rows = await fetchall(cursor)
            fetched.extend(rows)
            return rows

        def counted_deserialize(row):
            if "task_id" in row:
                constructed.append(row["task_id"])
            return deserialize(row)

        monkeypatch.setattr(cursor_class, "fetchall", counted_fetchall)
        monkeypatch.setattr(storage_module, "_deserialize_row", counted_deserialize)
        grouped = await storage.list_agent_tasks_for_sessions(keys)
        assert len(fetched) == len(constructed) == 1000
        assert {key: [task.task_id for task in rows] for key, rows in grouped.items()} == expected
        assert all(task.details is None for rows in grouped.values() for task in rows)


@pytest.mark.asyncio
async def test_directory_tasks_filter_inside_recent_window_before_fetch(tmp_path, monkeypatch):
    key = "agent:main:webchat:directory"
    other = "agent:main:webchat:other"
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        await seed_tasks(storage, [key, other], 102)
        # The latest three rows have the same created_at. Put the latest ID
        # first lexically so that ordering by ID instead of rowid would fail.
        await storage.conn.execute(
            "UPDATE agent_tasks SET task_id = 'a-latest' WHERE task_id = ?", (f"{key}-0101",),
        )
        # The oldest included task is active, as is the first excluded one.
        await storage.conn.executemany(
            "UPDATE agent_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
            [
                ("running", 9999, f"{key}-0001"),
                ("queued", 9998, f"{key}-0002"),
                ("running", 9000, f"{key}-0098"),
                ("running", 8000, f"{key}-0099"),
                ("queued", 7000, f"{key}-0100"),
                ("running", 6000, f"{other}-0101"),
            ],
        )
        full = await storage.list_agent_tasks_for_sessions([key, other])
        assert len(full[key]) == len(full[other]) == 100
        expected = {
            session: [
                row for i, row in enumerate(rows) if i == 0 or row.status in {"running", "queued"}
            ]
            for session, rows in full.items()
        }
        async with storage.conn.execute("SELECT 1") as cursor:
            cursor_class = type(cursor)
        fetchall = cursor_class.fetchall
        fetched = []

        async def counted_fetchall(cursor):
            rows = await fetchall(cursor)
            fetched.extend(rows)
            return rows

        monkeypatch.setattr(cursor_class, "fetchall", counted_fetchall)
        grouped = await storage.list_session_directory_tasks([key, other])
        assert grouped == expected
        assert [row.task_id for row in grouped[key]] == [
            "a-latest", f"{key}-0100", f"{key}-0099", f"{key}-0098", f"{key}-0002",
        ]
        assert [row.task_id for row in grouped[other]] == [f"{other}-0101"]
        assert len(fetched) == 6
        assert all("details" not in row.keys() for row in fetched)
        session = SessionNode(session_key=key, session_id="directory", updated_at=10)
        view = build_session_view_item(session, entry_count=0, task_rows=grouped[key], now_ms=10000)
        assert view["lastActivityAt"] == 9998
        assert view["runStatus"] == "running"


@pytest.mark.asyncio
async def test_directory_tasks_use_recency_index_after_reopening_existing_store(
    tmp_path, monkeypatch,
):
    path = str(tmp_path / "sessions.db")
    key = "agent:main:webchat:long-history"
    async with SessionStorage(path) as storage:
        await seed_tasks(storage, [key], 1000)
        await storage.conn.execute("DROP INDEX IF EXISTS idx_agent_tasks_session_created")

    async with SessionStorage(path) as storage:
        async with storage.conn.execute(
            "EXPLAIN QUERY PLAN SELECT rowid, created_at, status FROM agent_tasks "
            "WHERE session_key = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (key, 100),
        ) as cur:
            plan = " ".join(row[3] for row in await cur.fetchall())
        assert "idx_agent_tasks_session_created" in plan
        assert "TEMP B-TREE" not in plan

        # Check the real query too. Its outer sort over the bounded rows is allowed.
        queries = []
        connection_class = type(storage.conn)
        execute = connection_class.execute

        def record_query(connection, sql, parameters=()):
            if "FROM agent_tasks" in sql:
                queries.append((sql, parameters))
            return execute(connection, sql, parameters)

        with monkeypatch.context() as patch:
            patch.setattr(connection_class, "execute", record_query)
            tasks = await storage.list_session_directory_tasks([key])
        assert [task.task_id for task in tasks[key]] == [f"{key}-0999"]
        [(sql, parameters)] = queries
        async with storage.conn.execute("EXPLAIN QUERY PLAN " + sql, parameters) as cur:
            assert any("idx_agent_tasks_session_created" in row[3] for row in await cur.fetchall())


@pytest.mark.asyncio
async def test_directory_tasks_respect_read_deadline(tmp_path):
    key = "agent:main:webchat:directory"
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        with recovery_read_scope(key, deadline=time.monotonic() - 1):
            with pytest.raises(StorageBusyError) as caught:
                await storage.list_session_directory_tasks([key])
        assert caught.value.operation == "list_session_directory_tasks"
        assert caught.value.stage == "deadline"


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [-1, 0, 1, 10, 100])
async def test_task_summary_alias_missing_and_per_key_limit(tmp_path, limit):
    key = "agent:main:webchat:default"
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        await seed_tasks(storage, [key], 12)
        assert await storage.list_agent_tasks_for_sessions([]) == {}
        grouped = await storage.list_agent_tasks_for_sessions(
            ["webchat:default", key, "agent:main:webchat:missing"], limit_per_session=limit,
        )
        assert await storage.list_session_directory_tasks([]) == {}
        directory = await storage.list_session_directory_tasks(
            ["webchat:default", key, "agent:main:webchat:missing"], limit_per_session=limit,
        )
        assert directory == {key: grouped[key][:1], "agent:main:webchat:missing": []}
        assert list(grouped) == [key, "agent:main:webchat:missing"]
        assert grouped["agent:main:webchat:missing"] == []
        assert [task.task_id for task in grouped[key]] == [
            f"{key}-{index:04d}" for index in reversed(range(12))
        ][:max(0, limit)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method", ["list_agent_tasks_for_sessions", "list_session_directory_tasks"],
)
async def test_task_summary_crosses_binding_chunk_without_losing_sessions(
    tmp_path, monkeypatch, method,
):
    keys = [f"agent:main:webchat:chunk-{i:04d}" for i in range(901)]
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        await seed_tasks(storage, keys, 2)
        connection_class = type(storage.conn)
        execute = connection_class.execute
        parameter_counts = []

        def counted_execute(connection, sql, parameters=()):
            if "FROM agent_tasks" in sql:
                parameter_counts.append(len(parameters))
            return execute(connection, sql, parameters)

        monkeypatch.setattr(connection_class, "execute", counted_execute)
        grouped = await getattr(storage, method)(keys, limit_per_session=1)
        assert list(grouped) == keys
        assert all([task.task_id for task in grouped[key]] == [f"{key}-0001"] for key in keys)
        assert len(parameter_counts) == 2
        assert max(parameter_counts) <= 900


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [{}, {"session-0": []}, {"session-0": ["A title"]}])
async def test_successful_title_batch_never_reads_individual_transcripts(result):
    sessions = [SessionNode(session_key=f"agent:main:webchat:{i}", session_id=f"session-{i}")
                for i in range(200)]
    storage = SimpleNamespace(
        list_user_transcript_content_batch=AsyncMock(return_value=result),
        get_transcript=AsyncMock(side_effect=AssertionError("unexpected per-session read")),
    )
    titles = await _list_transcript_titles(storage, sessions)
    assert titles == ({"session-0": "A title"} if result.get("session-0") else {})
    storage.list_user_transcript_content_batch.assert_awaited_once()
    storage.get_transcript.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("batch", ["missing", "error"])
async def test_only_missing_title_batch_uses_legacy_fallback(batch):
    storage = SimpleNamespace(get_transcript=AsyncMock(return_value=[
        SimpleNamespace(role="user", content="Fallback title"),
    ]))
    sessions = [SessionNode(session_key="agent:main:webchat:legacy", session_id="legacy")]
    if batch == "error":
        failure = RuntimeError("read")
        storage.list_user_transcript_content_batch = AsyncMock(side_effect=failure)
        with pytest.raises(RuntimeError) as raised:
            await _list_transcript_titles(storage, sessions)
        assert raised.value is failure
        storage.list_user_transcript_content_batch.assert_awaited_once_with(
            ["legacy"], limit_per_session=3,
        )
        storage.get_transcript.assert_not_awaited()
        return
    assert await _list_transcript_titles(storage, sessions) == {"legacy": "Fallback title"}
    storage.get_transcript.assert_awaited_once_with(
        "legacy", limit=8, content_mode="bounded"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        StorageBusyError(
            "list_user_transcript_content_batch",
            waited_ms=2_000,
            retry_after_ms=250,
        ),
        TimeoutError("title batch deadline"),
    ],
)
async def test_bounded_title_batch_failure_does_not_amplify_into_per_session_reads(failure):
    storage = SimpleNamespace(
        list_user_transcript_content_batch=AsyncMock(side_effect=failure),
        get_transcript=AsyncMock(side_effect=AssertionError("unexpected fallback read")),
    )
    sessions = [SessionNode(session_key="agent:main:webchat:busy", session_id="busy")]

    # A failed read must not look like an authoritative empty title result.
    with pytest.raises(StorageBusyError) as raised:
        await _list_transcript_titles(storage, sessions)
    if isinstance(failure, StorageBusyError):
        assert raised.value is failure
    else:
        assert raised.value.__cause__ is failure
        assert raised.value.operation == "list_user_transcript_content_batch"
        assert raised.value.stage == "deadline"
        assert raised.value.resource == "session_transcript_titles"
        assert raised.value.retry_after_ms == 250
        assert raised.value.waited_ms >= 0
    storage.list_user_transcript_content_batch.assert_awaited_once_with(
        ["busy"], limit_per_session=3
    )
    storage.get_transcript.assert_not_awaited()


@pytest.mark.asyncio
async def test_shared_callers_keep_latest_state_and_exact_subagent_details(tmp_path):
    key = "agent:main:webchat:shared-summary"
    async with SessionStorage(str(tmp_path / "sessions.db")) as storage:
        await storage.upsert_session(SessionNode(session_key=key, session_id="shared"))
        await seed_tasks(storage, [key], 120)
        await storage.append_transcript_entry(TranscriptEntry(
            session_key=key, session_id="shared", role="user", content="shared query fixture",
        ))
        projected = await _list_task_rows_by_session(SimpleNamespace(), storage, [key])
        assert len(projected[key]) == 100
        assert projected[key][0].task_id == f"{key}-0119"
        assert projected[key][0].details is None
        directory = await _list_task_rows_by_session(
            SimpleNamespace(), storage, [key], summary_only=True,
        )
        assert directory[key] == projected[key][:1]

        latest = await _list_latest_task_rows_for_sessions(
            session_manager=storage, session_keys=[key],
        )
        assert latest[key].task_id == f"{key}-0119"
        assert latest[key].details == {"evidence": "exact-only"}
        exact = await _list_latest_task_rows_for_sessions(
            session_manager=storage, session_keys=[key], task_ids_by_session={key: f"{key}-0000"},
        )
        assert exact[key].task_id == f"{key}-0000"
        assert exact[key].details == {"evidence": "exact-only"}

        registry = ToolRegistry()
        create_session_search_tool(storage, registry=registry)
        tool = registry.get("session_search")
        assert tool is not None
        result = json.loads(await tool.handler(query="fixture"))
        assert result["results"][0]["runStatus"] == "failed"
