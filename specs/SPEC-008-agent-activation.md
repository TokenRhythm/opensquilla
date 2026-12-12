# SPEC-008 — 专家/团队激活契约（agent activation）

状态：DRAFT v1.1（t2 交付；t8 修订：activation/members wire 形状钉死、R3 消歧、CLI 离线语义、installable_kind 扩展、index-time 标记钉死、复合键去重同步；待评审）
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
| `id`（agent_id） | `normalize_agent_id(listing.id 去掉 kind 前缀)`：strip→lower→`[^a-z0-9_-]`替换为`-`→去首尾`-`→截断 64 字符；空/default→main（main 即拒，见 §8）。**kind 前缀 canonical 为点号 `expert.`/`team.`/`skill.`（ID_RE 禁冒号）；`persona_agent_id` 兼容剥离遗留冒号前缀（back-compat）** | `src/opensquilla/agent_ids.py:12-18,22-33`；`registry.py:159-164`；`agent_install.py:202-209` |
| `name` | expert：`role_display_name` 职业优先链 fm.profession.en→zh → listing `i18n.en/zh.profession` → 人设名回落链（fm.displayName.en→zh → `i18n.en/zh.name` → `listing.name` → agent_id）；team 成员/lead：roster_name 链不变（fm.displayName.en→zh → roster_name → agent_id）；≤128 字符截断 | SPEC-001 i18n（ADR 0005）；`registry.py:63-64` name 回落逻辑；用户裁决「市场+侧边栏代理名都用职业」 |
| `description` | `listing.summary`（≤1024） | SPEC-001 I2 |
| `workspace` | **绝对路径字符串** `$OPEN_SQUILLA_HOME/market/personas/<agent_id>/`（安装期 expanduser 后落盘，不留 `~`）；引用式，目录归 market 所有 | 裁决；`registry.py:90-94` `Path(entry.workspace).expanduser()`；`src/opensquilla/agents/scope.py:100-120` enabled entry.workspace 优先 |
| `enabled` | `True` | — |
| `system_prompt` | `None`（不设置）：人格经工作区文件注入；设 system_prompt 会绕开 files.set 更新路径且与人格文件重复 | spike ②⑥；`rpc_agents.py:227-268` |
| `model` / `tools` / `agent_dir` / `subagents` / `routing` | 全 `None`（继承网关默认；v3 不做 per-agent 工具裁剪） | `config.py:2343-2368` |

- **expert 显示名职业优先（t1，用户裁决「市场+侧边栏代理名都用职业」）**：`plan.name=role_display_name(listing, frontmatter, agent_id)` 供 `create_agent`→侧边栏代理名；`plan.persona_name=persona_name(...)`（人设名）供人格三件套头（`# <persona_name> — <profession>`），避免「职业 — 职业」冗余；team 成员/lead 仍走 roster_name 链。agent_id 不变（`expert.<slug>` 规范化）。
- **id 形态示例**：`demo.code-reviewer`→`demo-code-reviewer`（点号转横杠）；`SoftwareCompany`→`softwarecompany`；`AIShifuExpert`→`aishifuexpert`。listing.id 允许 128 字符而 agent_id 截断 64 ⇒ 截断/替换碰撞必须检查（§8）。
- **listing.id 前缀 canonical（t8，F5 对齐；captain 点头）**：本 SPEC 示意例一律用 **canonical 点前缀**（`expert.demo.code-reviewer`/`team.demo-squad`/`skill.demo-pack`），对齐 built 真实形——listing.id 经 `ID_RE`（`contracts.py:112` `^[a-z0-9][a-z0-9._-]{0,127}$`，**禁冒号**、禁大写），build-time id 为 `expert.<stem>`/`team.<stem>`（`base.py` 映射 + `build_catalog` stamp）。代码 `persona_agent_id`（`agent_install.py:202-209`）**仍兼容剥离遗留冒号前缀**（`expert:`/`team:`，back-compat 注释成立，无需改代码）；冒号/点号混淆曾致 F5，文档统一对齐点前缀。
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
| `AGENTS.md` | 生成头（≤6 行：provenance 注释 `listing=<id> agent=<agent_id> body_sha256=<hex>`；`# <persona_name> — <profession>`（人设名头，非 entry.name；profession 空时仅 `# <persona_name>`）；成员另加团队归属行「You are <name>, <role> of team <team-listing-id>; dispatch only via lead <lead-agent-id>.」；missing_skills 非空时加声明行）+ **语料正文逐字保留**。唯一承载操作性人格文本的文件，compact 模式下仍生效 | 原文进 dynamic 后缀 `## Workspace Files (injected)`（`runtime.py:10058-10085`，wrap_untrusted_workspace 外壳）；spike ② |
| `SOUL.md` | 由 frontmatter 确定性派生的短角色卡（≤1KB）：Name、Profession（en 优先）、description（frontmatter 优先，回落 listing.summary）、Vibe/Emoji（如有）。**不复制正文**（避免双倍 token 预算占用） | `parse_soul` 保留正文进 base（`src/opensquilla/identity/parser.py:44-60`）；spike ② |
| `IDENTITY.md` | 仅 label:value 行，键限 `_KNOWN_IDENTITY_FIELDS={name,emoji,creature,vibe,theme,avatar}`（`parser.py:20`），格式 `- **Name:** <值>`。Name 取人设名链（persona_name，§1），非职业优先的 entry.name；自由文本一律不写（写了也被丢弃） | `parse_identity` 只提取已知 label:value（`parser.py:63-105`）；经 AgentProfile.identity 渲染进 base（`src/opensquilla/identity/prompt.py:22-88`）；spike ② |

**frontmatter 键处置表**：

| 键 | 去向 |
|---|---|
| `name` | IDENTITY Name 回落链末位；AGENTS 头 |
| `description` | SOUL 角色卡；AGENTS 头回落 |
| `displayName.zh/en` | 人设名：IDENTITY Name 与人格文件头（AGENTS `# <persona_name> — <profession>`、SOUL `# <persona_name>`，en 优先）；expert entry.name 仅作职业链末位回落 |
| `profession.zh/en` | AGENTS 头角色行 + SOUL（en 优先）；**不进 IDENTITY**（非已知字段，进则被丢弃）；expert entry.name 职业优先链首位（fm 缺省时回落 listing `i18n.profession`） |
| `vibe` / `emoji` | IDENTITY label 行 + SOUL |
| `color` | 非已知身份字段：仅记 ledger `persona_frontmatter`，不注入 |
| `maxTurns` | v3 不生效（AgentEntryConfig 无 per-agent 轮次上限字段）：记 ledger + 安装结果 note `maxTurns_not_applied`，不伪造能力 |
| `skills` | 进 §5 missing_skills 管线；全量记 ledger |
| 未知键 | 逐字记 ledger `persona_frontmatter`（I3 宽容类比），不注入、不报错 |

**预算护栏**：注入预算 per-file 20000 字符 / total 50000 字符（`workspace.py:18-20`；活读 `runtime.py:10162-10168`）。安装期计算正文字符数，>20000 ⇒ 安装结果 `personaWarnings += ["persona_body_exceeds_injection_budget"]` + ledger 标记；**不拒装、不截断文件**（截断是上游加载期行为，文档明示；语料实例 SgFinanceTax 正文 118878 字符必触发此警告）。

