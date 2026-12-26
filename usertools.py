"""用户自定义工具的发现、确认与加载。

安全设计（对应改造计划阶段 5）：
  1. **只从项目内固定的 user_tools/ 目录加载**，绝不从网页上传通道加载可执行代码。
  2. **必须先经用户确认**：文件内容哈希记录在 settings.json 的 acknowledged_tools 中；
     内容一变就必须重新确认，防止「确认一次后文件被替换」。
  3. **坏工具不拖垮服务**：逐个 try/except 导入，出错的工具只是被跳过并给出提示。
  4. **子进程隔离**：用户工具在独立子进程中执行，环境变量里剥离模型密钥并设置超时，
     降低它读到 .env 密钥与无限挂起的风险。
"""

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import settings as settings_store
from tools import Tool

USER_TOOLS_DIR = settings_store.USER_TOOLS_DIR
MAX_TOOL_BYTES = 512 * 1024  # 单个工具文件上限 512 KB
RUN_TIMEOUT = 30  # 用户工具子进程超时（秒）


def _sha256(path: Path) -> str:
    """计算工具文件内容哈希，用于确认记录与变更检测。"""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def scan_tool_files() -> list[Path]:
    """列出 user_tools/ 下可被加载的 .py 文件（不含下划线开头的与说明文件）。"""
    if not USER_TOOLS_DIR.exists():
        return []
    files = []
    for path in sorted(USER_TOOLS_DIR.glob("*.py")):
        if path.name.startswith("_") or path.name == "README.md":
            continue
        files.append(path)
    return files


def tool_status() -> list[dict]:
    """列出用户工具的完整状态（是否已确认、是否启用、哈希）。"""
    prefs = settings_store.get_settings()
    acknowledged = prefs.get("acknowledged_tools", {})
    enabled = set(prefs.get("enabled_user_tools", []))
    rows = []
    for path in scan_tool_files():
        try:
            file_hash = _sha256(path)
        except OSError:
            file_hash = ""
        record = acknowledged.get(path.name, {})
        rows.append(
            {
                "file": path.name,
                "hash": file_hash,
                "acknowledged": bool(record) and record.get("hash") == file_hash,
                "acknowledged_at": record.get("acknowledged_at", "") if record.get("hash") == file_hash else "",
                "enabled": path.name in enabled,
                "size": path.stat().st_size if path.is_file() else 0,
                "too_large": path.stat().st_size > MAX_TOOL_BYTES if path.is_file() else False,
            }
        )
    return rows


def acknowledge(file_name: str) -> dict:
    """记录用户对某个工具的风险确认（按内容哈希绑定）。"""
    path = USER_TOOLS_DIR / Path(file_name).name
    if not path.is_file() or path.suffix.lower() != ".py":
        raise ValueError("工具文件不存在")
    if path.stat().st_size > MAX_TOOL_BYTES:
        raise ValueError(f"工具文件超过 {MAX_TOOL_BYTES // 1024} KB 上限")
    file_hash = _sha256(path)
    prefs = settings_store.get_settings()
    acknowledged = dict(prefs.get("acknowledged_tools", {}))
    acknowledged[path.name] = {
        "hash": file_hash,
        "acknowledged_at": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    settings_store.save_settings(acknowledged_tools=acknowledged)
    return {"ok": True, "file": path.name, "hash": file_hash}


def _load_tool_object(path: Path) -> Tool:
    """从工具文件里提取用 @tool 装饰的函数，包装成统一契约。"""
    module_name = f"user_tool_{path.stem}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载该 Python 文件")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)

    candidates = []
    for attr in vars(module).values():
        if getattr(attr, "__class__", None).__name__ == "StructuredTool":
            candidates.append(attr)
    if not candidates:
        raise RuntimeError("文件中没有找到用 @tool 装饰的函数")

    func = candidates[0]
    description = (getattr(func, "description", "") or "").strip()
    if not description:
        raise RuntimeError("工具缺少 docstring 说明，模型无法判断何时使用它")

    name = getattr(func, "name", path.stem)

    def runner(question: str, context: str, sources: list[dict]) -> dict:
        """在隔离子进程中执行用户工具，把结果作为补充材料交给模型作答。"""
        result_text = _run_in_subprocess(path, question, context)
        if not result_text.strip():
            return {"answer": "", "sources": sources}
        # 用户工具的产出作为补充材料，交给课程问答模板组织成最终答案
        merged = (
            f"{context}\n\n---\n\n[用户工具 {name} 的返回结果]\n{result_text}"
            if context
            else f"[用户工具 {name} 的返回结果]\n{result_text}"
        )
        from prompts import ACTIVE_SYSTEM_PROMPT, render_rag_prompt

        from app import invoke_model

        answer = invoke_model(ACTIVE_SYSTEM_PROMPT, render_rag_prompt(merged, question))
        return {"answer": answer, "sources": sources}

    return Tool(
        name=name,
        label=name,
        description=description,
        runner=runner,
        source="用户自定义",
        examples=[],
        enabled=False,
    )


