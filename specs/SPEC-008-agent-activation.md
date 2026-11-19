# SPEC-008 — 专家/团队激活契约（agent activation）

状态：DRAFT v1.0（t2 交付，待评审）
依赖：SPEC-001（listing 格式）、SPEC-002（源适配器/映射）、SPEC-003（插件契约）、SPEC-004（安装事务）、SPEC-006（表面）、SPEC-007（数据审计）；实证基线 = `specs/spikes/v3-hot-agent-path.md`（t1，6/6 PASS，两次复跑一致；PoC `_poc/v3_hot_agent_checks.py`）。
裁决基线：热挂载优先（网关内注册即生效，不重启）；引用式载入人格（`entry.workspace` 指向 market 拥有人格目录）；团队契约安装期确定性改写；software-company 团队试点后铺开；人格先装、缺失技能仅标记（自动补装延后决定）。
引用约定：本文所有 `file:line` 均相对仓库根，基于 v0.5.8 worktree 核验；t1 事实另注 spike 节号（①–⑥）。

## 0. 范围、语义扩展与不变量

- **范围**：`kind=expert|team` 的 listing 如何激活为网关内 agent（安装）、如何更新人格、如何卸载；以及 CLI/RPC 表面增量（§9）。
- **语义扩展（不改已批准正文）**：SPEC-001 原注「expert/team persona 不可直接 install」由本 SPEC 依用户裁决扩展为「install = agent 激活」；SPEC-001/002/004/006 正文不动，本 SPEC 为增量契约。SPEC-002 §3「prompt-only 不可 install 成代码」仍然成立——人格激活**不是**代码/技能安装，不产生可执行技能字节。
- **硬不变量**：
  - I-A：只走公共进程内 API（`AgentRegistry.create_agent/delete_agent/set_agent_file`）与既有 RPC（`agents.files.set`、`sessions.create`、`agents.list`）；禁改 `src/opensquilla/skills/hub/` 与 `engine/` 内部；禁新增 HTTP 端点；禁新增 RPC 方法（全 src 无 `agents.create/delete` RPC，spike ①）。
  - I-B：安装/卸载在既有 market 安装锁与 profile 写租约内执行（SPEC-004；spike 环境备注 PROFILE_LEASE_REQUIRED）；**不新建第二套锁文件**，审计复用 SPEC-004 `audit.log` 通道。
  - I-C：人格目录为 market 独有资产，引用式挂载；不写技能 managed 树、不建 `sqplug-` 合成技能条目、不触碰 `config.skills.disabled`（与 SPEC-004 §1.1 插件借道路径完全分离）。
  - I-D：所有改写/映射/去重均为确定性纯函数：同输入必同输出，逐字节可复现；测试只用中立合成 fixture（PR 中立；语料实例名仅出现在审计口径段落，ADR 0004 先例）。

## 1. listing → AgentEntryConfig 映射（expert 与 team 成员通用）

目标结构 `AgentEntryConfig`（`src/opensquilla/gateway/config.py:2343-2368`）：字段 `id, name, description, model, workspace, agent_dir, tools, enabled, system_prompt, subagents, routing`。**无 displayName 字段——`name` 即显示名**（`agents.list` 回显 `entry.name or entry.id`，`src/opensquilla/agents/registry.py:190-205`）。

| 目标字段 | 取值规则（确定性） | 依据 |
|---|---|---|
| `id`（agent_id） | `normalize_agent_id(listing.id 去掉 expert:/team: 前缀)`：strip→lower→`[^a-z0-9_-]`替换为`-`→去首尾`-`→截断 64 字符；空/default→main（main 即拒，见 §8） | `src/opensquilla/agent_ids.py:12-18,22-33`；`registry.py:159-164` |
| `name` | `i18n.en`（非空）→ 否则 `i18n.zh` → 否则 `listing.name` → 否则 agent_id；≤128 字符截断 | SPEC-001 i18n（ADR 0005）；`registry.py:63-64` name 回落逻辑 |
| `description` | `listing.summary`（≤1024） | SPEC-001 I2 |
| `workspace` | **绝对路径字符串** `$OPEN_SQUILLA_HOME/market/personas/<agent_id>/`（安装期 expanduser 后落盘，不留 `~`）；引用式，目录归 market 所有 | 裁决；`registry.py:90-94` `Path(entry.workspace).expanduser()`；`src/opensquilla/agents/scope.py:100-120` enabled entry.workspace 优先 |
| `enabled` | `True` | — |
| `system_prompt` | `None`（不设置）：人格经工作区文件注入；设 system_prompt 会绕开 files.set 更新路径且与人格文件重复 | spike ②⑥；`rpc_agents.py:227-268` |
| `model` / `tools` / `agent_dir` / `subagents` / `routing` | 全 `None`（继承网关默认；v3 不做 per-agent 工具裁剪） | `config.py:2343-2368` |

