"""本地 RAG 检索工具（BM25 关键词检索）。

做什么：读取 knowledge_base/notes/ 的内置讲义 + knowledge_base/uploads/ 的用户上传资料
        -> 按段落切片 -> 建 BM25 索引 -> 检索时返回带出处的片段。
为什么不用向量库：BM25 只需 rank-bm25 一个依赖，纯本地、无需 embedding 模型或 API，
对「课程讲义 + 关键词提问」场景已足够，且结果可按分数解释。

上传或删除资料后调用 reload_index() 即可热更新索引，无需重启服务。
"""

import re
from pathlib import Path

from rank_bm25 import BM25Okapi

BASE_DIR = Path(__file__).resolve().parent
KB_DIR = BASE_DIR / "knowledge_base"
NOTES_DIR = KB_DIR / "notes"
UPLOADS_DIR = KB_DIR / "uploads"

# 允许上传并纳入检索的文本类文件扩展名
ALLOWED_EXTENSIONS = {".md", ".txt", ".cpp", ".h", ".hpp", ".cc", ".c", ".py"}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 单文件上限 2 MB

# 模块级索引，reload_index() 会原子替换
CHUNKS: list[dict] = []
CORPUS_TOKENS: list[list[str]] = []
BM25: BM25Okapi | None = None


def tokenize(text: str) -> list[str]:
    """把中英文混排文本切成检索词。

    术语解释：分词 = 把一句话拆成便于匹配的词片。
    rank-bm25 默认按空格分词，中文一整句会被当成 1 个词，所以这里自己切：
    中文取相邻二字词（如「指针和引用」-> 指针/针和/和引/引用），
    英文和数字按单词切（如 nullptr、vector）。这样不装 jieba 也能检索中文。
    """
    tokens = []
    for chunk in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", text.lower()):
        if "\u4e00" <= chunk[0] <= "\u9fff":
            if len(chunk) == 1:
                tokens.append(chunk)
            else:
                tokens.extend(chunk[i : i + 2] for i in range(len(chunk) - 1))
        else:
            tokens.append(chunk)
    return tokens


def _iter_knowledge_files() -> list[Path]:
    """列出内置讲义与用户上传资料中可检索的文件。"""
    files: list[Path] = []
    for folder in (NOTES_DIR, UPLOADS_DIR):
        if folder.exists():
            for path in sorted(folder.iterdir()):
                if path.is_file() and path.suffix.lower() in ALLOWED_EXTENSIONS and not path.name.startswith("."):
                    files.append(path)
    return files


def _read_text(path: Path) -> str:
    """按 UTF-8 读取，失败时回退 GBK（兼容部分 Windows 文本）。"""
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _chunks_from_markdown(path: Path, uploaded: bool) -> list[dict]:
    """按 Markdown 章节聚合切片（代码块与正文留在同一片段），每段记录来源与标题。"""
    chunks: list[dict] = []
    chapter = path.stem
    section = ""
    buffer: list[str] = []
    in_code = False
    MAX_LINES = 24

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        buffer = []
        if not body:
            return
        prefix = "上传资料" if uploaded else "课程讲义"
        title = f"{chapter} · {section}" if section else chapter
        heading = f"# {chapter}" + (f"\n## {section}" if section else "")
        chunks.append(
            {
                "source": path.name,
                "title": title,
                "text": f"{heading}\n{body}",
                "origin": prefix,
            }
        )

    for raw in _read_text(path).splitlines():
        line = raw.rstrip()
        if line.startswith("```"):
            in_code = not in_code
            buffer.append(line)
            continue
        if not in_code and line.startswith("# ") and not line.startswith("## "):
            flush()
            chapter = line[2:].strip()
            section = ""
        elif not in_code and line.startswith("## "):
            flush()
            section = line[3:].strip()
        elif not in_code and line.strip() == "":
            # 只在片段较长时才切分，避免产生「### 代码示例」这类空壳片段
            if len(buffer) >= MAX_LINES:
                flush()
            elif buffer:
                buffer.append("")
        else:
            buffer.append(line)
    flush()
    return chunks


