"""업무 현행화 — 대화 기록을 읽고 업무 그래프(흐름)와 진행 상태를 지금에 맞춘다.

  현행화(flow)      사용자가 업무(또는 프로젝트 폴더)와 읽을 대화를 고른다. 처음에는 고른 대화를 처음부터, 그 뒤로는 새로 오간 글만.
  동기화(sync)      연결된 대화의 턴이 끝날 때(또는 「새 내용 반영」을 눌렀을 때) — 새로 오간 글만. 새 글이 없으면 모델을 부르지 않는다.
  그래프 짜기(build) 새 업무의 하위 단계를 짠다(연결된 대화가 있으면 그 내용으로).

읽는 순서
  처음 읽는 대화가 있는 현행화: 대화마다 「흐름」(단계·상태·순서)으로 정리한다(여러 대화를 동시에, 결과는 tasks/reads/<세션>.json에
    남겨 다음에는 그 뒤만 읽음) → 모델은 단계를 어디에 묶을지만 정하고(plan), 상태·기록·앞뒤 순서·빠진 단계는 여기서 옮겨 적는다(plan_ops).
    모델에게 고칠 것을 통째로 맡기면 같은 자료로도 노드가 3개에서 85개까지 갈렸다(12-26 실측).
  그 뒤(새로 오간 글만): 새 글(많으면 정리한 흐름)과 지금 그래프를 주고 고칠 것(ops)을 바로 받는다.
작업 줄·적용·되돌리기는 server/tasksync.py가 맡는다.
"""
import concurrent.futures
import json
import os
import re
import time

from . import config, digest, llmroute, store, taskconv, taskread, tasks, tasksync

READ_DIR = os.path.join(tasks.STATE_DIR, "reads")
DIRECT_CHARS = 48000         # 새 글이 모두 이만큼 안쪽이면 원문 그대로 한 번에 넘긴다
SMALL_CHARS = 5000           # 넘치더라도 이보다 짧은 대화는 원문 그대로
WORKERS = 4                  # 대화를 정리하는 동시 호출 수
SYNC_LIMIT = 6               # 자동 동기화 한 번에 읽는 대화 수(남은 것은 다음 번에)
FLOW_LIMIT = 40
FOLDER_LIMIT = 3             # 폴더만 연결한 업무: 아직 읽지 않은 최근 대화를 이만큼 따라 읽는다
PICK_DAYS = 14               # 현행화 창에서 처음부터 골라 두는 대화의 범위
LIST_LIMIT = 60
QUIET = 90                   # 마지막 글 뒤 이만큼 조용하면 이어서 반영
MAX_STEPS = 30               # 대화 하나에서 남기는 단계 수
STALE_DAYS = 10              # 열린 채로 이만큼 다시 언급되지 않은 일은 「오래된 항목」으로
MAX_ITEMS = 40               # 한 번에 새로 만드는 노드가 이보다 많으면 한 번 더 묶게 한다
OPEN = ("doing", "blocked", "todo")
STATUS_FROM = {"진행중": "doing", "in_progress": "doing", "completed": "done", "pending": "todo", "waiting": "doing"}

NODE_RULES = """- 노드 = 업무 단위. 상태: todo(대기) doing(진행) blocked(막힘) done(완료) drop(보류).
- parent = 그 노드가 「속한」 상위 업무. 같은 업무를 이루는 단계들은 모두 같은 parent를 쓴다.
  parent에 앞 단계를 넣지 않는다. 앞뒤 순서는 오직 after(또는 edge)로 나타낸다.
- after = 먼저 끝나야 하는 형제 노드(같은 parent). 선행 관계가 없는 형제는 병렬로 진행할 수 있다는 뜻이니,
  서로 기다릴 필요가 없는 일(예: 인물 여러 명을 각각 만드는 일)은 억지로 한 줄로 잇지 않는다.
- 대화 기록에서 실제로 일어난 일(끝낸 것, 시작한 것, 막힌 것, 새로 드러난 할 일)만 근거로 삼는다. 추측으로 완료 처리하지 않는다.
"""

OPS_FORMAT = """출력은 JSON 하나: {"summary": "변경 요약 2~4문장", "ops": [...]}
summary는 사용자가 읽는 글이다 — 노드 id나 세션 번호를 쓰지 말고 노드 제목으로 부른다.
ops 항목 형식(이것만 쓴다). **모든 항목에 "why"(대화의 어느 대목이 근거인지 한 문장)를 반드시 넣는다.**
- {"op":"status","id":"기존id","status":"doing","note":"무엇이 일어났는지","why":"..."}
- {"op":"log","id":"기존id 또는 ref","text":"진행 기록 한두 문장","why":"..."}
- {"op":"add","ref":"새이름(영문 짧게)","parent":"속한 상위 업무의 id 또는 ref","title":"짧은 제목","detail":"설명","status":"todo","after":["같은 parent를 쓰는 앞 단계의 id 또는 ref"],"note":"지금까지 된 것","why":"..."}
- {"op":"update","id":"기존id","title":"...","detail":"...","why":"..."}
- {"op":"edge","from":"id 또는 ref","to":"id 또는 ref","why":"..."}
- {"op":"unedge","from":"id","to":"id","why":"..."}
"""

EXAMPLE = """
예) 업무 X(id "x") 아래에 「준비 → (가, 나 병렬) → 마무리」를 만들 때:
{"op":"add","ref":"prep","parent":"x","title":"준비","why":"..."}
{"op":"add","ref":"a","parent":"x","title":"가","after":["prep"],"why":"..."}
{"op":"add","ref":"b","parent":"x","title":"나","after":["prep"],"why":"..."}
{"op":"add","ref":"end","parent":"x","title":"마무리","after":["a","b"],"why":"..."}
가의 세부 단계가 필요하면 그때만 parent를 "a"로 둔다."""

