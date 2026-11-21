# tN/FN 内部协作编号映射表（历史档案）

状态：reference（非契约）　日期：2026-11-21
关联：ADR 0009（代码注释去黑话）· handoff/COGNITIVE-AUDIT.md DOC-2/F2
来源：兄弟构建仓 opensquilla构建 `ledger/worklog/202611/13-1618-4765-opensquilla-插件市场-技能市场-spec-工程.md` Execution Log（2026-11-20 结案，终态 HEAD f05994368）+ 本仓 handoff/COGNITIVE-AUDIT.md + git 历史。

> **用途**：ADR 0009 禁止代码注释引用内部协作编号；本表是这些编号的**单一定义点**，为历史注释与 commit message 提供一句话定义和轮次归属。代码注释应改写为技术事实 + 仓内 spec 锚点，本表不是把编号留在注释里的理由。

## 0. 先读：命名空间与同号异义

| 命名空间 | 编号规则 | 定义位置 |
|---|---|---|
| 台账 v1 任务 | t11–t22 见于 Execution Log（t1–t10 为早期取证/规格草案阶段，未逐条记录；t15=S1–S4 spike，见 ADR 0007） | 本表 §1 |
| 台账 v2 任务 | t1–t16（16 卡） | 本表 §2 |
| 台账 v3 任务 | t1–t15 | 本表 §3 |
| 台账 findings | v1 终审 F1–F4；v2 F1/F2/F4c/F6/F-A/F-B/F-C/F-G/F10；v3 F1–F11（F9 复用两次）+O2 | 本表 §4–§6 |
| 审计编号 | BUG/DOC/NAM/ABS/RESP/CTX + F1–F18 + B1–B13 | 本仓 handoff/COGNITIVE-AUDIT.md §1–§4（可 grep） |
| 本轮团队任务 | 认知成本削减轮 1 的 AgentTeams 任务号 t1… | 团队任务板，仅协作内部有效，同样禁入代码注释 |

**冲突速查**（同号不同系，最易混淆）：

| 编号 | 台账含义 | 审计含义（COGNITIVE-AUDIT §3） |
|---|---|---|
| F1 | v1 终审：5-phase 名义崩溃测试；v2：outdated 只覆盖插件；v3：index 缺 missing_skills/id_collision_with 标记 | useMarket god-composable 拆分 |
| F5 | v3：stripListingPrefix 只剥冒号前缀，canonical 为点前缀（→v3-t10 修） | useMarket.ts:542-543 注释与代码矛盾（skill/plugin 永无 installed 徽标） |
| F6 | v2：home 三解析口不一致（→v2-t13 home.py 统一） | 三套 installed 信号（sessionInstalls × activations localStorage × installedAgentIds） |
| F9 | v3：①终审提交链卫生（二进制排除，已处置）②复验新发现：team 徽标/chat 刷新不保持（→v3-t14 持久化修）；代码注释引② | useMarket.ts:35-43 MARKET_METHODS 死导出 |
| F10 | v2：outdated banner 被搜索态布局挤压（→v2-t16 迁 .mk-main 顶部） | MarketEnvelope 多态信封 / MarketResultData 扁平合体类型 |

**轮次判别法**：注释里不带轮次的 tN/FN 须先定轮——后端 transaction.py 的 t17/guard/F-A/F-B 属 v1/v2；home.py 与 read_surface.py 的 F6/t13 属 v2（read_surface 的 t13/t14 属 v1）；base.py 去重段的 t2/t8/t11 属 v3；前端 activation.ts/activationWire 的 t5/t9/t10 与 F9 持久化属 v3，useMarket/MarketView 的 t4/t12/t16 与 F10 banner 属 v2。逐行归属见 §8。

**台账边界**：台账止于 v3 交付（f05994368）。其后两个提交 759b0c565（GUI 本地化 + kind filter 分段栏）与 7881a129b（专家按职业/角色显示）不在该台账内；759b0c565 引入的注释编号（如 MarketView.vue 分段栏的「(t3)」）无台账可解析——这正是 ADR 0009 要消除的认知成本实例。

## 1. v1 任务（规格工程 + CLI/RPC 市场，2026-11-13 – 11-17）