def _chunks_from_plain(path: Path, uploaded: bool) -> list[dict]:
    """普通文本/代码文件按空行切片，单块最多 30 行，避免超大片段。"""
    chunks: list[dict] = []
    buffer: list[str] = []
    index = 0
    prefix = "上传资料" if uploaded else "课程讲义"

    def flush() -> None:
        nonlocal index
        if not buffer:
            return
        body = "\n".join(buffer).strip()
        buffer.clear()
        if not body:
            return
        index += 1
        chunks.append(
            {
                "source": path.name,
                "title": f"{path.name} · 第 {index} 段",
                "text": body,
                "origin": prefix,
            }
        )

    for line in _read_text(path).splitlines():
        if line.strip() == "" or len(buffer) >= 30:
            flush()
        if line.strip():
            buffer.append(line.rstrip())
    flush()
    return chunks


def load_chunks() -> list[dict]:
    """加载所有内置讲义与上传资料，返回切片列表。"""
    chunks: list[dict] = []
    for path in _iter_knowledge_files():
        uploaded = path.parent == UPLOADS_DIR
        if path.suffix.lower() == ".md":
            chunks.extend(_chunks_from_markdown(path, uploaded))
        else:
            chunks.extend(_chunks_from_plain(path, uploaded))
    return chunks


def reload_index() -> int:
    """重建 BM25 索引（上传或删除资料后调用），返回切片数。"""
    global CHUNKS, CORPUS_TOKENS, BM25
    new_chunks = load_chunks()
    new_tokens = [tokenize(item["text"]) for item in new_chunks]
    new_bm25 = BM25Okapi(new_tokens) if new_tokens else None
    CHUNKS, CORPUS_TOKENS, BM25 = new_chunks, new_tokens, new_bm25
    return len(CHUNKS)


def list_uploads() -> list[dict]:
    """列出用户已上传的资料（文件名、大小、扩展名）。"""
    if not UPLOADS_DIR.exists():
        return []
    return [
        {"name": p.name, "size": p.stat().st_size, "ext": p.suffix.lower()}
        for p in sorted(UPLOADS_DIR.iterdir())
        if p.is_file() and not p.name.startswith(".")
    ]


def search_notes(query: str, k: int = 3) -> list[dict]:
    """检索与 query 最相关的 top-k 片段（内置讲义 + 用户上传资料）。

    返回每一项：{"source": 文件名, "title": 章节标题, "text": 片段正文,
                "score": 相关度分数, "origin": "课程讲义" | "上传资料"}
    """
    query_tokens = tokenize(query)
    if BM25 is None or not query_tokens:
        return []

    scores = BM25.get_scores(query_tokens)
    ranked = sorted(range(len(CHUNKS)), key=lambda i: scores[i], reverse=True)
    hits: list[dict] = []
    for idx in ranked:
        score = float(scores[idx])
        if score <= 0:
            continue
        # 相关性过滤：只靠「关系」「作用」这类泛词撞上不算命中。
        # 要求至少命中 2 个中文二字词，或命中一个长度>=3 的英文/数字术语（如 delete、vector）。
        corpus_set = set(CORPUS_TOKENS[idx])
        matched = {t for t in query_tokens if len(t) >= 2 and t in corpus_set}
        strong_term = any(len(t) >= 3 and t in corpus_set for t in query_tokens)
        if len(matched) < 2 and not strong_term:
            continue
        item = dict(CHUNKS[idx])
        item["score"] = round(score, 4)
        hits.append(item)
        if len(hits) >= k:
            break
    return hits


# 模块加载时建一次索引
reload_index()


if __name__ == "__main__":
    print(f"已加载 {len(CHUNKS)} 个知识片段（内置讲义 + 上传资料）\n")
    for demo in [
        "指针和引用的区别",
        "讲讲拷贝构造",
        "虚析构函数的作用",
        "unique_ptr 和 shared_ptr 的区别",
        "异常处理 try catch",
        "量子纠缠与黑洞熵的关系",  # 知识库里没有的内容，应返回空列表
    ]:
        print(f"问题：{demo}")
        results = search_notes(demo, k=3)
        if not results:
            print("  -> 无命中（资料未覆盖）")
        for r in results:
            print(f"  -> [{r['score']}] {r['source']} | {r['title']}")
        print()
