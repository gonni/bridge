"""업무 페르소나(server/persona.py) 시험 — 모델 없이(가짜 응답), 가짜 대화 파일로.

확인: 사람 글만 세기(자동 알림·프로그램이 띄운 대화 빼기) · 이어 받은 세션의 겹친 글 한 번만 · 질문 카드의 추천안 수락 ·
중단·거절 · 늘어난 부분만 읽기 · 새 글만 Qwen4에 넘김 · 관찰을 원칙으로 묶기(새 관찰만) · 입력이 같으면 초상을 다시 안 만듦 ·
Qwen4 꺼짐 → 오류(Claude로 넘어가지 않음).
    /opt/homebrew/bin/python3.13 tests/persona_test.py
"""
import json
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp(prefix="bridge-persona-")
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, persona, store  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


proj = os.path.join(config.CLAUDE_PROJECTS, "-work-demo")
os.makedirs(proj, exist_ok=True)
config.ensure_dirs()
store.load()
T0 = time.time() - 3 * 86400


def iso(ep):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(ep))


def user(text, ep, entry="cli"):
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}, "timestamp": iso(ep), "cwd": "/work/demo", "entrypoint": entry},
                      ensure_ascii=False, separators=(",", ":")) + "\n"


def asst(blocks, ep, entry="cli"):
    blocks = [{"type": "text", "text": blocks}] if isinstance(blocks, str) else blocks
    return json.dumps({"message": {"model": "claude-opus-5-5", "role": "assistant", "content": blocks}, "type": "assistant", "timestamp": iso(ep),
                       "cwd": "/work/demo", "entrypoint": entry}, ensure_ascii=False, separators=(",", ":")) + "\n"


def ask(tid, q, opts, ans, ep, wait):
    """질문 카드: 도우미의 도구 호출 줄 + 사용자의 답 줄"""
    qd = {"question": q, "header": "선택", "multiSelect": False, "options": [{"label": o, "description": ""} for o in opts]}
    use = asst([{"type": "tool_use", "id": tid, "name": "AskUserQuestion", "input": {"questions": [qd]}}], ep)
    res = json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": "answered"}]},
                      "timestamp": iso(ep + wait), "toolUseResult": {"questions": [qd], "answers": {q: ans}}}, ensure_ascii=False, separators=(",", ":")) + "\n"
    return use + res


def write(sid, lines, mode="a"):
    with open(os.path.join(proj, sid + ".jsonl"), mode, encoding="utf-8") as f:
        f.write("".join(lines))


A = "aaaaaaaa-0000-4000-8000-000000000001"   # 터미널 세션
B = "bbbbbbbb-0000-4000-8000-000000000002"   # A를 이어 받은 세션(앞 글이 복사됨)
C = "cccccccc-0000-4000-8000-000000000003"   # 프로그램이 띄움(sdk, Bridge 아님)
E = "eeeeeeee-0000-4000-8000-000000000005"   # Bridge 세션(sdk지만 등록됨)
a_lines = [
    user("로그인 화면을 만들어 주세요", T0),
    asst("만들었습니다. 방식을 골라 주세요.", T0 + 60),
    ask("t1", "어떤 방식으로 할까요?", ["쿠키 (Recommended)", "토큰"], "쿠키 (Recommended)", T0 + 70, 40),
    asst("쿠키로 했습니다.", T0 + 130),
    user("<task-notification>\n<task-id>x</task-id>\n</task-notification>", T0 + 140),      # 자동 알림 — 사람 글 아님
    user("색이 틀렸습니다. 「파랑」으로 바꿔 주세요.\n\n<attachments>\n- /tmp/a.png\n</attachments>", T0 + 400),
    asst("바꿨습니다.", T0 + 430),
    ask("t2", "배포할까요?", ["지금 배포 (추천)", "나중에"], "나중에", T0 + 440, 600),
    user("[Request interrupted by user]", T0 + 1100),
    json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t9", "is_error": True,
                "content": "The user doesn't want to proceed with this tool use. The tool use was rejected."}]}, "timestamp": iso(T0 + 1200)}, separators=(",", ":")) + "\n",
]
write(A, a_lines, "w")
write(B, a_lines[:2] + [user("이어서 회원 가입도 만들어 주세요", T0 + 86400), asst("만들었습니다.", T0 + 86460)], "w")
write(C, [user("# 자동 지침", T0 + 50, "sdk-cli"), asst("처리", T0 + 55, "sdk-cli")], "w")
write(E, [user("Bridge에서 한 질문입니다", T0 + 90000, "sdk-cli"), asst("답입니다", T0 + 90030, "sdk-cli")], "w")
pid = store.add_project("demo", tmp)["id"]
store.add_session(E, pid, "claude", model="", mode="bypassPermissions", title="Bridge 세션", cwd="/work/demo")

