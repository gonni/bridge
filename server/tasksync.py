"""업무 지도 자동화 — gpu2 Qwen4가 대화를 읽고 업무 그래프를 맞춘다.

세 가지 흐름(설정은 board.json settings, 화면 「업무 지도」 머리줄에서 켜고 끔):
  자동 배치(auto_place)  Bridge 새 대화의 첫 턴이 끝나면: 기존 노드에 연결 / 새 업무 등록 + 그래프 짜기 / 일회성이면 무시
  턴 끝 동기화(auto_sync) 노드에 연결된 대화의 턴이 끝나면: 상태·기록·새로 드러난 단계 반영(같은 노드는 min_interval초에 한 번)
  새 업무 그래프(auto_build) 업무를 새로 등록하면: 설명·연결 폴더 대화로 하위 그래프를 짬
auto_apply가 켜져 있으면 바로 적용(되돌리기 가능), 꺼져 있으면 변경안으로 두고 사람이 골라 적용.

작업은 한 줄(스레드 하나)로 차례로 돈다 — gpu2 Qwen4는 코딩 세션과 함께 쓰는 자원이라 겹쳐 보내지 않는다.
기록: ~/bridge-data/tasks/jobs/<id>.json, 대화 자리 판단: tasks/placements.json
"""
import json
import os
import queue
import re
import subprocess
import threading
import time
import traceback
import urllib.request
import uuid

from . import config, i18n, llmroute, llmstate, qwenuse, store, taskconv, tasks



def llm_url(feature="tasks"):
    """이 기능이 지금 부를 로컬 모델 주소(못 쓰면 첫 로컬 모델 · BRIDGE_LLM_URL)."""
    try:
        rt = llmroute.resolve(feature)
        if rt["kind"] == "llm":
            return rt["url"]
    except OSError:
        pass
    return os.environ.get("BRIDGE_TASKS_LLM_URL") or (config.LOCAL_LLMS[0]["url"] if config.LOCAL_LLMS else config.LLM_URL)


def llm_model(feature="tasks"):
    """기록에 남기는 보조 모델 이름 — 그 기능이 지금 부르면 쓸 것."""
    return llmroute.name(feature)

JOB_DIR = os.path.join(tasks.STATE_DIR, "jobs")
PLACE_FILE = os.path.join(tasks.STATE_DIR, "placements.json")
BUDGET_CHARS = 60000
DEBOUNCE = 45            # 턴이 끝나고 이만큼 조용하면 동기화(연달아 오는 턴을 한 번에)
HANJA = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

PUBLISH = None           # app.main이 HUB.publish를 넣어 준다
_q = queue.Queue()
_pending = {}            # 노드 → 동기화 예정 시각
_last = {}               # 노드 → 마지막 동기화 시각
_busy = {}               # 노드 → 줄에 있거나 도는 작업 id
_lock = threading.Lock()
_started = False

LANG_RULE = """**언어 규칙(반드시):** 모든 글은 한국어로만 쓴다. 한자(漢字)·간체자·일본어 표기를 절대 쓰지 않는다. 영어 단어도 섞지 않는다.
중국어 표현이 떠오르면 순한국어로 바꾼다(예: 외곽, 능력, 각 단계, 추론, 동일, 자유). 코드·파일 이름·고유 명칭은 원문 그대로."""

SYSTEM = """너는 업무 진행 관리자다. 사용자의 업무를 노드 그래프로 관리한다.
- 노드 = 업무 단위. 상태: todo(대기) doing(진행) blocked(막힘) done(완료) drop(보류).
- parent = 그 노드가 「속한」 상위 업무. 같은 업무를 이루는 단계들은 모두 같은 parent를 쓴다.
  parent에 앞 단계를 넣지 않는다. 앞뒤 순서는 오직 after(또는 edge)로 나타낸다.
- after = 먼저 끝나야 하는 형제 노드(같은 parent). 선행 관계가 없는 형제는 병렬로 진행할 수 있다는 뜻이니,
  서로 기다릴 필요가 없는 일(예: 인물 여러 명을 각각 만드는 일)은 억지로 한 줄로 잇지 않는다.
- 대화 기록에서 실제로 일어난 일(끝낸 것, 시작한 것, 막힌 것, 새로 드러난 할 일)만 근거로 삼는다. 추측으로 완료 처리하지 않는다.

""" + LANG_RULE + """

출력은 JSON 하나: {"summary": "변경 요약 2~4문장", "ops": [...]}
ops 항목 형식(이것만 쓴다). **모든 항목에 "why"(대화의 어느 대목이 근거인지 한 문장)를 반드시 넣는다.**
- {"op":"status","id":"기존id","status":"doing","note":"무엇이 일어났는지","why":"..."}
- {"op":"log","id":"기존id 또는 ref","text":"진행 기록 한두 문장","why":"..."}
- {"op":"add","ref":"새이름(영문 짧게)","parent":"속한 상위 업무의 id 또는 ref","title":"짧은 제목","detail":"설명","status":"todo","after":["앞 단계 id 또는 ref"],"why":"..."}
- {"op":"update","id":"기존id","title":"...","detail":"...","why":"..."}
- {"op":"edge","from":"id 또는 ref","to":"id 또는 ref","why":"..."}
- {"op":"unedge","from":"id","to":"id","why":"..."}
삭제는 하지 않는다(필요 없으면 status를 drop으로). 기존 id는 아래 목록에 있는 것만 쓴다.

예) 업무 X(id "x") 아래에 「준비 → (가, 나 병렬) → 마무리」를 만들 때:
{"op":"add","ref":"prep","parent":"x","title":"준비","why":"..."}
{"op":"add","ref":"a","parent":"x","title":"가","after":["prep"],"why":"..."}
{"op":"add","ref":"b","parent":"x","title":"나","after":["prep"],"why":"..."}
{"op":"add","ref":"end","parent":"x","title":"마무리","after":["a","b"],"why":"..."}
가의 세부 단계가 필요하면 그때만 parent를 "a"로 둔다."""

