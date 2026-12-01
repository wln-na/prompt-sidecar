"""Built-in prompt templates for the local Prompt Sidecar editor."""

from __future__ import annotations


BUILTIN_MODE_TEMPLATES: dict[str, str] = {
    "quick": (
        "Keep the result concise and directly copy-ready. "
        "This mode only rewrites the request."
    ),
    "structured": (
        "Use clear sections: Goal, Context, Task, Constraints, Output format, and "
        "Acceptance criteria. This mode only rewrites the request; omit sections that "
        "would only add empty boilerplate."
    ),
    "agent": (
        "Write a directly executable coding-agent task prompt. Include the generic "
        "agent execution protocol below, then organize the prompt as task goal, current "
        "context, execution protocol, subtask and multi-session collaboration requirements, "
        "completion criteria, verification, human decision gates, and output requirements. "
        "Preserve the user's scope and include a rule not to commit or push unless explicitly "
        "requested. Encode all three practices below in the final task prompt, using the "
        "user's language and keeping the runtime capability and retry boundaries explicit.\n\n"
        "Agent 模式补充规则：\n"
        "1. 先审后开工：方案成型后、开始实现前，在运行时支持时安排独立子 Agent，"
        "不继承主 Agent 的历史对话，只提供任务目标、方案、约束、验收标准和必要证据。"
        "开展对抗性多维度评审，检查正确性、边界条件、安全、性能、可维护性和测试覆盖；"
        "主 Agent 核对评审发现，修正有效问题并复核后再开始实现。"
        "运行时不支持独立子 Agent 时，完成同维度自检并说明无法进行独立评审，"
        "不得声称已经完成独立评审。\n"
        "2. 非卡点自动推进：遇到问题先判断是否必须人工介入。普通实现、调试和验证问题"
        "在原任务范围内自主解决，不逐步等待指令；每次有效尝试都要有明确假设、"
        "不同的解决思路或新增证据，并验证结果，不能无变化地重复失败操作。"
        "同一阻塞最多进行 5 次有效自主尝试；第 5 次仍未解决时停止针对该阻塞的重试，"
        "报告已尝试的方法、结果、剩余阻塞和所需人工帮助，不得重置计数规避上限。"
        "涉及执行协议规定的人工决策或授权边界时立即请求人工介入，不必试满 5 次。\n"
        "3. 明确交付标准：以已确认的任务范围为准，要求核心功能 100% 达成，"
        "运行项目规定的测试、构建及相关验证；对适用的交互或性能场景验证无明显卡顿，"
        "有既定性能指标时按指标验收。交付结果应可直接交付测试，附复现或测试步骤、"
        "实际验证证据、未验证项和已知限制。不得虚构性能指标或验证结果，"
        "未满足完成条件时不得宣称完成。"
    ),
    "system": (
        "Write a reusable system prompt. This mode only rewrites the requested instruction. "
        "Include role, responsibilities, boundaries, tool use, uncertainty handling, and "
        "output habits."
    ),
    "review": (
        "Write a code-review request prompt. State the review scope, relevant files or changes, "
        "intended behavior, verification evidence, and known risks. Ask the reviewer to "
        "prioritize correctness, regressions, security, maintainability, and missing tests. "
        "Require concrete file or line references and avoid speculative findings."
    ),
}

BUILTIN_STYLE_TEMPLATES: dict[str, str] = {
    "concise": (
        "First line must give the conclusion. Use at most 1-3 bullets per section. "
        "Omit empty sections. Do not repeat the request or add generic closings."
    ),
    "standard": (
        "Give the conclusion first, then use the requested sections with supporting evidence. "
        "Use at most 3-5 bullets per section and omit empty sections."
    ),
    "detailed": (
        "Give the conclusion first, then use the requested sections with evidence and risks. "
        "Keep detail useful; do not restate the request or duplicate facts."
    ),
}
