"""Flask 网页入口：课程问答 + 小测辅助 + 知识库管理。

流程：收问题 -> search_notes 检索知识库 -> 拼提示词 -> 调 tju-llm -> 返回答案 + 来源。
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
from prompts import ACTIVE_SYSTEM_PROMPT, render_quiz_prompt, render_rag_prompt

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")  # 读取同目录 .env 中的模型配置

app = Flask(__name__)
PORT = 5000
VALID_MODES = {"chat", "quiz_generate", "quiz_grade", "quiz_help"}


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
    data = request.get_json(silent=True) or {}
    question = str(data.get("question", "")).strip()
    mode = str(data.get("mode", "chat")).strip()

    if not question:
        return jsonify({"error": "问题不能为空"}), 400
    if mode not in VALID_MODES:
        return jsonify({"error": f"不支持的模式：{mode}"}), 400

    # 1) 本地 BM25 检索（内置讲义 + 用户上传资料，均带出处）
    sources = rag.search_notes(question, k=3)
    context = build_context(sources)

    # 2) 拼提示词：chat 走 RAG 模板；小测模式走出题/判题/答疑模板
    if mode == "chat":
        user_prompt = render_rag_prompt(context, question)
    else:
        user_prompt = render_quiz_prompt(mode.replace("quiz_", ""), context, question)

    # 3) 调用校内 OpenAI 兼容模型
    try:
        reply = get_llm().invoke(
            [
                SystemMessage(content=ACTIVE_SYSTEM_PROMPT),
                HumanMessage(content=user_prompt),
            ]
        )
        answer = reply.content
    except Exception as exc:
        return jsonify({"error": f"模型调用失败：{exc}", "sources": sources}), 500

    # 4) 返回答案 + 来源片段（来源用于网页展示，证明回答来自本地知识库）
    return jsonify({"answer": answer, "sources": sources, "mode": mode})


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
