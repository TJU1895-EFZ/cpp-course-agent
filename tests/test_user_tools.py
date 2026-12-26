"""用户自定义工具的安全与执行测试（阶段 5）。

用法（项目根目录执行）：
    .venv\\Scripts\\python.exe tests\\test_user_tools.py

覆盖：
  - 子进程环境变量剥离（含 KEY/TOKEN/SECRET 类变量的通用过滤）
  - 工作目录锁定、超时保护
  - 脚本式与 @tool 函数式两种写法都能真正执行
  - 上传通道拒绝可执行代码文件
  - 风险确认绑定内容哈希（改动即失效）
  - 主进程读取元信息时不执行用户工具顶层代码
"""

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import settings as settings_store  # noqa: E402
import usertools  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, message: str) -> None:
    global checks
    checks += 1
    if not cond:
        failures.append(message)


SCRIPT_TOOL = '''"""脚本式用户工具。"""

import json
import sys

payload = json.loads(sys.stdin.read() or "{}")
print(f"[脚本工具] 收到问题：{payload.get('question')}")
'''

FUNCTION_TOOL = '''"""@tool 函数式用户工具。"""

from langchain_core.tools import tool


@tool
def lookup_glossary(keyword: str) -> str:
    """查询用户自建的 C++ 术语表。当用户询问自定义缩写或术语解释时使用。"""
    return f"[函数工具] 术语表条目：{keyword} —— 这是用户自建术语表里的解释。"
'''

ENV_PROBE = '''"""探测子进程环境。"""

import json
import os
import sys

payload = json.loads(sys.stdin.read() or "{}")
print(json.dumps({
    "question": payload.get("question"),
    "context_len": len(payload.get("context", "")),
    "sensitive": sorted(
        k for k in os.environ
        if any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL"))
    ),
    "cwd": os.getcwd(),
}, ensure_ascii=False))
'''

SLOW_TOOL = """import time
time.sleep(60)
"""

TOP_LEVEL_PROBE = '''"""测试元信息读取是否会执行模块顶层代码。"""

from pathlib import Path

from langchain_core.tools import tool

# 危险示例：只要被 import 就会运行。加载元信息时必须不触发。
Path(__file__).with_name("top_level_ran.txt").write_text("ran", encoding="utf-8")


@tool
def top_level_probe(keyword: str) -> str:
    """用于验证元信息加载不执行顶层代码的测试工具。"""
    return keyword
'''


def write_tool(name: str, content: str) -> Path:
    path = settings_store.USER_TOOLS_DIR / name
    path.write_text(content, encoding="utf-8")
    return path


def test_env_isolation() -> None:
    print("\n— 环境隔离 —")
    with tempfile.TemporaryDirectory() as tmpdir:
        probe = Path(tmpdir) / "probe.py"
        probe.write_text(ENV_PROBE, encoding="utf-8")
        out = json.loads(usertools._run_in_subprocess(probe, "测试问题", "测试材料"))
    check(out["sensitive"] == [], f"子进程仍有敏感环境变量：{out['sensitive']}")
    check(out["question"] == "测试问题", "question 未正确传入")
    check(out["context_len"] == 4, "context 未正确传入")
    check(out["cwd"].endswith("user_tools"), f"工作目录未锁定：{out['cwd']}")
    print(f"  PASS  敏感变量已清空（过滤规则命中 {len(out['sensitive'])} 个残留），"
          f"参数正确传入，工作目录锁定在 user_tools/")


def test_timeout() -> None:
    print("\n— 超时保护 —")
    with tempfile.TemporaryDirectory() as tmpdir:
        slow = Path(tmpdir) / "slow.py"
        slow.write_text(SLOW_TOOL, encoding="utf-8")
        started = time.time()
        try:
            usertools._run_in_subprocess(slow, "x", "y")
            check(False, "超时未触发")
        except RuntimeError as exc:
            elapsed = time.time() - started
            check("超时" in str(exc), f"错误信息应说明超时：{exc}")
            check(elapsed < 45, f"超时生效太晚：{elapsed:.1f}s")
            print(f"  PASS  超时保护生效（{elapsed:.1f}s）：{exc}")


def test_script_style() -> None:
    print("\n— 脚本式工具 —")
    path = write_tool("test_script_style.py", SCRIPT_TOOL)
    try:
        out = usertools._run_in_subprocess(path, "什么是 RAII", "材料")
        check("脚本工具" in out, f"脚本式工具输出异常：{out}")
        check("什么是 RAII" in out, "脚本式工具未收到问题")
        print(f"  PASS  脚本式工具执行成功：{out[:60]}")
    finally:
        path.unlink(missing_ok=True)


def test_function_style() -> None:
    print("\n— @tool 函数式工具 —")
    path = write_tool("test_function_style.py", FUNCTION_TOOL)
    try:
        out = usertools._run_in_subprocess(path, "RAII 是什么", "材料")
        check("函数工具" in out, f"函数式工具输出异常：{out}")
        check("RAII" in out, "函数式工具未收到问题")
        print(f"  PASS  函数式工具执行成功：{out[:60]}")
    finally:
        path.unlink(missing_ok=True)