- **id 形态示例**：`demo.code-reviewer`→`demo-code-reviewer`（点号转横杠）；`SoftwareCompany`→`softwarecompany`；`AIShifuExpert`→`aishifuexpert`。listing.id 允许 128 字符而 agent_id 截断 64 ⇒ 截断/替换碰撞必须检查（§8）。
- **注册调用**：`registry.create_agent(agent_id=…, name=…, description=…, workspace=…, enabled=True)`（`src/opensquilla/agents/registry.py:49-78`，签名 `(*, agent_id, name=None, description=None, model=None, workspace=None, agent_dir=None, tools=None, enabled=True, system_prompt=None) -> dict`）。重复 id raise `ValueError(f'Agent "{normalized}" already exists')`（`registry.py:63-64`）——安装前置检查必须先于调用（§8），不得依赖异常做流程控制。
- **持久化语义**：`create_agent` 同步改内存 `config.agents` → `_persist()`（`registry.py:166-175`）→ `persist_config(restart_required=True)` 原子写 TOML（`src/opensquilla/onboarding/config_store.py:910-1039`）。`restart_required=True` 只是标志，无重启事件、非约束（spike ①；wired 实例 `src/opensquilla/boot.py:3451` `persist_changes=True`）。
- **顺序不变量（先目录后注册）**：人格目录与文件必须先于 `create_agent` 落盘。execution workspace 绑定走 `Path(path).expanduser().resolve(strict=True)`，目录不存在即 `ProjectWorkspaceStateError("unavailable")`（`src/opensquilla/execution_workspaces.py:108-117`，strict resolve 在 :112；spike ⑤）。注意该文件在 `src/opensquilla/` 顶层，**不是** `gateway/execution_workspaces.py`（后者仅 46 行，无此逻辑）。

## 2. 人格文件映射（语料 md → 三件套）

输入：语料 persona md（YAML frontmatter + 正文；frontmatter 键分布见 SPEC-007 §1：name/description 427 份，displayName/profession/color/vibe/emoji/maxTurns/skills 232–103 份）。

**会话类型分层（t1 边界 A/B，captain 硬事实 1）**：
- 普通 cli/webchat 会话：全量 bootstrap `[AGENTS.md, SOUL.md, IDENTITY.md, USER.md]`（`src/opensquilla/identity/workspace.py:25-30,59-72`）。
- 成员子代理会话：白名单 `_SUBAGENT_BOOTSTRAP_ALLOWLIST={AGENTS.md, SOUL.md}`（`workspace.py:32`）——**IDENTITY.md 不注入成员会话**。
- `subagents.prompt_compact=True` 时子代理仅剩 AGENTS.md（`src/opensquilla/engine/runtime.py:10173-10183`；默认 False，`src/opensquilla/gateway/config.py:2392`）。
- ⇒ **人格核心必须落 AGENTS.md + SOUL.md**；IDENTITY.md 只是普通会话的补充渲染。

**文件生成规则（确定性，无正文重复）**：