**写入机制**：安装期一次性写入——market 自有目录内 tmp→`os.replace` 原子写（SPEC-001 I5 同风格），不经引擎内部。安装后更新路径见 §6（必须走 `agents.files.set`）。`registry.set_agent_file`（`registry.py:123-141`）为进程内等价写入口（扩展名白名单 `.md/.txt/.yaml/.yml/.j2`、防穿越、O_NOFOLLOW、禁 symlink/hardlink；文件名集 `registry.py:20-25` = 核心 bootstrap + memory.md）。


### 2.1 persona 文件来源解析：本地源根优先 + pinned cite 兜底（t-r3 修复）

**缺陷背景**：agency-agents 等 cite 源行（`source.adapter="tap"`，live index 284 条 expert）以 `artifact.ref=owner/repo@commit:path` 钉住人格 md，`description_file` 为空；旧实现只按 roots 解析 `description_file` ⇒ `_resolve_persona_file(roots,"")=None` ⇒ 每次激活都以 `PERSONA_SOURCE_UNAVAILABLE` 拒装（「Persona file '' ...」），行可激活但点击必失败。

**解析顺序（确定性，本地行为不变）**：

1. `description_file` 原值优先，其次 `artifact.ref` 的 path 分量（`ref.partition(":")[2]`，仅 `artifact.mode="cite"` 的行）；任取一个 repo 相对路径后**先在本地 source roots 里按原序解析**——命中即返回，**不触网**（本地源行的行为、优先级、错误码 `PERSONA_SOURCE_UNAVAILABLE` 全部保持不变）。
2. roots 未命中且该行是 pinned cite 行 ⇒ 经**既有** `GitHubTransport`（agency/tap 适配器同一 seam：`fetch_tree`/`fetch_blob`，`sources/github_transport.py`；不新增 HTTP 客户端）按 pinned `owner/repo@commit` 取 tree → 定位 path → 取 blob 正文，写入 market 自有缓存 `<market dir>/persona-cache/<owner>/<repo>/<commit>/<path>`（tmp→`os.replace` 原子写）。pinned commit 不可变，缓存无需失效；缓存命中后复激活**完全离线**。
3. team 的 lead 与每个成员 `extra.members[].prompt_file` 走同一规则（成员 prompt_file 视为 repo 相对路径）；lead 的 `prompt_file` 为空时回落 listing 的 cite path，与 expert 同。
4. 失败一律**拒装零变更**并给可操作诊断：`PERSONA_FETCH_UNAVAILABLE`（blocking，phase=`fetch`，message 带底层失败标签如 `network-error (URLError)`/`http-404`，hint 指向「检查网络/限流或预置 persona-cache 路径」）；team 成员失败同码并在 message 点名成员。**不静默跳过、不伪造正文**；cite ref 未 pin（无 40-hex commit）同样拒装。

**摘要校验（强制，无网络）**：本地/bundle 行比内容 `sha256`；cite 行比 S-A 摘要——由正文重算 git blob oid（`sha1("blob <len>\0"+body)`）再取 `_tree_digest([oid])`（`sources/base.py:745-750`），与 `artifact.sha256` 比对 ⇒ 缓存正文与直接取用同样被钉死。团队成员的正文不在 team listing 摘要覆盖范围（team digest 只钉 lead md），其完整性由 pinned commit + tree 返回的 blob oid 内容寻址保证（取回正文重算 git sha1 必须等于 tree 中的 oid，`CitePersonaCache.fetch` 内校验）。任一不符 ⇒ `PERSONA_DIGEST_MISMATCH` 拒装。

**缓存完整性与路径围栏（r1 修复，F9/F8）**：缓存命中不是信任边界——每条正文旁写 pinned oid sidecar（`<path>.oid`，内容为该 git blob oid），**每次激活读缓存都重算正文 git blob sha1 与 sidecar 比对**；sidecar 缺失/不符 ⇒ `PERSONA_DIGEST_MISMATCH` 拒装（离线复激活同样生效，lead 与成员同口径）。cite 相对路径先过 `contracts.normalize_relative_posix_path`（拒盘符 `^[A-Za-z]:`、绝对路径、`..` 段），`CitePersonaCache.path_for` 对不安全路径抛 `ValueError`，`fetch` 写盘前断言 `target.is_relative_to(root)`（resolve 后判定，跨盘/`..` 逃逸一律拒）⇒ 缓存不会写出 `<market dir>/persona-cache` 之外；违规一律 `PERSONA_FETCH_UNAVAILABLE` 拒装零变更。

**实现锚点**：`agent_install.py` `_cite_persona_ref`(:673)、`CitePersonaCache`(:714)、`_PersonaSource`(:794)、`_persona_source_diagnostic`(:1019)、`_verify_digest`(:1170)、`activate_listing(..., persona_source=, cite_transport=)`(:1313)；默认传输 seam `default_cite_transport`(:647) 供测试 monkeypatch。

**验收**：`tests/market/test_agent_install_cite_persona.py`——①agency expert 由 pin 激活成功且缓存落盘、二次激活零传输；②agency team lead+成员由 pin 激活（成员先注册、lead 最后、名册节生成）；③树不可达 ⇒ `PERSONA_FETCH_UNAVAILABLE` + hint + 零变更；④摘要篡改 ⇒ `PERSONA_DIGEST_MISMATCH`；⑤本地源根命中优先且零 fetch；⑥经 `market.install`（offline CLI 语义）端到端激活 cite expert 并写 audit；⑦cite team 成员 prompt_file 断链 ⇒ `ok:false` + `PERSONA_FETCH_UNAVAILABLE` 点名成员、零注册（不经 INTERNAL_ERROR）；⑧篡改成员缓存正文后离线复激活 ⇒ `PERSONA_DIGEST_MISMATCH` 零注册；⑨盘符/绝对/`..` 段 cite 路径 ⇒ `PERSONA_FETCH_UNAVAILABLE`，persona-cache 与目标目录零写出。

## 3. 团队安装 = lead + 全体成员 + 团队契约

- **members 列解析（确定性）**：按 ` ;; ` 分隔；每段正则 `^(\S+)\[(lead|member)\]\s+(.*)$`，余部按 `|` 拆 `name_zh|name_en|role_zh|promptFile|avatar`。校验：`[lead]` 恰 1 个（0 或 >1 ⇒ 拒装 `TEAM_LEAD_INVALID`）；解析条数 == `memberCount`（不等 ⇒ SOURCE 诊断拒装）；每个 member promptFile 必须命中（断链 ⇒ 按 SPEC-002 §2.6 L-BROKEN 同风格拒装该团队）。
- **注册集合**：lead + 全体成员各为独立 agent（§1 映射；成员 agent_id = normalize(member-id)）。**安装顺序：成员按名册序先注册，lead 最后**——lead 契约引用成员，避免调度到未注册成员的时间窗。
- **lead 工作区 AGENTS.md** = §4 改写后的 lead 语料（SOP 正文保留）+ 末尾追加生成节 `## Team Roster (market-generated)`：表列 `agent_id | name(zh/en) | role`，逐行来自 members 列，确定性排序（名册原序）。
- **成员 AGENTS.md** 头含团队归属行（§2）；成员不承载调度契约（语料铁律「主理人中转、禁直连」原文保留即够）。
- **全有或全无**：团队安装 preflight 一次性校验全部 id（§8）+ members 完整性 + 契约改写可完成（§4 B1）；任一失败 ⇒ 整团拒装，零变更。
- **ledger**：`market/activations.json`（新状态清单，非锁文件，I-B）记 `{listing_id, kind, agent_ids[], lead_agent_id?, workspace_paths[], source_sha256, missing_skills[], persona_frontmatter, personaWarnings[], installed_at}`；审计行经 `audit.log`（SPEC-004 通道）记 listing.id ↔ agent_ids。
- 语料实例（试点）：SoftwareCompany 团 = lead software-team-lead + 4 成员（software-product-manager / software-architect / software-engineer / software-qa-engineer），memberCount=5，lead promptFile 指向 software-team-lead.md（211 行，SOP 含快速模式/BugFix/标准 SOP 路由与 IS_PASS≤2 轮门禁）。

