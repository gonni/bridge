"""업무 현행화 시험 — 모델 없이(가짜 답), 임시 자료·가짜 대화 파일로. 몇 초 안에 끝난다.

  /opt/homebrew/bin/python3.13 tests/taskflow_test.py

확인: 새로 오간 글만 읽기(덜 적힌 줄·도구 출력 제외) · 새 글이 없으면 모델을 안 부름 · 읽은 위치가 서로 지워지지 않음 ·
      폴더만 연결한 업무 · 고르지 않은 대화 · 긴 대화는 정리 뒤 이어 읽기 · 틀린 앞 단계 바로잡기 · 지우기 제한 · 되돌리기 · 옛 자료 되살리기 · API ·
      모델이 꺼져 있으면 기다렸다 이어 하기 · 서버 재시작
"""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
TMP = tempfile.mkdtemp(prefix="bridge-flow-")
os.environ["BRIDGE_DATA"] = os.path.join(TMP, "data")
os.environ.pop("TASKBOARD_STATE", None)
from server import config  # noqa: E402
config.CLAUDE_PROJECTS = os.path.join(TMP, "projects")
from server import digest, llmroute, runner, store, taskapi, taskconv, taskflow, taskread, tasks, tasksync  # noqa: E402
taskconv.ROOT = config.CLAUDE_PROJECTS
assert tasks.BOARD.startswith(TMP), tasks.BOARD
config.ensure_dirs()
llmroute.available = lambda *a, **k: (True, "", False)
llmroute.name = lambda *a, **k: "가짜"
tasksync._has_hanja = lambda o: False

ok = []


def check(name, cond, extra=""):
    ok.append(bool(cond))
    print(("  OK  " if cond else "  FAIL") + " " + name + ("  " + str(extra)[:500] if not cond else ""), flush=True)


# ---------------------------------------------------------------- 가짜 대화
CWD = "/work/app"
T0 = time.time() - 3 * 86400


def path_of(sid, cwd=CWD):
    d = os.path.join(taskconv.ROOT, cwd.replace("/", "-"))
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, sid + ".jsonl")


def line(who, text, t, cwd=CWD, entry="cli"):
    ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))
    c = [{"type": "text", "text": text}] if who == "assistant" else text
    return json.dumps({"type": who, "message": {"role": who, "content": c}, "timestamp": ts, "cwd": cwd, "entrypoint": entry}, ensure_ascii=False) + "\n"


def tool(t):
    ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(t))
    return json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x" * 5000}]}, "timestamp": ts, "cwd": CWD}) + "\n"


def write(sid, *rows, mode="a", cwd=CWD, mtime=None):
    p = path_of(sid, cwd)
    with open(p, mode, encoding="utf-8") as f:
        f.write("".join(rows))
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


# ---------------------------------------------------------------- 가짜 모델
calls, matches = [], []
answer = {}


def fake_ask(system, prompt, rec, feature="tasks", max_tokens=6000):
    kind = "read" if system.startswith(taskflow.SYSTEM_READ[:40]) else "plan" if system.startswith(taskflow.SYSTEM_PLAN[:40]) else "match" if system == taskflow.SYSTEM_MATCH else "map"
    rec["usage"] = {"prompt_tokens": 1, "completion_tokens": 1}
    if kind == "match":
        matches.append(prompt)
        return {"match": answer.get("match") or []}
    calls.append((kind, prompt))
    if kind == "plan":
        got = answer.get("plan") or {"summary": "묶음", "stages": []}
        return json.loads(json.dumps(got.pop(0) if isinstance(got, list) else got))
    if kind == "read":
        for word, flow in (answer.get("read") or {}).items():
            if word in prompt:
                return json.loads(json.dumps(flow))
        return {"goal": "목표", "now": "지금", "steps": [{"k": "a", "title": "첫 일", "status": "완료", "after": [], "note": "끝", "day": "12-24"},
                                                     {"k": "a", "title": "둘째 일", "status": "이상한 값", "after": "a"}]}
    return json.loads(json.dumps(answer.get("map") or {"summary": "없음", "ops": []}))


tasksync.ask_json = fake_ask