| 编号 | 一句话定义 |
|---|---|
| t11 | Q1–Q8 裁决写入八份规格 + ADR 0001–0008 落档（scribe） |
| t12 | SPEC-001 目录格式实现：contracts.py + spec_lint + 金样/破坏样本 |
| t13 | SPEC-002 三源适配器 + 三过滤器 + 语料基线 kept=367/excluded 70+12+17 |
| t14 | SPEC-006 只读面：CLI + RPC 读方法 + index.build 真构建器（read_surface.py/rpc_market.py 读方法注释引此） |
| t15 | 插件契约 S1–S4 spike（specs/spikes/s1–s4；编号出处 ADR 0007） |
| t16 | SPEC-003 插件契约：plugin_contract.py 接口 + 形状测试（CONDITIONAL-APPROVED；checkpoint 9c4f6546） |
| t17 | SPEC-004 安装事务：借道 hub 5-phase + 合成 SKILL.md + 崩溃注入（四守卫见 §7；captain 2026-11-17 裁决） |
| t18 | v1 终审 verdict=pass（tests/market 234 绿 + unit 919 绿） |
| t19 | SPEC-005 T8/TC8 插件命名冲突检查 + SPEC-000 §3 路径改实（470f01ca） |
| t20 | SPEC-004 §1.1 插件借道 hub 事务机制规格落档（双落点/惰性守卫/对称清理；6c36d359） |
| t21 | v1 终审修复：F1 5-phase 真崩溃测试 / F2 TC1–TC8 显名映射 / F3 e2e.ps1 双验证 |
| t22 | SPEC-005 §2 T1 v1 口径落档（浏览期不读 bundle 字节等；终审 F4 销项） |

## 2. v2 任务（GUI 市场面板 + 插件 loader，2026-11-17）

| 编号 | 一句话定义 |
|---|---|
| t1 | uiscout：webui 市场六面接线蓝图（specs/spikes/webui-market-blueprint.md，只读侦察） |
| t2 | webui 构建基线：npm install/typecheck/build/vitest 4604 基线，零源码改动 |
| t3 | 插件 boot loader：loader.py + boot.py 挂载钩子 + uninstall 即 unmount + 14 测试 |
| t4 | uibuilder：webui 市场面板（MarketView/卡片/详情抽屉/sources 面板/六语 i18n，U1–U5 落地；5bd06da8） |
| t5 | buildops：端到端冒烟 runU（真网关+GUI）；发现 F1/F2/F4c/F6 |
| t6 | vreviewer：v2 终审 needs_revision；权威 findings F-A/F-B（F-C 后撤回） |
| t7 | loadereng：F2 修——rpc_market.py 服务工厂删缺 catalog_path 的死分支 |
| t8 | loadereng：F-A 卸载键同源（extra.listing_id 权威链）+ F-B 恒 outdated（extra.pinned_sha256）修复（3d7de857） |
| t9 | F-C 图标项双向查证=误报销项（零改动） |
| t10 | vreviewer：v2 复核轮 2 pass（F-A/F-B 修复验收，真机帧级证据） |
| t11 | v2.1 优化伞卡（drawer 缓存/outdated 覆盖面/home 统一），后拆 t12/t13/t14 执行 |
| t12 | uibuilder2：v2.1 前端 ①openInfo 详情缓存+在途去重 ②outdated 顶部提示条+空态+drawer 徽标条（注释「t12-①②」即此） |
| t13 | loadereng：v2.1 后端——market/home.py 单一解析门（F6 根治，五处切换）+ F-G 卸载审计补 listing_id + outdated 覆盖面评估文 |
| t14 | buildops：全链交叉验证 run17c + 裸启基线帧（F6 根治证据） |
| t15 | vreviewer：v2.1 终审轮 3 pass |
| t16 | F10 修：outdated banner 迁 .mk-main 顶部脱离搜索态 v-if 链 + 去重 |

## 3. v3 任务（专家/团队热激活 + 去重，2026-11-19 – 11-20）

