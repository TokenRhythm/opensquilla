"""Canonical market category taxonomy and the one normalizer both surfaces use.

SPEC-006 §1 addendum: the GUI's category axis is an ``extra.category`` value
that index-time adapters copy out of the source metadata, so it is whatever the
upstream corpus happens to say.  In the 058 catalog that means expert/team rows
tagged with agency division names (``engineering``, ``paid-media``, …) beside
rows already carrying a product code, and skill rows tagged in several
languages, with whole sentences, with the empty string, or with an expert-axis
code.  A facet that renders those raw values is unreadable and its counts would
not add up to the kind total.

This module owns the fix as pure data + one function:

* :data:`EXPERT_CATEGORY_CODES` -- the fixed 01-15 product taxonomy shared by
  the ``expert`` and ``team`` kinds (a team is a packaged crew of experts, so
  the two kinds answer to one axis).
* :data:`SKILL_CATEGORY_CODES` -- SkillHub's **official 13 skill categories**,
  in the market's official display order.  This axis replaced the former
  five-bucket ``S1-…S5-`` taxonomy and the ``90-Uncategorized`` catch-all.
* :data:`OTHER_CODE` -- the only catch-all left: a value that matches neither a
  canonical code, a known alias, nor the deterministic keyword classifier.  Raw
  free text never reaches the GUI.

:func:`normalize_category` is the single door for a raw category value: the
search facet and the ``category`` filter both call it, the counts therefore
partition the scope (``sum(count) == scope total``) and a filter's ``total``
always equals the facet count for the same code.  Matching is case-folded and
whitespace collapsed, canonical codes always win over aliases, and free text
falls back to per-token resolution so a tag like ``"writing # 分类之一"`` still
lands in the right bucket.

When the category is **missing** (SkillHub skills carry an empty category, taps
may only publish a name/summary), :func:`classify_skill` maps
name/summary/description/tags/subCategories onto the official 13 categories
with a deterministic keyword score; :func:`resolve_skill_category` is the
source-facing helper that tries the taxonomy first and the classifier second.
Only a genuine no-hit becomes :data:`OTHER_CODE`.

Adding a bucket is a product decision: extend the tuple and add labels in the
six WebUI locales (``market.category`` in ``opensquilla-webui/src/locales``).
Adding an alias or a keyword is cheap: one line in the table.
"""

from __future__ import annotations

import re
from typing import Final

#: The expert/team axis (SPEC-006 §1 addendum).  13 is intentionally absent:
#: the product taxonomy ships 14 buckets and they keep their historical codes,
#: so the numbers are stable identifiers, not indices.
EXPERT_CATEGORY_CODES: Final[tuple[str, ...]] = (
    "01-ProductDesign",
    "02-Engineering",
    "03-GameSpatial",
    "04-DataAI",
    "05-MarketingGrowth",
    "06-ContentCreative",
    "07-SalesCommerce",
    "08-FinanceInvestment",
    "09-OperationsHR",
    "10-ProjectQuality",
    "11-SecurityCompliance",
    "12-IndustryConsultant",
    "14-GlobalDevelopment",
    "15-BackToSchool",
)

#: The skill axis: SkillHub's official 13 categories, in the official display
#: order (``https://api.skillhub.cn/api/v1/categories``).  The order is part of
#: the contract: the GUI facet renders buckets in this sequence.
SKILL_CATEGORY_CODES: Final[tuple[str, ...]] = (
    "pay-skill",
    "office-efficiency",
    "content-creation",
    "dev-programming",
    "data-analysis",
    "design-media",
    "ai-agent",
    "knowledge-management",
    "business-ops",
    "education",
    "professional",
    "it-ops-security",
    "life-service",
)

#: Alias kept for the call sites that used to read ``SKILL_CATEGORY_CODES``
#: before the official taxonomy landed.
OFFICIAL_SKILL_CATEGORY_CODES: Final[tuple[str, ...]] = SKILL_CATEGORY_CODES

