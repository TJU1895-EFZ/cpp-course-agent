"""对照基线校验当前行为是否退化。

用法（项目根目录执行）：
    .venv\\Scripts\\python.exe tests\\check_regression.py [基线文件]

默认基线 tests/baseline_v2.1.json。需要本地服务已在 127.0.0.1:5000 运行。

判定标准（刻意不看答案全文，避免模型措辞波动造成误报）：
  - 检索：命中数量与命中文件名必须完全一致
  - 接口：HTTP 状态一致、来源文件名一致、答案非空且长度不低于基线的 60%
  - 超纲用例：来源必须为空，且答案需包含「未覆盖」
"""

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import rag  # noqa: E402

BASE = "http://127.0.0.1:5000"
DEFAULT_BASELINE = Path(__file__).resolve().parent / "baseline_v2.1.json"

failures: list[str] = []
checks = 0


def check(cond: bool, message: str) -> None:
    global checks
    checks += 1
    if not cond:
        failures.append(message)


def post_json(path: str, payload: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def main() -> int:
    baseline_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_BASELINE
    base = json.loads(baseline_path.read_text(encoding="utf-8"))

    print(f"基线：{baseline_path.name}（采集于 {base['captured_at']}，版本 {base['version']}）\n")

    print("— 检索 —")
    for row in base["retrieval"]:
        hits = rag.search_notes(row["question"], k=3)
        sources = [h["source"] for h in hits]
        ok = sources == row["sources"] and len(hits) == row["hit_count"]
        print(f"  {'PASS' if ok else 'FAIL'}  {row['question']}  -> {sources}")
        check(ok, f"检索「{row['question']}」命中不一致：期望 {row['sources']}，实际 {sources}")

    print("\n— 接口 —")
    for row in base["api"]:
        status, data = post_json("/api/chat", {"question": row["question"], "mode": row["mode"]})
        answer = data.get("answer") or data.get("error") or ""
        sources = [s["source"] for s in data.get("sources", [])]
        check(status == row["http"], f"[{row['label']}] HTTP 状态变化：{row['http']} -> {status}")
        check(sources == row["sources"], f"[{row['label']}] 来源变化：{row['sources']} -> {sources}")
        check(len(answer) >= row["answer_len"] * 0.6, f"[{row['label']}] 答案过短：{len(answer)} < {row['answer_len']}*0.6")
        if "超纲" in row["label"]:
            check(sources == [], f"[{row['label']}] 超纲用例不应有来源：{sources}")
            check("未覆盖" in answer, f"[{row['label']}] 超纲用例答案应声明「未覆盖」")
        print(f"  PASS  [{row['label']}] HTTP {status} 来源 {sources} 答案 {len(answer)} 字")

    print(f"\n共 {checks} 项检查")
    if failures:
        print(f"失败 {len(failures)} 项：")
        for f in failures:
            print("  -", f)
        return 1
    print("全部通过，行为与基线一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
