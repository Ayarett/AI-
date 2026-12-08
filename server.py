"""AI Ұстаз backend. Run: python3 server.py"""
import json, os, sqlite3, secrets, hashlib, time, re, math, io, traceback, sys, urllib.request, urllib.error, urllib.parse
from collections import Counter
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from http.cookies import SimpleCookie
from google import genai
from google.genai import errors, types
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("DB_PATH", os.path.join(BASE, "data", "app.db"))
KEY = os.environ.get("GEMINI_API_KEY", "")
MODEL = os.environ.get("AI_MODEL", "gemini-3.5-flash-lite")
MODEL_FAST = os.environ.get("AI_MODEL_FAST", MODEL)
FALLBACK_MODEL = os.environ.get("AI_FALLBACK_MODEL", "gemini-3.6-flash")
API_BASE = os.environ.get("GEMINI_API_BASE_URL")
GEMINI = genai.Client(
    api_key=KEY,
    http_options=types.HttpOptions(base_url=API_BASE) if API_BASE else None,
) if KEY else None
CUR = json.load(open(os.path.join(BASE, "data", "curriculum.json"), encoding="utf-8"))
# --- База данных -----------------------------------------------------------
# Если задана переменная DATABASE_URL (строка подключения Postgres, например от Neon),
# данные хранятся там и НЕ пропадают при перезапуске сервера на Render.
# Без DATABASE_URL используется локальный файл SQLite (удобно для разработки и тестов).
DATABASE_URL = os.environ.get("DATABASE_URL", "")
PG = DATABASE_URL.startswith(("postgres://", "postgresql://"))
if PG:
    import psycopg
    from psycopg.rows import dict_row
    IntegrityErrors = (psycopg.IntegrityError,)
else:
    IntegrityErrors = (sqlite3.IntegrityError,)
class Conn:
    def __init__(self):
        if PG: self.c = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        else: self.c = sqlite3.connect(DB); self.c.row_factory = sqlite3.Row
    def execute(self, sql, params=()):
        if PG: sql = sql.replace("?", "%s")
        return self.c.execute(sql, params)
    def insert(self, sql, params=()):
        if PG: return self.execute(sql + " RETURNING id", params).fetchone()["id"]
        return self.execute(sql, params).lastrowid
    def commit(self): self.c.commit()
    def close(self): self.c.close()
def db(): return Conn()
def init():
    pk = "SERIAL PRIMARY KEY" if PG else "INTEGER PRIMARY KEY"; real = "DOUBLE PRECISION" if PG else "REAL"
    c = db()
    for q in (
        "CREATE TABLE IF NOT EXISTS users(id %s, login TEXT UNIQUE, name TEXT, role TEXT, pw TEXT, salt TEXT, profile TEXT, rc TEXT)" % pk,
        "CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid INTEGER, ts %s)" % real,
        "CREATE TABLE IF NOT EXISTS results(id %s, uid INTEGER, ts %s, data TEXT)" % (pk, real),
        "CREATE TABLE IF NOT EXISTS schedule(uid INTEGER PRIMARY KEY, data TEXT)",
        "CREATE TABLE IF NOT EXISTS materials(id %s, uid INTEGER, kind TEXT, title TEXT, body TEXT, ts %s)" % (pk, real)):
        c.execute(q)
    if PG: c.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS rc TEXT")
    else:
        try: c.execute("ALTER TABLE users ADD COLUMN rc TEXT")
        except sqlite3.OperationalError: pass
    c.commit(); c.close()
def hp(p, s): return hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(s), 200000).hex()
HITS = {}
def limited(uid, n=20, per=60):
    t = time.time(); h = [x for x in HITS.get(uid, []) if t - x < per]; h.append(t); HITS[uid] = h; return len(h) > n
def _contents(messages):
    return [
        types.Content(
            role="model" if message["role"] == "assistant" else "user",
            parts=[types.Part.from_text(text=message["content"])],
        )
        for message in messages
    ]

def _model_candidates(model):
    primary = model or MODEL
    return list(dict.fromkeys((primary, FALLBACK_MODEL)))

def _api_error(error):
    code = getattr(error, "code", None)
    message = getattr(error, "message", None) or str(error)
    return "Gemini API error%s: %s" % ((" %s" % code) if code else "", message)

def _can_fallback(error):
    if isinstance(error, errors.APIError):
        code = getattr(error, "code", 0) or 0
        return code in (404, 408, 429) or code >= 500
    return isinstance(error, (urllib.error.URLError, TimeoutError, ConnectionError))