| 文件 | 内容 | 注入形态依据 |
|---|---|---|
| `AGENTS.md` | 生成头（≤6 行：provenance 注释 `listing=<id> agent=<agent_id> body_sha256=<hex>`；`# <Name> — <profession>`；成员另加团队归属行「You are <name>, <role> of team <team-listing-id>; dispatch only via lead <lead-agent-id>.」；missing_skills 非空时加声明行）+ **语料正文逐字保留**。唯一承载操作性人格文本的文件，compact 模式下仍生效 | 原文进 dynamic 后缀 `## Workspace Files (injected)`（`runtime.py:10058-10085`，wrap_untrusted_workspace 外壳）；spike ② |
| `SOUL.md` | 由 frontmatter 确定性派生的短角色卡（≤1KB）：Name、Profession（en 优先）、description（frontmatter 优先，回落 listing.summary）、Vibe/Emoji（如有）。**不复制正文**（避免双倍 token 预算占用） | `parse_soul` 保留正文进 base（`src/opensquilla/identity/parser.py:44-60`）；spike ② |
| `IDENTITY.md` | 仅 label:value 行，键限 `_KNOWN_IDENTITY_FIELDS={name,emoji,creature,vibe,theme,avatar}`（`parser.py:20`），格式 `- **Name:** <值>`。Name 取 §1 name 同规则；自由文本一律不写（写了也被丢弃） | `parse_identity` 只提取已知 label:value（`parser.py:63-105`）；经 AgentProfile.identity 渲染进 base（`src/opensquilla/identity/prompt.py:22-88`）；spike ② |

**frontmatter 键处置表**：

| 键 | 去向 |
|---|---|
| `name` | IDENTITY Name 回落链末位；AGENTS 头 |
| `description` | SOUL 角色卡；AGENTS 头回落 |
| `displayName.zh/en` | entry.name 与 IDENTITY Name（en 优先）；SOUL |
| `profession.zh/en` | AGENTS 头角色行 + SOUL（en 优先）；**不进 IDENTITY**（非已知字段，进则被丢弃） |
| `vibe` / `emoji` | IDENTITY label 行 + SOUL |
| `color` | 非已知身份字段：仅记 ledger `persona_frontmatter`，不注入 |
| `maxTurns` | v3 不生效（AgentEntryConfig 无 per-agent 轮次上限字段）：记 ledger + 安装结果 note `maxTurns_not_applied`，不伪造能力 |
| `skills` | 进 §5 missing_skills 管线；全量记 ledger |
| 未知键 | 逐字记 ledger `persona_frontmatter`（I3 宽容类比），不注入、不报错 |

**预算护栏**：注入预算 per-file 20000 字符 / total 50000 字符（`workspace.py:18-20`；活读 `runtime.py:10162-10168`）。安装期计算正文字符数，>20000 ⇒ 安装结果 `personaWarnings += ["persona_body_exceeds_injection_budget"]` + ledger 标记；**不拒装、不截断文件**（截断是上游加载期行为，文档明示；语料实例 SgFinanceTax 正文 118878 字符必触发此警告）。

**写入机制**：安装期一次性写入——market 自有目录内 tmp→`os.replace` 原子写（SPEC-001 I5 同风格），不经引擎内部。安装后更新路径见 §6（必须走 `agents.files.set`）。`registry.set_agent_file`（`registry.py:123-141`）为进程内等价写入口（扩展名白名单 `.md/.txt/.yaml/.yml/.j2`、防穿越、O_NOFOLLOW、禁 symlink/hardlink；文件名集 `registry.py:20-25` = 核心 bootstrap + memory.md）。

## 3. 团队安装 = lead + 全体成员 + 团队契约

- **members 列解析（确定性）**：按 ` ;; ` 分隔；每段正则 `^(\S+)\[(lead|member)\]\s+(.*)$`，余部按 `|` 拆 `name_zh|name_en|role_zh|promptFile|avatar`。校验：`[lead]` 恰 1 个（0 或 >1 ⇒ 拒装 `TEAM_LEAD_INVALID`）；解析条数 == `memberCount`（不等 ⇒ SOURCE 诊断拒装）；每个 member promptFile 必须命中（断链 ⇒ 按 SPEC-002 §2.6 L-BROKEN 同风格拒装该团队）。
- **注册集合**：lead + 全体成员各为独立 agent（§1 映射；成员 agent_id = normalize(member-id)）。**安装顺序：成员按名册序先注册，lead 最后**——lead 契约引用成员，避免调度到未注册成员的时间窗。
- **lead 工作区 AGENTS.md** = §4 改写后的 lead 语料（SOP 正文保留）+ 末尾追加生成节 `## Team Roster (market-generated)`：表列 `agent_id | name(zh/en) | role`，逐行来自 members 列，确定性排序（名册原序）。
- **成员 AGENTS.md** 头含团队归属行（§2）；成员不承载调度契约（语料铁律「主理人中转、禁直连」原文保留即够）。
- **全有或全无**：团队安装 preflight 一次性校验全部 id（§8）+ members 完整性 + 契约改写可完成（§4 B1）；任一失败 ⇒ 整团拒装，零变更。
- **ledger**：`market/activations.json`（新状态清单，非锁文件，I-B）记 `{listing_id, kind, agent_ids[], lead_agent_id?, workspace_paths[], source_sha256, missing_skills[], persona_frontmatter, personaWarnings[], installed_at}`；审计行经 `audit.log`（SPEC-004 通道）记 listing.id ↔ agent_ids。
- 语料实例（试点）：SoftwareCompany 团 = lead software-team-lead + 4 成员（software-product-manager / software-architect / software-engineer / software-qa-engineer），memberCount=5，lead promptFile 指向 software-team-lead.md（211 行，SOP 含快速模式/BugFix/标准 SOP 路由与 IS_PASS≤2 轮门禁）。