calls = []


def fake(system, prompt, acc, max_tokens=0):
    acc["calls"] += 1
    kind = {persona.SYSTEM_MAP: "map", persona.SYSTEM_FOLD: "fold", persona.SYSTEM_MERGE: "merge", persona.SYSTEM_PORTRAIT: "portrait"}[system]
    calls.append((kind, prompt))
    if kind == "map":
        import re
        ids = [int(x) for x in re.findall(r"\[사용자 #(\d+)\]", prompt)]
        return {"acts": [{"i": i, "act": "fix" if "틀렸" in prompt.split("[사용자 #%d]" % i)[1][:40] else "new"} for i in ids] + [{"i": 999, "act": "new"}],
                "decisions": [{"i": ids[0], "situation": "방식 고르기", "chose": "쿠키", "over": "토큰", "reason": "", "principle": "단순한 쪽을 고른다"}],
                "corrections": [{"i": ids[-1], "did": "색을 틀림", "wanted": "파랑", "kind": "quality", "rule": "지정한 색을 그대로 쓴다"}] if "틀렸" in prompt else [],
                "rules": [], "traits": {"delegate": {"score": 1, "why": "맡김"}, "speed": {"score": 9, "why": "빠름"}, "cost": None},
                "style": ["짧게 지시한다"], "summary": "요약"}
    if kind == "fold":
        import re
        obs = re.findall(r"^(o\d+) ", prompt.split("## 새 관찰")[1], re.M)
        have = re.findall(r"^(P\d+) ", prompt.split("## 새 관찰")[0], re.M)
        if have:
            return {"assign": {o: have[0] for o in obs}, "new": [], "revise": []}
        return {"assign": {o: "N1" for o in obs[:-1]} | {obs[-1]: ""}, "new": [{"key": "N1", "title": "단순하게", "statement": "단순한 쪽을 고른다", "kind": "decide"}], "revise": []}
    return {"archetype": "단순 추구형", "tagline": "한 줄", "portrait": "초상", "request_style": ["짧다"], "thinking_flow": [{"step": "본다", "desc": "먼저 본다"}],
            "values": ["단순"], "friction": ["색 틀림"], "playbook": [{"when": "방식 고르기", "then": "추천안", "basis": "수락률", "level": "auto"}, {"when": "x", "then": "y", "level": "zzz"}],
            "evolution": []}


persona._ask = fake
persona.qwen_ok = lambda: True


def run(**kw):
    evs = []
    persona.PUBLISH = evs.append
    persona.start(**kw)
    t0 = time.time()
    while not any(e.get("state") in ("done", "error") for e in evs):
        time.sleep(0.05)
        if time.time() - t0 > 20:
            raise SystemExit("시간 초과")
    return evs[-1]