def work():
    """작업 줄에 있는 것을 하나 꺼내 돌린다(작업 스레드 대신)."""
    rec = tasksync._q.get_nowait()
    if rec["kind"] == "prompt":
        tasksync._run_prompt(rec)
    else:
        tasksync._run_graph(rec, [rec["sid"]] if rec.get("sid") else None)
    tasksync._save(rec)
    for k in [k for k, v in tasksync._busy.items() if v == rec["id"]]:
        tasksync._busy.pop(k)
    tasksync._announce(rec)
    return rec


A, B, C, D = ("%08d-0000-4000-8000-000000000000" % i for i in (1, 2, 3, 4))

# ---------------------------------------------------------------- 읽기
pa = write(A, line("user", "앱을 만들자", T0), tool(T0 + 5), line("assistant", "기획을 끝냈습니다", T0 + 10))
rec = taskread.index(pa)
check("글 목록: 사람 글·도우미 글만", [e[1] for e in rec["ents"]] == [0, 1], rec["ents"])
end = rec["size"]
write(A, tool(T0 + 20), tool(T0 + 25))
rec = taskread.index(pa)
check("도구 출력만 늘면 새 글 없음", taskread.new_since(rec, end)["chars"] == 0 and rec["size"] > end)
half = line("assistant", "덜 적힌 글", T0 + 30)
write(A, half[:40])
rec = taskread.index(pa)
mid = rec["size"]
write(A, half[40:])
rec = taskread.index(pa)
tn, _ = taskread.turns(pa, mid)
check("덜 적힌 줄은 다 적힌 뒤에 읽음", len(tn) == 1 and tn[0]["a"] == ["덜 적힌 글"], tn)
check("이어진 답에는 앞 질의를 붙임", tn[0]["q"] is None and tn[0].get("prev_q") == "앱을 만들자", tn)
taskread.save_index()
taskread._idx = None
check("글 목록을 저장하고 다시 읽음", taskread.index(pa, cached_only=True)["size"] == rec["size"])

# ---------------------------------------------------------------- 폴더만 연결한 업무(12-26 「결-안드로이드」)
nid = tasks.apply([{"op": "add", "ref": "n", "title": "내 앱", "status": "doing"}])["refs"]["n"]
kid = tasks.apply([{"op": "add", "ref": "k", "parent": nid, "title": "기획", "note": "짐작"}], src="qwen:build")["refs"]["k"]
tasksync.run(nid, "sync")
r = work()
check("대화가 없으면 모델을 부르지 않음", r["state"] == "nochange" and not calls, (r["state"], len(calls)))
taskread.mark(nid, {}, "qwen")      # 빈손으로 읽은 때만 남은 상태
tasks.apply([{"op": "link", "id": nid, "project": CWD}])
tasksync.run(nid, "sync")
r = work()
check("폴더만 연결해도 그 폴더의 대화를 읽음", len(calls) == 1 and "기획을 끝냈습니다" in calls[0][1], (len(calls), r.get("sessions")))
calls.clear()
tasksync.run(nid, "sync")
r = work()
check("다시 돌리면 새 글이 없어 모델을 안 부름", not calls and r["state"] == "nochange", r.get("summary"))

# ---------------------------------------------------------------- 현행화
pb = write(B, line("user", "결제를 붙이자", T0 + 100), line("assistant", "결제 코드를 썼습니다", T0 + 110))
pc = write(C, line("user", "딴 이야기", T0 + 200), line("assistant", "네", T0 + 210))
pd = write(D, line("user", "프로그램이 띄움", T0 + 300, entry="sdk-cli"), line("assistant", "네", T0 + 310, entry="sdk-cli"))
src = taskapi.flow_sources(nid, CWD)
by = {x["id"]: x for x in src["items"]}
check("고를 대화 목록: 자동 실행은 골라 두지 않음", by[D]["auto"] and not by[D]["pick"] and by[B]["pick"] and by[C]["pick"], src["items"])
check("고를 대화 목록: 이미 읽은 대화는 새 글 0", by[A]["read"] and by[A]["new_chars"] == 0 and by[B]["new_chars"] > 0)

