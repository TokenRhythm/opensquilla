# SPEC-007 · 数据源审计结论（Pre-flight Data Audit）

状态：APPROVED（2026-11-16 随 SPEC-000 批准；核查结论已并入 SPEC-002 §2.6 与 SPEC-001 §4 字段；裁决引用 ADR 0004）　日期：2026-11-17
数据根：本地语料目录（绝对路径按 PR 中立红线移除——ADR 0004；该目录不随仓库分发，运行时经 `--source` 显式接入。取证工件 `_tools/market_facts*.txt` 保留原始记录）
审计脚本：`_tools/audit_fingerprints.py`、`audit2.py`～`audit6.py`（纯只读，输出 `_tools/expert_audit.json`、`expert_tiers.json`、`branded_ids.txt`，全部可重放）

> **PR 中立（ADR 0004）**：本文的品牌/断链/去重**数量与词表**是该本地语料实例的准入基线，下游实现只以**测试 fixture**（中立命名的合成数据）形态进仓库；审计工件（`_tools/*`、`branded_ids.txt`）属 fork 本地取证，不进上游 PR 范围。

## 1. 可追踪指纹与特征数据（有没有、是什么）

| 信号 | 实证 | 结论 |
|---|---|---|
| 条目 `id` | 非 UUID/hex——**驼峰可读名**（`GameDesigner`、`Nuwa`…），无平台流水号 | 天然可做 listing 主键素材（需 lowercase 映射，SPEC-001 id 正则已兼容） |
| `source` 列 | 三值：`expert_center.json` 429 / `internalExpert.json` 21 / `externalExpert.json` 15 | **可追踪出处**；进 `source.identifier` 前缀 |
| `promptFile` | `/plugins/<pkg>/agents/<file>.md` 绝对路径式引用；447 个引用，磁盘命中 428、断链 19（+空值 1） | 目录包名 = 插件包 identity（与 `plugin` 列一致） |
| prompt 文件 frontmatter | `name/description` 427 份；`displayName/profession/color/vibe/emoji/maxTurns/skills` 232–103 份；单份含 `version/model/agentMode/services` | **无租户/用户/trace 级 ID、无签名、无埋点**——追踪性仅限包内身份 |
| 正文遥测 | `trace token freq`（expertId/tenantId/traceId/requestId）**全零命中** | 无使用统计、无调用日志混入 |
| 时间戳 | `createdAt` 2025-07-18 → 2026-09-03；`updatedAt` 止于 2026-09-04 | 快照时点明确，可作 catalog `generated_at` 参照 |
| 头像 | `avatars/` 792 个，按 `<ExpertId>-<...>` 命名 | 用户已裁定**不复用**（见 §3） |

**市场含义**：数据本身没有跨条目关联指纹（无内容哈希列、无签名），完整性必须由我们的 catalog 构建管线自己补（SPEC-001 §5 S-A 逐文件 sha256 树摘要）；溯源链 = `source 列 + promptFile 路径 + plugin 包名` 三元组，已足够钉住出处。

## 2. 联名 / 企业专属专家（规划内是否包含？→ 现已显式排除）

初版 SPEC-002 只把 local 源当"兼容映射目标"，**没有做品牌过滤**——按你点名的风险（腾讯云专家之类），本轮补上：

- **名称/职业/显示名级品牌命中 63 条**（`branded_ids.txt`）：腾讯 52 / tencent 40 / CloudQ 10 / 腾讯乐享 4 / 微信·wechat 6 / 腾讯会议·混元·元器·CODING·workbuddy·ima 等零星；典型 `CloudOpsTeam(腾讯云技术支持)`、`AndonQExpert`、`WechatOfficialAccountExpert(微撰)`、`TencentSecurityExpert`、CloudQ 全家（Capacity/Chaos/Finops/Inspection/Sre/WellArch 等 10 条）。
- 另有 **9 条挂在 `13-TencentZone` 分类但名称通用**（`APMPerformanceExpert`、`DatabrainAgentV2`、`AbExperimentAnalyst`、`HubbleEvalExpert`…）——边界样本，**默认也剔除**（分类即腾讯业务域）。
- 正文含品牌词的更多（306/428），但那是提示词里引用腾讯产品 API 的语境，不构成"联名身份"；处置=**保留但标记**（进 catalog 时 `extra.brand_mention=true`，不清洗正文——清洗属"做处理"范畴，Q4 裁决后另出任务）。
- **SPEC-002 修订**：local 适配器加**硬规则 L-BRAND**：名称/职业级命中（63 条）与 `13-TencentZone` 命中并集（63+9−重叠=70 条实测：61 非品牌名被剔=38 TencentZone+9 名称级非区）→ **不生成 listing**，只落 `audit/branded_excluded.json` 备查。你此前的裁定（events 记忆 2026-11-13：不用腾讯固有业务与联名专家、头像等素材不复用）由此变成可执行代码约束，不再是口径靠人记。
- 团队侧同样过滤：CloudQ 成员构成的 `CloudOpsTeam` 等团按同规则剔除。

