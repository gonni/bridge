"""페르소나 자동 선택 · 되돌리기 실기 시험 — 임시 자료 폴더·포트로 서버를 띄우고 실제 Claude(haiku)와 실제 로컬 모델로 전 과정을 돈다.

  /opt/homebrew/bin/python3.13 tests/autopick_live.py [--keep]    (--keep: 끝난 뒤 서버를 켜 둔다 — 화면 확인용, 로그인 주소를 찍는다)

예약(pick) → 질문 카드 → 고르기 전 커밋 → 페르소나 답 → 이어서 작업 → 그 지점으로 되돌리기(코드·대화) → 새 메시지에 사용자가 고른 답 → 되돌리기 취소
페르소나는 시험용으로 지어낸 것(진짜 자료를 쓰지 않는다). 로컬 모델이 꺼져 있으면 건너뛴다(끝 코드 2).
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8293
work = os.path.realpath(tempfile.mkdtemp(prefix="bridge-aplive-work-"))
work2 = os.path.realpath(tempfile.mkdtemp(prefix="bridge-aplive-work2-"))
data = tempfile.mkdtemp(prefix="bridge-aplive-data-")
os.makedirs(data + "/persona")
json.dump({"portrait": {"archetype": "실용적인 개발자", "tagline": "단순하고 오래가는 쪽",
                        "portrait": "의존성이 적고 사람이 읽기 쉬운 형식을 고른다. 이진 형식과 외부 서비스는 꺼린다.",
                        "values": ["사람이 바로 읽을 수 있는 파일"], "friction": ["열어 볼 수 없는 형식"]}}, open(data + "/persona/model.json", "w"))
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data, BRIDGE_RATE_PROBE="off")
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config, llmroute  # noqa: E402
config.DATA = data
config.ensure_dirs()
if not llmroute.available("decide", True)[0]:
    print("로컬 모델이 꺼져 있어 건너뜀")
    sys.exit(2)
log = open(data + "/server.out", "w")
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env, stdout=log, stderr=log)
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:900] if extra and not cond else ""), flush=True)
    return cond


cookie = {}


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    h = {"X-Bridge": "1"}
    if cookie:
        h["Cookie"] = "bridge_s=" + cookie["v"]
    raw = None
    if body is not None:
        raw = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    c.request(method, path, body=raw, headers=h)
    r = c.getresponse()
    d = r.read()
    sc = r.getheader("Set-Cookie")
    if sc and sc.startswith("bridge_s="):
        cookie["v"] = sc.split(";")[0].split("=", 1)[1]
    try:
        return r.status, json.loads(d)
    except Exception:
        return r.status, d


def git(*a):
    return subprocess.run(["git", "-C", work, *a], capture_output=True, text=True).stdout.strip()


def hist(sid):
    return req("GET", "/api/sessions/%s/history" % sid)[1]


def wait(fn, sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        v = fn()
        if v:
            return v
        time.sleep(1)
    return None


def idle(sid, turns):
    def f():
        s = hist(sid)["session"]
        return s if (s.get("turns") or 0) >= turns and s.get("activity") not in ("busy", "ask") else None
    return f


rc = 1
try:
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    open(work + "/a.txt", "w").write("one\n")
    git("add", "-A")
    git("commit", "-qm", "first")
    open(work + "/a.txt", "w").write("one\ntwo\n")                # 커밋 안 된 변경 — 고르기 전에 커밋돼야 한다

    req("GET", "/login?magic=" + auth.make_magic(5))
    pr = req("POST", "/api/projects", {"path": work, "name": "자동 선택 시험"})[1]
    sid = "33333333-3333-4444-8555-%012x" % int(time.time())
    st, ses = req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "claude", "model": "haiku", "mode": "bypassPermissions"})
    check("세션", st == 200, ses)
    ask = ("설정 파일을 하나 만들려고 해. 먼저 AskUserQuestion 도구로 「설정 파일 형식」을 물어봐(선택지: JSON 텍스트 파일 / 이진 pickle 파일). "
           "답을 받으면 choice.txt 파일에 고른 선택지 이름만 적고 끝내. 다른 질문은 하지 마.")
    st, r = req("POST", "/api/sched", {"sid": sid, "text": ask, "when": "at", "at": time.time() + 2, "pick": True})
    check("페르소나 선택을 켠 예약", st == 200 and r["item"].get("pick") is True, r)

    # 둘째 세션(동시에): git이 아닌 폴더 · 카드 없이 글로만 묻고 끝나는 턴
    open(work2 + "/b.txt", "w").write("base\n")
    pr2 = req("POST", "/api/projects", {"path": work2, "name": "글로 묻기 시험"})[1]
    sid2 = "44444444-3333-4444-8555-%012x" % int(time.time())
    req("POST", "/api/sessions", {"project": pr2["id"], "id": sid2, "backend": "claude", "model": "haiku", "mode": "bypassPermissions"})
    st, r = req("POST", "/api/sched", {"sid": sid2, "when": "at", "at": time.time() + 2, "pick": True, "text":
                "설정 파일 b.conf 를 만들려고 해. 형식이 정해지기 전에는 만들지 마. AskUserQuestion 도구는 쓰지 말고, 글로 「JSON 텍스트로 할까요, 이진 pickle로 할까요?」라고 묻고 "
                "답을 기다려. 답을 받으면 choice.txt 에 json 또는 pickle 한 단어만 적고, 더 묻지 말고 끝내."})
    check("둘째 예약", st == 200, r)

    cps = wait(lambda: [c for c in hist(sid).get("cps") or [] if c["kind"] == "auto"], 150)
    if not check("고르기 전 지점이 생김", cps, hist(sid)["session"]):
        raise SystemExit
    cp = cps[0]
    print("     고른 것:", cp["picks"])
    check("JSON을 고름(지어낸 페르소나대로)", "JSON" in json.dumps(cp["picks"], ensure_ascii=False), cp["picks"])
    c = cp["code"]["commit"]
    check("커밋에 그때까지의 변경이 들어감 · 현재 브랜치", git("show", c + ":a.txt") == "one\ntwo" and git("rev-parse", "main") == c, git("log", "--oneline"))
    s = wait(idle(sid, 1), 120)
    check("이어서 작업을 끝냄", s and os.path.exists(work + "/choice.txt"), s)
    check("자동 선택 횟수 1", s and (s.get("autopick") or {}).get("n") == 1, s and s.get("autopick"))
    n0 = len(hist(sid)["messages"])

    st, pv = req("GET", "/api/sessions/%s/checkpoints/%s" % (sid, cp["id"]))
    check("미리 보기: choice.txt가 지워짐 · 대화 되돌리기 가능", st == 200 and {"p": "choice.txt", "do": "gone"} in pv["files"] and pv["chat"] == "here", pv)
    st, rw = req("POST", "/api/sessions/%s/rewind" % sid, {"cp": cp["id"], "what": "both"})
    check("되돌리기", st == 200 and rw["sid"] == sid, rw)
    check("코드가 돌아감", not os.path.exists(work + "/choice.txt") and open(work + "/a.txt").read() == "one\ntwo\n")
    h2 = hist(sid)
    check("대화가 짧아짐 · 질문이 다시 뜰 자료", len(h2["messages"]) < n0 and (h2["session"].get("rewind_ask") or {}).get("input"), (n0, len(h2["messages"]), h2["session"].get("rewind_ask")))
    check("자동 선택은 꺼짐", not (h2["session"].get("autopick") or {}).get("on"))
    if "--keep" in sys.argv:
        print("KEEP http://127.0.0.1:%d/login?magic=%s  sid=%s work=%s data=%s" % (PORT, auth.make_magic(30), sid, work, data), flush=True)
        srv.wait()
    turns = h2["session"].get("turns") or 0
    st, r = req("POST", "/api/sessions/%s/send" % sid, {"text": "설정 파일 형식\n→ 이진 pickle 파일"})
    check("되돌린 뒤 직접 고른 답 보내기", st == 200, r)
    s = wait(idle(sid, turns + 1), 120)
    made = open(work + "/choice.txt").read() if os.path.exists(work + "/choice.txt") else ""
    check("새 갈래로 이어짐 — 다른 선택이 적힘", "pickle" in made, (made, s))
    h3 = hist(sid)
    check("옛 갈래(JSON 답)는 대화에 없음", len(h3["messages"]) and not h3["session"].get("rewound"), h3["session"].get("rewound"))
    st, rw2 = req("POST", "/api/sessions/%s/rewind" % sid, {"cp": rw["undo"], "what": "both"})
    made = open(work + "/choice.txt").read() if os.path.exists(work + "/choice.txt") else ""
    check("되돌리기 취소 — 처음 결과로", st == 200 and "JSON" in made and len(hist(sid)["messages"]) == n0, (rw2, made, len(hist(sid)["messages"]), n0))
    s2 = wait(lambda: os.path.exists(work2 + "/choice.txt") and idle(sid2, 2)(), 120)
    h2 = hist(sid2)
    cp2 = [c for c in h2.get("cps") or [] if c["kind"] == "auto"]
    made = open(work2 + "/choice.txt").read().lower() if os.path.exists(work2 + "/choice.txt") else ""
    check("글로 물은 턴도 대신 답해 이어 감 · 별도 저장소에 지점", s2 and cp2 and cp2[0]["code"]["shadow"] and "json" in made, (h2["session"].get("autopick"), cp2, made))
    check("git이 아닌 폴더에 .git을 만들지 않음", not os.path.exists(work2 + "/.git"))
    if cp2:
        st, rw = req("POST", "/api/sessions/%s/rewind" % sid2, {"cp": cp2[0]["id"], "what": "both"})
        check("그 지점으로 되돌리기", st == 200 and not os.path.exists(work2 + "/choice.txt") and open(work2 + "/b.txt").read() == "base\n", rw)
        check("대화 끝이 모델의 질문", hist(sid2)["messages"][-1]["role"] == "assistant", hist(sid2)["messages"][-1])
    rc = 0 if all(ok) else 1
finally:
    print("%d OK · %d FAIL" % (sum(ok), len(ok) - sum(ok)))
    try:
        for x in (sid, sid2):
            req("POST", "/api/sessions/%s/kill" % x, {})
    except Exception:
        pass
    srv.terminate()
    if rc:
        print(open(data + "/server.out").read()[-2500:])
    else:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(work2, ignore_errors=True)
        shutil.rmtree(data, ignore_errors=True)
sys.exit(rc)
