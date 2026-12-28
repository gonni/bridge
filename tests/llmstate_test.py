"""로컬 모델 꺼짐 감시(server/llmstate.py) · 기능별 모델 고르기(server/llmroute.py) 시험.

가짜 OpenAI 서버 둘(A = qwen, B = muse)을 두고 번갈아 끄고 켠다.
확인: 모두 꺼짐 → 모든 기능이 부르지 않고 쉼 · A만 켜짐 → 활성 = A · A 꺼지고 B 켜짐 → 활성 기능은 B로 옮겨 가고
      「A일 때만」 기능은 쉼 · Claude 를 고를 수 없는 기능(한국어 정제)은 활성으로 · 같은 포트에 다른 모델이면 꺼짐 ·
      reasoning_effort 를 그 모델에만 보냄 · 호출이 실패하면 곧바로 다시 보고 꺼짐 · 자동 갱신 전체 끔 · 설정 값 거르기.
    /opt/homebrew/bin/python3.13 tests/llmstate_test.py
"""
import http.server, json, os, socket, sys, tempfile, threading, time
tmp = tempfile.mkdtemp(prefix="bridge-llm-")


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


PA, PB = free_port(), free_port()
os.environ.update(HOME=tmp, BRIDGE_DATA=os.path.join(tmp, "data"), BRIDGE_ENV_FILE="/dev/null", BRIDGE_CLAUDE="off")
os.environ["BRIDGE_LLM_URL"] = "http://127.0.0.1:%d/v1/chat/completions" % PA
os.environ["BRIDGE_LOCAL_LLMS"] = "qa=http://127.0.0.1:%d/v1, mb=http://127.0.0.1:%d/v1" % (PA, PB)
os.environ["BRIDGE_QWEN_MODELS"] = "qa=Qwen A, mb=Muse B"
os.environ["BRIDGE_LOCAL_LLM_EFFORT"] = "mb=low"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server import config, llmroute, llmstate, tasksync, tidy, store, digest, decide, engines
config.ensure_dirs(); store.load()
ok = 0; bad = 0


def check(name, cond):
    global ok, bad
    print(("  OK   " if cond else "  FAIL ") + name); ok += bool(cond); bad += (not cond)


SEEN = []      # (서버 이름, 요청 본문)