## 3. 常用 / 几乎用不到（无遥测下的代理分层）

本地数据**没有使用量字段**——诚实的口径只能用代理信号分层（`expert_tiers.json`，465 条去重后）：

| 层 | 判据 | 条数 | 建议 |
|---|---|---|---|
| **core 常用** | 非品牌 ∧ 正文 ≥3000 字符 ∧ updatedAt ≤180 天 | **249** | 首批 catalog 全量收录 |
| **mid 次级** | 非品牌 ∧ 正文 ≥1200 ∧ ≤270 天 | **117** | 收录、排序降权 |
| thin-prompt 弱 | 正文 <1200 字符（多为壳） | 9 | 收录但标 `quality=stub` |
| broken-prompt 断链 | `promptFile` 磁盘不存在 | 12 | **不收录**，落 `audit/broken.json`（含 `VocabCraftExpert` 空 promptFile） |
| branded 剔除 | §2 规则 | 61+9=70 | 不进市场 |

**"几乎用不到"的可辩护信号**：`visibility` 419/465 为空（无运营位概念）；`isOPC`/`memberCount` 无分布意义；唯一硬证据是断链率 ~4%（19/447，与 `_meta` 抓取日志 28 条永久缺失口径一致）与 thin 壳——**建议 v1 按 core 249 条上线**，mid 作观察池。296 条集中在 90–180 天更新（抓取批量刷新的痕迹），新鲜度只能分层不能排序个体热度。

## 4. 重复度（完全重复 / 部分重复，逐类）

| 类型 | 规模 | 实证 | 处置 |
|---|---|---|---|
| **同 id 双账本重复** | **17 对 = 冗余 17 条**（`GameDesigner/Nuwa/BiddingStrategist/FortuneMaster/LazyTravelPlanner/NewsBriefingExpert/NovelCreator/PersonalFitnessCoach/PersonalKnowledgeArchitect/PromptEngineer/StudyPlanner/WorldcupBuddy/ContentCreationExpertProd` 等） | `expert_center`+`externalExpert` 13 对、+`internalExpert` 4 对（`TideriderSentiment/PanshiCustomerVisitAgent/HrDigitalExpert/CareerBroker`）；promptFile 同路径 | 构建期按 (id, promptFile) **去重**，`source` 合并为数组（I3 loss-aware） |
| **正文完全重复** | 2 簇 | ① `migraq` ≡ `migraq-expert`（同字节 1445B）② `tencent-cloud-price-expert` ≡ `tencent-cloud-quote-assistant`（同文件 `price-inquiry-assistant.md`） | ①去重保留一条；②属品牌簇（已整体剔除） |
| **跨 id 功能近重复** | 1 组 | `AiShifu`（2196B 正文，作者 heshaofu，8 月更新）vs `AIShifuExpert`（frontmatter 壳、其 promptFile 指向不存在文件） | catalog 合并为 AiShifu 单条，标 `alias=AIShifuExpert` |
| **团/单专家同身** | 部分 | `expertType=team` 与 agent 共用 id 空间（`ContentCreationExpertProd` 在两 CSV 皆现） | 按 expertType 分 kind，团 kind=team 引用团员 MD 不复制正文 |
| plugins 目录双包 | 447 目录中 stem 碰撞 2 组 | 即上面 migraq / ai-shifu | 同上 |

**净可用量**：465 − 70 品牌 − 12 断链 − 17 id 冗余 − 1（AiShifu 合并）≈ **365 条通用专家 listing**（core 249 + mid 117 中的非重复部分；以去重后分层为准）。

## 5. 对既有 SPEC 的连带修订（批准时一并生效）