### 3.1 extra.members wire 形状（canonical，t8 钉死；F8）

**canonical = 索引/RPC 输出的已解析数组 `listing.extra.members`**（`list[dict]`），由源适配器 `_members_of`（`src/opensquilla/market/sources/base.py:596-629`）在映射期解析、`base.py:1010` `extra["members"]=members` 落盘；`market.info` 经 `listing.to_payload()` 逐字透传（I3，`read_surface.py:464`）。**GUI 直接消费此数组，不再解析原始字符串列**（F8 根因：前端曾自行拆 ` ;; `/`|` 字符串）。

- **完整形**（每成员）：`{ref, role, name, profession, prompt_file, avatar}`。键语义与可缺性（确定性，源自 `base.py:596-629`）：
  - `ref`：名册源 id（`[marker]` 前部分 strip）；除 malformed 外恒在。
  - `role`：`lead`|`member`（`[marker]` 内）；**源段无 `[marker]` 时缺**（`base.py:616-617` 仅置 ref）。
  - `name`：marker 后尾部显示名，否则次管道单元格 `bits[0]`；源空则缺。
  - `profession`：第二管道单元格 `bits[1]`（语料职责/profession 列）；`len(bits)≤1` 则缺。
  - `prompt_file`：`bits[2:]` 中首个以 `/` 开头者（`setdefault`，`base.py:624-625`）；无则缺。
  - `avatar`：`bits[2:]` 中首个 `.png`/`.jpg` 结尾者；无则缺。
  - **malformed 段**（head 以 `[` 开头）⇒ `{"raw": "<原段>"}`（`base.py:604-606`）；占位单元格 `[]`（`_MEMBER_TEXT_RE` 不命中）⇒ 跳过不计成员。
- **遗留镜像（非消费目标）**：`extra.member_json`（`json.dumps(members)` 字符串，`base.py:1011`）与 `extra.member_count`（`base.py:1014`）为兼容保留；**GUI/安装期一律读 `extra.members` 数组**，不读 member_json、不读原始 CSV 列。安装期消费方 `agent_install.py:777` `entry.get("prompt_file")` 即从此数组取。
- **精确 JSON 例**（中立 demo team，完整形 + 可缺键演示）：
  ```json
  "extra": {
    "members": [
      {"ref": "demo-lead", "role": "lead", "name": "Demo Lead", "profession": "Delivery", "prompt_file": "/plugins/demo-squad/agents/demo-lead.md", "avatar": "/plugins/demo-squad/avatars/lead.png"},
      {"ref": "demo-dev", "role": "member", "name": "Demo Dev", "profession": "Engineer", "prompt_file": "/plugins/demo-squad/agents/demo-dev.md"},
      {"ref": "demo-qa", "role": "member", "name": "Demo QA", "prompt_file": "/plugins/demo-squad/agents/demo-qa.md"}
    ],
    "member_count": 3
  }
  ```
  （demo-dev 缺 avatar、demo-qa 缺 profession/avatar ⇒ 前端必须容忍可选键缺失，不得假设五键恒在。）
- **验收**：`test_spec008_members_wire`——中立 fixture 断言 `extra.members` 为已解析数组、键集合与可缺性按上表、malformed→`{raw}`、`[]` 跳过；GUI 消费路径不触碰 member_json/原始字符串。

## 4. 源平台团队契约确定性改写（安装期，规则表）

对象：lead 语料中的调度契约（语料实例：software-company，源平台 WorkBuddy 语法家族——TeamCreate / Agent 工具 name+subagent_type 命名）。**只改调度动词与参数语法，SOP 正文逐字保留**；纯文本变换、无 LLM 参与、幂等。

| 规则 | 源模式（安装期文本） | 确定性改写 | 保留不变量 |
|---|---|---|---|
| R1 | 整行含 `TeamCreate` 且含创建义务词（`必须`/`只能`/`严禁`）——如铁律行「团队创建（TeamCreate）必须且只能由主理人执行，严禁委派任何成员创建团队」 | 整行替换为固定句：「团队已由市场安装期预建（lead 与全体成员已注册）；主理人直接使用 sessions_spawn 调度成员，不得再次创建团队或委派成员创建团队。」 | 铁律的「禁委派创建」语义保留 |
| R2 | 其余行中的 `TeamCreate` 词元（流程图/步骤节点） | 词元替换为 `团队已预建` | 图结构/步骤序不变 |
| R3 | **spawn 语法指导行**：整行同时提及 `name` 与 `subagent_type` 作为**参数说明**（CRITICAL 命名块，如「Agent 工具 name 参数=成员 Agent ID、subagent_type 同值」），**且本行 `_DISPATCH_LITERAL_RE` 零命中**（t8 消歧守卫，F2；见 §4.1）。**不含** per-member 派发字面量行（那属 R4 域） | 整行替换为固定句：「调度成员一律使用 sessions_spawn(agent_id=<名册中的 agent_id>, task=<完整上下文>)；agent_id 必须取自团队名册。」 | 成员 id 集合不变；指导行整行替换、字面量行交 R4 逐 id 改写 |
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

### 4.1 R3/R4 判别 golden 向量（t8 消歧，F2）

**根因**：现实现 `rewrite_team_contract`（`src/opensquilla/market/agent_install.py:297-334`）R3 条件为 `if "name" in line and "subagent_type" in line`（`:323-324`）——**无派发字面量判别**，把含 `name:"<id>"`/`subagent_type:"<id>"` 的 per-member 派发行也整行替换为 R3_SENTENCE，吞掉 R4 应逐 id 改写的字面量（F2）。t2 旧措辞「及四条点名行」即此误匹配的来源，已删。

**判别规则（确定性）**：R3 触发 ⇔ （行含 `name` 且含 `subagent_type`）**且** `_DISPATCH_LITERAL_RE`（`agent_install.py:112-114`：`(?<![A-Za-z0-9_])(name|subagent_type)\s*[:=]\s*["']?([A-Za-z0-9_.\-]+)["']?`）在本行**零命中**。有字面量命中 ⇒ 跳过 R3，落 R4（`:326-328` 逐 id 替换 `agent_id:"<roster_map[id]>"`）+ R2/R5/R6。B1 pre-pass（`:311-316`）仍先校验全部字面量 id ∈ 名册。

