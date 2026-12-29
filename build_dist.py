"""生成便于分发的项目压缩包：排除 .env、虚拟环境与用户个人数据。

运行：python build_dist.py
产物：dist/cpp-course-agent-v3.0.zip（解压后双击「启动助手.bat」即可使用）
采用白名单收录，避免临时文件、测试文件混入分发包。

刻意不收录的内容（保护使用者隐私与安全）：
  - .env（真实密钥）、.venv（本地虚拟环境）
  - knowledge_base/uploads/ 里的个人上传资料
  - data/ 里的本地设置与对话历史
  - user_tools/ 里使用者自己写的工具代码（只带 README 与 .gitkeep 占位）
  - tests/（回归基线仅供开发者使用）
"""

import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
DIST = BASE / "dist"
ZIP_PATH = DIST / "cpp-course-agent-v3.0.zip"

INCLUDED_ROOT_FILES = {
    "启动助手.bat", ".env.example", ".gitignore", "requirements.txt",
    "test_llm.py", "rag.py", "prompts.py", "app.py", "build_dist.py",
    "README.md", "LICENSE", "settings.py", "usertools.py", "selector.py",
    "user_tool_runner.py",
}
INCLUDED_ROOT_DIRS = {"templates", "knowledge_base", "docs", "tools", "user_tools"}
EXCLUDED_DIRS = {".venv", "venv", "__pycache__", "dist", ".git", "data", "tests"}
EXCLUDED_FILES = {".env"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".log"}


def should_include(path: Path) -> bool:
    rel = path.relative_to(BASE)
    if len(rel.parts) == 1:
        return path.name in INCLUDED_ROOT_FILES
    if rel.parts[0] not in INCLUDED_ROOT_DIRS:
        return False
    if any(part in EXCLUDED_DIRS or part.startswith("pip-") for part in rel.parts):
        return False
    if path.name in EXCLUDED_FILES or path.name.startswith("pip-"):
        return False
    if path.suffix.lower() in EXCLUDED_SUFFIXES:
        return False
    # 用户上传的个人资料不随分发包外泄
    if len(rel.parts) >= 3 and rel.parts[:2] == ("knowledge_base", "uploads") and path.name != ".gitkeep":
        return False
    # 用户工具只分发说明与占位文件，个人编写的工具代码绝不打包
    if rel.parts[0] == "user_tools":
        return path.name in {".gitkeep", "README.md"}
    return True


def main() -> None:
    DIST.mkdir(exist_ok=True)
    files = sorted(p for p in BASE.rglob("*") if p.is_file() and should_include(p))
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in files:
            arcname = Path("cpp-course-agent") / path.relative_to(BASE)
            zf.write(path, arcname)
    print(f"已生成分发包：{ZIP_PATH}")
    print(f"包含 {len(files)} 个文件，大小 {ZIP_PATH.stat().st_size / 1024:.1f} KB")
    print("已排除：.env、.venv、data/（本地设置与历史）、user_tools/ 中的个人工具代码、")
    print("        knowledge_base/uploads/（个人资料）、缓存与分发包自身")
    print("已包含：selector.py、user_tool_runner.py 与 user_tools/README.md")


if __name__ == "__main__":
    main()
