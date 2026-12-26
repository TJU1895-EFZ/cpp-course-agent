"""工具契约与内置工具库。

设计要点（对应改造计划阶段 2）：
  1. **检索在主干上做**：BM25 检索由 app.py 在调用任何工具之前统一执行，
     工具只接收已经拼好的检索材料（context）与来源列表（sources），不各自检索。
  2. **工具只负责"组织回答"**：每个工具持有自己的提示词模板，把「材料 + 问题」
     组织成一条 prompt，调用模型，再把答案与来源一起返回。
  3. **统一契约**：内置工具和用户自定义工具共用同一个 Tool 接口，
     所以自动选择与手动指定可以用同一套逻辑处理。

工具接口（三个属性 + 一个执行方法）：
    name        唯一标识，英文小写下划线
    label       界面显示名（中文）
    description 给模型看的用途说明，直接决定自动选择准不准
    run(question, context, sources) -> dict
        返回 {"answer": str, "sources": list[dict]}
"""

from dataclasses import dataclass, field
from typing import Callable

import prompts as P


@dataclass
class Tool:
    """一个工具的完整定义。"""

    name: str
    label: str
    description: str
    runner: Callable[[str, str, list[dict]], dict]
    source: str = "内置"  # 「内置」或「用户自定义」
    examples: list[str] = field(default_factory=list)
    enabled: bool = True
    warnings: list[str] = field(default_factory=list)


def _run_with_prompt(system_prompt: str, user_prompt: str, sources: list[dict]) -> dict:
    """用给定提示词调模型，返回答案与来源。

    延迟导入 app，避免循环依赖（app 依赖 tools，tools 依赖 app 的模型客户端）。
    """
    from app import invoke_model

    answer = invoke_model(system_prompt, user_prompt)
    return {"answer": answer, "sources": sources}


# ---------------------------------------------------------------------------
# 4 个内置工具：分别对应原来的 4 种模式
# ---------------------------------------------------------------------------

def _run_qa(question: str, context: str, sources: list[dict]) -> dict:
    """课程问答：检索片段 + 问题 -> RAG 模板 -> 答案。"""
    user_prompt = P.render_rag_prompt(context, question)
    return _run_with_prompt(P.ACTIVE_SYSTEM_PROMPT, user_prompt, sources)


def _run_quiz_generate(question: str, context: str, sources: list[dict]) -> dict:
    """小测出题。"""
    user_prompt = P.render_quiz_prompt("generate", context, question)
    return _run_with_prompt(P.ACTIVE_SYSTEM_PROMPT, user_prompt, sources)


def _run_quiz_grade(question: str, context: str, sources: list[dict]) -> dict:
    """小测判题。"""
    user_prompt = P.render_quiz_prompt("grade", context, question)
    return _run_with_prompt(P.ACTIVE_SYSTEM_PROMPT, user_prompt, sources)


def _run_quiz_help(question: str, context: str, sources: list[dict]) -> dict:
    """小测答疑。"""
    user_prompt = P.render_quiz_prompt("help", context, question)
    return _run_with_prompt(P.ACTIVE_SYSTEM_PROMPT, user_prompt, sources)


BUILTIN_TOOLS: list[Tool] = [
    Tool(
        name="qa_answer",
        label="课程问答",
        description=(
            "解答 C++ 课程概念、原理、区别、用法等问题。"
            "当用户在问某个知识点是什么、有什么区别、为什么这样、怎么用时使用。"
            "不要用它出题、判题或讲题。"
        ),
        runner=_run_qa,
        examples=["指针和引用的区别", "讲讲拷贝构造", "vector 和数组有什么区别"],
    ),
    Tool(
        name="quiz_generate",
        label="小测出题",
        description=(
            "根据 C++ 课程知识出一道小测题，并给出参考答案要点。"
            "当用户要求出题、出一道题、生成练习题、布置作业时使用。"
            "不要用它直接解答已有题目。"
        ),
        runner=_run_quiz_generate,
        examples=["围绕指针与引用出一道题", "出 3 道关于拷贝构造的选择题"],
    ),
    Tool(
        name="quiz_grade",
        label="小测判题",
        description=(
            "评判学生已经写好的 C++ 作业答案是否正确，指出命中要点与遗漏。"
            "当用户给出了题目并同时给出学生答案、要求批改、判分、纠错时使用。"
            "如果用户只是问怎么解而没给答案，应使用小测答疑而不是本工具。"
        ),
        runner=_run_quiz_grade,
        examples=[
            "题目：指针和引用的三点主要区别是什么？学生答案：指针可以为空，引用不能为空，其他一样。请判题。",
        ],
    ),
    Tool(
        name="quiz_help",
        label="小测答疑",
        description=(
            "讲解一道给定的 C++ 题目的解题思路与易错点，不代替学生写完整答案。"
            "当用户贴出一道题或一段代码并问为什么、怎么解、思路是什么时使用。"
            "如果用户明确要求批改已有答案，应使用小测判题。"
        ),
        runner=_run_quiz_help,
        examples=["int& r = a; r = b; 之后 a 的值是多少？为什么？"],
    ),
]

# 旧 mode 参数 -> 工具名 的映射，保证阶段 2 期间前端不用改也能工作
LEGACY_MODE_TO_TOOL = {
    "chat": "qa_answer",
    "quiz_generate": "quiz_generate",
    "quiz_grade": "quiz_grade",
    "quiz_help": "quiz_help",
}


def get_builtin(name: str) -> Tool | None:
    """按名字取内置工具。"""
    for tool in BUILTIN_TOOLS:
        if tool.name == name:
            return tool
    return None


def tool_catalog(extra: list[Tool] | None = None) -> list[Tool]:
    """返回完整工具清单（内置 + 用户自定义）。"""
    tools = list(BUILTIN_TOOLS)
    for tool in extra or []:
        if not any(t.name == tool.name for t in tools):
            tools.append(tool)
    return tools
