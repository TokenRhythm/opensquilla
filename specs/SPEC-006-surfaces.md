# SPEC-006 · 市场命令面（CLI / RPC / TUI 消费层）

状态：APPROVED（2026-11-16 随 SPEC-000 批准；裁决引用 ADR 0003/0004）　版本：0.2　日期：2026-11-17
依赖：SPEC-001/002/004/005

## 1. CLI（命名定稿 `sq market`——Q3 裁决，ADR 0003；`sq skills` 已占用，不冲突）

| 命令 | 行为 | 关键选项 |
|---|---|---|
| `sq market index build <source...>` | 构建 catalog.json 到 `$OPEN_SQUILLA_HOME/market/` | `--out`, `--full`, `--source <path>`（local 根路径**仅此入口**，ADR 0004）, `--add-tap owner/repo` |
| `sq market search <q>` | 多分片检索（name/tags/summary/profession 子串，含各语言 i18n 表 + 排序 id 稳定） | `--kind`, `--limit 50`, `--json` |
| `sq market info <id>` | 单条详情 + 风险标记 + 来源解析预览 | `--json` |
| `sq market install <id>` | resolve→verify→consent→事务安装 | `--confirm-risk` |
| `sq market uninstall <id>` | 反查 lockfile 走 hub 卸载 | |
| `sq market outdated` | lockfile × catalog 比对 | `--json` |
| `sq market sources` | 列 tap/local/bundled 适配器与上次构建时间（local 仅显示用户显式登记项） | |

实现落点：新文件 `cli/market_cmd.py`；`main.py` 注册子命令（add_parser 一行级，不触碰现有逻辑）。

## 2. RPC 方法表（gateway，命名空间 `market.*`）

`market.index.build` / `market.search` / `market.info` / `market.install` / `market.uninstall` / `market.outdated` / `market.sources` —— 全部要求 scope（对齐 T3）；响应 `{ok, data|diagnostics}`，diagnostics 形状=SPEC-001 SkillDiagnostic 序列化（与现状同构，70 号文档 §3.1）。

注册位实证（本轮回源；全仓 `grep register_rpc_method` 于 `src/opensquilla/gateway/` **零命中** ⇒ 初稿写的"boot 的 `register_rpc_method` 表（12 处之一）"不存在，正确机制如下）：RPC 方法用**装饰器**注册——`@_d.method("skills.list", scope="operator.read")`（`gateway/rpc_skills.py:922`），scope 常量集中在 `gateway/scopes.py`（如 `:193 "skills.list": READ_SCOPE`）。⇒ 市场实现 = 新文件 `gateway/rpc_market.py` 内以同一装饰器逐个声明 `market.*` 方法，并在 `gateway/scopes.py` 补 7 条 scope 映射；**禁止**新增任何 HTTP 便捷端点（对齐 SPEC-000 §6.6 与 80 号文档 §D 的 elevated-mode 旁路教训）——市场写路径只经 dispatcher + scope 检查。


## 3. 输出契约

`--json` 输出 = listing/catalog 原样 JSON（I3 宽容）；人类输出含 `partial/失败源` 行（T6）；退出码：0 成功 / 1 用法 / 2 运行时错误 / 3 需确认（`--confirm-risk` 未给且 T1/T3 命中）。


### 3.1 GUI listing 本地化（ADR 0005，取代 blueprint U1 ①）

- `market.search` 行（`read_surface.py` `_row`）在基础字段外携带完整 `i18n` map（`{tag: {field: str}}`，ADR 0005 / SPEC-001 §4）；`name`/`summary` 仍保留 base 英文作回落与搜索 haystack。`search_listings` 的 haystack 纳入各语言 `i18n.name`/`i18n.summary`/`i18n.profession`，支持中文检索与按职业/方向检索专家。
- GUI 卡片（`MarketCard`）与详情抽屉（`MarketInfoDrawer`）均按当前 UI 语言客户端本地化，共用同一纯函数 `localizedListingField`（`composables/market/useMarket.ts`）：UI locale `zh-Hans`→标签 `zh`，其余→`en`/base 回落（SPEC-001 I3 宽容）。专家（kind=expert）标题另经 `localizedListingTitle`：优先 `i18n[locale].profession`（方向/职业），空则回落本地化 `name`（人设名）；技能/团队/插件标题仍 `name`。`MarketView` 的会话标题与已安装标签同源本地化，保证卡片/抽屉/标签一致。
- 本注记取代 `specs/spikes/webui-market-blueprint.md` §3.3 / U1 ①『列表不本地化、仅详情本地化』旧议：采纳 Option B（search row 携带 i18n，0 额外请求），不改 hub/engine、不新增 HTTP 端点或 RPC 方法，仅扩 search row 字段。
- 内置技能 zh 简介由 bundled 源 overlay 提供（SPEC-002 §1.1）。

