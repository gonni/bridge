"""피로도(server/fatigue.py) 시험 — 꾸민 활동 시각으로 점수가 의도대로 오르내리는지. 네트워크·모델 없음.
    /opt/homebrew/bin/python3.13 tests/fatigue_test.py
"""
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp(prefix="bridge-fatigue-", dir="/var/tmp")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, fatigue  # noqa: E402

config.ensure_dirs()
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name, extra)
    else:
        fail += 1
        print("  FAIL", name, extra)


A, B, C, D = ("%08d-0000-0000-0000-000000000000" % i for i in range(4))
# 낮 15시를 「지금」으로(늦은 시각 가중이 끼지 않게)
lt = list(time.localtime())
lt[3:6] = [15, 0, 0]
NOW = time.mktime(time.struct_time(lt))


def work(hours, every_min=6, sids=(A,), end=NOW):
    """end 까지 hours 시간 동안 every_min 분마다 활동(세션을 번갈아)."""
    n = int(hours * 60 / every_min)
    return [(end - (n - i) * every_min * 60, sids[i % len(sids)]) for i in range(n + 1)]


S = fatigue.score
near = lambda a, b, d: abs(a - b) <= d  # noqa: E731
s0 = S([], NOW)
check("활동 없음 = 에너지 100, 초록", s0["energy"] == 100 and s0["hue"] == fatigue.HUE0 and s0["level"] == "fresh" and s0["resting"], s0)

s30 = S(work(0.5), NOW)
check("30분 = 집중, 다음 휴식까지 20분", s30["level"] == "fresh" and s30["work_left_min"] == 20 and s30["streak_min"] == 30, s30)
s45 = S(work(0.75, every_min=5), NOW)
check("45분 = 곧 쉴 때", s45["level"] == "soon", s45)
s50 = S(work(50 / 60, every_min=5), NOW)
check("50분 = 쉴 때, 에너지 30, 보라", s50["level"] == "rest" and s50["energy"] == 30 and s50["hue"] == fatigue.HUE_REST and s50["work_left_min"] == 0, s50)
s90 = S(work(1.5), NOW)
check("90분 쉬지 않음 = 과로(빨강 쪽)", s90["level"] == "danger" and s90["hue"] > 320 and s90["energy"] == 10, s90)
s2h = S(work(2), NOW)
check("2시간 = 에너지 0, 완전히 빨강", s2h["energy"] == 0 and s2h["hue"] == fatigue.HUE_RED and s2h["streak_min"] == 120, s2h)

# 8분까지는 조작이 없어도 일하는 중, 넘으면 마지막 조작부터 쉰 것
w50 = lambda ago: work(50 / 60, every_min=5, end=NOW - ago * 60)  # noqa: E731
q8 = S(w50(8), NOW)
check("8분 조용함 = 아직 일하는 중(58분째)", not q8["resting"] and q8["streak_min"] == 58 and near(q8["debt_min"], 58, 0.1), q8)
q9 = S(w50(9), NOW)
check("9분 조용함 = 쉬는 중 9분(마지막 조작부터)", q9["resting"] and q9["rest_min"] == 9 and q9["rest_left_min"] == 1 and q9["streak_min"] == 0, q9)
q10 = S(w50(10), NOW)
check("10분 쉬면 90% 회복(피로 50 → 5, 에너지 93)", near(q10["debt_min"], 5, 0.1) and q10["energy"] == 93 and q10["rest_left_min"] == 0, q10)
b8 = S(work(0.5, end=NOW - 38 * 60) + work(0.5), NOW)
check("중간의 8분 틈은 이어서 셈(68분째)", b8["streak_min"] == 68 and near(b8["debt_min"], 68, 0.1), b8)
b10 = S(work(50 / 60, every_min=5, end=NOW - 40 * 60) + work(0.5), NOW)
check("중간에 10분 쉬었으면 새로 30분째", b10["streak_min"] == 30 and near(b10["debt_min"], 35, 0.1), b10)

