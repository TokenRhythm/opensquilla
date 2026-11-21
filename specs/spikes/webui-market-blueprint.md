# WebUI 市场面板接线蓝图（t1 侦察 · uiscout · 2026-11-18）

状态：RECON-ONLY 产物。**本轮未修改 `opensquilla-webui/` 与 `src/opensquilla/` 任何文件**（只读取）。
所有断言均为本轮实测行号；实现轮（t4/t5）开工前请对锚点行做一次 `grep` 复核，行号会随上游提交漂移。

侦察范围：`opensquilla-webui/`（Vue 3.5 + Vite 8 + vitest 4.1.9 + Playwright 1.60 + happy-dom 20）与后端既有 `market.*` RPC 面（`src/opensquilla/gateway/rpc_market.py`、`src/opensquilla/market/`）。
硬约束复述：PR 中立（不得出现内部/宿主专用字面量）、禁改 `src/opensquilla/skills/hub/` 与 `engine/`、禁新增 HTTP 端点（市场只走既有 WS dispatcher）。

---

## 0. 一页结论

| 面 | 结论 | 关键锚点 |
|---|---|---|
| RPC | 前端已有三层 RPC 栈，**零改 `lib/rpc.ts`**；面板只消费 `stores/rpc.ts` 的 `call/on/supportsMethod/waitForConnection` | `opensquilla-webui/src/lib/rpc.ts:212`、`opensquilla-webui/src/stores/rpc.ts:195` |
| 后端面 | `market.search/info/outdated/sources`（read）+ `market.install/uninstall/index.build`（admin）**已存在**，无需新增 | `src/opensquilla/gateway/rpc_market.py:211,225,145,239,110,124,153` |
| 视图 | 接一条 sidebar 目的一行路由 meta 即可（nav 单源于 route meta）；hub 复用 `RouteHubShell` | `opensquilla-webui/src/router/sharedRoutes.ts:56`、`opensquilla-webui/src/router/nav.ts:64` |
| 图标 | `IconName` 联合类型里**没有** market/store 图标，必须新增一个 key | `opensquilla-webui/src/utils/icons.ts:3-21`、`:27`、`:120` |
| i18n | 6 份 locale 全键对齐是**硬门禁**（进 `npm run typecheck`）；listing 自带 `i18n` map，需 locale→tag 映射 | `opensquilla-webui/scripts/check-i18n.mjs:15`、`src/opensquilla/market/contracts.py:1068-1102` |
| 风险确认 | 已有 `useConfirm()` 单例 + 两处"先试→被拒→确认→重试"先例，直接照搬 | `opensquilla-webui/src/composables/useConfirm.ts:35-50`、`composables/skills/useSkillProposals.ts:146-169` |
| 测试 | 三种成熟范式可选：`?raw` 源码契约测 / 假 rpc 对象组合测 / happy-dom 挂载测 | `opensquilla-webui/src/App.sidebar-contract.test.ts:1-45`、`vite.config.ts:87-88` |
| 构建 | 产物直写 gateway 静态目录，`dist/` **入仓**；改前端必须 `npm run build` 再提交 | `opensquilla-webui/vite.config.ts:57`、`src/opensquilla/gateway/control_ui.py:104` |

---

## 1. ① RPC 调用面

### 1.1 传输层（不需要改，只需要知道语义）

`opensquilla-webui/src/lib/rpc.ts`（848 行）= `class RpcClient`，单条 WS 上的 JSON 帧协议。

- 请求：`call(method, params, options)` `lib/rpc.ts:212` → 发帧 `{type:'req',id,method,params}` `lib/rpc.ts:273`。
- 响应：`{type:'res',ok:true,payload}` → **resolve 的是 `payload` 本身**（不是整帧）`lib/rpc.ts:517-520`。
- 错误：`ok:false` + error 对象 → reject 一个带 `code/details/retryable/retry_after_ms/accepted` 的 Error `lib/rpc.ts:521-536`。三类本地错误：`RpcTimeoutError`（`code='RPC_TIMEOUT'`）`lib/rpc.ts:39`、`RpcAbortError` `:51`、`RpcTransportError`（`'RPC_TRANSPORT_ERROR'`，带 `accepted`）`:67`。
- 超时是**可选**的：只有 `options.timeoutMs>0` 才挂计时器，默认 `timeoutAction='reject'` `lib/rpc.ts:259-268`。⇒ 市场安装（下载+校验，可能几十秒）**必须显式给 `timeoutMs` 或干脆不给**；给 `'reconnect'` 会打断在途事务，禁用。
- 服务端事件：`{type:'event',event,payload,meta}` → `_emit(event,payload,meta)` 且额外 `_emit('*',…)` `lib/rpc.ts:537-541`；订阅 API `on(event,handler)` `lib/rpc.ts:303`。
- 握手：服务端推 `connect.challenge` `lib/rpc.ts:439` → 客户端回一条 `method:'connect'` 请求，参数 `{minProtocol:3,maxProtocol:3,caps:['session.answer_generation_reset.v1','session.turn_committed.v1'],client:{name:'opensquilla-web'},auth:{token?,guestSessionKey}}` `lib/rpc.ts:462-477`；含 `protocol` 的 Hello 帧落 `policy` / `auth.guestSessionKey`，状态置 connected 并发 `'_hello'` `lib/rpc.ts:488-515`。
- 访客态：key 形如 `/^osqg_[A-Za-z0-9_-]{43}$/`，存 localStorage `'opensquilla.guestSessionKey'` `lib/rpc.ts:118-119`。

### 1.2 状态层（面板真正依赖的 API）

`opensquilla-webui/src/stores/rpc.ts`（252 行）pinia `useRpcStore` `:78`：

