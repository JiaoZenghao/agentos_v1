"""Turn a supported office document into ordered, citable pieces of text."""

import io
import shutil
import subprocess
import zipfile
from pathlib import Path

from PIL import Image, ImageOps

EXTENSIONS = {".txt", ".md", ".csv", ".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".tiff"}
MAX_TEXT = 2_000_000
MAX_PAGES = 200


def _ocr(image: Image.Image) -> str:
    if image.width * image.height > 24_000_000:
        raise ValueError("图像分辨率超过限制")
    executable = shutil.which("tesseract")
    if executable is None:
        raise ValueError("扫描件识别需要安装 Tesseract")
    import os

    image = ImageOps.exif_transpose(image).convert("RGB")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    result = subprocess.run(
        [executable, "stdin", "stdout", "-l", os.environ.get("OCR_LANG", "eng")],
        input=buf.getvalue(),
        capture_output=True,
        timeout=90,
        check=False,
    )
    if result.returncode:
        raise ValueError("OCR 无法识别该图像，请检查语言包")
    return result.stdout.decode("utf-8").strip()


def _office_archive(data: bytes) -> io.BytesIO:
    stream = io.BytesIO(data)
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        if len(entries) > 4096 or sum(i.file_size for i in entries) > 32 * 1024**2:
            raise ValueError("Office 文档解压后超过限制")
    stream.seek(0)
    return stream


def _pieces(data: bytes, ext: str):
    if ext in {".txt", ".md", ".csv"}:
        for i, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
            if line.strip():
                yield f"第 {i} 段", line
    elif ext == ".pdf":
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass or len(doc) > MAX_PAGES:
                raise ValueError("PDF 已加密或超过页数限制")
            for index, page in enumerate(doc, 1):
                text = page.get_text().strip()
                if not text:
                    scale = min(2.0, 2400 / max(page.rect.width, page.rect.height, 1))
                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(scale, scale), alpha=False, colorspace=pymupdf.csRGB
                    )
                    text = _ocr(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
                yield f"第 {index} 页", text
    elif ext == ".docx":
        from docx import Document

        doc = Document(_office_archive(data))
        for i, paragraph in enumerate(doc.paragraphs, 1):
            yield f"第 {i} 段", paragraph.text
        for i, table in enumerate(doc.tables, 1):
            for j, row in enumerate(table.rows, 1):
                yield f"表 {i} 第 {j} 行", " | ".join(cell.text for cell in row.cells)
    elif ext == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(_office_archive(data), read_only=True, data_only=True)
        try:
            for sheet in book.worksheets:
                if (sheet.max_row or 0) > 50000 or (sheet.max_column or 0) > 256:
                    raise ValueError("工作表超过行列限制")
                for i, row in enumerate(sheet.values, 1):
                    yield (
                        f"{sheet.title} 第 {i} 行",
                        " | ".join(str(cell) for cell in row if cell is not None),
                    )
        finally:
            book.close()
    else:
        with Image.open(io.BytesIO(data)) as img:
            yield "第 1 页", _ocr(img)


def parse_document(data: bytes, filename: str) -> list[tuple[str, str]]:
    ext = Path(filename).suffix.lower()
    if ext not in EXTENSIONS:
        raise ValueError("不支持的文件格式")
    pieces = []
    size = 0
    for location, text in _pieces(data, ext):
        text = text.strip()
        if text:
            size += len(text)
            if size > MAX_TEXT or len(pieces) >= 50000:
                raise ValueError("文档正文超过限制")
            pieces.append((location, text))
    if not pieces:
        raise ValueError("文件中没有可识别的文字")
    return pieces
