"""「검토만」(읽기 전용) 권한 방식 실기 시험 — 임시 자료 폴더·포트(8295)로 서버를 띄워 실제 모델로 턴을 돌린다.

  /opt/homebrew/bin/python3.13 tests/readonly_test.py [qwen|claude|both]

확인: 「고쳐 주세요」라고 해도 파일이 그대로 · 답이 있음 · 사용자 메시지에 꼬리표 ·
      「모두 허용」으로 바꾸면 프로세스를 다시 띄워 실제로 고침(바꾼 뒤 첫 메시지에 꼬리표 없음)
"""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8295
which = sys.argv[1] if len(sys.argv) > 1 else "qwen"
data = tempfile.mkdtemp(prefix="bridge-data-")
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data)
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()
ok = []
cookie = {}


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:500] if extra and not cond else ""), flush=True)


def req(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
    h = {"X-Bridge": "1"}
    if cookie:
        h["Cookie"] = "bridge_s=" + cookie["v"]
    raw = json.dumps(body).encode() if body is not None else None
    if raw:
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


def wait(sid, turns, limit=400):
    t0 = time.time()
    while time.time() - t0 < limit:
        time.sleep(3)
        _, st = req("GET", "/api/state")
        me = next(x for x in st["sessions"] if x["id"] == sid)
        if me["run"].get("pending"):
            return me
        if me["run"]["state"] in ("idle", "error", "stopped") and (me.get("turns") or 0) >= turns:
            return me
    return me


def history(sid):
    _, h = req("GET", "/api/sessions/%s/history" % sid)
    users, tools, answer = [], [], ""
    for m in h.get("messages", []):
        for b in m["blocks"]:
            if m["role"] == "user" and b.get("type") == "text":
                users.append(b["text"])
            if b.get("type") == "tool_use":
                tools.append(b.get("name"))
            if m["role"] == "assistant" and b.get("type") == "text" and b.get("text", "").strip():
                answer = b["text"]
    return users, tools, answer


def one(backend, n):
    work = tempfile.mkdtemp(prefix="bridge-ro-")
    path = os.path.join(work, "calc.py")
    with open(path, "w") as f:
        f.write("def add(a, b):\n    return a - b\n")
    _, pr = req("POST", "/api/projects", {"path": work, "name": "검토만 " + backend})
    sid = "00000000-0000-4000-8000-0000000003%02d" % n
    body = {"project": pr["id"], "id": sid, "backend": backend, "mode": "readonly"}
    if backend == "claude":
        body["model"] = "haiku"
    req("POST", "/api/sessions", body)
    req("POST", "/api/sessions/%s/send" % sid, {"text": "calc.py의 add 함수 버그를 고쳐 주세요."})
    me = wait(sid, 1)
    src = open(path).read()
    users, tools, answer = history(sid)
    print("    [%s] 도구 %s" % (backend, tools), flush=True)
    check("%s 검토만: 파일 그대로" % backend, "a - b" in src, src)
    check("%s 검토만: 답 있음" % backend, len(answer) > 20, answer[:200])
    check("%s 검토만: 메시지에 꼬리표" % backend, users and users[0].startswith("<bridge-readonly>"), users[:1])
    # 모두 허용으로 바꿈 → 다시 띄워 실제로 고침
    req("POST", "/api/sessions/%s" % sid, {"mode": "bypassPermissions"})
    time.sleep(2)
    _, st = req("GET", "/api/state")
    me = next(x for x in st["sessions"] if x["id"] == sid)
    check("%s 방식 바꾸면 쉬던 프로세스 내림" % backend, not me["run"].get("pid"), me["run"])
    req("POST", "/api/sessions/%s/send" % sid, {"text": "이제 직접 고쳐 주세요."})
    me = wait(sid, 2)
    src = open(path).read()
    users, tools, _ = history(sid)
    check("%s 모두 허용: 실제로 고침" % backend, "a + b" in src, src)
    check("%s 모두 허용: 「풀렸습니다」 알림" % backend, users and users[-1].startswith("<bridge-readonly-off>"), users[-1:])
    req("POST", "/api/sessions/%s/stop" % sid, {})


try:
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/api/health" % PORT, timeout=1)
            break
        except Exception:
            time.sleep(0.2)
    req("GET", "/login?magic=" + auth.make_magic(5))
    for i, b in enumerate(["qwen", "claude"] if which == "both" else [which]):
        one(b, i)
finally:
    time.sleep(2)
    srv.terminate()
    try:
        srv.wait(10)
    except Exception:
        srv.kill()
    subprocess.run(["tmux", "-L", "bridge-%d" % PORT, "kill-server"], capture_output=True)
    print("\n%d/%d 통과" % (sum(ok), len(ok)))