- **正例（R3 触发，整行替换）**：
  - before：`子任务命名 CRITICAL：Agent 工具的 name 参数=成员 Agent ID、subagent_type 同值。`
  - 判别：`name` 后接「参数=」非 `[:=]` 紧邻 ⇒ 正则零命中；`subagent_type` 后接「同值」⇒ 零命中。
  - after：`调度成员一律使用 sessions_spawn(agent_id=<名册中的 agent_id>, task=<完整上下文>)；agent_id 必须取自团队名册。`
- **反例（R3 禁触发，落 R4）**：
  - before：`name:"software-architect", subagent_type:"software-architect"`
  - 判别：两处字面量命中 ⇒ R3 守卫不通过。
  - after（R4，roster_map["software-architect"]="software-architect"）：`agent_id:"software-architect", agent_id:"software-architect"`
- **混合行 golden（prose + 字面量同行；禁整行替换）**：
  - before：`调用 Agent 工具派发（如 name:"software-engineer"），subagent_type 同值，等待成员完成。`
  - 判别：含字面量 `name:"software-engineer"` ⇒ R3 不整行替换；逐规则：R4 改字面量、R6 改「Agent 工具」、R5 改「等待成员完成」，prose 保留。
  - after：`调用 sessions_spawn 工具派发（如 agent_id:"software-engineer"），subagent_type 同值，调用 sessions_yield()（无 session_key）结束本轮，等待推送的会话事件。`
  - 断言：原 prose 骨架（「调用…派发（如…），subagent_type 同值，」）逐字保留，仅调度动词/字面量/等待短语被替换；**不得**整行变为 R3_SENTENCE。
- **幂等（B5 保持）**：R3_SENTENCE 不含 `name`/`subagent_type`/`TeamCreate`；R4 输出 `agent_id:"…"` 不含 `name`/`subagent_type` 词元 ⇒ `rewrite(rewrite(x))==rewrite(x)` 逐字节成立。
- **验收**：`test_spec008_r3_disambiguation`——上三向量逐字节 before/after 断言 + 混合行 prose 保留断言 + 幂等断言；中立 fixture 用 demo 名册（demo-lead/demo-dev/demo-qa），语料 software-company 向量仅 fork-local 复跑。

## 5. missing_skills 标记（不伪造能力）

- **来源**：frontmatter `skills:` 列表（SPEC-007 §1：103 份含 skills）。
- **index build 期（t8 钉死计算位置/形状，F1；详见 §5.1）**：在 `build_catalog` 合并+digest stamped 后的全目录 pass 计算（`src/opensquilla/market/sources/base.py:1706`，seen_ids 合并循环 `:1779-1835` 之后）——skill id 集与规范化碰撞均须跨源全目录才可知。逐 persona frontmatter `skills:` id 查 built catalog 的 kind=skill listing 标识集（与安装期 `catalog_skill_ids()` 同口径，`transaction.py:1202`）；未命中者记 `listing.extra.missing_skills`（list[str]，升序去重，新约定键，I3 兼容，SPEC-001 正文不动）。**现实现缺口**：全 src 无 build 期写入端（`missing_skills_for` 仅安装期读 `extra.missing_skills`，`agent_install.py:426-439`），由实现任务按本节补齐。
- **安装期**：人格照常安装（人格先装裁决）；安装结果 `data.missingSkills[]` 回传；`audit.log` 行记录；AGENTS.md 生成头加声明行「声明技能当前市场未提供: <ids>」（§2）。
- **禁止**：不合成 stub 技能、不自动安装近似名技能、不静默丢弃引用、不在人格文本中伪造能力声明。自动补装决策延后（用户裁决），本 SPEC 只标记。
- 语料实例：AiShifu frontmatter skills=[ai-shifu-course-creator, ai-shifu-learning-report]；AIShifuExpert skills=[ai-shifu-course-creator]——市场侧无对应 skill listing 时全部进 missing_skills。

### 5.1 index-time missing_skills 钉死（F1；安装前 GUI 徽标数据源）

- **计算位置**：`build_catalog`（`base.py:1706`）末段、全部草稿合并与 S-A digest stamped（`:1784-1792`）之后，对最终 expert/team payload 集一次性计算（跨源全目录）。不在 LocalSource 单源映射期算（单源看不到全目录 skill 集）。
- **输入**：①built catalog 中 `kind=skill` 的 listing 标识集 `skill_ids`（与安装期 `transaction.py:1202` `catalog_skill_ids()` 同一口径）；②每 expert/team listing 的人格 frontmatter `skills:` 列表——expert 读 `artifact.ref`/`description_file` 指向的 md；team 读 lead md **并** `extra.members[].prompt_file` 各成员 md（root 可得，`base.py:777` 已以 root 读正文做 tie-break，同机制读 frontmatter）。
- **形状**：`extra.missing_skills = sorted(set(所有 persona frontmatter skills) - skill_ids)`（list[str]，升序去重；team 为 lead+成员并集）。无缺失 ⇒ 空数组 `[]`（键恒在，便于 GUI 统一渲染）。
- **精确 JSON 例**（中立 demo expert，声明两技能、catalog 仅含其一）：
  ```json
  {"id": "expert.demo.code-reviewer", "kind": "expert",
   "extra": {"missing_skills": ["demo-lint-pack"]}}
  ```
  （frontmatter skills=[demo-review-pack, demo-lint-pack]，catalog skill 集含 demo-review-pack ⇒ 仅 demo-lint-pack 缺失。）
- **GUI 徽标数据源**：`market.info` → `item.extra.missing_skills`（`read_surface.py:464` `listing.to_payload()` 逐字透传 extra）。search 紧凑行 `_row`（`read_surface.py:287-299`）**不含 extra** ⇒ 徽标走 info，不在 search 行新增字段（保持 SPEC-006 search 行契约）。
- **与安装期一致**：安装期 `missing_skills_for`（`agent_install.py:426-439`）= index-time `extra.missing_skills` ∪ 安装时 frontmatter 复检；两处口径同源，安装结果 `data.activation.missingSkills`（§9.1）与 index extra 一致（A5）。
- **验收**：`test_spec008_index_missing_skills`——中立 fixture：两源（local A 含 skill demo-review-pack、local B 含 expert 声明 [demo-review-pack, demo-lint-pack]）⇒ build 后 expert.extra.missing_skills=["demo-lint-pack"]（跨源 skill 集生效）；team fixture lead+成员 skills 并集去重升序；无缺失 ⇒ []。

## 6. 热语义与更新路径

