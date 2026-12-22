"""안전한 rm 자동 허용 — 실제 Claude Code CLI(haiku 한 턴)로 끝까지 확인.

  /opt/homebrew/bin/python3.13 tests/saferm_live.py

「모두 허용」 세션(설정 auto_allow_bypass 기본 켬)에서 CLI가 안전 확인으로 묻는 두 명령 —
① `bash -c 'rm -f /tmp/…/a.txt; …'` ② 변수가 섞인 rm — 이 모두 카드 없이 지나가는지(자동 허용 흔적·감사 기록, 파일이 지워짐).
카드가 뜨면 시험은 거부로 답하고 FAIL 로 알린다. 뿌리 경로 rm 을 묻는 것은 saferm_test.py 에서(실제로 돌리지 않음).
"""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8296
work = tempfile.mkdtemp(prefix="bridge-work-", dir="/var/tmp")
data = tempfile.mkdtemp(prefix="bridge-data-", dir="/var/tmp")
scratch = tempfile.mkdtemp(prefix="bridge-saferm-live-", dir="/tmp")
victim = os.path.join(scratch, "a.txt")
open(victim, "w").write("x")
env = dict(os.environ, BRIDGE_PORT=str(PORT), BRIDGE_DATA=data)
srv = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=HERE, env=env)
sys.path.insert(0, HERE)
os.environ["BRIDGE_DATA"] = data
from server import auth, config  # noqa: E402
config.DATA = data
config.ensure_dirs()
ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra) if extra and not cond else ""), flush=True)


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
    st, pr = req("POST", "/api/projects", {"path": work, "name": "시험"})
    sid = "11111111-2222-4333-8444-%012x" % int(time.time())
    st, ses = req("POST", "/api/sessions", {"project": pr["id"], "id": sid, "backend": "claude", "model": "haiku", "mode": "bypassPermissions"})
    check("모두 허용 세션 만들기", st == 200 and ses.get("mode") == "bypassPermissions", ses)
    events, stop, cid = [], threading.Event(), "test-client"

    def sse():
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        c.request("GET", "/api/events?cid=" + cid, headers={"Cookie": "bridge_s=" + cookie["v"]})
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
    req("POST", "/api/watch", {"cid": cid, "sid": sid})
    open(os.path.join(work, "env.sh"), "w").write("export BRIDGE_T=1\n")
    # CLI가 「This shell -c script runs rm and could not be checked」로 묻는 형태(12-12 실제로 물었던 빌드 명령에서 실행 파일만 echo 로 바꿈).
    # 단순한 bash -c 'rm …' 는 묻지 않는다 — CLI가 바뀌어 이 형태도 안 묻게 되면 아래 「자동 허용 흔적」이 FAIL 로 알려 준다.
    shape = ("cd %s; bash -c 'source ./env.sh >/dev/null && echo gradlew -Papp.suffix=.fieldtest -Pcommunity.url= :app:bundleDebug -q 2>&1 "
             "| grep -E \"^e:|FAIL\" | head; rm -f %s; echo java -jar .tools/bundletool/bundletool.jar build-apks "
             "--bundle=app/build/outputs/bundle/debug/app-debug.aab --output=/tmp/emu/ft.apks --local-testing --connected-device "
             "--device-id=RFKL10420XV --adb=$(command -v adb) --ks=$ANDROID_USER_HOME/debug.keystore --ks-pass=pass:android "
             "--ks-key-alias=androiddebugkey --key-pass=pass:android >/dev/null 2>&1'; echo %s")
    c1 = shape % (work, victim, "one-done")
    c2 = shape % (work, "$BRIDGE_NOPE_UNSET/bridge-saferm-nope.txt", "two-done")
    st, r = req("POST", "/api/sessions/%s/send" % sid,
                {"text": "시험입니다. Bash 도구로 아래 두 명령을 글자 하나 바꾸지 말고 차례로 따로 실행하고(거부되면 다시 시도하지 말 것), "
                         "끝나면 「끝」이라고만 답하세요.\n1) %s\n2) %s" % (c1, c2)})
    check("보내기", st == 200, r)
    t0, asked = time.time(), []
    while time.time() - t0 < 150:
        for e in list(events):
            if e.get("t") == "perm" and e["req"]["rid"] not in [a["rid"] for a in asked]:
                asked.append(e["req"])
                req("POST", "/api/sessions/%s/respond" % sid, {"rid": e["req"]["rid"], "behavior": "deny", "message": "시험: 거부"})
        if any(e.get("t") == "result" for e in events):
            break
        time.sleep(0.3)
    autos = [e for e in events if e.get("t") == "perm_auto"]
    if os.environ.get("SAFERM_DEBUG"):
        for e in events:
            if e.get("t") == "msg":
                print("   msg:", json.dumps(e.get("msg"), ensure_ascii=False)[:400])
    check("턴이 끝남", any(e.get("t") == "result" for e in events))
    check("/tmp 고정 경로 rm → 자동 허용 흔적", len(autos) >= 1 and "a.txt" in autos[0].get("why", ""), autos)
    check("그 명령이 실제로 실행됨(파일 지워짐)", not os.path.exists(victim))
    log = open(os.path.join(data, "logs", "audit.log"), encoding="utf-8").read()
    check("감사 기록", "auto-allow %s Bash bypass [safetyCheck]" % sid in log, log[-400:])
    check("변수가 섞인 rm 도 자동 허용 흔적", len(autos) == 2 and "BRIDGE_NOPE_UNSET" in autos[1].get("why", ""), autos)
    check("카드가 한 번도 뜨지 않음", not asked, [dict(a, input=str(a.get("input"))[:120]) for a in asked])
    stop.set()
finally:
    srv.terminate()
    try:
        srv.wait(8)
    except Exception:
        srv.kill()
    for d in (work, data, scratch):
        shutil.rmtree(d, ignore_errors=True)
    print("\n%d/%d 통과" % (sum(ok), len(ok)))
sys.exit(0 if ok and all(ok) else 1)