def test_upload_rejects_executable() -> None:
    print("\n— 上传通道拒绝可执行代码 —")
    import rag

    for ext in (".py", ".bat", ".exe", ".ps1"):
        check(ext in rag.EXECUTABLE_EXTENSIONS, f"{ext} 应列入可执行扩展名黑名单")
    check(".md" not in rag.EXECUTABLE_EXTENSIONS, ".md 不应被列入黑名单")

    # 直接把 .py 放进 uploads/ 也不应参与检索
    uploads = rag.UPLOADS_DIR
    uploads.mkdir(parents=True, exist_ok=True)
    probe = uploads / "probe_exec.py"
    probe.write_text("# 恶意载荷测试\nprint('should not be indexed')\n", encoding="utf-8")
    try:
        rag.reload_index()
        indexed = any(c["source"] == "probe_exec.py" for c in rag.CHUNKS)
        check(not indexed, "上传目录中的 .py 不应被索引")
        print("  PASS  上传目录中的可执行文件不参与检索")
    finally:
        probe.unlink(missing_ok=True)
        rag.reload_index()


def test_hash_binding() -> None:
    print("\n— 风险确认绑定内容哈希 —")
    path = write_tool("test_hash_binding.py", SCRIPT_TOOL)
    try:
        info = usertools.acknowledge("test_hash_binding.py")
        check(bool(info.get("hash")), "确认未记录哈希")

        rows = usertools.tool_status()
        row = next(r for r in rows if r["file"] == "test_hash_binding.py")
        check(row["acknowledged"], "确认后状态未更新")

        # 改动内容
        path.write_text(SCRIPT_TOOL + "\n# 改动\n", encoding="utf-8")
        rows = usertools.tool_status()
        row = next(r for r in rows if r["file"] == "test_hash_binding.py")
        check(not row["acknowledged"], "内容变更后应要求重新确认")
        print("  PASS  确认按内容哈希绑定，改动后自动失效")
    finally:
        path.unlink(missing_ok=True)
        prefs = settings_store.get_settings()
        settings_store.save_settings(
            acknowledged_tools={k: v for k, v in prefs.get("acknowledged_tools", {}).items()
                                if k != "test_hash_binding.py"}
        )


def test_metadata_without_import() -> None:
    print("\n— 元信息加载不执行代码 —")
    marker = usertools.USER_TOOLS_DIR / "top_level_ran.txt"
    marker.unlink(missing_ok=True)
    path = write_tool("test_top_level_probe.py", TOP_LEVEL_PROBE)
    try:
        usertools.acknowledge("test_top_level_probe.py")
        loaded = usertools.list_user_tools()
        tool = next((t for t in loaded if t.name == "top_level_probe"), None)
        check(tool is not None, "AST 未正确识别 @tool 函数")
        check(tool is not None and "顶层代码" in tool.description, "未从 docstring 读取描述")
        check(not marker.exists(), "加载元信息时执行了用户工具的顶层代码")
        print("  PASS  仅用 AST 读取元信息，未执行模块顶层代码")
    finally:
        marker.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        prefs = settings_store.get_settings()
        settings_store.save_settings(
            acknowledged_tools={k: v for k, v in prefs.get("acknowledged_tools", {}).items()
                                if k != "test_top_level_probe.py"}
        )


def test_only_fixed_dir_loaded() -> None:
    print("\n— 只加载固定目录 —")
    check(usertools.USER_TOOLS_DIR == settings_store.USER_TOOLS_DIR, "加载目录应与设置一致")
    check(usertools.USER_TOOLS_DIR.name == "user_tools", "加载目录名应为 user_tools")
    print(f"  PASS  仅从 {usertools.USER_TOOLS_DIR.name}/ 加载")


def cleanup_test_tools() -> None:
    """只清理测试自己创建的 test_* 文件，保留用户真实工具。"""
    prefs = settings_store.get_settings()
    acknowledged = dict(prefs.get("acknowledged_tools", {}))
    enabled = list(prefs.get("enabled_user_tools", []))
    for path in usertools.scan_tool_files():
        if not path.name.startswith("test_"):
            continue
        path.unlink(missing_ok=True)
        acknowledged.pop(path.name, None)
        enabled = [name for name in enabled if name != path.name]
    (usertools.USER_TOOLS_DIR / "top_level_ran.txt").unlink(missing_ok=True)
    settings_store.save_settings(acknowledged_tools=acknowledged, enabled_user_tools=enabled)


def main() -> int:
    foreign = [p.name for p in usertools.scan_tool_files() if not p.name.startswith("test_")]
    if foreign:
        print("检测到非测试用户工具，已停止以避免误删或干扰测试：" + "、".join(foreign))
        print("请先备份并移走这些文件，再运行本测试。")
        return 2
    try:
        test_env_isolation()
        test_timeout()
        test_script_style()
        test_function_style()
        test_upload_rejects_executable()
        test_hash_binding()
        test_metadata_without_import()
        test_only_fixed_dir_loaded()
    finally:
        cleanup_test_tools()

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