- **安装即生效（不重启）**：网关进程内 `create_agent` → 内存 config 同步更新 + TOML 原子落盘；`agents.list` 立即可见（`registry.py:42-47` 活读无缓存）；`restart_required=True` 仅标志（spike ①）。市场模块运行于网关进程内（SPEC-006 `gateway/rpc_market.py`），进程内 Python API 正合路径。
- **新会话载入人格**：`entry.workspace` 引用目录活读注入（`scope.py:100-120`；`runtime.py:10162-10168`）；`_assemble_prompt` 返回 str 或 (base, dynamic_suffix) 元组，消费方拼接（`runtime.py:10114,10346-10348`；`src/opensquilla/engine/turn_runner/prompt_assembler_stage.py:468-482`）。spike ②。
- **既有会话冻结快照 = 上游设计（文档明示）**：快照键 `(agent_id, session_key, bootstrap_context_mode or "full")`（`runtime.py:10140-10149`），首轮后存 BootstrapSnapshot（`runtime.py:10187-10191`，初始化 :5146）。改盘对同键既有会话**不生效**；新键活读。市场安装/更新不保证改写运行中会话的人格——这是上游冻结语义，非市场缺陷。
- **更新路径（captain 硬事实 3）**：安装后人格更新必须走 `agents.files.set` RPC（`src/opensquilla/gateway/rpc_agents.py:227-268`，scope=operator.admin，params agentId/name/content）——其 finally 无条件调 `turn_runner.invalidate_profile_snapshot(agent_id)`（`rpc_agents.py:258-264`；`runtime.py:5371-5382`），既有会话解冻、下轮活读；MEMORY.md/memory.md 另调 invalidate_memory_snapshot（`rpc_agents.py:265-268`）。裸写盘只对新会话生效。v3 安装是一次性写入，本节为更新语义契约。
- **卸载即生效**：`delete_agent` 后全链路立即拒绝（§7；spike ④）。

### 6.1 已知边界（known-issues，v3 接受的上游限制）

- **F3 — 团队 lead 自动 post-yield 父合成 wake 失败（low；上游已知边界，v3 不修）**：
  - **现象**：团队 lead 在 `sessions_yield` 后由**自动** post-yield 父合成 wake 路径驱动时，任务组以 `task_group.failed` 终止，错误 `ModeResolutionError("host_capability_required")`（t6/t12 真机复验复现）。
  - **机制**：模式解析要求 `RunMode.FULL` 必带 host_execute 能力——`desired_mode is RunMode.FULL` 且 `not host_execute` 即 `raise ModeResolutionError("host_capability_required")`（`src/opensquilla/gateway/boot.py:5147,5157-5159`；`ModeResolutionError` 来自 `src/opensquilla/sandbox/mode_resolver.py`，`boot.py:5144` import）。host_execute 取自 envelope.metadata 的 principal_host_execute（`boot.py:1225-1238` `_task_runtime_envelope_host_execute`）；win32 sandbox `not_setup` ⇒ 自动合成 wake 的 envelope 不携带 host.execute 能力 ⇒ FULL 模式解析失败。非 FULL 路径另查 `current_sandbox_capability_report`，不可用则 `ModeResolutionError("sandbox_unavailable")`（`boot.py:5161-5163`；`src/opensquilla/sandbox/setup_runtime.py`，`boot.py:5145` import）。
  - **交互路径正常**：lead **交互式**合成（用户消息驱动）团队工作流可用——t12 smoke3c PASS（lead 新合成 319 字；lead→PM 真模型 PRD→completion→交互汇总）。即市场团队契约（§3/§4）的 spawn→yield→交互汇总主路径不受影响；受限的仅是无人值守的自动 post-yield 合成 wake。
  - **处置**：v3 **接受为上游已知边界**——engine/sandbox 属红线禁改（团队硬约束：只用公共 API），不在 v3 修。**未来上游 PR 候选**：engine `mode_resolver`/sandbox host_execute 接线——为自动合成 wake 路径补 host.execute 能力，或在该路径降级模式（FULL→SAFE）以避免 `host_capability_required`。
  - **证据口径**：t6/t12 真机复验报告（v3 evidence 取证工件，fork-local，**不入上游 PR**；以相对/泛化描述引用，不写本地绝对路径）。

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
  4. **规范化碰撞**：两个不同 listing.id 规范化后同值（如 `expert.foo.bar` 与 `expert.foo-bar`，stem 经 lowercase+dots→dashes 同值 `foo-bar`；128→64 截断碰撞同理）⇒ 双方均拒。
- **拒装形态**：`{ok:false, diagnostics:[{phase:"ACTIVATE", code:"AGENT_ID_CONFLICT", agentId, conflictsWith}]}`（SPEC-006 响应包络）；团队整团拒装（§3 全有或全无）。
- **index build 期预警（非拒装；t8 钉死形状，F1；详见 §8.1）**：在 `build_catalog` 合并后全目录 pass，按 `persona_agent_id(listing.id)`（`agent_install.py:197-199`，§1 规范化）对 expert/team payload 聚类；碰撞簇（同 agent_id 的不同 listing.id，含 normalize→main 者）各 listing 记 `listing.extra.id_collision_with`（list[str]，**其他**碰撞方 listing.id，升序去重），listing 保留（数据审计风格）；拒装发生在安装 preflight。**现实现缺口**：全 src grep `id_collision|collision_with` 0 命中，由实现任务按本节补齐。
- 常量名 `AGENT_ID_CONFLICT_CHECK`（与 SPEC-003 `NAME_CONFLICT_CHECK` 同风格）。

### 8.1 index-time id_collision_with 钉死（F1；安装前 GUI 徽标数据源）

- **计算位置**：`build_catalog`（`base.py:1706`）合并后全目录 pass（与 §5.1 同段，跨源）。
- **算法（确定性）**：对每个 expert/team listing 计 `aid = persona_agent_id(listing.id)`（去 kind 前缀 → `normalize_agent_id`，`agent_ids.py:12-18,22-33`）；按 `aid` 分组；组内 listing 数 >1 ⇒ 互为碰撞方；`aid == "main"` 者亦标记（与内置 main 冲突，安装必拒）。每 listing 的 `extra.id_collision_with = sorted(set(组内其他 listing.id))`（不含自身）。无碰撞 ⇒ `[]`（键恒在）。
- **形状**：list[str]，元素为**其他碰撞方的 listing.id**（带 kind 点前缀，如 `expert.foo-bar`），升序去重。
- **精确 JSON 例**（中立 demo：`expert.foo.bar` 与 `expert.foo-bar` 规范化后同为 `foo-bar`）：
  ```json
  {"id": "expert.foo.bar", "kind": "expert", "extra": {"id_collision_with": ["expert.foo-bar"]}}
  {"id": "expert.foo-bar", "kind": "expert", "extra": {"id_collision_with": ["expert.foo.bar"]}}
  ```
  （128→64 截断碰撞同理：两长 id 截断后同值 ⇒ 互标。）
- **GUI 徽标数据源**：`market.info` → `item.extra.id_collision_with`（同 §5.1，走 info 不走 search 行）。徽标提示「安装将因 id 冲突被拒」，但 listing 在索引中保留（预警非拒装）。
- **与安装 preflight 一致**：安装期 §8 四级比对（main/registry/批内/规范化碰撞）拒装 `AGENT_ID_CONFLICT`；index-time 预警只覆盖**规范化碰撞**（跨 listing 静态可知），registry 现存/批内碰撞仍由安装 preflight 动态判（index 无法预知运行时 registry）。
- **验收**：`test_spec008_index_id_collision`——中立 fixture：`expert.foo.bar`+`expert.foo-bar` ⇒ 互标 id_collision_with；截断碰撞对 ⇒ 互标；normalize→main 者标记；无碰撞 ⇒ []；跨源碰撞生效。

## 9. surfaces 增量（CLI/RPC/GUI；不改 SPEC-006 正文）

