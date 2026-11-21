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

## 4. 验收

e2e 脚本 `specs/examples/market-e2e.ps1`（pwsh；CI 中立环境，不依赖本地语料——用 bundled + 合成 fixture 源，ADR 0004）：干净家目录 → 建索引（local+bundled）→ search → info → install（含一次 exit=3）→ 卸载 → 锁文件空。`test_spec_006_*` 覆盖 CLI 解析与 RPC 路由注册（不真联网）。

## 5. 非目标

WebUI/TUI 市场页（阶段 E 可选）；多语言输出；市场推荐算法。

> 注：此处『多语言输出』指 CLI 人类输出。GUI 市场卡片与详情的 listing 本地化按 ADR 0005 生效（§3.1），不属本非目标。