| API | 行号 | 市场面板用法 |
|---|---|---|
| `call<T>(method,params,options)` | `:195` | 全部 `market.*` 调用 |
| `on(event,handler)` | `:211` | （v2 暂不订阅事件，见 §1.5） |
| `waitForConnection()` | `:219` | 首屏加载前先等连上，照搬 `useSkillsCatalog.ts:539-544` |
| `supportsMethod(name)` | `:182` | 能力探测：Hello 的 `features.methods` ∖ `unavailableMethods` |
| `supportsEvent` / `markMethodUnavailable` | `:186` / `:190` | 后者用于"网关版本太旧"降级 |
| `isConnected` | `:88` | 渲染"未连接"占位 |
| `isLocalOwner` | `:90` | `auth.principal.isOwner === true`——**用它 gate 安装/卸载按钮**（admin scope） |
| `canManageProjectWorkspaces` / `canChooseProject` | `:99` / `:102` | 与本项目无关，仅说明 gate 惯例 |

- WS 地址默认 `${ws|wss}//${location.host}/ws` `stores/rpc.ts:15-18`；可被 localStorage `'opensquilla.wsUrl'` `:10`、sessionStorage `'opensquilla.wsToken'` `:11` 覆盖；URL `?token=` 深链在 `:39-60` 消费后清掉。
- 断连时所有 feature 状态清空 `stores/rpc.ts:110-119` ⇒ `supportsMethod()` 在重连后会自然回落，**不要在面板里缓存探测结果超过一次连接**（照 `useProjectWorkspaces.ts:49` 的写法每次判断）。
- 客户端**没有** per-method 的 scope 表；scope 只在网关判（`src/opensquilla/gateway/rpc/registry.py:198-207`）。所以前端只能：① 用 `supportsMethod` 判"有没有这个方法"；② 用 `isLocalOwner` 判"我大概能不能装"；③ 真正把 admin 调用打给非 owner 连接时收到 `UNAUTHORIZED` 错误（`src/opensquilla/gateway/protocol.py:410` `ERROR_UNAUTHORIZED = "UNAUTHORIZED"`），必须当作可展示的失败处理。

### 1.3 便捷层

`opensquilla-webui/src/composables/useRpc.ts`（131 行）：

- `useRpcEvent(event,handler)` `:20`：自动在 `onUnmounted` 退订。
- `useRpcCall<T>(method,params,{callOptions})` `:44`：返回 `{data,loading,error,execute}`，挂载后自动打一次，条件是 `rpc.isConnected && optionalSessionRpcAllowed.value` `:95-121`，并按 `` `${method}:${JSON.stringify(params)}` `` 去重合并 `:10-14`。
- **坑**：那个自适应闸门 `optionalSessionRpcAllowed` 来自 `src/composables/chat/sessionBootstrapAdmission.ts:13`，默认超时/动作是 `optionalSessionRpcCallOptions = {timeoutMs:10000, timeoutAction:'reconnect', abortAction:'reconnect'}` `sessionBootstrapAdmission.ts:15-24`。这是为会话引导期设计的。市场搜索/详情**建议直接用 `rpc.call()` 自己管 loading**（像 `useSkillRegistry` 那样），不要套 `useRpcCall`，否则 10 秒后触发 reconnect 语义，把一次慢搜索变成断线重连。

### 1.4 既有 `market.*` 方法与载荷（后端已就绪，前端零猜测）

注册方式＝装饰器 `@_d.method(name, scope=…)`（`_d = get_dispatcher()`，`rpc_market.py:35`）。方法行号：

| 方法 | 行号 | scope | params | 返回 envelope |
|---|---|---|---|---|
| `market.install` | `rpc_market.py:110` | `operator.admin` | `{listingId\|id, confirmRisk?:bool}` | `_envelope(MarketOperationResult)` `:86` |
| `market.uninstall` | `:124` | `operator.admin` | `{listingId\|id}` 或 `{installId}` | 同上；成功后同进程 `unmount_plugin` `:137-141` |
| `market.outdated` | `:145` | `operator.read` | 无 | `_read_envelope(ReadOperationResult)` `:90` |
| `market.index.build` | `:153` | `operator.admin` | `{sources?,addTaps?,includeBundled?,outDir?,catalogId?,generatedAt?}` | 无源且无登记时返回**拒绝结果**（不是错误帧）`:174-187` |
| `market.search` | `:211` | `operator.read` | `{query\|q, kind?, limit?}`（`SEARCH_LIMIT_DEFAULT=50`，`src/opensquilla/market/read_surface.py:72`） | `_read_envelope` |
| `market.info` | `:225` | `operator.read` | `{listingId\|id}`（缺失 → handler `raise ValueError` `:232` ⇒ 变成 RPC 错误帧） | `_read_envelope` |
| `market.sources` | `:239` | `operator.read` | 无 | `_read_envelope` |

scope 归类集中在 `src/opensquilla/gateway/scopes.py:380-386`；`rpc/registry.py:616-640` 有"装饰器 scope 与中央表不一致就报错"的自检 ⇒ **前端不要试图绕，也不要指望新增方法免登记**。

**载荷形状（前端 TS 类型就按这个写）**

- 写路径 `MarketOperationResult`（dataclass 字段 `transaction.py:528`，`to_dict()` `:542-559`，其中 `"needsConfirmation"` 在 `:552`）：
  `success, operation, listingId, kind, name, installId, path, unchanged, needsConfirmation, confirmationToken, message, resolution, diagnostics[], audit, data[]`。