- **CLI**：`sq market install <id>` 对 kind=expert|team 执行本 SPEC 激活（语义扩展见 §0）；`uninstall` 对称（§7）。不新增 CLI 动词；退出码沿用 SPEC-006（0/1/2/3）。install 输出增 activation 块（§9.1 canonical 形状）；`sq market info <id>` 增激活预览 `activationPreview`（§9.4）——增量字段，不改既有字段语义。**离线 CLI 语义（t8 钉死，F6；详见 §9.3）**：离线 install expert/team = 写人格目录 + config.toml `[[agents]]`（进程外，运行中网关不热见，结果带 restart_required 注记）；`AGENT_REGISTRY_UNAVAILABLE` 仅在线 RPC registry 未接线路径。
- **RPC**：复用 SPEC-006 既有 `market.install/market.uninstall`（`gateway/rpc_market.py`，@_d.method 装饰器风格 `gateway/rpc_skills.py:922`）；响应包络 `{"ok":bool,"data":{...}}`（`rpc_market.py:91,95` = `{"ok":result.success,"data":result.to_dict()}`），**激活块嵌套于 `data.activation`**（canonical 形状钉死见 §9.1，F7）。**不新增 RPC 方法、不新增 HTTP 端点**（I-A）。
- **会话入口（供 t5 直接引用，captain 硬事实 5 / spike ⑤）**：`sessions.create` 参数 `{agentId(默认 main), kind:"cli"|"webchat"(web→webchat，其他→DEFAULT), message?, displayName?, session_key?, model?, provider?, authProfile?, workspaceId?}` → `{key, sessionId, seededMessage?}`。入口 `src/opensquilla/gateway/rpc_sessions.py:3300-3310` → `session_lifecycle.py:149-245`；scope=operator.write；agent 存在性经 `_agent_registry_has`（`rpc_sessions.py:3074`）；未注册 → `agent.not_found`（`session_lifecycle.py:223-228`）；响应包装 `created_session_to_v4`（`session_lifecycle.py:342-348`）。
  - `session_key` 仅 webchat 草稿：须 owner、前缀 `agent:<aid>:webchat:`、后缀 `[a-zA-Z0-9_-]{1,128}` ≠default、**禁与 message 同用**；有 message ⇒ `seededMessage:true`。
  - **键约定**（`rpc_sessions.py:2550-2557` `_create_session_key`，`uuid4().hex[:8]`，本人回源核验）：cli→`agent:<aid>:cli:<8hex>`；webchat→`agent:<aid>:webchat:<8hex>`；无 kind→`agent:<aid>:<8hex>`；spawn→`agent:<aid>:subagent:<8hex>`（不经 sessions.create，`src/opensquilla/session/keys.py:109-113`）。
- **GUI agent 选择器**：读既有 `agents.list`——market 激活的 agent 自动出现（`type:"custom", isBuiltin:false`，`registry.py:190-205`），无需新端点。「与专家对话」= `sessions.create{agentId, kind:"webchat", message?}`。WebUI 市场页仍属 SPEC-006 非目标（阶段 E 可选）；本节只定契约面。

### 9.1 activation wire 形状（canonical，t8 钉死；F7）

**canonical = 后端现形 `result.activation`，wire 路径 `response.data.activation`**（CLI 同：`{"ok":…,"data":result.to_dict()}`，`market_cmd.py:82-83`）。**前端 `activationOf` 必须读此嵌套形状**（F7 根因：前端曾读扁平/错误键）。

- **序列化（确定性，`transaction.py:519-570`）**：`MarketOperationResult.activation: dict[str,Any]=field(default_factory=dict)`（`:545-548`）；`to_dict()`（`:550-570`）`:568-569` `if self.activation: payload["activation"]=dict(self.activation)` ⇒ **activation 为空 dict 时键不出现**（skill/plugin 操作 wire 形状不变，零回归）。
- **activation 内部键（`agent_install.py:1059-1078` install / `:1150-1157` uninstall）**：
  - `agentIds: list[str]`——**恒在**（即使 `[]`）；install=激活序（成员先、lead 后），uninstall=卸载序（成员先、lead 后）。
  - `missingSkills: list[str]`——**恒在**（即使 `[]`）；升序去重（§5.1 口径）。
  - `personaWarnings: list[str]`——**恒在**（即使 `[]`）；install=预算截断/文件缺失等（§2），uninstall 恒 `[]`。
  - `leadAgentId: str`——**仅 team 出现**（`lead_plan is not None`）；expert 缺。
  - `memberAgentIds: list[str]`——**仅 team 出现**；`=[aid for aid in agentIds if aid != leadAgentId]`；expert 缺。
  - 「空时不出现」精确口径：**仅 `leadAgentId`/`memberAgentIds` 按 kind 条件出现**；`agentIds`/`missingSkills`/`personaWarnings` 三键恒在（空数组也出现）；整个 `activation` 键仅在非空（expert/team 操作）时出现。
- **精确 JSON 例**：
  - expert install（无缺失技能/无警告）：
    ```json
    {"ok": true, "data": {"success": true, "operation": "install", "listingId": "expert.demo.code-reviewer", "kind": "expert",
      "activation": {"agentIds": ["demo-code-reviewer"], "missingSkills": [], "personaWarnings": []}}}
    ```
  - team install（有缺失技能 + 预算警告）：
    ```json
    {"ok": true, "data": {"success": true, "operation": "install", "listingId": "team.demo-squad", "kind": "team",
      "activation": {"agentIds": ["demo-squad-dev", "demo-squad-qa", "demo-squad-lead"],
        "leadAgentId": "demo-squad-lead", "memberAgentIds": ["demo-squad-dev", "demo-squad-qa"],
        "missingSkills": ["demo-lint-pack"], "personaWarnings": ["persona_body_exceeds_injection_budget"]}}}
    ```
  - skill install（**activation 键不出现**，wire 不变）：
    ```json
    {"ok": true, "data": {"success": true, "operation": "install", "listingId": "skill.demo-pack", "kind": "skill"}}
    ```
- **验收**：`test_spec008_activation_wire`——expert/team/skill 三例逐键断言（含空数组恒在、leadAgentId/memberAgentIds 仅 team、skill 无 activation 键）；前端 activationOf 消费 `data.activation` 路径断言。

### 9.2 installable_kind 扩展 expert|team（t8，F4；规范性扩展 SPEC-001，同 SPEC-007 §7 扩展 SPEC-002 模式）

**语义扩展**：`kind=expert|team` 由「persona 不可直接 install」（SPEC-001 旧口径）改为「可安装的人格 listing」，激活语义见 §0–§8。本節规范性扩展 SPEC-001 的 kind/installable 约定，**不改 SPEC-001 批准正文**（增量扩展，同 SPEC-007 §7 扩展 SPEC-002 §2.6 的模式）。

