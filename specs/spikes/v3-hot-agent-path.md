# v3 Spike：agent 热挂载路径实证（t1）

日期：2026-11-19 · 执行：hotspiker · 状态：**六项全部成立（6/6 PASS，两次复跑一致）**

复跑脚本：`_poc/v3_hot_agent_checks.py`（仓库根目录执行）：

```
PYTHONPATH=src python _poc/v3_hot_agent_checks.py
```

退出码 0 = 全部 PASS；每项打印 PASS/FAIL + 证据行，末尾附 RPC 请求/响应证据日志。
脚本自包含：临时 state 目录 + 临时 config TOML + 临时工作区，进程内 `build_services`
起隔离网关，不触碰已装应用、不调真实 LLM（捕获型 turn handler 代替 provider 回合）、
不改 engine/hub 内部、不新增 HTTP 端点。

## 0. 总结论

**热挂载路径成立**：市场插件运行在网关进程内，直接调用 wired `AgentRegistry`
（`boot.py:3451` 实例，`persist_changes=True`）即可「注册即生效」——`agents.list`
立即可见、新会话立即载入引用目录人格、`sessions_spawn(agent_id=…)` 立即可派成员、
删除立即全链路不可见。落盘（`persist_config`）只为重启后仍在，`restart_required=True`
只是返回标志，**不触发任何重启事件**。无需重启网关。

关键前提：**没有 `agents.create` / `agents.delete` RPC 方法**（全 src 检索确认；
RPC 面只有 `agents.list`、`agents.files.list/get/set`、`agent.identity.get`）。
创建/删除必须走进程内 Python API——市场插件在网关进程内，正合此路径。

## 1. 逐项实证

### ① create_agent → agents.list 立即可见 — PASS

- `AgentRegistry.create_agent(agent_id=…, name=…, workspace=str(persona_dir))`
  （`src/opensquilla/agents/registry.py:49-78`）同步改内存 `config.agents`，随后
  `_persist()`（`registry.py:166-175`）→ `onboarding/config_store.py:910-1039`
  `persist_config(..., restart_required=True)` 原子写 TOML（含 backup、diff-merge、
  再校验）。返回值被 registry 忽略——无事件、无重启。
- 同一进程内立即 `dispatch("agents.list", {})` → 新 agent 在列，
  `workspace` 字段 = 引用目录绝对路径；临时 `gateway.toml` 已含该条目。
- `list_agents`（`registry.py:42-47`）活读 `config.agents` + 内置 main，无缓存。

### ② entry.workspace 引用任意目录 → 新会话注入人格 — PASS

- persona 目录放在**网关工作区根之外**（临时目录下独立 `persona/`），含
  IDENTITY.md / AGENTS.md / SOUL.md。`create_agent(workspace=…)` 后
  `sessions.create` 建新会话 → `TurnRunner._assemble_prompt(agent_id, [], session_key=…)`
  的提示含三个文件的标记内容。main 会话不泄漏该人格（隔离成立）。
- 解析链：`_resolve_bootstrap_workspace_dir`（`engine/runtime.py:10398-10401`）→
  `agents/scope.py:100-120 resolve_agent_workspace_dir`：**enabled 的 entry.workspace
  优先**，否则 `config.workspace_dir`（main→根，其他→根/agents/<id>），否则
  `default_workspace_dir()`。`get_agent_workspace`（`registry.py:90-94`）同样
  `Path(entry.workspace).expanduser()`，任意目录可用。
- 新会话无冻结快照 → `load_workspace_files_budgeted_with_report` 活读磁盘
  （`runtime.py:10162-10168`；预算默认 per-file 20000 / total 50000 字符）。