- 读路径 `ReadOperationResult.to_dict()`（`src/opensquilla/market/read_surface.py:88-121`）：
  `success, operation, message, data[], item, diagnostics[], partial, total`。
- `market.search` 的 `data[]` 行由 `_row()` 给出（`read_surface.py:286-298`）：`{id,kind,name,summary,tags,version,adapter,installable}` —— **不含 risk、不含 artifact**（Option B 后已含 `i18n`，见 SPEC-006 §3.1）。⇒ 列表页渲染基础字段 + 客户端本地化 UI 文案；名称/摘要按当前 UI 语言客户端本地化（search 行已带 `i18n`，见 §3.3 裁决注）。
- `market.info`：`item = listing.to_payload()`（`read_surface.py:459-471`；payload 定义 `contracts.py:1068-1102`，含 `id,kind,name,summary,source`，可选 `i18n,description_file,version,artifact,tags,requires,install,risk,license,provenance,avatars,artifacts,extra`），`data[0] = {riskMarkers[],sourceResolution{…},installable}`，`riskMarkers` 取值 `T1:visibility|T1:risk-level-high|T3:download-install|T3:requires-download`（`read_surface.py:412-438`），`sourceResolution` 预览 `:371-409`。
- 未找到 listing ⇒ `success:false` + diagnostic `LISTING_NOT_FOUND`（`read_surface.py:474-485`）。**这是结果不是异常**，前端别只 catch。

### 1.5 能力探测与降级

- `market.*` 是否在 Hello 的 `features.methods` 里？是：`_build_features(dispatcher)`（`src/opensquilla/gateway/websocket.py:1459-1477`）直接返回 `dispatcher.list_methods()`，在 `:1092` 随 Hello 下发。⇒ 前端 `rpc.supportsMethod('market.search')` 就是权威的新老版本判据，照 `useSkillRegistry.ts:262-264` 的探测写法做整块 UI 显隐。
- 长任务不要指望 detached：`_DETACHED_RPC_METHODS` 目前只有 `meta.drafts.list` + `skills.install` + 一批可选读（`websocket.py:97-101`）。`market.install` **不在其中**（改它属网关侧，本轮不动），所以安装期间该连接上的请求会被串行化 ⇒ **安装中禁用其它市场 RPC**（用 §4 的 `createSkillMutationGate` 同款互斥：`composables/skills/useSkillMutationGate.ts:18-33`）。
- 若将来要取消在途安装，`skills.install.cancel` 有先例（`useSkillRegistry.ts:559`），`market.*` **无对应方法**，v2 不要臆造。

---

## 2. ② 视图接线

### 2.1 路由与导航（加一条 nav = 改一行）

- `src/router/index.ts`：basePath 取 `#opensquilla-data`.dataset.basePath `|| '/control'` `:16-20`；路由表 = `sharedRoutes` + (`capabilities.hasWebConfig` ? `webRoutes` : `[]`) + `desktopRoutes` + catch-all `:25-30`；`createWebHistory(basePath)` `:33`；文档标题 `routeTitle()` 依 `meta.titleKey` → `nav.${route.name}` → `meta.title` `:68-81`。
- `src/router/sharedRoutes.ts:56`（skills 条目）就是"带 nav 的 Work 区一级入口"的模板；`navOrder` 现状：chat 10（`:34`）、skills 40（`:56`）、cron 50（`:58`）、usage 60（`:43`）⇒ **市场取 `navOrder: 45`** 落在 skills 与 cron 之间，不动既有条目。
- `meta` 可用字段全部在 `src/router/meta.ts:3-35` 声明合并：`title,titleKey,group('Work'|'Operate'|'Observe'|'Settings'),icon:IconName,nav('primary'|'bottom'),navOrder,navLabelKey,platforms,viewKey,routeTransition,keepAlive,skin`。**新增 meta 字段必须先在这里声明**，否则 vue-tsc 不认。
- 单源生效链（不用改任何组件就有 sidebar 项 + 命令面板项）：
  `getWorkNavigationSection()` `src/router/nav.ts:64-73`（filter `nav:'primary'` ∧ `group==='Work'` ∧ 平台，去掉 `/chat`）→ `navTitle()` `:33-46`（`meta.navLabelKey` → `nav.${name}` → `meta.title`）→ `src/app/useNavigation.ts:5-8` 的 `workNav` → `App.vue:634` 解构 → `App.vue:64-75` 渲染 `router-link.sidebar-fn-item`（`v-for` + `Icon` + `item.title`）。命令面板同理：`src/components/CommandPalette.vue:190-213` 直接遍历 `getWorkNavigationSection()`。
- **需要手工加的两处特例**（hub 家族的高亮语义）：`App.vue:907-919` 有 `OVERVIEW_NAV_PATHS` / `SKILLS_CHANNELS_HUB_PATHS` / `MOBILE_MORE_PATHS` 三个 path 集合，`isPrimaryNavActive()` `:915-919` 对 `/usage`、`/skills` 做特殊判定；`CommandPalette.vue:203` 对 `/skills` 追加 `/channels` 兄弟项。若市场只做**单路由**，这些都不碰；若做 hub（多路由共壳），才需要扩集合。
- 视图缓存：`App.vue:321-338` 是 `router-view` + `<KeepAlive :max="12">`，key 取 `route.meta.viewKey || route.name` ⇒ 新视图给一个稳定 `viewKey` 即可，`:max` 不用动。
- 平台路由面：`webRoutes`（`src/router/webRoutes.ts:13-15`，Settings 覆盖层，双平台共享）与 `desktopRoutes`（`src/router/desktopRoutes.ts:8`，当前为空数组）都不该碰 ⇒ 市场路由放 `sharedRoutes.ts`，`platforms:['web','desktop']`。

