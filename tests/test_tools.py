"""工具库功能测试（阶段 3 / 4 / 5 的接口级验证）。

用法（项目根目录执行）：
    .venv\\Scripts\\python.exe tests\\test_tools.py

需要本地服务已在 127.0.0.1:5000 运行。
覆盖：
  - 工具清单接口
  - 自动 / 手动切换与持久化
  - 手动指定时确实使用该工具
  - 非法工具名被拒绝
  - 用户工具的确认 / 启用 / 禁用 / 删除全流程（含风险确认与哈希校验）
"""

import json
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import settings as settings_store  # noqa: E402
import usertools  # noqa: E402

BASE = "http://127.0.0.1:5000"

failures: list[str] = []
checks = 0

SAMPLE_TOOL = '''"""测试用用户工具：查询自定义术语表。"""

import json
import sys


def main() -> None:
    payload = json.loads(sys.stdin.read() or "{}")
    question = payload.get("question", "")
    print(f"[术语表] 关于「{question}」：这是用户自建术语表里的解释。")


if __name__ == "__main__":
    main()
'''

SAMPLE_TOOL_WITH_TOOL = '''"""测试用用户工具：带 @tool 装饰，供自动选择测试。"""

import json
import sys

from langchain_core.tools import tool


@tool
def lookup_glossary(keyword: str) -> str:
    """查询用户自建的 C++ 术语表。当用户询问自定义缩写或术语解释时使用。"""
    return f"{keyword}：这是用户自建术语表里的解释。"


if __name__ == "__main__":
    print(json.dumps({"ok": True}, ensure_ascii=False))
'''


def check(cond: bool, message: str) -> None:
    global checks
    checks += 1
    if not cond:
        failures.append(message)


