"""本地 RAG 检索工具（BM25 关键词检索）。

做什么：读取 knowledge_base/notes/ 的内置讲义 + knowledge_base/uploads/ 的用户上传资料
        -> 按段落切片 -> 建 BM25 索引 -> 检索时返回带出处的片段。
为什么不用向量库：BM25 只需 rank-bm25 一个依赖，纯本地、无需 embedding 模型或 API，
对「课程讲义 + 关键词提问」场景已足够，且结果可按分数解释。

支持格式：文本/代码、Markdown、PDF、PPTX/PPT、DOCX/DOC、XLSX/XLS、RTF。
上传或删除资料后调用 reload_index() 即可热更新索引，无需重启服务。
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from rank_bm25 import BM25Okapi

BASE_DIR = Path(__file__).resolve().parent
KB_DIR = BASE_DIR / "knowledge_base"
NOTES_DIR = KB_DIR / "notes"
UPLOADS_DIR = KB_DIR / "uploads"

# 文本与代码类（直接按编码读取）
TEXT_EXTENSIONS = {
    ".md", ".txt", ".cpp", ".h", ".hpp", ".cc", ".c", ".py", ".java",
    ".js", ".ts", ".cs", ".json", ".csv", ".html", ".htm", ".xml",
    ".sql", ".log", ".ini", ".yaml", ".yml",
}
# 文档类（需要提取正文）
DOCUMENT_EXTENSIONS = {
    ".pdf", ".pptx", ".docx", ".xlsx", ".ppt", ".doc", ".xls", ".rtf",
}
ALLOWED_EXTENSIONS = TEXT_EXTENSIONS | DOCUMENT_EXTENSIONS
# 可执行代码绝不允许通过上传通道进入项目：上传的文件只会被当作文本检索，不会被执行。
EXECUTABLE_EXTENSIONS = {".py", ".pyc", ".pyd", ".pyw", ".bat", ".cmd", ".ps1", ".exe", ".dll", ".com", ".sh", ".vbs", ".jar"}
LEGACY_EXTENSIONS = {".ppt", ".doc", ".xls"}  # 旧版二进制 Office，做尽力提取
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 单文件上限 20 MB（PPT / PDF 通常比文本大）
MAX_UPLOAD_FILES = 20  # 单次批量上传文件数上限

# XML 命名空间（Office Open XML：pptx / docx / xlsx 本质都是 zip + xml）
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

# 模块级索引，reload_index() 会原子替换
CHUNKS: list[dict] = []
CORPUS_TOKENS: list[list[str]] = []
BM25: BM25Okapi | None = None
PARSE_WARNINGS: list[str] = []  # 最近一次建索引时解析失败/无文本的文件提示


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


# ---------- 文档正文提取：返回 [(小节标题, 正文), ...] ----------

def _extract_pptx(path: Path) -> list[tuple[str, str]]:
    """提取 PPTX 每页幻灯片的文本（zip + XML，无需额外依赖）。"""
    sections: list[tuple[str, str]] = []
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        def slide_no(name: str) -> int:
            return int(re.search(r"slide(\d+)\.xml", name).group(1))
        for num, name in enumerate(sorted(names, key=slide_no), 1):
            root = ET.fromstring(zf.read(name))
            paras = []
            for p in root.iter(_A + "p"):
                line = "".join(t.text or "" for t in p.iter(_A + "t")).strip()
                if line:
                    paras.append(line)
            if paras:
                sections.append((f"幻灯片 {num}", "\n".join(paras)))
    return sections


def _extract_docx(path: Path) -> list[tuple[str, str]]:
    """提取 DOCX 段落文本，识别标题样式作为小节名。"""
    with zipfile.ZipFile(path) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    body = root.find(_W + "body")
    if body is None:
        return []
    sections: list[tuple[str, str]] = []
    section_title = "正文"
    buffer: list[str] = []
    MAX_PARAS = 60

    def flush() -> None:
        nonlocal buffer, section_title
        if buffer:
            sections.append((section_title, "\n".join(buffer)))
            buffer = []
            section_title = "正文（续）"

    for p in body.iter(_W + "p"):
        line = "".join(t.text or "" for t in p.iter(_W + "t")).strip()
        if not line:
            continue
        style = ""
        pPr = p.find(_W + "pPr")
        if pPr is not None:
            pStyle = pPr.find(_W + "pStyle")
            if pStyle is not None:
                style = pStyle.get(_W + "val", "")
        if style.startswith("Heading") or re.fullmatch(r"[12]", style):
            flush()
            section_title = line
        elif style.startswith("Title"):
            section_title = line
        else:
            buffer.append(line)
            if len(buffer) >= MAX_PARAS:
                flush()
    flush()
    return sections


def _extract_xlsx(path: Path) -> list[tuple[str, str]]:
    """提取 XLSX 每个工作表的单元格文本（按行用 | 连接）。"""
    with zipfile.ZipFile(path) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.findall(_S + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_S + "t")))
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        sheet_names = [s.get("name", f"工作表{i + 1}") for i, s in enumerate(wb.iter(_S + "sheet"))]
        names = [n for n in zf.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)]
        def sheet_no(name: str) -> int:
            return int(re.search(r"sheet(\d+)\.xml", name).group(1))
        sections: list[tuple[str, str]] = []
        for idx, name in enumerate(sorted(names, key=sheet_no)):
            title = sheet_names[idx] if idx < len(sheet_names) else f"工作表{idx + 1}"
            root = ET.fromstring(zf.read(name))
            rows: list[str] = []
            for row in root.iter(_S + "row"):
                vals = []
                for c in row.findall(_S + "c"):
                    t = c.get("t")
                    if t == "s":
                        v = c.find(_S + "v")
                        si = int(v.text) if v is not None and v.text and v.text.isdigit() else -1
                        val = shared[si] if 0 <= si < len(shared) else ""
                    elif t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter(_S + "t"))
                    else:
                        v = c.find(_S + "v")
                        val = v.text if v is not None and v.text else ""
                    vals.append(val.strip())
                line = " | ".join(x for x in vals if x)
                if line:
                    rows.append(line)
            if rows:
                sections.append((title, "\n".join(rows)))
    return sections


def _extract_pdf(path: Path) -> list[tuple[str, str]]:
    """按页提取 PDF 文本（需要 pypdf；扫描版图片 PDF 无文本层会返回空）。"""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("解析 PDF 需要 pypdf，请执行 python -m pip install pypdf") from exc
    reader = PdfReader(str(path))
    sections: list[tuple[str, str]] = []
    for i, page in enumerate(reader.pages, 1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if text:
            sections.append((f"第 {i} 页", text))
    return sections


def _extract_rtf(path: Path) -> list[tuple[str, str]]:
    """粗略去除 RTF 控制符，保留正文。"""
    text = _read_text(path)
    text = re.sub(r"\\'([0-9a-fA-F]{2})",
                  lambda m: bytes([int(m.group(1), 16)]).decode("gbk", errors="ignore"), text)
    text = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", text)
    text = re.sub(r"[{}]", "", text).strip()
    return [("正文", text)] if text else []


def _extract_legacy_office(path: Path) -> list[tuple[str, str]]:
    """对旧版 .ppt/.doc/.xls 二进制文件做尽力文本提取（建议转为新版格式以获得最佳效果）。"""
    raw = path.read_bytes()
    candidates: list[list[str]] = []
    for enc in ("utf-16-le", "gbk"):
        text = raw.decode(enc, errors="ignore")
        runs = re.findall(r"[\u4e00-\u9fffA-Za-z0-9_，。、：；（）()\-/+=. ]{6,}", text)
        seen: set[str] = set()
        good: list[str] = []
        for run in runs:
            item = run.strip()
            if item in seen:
                continue
            # 至少含 2 个汉字，或含连续 4 个英文字母，滤掉二进制乱码
            if len(re.findall(r"[\u4e00-\u9fff]", item)) >= 2 or re.search(r"[A-Za-z]{4,}", item):
                seen.add(item)
                good.append(item)
        candidates.append(good)
    best = max(candidates, key=len) if candidates else []
    return [("正文（旧版格式提取）", "\n".join(best[:400]))] if best else []


def _extract_document(path: Path) -> list[tuple[str, str]]:
    """按扩展名分发到对应文档解析器。"""
    ext = path.suffix.lower()
    if ext == ".pptx":
        return _extract_pptx(path)
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".xlsx":
        return _extract_xlsx(path)
    if ext == ".pdf":
        return _extract_pdf(path)
    if ext == ".rtf":
        return _extract_rtf(path)
    if ext in LEGACY_EXTENSIONS:
        return _extract_legacy_office(path)
    return []


# ---------- 切片 ----------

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


def _chunks_from_sections(sections: list[tuple[str, str]], source_name: str, uploaded: bool) -> list[dict]:
    """把文档提取出的 [(小节标题, 正文)] 切成检索片段。"""
    chunks: list[dict] = []
    prefix = "上传资料" if uploaded else "课程讲义"
    stem = Path(source_name).stem
    for sec_title, body in sections:
        lines = [line.rstrip() for line in body.splitlines() if line.strip()]
        for start in range(0, len(lines), 30):
            part = "\n".join(lines[start : start + 30])
            title = sec_title if start == 0 else f"{sec_title} · 续 {start // 30 + 1}"
            chunks.append(
                {
                    "source": source_name,
                    "title": title,
                    "text": f"# {stem}\n## {title}\n{part}",
                    "origin": prefix,
                }
            )
    return chunks


def load_chunks() -> list[dict]:
    """加载所有内置讲义与上传资料，返回切片列表；解析问题记录到 PARSE_WARNINGS。"""
    chunks: list[dict] = []
    warnings: list[str] = []
    for path in _iter_knowledge_files():
        uploaded = path.parent == UPLOADS_DIR
        ext = path.suffix.lower()
        if uploaded and ext in EXECUTABLE_EXTENSIONS:
            # 双保险：即便有人手动把可执行文件拷进 uploads/，也不参与检索、更不会被执行
            continue
        if ext == ".md":
            chunks.extend(_chunks_from_markdown(path, uploaded))
        elif ext in DOCUMENT_EXTENSIONS:
            try:
                sections = _extract_document(path)
                new_chunks = _chunks_from_sections(sections, path.name, uploaded)
                if not new_chunks:
                    warnings.append(f"{path.name}：未提取到可检索文本（可能是扫描版或纯图片）")
                    if ext in LEGACY_EXTENSIONS:
                        warnings[-1] += "；旧版二进制格式建议另存为 .pptx/.docx/.xlsx"
                chunks.extend(new_chunks)
            except Exception as exc:
                warnings.append(f"{path.name}：解析失败（{exc}）")
        else:
            chunks.extend(_chunks_from_plain(path, uploaded))
    PARSE_WARNINGS[:] = warnings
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
    print(f"已加载 {len(CHUNKS)} 个知识片段（内置讲义 + 上传资料）")
    if PARSE_WARNINGS:
        print("解析提示：")
        for w in PARSE_WARNINGS:
            print("  -", w)
    print()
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