**注入形态（重要，影响人格文件写法）**：
- `_assemble_prompt` 返回 `str`（可缓存 base）**或 `(base, dynamic_suffix)` 元组**
  （`runtime.py:10114, 10346-10348`）——有工作区文件/每日笔记/extra_context 时走元组。
  消费方必须拼接两段（真实管线 `engine/turn_runner/prompt_assembler_stage.py:468-482`
  经 port 调用，harness 侧重组 `base + "\n\n" + suffix`）。
- **IDENTITY.md 不是原文注入**：`identity/parser.py:63-105 parse_identity` 只提取
  `label: value` 行的已知字段（name/emoji/creature/vibe/theme/avatar），自由文本行被丢弃；
  字段经 `AgentProfile.identity` 渲染进 base（`identity/prompt.py:22-88` +
  `system_prompt.j2`）。人格名字等要写成 `- **Name:** …` 形式。
- **SOUL.md**：`parse_soul`（`parser.py:44-60`）保留正文（可带 YAML frontmatter），
  body 渲染进 base。
- **AGENTS.md**：原文注入 dynamic 后缀的 `## Workspace Files (injected)` →
  `### Workspace Context N`（`runtime.py:10058-10085`，文件名被掩码；默认
  `wrap_untrusted_workspace=True` 包注入防护外壳，内容保留）。

### ③ sessions_spawn(agent_id=成员) → 成员会话载入其人格 — PASS（有边界）

- `tools/builtin/sessions.py:513 sessions_spawn(agent_id, task, model?, title?)`，
  required=["task"]。父会话经 `current_tool_context` contextvar（`tools/types.py:408`）
  提供 `ToolContext(agent_id, session_key, …)`；父会话必须真实存在于 SessionManager
  （`sessions.py:606-618`，否则 `ToolError("Parent session is no longer current")`）。
- 存在性检查（`sessions.py:543-548`）：`mgr.get_agent_config(id)` 为 None 且
  `mgr.has_agent_registry` → `ToolError(f"Agent not found: {id}")`。
- 子会话键 `build_subagent_session_key(id, uuid4().hex[:8])` →
  `agent:<id>:subagent:<8hex>`（`session/keys.py:109-113`；`sessions.py:682`）；
  `mgr.create(...)` + `append_message(user, grounded_task)` +
  `runtime.enqueue(envelope, …, mode="followup", run_kind="subagent", task_id=uuid)`
  （`sessions.py:722-802`）。返回 JSON：`{session_key, agent_id, task_id,
  status:"queued", spawn_depth, completion_delivery:"pushed_to_parent_session",
  yield_instruction}`。
- 实证：spawn 后子任务进入 turn handler，其 `_assemble_prompt` 含成员 persona 标记。
- **边界 A（子代理文件白名单）**：subagent 会话键只载入
  `_SUBAGENT_BOOTSTRAP_ALLOWLIST = {AGENTS.md, SOUL.md}`
  （`identity/workspace.py:32, 59-72`）——**IDENTITY.md 不注入成员子会话**（实证确认）。
  ⇒ 团队成员人格核心必须写进 AGENTS.md / SOUL.md；IDENTITY.md 只对普通（cli/webchat）
  会话生效。cron 会话只 AGENTS.md；group/channel 会话 AGENTS.md+SOUL.md；guest webchat 空集。
- **边界 B（prompt_compact）**：`subagents.prompt_compact=True` 时 subagent 只留
  AGENTS.md（`runtime.py:10173-10183`；默认 False，`gateway/config.py:2392`）。
- 其他门：`MAX_SPAWN_DEPTH`；跨 agent 需 caller `subagents.allow_agents` 放行
  （`sessions.py:629-644`，默认无限制）；disabled 门仅当
  `subagents.enforce_disabled_agents=True`（`sessions.py:552-560`）。
- 接线：`set_session_manager`/`set_gateway_config` 在 `build_services` 内
  （`boot.py:3342, 3528`）；`set_task_runtime` 在网关启动段（`boot.py:5273`）。
  市场插件复用同一进程内已接线实例即可。

### ④ delete_agent → 立即全链路不可见 — PASS