- **SPEC-002**：增 §2.6 L-BRAND 过滤规则 + §4 tap 清单标注"品牌词命中即拒"；断链=12 条不收录（非"报错"——断链已在 §3 定过，这里补数量）。
- **SPEC-001**：listing 增 `extra.brand_mention`（bool）与 `dedupe_of`（合并来源 id 数组）两个可选字段（I3 兼容）。
- **SPEC-000 §2.3**：把本节数据回写为权威事实，替换臆测量级。
- **Q4 裁决落地（ADR 0004）**：本地语料**不内置 seed、不进默认配置**，只作显式 `--source` 运行时源；因此 L-BRAND 过滤必须放适配器内（每次重扫都生效），不能只在建库时手工剔一次。
- 合规边界重申（你的既有裁定 + 记忆）：**头像/素材不复用、品牌联名不收录、通用提示词需做处理后方可用作内置**——本审计只做数据盘点与过滤规则，"处理"与"再分发授权"不在市场 v1 范围，属后续独立任务。

## 6. 可判定验收（并入 V2）

- `test_spec007_brand_filter`：63 条名称级 + 9 条区划级 id 清单全剔、0 误伤（core 名单抽 20 条断言在列）。
- `test_spec007_dedupe`：17 对 id 重复去重后 catalog 条目数 = 预期净量；migraq 簇只出现一次；AiShifu 合并留 alias。
- `test_spec007_broken`：12 条断链 id 不出现在 catalog、出现在 `audit/broken.json`。
- 审计脚本进 `_tools/` 即随仓库版本化；每次 `sq market index build --source local` 输出含 `excluded={brand:70,broken:12,dupe:17}` 计数行。

## 7. L-DUPE 条款4 —— 显示名聚类合并（v3 增量，t2；t8 修订复合键；规范性扩展 SPEC-002 §2.6 L-DUPE）

> 增量节：§1–6 批准正文不动。任务口径「SPEC-007 §2.6 增条款4」中的 §2.6 实指 **SPEC-002 §2.6** 的 L-DUPE 规则族（SPEC-007 本身无 §2.6）；本节即条款4 的规范落点，与 SPEC-002 §2.6 条款1–3 叠加生效。
> **t8 修订（用户裁决 m03620）**：聚类键由 t2 的单键（en 优先、回落 zh）改为 **zh+en 复合键元组全等**；单键实现见 `src/opensquilla/market/sources/base.py:1208-1230` `_displayname_cluster_key`（现 `(kind, casefold(strip(displayName_en)))`、en→zh 回落、双空回落 i18n 表）与 `:1299+` `merge_displayname_pairs`，由 deduper t11 按本节改写。tie-break 链与合并语义不变。

- **管线顺序（确定性）**：L-BRAND → L-BROKEN → L-DUPE 条款1–3（同 id 双账本 / 正文全重复 / 既有近重复）→ **条款4** → **L-CURATED（§8）**。已被前序规则剔除的条目不参与聚类（不重复计数）。
- **聚类键（复合键，t8）**：同 `kind` 内（expert 与 team 各自聚类，团/单同身分 kind 的 §4 裁定不变），键 = 三元组 `(kind, casefold(strip(displayName_zh)), casefold(strip(displayName_en)))`，**元组逐字段全等才合并**。
  - 空/缺字段以 **空串 `""`** 参与比较（不回落、不跳过单字段）：zh 空 en 同 ⇒ 键 `("", en)` 与 `(zh, en)` 不等 ⇒ 不合并。
  - **zh 与 en 双空 ⇒ 不参与条款4**（键返回 None，回落条款1–3）。
  - **取消** t2 的 en→zh 回落与 i18n 表回落：以原始行 `displayName_zh`/`displayName_en` 值为准（`base.py:1218-1221` 读 `_record.payload` 原始行的口径保留；`:1222-1227` 的回落分支删除）。`listing.name` 仍故意不做回落（默认=id）。
  - `strip` 去首尾空白、`casefold` 大小写无关，逐字段施加。
- **留最富者（确定性 tie-break 链，逐级判定；t8 不变）**：
  1. 人格正文长度（去 frontmatter 后字符数，即 `expert_tiers.json` 的 `body_len` 口径）大者胜；
  2. 平 ⇒ frontmatter 已知键（name/description/displayName/profession/color/vibe/emoji/maxTurns/skills）命中数多者胜；
  3. 平 ⇒ `updatedAt` 新者胜；
  4. 平 ⇒ listing.id 字典序（ordinal）小者胜——终局确定性回落，无随机。
