"""Тесты Gemini API integration with a local fake server: python3 test_ai.py"""
import json, os, sys, time, threading, subprocess, tempfile, shutil, io, urllib.request, http.cookiejar
from http.server import BaseHTTPRequestHandler, HTTPServer
LAST = []
FAILED_FALLBACKS = set()
class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["content-length"])))
        model = self.path.split("/models/", 1)[-1].split(":", 1)[0]
        streaming = ":streamGenerateContent" in self.path
        u = b["contents"][-1]["parts"][0]["text"]
        record = {"model": model, "contents": b["contents"], "systemInstruction": b.get("systemInstruction")}
        LAST.append(record)
        if "Проверка резервной модели" in u and model == "gemini-3.5-flash-lite" and u not in FAILED_FALLBACKS:
            FAILED_FALLBACKS.add(u)
            error = json.dumps({"error": {"code": 503, "message": "model temporarily unavailable", "status": "UNAVAILABLE"}}).encode()
            self.send_response(503); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(error))); self.end_headers(); self.wfile.write(error)
            return
        if "Составь диагностику" in u:
            qs = [{"goal": "G%d" % (i // 2), "q": "Q%d" % i, "options": ["a", "b", "c", "d"], "answer": 1, "explain": "e"} if i % 2 == 0 else {"goal": "G%d" % (i // 2), "q": "Q%d" % i, "answer": "x", "explain": "e"} for i in range(8)]
            txt = json.dumps(qs)
        elif "Презентация" in u or "презентац" in u.lower():
            txt = "# Дроби\n## Слайд 1: Что такое дробь\n- Часть целого\n- Числитель и знаменатель\nЗаметки: Показать пиццу\n## Слайд 2: Сложение\n- Одинаковые знаменатели\n- Складываем числители\n- 1/5+2/5=3/5\n"
        else: txt = "Ответ [1]"
        if streaming:
            self.send_response(200); self.send_header("content-type", "text/event-stream"); self.end_headers()
            for part in ["Чтобы ", "сложить дроби ", "[1]."]:
                chunk = {"candidates": [{"content": {"role": "model", "parts": [{"text": part}]}}]}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode()); self.wfile.flush()
            return
        r = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": txt}]}, "finishReason": "STOP"}]}).encode()
        self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(r))); self.end_headers(); self.wfile.write(r)