### 2.2 复用哪种壳

| 方案 | 做法 | 代价 | 判定 |
|---|---|---|---|
| A. 挂进 Skills & Channels hub | `views/SkillsChannelsHubView.vue`（21 行）往 `TABS` 加第三项，`:keep-alive-max="2"`→`3` | 破坏既有 hub 文案语义（`nav.skillsChannels`）与 `MOBILE_MORE_PATHS` 假设，且市场是"发现/安装"而非"已装管理" | 不推荐 |
| B. 独立一级路由 `/market` + 单视图 | 新 `views/MarketView.vue`，一条 route 记录 | 最小侵入，nav/palette 自动生效 | **推荐** |
| C. 新 hub `/market` + `/market/…` | 复用 `components/RouteHubShell.vue:1-80`（props `{tabs:{path,labelKey,icon,component}[], ariaLabelKey, keepAliveMax, mobileEqualTabs?}`，`RouterLink` tab 条 + KeepAlive，`:65-71` 有 `route.path` 同步 watch） | v2 只有 browse/detail 两态，detail 用对话框更合适 | 备选 |

### 2.3 可复用组件（按价值排序）

- `components/skills/SkillsAddDrawer.vue`（1296 行）——**最贴近市场面板的现成结构**：`Teleport to body` + scrim + `aside role="dialog" aria-modal` `:31-78`，来源 tab 条 `:31-78`，`aria-live` 状态播报 `:80-85`，**安装队列** `:87-205`（每项 spinner/check/info/clock 图标、状态标签 `t(\`cronSkills.registry.queueStatus.${status}\`)`、`<details>` 诊断、重试/确认按钮 `:186-201`）。市场安装队列照此裁剪。
- `components/skills/SkillTile.vue:1-2`——文件头注释即 "Marketplace-style skill tile: icon + name + one-line (locale-aware)"，市场卡片直接沿用其类名体系。
- `components/skills/SkillDetailDialog.vue`——`<dialog>` + `showModal` + backdrop 关闭 `:1-30`，详情弹窗照搬骨架。
- `views/SkillsView.vue`（1405 行）版式：舞台根 `class="sk-stage control-stage control-stage--spacious"` + 标题/副标题 + 搜索框 + overview 幽灵按钮 + 主操作按钮 `:2-38`，`role="dialog"` 概览模态 `:41-53`，分组 `SkillGroup` `:129-144`，空态 `.state/.state-icon/.state-text` `:146-150`。全局骨架类 `.control-stage*` 在 `src/styles/apple-modern.css:481-505`；skills 自己的样式在 `views/SkillsView.vue:443` 的**非 scoped** `<style>` 块里（`.sk-*`），drawer 用 `<style scoped>`（`SkillsAddDrawer.vue:743`）——**沿用 `sk-` 前缀 + 全局块**能被既有主题覆盖。
- 图标：`src/utils/icons.ts` `export type IconName` 联合 `:3-21`、`const ICONS: Record<IconName,IconDef>` `:27`、`getIconSvg(name,size)` `:120`（未知名只 `console.warn('[icons] Unknown icon')` 并返回空串——**静默失败，必须真加 key**）。现有 80 个名字里**没有** `market`/`store`/`grid`/`package`；语义最近的是 `download`、`cloud`、`folder`、`target`。路由 `meta.icon` 是 `IconName` 类型（`router/meta.ts:10`），所以：要么复用 `download`，要么在 `:3-21` 与 `:27` 同时加 `market`（一个 `<rect>`+`<path>` 的 stroke 图标即可，风格与其他 24×24 `fill=none stroke=currentColor` 一致）。

### 2.4 状态管理惯例

- 项目用 pinia 2.1.7，但**技能域没有 store**：状态全在 composable（`useSkillsCatalog` 569 行、`useSkillRegistry`、`useSkillDetailController`），视图只做编排 ⇒ 市场照抄"composable 持有状态 + 视图消费"，不要新开 pinia store。
- 加载骨架模板：`useSkillsCatalog.ts:539-554` —— `await rpc.waitForConnection()`（catch → `return false`）→ `rpc.call<T>('skills.list',{includeLifecycle:true})` `:546` → normalize → 返回布尔；出错 `console.warn` 后 `false`。
- 变更闸门模板：`createSkillMutationGate()` `useSkillMutationGate.ts:18-33`（`acquire(owner)` 单持有者、`release`、`owner` computed）——安装/卸载串行化直接复用该文件（跨模块 import 允许，它在 `composables/skills/` 下、非 `hub/`）。
- Toast：`useToasts()` → `{toasts,pushToast,dismissToast}`，`pushToast(message,{tone?,duration?,action?})` `src/composables/useToasts.ts:35`、`:51`。

---

## 3. ③ i18n

### 3.1 机制

`src/i18n/index.ts`：`createI18n({legacy:false, globalInjection:true, locale:'en', fallbackLocale:'en'})` `:19-23`；`SUPPORTED_LOCALES = ['en','zh-Hans','ja','fr','de','es']` `:11`，`DEFAULT_LOCALE='en'` `:15`；en 直接打包，其余 `loaders` 动态 import 分片 `:39-47`；`normalizeLocale` 把任意 `zh*` 归一到 `'zh-Hans'`。取词：组件内 `const {t} = useI18n()`；模块级 `export const t = i18n.global.t`。

### 3.2 落点与**硬门禁**

