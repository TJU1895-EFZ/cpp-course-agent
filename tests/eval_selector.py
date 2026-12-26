"""自动选择工具的准确率评测（阶段 4）。

用法（项目根目录执行）：
    .venv\\Scripts\\python.exe tests\\eval_selector.py

对比两种机制在同一测试集上的表现：
  - 规则匹配（selector.rule_select）：零模型调用、确定性强
  - 模型选择（selector.model_select）：用 LangChain bind_tools 让模型从描述中判断

输出准确率与误判明细，用于迭代工具描述与规则。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import selector  # noqa: E402
from tools import tool_catalog  # noqa: E402

# (问题, 期望工具)
CASES = [
    ("指针和引用的区别", "qa_answer"),
    ("讲讲拷贝构造", "qa_answer"),
    ("virtual 析构函数有什么作用", "qa_answer"),
    ("unique_ptr 和 shared_ptr 有什么区别", "qa_answer"),
    ("vector 和数组有什么区别", "qa_answer"),
    ("什么是 RAII", "qa_answer"),
    ("模板的特化是什么意思", "qa_answer"),
    ("异常处理怎么用 try catch", "qa_answer"),
    ("operator<< 运算符重载怎么写", "qa_answer"),
    ("stringstream 怎么用", "qa_answer"),
    ("量子纠缠与黑洞熵的关系是什么", "qa_answer"),
    ("围绕继承与多态出一道问答或判断题", "quiz_generate"),
    ("出一道关于拷贝构造的题", "quiz_generate"),
    ("出 3 道关于智能指针的选择题", "quiz_generate"),
    ("给我来几道 STL 容器的小测题", "quiz_generate"),
    ("帮我出一份期末复习题", "quiz_generate"),
    ("题目：指针和引用的三点主要区别是什么？学生答案：指针可以为空，引用不能为空，其他一样。请判题。", "quiz_grade"),
    ("这是我的答案，你帮我批改一下：int a = 1; int b = a; 这是深拷贝还是浅拷贝？", "quiz_grade"),
    ("学生答案：引用不能为空。请打分并指出遗漏", "quiz_grade"),
    ("判题：下面这段代码有什么问题？", "quiz_grade"),
    ("int& r = a; r = b; 之后 a 的值是多少？为什么？", "quiz_help"),
    ("为什么这段代码会段错误", "quiz_help"),
    ("这道题怎么解：vector<int> v; v[3] = 1;", "quiz_help"),
    ("帮我分析下面这段代码的行为 for (int i=0;i<v.size();i++) v.push_back(i);", "quiz_help"),
    ("这个循环为什么越界了", "quiz_help"),
]


def run(method: str) -> tuple[int, int, list[tuple[str, str, str]]]:
    catalog = tool_catalog()
    ok = 0
    misses = []
    for question, expect in CASES:
        if method == "rule":
            tool = selector.rule_select(question, catalog)
        else:
            tool, _ = selector.model_select(question, catalog)
        got = tool.name if tool else "(无)"
        if got == expect:
            ok += 1
        else:
            misses.append((question, expect, got))
    return ok, len(CASES), misses


def main() -> int:
    print(f"测试集：{len(CASES)} 条\n")

    for method in ("rule", "model"):
        ok, total, misses = run(method)
        print(f"— {method} 选择：{ok}/{total} 准确（{ok / total * 100:.1f}%）")
        for question, expect, got in misses:
            print(f"    误判：{question[:34]:36s} 期望 {expect}，实际 {got}")
        print()

    # 组合机制（规则优先，规则不确定时交给模型）
    catalog = tool_catalog()
    ok = 0
    misses = []
    for question, expect in CASES:
        tool, note = selector.select_tool(question, catalog)
        got = tool.name if tool else "(无)"
        if got == expect:
            ok += 1
        else:
            misses.append((question, expect, got, note))
    print(f"— 组合机制（规则 + 模型兜底）：{ok}/{len(CASES)} 准确（{ok / len(CASES) * 100:.1f}%）")
    for question, expect, got, note in misses:
        print(f"    误判：{question[:34]:36s} 期望 {expect}，实际 {got}（{note}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
