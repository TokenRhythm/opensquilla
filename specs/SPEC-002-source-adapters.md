# SPEC-002 · 源适配器（Source Adapters）

状态：APPROVED（2026-11-16 随 SPEC-000 批准；裁决引用 ADR 0004）　版本：0.2　日期：2026-11-17
父规格：SPEC-000　依赖：SPEC-001　被依赖：SPEC-006

## 1. 三个供给源与两种模式

| 源 | 模式 | 落点 |
|---|---|---|
| `tap`（GitHub 技能仓库，含 agency-agents） | **cite-only**：listing 只存 `owner/repo@commit:path`，正文由安装时才经 hub `GitHubSource` 拉取 | SPEC-001 §4 `artifact.mode=cite` |
| `local`（本地语料根目录） | **bundle-scan**：本地 CSV/JSON 扫描构建 listing。**仅显式接入**（ADR 0004）：根路径只能来自 `sq market index build --source <path>` 或用户自行登记的配置条目；**不进仓库、不进默认配置、不做自动下载 seed**。每次重扫都过 §2.6 过滤 | `source.adapter=local` |
| `bundled`（本仓 `skills/bundled/`） | `discover` 直接读 SKILL.md 清单 | `source.adapter=bundled` |

**硬约束**：cite-only 源的 listing **不得含任何远程正文**（防搬运，规则见用户口径）；`discover` 只允许读元数据 API（GitHub 仓库树 API/本地目录），不允许抓文件内容入索引。

### 1.1 bundled 技能 zh 简介 overlay（ADR 0005）

- `BundledSource.discover` 读 `SKILL.md` 的 `name`/`description`（base 英文）后，合并 `sources/bundled_i18n.py` 的自译 zh 简介 overlay 进 payload `i18n={"zh":{"summary":…}}`；`name` 保留 slug 不译（技能名是标识符）。
- overlay 覆盖本仓 11 个内置技能（browser-use/deep-research/docx/github/html-coder/pdf-toolkit/pptx/skill-creator/sub-agent/visualize/xlsx），均为 OpenSquilla 自有 Apache-2.0 内容的**自译**，不拷贝任何第三方 copyrighted 译文。与 ADR 0004 一致：i18n 是 schema 能力，overlay 仅作用于本仓 bundled 技能，不引入外部语料、不进默认配置。
- 未知 slug 无 overlay（`bundled_skill_i18n` 返回空 map），base 英文 `summary` 作回落（SPEC-001 I3 宽容）；zh `summary` ≤1024（SPEC-001 §4 上限）。

## 2. 统一接口

```python
class ListingSource(Protocol):
    id: str  # "tap:owner/repo" | "local:<root>" | "bundled"
    def discover(self) -> list[ListingDraft]: ...
```
（materialize 沿用 SPEC-001 §6；安装期解析复用 hub 的 `SourceRouter`，本 spec 不重造。）

### 2.6 local 源硬过滤规则（L-BRAND / L-BROKEN / L-DUPE，数量口径见 SPEC-007）

- **L-BRAND（品牌剔除，70 条）**：名称/职业/显示名级品牌命中（63 条）与品牌专区分类命中（`13-TencentZone` 等 9 条通用名边界样本）取并集 = **70 条**（61 名称级非品牌区 + 9 区划级，实测口径 SPEC-007 §2）→ **不生成 listing**，逐条落 `audit/branded_excluded.json` 备查。团队侧同规则（品牌成员构成的团一并剔）。**边界样本**：正文含品牌词但名称级不命中（306/428 实测）→ **保留并标记** `extra.brand_mention=true`，不清洗正文。过滤实现在**适配器内**（每次 `--source` 重扫都生效），不得只在建库时手工剔一次。
- **L-BROKEN（断链，12 条）**：`promptFile` 磁盘不存在的条目（SPEC-007 §3，含空值样本）**不收录**，落 `audit/broken.json`；构建日志计数行输出 `excluded.broken`。安装/解析期才失败的（登记后文件被删）报 `phase=SOURCE / code=SOURCE_UNAVAILABLE`（SPEC-001 I5 诊断口径）——建目期可判的不进 catalog，解析期不可判的必须显式报错；**两者都不得伪装成"条目不存在"或静默丢弃**。
- **L-DUPE（同 id 双账本冗余，17 对）**：构建期按 `(id, promptFile)` 去重，保留首见条目，`source` 合并为数组、被并条目 id 记入 `extra.dedupe_of`（I3 loss-aware）；正文完全重复簇（`migraq` ≡ `migraq-expert`）同规则；跨 id 功能近重复（`AiShifu`/`AIShifuExpert`）合并留 `alias`。
- 三条过滤的测试在 SPEC-007 §6（`test_spec007_*`），实现归本适配器；`index build --source local` 输出必含 `excluded={brand:70,broken:12,dupe:17}` 计数行（净收录 ≈365，SPEC-007 §4）。

## 3. local 源映射表（外部私有格式 → listing）

