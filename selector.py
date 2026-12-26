"""自动选择工具。

两套机制，按可靠性从高到低：
  1. **规则匹配（当前生效）**：用关键词与句式判断用户意图。确定性强、零额外模型调用、
     不消耗额度，是默认路径。
  2. **模型选择（阶段 4 启用）**：用 LangChain 的 bind_tools 让模型从工具描述中自行判断。
     实测发现 tju-llm 在 auto 模式下有漂移（会跳过工具、乱选），所以只有当规则
     无法判断时才交给模型，并且模型的选择结果会被限制在候选集内。

设计原则：检索始终由主干执行，工具只决定「怎么组织回答」，选错工具的后果是
「答得不合口味」而不是「出处造假」，因此可以接受少量误判并保留手动指定兜底。
"""

import os
import re

from tools import Tool

# 每个工具的触发规则：(正则, 权重)。命中即累加权重，得分最高的工具胜出。
_RULES: dict[str, list[tuple[str, float]]] = {
    "quiz_grade": [
        (r"判题|批改|判分|评改|打分|评分|改一下我的答案|帮我看我的答[案纸]|对不对|是否正确", 3.0),
        (r"学生答案|我的答案|我写的|答案如下|作答如下", 2.0),
        (r"题目[:：].{0,200}答案|答案[:：].{0,200}错在哪", 2.0),
    ],
    "quiz_generate": [
        (r"出\s*[一几两三四五六七八九十\d]*\s*(道|题|套)|出一道|出题|生成.{0,4}题|命题|布置作业|来.{0,3}练习|小测题", 3.0),
        (r"考考我|给我.{0,4}题|练习题|测试题|复习题|卷子|试题", 2.0),
        (r"出.{0,10}(题|卷)", 2.5),
    ],
    "quiz_help": [
        (r"怎么解|如何解|解题思路|思路是|帮我讲|讲解|分析.{0,6}这[道题段]", 2.5),
        (r"值是多少|是多少|哪里错|错在哪|为什么错|报什么错|输出是什么|结果是什么|该怎么写|怎么写才", 2.5),
        (r"这[道题段]|下面这[道题段]|题目[:：]", 1.5),
        (r"为什么.{0,20}[?？]$", 1.0),
        (r"越界|溢出|崩溃|段错误|死循环|未定义|行为是|什么结果|结果是什么", 2.0),
        # 带代码特征的问法（分号 + 赋值/调用）多半是在问代码行为
        (r"[;{}]\s*\w+\s*\(|=\s*\w+.*;", 1.5),
    ],
    "qa_answer": [
        (r"区别|不同|是什么|含义|原理|作用|怎么用|如何使用|为什么要|讲讲|介绍|解释", 2.0),
        (r"怎么写|如何写|写法|怎么实现|如何实现|什么是|啥意思", 2.0),
        (r"[?？]$", 1.0),
    ],
}

# 闲聊类问题：既不是课程问题也不是教学任务，直接走课程问答即可（讲义外补充）
_GENERIC = re.compile(r"^(你好|您好|hi|hello|在吗|谢谢|好的|明白了|嗯)+[。!！?？~]*$", re.I)


def rule_select(question: str, tools: list[Tool]) -> Tool | None:
    """用关键词规则选出最合适的工具；无法判断时返回 None。"""
    if not question:
        return None
    text = question.strip()

    scores: dict[str, float] = {}
    for name, rules in _RULES.items():
        total = 0.0
        for pattern, weight in rules:
            if re.search(pattern, text, re.I):
                total += weight
        if total > 0:
            scores[name] = total

    if not scores:
        return None

    best = max(scores.items(), key=lambda kv: kv[1])
    # 领先优势过小说明意图不明确，交给模型判断
    ordered = sorted(scores.values(), reverse=True)
    if len(ordered) > 1 and ordered[0] - ordered[1] < 0.8:
        return None
    return next((t for t in tools if t.name == best[0] and t.enabled), None)


def model_select(question: str, tools: list[Tool]) -> tuple[Tool | None, str]:
    """让模型从工具描述中自行选择（仅在规则无法判断时兜底使用）。

    实测记录（tests/eval_selector.py，25 条测试集）：
      - 纯规则匹配：100% 准确
      - 纯模型选择：76% ~ 88% 准确，且模型有时会不调用任何工具
    因此模型选择只作为兜底，不作为默认路径。

    返回 (工具, 说明)。选择失败或模型没调用工具时返回 (None, 原因)。
    """
    if not tools:
        return None, "没有可用工具"
    try:
        from langchain_core.messages import HumanMessage, SystemMessage
        from langchain_openai import ChatOpenAI

        from app import get_llm

        llm = get_llm()
        catalog = "\n".join(f"- {t.name}：{t.description}" for t in tools if t.enabled)
        bound = llm.bind_tools(
            [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": {
                            "type": "object",
                            "properties": {"question": {"type": "string"}},
                            "required": ["question"],
                        },
                    },
                }
                for t in tools
                if t.enabled
            ]
        )
        reply = bound.invoke(
            [
                SystemMessage(
                    content=(
                        "你是一个工具路由器。你的唯一任务是：从下面工具中选出最合适的一个并调用它，"
                        "不要直接回答用户问题，也不要输出任何文字。\n"
                        "可用工具：\n" + catalog
                    )
                ),
                HumanMessage(content=question),
            ]
        )
        calls = getattr(reply, "tool_calls", None) or []
        if not calls:
            return None, "模型未选择任何工具"
        picked = calls[0].get("name")
        tool = next((t for t in tools if t.name == picked and t.enabled), None)
        if tool is None:
            return None, f"模型选择了不可用的工具：{picked}"
        return tool, "由模型自动选择"
    except Exception as exc:
        return None, f"模型选择失败（{type(exc).__name__}）"


def select_tool(question: str, tools: list[Tool]) -> tuple[Tool | None, str]:
    """自动选择工具的入口：先规则，规则不确定时交给模型。"""
    enabled = [t for t in tools if t.enabled]
    if not enabled:
        return None, "没有启用任何工具"

    use_model = os.getenv("TOOL_SELECT_USE_MODEL", "1").strip() != "0"
    tool = rule_select(question, enabled)
    if tool is not None:
        # 规则只认识 4 个内置工具。如果用户启用了自定义工具，而规则恰好把问题
        # 归到最通用的「课程问答」，再让模型在完整工具集上复核一次：
        # 只有模型明确选中自定义工具时才覆盖，避免模型误判把内置意图改坏。
        custom_tools = [t for t in enabled if t.source == "用户自定义"]
        if use_model and tool.name == "qa_answer" and custom_tools:
            picked, note = model_select(question, enabled)
            if picked is not None and picked.source == "用户自定义":
                return picked, "已启用自定义工具，由模型在完整工具集中复核：" + (note or "")
        return tool, "按请求特征自动匹配"

    # 规则无法判断时，才动用模型（会额外消耗一次调用）
    if use_model:
        picked, note = model_select(question, enabled)
        if picked is not None:
            return picked, note

    # 模型也没选出来 -> 退回最通用的课程问答
    fallback = next((t for t in enabled if t.name == "qa_answer"), enabled[0])
    return fallback, "未能明确判断意图，默认使用课程问答"
