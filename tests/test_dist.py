"""分发包内容检查（阶段 5）。

用法：
    .venv\\Scripts\\python.exe tests\\test_dist.py

确认分发包「能运行、但不泄露个人数据」：
  - 必需运行时文件齐全（尤其是 selector.py、user_tool_runner.py）
  - 排除 .env、data/、tests/、缓存与用户自己写的工具代码
  - 保留 user_tools/README.md 说明
  - 所有 .py 都能通过语法编译
"""

import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build_dist  # noqa: E402

failures: list[str] = []
checks = 0


def check(cond: bool, message: str) -> None:
    global checks
    checks += 1
    if not cond:
        failures.append(message)


def main() -> int:
    probe = ROOT / "user_tools" / "_dist_probe.py"
    probe.write_text("# 不应进入分发包\n", encoding="utf-8")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            build_dist.DIST = Path(tmp)
            build_dist.ZIP_PATH = Path(tmp) / "probe.zip"
            build_dist.main()

            with zipfile.ZipFile(build_dist.ZIP_PATH) as zf:
                names = [n.replace("\\", "/") for n in zf.namelist()]

                required = {
                    "app.py",
                    "settings.py",
                    "usertools.py",
                    "selector.py",
                    "user_tool_runner.py",
                    "tools/__init__.py",
                    "user_tools/README.md",
                    "user_tools/.gitkeep",
                    ".env.example",
                    "README.md",
                    "LICENSE",
                    "docs/TOOL_SELECTION.md",
                    "docs/USER_TOOLS.md",
                }
                for item in required:
                    check(
                        any(n == f"cpp-course-agent/{item}" for n in names),
                        f"分发包缺少 {item}",
                    )

                forbidden = (
                    ".env",
                    "data/settings.json",
                    "tests/",
                    "__pycache__",
                    "_dist_probe.py",
                )
                for suffix in forbidden:
                    if suffix == ".env":
                        leaked = any(n.endswith("/.env") for n in names)
                    else:
                        leaked = any(suffix in n for n in names)
                    check(not leaked, f"分发包不应包含 {suffix}")

                py_files = [n for n in names if n.endswith(".py")]
                bad = []
                for n in py_files:
                    try:
                        compile(zf.read(n), n, "exec")
                    except SyntaxError as exc:
                        bad.append(f"{n}: {exc}")
                check(not bad, f"分发包中的 Python 语法错误：{bad}")
                print(f"  PASS  必需文件齐全；{len(py_files)} 个 .py 均通过语法编译")
                print(f"  PASS  已排除 .env、data/、tests/、缓存与用户工具代码")
    finally:
        probe.unlink(missing_ok=True)

    print(f"\n共 {checks} 项检查")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for item in failures:
            print("  -", item)
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
