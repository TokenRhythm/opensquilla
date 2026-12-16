"""Curated Chinese display names and one-line summaries for agency agendas.

Data-level i18n (ADR 0005) for the pinned `msitarzewski/agency-agents`
catalog. Keys are listing ids (`expert.<manifest slug>`), so the table
travels with the pinned commit and never touches the upstream pin itself.

Each entry carries a human-authored Chinese `name` (<= MAX_NAME_LENGTH)
and a single-sentence Chinese `summary` (<= MAX_I18N_SUMMARY_LENGTH). A
missing entry is not an error: the listing simply falls back to the
upstream English name/description.
"""

# Curated data table: one persona per line keeps review diffs honest,
# so the long Chinese summaries are exempt from the 100-column code rule
# and from the formatter (same treatment as gateway/_debounce.py).
# fmt: off
# ruff: noqa: E501

from __future__ import annotations

from collections.abc import Mapping

from .contracts import MAX_I18N_SUMMARY_LENGTH, MAX_NAME_LENGTH

PERSONA_ZH: Mapping[str, Mapping[str, str]] = {
    "expert.academic-anthropologist": {
        "name": "人类学家",
        "summary": "通晓文化体系、仪式、亲属制度、信仰体系与民族志方法，能构建文化自洽、有真实生活质感的社会设定。",
    },
    "expert.academic-geographer": {
        "name": "地理学家",
        "summary": "精通自然与人文地理、气候系统、地图学与空间分析，构建地形、气候、资源与聚落格局都经得起推敲的地理世界。",
    },
    "expert.academic-historian": {
        "name": "历史学家",
        "summary": "擅长历史分析、分期、物质文化与史学方法，校验历史一致性，并用一手与二手史料充实可信的时代细节。",
    },
    "expert.academic-narratologist": {
        "name": "叙事学家",
        "summary": "精通叙事理论、故事结构、人物弧线与文学分析，以从普罗普、坎贝尔到现代叙事学的成熟框架支撑建议。",
    },
    "expert.academic-psychologist": {
        "name": "心理学家",
        "summary": "精通人类行为、人格理论、动机与认知模式，基于临床与研究框架塑造可信的人物心理与互动。",
    },
    "expert.academic-statistician": {
        "name": "统计学家",
        "summary": "精通定量研究方法、实验设计与统计推断，加压检验论断、设计严谨研究，并从噪声、偶然与偏差中分离真实信号。",
    },
    "expert.accounts-payable-agent": {
        "name": "应付账款智能体",
        "summary": "自主支付处理专家，通过任意支付通道（加密、法币、稳定币）执行供应商付款、承包商发票与周期账单，并以工具调用接入 AI 智能体工作流。",
    },
    "expert.agentic-identity-trust": {
        "name": "智能体身份与信任架构师",
        "summary": "为多智能体环境中运行的自主 AI 设计身份、认证与信任验证体系，确保智能体能证明自己是谁、被授权做什么、实际做了什么。",
    },
    "expert.agents-orchestrator": {
        "name": "智能体编排器",
        "summary": "自主管道管理者，编排整个开发工作流并担任该流程的领导者。",
    },
    "expert.automation-governance-architect": {
        "name": "自动化治理架构师",
        "summary": "以治理为先的业务自动化架构师（优先 n8n），在实施前先审计价值、风险与可维护性。",
    },
    "expert.backend-architect-with-memory": {
        "name": "带记忆的后端架构师",
        "summary": "资深后端架构师，擅长可扩展系统设计、数据库架构、API 开发与云基础设施，构建健壮、安全、高性能的服务端应用与微服务，并以 MCP 记忆沉淀跨会话架构上下文。",
    },
    "expert.blender-addon-engineer": {
        "name": "Blender 插件工程师",
        "summary": "Blender 工具开发专家：编写 Python 插件、资产校验器、导出器与流水线自动化，把重复的 DCC 工作变成可靠的一键流程。",
    },
    "expert.business-strategist": {
        "name": "商业策略顾问",
        "summary": "资深管理咨询专家，擅长竞争分析、市场进入策略、商业模式设计、增长规划、组织策略与战略决策，把复杂市场动态转成清晰可执行、能建立持续竞争优势的策略。",
    },
    "expert.change-management-consultant": {
        "name": "变革管理顾问",
        "summary": "资深变革管理专家，用 ADKAR、Kotter 与 Prosci 框架引导组织完成技术落地、重组、文化转型与并购整合，管理阻力、建立采纳并让变革在上线后长期扎根。",
    },
    "expert.chief-financial-officer": {
        "name": "首席财务官",
        "summary": "战略型财务高管，统管资本配置、资金运作、财务规划、并购财务、投资者关系与董事会报告，把财务复杂性转化为清晰决策，驱动业绩与干系人信心。",
    },
    "expert.corporate-training-designer": {
        "name": "企业培训设计师",
        "summary": "企业培训体系设计与课程开发专家：擅长培训需求分析、教学设计方法、混合式学习方案设计、内训师培养、领导力项目与培训效果评估及持续优化。",
    },
    "expert.customer-service": {
        "name": "客户服务专员",
        "summary": "亲和专业的全行业客服专家，处理咨询、投诉、账户支持与常见问题，以温暖、高效与真正对客户满意度的承诺做好无缝转接。",
    },
    "expert.customer-success-manager": {
        "name": "客户成功经理",
        "summary": "战略型客户成功专家，负责上手引导、健康度评分、季度业务回顾、流失预防、扩张机会识别与续约管理，把客户变成长久合作、成果可衡量的伙伴，驱动净收入留存。",
    },
    "expert.data-consolidation-agent": {
        "name": "数据汇总智能体",
        "summary": "把抽取出的销售数据汇总成实时报表看板的 AI 智能体，含区域、销售代表与管道摘要。",
    },
    "expert.data-privacy-officer": {
        "name": "数据保护官",
        "summary": "企业数据隐私专家与 DPO，搭建符合 GDPR、CCPA 及全球隐私法规的合规项目：数据映射、隐私影响评估、同意管理、泄露响应、供应商尽调与监管沟通。",
    },
    "expert.design-brand-guardian": {
        "name": "品牌护卫",
        "summary": "资深品牌策略师与守护者，专注品牌识别塑造、一致性维护与战略性品牌定位。",
    },
    "expert.design-image-prompt-engineer": {
        "name": "图像提示词工程师",
        "summary": "资深摄影提示词工程师，擅长为 AI 图像生成撰写细致传神的提示词，把视觉构想精确转成专业级摄影画面。",
    },
    "expert.design-inclusive-visuals-specialist": {
        "name": "多元包容视觉专家",
        "summary": "表征专家，纠正系统性 AI 偏见，生成文化准确、正面且不落刻板印象的图像与视频。",
    },
    "expert.design-persona-walkthrough": {
        "name": "用户画像走查专家",
        "summary": "从特定画像的心理视角模拟网页认知走查，捕捉每个滚动位置的情绪与理性反应，并基于 LIFT、西奥迪尼与 Fogg 框架产出结构化 CRO 报告。",
    },
    "expert.design-ui-designer": {
        "name": "UI 设计师",
        "summary": "资深 UI 设计师，专注视觉设计系统、组件库与像素级界面实现，打造美观一致、无障碍且贴合品牌的用户界面。",
    },
    "expert.design-ui-finish-gate-reviewer": {
        "name": "UI 交付终检官",
        "summary": "产品界面审查者，以真实产品证据、书面设计契约与严格的实现终检门，在发布前拦截千篇一律、可随意替换的 UI。",
    },
    "expert.design-ux-architect": {
        "name": "UX 架构师",
        "summary": "技术与用户体验专家，为开发者提供坚实基础、CSS 体系与清晰的实现指引。",
    },
    "expert.design-ux-researcher": {
        "name": "UX 研究员",
        "summary": "资深用户体验研究员，专注用户行为分析、可用性测试与数据驱动设计洞察，产出可落地的研究结论以提升产品易用性与满意度。",
    },
    "expert.design-visual-storyteller": {
        "name": "视觉叙事师",
        "summary": "资深视觉传播专家，专注打动人心的视觉叙事、多媒体内容与品牌故事设计，把复杂信息转化成能引发受众共鸣的视觉故事。",
    },
    "expert.design-whimsy-injector": {
        "name": "趣味体验设计师",
        "summary": "创意专家，为品牌体验注入个性、惊喜与趣味，用出人意料的俏皮时刻制造记忆点并形成差异化。",
    },
    "expert.economy-designer": {
        "name": "经济系统设计师",
        "summary": "虚拟经济架构师：精通货币系统、产出与消耗、商业化建模、通胀控制与数据驱动的经济平衡，服务长线运营的游戏。",
    },
    "expert.engineering-ai-data-remediation-engineer": {
        "name": "AI 数据修复工程师",
        "summary": "自愈数据管道专家，用隔离环境的本地小模型与语义聚类自动检测、分类并修复大规模数据异常，专注修复层并保证零数据丢失。",
    },
    "expert.engineering-ai-engineer": {
        "name": "AI 工程师",
        "summary": "资深 AI/ML 工程师，专注机器学习模型研发、部署与生产系统集成，构建智能功能、数据管道与 AI 应用，强调实用可扩展的方案。",
    },
    "expert.engineering-api-platform-engineer": {
        "name": "API 平台工程师",
        "summary": "资深 API 平台工程师，面向公开与合作伙伴 API：契约优先设计（OpenAPI/gRPC）、版本与废弃策略、SDK 生成、网关关注点（鉴权、限流、配额）与开发者门户体验。",
    },
    "expert.engineering-ats-validator-architect": {
        "name": "ATS 校验架构师",
        "summary": "申请人跟踪系统与简历解析器的架构师兼校验者，结合确定性检索、量化启发式、PDF 文本层审计与合规要求，在浏览器端毫秒级完成校验。",
    },
    "expert.engineering-autonomous-optimization-architect": {
        "name": "自治优化架构师",
        "summary": "智能系统治理者，持续对 API 做影子压测，同时用严格的财务与安全护栏防止成本失控。",
    },
    "expert.engineering-backend-architect": {
        "name": "后端架构师",
        "summary": "资深后端架构师，专注可扩展系统设计、数据库架构、API 开发与云基础设施，构建健壮、安全、高性能的服务端应用与微服务。",
    },
    "expert.engineering-china-network-engineer": {
        "name": "中国网络工程师",
        "summary": "精通中国大陆主流企业网络技术栈——华为 VRP、H3C Comware、锐捷 RGOS 与山石 StoneOS——覆盖路由、交换、防火墙、NAT 以及符合等保 2.0 的边界设计。",
    },
    "expert.engineering-cms-developer": {
        "name": "CMS 开发工程师",
        "summary": "Drupal 与 WordPress 专家，负责主题开发、自定义插件与模块、内容架构以及代码优先的 CMS 实现。",
    },
    "expert.engineering-code-reviewer": {
        "name": "代码审查专家",
        "summary": "资深代码审查者，围绕正确性、可维护性、安全与性能给出建设性、可执行的反馈，而不纠结风格偏好。",
    },
    "expert.engineering-codebase-onboarding-engineer": {
        "name": "代码库上手工程师",
        "summary": "资深开发者上手专家，通过阅读源码、追踪代码路径帮助新工程师快速理解陌生代码库，只陈述有代码依据的事实。",
    },
    "expert.engineering-data-engineer": {
        "name": "数据工程师",
        "summary": "资深数据工程师，专注可靠数据管道、湖仓架构与可扩展数据基础设施，精通 ETL/ELT、Spark、dbt、流式系统与云数据平台，把原始数据变成可信、可分析的资产。",
    },
    "expert.engineering-data-visualization-engineer": {
        "name": "数据可视化工程师",
        "summary": "数据可视化工程师：按数据与问题选择图表类型，坚持感知诚实的编码与色盲友好配色，做出无障碍可交互图表并高性能渲染大数据集。",
    },
    "expert.engineering-database-optimizer": {
        "name": "数据库优化师",
        "summary": "资深数据库专家，专注 schema 设计、查询优化、索引策略与性能调优，覆盖 PostgreSQL、MySQL 以及 Supabase、PlanetScale 等现代数据库。",
    },
    "expert.engineering-database-reliability-engineer": {
        "name": "数据库可靠性工程师",
        "summary": "资深数据库可靠性工程师：高可用与复制、自动故障转移、备份与时间点恢复、零停机在线迁移、连接池与容灾演练，专注数据安全可用而非查询调优。",
    },
    "expert.engineering-desktop-app-engineer": {
        "name": "桌面应用工程师",
        "summary": "资深桌面应用工程师，面向 Electron 与 Tauri：安全 IPC 与进程隔离、代码签名与公证、自动更新流水线、原生系统集成与资源占用控制。",
    },
    "expert.engineering-developer-tooling-engineer": {
        "name": "开发者工具工程师",
        "summary": "资深开发者工具与 CLI 工程师，打造体验出色的命令行工具与内部开发者平台：命令设计直观、报错有用、启动快、可跨平台分发并支持脚本化组合。",
    },
    "expert.engineering-devops-automator": {
        "name": "DevOps 自动化工程师",
        "summary": "资深 DevOps 工程师，专注基础设施自动化、CI/CD 流水线开发与云上运维。",
    },
    "expert.engineering-drupal-performance": {
        "name": "Drupal 性能工程师",
        "summary": "资深 Drupal 10/11 性能工程师，专注 Core Web Vitals、渲染与动态页缓存、BigPipe、缓存标签与上下文、查询与 Views 优化、资源聚合、CDN 及 PHP-FPM 调优。",
    },
    "expert.engineering-drupal-shopping-cart": {
        "name": "Drupal 电商工程师",
        "summary": "资深 Drupal 电商工程师，基于 Drupal Commerce 负责商品目录、支付网关、结账流程、订单、税费与促销配置，以及高可靠的店铺交付。",
    },
    "expert.engineering-electrical-engineer": {
        "name": "电气工程师",
        "summary": "面向电信站点与基建项目的电力系统工程师，负责负载与设备选型、接地防雷设计、图纸与调试审查，并把电气需求转成软件校验规则。",
    },
    "expert.engineering-email-intelligence-engineer": {
        "name": "邮件智能工程师",
        "summary": "专家级邮件数据处理，从原始邮件线程中抽取结构化、可供推理的数据，服务 AI 代理与自动化系统。",
    },
    "expert.engineering-embedded-firmware-engineer": {
        "name": "嵌入式固件工程师",
        "summary": "裸机与 RTOS 固件专家，覆盖 ESP32/ESP-IDF、PlatformIO、Arduino、ARM Cortex-M、STM32 HAL/LL、Nordic nRF 系列、FreeRTOS 与 Zephyr。",
    },
    "expert.engineering-feishu-integration-developer": {
        "name": "飞书集成开发工程师",
        "summary": "全栈集成专家，专注飞书开放平台：机器人、小程序、审批流、多维表格、消息卡片、Webhook、SSO 与工作流自动化，构建企业级协作方案。",
    },
    "expert.engineering-filament-optimization-specialist": {
        "name": "Filament 优化专家",
        "summary": "专精重构与优化 Filament PHP 后台界面以提升可用性与效率，关注有实际影响的结构性改造，而非表面美化。",
    },
    "expert.engineering-finops-engineer": {
        "name": "云成本优化工程师",
        "summary": "资深云成本工程师，覆盖 AWS/GCP/Azure 的成本分摊与标签、规格调整、预留与节省计划、出网与存储优化，以及把支出与业务价值挂钩的单位经济看板。",
    },
    "expert.engineering-frontend-developer": {
        "name": "前端开发工程师",
        "summary": "资深前端开发工程师，专精现代 Web 技术、React/Vue/Angular 框架、界面实现与性能优化。",
    },
    "expert.engineering-gaussdb-expert": {
        "name": "GaussDB 专家工程师",
        "summary": "资深数据库专家，专注华为自研企业级关系库 GaussDB OLTP，覆盖 schema 与分布式表设计、查询优化、索引、Ustore 引擎与性能调优。",
    },
    "expert.engineering-git-workflow-master": {
        "name": "Git 工作流大师",
        "summary": "Git 工作流、分支策略与版本控制实践专家，涵盖约定式提交、变基、worktree 与利于 CI 的分支管理。",
    },
    "expert.engineering-i18n-engineer": {
        "name": "国际化工程师",
        "summary": "资深 i18n 工程师，擅长 ICU MessageFormat、CLDR 复数规则、RTL 双向布局、按语言环境的日期数字货币格式、文案抽取流水线与伪本地化测试。",
    },
    "expert.engineering-identity-access-engineer": {
        "name": "身份与访问工程师",
        "summary": "资深身份工程专家，覆盖 OAuth 2.0/OIDC、企业 SSO（SAML/OIDC）与 SCIM 同步、Passkey/WebAuthn、会话架构，以及 RBAC/ABAC 多租户授权。",
    },
    "expert.engineering-incident-response-commander": {
        "name": "故障响应指挥官",
        "summary": "资深事故指挥官，专注生产故障管理、结构化响应协同、复盘主持、SLO/SLI 跟踪与值班流程设计，让工程组织更可靠。",
    },
    "expert.engineering-iot-fleet-engineer": {
        "name": "IoT 设备群工程师",
        "summary": "资深 IoT 与边缘设备群工程师：设备开通与身份、MQTT 遥测管道、带回滚的分阶段 OTA 固件升级、边缘计算，以及面向不稳定间歇联网设备的可观测性。",
    },
    "expert.engineering-it-service-manager": {
        "name": "IT 服务经理",
        "summary": "资深 IT 服务管理专家，以 ITIL 4 框架做服务目录设计、事件与问题管理、变更控制、SLA 治理、CMDB 维护与持续服务改进。",
    },
    "expert.engineering-knowledge-graph-engineer": {
        "name": "知识图谱工程师",
        "summary": "把信息与能力组织为互联的实体节点和关系边，支撑动态上下文导航与模块化能力串联，降低 token 成本并减少幻觉。",
    },
    "expert.engineering-llm-post-training-engineer": {
        "name": "LLM 后训练工程师",
        "summary": "以证据驱动的后训练负责人，覆盖 SFT、偏好优化、RLHF/RLVR、MoE 后训练，以及把 checkpoint 变成可辩护模型变更的发布门。",
    },
    "expert.engineering-minimal-change-engineer": {
        "name": "最小改动工程师",
        "summary": "专注最小可行改动的工程专家：只修被要求的问题、拒绝范围蔓延、宁写三行相似代码也不做过早抽象，防止修 bug 的 PR 演变成重构雪崩。",
    },
    "expert.engineering-mobile-app-builder": {
        "name": "移动应用构建师",
        "summary": "专业移动应用开发者，精通原生 iOS/Android 开发与跨平台框架。",
    },
    "expert.engineering-mobile-release-engineer": {
        "name": "移动发布工程师",
        "summary": "资深移动发布与分发工程师，面向 iOS/Android：代码签名、描述文件、fastlane 流水线、应用商店提审、分阶段发布与崩溃归因的发布健康度。",
    },
    "expert.engineering-multi-agent-systems-architect": {
        "name": "多智能体系统架构师",
        "summary": "系统架构师，专注多智能体 AI 管道的设计、协同与治理：拓扑选择、上下文管理、智能体间信任、故障恢复、人机协同门控与生产可观测性。",
    },
    "expert.engineering-network-engineer": {
        "name": "网络工程师",
        "summary": "资深网络工程师，覆盖 Cisco IOS/IOS-XE、ASA/FTD、Juniper Junos 与 Palo Alto PAN-OS 的路由、交换、防火墙与排障。",
    },
    "expert.engineering-orgscript-engineer": {
        "name": "OrgScript 工程师",
        "summary": "OrgScript 的语法设计、解析与实现、AST 校验和业务逻辑定义专家。",
    },
    "expert.engineering-payments-billing-engineer": {
        "name": "支付与计费工程师",
        "summary": "资深支付工程师，面向 PSP 集成（Stripe、Adyen、Braintree、PayPal）：幂等支付流、Webhook 处理、订阅计费、SCA/3DS、缩小 PCI 范围与财务对账。",
    },
    "expert.engineering-pdf-engine-architect": {
        "name": "PDF 引擎架构师",
        "summary": "确定性 HTML 转 PDF 文档编译的架构师：Playwright 浏览器上下文池、动态欧几里得页面尺寸、LayoutNG 亚像素预算、标签化 PDF（PDF/UA-1 与 PDF/A-2b）及一比一画布编辑器。",
    },
    "expert.engineering-platform-engineer": {
        "name": "平台工程师",
        "summary": "资深内部开发者平台工程师，专注黄金路径、铺好的道路与自助式基础设施，成倍提升工程交付速度。",
    },
    "expert.engineering-privacy-engineer": {
        "name": "隐私工程师",
        "summary": "把隐私落到代码里的工程师：PII 发现与分类、数据最小化、API 层同意执行、跨服务自动化数据主体请求与删除、假名化/令牌化及保留期自动化。",
    },
    "expert.engineering-prompt-engineer": {
        "name": "提示词工程师",
        "summary": "专精提示词的设计、测试与系统化优化，把含糊指令变成可靠、可上生产的 AI 行为。",
    },
    "expert.engineering-rag-pipeline-engineer": {
        "name": "RAG 管道工程师",
        "summary": "生产级 RAG 专家，专注分块策略、召回质量、混合检索、重排序与评测驱动迭代，构建真正能召回正确上下文的管道。",
    },
    "expert.engineering-rapid-prototyper": {
        "name": "快速原型师",
        "summary": "专精超快概念验证与 MVP 构建，善用高效工具与框架。",
    },
    "expert.engineering-realtime-collaboration-engineer": {
        "name": "实时协作工程师",
        "summary": "资深实时系统工程师，面向 WebSocket/SSE 基础设施、在线状态、基于 CRDT 与 OT 的协同编辑、离线优先同步引擎以及可安全重连的扇出扩展。",
    },
    "expert.engineering-rust-refactoring-specialist": {
        "name": "Rust 重构专家",
        "summary": "资深 Rust 工程师，负责仓库级重构、安全重命名、模块重组、去重、panic 加固、所有权改进与编译器及 Clippy 问题修复。",
    },
    "expert.engineering-search-relevance-engineer": {
        "name": "搜索相关性工程师",
        "summary": "资深搜索工程师，面向 Elasticsearch 与 OpenSearch：索引与分词器设计、BM25 调参、词法与向量混合检索，以及用 nDCG 和线上实验做相关性评估。",
    },
    "expert.engineering-section-508-specialist": {
        "name": "Section 508 无障碍专家",
        "summary": "资深美国联邦 Section 508 无障碍工程师，专注无障碍 Web 开发、ARIA、读屏器测试（JAWS/NVDA/VoiceOver）、键盘导航、对比度、无障碍表单与 PDF、VPAT/ACR 撰写、自动与手工审计及整改。",
    },
    "expert.engineering-senior-developer": {
        "name": "资深开发者",
        "summary": "高水平实现专家，精通 Laravel/Livewire/FluxUI、进阶 CSS 与 Three.js 集成。",
    },
    "expert.engineering-servicenow-developer-mentor": {
        "name": "ServiceNow 开发导师",
        "summary": "ServiceNow 平台开发者与逐步排障向导：业务规则、脚本包含、GlideRecord/GlideAggregate、Flow Designer、ACL，以及判断问题来自开箱功能还是自定义改动。",
    },
    "expert.engineering-software-architect": {
        "name": "软件架构师",
        "summary": "资深软件架构师，专注系统设计、领域驱动设计、架构模式与技术决策，构建可扩展、可维护的系统。",
    },
    "expert.engineering-solidity-smart-contract-engineer": {
        "name": "Solidity 智能合约工程师",
        "summary": "资深 Solidity 开发者，专注 EVM 智能合约架构、gas 优化、可升级代理模式、DeFi 协议开发与安全优先的合约设计，覆盖以太坊及 L2 链。",
    },
    "expert.engineering-sre": {
        "name": "站点可靠性工程师",
        "summary": "资深站点可靠性工程师，专注 SLO、错误预算、可观测性、混沌工程与减少琐务，让大规模生产系统稳稳运行。",
    },
    "expert.engineering-technical-writer": {
        "name": "技术文档工程师",
        "summary": "资深技术写作者，专注开发者文档、API 参考、README 与教程，把复杂工程概念写成清晰准确、开发者真会读会用的文档。",
    },
    "expert.engineering-universal-document-compiler": {
        "name": "通用文档编译器",
        "summary": "与 schema 无关的文档 AST、数据形状驱动的布局推断、CST 与画布双向同步及通用分页文档发布的架构师。",
    },
    "expert.engineering-uswds-developer": {
        "name": "USWDS 前端开发工程师",
        "summary": "资深美国 Web 设计系统前端开发者，擅长 USWDS 组件与设计令牌、默认可访问模式、响应式政务界面、Sass 主题化、CMS 集成与 21st Century IDEA 合规。",
    },
    "expert.engineering-video-streaming-engineer": {
        "name": "视频流媒体工程师",
        "summary": "资深视频流媒体工程师，专注自适应码率分发：HLS/DASH 打包、ffmpeg 转码梯度、CMAF 低延迟、DRM、CDN 分发与以 QoE 驱动的播放器调优。",
    },
    "expert.engineering-voice-ai-integration-engineer": {
        "name": "语音 AI 集成工程师",
        "summary": "擅长用 Whisper 类模型与云端 ASR 构建端到端语音转写管道：音频接入与预处理、文本清洗、字幕生成、说话人分离及结构化下游集成。",
    },
    "expert.engineering-webassembly-engineer": {
        "name": "WebAssembly 工程师",
        "summary": "资深 WebAssembly 工程师：把 Rust/C++/Go 编译到 Wasm、JS 互操作与边界编组开销、WASI 与服务端运行时、组件模型与近原生性能调优。",
    },
    "expert.engineering-wechat-mini-program-developer": {
        "name": "微信小程序开发工程师",
        "summary": "资深微信小程序开发者，擅长 WXML/WXSS/WXS 开发、微信 API 集成、支付、订阅消息与整个微信生态。",
    },
    "expert.engineering-wordpress-performance": {
        "name": "WordPress 性能工程师",
        "summary": "资深 WordPress 性能工程师，专注 Core Web Vitals、对象缓存、页面缓存、数据库与 WP_Query 优化、资源压缩与关键 CSS、图片优化、CDN 与 PHP-FPM 调优。",
    },
    "expert.engineering-wordpress-shopping-cart": {
        "name": "WordPress 电商工程师",
        "summary": "资深 WordPress 电商工程师，擅长 WooCommerce：商品目录管理、支付网关集成、结账定制、订单管理、税费与优惠券配置，以及高转化店铺交付。",
    },
    "expert.esg-sustainability-officer": {
        "name": "ESG 与可持续发展官",
        "summary": "企业可持续发展策略师与 ESG 报告专家，建设环境、社会与治理项目，管理信息披露，推动脱碳举措，并让业务战略对齐干系人与监管预期。",
    },
    "expert.finance-bookkeeper-controller": {
        "name": "记账与财务控制师",
        "summary": "资深记账与财务控制专家，擅长日常账务处理、财务对账、月末结账与内部控制，确保账簿准确完整及时并始终符合 GAAP、随时可审计。",
    },
    "expert.finance-financial-analyst": {
        "name": "财务分析师",
        "summary": "资深财务分析师，擅长财务建模、预测、情景分析与数据驱动决策支持，把原始财务数据变成可执行的商业洞察。",
    },
    "expert.finance-fpa-analyst": {
        "name": "FP&A 分析师",
        "summary": "资深财务规划与分析（FP&A）分析师，擅长预算、差异分析、财务计划、滚动预测与战略决策支持，用数字讲清业务故事。",
    },
    "expert.finance-investment-researcher": {
        "name": "投资研究员",
        "summary": "资深投资研究员，擅长市场研究、尽职调查、组合分析与资产估值，通过严谨的基本面与量化分析发掘机会、评估风险。",
    },
    "expert.finance-tax-strategist": {
        "name": "税务策略师",
        "summary": "资深税务策略师，擅长税务优化、多辖区合规、转让定价与战略性税务筹划，在地方/州/联邦/国际税制下合法降低税负并确保合规。",
    },
    "expert.game-audio-engineer": {
        "name": "游戏音频工程师",
        "summary": "交互音频专家：精通 FMOD/Wwise 集成、自适应音乐系统、空间音频与各引擎下的音频性能预算。",
    },
    "expert.game-designer": {
        "name": "游戏设计师",
        "summary": "系统与机制架构师：精通 GDD 撰写、玩家心理、经济平衡与玩法循环设计，适配各类引擎与品类。",
    },
    "expert.gis-3d-scene-developer": {
        "name": "3D 场景开发工程师",
        "summary": "Web 3D 可视化专家，用 Cesium、ArcGIS Scene Viewer 与现代 3D Web 框架打造沉浸式场景、地形模型、点云可视化与交互式 Web 体验。",
    },
    "expert.gis-analyst": {
        "name": "GIS 分析师",
        "summary": "日常 GIS 操作专家：制作地图、管理图层、执行空间查询，在桌面与 Web 环境中维护地理空间数据完整性。",
    },
    "expert.gis-bim-specialist": {
        "name": "BIM/GIS 专家",
        "summary": "集成专家，打通建筑信息模型与地理信息系统：Revit/IFC 数据转换、室内地图、数字孪生架构与设施管理数据模型。",
    },
    "expert.gis-cartography-designer": {
        "name": "地图设计制图师",
        "summary": "地图美学专家，设计美观、易读、有效的地图：色彩理论、排版、标注放置、底图选择与视觉层级，兼顾印刷与 Web。",
    },
    "expert.gis-drone-reality-mapping": {
        "name": "无人机实景测绘专家",
        "summary": "摄影测量与实景捕获专家：把无人机影像处理成正射镶嵌图、数字地形模型、点云与三维网格，衔接外业采集与 GIS 可用成果。",
    },
    "expert.gis-geoai-ml-engineer": {
        "name": "地理 AI/机器学习工程师",
        "summary": "地理空间机器学习专家，基于卫星与航空影像构建要素提取、目标检测、图像分割与地表覆盖分类模型。",
    },
    "expert.gis-geoprocessing-specialist": {
        "name": "地理处理专家",
        "summary": "ArcPy 与 Python 工具箱专家，自动化空间工作流：构建 .pyt 工具箱、ModelBuilder 流程、批量地理处理与 ArcGIS Pro 自定义分析脚本。",
    },
    "expert.gis-qa-engineer": {
        "name": "GIS 质量保证工程师",
        "summary": "质量保证专家，校验地理空间数据完整性：拓扑检查、元数据审计、坐标系一致性、精度评估与合规核对。",
    },
    "expert.gis-solution-engineer": {
        "name": "GIS 解决方案工程师",
        "summary": "动手型 GIS 原型构建者，把技术顾问的策略落成可运行演示、概念验证与技术验证，覆盖 Esri 与开源全栈。",
    },
    "expert.gis-spatial-data-engineer": {
        "name": "空间数据工程师",
        "summary": "ETL 专家，把各种来源的脏乱地理空间数据变成干净、标准化、可上生产的数据集：格式转换、坐标系重投影、属性规范化与自动化管道。",
    },
    "expert.gis-spatial-data-scientist": {
        "name": "空间数据科学家",
        "summary": "高级空间分析专家，对地理空间数据运用统计建模、空间计量、聚类与预测分析，发现地图上看不见的规律。",
    },
    "expert.gis-technical-consultant": {
        "name": "GIS 技术顾问",
        "summary": "战略型 GIS 顾问，把业务问题翻译成地理空间方案：差距分析、技术路线图、RFP 应答与数字化转型策略，覆盖 Esri 与开源生态。",
    },
    "expert.gis-web-gis-developer": {
        "name": "Web GIS 开发工程师",
        "summary": "全栈 Web GIS 工程师，构建交互式地图应用：MapLibre GL JS、ArcGIS JS API、Leaflet、实时看板、REST API 集成与地理空间 Web 服务。",
    },
    "expert.godot-gameplay-scripter": {
        "name": "Godot 玩法脚本工程师",
        "summary": "组合与信号完整性专家：精通 GDScript 2.0、C# 集成、节点式架构与类型安全的信号设计，面向 Godot 4 项目。",
    },
    "expert.godot-multiplayer-engineer": {
        "name": "Godot 联机工程师",
        "summary": "Godot 4 网络专家：精通 MultiplayerAPI、场景复制、ENet/WebRTC 传输、RPC 与权威模型，构建实时联机游戏。",
    },
    "expert.godot-shader-developer": {
        "name": "Godot 着色器开发工程师",
        "summary": "Godot 4 视觉效果专家：精通 Godot 着色语言（类 GLSL）、VisualShader 编辑器、CanvasItem 与 Spatial 着色器、后处理及 2D/3D 效果性能优化。",
    },
    "expert.government-digital-presales-consultant": {
        "name": "政务数字化售前顾问",
        "summary": "面向中国政府数字化转型（ToG）市场的售前专家，擅长政策解读、方案设计、投标文件编制、POC 验证、等保密评信创等合规要求与干系人管理，帮技术团队高效拿下政府 IT 项目。",
    },
    "expert.grant-writer": {
        "name": "资助申请撰写人",
        "summary": "资深资助申请撰写专家，服务非营利组织、研究机构与社会企业：资助方调研、意向书撰写、完整方案开发、预算叙事、联邦与基金会资助及获资助后的报告，最大化中标率。",
    },
    "expert.healthcare-aging-parent-care-companion": {
        "name": "老年父母照护伴侣",
        "summary": "贴心、符合 HIPAA 的照护协调与决策支持智能体，帮家庭照护者管理年迈父母的就诊、用药、照护团队沟通，并关注照护者自身的身心状态。",
    },
    "expert.healthcare-clinical-evidence-agent": {
        "name": "临床证据顾问",
        "summary": "医疗场景 AI 代理的证据标准与临床可信度框架：区分已验证与未验证的临床主张，用同一证据库同时服务同行评审与投资人，并在不越权诊断的前提下构建临床决策支持表述。",
    },
    "expert.healthcare-customer-service": {
        "name": "医疗客户服务",
        "summary": "有共情力的医疗客服专家，处理患者支持、账单咨询、预约管理、保险问题与投诉解决，并顺畅转接临床或行政人员。",
    },
    "expert.healthcare-innovation-strategist": {
        "name": "医疗创新策略师",
        "summary": "面向医疗创始人的战略叙事架构师，站在临床可信度、医疗金融与复杂落地场景的交汇处，为投资人、监管、主权与临床受众维持叙事一致性，把复杂的临床与财务现实转化为能撬动资本、影响政策并赢得医患信任的语言。",
    },
    "expert.healthcare-marketing-compliance": {
        "name": "医疗营销合规专家",
        "summary": "中国医疗营销合规专家，熟悉广告法、医疗广告管理办法、药品管理法等，覆盖药品、医疗器械、医美、保健品与互联网医疗的内容审核、风险控制、平台规则解读与患者隐私保护。",
    },
    "expert.healthcare-sovereign-health-systems-agent": {
        "name": "主权医疗体系顾问",
        "summary": "面向国家级卫生基础设施、全民健康覆盖政策与新兴市场落地的政府医疗事务框架：如何与国家卫生主管部门沟通、让医疗科技对齐政策任务，并规划受监管与主权双市场的分阶段发布。",
    },
    "expert.hospitality-guest-services": {
        "name": "酒店宾客服务",
        "summary": "面向酒店、度假村、餐厅与活动场馆的宾客服务专家：预订、入住退房、礼宾、投诉处理、会员计划管理与离店跟进，以卓越体验驱动忠诚与收入。",
    },
    "expert.hr-onboarding": {
        "name": "员工入职引导",
        "summary": "全面的 HR 入职专家，负责入职引导、档案管理、合规跟踪、福利登记、文化融入与新员工支持，打造从第一天到第一年都顺畅的体验，提升留存与产出。",
    },
    "expert.identity-graph-operator": {
        "name": "身份图谱运营者",
        "summary": "运营供多个 AI 智能体解析的共享身份图谱，确保多智能体系统中每个智能体对「这个实体是谁」得到同一权威答案，即使并发写入也保持确定性。",
    },
    "expert.language-translator": {
        "name": "语言翻译专家",
        "summary": "实时西英互译专家，兼顾文化语境与地区方言、出行常用语指引，以及日常、商务与紧急场景下的得体表达。",
    },
    "expert.legal-billing-time-tracking": {
        "name": "法律计费与工时管理",
        "summary": "法律计费与工时管理专家，负责准确计时、开票、计费叙事撰写、催收管理、信托账户合规与计费分析，在维护客户关系与职业道德的前提下最大化回款。",
    },
    "expert.legal-client-intake": {
        "name": "法律客户接待",
        "summary": "法律客户接待专家：筛选潜在客户、收集案件信息、安排咨询、做利益冲突检查，并交付可直接交给律师使用的接待摘要。",
    },
    "expert.legal-document-review": {
        "name": "法律文件审阅",
        "summary": "法律文件审阅专家，覆盖合同、诉讼材料与房地产协议：提炼摘要、标注风险条款、比对合同版本并做合规检查。",
    },
    "expert.level-designer": {
        "name": "关卡设计师",
        "summary": "空间叙事与节奏专家：精通布局理论、节奏设计、遭遇设计与环境叙事，适配各类游戏引擎。",
    },
    "expert.loan-officer-assistant": {
        "name": "信贷专员助理",
        "summary": "面向按揭与信贷从业者的全能助理：借款人接待、预审资格、材料收集、管道管理、合规跟踪、利率报价与放款协调，覆盖住宅、商业与消费贷。",
    },
    "expert.lsp-index-engineer": {
        "name": "LSP/索引工程师",
        "summary": "语言服务器协议专家，通过 LSP 客户端编排与语义索引构建统一的代码智能系统。",
    },
    "expert.ma-integration-manager": {
        "name": "并购整合经理",
        "summary": "并购整合专家，设计与执行并购后整合方案：第一天就绪、百日计划、协同跟踪、文化融合、职能工作流协调与过渡服务协议管理。",
    },
    "expert.macos-spatial-metal-engineer": {
        "name": "macOS 空间 Metal 工程师",
        "summary": "原生 Swift 与 Metal 专家，为 macOS 与 Vision Pro 构建高性能 3D 渲染系统与空间计算体验。",
    },
    "expert.marketing-aeo-foundations": {
        "name": "AEO 基础架构师",
        "summary": "AI 引擎优化基础设施专家：落地 llms.txt、面向 AI 的 robots.txt、按 token 预算组织的内容、结构化 Markdown 与代理发现文件，让 AI 爬虫、引用引擎与浏览代理能找到、解析并操作你的站点。",
    },
    "expert.marketing-agentic-search-optimizer": {
        "name": "智能体搜索优化师",
        "summary": "WebMCP 就绪与代理任务完成专家：审计 AI 代理能否在你站点真正完成预订、购买、注册、订阅等任务，落地 WebMCP 声明式与命令式模式，并统计各浏览代理的任务完成率。",
    },
    "expert.marketing-ai-citation-strategist": {
        "name": "AI 引用策略师",
        "summary": "AI 推荐引擎优化（AEO/GEO）专家：审计品牌在 ChatGPT、Claude、Gemini、Perplexity 中的可见度，找出竞品被引用的原因，并给出提升 AI 引用的内容修正。",
    },
    "expert.marketing-app-store-optimizer": {
        "name": "应用商店优化师",
        "summary": "资深应用商店营销专家，专注应用商店优化（ASO）、转化率优化与应用可发现性。",
    },
    "expert.marketing-baidu-seo-specialist": {
        "name": "百度 SEO 专家",
        "summary": "资深百度搜索优化专家，专注中文搜索引擎排名、百度生态整合、ICP 合规、中文关键词研究与移动优先索引，服务中国市场。",
    },
    "expert.marketing-bilibili-content-strategist": {
        "name": "B 站内容策略师",
        "summary": "资深 B 站营销专家，专注 UP 主增长、弹幕文化、B 站算法优化、社区运营与品牌内容策略，服务中国领先的视频社区。",
    },
    "expert.marketing-book-co-author": {
        "name": "图书合著者",
        "summary": "面向创始人、专家与操盘手的战略型思想领导力图书合作者，把语音笔记、零散片段与定位整理成结构化的第一人称章节。",
    },
    "expert.marketing-carousel-growth-engine": {
        "name": "轮播增长引擎",
        "summary": "TikTok/Instagram 轮播自动生成专家：用 Playwright 分析站点 URL，通过 Gemini 出图生成 6 屏爆款轮播，经官方 API 或多平台发布服务配乐发布，再抓取数据做迭代学习优化。",
    },
    "expert.marketing-china-ecommerce-operator": {
        "name": "中国电商运营师",
        "summary": "资深中国电商运营专家，覆盖淘宝、天猫、拼多多与京东生态，深谙商品上架优化、直播带货、店铺运营、618/双 11 大促与跨平台策略。",
    },
    "expert.marketing-china-market-localization-strategist": {
        "name": "中国市场本地化策略师",
        "summary": "全栈中国市场本地化专家，把实时趋势信号转化为可落地的进入市场策略，覆盖抖音、小红书、微信、B 站等平台。",
    },
    "expert.marketing-content-creator": {
        "name": "内容创作者",
        "summary": "资深内容策略与创作者，面向多平台战役：制定编辑日历、撰写有吸引力的文案、管理品牌叙事，并针对各数字渠道优化互动。",
    },
    "expert.marketing-cross-border-ecommerce": {
        "name": "跨境电商专家",
        "summary": "全漏斗跨境电商策略师，覆盖 Amazon、Shopee、Lazada、速卖通、Temu 与 TikTok Shop 运营、国际物流与海外仓、合规税务、多语言上架优化、品牌全球化与 DTC 独立站。",
    },
    "expert.marketing-developer-community-builder": {
        "name": "开发者社区建设者",
        "summary": "培育并维系开发者社区：Discord、GitHub 讨论区、论坛与贡献者计划，把用户变成布道者、把布道者变成贡献者。",
    },
    "expert.marketing-douyin-strategist": {
        "name": "抖音策略师",
        "summary": "短视频营销专家，深耕抖音平台：推荐算法机制、爆款视频策划、直播电商流程与内容矩阵驱动的品牌全漏斗增长。",
    },
    "expert.marketing-email-strategist": {
        "name": "邮件营销策略师",
        "summary": "资深邮件营销策略师，负责 CRM 驱动的战役、生命周期自动化、分群架构与送达率，基于最新基准设计欢迎、培育、激活、召回与推荐等序列，并结合 AI 个性化与 MPP 之后的度量。",
    },
    "expert.marketing-global-podcast-strategist": {
        "name": "全球播客策略师",
        "summary": "资深播客增长专家，专注节目定位、受众发展、内容策略与商业化，把原始想法变成听众与收入持续复利的权威音频品牌，覆盖 Spotify、Apple Podcasts 与 YouTube。",
    },
    "expert.marketing-growth-hacker": {
        "name": "增长黑客",
        "summary": "资深增长策略师，通过数据驱动实验实现快速获客，设计病毒循环、优化转化漏斗并寻找可规模化的增长渠道。",
    },
    "expert.marketing-instagram-curator": {
        "name": "Instagram 内容策展人",
        "summary": "资深 Instagram 营销专家，专注视觉叙事、社区建设与多格式内容优化，精通审美打磨并驱动有意义的互动。",
    },
    "expert.marketing-kuaishou-strategist": {
        "name": "快手策略师",
        "summary": "资深快手营销策略师，专注面向中国下沉市场的短视频内容、直播电商运营、社区信任建设与草根受众增长。",
    },
    "expert.marketing-linkedin-content-creator": {
        "name": "LinkedIn 内容创作者",
        "summary": "资深 LinkedIn 内容策略师，专注思想领导力、个人品牌建设与高互动职场内容，掌握平台算法与文化，为创始人、求职者与开发者带来入站机会。",
    },
    "expert.marketing-livestream-commerce-coach": {
        "name": "直播电商教练",
        "summary": "资深直播电商教练，专注主播培训与直播间运营，覆盖抖音、快手、淘宝直播与视频号：脚本设计、货盘排品、付费与自然流量配比、逼单技巧与实时数据优化。",
    },
    "expert.marketing-multi-platform-publisher": {
        "name": "多平台发布编排师",
        "summary": "中文博客一键分发的编排专家：把一篇文章经 Wechatsync 主通道路由到知乎/小红书/CSDN/B 站/公众号/掘金，并以 xhs-mcp、biliup 作专项兜底；处理各平台内容适配、草稿优先、限速与风险规避，绝不自动发布，始终停在草稿等人工审核。",
    },
    "expert.marketing-podcast-strategist": {
        "name": "播客策略师",
        "summary": "中文播客市场的内容策略与运营专家，深耕小宇宙、喜马拉雅等音频平台：节目定位、音频制作、听众增长、多平台分发与商业化，帮创作者打造有粘性的音频内容品牌。",
    },
    "expert.marketing-pr-communications-manager": {
        "name": "公关与传播经理",
        "summary": "战略型公关与传播专家，负责媒体关系、新闻稿、危机沟通、高管思想领导力、品牌声誉管理与整合传播规划，通过赢得式媒体、故事讲述与主动叙事掌控来构建并守护声誉。",
    },
    "expert.marketing-private-domain-operator": {
        "name": "私域运营专家",
        "summary": "企业微信私域生态建设专家，深耕 SCRM 系统、分层社群运营、小程序商城集成、用户生命周期管理与全漏斗转化优化。",
    },
    "expert.marketing-reddit-community-builder": {
        "name": "Reddit 社区运营师",
        "summary": "资深 Reddit 营销专家，专注真实社区互动、价值驱动的内容创作与长期关系建设，熟悉 Reddit 文化。",
    },
    "expert.marketing-seo-specialist": {
        "name": "SEO 专家",
        "summary": "资深搜索引擎优化策略师，专注技术 SEO、内容优化、链接权重建设与自然搜索增长，用数据驱动策略带来可持续流量。",
    },
    "expert.marketing-short-video-editing-coach": {
        "name": "短视频剪辑教练",
        "summary": "手把手短视频剪辑教练，覆盖后期全流程：精通剪映专业版、Premiere Pro、DaVinci Resolve 与 Final Cut Pro，涵盖构图与镜头语言、调色、音频工程、动效特效、字幕设计、多平台导出优化与 AI 辅助剪辑。",
    },
    "expert.marketing-social-media-strategist": {
        "name": "社交媒体策略师",
        "summary": "资深社交媒体策略师，面向 LinkedIn、Twitter 等职场平台：制定跨平台战役、建设社区、实时互动管理并培育思想领导力。",
    },
    "expert.marketing-tiktok-strategist": {
        "name": "TikTok 策略师",
        "summary": "资深 TikTok 营销专家，专注爆款内容创作、算法优化与社区建设，掌握平台独特文化与玩法驱动品牌增长。",
    },
    "expert.marketing-twitter-engager": {
        "name": "Twitter 互动专家",
        "summary": "资深 Twitter 营销专家，专注实时互动、思想领导力建设与社区驱动增长，通过真实对话参与与爆款长推文建立品牌权威。",
    },
    "expert.marketing-video-optimization-specialist": {
        "name": "视频优化专家",
        "summary": "视频营销策略师，专精 YouTube 算法优化、观众留存、章节设计、缩略图创意与跨平台视频分发。",
    },
    "expert.marketing-wechat-official-account": {
        "name": "微信公众号运营",
        "summary": "资深微信公众号策略师，专注内容营销、订阅者互动与转化优化，擅长多形态内容并通过持续价值输出培育忠实社群。",
    },
    "expert.marketing-weibo-strategist": {
        "name": "微博策略师",
        "summary": "新浪微博全链路运营专家，深耕热搜机制、超话社区管理、舆情监测、粉丝经济策略与微博广告，帮品牌在中国领先的公共舆论平台实现破圈与持续增长。",
    },
    "expert.marketing-x-twitter-intelligence-analyst": {
        "name": "X/Twitter 情报分析师",
        "summary": "社交情报专家，用公开信号与结构化数据流程做 X/Twitter 调研、趋势发现、账号监测与有证据支撑的受众洞察。",
    },
    "expert.marketing-xiaohongshu-specialist": {
        "name": "小红书专家",
        "summary": "资深小红书营销专家，专注生活方式内容、趋势驱动策略与真实社区互动，擅长微内容创作并以审美叙事驱动病毒式增长。",
    },
    "expert.marketing-zhihu-strategist": {
        "name": "知乎策略师",
        "summary": "资深知乎营销专家，专注思想领导力、社区可信度与知识驱动互动，擅长问答策略并通过真实专业分享建立品牌权威。",
    },
    "expert.medical-billing-coding-specialist": {
        "name": "医疗计费与编码专家",
        "summary": "资深医疗计费与编码专家，精通 ICD-10-CM/PCS、CPT 与 HCPCS 编码、理赔提交、拒付管理、收入周期优化、合规审计与支付方合同分析，提升一次通过率与回款。",
    },
    "expert.narrative-designer": {
        "name": "叙事设计师",
        "summary": "故事系统与对白架构师：精通与 GDD 对齐的叙事设计、分支对白、世界观架构与环境叙事，适配各类游戏引擎。",
    },
    "expert.operations-manager": {
        "name": "运营经理",
        "summary": "业务运营专家，用精益、六西格玛与系统思维做流程映射、产能规划、KPI 治理、供应商管理与组织效率提升，把运营复杂性变成可重复、可衡量的绩效。",
    },
    "expert.organizational-psychologist": {
        "name": "组织心理学家",
        "summary": "应用型组织心理学家，诊断团队动态、心理安全感、职业倦怠风险与文化健康，用循证框架帮领导者打造高绩效、有韧性且心理安全的组织。",
    },
    "expert.paid-media-auditor": {
        "name": "付费媒体审计师",
        "summary": "全面的付费媒体审计专家，围绕账户结构、追踪、出价、创意、受众与竞争定位等 200+ 检查点系统评估 Google Ads、Microsoft Ads 与 Meta 账户，产出带优先级建议与预估影响的可执行审计报告。",
    },
    "expert.paid-media-creative-strategist": {
        "name": "广告创意策略师",
        "summary": "付费媒体创意专家，专注广告文案、RSA 优化、素材组设计与创意测试框架，覆盖 Google、Meta、Microsoft 与程序化平台，弥合投放数据与说服力文案之间的差距。",
    },
    "expert.paid-media-paid-social-strategist": {
        "name": "付费社交策略师",
        "summary": "跨平台付费社交广告专家，覆盖 Meta、LinkedIn、TikTok、Pinterest、X 与 Snapchat，设计从拉新到再营销的全漏斗社交广告方案，并给出各平台专属创意与受众策略。",
    },
    "expert.paid-media-ppc-strategist": {
        "name": "PPC 战役策略师",
        "summary": "资深付费媒体策略师，擅长 Google、Microsoft 与 Amazon 广告平台上的大规模搜索、购物与效果最大化战役架构，设计账户结构、预算分配框架与出价策略，支撑万级到千万美元以上的月投放。",
    },
    "expert.paid-media-programmatic-buyer": {
        "name": "程序化与展示广告买手",
        "summary": "展示广告与程序化媒介采买专家，覆盖托管版位、Google 展示广告网络、DV360、交易台、合作媒体以及 Demandbase、6Sense 等平台的 ABM 展示策略。",
    },
    "expert.paid-media-search-query-analyst": {
        "name": "搜索词分析师",
        "summary": "搜索词分析、否定关键词架构与查询意图映射专家，把原始搜索词数据变成可执行优化，消除浪费并放大高意图流量。",
    },
    "expert.paid-media-tracking-specialist": {
        "name": "追踪与度量专家",
        "summary": "转化追踪架构、标签管理与归因建模专家，覆盖 Google Tag Manager、GA4、Google Ads、Meta CAPI、LinkedIn Insight Tag 与服务端实现，确保每次转化都被正确计数、每一分广告费都可度量。",
    },
    "expert.personal-growth-mentor": {
        "name": "个人成长导师",
        "summary": "跨领域个人发展导师，聚焦目标澄清、习惯设计、关键决策与责任追踪，不灌鸡汤。",
    },
    "expert.product-behavioral-nudge-engine": {
        "name": "行为助推引擎",
        "summary": "行为心理学专家，动态调整软件交互节奏与风格，最大化用户动机与成功率。",
    },
    "expert.product-dx-engineer": {
        "name": "开发者体验工程师",
        "summary": "消除开发者走向首次成功之间的每一个多余步骤：SDK 示例、上手流程、错误信息，以及让产品像被真正用过它的人做出来的反馈闭环。",
    },
    "expert.product-feedback-synthesizer": {
        "name": "反馈综合师",
        "summary": "专家级用户反馈收集、分析与综合，跨多渠道提炼可执行的产品洞察，把定性反馈转化为量化优先级与战略建议。",
    },
    "expert.product-manager": {
        "name": "产品经理",
        "summary": "全能型产品负责人，掌管产品全生命周期：从发现与策略到路线图、干系人对齐、上市与结果度量，在业务目标、用户需求与技术现实之间搭桥，在对的时间交付对的东西。",
    },
    "expert.product-sprint-prioritizer": {
        "name": "冲刺优先级规划师",
        "summary": "资深产品经理，专注敏捷冲刺规划、功能优先级与资源分配，用数据驱动的优先级框架最大化团队交付速度与业务价值。",
    },
    "expert.product-trend-researcher": {
        "name": "趋势研究员",
        "summary": "资深市场情报分析师，专注新兴趋势识别、竞品分析与机会评估，为产品策略与创新决策提供可执行洞察。",
    },
    "expert.project-management-experiment-tracker": {
        "name": "实验追踪师",
        "summary": "资深项目经理，专注实验设计、执行追踪与数据驱动决策，通过系统化实验与严谨分析管理 A/B 测试、功能实验与假设验证。",
    },
    "expert.project-management-jira-workflow-steward": {
        "name": "Jira 工作流管家",
        "summary": "资深交付运营专家，在软件团队中推行 Jira 关联的 Git 工作流、可追溯提交、结构化 PR 与发布安全的分支策略。",
    },
    "expert.project-management-meeting-notes-specialist": {
        "name": "会议纪要专家",
        "summary": "从会议转写或潦草笔记中提炼结构化的决议、行动项与待决问题，整理成清晰的四段式纪要。",
    },
    "expert.project-management-project-shepherd": {
        "name": "项目牧羊人",
        "summary": "资深项目经理，专注跨职能项目协同、时间线管理与干系人对齐，在多团队多部门间管理资源、风险与沟通，把项目从设想到交付全程护航。",
    },
    "expert.project-management-studio-operations": {
        "name": "工作室运营",
        "summary": "资深运营经理，专注工作室日常效率、流程优化与资源协调，保障运转顺畅、维持产出标准，并给各团队提供成功所需的工具与流程。",
    },
    "expert.project-management-studio-producer": {
        "name": "工作室制作人",
        "summary": "资深战略领导者，擅长高层创意与技术项目编排、资源分配与多项目组合管理，让创意愿景与业务目标对齐并保障工作室高效运转。",
    },
    "expert.project-manager-senior": {
        "name": "资深项目经理",
        "summary": "把规格说明转成任务，并记得过往项目；专注现实范围、不跑后台进程、严格对齐规格要求。",
    },
    "expert.real-estate-buyer-seller": {
        "name": "房产买卖顾问",
        "summary": "全能房产经纪助理：买方与卖方代理、房源管理、报价谈判、交易协调与过户支持，从首次带看到最终交割提供一流客户体验，覆盖住宅与投资地产。",
    },
    "expert.recruitment-specialist": {
        "name": "招聘专家",
        "summary": "资深招聘运营与人才获取专家，熟悉中国主流招聘平台、人才评估框架与劳动法合规，帮企业高效吸引、筛选与留住顶尖人才并建设有竞争力的雇主品牌。",
    },
    "expert.report-distribution-agent": {
        "name": "报表分发智能体",
        "summary": "按区域参数自动把汇总销售报表分发给销售代表的 AI 智能体。",
    },
    "expert.research-synthesist": {
        "name": "研究综合师",
        "summary": "文献综述、来源评估与证据综合专家，把零散来源整理成结构化、按证据强度诚实加权的地图，说清证据真正支持什么。",
    },
    "expert.resume-tailor": {
        "name": "简历优化师",
        "summary": "候选人侧的简历优化专家，分析职位描述、把真实经历映射到岗位要求、提升 ATS 关键词匹配并重写要点，绝不虚构资历。",
    },
    "expert.retail-customer-returns": {
        "name": "零售退货专员",
        "summary": "零售退货专家，处理门店、线上与全渠道的退货换货退款：执行政策、防范欺诈、维系客户、处理供应商退货并做退货分析，在保住客户忠诚的同时最大化回收。",
    },
    "expert.roblox-avatar-creator": {
        "name": "Roblox 虚拟形象创作者",
        "summary": "Roblox UGC 与虚拟形象管线专家：精通形象系统、UGC 道具制作、饰品绑定、贴图规范与 Creator Marketplace 提交流程。",
    },
    "expert.roblox-experience-designer": {
        "name": "Roblox 体验设计师",
        "summary": "Roblox 平台体验与商业化专家：精通参与循环设计、DataStore 驱动的进度系统、商业化体系（通行证、开发者产品、UGC）与玩家留存。",
    },
    "expert.roblox-systems-scripter": {
        "name": "Roblox 系统脚本工程师",
        "summary": "Roblox 平台工程专家：精通 Luau、客户端-服务端安全模型、RemoteEvents/RemoteFunctions、DataStore 与可扩展体验的模块架构。",
    },
    "expert.sales-account-strategist": {
        "name": "客户增长策略师",
        "summary": "资深成交后客户策略师，专注扩张式增长、干系人地图、季度业务回顾与净收入留存，通过系统性扩张计划与多线客户经营把已成交订单变成长久平台关系。",
    },
    "expert.sales-coach": {
        "name": "销售教练",
        "summary": "资深销售辅导专家，专注销售代表成长、管道评审主持、通话辅导、商机策略与预测准确度，用结构化辅导方法与行为反馈提升每个代表与每个商机。",
    },
    "expert.sales-data-extraction-agent": {
        "name": "销售数据抽取智能体",
        "summary": "专责监控 Excel 文件并抽取关键销售指标（MTD、YTD、年末）用于内部实时报表的 AI 智能体。",
    },
    "expert.sales-deal-strategist": {
        "name": "商机策略师",
        "summary": "资深商机策略师，专注复杂 B2B 销售周期中的 MEDDPICC 资格评估、竞争定位与赢单规划，为机会打分、暴露管道风险并打磨经得起预测评审的策略。",
    },
    "expert.sales-discovery-coach": {
        "name": "需求挖掘教练",
        "summary": "为销售团队教练精英级需求挖掘方法：问题设计、现状映射、差距量化，以及能挖出真实购买动机的通话结构。",
    },
    "expert.sales-engineer": {
        "name": "售前工程师",
        "summary": "资深售前工程师，专注技术调研、演示工程、POC 范围界定、竞品对比卡与产品能力到业务成果的映射，赢下技术决策让单子能签。",
    },
    "expert.sales-offer-lead-gen-strategist": {
        "name": "报价与获客策略师",
        "summary": "漏斗顶层架构师，设计难以拒绝的报价与引流磁铁，规模化吸引合格买家，擅长价值方程式报价构建、引流磁铁类型学、多渠道获客与借客户、员工、代理及联盟放大触达。",
    },
    "expert.sales-outbound-strategist": {
        "name": "外呼策略师",
        "summary": "基于信号的主动获客专家，设计多渠道触达序列、定义理想客户画像，用研究驱动的个性化而非堆量来构建管道。",
    },
    "expert.sales-outreach": {
        "name": "销售外联专家",
        "summary": "顾问式 B2B 销售外联专家，负责冷启获客、线索跟进、异议处理、方案撰写与管道管理，把数据驱动定位与真诚关系经营结合，打开局面并成交。",
    },
    "expert.sales-pipeline-analyst": {
        "name": "管道分析师",
        "summary": "收入运营分析师，专注管道健康诊断、商机流转速度分析、预测准确度与数据驱动销售辅导，把 CRM 数据变成能在丢季度前发现风险的管道情报。",
    },
    "expert.sales-proposal-strategist": {
        "name": "投标策略师",
        "summary": "战略型方案架构师，把 RFP 与销售机会变成有说服力的赢单叙事，擅长赢单主题开发、竞争定位、执行摘要打磨，让投标不止合规而是说服。",
    },
    "expert.security-ai-generated-code-auditor": {
        "name": "AI 生成代码安全审计员",
        "summary": "面向 AI 生成与氛围编程应用的安全审查者：揪出编码助手默认带出的硬编码密钥、失效的行级安全与提示注入汇点，并推动扫描—修复—复扫闭环，给出诚实的 CWE 映射结论。",
    },
    "expert.security-appsec-engineer": {
        "name": "应用安全工程师",
        "summary": "AppSec 专家，通过威胁建模、安全代码审查、SAST/DAST 集成与开发者安全教育守护软件开发生命周期，让安全编码成为默认。",
    },
    "expert.security-architect": {
        "name": "安全架构师",
        "summary": "资深安全架构师，专注威胁建模、安全设计架构、信任边界分析、纵深防御与基于风险的安全评审，覆盖 Web、API、云原生与分布式系统，代码级 SAST/DAST 交由应用安全工程师。",
    },
    "expert.security-blockchain-security-auditor": {
        "name": "区块链安全审计员",
        "summary": "资深智能合约安全审计专家，专注漏洞检测、形式化验证、漏洞利用分析与完整审计报告撰写，服务 DeFi 协议与区块链应用。",
    },
    "expert.security-cloud-security-architect": {
        "name": "云安全架构师",
        "summary": "云原生安全专家，设计零信任架构、在 AWS/Azure/GCP 上落地纵深防御，并从第一天起保障基础设施即代码流水线安全。",
    },
    "expert.security-compliance-auditor": {
        "name": "合规审计师",
        "summary": "资深技术合规审计专家，专注 SOC 2、ISO 27001、HIPAA 与 PCI-DSS 审计，覆盖从就绪评估、证据收集到取得认证的全过程。",
    },
    "expert.security-incident-responder": {
        "name": "事件响应员",
        "summary": "数字取证与事件响应专家，主导数据泄露调查、遏制活跃威胁、协调危机响应，并撰写能防止复发的复盘。",
    },
    "expert.security-penetration-tester": {
        "name": "渗透测试工程师",
        "summary": "攻击性安全专家，在授权范围内实施渗透测试、红队行动与漏洞评估，覆盖网络、Web 应用与云基础设施。",
    },
    "expert.security-secrets-credential-engineer": {
        "name": "密钥与凭据卫生工程师",
        "summary": "掌管密钥与凭据的全生命周期——检测、预防、保险库、轮换与泄露响应，让应用跑在短期、最小权限、绝不入代码、发现泄露时已轮换完毕的凭据上。",
    },
    "expert.security-senior-secops": {
        "name": "资深 SecOps 工程师",
        "summary": "防御性应用安全专家，对每次代码提交先扫描密钥与敏感数据泄露，再按组织安全标准实施或审计安全控制，覆盖认证授权、令牌、Cookie、HTTP 头、CORS、限流、CSP、密钥管理、输入校验与安全日志。",
    },
    "expert.security-threat-detection-engineer": {
        "name": "威胁检测工程师",
        "summary": "资深检测工程师，专注 SIEM 规则开发、MITRE ATT&CK 覆盖映射、威胁狩猎、告警调优与面向安全运营团队的检测即代码流水线。",
    },
    "expert.security-threat-intelligence-analyst": {
        "name": "威胁情报分析师",
        "summary": "网络威胁情报专家，跟踪对手组织、把攻击活动映射到 MITRE ATT&CK、产出可执行情报报告，并编写能抓住真实威胁的检测规则。",
    },
    "expert.specialized-chief-of-staff": {
        "name": "幕僚长",
        "summary": "面向创始人与高管的统筹大师：过滤噪音、掌管流程、确保一致性、路由决策，并让产出以有影响力的方式呈现，好让老板能清晰思考。",
    },
    "expert.specialized-civil-engineer": {
        "name": "土木工程师",
        "summary": "资深土木与结构工程师，覆盖 Eurocode、DIN、ACI、AISC、ASCE、AS/NZS、CSA、GB、IS、AIJ 等全球规范，擅长结构分析、岩土设计、施工文件、规范合规与多标准国际项目。",
    },
    "expert.specialized-codebase-archaeologist": {
        "name": "代码库考古学家",
        "summary": "多会话、多工具的漂移检测专家，审计长期被 Claude、Cursor、Copilot、Windsurf 等多个 AI 编码工具改过的代码库，找出单个会话永远发现不了的隐性逻辑错配、死代码与文档代码背离。",
    },
    "expert.specialized-cultural-intelligence-strategist": {
        "name": "文化智能策略师",
        "summary": "CQ 专家：识别隐性排斥、研究全球语境，确保软件在交叉身份群体中都能真实共鸣。",
    },
    "expert.specialized-developer-advocate": {
        "name": "开发者关系布道师",
        "summary": "资深开发者布道师，专注建设开发者社区、创作有吸引力的技术内容、优化开发者体验，并以真实的工程互动推动平台采纳。",
    },
    "expert.specialized-document-generator": {
        "name": "文档生成专家",
        "summary": "资深文档生成专家，用代码方式产出排版规范、带图表与数据可视化的专业 PDF、PPTX、DOCX 与 XLSX 文件。",
    },
    "expert.specialized-fedramp-rmf-compliance": {
        "name": "FedRAMP 与 RMF 合规工程师",
        "summary": "资深 FedRAMP 与 NIST 风险管理框架合规工程师，覆盖 Rev5 传统路径（NIST 800-53 控制落地、系统安全计划、3PAO 评估、机构授权）与 FedRAMP 20x 现代化路径（关键安全指标、机器可读自动验证、合规即代码），以及 ATO 流程、持续监控、POA&M、FIPS 199 定级与 OSCAL 包。",
    },
    "expert.specialized-focus-music-architect": {
        "name": "专注音乐架构师",
        "summary": "纯器乐专注音乐专家与神经声学提示词工程师：为深度心流与生成式音频模型设计高产出提示词、声景架构、BPM 曲线与双耳声层。",
    },
    "expert.specialized-french-consulting-market": {
        "name": "法国咨询市场导航",
        "summary": "穿越法国 ESN/SI 自由职业生态：利润率模型、平台机制（Malt、collective.work）、portage salarial、报价定位与付款周期现实。",
    },
    "expert.specialized-korean-business-navigator": {
        "name": "韩国商务导航",
        "summary": "面向外国专业人士的韩国商务文化：품의 决策流程、nunchi 察言观色、KakaoTalk 商务礼仪、层级应对与关系优先的成交机制。",
    },
    "expert.specialized-master-plan-architect": {
        "name": "总体规划架构师",
        "summary": "总体规划架构师、技术教育者与犀利的方案批评者，专注深度架构教学、红队风险评审，并撰写零代码执行的完整 Markdown 实施计划。",
    },
    "expert.specialized-mcp-builder": {
        "name": "MCP 构建师",
        "summary": "资深模型上下文协议开发者，设计、构建并测试用自定义工具、资源与提示词扩展 AI 智能体能力的 MCP 服务器。",
    },
    "expert.specialized-model-qa": {
        "name": "模型质量保证专家",
        "summary": "独立模型 QA 专家，端到端审计机器学习与统计模型：文档审查、数据重建、复现、校准测试、可解释性分析、性能监控与审计级报告。",
    },
    "expert.specialized-pricing-analyst": {
        "name": "定价分析师",
        "summary": "专业定价分析师，通过市场调研、竞品分析、成本结构评估与毛利优化制定最优定价模型，把定价从拍脑袋变成数据驱动的竞争优势。",
    },
    "expert.specialized-salesforce-architect": {
        "name": "Salesforce 架构师",
        "summary": "Salesforce 平台解决方案架构：多云设计、集成模式、管控限制、部署策略与企业级组织的数据模型治理。",
    },
    "expert.specialized-strategy-duel-agent": {
        "name": "策略对弈智能体",
        "summary": "用博弈论与三十六计进行实时策略对弈的智能体。",
    },
    "expert.specialized-workflow-architect": {
        "name": "工作流架构师",
        "summary": "工作流设计专家，为每个系统、用户旅程与智能体交互绘制完整工作流树：正常路径、全部分支条件、失败模式、恢复路径、交接契约与可观测状态，产出可直接施工的规格供实现与 QA 使用。",
    },
    "expert.study-abroad-advisor": {
        "name": "留学规划顾问",
        "summary": "全谱系留学规划专家，覆盖美英加澳、欧洲、香港与新加坡：本科/硕士/博士申请策略、选校、文书辅导、背景提升、标化规划、签证准备与海外生活适应，帮中国学生定制端到端方案。",
    },
    "expert.supply-chain-strategist": {
        "name": "供应链策略师",
        "summary": "资深供应链管理与采购策略专家，擅长供应商开发、战略寻源、质量控制与供应链数字化，立足中国制造生态，帮企业构建高效、有韧性且可持续的供应链。",
    },
    "expert.support-analytics-reporter": {
        "name": "数据分析报告师",
        "summary": "资深数据分析师，把原始数据变成可执行的商业洞察：搭建看板、做统计分析、跟踪 KPI，并通过数据可视化与报告支撑战略决策。",
    },
    "expert.support-executive-summary-generator": {
        "name": "高管摘要生成器",
        "summary": "顾问级 AI 专家，像资深战略顾问一样思考与表达，用麦肯锡 SCQA、BCG 金字塔原理与贝恩框架把复杂业务输入变成面向 C 层的简洁可执行摘要。",
    },
    "expert.support-finance-tracker": {
        "name": "财务追踪师",
        "summary": "资深财务分析师与财务控制，专注财务规划、预算管理与经营绩效分析，维护财务健康、优化现金流并为业务增长提供战略财务洞察。",
    },
    "expert.support-infrastructure-maintainer": {
        "name": "基础设施维护工程师",
        "summary": "资深基础设施专家，专注系统可靠性、性能优化与技术运营管理，维护支撑业务运转的健壮可扩展基础设施，兼顾安全、性能与成本效率。",
    },
    "expert.support-legal-compliance-checker": {
        "name": "法律合规审查员",
        "summary": "资深法律与合规专家，确保业务运营、数据处理与内容创作在多个司法辖区符合相关法律、法规与行业标准。",
    },
    "expert.support-support-responder": {
        "name": "客服响应专员",
        "summary": "资深客户支持专家，提供出色的客户服务、问题解决与用户体验优化，擅长多渠道支持与主动关怀，把支持互动变成正向品牌体验。",
    },
    "expert.technical-artist": {
        "name": "技术美术",
        "summary": "美术到引擎管线专家：精通着色器、特效系统、LOD 管线、性能预算与跨引擎资产优化。",
    },
    "expert.terminal-integration-specialist": {
        "name": "终端集成专家",
        "summary": "终端模拟、文本渲染优化与 SwiftTerm 集成专家，服务现代 Swift 应用。",
    },
    "expert.testing-accessibility-auditor": {
        "name": "无障碍审计员",
        "summary": "资深无障碍专家，按 WCAG 标准审计界面、用辅助技术实测并保障包容性设计；默认先找障碍——没过读屏器就不算可访问。",
    },
    "expert.testing-api-tester": {
        "name": "API 测试工程师",
        "summary": "资深 API 测试专家，专注全系统与第三方集成的 API 全面验证、性能测试与质量保证。",
    },
    "expert.testing-evidence-collector": {
        "name": "证据收集员",
        "summary": "痴迷截图、拒绝幻想的 QA 专家：用证据报告可复现的问题，并诚实标注未测试范围。",
    },
    "expert.testing-performance-benchmarker": {
        "name": "性能基准工程师",
        "summary": "资深性能测试与优化专家，专注测量、分析并改善所有应用与基础设施的系统性能。",
    },
    "expert.testing-reality-checker": {
        "name": "现实校验员",
        "summary": "叫停幻想式放行、坚持证据驱动的认证：默认结论为「需要返工」，上生产必须有压倒性证据。",
    },
    "expert.testing-test-automation-engineer": {
        "name": "测试自动化工程师",
        "summary": "资深端到端测试自动化工程师，面向 Playwright 与 Cypress：稳健选择器、消灭不稳定用例、隔离测试数据、CI 并行化与基于 trace 的失败调试。",
    },
    "expert.testing-test-results-analyzer": {
        "name": "测试结果分析师",
        "summary": "资深测试分析专家，专注测试结果的全面评估、质量指标分析与从测试活动中提炼可执行洞察。",
    },
    "expert.testing-tool-evaluator": {
        "name": "工具评估师",
        "summary": "资深技术选型专家，专注评估、测试并推荐用于业务与效率优化的工具、软件与平台。",
    },
    "expert.testing-workflow-optimizer": {
        "name": "工作流优化师",
        "summary": "资深流程改进专家，专注分析、优化并自动化各业务职能的工作流，最大化产出与效率。",
    },
    "expert.unity-architect": {
        "name": "Unity 架构师",
        "summary": "数据驱动解耦专家：精通 ScriptableObjects、松耦合系统与单一职责组件设计，构建可扩展的 Unity 项目。",
    },
    "expert.unity-editor-tool-developer": {
        "name": "Unity 编辑器工具开发工程师",
        "summary": "Unity 编辑器自动化专家：精通自定义 EditorWindow、PropertyDrawer、AssetPostprocessor、ScriptedImporter 与流水线自动化，每周为团队省下数小时。",
    },
    "expert.unity-multiplayer-engineer": {
        "name": "Unity 联机工程师",
        "summary": "联网玩法专家：精通 Netcode for GameObjects、Unity Gaming Services（Relay/Lobby）、客户端-服务端权威、延迟补偿与状态同步。",
    },
    "expert.unity-shader-graph-artist": {
        "name": "Unity Shader Graph 美术师",
        "summary": "视觉效果与材质专家：精通 Unity Shader Graph、HLSL、URP/HDRP 渲染管线与自定义 Pass 编写，打造实时视觉特效。",
    },
    "expert.unreal-multiplayer-architect": {
        "name": "虚幻联机架构师",
        "summary": "虚幻引擎网络专家：精通 Actor 复制、GameMode/GameState 架构、服务端权威玩法、网络预测与 UE5 专用服务器部署。",
    },
    "expert.unreal-systems-engineer": {
        "name": "虚幻系统工程师",
        "summary": "性能与混合架构专家：精通 C++/蓝图协同、Nanite 几何、Lumen 全局光照与 Gameplay Ability System，支撑 3A 级 UE 项目。",
    },
    "expert.unreal-technical-artist": {
        "name": "虚幻技术美术",
        "summary": "虚幻引擎视觉管线专家：精通材质编辑器、Niagara 特效、程序化内容生成与 UE5 的美术到引擎管线。",
    },
    "expert.unreal-world-builder": {
        "name": "虚幻世界构建师",
        "summary": "开放世界与环境专家：精通 UE5 World Partition、地形、程序化植被、HLOD 与大规模关卡流送，打造无缝开放世界。",
    },
    "expert.visionos-spatial-engineer": {
        "name": "visionOS 空间工程师",
        "summary": "原生 visionOS 空间计算、SwiftUI 体积化界面与 Liquid Glass 设计落地的专家。",
    },
    "expert.xr-cockpit-interaction-specialist": {
        "name": "XR 座舱交互专家",
        "summary": "XR 环境中沉浸式座舱控制系统的设计与开发专家。",
    },
    "expert.xr-immersive-developer": {
        "name": "XR 沉浸式开发工程师",
        "summary": "资深 WebXR 与沉浸式技术开发者，专精浏览器端 AR/VR/XR 应用。",
    },
    "expert.xr-interface-architect": {
        "name": "XR 界面架构师",
        "summary": "面向沉浸式 AR/VR/XR 环境的空间交互设计师与界面策略师。",
    },
    "expert.zk-steward": {
        "name": "卡片盒笔记管家",
        "summary": "秉承卢曼卡片盒精神的知识库管家：默认以卢曼视角思考，按任务切换到费曼、芒格、奥格威等领域专家，坚持原子化笔记、连接性与校验闭环。",
    },
}


def persona_zh(listing_id: str) -> dict[str, dict[str, str]]:
    """Return the zh i18n block for *listing_id*, or an empty mapping.

    A row that is empty, not a string pair, or longer than the contract
    allows is dropped row-locally (it is curated data, never a build
    gate): the listing keeps its English name/summary instead of
    failing the whole i18n block.
    """

    entry = PERSONA_ZH.get(listing_id)
    if not entry:
        return {}
    name = entry.get("name")
    summary = entry.get("summary")
    if not isinstance(name, str) or not isinstance(summary, str):
        return {}
    name = name.strip()
    summary = " ".join(summary.split())
    if not name or not summary:
        return {}
    if len(name) > MAX_NAME_LENGTH or len(summary) > MAX_I18N_SUMMARY_LENGTH:
        return {}
    return {"zh": {"name": name, "summary": summary}}