> **定位（ADR 0004）**：local 适配器是**通用外部目录适配器**——根目录经 `--source <path>` 显式传入，识别 `*.csv`（表头驱动）与 `*.json` 清单。下表列名是**一个已审计实例（本地语料快照）的实证映射**，作为实现参照与测试 fixture 蓝本；适配器源码不得硬编码该列集（未识别列走 `extra.unknown_columns`，loss-aware）。审计数字（70/12/17/≈365）是**该实例的准入基线**，用于 fixture 测试，不是适配器常量。

列清单为**实测**（`_tools/market_facts.json` 的 csv_manifests 段，表头逐列核读；utf-8-sig 读取）：`source, id, expertType, plugin, displayName_zh, displayName_en, profession_zh, profession_en, category, desc_zh, desc_en, author_zh, author_en, visibility, isOPC, createdAt, updatedAt, promptFile, avatar, tags_zh, tags_en, quickPrompts_zh, defaultInitPrompt_zh, memberCount, members`。`teams.csv` 同构（55 条），`featuredScenes.csv` 仅 `version,lastUpdated,description,scenes`。


| CSV 列 | 归宿 |
|---|---|
| `id` | `listing.id`（前缀 `expert:`/`team:`） |
| `expertType` | `kind`（expert/team/skill 映射；未知值→`extra.source_expertType`） |
| `plugin` | `source.identifier`（插件归属）|
| `displayName_zh/en`、`desc_zh/en`、`tags_zh/en` | `name`/`i18n`（name/summary）/`summary`/`tags`；`name` 仍人设名（内部标识+标题回落） |
| `profession_zh/en` | `i18n.{zh,en}.profession`（方向/职业标题，cut=MAX_NAME_LENGTH；空列不入表）。expert 的市场标题/搜索/安装后代理名职业优先（SPEC-006 §3.1、SPEC-008 §1/§2） |
| `category` | `extra.category` |
| `author_zh/en` | `provenance.maintained_by` |
| `visibility` | `extra.visibility`（非 public → `risk.level=high`）|
| `isOPC`、`createdAt`、`updatedAt` | `extra` |
| `promptFile` | `artifact.ref`（本地相对路径）。**注意**：`_meta/_recovered_via_web.md` 实证该语料有 28 条 prompt 永久缺失（~6%），故 `artifact.ref` 必须按"可能断链"处理——resolve 失败报 `phase=SOURCE / code=SOURCE_UNAVAILABLE`（SPEC-001 不变量 I5 的诊断口径），**不得**在建目期假装存在；建目期已判定断链的走 §2.6 L-BROKEN 不收录（非静默——落 `audit/broken.json`） |
| `avatar` | `avatars[0]`（相对 `avatars/` 的路径，不内嵌字节）|
| `plugin` | `kind` 判定输入之一：语料侧 `plugins/<id>/` 实测形态是**提示词人设目录**（`agents/*.md`，无 `plugin.json/entry`），⇒ 映射为 `kind=expert`（prompt-only，**不可 install 成代码**）；只有 `skills/skill-pack/*.zip`（含标准 `SKILL.md` frontmatter）映射为 `kind=skill`。另以 `source.identifier=plugin` 记插件归属。详见 SPEC-003 §3 外部语料对照 |
| `quickPrompts_zh`、`defaultInitPrompt_zh` | `extra.quick_prompts`（不拆进 schema）|
| `memberCount`、`members` | `extra.members`（team 成员引用，V2 测试断言 JSON 可解析）|


teams.csv 同构复用；featuredScenes.csv → `extra.scenes` 顶层目录附注。**未知新列** → `extra.unknown_columns` 列表（loss-aware，不静默丢弃）。

## 4. tap 源细则

- `discover` = GitHub trees API 递归找 `SKILL.md` / `plugin.json`，取 `sha` 作 commit 固定；限速与 ETag 缓存；失败报 `partial`（学 `SourceSearchReport`）。
- agency-agents 首跑只登记仓库级 listing（1 条 expert-pack），**不逐文件建目**——粒度沿用 cite-only 口径（ADR 0004）；逐文件建目需上游另有约定，本阶段不做。

## 5. 验收

- L-BRAND/L-BROKEN/L-DUPE 按 §2.6 生效且每次重扫复验（同一 `--source` 二次构建结果幂等）；测试 fixture 用中立命名的合成语料——品牌词表仅存在于 fixture，适配器源码零 fork 专有名与绝对路径字面量（ADR 0004 红线）。

- 三源各产一份 catalog.json 过 SPEC-001 `spec-lint`；
- `test_spec_002_*`：local 465 行全量映射（fixture 化，见 §3 定位注）、cite listing 无正文字节断言（长度上限）、未知列进 `extra.unknown_columns`、tap 断网返回 partial。
- `test_spec_002_source_neutrality`：grep 适配器源码与样例，断言零绝对路径字面量、零 fork 专有名（红线=ADR 0004；品牌词只允许出现在 tests/fixture 数据文件里）。

## 6. 非目标

身份合并与升级（SPEC-004 lockfile 域）、评分排序（SPEC-005 后）。