hand = tasks.apply([{"op": "add", "ref": "h", "parent": nid, "title": "약관 쓰기"}])["refs"]["h"]
TODAY = time.strftime("%m-%d")
answer["read"] = {"결제를 붙이자": {"goal": "결제", "now": "시험 앞", "steps": [
    {"k": "code", "title": "결제 코드 작성", "status": "done", "note": "코드 작성", "day": TODAY},
    {"k": "test", "title": "결제 시험", "status": "todo", "after": ["code"], "note": "아직", "day": TODAY},
    {"k": "ship", "title": "결제 배포", "status": "blocked", "after": ["test"], "note": "심사에 막힘", "day": TODAY},
    {"k": "terms", "title": "약관", "status": "done", "note": "약관을 다 씀", "day": TODAY},
    {"k": "price", "title": "가격 정하기", "status": "doing", "note": "사용자 결정 대기: 얼마로 할지", "day": time.strftime("%m-%d", time.localtime(time.time() - 20 * 86400))}]}}
answer["plan"] = {"summary": "맞춤", "detail": "앱을 만들어 낸다", "stages": [
    {"k": "a", "title": "결제 붙이기", "items": [{"k": "a1", "title": "결제 모두", "steps": [1, 2, 3], "after": []}]},
    {"k": "b", "title": "약관", "after": ["a"], "items": [{"k": "b1", "title": "약관 마무리", "node": hand, "steps": ["#4", 4, 99]}]}]}
job = tasksync.flow(nid, cwd=CWD, sessions=[A, B], skip=[C, D])
check("현행화 작업이 줄에 보임", tasksync.queue_state()["jobs"][0]["kind"] == "flow" and nid in taskapi.board_payload()["busy"])
try:
    tasksync.flow(nid, sessions=[A])
    check("같은 업무를 겹쳐 부르면 거절", False)
except tasks.OpError:
    check("같은 업무를 겹쳐 부르면 거절", True)
r = work()
b = tasks.load()
n = b["nodes"][nid]
pay = next(x for x in b["nodes"].values() if x["title"] == "결제 붙이기")
code, sub, ship, price = (next((x for x in b["nodes"].values() if x["title"] == t), None) for t in ("결제 코드 작성", "결제 시험", "결제 배포", "가격 정하기"))
stage = pay
check("새로 고른 대화만 읽음(이미 읽은 A는 뺌) → 단계를 묶음", [c[0] for c in calls] == ["read", "plan"] and "결제 코드를 썼습니다" in calls[0][1] and "앱을 만들자" not in calls[0][1]
      and "1. 결제 코드 작성 (완료" in calls[1][1] and "← 앞: 1" in calls[1][1], calls)
check("고른 대화가 업무에 연결됨", n["sessions"] == [A, B] and set(n["flow"]["skip"]) == {C, D}, (n["sessions"], n.get("flow")))
check("업무 이름은 그대로, 설명만 채움", n["title"] == "내 앱" and n["detail"] == "앱을 만들어 낸다")
check("열린 일은 묶여 와도 저마다 한 줄, 상태는 단계에서", all(x and x["parent"] == pay["id"] for x in (code, sub, ship)) and [x["status"] for x in (code, sub, ship)] == ["done", "todo", "blocked"], r["ops"])
check("앞뒤 순서는 단계에서 이어짐", {(e["from"], e["to"]) for e in b["edges"]} >= {(code["id"], sub["id"]), (sub["id"], ship["id"])}, b["edges"])
check("모델이 빠뜨린 열린 일도 넣음 · 오래된 것은 대기로", price and price["status"] == "todo" and "오래된 항목, 아직 필요한지 확인: 사용자 결정 대기" in price["log"][0]["text"] and r["cover"]["lost"] == 1, price)
check("이미 있는 노드는 새로 만들지 않고 상태만", b["nodes"][hand]["status"] == "done" and "약관을 다 씀" in b["nodes"][hand]["log"][-1]["text"] and b["nodes"][hand]["title"] == "약관 쓰기")
check("속한 일이 하나뿐인 큰 단계는 따로 만들지 않음", not [x for x in b["nodes"].values() if x["title"] == "약관"])
check("이미 대화를 읽은 업무의 노드는 지우지 않음", kid in b["nodes"])
check("바뀐 노드·건수를 알려 줌", r["counts"].get("add") == 5 and pay["id"] in r["changed"], (r.get("counts"), r.get("changed")))
check("작업이 끝나면 줄에서 사라짐", not tasksync.queue_state()["jobs"])
sizes = n["analyzed"]["sizes"]
check("읽은 위치가 서로 지워지지 않음", sizes.get(A) and sizes.get(B) == os.path.getsize(pb), sizes)

