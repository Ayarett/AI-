#!/usr/bin/env python3
"""Добавляет текст официального документа (типовая учебная программа и т.п.) в базу знаний data/knowledge.json.

Пример:
  python3 tools/add_source.py programma_matem_5.txt --subject math --grades 5 --lang ru \
      --title "Типовая учебная программа по математике, 5–6 классы" --url https://adilet.zan.kz/...

--subject  id предмета из data/curriculum.json (например math, alg, kaz, hist ...)
--grades   классы через запятую: 5  или  5,6
Принимает .txt/.md (или .pdf, если установлен pdftotext). Файл режется на фрагменты по ~1200 символов;
заголовок раздела определяется по коротким строкам без точки в конце. Повторный запуск с тем же --title заменяет старые записи.
"""
import argparse, json, os, re, subprocess, sys
ap = argparse.ArgumentParser()
ap.add_argument("file"); ap.add_argument("--subject", required=True); ap.add_argument("--grades", required=True)
ap.add_argument("--lang", default="ru"); ap.add_argument("--title", required=True); ap.add_argument("--url", default="")
a = ap.parse_args()
base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")
cur = json.load(open(os.path.join(base, "curriculum.json"), encoding="utf-8"))
if a.subject not in [s["id"] for s in cur["subjects"]]:
    sys.exit("Неизвестный предмет %r. Доступные: %s" % (a.subject, ", ".join(s["id"] for s in cur["subjects"])))
grades = [int(x) for x in a.grades.split(",") if x.strip()]
if a.file.lower().endswith(".pdf"): text = subprocess.run(["pdftotext", "-layout", a.file, "-"], capture_output=True, text=True, check=True).stdout
else: text = open(a.file, encoding="utf-8").read()
def is_heading(l): return 3 <= len(l) <= 90 and not l.endswith((".", ";", ",")) and len(l.split()) <= 12
entries, section, topic, buf, n = [], "", "", "", 0
def flush():
    global buf, n
    t = re.sub(r"[ \t]+", " ", buf).strip()
    if len(t) > 40:
        n += 1; entries.append({"id": "%s-%s-%d" % (a.subject, "_".join(map(str, grades)), n), "subject": a.subject, "grades": grades, "lang": a.lang,
            "section": section, "topic": topic or section, "text": t, "source_title": a.title, "source_url": a.url})
    buf = ""
prev_blank = True
for raw in text.splitlines():
    l = raw.strip()
    if not l: buf += "\n"; prev_blank = True; continue
    m = re.match(r"^(раздел|бөлім|section)\s*[:.]?\s*(.+)$", l, re.I)
    if m: flush(); section = m.group(2).strip(); topic = ""; prev_blank = False; continue
    if is_heading(l) and (prev_blank or not buf.strip()):
        flush(); topic = l; prev_blank = False; continue
    prev_blank = False
    buf += l + "\n"
    if len(buf) >= 1200: flush()
flush()
path = os.path.join(base, "knowledge.json")
kb = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"version": 1, "entries": []}
kb["entries"] = [e for e in kb["entries"] if e.get("source_title") != a.title] + entries
json.dump(kb, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("Добавлено фрагментов: %d (всего в базе: %d)" % (len(entries), len(kb["entries"])))