## 4. 源平台团队契约确定性改写（安装期，规则表）

对象：lead 语料中的调度契约（语料实例：software-company，源平台 WorkBuddy 语法家族——TeamCreate / Agent 工具 name+subagent_type 命名）。**只改调度动词与参数语法，SOP 正文逐字保留**；纯文本变换、无 LLM 参与、幂等。

| 规则 | 源模式（安装期文本） | 确定性改写 | 保留不变量 |
|---|---|---|---|
| R1 | 整行含 `TeamCreate` 且含创建义务词（`必须`/`只能`/`严禁`）——如铁律行「团队创建（TeamCreate）必须且只能由主理人执行，严禁委派任何成员创建团队」 | 整行替换为固定句：「团队已由市场安装期预建（lead 与全体成员已注册）；主理人直接使用 sessions_spawn 调度成员，不得再次创建团队或委派成员创建团队。」 | 铁律的「禁委派创建」语义保留 |
| R2 | 其余行中的 `TeamCreate` 词元（流程图/步骤节点） | 词元替换为 `团队已预建` | 图结构/步骤序不变 |
| R3 | 参数指导行同时提及 `name` 与 `subagent_type`（CRITICAL 命名块，如「Agent 工具 name 参数=成员 Agent ID、subagent_type 同值」及四条点名行） | 整行替换为固定句：「调度成员一律使用 sessions_spawn(agent_id=<名册中的 agent_id>, task=<完整上下文>)；agent_id 必须取自团队名册。」 | 成员 id 集合不变 |
| R4 | 派发字面量 `name[:=]["']?<id>["']?` 或 `subagent_type[:=]["']?<id>["']?`，`<id>` ∈ 名册源 id（引号/等号/冒号变体全覆盖） | 替换为 `agent_id:"<normalize_agent_id(id)>"` | id 经名册映射；非名册 id ⇒ B1 拒装 |
| R5 | 派发后等待/收集动词短语（`等待成员完成`/`等待所有成员`/`收集结果`） | 替换为「调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件」 | SOP 阶段门禁（IS_PASS≤2 轮、QA≤2 轮等）逐字保留 |
| R6 | 调度句中的工具动词 `Agent 工具`/`Agent tool` | 替换为 `sessions_spawn 工具` | — |

目标语法依据：`sessions_spawn(agent_id, task, model?, title?)` required=["task"]（`src/opensquilla/tools/builtin/sessions.py:511-518`）；存在性检查 `ToolError(f"Agent not found: {id}")`（`sessions.py:543-548`）；返回含 `yield_instruction`（`sessions.py:812-813`）。`sessions_yield` params `session_key?/message?/timeout_seconds`（default 300，0=立即返回），无 session_key 时关闭当前 spawn group 返回 `{"status":"yielded",…}` 或 `{"status":"no_pending_subagents",…}`（`sessions.py:1074-1104`）；自 yield 守卫 `ToolError("Cannot yield to own session")`（`sessions.py:1167`）。spike ③。