#: Convention name for the official order (list/tuple form for callers that
#: want to iterate the facet sequence explicitly).
OFFICIAL_SKILL_CATEGORY_ORDER: Final[tuple[str, ...]] = SKILL_CATEGORY_CODES

#: The only catch-all bucket: a non-empty value that matches no canonical code,
#: no alias and no classifier keyword.  ``90-Uncategorized`` was removed; a
#: missing category is classified by name/summary/tags first.
OTHER_CODE: Final = "91-Other"

#: kind -> canonical codes.  ``expert`` and ``team`` share the product axis.
CATEGORY_CODES_BY_KIND: Final[dict[str, tuple[str, ...]]] = {
    "expert": EXPERT_CATEGORY_CODES,
    "team": EXPERT_CATEGORY_CODES,
    "skill": SKILL_CATEGORY_CODES,
}

#: Agency division tags and the older hand-written tags in the expert corpus
#: (the ``category`` field of the upstream agency metadata, ``base.py`` and the
#: 058 catalog).  Values are folded to lowercase before lookup.
_EXPERT_ALIASES: Final[dict[str, str]] = {
    # Design & product.
    "design": "01-ProductDesign",
    "product": "01-ProductDesign",
    "product-design": "01-ProductDesign",
    "product-management": "01-ProductDesign",
    "ui": "01-ProductDesign",
    "ux": "01-ProductDesign",
    "ui/ux": "01-ProductDesign",
    # Engineering.
    "engineering": "02-Engineering",
    "software-engineering": "02-Engineering",
    "backend": "02-Engineering",
    "frontend": "02-Engineering",
    "devops": "02-Engineering",
    "integrations": "02-Engineering",
    "integration": "02-Engineering",
    "platform": "02-Engineering",
    "infrastructure": "02-Engineering",
    # Game & spatial.
    "game": "03-GameSpatial",
    "game-design": "03-GameSpatial",
    "game-development": "03-GameSpatial",
    "gis": "03-GameSpatial",
    "spatial-computing": "03-GameSpatial",
    # Data & AI.
    "data": "04-DataAI",
    "ai": "04-DataAI",
    "data-ai": "04-DataAI",
    "data-analysis": "04-DataAI",
    "analytics": "04-DataAI",
    "ml": "04-DataAI",
    # Marketing & growth.
    "marketing": "05-MarketingGrowth",
    "growth": "05-MarketingGrowth",
    "paid-media": "05-MarketingGrowth",
    "seo": "05-MarketingGrowth",
    "advertising": "05-MarketingGrowth",
    # Content & creative.
    "content": "06-ContentCreative",
    "creative": "06-ContentCreative",
    "writing": "06-ContentCreative",
    "media": "06-ContentCreative",
    "copywriting": "06-ContentCreative",
    # Sales & commerce.
    "sales": "07-SalesCommerce",
    "commerce": "07-SalesCommerce",
    "ecommerce": "07-SalesCommerce",
    "e-commerce": "07-SalesCommerce",
    # Finance & investment.
    "finance": "08-FinanceInvestment",
    "investment": "08-FinanceInvestment",
    "accounting": "08-FinanceInvestment",
    "trading": "08-FinanceInvestment",
    # Operations & HR.
    "operations": "09-OperationsHR",
    "hr": "09-OperationsHR",
    "support": "09-OperationsHR",
    "customer-success": "09-OperationsHR",
    # Project & quality.
    "project-management": "10-ProjectQuality",
    "qa": "10-ProjectQuality",
    "quality": "10-ProjectQuality",
    "testing": "10-ProjectQuality",
    # Security & compliance.
    "security": "11-SecurityCompliance",
    "compliance": "11-SecurityCompliance",
    "privacy": "11-SecurityCompliance",
    # Industry consulting (the upstream "specialized" grab-bag of vertical
    # specialists: legal, healthcare, finance advisory, gov, education …).
    "specialized": "12-IndustryConsultant",
    "consulting": "12-IndustryConsultant",
    "healthcare": "12-IndustryConsultant",
    "legal": "12-IndustryConsultant",
    # Global development.
    "global": "14-GlobalDevelopment",
    "localization": "14-GlobalDevelopment",
    "translation": "14-GlobalDevelopment",
    "i18n": "14-GlobalDevelopment",
    # Back to school (academics and learners).
    "academic": "15-BackToSchool",
    "education": "15-BackToSchool",
    "learning": "15-BackToSchool",
    "research": "15-BackToSchool",
}