# ---------------------------------------------------------------- 그 뒤로는 새 글만
calls.clear()
answer["map"] = {"summary": "끝", "ops": [{"op": "status", "id": ship["id"], "status": "done", "note": "끝남", "why": "w"},
                                         {"op": "log", "id": code["id"], "text": "코드 작성!", "why": "w"},
                                         {"op": "remove", "id": sub["id"], "why": "w"}]}
write(B, line("user", "배포하자", T0 + 400), line("assistant", "배포했습니다", T0 + 410))
write(C, line("user", "딴 이야기 더", T0 + 420), line("assistant", "네", T0 + 430))
check("새 글이 있는 업무 표시", nid in taskapi.fresh_map(tasks.load()))
tasksync._last.clear()
tasksync._sweep()
r = work()
check("이어서 반영: 새로 오간 글만", r["trigger"] == "follow" and "배포했습니다" in calls[0][1] and "결제 코드를 썼습니다" not in calls[0][1])
check("고르지 않은 대화는 읽지 않음", "딴 이야기" not in calls[0][1] and [s["id"] for s in r["sessions"]] == [B], r["sessions"])
check("동기화는 지우지 않음 · 같은 기록 안 남김", sub["id"] in tasks.load()["nodes"] and r["counts"] == {"status": 1}, [(o["op"]["op"], o["error"]) for o in r["ops"]])
tasksync._last.clear()
tasksync._sweep()
check("새 글이 없으면 줄에 넣지 않음", tasksync._q.empty() and nid not in taskapi.fresh_map(tasks.load()))

# 사람이 손댄 노드·끝난 노드는 지우지 않는다
tasks.apply([{"op": "log", "id": sub["id"], "text": "사람이 적음"}], src="web")
answer["map"] = {"summary": "", "ops": [{"op": "remove", "id": sub["id"], "why": "w"}, {"op": "remove", "id": pay["id"], "why": "w"}]}
write(B, line("user", "정리", T0 + 500))
tasksync.flow(nid)
r = work()
check("사람이 손댄 노드·끝난 노드는 지우지 않음", sub["id"] in tasks.load()["nodes"] and pay["id"] in tasks.load()["nodes"] and all(o["error"] for o in r["ops"]))

# ---------------------------------------------------------------- 긴 대화: 정리해 두고 그 뒤만
calls.clear()
answer["map"] = {"summary": "s", "ops": [{"op": "log", "id": nid, "text": "긴 것 반영", "why": "w"}]}
answer["plan"] = {"summary": "s", "stages": [{"k": "a", "title": "ㄱ", "items": [{"k": "a1", "title": "긴 대화의 일", "steps": [1]}]}]}
L1 = "%08d-0000-4000-8000-000000000000" % 11
for i in range(30):
    write(L1, line("user", "질의 %d " % i + "가" * 900, T0 + 1000 + i * 10), line("assistant", "답 %d " % i + "나" * 1500, T0 + 1005 + i * 10))
tasksync.flow(nid, sessions=[L1])
r = work()
reads = [c for c in calls if c[0] == "read"]
check("긴 대화는 나눠 정리한 뒤 단계를 묶음", len(reads) >= 2 and calls[-1][0] == "plan" and "첫 일" in calls[-1][1] and "가" * 200 not in calls[-1][1], [c[0] for c in calls])
check("정리의 이상한 값은 바로잡음", taskflow.load_read(L1)["state"]["steps"][1] == {"k": "a_", "title": "둘째 일", "status": "todo", "after": ["a"], "note": "", "day": ""}, taskflow.load_read(L1)["state"])
check("진행 표시(읽은 묶음/전체)", r["progress"]["total"] == len(reads) + 1)
calls.clear()
write(L1, line("user", "마지막 질의", T0 + 2000), line("assistant", "마지막 답", T0 + 2010))
tasksync.flow(nid)
work()
check("그 뒤에는 정리 + 새 글만 한 번에", [c[0] for c in calls] == ["map"] and "마지막 답" in calls[0][1] and "첫 일" in calls[0][1] and "가" * 200 not in calls[0][1], [c[0] for c in calls])
calls.clear()
tasksync.flow(nid, sessions=[A, B], fresh=True)
work()
said = "".join(c[1] for c in calls if c[0] == "read")
check("처음부터 다시 읽기", calls[-1][0] == "plan" and "앱을 만들자" in said and "결제를 붙이자" in said, [c[0] for c in calls])

