import json,urllib.request,http.cookiejar,subprocess,time,os,sys,tempfile
db_path=os.path.join(tempfile.gettempdir(),"ai-ustaz-api-test.db")
os.environ.update(DB_PATH=db_path,PORT="8123");
if os.path.exists(db_path):os.remove(db_path)
p=subprocess.Popen([sys.executable,"server.py"])
for _ in range(60):
    if p.poll() is not None: raise RuntimeError("API server exited before becoming ready")
    try:
        with urllib.request.urlopen("http://127.0.0.1:8123/healthz",timeout=1) as response:
            if response.status == 200: break
    except urllib.error.URLError: time.sleep(0.5)
else:
    p.terminate()
    raise RuntimeError("API server did not become ready within 30 seconds")
def cl():
    cj=http.cookiejar.CookieJar();o=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    def f(path,m="GET",b=None):
        r=urllib.request.Request("http://localhost:8123/api/"+path,method=m,data=json.dumps(b).encode() if b is not None else None,headers={"content-type":"application/json"})
        try:
            x=o.open(r);return x.status,json.load(x)
        except urllib.error.HTTPError as e:return e.code,json.load(e)
    return f
try:
    a,b=cl(),cl()
    print("reg",a("register","POST",{"role":"student","name":"Аян","login":"ayan","password":"secret1","grade":10,"study_lang":"ru","profile":"stem","ui_lang":"ru"})[0])
    print("dup",a("register","POST",{"role":"student","name":"x","login":"ayan","password":"secret1","grade":3})[0])
    print("reg2",b("register","POST",{"role":"teacher","name":"Т","login":"teach","password":"secret1","subjects":"math"})[0])
    r=a("subjects")[1];print("subjects g10",len(r["subjects"]),r["verified"])
    c=cl();c("register","POST",{"role":"student","name":"B","login":"bkk","password":"secret1","grade":7,"study_lang":"ru","ui_lang":"ru"});n=[s["id"] for s in c("subjects")[1]["subjects"]];print("g7 ru:",len(n),"alg" in n,"phy" in n,"rus_r" in n,"rus" in n,"nat" in n,"geog" in n)
    d=cl();d("register","POST",{"role":"student","name":"C","login":"ckk","password":"secret1","grade":5,"study_lang":"kk","ui_lang":"kk"});n=[s["id"] for s in d("subjects")[1]["subjects"]];print("g5 kk:",len(n),"geog" in n,"math" in n,"alg" in n,"kazlit" in n)
    a("schedule","PUT",{"start":"08:00","lessons":[{"subject":"Алгебра"}]})
    print("sched iso (teacher sees none):",b("schedule")[1]["lessons"],"student:",a("schedule")[1]["lessons"])
    print("student materials 403:",a("materials")[0]," teacher post:",b("materials","POST",{"kind":"Тест","title":"t","body":"b"})[0])
    chat_code,chat_error=a("chat","POST",{"messages":[{"role":"user","content":"hi"}]})
    print("chat no key:",chat_code,chat_error.get("hint"))
    assert chat_code==503 and chat_error.get("hint")=="Set GEMINI_API_KEY on the server"
    a("results","POST",{"subject":"m","topic":"t","correct":3,"total":4,"details":[]});print("results",len(a("results")[1]),len(b("results")[1]))
    r=cl();s,o=r("register","POST",{"role":"student","name":"R","login":"rec","password":"secret1","grade":4,"study_lang":"kk"});code=o["recovery"]
    print("recover bad:",r("recover","POST",{"login":"rec","code":"WRONG","password":"newpass1"})[0],"ok:",r("recover","POST",{"login":"rec","code":code,"password":"newpass1"})[0],"old pw:",r("login","POST",{"login":"rec","password":"secret1"})[0],"new pw:",r("login","POST",{"login":"rec","password":"newpass1"})[0])
    print("avatar",a("me","PUT",{"avatar":{"g":"m","k":2}})[0],a("me")[1]["profile"].get("avatar"),"bad",a("me","PUT",{"avatar":{"g":"x","k":9}})[0],a("me")[1]["profile"]["avatar"])
    print("plan no key:",a("plan","POST",{"weak":["x"]})[0],"diag no key:",a("diagnostic/generate","POST",{"subject":"m","topic":"t","grade":4})[0])
    print("badpw",cl()("login","POST",{"login":"ayan","password":"no"})[0]);print("logout",a("logout","POST")[0],"me after:",a("me")[0])
finally:p.terminate()