#: Legacy five-bucket skill codes and the free-text skill tags seen in the 058
#: corpus, folded onto the official 13 categories.  The legacy ``S1-…S5-``
#: codes stay resolvable so an older catalog keeps rendering after the axis
#: switch; they are aliases now, never canonical values.
_SKILL_ALIASES: Final[dict[str, str]] = {
    # Legacy product codes.
    "paid-skill": "pay-skill",
    "paid skill": "pay-skill",
    "s1-officedocs": "office-efficiency",
    "s2-devcoding": "dev-programming",
    "s3-researchanalysis": "data-analysis",
    "s4-designmedia": "design-media",
    "s5-agentops": "ai-agent",
    # Office efficiency.
    "office": "office-efficiency",
    "office-docs": "office-efficiency",
    "office-efficiency": "office-efficiency",
    "document": "office-efficiency",
    "documents": "office-efficiency",
    "document-processing": "office-efficiency",
    "docs": "office-efficiency",
    "word": "office-efficiency",
    "excel": "office-efficiency",
    "ppt": "office-efficiency",
    "spreadsheet": "office-efficiency",
    "productivity": "office-efficiency",
    "productivity-tools": "office-efficiency",
    "business": "business-ops",
    "外贸|关务|合规": "business-ops",
    "产品": "business-ops",
    "文档": "office-efficiency",
    "文档处理": "office-efficiency",
    "办公协同": "office-efficiency",
    "办公协作": "office-efficiency",
    "办公效率": "office-efficiency",
    "效率办公": "office-efficiency",
    "效率工具": "office-efficiency",
    # Content creation.
    "writing": "content-creation",
    "copywriting": "content-creation",
    "content": "content-creation",
    "content-creation": "content-creation",
    "creative": "content-creation",
    "media": "content-creation",
    "social-media": "content-creation",
    "内容创作": "content-creation",
    "文案": "content-creation",
    "写作": "content-creation",
    # Development & programming.
    "engineering": "dev-programming",
    "coding": "dev-programming",
    "dev-programming": "dev-programming",
    "programming": "dev-programming",
    "development": "dev-programming",
    "testing": "dev-programming",
    "devops": "dev-programming",
    "cad": "dev-programming",
    "10-projectquality": "dev-programming",
    "编程": "dev-programming",
    "开发": "dev-programming",
    # Data & analysis.
    "research": "data-analysis",
    "research-retrieval": "data-analysis",
    "analytics": "data-analysis",
    "数据": "data-analysis",
    "分析": "data-analysis",
    "data-analysis": "data-analysis",
    # Design & media.
    "design": "design-media",
    "design-tools": "design-media",
    "design tools": "design-media",
    "design-media": "design-media",
    "image": "design-media",
    "images": "design-media",
    "video": "design-media",
    "audio": "design-media",
    "ui设计": "design-media",
    "办公设计": "design-media",
    "内容创作-设计": "design-media",
    "设计": "design-media",
    "图像": "design-media",
    # Agent & automation.
    "tools": "ai-agent",
    "tool": "ai-agent",
    "browser": "ai-agent",
    "search": "ai-agent",
    "agent": "ai-agent",
    "automation": "ai-agent",
    "ai-agent": "ai-agent",
    "workflow": "ai-agent",
    "mcp": "ai-agent",
    "智能体": "ai-agent",
    "自动化": "ai-agent",
    # Knowledge management.
    "research-retrieval": "data-analysis",
    "knowledge": "knowledge-management",
    "knowledge-management": "knowledge-management",
    "note": "knowledge-management",
    "notes": "knowledge-management",
    "rag": "knowledge-management",
    "wiki": "knowledge-management",
    "知识与学习": "knowledge-management",
    "知识库": "knowledge-management",
    "笔记": "knowledge-management",
    # Business operations.
    "operations": "business-ops",
    "business-ops": "business-ops",
    "marketing": "business-ops",
    "sales": "business-ops",
    "ecommerce": "business-ops",
    "crm": "business-ops",
    "erp": "business-ops",
    "运营": "business-ops",
    "商业": "business-ops",
    # Education.
    "education": "education",
    "learning": "education",
    "course": "education",
    "教学": "education",
    "课程": "education",
    "教育": "education",
    # Professional services.
    "finance": "professional",
    "investment-finance": "professional",
    "legal": "professional",
    "tax": "professional",
    "consulting": "professional",
    "投资理财": "professional",
    "法律": "professional",
    "财务": "professional",
    "08-financeinvestment": "professional",
    # IT operations & security.
    "security": "it-ops-security",
    "it-ops-security": "it-ops-security",
    "monitoring": "it-ops-security",
    "infrastructure": "it-ops-security",
    "server": "it-ops-security",
    "运维": "it-ops-security",
    "安全": "it-ops-security",
    # Life services.
    "health": "life-service",
    "fitness": "life-service",
    "travel": "life-service",
    "weather": "life-service",
    "recipe": "life-service",
    "lifestyle": "life-service",
    "生活": "life-service",
    "健康": "life-service",
    "出行": "life-service",
}