# ---------------------------------------------------------------- 하위 노드에 연결된 대화 · 되돌리기
E1 = "%08d-0000-4000-8000-000000000000" % 12
answer["match"] = [{"n": 1, "id": sub["id"]}, {"n": "2", "id": "없는 id"}, {"n": 9, "id": sub["id"]}, "이상한 값"]
answer["read"] = {"하위 일": {"goal": "g", "now": "n", "steps": [{"k": k, "title": t, "status": s, "note": t + " 기록", "day": TODAY} for k, t, s in (("a", "하위 일", "done"), ("b", "둘째 일", "todo"), ("c", "시험 마저", "done"))]}}
write(E1, line("user", "하위 일", T0 + 3000), line("assistant", "했습니다", T0 + 3010))
tasks.apply([{"op": "link", "id": sub["id"], "session": E1}])
answer["plan"] = {"summary": "s", "stages": [{"k": "a", "title": "없던 이름", "items": [{"k": "a1", "title": "하위 일", "node": sub["id"], "steps": [1]}, {"k": "a3", "title": "이름이 다른 같은 일", "steps": [3]}, {"k": "a2", "title": "곁의 새 일", "steps": [2]}]}]}
tasksync.flow(nid)
r = work()
calls.clear()
tasksync.run(sub["id"], "sync")
r2 = work()
check("위에서 읽은 글은 하위 노드가 다시 읽지 않음", not calls and r2["state"] == "nochange")
b = tasks.load()
check("같은 노드를 가리키는 item은 하나로 합침", not [x for x in b["nodes"].values() if x["title"] == "이름이 다른 같은 일"] and "1. 이름이 다른 같은 일" in matches[-1] and "하위 일" not in matches[-1].split("## 새로")[1] and r["counts"].get("status") == 1, r["counts"])
check("이미 있는 일이 섞인 큰 단계는 새로 만들지 않고 그 곁에 넣음", b["nodes"][sub["id"]]["status"] == "done" and not [x for x in b["nodes"].values() if x["title"] == "없던 이름"]
      and [x["parent"] for x in b["nodes"].values() if x["title"] == "곁의 새 일"] == [sub["parent"]], r["ops"])
answer["match"] = []
tasksync.revert(r["id"])
check("작업 되돌리기", tasks.load()["nodes"][sub["id"]]["status"] == "todo")
tasks.apply([{"op": "unlink", "id": nid, "session": B}])
check("연결을 끊은 대화는 따라 읽지 않음", B in tasks.load()["nodes"][nid]["flow"]["skip"] and B not in [s for s, _ in taskflow.pick_sessions(tasks.load(), nid, "sync")[0]])

# ---------------------------------------------------------------- 폴더를 다른 업무와 함께 쓸 때
F1 = "%08d-0000-4000-8000-000000000000" % 13
other = tasks.apply([{"op": "add", "ref": "o", "title": "다른 업무", "projects": [CWD]}])["refs"]["o"]
write(F1, line("user", "누구 것인지 모를 대화", time.time() - 5), line("assistant", "네", time.time()))
check("폴더를 함께 쓰면 주인 모를 대화는 따라 읽지 않음", F1 not in [s for s, _ in taskflow.pick_sessions(tasks.load(), nid, "sync")[0]])
tasks.apply([{"op": "remove", "id": other}])
check("폴더를 혼자 쓰면 새 대화도 따라 읽음", F1 in [s for s, _ in taskflow.pick_sessions(tasks.load(), nid, "sync")[0]])

# ---------------------------------------------------------------- 처음 현행화: 짐작으로 채운 노드 갈아 끼우기
H1 = "%08d-0000-4000-8000-000000000000" % 15
write(H1, line("user", "셋째 일", T0 + 7000, cwd="/work/three"), line("assistant", "네", T0 + 7010, cwd="/work/three"), cwd="/work/three")
third = tasks.apply([{"op": "add", "ref": "t", "title": "셋째 업무", "projects": ["/work/three"]}])["refs"]["t"]
g = tasks.apply([{"op": "add", "ref": "g1", "parent": third, "title": "기획", "note": "짐작"}, {"op": "add", "ref": "g2", "parent": third, "title": "설계", "note": "짐작"},
                 {"op": "add", "ref": "g3", "parent": third, "title": "시험", "note": "짐작"}], src="qwen:build")["refs"]