| 编号 | 一句话定义 |
|---|---|
| t1 | hotspiker：热挂载 spike 6/6 PASS（specs/spikes/v3-hot-agent-path.md：注册即生效/子代理 AGENTS+SOUL/files.set 解冻） |
| t2 | scribe3：SPEC-008 新建（174 行）+ SPEC-007 §7 L-DUPE 条款 4（显示名聚类；en→zh 回落口径后移除） |
| t3 | deduper：SPEC-007 §7 条款 4 displayName 聚类实现（82b0d3315 + d09dd77fe 占位成员过滤） |
| t4 | activator：专家/团队热安装后端（agent_install.py ~1180 行 + transaction 激活块 + 31 测试） |
| t5 | uibuilder3：SPEC-008 §9 GUI 激活面（activation.ts + useMarket 激活 + Card/Drawer/View + 41 测试） |
| t6 | smoke3：真机集成冒烟 5/6 PASS，交付缺陷清单 F1–F5 |
| t7 | reviewer3：v3 终审 needs_revision（10 findings F1–F10） |
| t8 | scribe3：规格修订——SPEC-007 §7 复合键 + §8 L-CURATED；SPEC-008 wire 钉死；后按 m03754 升五元组 + 计数回填（a83a0cbe9/39c86ddfd/45c5939ca） |
| t9 | activator：F4/F2/F1/F6 修复（installable_kind 扩 expert\|team + artifact 门根因 / R3 零字面判别 / index-time 两键恒在 / CLI 离线 + activationPreview；850b71974） |
| t10 | uibuilder3：F5/F7/F8 前端修复（点前缀正则 [.:] / 嵌套 data.activation / 已解析 members 数组 + activationWire 11 例；e93a84f4a） |
| t11 | deduper：复合键 + L-CURATED 实现（232a1e234）；attempt2 五元组 + profession（55247f4f3，m03754 裁决） |
| t12 | smoke3：真机复验 r2——r1 缺陷全闭环；新发现 F9（team 徽标刷新不保持）+ O2 |
| t13 | reviewer3：终审轮 2 pass（F1–F11 全闭环，终态 HEAD f05994368） |
| t14 | uibuilder3：F9 修——activations localStorage 持久化（键 opensquilla.market.activations.v1）+ live agents.list 交叉核验 + MarketView refreshAgents 前置（f05994368） |
| t15 | scribe3：F11 修——SPEC-008 §6.1 known-issues 记 F3 四要素（010bbf5f0） |

## 4. v1 终审 findings（t18 提出，t21/t22 修复）

| 编号 | 一句话定义 |
|---|---|
| F1 | 5-phase 崩溃测试仅名义，须产真实 pending journal（→t21） |
| F2 | TC1–TC8 威胁检查缺显名映射（→t21） |
| F3 | e2e.ps1 缺双验证（A 无 seam fail-closed / B 全链）（→t21） |
| F4 | （low）SPEC-005 T1 浏览期口径缺落档（→t22） |

## 5. v2/v2.1 findings

| 编号 | 一句话定义 |
|---|---|
| F1 | outdated v1 只覆盖插件（demo.wx digest wrapper 口径差）；覆盖面评估→v2.1 t13 文档，v3 选 B |
| F2 | rpc_market.py 服务工厂首分支缺 catalog_path=死分支，market.install 恒卡 catalog 门（MARKET_INDEX_UNAVAILABLE）（→t7 修） |
| F4c | 锁回写竞态（277/515ms）；接受为 v2 已知边界=journal 最终一致 |
| F6 | home 三解析口不一致（→v2.1 t13 market/home.py 单一解析门根治；后端注释「F6」均指此） |
| F-A | （blocker）卸载 sqplug- 键双失效：镜像残留 + unmount 幽灵工具（→t8 extra.listing_id 权威链 + resolved id unmount） |
| F-B | （high）插件恒 outdated：安装期未记索引 pin（→t8 extra.pinned_sha256 同源比对，legacy 回退旧链） |
| F-C | （medium→撤回）图标 shopping-bag≠store 误报：行号读自中间快照，全栈已是 store（t9 销项） |
| F-G | 卸载审计行 listing_id 为空（存储键卸载路径）（→v2.1 t13 补 resolved_listing） |
| F10 | outdated banner 被搜索态 v-if 链/grid 挤压、两态显示异常（→t16 迁 .mk-main 顶部；前端「t16/F10」注释指此） |

## 6. v3 findings（t6 冒烟 + t7 终审 + t12 复验 + t13 终审）

