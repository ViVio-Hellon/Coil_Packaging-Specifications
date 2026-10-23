"""CSV の読込・保存（マスタ整備用）。"""
from __future__ import annotations

import csv
import io
import os
import re
import time
from pathlib import Path
from typing import List, Tuple

ENCODING_LABELS = {"utf-8-sig": "UTF-8（BOM付き）", "utf-8": "UTF-8", "cp932": "Shift_JIS（cp932）"}


def decode_bytes(data: bytes) -> Tuple[str, str]:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig"), "utf-8-sig"
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return data.decode("cp932"), "cp932"
    except UnicodeDecodeError as exc:
        raise ValueError("文字コードを判定できません（UTF-8 / Shift_JIS 以外の可能性）: %s" % exc)


def parse_csv(text: str) -> List[List[str]]:
    return [row for row in csv.reader(io.StringIO(text, newline=""))]


def to_csv_text(rows: List[List[str]]) -> str:
    width = max((len(r) for r in rows), default=0)
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    for r in rows:
        writer.writerow(list(r) + [""] * (width - len(r)))
    return buf.getvalue()


def safe_stem(name: str) -> str:
    stem = Path(name).stem or "sheet"
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", stem).strip(" .")
    return stem[:80] or "sheet"


def save_csv(rows: List[List[str]], out_dir: Path, source_name: str, encoding: str) -> Tuple[Path, str, List[str]]:
    """サーバー側フォルダーへ保存する（ブラウザーのダウンロードは使わない）。"""
    warnings: List[str] = []
    text = to_csv_text(rows)
    try:
        data = text.encode(encoding)
    except UnicodeEncodeError:
        warnings.append("元の文字コード（%s）で表せない文字があるため UTF-8（BOM付き）で保存しました" %
                        ENCODING_LABELS.get(encoding, encoding))
        encoding = "utf-8-sig"
        data = text.encode(encoding)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = "%s_整備済_%s.csv" % (safe_stem(source_name), time.strftime("%Y%m%d_%H%M%S"))
    path = out_dir / name
    n = 1
    while path.exists():
        n += 1
        path = out_dir / name.replace(".csv", "_%d.csv" % n)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fp:
        fp.write(data)
    os.replace(tmp, path)
    return path, encoding, warnings