b = tasks.load()
b["nodes"][g["g2"]].update(title="화면 설계", updated=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 60)))   # 사람이 이름만 고침(기록에는 안 남음)
tasks._write(b)
bad = {"summary": "뭉침", "stages": []}
answer["read"] = {"셋째 일": {"goal": "g", "now": "n", "steps": [{"k": "s%d" % i, "title": "일 %d" % i, "status": "done" if i < 31 else "todo", "note": "기록", "day": TODAY} for i in range(33)]}}
answer["plan"] = [bad, {"summary": "나눔", "stages": [{"k": c, "title": "묶음 " + c, "items": [{"k": c + str(j), "title": "%s의 일 %d" % (c, j), "steps": [i * 10 + j * 2 + 1, i * 10 + j * 2 + 2]} for j in range(5)]} for i, c in enumerate("가나다")]}]
calls.clear()
tasksync.flow(third, sessions=[H1])
r = work()
b = tasks.load()
names = {x: b["nodes"][x]["title"] for x in tasks.descendants(b, third)}
check("답이 어긋나면 까닭을 대고 한 번 더 물음", [c[0] for c in calls] == ["read", "plan", "plan"] and "직전에 낸 답이 어긋났다" in calls[2][1], [c[0] for c in calls])
check("짐작 노드는 지우고 사람이 고친 것은 남김", g["g1"] not in names and g["g3"] not in names and names.get(g["g2"]) == "화면 설계" and "기획" not in calls[1][1].split("지금 그래프")[1].split("## 대화")[0], names)
check("큰 단계 셋을 순서대로, 마지막 열린 일 둘은 따로", len([x for x in names.values() if x.startswith("묶음")]) == 3 and {"일 31", "일 32"} <= set(names.values()) and r["cover"]["lost"] == 0, names)
tasksync.revert(r["id"])
check("되돌리면 짐작 노드도 돌아옴", g["g1"] in tasks.load()["nodes"])
tasks.apply([{"op": "remove", "id": third}])

# ---------------------------------------------------------------- 새 업무로 · 전체 · 변경안 검토
answer["read"] = {}
answer["plan"] = {"summary": "s", "stages": [{"k": "a", "title": "ㄱ", "items": [{"k": "a1", "title": "단계", "steps": [1, 2]}]}]}
answer["map"] = {"summary": "s", "ops": [{"op": "add", "ref": "x", "parent": None, "title": "단계", "why": "w"}]}
G1 = "%08d-0000-4000-8000-000000000000" % 14
write(G1, line("user", "새 일", T0 + 5000, cwd="/work/two"), line("assistant", "네", T0 + 5010, cwd="/work/two"), cwd="/work/two")
tasks.apply([{"op": "settings", "auto_apply": False}])
j = taskapi.post("/api/tasks/flow", {"title": "둘째 업무", "cwd": "/work/two", "sessions": [G1]})
r = work()
b = tasks.load()
check("새 업무를 만들어 현행화(변경안 검토)", b["nodes"][j["node"]]["title"] == "둘째 업무" and b["nodes"][j["node"]]["projects"] == ["/work/two"] and r["state"] == "ready", r["state"])
check("검토 전에는 읽은 것으로 치지 않음", G1 not in ((b["nodes"][j["node"]].get("analyzed") or {}).get("sizes") or {}))
tasksync.apply_selected(j["id"], [0])
b = tasks.load()
check("골라 적용하면 읽은 위치도 남음", G1 in b["nodes"][j["node"]]["analyzed"]["sizes"] and len(tasks.children(b, j["node"])) == 1)
tasks.apply([{"op": "settings", "auto_apply": True}])
write(G1, line("user", "더", T0 + 6000, cwd="/work/two"), cwd="/work/two")
got = taskapi.post("/api/tasks/flow", {"all": True})
check("모두 현행화: 새 글이 있는 업무만", len(got["jobs"]) == 2 and tasksync._q.qsize() == 2, got)
while not tasksync._q.empty():
    work()