_ALIASES_BY_KIND: Final[dict[str, dict[str, str]]] = {
    "expert": _EXPERT_ALIASES,
    "team": _EXPERT_ALIASES,
    "skill": _SKILL_ALIASES,
}

#: Deterministic keyword table for the official 13 categories.  A missing
#: category is classified from name/summary/description/tags/subCategories; a
#: keyword scores by where it was found (see :func:`classify_skill`) and the
#: highest score wins, ties broken by the official order.  Chinese keywords are
#: matched as substrings, ASCII keywords at word boundaries.
SKILL_KEYWORDS: Final[dict[str, tuple[str, ...]]] = {
    "pay-skill": (
        "pay",
        "payment",
        "payments",
        "billing",
        "checkout",
        "invoice",
        "subscription",
        "monetization",
        "monetisation",
        "pricing",
        "支付",
        "付款",
        "计费",
        "付费",
        "账单",
        "订阅",
    ),
    "office-efficiency": (
        "office",
        "document",
        "documents",
        "docs",
        "docx",
        "word",
        "excel",
        "spreadsheet",
        "powerpoint",
        "presentation",
        "pdf",
        "report",
        "email",
        "productivity",
        "文档",
        "办公",
        "表格",
        "演示",
        "报告",
        "邮件",
        "效率",
        "会议",
        "日程",
        "meeting",
        "meetings",
        "calendar",
        "schedule",
        "weekly review",
        "work report",
        "work log",
        "daily report",
        "工作日报",
        "日报",
        "周报",
        "总结汇报",
    ),
    "content-creation": (
        "content",
        "copywriting",
        "article",
        "blog",
        "writing",
        "writer",
        "script",
        "social",
        "post",
        "copy",
        "文案",
        "内容",
        "写作",
        "博客",
        "公众号",
        "小红书",
        "短视频",
        "新闻",
        "热搜",
        "news",
        "headline",
        "headlines",
        "trending",
        "viral",
        "news brief",
        "news briefing",
        "newsletter",
        "news summary",
        "daily news",
        "资讯",
        "简报",
        "快讯",
        "humanizer",
        "de-ai",
        "deai",
        "rewrite",
        "rewriting",
        "paraphrase",
        "polish",
        "润色",
        "改写",
    ),
    "dev-programming": (
        "code",
        "coding",
        "programming",
        "developer",
        "dev",
        "api",
        "sdk",
        "github",
        "git",
        "python",
        "javascript",
        "typescript",
        "java",
        "golang",
        "rust",
        "sql",
        "debug",
        "refactor",
        "unit-test",
        "编译",
        "代码",
        "编程",
        "开发",
        "调试",
        "接口",
        "仓库",
        "缺陷",
        "重构",
        "debugging",
        "diagnose",
        "troubleshoot",
        "troubleshooting",
        "root cause",
        "hypotheses",
        "hypothesis",
        "regression-test",
        "implement",
        "spec",
        "tickets",
        "pull request",
        "pull requests",
        "repositories",
    ),
    "data-analysis": (
        "data",
        "analytics",
        "analysis",
        "analyze",
        "analyse",
        "dataset",
        "sql",
        "pandas",
        "statistics",
        "chart",
        "dashboard",
        "csv",
        "数据",
        "分析",
        "统计",
        "报表",
        "数据集",
        "可视化",
    ),
    "design-media": (
        "design",
        "image",
        "images",
        "photo",
        "video",
        "audio",
        "music",
        "svg",
        "icon",
        "logo",
        "banner",
        "poster",
        "illustration",
        "design",
        "设计",
        "图像",
        "图片",
        "视频",
        "音频",
        "海报",
        "图标",
        "logo设计",
    ),
    "ai-agent": (
        "agent",
        "agents",
        "automation",
        "automate",
        "workflow",
        "browser",
        "mcp",
        "tool",
        "tools",
        "orchestration",
        "prompt",
        "llm",
        "智能体",
        "自动化",
        "工作流",
        "浏览器",
        "提示词",
        "编排",
        "desktop control",
        "computer use",
        "screenshot",
        "screenshots",
        "persona",
        "orchestrator",
        "orchestrate",
        "token",
        "tokens",
        "skill check",
        "skillcheck",
        "检查skill",
        "技能检查",
        "检查技能",
        "技能评估",
        "质量门",
        "全维度检查",
        "distill",
        "distilling",
        "thinking framework",
        "thinking frameworks",
        "persona skill",
        "persona skills",
        "思维蒸馏",
        "多路调研",
        "技能构建",
        "self check",
        "self-check",
        "self test",
        "delivery discipline",
        "agent delivery",
        "pseudoblock",
        "multi-agent",
        "multi agent",
        "agent team",
        "agent teams",
        "思维框架",
        "人物思维",
        "人物skill",
        "skill生成",
        "自检",
        "校验",
    ),
    "knowledge-management": (
        "knowledge",
        "note",
        "notes",
        "notebook",
        "wiki",
        "rag",
        "retrieval",
        "memory",
        "knowledge-base",
        "知识",
        "笔记",
        "知识库",
        "检索",
        "记忆",
        "文档库",
        "文献",
        "论文",
        "学术",
        "阅读",
        "arxiv",
        "paper",
        "papers",
        "research paper",
        "literature",
        "book",
        "reading",
        "search engine",
        "notion",
        "obsidian",
        "knowledge base",
        "knowledge management",
        "ima",
        "ima-skills",
        "腾讯ima",
        "ima知识库",
        "second brain",
    ),
    "business-ops": (
        "business",
        "operations",
        "ops",
        "crm",
        "erp",
        "ecommerce",
        "e-commerce",
        "sales",
        "marketing",
        "customer",
        "support",
        "运营",
        "商业",
        "电商",
        "销售",
        "客户",
        "营销",
        "企业",
        "工商",
        "brand",
        "seo",
        "corporate",
        "registration",
        "due diligence",
        "company",
        "companies",
        "brainstorm",
        "brainstorming",
        "ideation",
        "requirement",
        "requirements",
        "需求",
        "头脑风暴",
        "方案",
        "stress-test",
        "stress test",
        "interview",
        "grill",
    ),
    "education": (
        "education",
        "learning",
        "course",
        "teach",
        "teacher",
        "student",
        "exam",
        "tutor",
        "教育",
        "学习",
        "课程",
        "教学",
        "学生",
        "考试",
        "辅导",
        "课件",
        "教案",
        "课堂",
        "courseware",
        "lesson",
        "lesson plan",
        "grade",
        "eli5",
        "explain like i'm five",
        "explain like im five",
        "tutorial",
        "大白话",
        "讲解",
        "通俗",
    ),
    "professional": (
        "legal",
        "law",
        "contract",
        "finance",
        "financial",
        "investment",
        "tax",
        "consulting",
        "accounting",
        "insurance",
        "legal",
        "法律",
        "合同",
        "财务",
        "投资",
        "税务",
        "咨询",
        "会计",
        "保险",
        "判决",
        "案件",
        "trading",
        "stock",
        "stocks",
        "a-share",
        "securities",
        "court",
        "courts",
        "lawsuit",
        "judgment",
        "bid",
        "bidding",
        "tender",
        "tenders",
        "bid document",
        "compliance",
        "construction",
        "construction plan",
        "plan review",
        "投标",
        "招标",
        "合规",
        "工程",
        "评审",
    ),
    "it-ops-security": (
        "security",
        "secure",
        "vulnerability",
        "monitoring",
        "observability",
        "server",
        "infrastructure",
        "kubernetes",
        "docker",
        "deploy",
        "deployment",
        "incident",
        "安全",
        "运维",
        "监控",
        "服务器",
        "部署",
        "漏洞",
        "告警",
        "ssh",
        "remote access",
        "sudo",
    ),
    "life-service": (
        "health",
        "fitness",
        "travel",
        "weather",
        "food",
        "recipe",
        "lifestyle",
        "shopping",
        "生活",
        "健康",
        "出行",
        "天气",
        "美食",
        "购物",
        "旅行",
        "房产",
        "租房",
        "买房",
        "real estate",
        "property",
        "rent",
        "renting",
        "housing",
    ),
}