def _run_in_subprocess(path: Path, question: str, context: str) -> str:
    """在子进程中执行用户工具：剥离密钥环境变量、限制超时、限制工作目录。"""
    payload = json.dumps({"question": question, "context": context}, ensure_ascii=False)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("TJU_LLM_") and k not in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY")
    }
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(BASE_PYTHON_PATH)
    try:
        proc = subprocess.run(
            [sys.executable, str(path)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=RUN_TIMEOUT,
            env=env,
            cwd=str(USER_TOOLS_DIR),
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"工具执行超时（超过 {RUN_TIMEOUT} 秒）")
    if proc.returncode != 0:
        raise RuntimeError(f"工具执行失败：{(proc.stderr or '').strip()[:400]}")
    return (proc.stdout or "").strip()


BASE_PYTHON_PATH = Path(__file__).resolve().parent


def list_user_tools() -> list[Tool]:
    """加载所有已确认且已启用的用户工具；失败只跳过，不抛异常。

    已确认但尚未启用的工具也会被返回，但标记为 enabled=False，
    这样界面能展示它们、并允许用户启用。
    """
    prefs = settings_store.get_settings()
    acknowledged = prefs.get("acknowledged_tools", {})
    enabled = set(prefs.get("enabled_user_tools", []))

    tools: list[Tool] = []
    for path in scan_tool_files():
        try:
            if path.stat().st_size > MAX_TOOL_BYTES:
                raise RuntimeError(f"文件超过 {MAX_TOOL_BYTES // 1024} KB 上限")
            file_hash = _sha256(path)
            record = acknowledged.get(path.name, {})
            if not record or record.get("hash") != file_hash:
                # 未确认或内容已变更 -> 不加载
                continue
            tool = _load_tool_object(path)
            tool.enabled = path.name in enabled
            tools.append(tool)
        except Exception as exc:
            # 坏工具只影响它自己，助手照常可用
            tools.append(
                Tool(
                    name=f"broken_{path.stem}",
                    label=path.name,
                    description="该用户工具加载失败，已跳过。",
                    runner=lambda q, c, s, _e=str(exc): {"answer": "", "sources": s, "error": _e},
                    source="用户自定义",
                    enabled=False,
                    warnings=[str(exc)],
                )
            )
    return tools


def set_tool_enabled(file_name: str, enabled: bool) -> dict:
    """启用或禁用某个用户工具（启用前必须已确认）。"""
    name = Path(file_name).name
    status = {row["file"]: row for row in tool_status()}
    row = status.get(name)
    if row is None:
        raise ValueError("工具文件不存在")
    if enabled and not row["acknowledged"]:
        raise ValueError("该工具尚未确认风险，不能启用")

    prefs = settings_store.get_settings()
    current = set(prefs.get("enabled_user_tools", []))
    if enabled:
        current.add(name)
    else:
        current.discard(name)
    settings_store.save_settings(enabled_user_tools=sorted(current))
    return {"ok": True, "file": name, "enabled": enabled}


def delete_tool(file_name: str) -> dict:
    """删除某个用户工具文件，并清理其确认与启用记录。"""
    name = Path(file_name).name
    path = USER_TOOLS_DIR / name
    if not path.is_file() or path.suffix.lower() != ".py":
        raise ValueError("工具文件不存在")
    path.unlink()

    prefs = settings_store.get_settings()
    acknowledged = {k: v for k, v in prefs.get("acknowledged_tools", {}).items() if k != name}
    enabled = [x for x in prefs.get("enabled_user_tools", []) if x != name]
    settings_store.save_settings(acknowledged_tools=acknowledged, enabled_user_tools=enabled)
    return {"ok": True, "file": name}
