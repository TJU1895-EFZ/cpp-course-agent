"""Flask 网页入口：课程问答 + 小测辅助 + 知识库管理。

流程（工具库改造后的主干）：
    收问题 -> 主干固定执行 BM25 检索 -> 选定工具（自动或手动）
    -> 工具组织提示词并调模型 -> 返回「答案 + 来源片段」。
只监听 127.0.0.1，密钥只从 .env 读取，绝不写死在代码里。
"""

import os
import re
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import rag
import settings as settings_store
import usertools
from prompts import ACTIVE_SYSTEM_PROMPT, render_quiz_prompt, render_rag_prompt
from tools import LEGACY_MODE_TO_TOOL, Tool, get_builtin, tool_catalog
from usertools import list_user_tools

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")  # 读取同目录 .env 中的模型配置

app = Flask(__name__)
PORT = 5000
VALID_MODES = set(LEGACY_MODE_TO_TOOL)
TOP_K = 3  # 每次请求检索的片段数


def get_llm() -> ChatOpenAI:
    """从环境变量构造模型客户端；密钥只在这里读取，不落到任何 .py 常量中。"""
    api_key = os.getenv("TJU_LLM_API_KEY", "").strip()
    base_url = os.getenv("TJU_LLM_BASE_URL", "").strip()
    model = os.getenv("TJU_LLM_MODEL", "tju-llm").strip()
    if not api_key or not base_url or "{{" in api_key or "{{" in base_url:
        raise ValueError(
            "尚未配置 .env：请先复制 .env.example 为 .env，并填写真实的 "
            "TJU_LLM_BASE_URL 与 TJU_LLM_API_KEY"
        )
    return ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        temperature=0.2,
        timeout=60,
    )


def invoke_model(system_prompt: str, user_prompt: str) -> str:
    """调用模型并返回文本回复（供工具层复用，避免每个工具各写一遍）。"""
    reply = get_llm().invoke(
        [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]
    )
    return reply.content


def build_context(sources: list[dict]) -> str:
    """把检索到的 top-k 片段格式化成提示词材料，并写明出处。"""
    return "\n\n---\n\n".join(
        f"[片段 {i}] 来源：{s['source']} | 章节：{s['title']} | 类型：{s.get('origin', '课程讲义')}\n{s['text']}"
        for i, s in enumerate(sources, 1)
    )


def safe_filename(raw_name: str) -> str:
    """净化上传文件名：保留中文/字母/数字/常见符号，剔除路径分隔符与危险字符。"""
    name = Path(raw_name.replace("\\", "/")).name.strip()
    name = re.sub(r"[^\w\u4e00-\u9fff.\- ]", "_", name)
    name = name.lstrip(".").strip()
    if not name or name in (".", ".."):
        raise ValueError("文件名无效")
    if len(name) > 120:
        name = name[:120]
    return name


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/chat")
def chat():
    """统一问答入口：检索 -> 选工具 -> 工具作答 -> 返回答案与来源。

    兼容两种参数：
      - tool：直接指定工具名（手动选择，阶段 3 起由界面传入）
      - mode：旧版的 4 种模式标识，内部映射到同名工具（阶段 2 过渡期保留）
    """
    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()
    if not question:
        return jsonify({"error": "问题不能为空"}), 400

    requested = str(data.get("tool", "") or data.get("mode", "") or "").strip()
    if requested in LEGACY_MODE_TO_TOOL:
        requested = LEGACY_MODE_TO_TOOL[requested]

    # 未显式指定时，读取用户在工具库保存的偏好（手动指定则直接用该工具）
    prefs = settings_store.get_settings()
    if not requested and prefs.get("tool_select_mode") == "manual":
        requested = str(prefs.get("selected_tool", "")).strip()

    catalog = tool_catalog(list_user_tools())

    # 1) 主干固定执行 BM25 检索（内置讲义 + 用户上传资料，均带出处）
    sources = rag.search_notes(question, k=TOP_K)
    context = build_context(sources)

    # 2) 选定工具：手动指定优先，否则走自动选择
    tool: Tool | None = None
    if requested:
        tool = next((t for t in catalog if t.name == requested and t.enabled), None)
        if tool is None:
            return jsonify({"error": f"不可用的工具：{requested}", "sources": sources}), 400
    else:
        from selector import select_tool

        tool, note = select_tool(question, catalog)
        if tool is None:
            return jsonify(
                {"error": note or "无法确定使用哪个工具，请手动指定。", "sources": sources}, 400
            )

    # 3) 执行工具（工具内部组织提示词并调用模型）
    try:
        result = tool.runner(question, context, sources)
    except Exception as exc:
        return jsonify({"error": f"模型调用失败：{exc}", "sources": sources, "tool": tool.name}), 500

    # 4) 返回答案 + 来源片段（来源用于网页展示，证明回答来自本地知识库）
    return jsonify(
        {
            "answer": result.get("answer", ""),
            "sources": result.get("sources", sources),
            "tool": tool.name,
            "tool_label": tool.label,
            "mode": requested or tool.name,
        }
    )


