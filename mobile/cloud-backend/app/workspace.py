"""Workspace-relative paths and bounded artifact previews."""
import csv
import io
from itertools import islice
from pathlib import Path, PureWindowsPath


def workspace_path(root: Path, rel: str) -> Path:
    win = PureWindowsPath(rel)
    if win.anchor or ".." in win.parts or ":" in rel or "\x00" in rel:
        raise ValueError("仅允许工作区内的相对路径")
    target = root.resolve()
    for part in Path(rel).parts:
        target /= part
        if target.is_symlink() or target.is_junction():
            raise ValueError("不支持链接路径")
    target = target.resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError("工作区路径越界")
    return target


def tree(root: Path, subdir: str, registered: set[str], recursive=False) -> list[dict]:
    base = workspace_path(root, subdir)
    if not base.is_dir():
        return []
    result = []
    for path in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if path.is_symlink() or path.is_junction() or path.name == ".tmp_agent_script.py":
            continue
        rel = path.relative_to(root.resolve()).as_posix()
        folder = path.is_dir()
        item = {"name": path.name, "rel_path": rel, "is_dir": folder, "registered": rel in registered,
                "size_bytes": 0 if folder else path.stat().st_size}
        if folder and recursive:
            item["children"] = tree(root, rel, registered, True)
        result.append(item)
    return result


def preview(path: Path, brief=False) -> dict:
    ext = path.suffix.lower()
    rows = 5 if brief else 50
    limit = 400 if brief else 30000
    if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
        from PIL import Image
        with Image.open(path) as image:
            return {"type": "image", "text": f"{image.format} · {image.width} × {image.height}"}
    if ext in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            sheet = book.worksheets[0]
            values = sheet.iter_rows(max_row=rows, max_col=min(sheet.max_column or 50, 50), values_only=True)
            table = [[str(x)[:500] if x is not None else "" for x in row] for row in values]
            return {"type": "table", "sheets": book.sheetnames, "rows": table,
                    "text": ("、".join(book.sheetnames) + "\n" + "\n".join(" | ".join(r) for r in table))[:limit]}
        finally:
            book.close()
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(path)
        try:
            text = "\n".join(p.extract_text() or "" for p in islice(reader.pages, 1 if brief else 10))
        finally:
            reader.close()
    elif ext == ".docx":
        from docx import Document
        text = "\n".join(p.text for p in Document(path).paragraphs)
    elif ext in {".md", ".markdown", ".py", ".txt", ".csv", ".tsv", ".json", ".js", ".ts", ".html",
                 ".xml", ".css", ".yml", ".yaml", ".log", ".sql", ".java", ".kt", ".sh", ".ics"}:
        with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
            text = stream.read(150000 if ext in {".csv", ".tsv"} else limit)
        if ext in {".csv", ".tsv"}:
            values = csv.reader(io.StringIO(text), delimiter="," if ext == ".csv" else "\t")
            return {"type": "table", "text": text[:limit],
                    "rows": [[x[:500] for x in r[:50]] for r in islice(values, rows)]}
    else:
        return {"type": "file", "text": "该格式请下载原文件查看"}
    return {"type": "text", "text": text[:limit] or "未提取到可预览文字"}


def excerpt(path: Path) -> str:
    try:
        return preview(path, brief=True)["text"][:400]
    except Exception:
        # Uploads remain usable even if the file is encrypted or malformed.
        return "无法提取摘要，请下载查看"