- **扩展点（`src/opensquilla/market/contracts.py`）**：
  - `ListingKind.installable_kind` property（`:241-245`）现 `return self in (SKILL, PLUGIN)` ⇒ 扩为 `self in (SKILL, PLUGIN, EXPERT, TEAM)`；docstring（`:232-233`「expert and team … can never be installed directly」）须同步改写。
  - `is_installable(listing)`（`:1105-1122`）：kind.installable_kind 门 → artifact 非 None → `HEX64_RE.match(sha256)` → CITE 模式查 `CITE_REF_RE(ref)` → 否则 url|ref 非空。扩展后 persona listing 经此门自然 `installable=true`（前提：built index 带有效 artifact，见下）。
  - I2 parse 门（`:966-990`）：installable kind 无 artifact ⇒ append 诊断 `LISTING_ARTIFACT_MISSING`（文案「an installable listing (kind skill|plugin) requires an artifact」须扩 `skill|plugin|expert|team`）；sha256 非法 ⇒ `LISTING_ARTIFACT_SHA256_INVALID`。**注意：I2 门是 append 诊断到 sink，非硬拒**。
- **artifact stamped（关键，`base.py:1073-1080` + `:1784-1792`）**：映射期 persona 草稿建 `artifact{mode:"bundle",ref:description_file,sha256:""}` 后因 sha256 空删除（「digest lands at index-build time」）；`build_catalog`（`:1784-1792`）对**全部草稿（含 expert/team）** `_digest_for(draft,sources)` stamp S-A digest → `payload["artifact"]={mode:bundle,ref,sha256:digest}` → `Listing.try_from_payload` 重解析。⇒ **built index 中 persona listing 带有效 artifact**，`is_installable` 自然 true；pre-stamp 草稿期的 transient `LISTING_ARTIFACT_MISSING` 在 stamp 后消失（最终 built listing 必须带有效 artifact，否则视为 build 缺陷）。
- **read_surface 投影 installable=true**：`read_surface.py:298`（search `_row`）与 `:469`（info `data[0]`）`"installable":listing.installable` ⇒ 扩展后 expert/team 行 `installable=true`（无需改投影代码，property 扩展即生效）。
- **lint 同步**：`_tools/spec_lint.py:688` `INSTALLABLE_KINDS` 常量须扩 `expert|team`（与 contracts 一致）。
- **验收**：`test_spec008_installable_kind`——中立 persona fixture build 后 `listing.installable==True`、search/info 行 `installable==true`、artifact.sha256 为 64-hex；skill/plugin 回归不变；spec_lint INSTALLABLE_KINDS 含四 kind。

### 9.3 离线 CLI 激活语义（t8 钉死，F6）

**现实现缺口**：`transaction.py:1178-1204` `_install_agent_listing`（docstring `:1183-1184`「offline surfaces without an agent registry refuse instead of half-installing」）`:1190-1196` `self._agent_registry is None` ⇒ `_refused` + `registry_unavailable_diagnostic`；`_uninstall_agent_listing`（`:1206-1227`，`:1213-1219`）同。`registry_unavailable_diagnostic`（`agent_install.py:174-182`）hint「Run the install through the gateway (market.install RPC)」。CLI `_build_service`（`market_cmd.py:86-116`）仅 `actor="cli"`、无 registry ⇒ 现离线 CLI install expert/team 被拒。**t8 规范翻转此设计**：

- **离线 install expert/team = 写人格目录 + config.toml `[[agents]]`（进程外）**：
  - 人格目录：与在线同（§2 三件套，market 拥有目录，引用式 workspace）。
  - 注册：经**公共 config-store API** `persist_config(restart_required=True)`（`src/opensquilla/onboarding/config_store.py:910-1039`；与 `registry._persist` 同 API，`registry.py:166-175`）写 config.toml `[[agents]]` 条目（id/name/workspace/enabled 等，§1 映射）。**禁直写 TOML 字符串、禁改 hub/engine 内部**（I-A）。
  - **运行中网关不热见**：网关内存在册（`AgentRegistry` 内存 config.agents），boot 才读 TOML ⇒ 离线写入对运行中网关不可见，须重启加载。**结果 message 禁「(hot, no restart)」**（在线 `agent_install.py:1074-1076` 文案），改 restart 注记（如「Activated N agent(s) … (offline; restart required to load)」）。
  - ledger `market/activations.json` 照写（§3，I-B）；审计行经 audit.log。
- **离线 uninstall 对称**：从 config.toml 移除 `[[agents]]` 条目（公共 persist_config）+ 删人格目录 + 镜像（§7）；restart 注记同。
- **`AGENT_REGISTRY_UNAVAILABLE` 仅在线 RPC 路径**：在线 `market.install`/`market.uninstall` RPC 而 registry 未接线（误配）⇒ 保留此诊断（`agent_install.py:86,174-182`）；**离线 CLI 不再以此拒装**（改走 TOML 路径）。hint 文案须改（不再把离线 CLI 列为 unavailable 场景）。
- **验收**：`test_spec008_cli_offline_activation`——离线 fixture（无 registry）install expert/team ⇒ config.toml 出现 `[[agents]]`、人格目录存在、结果 message 含 restart 注记且不含「(hot, no restart)」、activations.json 写入；uninstall 对称移除；在线 RPC registry=None ⇒ AGENT_REGISTRY_UNAVAILABLE。

### 9.4 info 激活预览 activationPreview（t8，F6）

- **位置**：`read_surface.py:442-474` `info_listing`，`item=listing.to_payload()`（I3 逐字）+ `data[0]={riskMarkers,sourceResolution,installable}` ⇒ **增 `activationPreview`（仅 expert/team）**。
- **形状**：`activationPreview = {agentIds, leadAgentId?, memberAgentIds?, missingSkills, idCollisionWith}`——安装前预览（与 §9.1 activation 同键风格，但**预览态**：missingSkills 取 index-time `extra.missing_skills`（§5.1）、idCollisionWith 取 `extra.id_collision_with`（§8.1））。**离线可算（无需 registry）**：agentIds 由 `persona_agent_id(listing.id)`（§1）静态推导，team 由 `extra.members`（§3.1）推导 lead+成员。
- **精确 JSON 例**（中立 demo team）：
  ```json
  {"ok": true, "data": [{"installable": true, "activationPreview": {
    "agentIds": ["demo-squad-dev", "demo-squad-qa", "demo-squad-lead"],
    "leadAgentId": "demo-squad-lead", "memberAgentIds": ["demo-squad-dev", "demo-squad-qa"],
    "missingSkills": ["demo-lint-pack"], "idCollisionWith": []}}]}
  ```
- **GUI 数据源**：安装前徽标/预览读 `info.data[0].activationPreview`（missingSkills/idCollisionWith 徽标）；安装后读 `data.activation`（§9.1）。两者键风格一致，前端可复用渲染。
- **验收**：`test_spec008_info_activation_preview`——expert/team info 含 activationPreview（agentIds 静态推导正确、team lead/member 拆分、missingSkills/idCollisionWith 取自 extra）；skill/plugin info 无 activationPreview；离线（无 registry）可算。

### 9.5 `market.outdated` 的 `installed` 快照 × persona 安装态（t-r3 加性，详见 SPEC-006 §3.2）

**真值表**（同一响应：`data` = overdue 子集，`data.installed` = hub lockfile 全量快照）：