- 文案文件：`src/locales/{en,zh-Hans,ja,fr,de,es}.json`（6 份）。顶层现有 19 个命名空间：`channelStatus, chat, chrome, common, console, cronSkills, errorBoundary, errors, monitorSupport, nav, notFound, sessions, settings, setup, shared, updates, usageLogs, workbench, workspaces`。
- 导航标签命名空间是 `nav.*`（`nav.skills:"Skills"`、`nav.skillsChannels:"Skills & Channels"` …）⇒ 市场必须加 `nav.market`。
- 技能域现有做法：**一个大命名空间复用**（`cronSkills.registry.*` / `cronSkills.skillDetail.*` / `cronSkills.proposals.*`…）。市场建议新开顶层 `market.*`（与 `cronSkills` 平行），键位照 `cronSkills.registry` 的粒度（`drawerTitle/drawerSubtitle/searchLabel/queueStatus.*/installAnyway/…`）。
- **门禁**：`scripts/check-i18n.mjs` —— `en.json` 是权威键超集 `:5`；`OTHER_LOCALES=['zh-Hans','ja','fr','de','es']` `:15`，逐 locale 报 MISSING / EXTRA；**`zh-Hans` 额外查"未翻译"**（值与 en 完全相同且含拉丁字母）`:16-19`（`LEAKAGE_LOCALES`）。它挂在 `npm run typecheck` → `check:architecture`（`opensquilla-webui/package.json:13`、`:15`）里 ⇒ **加一个键就要加 6 份，且 `zh-Hans` 必须真翻译**（`ja/fr/de/es` 允许与 en 同值，但必须存在）。这是 t4 最容易踩的红线。
- 中立性自查也在这条链上：`check-i18n.mjs` 只查键与英文泄漏，**不查敏感字面量** ⇒ PR 中立靠 grep 门禁（团队纪律），文案避免内部品牌名/宿主名。

### 3.3 listing 内容本地化（Q5 对齐）

- 数据侧：`Listing.i18n: dict[tag, dict[field, str]]`，标签是 BCP-47，v1 只用 `'zh'`/`'en'`（校验与诊断 `contracts.py:1125-1154`，报错串 `contracts.py:1148`）；取词方法 `Listing.localized(field, locale)` 优先级 `i18n[locale][field] → 基础字段`（`contracts.py:792-806`）；序列化 `to_payload()` 仅在非空时输出 `i18n`（`contracts.py:1076-1077`）。
- 前端侧：**webui locale 码是 `'zh-Hans'`，listing 标签是 `'zh'`** ⇒ 必须显式映射，且 `market.info` 的 `item` 与 `market.search` 行均带 `i18n`（Option B 后 `_row` 已携带，见 SPEC-006 §3.1）。
- 现成先例可仿：`useSkillsCatalog.ts:283-290` `localizedSkillDescription(skill, localeStr)` 用 `localeStr.startsWith('zh')` 选中文字段 —— 市场写一个纯函数 `localizeListing(item, locale, field)`：`map = {'zh-Hans':'zh','ja':null,…}`，`locale.startsWith('zh') → 'zh'`，其余 → `'en'`/基础字段；**对全部 6 个 SUPPORTED_LOCALES 生效**（`ja/fr/de/es` 目前 listing 无对应标签 ⇒ 一律回落到基础英文字段，行为与 SPEC-001 I3 宽容一致）。纯函数便于单测（§5）。
- 若要在**列表**页就显示中文名/摘要：只能对每个可见行补一次 `market.info`（N+1）。折中建议：列表显示基础 `name/summary`，进详情才本地化；或（若 t4 要更好体验）首屏并发上限 ≤8 的 info 预取 + 结果缓存，仿 `useSkillRegistry` 的 in-flight 计数做法。**不要**为省请求去改后端 search 行（那是改 `read_surface.py`，超出"禁改 hub/engine"但会扩大 PR 面 —— 需 captain 裁决）。

---

> **【U1/§3.3 已裁决·Option B】** captain 采纳 search row 携带 i18n：`read_surface.py` `_row` 增完整 `i18n` map、`search_listings` haystack 纳入 zh name/summary；GUI 卡片与详情抽屉共用 `localizedListingField` 客户端本地化（0 额外请求，不改 hub/engine、不新增端点/RPC 方法）。上文 §3.3 ①/N+1 折中与『不要改后端 search 行』作废，详见 SPEC-006 §3.1。

## 4. ④ 安装确认（exit 3 等价物）UI

### 4.1 后端契约

- 通用门（listing `risk`）：`transaction.py:1153-1178` —— 未 `confirm_risk` 且命中 T1/T3 → diagnostic `code='CONFIRM_RISK_REQUIRED'`、`details.triggers`、`needs_confirmation=True`。
- hub 扫描门（技能/hub 复用路径）：`transaction.py:1479-1531` —— `SCAN_CONFIRMATION_REQUIRED` 且 `details.confirmationToken`；确认安装后审计写 `riskAcknowledged` `:1604`。
- 关键差异（前端必须记住）：**HTTP 状态/RPC 错误不会用来表达 exit 3**。`rpc_market.py:86-91` 把结果包成 `{ok,data}`；`market.install` 未带 `confirmRisk` 时返回的是一个 **`success:false / needsConfirmation:true` 的正常结果**（`transaction.py:542-559` 的字段），而 `market.index.build` 无源时甚至返回 `ok:false` 的数据体（`rpc_market.py:174-187`）。⇒ **不能只 catch 异常，必须检查 `data.success` / `data.needsConfirmation` / `data.ok`。**
- 二次确认参数是**布尔** `confirmRisk`（`rpc_market.py:119` `confirm_risk=bool(body.get("confirmRisk"))`），token 由服务端自取（`transaction.py:1485`、`:1505`）；返回里的 `confirmationToken` 只作展示/审计，**不要回传**（与 skills 的 `riskConfirmation` 字符串路径不同，别照抄）。