def ai(system, messages, max_tokens=1500, model=None):
    if not KEY: raise RuntimeError("NO_KEY")
    config = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens)
    last_error = None
    candidates = _model_candidates(model)
    for index, candidate in enumerate(candidates):
        try:
            response = GEMINI.models.generate_content(
                model=candidate, contents=_contents(messages), config=config
            )
            if not response.text:
                raise RuntimeError("AI_ERROR: Gemini returned no text")
            return response.text
        except errors.APIError as error:
            last_error = error
            if index + 1 >= len(candidates) or not _can_fallback(error): break
            print("Gemini model %s failed (%s); retrying with %s" % (candidate, error.code, candidates[index + 1]), file=sys.stderr)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            if index + 1 >= len(candidates): break
            print("Gemini model %s transport failed; retrying with %s" % (candidate, candidates[index + 1]), file=sys.stderr)
    raise RuntimeError("AI_ERROR: %s" % _api_error(last_error))

def ai_stream(system, messages, max_tokens=1200, model=None):
    """Генератор кусочков текста: ответ появляется на экране по мере написания."""
    if not KEY: raise RuntimeError("NO_KEY")
    config = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens)
    last_error = None
    candidates = _model_candidates(model)
    for index, candidate in enumerate(candidates):
        emitted = False
        try:
            for response in GEMINI.models.generate_content_stream(
                model=candidate, contents=_contents(messages), config=config
            ):
                if response.text:
                    emitted = True
                    yield response.text
            return
        except errors.APIError as error:
            last_error = error
            if emitted or index + 1 >= len(candidates) or not _can_fallback(error): break
            print("Gemini stream model %s failed (%s); retrying with %s" % (candidate, error.code, candidates[index + 1]), file=sys.stderr)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            if emitted or index + 1 >= len(candidates): break
            print("Gemini stream model %s transport failed; retrying with %s" % (candidate, candidates[index + 1]), file=sys.stderr)
    raise RuntimeError("AI_ERROR: %s" % _api_error(last_error))

# --- База знаний (программы, цели обучения) и поиск по ней ---------------------
# data/knowledge.json содержит проверенные фрагменты ТУП, загруженные с Adilet.
STOP = set("что как это для при или все его она они оно так уже еще был была были есть нет бар жоқ және мен үшін бұл деген қалай".split())
STOP.update("the a an is are was were be to of in on for with and or what how why tell me about please explain".split())
STOP.update("және мен сен ол бұл осы сол бойынша туралы үшін қалай не айт түсіндір".split())
def tok(t): return [w for w in re.findall(r"[0-9a-zа-яёәіңғүұқөһ]{2,}", str(t).lower()) if w not in STOP]
SUFFIXES = tuple(sorted((
    "иями", "ями", "ами", "ого", "его", "ому", "ему", "ыми", "ими", "ее", "ие",
    "ые", "ая", "яя", "ого", "ему", "ыми", "ими", "овать", "евать", "ирование",
    "ение", "ание", "енно", "енно", "авший", "явший", "ивший", "ывший",
    "иями", "ями", "ами", "ого", "его", "ому", "ему", "ыми", "ими", "ться",
    "ешь", "ет", "ют", "ут", "ишь", "ит", "ят", "ать", "ять", "еть", "ить",
    "ать", "ять", "ого", "ему", "ами", "ями", "ах", "ях", "ам", "ям", "ов",
    "ев", "ей", "ью", "ья", "ье", "ая", "яя", "ое", "ее", "ый", "ий", "ой",
    "ом", "ем", "а", "я", "ы", "и", "е", "о", "у", "ю", "ь",
), key=len, reverse=True))
def stem(w):
    for suffix in SUFFIXES:
        if len(w) - len(suffix) >= 3 and w.endswith(suffix):
            return w[:-len(suffix)]
    return w
KB, DF = [], Counter()
def load_kb():
    global KB, DF
    path = os.environ.get("KB_PATH", os.path.join(BASE, "data", "knowledge.json"))
    try:
        with open(path, encoding="utf-8") as source: data = json.load(source)
    except FileNotFoundError:
        print("WARNING: source knowledge base is missing: %s" % path, file=sys.stderr)
        data = {"entries": []}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("Source knowledge base must contain an entries array: %s" % path)
    ents = []
    rejected = 0
    for entry in data["entries"]:
        url = urllib.parse.urlparse(str(entry.get("source_url", "")))
        trusted = (entry.get("source_verified") is True
                   and entry.get("document_id") == "V2200029767"
                   and url.scheme == "https"
                   and url.hostname in ("adilet.zan.kz", "old.adilet.zan.kz")
                   and bool(re.match(r"^/(?:rus|kaz)/docs/V2200029767(?:#z\d+)?$", url.path + (("#" + url.fragment) if url.fragment else ""))))
        if trusted and entry.get("subject") and isinstance(entry.get("grades"), list) and entry.get("text"):
            ents.append(entry)
        else:
            rejected += 1
    if rejected:
        print("WARNING: ignored %d unverified or malformed source fragments from %s" % (rejected, path), file=sys.stderr)
    DF = Counter()
    for e in ents:
        e["_tf"] = Counter(stem(w) for w in tok(e.get("topic", "") + " " + e.get("text", "")))
        e["_tp"] = set(stem(w) for w in tok(e.get("topic", "") + " " + e.get("section", "")))
        DF.update(e["_tf"].keys())
    KB = ents