#: Classification weights: a hit in the name says the most, tags/subCategories
#: describe the publisher's intent, summary is one line, description is prose.
_KEYWORD_WEIGHTS: Final[tuple[tuple[str, int], ...]] = (
    ("name", 4),
    ("tags", 3),
    ("sub_categories", 3),
    ("summary", 2),
    ("localized", 2),
    ("description", 1),
)

#: Free-text token separators.  ``-`` is deliberately absent: canonical codes
#: and hyphenated tags (``paid-media``) carry meaning across it.  A match on the
#: whole value is tried before this split, so an exact alias never tokenizes.
_TOKEN_SEPARATORS: Final = re.compile(r"[\s#|/,;、，；。:：()（）\[\]【】+]+")

_OTHER_KEY: Final = OTHER_CODE.casefold()

#: Values that used to mean "no category".  They are treated as *missing* so a
#: re-index classifies the row instead of resurrecting the removed bucket; a
#: filter for the legacy code therefore matches nothing.
_LEGACY_EMPTY_KEYS: Final[frozenset[str]] = frozenset(
    {"90-uncategorized", "uncategorized", "uncategorised"}
)


def _canonical_table(codes: tuple[str, ...]) -> dict[str, str]:
    """Case-folded code -> canonical code, plus the one catch-all bucket."""
    table = {code.casefold(): code for code in codes}
    table[_OTHER_KEY] = OTHER_CODE
    return table