- **合并语义（t8 不变）**：存活 listing 记 `extra.alias`（list[str]，被并 listing id 数组；**新约定键**，I3 兼容，SPEC-001 正文不动）；`source` 按条款1 同规则合并数组；被并 id 计入 `excluded.dupe`（与条款1–3 同一计数器）。`extra.dedupe_of` 语义不变（条款1–3 专用），条款4 专用 `extra.alias`，两键不混用。
- **点名例（语料实例基线，ADR 0004 口径；t8 复合键裁定）**：
  - **仍合并**：`AiShifu`（experts.csv L305，plugin=ai-shifu，displayName zh=AI师傅 / en=AI-Shifu，author=heshaofu，visibility=all，updatedAt 2026/8/5，正文 1170 字符）与 `AIShifuExpert`（L194，plugin=ai-shifu-expert，displayName **zh+en 完全相同**，author 空，visibility 空，updatedAt 2026/6/29，正文 693 字符）复合键全等 ⇒ **AiShifu 存活**（tie-break 第1级 1170>693 即决），`extra.alias=["AIShifuExpert"]`，source 合并 [ai-shifu, ai-shifu-expert]。**profession_zh 两行全同=「AI师傅课程制作专家」**（captain 亲核语料 m00404/m00409，「制作」非「创作」）⇒ zh+en+profession 三者全同，真重复（无论是否扩键含 profession 均合并，稳定结论）。注：§4「AIShifuExpert promptFile 指向不存在文件」为审计时点快照口径；当前语料快照两文件均在盘（ai-shifu.md 2196B / ai-shifu-expert.md 1207B），条款4 按当前 listing 状态执行，不与 L-BROKEN 历史口径冲突。
  - **FBSir 系 7 条（事实更正，captain 亲核语料 m00404；t8 先前「zh 各异」前提错误已废）**：displayName_zh **全="福帮手"**、displayName_en **全="FBSir"**（**zh+en 全同**），变体仅在 **profession_zh**：董秘助手(FbsirBoardSecretaryAssistant) / 长文档写作与改稿专家(LongManuscriptExpert) / 留学研学专家(LiuxueYanxueExpert) / 产业园招商专家(IndustrialParkInvestmentAttractionExpert) / 超级独董会(FbsirSuperIndependentBoard) / 妈妈问答(FbsirMomDialogueExpert) / 备课易(FbsirBeikeYi)。**复合键（zh+en）下 7 条键全等 ⇒ 倾向合并 7→1**；是否**扩键含 profession** 以保留 7 条待用户裁决（captain 正问：扩则 7 保留、不扩则 7→1），**合并结局 HOLD ⟨t11⟩**（裁决后 captain 转回填）。
  - **Mia/Morgan 对（稳定结论，与 profession 扩键裁决无关；captain 回填 m00404）**：`Mia` = DatabaseOptimizationExpert(zh=索引灵, en=Mia) / MermaidDiagramExpert(zh=绘灵, en=Mia)；`Morgan` = ToolEvaluationExpert(zh=选品品, en=Morgan) / FinancialModelingExpert(zh=建模模, en=Morgan)。**zh 各异、en 同名 ⇒ 复合键 (zh+en) 不等 ⇒ 保留不合并**（单键 en 期曾误并，复合键收紧后正确保留；profession 扩键与否均保留）。
- **计数注记（t8 改当前基线；覆盖 §6 预期，不改 §6 正文）**：单键条款4 实现期基线 `excluded={brand:…, broken:10, dupe:60}`、`kept=380`（expert+team；t8 任务书口径）。**deduper 现测（复合键 zh+en，不扩 profession；captain 转 m00404，provisional）**：复合键后 `dupe=69 / kept=371`；叠加 L-CURATED 清单 12 条（其中 3 个 FBSir id 已被条款4 预并）⇒ `curated=9 / kept=362`。**最终数 HOLD ⟨t11⟩**：待用户 profession 扩键裁决——扩键则 FBSir 7 保留、deduper 重建报新数（curated 亦随之变，3 个 FBSir id 复活）；不扩键则上列现测数生效。§6 历史审计快照 `excluded={brand:70,broken:12,dupe:17}` 与 §4 净量式不改写（审计时点口径）；t2 的「dupe=18」预期作废。
- **边界用例（t8 复合键，每条可测）**：zh+en 双字段全等 ⇒ 合并；**同 en 异 zh ⇒ 不合并**（Mia/Morgan 型）；**同 zh 异 en ⇒ 不合并**；**zh+en 全同、profession 各异 ⇒ 复合键仍合并**（FBSir 型；profession 扩键裁决待定，扩则保留）；zh 空 en 同 ⇒ 键 `("",en)`≠`(zh,en)` 不合并；zh/en 双空 ⇒ 不聚类；跨 kind 同显示名不合并；`AI-Shifu` vs `ai-shifu` casefold 同键；首尾空白 strip 后同键；tie-break 第4级构造（正文等长、键数等同、日期同 ⇒ id 字典序小者存活）。
- **验收（并入 V2；t8 复合键 fixture）**：`test_spec007_dedupe_displayname`——中立 fixture：①两 expert zh+en 双字段同值（`Demo Guru`/`demo guru` 大小写变体）不同 id、正文 200 vs 100 字符 ⇒ 留 200 者、`extra.alias` 记被并 id、`excluded.dupe` +1；②两 expert 同 en 异 zh ⇒ **两条均保留**、dupe 不增；③同 zh 异 en ⇒ 两条均保留；④zh/en 双空 ⇒ 不聚类；⑤跨 kind 不合并；⑥tie-break 逐级构造断言。AiShifu 实例断言（存活=AiShifu、alias=[AIShifuExpert]）与复合键后 dupe/kept 计数仅 fork-local 审计复跑（计数=⟨t11⟩），不进上游 PR（PR 中立）。