### 4.2 现成 UI 资产

- `src/composables/useConfirm.ts`（93 行）：模块级单例状态；`confirm({title,body,primaryLabel?,primaryClass?}):Promise<boolean>` `:35-50`（默认按钮文案 `t('shared.confirm.defaultPrimary')`、默认样式 `btn--danger`）；`confirmChoice({...secondaryLabel...}):Promise<'cancel'|'secondary'|'primary'>` `:55-75`（三态）。由全局挂载的 `components/ConfirmModal.vue` 渲染（消费 `confirmState/resolveConfirm/resolveConfirmChoice` `:52-56`），已有 `ConfirmModal.a11y.test.ts`。**无需注册、任何地方 import 即用。**
- 先例 A（最贴近市场：无 token 的"确认即强推"）：`composables/skills/useSkillProposals.ts:146-169` —— 先正常调用；返回 `status==='refused' && reason.includes('gates')` → `await confirm({title,body})` → 用户点头后**带 `force:true` 重发**。
- 先例 B（带 token 的技能风险确认）：`useSkillRegistry.ts:67-80` 两个纯函数 `skillInstallRequiresRiskAcknowledgement()` / `skillInstallRiskConfirmation()`（从 `diagnostics.find(code==='SCAN_CONFIRMATION_REQUIRED').details.confirmationToken` 取值）；队列重试 `retryQueueItem(id, acknowledgeRisk)` `:513-540` 经 `processQueueItems` `:395-402` 发 `{force:true, riskConfirmation:token}`；UI 上按钮文案切到 `t('cronSkills.registry.installAnyway')`、`data-testid="skills-install-acknowledge-risk"`（`SkillsAddDrawer.vue:186-201`），事件 `emit('retry', id, item.requiresRiskAcknowledgement)` `:413`、`:696`。

### 4.3 建议接线（t4 直接实现）

1. 纯函数：`marketNeedsConfirmation(res) = res?.needsConfirmation === true || (res?.diagnostics ?? []).some(d => d.code === 'CONFIRM_RISK_REQUIRED' || d.code === 'SCAN_CONFIRMATION_REQUIRED')`（放在新 composable 里，别塞进视图）。
2. 首点 = 不带 `confirmRisk` 调 `market.install`；若 `needsConfirmation` → 弹**详情级风险面板**（不是裸 confirm）：列出 `details.triggers`（通用门）或 `riskMarkers`（info 已给，`read_surface.py:412-438`）+ `data[0].sourceResolution` 摘要，把 `install` 计划原样展示。
3. 该面板确认后**才**用 `useConfirm().confirm({primaryClass:'btn--danger'})` 收口，重发 `{listingId, confirmRisk:true}`。两步式与 `useSkillProposals.ts:146-169` 同构，评审可读性最好。
4. 失败/取消/超时都要把队列项状态写回（照 `SkillsAddDrawer.vue:87-205` 的 4 态图标 + `queueStatus.*` 文案），并用 `createSkillMutationGate` 防并发（§1.5：`market.install` 非 detached，串行化在网关侧真实存在）。
5. `unchanged:true`（`transaction.py:542-559`）是"已装且一致"，UI 显示为幂等成功而非错误。

---

## 5. ⑤ 测试模式（三种既有范式，选它别自创）

