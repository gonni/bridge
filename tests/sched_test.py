"""예약 지시(server/sched.py) — 한도 초기화 감지 → 세션에 메시지 보내기 시험. Claude·네트워크를 부르지 않는다(가짜 확인·가짜 보내기).

확인: 한도에 걸린 턴 → 자동 이어 하기 예약(설정 끄면 안 함·이미 예약 있으면 안 함) · 초기화 전에는 안 보냄 ·
초기화 뒤 확인이 「답함」이면 보냄 · 아직 막혔으면 새 초기화 시각으로 미룸 · 다른 세션 응답이 「허용」을 먼저 알려 주면 확인 없이 보냄 ·
세션이 작업 중이면 기다림 · 정한 시각 예약 · 취소·지금 보내기 · 연속 한도 멈춤 · Claude 아닌 세션 거절 · 저장·다시 읽기 ·
runner 의 한도 판정(rate_limit_event rejected · 한도 오류 글).
    /opt/homebrew/bin/python3.13 tests/sched_test.py
"""
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp(prefix="bridge-sched-", dir="/var/tmp")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, runner, sched, store  # noqa: E402

config.ensure_dirs()
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


SENT = []
PROBES = []
PROBE_RESULT = {"answered": False, "status": "rejected", "error": "You've hit your limit · resets 3pm"}


def fake_deliver(sid, text):
    SENT.append((sid, text))


def fake_probe(timeout=60):
    PROBES.append(time.time())
    runner.LAST_PROBE.clear()
    runner.LAST_PROBE.update(PROBE_RESULT, ts=time.time())
    return True, "" if PROBE_RESULT["answered"] else PROBE_RESULT["error"]


sched.DELIVER = fake_deliver
sched.STAGGER = 0
runner.probe_rate = fake_probe
runner.save_rate = lambda: None

proj = os.path.join(tmp, "proj")
os.makedirs(proj)
p = store.add_project("시험", proj)
A, B, C, Q = ("00000000-0000-4000-8000-0000000005a%d" % i for i in range(4))
for sid in (A, B, C):
    store.add_session(sid, p["id"], "claude", cwd=proj)
store.add_session(Q, p["id"], "qwen", cwd=proj)

now = time.time()


def set_rate(fh_reset, fh_status="allowed", util=0.5, ts=None):
    runner.RATE.update(five_hour={"utilization": util, "resetsAt": fh_reset, "status": fh_status},
                       seven_day={"utilization": 0.3, "resetsAt": now + 5 * 86400, "status": "allowed"}, ts=ts or time.time())


def reset_probe_cache():
    sched._probe["t"] = 0


print("— 한도에 걸림 → 자동 예약")
set_rate(now + 1800, "rejected", 1.0)
x = sched.on_limit(A, {"status": "rejected", "resetsAt": now + 1800, "rateLimitType": "five_hour"}, "You've hit your limit")
check("자동 이어 하기 예약이 생김", x and x["auto"] and x["when"] == "reset" and x["target"] == now + 1800, x)
check("글은 기본 이어 하기 문구", x and "이어서" in x["text"])
check("세션에 「한도에 걸려 멈춤」 표시(limit_hit·limit_reset)", store.session(A).get("limit_hit") and store.session(A).get("limit_reset") == now + 1800)
check("같은 세션에 또 걸려도 두 번 만들지 않음", sched.on_limit(A, {"status": "rejected", "resetsAt": now + 1800}) is None
      and len(sched.pending_for(A)) == 1)
store.update_settings(auto_resume=False)
check("설정 auto_resume 끄면 만들지 않음", sched.on_limit(B, {"status": "rejected", "resetsAt": now + 1800}) is None and not sched.pending_for(B))
store.update_settings(auto_resume=True)
check("Claude 아닌 세션은 자동 예약 안 함", sched.on_limit(Q, {"status": "rejected"}) is None)

