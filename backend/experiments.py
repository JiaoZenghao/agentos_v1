"""Descriptive statistics for an uploaded UTF-8 experiment table."""

import csv
import math
import statistics
from dataclasses import dataclass, field
from io import StringIO

from fastapi import APIRouter, Depends, HTTPException, UploadFile

from .platform_core import context

router = APIRouter(prefix="/experiments", dependencies=[Depends(context)])
MAX_BYTES = 1024 * 1024
MAX_ROWS = 10000
MAX_COLUMNS = 64


@dataclass
class Column:
    name: str
    numeric: list[float] = field(default_factory=list)
    missing: int = 0
    text: int = 0

    def add(self, cell: str):
        value = cell.strip()
        if not value:
            self.missing += 1
            return
        try:
            number = float(value)
        except ValueError:
            self.text += 1
            return
        if not math.isfinite(number):
            raise HTTPException(422, f"列「{self.name}」包含超出范围的数字或非有限值。")
        self.numeric.append(number)

    def summary(self):
        values = self.numeric
        return {
            "name": self.name,
            "numeric_count": len(values),
            "missing_count": self.missing,
            "text_count": self.text,
            "minimum": min(values) if values else None,
            "mean": statistics.mean(values) if values else None,
            "maximum": max(values) if values else None,
        }


@router.post("/analyze")
def analyze(file: UploadFile):
    raw = file.file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(413, "CSV 文件最大为 1 MiB。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "请上传 UTF-8 编码的 CSV 文件。") from None
    if "\x00" in text:
        raise HTTPException(422, "CSV 文件包含空字符。")

    reader = csv.reader(StringIO(text, newline=""), strict=True)
    try:
        header = [name.strip() for name in next(reader, [])]
        if not 1 <= len(header) <= MAX_COLUMNS:
            raise HTTPException(422, f"首行必须包含 1 至 {MAX_COLUMNS} 个列名。")
        if not all(header) or len(set(header)) != len(header):
            raise HTTPException(422, "列名不能为空或重复。")
        columns = [Column(name) for name in header]
        count = 0
        for row in reader:
            if not row:
                continue
            count += 1
            if count > MAX_ROWS:
                raise HTTPException(422, f"数据不能超过 {MAX_ROWS} 行。")
            if len(row) != len(header):
                raise HTTPException(422, f"第 {reader.line_num} 行的列数与表头不一致。")
            for column, value in zip(columns, row):
                column.add(value)
    except csv.Error:
        raise HTTPException(422, f"第 {reader.line_num} 行附近的 CSV 格式无效或字段过长。") from None
    if not count:
        raise HTTPException(422, "请至少提供一行实验数据。")
    return {"row_count": count, "columns": [c.summary() for c in columns]}
