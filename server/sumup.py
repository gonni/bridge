"""대화 흐름 요약(gpu2 Qwen4) — 한 세션의 질의·응답 흐름, 결정, 규칙, 남은 일을 뽑는다.

  · 대화 기록(jsonl) 전체에서 사람 글·Claude 글만 꺼내 「턴」(사용자 질의 + 그 뒤 응답)으로 묶는다.
  · 턴을 약 CHUNK_CHARS 글자씩 묶음으로 나눠 묶음마다 Qwen에 요약을 받고(묶음 글의 지문으로 저장 → 다시 요약할 때
    바뀌지 않은 묶음은 건너뜀, 대화가 길어지면 마지막 묶음만 새로), 끝으로 묶음 결과를 합쳐 전체 요약을 만든다.
  · 결과: ~/bridge-data/summaries/<sid>.json, 진행은 사건 {"t": "sumup", sid, state, done, total}.
  · 새 세션으로 맥락을 넘길 때(화면 「맥락 이어 새 세션」) 이 결과를 쓴다.
"""
import datetime
import hashlib
import json
import os
import re
import threading
import time
import traceback

from . import config, kofix, taskconv, tasksync

DIR = os.path.join(config.DATA, "summaries")
CHUNK_CHARS = 60000
Q_MAX, A_HEAD, A_TAIL = 3000, 600, 2400
PUBLISH = None            # app.main이 HUB.publish를 넣어 준다
_running = {}             # sid → 진행 상태
_lock = threading.Lock()

BRIDGE_TAGS = re.compile(r"<bridge-(readonly|readonly-off|rewind)>.*?</bridge-\1>\n?", re.S)

SYSTEM_CHUNK = """너는 개발 대화 기록을 정리하는 비서다. 사용자와 AI 코딩 도우미(Claude 또는 Qwen)의 대화 일부를 받는다.
턴마다 「사용자가 무엇을 요청·질문했는지」와 「도우미가 무엇을 했고 결과가 어땠는지」를 짧게 적는다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"turns": [{"n": 턴번호, "q": "사용자 요청·질문 한 문장", "a": "한 일과 결과 한두 문장(성공·실패·남은 문제 포함)"}],
 "decisions": ["이 구간에서 확정된 결정·설계 선택(무엇을 왜)"],
 "rules": ["사용자가 정한 규칙·선호·금지 사항(앞으로도 지켜야 할 것)"],
 "open": ["이 구간 끝 기준으로 아직 안 끝난 일·사용자 확인 대기"],
 "files": ["중요하게 다룬 파일·경로·주소"]}
- turns는 받은 턴을 하나도 빠뜨리지 않고 번호 그대로 모두 적는다.
- 추측하지 않는다. 기록에 있는 것만.
- 규칙은 사용자가 직접 말한 것을 우선한다(예: 「한국어로 답할 것」, 「gpu2 작업은 작업 줄로」)."""

SYSTEM_MERGE = """너는 개발 대화 기록을 정리하는 비서다. 한 대화 세션을 구간별로 정리한 메모를 받는다.
이것을 합쳐 세션 전체 요약을 만든다. 뒤 구간이 앞 구간을 뒤집으면 뒤 구간을 따른다(이미 끝난 일은 남은 일에서 뺀다).

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"title": "세션 전체를 나타내는 짧은 제목",
 "overview": "세션 전체 흐름 요약 3~6문장(무엇을 하려 했고, 어떻게 진행됐고, 지금 어디까지 왔는지)",
 "decisions": ["확정된 결정·설계 선택 — 중복 없이, 중요한 순"],
 "rules": ["앞으로도 지켜야 할 규칙·선호·금지 사항 — 중복 없이"],
 "open": ["아직 남은 일·사용자 결정 대기 — 마지막 상태 기준"],
 "files": ["중요 파일·경로 — 중복 없이 최대 15개"]}"""


def _pub(ev):
    if PUBLISH:
        try:
            PUBLISH(ev)
        except Exception:
            pass


def _path(sid):
    return os.path.join(DIR, sid + ".json")


