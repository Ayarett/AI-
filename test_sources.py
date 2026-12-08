import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

BASE = Path(__file__).resolve().parent
os.environ["KB_PATH"] = str(BASE / "data" / "knowledge.json")
sys.path.insert(0, str(BASE))

import server
from tools.import_tup import parse_document


def check(name, condition):
    print(("PASS " if condition else "FAIL ") + name)
    if not condition:
        raise SystemExit(1)


catalog = json.loads((BASE / "data" / "tup_catalog.json").read_text(encoding="utf-8"))
knowledge = json.loads((BASE / "data" / "knowledge.json").read_text(encoding="utf-8"))
entries = knowledge["entries"]
check("knowledge base is populated", len(entries) > 0)
check("every fragment has official metadata", all(
    e.get("source_verified") is True
    and e.get("document_id") == "V2200029767"
    and re.fullmatch(r"[0-9a-f]{64}", e.get("source_sha256", ""))
    and e.get("text")
    and e.get("official_heading")
    for e in entries
))
check("every source URL uses official Adilet", all(
    urlparse(e["source_url"]).hostname in ("adilet.zan.kz", "old.adilet.zan.kz")
    for e in entries
))

coverage = {
    (e["subject"], e["lang"], grade, tuple(e.get("profiles", [])))
    for e in entries
    for grade in e["grades"]
}
expected = {
    (mapping["subject"], lang, grade, tuple(mapping.get("profiles", [])))
    for mapping in catalog["programs"]
    for lang in mapping["study_langs"]
    for grade in mapping["grades"]
}
check("all catalog subject/grade/language/profile mappings are populated", expected <= coverage)

check("Russian-medium Kazakh language preserves the Kazakh source", any(
    e["subject"] == "kaz2" and e["lang"] == "ru" and e["annex"] == 11
    and e["source_language"] == "kk" and "/kaz/docs/V2200029767#" in e["source_url"]
    for e in entries
))
check("Russian-medium chemistry preserves the Kazakh source", any(
    e["subject"] == "chem" and e["lang"] == "ru" and e["annex"] == 58
    and e["source_language"] == "kk" and "/kaz/docs/V2200029767#" in e["source_url"]
    for e in entries
))

sample = next(e for e in entries if e["subject"] == "math" and e["lang"] == "ru" and 5 in e["grades"])
hits, has = server.retrieve("math", 5, sample["topic"], sample["text"], "ru")
check("production search retrieves an official grade-matched source", has and bool(hits))
check("profile filter distinguishes senior English programs", {
    e["annex"] for e in server.entries_for("eng_hs", 10, "ru", "stem")
} == {98})

sample_html = """
<title>Приказ об утверждении типовых учебных программ</title>
V2200029767
<table><tr><td><a name="z1"></a>Приложение 1 от 16 сентября 2022 года № 399</td></tr></table>
<h3>Типовая учебная программа по учебному предмету "Математика" для 1 класса</h3>
<p>Цель обучения</p>
<table><tr><td><a name="z2"></a>Приложение 2 от 16 сентября 2022 года № 399</td></tr></table>
<h3>Типовая учебная программа по учебному предмету "Русский язык" для 1 класса</h3>
"""
_, parsed = parse_document(sample_html, "ru")
check("importer detects annex titles without heading IDs", parsed["1"]["heading"].startswith(
    'Типовая учебная программа по учебному предмету "Математика"'
))