- vitest 配置在 `opensquilla-webui/vite.config.ts:87-88`：`environment:'node'`（默认，**无 DOM**）、`include:['src/**/*.{test,spec}.ts']`（⇒ 测试文件必须与源码同目录 colocated），e2e 目录另由 Playwright 跑。DOM 测试靠文件头 `// @vitest-environment happy-dom` 单文件切换。
- 命名家族（实测）：源码契约测 `*.contract.test.ts` / `*.contracts.test.ts`（`src/App.sidebar-contract.test.ts`、`src/App.topbar-popover.contract.test.ts`、`components/chat/ApprovalCard.contracts.test.ts`、`components/run/RunTrace.spacing.contracts.test.ts`）；主题化测 `*.lifecycle.test.ts` / `*.stats.test.ts`（`components/skills/SkillGroup.lifecycle.test.ts`、`views/SkillsView.stats.test.ts`）；其余 `*.test.ts`。
- **范式 1 源码契约测（零 DOM，最快）**：`import appSource from './App.vue?raw'` 然后 `indexOf` 切片 + `toContain/not.toContain`（`App.sidebar-contract.test.ts:1-45` 实测三个用例都这么写）。市场适用：断言 `sharedRoutes.ts` 里出现 `/market` 且 `nav:'primary'`、断言视图不调用 `/api`（HTTP 端点红线）、断言 locale 键存在。
- **范式 2 假 rpc 对象测组合逻辑**：`const call = vi.fn(async (method) => { if (method==='skills.install') return {...}; throw new Error(...) })`，然后 `useSkillRegistry({ call } as never, loadData)`；配 `vi.mock('@/composables/useToasts', …)` + `vi.hoisted` 的 `pushToast`（`composables/skills/useSkillRegistry.test.ts:1-56`）。风险确认路径的断言样板在 `useSkillRegistry.test.ts:609-660`（断言第二次调用 `params.force===true && params.riskConfirmation===token`）。⇒ **市场 v2 的核心单测就照这段改**：断言第二次调用带 `confirmRisk:true` 且**回显 token 不回填**。
- **范式 3 happy-dom 挂组件**：`createApp(Comp, props).use(i18n).mount(host)` + `await nextTick()` + `host.querySelector(...)`，`afterEach` 里 `unmount()` 且 `document.body.innerHTML=''`，`beforeEach` 里 `i18n.global.locale.value='en'`（`components/skills/SkillCard.test.ts:1-42`）。hub/视图级还加 `vi.mock('vue-router', () => ({useRoute: () => routerState}))` 与用 `defineComponent` 伪造子 SFC 吐 `data-testid`（`views/HubViews.test.ts:1-60`）。
- **e2e（Playwright）**：`e2e/skills-add-drawer.spec.ts` 是完整样板——`const CONTROL_URL = '/control/skills' `:3`、自带假网关 WS：`type RpcFrame`、`response(id,payload)` 造 `{type:'res',id,ok:true,payload}`、`rejectedResponse` 造 `{ok:false,error:{code:'INSTALL_RESPONSE_LOST',retryable:true}}`、`lifecycle()`/`catalogPayload()` 夹具 `:1-52`，并在 `:204-240` 按 `frame.method` 分派 `skills.list/search/install`，最后断言捕获到的入参（`searchParams/installIdentifiers/installSources/maxInFlight`）。⇒ 市场加 `e2e/market-panel.spec.ts`，`CONTROL_URL='/control/market'`，按 `market.search/info/install` 分派，**必测"第一次 needsConfirmation → 第二次 confirmRisk:true"**。
- 门禁提醒：`check-architecture.mjs` 禁止在 `src/platform/{capabilities,desktop}.ts` 与 `src/vite-env.d.ts` 之外访问 `window.opensquillaDesktop`（`scripts/check-architecture.mjs:15-19`），并把 turn-log reducer 的 import 围栏在 `src/composables/chat/` + `ChatView`（`:38-42`，测试文件豁免 `:46-48`）⇒ 市场代码别碰这两类模式；另外 `check-webui-colors/motion/radius` 三个脚本禁止裸 hex/裸毫秒/裸圆角，新样式必须用 `--color-*/--dur-*/--radius-*` token（各自 `:1-18` 的注释就是规则本体）。

---

## 6. ⑥ 构建链（改了 .vue 之后要发生什么）

1. `opensquilla-webui/vite.config.ts`：`base:'./'` `:15`；`build.outDir = resolve(__dirname,'../src/opensquilla/gateway/static/dist')` `:57`（**直接产出进 Python 包目录**，`emptyOutDir`），`sourcemap:true`；rollup 资源命名：图片→`assets/img/`、字体→`assets/fonts/`、其余 `assets/[name]-[hash][extname]`，chunk/entry `assets/[name]-[hash].js`；alias `@`→`src`。
2. `package.json`：`build = typecheck && build:artifact` `:8`；`typecheck = check:architecture && vue-tsc --noEmit` `:15`；`check:architecture` 串 11 个脚本 `:13`（含 `check-i18n.mjs`）；`build:artifact = vite build && normalize-dist.mjs && check-theme-bundle.mjs && check-runtime-bundle.mjs && verify-dist.mjs --write` `:9`；`test:unit = vitest run` `:16`；`test:e2e = playwright test` `:18`。
   - `scripts/normalize-dist.mjs:1-45` 把 `dist` 下 css/html/js/map 的 `\r\n` 归一为 `\n`（Windows 产物入仓前的字节稳定化，含 sourcemap 内嵌字符串），并裁 CSS 末尾空行。
   - `scripts/verify-dist.mjs` 生成 `webui-artifact-manifest.json`，哈希输入根清单见 `sourceInputRoots`（`index.html/package.json/package-lock.json/vite.config.ts/tsconfig*/public/scripts/src`）⇒ **改 src 必然改 manifest，提交要一起提**；发布另有 `--forbid-personal-bgm`。
   - `scripts/check-runtime-bundle.mjs:26-31` 断言产物里必须出现字面量 `usage.query`（现只这一条）；`scripts/check-theme-bundle.mjs:2-8` 断言 expressive skin 全懒加载。**新市场视图若引入 eager 资源，可能触后者。**
3. 运行期装配（**注意：不在 `app.py`**）：`src/opensquilla/gateway/control_ui.py` —— `_TEMPLATE_DIR=gateway/templates` `:102`、`_STATIC_DIR=gateway/static` `:103`、`_DIST_DIR=static/dist` `:104`、`_TEMPLATE_VERSION_SUFFIX=int(time.time())` `:106`、jinja `FileSystemLoader` `:117`；`_CachedStaticFiles(StaticFiles)` `:71-99` 给 200 响应钉 `Cache-Control: public, max-age=2592000`（跳过 `.map`，`OPENSQUILLA_STATIC_NO_CACHE` 可关）并按 `_PINNED_CONTENT_TYPES` `:53-68` 钉 MIME（Windows 注册表 MIME 污染防线）；`_build_bootstrap_context` `:197-212` 给出 `{version, ws_url, auth_mode, base_path, asset_base_path, config_path, locale, update, link_token, features.diagnostics}`；`_read_vite_assets()` `:237-266` 解析 `dist/index.html` 取 module script + **全部** stylesheet（注释明说只取第一个会导致无样式白屏）；`_vite_asset_url()` `:215-234` 改写成 `${base}/static/dist/…`；`create_control_ui_routes()` `:269-321` 缺产物时打 `control_ui.webui_assets_missing` 警告并提示 `cd opensquilla-webui && npm ci && npm run build` `:274-289`，`serve_index` 注入 `vite_js_url/vite_css_urls/webui_artifact_missing` `:299-304` 且响应 `no-store` `:307-309`，挂载 `Mount(f'{base}/static', _CachedStaticFiles)` `:312-320` + catch-all GET。
4. 模板 `src/opensquilla/gateway/templates/index.html`（94 行）：favicon 用 `{{ asset_base_path }}/static/img/…?v={{ version }}` `:7-9`；`{% for css in vite_css_urls %}` `:60-61`；`{% if vite_js_url %}<script type=module …>` `:62`；`{% if webui_artifact_missing %}` 的可见降级 main `:71-80`；`<div id="opensquilla-data" data-version data-ws-url data-auth-mode data-base-path data-config-path data-locale data-update|tojson|forceescape>` `:83-91`（SPA 读 basePath/locale 的唯一入口，对应 `router/index.ts:16-20` 与 i18n 初值）。
5. **本地开发姿势（t5 端到端唯一可行路）**：`cd opensquilla-webui && npm run dev`，`vite.config.ts:24-53` 的 proxy 生效——`/api` `:30`（`changeOrigin` + 在 `proxyReq` 里 `removeHeader('origin')` `:34`，因为网关同源守卫会拒代理转发的 POST）、`/ws` `:41`（`ws:true` + `proxyReqWs` 同样剥 origin `:46`）、**只代理 `/control/static`** `:53`（裸 `/control` 是 SPA router base，代理走会杀掉 HMR）；后端 target 取 `process.env.OPENSQUILLA_GATEWAY_URL || 'http://127.0.0.1:18790'` `:10`。⇒ 面板路由 `/control/market` 由前端 router 处理，**不需要**新 HTTP 端点；e2e 里那个 `/control/market` 深链也是同一道理（Playwright 用假网关 WS）。
6. 提交面：`src/opensquilla/gateway/static/dist/` 是**入仓产物**（实测存在 `dist/assets/rpc-Co5oLgqU.js`）⇒ 前端实现轮的提交必然包含 `opensquilla-webui/src/**` + `opensquilla-webui/src/locales/*.json` + `src/opensquilla/gateway/static/dist/**` + `webui-artifact-manifest.json`。PR 拆分建议：把 dist 变更放最后一个 commit，便于上游 review。

---

## 7. t4/t5 落地清单（施工顺序）

1. `src/opensquilla-webui/src/utils/icons.ts`：`IconName` `:3-21` + `ICONS` `:27` 同步加 `market`。
2. `src/router/sharedRoutes.ts`：加 `{path:'/market', name:'market', component:MarketView, meta:{title:'Market', group:'Work', icon:'market', nav:'primary', navOrder:45, navLabelKey:'nav.market', platforms:['web','desktop'], keepAlive:true, viewKey:'market'}}`（照 `:56` 抄形）。
3. `src/types/market.ts`（新）：`MarketSearchRow / MarketListing / MarketInfoDetail / MarketOperationResult / MarketReadResult / MarketDiagnostic` 按 §1.4 逐字段建，**全部字段可选**（I3 宽容，缺字段不许抛）。
4. `src/composables/market/useMarketCatalog.ts`（新）：`search()/info()/sources()/outdated()` + `loadData` 骨架（§2.4）；`src/composables/market/useMarketInstall.ts`（新）：队列 + `install/uninstall` + `needsConfirmation` 纯函数 + mutation gate。
5. `src/views/MarketView.vue`（新）+ `src/components/market/*`（`MarketCard/MarketDetailDialog/MarketInstallQueue`），复用 §2.3 的类名与结构；所有文案走 `t('market.*')`/`t('nav.market')`，**六语齐全 + zh-Hans 真翻译**（§3.2）。
6. 测试：`useMarketInstall.test.ts`（范式 2，含 confirm-risk 二次调用）、`useMarketCatalog.test.ts`、`MarketView.contract.test.ts`（范式 1：断言无 `/api` 直连、有 `/market` 路由）、`MarketCard.test.ts`（范式 3）、`e2e/market-panel.spec.ts`（仿 `skills-add-drawer.spec.ts`）。
7. `npm run test:unit && npm run typecheck && npm run build` 全绿；`git status` 必带 dist + manifest；跑团队红线 grep（内部品牌/宿主字面量、`src/opensquilla/skills/hub/`、`engine/`、新增 HTTP 路由）确认为空。

## 8. 未决问题（要 captain 裁决）

| # | 问题 | 选项 | 我的建议 |
|---|---|---|---|
| U1 | 列表页要不要显示 listing 本地化名/摘要 | ①只在详情本地化（0 额外请求）②首屏批量 `market.info` 预取（N+1，但只读、有 8 并发闸）③search row 携带 i18n，客户端本地化（0 额外请求） | **【已裁决·Option B=③】** search row 携带完整 `i18n`，卡片/抽屉共用 `localizedListingField` 客户端本地化（ADR 0005，SPEC-006 §3.1）；取代 ① |
| U2 | `market.search` 行不含 `risk/installable` 之外的风险位，安装按钮要不要预知风险 | ①点装才知（1 次往返）②进详情就预知（info 已带 `riskMarkers`） | ②：info 里拿 `riskMarkers` 预置"需要确认"徽标，但**不许**据此跳过 `confirmRisk` 流程 |
| U3 | 非 owner 连接（访客 token）看到的面板形态 | ①隐藏安装按钮（用 `isLocalOwner` `stores/rpc.ts:90`）②显示但报 `UNAUTHORIZED` 后 toast | ①+②兜底（`UNAUTHORIZED` 文案要进 locale） |
| U4 | 是否新增 `market` 图标（改 `utils/icons.ts`）vs 复用 `download` | — | 新增：`download` 已被安装队列占用，语义会混 |
| U5 | `market.index.build` 暴露到 GUI 吗（admin 且无源即拒绝） | ①v2 不做，只读浏览 + 装 | ①：SPEC-006 §1 的 build 属 CLI 主场景，GUI 放了会诱导误点 |