**边界用例（每条可测）**：
- B1：派发 id 不在名册 ⇒ 整团拒装，诊断 `CONTRACT_UNKNOWN_MEMBER`（fail-closed，禁止静默回落 main）。
- B2：无契约语法的普通 expert md ⇒ 零改写，走 §1/§2 expert 路径。
- B3：代码围栏/示例块内的契约语法 ⇒ 规则同样适用（全文本变换，不做围栏解析；示例变为目标语法示例，文档明示）。
- B4：lead 缺失/多 lead ⇒ `TEAM_LEAD_INVALID` 拒装（§3）。
- B5：幂等——`rewrite(rewrite(x)) == rewrite(x)` 逐字节成立（目标语法不匹配任何源模式）。
- B6：成员 id 需规范化（点号/大写）⇒ 名册存源 id→agent_id 映射，R4 输出规范化 id。
- B7：memberCount 与解析条数不符 ⇒ SOURCE 诊断拒装。
- B8：成员正文引用的外部工具名（如 write_to_file）⇒ **v3 不改写**（人格先装裁决）；运行时 agent 自见真实工具集；仅 frontmatter skills 走 §5 标记。

## 5. missing_skills 标记（不伪造能力）

- **来源**：frontmatter `skills:` 列表（SPEC-007 §1：103 份含 skills）。
- **index build 期**：逐 skill id 查 market catalog（kind=skill listings）；未命中者记 `listing.extra.missing_skills`（list[str]，新约定键，I3 兼容，SPEC-001 正文不动）。
- **安装期**：人格照常安装（人格先装裁决）；安装结果 `data.missingSkills[]` 回传；`audit.log` 行记录；AGENTS.md 生成头加声明行「声明技能当前市场未提供: <ids>」（§2）。
- **禁止**：不合成 stub 技能、不自动安装近似名技能、不静默丢弃引用、不在人格文本中伪造能力声明。自动补装决策延后（用户裁决），本 SPEC 只标记。
- 语料实例：AiShifu frontmatter skills=[ai-shifu-course-creator, ai-shifu-learning-report]；AIShifuExpert skills=[ai-shifu-course-creator]——市场侧无对应 skill listing 时全部进 missing_skills。

## 6. 热语义与更新路径

- **安装即生效（不重启）**：网关进程内 `create_agent` → 内存 config 同步更新 + TOML 原子落盘；`agents.list` 立即可见（`registry.py:42-47` 活读无缓存）；`restart_required=True` 仅标志（spike ①）。市场模块运行于网关进程内（SPEC-006 `gateway/rpc_market.py`），进程内 Python API 正合路径。
- **新会话载入人格**：`entry.workspace` 引用目录活读注入（`scope.py:100-120`；`runtime.py:10162-10168`）；`_assemble_prompt` 返回 str 或 (base, dynamic_suffix) 元组，消费方拼接（`runtime.py:10114,10346-10348`；`src/opensquilla/engine/turn_runner/prompt_assembler_stage.py:468-482`）。spike ②。
- **既有会话冻结快照 = 上游设计（文档明示）**：快照键 `(agent_id, session_key, bootstrap_context_mode or "full")`（`runtime.py:10140-10149`），首轮后存 BootstrapSnapshot（`runtime.py:10187-10191`，初始化 :5146）。改盘对同键既有会话**不生效**；新键活读。市场安装/更新不保证改写运行中会话的人格——这是上游冻结语义，非市场缺陷。
- **更新路径（captain 硬事实 3）**：安装后人格更新必须走 `agents.files.set` RPC（`src/opensquilla/gateway/rpc_agents.py:227-268`，scope=operator.admin，params agentId/name/content）——其 finally 无条件调 `turn_runner.invalidate_profile_snapshot(agent_id)`（`rpc_agents.py:258-264`；`runtime.py:5371-5382`），既有会话解冻、下轮活读；MEMORY.md/memory.md 另调 invalidate_memory_snapshot（`rpc_agents.py:265-268`）。裸写盘只对新会话生效。v3 安装是一次性写入，本节为更新语义契约。
- **卸载即生效**：`delete_agent` 后全链路立即拒绝（§7；spike ④）。

## 7. 卸载对称