MODE_TEXT = {
    "sync": "대화 기록을 읽고 이 업무 그래프의 진행 상황을 갱신하라. 〔새〕 표시가 붙은 최근 내용을 중심으로, "
            "상태 변화·진행 기록을 우선하고 대화에서 새로 드러난 할 일만 노드로 더한다. 바뀐 것이 없으면 ops를 비운다. "
            "같은 내용의 기록을 되풀이해 남기지 않는다(최근 기록을 보고 판단).",
    "build": "이 업무의 하위 그래프를 짜라. 업무 설명·기존 노드·대화 기록을 바탕으로 목표까지 가는 단계를 "
             "5~15개 노드로 나누고(필요하면 2단계 깊이), 순차 관계는 after로, 동시에 할 수 있는 일은 병렬로 둔다. "
             "이미 있는 노드는 다시 만들지 말고 활용한다. 대화에서 이미 끝난 단계는 done, 하고 있는 단계는 doing으로 둔다.",
}

SYSTEM_PROMPT = """너는 업무 진행 관리자다. 사용자가 업무 그래프를 직접 고쳐 달라고 지시한다. 지시를 ops로 옮긴다.
- 노드 = 업무 단위. 상태: todo(대기) doing(진행) blocked(막힘) done(완료) drop(보류).
- parent = 그 노드가 「속한」 상위 업무. 같은 업무를 이루는 단계들은 같은 parent를 쓴다. 앞뒤 순서는 after(또는 edge)로만 나타낸다.
- 사용자는 노드를 제목(일부만 적기도 함)이나 id로 가리킨다. 아래 목록에서 가장 알맞은 노드의 id를 찾아 쓴다.
- 지시한 것만 바꾼다. 지시에 없는 노드는 건드리지 않는다. 가리키는 노드가 애매하거나 목록에 없으면 ops를 비우고 summary에 무엇이 애매한지 적는다.
- 지시가 질문이면(바꿀 것이 없으면) ops를 비우고 summary에 답을 적는다.
- 상태를 바꿀 때 note에 사용자가 말한 사유를 짧게 적는다(없으면 생략).
- 하위 노드가 있는 노드의 상태는 하위 노드로 집계되어 보인다(하위가 모두 완료여야 완료로 보인다).
  하위가 있는 노드를 「완료」로 하라는 지시면 그 노드와 함께, 아직 끝나지 않은 하위 노드(보류 제외)도 모두 done으로 바꾼다.
  막힘(blocked)·보류(drop)는 그 노드에만 걸면 된다.

""" + LANG_RULE + """

출력은 JSON 하나: {"summary": "무엇을 바꿨는지(또는 답) 1~3문장", "ops": [...]}
ops 항목 형식(이것만 쓴다). 모든 항목에 "why"(지시의 어느 부분 때문인지 한 문장)를 넣는다.
- {"op":"status","id":"기존id","status":"done","note":"사유","why":"..."}
- {"op":"log","id":"기존id 또는 ref","text":"진행 기록 한두 문장","why":"..."}
- {"op":"add","ref":"새이름(영문 짧게)","parent":"속한 상위 업무의 id 또는 ref","title":"짧은 제목","detail":"설명","status":"todo","after":["앞 단계 id 또는 ref"],"why":"..."}
- {"op":"update","id":"기존id","title":"...","detail":"...","why":"..."}
- {"op":"edge","from":"앞 단계 id 또는 ref","to":"뒤 단계 id 또는 ref","why":"..."}
- {"op":"unedge","from":"id","to":"id","why":"..."}
- {"op":"move","id":"기존id","parent":"새 상위 id","why":"..."}  (옮기면 그 노드의 선후 연결은 끊긴다 — 필요하면 edge를 다시 단다)
- {"op":"remove","id":"기존id","why":"..."}  (하위 노드도 함께 지워진다. 사용자가 「지워」「삭제」라고 분명히 말했을 때만)
기존 id는 아래 목록에 있는 것만 쓴다. 맨 위 대상 업무 자신은 지우거나 옮기지 않는다."""