def tool_rows() -> list[dict]:
    """把完整工具清单序列化为网页渲染所需的字段。"""
    return [
        {
            "name": t.name,
            "label": t.label,
            "description": t.description,
            "source": t.source,
            "examples": t.examples,
            "enabled": t.enabled,
            "warnings": t.warnings,
        }
        for t in tool_catalog(list_user_tools())
    ]


@app.get("/api/tools")
def tools_list():
    """返回工具库清单：内置工具 + 用户自定义工具（含启用与确认状态）。"""
    prefs = settings_store.get_settings()
    return jsonify(
        {
            "tools": tool_rows(),
            "tool_select_mode": prefs.get("tool_select_mode", "auto"),
            "selected_tool": prefs.get("selected_tool", ""),
        }
    )


@app.post("/api/tools/select")
def tools_select():
    """保存用户的工具选择偏好（自动 / 手动指定某个工具）。"""
    data = request.get_json(silent=True) or {}
    mode = str(data.get("tool_select_mode", "auto")).strip()
    selected = str(data.get("selected_tool", "")).strip()

    if mode not in ("auto", "manual"):
        return jsonify({"error": "tool_select_mode 只能是 auto 或 manual"}), 400
    if mode == "manual":
        catalog = tool_catalog(list_user_tools())
        if selected not in {t.name for t in catalog if t.enabled}:
            return jsonify({"error": f"不可用的工具：{selected}"}), 400

    prefs = settings_store.save_settings(tool_select_mode=mode, selected_tool=selected)
    return jsonify(
        {
            "ok": True,
            "tool_select_mode": prefs["tool_select_mode"],
            "selected_tool": prefs["selected_tool"],
            "tools": tool_rows(),
        }
    )


# ---------------------------------------------------------------------------
# 用户自定义工具：风险告知 -> 用户确认 -> 启用
# ---------------------------------------------------------------------------

RISK_NOTICE = {
    "title": "集成用户自定义工具的风险提示",
    "points": [
        "该工具是 Python 程序，会在你的电脑上真实执行。",
        "它可以读写本机任意文件、访问网络、启动子进程。",
        "它可以读到项目里的 .env 文件，也就是你的模型 API Key。",
        "它的第三方依赖需要你自己安装到虚拟环境里。",
        "一旦集成，其输出会进入助手的回答上下文。",
    ],
    "notice": "请只集成你自己编写、或你完全信任来源的代码。相关风险由使用者自行承担。",
}


@app.get("/api/user-tools")
def user_tools_list():
    """列出用户自定义工具及其确认 / 启用状态，并返回风险提示文案。"""
    rows = usertools.tool_status()
    prefs = settings_store.get_settings()
    return jsonify(
        {
            "tools": rows,
            "risk_notice": RISK_NOTICE,
            "max_bytes": usertools.MAX_TOOL_BYTES,
            "enabled_user_tools": prefs.get("enabled_user_tools", []),
        }
    )


@app.post("/api/user-tools/acknowledge")
def user_tools_acknowledge():
    """记录用户对某个工具的风险确认（按文件内容哈希绑定）。"""
    data = request.get_json(silent=True) or {}
    try:
        result = usertools.acknowledge(str(data.get("file", "")))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({**result, "tools": usertools.tool_status()})


@app.post("/api/user-tools/enable")
def user_tools_enable():
    """启用或禁用某个用户工具（启用前必须已完成风险确认）。"""
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get("enabled", True))
    try:
        result = usertools.set_tool_enabled(str(data.get("file", "")), enabled)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({**result, "tools": usertools.tool_status()})


@app.post("/api/user-tools/delete")
def user_tools_delete():
    """删除某个用户工具文件并清理其确认与启用记录。"""
    data = request.get_json(silent=True) or {}
    try:
        result = usertools.delete_tool(str(data.get("file", "")))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({**result, "tools": usertools.tool_status()})


