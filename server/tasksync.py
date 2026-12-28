"""업무 지도 자동화 — gpu2 Qwen4가 대화를 읽고 업무 그래프를 맞춘다.

흐름(자동인 것의 설정은 board.json settings, 화면 「업무 지도」 머리줄에서 켜고 끔):
  현행화(flow)           사용자가 고른 대화를 읽고 업무 그래프와 진행 상태를 지금에 맞춤 — 뒤로는 새로 오간 글만 이어서(server/taskflow.py)
  자동 배치(auto_place)  Bridge 새 대화의 첫 턴이 끝나면: 기존 노드에 연결 / 새 업무 등록 + 그래프 짜기 / 일회성이면 무시
  턴 끝 동기화(auto_sync) 노드에 연결된 대화의 턴이 끝나면: 새로 오간 글만 읽어 상태·기록·새로 드러난 단계 반영(같은 노드는 min_interval초에 한 번)
                         현행화한 업무는 1분마다 새 글이 있는지도 본다(터미널 대화·실패했던 동기화·서버 재시작 뒤)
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
DEBOUNCE = 45            # 턴이 끝나고 이만큼 조용하면 동기화(연달아 오는 턴을 한 번에)
SWEEP = 60               # 현행화한 업무에 새 글이 있는지 보는 간격
HANJA = re.compile(r"[㐀-䶿一-鿿豈-﫿]")

PUBLISH = None           # app.main이 HUB.publish를 넣어 준다
_q = queue.Queue()
_pending = {}            # 노드 → 동기화 예정 시각
_last = {}               # 노드 → 마지막 동기화 시각
_busy = {}               # 노드 → 줄에 있거나 도는 작업 id
_held = []               # 모델이 켜지기를 기다리는 작업
_live = {}               # 작업 id → 줄에 있거나 도는 작업의 요약(화면을 새로 열어도 진행이 보이게)
_lock = threading.Lock()
_started = False

LANG_RULE = """**언어 규칙(반드시):** 모든 글은 한국어로만 쓴다. 한자(漢字)·간체자·일본어 표기를 절대 쓰지 않는다. 영어 단어도 섞지 않는다.
중국어 표현이 떠오르면 순한국어로 바꾼다(예: 외곽, 능력, 각 단계, 추론, 동일, 자유). 코드·파일 이름·고유 명칭은 원문 그대로."""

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


def ask_json(system, prompt, rec, feature="tasks", max_tokens=6000):
    """JSON 답을 받는다. 한자가 섞이면 한 번 더 묻는다."""
    rec["model"] = llm_model(feature)
    raw, usage = call_llm(system, prompt, max_tokens=max_tokens, feature=feature)
    data = json.loads(raw)
    if _has_hanja(data):
        rec["retried"] = "한자 섞임 → 다시 요청"
        raw, usage = call_llm(system + "\n\n주의: 직전 답에 한자가 섞였다. 한글만 쓴다.", prompt, temperature=0.2, max_tokens=max_tokens, feature=feature)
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
                "n_applied", "n_ops", "decision", "title", "text", "progress", "counts", "changed", "t0")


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


GRAPH_OPS = ("status", "log", "add", "update", "edge", "unedge")
PROMPT_OPS = GRAPH_OPS + ("move", "remove")


def _as_siblings(ctx, parent, after):
    """앞 단계 가운데 parent 아래의 형제가 아닌 것은 그 가지에서 형제인 상위로 올리고, 없으면 뺀다."""
    nodes, parent, out = ctx.board["nodes"], ctx.refs.get(parent, parent), []
    for a in tasks._list(after):
        cur = ctx.refs.get(a, a)
        while cur in nodes and nodes[cur].get("parent") != parent:
            cur = nodes[cur].get("parent")
        if cur in nodes:
            keep = a if cur == ctx.refs.get(a, a) else cur
            if keep not in out:
                out.append(keep)
    return out


def validate(board, nid, ops, allow=GRAPH_OPS, guard=None):
    """op마다 따로 시험 적용해 오류를 표시(앞선 add의 ref는 이어서 쓴다). 흔한 실수는 바로잡는다.
    guard(op) → 까닭 글이면 그 op는 뺀다."""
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
            keep = _as_siblings(ctx, op["parent"], op.get("after"))
            if keep != tasks._list(op.get("after")):   # 다른 가지의 단계를 앞 단계로 적는 실수 — 노드까지 버리지 않고 연결만 고친다
                op["after"] = keep
                fixed = fixed or "앞 단계를 같은 상위의 것으로 바로잡음"
        elif op.get("op") == "edge":
            a, b = ctx.refs.get(op.get("from"), op.get("from")), ctx.refs.get(op.get("to"), op.get("to"))
            if a in ctx.board["nodes"] and b in ctx.board["nodes"]:
                up = _as_siblings(ctx, ctx.board["nodes"][b].get("parent"), [a])
                if up and up[0] != op.get("from") and up[0] not in (a, b):
                    op["from"] = up[0]
                    fixed = "앞 단계를 같은 상위의 것으로 바로잡음"
        if op.get("op") not in allow:
            err = "허용하지 않는 op"
        elif op.get("op") != "add" and op.get("id") and ctx.refs.get(op["id"], op["id"]) not in scope:
            err = "대상 범위 밖 노드: %s" % op["id"]
        elif op.get("op") in ("move", "remove") and ctx.refs.get(op.get("id"), op.get("id")) == nid:
            err = "대상 업무 자신은 옮기거나 지울 수 없음"
        elif op.get("op") == "move" and ctx.refs.get(op.get("parent"), op.get("parent")) not in scope:
            err = "대상 범위 밖으로 옮길 수 없음: %s" % op.get("parent")
        if not err and guard:
            err = guard(op)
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

def _announce(rec):
    """작업의 지금 모습을 화면에 알린다(줄에 있거나 도는 동안은 기억해 둔다)."""
    job = {k: rec.get(k) for k in SUMMARY_KEYS}
    with _lock:
        if rec["state"] in ("queued", "running"):
            _live[rec["id"]] = job
        else:
            _live.pop(rec["id"], None)
    _pub({"t": "tasks_job", "job": job})


def _apply_rec(rec, indexes, src):
    board = tasks.load()
    ops = []
    for i in indexes:
        it = rec["ops"][i]
        op = dict(it["op"])
        if it.get("why") and (op.get("op") in ("status", "add") or op.get("op") == "update" and op.get("status")) and not op.get("note"):
            op["note"] = it["why"]
        ops.append(op)
    from . import taskread
    sizes = {s["id"]: s["size"] for s in rec.get("sessions", []) if s.get("size")}
    rec["pre_rev"] = board["rev"]
    res = tasks.apply(ops, src=src, note="%s「%s」 %d건" % (
        {"flow": "현행화", "sync": "Qwen 동기화", "build": "Qwen 그래프 짜기", "prompt": "프롬프트"}.get(rec["kind"], rec["kind"]),
        board["nodes"].get(rec["node"], {}).get("title", rec["node"]), len(ops)), lenient=True) if ops else {"rev": board["rev"], "skipped": []}
    if rec["kind"] != "prompt":   # 프롬프트는 대화를 읽지 않으니 읽은 위치를 건드리지 않는다
        taskread.mark(rec["node"], sizes, src)
    rec["applied"] = sorted(indexes)
    rec["n_applied"] = len(indexes) - len(res.get("skipped") or [])
    rec["applied_rev"] = res["rev"] if ops else None
    rec["skipped"] = res.get("skipped", [])
    rec["counts"] = {}
    for op in ops:
        rec["counts"][op.get("op")] = rec["counts"].get(op.get("op"), 0) + 1
    rec["changed"] = (res.get("changed") or [])[:300]      # 화면이 바뀐 노드를 짚어 준다
    return res


def _run_graph(rec, extra_sids=None):
    """flow / sync / build: 대화를 읽어 변경안을 만들고(server/taskflow.py) 설정에 따라 바로 적용하거나 검토 대기로 둔다."""
    from . import taskflow
    rec["state"] = "running"
    rec["t0"] = time.time()
    _save(rec)

    def progress(done, total, what):
        rec["progress"] = {"done": done, "total": total, "what": what}
        _announce(rec)
    _announce(rec)
    asked = taskflow.run(rec, extra_sids, progress)
    rec["n_ops"] = len(rec["ops"])
    good = [i for i, o in enumerate(rec["ops"]) if not o["error"]]
    if good and not (tasks.settings().get("auto_apply") or rec.get("force_apply")):
        rec["state"] = "ready"
        return
    if asked or rec["sessions"]:
        _apply_rec(rec, good, "qwen:" + rec["kind"])     # 바꿀 것이 없어도 읽은 위치는 남긴다
    rec["state"] = "applied" if good else "nochange"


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
    _announce(rec)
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


def _hold(rec, e):
    """모델이 꺼져 있어(gpu2가 다른 일을 하는 동안 등) 못 한 대화 읽기는 실패로 끝내지 않고, 켜지면 이어서 한다."""
    if rec["kind"] not in ("flow", "sync", "build") or not isinstance(e, OSError):
        return False
    llmstate.up_now()                                # 방금 꺼졌으면 상태가 아직 「켜짐」일 수 있다
    if not llmroute.available("tasks")[2]:
        if rec.get("tries") or not llmstate.conn_error(e):
            return False
        rec["tries"] = 1                             # 잠깐 끊긴 것 — 한 번만 더
    rec["state"], rec["progress"], rec["t0"] = "queued", {"done": 0, "total": 1, "what": "wait"}, None
    _save(rec)
    with _lock:
        _held.append(rec)
    _announce(rec)
    return True


def _release():
    """기다리던 작업을 다시 줄에(모델이 켜졌을 때)."""
    with _lock:
        recs, _held[:] = list(_held), []
    for rec in recs:
        rec["progress"] = None
        _announce(rec)
        _q.put(rec)


def cancel(jid):
    """모델을 기다리는 작업을 그만둔다."""
    with _lock:
        rec = next((r for r in _held if r["id"] == jid), None)
        if not rec:
            raise tasks.OpError("기다리는 작업이 아닙니다")
        _held.remove(rec)
        for key in [k for k, v in _busy.items() if v == jid]:
            _busy.pop(key)
    rec["state"] = "dismissed"
    _save(rec)
    _announce(rec)
    return rec


def _resume():
    """서버가 다시 뜨면 끝내지 못한 현행화를 이어서 한다(정리해 둔 대화는 다시 읽지 않는다)."""
    names = sorted((f for f in os.listdir(JOB_DIR) if f.endswith(".json")), reverse=True)[:60] if os.path.isdir(JOB_DIR) else []
    day = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 86400))
    for f in reversed(names):
        rec = get(f[:-5])
        if rec and rec.get("kind") == "flow" and rec.get("state") in ("queued", "running") and rec.get("created", "") > day and rec.get("node") in tasks.load()["nodes"]:
            rec.update(state="queued", progress=None, t0=None)
            _enqueue(rec)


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
            if _hold(rec, e):
                continue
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
            if rec.get("node") and rec["kind"] in ("sync", "build", "flow"):
                _last[rec["node"]] = time.time()
        _announce(rec)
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
    _announce(rec)
    return rec


def _sweep():
    """현행화한 업무에 새로 오간 글이 있으면 이어서 반영한다 — 턴 끝 알림이 없는 대화(터미널·데스크톱), 실패했던 동기화,
    서버가 다시 떠서 잊은 예약까지. 한 번에 하나만 줄에 넣는다."""
    from . import taskflow, taskread
    board = tasks.load()
    st = tasks.settings(board)
    if not st.get("auto_sync") or not store.settings().get("auto_refresh", True) or not llmroute.available("tasks")[0]:
        return
    now = time.time()
    with _lock:
        waiting = set(_busy) | {k[0] for k in _pending}
    for nid, n in board["nodes"].items():
        if not n.get("flow") or nid in waiting or "flow:" + nid in waiting or n.get("status") in ("done", "drop"):
            continue
        if now - _last.get(nid, 0) < int(st.get("min_interval") or 180):
            continue
        got, pos = taskflow.pick_sessions(board, nid, "sync")
        last = [taskread.new_since(taskread.index(p), pos.get(sid, 0))["last"] for sid, p in got]
        if last and now - max(last) >= taskflow.QUIET:
            _enqueue(_new_rec("sync", nid, None, "follow"))
            return


def _scheduler():
    swept = time.time()
    while True:
        time.sleep(3)
        if time.time() - swept >= SWEEP:
            swept = time.time()
            try:
                _sweep()
            except Exception:  # noqa — 다음 번에 다시 본다
                traceback.print_exc()
        if llmroute.available("tasks")[2]:
            continue                 # 업무 지도에 정한 로컬 모델이 꺼져 있는 동안은 미뤄 둔다 — 켜지면 그때 돈다
        if _held:
            _release()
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
    from . import taskread
    _resume()
    for fn in (_worker, _scheduler, _watcher, taskread.warm):
        threading.Thread(target=fn, daemon=True).start()

    def saver():
        while True:
            time.sleep(120)
            try:
                taskconv.save_cache()
                taskread.save_index()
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


def flow(nid=None, title=None, cwd=None, sessions=None, skip=None, fresh=False):
    """현행화 — 고른 대화를 업무에 연결하고, 읽어서 그래프와 진행 상태를 맞춘다. nid가 없으면 새 업무(title)를 만든다.
    sessions = 읽을 대화(None이면 연결된 대화 중 새로 오간 글이 있는 것), skip = 이 업무가 따라 읽지 않을 대화."""
    from . import taskread
    board = tasks.load()
    if nid and nid not in board["nodes"]:
        raise tasks.OpError("없는 노드: %s" % nid)
    if sessions is not None:
        sessions = [s for s in dict.fromkeys(sessions) if taskconv.find(s)]
        if not sessions:
            raise tasks.OpError("읽을 대화를 하나 이상 고르세요")
        if len(sessions) > 40:
            raise tasks.OpError("한 번에 40개까지 읽을 수 있습니다")
    ok, why, paused = llmroute.available("tasks")
    if not ok and not paused:
        raise tasks.OpError(why)
    with _lock:
        if nid and "flow:" + nid in _busy:
            raise tasks.OpError("이 업무는 이미 현행화하는 중입니다")
    ops = []
    if not nid:
        if not (title or "").strip():
            raise tasks.OpError("업무 이름을 적어 주세요")
        ops.append({"op": "add", "ref": "new", "title": title.strip()[:80], "status": "doing"})
    ref = nid or "new"
    if sessions is not None:
        have = set(taskread.linked(board, nid)) if nid else set()
        add = [s for s in sessions if s not in have]
        if add:
            ops.append({"op": "link", "id": ref, "session": add})
        off = [s for s in skip or [] if nid and s in (board["nodes"][nid].get("sessions") or [])]
        if off:                      # 이 업무에 바로 연결돼 있던 대화를 골라내지 않았다 → 더는 따라 읽지 않는다
            ops.append({"op": "unlink", "id": ref, "session": off})
        old = ((board["nodes"][nid].get("flow") or {}).get("skip") or []) if nid else []     # 창에 안 보인 대화까지 되살아나지 않게 이어 간다
        ops.append({"op": "flow", "id": ref, "skip": [s for s in dict.fromkeys((skip or []) + old) if s not in sessions][:200]})
    elif nid and not board["nodes"][nid].get("flow"):
        ops.append({"op": "flow", "id": nid})
    if cwd and (not nid or cwd not in (board["nodes"][nid].get("projects") or [])):
        ops.append({"op": "link", "id": ref, "project": cwd})
    if ops:
        res = tasks.apply(ops, src="web", note="현행화할 대화 고름 — %s" % (board["nodes"][nid]["title"] if nid else title.strip()[:80]))
        nid = nid or res["refs"]["new"]
    rec = _new_rec("flow", nid, None, "manual")
    rec["title"] = tasks.load()["nodes"][nid]["title"]
    rec["busy"] = "flow:" + nid
    rec["fresh"] = bool(fresh)
    if sessions is not None:
        rec["pick"] = sessions
    return _enqueue(rec, front=sessions is not None)


def flow_all():
    """새로 오간 대화가 있는 맨 위 업무를 모두 현행화한다(새 글만)."""
    from . import taskflow
    board = tasks.load()
    out = []
    for n in tasks.children(board, None):
        with _lock:
            busy = "flow:" + n["id"] in _busy
        if not busy and taskflow.pick_sessions(board, n["id"], "flow")[0]:
            out.append(flow(n["id"])["id"])
    return out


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
        from . import taskread
        taskread.mark(rec["node"], {s["id"]: s["size"] for s in rec.get("sessions", []) if s.get("size")}, "web")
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
                "busy": dict(_busy), "queued": _q.qsize(), "jobs": sorted(_live.values(), key=lambda j: j["id"])}
