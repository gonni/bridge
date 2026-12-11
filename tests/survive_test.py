"""붙잡이(tmux) 시험 — 서버가 턴 도중에 죽거나(SIGKILL) 내려가도(SIGTERM) claude 가 살아 턴을 끝내고,
다시 뜬 서버가 이어서 붙는지 본다. 임시 자료 폴더·:8297·tmux 소켓 bridge-8297, 모델 haiku.

  /opt/homebrew/bin/python3.13 tests/survive_test.py
"""
import http.client
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8297
work = tempfile.mkdtemp(prefix="bridge-survive-work-")
data = tempfile.mkdtemp(prefix="bridge-survive-data-")
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()
TMUX = [config.TMUX_BIN, "-L", "bridge-%d" % PORT]

ok = []
srv = None
cookie = {}
events = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra) if extra and not cond else ""), flush=True)


def start_server():
    global srv
    srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env)
    for _ in range(100):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
            return
        except Exception:
            time.sleep(0.1)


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


def sse(cid, stop):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=120)
    c.request("GET", "/api/events?cid=" + cid, headers={"Cookie": "bridge_s=" + cookie["v"]})
    r = c.getresponse()
    buf = b""
    while not stop.is_set():
        try:
            ch = r.read1(65536)
        except Exception:
            break
        if not ch:
            break
        buf += ch
        while b"\n\n" in buf:
            part, buf = buf.split(b"\n\n", 1)
            for line in part.split(b"\n"):
                if line.startswith(b"data: "):
                    events.append(json.loads(line[6:]))


def watch(sid):
    stop = threading.Event()
    cid = "t-%d" % time.time()
    threading.Thread(target=sse, args=(cid, stop), daemon=True).start()
    time.sleep(0.5)
    req("POST", "/api/watch", {"cid": cid, "sid": sid})
    return stop


def run_state(sid):
    st, s = req("GET", "/api/state")
    me = next((x for x in s.get("sessions", []) if x["id"] == sid), {}) if st == 200 else {}
    return me


def wait_for(pred, secs):
    t0 = time.time()
    while time.time() - t0 < secs:
        v = pred()
        if v:
            return v
        time.sleep(0.3)
    return None


def tmux_sessions():
    r = subprocess.run(TMUX + ["ls", "-F", "#{session_name}"], capture_output=True, text=True)
    return [x for x in r.stdout.split() if x]


try:
    start_server()
    tok = auth.make_magic(5)
    req("GET", "/login?magic=" + tok)
    check("로그인", cookie.get("v"))
    st, pr = req("POST", "/api/projects", {"path": work})
    sid = "22222222-3333-4444-8555-%012x" % int(time.time())
    st, ses = req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "claude", "model": "haiku",
                                             "mode": "bypassPermissions"})
    check("세션 만들기", st == 200, ses)

    # ---- 1. 턴 도중 SIGKILL
    stop = watch(sid)
    req("POST", "/api/sessions/%s/send" % sid,
        {"text": "Bash 도구로 `sleep 20 && echo survived > survive.txt` 를 한 번 실행한 뒤 '끝' 한 단어로만 답하세요."})
    got = wait_for(lambda: any(e.get("t") == "blk" and e.get("name") == "Bash" for e in events), 90)
    check("Bash 도구 시작", got)
    time.sleep(3)
    names = tmux_sessions()
    check("tmux 세션 있음", len(names) == 1, names)
    os.kill(srv.pid, signal.SIGKILL)
    srv.wait()
    stop.set()
    time.sleep(1)
    check("서버 SIGKILL 뒤에도 tmux 세션 살아 있음", tmux_sessions() == names, tmux_sessions())
    events.clear()
    start_server()
    me = run_state(sid)
    check("다시 뜬 서버: 세션이 바쁨(busy)으로 다시 붙음", (me.get("run") or {}).get("state") == "busy", me.get("run"))
    stop = watch(sid)
    res = wait_for(lambda: [e for e in events if e.get("t") == "result"], 90)
    check("다시 붙은 뒤 결과(result) 받음", res, [e.get("t") for e in events][-20:])
    check("survive.txt 생김", os.path.exists(os.path.join(work, "survive.txt")))
    me = run_state(sid)
    check("상태: idle · 턴 1(두 번 세지 않음)", me.get("run", {}).get("state") == "idle" and me.get("turns") == 1,
          (me.get("run"), me.get("turns")))
    stop.set()

    # ---- 2. 권한 카드를 기다리는 중 SIGTERM(정상 종료)
    req("POST", "/api/sessions/%s" % sid, {"mode": "default"})
    events.clear()
    stop = watch(sid)
    req("POST", "/api/sessions/%s/send" % sid,
        {"text": "Bash 도구로 `echo perm-ok > perm.txt` 를 실행한 뒤 '됨' 한 단어로만 답하세요."})
    perm = wait_for(lambda: [e for e in events if e.get("t") == "perm"], 90)
    check("권한 카드 받음", perm, [e.get("t") for e in events][-10:])
    srv.terminate()
    srv.wait(timeout=15)
    stop.set()
    time.sleep(1)
    check("서버 SIGTERM 뒤에도 tmux 세션 살아 있음", len(tmux_sessions()) == 1, tmux_sessions())
    events.clear()
    start_server()
    st, h = req("GET", "/api/sessions/%s/history" % sid)
    live = (h or {}).get("live") or {}
    pend = live.get("pending") or []
    check("다시 붙은 뒤 권한 카드가 남아 있음", perm and pend and pend[0]["rid"] == perm[0]["req"]["rid"], pend)
    stop = watch(sid)
    if pend:
        req("POST", "/api/sessions/%s/respond" % sid, {"rid": pend[0]["rid"], "behavior": "allow"})
    res = wait_for(lambda: [e for e in events if e.get("t") == "result"], 90)
    check("허용 뒤 결과 받음", res)
    check("perm.txt 생김", os.path.exists(os.path.join(work, "perm.txt")))
    me = run_state(sid)
    check("턴 2", me.get("turns") == 2, me.get("turns"))

    # ---- 3. 끄기 → 붙잡이·실행 폴더 정리
    req("POST", "/api/sessions/%s/stop" % sid, {})
    gone = wait_for(lambda: not tmux_sessions() and not os.listdir(config.RUNS), 20)
    check("끄면 tmux 세션·실행 폴더가 사라짐", gone, (tmux_sessions(), os.listdir(config.RUNS)))
    stop.set()
finally:
    if srv and srv.poll() is None:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:
            srv.kill()
    subprocess.run(TMUX + ["kill-server"], capture_output=True)

print("\n%d/%d 통과" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