SYSTEM_PLACE = """너는 업무 분류기다. 사용자가 Claude와 새 대화를 시작했다. 이 대화가 업무 지도의 어디에 속하는지 정한다.
- 업무 지도에 이미 있는 업무(또는 그 하위 단계)의 일이면 action "link", node = 가장 알맞은(구체적인) 노드 id.
  작업 폴더가 같은 업무가 있으면 강한 단서다.
- 업무 지도에 없지만 여러 단계가 필요한 실제 작업(개발·제작·조사·출시·개선·이전 등)이면 action "new".
  parent = 이것이 속할 기존 노드 id(어울리는 상위 업무가 없으면 null = 맨 위 업무), title = 짧은 업무 이름, detail = 목표 한두 문장.
- 짧은 질문·상태 확인·일회성 조회·잡담·한 줄 설정 변경처럼 업무로 관리할 필요가 없으면 action "ignore".

""" + LANG_RULE + """

출력은 JSON 하나: {"action":"link|new|ignore","node":"link일 때 id","parent":"new일 때 id 또는 null","title":"new일 때","detail":"new일 때","why":"판단 근거 한 문장"}"""


# ---------------------------------------------------------------- 공용

def _pub(ev):
    if PUBLISH:
        try:
            PUBLISH(ev)
        except Exception:
            pass


def _has_hanja(obj):
    return bool(HANJA.search(json.dumps(obj, ensure_ascii=False)))


def _call_claude(system, user):
    """보조 모델 = Claude Code CLI(`claude -p`, 도구·설정·기록 없이 한 번). 로컬 모델이 없는 환경용 — 요금제 한도를 쓴다."""
    from . import runner
    if not os.path.isfile(config.CLAUDE_BIN):
        raise config.HelperOff("Claude Code CLI를 찾지 못했습니다: %s" % config.CLAUDE_BIN)
    args = [config.CLAUDE_BIN, "-p", "--output-format", "json", "--model", config.HELPER_CLAUDE_MODEL,
            "--system-prompt", system + "\n\n출력은 JSON 객체 하나만. 앞뒤 설명·코드 울타리(```) 없이.",
            "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence", "--max-turns", "1"]
    cwd = os.path.join(config.DATA, "tmp")
    os.makedirs(cwd, exist_ok=True)
    with config.llm_slot():
        r = subprocess.run(args, input=user, capture_output=True, text=True, timeout=600, cwd=cwd, env=runner.backend_env("claude"))
    try:
        o = json.loads(r.stdout)
    except ValueError:
        raise RuntimeError("Claude 응답을 읽지 못했습니다(종료 코드 %s): %s" % (r.returncode, (r.stderr or r.stdout)[-300:]))
    if o.get("is_error"):
        raise RuntimeError("Claude 오류: %s" % str(o.get("result"))[:300])
    txt = (o.get("result") or "").strip()
    a, b = txt.find("{"), txt.rfind("}")
    if 0 <= a < b:
        txt = txt[a:b + 1]
    u = o.get("usage") or {}
    return txt, {"prompt_tokens": (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
                 "completion_tokens": u.get("output_tokens") or 0, "cost": o.get("total_cost_usd") or 0.0}


def openai_json(rt, system, user, temperature=0.3, max_tokens=6000):
    """로컬 모델(OpenAI 형식)에 JSON 답을 묻는다 — rt 는 llmroute.resolve 의 결과. (내용 글, usage)."""
    url = rt["url"]
    body = {
        "model": rt["model"],
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
        "chat_template_kwargs": {"enable_thinking": False},
        "temperature": temperature, "max_tokens": max_tokens,
    }
    if rt.get("effort"):             # 추론이 늘 켜진 모델(Muse 등)은 짧게 — BRIDGE_LOCAL_LLM_EFFORT
        body["reasoning_effort"] = rt["effort"]
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=config.llm_headers(url))
    try:
        with config.llm_slot(), urllib.request.urlopen(req, timeout=300) as r:
            d = json.load(r)
            qwenuse.note_openai(url, body["model"], d, r.headers)
    except Exception as e:
        if llmstate.conn_error(e):
            llmstate.note_fail(e)
        raise
    llmstate.note_ok(rt["model"])
    return d["choices"][0]["message"]["content"] or "", d.get("usage", {})


def call_llm(system, user, temperature=0.3, max_tokens=6000, feature="tasks", local_only=False):
    """기능(feature)마다 고른 모델로 부른다(server/llmroute.py) — 못 쓰면 HelperOff(끔·없음) 또는 llmstate.Down(꺼져 있음), 둘 다 OSError."""
    rt = llmroute.resolve(feature, local_only)
    if rt["kind"] == "claude":
        return _call_claude(system + i18n.llm_rule(), user + i18n.user_rule())
    return openai_json(rt, system + i18n.llm_rule(), user + i18n.user_rule(), temperature, max_tokens)   # 화면이 영어면 답도 영어로


def ask_json(system, prompt, rec, feature="tasks"):
    """JSON 답을 받는다. 한자가 섞이면 한 번 더 묻는다."""
    rec["model"] = llm_model(feature)
    raw, usage = call_llm(system, prompt, feature=feature)
    data = json.loads(raw)
    if _has_hanja(data):
        rec["retried"] = "한자 섞임 → 다시 요청"
        raw, usage = call_llm(system + "\n\n주의: 직전 답에 한자가 섞였다. 한글만 쓴다.", prompt, temperature=0.2, feature=feature)
        data = json.loads(raw)
    rec["hanja"] = _has_hanja(data)
    rec["usage"] = usage
    return data


def _save(rec):
    os.makedirs(JOB_DIR, exist_ok=True)
    tmp = os.path.join(JOB_DIR, rec["id"] + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(JOB_DIR, rec["id"] + ".json"))