def load(sid):
    try:
        with open(_path(sid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _save(sid, data):
    os.makedirs(DIR, exist_ok=True)
    tmp = _path(sid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(sid))


def _local(ts):
    """기록의 시각(UTC, …Z) → 이 Mac 시각 「YYYY-MM-DD HH:MM」"""
    try:
        return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, AttributeError):
        return (ts or "")[:16].replace("T", " ")


def _clean_hanja(data):
    """요약 글에 남은 한자·간체자를 한국어 정제(server/kofix.py)로 바꾼다 — 한 번에 모아서."""
    strs = [data["title"], data["overview"]] + data["decisions"] + data["rules"] + data["open"] + \
        [f["q"] for f in data["flow"]] + [f["a"] for f in data["flow"]]
    joined = "\n".join(strs)
    if not kofix.count(joined):
        return 0
    mp = kofix.fix(joined).get("mapping") or {}
    if not mp:
        return 0
    fx = lambda x: kofix._replace(x, mp)
    data["title"], data["overview"] = fx(data["title"]), fx(data["overview"])
    for k in ("decisions", "rules", "open"):
        data[k] = [fx(x) for x in data[k]]
    for f in data["flow"]:
        f["q"], f["a"] = fx(f["q"]), fx(f["a"])
    return len(mp)


def clean_user(t):
    """사람 글에서 Bridge가 붙인 꼬리표를 떼어 낸다. Bridge가 자동으로 보낸 글(심층 검토 요청)이면 None."""
    t = BRIDGE_TAGS.sub("", t)
    if t.lstrip().startswith(("<bridge-review>", "<bridge-autopick")):     # 뒤는 페르소나가 대신 고른 답 — 사람이 쓴 글이 아니다
        return None
    t = re.sub(r"\n*<bridge-drafts>.*?</bridge-drafts>\s*$", "", t, flags=re.S)
    t = re.sub(r"\n*<bridge-session-refs>.*?</bridge-session-refs>", "", t, flags=re.S)   # 다른 대화 참조 자료(server/sessref.py)
    t = re.sub(r"<bridge-handoff[^>]*>.*?</bridge-handoff>", "[이전 대화에서 넘겨받은 맥락]", t, flags=re.S)
    return t.strip()


def turns_of(sid):
    """대화 기록 전체 → [{n, t, q, a}] (사람 글 하나 = 턴 하나, 그 뒤 도우미 글은 a로 모음)"""
    path = taskconv.find(sid)
    if not path:
        return None, 0
    turns = []
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        for raw in f:
            if not raw.strip():
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            if d.get("isCompactSummary"):
                continue
            t = taskconv._user_text(d)
            if t is not None:
                t = clean_user(t)
                if t is None:
                    continue
                turns.append({"n": len(turns) + 1, "t": _local(d.get("timestamp")), "q": t, "a": []})
                continue
            a = taskconv._assistant_text(d)
            if a and turns:
                turns[-1]["a"].append(a)
    for tr in turns:
        a = "\n".join(tr["a"]).strip()
        if len(a) > A_HEAD + A_TAIL + 20:
            a = a[:A_HEAD] + "\n…(가운데 줄임)…\n" + a[-A_TAIL:]
        tr["a"] = a
        if len(tr["q"]) > Q_MAX:
            tr["q"] = tr["q"][:Q_MAX] + "…(줄임)"
    return turns, size


def _chunks(turns):
    out, cur, n = [], [], 0
    for tr in turns:
        txt = "\n### 턴 %d (%s)\n[사용자]\n%s\n[도우미]\n%s\n" % (tr["n"], tr["t"], tr["q"], tr["a"] or "(글 답 없음 — 도구만 썼거나 끊김)")
        if cur and n + len(txt) > CHUNK_CHARS:
            out.append(cur)
            cur, n = [], 0
        cur.append((tr["n"], txt))
        n += len(txt)
    if cur:
        out.append(cur)
    return out


def state(sid):
    with _lock:
        run = dict(_running.get(sid) or {})
    return {"running": run or None, "result": load(sid)}


def start(sid, title=""):
    with _lock:
        if sid in _running:
            return dict(_running[sid])
        _running[sid] = {"state": "running", "done": 0, "total": 0, "t0": time.time()}
    threading.Thread(target=_run, args=(sid, title), daemon=True).start()
    return dict(_running[sid])


def _progress(sid, **kw):
    with _lock:
        _running.setdefault(sid, {}).update(kw)
        ev = dict(_running[sid])
    ev.pop("t0", None)
    _pub({"t": "sumup", "sid": sid, **ev})


def _run(sid, title):
    t0 = time.time()
    try:
        turns, size = turns_of(sid)
        if not turns:
            raise RuntimeError("요약할 대화가 없습니다")
        chunks = _chunks(turns)
        old = load(sid) or {}
        cache = old.get("chunks") or {}
        _progress(sid, total=len(chunks) + 1, done=0, note="대화 %d턴을 %d묶음으로" % (len(turns), len(chunks)))
        results, new_cache, usage = [], {}, {"prompt": 0, "completion": 0}
        for i, ch in enumerate(chunks):
            body = "".join(t for _, t in ch)
            key = hashlib.sha1(body.encode()).hexdigest()[:16]
            r = cache.get(key)
            if not r:
                rec = {}
                r = tasksync.ask_json(SYSTEM_CHUNK, "## 대화 기록(턴 %d~%d)\n%s\n\n## 할 일\n위 턴들을 정리하라." % (ch[0][0], ch[-1][0], body), rec, feature="sumup")
                u = rec.get("usage") or {}
                usage["prompt"] += u.get("prompt_tokens") or 0
                usage["completion"] += u.get("completion_tokens") or 0
                got = {int(x.get("n") or 0) for x in r.get("turns") or [] if isinstance(x, dict)}
                for n, _ in ch:   # 빠진 턴은 원문 첫머리로 채운다
                    if n not in got:
                        tr = turns[n - 1]
                        r.setdefault("turns", []).append({"n": n, "q": tr["q"][:200], "a": (tr["a"] or "")[:200], "raw": True})
            new_cache[key] = r
            results.append(r)
            _progress(sid, done=i + 1)
        flow = []
        for r in results:
            for x in r.get("turns") or []:
                if isinstance(x, dict) and x.get("n"):
                    n = int(x["n"])
                    if 1 <= n <= len(turns):
                        flow.append({"n": n, "t": turns[n - 1]["t"], "q": str(x.get("q") or ""), "a": str(x.get("a") or "")})
        flow = sorted({f["n"]: f for f in flow}.values(), key=lambda f: f["n"])
        notes = []
        for i, r in enumerate(results):
            notes.append("## 구간 %d" % (i + 1))
            for k, label in (("decisions", "결정"), ("rules", "규칙"), ("open", "남은 일"), ("files", "파일")):
                for v in r.get(k) or []:
                    notes.append("- [%s] %s" % (label, v))
        brief = "\n".join("%d. %s → %s" % (f["n"], f["q"], f["a"]) for f in flow)
        rec = {}
        m = tasksync.ask_json(SYSTEM_MERGE, "## 세션 이름\n%s\n\n## 턴 흐름\n%s\n\n## 구간별 메모\n%s\n\n## 할 일\n세션 전체 요약을 만들어라." % (title or "(없음)", brief, "\n".join(notes)), rec, feature="sumup")
        u = rec.get("usage") or {}
        usage["prompt"] += u.get("prompt_tokens") or 0
        usage["completion"] += u.get("completion_tokens") or 0
        lst = lambda k: [str(x) for x in (m.get(k) or []) if str(x).strip()]
        data = {"sid": sid, "t": time.strftime("%Y-%m-%dT%H:%M:%S"), "ts": time.time(), "size": size, "n_turns": len(turns),
                "title": str(m.get("title") or ""), "overview": str(m.get("overview") or ""),
                "decisions": lst("decisions"), "rules": lst("rules"), "open": lst("open"), "files": lst("files")[:15],
                "flow": flow, "model": tasksync.llm_model("sumup"), "elapsed": round(time.time() - t0, 1), "usage": usage,
                "reused": sum(1 for k in new_cache if k in cache), "chunks": new_cache}
        try:
            data["kofix"] = _clean_hanja(data)
        except Exception:   # 정제 실패는 요약을 막지 않는다
            traceback.print_exc()
        _save(sid, data)
        with _lock:
            _running.pop(sid, None)
        _pub({"t": "sumup", "sid": sid, "state": "done"})
    except Exception as e:  # noqa — 화면에 그대로
        traceback.print_exc()
        with _lock:
            _running.pop(sid, None)
        _pub({"t": "sumup", "sid": sid, "state": "error", "error": "%s: %s" % (type(e).__name__, e)})


def public(data):
    """화면에 보낼 것(묶음 저장분은 뺀다)"""
    if not data:
        return None
    return {k: v for k, v in data.items() if k != "chunks"}