| 场景 | lockfile | `data`（overdue） | `data.installed` |
|---|---|---|---|
| 已装 up-to-date skill/plugin | 有条目（含注解） | 不出现 | **出现**（`metadataOnly=false`，digest=已装摘要） |
| 已装 SkillHub metadata-only skill | 有条目（无 artifact） | 恒不出现（无 pin 可比） | **出现**（`metadataOnly=true`） |
| 已装条目且索引 pin/revision 变化 | 有条目 | 出现（`digest-changed`/`revision-advanced`） | 同时出现（digest 仍为**已装**值） |
| 卸载成功 | 条目消失 | 消失 | **消失** |
| 已激活 expert/team | **无条目**（activation ledger `market/activations.json`） | 不出现 | **不出现** |

- **语义边界**：`installed` 只表达"hub lockfile 里有安装记录"，不表达 persona 激活态。expert/team 的安装态唯一真相仍为 activation ledger 与 install 响应的 `data.activation`（§9.1）；GUI 的按钮/徽章对 persona 读 activation，对 skill/plugin 读 `installed`。
- **卸载入口**：skill/plugin 的 `installId` 取自 `installed[].installId`；历史 v1 条目无 hub install_id 时该键不出现，UI 回落 listingId（market 层按锁条目身份派生链解析到 hub 存储键）。persona 卸载用 listing id 走 activation 路径（§7）。
- **同一 listingId 多条目（r1 修复，F4）**：锁文件可能残留同一 listing 的两条安装记录（重装/迁移遗留）。快照按 `(installed_at, storageKey)` 取最新一条发布（**last install wins**），保证 `installed` 每个 `listingId` 至多一行；卸载最新条目后旧条目按同一规则接替，徽章与快照保持一致。
- **验收**：`test_market_outdated_installed`（tests/market）覆盖表内前四行（up-to-date、metadata-only、overdue 并存、卸载消失，含"空 lock ⇒ installed==[]"）；persona 行由 `test_spec_008_activation` 既有断言"persona 安装后 `skills-lock.json` 不存在"（`:615-616,642`）+ 空 lock 快照为空共同钉死；快照**不按 kind 过滤**：凡 hub lockfile 有记录即出现（服务端全 kind 读），expert/team 不出现仅因其安装态不写 lockfile（走 activation ledger）；前端按 `kind` 自行决定用 `installed` 还是 `activation`。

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
| A12 | SPEC-007 §7 条款4（**五元组**，t8 修订+用户裁决 m03754 扩键含职业+captain 事实更正 m00404/m00409+⟨t11⟩ 回填 m00533）：AiShifu/AIShifuExpert（zh+en+profession 全同，真重复）仍合并单卡、AIShifuExpert 进 extra.alias（**条款4 合并清单仅此 1 条** `expert.aishifuexpert→expert.aishifu`，residual_composite_clusters={}）；Mia/Morgan 对（zh 各异 en 同）**保留不合并**（稳定）；FBSir×7（zh+en 全同=福帮手/FBSir、profession_zh 各异）**五元组下全保留不合并**，继由 L-CURATED 剔 3 低值 id（fbsirmomdialogueexpert/fbsirbeikeyi/liuxueyanxueexpert）⇒ FBSir 品牌最终 5 卡（董秘助手/长文档写作与改稿专家/产业园招商专家/超级独董会 4 + 行业场景研究员 1，后者本不在簇）；omics 系（zh+en 全同 profession 各异）条款4 不合并、3 存活（其余 6 由条款1–3 去重）；**最终计数（真实语料 fork-local，deduper t11 `55247f4f3`、captain 复跑 tests/market 342 绿 exit0 full）：五元组 no-curated excluded={brand:70,broken:10,dupe:61,curated:0}/kept=379，+L-CURATED12 excluded={brand:70,broken:10,dupe:61,curated:12}/kept=367** | SPEC-007 §7（t8 修订）；base.py:1208-1230,1299+ |
| A13 | activation wire（C）：expert/team/skill 三 JSON 例逐键断言——data.activation 嵌套、agentIds/missingSkills/personaWarnings 恒在（空数组也出现）、leadAgentId/memberAgentIds 仅 team、skill 无 activation 键；前端 activationOf 读 data.activation | §9.1；transaction.py:545-548,568-569；agent_install.py:1059-1078,1150-1157；rpc_market.py:91,95 |
| A14 | members wire（D）：extra.members 为已解析数组、键集合/可缺性按 §3.1、malformed→{raw}、[] 跳过；GUI 不读 member_json/原始字符串 | §3.1；base.py:596-629,1010-1014；agent_install.py:777 |
| A15 | installable_kind（E）：persona build 后 installable==true、search/info 行 installable==true、artifact.sha256 64-hex；skill/plugin 回归不变；spec_lint INSTALLABLE_KINDS 含四 kind | §9.2；contracts.py:241-245,1105-1122,966-990；base.py:1784-1792；read_surface.py:298,469；spec_lint.py:688 |
| A16 | index-time missing_skills（F）：跨源 skill 集生效、team lead+成员并集去重升序、无缺失⇒[]；GUI 走 info.item.extra | §5.1；base.py:1706,1779-1835；agent_install.py:426-439；transaction.py:1202 |
| A17 | index-time id_collision_with（F）：规范化碰撞对互标、截断碰撞互标、normalize→main 标记、无碰撞⇒[]、跨源生效 | §8.1；agent_install.py:197-199；agent_ids.py:12-18,22-33；base.py:1706 |
| A18 | R3 消歧（G）：正例（指导行整行替换）/反例（字面量行落 R4）/混合行（prose 保留+字面量改写，禁整行替换）逐字节断言 + 幂等 | §4.1；agent_install.py:112-114,297-334 |
| A19 | CLI 离线语义（H）：离线 install expert/team⇒config.toml [[agents]]+人格目录+restart 注记（禁「(hot,no restart)」）+activations.json；uninstall 对称；在线 RPC registry=None⇒AGENT_REGISTRY_UNAVAILABLE；info activationPreview 离线可算 | §9.3,§9.4；transaction.py:1190-1196；config_store.py:910-1039；agent_install.py:174-182；read_surface.py:442-474 |
| A20 | L-CURATED（B）：sources.json 源级 exclude_ids 构建期剔除、reason=curated、excluded.curated 独立计数、管线末位；机制通用 demo id 不入仓具体清单 | SPEC-007 §8（t8 新增） |
| A21 | cite persona 解析（t-r3）：agency expert/team 由 pinned cite ref 激活成功（缓存后离线可复激活）；不可达/摘要不符拒装零变更并给可操作诊断；本地源根命中优先、行为不变 | §2.1；agent_install.py:647,673,714,794,1019,1170,1313；tests/market/test_agent_install_cite_persona.py |

测试命名 `test_spec008_*`（映射/人格分层/团队/改写/missing_skills/热语义/卸载/冲突/surfaces）；中立 fixture 示例：expert `demo.code-reviewer`、team `demo-squad`（lead `demo-lead` + 成员 `demo-dev`/`demo-qa`）。语料实例（software-company、AiShifu 对）断言只在 fork-local 审计复跑执行，不进上游 PR（ADR 0004 / SPEC-007 PR 中立注先例）。

## 11. 非目标

- 不做 per-agent 工具裁剪/技能自动补装（延后裁决）；不做 maxTurns 生效；不做运行中会话人格热替换（上游冻结语义）；不做 WebUI 市场页（SPEC-006 阶段 E）；不改 hub/engine 内部、不新增 HTTP 端点/RPC 方法。