_CANONICAL_BY_KIND: Final[dict[str, dict[str, str]]] = {
    "expert": _canonical_table(EXPERT_CATEGORY_CODES),
    "team": _canonical_table(EXPERT_CATEGORY_CODES),
    "skill": _canonical_table(SKILL_CATEGORY_CODES),
    # The union scope (``kind=""``, and kinds without a category axis such as
    # ``plugin``) accepts any canonical code as itself; codes are unique across
    # the two axes.
    "": _canonical_table(EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES),
}


def canonical_codes(kind: str) -> tuple[str, ...]:
    """Return the canonical codes the ``kind`` axis offers.

    ``expert``/``team`` answer with the product taxonomy, ``skill`` with
    SkillHub's official 13 categories; the union scope and kinds without a
    category axis answer with both.  The catch-all bucket is always available
    but returned separately by :data:`OTHER_CODE`.
    """
    key = _kind_key(kind)
    if key in CATEGORY_CODES_BY_KIND:
        return CATEGORY_CODES_BY_KIND[key]
    return EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES


def category_order(kind: str) -> tuple[str, ...]:
    """Canonical facet order for ``kind``, catch-all bucket last.

    The skill axis keeps SkillHub's official order; the expert axis keeps its
    numeric product order.  The union scope lists experts then skills.  The
    GUI renders buckets in exactly this sequence.
    """
    key = _kind_key(kind)
    if key == "skill":
        return SKILL_CATEGORY_CODES + (OTHER_CODE,)
    if key in ("expert", "team"):
        return EXPERT_CATEGORY_CODES + (OTHER_CODE,)
    return EXPERT_CATEGORY_CODES + SKILL_CATEGORY_CODES + (OTHER_CODE,)