## 8. L-CURATED —— 低价值专家清单剔除（v3 增量，t8；通用机制，PR 中立）

> 增量节：§1–7 不动。用户裁决（m03620 同轮）：低价值专家按**本地源配置清单**剔除。机制通用、与具体语料解耦——**具体 id 是本地数据，不入仓**；代码/测试只用中立 demo id（ADR 0004 / SPEC-007 PR 中立注先例）。

- **配置落点（源级字段）**：`<market home>/market/sources.json` 的 local 源条目增 `exclude_ids` 数组（与既有 `root` 同级；sources.json 形态见 `src/opensquilla/market/read_surface.py:20-27` docstring `{"local":{"<name>":{"root":…}}}`）：
  ```json
  {"local": {"corpus": {"root": "<本地语料目录>", "exclude_ids": ["expert.demo-low-value", "team.demo-stale-squad"]}}}
  ```
  `exclude_ids` 缺省/空数组 ⇒ 无操作（不剔除）。该文件属用户本地配置，**不进上游 PR**。
- **匹配口径（确定性）**：按剔除行**本应携带的 listing.id**（kind 前缀 + 原始 id，与 `base.py:802-806` `_audit_listing_id` 同一推导）精确匹配（区分大小写、 ordinal）；命中即剔除。清单只匹配 listing.id，不做模糊/子串/显示名匹配。**前缀必须用点号**：listing.id 经 `ID_RE`（`contracts.py:112` `^[a-z0-9][a-z0-9._-]{0,127}$`，**禁冒号**）⇒ built id 用点前缀 `expert.`/`team.`（`agent_install.py:206-209`：build-time id 为 `expert.<stem>`/`team.<stem>`，`persona_agent_id` 兼容剥离冒号/点两种前缀）；故 `exclude_ids` 须写 `expert.demo-low-value`（**非** `expert:demo-low-value`，冒号形式不匹配 built listing.id）。
- **管线顺序**：L-BRAND → L-BROKEN → L-DUPE 条款1–4 → **L-CURATED（末位）**。挂在 `merge_displayname_pairs`（`base.py:777`）之后、`_parse_listing_payload`（`base.py:779`）之前；已被前序规则剔除的行不重复计入 curated。
- **reason 标签 + 独立计数**：剔除记 `reason="curated"`；`excluded.curated` 为**独立计数器**（不并入 dupe/brand/broken）。落点：`build_catalog` totals 字典增 `"curated"`（`base.py:1749`）、per-source audit 文件三元组增 `("curated","curated_excluded.json")`（`base.py:1853`）、`count_line`（`base.py:1905-1906`）输出 `excluded={brand:…,broken:…,dupe:…,curated:…} kept=N`。
- **审计工件**：每 local 源 `curated_excluded.json`，逐条 `{id:<listing.id>, reason:"curated", source:<源 identifier>}`（与 branded_excluded.json/broken.json 同风格，`base.py:1853`）。
- **禁止**：不把具体语料 id 硬编码进适配器/测试；不在代码内建「低价值」启发式（剔除完全由用户本地清单驱动，确定性、可审计、可撤销）。
- **验收（并入 V2）**：`test_spec007_curated_exclude`——中立 fixture：源配置 `exclude_ids=["expert.demo-low-value"]` ⇒ build 后该 listing 不在 catalog、`excluded.curated=1`、`curated_excluded.json` 记 reason=curated；未列名 id 不受影响；`exclude_ids` 空/缺 ⇒ curated=0 无操作；清单含已被 L-BRAND/L-DUPE 剔除的 id ⇒ 不重复计数（curated 只计前序存活者）。
