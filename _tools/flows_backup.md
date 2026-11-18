# 70 · 跨模块端到端流程（t8）

> 仓库：本地 fork `Nonexistent01/opensquilla`，HEAD `b3ef93a7`，工作区 `D:\Harness专用\DSH\opensquilla构建`。
> 口径：只读分析；每条结论给 `相对路径:行号`；未直接读到源码的推断一律标 **(推测)**。
> 证据基线：本文交叉核对 t1–t7 七份文档 + 本轮自查源码；冲突集中登记在 **附录 D**，正文只写判定后的结论。
> **引用简写约定**：同一条引用在本节内**第二次**出现时可省略目录前缀（例：先写 `src/opensquilla/engine/runtime.py:5036`，之后再提同一文件的另一行可写 `src/opensquilla/engine/runtime.py:5276`）。**首次出现一律给全路径**。跨文件同名时（`registry.py` / `config.py` / `manager.py` / `protocol.py` / `runtime.py` / `agent.py` / `boot.py`）一律带目录。

## §0 一页结论

**读这张图/这份文档只需要记住的六句话：**

1. **全仓只有一个收敛点**：任何入口（WebUI WS、HTTP `/api/chat`、CLI、10 个 IM 渠道、cron、heartbeat、MCP 入站桥）最终都走 `RpcRegistry.dispatch`（`src/opensquilla/gateway/rpc/registry.py:320`）→ `TurnRunner.run`（`src/opensquilla/engine/runtime.py:5036`）→ 8-stage pipeline → `Agent.run_turn`（`src/opensquilla/engine/agent.py:6657`）。差异**全部在入参与 sink**，不在主循环（§1.3 的三端 kwarg 表是这份文档最有操作价值的一张表）。
2. **回合的可恢复性由"入口语义"决定，不是由错误类型决定**：durable-accept（`src/opensquilla/gateway/turn_ingress.py:156-173` + 两阶段 `reserve → freeze → accept_turn → activate`，`src/opensquilla/gateway/channel_dispatch.py:3359-3464`）才有幂等收据与重启结算；queued 路径（`task_runtime.enqueue`）多一层内存任务表，进程一死就变 `abandoned`，**没有任何启动期重排队**（`src/opensquilla/gateway/task_runtime.py:6518-6531` 只在关停时标记；`src/opensquilla/session/storage.py:9319` 只在启动时把它们改成 abandoned）。
3. **持久性分三条独立的轴，别混**：会话/账本走单一 SQLite（`src/opensquilla/session/storage.py` 三个写入口，`src/opensquilla/session/usage_ledger.py:309-312` 有 DB CHECK 恒等式）；审批与运行模式走"内存 dict + `approval_queue.sqlite` + `RunContext`"三处不同步的状态（`src/opensquilla/application/approval_queue.py:127`、`src/opensquilla/sandbox/run_context.py:600-644`）；产物走**账本与字节分离**的内容寻址存储 + 14 表账本（`src/opensquilla/artifact_session/schema.py:7-408`）。崩溃语义因此完全不同：账本可 reconcile、审批被批量过期、产物候选被拒草稿回收。
4. **这个仓库的"安全默认值"是三处 fail-open + 两处 fail-closed 的混合体，必须逐条记住**：fail-closed —— 大上下文路由 `_block_large_context_route`（`src/opensquilla/engine/steps/squilla_router.py:1134-1153`）、`plan_access` 默认 `DENY`（`src/opensquilla/tools/types.py:437-439`）、账本不可用则请求不发。fail-open / 敞口 —— MCP 工具 `enforce=False` 绕过沙箱守卫（§4.4）、`/api/elevated-mode` 无审计 + owner 只认回环位置（§4.3）、`exec` 审批 `deadline=0.0` 永不过期（`src/opensquilla/application/approval_queue.py:391`）。
5. **绝大多数"看起来能扩展"的 hook 面是死的**：`TurnHook.before_turn/after_turn/on_error` 与 `ToolHook.before_tool/after_tool` **0 生产接线**（附录 A.3，含源码自认注释）；`CompactionHook` 已布线但恒空。真正能插的是附录 A.1 那 8 个注册面 + `engine/turn_runner` 的 32 个 stage Port（全仓最健康的抽象田，没有一个 refs≤2）。
6. **本克隆的路由精度不是真实精度**：9 个权重文件是未 `git lfs pull` 的 LFS 指针（§9 逐文件列出），浅校验会过、深校验必失败、每回合降级到 5 档启发式（`src/opensquilla/engine/routing/heuristic.py:120-130`）。**任何引用本文谈"路由命中率/节省率"的结论，都要先带上这个前提。**

**八条流程一览（详细见图与各自小节）**

| # | 流程 | 关键不变式（破坏即出错） | 小节 |
| --- | --- | --- | --- |
| 1 | 一次聊天回合全链路 | finalizer 的副作用顺序（心跳→落库→记忆→错误→汇总→遥测）不可重排；seq 只在出队时打 | §1 |
| 2 | 压缩 + prompt-cache 保活 | 重写系统提示后必须回灌 `config.cache_breakpoints`；已提交的压缩永不报取消 | §2 |
| 3 | IM 渠道进出与审批 | 入站去重靠 `claim_inbound`，出站靠 outbox；租约 fencing token 防双实例 | §3 |
| 4 | 高危工具审批闭环 | 审批 ≠ 执行许可（必须 `consume`）；HTTP 旁路与 RPC 正路不共享状态 | §4 |
| 5 | 定时任务触发→执行→交付 | 所有权是 DB 里的 reservation token，不是进程内锁；交付失败必须 raise | §5 |
| 6 | 技能发现→注入→meta 编排 | 快照三代 + 事务屏障；注入文本必须先过防注入转义；软提示可被模型忽略 | §6 |
| 7 | 产物创建→版本→回滚→分发 | 账本与字节分离 + writer fencing token；`unknown` 是一等状态，恢复不猜 | §7 |
| 8 | 路由决策与成本结算 | 预算门永远最后一段；估价只算边际 input；`cost = billed + estimated` 由 DB CHECK 保证 | §8 |

**给"深度定制"的三个最高性价比切面**（依据 = 附录 A，非臆测）：**① 渠道适配器**（`Channel(Protocol)` refs 131/fanin 56，实现最规范的扩展面）、**② pipeline step 列表**（`src/opensquilla/engine/runtime.py:9346-9375` 一处字面量，但注意位置耦合）、**③ RPC 方法注册 + scope 表**（导入期锁面、fail-fast，加方法零风险）。反之，**别从 hook 协议入手**（A.3 的死面），**别改 `src/opensquilla/tools/types.py` / `paths.py` / `src/opensquilla/gateway/config.py` 的默认值**（附录 B.1 的 74/77/60 fanin 三巨头）。

---

## §1 流程 1 · 一次聊天回合全链路（WebUI → gateway → engine → provider → 工具 → 落库 → 流式渲染 → 记账）

