# ADR 0009 · 代码注释去黑话：只留技术事实 + 仓内 spec/ADR 引用

状态：accepted　日期：2026-11-21
关联：handoff/COGNITIVE-AUDIT.md DOC-2（P0）/F2（P1）· specs/decisions/task-finding-map.md · SPEC-000 §1（PR 可行性优先）

## 背景

市场代码注释引用大量内部协作黑话：任务号（t8/t13/t17…）、finding 号（F1–F10、F-A/F-B/F-G）、守卫号（guard 1/2/3）、GUI 裁决号（U3/U5）、agent 角色名（captain/codex）、用户会话消息号（user m03754）。三个结构性问题：

1. **定义不在本仓**：tN/FN 的定义在兄弟构建仓的任务台账 Execution Log 与会话历史里，本仓 grep 不到。外部贡献者与上游 reviewer 无法解析这些引用。
2. **同号异义**：三轮构建（v1 规格+CLI/RPC、v2 GUI+loader、v3 专家/团队激活）各自独立编号——v1-t13 是源适配器、v2-t13 是 home 统一、v3-t13 是终审；F 号同样冲突（v2-F6=home 三解析口，v3-F6=CLI 离线激活），v3-F9 还在同一轮内复用两次（终审提交链卫生→复验团队徽标持久化）。即便拿到台账，也须先猜轮次。
3. **审计定性**：认知成本审计 DOC-2（P0，注释系统性泄漏内部 ref）与前端 F2（P1，跨仓黑话）。「每个函数都有 spec 引用」造成好懂的假象，实则须先脑补裁决史才能读懂*为什么*。

## 选项

- A. 维持现状：注释保留内部编号，读者自行跨仓找台账。
- B. 内部 ref 移出代码：注释只陈述技术事实 + 仓内可 grep 引用；编号与裁决史移入 commit message 与本 ADR 配套映射表（specs/decisions/task-finding-map.md）。
- C. 每处注释内联完整定义：自包含但膨胀，且定义多处漂移。

## 决定

**B**。规则：

1. 代码注释（含 docstring、测试注释）只陈述技术事实——行为、不变量、边界条件、为什么——并只引用仓内可 grep 的锚点：SPEC-00X §n、ADR nnnn、handoff/ 文档、file:symbol。
2. 禁止在代码注释出现：任何轮次的 tN/FN、F-A/F-B/F-G、guardN、U1–U5、captain/codex 等 agent 角色名、user-mNNNNN 会话消息号。
3. 历史溯源改由两个载体承接：① commit message（可引 tN/FN 与台账锚点；本仓提交信息已有此惯例，如 `feat(webui): market panel … (t4)`）；② specs/decisions/task-finding-map.md（编号→一句话定义 + 轮次归属 + 现存引用清单，单一定义点）。
4. 改写时保留技术理由本身：例如 F9 持久化注释背后的事实——「团队名册只存在于安装激活块、slim search 行不含 members，刷新后必须靠持久化恢复」——留在注释里，只去掉编号。编号不是理由。
5. 例外：spec/ADR/审计/交接文档本身可以把这些编号作为被定义术语使用（本 ADR 与映射表即定义点）；`t3:requires-download` 一类 risk token 是 SPEC-005 威胁表派生的数据标识符，不是协作黑话，不受影响。
6. 执行：存量违规注释在认知成本削减轮 1（DOC-2）改写。基线 = 2026-11-21 grep：后端 src/opensquilla/market/ 27 处 + gateway/rpc_market.py 3 处，前端 market 相关 38 处（含 1 处 risk-token 误报）；逐条轮次归属见映射表 §8。新代码评审时按本 ADR 把关。

## 后果

- 正面：注释自包含，上游 review 零外部依赖；编号有单一定义点，同号异义被显式归档；注释密度下降、信息密度上升。
- 负面/风险：失去从注释直达裁决史的跳转——由 commit message + 映射表补偿；改写可能丢失技术理由（规则 4 防范），复核须逐条对照映射表 §8 验收。
- 复扫命令（改写后预期零命中；risk token 误报人工甄别排除）：

```bash
grep -rnE '\bt[0-9]{1,2}\b|\bF[0-9]{1,2}\b|F-[A-Z]|\bguard[0-9]\b|\bU[1-5]\b|captain|codex|\bm0[0-9]{4,5}\b' \
  src/opensquilla/market src/opensquilla/gateway/rpc_market.py \
  opensquilla-webui/src/composables/market opensquilla-webui/src/views/market \
  opensquilla-webui/src/components/market opensquilla-webui/src/types/market.ts
```