# 요청 없이 조작만(긴 답을 읽거나 파일을 보는 중)
mk = [NOW - k * 60 for k in range(0, 41, 4)]
m = S([(NOW - 45 * 60, A)], NOW, marks=mk)
check("요청이 없어도 조작이 있으면 일하는 중(45분째)", not m["resting"] and m["streak_min"] == 45, m)
check("같은 때 조작이 없으면 쉬는 중", S([(NOW - 45 * 60, A)], NOW)["resting"])

m40 = S(work(40 / 60, every_min=4, sids=(A, B, C, D)), NOW)
check("여러 세션을 오가면 빨리 지침(40분인데 쉴 때)", m40["level"] in ("rest", "danger") and m40["sessions_30m"] == 4, m40)

# 50분 일·10분 쉼을 지킨 6시간: 쉴 때마다 넉넉히 회복
ev = []
for c in range(6):
    ev = work(50 / 60, every_min=5, end=NOW - 10 * 60 - c * 3600) + ev
rh = S(ev, NOW)
check("리듬을 지킨 6시간 = 에너지 90 이상, 오늘 5시간", rh["energy"] >= 90 and near(rh["today_min"], 300, 1), rh)
ex = S(work(8, sids=(A, B, C)), NOW, running=4)
check("8시간 쉬지 않음 = 에너지 0", ex["energy"] == 0 and ex["level"] == "danger" and ex["running"] == 4, ex)
ex10 = S(work(8, sids=(A, B, C), end=NOW - 600), NOW)
check("그 뒤 10분 쉬어도 90% 회복", near(ex10["debt_min"], 11, 0.1), ex10)

# audit.log 읽기: send·respond·btw 만, 늘어난 부분만
log = os.path.join(config.DATA, "logs", "audit.log")
os.makedirs(os.path.dirname(log), exist_ok=True)
fmt = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))  # noqa: E731
now = time.time()
with open(log, "w") as f:
    f.write("%s send %s chars=3 atts=0 refs=0 ip=1\n" % (fmt(now - 600), A))
    f.write("%s upload %s x\n" % (fmt(now - 590), A))
    f.write("%s respond %s question AskUserQuestion allow\n" % (fmt(now - 300), B))
    f.write("%s sched add x %s\n" % (fmt(now - 200), A))
    f.write("%s send %s chars=3 atts=0 refs=0 ip=1\n" % (fmt(now - 100000), A))   # 24시간보다 오래 — 버림
fatigue._read()
check("audit 읽기: 활동 줄만·오래된 것 버림", [s for _, s in fatigue._ev] == [A, B], fatigue._ev)
with open(log, "a") as f:
    f.write("%s btw %s chars=5 ip=1\n" % (fmt(now - 10), C))
    f.write("%s send %s chars=1" % (fmt(now - 5), D))       # 줄 끝이 아직 안 씀
fatigue._read()
check("늘어난 줄만 더하고 쓰는 중인 줄은 미룸", [s for _, s in fatigue._ev] == [A, B, C], [s for _, s in fatigue._ev])
v = fatigue.view(max_age=0)
check("view: 3개 세션", v["sessions_30m"] == 3 and 0 <= v["energy"] <= 100, v)

# 조작 기록: 촘촘하면 합침 · ago · 이상한 값 · 다시 떠도 이어짐 · 하루 지난 줄 지움
fatigue.mark(300)
fatigue.mark(0)
fatigue.mark(5)
check("조작 기록 2개(5초 차이는 합침)", len(fatigue._marks) == 2 and near(fatigue._marks[0], time.time() - 300, 2), fatigue._marks)
fatigue.mark("x")
fatigue.mark(float("nan"))
fatigue.mark(None)
check("이상한 값은 0초 전으로(합쳐짐)", len(fatigue._marks) == 2, fatigue._marks)
with open(fatigue._marks_path(), "a") as f:
    f.write("%d\nabc\n" % (time.time() - 100000))
fatigue._marks = None
fatigue._load_marks()
check("다시 떠도 이어지고 하루 지난 줄은 버림", len(fatigue._marks) == 2 and len(open(fatigue._marks_path()).readlines()) == 2, fatigue._marks)

print("\n%d OK, %d FAIL" % (ok, fail))
sys.exit(1 if fail else 0)