def get(jid):
    try:
        with open(os.path.join(JOB_DIR, jid + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


SUMMARY_KEYS = ("id", "kind", "node", "sid", "trigger", "state", "created", "summary", "elapsed", "error",
                "n_applied", "n_ops", "decision", "title", "text")


def list_jobs(node=None, sid=None, n=30):
    if not os.path.isdir(JOB_DIR):
        return []
    files = sorted((f for f in os.listdir(JOB_DIR) if f.endswith(".json")), reverse=True)
    out = []
    for f in files:
        p = get(f[:-5])
        if not p:
            continue
        if node and p.get("node") != node:
            continue
        if sid and p.get("sid") != sid:
            continue
        out.append({k: p.get(k) for k in SUMMARY_KEYS})
        if len(out) >= n:
            break
    return out


def _new_rec(kind, node=None, sid=None, trigger="manual"):
    return {"id": time.strftime("%m%d%H%M%S-") + uuid.uuid4().hex[:4], "kind": kind, "node": node, "sid": sid,
            "trigger": trigger, "state": "queued", "created": tasks.now(), "model": llm_model()}


def placements():
    try:
        with open(PLACE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _set_placement(sid, val):
    with _lock:
        d = placements()
        d[sid] = val
        tmp = PLACE_FILE + ".tmp"
        os.makedirs(tasks.STATE_DIR, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PLACE_FILE)


# ---------------------------------------------------------------- 프롬프트 재료

def _outline(board, root_id, agg, depth=0, max_depth=4, with_projects=False):
    lines = []
    edges = [e for e in board["edges"] if board["nodes"][e["from"]].get("parent") == root_id]
    for n in tasks.children(board, root_id):
        a = agg[n["id"]]
        prev = [e["from"] for e in edges if e["to"] == n["id"]]
        extra = ""
        if with_projects and n.get("projects"):
            extra = " [폴더: " + ", ".join((p[len(config.PATH_STRIP):] if config.PATH_STRIP and p.startswith(config.PATH_STRIP) else p) for p in n["projects"]) + "]"
        lines.append("%s- [%s] %s (%s%s)%s%s%s" % (
            "  " * depth, n["id"], n["title"], tasks.STATUS_KO[a["status"]],
            (" %d%%" % a["pct"]) if a["children"] else "",
            (" ← 선행: " + ", ".join(prev)) if prev else "", extra,
            (" — " + n["detail"].replace("\n", " ")[:160]) if n.get("detail") else ""))
        if n.get("log") and not with_projects:
            lines.append("%s    최근 기록: %s" % ("  " * depth, " / ".join(l["text"][:120] for l in n["log"][-2:])))
        if depth < max_depth:
            lines.extend(_outline(board, n["id"], agg, depth + 1, max_depth, with_projects))
    return lines


def gather_sessions(board, nid, extra=None, limit=4):
    ids = list(extra or [])
    scope = [nid] + tasks.descendants(board, nid)
    projects = []
    for x in scope:
        n = board["nodes"][x]
        ids.extend(n.get("sessions", []))
        projects.extend(n.get("projects", []))
    since = (board["nodes"][nid].get("analyzed") or {}).get("t")
    since_ep = time.mktime(time.strptime(since, "%Y-%m-%dT%H:%M:%S")) if since else 0
    for p in dict.fromkeys(projects):
        for s in taskconv.sessions_for_cwd(p, limit=3):
            if s["mtime"] > since_ep:
                ids.append(s["id"])
    out = []
    for sid in dict.fromkeys(ids):
        path = taskconv.find(sid)
        if path:
            out.append((os.path.getmtime(path), sid))
    out.sort(reverse=True)
    return [sid for _, sid in out[:limit]]


def _sizes_of(board, nid):
    out = {}
    for x in [nid] + tasks.descendants(board, nid):
        out.update((board["nodes"][x].get("analyzed") or {}).get("sizes", {}))
    return out


def build_prompt(board, nid, mode, sids):
    agg = tasks.rollup(board)
    n = board["nodes"][nid]
    analyzed = _sizes_of(board, nid)
    parts = ["## 대상 업무", "위치: " + " > ".join(tasks.path_titles(board, nid)),
             "id: %s · 상태: %s · 진척: %d%%" % (nid, tasks.STATUS_KO[agg[nid]["status"]], agg[nid]["pct"])]
    if n.get("detail"):
        parts.append("설명: " + n["detail"])
    if n.get("log"):
        parts.append("최근 기록:\n" + "\n".join("- %s %s" % (l["t"][:10], l["text"]) for l in n["log"][-6:]))
    outline = _outline(board, nid, agg)
    parts.append("\n## 지금 하위 노드(들여쓰기 = 하위)\n" + ("\n".join(outline) if outline else "(없음)"))
    used = {}
    if sids:
        per = BUDGET_CHARS // len(sids)
        parts.append("\n## 대화 기록 (오래된 → 최근, 〔새〕 = 지난 분석 뒤 내용)")
        for sid in sids:
            tr = taskconv.transcript(sid, max_chars=per, since_size=analyzed.get(sid, 0))
            if not tr:
                continue
            used[sid] = tr["size"]
            info = tr["info"]
            parts.append("\n### 세션 %s — %s (폴더 %s)" % (sid[:8], info["title"], info["cwd"]))
            if tr["truncated"] and info.get("first"):
                parts.append("[첫 요청] " + info["first"][:600])
            for m in tr["messages"]:
                who = "사용자" if m["role"] == "user" else "Claude"
                parts.append("%s[%s %s] %s" % ("〔새〕" if m["new"] else "", who, (m["t"] or "")[:16], m["text"][:3000]))
    else:
        parts.append("\n(연결된 대화 없음 — 업무 설명만 근거로)")
    parts.append("\n## 할 일\n" + MODE_TEXT[mode])
    return "\n".join(parts), used


GRAPH_OPS = ("status", "log", "add", "update", "edge", "unedge")
PROMPT_OPS = GRAPH_OPS + ("move", "remove")


def validate(board, nid, ops, allow=GRAPH_OPS):
    """op마다 따로 시험 적용해 오류를 표시(앞선 add의 ref는 이어서 쓴다). 흔한 실수는 바로잡는다."""
    ctx = tasks._Ctx(json.loads(json.dumps(board)), "check")
    scope = set([nid] + tasks.descendants(board, nid))
    out = []
    parent_of = {}
    for op in ops:
        if not isinstance(op, dict):
            continue
        op = dict(op)
        why = op.pop("why", "")
        fixed = None
        err = None
        if op.get("op") == "add":
            par = op.get("parent")
            after = op.get("after") or []
            if isinstance(after, str):
                after = op["after"] = [after]
            if par and par in after:   # parent에 앞 단계를 넣는 실수
                op["parent"] = parent_of.get(par, board["nodes"].get(par, {}).get("parent", nid))
                fixed = "parent를 앞 단계로 착각 → 형제로 바로잡음"
            if not op.get("parent"):
                op["parent"] = nid
            if op.get("ref"):
                parent_of[op["ref"]] = op.get("parent")
        if op.get("op") not in allow:
            err = "허용하지 않는 op"
        elif op.get("op") != "add" and op.get("id") and ctx.refs.get(op["id"], op["id"]) not in scope:
            err = "대상 범위 밖 노드: %s" % op["id"]
        elif op.get("op") in ("move", "remove") and ctx.refs.get(op.get("id"), op.get("id")) == nid:
            err = "대상 업무 자신은 옮기거나 지울 수 없음"
        elif op.get("op") == "move" and ctx.refs.get(op.get("parent"), op.get("parent")) not in scope:
            err = "대상 범위 밖으로 옮길 수 없음: %s" % op.get("parent")
        if not err and op.get("op") == "edge":
            a, b = ctx.refs.get(op.get("from"), op.get("from")), ctx.refs.get(op.get("to"), op.get("to"))
            if any(e["from"] == a and e["to"] == b for e in ctx.board["edges"]):
                continue   # after로 이미 생긴 연결
        if not err and op.get("op") == "status" and op.get("id"):
            cur = ctx.board["nodes"].get(ctx.refs.get(op["id"], op["id"]), {}).get("status")
            if cur == tasks.STATUS_ALIAS.get(op.get("status"), op.get("status")) and not op.get("note"):
                continue   # 바뀌는 것 없음
        if not err:
            try:
                tasks._apply_one(ctx, op)
                if op.get("op") == "add":
                    scope.add(ctx.refs.get(op.get("ref") or op.get("id")))
                elif op.get("op") == "remove":
                    scope = set(x for x in scope if x in ctx.board["nodes"])
            except (tasks.OpError, KeyError, TypeError, ValueError, AttributeError) as e:
                err = str(e)
        if not err and _has_hanja(op):
            err = "한자가 섞여 자동 적용에서 뺌"
        out.append({"op": op, "why": why, "error": err, "fixed": fixed})
    return out


# ---------------------------------------------------------------- 작업

def _apply_rec(rec, indexes, src):
    board = tasks.load()
    ops = []
    for i in indexes:
        it = rec["ops"][i]
        op = dict(it["op"])
        if it.get("why") and op.get("op") in ("status", "add") and not op.get("note"):
            op["note"] = it["why"]
        ops.append(op)
    sizes = {s["id"]: s["size"] for s in rec.get("sessions", []) if s.get("size")}
    rec["pre_rev"] = board["rev"]
    res = tasks.apply(ops, src=src, note="%s「%s」 %d건" % (
        {"sync": "Qwen 동기화", "build": "Qwen 그래프 짜기", "prompt": "프롬프트"}.get(rec["kind"], rec["kind"]),
        board["nodes"].get(rec["node"], {}).get("title", rec["node"]), len(ops)), lenient=True) if ops else {"rev": board["rev"], "skipped": []}
    if rec["kind"] != "prompt":   # 프롬프트는 대화를 읽지 않으니 읽은 위치를 건드리지 않는다
        tasks.apply([{"op": "analyzed", "id": rec["node"], "sizes": sizes}], src=src)
    rec["applied"] = sorted(indexes)
    rec["n_applied"] = len(indexes) - len(res.get("skipped") or [])
    rec["applied_rev"] = res["rev"] if ops else None
    rec["skipped"] = res.get("skipped", [])
    return res


def _run_graph(rec, extra_sids=None):
    """sync / build: 변경안을 만들고 설정에 따라 바로 적용하거나 검토 대기로 둔다."""
    board = tasks.load()
    nid = rec["node"]
    if nid not in board["nodes"]:
        raise tasks.OpError("노드가 없어짐: %s" % nid)
    rec["title"] = board["nodes"][nid]["title"]
    sids = gather_sessions(board, nid, extra_sids)
    prompt, used = build_prompt(board, nid, rec["kind"], sids)
    rec["sessions"] = [{"id": s, "size": used.get(s)} for s in sids]
    rec["prompt_chars"] = len(prompt)
    rec["state"] = "running"
    _save(rec)
    _pub({"t": "tasks_job", "job": {k: rec.get(k) for k in SUMMARY_KEYS}})
    data = ask_json(SYSTEM, prompt, rec)
    rec["summary"] = data.get("summary", "")
    rec["ops"] = validate(tasks.load(), nid, data.get("ops") or [])
    rec["n_ops"] = len(rec["ops"])
    good = [i for i, o in enumerate(rec["ops"]) if not o["error"]]
    if tasks.settings().get("auto_apply") or rec.get("force_apply"):
        _apply_rec(rec, good, "qwen:" + rec["kind"])
        rec["state"] = "applied" if good else "nochange"
    else:
        rec["state"] = "ready" if good else "nochange"
        if not good:   # 바꿀 것이 없어도 읽은 위치는 남긴다
            tasks.apply([{"op": "analyzed", "id": nid, "sizes": {s["id"]: s["size"] for s in rec["sessions"] if s.get("size")}}], src="qwen")


def _run_prompt(rec):
    """사용자가 적은 지시대로 그래프를 바꾼다 — 대화 기록은 읽지 않고, 늘 바로 적용(되돌리기 가능)."""
    board = tasks.load()
    nid = rec["node"]
    if nid not in board["nodes"]:
        raise tasks.OpError("노드가 없어짐: %s" % nid)
    rec["title"] = board["nodes"][nid]["title"]
    agg = tasks.rollup(board)
    n = board["nodes"][nid]
    outline = _outline(board, nid, agg, max_depth=6)
    parts = ["## 대상 업무", "위치: " + " > ".join(tasks.path_titles(board, nid)),
             "id: %s · 제목: %s · 상태: %s" % (nid, n["title"], tasks.STATUS_KO[n.get("status") or "todo"])]
    if n.get("detail"):
        parts.append("설명: " + n["detail"])
    parts.append("\n## 지금 하위 노드([id] 제목 (상태) ← 선행 — 설명, 들여쓰기 = 하위)\n" + ("\n".join(outline) if outline else "(없음)"))
    if rec.get("focus") and rec["focus"] in board["nodes"]:
        parts.append("\n(사용자가 화면에서 고른 노드: [%s] %s — 지시에 대상이 없으면 이 노드를 뜻한다)" % (rec["focus"], board["nodes"][rec["focus"]]["title"]))
    parts.append("\n## 사용자 지시\n" + rec["text"])
    prompt = "\n".join(parts)
    rec["prompt_chars"] = len(prompt)
    rec["state"] = "running"
    _save(rec)
    _pub({"t": "tasks_job", "job": {k: rec.get(k) for k in SUMMARY_KEYS}})
    data = ask_json(SYSTEM_PROMPT, prompt, rec)
    rec["summary"] = data.get("summary", "")
    rec["ops"] = validate(tasks.load(), nid, data.get("ops") or [], allow=PROMPT_OPS)
    rec["n_ops"] = len(rec["ops"])
    good = [i for i, o in enumerate(rec["ops"]) if not o["error"]]
    if good:
        _apply_rec(rec, good, "qwen:prompt")
        rec["state"] = "applied"
    else:
        rec["state"] = "nochange"


def _run_place(rec):
    sid = rec["sid"]
    board = tasks.load()
    if tasks.nodes_for_session(board, sid):
        rec["state"] = "skipped"
        rec["summary"] = "이미 연결되어 있음"
        return
    path = taskconv.find(sid)
    if not path:
        raise tasks.OpError("대화 기록이 없음")
    info = taskconv.session_info(path)
    bs = store.session(sid) or {}
    tr = taskconv.transcript(sid, max_chars=16000)
    agg = tasks.rollup(board)
    outline = _outline(board, None, agg, max_depth=2, with_projects=True)
    parts = ["## 업무 지도(id·제목·상태·폴더)", "\n".join(outline) or "(비어 있음)",
             "\n## 새 대화", "제목: %s" % (bs.get("title") or info["title"]), "작업 폴더: %s" % (info.get("cwd") or bs.get("cwd") or ""),
             "[첫 요청] %s" % (info.get("first") or "")[:2000]]
    for m in (tr or {}).get("messages", [])[-12:]:
        parts.append("[%s] %s" % ("사용자" if m["role"] == "user" else "Claude", m["text"][:2500]))
    parts.append("\n## 할 일\n이 대화의 자리를 정하라.")
    rec["state"] = "running"
    _save(rec)
    d = ask_json(SYSTEM_PLACE, "\n".join(parts), rec)
    act = d.get("action")
    rec["decision"] = {k: d.get(k) for k in ("action", "node", "parent", "title", "detail", "why")}
    pl = placements().get(sid) or {}
    place = {"t": tasks.now(), "turns": int(rec.get("turns") or 0), "checks": int(pl.get("checks") or 0) + 1, "action": act}
    cwd = info.get("cwd") or bs.get("cwd") or ""
    if act == "link" and d.get("node") in board["nodes"]:
        tasks.apply([{"op": "link", "id": d["node"], "session": sid}], src="qwen:place",
                    note="새 대화를 「%s」에 연결" % board["nodes"][d["node"]]["title"])
        place["node"] = d["node"]
        rec["node"] = d["node"]
        rec["title"] = board["nodes"][d["node"]]["title"]
        rec["summary"] = "「%s」에 연결 — %s" % (" > ".join(tasks.path_titles(board, d["node"])), d.get("why") or "")
        rec["state"] = "linked"
        _set_placement(sid, place)
        _enqueue(_new_rec("sync", d["node"], sid, "first"), front=True)
    elif act == "new" and (d.get("title") or "").strip():
        parent = d.get("parent") if d.get("parent") in board["nodes"] else None
        res = tasks.apply([{"op": "add", "ref": "new", "parent": parent, "title": d["title"].strip()[:80],
                            "detail": d.get("detail") or "", "status": "doing", "sessions": [sid],
                            "projects": [cwd] if cwd else [], "note": "Bridge 대화에서 자동 등록 — " + (d.get("why") or "")}],
                           src="qwen:place", note="새 업무 「%s」 자동 등록" % d["title"].strip()[:80])
        nid = res["refs"].get("new")
        place["node"] = nid
        rec["node"] = nid
        rec["title"] = d["title"].strip()[:80]
        b2 = tasks.load()
        rec["summary"] = "새 업무 「%s」 등록 — %s" % (" > ".join(tasks.path_titles(b2, nid)), d.get("why") or "")
        rec["state"] = "created"
        _set_placement(sid, place)
        _enqueue(_new_rec("build", nid, sid, "first"), front=True)
    else:
        place["action"] = "ignore"
        rec["summary"] = "업무로 관리하지 않음 — " + (d.get("why") or "")
        rec["state"] = "ignored"
        _set_placement(sid, place)


def _worker():
    while True:
        rec = _q.get()
        t0 = time.time()
        try:
            if rec["kind"] == "place":
                _run_place(rec)
            elif rec["kind"] == "prompt":
                _run_prompt(rec)
            else:
                _run_graph(rec, [rec["sid"]] if rec.get("sid") else None)
        except Exception as e:  # noqa — 화면에 그대로 보여 준다
            rec["state"] = "error"
            rec["error"] = "%s: %s" % (type(e).__name__, e)
            rec["trace"] = traceback.format_exc()[-2000:]
            print("tasksync error", rec["id"], rec["error"], flush=True)
        rec["elapsed"] = round(time.time() - t0, 1)
        _save(rec)
        with _lock:
            for key in (rec.get("busy"), rec.get("node"), "sid:%s" % rec.get("sid")):
                if key and _busy.get(key) == rec["id"]:
                    _busy.pop(key, None)
            if rec.get("node") and rec["kind"] in ("sync", "build"):
                _last[rec["node"]] = time.time()
        _pub({"t": "tasks_job", "job": {k: rec.get(k) for k in SUMMARY_KEYS}})
        _pub({"t": "tasks", "rev": tasks.load()["rev"]})


def _enqueue(rec, front=False):
    key = rec.get("busy") or (rec.get("node") if rec["kind"] != "place" else "sid:" + rec["sid"])
    with _lock:
        if key and key in _busy:
            return get(_busy[key]) or rec
        if key:
            _busy[key] = rec["id"]
    _save(rec)
    if front:
        with _q.mutex:
            _q.queue.appendleft(rec)
            _q.unfinished_tasks += 1
            _q.not_empty.notify()
    else:
        _q.put(rec)
    _pub({"t": "tasks_job", "job": {k: rec.get(k) for k in SUMMARY_KEYS}})
    return rec


def _scheduler():
    while True:
        time.sleep(3)
        if llmroute.available("tasks")[2]:
            continue                 # 업무 지도에 정한 로컬 모델이 꺼져 있는 동안은 미뤄 둔다 — 켜지면 그때 돈다
        now = time.time()
        due = []
        with _lock:
            for nid, t in list(_pending.items()):
                if t <= now:
                    due.append(nid)
                    _pending.pop(nid, None)
        for nid, sid in due:
            if nid in tasks.load()["nodes"]:
                _enqueue(_new_rec("sync", nid, sid, "turn"))


def _take_requests():
    """tb sync 가 남긴 요청 파일(tasks/requests/*.json)을 작업 줄에 넣는다."""
    d = os.path.join(tasks.STATE_DIR, "requests")
    if not os.path.isdir(d):
        return
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        try:
            with open(p, encoding="utf-8") as fh:
                r = json.load(fh)
            os.remove(p)
            run(r.get("node") or "", r.get("kind") or "sync", force_apply=True)
        except Exception as e:  # noqa
            print("tasks request error", f, e, flush=True)
            try:
                os.remove(p)
            except OSError:
                pass


def _watcher():
    """tb·다른 프로세스가 바꾼 것도 화면에 알린다."""
    last = None
    while True:
        time.sleep(2)
        _take_requests()
        try:
            m = tasks.board_mtime()
            if m != last:
                if last is not None:
                    _pub({"t": "tasks", "rev": tasks.load()["rev"]})
                last = m
        except Exception:
            pass


def start():
    global _started
    if _started:
        return
    _started = True
    os.makedirs(JOB_DIR, exist_ok=True)
    taskconv.set_cache_file(os.path.join(tasks.STATE_DIR, "sessions_cache.json"))
    for fn in (_worker, _scheduler, _watcher):
        threading.Thread(target=fn, daemon=True).start()

    def saver():
        while True:
            time.sleep(120)
            try:
                taskconv.save_cache()
            except Exception:
                pass
    threading.Thread(target=saver, daemon=True).start()


# ---------------------------------------------------------------- 바깥에서 부르는 것

def on_turn(sid, turns):
    """runner가 Bridge 세션의 턴이 끝날 때마다 부른다 — 빨리 돌아와야 한다."""
    if llmroute.choice("tasks") == "off":
        return                       # 업무 지도에 쓸 모델을 정하지 않았으면 자동 연결·동기화는 쉰다
    if not store.settings().get("auto_refresh", True):
        return                       # 자동 갱신 전체 끔(설정) — 업무 지도에서 손으로 동기화한다
    try:
        board = tasks.load()
        st = tasks.settings(board)
        nids = tasks.nodes_for_session(board, sid)
        if nids:
            if not st.get("auto_sync"):
                return
            now = time.time()
            with _lock:
                for nid in nids:
                    key = (nid, sid)
                    if any(k[0] == nid for k in _pending):
                        continue
                    _pending[key] = max(now + DEBOUNCE, _last.get(nid, 0) + int(st.get("min_interval") or 180))
            return
        if not st.get("auto_place"):
            return
        pl = placements().get(sid)
        if pl and pl.get("action") != "ignore":
            return   # 자리를 정했는데 사람이 연결을 끊었다 — 다시 붙이지 않는다
        if pl and not (turns >= int(pl.get("turns") or 0) + 3 and int(pl.get("checks") or 0) < 3):
            return   # 무시로 판단했으면 3턴 더 지나 다시 본다(최대 3번)
        rec = _new_rec("place", None, sid, "first" if not pl else "recheck")
        rec["turns"] = turns
        _enqueue(rec)
    except Exception:
        traceback.print_exc()


def run(nid, kind="sync", force_apply=False):
    if nid not in tasks.load()["nodes"]:
        raise tasks.OpError("없는 노드: %s" % nid)
    if kind not in ("sync", "build"):
        raise tasks.OpError("kind는 sync/build")
    rec = _new_rec(kind, nid, None, "manual")
    if force_apply:
        rec["force_apply"] = True
    return _enqueue(rec)


def prompt(nid, text, focus=None):
    """업무 지도 화면의 프롬프트 칸 — 지시대로 그래프를 바꾼다(작업 줄 맨 앞, 바로 적용)."""
    text = (text or "").strip()
    if nid not in tasks.load()["nodes"]:
        raise tasks.OpError("없는 노드: %s" % nid)
    if not text:
        raise tasks.OpError("지시를 적어 주세요")
    if len(text) > 8000:
        raise tasks.OpError("지시가 너무 깁니다(8000자 이하)")
    rec = _new_rec("prompt", nid, None, "manual")
    rec["text"] = text
    rec["focus"] = focus or None
    rec["busy"] = "prompt:" + nid
    rec["force_apply"] = True
    got = _enqueue(rec, front=True)
    if got["id"] != rec["id"]:
        raise tasks.OpError("앞선 프롬프트를 처리하는 중입니다 — 끝난 뒤 다시 보내 주세요")
    return got


def place(sid):
    pl = placements()
    pl.pop(sid, None)
    rec = _new_rec("place", None, sid, "manual")
    return _enqueue(rec)


def apply_selected(jid, indexes):
    rec = get(jid)
    if not rec or rec.get("state") != "ready":
        raise tasks.OpError("적용할 수 없는 변경안")
    res = _apply_rec(rec, [int(i) for i in indexes], "web:변경안")
    rec["state"] = "applied"
    _save(rec)
    return res


def dismiss(jid):
    rec = get(jid)
    if not rec:
        raise tasks.OpError("없는 작업")
    if rec.get("state") == "ready":
        sizes = {s["id"]: s["size"] for s in rec.get("sessions", []) if s.get("size")}
        tasks.apply([{"op": "analyzed", "id": rec["node"], "sizes": sizes}], src="web")
    rec["state"] = "dismissed"
    _save(rec)
    return rec


def revert(jid):
    """자동 적용을 되돌린다 — 그 뒤에 다른 변경이 없을 때만."""
    rec = get(jid)
    if not rec or rec.get("state") != "applied" or not rec.get("applied_rev"):
        raise tasks.OpError("되돌릴 수 있는 적용이 아님")
    board = tasks.load()
    if board["rev"] != rec["applied_rev"]:
        raise tasks.OpError("그 뒤에 다른 변경(판 %d → %d)이 있어 이 작업만 되돌릴 수 없습니다 — 기록에서 되돌리기를 쓰세요"
                            % (rec["applied_rev"], board["rev"]))
    res = tasks.undo(src="web:되돌리기")
    rec["state"] = "reverted"
    _save(rec)
    return res


def queue_state():
    with _lock:
        return {"pending": [{"node": k[0], "sid": k[1], "due": round(v - time.time())} for k, v in _pending.items()],
                "busy": dict(_busy), "queued": _q.qsize()}
