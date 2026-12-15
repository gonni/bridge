"""MCP 서버 관리(server/mcpman.py) 시험 — 임시 HOME에서 진짜 claude CLI로 고치고, 가짜 MCP 서버에 붙어 본다.

확인: 사용자·로컬·프로젝트 범위 등록/읽기 · 값 가리기 · 가린 값(KEEP) 유지 · 이름 바꾸기 · 같은 이름 거절 · 지우기 ·
HTTP(JSON 답 · SSE 답 · 세션 머리글 · 401 메시지) · stdio(잡글 섞인 출력 · 죽는 서버 · 답 없는 서버) · ${VAR} 풀기 · 설정 변경 시각.
    /opt/homebrew/bin/python3.13 tests/mcpman_test.py
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REAL_CLAUDE = os.path.expanduser("~/.local/bin/claude")
tmp = tempfile.mkdtemp(prefix="bridge-mcp-", dir="/var/tmp")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
os.environ["BRIDGE_CLAUDE"] = REAL_CLAUDE
os.environ["BRIDGE_MCP_PRESETS"] = os.path.join(tmp, "presets.json")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.makedirs(os.environ["BRIDGE_DATA"], exist_ok=True)

from server import config, mcpman  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


PROJ = os.path.join(tmp, "proj")
os.makedirs(PROJ)
mcpman._projects = lambda: [{"id": "p1", "name": "proj", "path": PROJ, "real": os.path.realpath(PROJ)}]
TOOLS = [{"name": "status", "description": "상태", "annotations": {"readOnlyHint": True}, "inputSchema": {"type": "object", "properties": {}}},
         {"name": "create", "title": "만들기", "description": "새로", "inputSchema": {"type": "object", "properties": {"q": {}, "n": {}}, "required": ["q"]}}]


# ---------------------------------------------------------------- 가짜 HTTP MCP
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_DELETE(self):
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if self.headers.get("Authorization") != "Bearer good-secret-1234":
            b = json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "열쇠가 필요합니다"}}).encode()
            self.send_response(401); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            return
        if "id" not in body:
            self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers()
            return
        if body["method"] == "initialize":
            res = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fake", "version": "9"}, "instructions": "먼저 목록"}
        elif body["method"] == "tools/list":
            if self.path.startswith("/sse") and self.headers.get("Mcp-Session-Id") != "S1":
                res = None
            else:
                cur = (body.get("params") or {}).get("cursor")
                res = {"tools": TOOLS[1:]} if cur else {"tools": TOOLS[:1], "nextCursor": "c2"}
        else:
            res = {}
        o = {"jsonrpc": "2.0", "id": body["id"], "result": res} if res is not None else {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -1, "message": "세션 없음"}}
        if self.path.startswith("/sse"):
            b = ("event: message\ndata: {\"jsonrpc\":\"2.0\",\"method\":\"notifications/progress\"}\n\n" + "event: message\ndata: " + json.dumps(o) + "\n\n").encode()
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Mcp-Session-Id", "S1")
        else:
            b = json.dumps(o).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = "http://127.0.0.1:%d" % srv.server_address[1]

# ---------------------------------------------------------------- 가짜 stdio MCP
STDIO = os.path.join(tmp, "fake_stdio.py")
open(STDIO, "w").write(r'''
import json, os, sys, time
mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
print("잡글: 시작합니다", flush=True)
sys.stderr.write("stderr 기록\n"); sys.stderr.flush()
if mode == "die":
    sys.stderr.write("설정 파일이 없습니다\n"); sys.exit(3)
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    if mode == "hang": time.sleep(30)
    if m["method"] == "initialize":
        r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fs", "version": os.environ.get("FAKE_V", "?")}}
    else:
        r = {"tools": [{"name": "read_file", "inputSchema": {"properties": {"path": {}}, "required": ["path"]}}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
''')


def find(name, scope="user"):
    return next((s for s in mcpman.listing()["servers"] if s["name"] == name and s["scope"] == scope), None)


try:
    print("· 등록·읽기·가리기")
    t0 = time.time()
    mcpman.save({"name": "web1", "scope": "user", "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": "Bearer good-secret-1234"}}})
    s = find("web1")
    check("사용자 범위에 등록", s and s["url"] == BASE + "/mcp")
    check("머리글 값 가림(끝 4자만)", s and s["headers"]["Authorization"] == "Bearer ••••1234", s)
    check("목록 JSON에 원래 열쇠 없음", "good-secret" not in json.dumps(mcpman.listing()))
    check("설정 변경 시각 기록", mcpman.CHANGED["t"] >= t0)
    try:
        mcpman.save({"name": "web1", "scope": "user", "config": {"type": "http", "url": BASE + "/x"}})
        check("같은 이름 거절", False)
    except mcpman.Err as e:
        check("같은 이름 거절", e.code == 409)
    try:
        mcpman.save({"name": "bad name", "scope": "user", "config": {"type": "http", "url": BASE}})
        check("이상한 이름 거절", False)
    except mcpman.Err as e:
        check("이상한 이름 거절", e.code == 400)

    print("· HTTP 연결 시험")
    r = mcpman.probe({"name": "web1", "scope": "user"})
    check("JSON 답으로 연결", r["ok"] and r["server"] == "fake" and r["instructions"] == "먼저 목록", r)
    check("tools/list 다음 쪽(cursor)까지", [t["name"] for t in r.get("tools", [])] == ["status", "create"], r.get("tools"))
    check("읽기 표시·필수 아닌 인자 ?", r["tools"][0]["ro"] and r["tools"][1]["params"] == ["q", "n?"], r.get("tools"))
    check("결과를 목록에 붙임", (find("web1").get("check") or {}).get("ok"))
    r = mcpman.probe({"scope": "user", "config": {"type": "http", "url": BASE + "/sse", "headers": {"Authorization": "Bearer good-secret-1234"}}})
    check("SSE 답 + Mcp-Session-Id 이어 보냄", r["ok"] and len(r["tools"]) == 2, r)
    r = mcpman.probe({"scope": "user", "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": "Bearer nope"}}})
    check("401 이면 서버의 메시지 + 인증 안내", not r["ok"] and "401" in r["error"] and "열쇠가 필요합니다" in r["error"], r)
    r = mcpman.probe({"scope": "user", "config": {"type": "http", "url": "http://127.0.0.1:9/mcp"}})
    check("닿지 않으면 연결 실패", not r["ok"] and "연결 실패" in r["error"], r)

    print("· 고치기(가린 값 유지·이름 바꾸기)")
    mcpman.save({"name": "web2", "scope": "user", "orig": {"name": "web1", "scope": "user"},
                 "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": mcpman.KEEP}}})
    check("이름 바꿈 — 옛 이름 없음", find("web1") is None and find("web2") is not None)
    check("KEEP이면 원래 열쇠 유지", mcpman._find("web2", "user", None)["headers"]["Authorization"] == "Bearer good-secret-1234")
    r = mcpman.probe({"name": "web2", "scope": "user"})
    check("고친 뒤에도 연결", r["ok"], r)
    r = mcpman.probe({"scope": "user", "orig": {"name": "web2", "scope": "user"},
                      "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": mcpman.KEEP}}})
    check("저장 전 시험도 KEEP 되살림", r["ok"], r)

    print("· stdio · 로컬·프로젝트 범위")
    os.environ["FAKE_V"] = "from-env"
    mcpman.save({"name": "fs", "scope": "local", "pid": "p1", "config": {"type": "stdio", "command": sys.executable, "args": [STDIO], "env": {"FAKE_V": "v${NOPE:-7}"}}})
    s = find("fs", "local")
    check("로컬 범위 — 프로젝트 이름 붙음", s and s["pid"] == "p1" and s["project"] == "proj", s)
    r = mcpman.probe({"name": "fs", "scope": "local", "pid": "p1"})
    check("stdio — 잡글 건너뛰고 연결 · ${VAR:-기본} 풀기", r["ok"] and r["version"] == "v7" and r["tools"][0]["name"] == "read_file", r)
    r = mcpman.probe({"scope": "user", "config": {"type": "stdio", "command": sys.executable, "args": [STDIO, "die"]}})
    check("죽는 서버 — 종료 코드·stderr 끝", not r["ok"] and "설정 파일이 없습니다" in r["error"], r)
    t1 = time.time()
    r = mcpman.probe_cfg({"type": "stdio", "command": sys.executable, "args": [STDIO, "hang"]}, timeout=2)
    check("답 없는 서버 — 시간 한도", not r["ok"] and "답이 없습니다" in r["error"] and time.time() - t1 < 8, r)
    r = mcpman.probe({"scope": "user", "config": {"type": "stdio", "command": "/no/such/bin"}})
    check("없는 명령", not r["ok"] and "실행 실패" in r["error"], r)
    mcpman.save({"name": "shared", "scope": "project", "pid": "p1", "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": "${ASE_KEY}"}}})
    check("프로젝트 범위 → .mcp.json", "shared" in json.load(open(os.path.join(PROJ, ".mcp.json")))["mcpServers"])
    check("${환경변수} 값은 가리지 않음", find("shared", "project")["headers"]["Authorization"] == "${ASE_KEY}")
    from server import runner
    runner._ENV = {**runner.base_env(), "ASE_KEY": "Bearer good-secret-1234"}   # 세션이 받는 로그인 셸 환경에 있다고 치고
    r = mcpman.probe({"name": "shared", "scope": "project", "pid": "p1"})
    check("머리글의 ${VAR}를 세션과 같은 환경에서 풂", r["ok"], r)

    print("· 미리 정한 서버")
    json.dump([{"name": "ase", "label": "올시잉아이", "type": "http", "url": BASE + "/mcp", "header": "Authorization", "header_prefix": "Bearer "}],
              open(os.environ["BRIDGE_MCP_PRESETS"], "w"))
    pre = mcpman.listing()["presets"]
    check("미리 정한 서버 — 아직 안 붙임", pre and pre[0]["name"] == "ase" and not pre[0]["installed"], pre)
    mcpman.save({"name": "ase", "scope": "user", "config": {"type": "http", "url": BASE + "/mcp", "headers": {"Authorization": "Bearer good-secret-1234"}}})
    check("붙인 뒤 installed", mcpman.listing()["presets"][0]["installed"])

    print("· 지우기")
    for n, sc, pid in (("web2", "user", None), ("fs", "local", "p1"), ("shared", "project", "p1"), ("ase", "user", None)):
        mcpman.remove({"name": n, "scope": sc, "pid": pid})
    check("모두 지움", mcpman.listing()["servers"] == [], mcpman.listing()["servers"])
    try:
        mcpman.remove({"name": "web2", "scope": "user"})
        check("없는 것 지우기 404", False)
    except mcpman.Err as e:
        check("없는 것 지우기 404", e.code == 404)
    check("시험 결과 기록에 열쇠 없음", "good-secret" not in open(mcpman.CHECKS_PATH).read())
finally:
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)

print("\n%d OK, %d FAIL" % (ok, fail))
sys.exit(1 if fail else 0)