try:
    persona.scan()
    recs = {r["sid"]: r for r in persona._humans()}
    check("사람 대화만(프로그램이 띄운 sdk는 빼고, Bridge 세션은 넣음)", set(recs) == {A, B, E}, sorted(recs))
    check("자동 알림·중단 글은 내 글로 세지 않음", len(recs[A]["msgs"]) == 2, recs[A]["msgs"])
    check("첨부는 글에서 빼고 표시만", recs[A]["msgs"][1][3] & persona.F_ATTACH and recs[A]["msgs"][1][2] == len("색이 틀렸습니다. 「파랑」으로 바꿔 주세요."))
    check("답 받고 다음 글까지 걸린 시간", recs[A]["msgs"][1][4] == 400 - 130 - 40 + 40 - 0 or recs[A]["msgs"][1][4] == 270, recs[A]["msgs"][1])
    check("이어 받은 세션의 겹친 글은 한 번만", persona._own(recs[B]) == [1] and persona._own(recs[A]) == [0, 1], persona._skip)
    st = persona.stats(list(recs.values()))
    check("글 수(겹친 것 빼고)", st["kpi"]["msgs"] == 4 and st["kpi"]["sessions"] == 3, st["kpi"])
    a = st["asks"]
    check("질문 카드: 추천안 수락 1 · 다른 선택지 1", (a["n"], a["with_rec"], a["accept"], a["other"], a["custom"]) == (2, 2, 1, 1, 0), a)
    check("질문 카드에 답하기까지 걸린 시간", sorted(x["wait"] for x in a["recent"]) == [40, 600], a["recent"])
    check("중단 1 · 도구 거절 1", st["kpi"]["interrupts"] == 1 and st["kpi"]["rejects"] == 1, st["kpi"])
    v = persona.view()
    check("분석 전: 새 글 4개 대기", v["pending"] == 3 and v["pending_msgs"] == 4 and v["portrait"] is None, (v["pending"], v["pending_msgs"]))

    e = run()
    maps = [p for k, p in calls if k == "map"]
    check("세션마다 한 번씩 읽음", e["state"] == "done" and len(maps) == 3 and e["analyzed"] == 3, e)
    pa = next(p for p in maps if "색이 틀렸습니다" in p)
    check("질문 카드와 고른 답이 글 사이에 들어감", "[질문 카드] 「어떤 방식으로 할까요?」" in pa and "(추천안)" in pa and "(추천이 아닌 선택지)" in pa, pa[-900:])
    check("직전 도우미 답의 끝이 붙음", "[직전 도우미 답의 끝]\n쿠키로 했습니다." in pa or "쿠키로 했습니다." in pa)
    pb = next(p for p in maps if "회원 가입" in p)
    check("이어 받은 세션은 새 글만 넘김", "로그인 화면" not in pb.split("## 사용자 글")[1], pb)
    recs = {r["sid"]: r for r in persona._humans()}
    oa = recs[A]["obs"]
    check("행위 분류 저장(없는 글 번호는 버림)", oa["acts"] == {"0": "new", "1": "fix"}, oa["acts"])
    check("성향 점수는 −2~+2로 자르고 null은 뺌", oa["traits"][0]["v"]["speed"]["score"] == 2 and "cost" not in oa["traits"][0]["v"], oa["traits"])
    v = persona.view()
    pr = v["principles"]
    check("관찰을 원칙으로 묶음(근거·세션 수)", len(pr) == 1 and pr[0]["title"] == "단순하게" and pr[0]["sessions"] == 2 and pr[0]["n"] == 3 and pr[0]["by"] == {"d": 2, "c": 1, "r": 0}, pr)
    check("초상 저장(모르는 수준은 직접 결정으로)", v["portrait"]["archetype"] == "단순 추구형" and [x["level"] for x in v["portrait"]["playbook"]] == ["auto", "ask"], v["portrait"])
    st = v["stats"]
    check("행위·교정·성향 통계", st["acts"]["n"] == 4 and st["kpi"]["fix_pct"] == 25.0 and st["fixes"]["n"] == 1 and st["traits"][0]["mean"] == 1 and st["traits"][0]["n"] == 3, (st["acts"]["n"], st["kpi"]["fix_pct"], st["fixes"]["n"]))
    check("글의 흐름(지시 다음 교정)", st["acts"]["trans"][0][1] == 1, st["acts"]["trans"])
    check("분석 뒤 대기 없음", v["pending"] == 0)

    calls.clear()
    e = run()
    check("새 글이 없으면 Qwen4를 부르지 않음", not calls and e["analyzed"] == 0 and e["usage"]["calls"] == 0, calls)

    write(E, [user("새로 덧붙인 글입니다", time.time() - 60, "sdk-cli"), asst("네", time.time() - 30, "sdk-cli")])
    check("늘어난 글만 대기로 잡힘", (persona.scan(), persona.view()["pending_msgs"])[1] == 1)
    e = run()
    maps = [p for k, p in calls if k == "map"]
    check("새 글만 읽음(앞 글은 요약으로)", len(maps) == 1 and "새로 덧붙인 글" in maps[0] and "Bridge에서 한 질문" not in maps[0].split("## 사용자 글")[1] and "앞부분 요약" in maps[0], maps)
    folds = [p for k, p in calls if k == "fold"]
    check("새 관찰만 원칙에 묶음", len(folds) == 1 and folds[0].count("\no") + folds[0].count("개)\no") >= 1 and "P1 [decide] 단순하게" in folds[0] and len(folds[0].split("## 새 관찰")[1].split("\no")) == 2, folds)
    check("초상은 입력이 바뀌어 다시 만듦", any(k == "portrait" for k, _ in calls) and e["portrait"])

    os.remove(os.path.join(proj, A + ".jsonl"))
    persona.scan()
    check("대화 파일이 지워져도 뽑아 둔 수치·관찰은 남음", persona.view()["stats"]["kpi"]["sessions"] == 3 and persona.view()["pending"] == 0)

    persona.qwen_ok = lambda: False
    e = run()
    check("Qwen4 꺼짐 → 오류(다른 모델로 넘어가지 않음)", e["state"] == "error" and e["qwen_down"], e)
finally:
    print("\n%d/%d 통과" % (ok, ok + fail))
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