def subject_id(x):
    x = str(x or "").strip().lower()
    for s_ in CUR["subjects"]:
        if x in (s_["id"].lower(), s_["kk"].lower(), s_["ru"].lower()): return s_["id"]
    return x
def entries_for(sid, grade, lang=None, profile=None):
    out = []
    for e in KB:
        if e.get("subject") != sid or (grade is not None and grade not in e.get("grades", [])):
            continue
        if lang and e.get("lang") != lang:
            continue
        profiles = e.get("profiles", [])
        if profiles and profile not in profiles:
            continue
        out.append(e)
    return out
def first_int(v):
    m = re.search(r"\d+", str(v or "")); return int(m.group()) if m else None
def retrieve(subject, grade, topic, query, lang=None, k=4, profile=None):
    """Возвращает (найденные фрагменты, есть ли вообще материалы программы по предмету и классу)."""
    sid, g = subject_id(subject), first_int(grade)
    pool = entries_for(sid, g, lang, profile)
    if not pool: return [], False
    topic_terms = set(stem(w) for w in tok(topic))
    q = set(stem(w) for w in tok(str(topic) + " " + str(query)))
    if not q: return [], True
    n = len(KB) + 1; scored = []
    for e in pool:
        matching = q.intersection(e["_tf"])
        coverage = len(matching) / len(q)
        topic_match = bool(topic_terms.intersection(e["_tp"]))
        if not matching or (not topic_match and coverage < 0.25): continue
        sc = 0.0
        for w in matching:
            idf = math.log(1 + n / (1 + DF[w])); sc += idf * (1 + math.log(e["_tf"][w])) * (2 if w in e["_tp"] else 1)
        sc *= 0.5 + coverage
        scored.append((sc, e))
    scored.sort(key=lambda x: -x[0])
    return [e for _, e in scored[:k]], True
def src_block(hits):
    return "\n\n".join("[%d] (%s%s; %s)\n%s" % (i + 1, e.get("source_title", "источник"), (", " + e["section"]) if e.get("section") else "", e.get("source_url", ""), e["text"][:1500]) for i, e in enumerate(hits))
def src_meta(hits):
    seen, out = set(), []
    for e in hits:
        k = (e.get("source_title"), e.get("section"), e.get("source_url"))
        if k in seen: continue
        seen.add(k); out.append({"title": e.get("source_title", ""), "section": e.get("section", ""), "url": e.get("source_url", ""),
            "document_id": e.get("document_id", ""), "order_number": e.get("order_number"), "order_date": e.get("order_date"),
            "registry_number": e.get("registry_number"), "annex": e.get("annex")})
    return out
def grounding(subject, grade, topic, query, lang, ui, profile=None):
    """Готовит блок правил и источников для запроса к ИИ + заметку для ученика."""
    hits, has = retrieve(subject, grade, topic, query, lang, profile=profile)
    if hits:
        rules = ("ПРАВИЛА ДОСТОВЕРНОСТИ. Факты, определения, формулы и учебные цели бери ТОЛЬКО из блока ИСТОЧНИКИ; после каждого утверждения из источника ставь ссылку вида [1]. "
                 "Если в источниках ответа нет, прямо скажи «В материалах программы этого нет» и не добавляй неподтверждённое пояснение. "
                 "Никогда не выдумывай источники, пункты, цитаты и документы.\n\nИСТОЧНИКИ:\n" + src_block(hits))
        return rules, hits, None
    if has:
        rules = ("ПРАВИЛА ДОСТОВЕРНОСТИ. В материалах программы по этому вопросу ничего не найдено. Не выдумывай: прямо скажи «В материалах программы этого нет», "
                 "а затем дай только то общее пояснение, в котором уверен, пометив его «(вне программы, проверьте по учебнику)». Не называй источники.")
        return rules, [], {"kk": "Бағдарлама материалдарында бұл сұрақ табылмады.", "ru": "В материалах программы по этому вопросу ничего не найдено."}[ui]
    rules = ("ПРАВИЛА ДОСТОВЕРНОСТИ. Материалов программы по этому предмету и классу в базе нет. Отвечай только то, в чём уверен; если не уверен — скажи об этом; "
             "не выдумывай факты, источники, пункты программы и цитаты; не называй источников.")
    return rules, [], {"kk": "Бұл пән бойынша бағдарлама материалдары базада әлі жоқ: жауап жалпы білімге негізделген, оқулықпен тексеріңіз.",
                       "ru": "По этому предмету в базе пока нет материалов программы: ответ основан на общих знаниях, проверьте по учебнику."}[ui]