SYSTEM = """너는 업무 진행 관리자다. 사용자의 업무를 노드 그래프로 관리한다.
""" + NODE_RULES + """- 사용자의 결정·확인을 기다리는 일은 doing으로 두고 note 첫머리에 「사용자 결정 대기:」를 적는다. blocked는 바깥 사정(심사, 권한, 고장, 자원 부족)으로 멈춘 것만.
- 제목은 실제로 한 일의 이름으로 쓴다(「기능 구현」이 아니라 「교대 자극 음악 기능 추가」).

""" + tasksync.LANG_RULE + """

""" + OPS_FORMAT + """삭제는 하지 않는다(필요 없으면 status를 drop으로). 기존 id는 아래 목록에 있는 것만 쓴다.
""" + EXAMPLE

SYSTEM_PLAN = """너는 업무 지도를 정리하는 진행 관리자다. 한 업무의 「지금 그래프」와, 그 업무에 속한 대화들에서 뽑은 「단계」(번호가 붙은 일의 목록)를 받는다.
단계를 지도의 어느 자리에 놓을지 정한다. 상태와 기록은 프로그램이 단계에서 옮겨 적으니, 너는 묶기·이름·순서만 정한다.

- stages = 이 업무 바로 아래의 큰 단계. 성격이 같은 일을 모아 일의 순서대로 둔다(예: 화면 만들기, 서버 붙이기, 결제, 출시).
- items = 그 큰 단계에 속한 실제 일. 사용자가 진행표에서 한 줄로 보고 싶어 할 크기(기능 하나, 판 하나, 결정 하나).
  · 열린 단계(진행·막힘·대기)는 끝난 단계와 섞지 않고 저마다 item 하나로 둔다. 여러 대화가 같은 일을 말할 때만 한 item에 묶는다.
  · 끝난 단계는 판·기능 단위로 서로 묶는다. 잔손질은 그것이 속한 일에 묶는다.
- steps = 그 item에 담는 단계 번호. 모든 단계 번호가 한 번씩 들어가야 한다. 업무와 관계없는 것만 skip에 적는다.
- node = 지금 그래프에 같은 일을 뜻하는 노드가 있으면 그 id(없으면 null). 있는 일을 새로 만들지 않는다. 큰 단계도 마찬가지다.
- after = 먼저 끝나야 하는 것의 k. 큰 단계는 큰 단계끼리, item은 같은 큰 단계의 item끼리만. 서로 기다리지 않는 일은 빈 목록으로 둔다(나란히 놓인다).
- title = 실제로 한 일·할 일의 이름, 25자 안팎(「기능 구현」이 아니라 「교대 자극 음악 기능 추가」).
- closed = 앞 대화에서 열려 있던 단계가 뒤 대화에서 끝났거나 필요 없어졌으면 {"step": 앞 번호, "by": 뒤 번호}.
- detail = 이 업무의 목표와 범위 한두 문장. summary = 사용자가 읽을 글 2~4문장: 어디까지 왔고, 무엇이 막혔거나 결정을 기다리는지. 번호·id를 쓰지 않는다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"summary": "...", "detail": "...",
 "stages": [{"k":"a","title":"...","node":null,"after":[],"items":[{"k":"a1","title":"...","node":null,"steps":[1,2],"after":[]},{"k":"a2","title":"...","node":null,"steps":[3],"after":["a1"]}]},
            {"k":"b","title":"...","node":null,"after":["a"],"items":[...]}],
 "closed": [{"step":4,"by":9}], "skip": [7]}"""

SYSTEM_READ = """너는 개발·제작 대화 기록을 읽고, 그 안에서 실제로 벌어진 「일의 흐름」을 정리하는 사람이다.
한 대화(사용자와 AI 도우미)에서 「지금까지 정리한 흐름」과 그 뒤에 이어진 대화를 받는다. 새 대화까지 반영해 흐름 전체를 다시 적는다.

- steps = 그 대화에서 한 일 · 하고 있는 일 · 하기로 한 일을 일의 순서대로 적은 것.
  한 단계 = 사용자가 진행표에서 한 줄로 보고 싶어 할 크기(기능 하나, 판 하나, 결정 하나, 배포 한 번). 파일 고치기·시험 돌리기 같은
  잔손질은 단계로 나누지 말고 그 일의 note에 묶는다. 보통 3~12개, 많아도 20개.
- status: done(끝났다고 대화에 나온다) · doing(하는 중이거나 사용자 확인·결정만 남았다) · blocked(바깥 사정으로 멈췄다) ·
  todo(하기로 했으나 시작하지 않았다) · drop(그만두기로 했거나 다른 방향으로 바뀌었다). 추측으로 done이라 하지 않는다.
- after = 먼저 끝나야 했던 단계의 k. 서로 기다리지 않는 일은 잇지 않는다.
- note = 결과나 지금 상태 한 문장(중요한 이름·숫자·주소는 남긴다). 사용자의 결정을 기다리면 「사용자 결정 대기: …」로 시작한다.
- day = 그 일이 있었던(마지막으로 손댄) 날짜 "MM-DD".
- 업무와 관계없는 질문·잡담은 넣지 않는다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"goal": "이 대화에서 이루려는 것 한 문장", "now": "가장 최근 상태 한두 문장",
 "steps": [{"k":"짧은 영문 이름","title":"짧은 제목(25자 안팎)","status":"done","after":["앞 k"],"note":"...","day":"12-24"}]}"""

MODE_TEXT = {
    "sync": "지난번에 읽은 뒤 새로 오간 대화만 받았다. 그 내용으로 이 업무 그래프의 진행 상황을 갱신하라. "
            "상태 변화·진행 기록을 우선하고, 새로 드러난 할 일만 노드로 더한다. 바뀐 것이 없으면 ops를 비운다. "
            "같은 내용의 기록을 되풀이해 남기지 않는다(최근 기록을 보고 판단).",
    "build": "이 업무의 하위 그래프를 짜라. 업무 설명·기존 노드·대화 내용을 바탕으로 목표까지 가는 단계를 "
             "5~15개 노드로 나누고(필요하면 2단계 깊이), 순차 관계는 after로, 동시에 할 수 있는 일은 병렬로 둔다. "
             "이미 있는 노드는 다시 만들지 말고 활용한다. 대화에서 이미 끝난 단계는 done, 하고 있는 단계는 doing으로 둔다.",
}
MODE_TEXT["flow"] = MODE_TEXT["sync"]