@app.get("/api/knowledge")
def knowledge_list():
    """查看知识库状态与已上传资料列表。"""
    return jsonify(
        {
            "uploads": rag.list_uploads(),
            "chunks": len(rag.CHUNKS),
            "allowed_extensions": sorted(rag.ALLOWED_EXTENSIONS),
            "max_upload_mb": round(rag.MAX_UPLOAD_BYTES / 1024 / 1024, 1),
            "max_upload_files": rag.MAX_UPLOAD_FILES,
        }
    )


@app.post("/api/knowledge/upload")
def knowledge_upload():
    """批量上传资料到 knowledge_base/uploads/ 并热更新 BM25 索引。

    兼容单文件字段 file 与多文件字段 files；逐个校验并汇总结果，
    一次批量上传只重建一次索引。
    """
    files = request.files.getlist("files") or request.files.getlist("file")
    files = [f for f in files if f and f.filename]
    if not files:
        return jsonify({"error": "请选择要上传的文件"}), 400
    if len(files) > rag.MAX_UPLOAD_FILES:
        return jsonify({"error": f"一次最多上传 {rag.MAX_UPLOAD_FILES} 个文件"}), 400

    rag.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    max_mb = round(rag.MAX_UPLOAD_BYTES / 1024 / 1024)

    for file in files:
        try:
            name = safe_filename(file.filename)
        except ValueError as exc:
            results.append({"name": file.filename, "ok": False, "error": str(exc)})
            continue

        ext = Path(name).suffix.lower()
        if ext in rag.EXECUTABLE_EXTENSIONS:
            results.append(
                {
                    "name": name,
                    "ok": False,
                    "error": "出于安全考虑，上传通道不接受可执行代码文件（.py/.bat/.exe 等）；"
                             "自定义工具请放到 user_tools/ 目录并在那里确认启用。",
                }
            )
            continue
        if ext not in rag.ALLOWED_EXTENSIONS:
            results.append(
                {"name": name, "ok": False,
                 "error": f"暂不支持 {ext or '无扩展名'} 文件，支持：{', '.join(sorted(rag.ALLOWED_EXTENSIONS))}"}
            )
            continue

        data = file.read(rag.MAX_UPLOAD_BYTES + 1)
        if not data:
            results.append({"name": name, "ok": False, "error": "文件内容为空"})
            continue
        if len(data) > rag.MAX_UPLOAD_BYTES:
            results.append({"name": name, "ok": False, "error": f"文件超过 {max_mb} MB 上限"})
            continue

        dest = (rag.UPLOADS_DIR / name).resolve()
        if dest.parent != rag.UPLOADS_DIR.resolve():
            results.append({"name": name, "ok": False, "error": "非法文件路径"})
            continue
        dest.write_bytes(data)
        results.append({"name": name, "ok": True})

    chunks = rag.reload_index()
    warnings = list(rag.PARSE_WARNINGS)
    for item in results:
        if item["ok"]:
            item["chunks"] = sum(1 for c in rag.CHUNKS if c["source"] == item["name"])
            item["warnings"] = [w for w in warnings if w.startswith(item["name"] + "：")]

    ok_count = sum(1 for item in results if item["ok"])
    return jsonify(
        {
            "ok": ok_count > 0,
            "results": results,
            "name": results[0]["name"] if results else "",
            "chunks": chunks,
            "uploads": rag.list_uploads(),
            "warnings": warnings,
        }
    ), (200 if ok_count > 0 else 400)


@app.post("/api/knowledge/delete")
def knowledge_delete():
    """删除一份已上传资料并热更新 BM25 索引。"""
    data = request.get_json(silent=True) or {}
    try:
        name = safe_filename(str(data.get("name", "")))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    dest = (rag.UPLOADS_DIR / name).resolve()
    if dest.parent != rag.UPLOADS_DIR.resolve() or not dest.is_file():
        return jsonify({"error": "文件不存在"}), 404
    dest.unlink()
    chunks = rag.reload_index()
    return jsonify({"ok": True, "name": name, "chunks": chunks, "uploads": rag.list_uploads()})


if __name__ == "__main__":
    # 只监听本机回环地址 127.0.0.1，不对外暴露
    print(f"C++ 课程学习助手已启动：http://127.0.0.1:{PORT}")
    print(f"当前知识库已加载 {len(rag.CHUNKS)} 个片段")
    app.run(host="127.0.0.1", port=PORT, debug=False)