def resolve_category(kind: str, raw: object) -> str | None:
    """Fold one raw value, or return ``None`` when it is unrecognised free text.

    :func:`normalize_category` turns that ``None`` into :data:`OTHER_CODE` so
    the facet stays a total partition of the kind scope.  The ``category``
    filter asks this function first, so a mistyped key is an empty match
    instead of a hit on the catch-all bucket, while canonical codes, known
    aliases and resolvable free text still select their bucket.

    A missing/empty value and the retired ``90-Uncategorized`` spelling return
    ``None`` as well: a row has to be classified from its text by
    :func:`resolve_skill_category`, never parked in a removed bucket.
    """

    if raw is None:
        return None
    if not isinstance(raw, str):
        return None
    value = " ".join(raw.split()).casefold()
    if not value or value in _LEGACY_EMPTY_KEYS:
        return None
    scope = _kind_key(kind)
    resolved = _resolve(scope, value)
    if resolved is not None:
        return resolved
    token_buckets = {
        bucket
        for token in _TOKEN_SEPARATORS.split(value)
        if token and (bucket := _resolve(scope, token)) is not None
    }
    return token_buckets.pop() if len(token_buckets) == 1 else None


def normalize_category(kind: str, raw: object) -> str:
    """Fold one raw ``extra.category`` value into a canonical code for ``kind``.

    ``raw`` is the catalog value as stored: ``None``/missing, an empty string or
    the retired ``90-Uncategorized`` becomes :data:`OTHER_CODE`; a canonical
    code (any casing) stays itself; a known alias resolves to its bucket
    (including the legacy ``S1-…S5-`` codes); anything else non-empty becomes
    :data:`OTHER_CODE`.  Free text is additionally split on separators and
    accepted only when every recognised token agrees on one bucket, so
    ``"writing # 分类之一"`` resolves while a genuine mixed tag does not.

    Sources with text at hand should call :func:`resolve_skill_category` so a
    missing category is keyword-classified before it reaches this catch-all.
    """

    bucket = resolve_category(kind, raw)
    return OTHER_CODE if bucket is None else bucket


def classify_skill(
    *,
    name: object = "",
    summary: object = "",
    description: object = "",
    tags: object = None,
    sub_categories: object = None,
    localized: object = "",
) -> str:
    """Deterministically map skill text onto one of the official 13 buckets.

    Every field is folded to lowercase whitespace-collapsed text and matched
    against :data:`SKILL_KEYWORDS`: ASCII keywords at word boundaries, Chinese
    keywords as substrings.  A hit scores by field (name 4, tags 3,
    subCategories 3, summary 2, localized translations 2, description 1); the
    highest total wins and a tie keeps the earlier official category.  No hit
    at all returns :data:`OTHER_CODE` — the only remaining catch-all.
    """

    fields: dict[str, str] = {
        "name": _fold(name),
        "summary": _fold(summary),
        "localized": _fold(localized),
        "description": _fold(description),
        "tags": " ".join(_text_items(tags)),
        "sub_categories": " ".join(_text_items(sub_categories)),
    }
    best_code = OTHER_CODE
    best_score = 0
    for code in SKILL_CATEGORY_CODES:
        keywords = SKILL_KEYWORDS.get(code, ())
        score = 0
        for field_name, weight in _KEYWORD_WEIGHTS:
            text = fields.get(field_name, "")
            if not text:
                continue
            for keyword in keywords:
                if _keyword_hit(text, keyword):
                    score += weight
        # Strictly greater keeps the official order on ties.
        if score > best_score:
            best_code, best_score = code, score
    return best_code