- **入口**：`uninstall(listing.id)` → 查 `market/activations.json` → 逐 agent `registry.delete_agent(agent_id)`（`registry.py:80-84`；缺者 `KeyError(f'Agent "{agent_id}" not found')`，`registry.py:149-153`）。**顺序：成员先、lead 后**（与安装逆序）。
- **立即全链路不可见（spike ④）**：`agents.list` 无；`sessions_spawn` → `ToolError("Agent not found: <id>")`（`sessions.py:543-548`）；`sessions.create` → RPC error `{"code":"agent.not_found","message":"Agent '<id>' does not exist"}`（`src/opensquilla/gateway/adapters/session_lifecycle.py:223-228`）；TOML 条目移除（`_persist`）。
- **资产清理**：删人格目录 `market/personas/<agent_id>/` + ledger 条目 + 审计行。**不涉及** `config.skills.disabled`、不删 managed 技能字节、无 `sqplug-` 条目（I-C；与 SPEC-004 §1.1 插件卸载路径分离）。
- **幂等**：agent 已不在 registry 但 ledger 有条目 ⇒ 仍清目录/ledger，结果 note `already_absent`；ledger 无条目 ⇒ no-op + 诊断 `NOT_INSTALLED`（不报运行时错误）。
- **既有会话不回收**：delete_agent 只挡新建/spawn，历史会话行保留（spike ④）——文档明示，不做会话级联删除。
- **disable ≠ 卸载（captain 硬事实 4）**：`enabled=False` 时 `_configured_agent_field` 视同未配置（`scope.py:56-77`），工作区回落默认 `根/agents/<id>`——**人格静默丢失**。故 v3 不提供 market persona 的 disable 开关；卸载唯一路径 = delete_agent。

## 8. agent id 冲突拒装（T8 风格，SPEC-003 §5 同构）

- **preflight（零变更前置）**：计算全部候选 agent_id（团队含 lead+成员），逐一比对：
  1. 内置 `main`（normalize 后 ==main ⇒ 拒，`registry.py:159-164` `ValueError("Cannot modify builtin agent: main")`）；
  2. registry 现存全部条目（`list_agents`，`registry.py:42-47`）；
  3. 同批安装的其他候选（团队内部 + 批内跨 listing）；
  4. **规范化碰撞**：两个不同 listing.id 规范化后同值（如 `Foo.Bar` 与 `foo-bar`；128→64 截断碰撞同理）⇒ 双方均拒。
- **拒装形态**：`{ok:false, diagnostics:[{phase:"ACTIVATE", code:"AGENT_ID_CONFLICT", agentId, conflictsWith}]}`（SPEC-006 响应包络）；团队整团拒装（§3 全有或全无）。
- **index build 期预警（非拒装）**：碰撞簇标 `listing.extra.id_collision_with`（list[str]），listing 保留（数据审计风格）；拒装发生在安装 preflight。
- 常量名 `AGENT_ID_CONFLICT_CHECK`（与 SPEC-003 `NAME_CONFLICT_CHECK` 同风格）。

## 9. surfaces 增量（CLI/RPC/GUI；不改 SPEC-006 正文）

- **CLI**：`sq market install <id>` 对 kind=expert|team 执行本 SPEC 激活（语义扩展见 §0）；`uninstall` 对称（§7）。不新增 CLI 动词；退出码沿用 SPEC-006（0/1/2/3）。install 输出增 `activated agent ids / missingSkills / personaWarnings`；`sq market info <id>` 增激活预览（agent_id、workspace、missing_skills）——增量字段，不改既有字段语义。
- **RPC**：复用 SPEC-006 既有 `market.install/market.uninstall`（`gateway/rpc_market.py`，@_d.method 装饰器风格 `gateway/rpc_skills.py:922`）；响应 `data` 增激活块 `{agentIds[], leadAgentId?, memberAgentIds?, missingSkills[], personaWarnings[]}`。**不新增 RPC 方法、不新增 HTTP 端点**（I-A）。
- **会话入口（供 t5 直接引用，captain 硬事实 5 / spike ⑤）**：`sessions.create` 参数 `{agentId(默认 main), kind:"cli"|"webchat"(web→webchat，其他→DEFAULT), message?, displayName?, session_key?, model?, provider?, authProfile?, workspaceId?}` → `{key, sessionId, seededMessage?}`。入口 `src/opensquilla/gateway/rpc_sessions.py:3300-3310` → `session_lifecycle.py:149-245`；scope=operator.write；agent 存在性经 `_agent_registry_has`（`rpc_sessions.py:3074`）；未注册 → `agent.not_found`（`session_lifecycle.py:223-228`）；响应包装 `created_session_to_v4`（`session_lifecycle.py:342-348`）。
  - `session_key` 仅 webchat 草稿：须 owner、前缀 `agent:<aid>:webchat:`、后缀 `[a-zA-Z0-9_-]{1,128}` ≠default、**禁与 message 同用**；有 message ⇒ `seededMessage:true`。
  - **键约定**（`rpc_sessions.py:2550-2557` `_create_session_key`，`uuid4().hex[:8]`，本人回源核验）：cli→`agent:<aid>:cli:<8hex>`；webchat→`agent:<aid>:webchat:<8hex>`；无 kind→`agent:<aid>:<8hex>`；spawn→`agent:<aid>:subagent:<8hex>`（不经 sessions.create，`src/opensquilla/session/keys.py:109-113`）。