| 编号 | 一句话定义 |
|---|---|
| F1 | （medium）index 缺 missing_skills/id_collision_with 标记（→t9 annotate_persona_index 两键恒在） |
| F2 | （medium）契约改写 R3 误吞 R4（→t9 R3 零字面量判别 + 3 golden + 幂等） |
| F3 | （上游边界）自动 post-yield 父合成缺 host_execute→ModeResolutionError（host_capability_required）；接受为已知边界记 SPEC-008 §6.1，未来上游 PR 候选 |
| F4 | （high）installable=false：installable_kind 不含 expert\|team + pre-stamp artifact 门丢 persona（kept=0 根因）（→t9） |
| F5 | （high）stripListingPrefix 只剥冒号前缀，canonical 为点前缀（→t10 正则 [.:]；activation.test.ts「F5」注释指此） |
| F6 | （medium）CLI 离线激活路径缺（[[agents]] 写入/restart 注记）+ info activationPreview（→t9） |
| F7 | （high）activation wire 形状 mismatch：后端嵌套 data.activation，前端按扁平消费（→t10） |
| F8 | （high）members wire 形状 mismatch：后端已解析数组，前端按原始串消费（→t10 数组消费 + malformed{raw} 兜底） |
| F9 | **编号复用两次**：①t7 终审（集成卫生）router 二进制/_tools 脚本排除，已处置（checkpoint 94faf45b0/d67cd4760 不含）；②t12 复验新发现（medium）：team installed 徽标/chat 刷新不保持——activations 内存 reload 丢失 + slim search 行无 extra.members→roster 无源（→t14 localStorage 持久化 + agents.list 交叉核验 + refreshAgents 前置）。**前端代码注释的 F9 均指②** |
| F10 | （环境）pytest-asyncio 缺失阻塞 unit async；批准 overlay/系统 python 口径闭环，纯环境零代码 |
| F11 | （low 文档）F3 known-issues 文档未落地（SPEC-008 grep 零命中）（→t15 §6.1 四要素） |
| O2 | （info）卡级 missing 徽标懒加载（开抽屉才载）=SPEC-008 §5.1 设计行为，接受非阻断 |

## 7. 其他内部术语

| 术语 | 一句话定义 | 仓内锚点 |
|---|---|---|
| guard 1 | t17 四守卫之一：装后惰性——sqplug- 条目不进生效技能集 + 技能面视图过滤 kind=plugin（disabled 双旗；两层口径=lifecycle HIDDEN + is_skill_available_live False） | SPEC-004 §1.1/§4 |
| guard 2 | t17 四守卫之二：命名识别——存储键与锁身份同为 sqplug- 值 | SPEC-004 §1.1 |
| guard 3 | t17 四守卫之三：镜像原子 + reconcile——tmp+os.replace 原子改名，崩溃孤儿由 reconcile 清理 | SPEC-004 §1.1/§4 |
| guard 4 | t17 四守卫之四：文档化——机制落档 SPEC-004 §1.1 | SPEC-004 §1.1 |
| U1–U5 | v2 GUI 五裁决：U1 详情才 i18n（后被 SPEC-006 §3.1 GUI 本地化取代）/U2 徽标不替 confirmRisk（riskMarkers 仅预览）/U3 访客 isLocalOwner 隐藏装卸/U4 market 图标 store/U5 index.build 不进 GUI（CLI-only） | SPEC-006 §3.1；台账 2026-11-17 16:06 |
| captain/codex | 内部协作 agent 角色名（团队队长/评审席），非仓库概念；裁决记录见台账 | — |
| user m03754 | 用户裁决消息号：去重复合键扩 profession 五元组（显示名+职业全同才合并；FBSir 7 保留→curated 剔 3 留 5） | SPEC-007 §7 |
| user-mNNNNN | 用户会话消息号泛式，定义在会话历史不在仓内 | — |
| Q1–Q8 | 规格裁决问题（已在仓内） | SPEC-000 §10 |
| S1–S4 | 插件四面 spike（已在仓内） | specs/spikes/ |
| T1–T8/TC1–TC8 | 威胁表/检查（已在仓内） | SPEC-005 |
| t3:requires-download 等 | risk token=SPEC-005 威胁派生的数据标识符，**不是任务号**（grep 误报源） | SPEC-005 |

## 8. 现存代码注释引用清单（2026-11-21 grep 基线，供 DOC-2 改写）

后端（src/opensquilla/market/ 27 处 + gateway/rpc_market.py 3 处）：