def get(path: str) -> tuple[int, dict]:
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def post(path: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def cleanup_user_tools() -> None:
    """只清理测试自己创建的 test_* 文件与相关设置，保留用户真实工具。"""
    prefs = settings_store.get_settings()
    acknowledged = dict(prefs.get("acknowledged_tools", {}))
    enabled = list(prefs.get("enabled_user_tools", []))
    for path in usertools.scan_tool_files():
        if not path.name.startswith("test_"):
            continue
        path.unlink(missing_ok=True)
        acknowledged.pop(path.name, None)
        enabled = [name for name in enabled if name != path.name]
    settings_store.save_settings(acknowledged_tools=acknowledged, enabled_user_tools=enabled)


def test_catalog() -> None:
    print("\n— 工具清单 —")
    status, data = get("/api/tools")
    check(status == 200, "GET /api/tools 状态异常")
    names = [t["name"] for t in data["tools"]]
    for expected in ("qa_answer", "quiz_generate", "quiz_grade", "quiz_help"):
        check(expected in names, f"工具清单缺少 {expected}")
    check(data.get("tool_select_mode") in ("auto", "manual"), "tool_select_mode 取值非法")
    print(f"  PASS  工具清单 {names}，模式 {data.get('tool_select_mode')}")


def test_switch() -> None:
    print("\n— 自动 / 手动切换 —")
    status, data = post("/api/tools/select", {"tool_select_mode": "manual", "selected_tool": "quiz_generate"})
    check(status == 200 and data["tool_select_mode"] == "manual", "切换手动失败")
    check(len(data.get("tools", [])) >= 4, "切换模式的响应未带回工具列表")
    check(any(t.get("name") == "quiz_generate" for t in data.get("tools", [])),
          "切换模式的响应缺少当前选中的工具")
    check(settings_store.get_settings()["tool_select_mode"] == "manual", "手动模式未持久化")

    status, data = get("/api/tools")
    check(data["tool_select_mode"] == "manual", "重启后未读回手动模式")
    check(data["selected_tool"] == "quiz_generate", "重启后未读回选中工具")

    status, data = post("/api/tools/select", {"tool_select_mode": "auto", "selected_tool": ""})
    check(status == 200 and data["tool_select_mode"] == "auto", "切回自动失败")
    check(settings_store.get_settings()["tool_select_mode"] == "auto", "自动模式未持久化")
    print("  PASS  自动/手动切换与持久化正常")


def test_manual_tool_used() -> None:
    print("\n— 手动指定生效 —")
    post("/api/tools/select", {"tool_select_mode": "manual", "selected_tool": "quiz_generate"})
    status, data = post("/api/chat", {"question": "指针和引用的区别"})
    check(status == 200, "手动提问失败")
    check(data.get("tool") == "quiz_generate", f"手动指定未生效，实际 {data.get('tool')}")
    check("小测题" in (data.get("answer") or "")[:120], "手动指定 quiz_generate 但答案不像出题结果")
    post("/api/tools/select", {"tool_select_mode": "auto", "selected_tool": ""})
    print(f"  PASS  手动指定 quiz_generate 生效，答案 {len(data.get('answer', ''))} 字")


def test_invalid_tool() -> None:
    print("\n— 非法工具被拒绝 —")
    status, data = post("/api/chat", {"question": "测试", "tool": "not_exist"})
    check(status == 400, f"非法工具名应返回 400，实际 {status}")
    status, data = post("/api/tools/select", {"tool_select_mode": "manual", "selected_tool": "not_exist"})
    check(status == 400, f"非法工具名应返回 400，实际 {status}")
    print("  PASS  非法工具名均被拒绝")


def test_user_tool_flow() -> None:
    print("\n— 用户工具全流程 —")
    cleanup_user_tools()
    tool_path = settings_store.USER_TOOLS_DIR / "test_glossary.py"
    tool_path.write_text(SAMPLE_TOOL, encoding="utf-8")

    # 1) 未确认时不出现在工具清单的可选集合里
    status, data = get("/api/tools")
    check(not any(t["source"] == "用户自定义" for t in data["tools"]), "未确认的工具不应出现在清单中")

    # 2) 状态接口应显示为未确认
    rows = usertools.tool_status()
    row = next((r for r in rows if r["file"] == "test_glossary.py"), None)
    check(row is not None, "状态接口未列出该工具")
    check(row and not row["acknowledged"], "未确认的工具不应标记为已确认")

    # 3) 未确认时不允许启用
    try:
        usertools.set_tool_enabled("test_glossary.py", True)
        check(False, "未确认的工具不应允许启用")
    except ValueError:
        check(True, "")

    # 4) 确认后记录哈希
    info = usertools.acknowledge("test_glossary.py")
    check(bool(info.get("hash")), "确认未记录哈希")
    rows = usertools.tool_status()
    row = next(r for r in rows if r["file"] == "test_glossary.py")
    check(row["acknowledged"], "确认后状态未更新")

    # 5) 启用
    result = usertools.set_tool_enabled("test_glossary.py", True)
    check(result["enabled"], "启用失败")
    check("test_glossary.py" in settings_store.get_settings()["enabled_user_tools"], "启用状态未持久化")

    # 6) 修改内容后必须重新确认
    time.sleep(0.01)
    tool_path.write_text(SAMPLE_TOOL + "\n# 内容变更\n", encoding="utf-8")
    rows = usertools.tool_status()
    row = next(r for r in rows if r["file"] == "test_glossary.py")
    check(not row["acknowledged"], "内容变更后应要求重新确认")
    loaded = usertools.list_user_tools()
    check(not any(t.name != "broken_test_glossary" for t in loaded), "内容变更后不应加载该工具")

    # 7) 重新确认并再次启用
    usertools.acknowledge("test_glossary.py")
    usertools.set_tool_enabled("test_glossary.py", True)
    rows = usertools.tool_status()
    row = next(r for r in rows if r["file"] == "test_glossary.py")
    check(row["acknowledged"], "重新确认失败")

    # 8) 删除
    usertools.delete_tool("test_glossary.py")
    check(not tool_path.exists(), "删除后文件仍在")
    check("test_glossary.py" not in settings_store.get_settings()["enabled_user_tools"], "删除后启用记录未清理")
    print("  PASS  确认 / 哈希变更 / 启用 / 删除全流程正常")


def test_broken_tool_isolated() -> None:
    print("\n— 坏工具不影响服务 —")
    cleanup_user_tools()
    bad = settings_store.USER_TOOLS_DIR / "test_broken.py"
    bad.write_text("this is not valid python !!!\n", encoding="utf-8")
    usertools.acknowledge("test_broken.py")
    usertools.set_tool_enabled("test_broken.py", True)

    loaded = usertools.list_user_tools()
    check(len(loaded) == 1, f"坏工具应只产生一条跳过记录，实际 {len(loaded)} 条")
    check(loaded and loaded[0].warnings, "坏工具应带解析提示")

    status, data = get("/api/knowledge")
    check(status == 200, "坏工具导致服务异常")
    cleanup_user_tools()
    print("  PASS  坏工具被隔离，服务正常")


def test_auto_selection_covers_all() -> None:
    print("\n— 自动选择覆盖四种意图 —")
    cases = [
        ("指针和引用的区别", "qa_answer"),
        ("围绕继承与多态出一道问答或判断题", "quiz_generate"),
        ("题目：指针和引用的三点主要区别是什么？学生答案：指针可以为空，引用不能为空，其他一样。请判题。", "quiz_grade"),
        ("int& r = a; r = b; 之后 a 的值是多少？为什么？", "quiz_help"),
    ]
    post("/api/tools/select", {"tool_select_mode": "auto", "selected_tool": ""})
    for question, expect in cases:
        status, data = post("/api/chat", {"question": question})
        check(status == 200, f"自动回答失败：{question}")
        check(data.get("tool") == expect, f"自动选择错误：{question[:20]} -> {data.get('tool')}，期望 {expect}")
        print(f"  PASS  {question[:24]:26s} -> {data.get('tool')}")


def test_auto_user_tool_used() -> None:
    """端到端：启用真实自定义工具后，自动选择能选中并真正执行它。"""
    print("\n— 自定义工具自动选中并生效 —")
    cleanup_user_tools()
    tool_path = settings_store.USER_TOOLS_DIR / "test_glossary.py"
    tool_path.write_text(SAMPLE_TOOL_WITH_TOOL, encoding="utf-8")
    post("/api/user-tools/acknowledge", {"file": "test_glossary.py"})
    post("/api/user-tools/enable", {"file": "test_glossary.py", "enabled": True})
    post("/api/tools/select", {"tool_select_mode": "auto", "selected_tool": ""})

    status, data = post(
        "/api/chat",
        {"question": "学习小组内部术语表里 ALPHA-7 是什么含义？"},
    )
    answer = data.get("answer") or ""
    check(status == 200, f"自定义工具回答失败：{data.get('error')}")
    check(data.get("tool") == "lookup_glossary",
          f"自动选择未命中自定义工具，实际 {data.get('tool')}")
    check("这是用户自建术语表里的解释" in answer,
          f"自定义工具的结果未进入最终回答：{answer[:160]}")
    print(f"  PASS  自动选中 lookup_glossary，工具结果进入回答（{len(answer)} 字）")
    cleanup_user_tools()


def main() -> int:
    foreign = [p.name for p in usertools.scan_tool_files() if not p.name.startswith("test_")]
    if foreign:
        print("检测到非测试用户工具，已停止以避免误删或干扰测试：" + "、".join(foreign))
        print("请先备份并移走这些文件，再运行本测试。")
        return 2
    try:
        test_catalog()
        test_switch()
        test_manual_tool_used()
        test_invalid_tool()
        test_user_tool_flow()
        test_broken_tool_isolated()
        test_auto_selection_covers_all()
        test_auto_user_tool_used()
    finally:
        cleanup_user_tools()

    print(f"\n共 {checks} 项检查")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for f in failures:
            print("  -", f)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