# --- Презентации (.pptx) ---------------------------------------------------------
def parse_slides(body):
    deck, slides, cur = "", [], None
    for line in str(body).splitlines():
        sline = line.strip()
        if not sline: continue
        if sline.startswith("# ") and not deck and cur is None: deck = sline[2:].strip(); continue
        if sline.startswith("#"):
            t_ = re.sub(r"^(слайд|slide)\s*\d+\s*[:.\-–—]?\s*", "", sline.lstrip("#").strip(), flags=re.I)
            cur = {"title": t_ or "—", "bullets": [], "notes": ""}; slides.append(cur); continue
        m = re.match(r"^(заметки|заметка|notes?|ескертпе)\s*:\s*(.*)$", sline.strip("*_ "), re.I)
        if m:
            if cur is None: cur = {"title": deck or "—", "bullets": [], "notes": ""}; slides.append(cur)
            cur["notes"] = (cur["notes"] + " " + m.group(2)).strip(); continue
        b = re.sub(r"^([-*•–]|\d+[.)])\s*", "", sline).replace("**", "").strip()
        if not b: continue
        if cur is None: cur = {"title": deck or "—", "bullets": [], "notes": ""}; slides.append(cur)
        cur["bullets"].append(b)
    return deck, slides
def build_pptx(title, body):
    from pptx import Presentation
    from pptx.util import Inches, Pt, Emu
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR
    NAVY, TEAL, SUN, WHITE = RGBColor(0x14, 0x21, 0x3d), RGBColor(0x1f, 0xa3, 0x9a), RGBColor(0xf2, 0xb1, 0x34), RGBColor(255, 255, 255)
    deck, slides = parse_slides(body); deck = deck or title or "AI Ұстаз"
    # длинные слайды делим: не больше 6 пунктов на слайд
    flat = []
    for sl in slides:
        parts = [sl["bullets"][i:i + 6] for i in range(0, max(len(sl["bullets"]), 1), 6)] or [[]]
        for j, p in enumerate(parts): flat.append({"title": sl["title"] + (" (2)" if j else ""), "bullets": p, "notes": sl["notes"] if j == 0 else ""})
    flat = flat[:40]
    prs = Presentation(); prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    def style(tf, size, color, bold=False):
        for p in tf.paragraphs:
            for r in p.runs: r.font.size = Pt(size); r.font.color.rgb = color; r.font.bold = bold; r.font.name = "Calibri"
    def bg(sl, color): sl.background.fill.solid(); sl.background.fill.fore_color.rgb = color
    def rect(sl, x, y, w, h, color):
        r = sl.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h)); r.fill.solid(); r.fill.fore_color.rgb = color; r.line.fill.background(); return r
    s0 = prs.slides.add_slide(prs.slide_layouts[0]); bg(s0, NAVY)
    rect(s0, 0, 0, 0.35, 7.5, SUN); rect(s0, 0.35, 0, 0.12, 7.5, TEAL)
    t0, st0 = s0.shapes.title, s0.placeholders[1]
    t0.left, t0.top, t0.width, t0.height = Inches(1.2), Inches(2.3), Inches(11), Inches(2.2)
    t0.text = deck; t0.text_frame.word_wrap = True; t0.text_frame.vertical_anchor = MSO_ANCHOR.BOTTOM
    for p in t0.text_frame.paragraphs: p.alignment = 1
    style(t0.text_frame, 44 if len(deck) < 60 else 34, WHITE, True)
    st0.left, st0.top, st0.width, st0.height = Inches(1.2), Inches(4.7), Inches(11), Inches(1)
    st0.text = "AI Ұстаз"
    for p in st0.text_frame.paragraphs: p.alignment = 1
    style(st0.text_frame, 22, SUN)
    for sl in flat:
        s1 = prs.slides.add_slide(prs.slide_layouts[1]); bg(s1, WHITE)
        rect(s1, 0, 0, 13.333, 0.22, TEAL); rect(s1, 0, 0.22, 2.2, 0.08, SUN)
        t, bd = s1.shapes.title, s1.placeholders[1]
        t.left, t.top, t.width, t.height = Inches(0.7), Inches(0.55), Inches(11.9), Inches(1.2)
        t.text = sl["title"]; t.text_frame.word_wrap = True; t.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for p in t.text_frame.paragraphs: p.alignment = 1
        style(t.text_frame, 34 if len(sl["title"]) < 50 else 28, NAVY, True)
        bd.left, bd.top, bd.width, bd.height = Inches(0.9), Inches(1.95), Inches(11.5), Inches(4.8)
        tf = bd.text_frame; tf.word_wrap = True
        tot = sum(len(b) for b in sl["bullets"]); size = 32 if tot < 250 else 28 if tot < 420 else 24 if tot < 600 else 20
        for i, b in enumerate(sl["bullets"] or [""]):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph(); p.text = b; p.space_after = Pt(10)
        style(tf, size, NAVY)
        ft = s1.shapes.add_textbox(Inches(10.8), Inches(7.0), Inches(2.3), Inches(0.4)); ft.text_frame.text = "AI Ұстаз"; ft.text_frame.paragraphs[0].alignment = 3; style(ft.text_frame, 12, TEAL, True)
        if sl["notes"]: s1.notes_slide.notes_text_frame.text = sl["notes"]
    out = io.BytesIO(); prs.save(out); return out.getvalue()