for bad, why in (({"sessions": [G1]}, "이름 없는 새 업무"), ({"node": nid, "sessions": []}, "대화를 하나도 안 고름"), ({"node": "없음"}, "없는 업무")):
    try:
        taskapi.post("/api/tasks/flow", bad)
        check("거절: " + why, False)
    except taskapi.Err:
        check("거절: " + why, True)

# ---------------------------------------------------------------- 옛 자료 되살리기
b = tasks.load()
b.pop("reads_v", None)
an = b["nodes"][nid]["analyzed"]
an["sizes"] = {}
an["t"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(T0 + 1995))
tasks._write(b)
os.utime(pa, (T0, T0))
check("사라진 읽은 위치를 되살림", taskread.repair() >= 2)
sizes = tasks.load()["nodes"][nid]["analyzed"]["sizes"]
tn, _ = taskread.turns(path_of(L1), sizes[L1])
check("되살린 위치 뒤에는 그 뒤에 오간 글만", sizes[A] == os.path.getsize(pa) and [t["q"] for t in tn] == ["마지막 질의"], [t["q"] and t["q"][:10] for t in tn])
check("한 번만 되살림", taskread.repair() == 0)

# ---------------------------------------------------------------- 모델이 꺼져 있을 때 · 서버 재시작
def off(*a, **k):
    raise ConnectionRefusedError("꺼짐")


real, tasksync.llmstate.up_now = tasksync.llmstate.up_now, lambda *a, **k: False
tasksync.ask_json, llmroute.available = off, lambda *a, **k: (False, "꺼짐", True)


def fail_once():
    tasksync.flow(nid, sessions=[A, B], fresh=True)
    rec = tasksync._q.get_nowait()
    try:
        tasksync._run_graph(rec)
    except OSError as e:
        return rec, tasksync._hold(rec, e)
    return rec, None


rec, held = fail_once()
job = tasksync.queue_state()["jobs"]
check("모델이 꺼져 있으면 실패가 아니라 기다림", held and len(job) == 1 and job[0]["state"] == "queued" and job[0]["progress"]["what"] == "wait" and nid in taskapi.board_payload()["busy"], job)
taskapi.post("/api/tasks/job/cancel", {"id": rec["id"]})
check("기다리던 것을 그만둠", not tasksync._held and nid not in taskapi.board_payload()["busy"] and tasksync.get(rec["id"])["state"] == "dismissed" and not tasksync.queue_state()["jobs"])
rec, held = fail_once()
tasksync.ask_json, llmroute.available, tasksync.llmstate.up_now = fake_ask, lambda *a, **k: (True, "", False), real
calls.clear()
tasksync._release()
r = work()
check("켜지면 이어서 함", r["id"] == rec["id"] and calls and r["state"] in ("applied", "nochange"), r["state"])
check("모델 탓이 아닌 오류는 기다리지 않음", not tasksync._hold(rec, ValueError("x")))
tasksync.flow(nid, sessions=[A], fresh=True)
rec = tasksync._q.get_nowait()
rec["state"] = "running"
tasksync._save(rec)
tasksync._busy.clear()
tasksync._live.clear()
tasksync._resume()
check("서버가 다시 뜨면 하던 현행화를 이어서", tasksync._q.qsize() == 1 and work()["id"] == rec["id"])

# ---------------------------------------------------------------- 노드 수 상한
by = {i: {"n": i, "status": "done" if i <= 60 else "todo"} for i in range(1, 66)}
st = [{"items": [{"k": "k%d" % i, "title": "일 %d" % i, "node": "있음" if i == 3 else None, "after": ["k%d" % (i - 1)], "steps": [i]} for i in range(1, 66)]}]
taskflow._shrink(st, by)
its = st[0]["items"]
check("너무 많으면 끝난 이웃끼리 합치고 열린 일·있는 노드는 그대로", len(its) == taskflow.MAX_ITEMS and [i["steps"] for i in its[-5:]] == [[n] for n in range(61, 66)] and any(i["node"] and i["steps"] == [3] for i in its)
      and sorted(n for i in its for n in i["steps"]) == list(range(1, 66)) and "외 1건" in its[0]["title"], [i["title"] for i in its])

shutil.rmtree(TMP, ignore_errors=True)
print("%d/%d" % (sum(ok), len(ok)))
sys.exit(0 if all(ok) else 1)