- **GUI agent 选择器**：读既有 `agents.list`——market 激活的 agent 自动出现（`type:"custom", isBuiltin:false`，`registry.py:190-205`），无需新端点。「与专家对话」= `sessions.create{agentId, kind:"webchat", message?}`。WebUI 市场页仍属 SPEC-006 非目标（阶段 E 可选）；本节只定契约面。

## 10. 可判定验收（逐条；测试中立 fixture，语料实例断言仅 fork-local）

| # | 验收 | 证据/方法 |
|---|---|---|
| A1 | expert fixture 安装后 agents.list 含条目：id=规范化值、name=en 优先、workspace=人格目录绝对路径、enabled=true；TOML 含条目 | registry.py:49-78,166-175,190-205；spike ① |
| A2 | 人格三件套按 §2 生成；成员子会话注入 AGENTS+SOUL（无 IDENTITY）；prompt_compact=True 仅 AGENTS | workspace.py:32,59-72；runtime.py:10173-10183；spike ③ 边界 A/B |
| A3 | team fixture（1 lead+2 成员）安装 = 3 agent；lead AGENTS.md 含名册节+改写契约；成员先注册 lead 后；preflight 失败零变更 | §3；spike ①③ |
| A4 | R1–R6 各给 before/after 向量逐字节断言；幂等 B5；SOP 非调度 span 逐字保留；B1 拒装 | §4；sessions.py:511-518,1074-1104 |
| A5 | missing_skills fixture：extra.missing_skills + 安装结果 + audit 三处一致；无 stub 技能生成 | §5；SPEC-004 audit 通道 |
| A6 | 安装不重启即可见；新会话载入人格；既有会话同键快照不变 | runtime.py:10140-10149,10187-10191；spike ①②⑥ |
| A7 | agents.files.set 后既有会话解冻（invalidate 被调）；裸写盘仅新会话生效 | rpc_agents.py:258-264；runtime.py:5371-5382；spike ⑥ |
| A8 | 卸载后 list/spawn/sessions.create 全拒；人格目录+ledger 清除；config.skills.disabled 无变更；二次卸载幂等 | registry.py:80-84；sessions.py:543-548；session_lifecycle.py:223-228；spike ④ |
| A9 | 已存 id/ main / 规范化碰撞 / 批内碰撞 ⇒ AGENT_ID_CONFLICT 拒装零变更 | registry.py:63-64,159-164；agent_ids.py:12-18,22-33；§8 |
| A10 | sessions.create 参数/键格式/错误码按 §9；webchat 草稿 session_key 约束 | rpc_sessions.py:2550-2557,3074,3300-3310；session_lifecycle.py:149-245,342-348；spike ⑤ |
| A11 | 目录先于注册；缺目录时 sessions.create → unavailable | execution_workspaces.py:108-117；spike ⑤ |
| A12 | SPEC-007 §7 条款4：AiShifu 存活、AIShifuExpert 进 extra.alias、excluded.dupe=18 | SPEC-007 §7（本次增量） |

测试命名 `test_spec008_*`（映射/人格分层/团队/改写/missing_skills/热语义/卸载/冲突/surfaces）；中立 fixture 示例：expert `demo.code-reviewer`、team `demo-squad`（lead `demo-lead` + 成员 `demo-dev`/`demo-qa`）。语料实例（software-company、AiShifu 对）断言只在 fork-local 审计复跑执行，不进上游 PR（ADR 0004 / SPEC-007 PR 中立注先例）。

## 11. 非目标

- 不做 per-agent 工具裁剪/技能自动补装（延后裁决）；不做 maxTurns 生效；不做运行中会话人格热替换（上游冻结语义）；不做 WebUI 市场页（SPEC-006 阶段 E）；不改 hub/engine 内部、不新增 HTTP 端点/RPC 方法。