print("— 초기화 전·후")
sched.tick(now + 60)
check("초기화 전에는 보내지 않고 확인도 안 함", not SENT and not PROBES)
check("화면 eta = 초기화 + GRACE", sched.view()[0]["eta"] == now + 1800 + sched.GRACE, sched.view()[0])
reset_probe_cache()
PROBE_RESULT.update(answered=False, status="rejected")
set_rate(now + 1800 + 5 * 3600, "rejected", 1.0)     # 확인했더니 아직 막힘 + 새 초기화 시각
sched.tick(now + 1800 + sched.GRACE + 5)
check("초기화 시각 뒤 확인함", len(PROBES) == 1)
check("아직 막혔으면 보내지 않음", not SENT)
check("새 초기화 시각으로 미룸", sched.pending_for(A)[0]["target"] == now + 1800 + 5 * 3600, sched.pending_for(A)[0])
reset_probe_cache()
PROBE_RESULT.update(answered=True, status="allowed")
set_rate(now + 1800 + 10 * 3600, "allowed", 0.01)
sched.tick(now + 1800 + 5 * 3600 + sched.GRACE + 5)
check("풀린 뒤 확인이 답하면 보냄", SENT and SENT[-1][0] == A, SENT)
check("보낸 예약은 sent", not sched.pending_for(A) and sched.find(x["id"])["state"] == "sent")

print("— 다른 세션 응답이 먼저 허용을 알림")
SENT.clear(); PROBES.clear(); reset_probe_cache()
t0 = time.time() + 100
yb = sched.add(B, "B 이어서", "reset", target=t0)
set_rate(t0 + 5 * 3600, "allowed", 0.02, ts=t0 + 10)
sched.tick(t0 + sched.GRACE + 1)
check("확인 없이 보냄", SENT == [(B, "B 이어서")] and not PROBES, (SENT, PROBES))

print("— 세션이 작업 중이면 기다림")
SENT.clear(); reset_probe_cache()
yc = sched.add(C, "C 할 일", "at", at=time.time() + 5)
r = runner.get_run(C)
r.state = "busy"
sched.tick(time.time() + 10)
check("작업 중이면 안 보냄", not SENT and "작업 중" in sched.find(yc["id"])["note"], sched.find(yc["id"]))
r.state = "idle"
sched.tick(time.time() + 10)
check("끝나면 보냄", SENT == [(C, "C 할 일")])

print("— 정한 시각·취소·지금 보내기")
SENT.clear()
ya = sched.add(A, "나중", "at", at=time.time() + 3600)
sched.tick()
check("시각 전엔 안 보냄", not SENT)
sched.fire_now(ya["id"])
sched.tick()
check("지금 보내기", SENT == [(A, "나중")])
yb2 = sched.add(B, "취소될 것", "at", at=time.time() + 3600)
check("취소", sched.cancel(yb2["id"]) and sched.find(yb2["id"])["state"] == "cancelled")
check("끝난 것은 다시 취소 못 함", not sched.cancel(yb2["id"]))
try:
    sched.add(Q, "x", "reset")
    check("Claude 아닌 세션의 한도 예약 거절", False)
except ValueError:
    check("Claude 아닌 세션의 한도 예약 거절", True)
yq = sched.add(Q, "q", "at", at=time.time() + 60)
check("Claude 아닌 세션도 시각 예약은 됨", yq["when"] == "at")
sched.cancel(yq["id"])
try:
    sched.add(A, "x", "at", at=time.time() - 3600)
    check("지난 시각 거절", False)
except ValueError:
    check("지난 시각 거절", True)
uu = sched.add(B, "고칠 글", "at", at=time.time() + 600)
sched.update(uu["id"], text="고친 글", when="reset")
check("고치기: 글·종류", sched.find(uu["id"])["text"] == "고친 글" and sched.find(uu["id"])["when"] == "reset")
sched.cancel(uu["id"])

print("— 막히지 않은 때 만든 「다음 초기화 때」")
SENT.clear(); PROBES.clear(); reset_probe_cache()
runner.RATE.update(five_hour={"utilization": 0.4, "resetsAt": time.time() - 100, "status": "allowed"}, seven_day=None, ts=time.time() - 9000)
yn = sched.add(C, "새 창에서", "reset")
check("초기화 시각 모름 → target 비어 있음", yn["target"] is None)
PROBE_RESULT.update(answered=True, status="allowed")
nxt = time.time() + 4 * 3600


