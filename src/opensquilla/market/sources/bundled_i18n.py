"""Self-translated zh summaries for the bundled skills (SPEC-002 §1, ADR 0005).

The bundled ``SKILL.md`` manifests ship an English ``description`` only, so the
market catalog used to render skills with ``i18n`` absent.  This module carries
the OpenSquilla-maintained Chinese (``zh``) summary overlay keyed by the skill
directory slug; ``BundledSource.discover_result`` merges it into the listing
payload at discovery time so cards and the info drawer localize consistently.

The translations are original work over the permissive-licensed bundled content
(Apache-2.0 / MIT); no third-party copyrighted translation is copied.  Only the
``summary`` is translated -- ``name`` stays the slug so install ids, search and
the artifact reference remain stable.  A leaf module: it imports nothing from
the market package, so it cannot create an import cycle with ``base``.
"""

from __future__ import annotations

#: skill directory slug -> self-translated zh summary of the English description.
BUNDLED_SKILL_ZH_SUMMARIES: dict[str, str] = {
    "browser-use": (
        "通过当前对话专属的浏览器 MCP 工具，在 OpenSquilla 桌面端侧边栏中操作并验证网页。"
        "适用于交互式浏览、表单填写、页面导航与视觉检查。"
    ),
    "deep-research": (
        "具备明确方法论、证据追踪与带引用标注综合的多轮研究。"
        "触发词如“深入研究”“研究报告”“文献综述”“跨来源调查 X”“多轮调查”。"
        "区别于单轮浓缩的 summarize 技能：本技能跨迭代维护状态文件、追踪覆盖度，"
        "并产出逐条引用标注的长篇报告。分三个执行阶段：规划（拆分为子问题）、"
        "迭代（逐轮记录证据）、汇编（综合成报告）。技能本身不抓取网页，"
        "而是通过 OpenSquilla 现有网页工具告知宿主代理执行哪些抓取，并记录返回结果。"
    ),
    "docx": (
        "读取、检查、编辑或创建 Microsoft Word .docx 文档，支持结构化文本提取、"
        "保留样式的编辑、修订记录审阅，以及根据简报生成文档。"
    ),
    "github": (
        "通过 gh CLI 执行 GitHub 操作：issue、PR、CI 运行、代码审查与 API 查询。"
        "适用于查看 PR 状态或 CI、创建/评论 issue、列出/筛选 PR 或 issue、查看运行日志。"
        "不适用于需要手动浏览器流程的复杂 Web UI 交互（可用时改用浏览器工具）、"
        "跨多仓库的批量操作（请用 gh api 脚本），或未配置 gh 认证的情形。"
    ),
    "html-coder": (
        "用于构建网页、表单与交互内容的专业 HTML 开发技能。"
        "适用于创建 HTML 文档、组织网页内容、实现语义化标记、添加表单与媒体、使用 HTML5 API，"
        "或需要 HTML 模板、最佳实践与无障碍指引。支持现代 HTML5 标准与响应式设计模式。"
    ),
    "pdf-toolkit": (
        "结构化的 .pdf 操作：提取文本/表格、合并多个 PDF 的页面、按页码范围拆分 PDF、"
        "填写 PDF 表单字段，以及从 JSON 生成新 PDF。"
        "当用户需要确定性的程序化 PDF 处理时触发，例如从报告提取表格、合并三个 PDF、"
        "提取第 5–12 页、填写税表或据数据构建新 PDF。"
        "本技能是唯一公开的 PDF 入口，使用 pypdf、pdfplumber 与 reportlab。"
    ),
    "pptx": (
        "读取、检查、编辑或创建 PowerPoint .pptx 演示文稿，支持文本提取、保留模板的修改、"
        "幻灯片审阅，以及根据简报生成演示文稿。"
    ),
    "skill-creator": (
        "创建、编辑、改进或审查 AgentSkills。"
        "适用于从零创建新技能，或被要求改进、审阅、审计、整理或清理现有技能或 SKILL.md 文件。"
        "也用于编辑或重构技能目录（将文件移入 references/ 或 scripts/、移除过时内容、"
        "按 AgentSkills 规范校验）。"
        "触发短语如“创建技能”“编写技能”“整理技能”“改进技能”“审阅技能”“清理技能”“审计技能”。"
    ),
    "sub-agent": (
        "通过非交互式后台进程，将独立自足的任务委派给编码助手。"
        "适用于功能开发、代码审查、重构，以及需要大量文件探索的任务。"
    ),
    "visualize": (
        "直接在对话中创建可交互的图表、模拟、可视化与小工具。"
        "当操作可视化内容有助于解释、比较或探索某个问题时使用。"
    ),
    "xlsx": (
        "读取、检查、编辑或创建 Microsoft Excel .xlsx 工作簿，支持结构化数据提取、"
        "感知公式的单元格编辑，以及从行数据生成工作簿。"
    ),
}


def bundled_skill_i18n(slug: str) -> dict[str, dict[str, str]]:
    """The i18n table for one bundled skill slug (empty when untranslated).

    Returns ``{"zh": {"summary": ...}}`` for a known slug, otherwise ``{}`` so
    the listing keeps its English base fields with no i18n map.
    """

    summary = BUNDLED_SKILL_ZH_SUMMARIES.get(slug)
    if not summary:
        return {}
    return {"zh": {"summary": summary}}