# ---------------------------------------------------------------- 어떤 대화를 읽을지

def _folder_sessions(board, nid, pos):
    """연결된 폴더에서 돈 대화 중 따라 읽을 것. 다른 업무에 연결된 것·고르지 않은 것·자동 실행은 빼고, 폴더를 다른 업무와
    함께 쓰면 어느 업무의 대화인지 알 수 없으니 따라 읽지 않는다(폴더만 연결해 둔 업무는 예외 — 그것이 유일한 단서다)."""
    n = board["nodes"][nid]
    scope = set([nid] + tasks.descendants(board, nid))
    folders = list(dict.fromkeys(p for x in scope for p in board["nodes"][x].get("projects") or []))
    if any(board["nodes"][x].get("sessions") for x in scope):
        shared = set(p for x, o in board["nodes"].items() if x not in scope for p in o.get("projects") or [])
        folders = [p for p in folders if p not in shared]
    if not folders:
        return []
    an = n.get("analyzed") or {}
    # 읽은 것이 있으면 그 뒤에 움직인 대화만. 읽은 것이 하나도 없으면 때를 따지지 않는다 — 폴더를 연결하기 전에
    # 빈손으로 한 번 분석한 업무가 「읽은 때」만 남아, 그 폴더의 대화를 영영 읽지 못했다(12-26)
    since = time.mktime(time.strptime(an["t"], "%Y-%m-%dT%H:%M:%S")) if an.get("t") and pos else 0
    skip = set((n.get("flow") or {}).get("skip") or [])
    owned = tasks.session_index(board)
    placed, place_on = tasksync.placements(), tasks.settings(board).get("auto_place")
    out = []
    for p in folders:
        for s in taskconv.sessions_for_cwd(p, limit=20):
            sid = s["id"]
            if sid in owned or sid in skip or s["mtime"] <= since:
                continue
            if place_on and store.session(sid) and (placed.get(sid) or {"action": "ignore"}).get("action") == "ignore":
                continue                             # 자리를 아직 정하지 않았거나 일회성으로 본 Bridge 대화
            path = taskconv.find(sid)
            if path and not is_auto(sid, taskread.index(path)):
                out.append(sid)
    return out[:FOLDER_LIMIT]


def is_auto(sid, rec):
    """프로그램이 띄운 대화(claude -p 등) — 사람이 이끈 대화가 아니다."""
    return (rec.get("entry") or "").startswith("sdk") and not store.session(sid)


def pick_sessions(board, nid, kind, extra=None, chosen=None):
    """이번에 읽을 세션(최근 것부터). chosen이 있으면 그것만."""
    pos = taskread.positions(board, nid)
    if chosen is not None:
        ids = list(chosen)
    else:
        skip = set((board["nodes"][nid].get("flow") or {}).get("skip") or [])
        ids = list(extra or []) + [s for s in taskread.linked(board, nid) if s not in skip] + _folder_sessions(board, nid, pos)
    out = []
    for sid in dict.fromkeys(ids):
        path = taskconv.find(sid)
        if path:
            out.append((os.path.getmtime(path), sid, path))
    out.sort(reverse=True)
    if chosen is None and kind != "build":           # 새로 오간 글이 있는 대화만
        out = [x for x in out if taskread.new_since(taskread.index(x[2]), pos.get(x[1], 0))["chars"]]
    return [(sid, path) for _, sid, path in out[:SYNC_LIMIT if kind == "sync" else FLOW_LIMIT]], pos


# ---------------------------------------------------------------- 대화 하나를 흐름으로 정리

def _read_path(sid):
    return os.path.join(READ_DIR, sid + ".json")


def load_read(sid):
    return digest._load_json(_read_path(sid))


def _norm_flow(m):
    steps, seen = [], set()
    for i, s in enumerate(m.get("steps") if isinstance(m.get("steps"), list) else []):
        if not isinstance(s, dict) or not str(s.get("title") or "").strip():
            continue
        st = str(s.get("status") or "todo").strip()
        st = STATUS_FROM.get(st, tasks.STATUS_ALIAS.get(st, st))
        k = str(s.get("k") or "s%d" % (i + 1)).strip()[:24]
        while k in seen:
            k += "_"
        seen.add(k)
        steps.append({"k": k, "title": str(s["title"]).strip()[:80], "status": st if st in tasks.STATUSES else "todo",
                      "after": [str(a) for a in tasks._list(s.get("after"))][:6], "note": str(s.get("note") or "").strip()[:400],
                      "day": str(s.get("day") or "").strip()[:10]})
    over = len(steps) - MAX_STEPS                    # 넘치면 오래전에 끝난 것부터 뺀다(열린 일과 최근 일은 남긴다)
    old = [i for i, s in enumerate(steps[:-10]) if s["status"] not in OPEN][:max(0, over)]
    steps = [s for i, s in enumerate(steps) if i not in old][-MAX_STEPS:]
    return {"goal": str(m.get("goal") or "").strip()[:300], "now": str(m.get("now") or "").strip()[:500], "steps": steps}


def _flow_text(st):
    lines = []
    if st.get("goal"):
        lines.append("목표: " + st["goal"])
    for s in st["steps"]:
        lines.append("- [%s] %s (%s%s)%s%s" % (s["k"], s["title"], tasks.STATUS_KO[s["status"]], " · " + s["day"] if s["day"] else "",
                                               " ← 앞: " + ", ".join(s["after"]) if s["after"] else "", " — " + s["note"] if s["note"] else ""))
    if st.get("now"):
        lines.append("지금: " + st["now"])
    return "\n".join(lines)