def probe_and_learn(timeout=60):
    runner.RATE.update(five_hour={"utilization": 0.01, "resetsAt": nxt, "status": "allowed"}, ts=time.time())
    return fake_probe(timeout)


runner.probe_rate = probe_and_learn
sched.tick()
check("확인으로 알게 된 다음 초기화까지 기다림", not SENT and sched.find(yn["id"])["target"] == nxt, sched.find(yn["id"]))
runner.probe_rate = fake_probe
reset_probe_cache()
sched.tick(nxt + sched.GRACE + 1)
check("그 시각 뒤 보냄", SENT == [(C, "새 창에서")], SENT)

print("— 연속 한도")
for i in range(sched.AUTO_STREAK_MAX + 1):
    z = sched.on_limit(B, {"status": "rejected", "resetsAt": time.time() + 600})
    if not z:
        break
    sched.fire_now(z["id"])
    sched.tick()
check("이어 하기 → 또 한도가 %d번 이어지면 더 만들지 않음" % sched.AUTO_STREAK_MAX, z is None and i == sched.AUTO_STREAK_MAX, i)

print("— 저장·다시 읽기")
keep = sched.add(A, "남을 것", "at", at=time.time() + 999)
sched._items = None
check("파일에서 다시 읽음", sched.find(keep["id"]) and sched.find(keep["id"])["text"] == "남을 것")
sched.drop_session(A)
check("세션 지우면 기다리던 예약 취소", not sched.pending_for(A))
v = sched.view()
check("view 에 eta", all("eta" in d for d in v))

print("— runner 한도 판정")
got = []
runner.LIMIT_HOOK = lambda sid, info, text: got.append((sid, info, text))
rr = runner.get_run(B)
rr.silent = False
rr._pub = lambda ev, sid=None: 0
rr.publish_sess = lambda why=None, quiet=False: None
rr._handle({"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 123, "rateLimitType": "five_hour",
                                                           "unifiedWindows": {"five_hour": {"status": "rejected", "resetsAt": 123, "utilization": 1}}}})
rr._on_result({"type": "result", "subtype": "success", "is_error": True, "result": "You've hit your limit · resets 3pm (Asia/Seoul)"})
time.sleep(0.2)
check("rejected + 오류 결과 → 훅", got and got[-1][0] == B and got[-1][1]["resetsAt"] == 123, got)
store.update_session(B, limit_hit=time.time(), limit_reset=123)
got.clear()
rr._on_result({"type": "result", "subtype": "success", "is_error": False, "result": "usage limit 를 설명하는 보통 답"})
time.sleep(0.2)
check("보통 답(오류 아님)은 훅 안 부름", not got, got)
check("한도 없이 끝난 턴은 「멈춤」 표시를 지움", not store.session(B).get("limit_hit") and not store.session(B).get("limit_reset"))
rr._handle({"type": "assistant", "isApiErrorMessage": True, "error": "rate_limit",
            "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "You've hit your limit · resets 3pm"}]}})
rr._on_result({"type": "result", "subtype": "success", "is_error": True, "result": ""})
time.sleep(0.2)
check("한도 오류 글(assistant) → 훅", got and "hit your limit" in got[-1][2], got)
got.clear()
rr._on_result({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "API Error: 500"})
time.sleep(0.2)
check("다른 오류는 훅 안 부름", not got, got)
# 한도가 풀린 뒤 새 턴을 보내면 그 턴이 끝나기 전이라도 「멈춤」 표시를 지운다(12-25 — 긴 턴 내내 띠가 남던 것)
store.update_session(B, limit_hit=time.time(), limit_reset=123)
rr.alive = lambda: True
rr._write = lambda obj: None
rr.state = "idle"
rr.send_user([{"type": "text", "text": "이어서"}])
check("새 턴을 보내면 「멈춤」 표시를 바로 지움", not store.session(B).get("limit_hit") and rr.state == "busy")

print("\n%d OK, %d FAIL" % (ok, fail))
sys.exit(1 if fail else 0)
