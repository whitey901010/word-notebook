#!/usr/bin/env python3
"""从 ECDICT (https://github.com/skywind3000/ECDICT, MIT) 生成内置离线词库。

用法: 先下载 ecdict.csv 到本目录或 /tmp，再运行:
    python3 tools/build_dict.py [ecdict.csv 路径]
输出: app/dict.json.gz —— [word, phonetic, 中文释义, 考试标签, 词频排名, 英文释义] 数组。
只保留词频前 60000 或带考试标签的词（约 4.1 万条，压缩后约 1.3MB）。
"""
import csv, gzip, json, re, sys
from pathlib import Path

src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/ecdict.csv")
out = Path(__file__).resolve().parent.parent / "app" / "dict.json.gz"
rows = []
with src.open(encoding="utf-8") as f:
    for r in csv.DictReader(f):
        w = r["word"].strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z\-']*", w):
            continue
        frq = int(r["frq"] or 0)
        tag = r["tag"].strip()
        if not (0 < frq <= 60000 or tag):
            continue
        tr = r["translation"].replace("\\n", "\n").strip()
        lines = [l.strip() for l in tr.split("\n")
                 if l.strip() and not l.strip().startswith("[")]
        tr = " / ".join(lines).replace(", ", "；").replace(",", "；")
        if not tr:
            continue
        definition = r["definition"].replace("\\n", "\n").strip()
        dlines = [l.strip() for l in definition.split("\n") if l.strip()]
        definition = "; ".join(dlines[:2])[:240]
        rows.append([w.lower(), r["phonetic"].strip(), tr, tag, frq, definition])
data = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
out.write_bytes(gzip.compress(data, 9))
print(f"{len(rows)} entries -> {out} ({out.stat().st_size/1048576:.2f} MB)")