def _turns_text(turns):
    head = ""
    if turns and turns[0].get("prev_q"):
        head = "\n(앞서 읽은 질의 — 아래 첫 응답이 이 질의의 이어진 답이다)\n[사용자]\n%s\n" % turns[0]["prev_q"][:1200]
    return head, digest._chunks(turns)


def _old_read(sid, path, fresh=False):
    old = None if fresh else load_read(sid)
    return None if old and (old.get("path") != path or old.get("pos", 0) > os.path.getsize(path)) else old


def read_flow(sid, path, fresh, usage, step, start=0):
    """대화 하나를 흐름으로 — 남겨 둔 정리가 있으면 그 뒤만 읽어 덧붙인다. 정리 없이 start까지 반영한 대화는 그 뒤만 정리한다."""
    old = _old_read(sid, path, fresh)
    part = not old and start > 0                     # 앞부분이 빠진 정리라 남겨 두지 않는다
    turns, end = taskread.turns(path, (old or {}).get("pos", start if part else 0))
    state = (old or {}).get("state")
    if not turns:
        return state, end
    info = taskconv.session_info(path)
    head, chunks = _turns_text(turns)
    for i, body in enumerate(chunks):
        parts = ["## 대화\n이름: %s\n작업 폴더: %s" % (_title(sid, info), info.get("cwd") or ""),
                 "## 지금까지 정리한 흐름\n" + (_flow_text(state) if state else "(없음 — 아래 대화로 새로 만든다)"),
                 "## 이어진 대화%s\n%s%s" % (" (%d/%d 묶음)" % (i + 1, len(chunks)) if len(chunks) > 1 else "", head if i == 0 else "", body),
                 "## 할 일\n새 대화까지 반영해 흐름 전체를 다시 적어라."]
        state = _norm_flow(_ask(SYSTEM_READ, "\n\n".join(parts), usage, 6000))
        step()
    if part:
        return state, end
    digest._save_json(_read_path(sid), {"sid": sid, "path": path, "pos": end, "state": state, "t": tasks.now(),
                                        "model": tasksync.llm_model()})
    return state, end


def _ask(system, prompt, usage, max_tokens):
    """JSON 답 — 길이 한도에서 끊기면 더 짧게 한 번 다시. 남은 한자는 한국어 정제로."""
    rec = {}
    try:
        data = tasksync.ask_json(system, prompt, rec, max_tokens=max_tokens)
    except ValueError:
        data = tasksync.ask_json(system + "\n\n주의: 직전 답이 너무 길어 끊겼다. 중요한 것만 골라 절반 길이로 적는다.", prompt, rec, max_tokens=max_tokens)
    for k in ("prompt_tokens", "completion_tokens"):
        usage[k] = usage.get(k, 0) + ((rec.get("usage") or {}).get(k) or 0)
    usage["calls"] = usage.get("calls", 0) + 1
    if not isinstance(data, dict):
        raise RuntimeError("모델 답의 형식이 맞지 않습니다")
    return digest._fix_hanja(data) if tasksync._has_hanja(data) else data


# ---------------------------------------------------------------- 그래프와 맞대기

def _title(sid, info):
    return (store.session(sid) or {}).get("title") or info.get("title") or "(제목 없음)"


LIVE_KO = {"busy": "지금 이 대화에서 작업이 돌고 있음", "ask": "사용자의 답·허락을 기다리는 중", "error": "작업이 오류·한도로 중간에 멈춤"}


def _live_text(sid):
    lv = digest._live(sid)
    if not lv:
        return ""
    if lv["pending"]:
        return "사용자 답을 기다리는 중 — " + lv["pending"][0]["text"][:200]
    return LIVE_KO.get(lv["state"], "")


def build_prompt(board, nid, todo, blocks):
    agg = tasks.rollup(board)
    n = board["nodes"][nid]
    parts = ["## 대상 업무", "위치: " + " > ".join(tasks.path_titles(board, nid)),
             "id: %s · 상태: %s · 진척: %d%%" % (nid, tasks.STATUS_KO[agg[nid]["status"]], agg[nid]["pct"]),
             "설명: " + (n.get("detail") or "(비어 있음)")]
    if n.get("log"):
        parts.append("최근 기록:\n" + "\n".join("- %s %s" % (l["t"][:10], l["text"]) for l in n["log"][-6:]))
    outline = tasksync._outline(board, nid, agg)
    parts.append("\n## 지금 그래프(들여쓰기 = 하위)\n" + ("\n".join(outline) if outline else "(하위 노드 없음)"))
    parts.append("\n## 대화 (오래된 → 최근)\n" + "\n".join(blocks) if blocks else "\n(연결된 대화 없음 — 업무 설명만 근거로)")
    parts.append("\n## 할 일\n" + todo + " 오늘은 %s이다." % time.strftime("%m-%d"))
    return "\n".join(parts)


def _auto_made(board, nid):
    """자동으로 만들어졌고 사람이 손대거나 대화를 연결하지 않은, 끝나지 않은 노드(하위 포함) — 현행화가 지워도 되는 것."""
    for x in [nid] + tasks.descendants(board, nid):
        n = board["nodes"][x]
        if n.get("status") == "done" or n.get("sessions") or n.get("projects") or not n.get("log"):
            return False
        if any(not str(l.get("src") or "").startswith("qwen") for l in n["log"]):
            return False
        if _secs(n.get("updated")) - _secs(n["log"][-1]["t"]) > 5:     # 이름·설명만 고친 것은 기록에 남지 않는다
            return False
    return True