### 1.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant UI as WebUI useChatSend
    participant WS as gateway/app.py ws_endpoint
    participant RG as gateway/rpc/registry.py RpcRegistry
    participant CH as gateway/rpc_chat.py
    participant SS as gateway/rpc_sessions.py
    participant TR as gateway/turn_ingress.py + task_runtime
    participant RN as engine/runtime.py TurnRunner
    participant AG as engine/agent.py Agent
    participant RT as engine/steps/squilla_router.py
    participant PV as provider/*
    participant TD as tools/dispatch.py
    participant EV as gateway/event_bridge.py
    participant ST as session/storage.py

    UI->>WS: ws 帧 req(id, "chat.send", params)
    WS->>RG: dispatcher.dispatch(...)
    RG->>RG: validate_rpc_ingress / GuestRpcPolicy / authorize_call
    RG->>CH: _handle_chat_send(ctx, params)
    CH->>SS: 转 sessions.send（同一 dispatcher 面）
    SS->>TR: durable accept（幂等指纹 + epoch CAS）
    TR-->>SS: task.queued 或 直接 create_task(_run_direct_turn)
    TR->>RN: turn_runner.run(**kwargs)
    RN->>RN: stage1 input → stage2 provider_and_tools
    RN->>RT: stage4 prompt_assembler 内 Step2 路由档位
    RT-->>RN: tier/model/thinking（本克隆走启发式，见 §9）
    RN->>AG: stage7 stream_consumer → Agent.run_turn
    loop 每轮 provider 调用
        AG->>PV: provider.chat(messages, tools, config)
        PV-->>AG: StreamEvent 流（TextDelta/ToolUse/Done/Error）
        AG->>TD: tool_handler(tool_call)
        TD->>TD: injection guard → registry → policy chain → sandbox guard
        TD-->>AG: ToolResult（finalize 已脱敏/截断/挂 handle）
    end
    AG-->>RN: 事件流（TextDelta/Artifact/CompactionEvent/Done/Error）
    RN->>ST: stage8 finalizer：append_message + totals + telemetry
    RN-->>EV: 每个事件 EventBridge.emit
    EV-->>WS: WsConnection.send_event（出队时打 seq）
    WS-->>UI: session.event.* 帧
    UI->>UI: seq 断档 ⇒ 关闭连接重连
```

### 1.2 逐段说明与跳转点

**A 入站（三端合流于同一 dispatcher）**
- WebUI 发的是 `chat.send`：`opensquilla-webui/src/composables/chat/useChatSend.ts:3819`（`rpc.call<ChatSendResponse>('chat.send', params)`），WS 客户端在 `opensquilla-webui/src/lib/rpc.ts:413`（`new WebSocket(this._url)`），连接与协商 `:439`/`:461-477`，收帧 `:517-541`。
- HTTP 侧的 `/api/chat` 与 WS 完全同源：`src/opensquilla/gateway/app.py:219` 直接 `await dispatcher.dispatch("_http", "chat.send", body, ctx)`。**结论：入站协议有两种，但收敛点是唯一的 `RpcRegistry.dispatch`**（t5 §0）。
- 收敛点的守序：`src/opensquilla/gateway/rpc/registry.py:320` `async def dispatch(...)` → 入站校验 `:330` → 未注册即 `METHOD_NOT_FOUND` `:341` → guest 策略 `:344` → `authorize_call`（`src/opensquilla/gateway/scopes.py:545`）→ 处理器在 `managed_toolchain_state_scope` / `runtime_pack_state_scope` 内被包裹 `src/opensquilla/gateway/rpc/registry.py:365-373`。全仓 298 个 `@_d.method(` 都过这道门。
- `chat.send` 本体是个**转接层**：`src/opensquilla/gateway/rpc_chat.py:1080` 注册、`:1081` `_handle_chat_send`，随后 `:1140-1252` 组装 `ChatSendRequest` + `chat_source_metadata(caller_kind="web", channel_kind="webchat", source_kind="webui")` 并委派给 `rpc_sessions._handle_sessions_send`；`:1220-1223` 注释明确「公开参数里不放指纹控制字段，逻辑指纹用调用方原始意图」，`:1224-1236` 重建指纹，`:1247-1252` 任何异常 ⇒ `clear_compacted_this_turn(session_key)`。

**B 接受（先落库再执行，这是全链路可恢复性的根）**
- 两条接受语义：**durable-accept + 同锁内 `create_task`**（`src/opensquilla/gateway/turn_ingress.py:156-173`，配合 `src/opensquilla/gateway/rpc_sessions.py:6381-6500`）与 **排队**（`start_turn_via_runtime`，`src/opensquilla/gateway/rpc_sessions.py:6773-6795`，产出 `task.queued`，`src/opensquilla/gateway/task_runtime.py:2359`）。
- 幂等键 `TurnRequestIdentity(source_scope, request_session_key, client_request_id, request_fingerprint)`：`src/opensquilla/gateway/turn_ingress.py:17`/`:25`/`:92`；落库唯一约束见 `migrations/V020:36-60`（`turn_ingress_receipts`，且 `request_fingerprint` 单向 ⇒ 同 key 不同 payload 会被拒）。

**C 引擎（8 stage 固定序，t2 权威）**
`src/opensquilla/engine/runtime.py:4509 class TurnRunner`、`:5036 async def run`、`:5276 _run_turn`；stage 顺序 `input → provider_and_tools → attachment → prompt_assembler → agent_bootstrap → compaction_and_history → stream_consumer → turn_finalizer`（各 stage 文件首行 docstring 与不变式见 `analysis/10-engine-session-context.md` §3.1–3.2）。要点：只有 stage2 允许早退（无 provider ⇒ `turn_error(seq=2)`，`src/opensquilla/engine/runtime.py:5445-5470`）；stage7 是唯一 async-generator stage，也是**唯一** `persist_compaction_result` 调用点（`src/opensquilla/engine/turn_runner/stream_consumer_stage.py:141` 起）。
- 路由发生在 stage4 内的 pipeline Step 2：`src/opensquilla/engine/steps/resolve_model.py:1`（Step 1）、`src/opensquilla/engine/steps/squilla_router.py:1797`（Step 2 入口）、`src/opensquilla/engine/steps/prompt_cache.py:1`（Step 4）。
- 主循环 `src/opensquilla/engine/agent.py:2924 class Agent` / `:6657 async def run_turn`。

**D provider 一跳（usage 先于请求，这是账本不漏的关键）**
- 调用点 `src/opensquilla/engine/agent.py:9224-9240`：`provider_chat: Any = getattr(self.provider, "chat")`，kwargs `{"tools": provider_tools_for_call, "config": call_chat_cfg}`，仅当 `getattr(self.provider,"execution_context_aware",False)` 才追加 `execution_context`。
- **顺序不变式**：先起 usage 再发请求 —— `src/opensquilla/engine/agent.py:9197-9201` `if usage_scope is not None and not provider_accounts_physical_usage(self.provider): usage_call = await self._usage_call_start(usage_scope)`；`UsageAccountingUnavailableError` 时 `bind_replay_safety(...)` 后 raise（`:9202-9209`），随后才 `turn_irreversible_effect_started = True`（`:9210`）。对应 gateway 侧的 `started` 行落库设计见 `src/opensquilla/gateway/usage_ledger_runtime.py:1-8`「a provider request is only sent after its durable `started` row commits」。
- 异常跨界时刻意不链原始异常：`src/opensquilla/engine/agent.py:9254-9259` 注释「SDK messages may contain response bodies or secrets」。
- 流超时包装 `src/opensquilla/engine/agent.py:19745-19771`（`finally` 关闭）与 `:19773-19804`（动态 deadline，`:19795-19798` 解释 ensemble 豁免理由）。

**E 工具环（唯一的生产执行链，hook 不接线）**
`src/opensquilla/tools/dispatch.py:2735 build_tool_handler(...)`（引擎侧调用点 `src/opensquilla/engine/agent.py:23199 result = await self.tool_handler(tc)`）：
1. 注入守卫（先于 registry 查表）`:2832`/`:2833`；
2. registry 查表 `:2856`；
3. `ToolHook.before_tool` `:2969` —— **生产环境恒为空元组**（`:2764 hooks = tuple(tool_hooks or ())`，4 个调用点均不传 `tool_hooks`：`src/opensquilla/gateway/boot.py:280`、`:2542`、`:4801`、`src/opensquilla/engine/runtime.py:8019`）；
4. policy chain「first denial wins」`:2983`（链定义 `src/opensquilla/tools/policy/chain.py:32`）；
5. handler 在请求级 contextvar 内执行 `:3023-3025`，审批续体参数在此之后注入 `:3045-3055`；
6. **沙箱守卫** `:3082-3100`（`if sandbox_descriptor.enforce: ... prepare_tool_operation_guard(...)`，else `:3109-3110` 裸调 handler）—— 这一分支就是 §4/§7 里 MCP 旁路的物理位置（守卫内部同样早退：`src/opensquilla/sandbox/operation_runtime.py:702-703`）；
7. `after_tool` `:3129`（同上，未接线）；
8. 单一收敛出口 finalize `:3152` → `src/opensquilla/tools/policy/finalize.py:246`（四分支：异常 / 无审批面 pending / 标准 / 截断可回捞，详见 `analysis/30-tools-sandbox-safety.md` §1.6）。

**F 结果压缩回灌（三层，别混为一谈）**
- 派发头尾截断 `src/opensquilla/result_budget.py:605`（`ToolResultBudgetTracker.normalize`，入口 `src/opensquilla/tools/policy/finalize.py:432`）；截断后回捞：`src/opensquilla/tools/policy/finalize.py:439-461` 存**截断前**原文并注入 `tool_result_handle` + `retrieve_hint`（提示文案 `src/opensquilla/tools/policy/finalize.py:47-50`），取回工具 `src/opensquilla/tools/builtin/tool_results.py:412 retrieve_tool_result`；
- 轮内投影 `src/opensquilla/engine/agent.py:5952 _project_tool_result_for_llm`（tokenjuice）；
- 请求视图压缩 `src/opensquilla/engine/agent.py:5119`（聚合阈值）与 `:5358`（绝对阈值），真阈值 = `context_window_tokens × 0.25`（`src/opensquilla/engine/agent.py:1295`、`:5167`）—— **不存在 `_SEMANTIC_TOKEN_THRESHOLD=1024`**（t4 已纠正，登记附录 D）。

**G 上行事件流（seq 只在出队时打，所以断档=重连）**
`src/opensquilla/gateway/event_bridge.py:48 async def emit(...)`（事件名单一来源 `:21-34`，登记订阅者 `:69-74`）→ `src/opensquilla/gateway/websocket.py:329 WsConnection.send_event` → `src/opensquilla/gateway/protocol.py:198 project_session_event_for_client`；**seq 在出队处赋值 `src/opensquilla/gateway/websocket.py:585-611`**，`_LOSSY_EVENTS = {"tick"}` `:70`；客户端发现断档即关连接 `opensquilla-webui/src/lib/rpc.ts:791-797`。

**H 落库与记账（finalizer 的副作用顺序是承重的）**
`src/opensquilla/engine/turn_runner/turn_finalizer_stage.py:701`（顺序声明在 `:16-33`）：心跳归一 → `append_message(assistant)` → `capture_turn_memory`（必须有 transcript）→ `persist_turn_error`（先于 totals，让原因可见）→ 会话 totals rollup → telemetry。
- `append_message` 双分支：无 `message_id` ⇒ `append_transcript_entry_and_touch(expected_epoch=...)`（乐观并发），有 ⇒ upsert（重放安全）：`src/opensquilla/session/manager.py:2134-2168`；
- `token_delta` 仅当 `turn_usage is None` 才累加，否则由 ledger 重建总额：`src/opensquilla/session/manager.py:2146` + `src/opensquilla/session/storage.py:3977 reconcile_session_usage_totals_from_ledger`；
- 账本恒等式 `cost_nanos == billed + estimated`：`src/opensquilla/session/usage_ledger.py:309-312`（生产者 `src/opensquilla/engine/usage_accounting.py:578-582`）；
- 会话成本是三源合并（provider_billed / estimated / unavailable），UI 必须标注来源：`src/opensquilla/session/cost_rollup.py:23`、`:56`。

### 1.3 三端入参映射表（`TurnRunner.run` 的三个生产调用点）

| 入参 | 队列路径（TaskRuntime） | 直连路径（prepared/direct） | CLI/TUI standalone |
| --- | --- | --- | --- |
| 调用点 | `src/opensquilla/gateway/boot.py:1418`，kwargs 由 `build_task_runtime_run_kwargs` 生成 `src/opensquilla/gateway/boot.py:1563-1628` | `src/opensquilla/gateway/rpc_sessions.py:5414-5428` | `src/opensquilla/cli/chat/turn_stream.py:1358-1365` |
| 位置参数 | `message`, `session_key` | `provider_message_text`, `key` | `message`, `session_key` |
| `tool_context` | 由 envelope 构造（配方副本 `src/opensquilla/gateway/boot.py:1368-1378`） | 同配方第二副本（`src/opensquilla/gateway/rpc_sessions.py:5403-5413`） | 由 CLI envelope 构造 `src/opensquilla/cli/agent_cmd.py:354-365` |
| `model` | 传入 | `_session_turn_model(...)` `:5419` | 传入 `:1362` |
| `session_intent` | ✗ | **✓ 仅此站** `:5421` | ✗ |
| `input_mode` / `persist_input` / `history_has_persisted_user` / `fresh_user_session` | ✓ `:1586-1591` | 仅 `fresh_user_session` `:5426` | ✗（`agent_cmd` 传 `history_has_persisted_user=True`） |
| `ingress_pipeline_steps` | ✓ `:1592` | ✗ | ✗ |
| `bound_user_message_id` | ✓ `:1609-1615`（防重放/防未来 prompt 泄漏） | ✗ | ✗ |
| `assistant_message_sink` | ✓ `:1616-1620`（渠道持久交付） | ✗ | ✗ |
| `document_mutation_outcome_sink` | ✓ `:1621-1627` | ✗ | ✗ |
| `provider_request_correlation` | ✓ `:1602-1608` | ✗ | ✗ |
| `semantic_message` | 条件转发 `:1596-1601` | ✓ `:5425` | ✗ |
| `pending_input_provider` | ✓ `:1593` | ✗ | ✓ `:1364` |
| `timeout` | 由 `asyncio.wait_for` + `_turn_hard_deadline_s` 施加（`src/opensquilla/gateway/task_runtime.py:5589-5592`） | 无（靠 stream idle/heartbeat） | ✓ `:1363` |
| 流包装 | `accepted_turn_config_scope`（`src/opensquilla/gateway/boot.py:1417`） | `wrap_stream(idle_timeout, heartbeat_interval, heartbeat_message="Agent run is still active")` `:5436-5442` | `accepted_model_routing_stream` + `_bind_stream_to_turn_context` `:1357`/`:1368` |
| usage ledger 行 | ✓（sink 注入） | ✓ | **✗ —— 独立进程没有 `_usage_event_sink`，`src/opensquilla/engine/runtime.py:5533-5549` 只在 sink 非 None 时建 scope** |

三条硬结论：
1. **同一 loop，三种契约**。队列路径的六个专属 kwarg 决定了「渠道/cron 的回合能被判死、能被投递」；直连路径的 `session_intent` 决定新会话原子建号；standalone 路径**不产生账本行**（成本视图对它是空的）。
2. **`tool_context` 配方被复制了两份**（`src/opensquilla/gateway/boot.py:1368-1378` 与 `src/opensquilla/gateway/rpc_sessions.py:5403-5413`），改一处必改两处 —— 这是 t5 已列、本文复现的高危重复。
3. 超时所有权三处不同：队列 = TaskRuntime 硬 deadline；直连 = 流空闲 + 心跳；CLI = `run(timeout=...)`。**一次「回合卡住」的排查必须先定位入口。**

### 1.4 这一步失败会怎样

| 失败点 | 表现 | 兜底/后果 |
| --- | --- | --- |
| 入站 ingress 非法 | `ERROR_INVALID_REQUEST` / `METHOD_NOT_FOUND`（`src/opensquilla/gateway/rpc/registry.py:330`/`:341`）→ HTTP 400/404（`src/opensquilla/gateway/app.py:104 _rpc_status_code`） | 无副作用，客户端可重发；幂等键保证重发不重复执行 |
| scope 不足 | `UNAUTHORIZED`→403（`src/opensquilla/gateway/scopes.py:545` + `src/opensquilla/gateway/app.py:104`） | 不降级、不部分执行 |
| 存储忙 / epoch 过期 | `StorageBusyError`→`WRITE_BUSY`（`src/opensquilla/gateway/rpc/registry.py:395`）/ `*_CONFLICT`→409 | 队列路径返回可重试错误；渠道侧文案见 `src/opensquilla/gateway/channel_dispatch.py:853-874` |
| 队列满 | `QUEUE_FULL`→429（`src/opensquilla/gateway/app.py:104`）；渠道侧先做入队前容量闸（`src/opensquilla/gateway/channel_dispatch.py:745-765`，注释 `:745-747` "accept-then-drop fix"） | 「先接受后丢弃」被显式禁止；渠道收到 "Server busy, please retry" |
| provider 不可用 | 非 retryable ⇒ `decide_recovery_action`（`src/opensquilla/provider/failures.py:438`）→ 换链（`src/opensquilla/provider/selector.py:749`）；已产出可见内容 ⇒ `provider.retry_suppressed reason=user_visible_output_committed`（`src/opensquilla/engine/agent.py:12256-12269`） | **宁可不重试也不重播已输出的内容** |
| usage 起账失败 | `UsageAccountingUnavailableError` ⇒ 请求根本不发出（`src/opensquilla/engine/agent.py:9202-9209`） | 账本完整性优先于可用性；竞态被取消 ⇒ `mark_unknown('cancelled_before_provider_request')` |
| 工具结果超预算 | `ToolRunBudgetExceededError` ⇒ `status='control'`、`is_error=False`、`preservation_class='ephemeral'`（`src/opensquilla/tools/policy/finalize.py:267-295`） | 这是给模型的**控制信号**不是错误，避免模型把它当失败去重试 |
| 回合中被 Stop | 宽限 0.25 s（`src/opensquilla/engine/cancellation.py STOP_CANCEL_GRACE_SECONDS`），已落文本照常写库；零输出 ⇒ 保留入站 user prompt（`src/opensquilla/engine/runtime.py:12660` 日志 `turn_runner.cancelled_prompt_retained`） | 「Stop 之后还吐了一点」是设计而非 bug |
| WebUI 掉线 | 客户端 seq 断档 ⇒ 主动关闭重连（`opensquilla-webui/src/lib/rpc.ts:791-797`）；重连后按 `sessions.messages.hydrate`（`src/opensquilla/gateway/rpc_sessions.py:11391`）补历史 | 回合不受影响（服务端已 durable accept） |
| 前端资源缺失 | `src/opensquilla/gateway/control_ui.py:274-289` 仅 warn-once（键 `:283`），页面仍能起，`/` 与 `/control/*` 返回空 | **构建期 fail-closed、运行期 fail-open**（t5 §2.8-A），排查时别看 `/health`（恒 `ok:true`，`src/opensquilla/gateway/app.py:791-792`） |

---

## §2 流程 2 · 长会话跨轮压缩与 prompt-cache 保活

一条长会话在「不炸上下文、不打断缓存、不误删记忆」三者之间取平衡。全仓有**三条独立的压缩入口**和**两条缓存机制**（静态 breakpoints + 主动 keepalive 探测），它们各自的触发条件与失败语义完全不同，混用是这类系统最常见的事故源。

### 2.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant RN as engine/runtime.py TurnRunner
    participant CH as turn_runner/compaction_and_history_stage.py
    participant AG as engine/agent.py Agent
    participant SM as session/manager.py
    participant ST as session/storage.py
    participant MEM as memory/session_flush.py
    participant KA as gateway/prompt_cache_keepalive.py
    participant PV as provider/anthropic|openai
    participant CB as engine/cache_break_monitor.py

    Note over RN: 回合开始（第 N 轮）
    RN->>RN: t3 升档压缩判定 _maybe_compact_on_t3_upgrade
    RN->>CH: stage6
    CH->>CH: preflight 压缩（阈值 = history_window × 0.85）
    CH->>ST: load_history（可能读到已压缩视图）
    CH->>AG: stage7 → Agent.run_turn
    loop 每次 provider 调用
        AG->>PV: chat(...) 带 cache_breakpoints
        PV-->>AG: usage（含 cache_read / cache_creation）
        AG->>CB: record + check（仅观测）
        alt provider 报 context 溢出
            AG->>MEM: 先 flush 记忆（可超时）
            AG->>SM: persist_compaction_result（唯一入库口）
            SM->>ST: rewrite_compacted_session + session_summaries
            AG->>PV: 用压缩后历史重试本次请求
        end
    end
    AG-->>RN: Done（transcript 已追加）
    RN->>KA: 发射 PromptCacheKeepaliveCandidate
    KA->>PV: 到 TTL×0.8 时发极短 probe 请求
```

### 2.2 三条压缩入口

| # | 入口 | 触发条件 | 是否落库 | 失败语义 |
| --- | --- | --- | --- | --- |
| (a) | **轮内溢出恢复** `src/opensquilla/engine/agent.py:21850 _check_context_overflow` → `:20297 _recover_live_turn_request_overflow`（消息数维度 `:20466`/`:20545`），重试上限 `max_overflow_retries` 默认 2 | provider 直接报 context 过大 | ✓ 经 `persist_compaction_result` | 最后一次失败原因映射成错误码：`src/opensquilla/engine/agent.py:3097 _context_overflow_error`（`memory_flush_timeout_before_compaction`→`compaction_refused_flush_timeout`、`empty_summary_rejected`→`compaction_refused_empty_summary`、`restricted_turn_compaction_disabled`→`provider_request_too_large`、默认→`compaction_exhausted`）。**压缩事件只在首个 provider 事件之后才吐给客户端**（`src/opensquilla/engine/agent.py:9565-9571`），避免"什么都没发生"的中间态 |
| (b) | **t3 升档压缩** `src/opensquilla/engine/runtime.py:10769-11168 _maybe_compact_on_t3_upgrade` | 档位真实升到 c3（`previous_tier ∈ {0,1,2}`）+ 会话不是 `cron:`/`subagent:` + durable 历史×安全边际 > window + 熔断未开 + 配置接受 | ✓（handled 分支） | 四态 `src/opensquilla/engine/runtime.py:368-371`：`not_applicable`/`handled`/`flush_failed`/`compact_failed`，其中第一与第三种**继续下沉到 preflight**。开关 `upgrade_to_c3_compaction_enabled`：**`src/opensquilla/gateway/config.py:1305` 默认 `True`**（与 t2 文档口径相反，见附录 D-1） |
| (c) | **轮前 preflight** `src/opensquilla/engine/runtime.py:11433-11853 _maybe_preflight_compact` | `threshold = int(history_window_tokens × ratio)`，ratio 默认 `0.85`（`src/opensquilla/engine/runtime.py:365 _DEFAULT_PREFLIGHT_COMPACT_RATIO`） | ✓ | 若只有"本次请求"超限而历史没超 ⇒ 跳过并记 `non_history_envelope_pressure`（不为了一个巨型请求拆历史） |

三条入口最终都汇聚到**同一个入库口** `src/opensquilla/session/manager.py:3075 persist_compaction_result`，而 `stream_consumer_stage` 是它在引擎侧的唯一调用者（t2 §3.2）：

- 前置镜像（preimage）比对 `src/opensquilla/session/manager.py:3100`；`expected_epoch` + `context_fingerprint` CAS `:2831`；不匹配 ⇒ **不写库**，记 `persist_compaction.invalid_source_boundary_skipped`（`src/opensquilla/session/manager.py:3140-3171`）；
- 提交屏障 `_await_compaction_commit_barrier`（定义 `src/opensquilla/session/manager.py:171`，调用 `:3048`/`:3317`）：SQLite 重写一旦开始，**必须等到真实结果**，已提交的摘要永远不被上报为 cancelled（`:3020-3046`）；
- 单飞键 `_CompactionSingleflightKey` `:2780-2830`；
- 落地位置：压缩后条目 `src/opensquilla/session/storage.py:853 compacted_transcript_entries`（经 `:14660 rewrite_compacted_session`）+ `:927 session_summaries.covered_through_id` + `:958 session_context_states`；紧急（emergency）压缩**故意不落库**（`src/opensquilla/engine/runtime.py:776`，写点 `:12549`）。
- 新压缩不再在头部插 system marker（对缓存不友好）：`src/opensquilla/session/manager.py:3203-3205`。

安全门：`src/opensquilla/session/compaction_lifecycle.py`（`ALL_FLUSH_TRIGGERS:22`、`DEFAULT_FLUSH_TRIGGERS:28`、`flush_receipt_status:340`、`compaction_memory_status:564`、`*_allows_destructive_compaction:455/:487/:531`、`CompactionTimeoutError:102`）与 `src/opensquilla/session/compaction.py:348 await_compaction_phase`（单一 wall-clock `total_timeout_seconds` 默认 120）。**"压缩失败"大多是自愿跳过**：`coverage_blocked | consumer_admission_failed | quality_gate_failed | stale_preimage | empty_summary | no_safe_turn_boundary`。

### 2.3 两条缓存机制

**(1) 静态 breakpoints（省 token）** —— pipeline Step 4 `src/opensquilla/engine/steps/prompt_cache.py:1-28`：mode=off 直接 no-op；system prompt 为 tuple 时**只有 base 段可缓存**（`cache_base_hash = sha256[:16]`）；工具定义参与时 `cache_last_tool`。组装点 `src/opensquilla/engine/runtime.py:10174-10192`（`cache_breakpoints=[{text: base, cache: 'true'}]`，动态段走 `request_context_prompt`）。provider 侧真正落地：`src/opensquilla/provider/anthropic.py:217-221`、`src/opensquilla/provider/openai.py:2325`/`:3165`，前提是 `explicit_cache_supported`（`src/opensquilla/provider/context_capabilities.py:39-46`）。

> **唯一的陷阱，且只以行内注释存在**：重建 system prompt 后**必须重新同步 `config.cache_breakpoints`**，否则缓存必然断掉 —— `src/opensquilla/engine/agent.py:6534-6544`。定制时改这条链的人如果不知道这句注释，会表现为"费用莫名翻倍但没有任何报错"。

**(2) 观测器（不决策）** —— `src/opensquilla/engine/cache_break_monitor.py:170 CacheBreakMonitor`（阈值 `min_drop_tokens=2000`、`min_drop_ratio=0.05`、`max_sessions=512`；快照 `:75`/记录 `:210` 排除尾部 2 条；`cache_control_hash` 覆盖 breakpoints/thinking 等；判定 `:240` = 有 `changed_fields` **且**两个降幅同时满足；压缩后 `notify_compaction` 置 `reset_pending` ⇒ `baseline_reset_after_compaction` 抑制假阳性 `:287`）。调用点 `src/opensquilla/engine/agent.py:9159-9166`（记录）与 `src/opensquilla/engine/agent.py:12211-12227`（检查）。**它只写日志 `prompt_cache.break_detected`，从不改变发送决策** —— 想做"断档自动重排 prompt"必须自己接。

**(3) keepalive 主动探测（保活）** —— 引擎只在"本轮追加了 transcript 且无错误"时发候选：`src/opensquilla/engine/prompt_cache_keepalive.py:1-30 PromptCacheKeepaliveCandidate`；真正执行在 gateway：`src/opensquilla/gateway/prompt_cache_keepalive.py:1-260`（`DEFAULT_TTL_SECONDS=300`，夹在 300–86400；`_PROBE_RATIO=0.8` ⇒ 240 s 触发；`IDLE_TIMEOUT=3600`；`_MAX_SNAPSHOT_CHARS=2_000_000`；探针文本固定 `'OpenSquilla prompt cache keepalive probe.'`；**thinking / structured-output / 多模态快照一律拒绝**）。状态纯内存 ⇒ 进程重启即失效；`refresh_required(reason='session_history_changed')` 由 `src/opensquilla/gateway/boot.py:4384` 调用；probe 的 `call_kind` 在 `src/opensquilla/provider/openai.py:3939` 被特判（不计入正常用量语义）。

### 2.4 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| 记忆 flush 超时（轮内） | 拒绝压缩并把原因映射为 `compaction_refused_flush_timeout`（`src/opensquilla/engine/agent.py:3097`） | 保护性默认 `flush_compaction_safety_mode='protect'`（`AgentConfig`）：宁可让本轮失败，不丢未沉淀的记忆 |
| 摘要为空 | `empty_summary_rejected` ⇒ 不覆盖历史 | 质量门在 `compaction_lifecycle.py` 内，属"自愿跳过" |
| 压缩与写入之间有并发写 | preimage/CAS 不符 ⇒ `stale_preimage` | 直接放弃本次持久化并记 warn（`src/opensquilla/session/manager.py:3140-3171`），下一轮重来 |
| SQLite 重写中途崩溃 | 提交屏障保证"要么摘要可见要么完全不见"，不会半截 | 会话仍可用；重连后 `sessions.messages.hydrate` 拉真实历史 |
| 重建 system prompt 忘了同步 breakpoints | 无报错，`cache_read_input_tokens` 断崖下跌 | 只有 `CacheBreakMonitor` 的 `prompt_cache.break_detected` 日志可查 ⇒ 必须接告警（附录 A 的推荐切面） |
| keepalive 快照被拒（thinking/多模态） | 静默不探测 ⇒ provider 侧缓存自然过期，下一轮变贵 | 设计选择：宁可不保活，不伪造请求 |
| 紧急压缩 | **不落库**（`src/opensquilla/engine/runtime.py:776`）⇒ 只在当前进程内有效 | 下一轮重新按 preflight 走一次，避免把应急结果固化成"官方历史" |

---

## §3 流程 3 · IM 渠道消息进出与审批（Telegram 为例）

渠道是**第四个入口**，但它不复用 WebUI 的 WS 客户端：它把自己的回合伪装成一条带 route envelope 的 TaskRuntime 提交。理解这一点，就理解了为什么"IM 里发的消息"和"Web 里发的消息"恢复语义不同。

### 3.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant TG as Telegram 服务器
    participant AD as channels/telegram.py adapter
    participant MG as channels/manager.py ChannelManager
    participant CD as gateway/channel_dispatch.py
    participant DS as channels/delivery_store.py
    participant ADM as channels/admission.py
    participant TR as gateway/task_runtime.py
    participant RN as engine TurnRunner
    participant AP as channels/approval_prompt.py
    participant OUT as delivery_store outbox

    TG->>AD: webhook/getUpdates 回调
    AD->>AD: enqueue(IncomingMessage) -> bool（队列满则 false）
    MG->>DS: claim_inbound(name, msg)（持久去重）
    MG->>CD: run_channel_dispatch(...)（循环 receive）
    CD->>ADM: decide_channel_admission(...)
    alt 未配对
        CD->>AD: send(pairing_required 通知)
        CD->>DS: complete_inbound(claim, "admission_denied", scrub_payload=True)
    else 文本是审批答复
        CD->>AP: 解析 4 位短码 / 卡片回调
        CD->>DS: complete_inbound(claim, "approval_resolved")
    else 斜杠命令
        CD->>CD: _dispatch_channel_slash_command（走 rpc_dispatcher）
    else 正常对话
        CD->>TR: 容量闸 → 两阶段：reserve → storage.accept_turn → activate
        TR->>RN: turn_runner.run(**queue kwargs)
        RN-->>CD: 事件流 → _RuntimeChannelStreamRelay
        CD->>OUT: deliver_artifacts / 文本（fire-and-forget + outbox）
    end
```

### 3.2 关键跳转

**入站统一形状**：所有适配器都是「传输回调 → `enqueue()` → `asyncio.Queue` → `receive()`」。`src/opensquilla/channels/telegram.py:379` `def enqueue(self, message: IncomingMessage) -> bool`（**返回 bool：队列满就丢**）、`:393-394 receive`。同款：`src/opensquilla/channels/discord.py:743`/`:749`、`src/opensquilla/channels/slack.py:220`/`:226`、`src/opensquilla/channels/feishu.py:1171`/`:1176`（webhook SDK 注册在 `:514`，回调 `:720`）、`src/opensquilla/channels/dingtalk.py:452`、`src/opensquilla/channels/wecom.py:759`、`src/opensquilla/channels/matrix.py:576`、`src/opensquilla/channels/msteams.py:413`、`src/opensquilla/channels/qq.py:354-355`、`src/opensquilla/channels/websocket.py:32`、`src/opensquilla/channels/terminal.py:35`。协议声明 `src/opensquilla/channels/types.py:152 async def receive(self) -> IncomingMessage`。

**启动与租约**（`src/opensquilla/channels/manager.py:276-326`）：每渠道先抢传输租约（`:284` 抢不到 ⇒ `RuntimeError(f"channel transport lease is already held for {name}")`），把 `lease.fencing_token` 挂到适配器（`:287`），启动超时默认 30 s（`:288`），**启动前先回放未确认入站**（`:290-294` `self._delivery_store.recover_inbound(name)` → `adapter.enqueue`），随后起续租任务 `channel-lease:{name}`（`:308-312`，每 30 s 一次 `renew_transport_lease`，实现 `:351-359`）。会话键由**渠道侧**拼装：`:314-319` `partial(self._build_session_key, name, agent_id=…, group_session_scope=…)`（默认 `per_sender`，定义在 `:850`）。

**双层并发闸**：外层 `_ChannelInFlightSet(cap)`（`:320-326`，cap 由 `_compute_channel_cap(config)` 算出）与 `task_runtime._global_sem` 是**两套独立信号量**（`src/opensquilla/gateway/channel_dispatch.py:501-509` docstring 明说 "a SEPARATE second-layer semaphore"）。

**重启预算状态机**：`src/opensquilla/channels/manager.py:457-502 _dispatch_with_retry` 把生命周期写成 `running → exhausted → restarting → running`，超过 `_max_restart_cycles` 变 `dead`（可由 `restart_channel` 救回，`:553-559` 并记 `dispatch.dead_to_running`）；内层重试 `:369-417`，**`CancelledError` 永远向外传播、不触发重试**（`:375-380` 原文 "CRITICAL: CancelledError always propagates — it signals intentional shutdown via stop_channel"）。停止必须走 `stop_channel`（`:514-523` docstring 警告直接 `adapter.stop()` 会把 dispatch task 变成孤儿）。

**去重与幂等（三重）**：
1. 入站持久去重 `src/opensquilla/gateway/channel_dispatch.py:515-527` —— `claim_inbound` 返回 None 就直接 `channel.ingress_duplicate_skipped` 丢弃（实现 `src/opensquilla/channels/delivery_store.py:135`/`:534`/`:611`/`:690`/`:723`/`:740`）；
2. 回合幂等键 `TurnRequestIdentity`（`src/opensquilla/gateway/turn_ingress.py:17`/`:25`/`:92`，落库约束 `migrations/V020:36-60`）；
3. 交付 outbox（`:768`/`:798`/`:838`、`install_outbox:1193`、`deliver_with_outbox:1057`、`deliver_operation_with_outbox:1155`）。

**准入**（`src/opensquilla/channels/admission.py`）：`decide_channel_admission` 在 `:175`；群聊判定 `:148`、显式交互判定 `:163`、频道管理员校验 `:42`。未配对 ⇒ 走 pairing 分支（`src/opensquilla/gateway/channel_dispatch.py:543-581`），**注意 `complete_inbound(..., scrub_payload=True)` 会把消息正文抹掉**（`:574-580`）—— 未授权内容不留盘。配对码 TTL 7 天 / 上限 25（`src/opensquilla/channels/delivery_store.py:47-51`）。

**两阶段落库（渠道侧最硬的一段）**（`src/opensquilla/gateway/channel_dispatch.py:3350-3464`）：
1. `reserve_turn_via_runtime(...)` `:3366-3383`（带 `run_kind="channel_turn"`、`semantic_message=raw_content`、`stream_event_sink`、`overflow_policy`、goal 候选）；
2. `freeze_acceptance(reservation, accepted_config=…)` `:3384-3398`（新会话时冻结模型路由配置）；
3. `storage.accept_turn(entry, expected_epoch=…, task_record=reservation.task_record, source_scope/request_session_key/client_request_id/request_fingerprint=…, session_node=…, session_updates=…, workspace_guard=…, goal_mutation=…)` `:3399-3416` —— **用户消息 + 任务记录 + 入站回执在同一个事务里**；
4. `task_runtime.activate(reservation, persisted_user_message_id=…)` `:3436-3441`。
任一步抛 `BaseException` ⇒ `abort_reservation` 后重抛（`:3417-3419`）；`acceptance.replayed` ⇒ 也 abort 并返回既有 handle（`:3421-3423`）；**relay 启动失败只 warn**（`:3425-3435`，回合已经接受了）；activate 异常时先看 `reservation.activated` 再决定重试还是 abort（`:3449-3464`）。⇒ 「已接受但未激活」是**必须存在的中间态**，由启动恢复收尾（§8）。

**审批在渠道里的样子**（与 §4 对接）：`src/opensquilla/channels/approval_prompt.py` 提供 4 位短码（字母表去掉易混字符：`_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ" :35`，`_CODE_LENGTH = 4 :36`）、`bind_short_code :115` / `resolve_short_code :151` / `release_short_code :170`、`render_approval_prompt :331`、`parse_approval_action :350`、交互卡片 `_card_action :388`；短码与批准人策略存 `channel_approval_codes` 表（`approver_policy` 默认 `requester_only`，`src/opensquilla/application/approval_queue.py:165-176`）。**入站文本可能本身就是审批答复**，因此在对话分支之前先试 `_maybe_resolve_channel_approval`（`src/opensquilla/gateway/channel_dispatch.py:591-614`）；其回信失败**只 warn**，注释 `:601-604` 讲得很直白：批准结果已经记账，回信发送失败不能烧掉整条渠道的重启预算。

**流式呈现按渠道能力降级**：`src/opensquilla/channels/stream_policy.py:23-29`/`:40-61` 决定 `adapter_stream | typing_final | final_only`；能力真值来自 `capability_profile`（`src/opensquilla/channels/contract.py:301`，标签 `:346`），**不是**遗留的 `ChannelCapabilities`（`:176`）。实际差异：Telegram 无 `send_streaming`（`src/opensquilla/channels/telegram.py:120`，故 typing_final，`set_reaction :719`、`send_typing :706`）；Feishu 被强制 final_only（`src/opensquilla/channels/feishu.py:907`）；QQ 在 import 期按平台挑基类（`src/opensquilla/channels/qq.py:92`/`:99`/`:104`/`:119-121`）。能不能"改写已流出的文本"由 `_channel_can_replace_streamed_text`（`src/opensquilla/gateway/channel_dispatch.py:133`，注释 `:136`）决定。

### 3.3 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| 适配器队列满 | `enqueue()` 返回 False（`src/opensquilla/channels/telegram.py:379`） | 消息被平台侧退避/重投；不做本地排队假象 |
| 传输租约被占 | `RuntimeError("channel transport lease is already held for …")`（`src/opensquilla/channels/manager.py:284`） | 拒绝双实例，避免两个进程同抢一个 bot 的更新 |
| 启动 30 s 内没起来 | `asyncio.wait_for(adapter.start(), timeout=startup_timeout)`（`src/opensquilla/channels/manager.py:296`）超时 | 回滚：unregister + 释放租约（`:303-305`），渠道保持未启动，不污染 dispatch 循环 |
| 重复投递 | `claim_inbound` 返回 None ⇒ 跳过（`src/opensquilla/gateway/channel_dispatch.py:515-527`） | 持久去重，跨重启有效 |
| 未配对群消息 | pairing 分支：发码 + `scrub_payload=True` | 正文不落盘 |
| 存储忙 / epoch 过期 / 幂等冲突 | 三种异常各有专属用户文案：`StorageBusyError`「Session storage is busy. Please retry this message.」`src/opensquilla/gateway/channel_dispatch.py:853-863`；`StaleEpochError`「The session changed while accepting this message…」`:864-874`；`TurnIngressConflictError`「…the duplicate was ignored.」`:875-884` | 全部走 `delivery_store.fail_inbound(claim, exc)` 并继续循环 —— **一条坏消息不杀渠道** |
| 在途回合数满 | 入队前先判 `_in_flight.full()` ⇒ 直接回 "Server busy, please retry"（`:745-765`） | 杜绝"接受了又丢掉"；指标 `queue_full_errors_total` |
| 已接受但 activate 失败 | `channel.turn_activation_failed`；若 `reservation.activated` 已置 ⇒ 重试激活否则 abort（`:3449-3464`） | 与 §8 的启动恢复共享语义 |
| 审批回信发送失败 | 只 warn `channel.approval_reply_send_failed`（`:601-604`） | 决策已记账，不因 IM 网络问题重复批准 |
| 渠道连续崩溃 | 退避到 `exhausted`，重开到 `dead`（`src/opensquilla/channels/manager.py:457-502`） | 运维面：`channel.status` 事件（`operator.read` 作用域广播，`:437-455`） |

---

## §4 流程 4 · 高危工具调用审批闭环（RPC 正路 vs HTTP 旁路同图对比）

审批链**只有一个持久实现**：`src/opensquilla/application/approval_queue.py`（1,148 行；`src/opensquilla/gateway/approval_queue.py` 是 29 行纯 re-export 薄壳，见附录 C）。但**进入它的门有两扇，语义并不一致**：RPC/WS 正路走作用域鉴权 + 逐条决策 + 可审计；`POST /api/elevated-mode` 旁路走「回环即 owner」+ 批量批准 + 零日志。下图把两条路画在一起。

### 4.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant AG as engine/agent.py（工具环）
    participant TD as tools/dispatch.py
    participant SB as sandbox/operation_runtime.py
    participant GV as sandbox/governance.py
    participant ESC as sandbox/escalation.py
    participant Q as application/approval_queue.py（sqlite）
    participant EV as gateway/approval_events.py
    participant UI as WebUI / TUI / IM 短码
    participant RPC as gateway/rpc_approvals.py
    participant HTTP as gateway/app.py /api/elevated-mode

    AG->>TD: tool_handler(tool_call)
    TD->>SB: prepare_tool_operation_guard(...)
    Note over SB: if not descriptor.enforce: return guard（MCP 旁路，见 §7）
    SB->>GV: gate_action → gate_execution
    GV->>ESC: request_sandbox_approval(params)
    ESC->>Q: request(namespace="exec", params)
    Q-->>EV: 事件 "requested"
    EV-->>UI: <ns>.approval.requested（WS 推送）
    Q-->>ESC: approval_pending（approval_id）
    ESC-->>TD: 挂起状态 → 模型看到 approval_required
    Note over TD: 本回合以「待批准」结束，不执行副作用
    UI->>RPC: exec.approval.resolve(id, approved)
    RPC->>Q: claim_resolution → finalize_claimed_resolution
    Q-->>EV: 事件 "resolved"
    RPC-->>UI: 规范结果（跨面首个有效决策生效）
    AG->>TD: 续体调用（携带 approval_id + tool_use_id）
    TD->>Q: consume(approval_id)（一次性 grant）
    TD->>GV: 真正执行
    rect rgb(60,30,30)
    Note over HTTP: 旁路：不经过 dispatcher、不经过作用域表
    UI->>HTTP: POST /api/elevated-mode {sessionKey, mode}
    HTTP->>HTTP: if not ctx.principal.is_owner → 403（owner = 回环位置）
    HTTP->>Q: set_elevated_mode(session, mode)（仅内存 dict）
    HTTP->>Q: mode ∈ {bypass, full} ⇒ resolve_pending_for_session(approved=True)
    Note over HTTP,Q: 批量批准该会话所有未领取的 exec 审批；全程零日志
    end
```

### 4.2 正路逐跳

1. **谁触发批准**：批准**不是**由安全等级触发的，而是由确定性提权规则触发 —— `src/opensquilla/sandbox/elevation.py:362 request_elevation` / `:437 consume_approved_elevation` / `:525 gate_elevated_action`，以及 `command_policy.decide_command` 的 APPROVAL 分支。Safe 模式下**刻意跳过旧的策略批准门**：`src/opensquilla/sandbox/integration.py:1026-1030` 把 `policy.require_approval` 强行置 False，注释说明「在 deterministic elevation rules 之前等 legacy 批准门，会让一个沙箱内工具白等五分钟」。
2. **门序**（`src/opensquilla/sandbox/governance.py:547-611 gate_execution`）：full host ⇒ ALLOW（`:571-574`）→ 账本 paused ⇒ `_pause_denial`（`:576-577`）→ 阈值达到 ⇒ `_pause_and_deny`（`:579-580`/`:650-658`）→ `post_denial_guard`（`:582-599`）→ `approval_gate.gate`（`:601-611`，`ApprovalGate` 定义 `:309-318`，`gate` 方法 `:332`）。
3. **指纹与"同一意图反复试"**：`action_fingerprint` = `sha256(json{action_kind, argv, cwd, env(PATH only)})[:32]`（`src/opensquilla/sandbox/governance.py:60-85`，理由 `:64-76`）；相同指纹再次被拒 ⇒ `REPEATED_SAME_INTENT` + `NARROWER_APPROVAL` + `retryable=False`（`:500-541`），除非模型显式打上 `LOWER_PRIVILEGE|EXPLAIN|NARROWER_APPROVAL` 标签（`:514-516`：标签即"我自己承认这是更窄的尝试"）。
4. **请求与等待**：`application/approval_queue.py:386-416 request()`（`deadline = now + timeout if timeout else 0.0` `:391`；默认 `default_timeout=None` ⇒ **永不过期**）；`AsyncApprovalQueue.wait()`（定义见 t4 §6 摘录）以事件 + 0.25 s 兜底轮询等待，超时 ⇒ `_expire_if_unresolved`（`:540-580`）。
5. **批准 ≠ 放行**：LOCKED 的 `shell.exec` / `shell.background` / `code.exec` 必须 `consume(approval_id)` 换成一次性 `ApprovedHostExecution`；消费失败 ⇒ `POLICY_DENIED`「The approved L3 execution grant could not be consumed; the action was not executed.」`retryable=False`（`src/opensquilla/sandbox/governance.py:417-445`）。续体在派发层被校验：`src/opensquilla/tools/dispatch.py:3026-3044`（`tool_call.continuation.matches(tool_use_id=…, session_key=…)` 不符 ⇒ `approval_continuation_mismatch`），随后 `:3045-3055` 才把 `_tool_use_id` / `approval_id` 作为 **runtime-only 参数**注入（模型永远看不到它们：`src/opensquilla/tools/registry.py:120`/`:130`/`:141-142`）。
6. **呈现与回收**：无实时审批面时**不静默挂起** —— `src/opensquilla/tools/policy/finalize.py:336-378`，`_has_live_approval_surface`（`:218-226`，只认 INTERACTIVE 与 `CallerKind.CHANNEL`）为假 ⇒ 直接 `UnsupportedSurface` + 文案「Re-run with --interactive or from an interactive operator surface.」；`_uses_automatic_review`（`:229-243`）豁免 `namespace=='exec'` 且 `reviewer=='auto_review'` 且非 humanActionable。
7. **跨面一致性**：WebUI 点击可能晚于 TUI 按键到达 —— `src/opensquilla/gateway/rpc_approvals.py:243-252` 采取「首个有效决策生效，返回规范结果，绝不让输的那一面显示红色失败，也绝不重放沙箱副作用」；`resolutionInProgress` 通过 claim token 联结返回（`:233-242`）；已被移除的 `Allow always` 参数**显式报错**而不是静默忽略（`:217-228`）。
8. **推送**：`src/opensquilla/gateway/approval_events.py:1-9`（生命周期 → `<namespace>.approval.requested|updated|resolved`，后缀白名单 `:22`，注册监听 `:367`），面向浏览器再做一次仅本地的凭据形状脱敏（`:55-80`，理由写在 `:56-63`：扩共享脱敏器会连带改到 provider trace / 工具结果 / 模型可见载荷）；渠道侧孪生推送 `src/opensquilla/gateway/approval_notify.py:310`。
9. **崩溃自愈**：`claim_ttl_seconds = 60.0`（`:115`/`:124`）+ `_release_stale_claims`（`:281`）在几乎每个入口被调用（`:419`/`:431`/`:492`/`:514`/`:547`/`:669`/`:741`），处理"批准人已点但处理器崩了"；重启后由 §8 的 `_expire_restart_orphaned_approvals` 收口。

### 4.3 旁路 `POST /api/elevated-mode` 的四宗账（逐行核过）

代码：`src/opensquilla/gateway/app.py:661-697`。

| # | 问题 | 证据 |
| --- | --- | --- |
| 1 | **身份来自网线而不是凭据**：门是 `ctx.principal.is_owner`（`:667-668`），而 owner 的判据是 `is_loopback_bind(config.host) and is_loopback_address(peer_ip)`，原文注释「Owner flag follows proximity, not the token —— a shared token used from a LAN peer should not claim ownership.」（`src/opensquilla/gateway/auth.py:186-188`）。默认绑定 `127.0.0.1` ⇒ **同机任意进程都是 owner**，auth 关闭时连 token 都不需要。反过来一旦 `0.0.0.0`，所有人都不是 owner（`src/opensquilla/gateway/auth.py:210-213`：回环来源可能只是反隧中继）。`src/opensquilla/gateway/origin_guard.py:120-148` 只挡 DNS rebinding，**不授予身份**。 | `src/opensquilla/gateway/app.py:667-668`、`src/opensquilla/gateway/auth.py:186-188`/`:210-213`/`:247-252`、`src/opensquilla/gateway/config.py:2340` |
| 2 | **零日志零审计**：函数体 `:661-697` 没有任何 logger 调用；`set_elevated_mode`（`:1021-1031`）与 `set_run_mode`（`:1038-1051`）只改内存 dict，既无 sqlite 也无 `_notify_event`。对比之下 `resolve_pending_for_session`（`:1059-1086`）**是**会逐条发 resolve 事件的 ⇒ 「条目有事件、模式变更没有事件」。 | `src/opensquilla/application/approval_queue.py:1021-1051` |
| 3 | **批量副作用 + 语义倒置**：`mode ∈ ("bypass","full")` ⇒ `resolve_pending_for_session(session_key, approved=True, elevated_mode=mode)`（`src/opensquilla/gateway/app.py:685-690`），底层 SQL `WHERE resolved = 0 AND claim_token IS NULL AND namespace = 'exec'`（`src/opensquilla/application/approval_queue.py:1075`）一次批准该会话**全部**未领取的 exec 审批；而 `set_elevated_mode:1031` 存的是 `'full' if mode == 'full' else 'safe'` ⇒ **`bypass` 被持久化成 `safe`**，与 `src/opensquilla/run_mode.py:28` 的别名表（`"bypass" → RunMode.FULL`）正好相反。 | 同左 |
| 4 | **两条通道不共享状态（真竞态）**：RPC 路 `src/opensquilla/gateway/rpc_sandbox.py:1118` → `src/opensquilla/sandbox/run_context.py:619-644 persist_run_context`（**持久**）；HTTP 路只写内存 `_session_run_modes`（`src/opensquilla/application/approval_queue.py:127`）。判定顺序 `full_host_access_for_context` = `ctx.run_mode` → `ctx.sandbox_run_context` → `ctx.elevated`，最后才由 `src/opensquilla/tools/run_mode.py:109-116` 读那个 dict。另外 `elevated_mode` 形参在 `src/opensquilla/application/approval_queue.py:733` 被 `del elevated_mode` 直接丢弃 ⇒ "以提权方式批准"这一意图**不留任何痕迹**。 | 同左 |

**三条配置项是死的**（定制时别指望它们）：
- `ApprovalSettings.mode`（`auto-approve|auto-deny|prompt`）**只在 RPC/UI 那条路上生效**：`src/opensquilla/application/approval_rpc.py:97-114` 把 `approvalMode` 塞进 params（`:108`）、`queue.request`（`:109`）后当场 inline 批准/拒绝（`:110-113`）；governance / escalation 从不调 `get_settings()` ⇒ **设成 auto-approve 也不会让 exec/code/patch 免批**（t4 R15）。
- `ApprovalSettings.allow_patterns` 对 shell 无牙：`src/opensquilla/tools/builtin/shell.py:1772-1784` 用 `classify_command`（跨 `shell_command_approval_variants`，`src/opensquilla/sandbox/operation_profile.py:300`）算出 `pattern_class`，但 `_approval_policy_denial`（`:1787-1807`）只对 `'deny'` 动作，allow 分支被丢弃。
- `DenialLedger` 是纯内存（`src/opensquilla/sandbox/governance.py:121-235`，`:124-127` 自陈持久化是 TODO）⇒ **重启即清零**，与 sqlite 里的审批队列不同步；网络类动作与 `POLICY_DENIED|REPEATED_SAME_INTENT|RUNTIME_UNCONFIGURED` 不计入暂停阈值（`:614-621`）。

**修法建议（引 t4，不改口）**：给 `set_run_mode`/`set_elevated_mode` 加审计；把 `bypass` 映射到 `full` 或从枚举里删掉（`src/opensquilla/gateway/app.py:674`）；批量批准改为逐条显式；长期看删掉这个端点，让 `RunContext` 成为唯一的 run-mode 入口。

---

## §5 流程 5 · 定时任务触发 → 执行 → 交付（cron / heartbeat）

调度器是**唯一"没有入站请求"的回合来源**，因此它自己必须解决三件事：到点算得对、进程崩溃不雪崩、跑完了把结果送回该去的地方。它的实现刻意不依赖 croniter/cron 表达式库，也刻意**不与 gateway 同生共死**。

### 5.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant TL as scheduler/timer.py SchedulerTimer
    participant ST as scheduler/persistence.py JobStore（sqlite）
    participant HH as scheduler/handlers.py
    participant TR as gateway/task_runtime.py（或直接 TurnRunner）
    participant DL as scheduler/delivery.py DeliveryChain
    participant CH as channels/… 适配器 或 webhook
    participant HB as scheduler/heartbeat_loop.py

    loop 每 ≤60 s 醒一次
        TL->>ST: next_due_at() / iter_due(now)
        TL->>TL: 2 s refire 间隔 + 并发槽（默认 3）
        TL->>ST: reserve_due_job(id, now, source="timer", owner="scheduler-timer")
        ST-->>TL: reservation.token
        TL->>HH: execute_with_timeout(job, handler)
        HH->>TR: enqueue(route_envelope, task, mode="followup", run_kind="cron_turn")
        TR-->>HH: record（等完 or 超时取消）
        HH->>HH: 从 transcript 取水位线之后的 assistant 文本
        HH->>DL: deliver(job, text, success, summary, session_key)
        DL->>CH: origin / channel / webhook（best_effort 决定失败是否算作业失败）
        HH-->>TL: HandlerResult
        TL->>ST: apply_reserved_result(job.id, token, exe) ← 令牌必须仍有效
        TL->>TL: jobs._apply_result_state（成功/永久失败/瞬时退避/一次性删除）
    end
    HB->>TR: NEXT_HEARTBEAT 唤醒（heartbeat_ticks 记账）
```

### 5.2 关键实现

**装配与隔离**：facade `src/opensquilla/scheduler/engine.py:51 SchedulerEngine`（docstring 明确拆成 Ops/Timer/SessionReaper；`register_handler` `:100` → `src/opensquilla/scheduler/timer.py:64`，装饰器 `:104`，`run_job_now` `:211`）。构造默认 `max_jitter=30.0`（`src/opensquilla/scheduler/engine.py:76`）、`session_retention=86400`（`:85`）、`max_concurrent_runs=3`、`max_catchup_jobs=5`（`:91-92`）。gateway 侧用环境变量覆盖：`OPENSQUILLA_CRON_MAX_CONCURRENT` / `_MAX_CATCHUP` / `_SESSION_RETENTION`（`src/opensquilla/gateway/boot.py:3616-3626`）。**store 初始化失败只 warn `build_services.cron_scheduler_failed`（`src/opensquilla/gateway/boot.py:3632-3633`）⇒ 调度器死掉从不拖垮 gateway**。

**表结构走迁移不走建表语句**：`src/opensquilla/scheduler/persistence.py`（979 行）`scheduler_runs:38`、`scheduler_jobs:51`；`:70` 的注释就是规矩（新列走迁移），`:71-100 _NEW_COLUMNS` 列出 29 个后加列（`schedule_kind/at/every`、`session_target` 默认 `isolated`、`timeout_seconds` 默认 600.0、`wake_mode`、`delete_after_run`、`backoff_until`、`consecutive_errors`、`delivery_json`、**`reservation_token/reserved_at/reserved_by/reservation_source`**、`scheduled_run_at`、`tool_policy_json`、`tz`、`anchor_at`、`creator_*`、`run_mode`、`elevated`、`execution_target`、`idempotency_key`）。

**令牌式归属（本流程的设计核心）**：一次作业执行由 `reserve_due_job(...)` 返回的 token 表示所有权；`apply_reserved_result` **要求令牌仍然有效**（`src/opensquilla/scheduler/timer.py:273-276`），`_run_single` 被取消时**先** `release_reservation` 再重抛（`:277-281`，注释 `:278-279`：被暂停/删除的作业不得继续持有已持久化的预约）。⇒ 崩溃/暂停/删除都通过"令牌失效"被发现，而不是靠进程内锁 —— 这是单写者语义能跨进程成立的原因。

**到点算法**：`src/opensquilla/scheduler/parser.py:1`（自写 5 段 cron 解析，无第三方依赖；`validate_tz :10`、`_FIELD_RANGES :24`（dow 0=Sunday）、`parse_cron :189`、`parse_iso_at :171`）；下一次时间 `src/opensquilla/scheduler/jobs.py:202 _next_run(job, after)`：`EVERY` + 纯数字 ⇒ 按秒间隔，**有 `anchor_at` 时用 `anchor + ceil((after-anchor)/interval)*interval`（`:210`）⇒ 重启后仍落在同一条时间网格上**；否则逐分钟扫描上限 `2_102_400` 次（两年）后 `ValueError`；`tz` 非空 ⇒ 匹配**墙钟**但存 UTC；最后 `+ jitter_seconds`。

**抖动与错峰**：`src/opensquilla/scheduler/stagger.py:9 compute_jitter(job_id, max_jitter_seconds=30.0)` = `md5(job_id)[:4]` 的稳定比例 × max × 0.7 + `random.uniform(0, max*0.3)`（`:11-14`：哈希项保证同一 job 重启后落在同一带内）；`spread_jobs(ids, window_seconds=60.0)` `:27` 排序后等分 ±10%。

**循环与追赶**：`src/opensquilla/scheduler/timer.py:29 MIN_REFIRE_GAP_SECONDS=2.0`、`:39 MAX_TIMER_DELAY=60.0`、`:40 CATCHUP_STAGGER_SECONDS=10.0`。`_loop:287-315`：`next_due_at()` → delay 夹在 0.1–60 s → `wait_for(nudge)` → `_tick()` → `reaper.maybe_reap()`，**任何异常只记 `scheduler_loop_error` 再睡 5 s ⇒ 循环永不死**。`_tick:179-244`：过期过滤 → 槽位不足就记 `tick_no_slots` 直接返回 → 前 N 个 `reserve_due_job(source="timer")`，其余记 `tick_throttled`。`startup_catchup:72-177` 四步（清遗留预约 + RUNNING→PENDING `:85-101`；`iter_due` `:103-112`；前 `max_catchup` 个用 `source="startup"` 预约并 `spread_jobs(window=10s)` 铺开 `:118-144`；**剩下的只快进 `next_run_at`（AT 一次性除外）**`:146+`）—— 这四步合起来就是"宕机三小时回来不要一窝蜂"的全部实现。

**处理器注册表**（定制点，附录 A）：`src/opensquilla/gateway/boot.py:5036-5040` 注册五个 key `agent_run | static_message | system_event | memory_dream | auto_propose`（成功日志 `gateway.cron_handler_registered` `:5041-5045`）；工厂在 `src/opensquilla/gateway/boot.py:4991-5030`，其中 `make_agent_run_handler(delivery_chain, turn_runner_ref, session_manager_ref, task_runtime_ref, workspace_resolver=_cron_workspace_resolver, default_elevated=…)` 的 docstring 直接写明「Replaces the old pattern that used monkey-patched `_scheduler._turn_runner`」（`src/opensquilla/scheduler/handlers.py:220-223`）。

**agent_run 执行体**（`src/opensquilla/scheduler/handlers.py:225-439`）：
- 会话建立 `:247-280`：`sm.get_or_create(session_key, agent_id, display_name=f"Cron: {job.name[:50]}")`、项目工作区绑定（`resolve_validated_project_workspace :259-267` → `storage.bind_session_workspace :268`）、**cron 自己写 user 消息** `sm.append_message(...) :269-271`；绑定过工作区时建会话异常要重抛（`:279-280`）。
- 两条执行分支：**TaskRuntime 分支** `:303-349`（水位线 `:307` → `build_cron_route_envelope :308-312` → `enqueue(mode="followup", run_kind="cron_turn") :313-318` → `wait(task_id, timeout=job.timeout_seconds) :320`，超时 ⇒ `_cancel_runtime_task` + `Cron job '<name>' timed out after Ns` `:321-331`）；**直连分支** `:350-404`（`turn_runner.run(..., input_provenance={"kind":"cron_job","job_id":job.id})` 外包 `wrap_stream(..., idle_timeout=None)` `:360-371`，事件里 `done` 的快照优先于增量）。
- **回复文本是从 transcript 里"捞"出来的，不是从事件流里读的**：`_latest_assistant_text_after(sm, session_key, watermark)`（`:335-339`）⇒ 崩溃重放后仍能取到同一答案，这是 cron 与 WebUI 回合的本质差别。
- 交付 `:423-430 delivery_chain.deliver(..., route_envelope=build_reply_rendezvous_envelope(job, session_key))`；**把失败信号回灌给调度器靠的是抛异常**：`if not success: raise RuntimeError(...)` 与 `_required_delivery_error(job, report)`（`:433-437`）—— 正是这个异常被 `classify_error` 看到，才有退避。

**错误分类与状态机**（`src/opensquilla/scheduler/jobs.py`）：`_TRANSIENT_ERROR_PATTERNS :71`（rate limit / 429 / 529 / overload / timeout / econnreset / 502-504 / cloudflare…）、`_PERMANENT_ERROR_PATTERNS :92`（unauthorized / invalid api key / 401 / 403 / validation / no handler registered）、`classify_error :105` **先判永久**，空/模糊默认瞬态（`:108-110`）；`BACKOFF_SCHEDULE=[30,60,300,900,3600] :124`、`MAX_CONSECUTIVE_ERRORS=5 :125`、`_ONE_SHOT_MAX_RETRIES=3 :126`、`compute_backoff :131`。状态迁移 `_apply_result_state :284`：成功清错并 `run_count+1`；一次性 `AT` ⇒ 成功即删（`delete_after_run`）否则 DISABLED；周期任务重算 `next_run_at`（算不出 ⇒ `_mark_schedule_compute_failed :385` 置 FAILED）；**永久错误立刻 DISABLED 且 `next_run_at=None`（`:326-330`，原话「只有人能修的东西不要烧重试」）**；瞬态 ≥5 次 ⇒ FAILED，否则 `backoff_until = now + compute_backoff(n)`。

**心跳（第二套唤醒机制）**：`src/opensquilla/scheduler/heartbeat.py`（540 行）`HEARTBEAT_TEMPLATE_PATH :59`、`_DEFAULT_PRIORITY_BANDS {high:1.0s, medium:5.0s, low:30.0s} :62`、`HeartbeatConfig(coalesce_window_ms=250) :91`、`is_within_active_hours :101`（跨零点）、`HeartbeatLoopOverrides :112`（**全 None ⇒ 回落 gateway config，于是 `HEARTBEAT.md` 成为唯一需要编辑的面**，`:115-118`）、`heartbeat_ticks` 表 `:206`/`save_tick :249`、`parse_heartbeat_md :321`、`HeartbeatConfigWatcher._poll_loop :530`（**轮询而非 inotify**）；循环体 `src/opensquilla/scheduler/heartbeat_loop.py:37`（`:81` 作为 cron 唤醒钩子、`:98` 每 tick 重解析生效配置、`:180 _tick`、`:203` 无 prompt 时用 `DEFAULT_HEARTBEAT_PROMPT`）。`ScheduleKind`/`SessionTarget`/`DeliveryMode`/`CronWakeMode`/`JobStatus`/`ReservationRejectionReason`/`DeliveryConfig`/`HandlerResult` 全在 `src/opensquilla/scheduler/types.py:12/:18/:25/:32/:37/:46/:93/:110`；注意 `DeliveryConfig.best_effort=False` ⇒ **交付失败=作业失败**，且 `failure_destination`（`:74`）支持带外报错。

**交付多路**：`src/opensquilla/scheduler/delivery.py:122 deliver`、`:150 notify_start`、`:164 notify_finished`、`:184 _deliver_channel`、`:275 _post_to_channel`、`:324 _post_to_webhook`（超时 10 s `:28`）、`:375 dispatch_failure_alert`、`:388 _deliver_to_failure_destination`、`:413 _notify_ws`、`:444 _forward_to_session`、`:489 build_reply_rendezvous_envelope`、`:509 infer_delivery`。

**调度器自己拥有的两条系统作业**：memory dream `src/opensquilla/gateway/boot.py:429 _register_dream_crons`（作业名 `memory_dream:<agent_id>`、`session_target=ISOLATED`、kill switch `OPENSQUILLA_MEMORY_DREAM_DISABLED=1` `:453`、暂停原因三态 `kill_switch|disabled|auto_schedule_disabled` → `_pause_dream_crons :529`、cron 优先否则 interval_h `:469`、差异修补 + 恢复 `:492-494`、启动时调用 `:5054` 且幂等重对账 `:5061`）；`:420-425` 有一条**必须知道的运维告警**：开了 self-learning 却没开 dream ⇒ 训练样本只累积、永不训练。auto_propose 自管 cron（`register_runtime(AutoProposeRuntime(...))` `src/opensquilla/gateway/boot.py:5046`）。

### 5.3 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| 无 handler 的 key | `finalize_reserved_missing_handler(...)` + 记一条失败执行（`src/opensquilla/scheduler/timer.py:252-271`） | 预约令牌被释放，作业不卡死 |
| `agent_run` 无任何 runner ref | warn `agent_run_handler.no_turn_runner` + `RuntimeError("turn_runner not available")`（`src/opensquilla/scheduler/handlers.py:228-232`） | 归为瞬态 ⇒ 退避重试，不静默成功 |
| 回合超时 | `task_runtime.wait(timeout=job.timeout_seconds)` 到点 ⇒ 取消 + `Cron job '<name>' timed out after Ns`（`src/opensquilla/scheduler/handlers.py:320-331`） | 默认 600 s（`src/opensquilla/scheduler/persistence.py:71-100` 列默认值） |
| 交付失败 | `best_effort=False` ⇒ 抛异常（`src/opensquilla/scheduler/handlers.py:433-437`）；`_required_delivery_error` 负责判定 | 作业标失败并进退避；可配 `failure_destination` 带外报警 |
| 权限/配置类错误 | 立刻 DISABLED、`next_run_at=None`（`src/opensquilla/scheduler/jobs.py:326-330`） | 不烧重试次数，交给人 |
| 连续瞬态失败 5 次 | FAILED + `job_failed_permanently`（`src/opensquilla/scheduler/jobs.py:284+`） | 有 `consecutive_errors` 列可查 |
| cron 表达式算不出下次时间 | `ValueError` → `_mark_schedule_compute_failed` → FAILED + last_error | 不会用"每分钟"兜底乱跑 |
| 进程长时间宕机后重启 | `startup_catchup` 只补跑前 `max_catchup` 个，其余快进 | 反雪崩（设计意图见 `src/opensquilla/scheduler/timer.py:72-177`） |
| 定时器循环内异常 | `scheduler_loop_error` + 睡 5 s 继续（`src/opensquilla/scheduler/timer.py:313-315`） | 循环永生；但**没有外部健康信号**，只能靠日志 |
| 调度器初始化失败 | 仅 warn（`src/opensquilla/gateway/boot.py:3632-3633`），gateway 继续服务 | **风险**：cron 静默停摆，UI 无红牌（建议接 `doctor.status` 的 collector，见附录 A） |

---

## §6 流程 6 · 技能发现 → 注入 → meta 编排

这条流程回答两个问题：**"模型每轮看到的技能清单是怎么来的"** 与 **"一句话怎么变成一条多步 DAG"**。它的工程含量集中在"读侧一致性"（快照代次）和"信任边界"（第三方技能被强制清零）两处。

### 6.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant DS as 磁盘六层技能目录
    participant LD as skills/loader.py
    participant WT as skills/watcher.py
    participant PL as engine/runtime.py（pipeline 组装）
    participant MR as engine/steps/meta_resolution.py
    participant SF as engine/steps/skills_filter.py
    participant IN as skills/injector.py
    participant AG as engine/agent.py（工具环）
    participant OR as skills/meta/orchestrator.py
    participant SC as skills/meta/scheduler.py（DAG）
    participant MW as persistence/meta_run_writer.py

    WT-->>LD: mark_dirty（watchfiles 或 5 s 轮询）
    LD->>DS: _build_manifest 廉价探针（只 stat）
    alt manifest 未变
        LD-->>PL: 零 IO 返回既有快照
    else 已脏
        LD->>DS: 逐层扫描 + compile_skill_manifest(profile)
        LD->>LD: 三代快照 / 事务屏障 / verifier
        LD-->>PL: generation+1 的 SkillCatalogSnapshot
    end
    PL->>MR: step meta_resolution（仅非 plan/非受限回合）
    MR-->>PL: ctx.metadata[meta_match] (+ recommend 时强制 tool_choice=meta_invoke)
    PL->>SF: step filter_skills
    SF->>SF: 确定性闸 → pinned → HybridRetriever（默认 lexical）
    SF->>IN: inject_skills（五级降级 A→A′→A″→B→C）
    IN-->>PL: system_prompt = (base, suffix) 追加
    AG->>AG: 模型返回 meta_invoke 调用（哨兵，永不真执行）
    AG->>OR: run/iter_events(match)
    OR->>SC: run_dag（拓扑序 + 并发 step + 事件流）
    SC->>MW: begin_run / step hooks / 终态
    SC-->>AG: MetaResult + MetaStepStateEvent…
```

### 6.2 发现与刷新（读侧一致性）

- **六层目录**，低→高 `EXTRA, BUNDLED, MANAGED, PERSONAL, PROJECT, WORKSPACE`（`src/opensquilla/skills/loader.py:350 _LAYER_ORDER`；枚举 `src/opensquilla/skills/types.py:11`；路径解析 `src/opensquilla/skills/paths.py:51`（bundled）/`:20`/`:44`（managed，**目录不存在也返回**，长跑网关能看到后装技能）/`:109`（`~/.agents/skills`）/`:113`（项目 `.agents/skills`）/`:100`（workspace）/`src/opensquilla/gateway/config.py:257`（extra）。每层单次最多 `MAX_SKILLS_PER_SOURCE = 200`（`src/opensquilla/skills/loader.py:44`）。
- **两套摘要，分工明确**（本模块最值得借鉴的一点）：`tree_state`（`src/opensquilla/skills/tree.py:24`，只 stat）用于**决定要不要重扫**；`tree_digest`（`src/opensquilla/skills/tree.py:52`，读全树）用于**给模型一份可引用的不变量**（`skill_view` 带它去做 `_pinned_resource_tree_matches` 校验，`src/opensquilla/tools/builtin/skill_tools.py:122`）。lockfile 自身的 `mtime_ns` 被钉成 0、身份改用 `sha256(lock_bytes)`（`src/opensquilla/skills/loader.py:662`），理由：事务回滚可能原子恢复同字节但新 mtime，**目录身份应跟随内容而非发布元数据**。
- **原子性**：计算 `tree_digest` 期间树若被改动 ⇒ `_TreeChangedDuringHashError`（`src/opensquilla/skills/file_hash.py:31`）**故意上抛**（`src/opensquilla/skills/loader.py:1615`），整次刷新原子失败：冷启动重试、热进程保留 last-known-good。刷新主循环 `src/opensquilla/skills/loader.py:977 _refresh_impl` 最多重扫 2 次求 manifest 稳定，两次都变则 `OSError("skill sources changed during both catalog scans")`（`:1064-1075`）。
- **读侧是代次快照不是活对象**：`src/opensquilla/skills/loader.py:447 snapshot()`、`:452 snapshot_for_turn(reason="turn")`、`PinnedSkillLoader :129`。因此**同一回合内技能集合是一致的**，中途装技能不会撕裂本轮。
- **写侧两个语义不同的守卫**：`mutation_guard()`（`src/opensquilla/skills/loader.py:600`，**故意不持 refresh lock**，读者继续拿 last-known-good）与 `catalog_publication_barrier()`（`:620`，事务级）；崩溃恢复另有 `freeze_catalog_for_recovery :493` / `clear_catalog_recovery_freeze :528` / `restore_snapshot :539`，且 **managed 层可被单独隔离**，其余五层照常刷新（`:399-406`）。
- **watcher 只置脏**：`src/opensquilla/skills/watcher.py:15-20`（`watchfiles` 是可选依赖）、常量 `:24-26`、`start()` 注释「失败绝不阻塞网关启动」`:56`、降级链 watch→poll `:81`/`:97`/`:146`。真正的重扫发生在下一次 `snapshot_for_turn`。

### 6.3 信任边界与资格闸

- 编译 profile 两档：`TRUSTED="trusted"` 与 `COMMUNITY_INSTRUCTION="community-instruction-v1"`（`src/opensquilla/skills/manifest.py:76`）。**第三方技能被强制清零所有宿主原生执行/编排字段**：`always=False`、`triggers=[]`、`requires_tools=[]`、`fallback_for_toolsets=[]`、`kind="skill"`、`meta_priority=0`、`composition_raw=None`、`request_template={}`、`entrypoint=None`（`manifest.py:494 _compile_community_instruction_manifest`，实现 `:521-552`，原文注释 "Third-party Skills cannot become ambient/always-on prompt content"）。⇒ 想让社区技能常驻提示，唯一办法是改信任边界本身（安全决策，不是配置项）。
- 明确拒绝的上游方言字段清单 `manifest.py:38-72 _UNSUPPORTED_DIALECT_FIELDS`（含 hooks / mcp / model / shell / entrypoint / composition 等），`allowed-tools` 走降级接受（`:73`）；硬上限 `MAX_SKILL_FILE_BYTES = 256_000`、名称 64、描述 1024、YAML 嵌套 64 层、重复键报错（`:30-33`、`:102 _UniqueKeySafeLoader`）。
- 资格七连判定 `src/opensquilla/skills/eligibility.py:96 check_eligibility`：`disabled` → `enabled` 白名单 → `meta.os` → `requires.bins` 全有 → `any_bins` 至少一 → `env` 全有 → `env_any` 至少一。`_has_bin :41` 先做名称安全校验，`git` 特判走 `git_runtime.resolve_git_capability()`（`:56-67`，**失败视为缺失而非照常 advertise**），受管二进制经 `resolve_managed_binary :70-82`（activation receipt 损坏 fail closed）。coding mode 对 `code-task` 是**权威开关**（`:295`/`:298`），且 getter 未注册时该技能 fail closed（`:348/:351/:357`）。

### 6.4 注入与 meta 触发

- **真实 pipeline 顺序（本轮亲读 `src/opensquilla/engine/runtime.py:9346-9375` 校准）**：`resolve_model` → （非受限则 `apply_vision_followup_gate`）→ `_bounded_apply_squilla_router` → `observe_reasoning_hint` → （plan 回合/受限边界**跳过** `meta_resolution` + `enforce_coding_mode`）→ `filter_skills` → `inject_subagent_grounding` → `inject_platform_hint` → `apply_prompt_cache`；`meta_command_launch` 用 `pipeline_steps.insert(-4, …)` 定位（`:9373-9374`）。受限边界（PromptAnnotation 回合）走**另一条不含技能/meta/子代理文本**的分支（`:9357-9363`，注释说明其 prompt projection 有意排除这些文本）。
  > ⚠ `insert(-4, …)` 是**按位置**的脆弱耦合：在 `filter_skills` 之前/之后增删任何 step 都会把 meta 命令-launch 挪到非预期位置。附录 A 把它列为「改 pipeline 前必读」。
- **容量准入在 pipeline 的 fail-open 包裹之外**：`:9376-9379` 注释原文「Capacity admission is safety-critical: it runs at the finalized prompt/tool boundary outside the generic fail-open pipeline wrapper. An unexpected estimator failure must stop the turn」。即：**观测性步骤 fail-open，安全步骤 fail-closed**，这条分界是全仓一致的风格。
- 三闸筛选（`src/opensquilla/engine/steps/skills_filter.py`，Step 3）：确定性闸 `:110 _deterministic_gate`（丢弃 `disable_model_invocation` / 不合格 / `requires_tools` 未命中 / `fallback_for_toolsets` 任一可用 —— **真工具在场时兜底技能隐身**）；pin `:191`（`always` + meta 命中的计划名提升，两处同逻辑 `:199-208`/`:241-250`）；检索开关四枚 `:219-230`（`skills.filter_enabled` 默认 **False** `src/opensquilla/gateway/config.py:267`、`max_skills_prompt_chars` 默认 **8000** `:266`、`injection_mode` 默认 `"system"` `:272`、`filter_strategy` 默认 **lexical** `:275`），查询文本优先级 `ctx.routing_hint > ctx.semantic_message > ctx.raw_message > ctx.message`；注入 `:277-296`。
- **注入必须追加而非覆盖**：`system_prompt` 是 `(base, suffix)` 元组，suffix 是本回合非缓存槽位，技能文本 append 上去以保住 prompt cache 断点（`src/opensquilla/engine/steps/skills_filter.py:282-285`）。`skills_injection_mode == "memory_only"` 时整步跳过并 `skill_count=0`（`:146`）。
- 渲染五级降级 A→A′→A″→B→C（`src/opensquilla/skills/injector.py:204 inject_skills`，硬上限 `:229-231`）；**`kind="meta"` 永不截断**（`:11-14`：auto-trigger 全靠这段描述决定是否 `meta_invoke`）；full/compact/budgeted 三条路径共用常量以产出**字节一致**的 guidance（`:19`/`:29`，理由 `:17-18`）；截断是**先切原文再转义**（`:43`，绝不切断 `&amp;`）；默认不外泄宿主绝对路径（`:166`，`:175-178`）。所有字段过 XML 转义（`src/opensquilla/skills/filter.py:25 build_prompt` → `safety/injection_guard.xml_escape`，`:30-38` 注明这是继用户消息、工具输出之后的**第三个注入防护面**）。
- meta 触发是**软提示优先**：`src/opensquilla/engine/steps/meta_resolution.py:1-23` docstring 明说取消硬接管 —— 只有**确定性 trigger 命中**才把首个 provider 请求的 `tool_choice` 强制为 `meta_invoke`（`:1401-1405`），仅语义命中只给建议（`:1395`），以免检索假阳性硬启动一条 DAG；解析错误一律 fail-open。触发词匹配 `:640 _trigger_matches`（ASCII 触发词要求词边界；命中解释式正则 `:428 _META_SKILL_EXPLANATION_RE` 就放弃 —— **用户是在"问"这个技能不是要它干活**；CJK 用子串）；语义兜底 `:680-726 _SEMANTIC_WORKFLOW_CUES` + `:764 _semantic_meta_candidate`；「找技能」与「用技能」先分流（`:729-761`）。粘性缓存 `_STICKY_TTL_SECONDS=1800 / _STICKY_MAX_USES=3`（`:81-83`，动机注释 `:56-80`：弱模型可能在吐出强制调用前就被推理长度截断）。附带档位调整 `:1413-1433`（`meta-skill-creator` → 最高文本档，其余 meta → 最低 **c2**），提示追加走 suffix 以稳缓存断点（`:1435-1455`）。

### 6.5 编排执行

- **`meta_invoke` 是哨兵工具**：`src/opensquilla/tools/builtin/meta_tools.py:10 exposed_by_default=False`，函数体只有一句 "meta_invoke must be intercepted by `Agent._run_one_streaming` …"（`:53-55`）⇒ 模型看到的是普通 function，**调度权完全留在宿主**。引擎侧拦截与策略校验：`src/opensquilla/engine/agent.py:23493`（`_run_one_streaming`）、`:23513` import `preflight_tool_call`、`:23567` 走 `preflight_tool_call(registry=…, ctx=…, tool_call=tc)`。
- 入口 `src/opensquilla/skills/meta/orchestrator.py:1035 run(match)` 只是把 `:1049 iter_events(...)` 抽干取最后一个 `MetaResult`；`iter_events` 是 `src/opensquilla/skills/meta/scheduler.py:470 run_dag(...)` 的薄包装，负责 run 记录（`begin_run_sync`、`_step_persistence_hooks`、`on_step_begin/finish/failover`，`:824`/`:900`/`:1017`）。`src/opensquilla/skills/meta/orchestrator.py:1086-1101` 会注入 `workspace_dir` 与 `language_instruction`，避免 SKILL.md 的 jinja 模板撞 `UndefinedError`。
- **preflight 闸门**：仅当 `plan.request_template` 非空才进（`scheduler.py:596`）；缺项 `:601`、假设 `:605`、`preflight_required` 强制开关 `:609`（`False` 强关 `True` 强开，`:219-228`）；条件成立 ⇒ `MetaResult(ok=False, paused=True, paused_payload=MetaPreflightRequired(...))`（`:629-644`，payload 结构 `src/opensquilla/skills/meta/types.py:190`）。确认走**带外结构化文本**（HTML 注释 `<!-- opensquilla:meta_preflight_confirmed=1 -->`，编码 `src/opensquilla/skills/meta/run_reports.py:106`/`:128-133`，解码 `src/opensquilla/meta_preflight_protocol.py:32`/`:50`/`:60`，回写 `src/opensquilla/skills/meta/inputs.py:239-297`）。二次确认被吃掉的合法路径只有一条：`src/opensquilla/skills/meta/orchestrator.py:1106 trusted_preflight_replay` + `trusted_replay_meta_run_id`，且要求网关已校验并消费过 session 绑定的 replay capability（`:1068-1073`），run 行必须 `error == "preflight_required"`（`scheduler.py:251`/`:262`）。
- **DAG 语义**：依赖满足的 step **并发**跑、事件按到达序交错；任一 step 失败取消所有在飞兄弟并产出唯一 `MetaResult(ok=False)`；`max_parallelism=None` 为无界、整数限流（防 meta 扇出顶穿 provider 限流）（`scheduler.py:497-512`）。拓扑序失败 ⇒ `plan topology error`（`:539` → `src/opensquilla/skills/meta/parser.py:306`）；空计划直接 `ok=True` 空文本；计划不得占用保留 step id（`:549-554`，`_PRIVATE_MACHINE_OUTPUT_KEYS` 每次运行前从 outputs 清掉 —— receipt proof 是**仅本进程**的，绝不能从持久化输出或工作区边车重建）；`substitute_only`（只作为别人的 `on_failure` 出现）不进初始 ready 集（`:705-713`），`failover_aliases` 把替代 step 输出**镜像**回原槽位让下游无感（`:729-737`）；`final_text` = 拓扑序最后一个**非替代** step 的输出（`:738-739`）。事件面 `MetaPreflightEvent :615`、`MetaRunAnnouncedEvent :645-660`（带每步 id/label/kind/depends_on，供 WebUI 预铺步骤条）、`MetaStepStateEvent :680`、`MetaRunCompletedEvent :687-698`。
- 缺参追问（clarify）在 `src/opensquilla/engine/steps/meta_resolution.py:919` 的 awaiting 分支：`peek_awaiting` → 超时 `mark_expired`（`:940-943`）→ 取消词 → LLM 抽取 `nl_extract`（`:981-1119`，意图 `FILL|PROCEED_NOW|CANCEL_ALL`）→ 确定性 `parse_clarify_reply` 兜底（`:1136-1151`）→ 连续 3 次解析失败 `mark_cancelled(reason="parse_failure_limit")`（`:1212`）→ 成功则 `writer.try_claim_resume(run_id, session_id)` **CAS 抢占**，抢不到打 `meta_clarify_race_lost`（`:1228-1236`）。
- 启动前依赖体检 `src/opensquilla/skills/meta/readiness.py:300 assess_meta_skill_readiness`，调用点含 `src/opensquilla/gateway/rpc_meta_runs.py:712`/`:987`、`src/opensquilla/gateway/rpc_commands.py:97`、`src/opensquilla/engine/agent.py:23509` 等；付费/带凭据步骤由宿主租借凭据：`src/opensquilla/skills/capability_runtime.py:438`/`:549`/`:566`/`:609`/`:1074`/`:1088`。

### 6.6 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| watcher 起不来 | 记 `skills.catalog_watcher_failed_using_polling` 后转轮询（`watcher.py:81`）；`start()` 失败绝不阻塞网关（`:56`） | 目录仍能靠 `refresh_if_changed` 更新 |
| 扫描期间目录在变 | 最多重扫 2 次；仍不稳定 ⇒ `OSError("skill sources changed during both catalog scans")` | 保留上一代快照，本轮技能集合不变 |
| 树在算 digest 时被改 | `_TreeChangedDuringHashError` 上抛，整次刷新原子失败 | 宁可整次不做，也不发布"半棵树"的目录 |
| verifier 拒绝新快照 | `kept_previous=True`，旧目录继续服务（`src/opensquilla/skills/loader.py:977` 第 6 步） | 坏技能包不会热替换掉好目录 |
| managed 层状态可疑 | `freeze_catalog_for_recovery` 只隔离该层（`src/opensquilla/skills/loader.py:399-406`） | 其余五层照常刷新 |
| 第三方技能声明 `always/triggers/entrypoint` | 编译期被清零（`manifest.py:521-552`） | **静默失效**（设计如此），要常驻必须走受信任层 |
| 技能缺二进制/env | `check_eligibility` 直接不合格（`src/opensquilla/skills/eligibility.py:96`），`EligibilityReport` 给 `install_hints`（`:186` 五类安装命令） | 技能从清单消失而非运行时报错 |
| meta 语义假阳性 | 只出 hint 段（`src/opensquilla/engine/steps/meta_resolution.py:1395`），**不强制 tool_choice** | 模型可自行拒绝；`_META_SKILL_EXPLANATION_RE` 进一步排除"只是问问" |
| 强制 tool_choice 后模型没调 meta_invoke | 下一回合仍在 sticky 窗口（TTL 1800 s / 3 次，`:81-83`）内重试 | 取消词或 awaiting 接管即淘汰 |
| DAG 某步失败 | 取消所有在飞兄弟 ⇒ 唯一 `MetaResult(ok=False)`；有 `on_failure` 替代则镜像输出继续 | 绝不出现"半条 DAG 成功"的模糊结果 |
| preflight 未确认 | `paused=True` + `MetaPreflightRequired`，run 行 `error="preflight_required"` | 只有带已消费 capability 的 replay 能免二次确认 |
| meta 运行记录半提交 | 启动时 `meta_run_writer.mark_orphans_failed(age_ms=…)` 扫（默认 3600 s，`src/opensquilla/gateway/config.py:2049`，调用 `src/opensquilla/gateway/boot.py:3812-3813`） | "unknown" 被显式判死而不是当成功 |

---

## §7 流程 7 · 产物创建 → 版本 → 回滚 → 分发

四个同名模块各管一段，先分清再看流程（这是读这套代码最容易走错门的地方）：

| 模块 | 职责 | 关键锚点 |
| --- | --- | --- |
| `src/opensquilla/artifacts.py`（2,716 行） | **内容寻址二进制仓库**（blob store） | `:1236 ArtifactStore(media_root)`、`:1248 publish_bytes`、`:1338 publish_file`、`:1364 publish_bundle`、`:1496 resolve_for_download`、`:1732 describe_preview_bundle`、`:1914 copy_session_artifacts`、`:2112 delete_session_artifacts`；预算 `:45 DEFAULT_ARTIFACT_MAX_BYTES` / `:46 DEFAULT_ARTIFACT_DISK_BUDGET_BYTES`；布局 `:33 ARTIFACT_SESSION_BUCKET="s"`、`:43 ARTIFACT_STORE_TOKEN_CHARS=12`（+ legacy 16 字符 `:44`，候选解析 `:2479`，首选 `:2492`） |
| `src/opensquilla/artifact_session/`（10 文件 / 11,235 行） | **文档版本账本**（revision / change-set / lease / audit） | `schema.py` 14 表、`src/opensquilla/artifact_session/repository.py:613`、`src/opensquilla/artifact_session/service.py:131` |
| `src/opensquilla/managed_artifacts.py`（480 行） | 安全解包原语 | `:16-18` 上限（100,000 members / 4 GiB / 100× 膨胀）、`:69 ManagedArtifactInstallLock`、`:128 _safe_archive_name`、`:171 _resolve_tar_link_target`、`:198 _validate_tar_members`、`:438 extract_managed_archive` |
| `src/opensquilla/runtime_packs/` + `src/opensquilla/skills/toolchains/manager.py` | 宿主运行时 / 技能自带二进制（**同构但不同状态根**） | `src/opensquilla/runtime_packs/catalog.py:20 ("python","node","gitBash")`、`src/opensquilla/runtime_packs/manager.py:1619 start_install`；`toolchains/manager.py:133 toolchains_root`、`:1611 _quarantine_package`、`:1950 rollback_component` |

### 7.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant UI as WebUI workbench / 模型
    participant TL as tools/builtin/{artifacts,document_editing,document_browser}.py
    participant CL as artifact_session/mutation_attempts.py（候选环）
    participant SV as artifact_session/service.py
    participant RP as artifact_session/repository.py
    participant ST as session/storage.py（同一写事务）
    participant AS as artifacts.py ArtifactStore（blob）
    participant PR as gateway/artifact_preview.py（预览租约）
    participant CD as gateway/channel_dispatch.py

    UI->>TL: document_inspect / document_read / document_locate
    TL->>CL: ensure_draft → stage_candidate（candidate_sha256 + verification_token）
    CL->>AS: publish_bytes(candidate) 内容寻址
    TL->>PR: register_preview(handle)（Desktop 走 IPC 租约）
    UI->>TL: document_apply / document_patch（带 range grant / anchor）
    TL->>CL: record_verification → commit(tool_use_id 幂等认领)
    CL->>SV: commit_change_set_atomically
    SV->>RP: _validate_writer_lease（fencing token）
    RP->>ST: 一个事务写 revision + change_set + audit
    ST-->>SV: applied_revision_id
    SV-->>CD: artifact 事件（交付给渠道 / 预览 retire）
    UI->>SV: revisions.restore / changes.revert（都是追加新 head）
```

### 7.2 版本账本的数据不变式

`src/opensquilla/artifact_session/schema.py`（522 行）14 张表，约束本身就是设计文档：

- `artifact_documents :7` —— `head_revision_id`、`generation >= 1`、`state_revision >= 1`、`writer_fencing_token >= 0`；
- `artifact_revisions :24` —— **不可变**，`UNIQUE(document_id, generation)`；
- `artifact_change_sets :48` —— `base_revision_id`、`turn_id`、`operations_json`、`candidate_artifact_id/sha256`、`validation_json`、`applied_revision_id`；
- `artifact_prompt_annotations :97` —— `status draft|sent|discarded`，正文 ≤ 16,384 B，`sent` 必须带 `sent_message_id/sent_turn_id/sent_order`；
- `artifact_mutation_attempts :130` —— 幂等键 `tool_use_id` + `proposal_sha256`（64 hex）；
- `artifact_writer_leases :188` / `artifact_edit_sessions :202` / `artifact_audit_events :223` / `document_source_bindings :324` / `document_import_attempts :344` / `document_publications :387` / `document_publish_attempts :408` / `artifact_anchors :78`。

**账本不开自己的库**：`src/opensquilla/artifact_session/repository.py:81 class _SessionStorageBinding(Protocol)` 要求宿主给出 `_write_transaction` / `read_transaction` / `connection_generation()`，`src/opensquilla/artifact_session/repository.py:644 from_session_storage` 绑定，初始化状态存 `WeakKeyDictionary`（`:108`）⇒ **产物提交与会话消息、回合回执在同一个 SQLite 写事务里**（会话 purge 亦共享：`src/opensquilla/artifact_session/lifecycle.py:38 purge_session_on_connection`）。这是"文档改了但消息没落库"这类撕裂不可能出现的根因，也是本仓最值得抄的一条结构性决定。

### 7.3 候选环与幂等尝试

`src/opensquilla/artifact_session/mutation_attempts.py`：

- `:74 CandidateLoopState`（`candidate_epoch`、`candidate_sha256`、`verification_token`、`preview_handle`、`discard_blocked_by_other_finish`）；`:88 ArtifactCandidateLoopController`：`:326 ensure_draft` → `:436 stage_candidate` → `:544 record_verification` / `:571 invalidate_verification` / `:585 mark_verification_failed` → `:690 commit` → `:925 reconcile` → `:1088 discard` / `:1132 discard_without_candidate` → `:1162 reject` → `:1167 finish`。`:199` 的 `discard_blocked_by_other_finish` 与 `:349`（"not leave an orphan draft when its turn starts stale"）、`:1071`（"orphan cleanup is journaled"）三处注释合起来说明：**同一文档上并发的两个回合，谁都不能偷偷清掉对方的候选**。
- `:1201 ArtifactMutationAttemptController` 是幂等层：`:1225 owns_commit(tool_use_id)`、`:1233 _claim_commit(tool_use_id, proposal_sha256)`、`:1242 is_replay_conflict`、`:1247 replay_conflict_attempt`、`:1258 replay_commit`、`:1338 reject_proposal`、`:1351 reserve_commit`、`:1436 reconcile`、`:1473 mark_failed`、`:1488 mark_applied`、`:1502 mark_ambiguous`、`:1519 mark_active_ambiguous`。⇒ **`ambiguous`（不知道成没成）是一等状态**，由恢复流程判定而非当场猜（`:27 ArtifactMutationCleanupAmbiguousError`、`:57 MutationAttemptReservation`、`:65 MutationIntentObservation`）。
- 服务/仓储两半：`src/opensquilla/artifact_session/service.py:698 commit_revision`、`:1070 commit_draft_change_set_atomically`、`:1134 commit_change_set_atomically`、`:1282 reconcile_mutation_attempt`、`:934 reject_change_set`、`:949 reject_draft_change_set_and_cleanup`、`:977 reject_candidate_draft_and_fail_attempt_for_recovery`（docstring `:986` "Atomically close a restart-orphaned candidate and mutation receipt."）、`:1560 discard_prompt_annotation`；`src/opensquilla/artifact_session/repository.py:2386 commit_revision`、`:2267 commit_revision_on_conn`、`:2417 _copy_revision_as_new_head`、`:3798 commit_change_set_atomically`、`:2507 acquire_writer_lease`、`:2244 _validate_writer_lease`。

### 7.4 回滚是"追加"不是"删除"

`src/opensquilla/artifact_session/repository.py:2451 restore_revision`（把旧内容作为**新 head**）与 `src/opensquilla/artifact_session/repository.py:2479 revert_revision`（保留历史）都只追加；`generation` 单调、`UNIQUE(document_id, generation)` 让任何"回退到第 N 版"变成"生成第 M 版，内容等于第 N 版"。写冲突由 **fencing token** 挡：`artifact_writer_leases` + `_validate_writer_lease`（`src/opensquilla/artifact_session/repository.py:2244`），僵尸写入者不可能盖掉新 head。错误族：`src/opensquilla/artifact_session/errors.py:6 ArtifactSessionError` / `:10 NotFound` / `:14 Conflict` / `:18 Validation` / `:22 WriterLeaseConflictError` / `:26 WriterLeaseExpiredError`。

### 7.5 工具面与"编辑必须先看"的引导

`src/opensquilla/tools/builtin/document_editing.py`：`document_inspect :230`、`document_read :380`、`document_locate :529`、`document_apply :719`、`document_patch :931`；语义定位 `src/opensquilla/artifact_session/html_anchors.py`（`:95 _SourceTreeParser(HTMLParser)` 建源码树、`:925 HtmlAnchorResolution`、`:197 HtmlAnchorChangedError(ValueError)` ⇒ **anchor 过期就报错，绝不"就近改一个"），授权粒度 `src/opensquilla/tools/builtin/artifact_range_grants.py:35 RangeGrantContext`。
`src/opensquilla/tools/builtin/artifact_editing.py` 用返回体里的 `nextAction` 做**状态机导航**：`:479 _stage_prepared_document_mutation` 内部 `:526`/`:622` 指向 `document_browser_inspect`，预览登记 `:677`→`:685`/`:695-698 register_preview`，退场 `:716-718 retire_preview`，绑定 `:722-732 bind(preview_handle)`，需丢弃时 `:752`/`:766`/`:791` 指向 `document_finish_discard`；强约束助手 `_require_single_file_html :806`、`_candidate_epoch :965`、`_range_binding :980`、`_validate_grant_replacement :1686`、`_assert_source_preserving_splice :1811`（**拼接必须保源**）、`_validate_ooxml_envelope :1855`、`_validate_patches :1948`、`_commit_prepared_document_mutation :2837`。
浏览器面 `src/opensquilla/tools/builtin/document_browser.py`：`document_browser_inspect :401`、`document_browser_act :640`、`_screenshot :732`、`_reload :790`、`document_finish :848`，身份绑定 `_bound_sha256 :198` / `_bound_scope_id :215` / `_assert_candidate_preview_identity :228`，事件重放 `_replay_source_patched_event :291`，失效 `_invalidate_candidate_verification :348`、预览退场 `_retire_candidate_preview :363`、收尾健康检查 `_final_browser_health_check :548`。
发布口 `src/opensquilla/tools/builtin/artifacts.py:357 publish_artifact`（`:401` 为 def），发布前双闸 `_checkpoint_final_plan_step_for_publish :269` 与 `_require_plan_run_ready_for_publish :306`。
交付前校验 `src/opensquilla/artifact_validation.py:225 validate_artifact_for_delivery`、`:275 validate_pptx_bytes`（上限 `:36-40`：200 MB 解包 / 16 MB core xml / 10k members / 32 MB central dir）。

### 7.6 预览租约（跨 Python 与 Electron）

Python 侧 `src/opensquilla/gateway/artifact_preview.py`（`:42`/`:43`/`:44`/`:45` 常量、`:119`、`:684`、`:1031`、`:1207`、`:1215`）；Electron 侧 `desktop/electron/src/artifact-preview-lease-broker.ts:99-105` + IPC 注册 `desktop/electron/src/main.ts:11135-11151`；桥协议 `desktop/electron/src/desktop-artifact-bridge-contract.ts:8-19`/`:21-32`/`:61-69`/`:71-85`（**所有能力位当前都是 false**）+ Python 消费端 `src/opensquilla/gateway/desktop_artifact_bridge.py:389`/`:1202`/`:1283`/`:1305`/`:1332`；中间件对 candidate-preview 路径的放行是白名单式的（`src/opensquilla/gateway/middleware.py:49`、`:53-83`）。

### 7.7 RPC 面（定制者真正要接的东西）

`src/opensquilla/gateway/rpc_artifact_editing.py`：`artifacts.edit.capabilities :1357`、`artifacts.documents.open :1382`、`documents.list :1435`、`documents.get :1451`、`documents.rename :1466`、`documents.close :1503`、`documents.editSessions.start :1545` / `.heartbeat :1584` / `.close :1619`、`artifacts.revisions.list :1653`、`revisions.restore :1672`、`changes.list :1746`、`changes.get :1765`、`changes.revert :1787`、`prompt_annotations.list :2054` / `.create :2108` / `.focus :2219` / `.update :2351` / `.discard :2392`、`artifacts.source.read :2506`、`artifacts.source.patch :2729`；`rpc_artifacts.py:104 artifacts.list` / `:139 artifacts.get`；`rpc_workbench_resources.py:1791 workbench.resources.list` / `:1840 .get` / `:1978 artifacts.mutations.resolve(write)` / `:2101 workbench.resources.open(write)` / `:2236 workbench.previews.create(read)` / `:2265 documents.import(write)` / `:2273 documents.publish(write)`。方法名前缀归类在 `src/opensquilla/gateway/rpc/registry.py:62-67 _ARTIFACT_PRODUCT_METHOD_PREFIXES`。

### 7.8 分发到渠道

`src/opensquilla/gateway/channel_dispatch.py`：导入 `artifact_payload`（`:31`）与 `src/opensquilla/channels/artifact_delivery` 的一组函数（`:45-61`：`artifact_delivery_key`、`artifact_fallback_lines`、`deliver_artifacts_as_channel_files`、`strip_artifact_markers_from_channel_text`、`strip_delivered_artifact_image_references`）；正文里的产物标记先被抹掉（`:153`）；中继态 `_artifacts :2287`、`delivered_artifact_keys :2288`、`attempted_artifact_keys :2289`、`_attempted_artifact_ids :2290`；捕获 `:2431-2433`；**attempt 先记后发**（`attempted_artifact() :2494-2499`）；发不出去的走 fallback 文本行（`:2505-2522`、`:2614`）；账本收尾 `:2589-2614`；非 relay 路径同款 `:4195-4201`、`:4290-4302`、`:4437-4443`、`:4548-4550`、`:4613-4618`；终消息去重 `:3973-3986`、`:4021-4055`、`:4069`；JSON 正文里带 `artifacts` 列表时逐条转 payload（`_split_assistant_artifact_content :4086-4105`）。

### 7.9 ⚠ 外部工具（MCP）在这条链上是**没有沙箱守卫**的

产物链本身跑在宿主里，但**任何走 MCP bridge 的工具**（例如"从外部服务取一份文件再 publish"）会绕过沙箱强制：`ToolSpec.sandbox` 默认 `SandboxToolDescriptor.custom(kind="")`（`src/opensquilla/tools/types.py:431-433`），`custom()` 的 `enforce` 默认 **False**（`src/opensquilla/sandbox/operation_runtime.py:255`、`:260-261`），而 `src/opensquilla/mcp/discovery.py:85-90` 构造 spec 时**不传 `sandbox=`** ⇒ `src/opensquilla/tools/dispatch.py:3082-3100` 的 `if sandbox_descriptor.enforce:` 与 `src/opensquilla/sandbox/operation_runtime.py:702-703` 的 `if not descriptor.enforce: return guard` 双双短路。唯一兜底是 `plan_access` 默认 `PlanAccess.DENY`（`src/opensquilla/tools/types.py:437-439`，注释自陈 "Fail closed for newly registered built-ins, plugins, and MCP bridges"）。**定制建议**：给 MCP 发现路径补一个显式 descriptor（哪怕 `enforce=False` 也要写出来），让"未声明"与"已声明为不强制"在代码上可区分。

### 7.10 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| anchor 已过期（文档被改） | `HtmlAnchorChangedError`（`src/opensquilla/artifact_session/html_anchors.py:197`） | 拒绝改动并要求重新 inspect；**不"就近改一个"** |
| writer lease 被抢 | `WriterLeaseConflictError` / `WriterLeaseExpiredError`（`src/opensquilla/artifact_session/errors.py:22`/`:26`） | fencing token 使僵尸写入者不可能覆盖新 head |
| 同一 `tool_use_id` 重放且载荷不同 | `is_replay_conflict` / `replay_conflict_attempt`（`src/opensquilla/artifact_session/mutation_attempts.py:1242`/`:1247`） | 明确报冲突，不静默二次应用 |
| 提交过程中崩溃 | attempt 停在 `ambiguous`（`:1502`/`:1519`），启动时 `reconcile_pending_artifact_mutations` 判定（`src/opensquilla/gateway/artifact_mutation_recovery.py:455`；内部 `_verify_candidate_bucket` / `_delete_journaled_candidate` / `_reject_candidate_draft_with_retry` / `_mark_ambiguous`，`:287`） | 孤儿草稿由 `reject_orphaned_artifact_drafts`（`:478`）清理 |
| 预览句柄失效 | `retire_preview` / `_invalidate_candidate_verification`（`src/opensquilla/tools/builtin/artifact_editing.py:716-718`；`src/opensquilla/tools/builtin/document_browser.py:348`） | `nextAction` 把模型导回 `document_browser_inspect`，而不是让它盲改 |
| 校验不过 | `validate_artifact_for_delivery`（`artifact_validation.py:225`）拒绝；OOXML/解包上限（`:36-40`、`managed_artifacts.py:16-18`） | 产物不进交付，避免 zip-bomb / 恶意 OOXML |
| 渠道交付失败 | 记 attempted ⇒ 回退 fallback 文本行（`src/opensquilla/gateway/channel_dispatch.py:2494-2522`、`:2614`） | **不会重复发**（delivered/attempted 双键集），也不会静默丢 |
| MCP 外部工具想写文件 | 沙箱守卫被 `enforce=False` 短路（§7.9） | 只剩 `plan_access=DENY` 兜底 ⇒ 这是当前真实敞口 |

---

## §8 流程 8 · 模型路由决策与成本结算

> 本流程的一切"精度/命中率/节省"结论都受 §9 约束：本克隆权重是 LFS 指针 ⇒ **实际跑的是启发式**。

### 8.1 主时序

```mermaid
sequenceDiagram
    autonumber
    participant PL as engine/pipeline（Step 2）
    participant SR as engine/steps/squilla_router.py
    participant IC as squilla_router V4 InferenceCore
    participant CT as squilla_router/controller.py
    participant PE as engine/routing/policy.py
    participant CF as gateway/config.py
    participant ST as persistence/router_decision_writer.py
    participant LG as session/usage_ledger.py
    participant CR as session/cost_rollup.py
    participant PR as src/opensquilla/engine/pricing.py

    PL->>SR: apply_squilla_router(ctx)
    SR->>SR: 前置闸（image / 空文本 / artifact / 大上下文）
    SR->>SR: 同会话历史（≤5 条 / 1800 s）
    SR->>IC: classify(features_390, raw_bge_1536)
    IC-->>SR: logits → α 融合 → postprocess 六段 → class R
    SR->>CT: R → tier(c0..c3) + T 思考档 + P 提示档
    SR->>PE: RoutingPolicyEngine.run（七段，budget 最后）
    PE->>CR: 读会话累计花费（只读）
    PE-->>SR: 最终 tier（可能被降级）
    SR->>SR: 容量复核 + provider 错配否决
    SR->>ST: stage_router_decision（fail-open 写库/写日志）
    Note over LG: 回合中：每次 provider 调用先落 started 行再发请求
    LG->>CR: 计费事件（billed / estimated）
    CR-->>PE: 下一回合预算门的输入
```

### 8.2 路由链的关键设计（逐跳）

1. **入口与前置闸**：Step 2 `src/opensquilla/engine/steps/squilla_router.py:1797 apply_squilla_router`（模块首行 `:1` 自称 "Step 2: Squilla router …"）。图片轮直接旁路分类（`:1918-2016`，强制 image 档、`conf=1.0`、`source=image_route`，且互斥于 ensemble）；空文本 / 带 artifact / 大上下文走**确定性地板**（`source=artifact_floor|large_context_attachment_route`）。
2. **两段式历史**：`RoutingHistoryStore` 每会话最多 5 条、TTL 1800 s，用于 anti-downgrade / complaint 判断，不参与特征（避免特征漂移）。
3. **V4 推理核**（带权重时的真实路径）：`features_390` = hc 51 + tfidf/SVD 102 + ctx 10 + hist 16 + bge-PCA 192 + asst_hc 12 + cont 2 + reasoning 5（入口 `src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/features.py:45-52`，维度不符直接 `feature dim mismatch: expected 390`）；主头 LightGBM（`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py:113`）、辅头 MLP-on-BGE（`:141-145`），按类 α 融合 `[0.5, 0.05, 0.5, 0.85]`（`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/ensemble.py:1-31`），温度 0.8092449307441711；postprocess 六段 `margin_upgrade → aux_downgrade → r1_rescue → under_routing_safety → flags → context/sticky`，阈值全在 `router.runtime.yaml`（5,078 字节，加载 `src/opensquilla/squilla_router/v4_phase3.py:116-130`），`feature_schema_version` 是 6 个特征文件的 `sha256[:16]`（`src/opensquilla/squilla_router/v4_phase3.py:190-212`）⇒ 特征与权重错配会被立刻识破。
4. **T/P 解耦**：分类器只管选模型；思考档与提示档在 `src/opensquilla/squilla_router/controller.py`（纯函数，反向依赖仅 `router_tiers.TEXT_TIERS` `:10-12`）：T0-T3→thinking `{None,low,medium,high}`（`:28-33`）、P0-P2 提示注入（`:35-40`）。档位真值表 `src/opensquilla/router_tiers.py:12 TEXT_TIERS=('c0','c1','c2','c3')`、`:13 DEFAULT_TEXT_TIER='c1'`、`:15 IMAGE_TIER='image_model'`、`:148-153` 遗留 `t0..t3`、`:155-160` R→c。
5. **策略引擎七段**（`src/opensquilla/engine/routing/policy.py:981 run`）：`confidence_gate`（阈值 0.5，`src/opensquilla/gateway/config.py:1274`）→ `complaint_upgrade`（`:1281-1283`）→ `anti_downgrade`（KV cache 保护，`:1279-1280`，窗口 600 s）→ `capability_gate` → `bind` → `floor/artifact` → **`budget_gate` 永远最后**（`:653-723`）。理由写在 t3 §5：省下的钱只可能来自档位，档位必须已被能力/置信度认可；预算门放在最前会让"便宜但不会做"的模型赢得回合。
6. **容量复核在策略之后**：`_capacity_safe_tier :1156` + provider 错配否决 `:1650`（默认只警告仍跑，`tier_provider_mismatch="route"`，`src/opensquilla/gateway/config.py:1271`，改 `"veto"` 才重绑）。
7. **决策落库**：`src/opensquilla/engine/steps/router_decision_record.py:215 stage_router_decision` → `src/opensquilla/persistence/router_decision_writer.py`（表列 `:55-81`；**fail-open 是刻意的**，docstring `:1-25` "can never fail a turn"）。运行日志侧 `src/opensquilla/observability/decision_log.py`（SCHEMA_VERSION=16 `:27`；只存哈希不存 prompt 原文 `:1-15`；`RoutingSource` 闭集 `:41-49`；读侧前向兼容 `:312-372`）。

### 8.3 成本结算链（路由的门禁）

| 环节 | 位置 | 不变式 |
| --- | --- | --- |
| 计费前提 | `src/opensquilla/provider/deployment.py:100` 唯一 resolver | 路由档位与 ensemble **共用同一份凭据/端点解析**，docstring 原文 "credentials must not drift between the two execution paths" |
| 用量收据 | `src/opensquilla/provider/anthropic.py:266-269` | 4 桶：`input` 是 `base + cache_read + cache_creation` 之**和**（OpenAI 系 usage 里 input 不含 cache 部分）⇒ 缓存感知估价必须用减法 |
| 估价 | `src/opensquilla/engine/pricing.py:143-173` | `cache_aware` 与 `cache_blind`（缺缓存价时保守计价）两模式；促销价按 `list_price` 反折扣（`:233-244`）；`KEYLESS_PROVIDERS` 价格 0（`:723`） |
| 会话累计 | `src/opensquilla/session/cost_rollup.py:56-79` | 三源（provider_billed / estimated / unavailable）合并，UI 必须标注来源 |
| 路由只读 | `engine/steps/squilla_router.py:1444-1476 _session_accumulated_spend` | 只读，优先级 `billed > total > estimated`，**与 UI 同源** ⇒ 预算门不可能和用户看到的数字不一致 |
| 下回合估价 | 同文件 `:1479-1493` | 只算**边际 input**（`material_tokens/1e6 × price(routed).input_per_m`）；不可估价 ⇒ `None` ⇒ **预算门挂空**（宁可不控，不可误杀）；免费/本地 ⇒ 0.0 |
| 账本恒等式 | `src/opensquilla/session/usage_ledger.py:309-312` + `migrations/V021:57/:82/:134` | `cost_nanos == billed_cost_nanos + estimated_cost_nanos`，DB 层 CHECK 强制；`usd_to_nanos` Decimal×1e9 ROUND_HALF_UP（`:27`） |
| 先记账后发请求 | `src/opensquilla/gateway/usage_ledger_runtime.py:1-8`；`src/opensquilla/engine/usage_accounting.py:268-299` | `started` 行未提交 ⇒ 请求不发；竞态取消 ⇒ `mark_unknown('cancelled_before_provider_request')` |
| 不泄漏第三方文案 | `src/opensquilla/usage_reasons.py:12-77` | 未知消费原因折叠成 12 个码，绝不持久化原始 error 文案 |

`estimated_output_savings_pct = 0.03`（`src/opensquilla/gateway/config.py:1304`）只用于**聚合展示**（P0 时把 output 复原成基线 `/(1-0.03)`，src/opensquilla/engine/runtime.py:836-858），融合回合记 0（`:877-882`）；路由阶段报告的 `savings_pct` 只是 input 单价比（`:779-800`）。⇒ **别把这些数字当财务账**，真正的财务账在 usage ledger。

### 8.4 降级矩阵（两级）

**A. 策略装配**（`engine/steps/squilla_router.py:612-675 _get_strategy`）：learned bundle → base bundle（自动回滚）→ heuristic（`src/opensquilla/engine/routing/heuristic.py:120-130`：≥12k 字符或 ≥3 段围栏→c3@0.60；含 ``` 或 ≥2500 字符或带附件→c2@0.60；≤240→c0@0.55；≤1200→c1@0.55；**1200–2500 故意给 0.40 低于门限**，让 `default_tier` 决定，设计说明 `:32-49`）→ unavailable（`:443-474`：c1、conf 0.0、source `v4_unavailable`，T1/P1）。ML 依赖是**懒加载**的（`src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py:106-108` 提示 `pip install opensquilla[recommended]`），失败 ⇒ `_available=False`（`src/opensquilla/squilla_router/v4_phase3.py:90-102`）。

**B. 每回合**：分类异常/超时 ⇒ fail-open；未知 tier ⇒ `default_tier` + one-hot 峰值 0.85（`controller.py:14-24`），且 `v4_unavailable/default` 来源的 P0 被强制回 P1（`:2309-2314`）；**大上下文 fail-CLOSED**（`_block_large_context_route :1134-1153`，`routing_applied=False`，t3 特别指出这条是唯一故意穿透 fail-open 的）；附件解析后二次容量检查只升不降（`finalize_squilla_router_capacity :1226-1361`）；图片轮无 image 档 ⇒ 元数据 `image_input_mode=rejected`；artifact 无对应档 ⇒ 抛 `ArtifactRoutingUnavailableError`（`src/opensquilla/engine/routing/artifact_policy.py:17-30`）；校准文件损坏 ⇒ 恒等状态；融合缺前置 ⇒ 退回单模型（`src/opensquilla/engine/runtime.py:9750-9771` 静态 B5 无凭据、`:9684-9715` 动态，skip 原因入元数据）。

**离线自学习**（可选闭环，默认关）：`src/opensquilla/engine/runtime.py:10628-10663 build_train_sample` ⇒ `squilla_router/self_learning/src/opensquilla/squilla_router/self_learning/capture.py:21-29`（要求 `_train_features` 存在且来源 ∉ `{image_route, hold, manual_hold}`）；特征向量在 `src/opensquilla/engine/steps/squilla_router.py:2275-2280` 被**弹出**，绝不进决策日志与历史；JSONL float16-base64 约 0.78 KB/样本（`src/opensquilla/squilla_router/self_learning/schema.py:24-42`）写到 `<home>/router/data/<agent>/samples-YYYYMMDD.jsonl`（`src/opensquilla/squilla_router/self_learning/store.py:5-11`），总开关 `OPENSQUILLA_ROUTER_SELFLEARN_DISABLED`（`src/opensquilla/squilla_router/self_learning/store.py:31`）；触发在 dream 之后（`src/opensquilla/gateway/boot.py:4921-4960` → `orchestrator.maybe_run_update_router`）；门限 `src/opensquilla/squilla_router/self_learning/gates.py:64-116`（idle ≥2 h、冷却 ≥72 h、样本 ≥200×2^失败次数、类别 ≥2）；训练在子进程 900 s nice(10)，**只重训主 LightGBM 头**（`init_model=base`，lr 0.05 / leaves 31 / rounds 60，`src/opensquilla/squilla_router/self_learning/train.py:73-83`），MLP 与投影复用、未变文件符号链接（Windows 退化为复制，`src/opensquilla/squilla_router/self_learning/train.py:163-190`）。⚠ `src/opensquilla/gateway/boot.py:420-425` 的告警值得记住：开 self-learning 但没开 dream ⇒ 样本只攒不训。

### 8.5 这一步失败会怎样

| 失败点 | 表现 | 兜底 |
| --- | --- | --- |
| 权重是 LFS 指针（本克隆） | 深校验/preload 失败，日志 `gateway.squilla_router_preload_unavailable` | 每轮走启发式（§9） |
| ML 依赖没装 | `_available=False`，一次性 warn | 同上级：heuristic / unavailable |
| 分类超时（预算 5 s，`src/opensquilla/gateway/config.py:1278`） | fail-open 到 `default_tier` | **但**大上下文分支 fail-closed |
| 估不到价 | 预算门挂空、只 warn | 显式设计：宁可放弃控制，不可误杀正常流量 |
| provider 与档位不匹配 | 默认仍跑 + 元数据 `router_tier_provider_mismatch` | 可切 `"veto"` 重绑（`src/opensquilla/gateway/config.py:1271`） |
| 决策写库失败 | 只 warn（"can never fail a turn"） | 回合不受影响；**代价**：这条回路的可观测性缺口不可告警，需自查日志 |
| 账本不可用 | 请求**不发**（`UsageAccountingUnavailableError`） | 账本一致性优先于可用性 |
| fallback 换模型后 | `src/opensquilla/engine/runtime.py:2340-2383` 回写 executed_provider/model + `router_fallback_hops`，并把节省展示清零 | 防止"用贵模型跑出结果、按便宜模型记账" |

---

## §9 全局前置声明：本克隆未拉取 LFS 权重

本工作区是 `git init` + `fetch` 建立的本地仓库，**没有执行过 `git lfs pull`**。实测（`_tools/lfs_check.mjs` → `_tools/lfs_check.txt`）：`src/opensquilla/squilla_router/models/v4.2_phase3_inference/` 下 36 个文件中恰好 **9 个是 127–133 字节的 Git-LFS 指针**，其余 27 个是真实文件（16 个 `runtime_src/*.py`、`router.runtime.yaml` 5,078 B、`tokenizer.json` 439,125 B、`vocab.txt` 109,540 B、两个 manifest、`PROVENANCE.md`）。九个指针分别是：

| 指针文件 | 本仓库字节 | manifest 期望字节 | 加载点 |
| --- | --- | --- | --- |
| `.../lgbm_main.bin` | 133 | 39,684,725 | `src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py:113` |
| `.../lgbm_aux.bin` | 132 | 3,481,929 | 同上 `:114-116` |
| `.../bge_onnx/model.onnx` | 133 | 23,902,398 | `src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/bge_onnx.py:25-44` |
| `.../mlp/model.onnx` | 132 | 2,367,544 | `src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/artifacts.py:141-145` |
| `.../mlp/scaler.joblib` | 130 | 37,447 | 同上（features 组） |
| `.../features/tfidf.pkl` / `svd.pkl` / `bge_pca.joblib` / `config.pkl` | 127–132 | 344,158 / 8,003,143 / 135,059 / — | `src/opensquilla/squilla_router/models/v4.2_phase3_inference/runtime_src/src/router/inference/features.py:24-30`、`:122-139` |

对流程的实际后果（逐条回源确认）：

1. **启动不会被挡住**。浅校验 `validate_squilla_router_runtime`（`src/opensquilla/gateway/boot.py:2774-2797`）只检查 `required = ("runtime_src", "router.runtime.yaml")` 是否存在（`src/opensquilla/gateway/boot.py:2785-2786`），这两项在本克隆里都是真文件 ⇒ 通过并记 `build_services.squilla_router_bundle_ready`（`src/opensquilla/gateway/boot.py:2797`）。
2. **深校验会判定 bundle 不完整**。`validate_squilla_router_runtime_deep`（`src/opensquilla/gateway/boot.py:2800-2816`）真正加载一次 ML runtime，指针被 `src/opensquilla/squilla_router/v4_phase3.py:140-176` 的 `version https://git-lfs.github.com/spec/v1` 前缀检测与 `size_bytes` 比对识破，抛 `incomplete V4 router artifact bundle`。
3. **preload 是后台任务，失败只降级不阻塞**。`preload_squilla_router_runtime`（`src/opensquilla/gateway/boot.py:2825-2839`）经 `asyncio.to_thread`（`src/opensquilla/gateway/boot.py:2833`）执行，仅当 `require_router_runtime` 为真才抛（`src/opensquilla/gateway/boot.py:2837-2838`）。注意该开关**默认 True**（`src/opensquilla/gateway/config.py:1284`），因此本克隆在 router `enabled=True` 时 preload 会失败并记 `gateway.squilla_router_preload_unavailable`，但 gateway 主启动流程不受影响（preload 不串在启动关键路径上）。
4. **每轮必然走启发式**。逐轮降级链 learned bundle → base bundle → heuristic → unavailable 见 `src/opensquilla/engine/steps/squilla_router.py:612-675`（`_get_strategy`），启发式五档规则 `src/opensquilla/engine/routing/heuristic.py:120-130`，最终兜底 `src/opensquilla/engine/steps/squilla_router.py:443-474`（tier=c1、conf 0.0、source `v4_unavailable`）。

⇒ **本文所有关于「路由精度 / 分流是否命中 / 节省比例」的表述，在本克隆上都是启发式口径，不代表上游带权重时的真实表现。** 这是 t3、t5 各自提过、但必须在跨模块流程层面钉住的前提。

---

## 附录 A · 现存可插入点清单（收口 `analysis/00-repo-map.md` §10-Q6）

统计口径：`_tools/seams.mjs` 全仓扫 `src/opensquilla` 得 **123 个 `Protocol/ABC` 声明**，并统计每个名字的**全仓引用次数 refs** 与**引用它的模块数 fanin**（refs 是"除定义处之外还有多少人点名它"）。refs=0 意味着这个抽象只是自我声明，没有任何东西依赖它。输出：`_tools/seams.txt`（226 行）。

### A.1 八个注册面（新增能力时真正要动的地方）

| # | 注册面 | 锚点 | 加一个东西要写几行 | 门禁/约束 |
| --- | --- | --- | --- | --- |
| 1 | 服务装配 `build_services` | `src/opensquilla/gateway/boot.py:2912`（签名）、`ServiceContainer` `:661-720`、`build_turn_runner_from_services` `:4001` | 加字段 + 加构造 | ⚠ docstring `:664-670` 明写 build_services **会改模块级状态**（memory_tools/skill_tools/admin/search.providers），**同进程禁止调两次** |
| 2 | pipeline step 注册表 | `src/opensquilla/engine/runtime.py:9346-9375`（列表字面量 + `insert(-4, …)` `:9373`）→ `src/opensquilla/engine/pipeline.py:64 run_pipeline` | 写一个 `async def step(ctx)` + 加进列表 | ⚠ 位置耦合：`insert(-4)` 假设尾部固定 4 个 step；`src/opensquilla/engine/steps/resolve_model.py:1`/`src/opensquilla/engine/steps/squilla_router.py:1`/`src/opensquilla/engine/steps/prompt_cache.py:1` 的文件头注释里写死了 "Step N"（注释与真实位置已经脱钩） |
| 3 | provider registry | `src/opensquilla/provider/registry.py:68-112 ProviderSpec`（frozen dataclass）、`_spec(...)` 行 `:184-651`（约 44 家）、工厂 `:268-363`、运行时协议 `src/opensquilla/provider/protocol.py:344 LLMProvider`（refs 59 / fanin 14）、插件位 `src/opensquilla/provider/protocol.py:386-435 ProviderPlugin` | 协议已存在 ⇒ **一行 `_spec(...)`**；新协议 ⇒ 工厂 + backend 字面量 + `src/opensquilla/provider/failures.py:237-331` 家族表一行 | 失败动作全靠表驱动（`src/opensquilla/provider/failures.py:438 decide_recovery_action`），加一行即得重试/降级语义 |
| 4 | tool registry + policy chain | `src/opensquilla/tools/registry.py:592 @tool`、`:60 register`、`:498 _default_registry`、模型可见面唯一出口 `:377 to_tool_definitions`；策略链 `src/opensquilla/tools/policy/chain.py:32`（8 段，`tools/policy/types.py:80 PolicyCheck` refs 12）；可见性 `tools/visibility.py:277/:346` | 一个 `@tool` 装饰的函数 | ⚠ `plan_access` 默认 **DENY**、`sandbox` 默认 `custom(kind="")` ⇒ `enforce=False`（§4.4 敞口的根因）；新工具若不显式给 `sandbox=`，等于不自卫 |
| 5 | scheduler handler 表 | `src/opensquilla/scheduler/engine.py:100 register_handler` / `:104 @handler(key)` 装饰器 → `src/opensquilla/scheduler/timer.py:64`；现网 5 个 key 在 `src/opensquilla/gateway/boot.py:5036-5040` | 一个 `async def h(job) -> HandlerResult` + 注册一行 | 交付失败必须 `raise`（`src/opensquilla/scheduler/handlers.py:433-437`）才会进退避；只返回 `HandlerResult(success=True)` 会被判成功 |
| 6 | channel 适配器 | `src/opensquilla/channels/registry.py:163-242 _discover_builtin`、`:139-153 discover_plugins`（entry-point group `opensquilla.channels`）、`:118-136 discover_all`（lru_cache）、`:22-33 _COMMON_ENTRY_FIELDS` / `:34 _INTERNAL` / `:39 _HIDDEN` / `:40-49 _MARKDOWN_RENDER_HINTS`；契约 `src/opensquilla/channels/types.py:149 Channel(Protocol)`（**refs 131 / fanin 56，全仓最健康的扩展面**）；能力真值 `src/opensquilla/channels/contract.py:301 capability_profile` + `:346 capability_tags` | 一个实现 `receive/enqueue/send/start/stop` 的类 + 一行注册 | ⚠ 旧 `ChannelCapabilities`（`src/opensquilla/channels/contract.py:176`）与 `CHANNEL_REGISTRATION`（`src/opensquilla/channels/registry.py:165`）**全仓 0 使用** ⇒ 照抄旧字段会静默无效；流式策略只在 `src/opensquilla/channels/stream_policy.py:23-29` 三档里选 |
| 7 | migration 追加位 | `migrations/VNNN__*.py`（当前 V001–V040，**顺序由 `__depends__` 决定，不是文件名**）+ `src/opensquilla/persistence/migrator.py`；调用点 `src/opensquilla/gateway/boot.py:3056-3083` | 一个带 `__depends__` 的模块 | ⚠ 迁移器有 9 条防御（`analysis/60-platform-ops.md` §1.8）；**降版本直接拒绝启动**（`src/opensquilla/persistence/migrator.py:79-87 SchemaAheadError` + `:541-578`）⇒ 灰度回滚前先想清楚 |
| 8 | RPC 方法注册面 | `src/opensquilla/gateway/rpc/registry.py:276 def register(self, name, handler, scope)`、`@_d.method(...)` 共 298 处、权限表 `src/opensquilla/gateway/scopes.py:109-471 METHOD_SCOPES`、访客策略 `gateway/guest_rpc_policy.py:16/:147/:157` | handler + 一行 scope 登记 | ✅ **导入期 fail-fast**：`validate_classification`（`src/opensquilla/gateway/rpc/registry.py:600-649`）在全部 `rpc_*.py` 载入后审计并**锁表**，迟到 import 无法扩面（防"运行中偷偷长出新方法面"）；产物类前缀白名单 `:62-67` |

### A.2 四个巨石到底有没有 seam（Q6 逐个回答）

| 巨石 | 结论 | 证据 |
| --- | --- | --- |
| `src/opensquilla/engine/agent.py`（25,051） | **外围可插入 / 内部需先切分** | 外围已被切成 8 个 stage，`engine/turn_runner` 共 **32 个 Port/Protocol 且没有一个 refs≤2**（例：`src/opensquilla/engine/turn_runner/agent_bootstrap_stage.py:528 AgentConfigBuilderPort`、`:599 AgentFactoryPort`、`src/opensquilla/engine/turn_runner/stream_consumer_stage.py:141 AgentRunPort`、`:162 CompactionPersistPort`、`src/opensquilla/engine/turn_runner/turn_finalizer_stage.py:185 TranscriptAppendPort`）⇒ 想换 Agent 实现，走 `AgentFactoryPort` 即可；但 `Agent` 类**内部**是单一状态机，只有两个真插入点：provider 一跳 `src/opensquilla/engine/agent.py:9224`（`getattr(self.provider, "chat")`）与工具一跳 `:23199 result = await self.tool_handler(tc)` |
| `src/opensquilla/session/storage.py`（15,265） | **门面可用 / 抽象未接线** | 写入口只有三个且都在 `manager.py`：`append_message :2113`、`compact_with_result :2674`、`persist_compaction_result :3075`（含 preimage CAS `:3100` 与提交屏障 `:171`）⇒ 定制只要走这三个门。但为解耦而设的 `gateway/session_services.py:14 SessionStorageProvider` / `:19 SessionEpochCache` / `:25 SessionLockProvider` **refs=0**（死协议面，见 A.3）；真正接线的替换点是 `engine/runtime.py:4546 session_lock_provider`（网关注入自己的锁注册表，注释 `:4517`/`:4526`） |
| `src/opensquilla/gateway/rpc_sessions.py`（12,564） | **加方法容易 / 改现存方法要先切** | 注册面（A.1 第 8 行）让新增方法零风险；但该文件塞了 39 个方法，且**同一方法两种执行语义**（prepared/direct `:6381` vs queued `:6773`，t5 R2），`tool_context` 配方还是 `src/opensquilla/gateway/boot.py:1368-1378` 的第二副本 `:5403-5413` ⇒ 改一处必改两处 |
| `desktop/electron/src/main.ts`（13,869） | **已有"外抽 module"的成熟套路，照做即可** | 已被抽出去的独立 module：`desktop/electron/src/gateway-lifecycle.ts:34-75`（就绪探针）、`desktop/electron/src/artifact-preview-lease-broker.ts:99-105`（预览租约）、`desktop/electron/src/desktop-artifact-bridge-contract.ts:8-85`（能力契约，**当前全 false**）、`update-channel.ts` / `desktop/electron/src/update-verification.ts:21-159`；但 spawn（`desktop/electron/src/main.ts:8523-8638`）、窗口/导航守卫（`:8693-8697`、`:8723`、`:12947`）、IPC 注册表仍在 main.ts 内 ⇒ 新增能力应按既有 module 模式外抽，不要在 main.ts 里加分支 |

### A.3 可插入 vs 死协议面（**别推荐错的**）

- ✅ **可插入（已接线）**：`session_lock_provider`（`src/opensquilla/engine/runtime.py:4546`）、8 个 pipeline step、`ProviderSpec` 行、`@tool` + `PolicyCheck`、scheduler handler、channel 适配器（`Channel(Protocol)`）、RPC 注册 + scope 表、`UsageEventSink`（`src/opensquilla/engine/usage_accounting.py:183` refs 9/fanin 4 —— 不传就没有账本行，见 §2/§8）、`TraceSink`（`src/opensquilla/observability/trace.py:160`，refs 1 但确实是 sink 抽象）、`SkillSource(ABC)`（`src/opensquilla/skills/hub/source.py:281` refs 18/fanin 7，+ `github.py:369`、`clawhub.py:255`、`installer.py:93` 三个实现）、`Backend(ABC)`（`src/opensquilla/sandbox/backend/base.py:28` refs 35/fanin 17）、`DocumentFormatAdapter(ABC)`（`src/opensquilla/tools/builtin/document_format_adapters.py:127` + `:639` HTML 实现）、`EmbeddingProvider`（`src/opensquilla/memory/embedding.py:67`）、`SearchProvider`（`src/opensquilla/search/types.py:224` + 6 家 provider）、`RouterStrategy`（`src/opensquilla/engine/steps/squilla_router.py:84` refs 7/fanin 1 —— 只有一个消费者，替换实现可行但没被抽象化验证过）。
- ⚠️ **已布好但空跑（接线成本最低的一类）**：`CompactionHook` 扇出在 `src/opensquilla/engine/turn_runner/stream_consumer_stage.py:1645/:1656` 与 `src/opensquilla/engine/turn_runner/compaction_and_history_stage.py:455/:464`，`src/opensquilla/gateway/boot.py:4048` 传的是 `getattr(svc, "compaction_hooks", None)`，而 `ServiceContainer`（`src/opensquilla/gateway/boot.py:661-720`）**没有这个字段** ⇒ 恒为 `()`。要插压缩前后钩子，加一个容器字段即可，不必改引擎。
- ❌ **死协议面（禁止作为扩展点推荐）**：
  1. `TurnHook.before_turn / after_turn / on_error` —— 定义在 `engine/hooks/types.py:87/:90/:93`、`engine/hooks/defaults.py:37-46, 86-95, 129-138, 155-164` 有 4 个实现，但全仓 grep `\.before_turn\(|\.after_turn\(|\.on_error\(` **0 个调用点**；唯一活的扇出是 `src/opensquilla/engine/runtime.py:7054-7056 hook.on_event(...)`。源码自己承认：`src/opensquilla/engine/turn_runner/turn_finalizer_stage.py:32` 与 `:680` 写着「No ``TurnHook.after_turn`` fan-out today; that wiring belongs in a separate…」，`src/opensquilla/engine/turn_runner/context.py:165-167` 预留了将来用的字段。`src/opensquilla/gateway/boot.py:4047` 同样传 `getattr(svc, "turn_hooks", None)`，容器无字段 ⇒ 只有默认 `DefaultTraceEmitterHook` 在跑。
  2. `ToolHook.before_tool / after_tool` —— 扇出代码**存在**（`src/opensquilla/tools/dispatch.py:2969-2979`、`:3129-3139`，辅助函数 `:489/:498/:503`），但 4 个生产调用点 `src/opensquilla/gateway/boot.py:280/:2542/:4801` 与 `src/opensquilla/engine/runtime.py:8019` **都不传 `tool_hooks`**，且 `:2758-2759` 明说默认空是为「bit-for-bit equivalent to the legacy path」⇒ 生产 0 接线。唯一的"意图声明"是 `src/opensquilla/engine/turn_runner/provider_and_tools_stage.py:75`（port 文档说会转发 `tool_hooks=`，实际无人转发）。
  3. `gateway/session_services.py:14/:19/:25` 三个 Protocol refs=0；`channels/transports.py:34/:51/:60` 三个 refs≤1；`channels/_reactions.py:15 StatusReactor` refs=0（但 `src/opensquilla/gateway/channel_dispatch.py:736` 确实在用 reactor —— 用的是实例属性而非该 Protocol 名，属"名义死、实现活"）；`provider/protocol.py:67 ProviderConnectionConfigProvider` refs=0；`_ApprovalQueueLike` 在 `src/opensquilla/sandbox/governance.py:91` 与 `src/opensquilla/sandbox/integration.py:169` **重复声明两份**且都指向旧路径。
  4. 配置层面的死面：`ApprovalSettings.allow_patterns`（对 shell 无牙，`src/opensquilla/tools/builtin/shell.py:1787-1807` 只处理 `deny`）、`ApprovalSettings.mode` 的 auto 分支只在 RPC 入口生效（`src/opensquilla/application/approval_rpc.py:110-113`）、`/api/elevated-mode` 的 `bypass` 语义倒置（§4.3）、`exec.approval.resolve` 的 `rememberIntent` 已被显式拒绝（`src/opensquilla/gateway/rpc_approvals.py:217-228`）、协议 v4 分支（客户端都锁 3）、`src/opensquilla/channels/registry.py:165 CHANNEL_REGISTRATION`、`skills/exp/**` 25 个实验包（wheel 里被排除，`pyproject.toml:120`；只被 `tests/test_skills/*` 引用）。
- 🔧 **值得模仿的解耦手法**：兼容导出薄壳全仓 **57 个文件**（`_tools/seams.txt` 全列），其中最干净的两例是 `src/opensquilla/gateway/approval_queue.py:1-29`（29 行纯 re-export，把 36 条 ⇄gateway 环边留在旧路径上）与 `src/opensquilla/session/tokenizer.py:1` / `src/opensquilla/engine/silent_reply.py:1` / `src/opensquilla/sandbox/run_mode.py:1`（把共享词汇抽到包中性位置再回导）。**上抬 + 留薄壳**是这个仓库已经用熟的切分方式，config 是唯一还没被上抬的那块（附录 C）。

## 附录 B · 巨石团块与隐式耦合清单（改哪里会连带炸什么）

### B.1 被引用最多的**文件**（不是模块）——风险区

数据：`_tools/leaf_imports.mjs` → `_tools/leaf_imports.txt`（count = 全仓 import 语句数，fanin = 不同引用方文件数）。

| count / fanin | 文件 | 主要引用方（包:次数） | 为什么它是风险区 |
| --- | --- | --- | --- |
| 99 / 74 | `src/opensquilla/tools/types.py` | tools:46 engine:11 sandbox:6 scheduler:3 | `ToolSpec` / `ToolContext` / `SandboxToolDescriptor` 都在里面；§4.4 的沙箱敞口就是这个文件的默认值（`:431-433`、`:437-439`）。**改任何一个默认值 = 改 74 个文件的运行时行为** |
| 89 / 77 | `src/opensquilla/paths.py` | gateway:19 cli:10 skills:8 observability:7 migration:5 | 所有状态目录/媒体目录/Windows `\\?\` 长路径（`:41-56`、`:96-118`）；fanin 最大 —— 目录布局变更必须全量回归 |
| 73 / 60 | `src/opensquilla/gateway/config.py`（3,501 行） | gateway:26 cli:12 onboarding:8 | **唯一仍是"网关私有"的公共依赖**：CLI / onboarding / migration / contrib / uninstall / agents 都在 import 它。附录 C 记的"config 未上抬"在数字上的表现就是这一行 |
| 70 / 57 | `src/opensquilla/provider/types.py` | engine:15 provider:15 gateway:9 | provider 协议的数据面；流式事件形状变更 = 全链路 |
| 60 / 53 | `src/opensquilla/session/keys.py` | gateway:29 engine:5 scheduler:4 | 会话键文法（渠道侧与 RPC 侧共用）；改键 ⇒ 历史会话全部错位（配合 §8 的会话映射） |
| 60 / 35 | `src/opensquilla/engine/types.py` | engine:13 skills:8 gateway:7 | `AgentState` / `AgentConfig`；受限回合的 `restricted_turn_*` 开关也在这里 |
| 45 / 42 | `src/opensquilla/gateway/rpc`（包 `__init__`） | gateway:40 | `@_d.method` 的 singleton 出口；A.1 第 8 行的锁面就是它 |
| 43 / 33 | `src/opensquilla/cli/ui.py` | cli:33 | CLI 渲染/交互面，且它自己是个 compat 壳（`src/opensquilla/cli/ui.py:1`）——"壳也有 33 个引用方"说明薄壳策略生效 |
| 40 / 38 | `src/opensquilla/tools/registry.py` | tools:31 engine:2 gateway:2 mcp:1 | 装饰器 + 沙箱第二道短接（`:645-680`） |
| 34 / 29 | `src/opensquilla/router_tiers.py` | engine:8 gateway:5 onboarding:4 | 档位真值（`:12/:13/:15/:148-160`）；squilla_router 与 ensemble 都只反依赖它，是 §8 的解耦范例 |

### B.2 隐式耦合（没有 import 关系但必须同步改）

1. **取消原因映射表有两份**：`src/opensquilla/engine/runtime.py:453-534`（权威判定序）与 `src/opensquilla/engine/turn_runner/stream_consumer_stage.py:410-427`（镜像表）。加一个新 `ControlTerminalReason` 只改一处 ⇒ 事件流与终态不一致。
2. **`tool_context` 配方有两份**：`src/opensquilla/gateway/boot.py:1368-1378` 与 `src/opensquilla/gateway/rpc_sessions.py:5403-5413`。§1.3 的三条硬结论之一。
3. **沙箱守卫有两道、且都短路**：`src/opensquilla/tools/dispatch.py:3082-3100`（生产生效）与 `src/opensquilla/tools/registry.py:645-680`（只挡直连调用）。"已经加了沙箱"的错觉来自第二道。
4. **写侧状态与读侧状态不同源**：内存态（`application/approval_queue.py:127 _session_run_modes`、`sandbox/governance.py:139 DenialLedger`、`src/opensquilla/gateway/prompt_cache_keepalive.py` 状态、`src/opensquilla/gateway/task_runtime.py:650` 任务表）vs 持久态（`approval_queue.sqlite` 两表、`src/opensquilla/sandbox/run_context.py:600-644`、`src/opensquilla/session/storage.py` 的 `agent_tasks`）。重启后**内存态全丢**是设计后果：审批被批量过期（§8 `_expire_restart_orphaned_approvals`）、拒绝计数归零、保活自动关、任务变 abandoned 不复活。
5. **协议版本协商把 v4 变成死码**：`src/opensquilla/gateway/protocol.py:26 PROTOCOL_VERSION=4` vs `opensquilla-webui/src/lib/rpc.ts:467-468` 与 `src/opensquilla/cli/gateway_client.py` 都锁 3 ⇒ 所有 v4 分支（含 `sandbox_schema_version=2`，`src/opensquilla/gateway/websocket.py:1352`）**从未被执行过**。改 v4 代码 = 改没有测试覆盖的分支。
6. **同名不同物**：`opensquilla.artifacts`（内容寻址存储）/ `artifact_session/`（版本账本）/ `managed_artifacts.py`（安全解包）/ `runtime_packs/`（宿主运行时），以及 `mcp/`（出站）/ `mcp_server/`（入站），以及 `sandbox/tool_tiers.py` / `src/opensquilla/sandbox/permissions.py` / `tools/policy/` 三套工具分级 —— 见 §7.1 / §3.4。
7. **两个 gateway client**：顶层 `src/opensquilla/gateway_client.py`（`src/opensquilla/mcp_server/bridge.py:30` 用）与 `src/opensquilla/cli/gateway_client.py`（CLI 用）—— 同名不同实现（t5 R7），改协议时容易只改一个。
8. **cron 真值表**：`at` / `every` / `cron_expr` 三者**互不覆盖**（`src/opensquilla/scheduler/jobs.py:202-260` 优先级 EVERY→扫描），`tz` 空 ⇒ 静默回落容器 UTC。
9. **heartbeat 的唯一编辑面**：`<home>/HEARTBEAT.md`（`src/opensquilla/scheduler/heartbeat.py:59`），代码里覆盖字段全 None 时回落 gateway 配置（`:112-118`）⇒ 改配置不生效时要先看这个文件。
10. **前端产物是包内目录**：`opensquilla-webui/vite.config.ts:56-57` 直接把 `dist` 写进 `src/opensquilla/gateway/static/dist`，`pyproject.toml:112` 把它当 artifact、`:110-111` 注释解释"让已验证的生成产物**不进 Git** 也能进 wheel"，`hatch_build.py:17-62` 构建期 fail-closed，但 `src/opensquilla/gateway/control_ui.py:283` 运行期只 warn-once —— 同一条不变式在两个阶段强度不同。
11. **`.gitignore` 里有 `src/opensquilla/`**（t5 记的坑）：本目录下的新文件默认不被跟踪，写分析文档时要显式 `git add -f` 或确认自己是否真的要提交（本次任务**不提交任何东西**，只落盘）。
12. **三套外部二进制栈职责重叠**：`runtime_packs/`（python/node/gitBash）↔ `skills/toolchains/`（技能自带二进制）↔ `managed_artifacts.py`（安装锁与安全解包），状态根不同但都是"下载→校验→解包→激活"同构（t7 §9.2；附录 C）。

## 附录 C · 已在别处结清、此处只引位置（避免重复劳动）

| 项 | 结清位置 | 本流程文档的使用方式 |
| --- | --- | --- |
| Q5 审批链是否两套实现 | `analysis/30-tools-sandbox-safety.md` §6（单实现：`src/opensquilla/application/approval_queue.py` 1,148 行；`src/opensquilla/gateway/approval_queue.py` 29 行纯 re-export）+ `analysis/40-gateway-and-surfaces.md` §0 | §4 直接按"单队列 + 双入口"画；HTTP 旁路的**后果**在 §4.3，不重述其结构 |
| Q5 后半 · config 是否也已上抬 | 同上（结论：**没有**，`src/opensquilla/gateway/config.py` 3,501 行仍是唯一实现） | 只在附录 B.1 用作"网关私有却被 10 个包 import"的风险证据 |
| Q9 MCP / mcp_server 是否共用 `src/opensquilla/tools/registry.py` | `analysis/30-tools-sandbox-safety.md` §6 与 §10、`analysis/40-gateway-and-surfaces.md` §7、`analysis/50-skills-memory-scheduler-artifacts.md` §6-Q9 | §4.4 只保留对流程有后果的那一条（`enforce=False` 短接） |
| Q6 四个巨石有无 seam | **本文附录 A** | — |
| Q7 `contrib/codetask` 是否一等公民 | `analysis/60-platform-ops.md` §9.1（结论：事实上是，只有 `src/opensquilla/contrib/__init__.py:1-6` 的措辞过期） | 不在本文流程中出现；仅登记进附录 D |
| Q8 三套外部二进制栈边界 | `analysis/60-platform-ops.md` §9.2 + `analysis/50-skills-memory-scheduler-artifacts.md` §6-Q8（`runtime_packs` / `skills/toolchains` / `managed_artifacts`） | 附录 B.12 的"同构但状态根不同"由此而来 |
| Q10 `skills/exp` 能否被扫到 | `analysis/50-skills-memory-scheduler-artifacts.md` §6-Q10（不进 wheel、loader 不扫、只有测试引用） | §6.2 的"六层里没有 exp"由此而来 |
| Q4 `CHANNEL_REGISTRATION` 约定 | `analysis/40-gateway-and-surfaces.md` §4（全仓 0 使用；能力真值是 `capability_profile`） | 附录 A.1 第 6 行的警告由此而来 |
| Q1 未构建 WebUI 资源的运行时后果 | `analysis/40-gateway-and-surfaces.md` §2.8 行 A（构建期 fail-closed、运行期 warn-once） | §1.4 失败表最后一行 |
| 观测事件字典 / 恢复不变式 / 迁移器 9 条防御 | `analysis/60-platform-ops.md` §2.6 / §3.5（INV-1…INV-20）/ §1.8 | §5 的落库与 §3.3 的恢复证据**只引用不复述** |
| 三层工具结果压缩的逐层参数 | `analysis/30-tools-sandbox-safety.md` §2（含 `finalize.py` 四分支） | §1.2 E 段只画生效链路 |
| 8 个 stage 的逐段不变式与取消权威序 | `analysis/10-engine-session-context.md` §3 / §7 | §1.2 C 段与 §3.4 的取消路径 |
| 路由特征与资产清单 | `analysis/20-router-provider-cost.md` §2 | §8.2 第 3 跳 + §9 的指针表 |

## 附录 D · 口径冲突表

格式：**条目 / 出处 A / 出处 B / 冲突点 / 判断与置信度**。凡我自己回源读过的都以源码为准；未回源的标 `(未独立复核)`。置信度：高 = 我读过源码；中 = 两份文档互相印证但我没读第三遍；低 = 只有单一来源。

| # | 条目 | 出处 A | 出处 B | 冲突点 | 我的判断与置信度 |
| --- | --- | --- | --- | --- | --- |
| D1 | gateway 中间件顺序 | `analysis/00-repo-map.md:317`（我写的：…→SecurityHeaders→RateLimit→Auth） | `analysis/40-gateway-and-surfaces.md` §1.2 / §9.1 | RateLimit 与 SecurityHeaders 谁先 | **我错**。`src/opensquilla/gateway/app.py:839-874` 实际顺序 ErrorHandling→UnsafeOriginGuard→CORS→**RateLimit→SecurityHeaders**→Auth。本文 §0/§1 均按源码口径。**置信度高**（本轮直接读过装配段） |
| D2 | `require_router_runtime` 默认值 | `analysis/40-gateway-and-surfaces.md` §2.8 行 D（称 default False） | `src/opensquilla/gateway/config.py:1284` | 默认 True 还是 False | **t5 错**：`require_router_runtime: bool = True`（全 gateway 内 `grep` 仅此一处定义）。含义差得很远：默认值 True 意味着深校验失败会**阻断**preload 路径而非只 warn（但 preload 在后台任务里，启动仍不被阻塞，见 §9 第 4 条）。**置信度高** |
| D3 | `upgrade_to_c3_compaction_enabled` 默认值 | `analysis/10-engine-session-context.md` §5.2（称 default False） | `src/opensquilla/gateway/config.py:1305` | 升级触发压缩是否默认开 | **以 config.py 为准：`bool = True`**；`src/opensquilla/engine/runtime.py` 只出现字段名（`:10796`）不含默认值，t2 的 False 应是从别处推断。**置信度高**（两处都 grep/read 确认） |
| D4 | 压缩阈值常量 | `analysis/10-engine-session-context.md` 早期稿（曾出现 `_SEMANTIC_TOKEN_THRESHOLD=1024` 的说法） | `src/opensquilla/engine/agent.py:1295`、`:5167` | 是否存在该常量 | **不存在该常量**。真阈值是 `context_window_tokens × 0.25`；取回工具真名 `retrieve_tool_result`（`src/opensquilla/tools/builtin/tool_results.py:412`）。**置信度高**（t4 校正 + 本轮再确认，全仓无该符号） |
| D5 | 渠道会话键构建位置 | `analysis/40-gateway-and-surfaces.md` §3.3（`src/opensquilla/channels/manager.py:761`） | `src/opensquilla/channels/manager.py:850` | 行号 | **以 `:850` 为定义处**；`:761` 是 `resolve_delivery_target`，t5 引的是邻近函数（近似引用）。**置信度高** |
| D6 | gateway LOC | 本文初稿沿用的 `analysis/00-repo-map.md`（94,350） | `analysis/40-gateway-and-surfaces.md` §9.1（94,242） | 差 108 行 | 统计窗口/是否含空行不同，**统一写「约 94k」**，不追究。**置信度中** |
| D7 | provider 文件数/LOC | 队长清单 49 files / 48.7K | `analysis/00-repo-map.md` 递归计数 47 .py / 39,228 | 差 2 文件、约 9.5K 行 | 队长按目录全部文件计数（含非 .py），我按 `.py`；**以 `.py` 口径叙述，并注明含非 .py 时的口径**。**置信度中** `(未独立复核)` |
| D8 | squilla_router 规模口径 | 队长清单「`squilla_router/models/v4.2_phase3_inference` 36f/45.3K」 | `analysis/00-repo-map.md`（squilla_router 34f/5,963）+ `_tools/lfs_check.txt` | 45.3K 行是代码量吗 | **不是**：那 36 个文件是资产+代码混合口径，其中只有 16 个 `.py` / 2,369 行；其余是 `.onnx/.bin/.joblib/.pkl/.json/.yaml`（本克隆多为 LFS 指针）。**置信度高** |
| D9 | 未决问题编号（Q#）被成员引用错位 | `analysis/00-repo-map.md` §10（Q1–Q10 原表） | `analysis/30-tools-sandbox-safety.md` 文末 Q 勘误注、`analysis/60-platform-ops.md` §9.1/§9.2 | 同一个 Q# 指向不同问题 | **以 00-repo-map §10 原表为准**。已知：Q5=审批链/配置双实现（t4+t5）、Q6=巨石 seam（本文附录 A）、Q7=contrib（t7 §9.1）、Q8=三套二进制栈（t7 §9.2）、Q9=MCP/registry（t4+t6）、Q10=skills/exp（t6 §6）。**置信度高** |
| D10 | 已生成技能目录的 LOC/文件数 | `analysis/50-skills-memory-scheduler-artifacts.md` §1.14（bundled 75 个技能） | `analysis/00-repo-map.md`（skills/bundled 64 files） | 75 vs 64 | 一个是**技能条目数**（`SKILL.md` 计数），一个是 `.py` 文件数（很多技能只有 md，没有 py）。两者不矛盾，**引用时必须带口径**。**置信度中** `(未独立复核)` |
| D11 | `runtime_packs` 来源模块是否存在 | `src/opensquilla/runtime_packs/catalog.py:4` docstring 引用 `sources.py` | 文件系统：`src/opensquilla/runtime_packs/` 只有 5 个 .py，**无 `sources.py`** | docstring 指向不存在的模块 | **以文件系统为准**：文档字符串过期（`src/opensquilla/runtime_packs/manager.py:59` 才描述双源 OSS+GitHub）。**置信度高** |
| D12 | 服务单元模板端口 | `service-units/{systemd,launchd}/*` 用 **18790** | `Dockerfile` / `compose.yaml` / `src/opensquilla/cli/gateway_cmd.py:175` 默认 **18791**（`desktop/electron/src/main.ts:7987 GATEWAY_PORT_FIRST=18791`） | 同一产品两个默认端口 | **实现口径是 18791**；模板里的 18790 是过期值，已在 `src/opensquilla/migration/opensquilla_home.py:189-190` 被感知（迁移时按端口写配置）。定制时**不要照抄 service-units**。**置信度中**（t7 指出，我未逐个模板复算） |
| D13 | Homebrew formula 可用性 | `Formula/opensquilla.rb:13` `sha256` 全零 | 同文件 `:60` 引用 `service-units/README.md`（仓库内不存在） | 无法安装 + 引用悬空 | **确认是占位/坏文件**（全零 sha256 必然校验失败）。**置信度中** `(未独立复核，来源 t7 §9.3)` |
| D14 | 诊断包隐私承诺 | `docs/diagnostics-and-replay.md:102-111` 列 5 条 Safe-Sharing 保证 | `src/opensquilla/observability/bundle.py`（未实现这 5 条）+ `src/opensquilla/observability/install_telemetry.py:380-403`（稳定 `install_id` 由 MAC/IP 哈希派生） | 文档说安全，代码没做 | **以代码为准：假名化 ≠ 匿名**。install_id 跨启动稳定且源自硬件/网络标识 ⇒ 可关联。做定制时若沿用诊断包，必须自带脱敏。**置信度中**（t7 定位，我复核了 `redact.py` 的 4 条正则确实不含"禁硬件标识"这一条）**（高）** |
| D15 | sandbox 与 security_grading 是否独立 | `src/opensquilla/sandbox/config.py:74-79` docstring 称两者独立 | 同文件 `:161-168` 实现里 `run_mode` 会**强制覆盖**两者 | 关掉 `security_grading` 在 `run_mode="safe"` 下是 no-op | **以实现为准**（t4 R10/U2）。本文一律按"run_mode 是总闸"描述。**置信度中** `(未独立复核)` |
| D16 | 渠道能力真值来源 | `src/opensquilla/channels/contract.py:176 ChannelCapabilities`（旧 dataclass，仍在导出） | `src/opensquilla/channels/contract.py:301 capability_profile`（真值）+ `src/opensquilla/channels/registry.py:165 CHANNEL_REGISTRATION`（**全仓 0 使用**，t5 Q4） | 三份"能力声明"哪份生效 | **只有 `capability_profile` 影响运行时行为**；旧 dataclass 是导出兼容，`CHANNEL_REGISTRATION` 是死约定。**置信度高** |
| D17 | 协议版本 | `src/opensquilla/gateway/protocol.py:26 PROTOCOL_VERSION=4` | `opensquilla-webui/src/lib/rpc.ts:467-468`（min=max=3）与 `src/opensquilla/cli/gateway_client.py`（max 3） | 服务器说 4、客户端只接受 3 | 协商结果 3 ⇒ **所有 v4 分支（含 `sandbox_schema_version=2`）是未执行代码**（t5 R1）。改 v4 = 改没跑过的路径。**置信度高** |
| D18 | 审批 `bypass` 的语义 | `src/opensquilla/run_mode.py:28` 别名表 `"bypass" → RunMode.FULL` | `src/opensquilla/application/approval_queue.py:1031`（把 `bypass` 存成 `"safe"`） | 同一 token 两处语义相反 | **两处都对各自路径成立，但互相矛盾 ⇒ 事实上的 bug 面**。§4.3 按"以调用方视角"描述，不给"以哪边为准"的裁决。**置信度高**（两个文件都读过） |

**小结**：18 条里，我自己的错 1 条（D1，已在 §1/§0 修正）、成员文档默认值过期 3 条（D2/D3/D4）、行号/口径不统一 5 条（D5–D8、D10）、真实缺陷或文档-代码脱节 9 条（D11–D18 的部分）。**没有任何一条冲突需要推翻流程结论**；受影响的只有"默认值"与"文档承诺"，因此本文的 8 条链路结论可以照原样使用。

## 进度

**全部完成**：§0 一页结论、§1–§8 八条端到端流程（每条含 mermaid 时序 + 逐跳 `路径:行号` + 「这一步失败会怎样」表）、§9 LFS 前置声明、附录 A（可插入点清单，收口 Q6 + 死协议面名单）、附录 B（巨石与隐式耦合）、附录 C（已结清项只引位置）、附录 D（18 条口径冲突裁决）。

**移交 t9（定制切面 & 可借鉴思路）的输入**：附录 A.1 的 8 个注册面 + §0 的"三个最高性价比切面"= 候选切面池；附录 D 的 D11–D18（文档-代码脱节、死配置、假名化≠匿名）= 可归入「不可信文档清单」；附录 B.2 的 12 条隐式耦合 = 定制时的回归面清单。

**移交 t10（索引与引用校验）的输入**：
1. `analysis/00-repo-map.md:317` 的中间件顺序错误**尚未就地修**（写域限制：t1 产物由本轮判定，正确顺序见附录 D1，建议在 t10 统一勘误）。
2. 附录 D 的 D7 / D10 / D12 / D13 / D15 标了 `(未独立复核)`，校验时可顺手回源。
3. 本文引用的 t5/t6 章节号（如 `analysis/50-skills-memory-scheduler-artifacts.md` §6-Q9/§6-Q10、`analysis/40-gateway-and-surfaces.md` §2.8 行 D）已逐条对过目录；但 40 号文档的 task `output` 字段为空（只有文件），校验时请**以文件为准**。
4. 可复跑的校验器（本目录 `_tools/`，未跟踪）：`recheck_cites.mjs`（把本文每条 `path:line` 拿去比对文件实际行数，越界/缺文件都会报出）、`doc_stats.mjs`（行数 / 引用提及 / 去重引用 / mermaid 块 / 表格行）、`bare_cites.mjs`（列出裸名引用及其同名候选）、`qualify_cites.mjs` + `bare_fix.mjs` + `bare_fix2.mjs` + `cite_paths_fix.mjs`（就地全路径化）、`seams.mjs`（附录 A 的 Port/ABC 引用度统计）、`leaf_imports.mjs`（附录 B.1 的耦合热点）、`lfs_check.mjs`（§9 的 LFS 指针实测）。校验类脚本一律**只读不写**，改写类脚本需显式传 `--apply`，避免误跑改文档。

**本文未覆盖**（不在 t8 范围）：`ensemble` 多模型融合的端到端流（属 t3 域，本文只在 §1.4/§8.4 标了它对超时与身份回写的影响）、`session_flush` 与 `turn_capture` 的去重键/TTL（t6 未决）、`scheduler/handlers.py:740 _run_heartbeat_now_with_busy_retry` 的重试语义（t6 留白）。