- `registry.delete_agent(id)`（`registry.py:80-84`）del + persist；缺者
  `KeyError 'Agent "x" not found'`。
- 实证三连：`agents.list` 立即无该 id；`sessions_spawn(agent_id=已删)` →
  `ToolError("Agent not found: spike-member")`；`sessions.create agentId=已删` →
  RPC error `{"code":"agent.not_found","message":"Agent 'spike-member' does not exist"}`
  （`gateway/adapters/session_lifecycle.py:223-228`）。TOML 条目同步移除。
- 边界：删除不回收既有会话行（旧会话记录仍在 SessionManager），只挡新建/spawn。

### ⑤ sessions.create RPC 精确形态（给 t5）— PASS

入口 `gateway/rpc_sessions.py:3300-3310` → `gateway/adapters/session_lifecycle.py:149-245`。
scope=operator.write；`ports.agent_exists` → `_agent_registry_has(ctx, id)`
（`rpc_sessions.py:3074`）。

请求参数（实测）：

| 参数 | 说明 |
|---|---|
| `agentId` | 默认 "main"；必须是已注册 agent，否则 `agent.not_found` |
| `message` | 可选初始用户消息（str）；有则响应带 `seededMessage:true` |
| `kind` / `sessionKind` | "cli" / "webchat"（"web"→webchat）/ 其他→DEFAULT |
| `session_key` | 仅 webchat 草稿：须 owner、前缀 `agent:<aid>:webchat:`、后缀 `[a-zA-Z0-9_-]{1,128}` 且 ≠default；**禁与 message 同用** |
| `displayName` | 可选会话显示名 |
| `model` / `provider` / `authProfile` / `workspaceId` | 可选覆盖 |

会话键约定（`rpc_sessions.py:2550 _create_session_key`，uuid4().hex[:8]）：
- kind=cli → `agent:<aid>:cli:<8hex>`
- kind=webchat → `agent:<aid>:webchat:<8hex>`（草稿可显式指定）
- 无 kind → `agent:<aid>:<8hex>`
- spawn 子会话 → `agent:<aid>:subagent:<8hex>`（不经 sessions.create）

响应：`{"key", "sessionId", "seededMessage"?}`（`created_session_to_v4`，
`session_lifecycle.py:342-348`）。实测样例：

```json
{"method":"sessions.create",
 "params":{"agentId":"spike-member","kind":"cli","message":"hello"},
 "payload":{"key":"agent:spike-member:cli:767cd1fd",
            "sessionId":"8b568a98-…","seededMessage":true}}
{"method":"sessions.create",
 "params":{"agentId":"spike-member","kind":"webchat",
           "session_key":"agent:spike-member:webchat:spike-draft"},
 "payload":{"key":"agent:spike-member:webchat:spike-draft","sessionId":"0dac125f-…"}}
```

**t5 注意**：`sessions.create` 绑定 execution workspace 用
`Path(path).expanduser().resolve(strict=True)`（`src/opensquilla/execution_workspaces.py:108-117`，`configured_execution_workspace`；注意非 gateway/ 同名文件）——
目标目录必须已存在，否则 `INTERNAL_ERROR "unavailable"`
（`ProjectWorkspaceStateError`）。main 绑 `config.workspace_dir`；成员 agent 的
人格目录（entry.workspace）也须真实存在。安装期先建目录再注册。

### ⑥ 既有会话冻结快照边界 — PASS

- 快照键 `(agent_id, session_key, bootstrap_context_mode or "full")`
  （`runtime.py:10140-10149`）；首轮组装后存 `BootstrapSnapshot`
  （`runtime.py:10187-10191`，初始化 :5146）。