### 3.2 `market.outdated` 的安装态快照（t-r3 加性扩展；R3 允许，不新增方法/端点）

背景（m04302 缺陷①根因）：`market.outdated` 只回 overdue 子集，且该子集跳过 up-to-date 条目与 metadata-only（无 artifact）的 SkillHub 条目，于是"安装成功后卡片按钮/徽章不更新"——UI 没有任何权威的"已安装"信号可读。

- **`data` 语义不变**：仍是 overdue 条目列表（旧消费者零改动）。判定仍按 ADR 0006（artifact sha256 变化 ∨ 源侧 revision/时间戳前进），不比较 version 字符串。
- **新增加性键 `data.installed: list[MarketInstalledRow]`**：lockfile 全量快照，包含 up-to-date、metadata-only（无 artifact）、以及无 `extra.listing_id` 注解的历史条目；干净家目录回 `[]`（outdated 恒带此键），其他操作（install/uninstall/info/search）不含此键。
- **行字段**（前端 `MarketInstalledRow`，t2 契约）：`listingId`（必需，由锁条目身份派生）、`kind`、`name`、`installId`（hub `entry.install_id`；**历史 v1 条目无此字段时该键不出现**——hub 卸载按 install_id 精确匹配且不回落名称解析，把 storage key 冒充 installId 会得到不可卸载的 id，UI 须回落 listingId 卸载路径）、`version`（锁文件**已安装**版本）、`digest`（已安装摘要 = `extra.pinned_sha256` ∨ `tree_sha256` ∨ `artifact_sha256` ∨ `sha256`）、`metadataOnly`（无 artifact 或源标记 metadataOnly）、`storageKey`（hub 存储键，诊断用）。
- **身份派生（加性兼容存量条目）**：`extra.listing_id` → `extra.listingId` → `extra.source_package_id` → SkillHub 规范化 `normalize_id("skill", "skillhub-<slug>")`（`skillhub:`/`skillhub-` 前缀去壳；旧式 `find-skill-skillhub` 取 identifier/manifest_name）。候选只在索引**精确命中**时采用；未命中回落 `skill.<name>` 形式并仍出现在快照中，不静默丢弃。
- **卸载对称**：`market.uninstall skill.skillhub-<slug>` 走同一条派生链命中 hub 存储键（修前 matched 仅看 `extra.listing_id`/`manifest_name`，实测报 `not tracked`）；SkillHub 安装成功时补写 `extra.listing_id`（=catalog listing id）/`extra.kind`，存量条目由派生兜底。
- **范围边界**：expert/team 的激活态记在 `market/activations.json` ledger，不在 hub lockfile，因此不出现在 `installed`（见 SPEC-008 §9.5）；GUI 需以 activation 作为 persona 的安装态来源。

## 4. 验收

e2e 脚本 `specs/examples/market-e2e.ps1`（pwsh；CI 中立环境，不依赖本地语料——用 bundled + 合成 fixture 源，ADR 0004）：干净家目录 → 建索引（local+bundled）→ search → info → install（含一次 exit=3）→ 卸载 → 锁文件空。`test_spec_006_*` 覆盖 CLI 解析与 RPC 路由注册（不真联网）。

## 5. 非目标

WebUI/TUI 市场页（阶段 E 可选）；多语言输出；市场推荐算法。

> 注：此处『多语言输出』指 CLI 人类输出。GUI 市场卡片与详情的 listing 本地化按 ADR 0005 生效（§3.1），不属本非目标。
