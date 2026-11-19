"""v3 spike: hot-mounted agent path — re-runnable PASS/FAIL checks.

Run from the repository root:

    PYTHONPATH=src python _poc/v3_hot_agent_checks.py

Boots an ISOLATED in-process gateway (temp state dir + temp config TOML +
temp workspace root) via the public ``build_services`` entry point, then
exercises only public surfaces:

  * ``AgentRegistry.create_agent`` / ``delete_agent`` (in-process Python API;
    there is no agents.create / agents.delete RPC method),
  * the RPC dispatcher (``agents.list``, ``sessions.create``,
    ``agents.files.set``) with a wired ``RpcContext`` — the same code path the
    WebSocket gateway uses,
  * ``sessions_spawn`` tool with a ``ToolContext`` contextvar,
  * ``TurnRunner._assemble_prompt`` — the exact prompt-assembly port the real
    turn pipeline calls (engine/turn_runner/prompt_assembler_stage.py).

No engine/hub internals are modified, no HTTP endpoint is added, and no real
LLM call happens: a capture turn handler stands in for the provider turn and
records the assembled system prompt of every queued task.

Checks (task t1 items 1..6):
  1 create_agent(persist_changes=True) -> agents.list immediately visible
  2 entry.workspace referencing an arbitrary persona dir -> new session
    system prompt injects IDENTITY.md / AGENTS.md / SOUL.md from that dir
  3 sessions_spawn(agent_id=member) -> member subagent session whose queued
    turn assembles the member persona
  4 delete_agent -> agents.list immediately hides it; spawn raises
    "Agent not found"; sessions.create returns agent.not_found
  5 exact sessions.create RPC parameter / session-key conventions (for t5)
  6 frozen bootstrap snapshot boundary: persona edits reach NEW sessions
    live; existing sessions keep the frozen snapshot until
    invalidate_profile_snapshot (agents.files.set calls it automatically)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

# Isolate ALL state before any opensquilla import reads env-derived defaults.
_TMP = Path(tempfile.mkdtemp(prefix="v3-hot-agent-spike-"))
os.environ["OPENSQUILLA_STATE_DIR"] = str(_TMP / "state")

from opensquilla.gateway.boot import (  # noqa: E402
    build_services,
    build_turn_runner_from_services,
)
from opensquilla.gateway.config import GatewayConfig  # noqa: E402
from opensquilla.gateway.rpc.registry import RpcContext, get_dispatcher  # noqa: E402
from opensquilla.gateway.session_services import get_session_storage  # noqa: E402
from opensquilla.gateway.task_runtime import TaskRuntime  # noqa: E402
from opensquilla.tools.builtin import sessions as sessions_tools  # noqa: E402
from opensquilla.tools.types import ToolContext, current_tool_context  # noqa: E402

AGENT_ID = "spike-member"
MARK_ID = "SPIKE-ID-91b3"
MARK_AG = "SPIKE-AG-91b3"
MARK_SO = "SPIKE-SO-91b3"


class CheckFailure(Exception):
    pass


def require(cond: bool, detail: str) -> None:
    if not cond:
        raise CheckFailure(detail)


class Harness:
    """One isolated gateway + capture runtime shared by all checks."""

    def __init__(self) -> None:
        # sessions.create binds the execution workspace with resolve(strict=True)
        # (execution_workspaces.py:112) — the configured root must exist.
        (_TMP / "ws").mkdir(parents=True, exist_ok=True)
        self.persona_dir = _TMP / "persona"  # OUTSIDE the gateway workspace root
        self.persona_dir.mkdir(parents=True, exist_ok=True)
        # IDENTITY.md is PARSED (label: value lines; only known fields survive
        # — identity/parser.py:63), so the marker rides the Name field.
        (self.persona_dir / "IDENTITY.md").write_text(
            f"- **Name:** Spike Member {MARK_ID}\n- **Vibe:** precise and terse\n",
            encoding="utf-8",
        )
        (self.persona_dir / "AGENTS.md").write_text(
            f"# Agents\nRules marker: {MARK_AG}.\n", encoding="utf-8"
        )
        (self.persona_dir / "SOUL.md").write_text(
            f"# Soul\nTone marker: {MARK_SO}.\n", encoding="utf-8"
        )
        self.captured: dict[str, dict] = {}
        self.rpc_log: list[dict] = []
        self.svc = None
        self.turn_runner = None
        self.task_runtime = None
        self.ctx = None

    async def start(self) -> None:
        config = GatewayConfig(
            config_path=str(_TMP / "gateway.toml"),
            workspace_dir=str(_TMP / "ws"),
            llm={"provider": "tokenrhythm", "model": "deepseek-v4-pro"},
            memory={},
        )
        self.svc = await build_services(
            config=config,
            session_db_path=":memory:",
            seed_agent_workspaces=False,
            defer_sandbox_startup=True,
            defer_external_services=True,
        )
        self.turn_runner = build_turn_runner_from_services(self.svc)

        async def capture_handler(run):
            # Stands in for dispatch_task_runtime_turn: assemble the prompt
            # exactly like the real turn pipeline's prompt-assembler stage,
            # then finish without any provider call.
            prompt = self.assemble(run.agent_id, run.session_key)
            self.captured[run.task_id] = {
                "session_key": run.session_key,
                "agent_id": run.agent_id,
                "run_kind": run.run_kind,
                "prompt": prompt,
            }
            return None

        storage = get_session_storage(self.svc.session_manager) or self.svc.session_manager
        self.task_runtime = TaskRuntime(storage=storage, turn_handler=capture_handler)
        lock_provider = getattr(self.task_runtime, "_get_session_lock_for_turn", None)
        if callable(lock_provider):
            self.turn_runner.set_session_lock_provider(lock_provider)
        self.svc.task_runtime = self.task_runtime
        attach = getattr(self.svc.session_manager, "attach_task_runtime", None)
        if callable(attach):
            attach(self.task_runtime)
        # boot.py wires set_session_manager/set_gateway_config inside
        # build_services; set_task_runtime is wired by the gateway startup
        # segment (boot.py:5273) — replicate that one wiring here.
        sessions_tools.set_task_runtime(self.task_runtime)

        self.ctx = RpcContext(
            conn_id="v3-spike",
            config=self.svc.config,
            agent_registry=self.svc.agent_registry,
            session_manager=self.svc.session_manager,
            turn_runner=self.turn_runner,
        )

    async def stop(self) -> None:
        sessions_tools.set_task_runtime(None)
        if self.task_runtime is not None:
            for name in ("aclose", "close", "shutdown"):
                fn = getattr(self.task_runtime, name, None)
                if callable(fn):
                    result = fn()
                    if asyncio.iscoroutine(result):
                        await result
                    break
        if self.svc is not None:
            await self.svc.close()

    async def rpc(self, method: str, params: dict):
        frame = await get_dispatcher().dispatch("spike-req", method, params, self.ctx)
        record = {"method": method, "params": params}
        if frame.error is not None:
            record["error"] = {"code": frame.error.code, "message": frame.error.message}
            self.rpc_log.append(record)
            return record
        record["payload"] = frame.payload
        self.rpc_log.append(record)
        return record

    async def rpc_ok(self, method: str, params: dict):
        record = await self.rpc(method, params)
        require("error" not in record, f"{method} errored: {record.get('error')}")
        return record["payload"]

    def assemble(self, agent_id: str, session_key: str) -> str:
        result = self.turn_runner._assemble_prompt(agent_id, [], session_key=session_key)
        # _assemble_prompt returns str (cacheable base) OR (base, dynamic_suffix)
        # when workspace files / daily notes / extra_context are present. Join
        # both parts so substring assertions see the full injected prompt.
        if isinstance(result, tuple):
            return "\n\n".join(part for part in result if part)
        return result

    async def wait_capture(self, task_id: str, timeout: float = 20.0) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if task_id in self.captured:
                return self.captured[task_id]
            await asyncio.sleep(0.05)
        raise CheckFailure(f"queued task {task_id} never reached the turn handler")

    def parent_ctx(self, parent_key: str):
        return current_tool_context.set(
            ToolContext(agent_id="main", session_key=parent_key, is_owner=True)
        )


async def check_1_create_visible(h: Harness) -> str:
    before = await h.rpc_ok("agents.list", {})
    before_ids = [a.get("id") for a in before["agents"]]
    require(AGENT_ID not in before_ids, "agent already present before create")
    entry = await h.svc.agent_registry.create_agent(
        agent_id=AGENT_ID,
        name="Spike Member",
        description="v3 spike referenced persona",
        workspace=str(h.persona_dir),
    )
    after = await h.rpc_ok("agents.list", {})
    after_ids = [a.get("id") for a in after["agents"]]
    require(AGENT_ID in after_ids, f"agents.list missing {AGENT_ID}: {after_ids}")
    listed = next(a for a in after["agents"] if a.get("id") == AGENT_ID)
    require(
        listed.get("workspace") == str(h.persona_dir),
        f"listed workspace mismatch: {listed.get('workspace')}",
    )
    toml_text = (_TMP / "gateway.toml").read_text(encoding="utf-8")
    require(AGENT_ID in toml_text, "persisted config TOML lacks the new agent")
    require(entry.get("id") == AGENT_ID, f"create_agent summary mismatch: {entry}")
    return (
        f"create_agent -> agents.list same-process immediate; entry.workspace="
        f"{listed.get('workspace')}; persisted to gateway.toml; no restart involved"
    )


async def check_2_persona_injection(h: Harness) -> str:
    payload = await h.rpc_ok(
        "sessions.create",
        {"agentId": AGENT_ID, "kind": "cli", "message": "hello"},
    )
    key = payload["key"]
    h.member_session_key = key  # reused by check 6
    main_payload = await h.rpc_ok(
        "sessions.create", {"agentId": "main", "kind": "cli", "message": "hello"}
    )
    h.parent_session_key = main_payload["key"]  # reused by checks 3/4
    prompt = h.assemble(AGENT_ID, key)
    for mark in (MARK_ID, MARK_AG, MARK_SO):
        require(mark in prompt, f"new-session prompt missing {mark}")
    main_prompt = h.assemble("main", main_payload["key"])
    require(MARK_ID not in main_prompt, "main session leaked member persona")
    return (
        f"new session {key}: prompt contains IDENTITY(Name field)/AGENTS/SOUL markers "
        f"from the referenced dir (live disk read, no frozen snapshot yet); main isolated"
    )


async def check_5_rpc_create_shape(h: Harness) -> str:
    facts = []
    # (a) kind=cli already exercised in check 2.
    facts.append(
        'sessions.create {"agentId","kind":"cli","message"} -> '
        f'key={h.member_session_key!r} (agent:<id>:cli:<8hex>)'
    )
    # (b) no kind -> default key shape
    p = await h.rpc_ok("sessions.create", {"agentId": AGENT_ID, "message": "hi"})
    facts.append(f'no kind -> key={p["key"]!r} (agent:<id>:<8hex>)')
    # (c) webchat draft with explicit session_key, no message
    draft_key = f"agent:{AGENT_ID}:webchat:spike-draft"
    p = await h.rpc_ok(
        "sessions.create",
        {"agentId": AGENT_ID, "kind": "webchat", "session_key": draft_key},
    )
    require(p["key"] == draft_key, f"draft key mismatch: {p}")
    facts.append(f'webchat draft session_key={draft_key!r} honored (no message)')
    # (d) displayName + response shape
    p = await h.rpc_ok(
        "sessions.create",
        {"agentId": AGENT_ID, "kind": "cli", "message": "hi", "displayName": "Spike S"},
    )
    facts.append(f'response keys={sorted(p.keys())}; sessionId present={"sessionId" in p}')
    return " | ".join(facts)


async def check_3_spawn_persona(h: Harness) -> str:
    token = h.parent_ctx(h.parent_session_key)
    try:
        raw = await sessions_tools.sessions_spawn(
            agent_id=AGENT_ID, task="Reply with your persona marker."
        )
    finally:
        current_tool_context.reset(token)
    result = json.loads(raw)
    child_key = result["session_key"]
    require(
        child_key.startswith(f"agent:{AGENT_ID}:subagent:"),
        f"unexpected child key: {child_key}",
    )
    require(result["agent_id"] == AGENT_ID, f"spawn agent mismatch: {result}")
    require(result["status"] == "queued", f"spawn status: {result['status']}")
    captured = await h.wait_capture(result["task_id"])
    require(captured["agent_id"] == AGENT_ID, "captured turn agent mismatch")
    # Subagent sessions use _SUBAGENT_BOOTSTRAP_ALLOWLIST = {AGENTS.md, SOUL.md}
    # (identity/workspace.py:32) — IDENTITY.md is NOT loaded for subagent keys.
    for mark in (MARK_AG, MARK_SO):
        require(mark in captured["prompt"], f"spawned member prompt missing {mark}")
    require(MARK_ID not in captured["prompt"],
            "IDENTITY.md unexpectedly injected into a subagent session")
    return (
        f"spawn -> {child_key} (run_kind={captured['run_kind']}); queued turn prompt "
        f"carries AGENTS.md+SOUL.md persona (subagent allowlist excludes IDENTITY.md); "
        f"completion_delivery={result['completion_delivery']}"
    )


async def check_6_freeze_boundary(h: Harness) -> str:
    key = h.member_session_key
    # check 2 already assembled this key -> snapshot frozen with V1 markers.
    # Use AGENTS.md (injected verbatim into the dynamic suffix) for the edit.
    (h.persona_dir / "AGENTS.md").write_text(
        f"# Agents\nRules marker: {MARK_AG}-V2.\n", encoding="utf-8"
    )
    same = h.assemble(AGENT_ID, key)
    require(MARK_AG in same and f"{MARK_AG}-V2" not in same,
            "existing session did NOT keep frozen snapshot after disk edit")
    fresh_payload = await h.rpc_ok(
        "sessions.create", {"agentId": AGENT_ID, "kind": "cli", "message": "v2"}
    )
    fresh = h.assemble(AGENT_ID, fresh_payload["key"])
    require(f"{MARK_AG}-V2" in fresh, "new session did not live-read edited persona")
    # manual invalidation thaw
    h.turn_runner.invalidate_profile_snapshot(AGENT_ID)
    thawed = h.assemble(AGENT_ID, key)
    require(f"{MARK_AG}-V2" in thawed, "invalidate_profile_snapshot did not thaw")
    # re-freeze, then prove agents.files.set auto-invalidates
    (h.persona_dir / "AGENTS.md").write_text(
        f"# Agents\nRules marker: {MARK_AG}-V3.\n", encoding="utf-8"
    )
    refrozen = h.assemble(AGENT_ID, key)
    require(f"{MARK_AG}-V2" in refrozen and f"{MARK_AG}-V3" not in refrozen,
            "re-freeze sanity failed")
    await h.rpc_ok(
        "agents.files.set",
        {
            "agentId": AGENT_ID,
            "name": "AGENTS.md",
            "content": f"# Agents\nRules marker: {MARK_AG}-V3.\n",
        },
    )
    auto = h.assemble(AGENT_ID, key)
    require(f"{MARK_AG}-V3" in auto,
            "agents.files.set did not auto-invalidate the profile snapshot")
    return (
        "disk edit: existing session frozen (V1), new session live (V2); "
        "invalidate_profile_snapshot thaws same key; agents.files.set "
        "auto-invalidates (V3 visible on same key without manual call)"
    )


async def check_4_delete_gone(h: Harness) -> str:
    await h.svc.agent_registry.delete_agent(AGENT_ID)
    after = await h.rpc_ok("agents.list", {})
    ids = [a.get("id") for a in after["agents"]]
    require(AGENT_ID not in ids, f"agents.list still shows {AGENT_ID}")
    token = h.parent_ctx(h.parent_session_key)
    try:
        try:
            await sessions_tools.sessions_spawn(agent_id=AGENT_ID, task="anything")
        except Exception as exc:
            require(
                type(exc).__name__ == "ToolError" and "Agent not found" in str(exc),
                f"unexpected spawn error: {type(exc).__name__}: {exc}",
            )
            spawn_err = str(exc)
        else:
            raise CheckFailure("spawn after delete did not raise")
    finally:
        current_tool_context.reset(token)
    record = await h.rpc(
        "sessions.create", {"agentId": AGENT_ID, "kind": "cli", "message": "x"}
    )
    require(
        record.get("error", {}).get("code") == "agent.not_found",
        f"sessions.create after delete: {record.get('error')}",
    )
    toml_text = (_TMP / "gateway.toml").read_text(encoding="utf-8")
    require(AGENT_ID not in toml_text, "deleted agent still in persisted TOML")
    return (
        f"delete -> agents.list immediate hide; spawn ToolError({spawn_err!r}); "
        f"sessions.create error agent.not_found; TOML entry removed"
    )


CHECKS = [
    ("1 create_agent -> agents.list immediate", check_1_create_visible),
    ("2 referenced workspace persona -> new session prompt", check_2_persona_injection),
    ("5 sessions.create RPC shape (for t5)", check_5_rpc_create_shape),
    ("3 sessions_spawn(agent_id) member persona", check_3_spawn_persona),
    ("6 frozen snapshot boundary", check_6_freeze_boundary),
    ("4 delete_agent -> gone everywhere", check_4_delete_gone),
]


async def main() -> int:
    h = Harness()
    results: list[tuple[str, bool, str]] = []
    try:
        await h.start()
    except Exception:
        print("HARNESS BOOT FAILED:")
        traceback.print_exc()
        return 2
    try:
        for title, fn in CHECKS:
            try:
                detail = await fn(h)
                results.append((title, True, detail))
                print(f"PASS  {title}\n      {detail}")
            except Exception as exc:
                tb = traceback.format_exc(limit=6)
                results.append((title, False, f"{type(exc).__name__}: {exc}\n{tb}"))
                print(f"FAIL  {title}\n      {type(exc).__name__}: {exc}")
                if not isinstance(exc, CheckFailure):
                    print(tb)
    finally:
        try:
            await h.stop()
        except Exception:
            traceback.print_exc()
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\nSUMMARY: {passed}/{len(results)} PASS")
    print(f"(isolated state dir: {_TMP})")
    if h.rpc_log:
        print("\nRPC evidence log:")
        for record in h.rpc_log:
            slim = {k: v for k, v in record.items() if k != "payload"}
            if "payload" in record and record["method"] == "sessions.create":
                slim["payload"] = record["payload"]
            print("  " + json.dumps(slim, ensure_ascii=False, default=str))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
