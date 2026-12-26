"""用户工具的子进程执行器（由 usertools.py 调用，使用者不需要直接接触）。

作用：在一个隔离子进程里运行使用者自己写的工具文件，并把它的输出取回来。

两种支持的写法：
  1. 脚本式：文件里直接 print 结果，或在 __main__ 里输出。
  2. @tool 函数式：文件里用 @tool 装饰一个函数，本执行器会自动找到并调用它。

子进程收到的输入（标准输入）：{"question": "...", "context": "..."}
子进程返回的结果（标准输出）：一段文本，作为补充材料进入助手的回答上下文。
"""

import contextlib
import io
import json
import runpy
import sys
from pathlib import Path


def _find_tool(globals_dict: dict):
    """在模块全局里找出用 @tool 装饰的函数（LangChain 的 StructuredTool）。"""
    for value in globals_dict.values():
        if getattr(value, "__class__", None).__name__ == "StructuredTool":
            return value
    return None


def _call_tool(tool, question: str, context: str) -> str:
    """按工具声明的参数名调用它，兼容只有 question 或带 context 的情况。"""
    schema = getattr(tool, "args_schema", None)
    fields = list(getattr(schema, "model_fields", {}) or {}) if schema is not None else []
    if not fields:
        fields = list(getattr(tool, "args", {}) or {})

    for payload in (
        {"question": question, "context": context},
        {"question": question},
        {"keyword": question},
        question,
    ):
        if isinstance(payload, str):
            try:
                return str(tool.invoke(payload))
            except Exception:
                continue
        if fields and not set(payload) & set(fields):
            continue
        try:
            return str(tool.invoke(payload))
        except Exception:
            continue

    # 最后尝试只传 question（模型可能声明了别的参数名）
    try:
        return str(tool.invoke({"question": question}))
    except Exception as exc:
        raise RuntimeError(f"调用用户工具失败：{exc}")


def main() -> None:
    # 先把标准输入读完并复原：runpy 会重绑定 sys.stdin，工具脚本需要自己读到同样的内容
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError:
        payload = {}
    question = str(payload.get("question", ""))
    context = str(payload.get("context", ""))

    # 复原 stdin，让被执行的脚本也能读到原始输入
    sys.stdin = io.StringIO(raw)

    target = Path(sys.argv[1]).resolve()
    buffer = io.StringIO()
    globals_dict = {}
    try:
        # 以 __main__ 运行，脚本式写法（print / if __name__ == "__main__"）能生效
        with contextlib.redirect_stdout(buffer):
            globals_dict = runpy.run_path(str(target), run_name="__main__")
    except SystemExit:
        pass
    except Exception as exc:
        sys.stderr.write(f"{type(exc).__name__}: {exc}")
        raise SystemExit(1)

    tool = _find_tool(globals_dict)
    if tool is not None:
        try:
            result = _call_tool(tool, question, context)
        except RuntimeError as exc:
            sys.stderr.write(str(exc))
            raise SystemExit(1)
        sys.stdout.write(result)
        return

    # 没有 @tool 函数 -> 采用脚本式输出
    sys.stdout.write(buffer.getvalue())


if __name__ == "__main__":
    main()
