"""采集当前版本的真实行为，作为改造过程中的回归基线。

用法（项目根目录执行）：
    .venv\\Scripts\\python.exe tests\\capture_baseline.py

产出 tests/baseline_v2.1.json：
  - retrieval：6 个典型问题的 BM25 命中（文件名与章节），不依赖模型，快
  - api：4 类模式 + 超纲问题的真实模型回答要点与来源文件名
  - knowledge：知识库状态与上传/删除流程的接口行为

采集需要本地服务已在 127.0.0.1:5000 运行。
"""

import json
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rag  # noqa: E402

BASE = "http://127.0.0.1:5000"
OUT = Path(__file__).resolve().parent / "baseline_v2.1.json"

RETRIEVAL_CASES = [
    "指针和引用的区别",
    "讲讲拷贝构造",
    "虚析构函数的作用",
    "unique_ptr 和 shared_ptr 的区别",
    "异常处理 try catch",
    "量子纠缠与黑洞熵的关系",
]

API_CASES = [
    {"label": "问答-指针引用", "question": "指针和引用的区别", "mode": "chat"},
    {"label": "问答-拷贝构造", "question": "讲讲拷贝构造", "mode": "chat"},
    {"label": "出题-继承多态", "question": "围绕继承与多态出一道问答或判断题", "mode": "quiz_generate"},
    {
        "label": "判题-指针引用",
        "question": "题目：指针和引用的三点主要区别是什么？学生答案：指针可以为空，引用不能为空，其他一样。请判题。",
        "mode": "quiz_grade",
    },
    {"label": "答疑-引用赋值", "question": "int& r = a; r = b; 之后 a 的值是多少？为什么？", "mode": "quiz_help"},
    {"label": "超纲-拒答", "question": "量子纠缠与黑洞熵的关系是什么？", "mode": "chat"},
]


def post_json(path: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def get_json(path: str) -> tuple[int, dict]:
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def capture_retrieval() -> list[dict]:
    rows = []
    for q in RETRIEVAL_CASES:
        hits = rag.search_notes(q, k=3)
        rows.append(
            {
                "question": q,
                "hit_count": len(hits),
                "sources": [h["source"] for h in hits],
                "titles": [h["title"] for h in hits],
            }
        )
    return rows


def capture_api() -> list[dict]:
    rows = []
    for case in API_CASES:
        status, data = post_json("/api/chat", {"question": case["question"], "mode": case["mode"]})
        answer = data.get("answer") or data.get("error") or ""
        rows.append(
            {
                "label": case["label"],
                "mode": case["mode"],
                "question": case["question"],
                "http": status,
                "sources": [s["source"] for s in data.get("sources", [])],
                "answer_len": len(answer),
                "answer_head": answer[:120].replace("\n", " | "),
                "answer": answer,
            }
        )
    return rows


def capture_knowledge() -> dict:
    status, data = get_json("/api/knowledge")
    return {
        "http": status,
        "chunks": data["chunks"],
        "uploads": len(data["uploads"]),
        "allowed_extensions": data["allowed_extensions"],
        "max_upload_mb": data["max_upload_mb"],
        "max_upload_files": data["max_upload_files"],
    }


def main() -> None:
    payload = {
        "captured_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "version": "v2.1",
        "chunks_total": len(rag.CHUNKS),
        "retrieval": capture_retrieval(),
        "api": capture_api(),
        "knowledge": capture_knowledge(),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"基线已写入 {OUT}")
    print(f"  检索用例 {len(payload['retrieval'])} 条，接口用例 {len(payload['api'])} 条")
    for row in payload["api"]:
        print(f"  [{row['label']}] HTTP {row['http']} 来源 {row['sources']}")


if __name__ == "__main__":
    main()