def _secs(t):
    try:
        return time.mktime(time.strptime((t or "")[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return 0


def _guesses(board, nid):
    """대화를 한 번도 읽지 않고 자동으로 만들어 둔 노드 — 처음 현행화할 때 실제 일로 갈아 끼운다(가지의 꼭대기만)."""
    out = []
    for n in tasks.children(board, nid):
        out += [n["id"]] if _auto_made(board, n["id"]) else _guesses(board, n["id"])
    return out


def _guard(board, nid):
    """현행화 전용 검사: 지우기는 자동으로 만든 짐작 노드만, 이미 있는 것과 같은 기록은 다시 남기지 않는다."""
    def check(op):
        n = board["nodes"].get(op.get("id")) or {}
        if op.get("op") == "remove" and n and not _auto_made(board, op["id"]):
            return "사람이 손댄 노드·끝난 노드·대화가 연결된 노드는 지우지 않음"
        said = lambda t: _norm(re.sub(r"^\(\d{1,2}-\d{1,2}\)", "", (t or "").strip()))
        if op.get("op") == "log" and said(op.get("text")) in {said(l["text"]) for l in n.get("log") or []}:
            return "같은 기록이 이미 있음"
        if op.get("op") == "update" and op.get("id") == nid:
            op.pop("title", None)                    # 업무 이름은 사용자가 정한 것 — 설명만 고친다
        return None
    return check


# ---------------------------------------------------------------- 단계를 지도에 놓기(plan → ops)

def _norm(s):
    return re.sub(r"[\W_]+", "", s or "").lower()


def _day(d):
    """"12-24" → 날짜(앞날이면 지난해로). 못 읽으면 None."""
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", d or "")
    if not m:
        return None
    now = time.localtime()
    try:
        t = time.mktime((now.tm_year, int(m[1]), int(m[2]), 12, 0, 0, 0, 0, -1))
        return t if t <= time.time() + 2 * 86400 else time.mktime((now.tm_year - 1, int(m[1]), int(m[2]), 12, 0, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return None


def number_steps(items):
    """대화마다 정리한 단계에 이어지는 번호를 붙인다. 앞서 반영한 대화는 그 뒤로 새로 생기거나 상태가 바뀐 단계만."""
    out = []
    for c, x in enumerate(items):
        seen = {o["k"]: o["status"] for o in x.get("before") or []}
        keep = [s for s in (x.get("state") or {}).get("steps") or [] if seen.get(s["k"]) != s["status"]]
        num = {s["k"]: len(out) + i + 1 for i, s in enumerate(keep)}
        for s in keep:
            out.append(dict(s, n=num[s["k"]], conv=c, prev=[num[a] for a in s["after"] if a in num], talk=x["title"]))
    return out


def _steps_text(items, steps):
    blocks = []
    for c, x in enumerate(items):
        mine = [s for s in steps if s["conv"] == c]
        if not mine:
            continue
        st = x["state"]
        blocks.append("### 대화 「%s」 (%s)%s" % (x["title"], x["head_info"], "\n목표: " + st["goal"] if st.get("goal") else ""))
        for s in mine:
            blocks.append("%d. %s (%s%s)%s%s" % (s["n"], s["title"], tasks.STATUS_KO[s["status"]], " · " + s["day"] if s["day"] else "",
                                                 " ← 앞: " + ", ".join(map(str, s["prev"])) if s["prev"] else "", " — " + s["note"][:180] if s["note"] else ""))
        if st.get("now"):
            blocks.append("지금: " + st["now"])
    return blocks


def _ints(v):
    out = []
    for x in tasks._list(v):
        try:
            out.append(int(str(x).strip().lstrip("#")))
        except ValueError:
            pass
    return out


def _clean_plan(plan, steps):
    """모델의 묶기를 바로잡는다: 없는 번호·겹친 번호를 빼고, 빠진 열린 단계는 같은 대화의 일이 모인 큰 단계에 넣는다."""
    by = {s["n"]: s for s in steps}
    used, stages = set(), []
    for i, g in enumerate(plan.get("stages") if isinstance(plan.get("stages"), list) else []):
        if not isinstance(g, dict):
            continue
        its = []
        for j, it in enumerate(g.get("items") if isinstance(g.get("items"), list) else []):
            if not isinstance(it, dict):
                continue
            ns = [n for n in dict.fromkeys(_ints(it.get("steps"))) if n in by and n not in used]
            if not ns:
                continue
            used.update(ns)
            title = str(it.get("title") or "").strip()[:80] or by[ns[0]]["title"]
            opened = [n for n in ns if by[n]["status"] in OPEN]
            shut = [n for n in ns if n not in opened]
            one = {"k": str(it.get("k") or "%d.%d" % (i, j)), "title": title, "node": it.get("node"), "after": [str(a) for a in tasks._list(it.get("after"))]}
            same = len({by[n]["conv"] for n in opened}) < len(opened)      # 한 대화에서 따로 적힌 열린 일은 서로 다른 일이다
            if opened and (shut or same) and not it.get("node"):           # 살아 있는 일이 끝난 일에 묻히지 않게 저마다 한 줄로
                if shut:
                    its.append(dict(one, steps=shut, title=by[shut[-1]]["title"] + (" 외 %d건" % (len(shut) - 1) if len(shut) > 1 else "")))
                its += [{"k": "%s+%d" % (one["k"], n), "title": by[n]["title"], "node": None, "after": [one["k"]] if shut else one["after"], "steps": [n]} for n in opened]
            else:
                its.append(dict(one, steps=ns))
        if its:
            stages.append({"k": str(g.get("k") or "g%d" % i), "title": str(g.get("title") or "").strip()[:80] or its[0]["title"], "node": g.get("node"),
                           "after": [str(a) for a in tasks._list(g["after"])] if "after" in g else None, "items": its})
    skip = set(_ints(plan.get("skip"))) - used
    lost = [s for s in steps if s["n"] not in used and s["n"] not in skip]
    for s in lost:
        if s["status"] not in OPEN:
            continue
        if not stages:
            stages.append({"k": "rest", "title": "하던 일", "node": None, "after": [], "items": []})
        home = max(stages, key=lambda g: (sum(1 for it in g["items"] for n in it["steps"] if by[n]["conv"] == s["conv"]), stages.index(g)))
        home["items"].append({"k": "+%d" % s["n"], "title": s["title"], "node": None, "after": [], "steps": [s["n"]]})
    return stages, lost


def _shrink(stages, by):
    """그래도 너무 잘면 끝난 일끼리(같은 큰 단계의 이웃) 합친다 — 열린 일과 이미 있는 노드는 그대로."""
    while sum(len(g["items"]) for g in stages) > MAX_ITEMS:
        pairs = []
        for g in stages:
            for a, b in zip(g["items"], g["items"][1:]):
                if not a.get("node") and not b.get("node") and all(by[n]["status"] not in OPEN for n in a["steps"] + b["steps"]):
                    pairs.append((len(a["steps"]) + len(b["steps"]), len(pairs), g, a, b))
        if not pairs:
            return
        _, _, g, a, b = min(pairs, key=lambda x: x[:2])
        a["count"] = a.get("count", 1) + b.get("count", 1)
        a["base"] = a.get("base") or a["title"]
        a["title"] = "%s 외 %d건" % (a["base"], a["count"] - 1)
        a["steps"], a["also"] = a["steps"] + b["steps"], a.get("also", []) + [b["k"]] + b.get("also", [])
        a["after"] = a["after"] + [k for k in b["after"] if k != a["k"]]
        g["items"].remove(b)


def _plan_faults(stages, lost, steps):
    """다시 물어야 할 만큼 어긋난 점."""
    n = sum(len(g["items"]) for g in stages)
    least = min(10, -(-len(steps) // 6))
    out = []
    if n < least:
        out.append("item이 %d개뿐이라 진행 상황이 드러나지 않는다. 단계 %d개를 적어도 %d개의 item으로 나눈다." % (n, len(steps), least))
    if n > MAX_ITEMS:
        out.append("item이 %d개로 너무 잘다. 끝난 단계끼리 판·기능 단위로 묶어 %d개 안쪽으로 줄인다." % (n, MAX_ITEMS - 10))
    if len(lost) > max(3, len(steps) // 4):
        out.append("단계 %d개가 어느 item에도 없다: %s" % (len(lost), ", ".join(str(s["n"]) for s in lost)))
    return out


def _state_of(ss, closed):
    """묶은 단계들의 지금 상태와 기록 — 열린 것이 하나라도 있으면 열린 것."""
    live = [s for s in ss if s["status"] in OPEN and s["n"] not in closed]
    pool = live or [s for s in ss if s["status"] != "drop"] or ss
    last = max(pool, key=lambda s: (_day(s["day"]) or 0, s["n"]))
    note = last["note"] or last["title"]
    if not live:
        st = "drop" if all(s["status"] == "drop" for s in ss) else "done"
        if last["n"] in closed:                      # 「결정 대기」로 적힌 옛 기록 대신 그것을 끝낸 일을 적는다
            last = closed[last["n"]]
            note = "뒤에 「%s」에서 끝남 — %s" % (last["title"], last["note"])
    else:
        last = max([s for s in live if s["status"] == "blocked"] or live, key=lambda s: (_day(s["day"]) or 0, s["n"]))
        st, note = last["status"], last["note"] or last["title"]
        if st == "todo" and any(s["status"] == "done" for s in ss):
            st = "doing"
        when = _day(last["day"])
        if when and time.time() - when > STALE_DAYS * 86400:
            st, note = "todo", "오래된 항목, 아직 필요한지 확인: " + note
    return st, ("(%s) " % last["day"] if last["day"] else "") + note, last


def _thin(refs, before):
    """건너뛰는 연결을 뺀다(가 → 나 → 다가 있으면 가 → 다는 그리지 않는다)."""
    def reach(a):
        out, todo = set(), list(before.get(a) or [])
        while todo:
            x = todo.pop()
            if x not in out:
                out.add(x)
                todo += before.get(x) or []
        return out
    far = set().union(*[reach(r) for r in refs]) if refs else set()
    return [r for r in refs if r not in far]


def plan_ops(board, nid, plan, steps, lost=None, stages=None):
    """묶기(plan) → 고칠 것(ops). 새 노드는 상태·기록까지 담아 만들고, 이미 있는 노드는 나아간 것만 고친다."""
    if stages is None:
        stages, lost = _clean_plan(plan, steps)
    by = {s["n"]: s for s in steps}
    scope = set(tasks.descendants(board, nid))
    agg = tasks.rollup(board)
    names = {}
    for x in scope:
        names.setdefault(_norm(board["nodes"][x]["title"]), x)
    closed = {}                                      # 앞에서 열려 있었으나 뒤 단계에서 끝난 것 → 그 뒤 단계
    for c in plan.get("closed") if isinstance(plan.get("closed"), list) else []:
        a, z = (_ints(c.get("step")) + _ints(c.get("by"))) if isinstance(c, dict) and len(_ints(c.get("step"))) == len(_ints(c.get("by"))) == 1 else (0, 0)
        # 같은 대화 안에서는 정리할 때 이미 마지막 상태로 적었다 — 뒤의 다른 대화에서 끝난 것만 인정한다
        if a in by and z in by and by[z]["conv"] > by[a]["conv"] and by[z]["status"] in ("done", "drop"):
            closed[a] = by[z]
    ops, before = [], {}

    def match(want, title):
        return next((x for x in (str(want or ""), names.get(_norm(title))) if x in scope), None)

    if not (board["nodes"][nid].get("detail") or "").strip() and str(plan.get("detail") or "").strip():
        ops.append({"op": "update", "id": nid, "detail": str(plan["detail"]).strip()[:600], "why": "업무 설명이 비어 있어 대화의 목표로 채움"})
    flat = len(stages) == 1 and not stages[0]["node"]           # 큰 단계가 하나뿐이면 나누지 않고 업무 바로 아래에
    gref = {}
    held = {}
    for g in stages:
        g["me"] = None if flat else match(g["node"], g["title"])
        for it in g["items"]:
            it["me"] = match(it["node"], it["title"])
            if it["me"] in held:                                 # 같은 노드를 가리키는 item은 하나로 합친다
                held[it["me"]]["steps"] = sorted(held[it["me"]]["steps"] + it["steps"])
                it["steps"] = []
            elif it["me"]:
                held[it["me"]] = it
        g["items"] = [it for it in g["items"] if it["steps"]]
    stages = [g for g in stages if g["items"]]
    for gi, g in enumerate(stages):
        gnode = g["me"]
        homes = [board["nodes"][it["me"]].get("parent") for it in g["items"] if it["me"]]
        if not gnode and homes:                    # 이미 있는 일이 섞였으면 큰 단계를 새로 만들지 않고 그 일들 곁에 넣는다
            gnode = max(dict.fromkeys(homes), key=homes.count)
        prev = [stages[gi - 1]["k"]] if g["after"] is None and gi else g["after"] or []
        gafter = [gref[a] for a in dict.fromkeys(prev) if a in gref]
        lone = not gnode and not flat and len(g["items"]) == 1  # 속한 일이 하나뿐이면 그 일을 바로 둔다
        up = gnode or (nid if flat or lone else "g%d" % gi)
        if up == "g%d" % gi:
            gafter = _thin(gafter, before)
            before[up] = gafter
            ops.append({"op": "add", "ref": up, "parent": nid, "title": g["title"], "after": gafter, "why": "대화에 나온 일을 모은 큰 단계"})
        ref, owner = {}, {}
        for ii, it in enumerate(g["items"]):
            ss = [by[n] for n in it["steps"]]
            st, note, last = _state_of(ss, closed)
            talks = list(dict.fromkeys(s["talk"] for s in sorted(ss, key=lambda s: -s["n"])))
            why = "대화 「%s」%s" % (last["talk"], " 등 %d개" % len(talks) if len(talks) > 1 else "")
            node = it["me"]
            me = node or "g%di%d" % (gi, ii)
            links = [ref[a] for a in it["after"] if a in ref] + [owner[p] for s in ss for p in s["prev"] if p in owner]
            links = [r for r in dict.fromkeys(links) if r != me]
            if lone:
                links = gafter
            ref.update({k: me for k in [it["k"]] + it.get("also", [])})
            owner.update({n: me for n in it["steps"]})
            if not node:
                before[me] = _thin(links, before)
                add = {"op": "add", "ref": me, "parent": up, "title": it["title"], "status": st, "after": before[me], "note": note, "why": why}
                if len(ss) > 1:
                    add["detail"] = " → ".join(s["title"] for s in ss)[:500]
                ops.append(add)
                continue
            n, a = board["nodes"][node], agg[node]
            cur = a["status"]
            ahead = not a["children"] and (st == "done" and cur != "done" or cur == "todo" and st in ("doing", "blocked") or cur == "doing" and st == "blocked" or cur == "blocked" and st == "doing")
            newer = not n.get("log") or time.strftime("%Y-%m-%d", time.localtime(_day(last["day"]) or 0)) > n["log"][-1]["t"][:10]
            if ahead and cur != "drop":
                ops.append({"op": "status", "id": node, "status": st, "note": note, "why": why})
            elif newer:
                ops.append({"op": "log", "id": node, "text": note, "why": why})
        gref[g["k"]] = next(iter(ref.values())) if lone else up
    return ops


SYSTEM_MATCH = """업무 지도에 이미 있는 노드와, 대화에서 새로 정리한 일의 목록을 받는다. 새로 정리한 일마다 이미 있는 노드 중 「같은 일」이 있는지 고른다.
같은 일 = 이름이 달라도 결과물이나 목표가 같은 것(예: 「운영 관리 화면 제작·배포」와 「운영 대시보드 제작」). 새 일이 여러 노드에 걸치면 가장 가까운 상위 노드를 고른다.
단지 같은 분야이거나 앞뒤로 이어질 뿐인 일은 같은 일이 아니다. 없으면 null.
출력은 JSON 하나: {"match": [{"n": 1, "id": "노드 id 또는 null"}, ...]} — 받은 번호를 모두 적는다."""


def _match_nodes(board, nid, stages, steps, usage):
    """아직 짝이 없는 item을 이미 있는 노드와 맞댄다 — 묶으면서 함께 시키면 같은 일을 새 노드로 또 만들 때가 있었다(12-26)."""
    scope, by = set(tasks.descendants(board, nid)), {s["n"]: s for s in steps}
    want = [it for g in stages for it in g["items"] if it.get("node") not in scope]
    if not scope or not want:
        return
    lines = ["%d. %s (%s) — %s" % (i + 1, it["title"], " · ".join(by[n]["title"] for n in it["steps"][:6]), by[it["steps"][-1]]["note"][:120]) for i, it in enumerate(want)]
    got = _ask(SYSTEM_MATCH, "## 이미 있는 노드(들여쓰기 = 하위)\n%s\n\n## 새로 정리한 일\n%s" % ("\n".join(tasksync._outline(board, nid, tasks.rollup(board))), "\n".join(lines)), usage, 3000)
    for m in got.get("match") if isinstance(got.get("match"), list) else []:
        n = (_ints(m.get("n")) or [0])[0] if isinstance(m, dict) else 0
        if 1 <= n <= len(want) and m.get("id") in scope:
            want[n - 1]["node"] = m["id"]


def _plan(board, nid, items, usage, rec, first):
    """처음 읽는 대화까지 담은 현행화 — 단계를 묶게 하고, 어긋나면 까닭을 대며 한 번 더 묻는다."""
    steps = number_steps(items)
    if not steps:
        return {"summary": "업무로 볼 만한 일이 없습니다", "ops": []}
    guess = _guesses(board, nid) if first else []
    if guess:                                        # 짐작으로 채운 노드는 없는 셈 치고 묶은 뒤 지운다
        board = json.loads(json.dumps(board))
        gone = {x for g in guess for x in [g] + tasks.descendants(board, g)}
        board["nodes"] = {k: v for k, v in board["nodes"].items() if k not in gone}
        board["edges"] = [e for e in board["edges"] if e["from"] not in gone and e["to"] not in gone]
    opened = [s["n"] for s in steps if s["status"] in OPEN]
    small = len(steps) <= 8
    task = ("단계가 %d개뿐이니 stages 하나에 모두 담는다." % len(steps) if small else
            "단계 %d개를 큰 단계 %s개, item 모두 %d~%d개로 묶어라." % (len(steps), "3~5" if len(steps) < 25 else "4~8", min(10, -(-len(steps) // 5)), min(32, max(8, len(steps) // 2))))
    task += " 열린 단계: %s." % (", ".join(map(str, opened)) or "없음")
    prompt = build_prompt(board, nid, task, _steps_text(items, steps))
    rec["prompt_chars"] = len(prompt)
    best = None
    ask = prompt
    for _ in range(2):
        plan = _ask(SYSTEM_PLAN, ask, usage, 9000)
        stages, lost = _clean_plan(plan, steps)
        faults = _plan_faults(stages, lost, steps)
        if best is None or len(faults) < len(best[3]):
            best = (plan, stages, lost, faults)
        if not faults:
            break
        ask = prompt + "\n\n직전에 낸 답이 어긋났다. 고쳐서 전체를 다시 낸다.\n- " + "\n- ".join(faults)
    plan, stages, lost, faults = best
    _match_nodes(board, nid, stages, steps, usage)
    _shrink(stages, {s["n"]: s for s in steps})
    rec["cover"] = {"steps": len(steps), "open": len(opened), "lost": len(lost), "faults": faults}
    return {"summary": plan.get("summary"), "ops": plan_ops(board, nid, plan, steps, lost, stages) + [
        {"op": "remove", "id": x, "why": "대화를 읽기 전에 짐작으로 채운 노드라 실제 일로 갈아 끼움"} for x in guess]}


def run(rec, extra=None, progress=None):
    """flow · sync · build 한 번: 변경안(rec["ops"])을 만든다. 돌려주는 값 = 읽은 것이 있어 모델을 불렀는지."""
    kind, nid = rec["kind"], rec["node"]
    board = tasks.load()
    if nid not in board["nodes"]:
        raise tasks.OpError("노드가 없어짐: %s" % nid)
    rec["title"] = board["nodes"][nid]["title"]
    chosen, pos = pick_sessions(board, nid, kind, extra, rec.get("pick"))
    fresh = bool(rec.get("fresh"))
    items = []
    for sid, path in reversed(chosen):               # 오래된 → 최근
        start = 0 if fresh or kind == "build" else pos.get(sid, 0)
        turns, end = taskread.turns(path, start)
        head, chunks = _turns_text(turns)
        items.append({"sid": sid, "path": path, "start": start, "end": end, "head": head, "chunks": chunks, "chars": sum(map(len, chunks))})
    rec["sessions"] = [{"id": x["sid"], "size": x["end"], "chars": x["chars"], "from": x["start"]} for x in items]
    items = [x for x in items if x["chars"]]
    if not items and kind != "build":
        rec["summary"] = "새로 오간 대화가 없습니다"
        rec["ops"] = []
        return False
    plan = kind == "flow" and any(not x["start"] for x in items)
    direct = not plan and sum(x["chars"] for x in items) <= DIRECT_CHARS
    long = items if plan else [] if direct else [x for x in items if x["chars"] > SMALL_CHARS]
    for x in long:                                   # 정리해 둔 데까지는 다시 읽지 않는다
        old = _old_read(x["sid"], x["path"], fresh)
        x["before"] = (old.get("state") or {}).get("steps") if old and x["start"] else None
        if old:
            x["chunks"] = _turns_text(taskread.turns(x["path"], old["pos"])[0])[1]
    usage, n_calls, done = {}, sum(len(x["chunks"]) for x in long) + 1, [0]

    def step():
        done[0] += 1
        if progress:
            progress(done[0], n_calls, "read")
    if progress:
        progress(0, n_calls, "read" if n_calls > 1 else "map")
    if long:
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
            for x, got in zip(long, ex.map(lambda x: read_flow(x["sid"], x["path"], fresh, usage, step, x["start"]), long)):
                x["state"], x["end"] = got
        for s in rec["sessions"]:
            s["size"] = next((x["end"] for x in long if x["sid"] == s["id"]), s["size"])
    blocks = []
    for x in items:
        info = taskconv.session_info(x["path"])
        live = _live_text(x["sid"])
        x["title"] = _title(x["sid"], info)
        x["head_info"] = "폴더 %s · 마지막 글 %s%s" % (info.get("cwd") or "", digest._hm(taskread.new_since(taskread.index(x["path"]), 0)["last"]), " · " + live if live else "")
        if plan:
            continue
        blocks.append("### 대화 「%s」 (%s)" % (x["title"], x["head_info"]))
        if x.get("state"):
            blocks.append(_flow_text(x["state"]) + "\n")
            continue
        old = load_read(x["sid"]) if x["start"] else None
        if old and old.get("state"):
            blocks.append("(이 대화의 앞부분을 정리해 둔 것 — 이미 반영됨)\n%s\n(여기서부터 새로 오간 대화)" % _flow_text(old["state"]))
        blocks.append(x["head"] + "".join(x["chunks"]))
    board = tasks.load()
    if progress:
        progress(n_calls - 1, n_calls, "map")
    if plan:
        data = _plan(board, nid, items, usage, rec, first=not pos)
    else:
        prompt = build_prompt(board, nid, MODE_TEXT[kind], blocks)
        rec["prompt_chars"] = len(prompt)
        data = _ask(SYSTEM, prompt, usage, 8000)
    rec["usage"] = usage
    rec["summary"] = str(data.get("summary") or "")
    board = tasks.load()
    rec["ops"] = tasksync.validate(board, nid, data.get("ops") if isinstance(data.get("ops"), list) else [],
                                   allow=tasksync.PROMPT_OPS if plan else tasksync.GRAPH_OPS, guard=_guard(board, nid))
    return True
