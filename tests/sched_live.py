"""예약 지시 실기 시험 — 임시 자료 폴더·포트로 서버를 띄우고, 정한 시각 예약이 실제 Claude(haiku) 세션에 보내져 답이 오는지 본다.

  /opt/homebrew/bin/python3.13 tests/sched_live.py

확인: /api/sched 목록·만들기·고치기·취소 · 지난 시각 거절 · 시각 예약 → 서버가 세션에 보냄 → 결과 사건 · 예약 상태 sent ·
      상태(/api/state)에 sched 칸 · 세션 지우면 기다리던 예약 취소. (한도 감지는 tests/sched_test.py 가 가짜로 본다)
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8297
work = tempfile.mkdtemp(prefix="bridge-sched-work-")
data = tempfile.mkdtemp(prefix="bridge-sched-data-")
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data, BRIDGE_RATE_PROBE="off")
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env, stdout=subprocess.DEVNULL)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:600] if extra and not cond else ""), flush=True)


for _ in range(50):
    try:
        urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
        break
    except Exception:
        time.sleep(0.2)

cookie = {}


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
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


try:
    req("GET", "/login?magic=" + auth.make_magic(5))
    st, pr = req("POST", "/api/projects", {"path": work, "name": "예약 시험"})
    check("프로젝트", st == 200 and pr.get("id"), pr)
    sid = "22222222-3333-4444-8555-%012x" % int(time.time())
    st, ses = req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "claude", "model": "haiku", "mode": "bypassPermissions"})
    check("세션", st == 200, ses)

    events = []
    stop = threading.Event()

    def sse():
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
        c.request("GET", "/api/events?cid=sched-t", headers={"Cookie": "bridge_s=" + cookie["v"]})
        r = c.getresponse()
        buf = b""
        while not stop.is_set():
            ch = r.read1(65536)
            if not ch:
                break
            buf += ch
            while b"\n\n" in buf:
                part, buf = buf.split(b"\n\n", 1)
                for line in part.split(b"\n"):
                    if line.startswith(b"data: "):
                        events.append(json.loads(line[6:]))

    threading.Thread(target=sse, daemon=True).start()
    time.sleep(0.5)
    req("POST", "/api/watch", {"cid": "sched-t", "sid": sid})

    st, g = req("GET", "/api/sched")
    check("목록(빈 것) + 기본 이어 하기 글", st == 200 and g["items"] == [] and g.get("resume_text"), g)
    st, r = req("POST", "/api/sched", {"sid": sid, "text": "x", "when": "at", "at": time.time() - 3600})
    check("지난 시각 거절(400)", st == 400, r)
    st, r = req("POST", "/api/sched", {"sid": sid, "text": "나중", "when": "at", "at": time.time() + 3600})
    check("시각 예약 만들기", st == 200 and r["item"]["state"] == "wait", r)
    later = r["item"]["id"]
    st, r = req("POST", "/api/sched/%s/update" % later, {"text": "고친 나중"})
    check("고치기", st == 200 and any(x["id"] == later and x["text"] == "고친 나중" for x in r["items"]), r)
    st, r = req("POST", "/api/sched/%s/cancel" % later, {})
    check("취소", st == 200 and any(x["id"] == later and x["state"] == "cancelled" for x in r["items"]), r)
    st, r = req("POST", "/api/sched/%s/cancel" % later, {})
    check("두 번 취소 → 409", st == 409, r)
    st, r = req("POST", "/api/sched", {"sid": sid, "when": "reset"})
    check("한도 초기화 예약 만들기(글 비우면 기본 이어 하기)", st == 200 and r["item"]["when"] == "reset" and "이어" in r["item"]["text"], r)
    req("POST", "/api/sched/%s/cancel" % r["item"]["id"], {})

    st, r = req("POST", "/api/sched", {"sid": sid, "text": "Reply with exactly one word: SCHEDOK", "when": "at", "at": time.time() + 3})
    iid = r["item"]["id"]
    check("곧 보낼 예약", st == 200, r)
    t0 = time.time()
    while time.time() - t0 < 120 and not any(e.get("t") == "result" and e.get("sid") == sid for e in events):
        time.sleep(0.5)
    res = [e for e in events if e.get("t") == "result" and e.get("sid") == sid]
    check("서버가 세션에 보내 턴이 끝남", res and not res[0].get("is_error"), res or [e.get("t") for e in events][-20:])
    sch = [e for e in events if e.get("t") == "sched"]
    check("sched 사건이 화면에 감", bool(sch))
    st, g = req("GET", "/api/sched")
    check("예약 상태 sent", any(x["id"] == iid and x["state"] == "sent" for x in g["items"]), g)
    msgs = [e for e in events if e.get("t") == "msg" and e.get("sid") == sid]
    said = json.dumps(msgs, ensure_ascii=False)
    check("보낸 글이 대화에 들어감 · 답에 SCHEDOK", "SCHEDOK" in said, said[-600:])
    st, stt = req("GET", "/api/state")
    check("상태에 sched 칸", isinstance(stt.get("sched"), list) and stt["sched"])

    st, r = req("POST", "/api/sched", {"sid": sid, "text": "지워질 것", "when": "at", "at": time.time() + 3600})
    gone = r["item"]["id"]
    req("POST", "/api/sessions/%s/delete" % sid, {})
    st, g = req("GET", "/api/sched")
    check("세션 지우면 기다리던 예약 취소", any(x["id"] == gone and x["state"] == "cancelled" for x in g["items"]), g)
    stop.set()
finally:
    srv.terminate()
    try:
        srv.wait(timeout=10)
    except Exception:
        srv.kill()
    if config.TMUX_BIN:
        subprocess.run([config.TMUX_BIN, "-L", "bridge-%d" % PORT, "kill-server"], capture_output=True)

print("\n%d/%d 통과" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