fk = HTTPServer(("127.0.0.1", 8130), Fake); threading.Thread(target=fk.serve_forever, daemon=True).start()
tmp = tempfile.mkdtemp(); kb = os.path.join(tmp, "kb.json")
json.dump({"entries": [{"id": "t1", "subject": "math", "grades": [5], "lang": "ru", "profiles": [], "section": "Числа", "topic": "Сложение дробей", "text": "Чтобы сложить дроби с одинаковыми знаменателями, складывают числители, знаменатель оставляют прежним.", "source_title": "ТЕСТОВЫЙ ИСТОЧНИК", "source_url": "https://old.adilet.zan.kz/rus/docs/V2200029767#z22610", "source_verified": True, "document_id": "V2200029767", "order_number": 399, "order_date": "2022-09-16", "registry_number": "29767", "annex": 52}]}, open(kb, "w", encoding="utf-8"), ensure_ascii=False)
env = dict(os.environ, GEMINI_API_KEY="test-key", GEMINI_API_BASE_URL="http://127.0.0.1:8130", KB_PATH=kb, DB_PATH=os.path.join(tmp, "t.db"), PORT="8131")
env.pop("DATABASE_URL", None)
if os.environ.get("TEST_DATABASE_URL"): env["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
p = subprocess.Popen([sys.executable, "server.py"], env=env, stdout=subprocess.DEVNULL)
for _ in range(60):
    if p.poll() is not None: raise RuntimeError("AI test server exited before becoming ready")
    try:
        with urllib.request.urlopen("http://127.0.0.1:8131/healthz", timeout=1) as response:
            if response.status == 200: break
    except urllib.error.URLError: time.sleep(0.5)
else:
    p.terminate()
    raise RuntimeError("AI test server did not become ready within 30 seconds")
ok = True
def check(name, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + name)
def client():
    cj = http.cookiejar.CookieJar(); o = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    def f(path, m="GET", b=None, raw=False):
        r = urllib.request.Request("http://127.0.0.1:8131" + path, method=m, data=json.dumps(b).encode() if b is not None else None, headers={"content-type": "application/json"})
        try:
            x = o.open(r); return x.status, (x.read() if raw else json.load(x))
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    return f
try:
    check("healthz", client()("/healthz")[0] == 200)
    a = client(); a("/api/register", "POST", {"role": "student", "name": "А", "login": "ayan", "password": "secret1", "grade": 5, "study_lang": "ru", "ui_lang": "ru"})
    code, r = a("/api/chat", "POST", {"messages": [{"role": "user", "content": "Как сложить дроби?"}], "subject": "Математика", "subject_id": "math", "topic": "Сложение дробей"})
    sysm = json.dumps(LAST[-1]["systemInstruction"], ensure_ascii=False)
    check("chat: источники в промпте", code == 200 and "ИСТОЧНИКИ" in sysm and "ТЕСТОВЫЙ ИСТОЧНИК" in sysm and "складывают числители" in sysm)
    check("chat: configured system instruction reaches Gemini", "ИСТОЧНИКИ" in json.dumps(LAST[-1]["systemInstruction"], ensure_ascii=False))
    check("chat: primary model", LAST[-1]["model"] == "gemini-3.5-flash-lite")
    check("chat: ответ содержит источник", r["sources"] and r["sources"][0]["title"] == "ТЕСТОВЫЙ ИСТОЧНИК" and r["notice"] is None)
    code, r = a("/api/chat", "POST", {"messages": [{"role": "user", "content": "Расскажи про динозавров"}], "subject": "Математика", "subject_id": "math", "topic": ""})
    check("chat: нет в программе -> честная заметка", "ничего не найдено" in (r["notice"] or "") and "ИСТОЧНИКИ" not in json.dumps(LAST[-1]["systemInstruction"], ensure_ascii=False))
    code, r = a("/api/chat", "POST", {"messages": [{"role": "user", "content": "Что такое история?"}], "subject": "Физика", "subject_id": "phy", "topic": ""})
    check("chat: предмета нет в базе -> предупреждение", "нет материалов" in (r["notice"] or ""))
    # поток
    rq = urllib.request.Request("http://127.0.0.1:8131/api/chat/stream", method="POST", data=json.dumps({"messages": [{"role": "user", "content": "Как сложить дроби?"}], "subject": "Математика", "subject_id": "math", "topic": ""}).encode(), headers={"content-type": "application/json"})
    cj = [c for c in a.__closure__ if hasattr(c.cell_contents, "open")][0].cell_contents
    # ту же сессию возьмём из opener
    op = cj; resp = op.open(rq); body = resp.read().decode()
    evs = [json.loads(l[6:]) for l in body.split("\n") if l.startswith("data: ")]
    check("stream: content-type", resp.headers["content-type"].startswith("text/event-stream"))
    check("stream: meta+текст+done", "meta" in evs[0] and "".join(e.get("t", "") for e in evs) == "Чтобы сложить дроби [1]." and evs[-1].get("done") == 1)
    code, r = a("/api/chat", "POST", {"messages": [{"role": "user", "content": "Проверка резервной модели"}], "subject": "Математика", "subject_id": "math", "topic": ""})
    check("fallback: retries unavailable primary on backup", code == 200 and [x["model"] for x in LAST[-2:]] == ["gemini-3.5-flash-lite", "gemini-3.6-flash"])
    rq = urllib.request.Request("http://127.0.0.1:8131/api/chat/stream", method="POST", data=json.dumps({"messages": [{"role": "user", "content": "Проверка резервной модели stream"}], "subject": "Математика", "subject_id": "math", "topic": ""}).encode(), headers={"content-type": "application/json"})
    resp = op.open(rq); body = resp.read().decode()
    evs = [json.loads(l[6:]) for l in body.split("\n") if l.startswith("data: ")]
    check("fallback: streaming retries before emitting", "".join(e.get("t", "") for e in evs) == "Чтобы сложить дроби [1]." and [x["model"] for x in LAST[-2:]] == ["gemini-3.5-flash-lite", "gemini-3.6-flash"])
    diagnostic_user = client()
    diagnostic_user("/api/register", "POST", {"role": "student", "name": "Д", "login": "diag", "password": "secret1", "grade": 5, "study_lang": "ru", "ui_lang": "ru"})
    code, r = diagnostic_user("/api/diagnostic/generate", "POST", {"subject": "Математика", "subject_id": "math", "topic": "Сложение дробей", "grade": 5, "level": "basic", "exclude": []})
    check("диагностика: 8 заданий и источники", code == 200 and len(r["questions"]) == 8 and r["sources"] and "ИСТОЧНИКИ" in json.dumps(LAST[-1]["systemInstruction"], ensure_ascii=False))
    code, r = a("/api/topics?subject=math")
    check("темы из базы", r["topics"] == [{"section": "Числа", "topic": "Сложение дробей"}])
    t = client(); t("/api/register", "POST", {"role": "teacher", "name": "Т", "login": "teach", "password": "secret1", "subjects": "math"})
    code, r = t("/api/materials/generate", "POST", {"kind": "Презентация", "subject": "Математика", "subject_id": "math", "grade": "5", "topic": "Дроби", "lang": "ru"})
    check("презентация: формат запрошен", "## Заголовок слайда" in LAST[-1]["contents"][0]["parts"][0]["text"] and r["body"].startswith("# Дроби"))
    code, data = t("/api/materials/pptx", "POST", {"title": "Дроби", "body": r["body"]}, raw=True)
    from pptx import Presentation
    pr = Presentation(io.BytesIO(data)); titles = [sh.text_frame.text for s in pr.slides for sh in s.shapes if sh.has_text_frame and sh == s.shapes.title]
    check("pptx: открывается, 3 слайда", code == 200 and len(pr.slides) == 3 and titles == ["Дроби", "Что такое дробь", "Сложение"])
    check("pptx: заметки докладчика", pr.slides[1].notes_slide.notes_text_frame.text == "Показать пиццу")
    with open(os.path.join(tmp, "test_deck.pptx"), "wb") as deck_file: deck_file.write(data)
    code, r = a("/api/materials/pptx", "POST", {"title": "x", "body": "y"})
    check("pptx: ученику нельзя", code == 403)
finally:
    p.terminate(); fk.shutdown(); shutil.rmtree(tmp, ignore_errors=True)
print("ALL OK" if ok else "SOME FAILED"); sys.exit(0 if ok else 1)