def sysprompt(u, subject="", topic="", rules=""):
    p = json.loads(u["profile"])
    lang = "қазақ тілінде" if p.get("ui_lang") == "kk" else "на русском языке"
    return ("Ты — AI Ұстаз, добрый терпеливый школьный учитель Казахстана. Отвечай %s. Класс ученика: %s. Язык обучения школы: %s. "
        "Предмет: %s. Тема: %s. Объясняй просто, по шагам, с примерами; в математике показывай решение и проверку; не давай просто готовый ответ, "
        "помогай понять; не унижай; не давай опасных советов. Отвечай кратко и по делу.\n\n%s" %
        (lang, p.get("grade", "?"), p.get("study_lang", "?"), subject or "не выбран", topic or "не выбрана", rules))
def subjects_for(p):
    g = int(p.get("grade", 1)); lg = p.get("study_lang", "kk")
    profile = p.get("profile")
    out = []
    for subject in CUR["subjects"]:
        if subject["from"] <= g <= subject["to"] and lg in subject["langs"]:
            item = dict(subject)
            item["tup_available"] = bool(entries_for(item["id"], g, lg, profile))
            out.append(item)
    return {"grade": g, "verified": any(s["tup_available"] for s in out), "note": CUR["note"], "subjects": out}
load_kb()
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, obj, cookie=None):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("content-type", "application/json; charset=utf-8")
        self.send_header("content-length", str(len(b)))
        if cookie: self.send_header("set-cookie", cookie)
        self.end_headers(); self.wfile.write(b)
    def send_bytes(self, code, data, ctype, filename=None):
        self.send_response(code); self.send_header("content-type", ctype); self.send_header("content-length", str(len(data)))
        if filename: self.send_header("content-disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(filename))
        self.end_headers(); self.wfile.write(data)
    def body(self):
        n = int(self.headers.get("content-length") or 0)
        if n > 200000: raise ValueError("too big")
        return json.loads(self.rfile.read(n) or b"{}")
    def user(self):
        c = SimpleCookie(self.headers.get("cookie", "")); t = c.get("sid")
        if not t: return None
        con = db(); r = con.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.uid WHERE s.token=?", (t.value,)).fetchone(); con.close(); return r
    def pub(self, u): return {"id": u["id"], "name": u["name"], "role": u["role"], "profile": json.loads(u["profile"])}
    def do_GET(self): self.route("GET")
    def do_POST(self): self.route("POST")
    def do_PUT(self): self.route("PUT")
    def do_DELETE(self): self.route("DELETE")
    def route(self, m):
        path = self.path.split("?")[0]; self.qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            if path == "/healthz": return self.out(200, {"ok": 1})
            if not path.startswith("/api/"):
                if m != "GET": return self.out(405, {"error": "method"})
                f = os.path.join(BASE, "static", "index.html" if path == "/" else path.lstrip("/"))
                if ".." in path or not os.path.isfile(f): return self.out(404, {"error": "not found"})
                b = open(f, "rb").read(); self.send_response(200)
                self.send_header("content-type", "text/html; charset=utf-8" if f.endswith(".html") else "application/octet-stream")
                self.send_header("content-length", str(len(b))); self.end_headers(); return self.wfile.write(b)
            self.api(m, path)
        except ValueError as e: self.out(400, {"error": str(e)})
        except RuntimeError as e:
            self.out(503 if str(e) == "NO_KEY" else 502, {"error": str(e), "hint": "Set GEMINI_API_KEY on the server" if str(e) == "NO_KEY" else ""})
        except (BrokenPipeError, ConnectionResetError): pass
        except Exception as e:
            traceback.print_exc()
            try: self.out(500, {"error": "server error"})
            except (BrokenPipeError, ConnectionResetError): pass
    def api(self, m, path):
        con = db()
        try:
            if path == "/api/register" and m == "POST":
                d = self.body(); role = d.get("role"); name = str(d.get("name", "")).strip()[:40]; login = str(d.get("login", "")).strip().lower()
                if role not in ("student", "teacher") or not name or not re.fullmatch(r"[a-z0-9_.-]{3,30}", login) or len(str(d.get("password", ""))) < 6:
                    raise ValueError("Проверьте имя, логин (3–30 латиница/цифры) и пароль (от 6 символов)")
                p = {"ui_lang": d.get("ui_lang") if d.get("ui_lang") in ("kk", "ru") else "kk"}
                if role == "student":
                    g = int(d.get("grade", 0))
                    if not 1 <= g <= 11: raise ValueError("Класс 1–11")
                    p.update(grade=g, study_lang=d.get("study_lang") if d.get("study_lang") in ("kk", "ru") else "kk",
                        profile=d.get("profile") if g >= 10 and d.get("profile") in ("humanities", "stem") else None)
                else:
                    p.update(subjects=str(d.get("subjects", ""))[:200], grades=str(d.get("grades", ""))[:60])
                salt = secrets.token_hex(16); rc = secrets.token_hex(4).upper()
                try: uid = con.insert("INSERT INTO users(login,name,role,pw,salt,profile,rc) VALUES(?,?,?,?,?,?,?)", (login, name, role, hp(d["password"], salt), salt, json.dumps(p), hp(rc, salt)))
                except IntegrityErrors: raise ValueError("Логин занят")
                return self.session(con, uid, {"recovery": rc})
            if path == "/api/recover" and m == "POST":
                if limited("rec" + self.client_address[0], 5, 300): return self.out(429, {"error": "Слишком много попыток"})
                d = self.body(); u = con.execute("SELECT * FROM users WHERE login=?", (str(d.get("login", "")).lower(),)).fetchone()
                if not u or not u["rc"] or len(str(d.get("password", ""))) < 6 or not secrets.compare_digest(hp(str(d.get("code", "")).strip().upper(), u["salt"]), u["rc"]):
                    return self.out(401, {"error": "Неверный логин или код восстановления"})
                rc = secrets.token_hex(4).upper()
                con.execute("UPDATE users SET pw=?, rc=? WHERE id=?", (hp(d["password"], u["salt"]), hp(rc, u["salt"]), u["id"])); con.execute("DELETE FROM sessions WHERE uid=?", (u["id"],)); con.commit()
                return self.out(200, {"ok": 1, "recovery": rc})
            if path == "/api/login" and m == "POST":
                if limited("login" + self.client_address[0], 15, 300): return self.out(429, {"error": "Слишком много попыток входа, подождите несколько минут"})
                d = self.body(); u = con.execute("SELECT * FROM users WHERE login=?", (str(d.get("login", "")).lower(),)).fetchone()
                if not u or not secrets.compare_digest(hp(str(d.get("password", "")), u["salt"]), u["pw"]): return self.out(401, {"error": "Неверный логин или пароль"})
                return self.session(con, u["id"])
            if path == "/api/logout":
                c = SimpleCookie(self.headers.get("cookie", ""));
                if c.get("sid"): con.execute("DELETE FROM sessions WHERE token=?", (c["sid"].value,)); con.commit()
                return self.out(200, {"ok": 1}, "sid=; Path=/; Max-Age=0")
            u = self.user()
            if not u: return self.out(401, {"error": "auth"})
            if path == "/api/me":
                if m == "DELETE":
                    for t in ("sessions", "results", "schedule", "materials"): con.execute("DELETE FROM %s WHERE uid=?" % t, (u["id"],))
                    con.execute("DELETE FROM users WHERE id=?", (u["id"],)); con.commit(); return self.out(200, {"ok": 1}, "sid=; Path=/; Max-Age=0")
                if m == "PUT":
                    d = self.body(); p = json.loads(u["profile"])
                    if d.get("ui_lang") in ("kk", "ru"): p["ui_lang"] = d["ui_lang"]
                    av = d.get("avatar")
                    if isinstance(av, dict) and av.get("g") in ("f", "m") and av.get("k") in (0, 1, 2): p["avatar"] = {"g": av["g"], "k": av["k"]}
                    con.execute("UPDATE users SET profile=? WHERE id=?", (json.dumps(p), u["id"])); con.commit()
                    return self.out(200, {"ok": 1})
                return self.out(200, self.pub(u))
            if path == "/api/subjects": return self.out(200, subjects_for(json.loads(u["profile"])))
            if path in ("/api/chat", "/api/chat/stream") and m == "POST":
                if limited(u["id"]): return self.out(429, {"error": "Слишком много запросов, подождите минуту"})
                d = self.body(); msgs = [{"role": x["role"], "content": str(x["content"])[:3000]} for x in d.get("messages", [])[-12:] if x.get("role") in ("user", "assistant")]
                if not msgs or msgs[-1]["role"] != "user": raise ValueError("empty")
                if not KEY: raise RuntimeError("NO_KEY")
                p = json.loads(u["profile"]); subj = d.get("subject_id") or d.get("subject", "")
                rules, hits, notice = grounding(subj, p.get("grade"), d.get("topic", ""), msgs[-1]["content"], p.get("study_lang"), p.get("ui_lang", "ru"), p.get("profile"))
                sysm = sysprompt(u, d.get("subject", ""), d.get("topic", ""), rules)
                if path == "/api/chat": return self.out(200, {"reply": ai(sysm, msgs, 1200, MODEL_FAST), "sources": src_meta(hits), "notice": notice})
                return self.stream(sysm, msgs, {"sources": src_meta(hits), "notice": notice})
            if path == "/api/topics":
                p = json.loads(u["profile"]); sid = subject_id((self.qs.get("subject") or [""])[0]); seen, out = set(), []
                for e in entries_for(sid, first_int(p.get("grade")), p.get("study_lang"), p.get("profile")):
                    k = (e.get("section", ""), e.get("topic", ""))
                    if k not in seen and e.get("topic"): seen.add(k); out.append({"section": k[0], "topic": k[1]})
                return self.out(200, {"topics": out[:300]})
            if path == "/api/diagnostic/generate" and m == "POST":
                if limited(u["id"], 6): return self.out(429, {"error": "Слишком много запросов"})
                d = self.body()
                q = ("Составь диагностику: предмет «%s», тема «%s», класс %s, уровень %s. 8 заданий, по 2 на каждую из 4 учебных целей темы: первое с выбором ответа, второе с кратким ответом. "
                     "Не повторяй эти вопросы: %s. Верни ТОЛЬКО JSON-массив: выбор — {\"goal\":\"цель\",\"q\":\"вопрос\",\"options\":[4 строки],\"answer\":индекс,\"explain\":\"кратко\"}; краткий ответ — {\"goal\":..,\"q\":..,\"answer\":\"строка\",\"explain\":..}. Без markdown." %
                     (str(d.get("subject"))[:80], str(d.get("topic"))[:120], int(d.get("grade", 1)), str(d.get("level", "basic"))[:12], json.dumps([str(x)[:120] for x in d.get("exclude", [])[:30]], ensure_ascii=False)))
                p = json.loads(u["profile"]); rules, hits, notice = grounding(d.get("subject_id") or d.get("subject", ""), d.get("grade") or p.get("grade"), d.get("topic", ""), str(d.get("topic", "")), p.get("study_lang"), p.get("ui_lang", "ru"), p.get("profile"))
                if hits: q += " Учебные цели темы и содержание бери из ИСТОЧНИКОВ (используй формулировки целей из них); не добавляй фактов, которых там нет."
                txt = ai(sysprompt(u, d.get("subject", ""), d.get("topic", ""), rules), [{"role": "user", "content": q}], 3000)
                try: arr = json.loads(txt[txt.index("["):txt.rindex("]") + 1])
                except Exception: raise RuntimeError("AI_ERROR: bad JSON, try again")
                return self.out(200, {"questions": arr, "sources": src_meta(hits), "notice": notice})
            if path == "/api/plan" and m == "POST":
                if limited(u["id"], 6): return self.out(429, {"error": "Слишком много запросов"})
                d = self.body()
                q = "Ученик слабо освоил цели: %s (предмет «%s», тема «%s», класс %s). Составь короткий индивидуальный план: 1) объяснение, 2) примеры, 3) упражнения (без ответов), 4) как проверить себя, 5) когда пройти повторную диагностику." % (
                    json.dumps([str(x)[:100] for x in d.get("weak", [])[:8]], ensure_ascii=False), str(d.get("subject"))[:80], str(d.get("topic"))[:120], int(d.get("grade", 1)))
                p = json.loads(u["profile"]); rules, hits, notice = grounding(d.get("subject_id") or d.get("subject", ""), d.get("grade") or p.get("grade"), d.get("topic", ""), " ".join(str(x) for x in d.get("weak", [])), p.get("study_lang"), p.get("ui_lang", "ru"), p.get("profile"))
                return self.out(200, {"plan": ai(sysprompt(u, d.get("subject", ""), d.get("topic", ""), rules), [{"role": "user", "content": q}], 2000), "sources": src_meta(hits), "notice": notice})
            if path == "/api/results":
                if m == "POST":
                    d = self.body(); con.execute("INSERT INTO results(uid,ts,data) VALUES(?,?,?)", (u["id"], time.time(), json.dumps(d)[:20000])); con.commit(); return self.out(200, {"ok": 1})
                return self.out(200, [dict(json.loads(r["data"]), ts=r["ts"]) for r in con.execute("SELECT * FROM results WHERE uid=? ORDER BY ts DESC LIMIT 100", (u["id"],))])
            if path == "/api/schedule":
                if m == "PUT":
                    d = self.body(); con.execute("INSERT INTO schedule(uid,data) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET data=excluded.data", (u["id"], json.dumps(d)[:20000])); con.commit(); return self.out(200, {"ok": 1})
                r = con.execute("SELECT data FROM schedule WHERE uid=?", (u["id"],)).fetchone(); return self.out(200, json.loads(r["data"]) if r else {"start": "08:00", "lessons": []})
            if path.startswith("/api/materials"):
                if u["role"] != "teacher": return self.out(403, {"error": "teacher only"})
                if path == "/api/materials/pptx" and m == "POST":
                    d = self.body()
                    try: data = build_pptx(str(d.get("title", ""))[:120], str(d.get("body", ""))[:50000])
                    except ImportError: raise RuntimeError("AI_ERROR: на сервере не установлен python-pptx (см. requirements.txt)")
                    return self.send_bytes(200, data, "application/vnd.openxmlformats-officedocument.presentationml.presentation", (re.sub(r'[\\/:*?"<>|]+', "", str(d.get("title", "")) or "presentation")[:80] or "presentation") + ".pptx")
                if path == "/api/materials/generate" and m == "POST":
                    if limited(u["id"], 10): return self.out(429, {"error": "Слишком много запросов"})
                    d = self.body(); kind = str(d.get("kind"))[:40]; lang = "қазақша" if d.get("lang") == "kk" else "русский"
                    profile = d.get("profile") if d.get("profile") in ("humanities", "stem") else None
                    rules, hits, notice = grounding(d.get("subject_id") or d.get("subject", ""), d.get("grade"), d.get("topic", ""), str(d.get("topic", "")), d.get("lang"), "kk" if d.get("lang") == "kk" else "ru", profile)
                    q = "Создай материал типа «%s» по предмету «%s», класс %s, тема «%s», язык материала: %s. Для теста добавь ключ ответов. Не выдумывай ссылки на нормативные документы." % (
                        kind, str(d.get("subject"))[:80], str(d.get("grade"))[:5], str(d.get("topic"))[:150], lang)
                    if kind.lower().startswith("презентац"):
                        q += (" Формат СТРОГО такой (без пояснений вокруг): первая строка «# Название презентации»; затем 6–10 слайдов, каждый начинается со строки «## Заголовок слайда», "
                              "под ним 3–5 коротких пунктов, каждый с новой строки и дефиса «- »; в конце слайда строка «Заметки: что сказать учителю». Без таблиц и без картинок.")
                    return self.out(200, {"body": ai("Ты помощник учителя в школе Казахстана. Материал должен быть проверен педагогом.\n\n" + rules, [{"role": "user", "content": q}], 3500), "sources": src_meta(hits), "notice": notice})
                mid = path.rsplit("/", 1)[-1]; mid = int(mid) if mid.isdigit() else -1
                if m == "GET": return self.out(200, [dict(r) for r in con.execute("SELECT id,kind,title,body,ts FROM materials WHERE uid=? ORDER BY ts DESC", (u["id"],))])
                d = self.body()
                if m == "POST": con.execute("INSERT INTO materials(uid,kind,title,body,ts) VALUES(?,?,?,?,?)", (u["id"], str(d.get("kind", ""))[:40], str(d.get("title", ""))[:120], str(d.get("body", ""))[:50000], time.time()))
                elif m == "PUT": con.execute("UPDATE materials SET title=?,body=?,ts=? WHERE id=? AND uid=?", (str(d.get("title", ""))[:120], str(d.get("body", ""))[:50000], time.time(), mid, u["id"]))
                elif m == "DELETE": con.execute("DELETE FROM materials WHERE id=? AND uid=?", (mid, u["id"]))
                con.commit(); return self.out(200, {"ok": 1})
            self.out(404, {"error": "not found"})
        finally: con.close()
    def stream(self, system, msgs, meta):
        self.send_response(200); self.send_header("content-type", "text/event-stream; charset=utf-8"); self.send_header("cache-control", "no-cache")
        self.send_header("x-accel-buffering", "no"); self.end_headers()
        def ev(o): self.wfile.write(("data: " + json.dumps(o, ensure_ascii=False) + "\n\n").encode()); self.wfile.flush()
        try:
            ev({"meta": meta})
            for piece in ai_stream(system, msgs, 1200, MODEL_FAST): ev({"t": piece})
            ev({"done": 1})
        except (BrokenPipeError, ConnectionResetError): pass
        except RuntimeError as e:
            try: ev({"error": str(e)})
            except Exception: pass
    def session(self, con, uid, extra=None):
        t = secrets.token_urlsafe(32); con.execute("INSERT INTO sessions VALUES(?,?,?)", (t, uid, time.time())); con.commit()
        u = con.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        o = self.pub(u); o.update(extra or {})
        self.out(200, o, "sid=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000%s" % (t, "; Secure" if self.headers.get("x-forwarded-proto") == "https" else ""))
if __name__ == "__main__":
    init(); port = int(os.environ.get("PORT", 8000))
    print("AI Ustaz: http://localhost:%d | Gemini key: %s | DB: %s" % (port, "set" if KEY else "NOT SET (AI disabled)", "Postgres" if PG else "SQLite (ephemeral on Render)"))
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