def resolve_skill_category(
    *,
    category: object = "",
    name: object = "",
    summary: object = "",
    description: object = "",
    tags: object = None,
    sub_categories: object = None,
    localized: object = "",
) -> str:
    """Source-facing skill category resolution: taxonomy first, classifier next.

    A canonical code or known alias (including legacy ``S1-…S5-`` values) wins
    outright.  A missing/unrecognised value falls through to
    :func:`classify_skill` over name/summary/description/tags/subCategories and
    any localized translations, so SkillHub rows without a category land in an
    official bucket whenever their text says enough; the classifier returns
    :data:`OTHER_CODE` otherwise.
    """

    resolved = resolve_category("skill", category)
    if resolved is not None:
        return resolved
    return classify_skill(
        name=name,
        summary=summary,
        description=description,
        tags=tags,
        sub_categories=sub_categories,
        localized=localized,
    )


def _keyword_hit(text: str, keyword: str) -> bool:
    """Word-boundary match for ASCII keywords, substring for CJK.

    A long ASCII keyword also matches when only digits separate it from the
    rest of the token (``808skillcheck`` names the ``skillcheck`` skill), so
    numbered skill ids classify without per-slug exceptions.
    """

    folded = keyword.casefold()
    if not folded:
        return False
    if folded.isascii():
        if (
            re.search(
                r"(?<![a-z0-9])" + re.escape(folded) + r"(?![a-z0-9])",
                text,
            )
            is not None
        ):
            return True
        if len(folded) < 6:
            return False
        return (
            re.search(
                r"(?<![a-z])" + re.escape(folded) + r"(?![a-z])",
                text,
            )
            is not None
        )
    return folded in text


def _fold(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split()).casefold()


def _text_items(value: object) -> list[str]:
    values = value if isinstance(value, (list, tuple)) else []
    out: list[str] = []
    for item in values:
        text = _fold(item)
        if text:
            out.append(text)
    return out


def _kind_key(kind: str) -> str:
    """Map a listing kind onto a taxonomy scope (``""`` is the union scope)."""
    key = (kind or "").strip().casefold()
    return key if key in CATEGORY_CODES_BY_KIND else ""


def _resolve(scope: str, value: str) -> str | None:
    """Resolve one folded value against the scope's codes, then its aliases."""
    canonical = _CANONICAL_BY_KIND[scope].get(value)
    if canonical is not None:
        return canonical
    if scope:
        return _ALIASES_BY_KIND[scope].get(value)
    # Union scope: an alias resolves only when the axes agree on the bucket, so
    # a shared English word ("design", "content") never silently picks a side.
    buckets = {
        table[value] for table in _ALIASES_BY_KIND.values() if value in table
    }
    return buckets.pop() if len(buckets) == 1 else None


__all__ = [
    "CATEGORY_CODES_BY_KIND",
    "EXPERT_CATEGORY_CODES",
    "OFFICIAL_SKILL_CATEGORY_CODES",
    "OFFICIAL_SKILL_CATEGORY_ORDER",
    "OTHER_CODE",
    "SKILL_CATEGORY_CODES",
    "SKILL_KEYWORDS",
    "canonical_codes",
    "category_order",
    "classify_skill",
    "normalize_category",
    "resolve_category",
    "resolve_skill_category",
]