def server(port, mid, tag):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            b = json.dumps({"data": [{"id": H.mid}]}).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            SEEN.append((tag, body))
            b = json.dumps({"choices": [{"message": {"content": json.dumps({"title": tag, "items": []})}}], "usage": {}}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    H.mid = mid
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, H


def stop(srv):
    srv.shutdown(); srv.server_close()


ev = []; llmstate.PUBLISH = ev.append
check("로컬 모델 둘 등록(이름은 관문 이름표에서)", [(x["id"], x["label"]) for x in config.LOCAL_LLMS] == [("qa", "Qwen A"), ("mb", "Muse B")])
check("기본 경로 = 활성 로컬 모델(BRIDGE_HELPER=llm)", config.HELPER == "llm" and llmroute.choice("titles") == "active")

# ---- 모두 꺼짐
check("둘 다 꺼짐 → 꺼짐", llmstate.check() is False and llmstate.is_down())
check("꺼짐 알림 1번", len(ev) == 1 and ev[0]["llm"]["up"] is False and len(ev[0]["llm"]["models"]) == 2)
llmstate.check(); check("같은 상태면 알림 없음", len(ev) == 1)
t0 = time.time()
try:
    tasksync.call_llm("s", "u"); check("call_llm 막힘", False)
except llmstate.Down as e:
    check("call_llm 이 부르지 않고 Down(OSError) — %.3fs" % (time.time() - t0), isinstance(e, OSError) and time.time() - t0 < 0.1)
check("digest.qwen_ok 거짓", digest.qwen_ok() is False)
check("helper_down 문구", digest.helper_down() == llmstate.DOWN_MSG)
try:
    decide._qwen("s", "p"); check("decide 막힘", False)
except decide.QwenOff as e:
    check("decide 도 Down 문구", str(e) == llmstate.DOWN_MSG)
check("제목 정리 쉼(되물림 없이)", tidy.titles_pass() == 0 and tidy._off_until == 0)

# ---- A 켜짐
sa, HA = server(PA, "qa", "A")
check("A 켜짐 → 활성 A", llmstate.check() and llmstate.active()["id"] == "qa" and ev[-1]["llm"]["active"] == "qa")
raw, _ = tasksync.call_llm("s", "u", feature="titles")
check("제목 → A로 부름", json.loads(raw)["title"] == "A" and SEEN[-1][1]["model"] == "qa")
check("A에는 reasoning_effort 안 보냄", "reasoning_effort" not in SEEN[-1][1])

# ---- 기능별 고르기: 제목 = B일 때만, 정제 = Claude(못 고름 → 활성)
store.update_settings(llm_routes=llmroute.clean({"titles": "model:mb", "kofix": "claude", "tasks": "off", "bogus": "active", "qsum": "weird"}))
check("설정 거르기(모르는 기능·값 버림, 정제의 claude 버림)", store.settings()["llm_routes"] == {"titles": "model:mb", "tasks": "off"})
store.update_settings(llm_routes={"titles": "model:mb", "kofix": "claude", "tasks": "off"})   # 손으로 넣은 값이어도
check("정제는 claude 를 골라도 활성으로", llmroute.choice("kofix") == "active")
ok_, why, paused = llmroute.available("titles")
check("제목(B일 때만) — B 꺼져 있어 쉼", not ok_ and paused and "Muse B" in why)
check("업무 지도 끔 → 쉼 아님(정해 둔 끔)", llmroute.available("tasks") == (False, config.HELPER_OFF_MSG, False))
check("제목 정리 쉼", tidy.titles_pass() == 0 and tidy._off_until == 0)
try:
    tasksync.call_llm("s", "u", feature="titles"); check("B일 때만 → 막힘", False)
except llmstate.Down:
    check("B일 때만 → 부르지 않음", True)
v = llmroute.view()
check("화면용 view: 기능 9개 · 쉼 표시 · 지금 쓰는 모델", len(v["features"]) == 9 and next(f for f in v["features"] if f["key"] == "titles")["paused"]
      and next(f for f in v["features"] if f["key"] == "digest")["use"] == "Qwen A")
check("helper 이름 = 로컬 모델(여럿)", engines.helper()["name"] == "로컬 모델" and engines.helper()["kofix"] is True)

# ---- A 꺼지고 B 켜짐(GPU 한 장에 번갈아)
stop(sa)
sb, HB = server(PB, "mb", "B")
n = len(ev)
llmstate.check()
check("A 꺼짐·B 켜짐 → 활성 B, 알림", llmstate.active()["id"] == "mb" and not llmstate.is_down() and llmstate.is_down("qa") and len(ev) == n + 1)
raw, _ = tasksync.call_llm("s", "u", feature="digest")
check("활성 기능(진행 현황) → B로 옮겨 감", json.loads(raw)["title"] == "B" and SEEN[-1][1]["model"] == "mb")
check("B에는 reasoning_effort=low", SEEN[-1][1].get("reasoning_effort") == "low")
raw, _ = tasksync.call_llm("s", "u", feature="titles")
check("제목(B일 때만) → 이제 B로", json.loads(raw)["title"] == "B")
store.update_settings(llm_routes={"*": "model:qa"})
check("기본 = A일 때만 → 모든 기능 쉼", all(not llmroute.available(k)[0] for k, _, _ in llmroute.FEATURES))
store.update_settings(llm_routes={})

# ---- 같은 포트에 다른 모델이 떠 있으면 꺼짐
HB.mid = "other"
llmstate.check()
check("다른 모델이 떠 있으면 꺼짐(까닭에 이름)", llmstate.is_down("mb") and "other" in llmstate.status()["models"][1]["why"])
HB.mid = "mb"

# ---- 호출 실패 → 곧바로 다시 확인
llmstate.check()
th = threading.Thread(target=llmstate.loop, daemon=True); th.start()
stop(sb)
try:
    tasksync.call_llm("s", "u")
except Exception as e:
    check("호출 실패는 연결 오류로 분류", llmstate.conn_error(e))
for _ in range(30):
    if llmstate.is_down():
        break
    time.sleep(0.2)
check("호출이 실패하면 곧바로 다시 보고 꺼짐", llmstate.is_down())

# ---- 자동 갱신 전체 끔
sa, HA = server(PA, "qa", "A")
llmstate.check()
store.update_settings(auto_refresh=False)
check("자동 갱신 끔 → 제목 정리 쉼", tidy.titles_pass() == 0)
check("설정 기본값 있음", "auto_refresh" in store.DEFAULT_SETTINGS and "llm_routes" in store.DEFAULT_SETTINGS)
print("\n%d OK, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