- 实证四连：
  1. 首轮组装后改盘（AGENTS.md V1→V2）→ **同键再组装仍是 V1**（冻结）；
  2. `sessions.create` 新键 → **V2**（新会话活读磁盘）；
  3. `turn_runner.invalidate_profile_snapshot(agent_id)`（`runtime.py:5371-5382`，
     删该 agent 全部会话快照）→ 同键再组装 → V2（解冻）；
  4. 再冻结后走 `agents.files.set`（`rpc_agents.py:227-268`）写 V3 →
     **无需手动 invalidate**，同键再组装即 V3——handler 的 finally 自动调
     `invalidate_profile_snapshot`（MEMORY.md/memory.md 另调 invalidate_memory_snapshot）。
- ⇒ 人格变更对**新会话立即生效**；既有会话保持冻结直到 files.set/手动 invalidate。
  市场更新人格文件应走 `agents.files.set`（自动解冻）而非裸写盘。
  注意 `agents.files.set` 只允许核心 bootstrap 文件名 + memory.md
  （`rpc_agents.py:30-35`），扩展名 .md/.txt/.yaml/.yml/.j2，禁 symlink/hardlink/路径穿越。

## 2. PoC 方法（可复跑性说明）

- `OPENSQUILLA_STATE_DIR` 在 import opensquilla 前指向临时目录；
  `GatewayConfig(config_path=临时TOML, workspace_dir=临时ws根, llm={provider:"tokenrhythm",
  model:"deepseek-v4-pro"}, memory={})`；`build_services(session_db_path=":memory:",
  seed_agent_workspaces=False, defer_sandbox_startup=True, defer_external_services=True)`。
- `build_turn_runner_from_services(svc)`（`boot.py:4518`）+ `TaskRuntime(storage=…,
  turn_handler=捕获handler)`（`gateway/task_runtime.py:1537`；handler 类型
  `Callable[[TaskRun], Awaitable[Any]]` :1337）。捕获 handler 对每个排队任务调
  `_assemble_prompt` 记录提示后返回——无 provider 调用。`enqueue` 自动驱动执行，
  无需显式 start。`sessions.set_task_runtime(…)` 复刻 boot.py:5273 接线。
- RPC 面经 `get_dispatcher().dispatch(req_id, method, params, RpcContext(…))`
  （`gateway/rpc/registry.py:364`）——与 WS 网关同一代码路径；裸 RpcContext 默认
  principal scopes=`operator.admin`（:164-175）可过 scope 检查。
- spawn 用 `current_tool_context.set(ToolContext(agent_id="main",
  session_key=父键, is_owner=True))` 提供父上下文。
- 环境备注：本机缺 `snowballstemmer` → `tool_search` 模块 import 警告（不致命，
  不影响 agent 路径）；`build_services` 在 profile 写锁外跑会告警
  `PROFILE_LEASE_REQUIRED`（managed skill recovery 跳过，spike 无碍；市场安装
  流程本身持锁）。未装任何包。

## 3. 对 t5 / 团队契约的直接含义

1. 安装期热挂载 = 进程内 `svc.agent_registry.create_agent(workspace=人格目录)`；
   卸载 = `delete_agent`。无 RPC 创建面，插件必须运行在网关进程内（现状成立）。
2. 成员人格文件布局：**核心人格写 AGENTS.md + SOUL.md**（子代理白名单）；
   IDENTITY.md 仅补充普通会话的显示身份（Name 等字段式写法）。
3. 建成员会话用 `sessions.create {"agentId":成员,"kind":"cli","message":…}`；
   团队派工用 `sessions_spawn(agent_id=成员, task=…)`（父会话须存在）。
4. 人格目录必须先存在（strict resolve）；引用式目录可在工作区根之外。
5. 更新人格走 `agents.files.set`（自动解冻既有会话快照）；裸写盘只影响新会话。
6. `enabled=False` 的 entry 在 scope 解析视同未配置（回落默认工作区，
   `agents/scope.py:56-77`）；spawn 的 disabled 拦截另需
   `subagents.enforce_disabled_agents`。禁用≠删除，热卸载用 delete_agent。