| file:line | 引用 | 轮次归属 |
|---|---|---|
| market/home.py:1,19 | F6 | v2-F6 |
| market/home.py:3 | captain t13 ruling | v2-t13 |
| market/loader.py:646 | F6 | v2-F6 |
| market/plugin_contract.py:13 | captain | 角色名（v1 spike 采纳） |
| market/read_surface.py:21,134,523 | F6 | v2-F6 |
| market/read_surface.py:262 | t14 read methods | v1-t14 |
| market/read_surface.py:768 | t13 | v1-t13 |
| market/sources/base.py:1282-1283 | t8 + user m03754 + t11 | v3-t8/用户裁决/v3-t11 |
| market/sources/base.py:1292 | t2 | v3-t2 |
| market/sources/base.py:1620 | F6 | v2-F6 |
| market/transaction.py:132 | F6 | v2-F6 |
| market/transaction.py:154,579 | captain t17 ruling, guard 1/3 | v1-t17 |
| market/transaction.py:245 | codex | 角色名 |
| market/transaction.py:588,638,1522,1599 | captain guard 1/2 | v1-t17 |
| market/transaction.py:1708,1822 | guard 3, captain t17 | v1-t17 |
| market/transaction.py:1946 | F-A (t8) | v2-F-A/v2-t8 |
| market/transaction.py:1984 | F-G | v2.1 F-G（v2-t13） |
| market/transaction.py:2584 | F-B (t8) | v2-F-B/v2-t8 |
| gateway/rpc_market.py:142 | F-A (t8) | v2-F-A/v2-t8 |
| gateway/rpc_market.py:170,222 | t14 | v1-t14 |

前端 market 相关（38 处，含测试；路径相对 opensquilla-webui/src/）：

| file:line | 引用 | 轮次归属 |
|---|---|---|
| composables/market/useMarket.ts:119,435,518 | F9 (t14) | v3-F9②/v3-t14 |
| composables/market/useMarket.ts:263,425 | t12-①/t12 | v2-t12① |
| composables/market/useMarket.ts:380 | t12-② | v2-t12② |
| composables/market/activation.ts:9 | t5/t10 | v3-t5/t10 |
| composables/market/activation.test.ts:16,49 | t10/F5 | v3-t10/v3-F5 |
| composables/market/activationWire.test.ts:11,13,138,183,184 | t10,F7/F8,t9 | v3 |
| composables/market/useMarket.test.ts:17,334 | t4/t5 | v2-t4/v3-t5 |
| composables/market/useMarket.test.ts:20,221 | t12-① | v2-t12① |
| composables/market/useMarket.test.ts:426,598,620 | F9 (t14) | v3-F9②/v3-t14 |
| composables/market/useMarket.test.ts:190 | 't3:requires-download' | risk token（非黑话，白名单） |
| views/market/MarketView.vue:59 | t16/F10 | v2-t16/v2-F10 |
| views/market/MarketView.vue:166 | t4 | v2-t4 |
| views/market/MarketView.vue:168 | t5 | v3-t5 |
| views/market/MarketView.vue:181,425 | t3 | **存疑**：git blame 证实出自 v3 后提交 759b0c565（GUI 本地化+kind filter），该轮无台账记录，编号不可解析 |
| views/market/MarketView.vue:205 | t12-② | v2-t12② |
| views/market/MarketView.vue:210 | U3 (captain ruling) | U3 |
| views/market/MarketView.vue:236 | F9 | v3-F9② |
| views/market/MarketView.test.ts:14,531 | t4/t12 | v2 |
| views/market/MarketView.test.ts:202 | F9 | v3-F9② |
| views/market/MarketView.test.ts:497 | t16/F10 | v2 |
| views/market/MarketView.test.ts:585 | U5 (captain ruling) | U5 |
| components/market/MarketInfoDrawer.vue:213,260 | t12-② | v2-t12② |
| components/market/MarketSourcesPanel.vue:74 | t4/blueprint U5 | v2-t4/U5 |

基线注记：
- 审计 DOC-2 锚点 base.py:1279 现为 :1282-1283（行漂移）；所列 agent_install.py:206-208（F5/F2）在基线 HEAD 已是纯技术注释（SPEC-008 §1 冒号/点前缀说明），无字面 F 编号——该锚点无需改写，DOC-2 执行时以本清单 grep 实况为准。
- 改写纪律（ADR 0009 规则 4）：去编号、留理由；每条改写后的注释须自包含技术事实 + 仓内锚点（SPEC/ADR/file:symbol）。改写后按 ADR 0009 后果节命令复扫。

## 9. 审计编号对照

handoff/COGNITIVE-AUDIT.md 使用独立编号（BUG-1/2、DOC-1..6、NAM-1..12、ABS-1..14、RESP-1..8、CTX-1..11、F1–F18、B1–B13），定义在该文件 §1–§4 表内（本仓可 grep）。其 F# 与台账 FN 是**不同体系**——冲突速查见 §0。审计 §7 的轮 1 范围标注使用审计编号。
