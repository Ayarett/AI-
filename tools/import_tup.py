#!/usr/bin/env python3
"""Import the app's mapped, current TUP annexes directly from official Adilet HTML."""
import argparse
import hashlib
import html
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CATALOG_PATH = os.path.join(BASE, "data", "tup_catalog.json")
CURRICULUM_PATH = os.path.join(BASE, "data", "curriculum.json")
KB_PATH = os.environ.get("KB_PATH", os.path.join(BASE, "data", "knowledge.json"))
DOC_ID = "V2200029767"
ORDER_TITLE = {"kk": "үлгілік оқу бағдарлам", "ru": "типовых учебных программ"}
ADILET_LANG = {"kk": "kaz", "ru": "rus"}
MAX_CHARS = 1200


class TextBlocks(HTMLParser):
    """Keep legal paragraphs and headings as separate searchable blocks."""

    BLOCK_TAGS = {"h1", "h2", "h3", "h4", "p", "li", "tr", "br"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.current = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK_TAGS:
            if self.current:
                self._flush()
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in self.BLOCK_TAGS:
            self._flush()
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        text = re.sub(r"\s+", " ", data).strip()
        if text:
            self.current.append(text)

    def close(self):
        super().close()
        self._flush()

    def _flush(self):
        text = re.sub(r"\s+", " ", " ".join(self.current)).strip()
        if text:
            self.blocks.append(text)
        self.current = []


def parse_document(html_text, language):
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", html_text)
    page_title = clean_inline(title_match.group(1)) if title_match else ""
    if DOC_ID not in html_text or ORDER_TITLE[language] not in page_title.lower():
        raise ValueError("The downloaded page is not the expected Adilet order %s" % DOC_ID)

    markers = []
    marker_re = re.compile(r'(?is)<a\s+name=["\']z\d+["\']\s*>\s*</a>(?P<body>.*?)(?=</td>)')
    for marker in marker_re.finditer(html_text):
        body = clean_inline(marker.group("body"))
        if language == "kk":
            if not re.search(r"2022 жылғы 16 қыркүйектегі № 399", body, re.I):
                continue
            number_match = re.search(r"(?<!\d)(\d+(?:-\d+)?)\s*[-–]\s*қосымша\b", body, re.I)
        else:
            if not re.search(r"от 16 сентября 2022 года № 399", body, re.I):
                continue
            number_match = re.search(r"\bприложение\s+(\d+(?:-\d+)?)\b", body, re.I)
        if not number_match:
            continue
        anchor = re.search(r'name=["\'](z\d+)["\']', marker.group(0), re.I).group(1)
        markers.append({
            "number": number_match.group(1),
            "anchor": anchor,
            "start": marker.start(),
            "end": marker.end(),
        })

    annexes = {}
    programs = {}
    for index, marker in enumerate(markers):
        number = marker["number"]
        if number in annexes:
            continue
        following = markers[index + 1]["start"] if index + 1 < len(markers) else len(html_text)
        fragment = html_text[marker["end"]:following]
        heading_match = re.search(r"(?is)<h3\b[^>]*>(.*?)</h3>", fragment)
        if not heading_match:
            continue
        heading = clean_inline(heading_match.group(1))
        annexes[number] = marker
        programs[number] = {
            "anchor": marker["anchor"],
            "heading": heading,
            "fragment": fragment,
        }
    return page_title, programs


def clean_inline(value):
    value = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", value)
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def fetch_page(language):
    url = "https://old.adilet.zan.kz/%s/docs/%s" % (ADILET_LANG[language], DOC_ID)
    request = urllib.request.Request(url, headers={"User-Agent": "AI-Ustaz-TUP-import/1.0"})
    with urllib.request.urlopen(request, timeout=180) as response:
        final_url = response.geturl()
        parsed = urlparse(final_url)
        if parsed.hostname not in ("old.adilet.zan.kz", "adilet.zan.kz"):
            raise ValueError("Adilet redirected to an unexpected host: %s" % parsed.hostname)
        if DOC_ID not in parsed.path:
            raise ValueError("Adilet redirected to an unexpected document: %s" % final_url)
        content = response.read().decode("utf-8")
    return final_url, content


def read_html(language, snapshot):
    if not snapshot:
        return fetch_page(language)
    with open(snapshot, encoding="utf-8") as source:
        content = source.read()
    return "https://old.adilet.zan.kz/%s/docs/%s" % (ADILET_LANG[language], DOC_ID), content


def fragment_blocks(fragment):
    parser = TextBlocks()
    parser.feed(fragment)
    parser.close()
    return parser.blocks


def is_heading(text):
    if len(text) > 100 or text.endswith((".", ";", ",", ":")):
        return False
    return bool(re.match(r"^(глава|параграф|раздел|система целей обучения|долгосрочный план)\b", text, re.I))


def validate_mapping(item, mapping, source_language, curriculum):
    subject = curriculum[mapping["subject"]]
    title = item["heading"].lower()
    labels = [part.strip().lower() for part in re.split(r"[,;/]", subject[source_language])]
    aliases = {
        "read": {"kk": ["әдебиеттік оқу"], "ru": ["литературное чтение"]},
    }
    labels.extend(aliases.get(mapping["subject"], {}).get(source_language, []))
    if not any(label and label in title for label in labels):
        raise ValueError(
            "Annex %s heading does not match subject %s: %s"
            % (mapping["annex"], mapping["subject"], item["heading"])
        )

    grade_positions = [
        position for word in ("класс", "сынып", "сыныб")
        if (position := title.find(word)) >= 0
    ]
    if not grade_positions:
        raise ValueError(
            "Annex %s heading has no verifiable grade range: %s"
            % (mapping["annex"], item["heading"])
        )
    prefix = title[:min(grade_positions)]
    numbers = re.findall(r"\d+", prefix)
    if not numbers:
        raise ValueError(
            "Annex %s heading has no verifiable grade range: %s"
            % (mapping["annex"], item["heading"])
        )
    grade_range = re.search(r"(\d+)\s*-\s*(\d+)", prefix)
    if grade_range:
        low, high = int(grade_range.group(1)), int(grade_range.group(2))
    else:
        low = high = int(numbers[-1])
    if not all(low <= grade <= high for grade in mapping["grades"]):
        raise ValueError(
            "Annex %s heading grades %s-%s do not cover %s"
            % (mapping["annex"], low, high, mapping["grades"])
        )
    profiles = set(mapping.get("profiles", []))
    profile_terms = {
        "stem": {
            "kk": ("жаратылыстану-математ",),
            "ru": ("естественно-математ",),
        },
        "humanities": {
            "kk": ("қоғамдық-гуманитар",),
            "ru": ("общественно-гуманитар",),
        },
    }
    for profile, languages in profile_terms.items():
        present = any(term in title for term in languages[source_language])
        if present and profile not in profiles:
            raise ValueError(
                "Annex %s heading includes the %s profile, absent from catalog"
                % (mapping["annex"], profile)
            )
        if len(profiles) == 1 and profile in profiles and not present:
            raise ValueError(
                "Annex %s heading does not confirm the %s profile"
                % (mapping["annex"], profile)
            )


def split_text(text, limit=MAX_CHARS):
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def make_entries(program, mapping, study_language, source_language, doc_hash, catalog, curriculum):
    number = str(mapping["annex"])
    if number not in program:
        raise ValueError("Official Adilet page has no program for annex %s" % number)
    item = program[number]
    validate_mapping(item, mapping, source_language, curriculum)
    fragment = item["fragment"]
    blocks = fragment_blocks(fragment)
    if not blocks:
        raise ValueError("Annex %s contains no extractable text" % number)

    out = []
    section = "Приложение %s" % number
    topic = item["heading"]
    sequence = 0
    applicability = {
        "subject": mapping["subject"],
        "grades": mapping["grades"],
        "lang": study_language,
        "profiles": mapping.get("profiles", []),
    }
    if mapping["subject"] not in curriculum:
        raise ValueError("Catalog references unknown app subject %s" % mapping["subject"])

    pending = []
    pending_size = 0

    def flush():
        nonlocal pending, pending_size, sequence
        if not pending:
            return
        for chunk in split_text(" ".join(pending)):
            sequence += 1
            out.append({
                "id": "%s-a%s-%s-%d" % (mapping["subject"], number, study_language, sequence),
                **applicability,
                "section": section,
                "topic": topic,
                "text": chunk,
                "source_title": "%s, приложение %s: %s" % (
                    catalog["document"]["title"], number, item["heading"]
                ),
                "source_url": "%s#%s" % (
                    catalog["document"]["legacy_url"].replace("/rus/", "/%s/" % ADILET_LANG[source_language]),
                    item["anchor"],
                ),
                "source_language": source_language,
                "document_id": catalog["document"]["adilet_id"],
                "document_title": catalog["document"]["title"],
                "order_number": catalog["document"]["order_number"],
                "order_date": catalog["document"]["order_date"],
                "registry_number": catalog["document"]["registry_number"],
                "annex": int(number),
                "official_heading": item["heading"],
                "source_sha256": doc_hash,
                "source_verified": True,
            })
        pending = []
        pending_size = 0

    for block in blocks:
        if is_heading(block):
            flush()
            section = block
            topic = block
        elif len(block) <= 100 and not block.endswith((".", ";", ",", ":")):
            topic = block
        if pending and pending_size + len(block) + 1 > MAX_CHARS:
            flush()
        if len(block) > MAX_CHARS:
            flush()
            pending.append(block)
            pending_size = len(block)
            flush()
        else:
            pending.append(block)
            pending_size += len(block) + 1
    flush()
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html-kk", help="Use a locally saved official Kazakh Adilet page")
    parser.add_argument("--html-ru", help="Use a locally saved official Russian Adilet page")
    parser.add_argument("--dry-run", action="store_true", help="Validate and count without writing the knowledge base")
    args = parser.parse_args()

    with open(CATALOG_PATH, encoding="utf-8") as source:
        catalog = json.load(source)
    with open(CURRICULUM_PATH, encoding="utf-8") as source:
        curriculum = json.load(source)
    curriculum = {subject["id"]: subject for subject in curriculum["subjects"]}
    existing = {"version": 1, "entries": []}
    if os.path.exists(KB_PATH):
        with open(KB_PATH, encoding="utf-8") as source:
            existing = json.load(source)
    if not isinstance(existing.get("entries"), list):
        raise ValueError("knowledge.json must contain an entries array")

    imported = []
    pages = {}
    for language in ("kk", "ru"):
        snapshot = getattr(args, "html_" + language)
        url, page = read_html(language, snapshot)
        host = urlparse(url).hostname
        if host not in ("old.adilet.zan.kz", "adilet.zan.kz"):
            raise ValueError("Source must be on the official Adilet domain")
        page_title, programs = parse_document(page, language)
        pages[language] = {
            "title": page_title,
            "programs": programs,
            "digest": hashlib.sha256(page.encode("utf-8")).hexdigest(),
        }

    for study_language in ("kk", "ru"):
        mappings = [item for item in catalog["programs"] if study_language in item["study_langs"]]
        for mapping in mappings:
            number = str(mapping["annex"])
            source_language = study_language
            if number not in pages[source_language]["programs"]:
                fallback = "kk" if study_language == "ru" else "ru"
                if number not in pages[fallback]["programs"]:
                    raise ValueError(
                        "Official Adilet pages have no program for annex %s" % number
                    )
                source_language = fallback
            imported.extend(make_entries(
                pages[source_language]["programs"], mapping, study_language,
                source_language, pages[source_language]["digest"], catalog, curriculum,
            ))
        print("%s: %d subject/grade mappings validated" % (study_language, len(mappings)))

    preserved = [
        entry for entry in existing["entries"]
        if entry.get("document_id") != catalog["document"]["adilet_id"]
    ]
    merged = preserved + imported
    print("New verified fragments: %d; preserved other documents: %d" % (len(imported), len(preserved)))
    if args.dry_run:
        print("Dry run; knowledge base was not changed.")
        return
    destination = os.path.dirname(KB_PATH)
    os.makedirs(destination, exist_ok=True)
    temporary = KB_PATH + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as output:
        json.dump({"version": 1, "entries": merged}, output, ensure_ascii=False, indent=1)
        output.write("\n")
    os.replace(temporary, KB_PATH)
    print("Updated %s with %d fragments." % (KB_PATH, len(merged)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print("TUP import failed: %s" % error, file=sys.stderr)
        sys.exit(1)
