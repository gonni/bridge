"""곁 대화(btw) — 본 작업을 멈추지 않고 지금까지의 대화를 보고 짧게 답하는 옆 질문.

Claude Code 대화형의 /btw는 stream-json 모드에 없어서 Bridge가 따로 만든다:
  claude -p --resume <세션> --fork-session --no-session-persistence
  → 본 대화 기록을 복사해 새 프로세스로 답만 받고, 아무것도 저장하지 않는다(본 세션·기록 그대로).
본 턴이 돌고 있어도 된다(12-07 시험: 도구 실행 도중 갈래를 떠도 본 작업은 그대로 끝남).
도구는 읽기만(Read·Grep·Glob) — 권한 방식 dontAsk라 나머지는 묻지 않고 거절된다(도구 목록은 본 세션과 같아 프롬프트 캐시가 맞는다).
곁 대화의 앞 문답은 질문 글에 붙여 이어지게 한다(매번 최신 본 대화에서 갈래를 뜨므로 본 작업의 진행도 보인다).
"""
import json
import os
import signal
import subprocess
import threading
import time
import uuid

from . import config, engines, runner, store, transcript

HUB = runner.HUB
_lock = threading.Lock()
_threads = {}    # sid -> [ {qid, q, a, ts, done, err, cost, ms, tools: []} ]
_procs = {}      # sid -> (qid, Popen)
KEEP = 40
CONTEXT_PAIRS = 6

FRAME = ("[곁 질문(btw) — 사용자가 본 작업과 따로 묻는 옆 질문입니다. 본 작업은 다른 프로세스에서 계속 돌고 있으니 "
         "실행 중이던 도구를 다시 하거나 이어서 하지 말고, 질문에만 짧고 정확하게 답하세요. 파일 읽기(Read·Grep·Glob)만 쓸 수 있습니다.]")


def _dir():
    d = os.path.join(config.DATA, "btw")
    os.makedirs(d, exist_ok=True)
    return d


def _path(sid):
    return os.path.join(_dir(), sid + ".json")


def thread(sid):
    with _lock:
        if sid not in _threads:
            try:
                with open(_path(sid), encoding="utf-8") as f:
                    _threads[sid] = json.load(f)
            except (OSError, ValueError):
                _threads[sid] = []
        return _threads[sid]


def _save(sid):
    with _lock:
        items = _threads.get(sid, [])[-KEEP:]
        _threads[sid] = items
        try:
            tmp = _path(sid) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False)
            os.replace(tmp, _path(sid))
        except OSError:
            pass


def state(sid):
    p = _procs.get(sid)
    return {"items": thread(sid), "running": p[0] if p and p[1].poll() is None else None}


def clear(sid):
    cancel(sid)
    with _lock:
        _threads[sid] = []
    _save(sid)
    HUB.publish({"t": "btw", "sid": sid, "op": "clear"}, sid)


def cancel(sid):
    p = _procs.get(sid)
    if p and p[1].poll() is None:
        try:
            os.killpg(p[1].pid, signal.SIGTERM)
        except Exception:
            pass
        return True
    return False


def _prompt(sid, text):
    prev = [x for x in thread(sid) if x.get("done") and x.get("a") and not x.get("err")][-CONTEXT_PAIRS:]
    parts = [FRAME]
    if prev:
        parts.append("[앞의 곁 대화]")
        for x in prev:
            parts.append("Q: " + x["q"][:2000])
            parts.append("A: " + x["a"][:3000])
        parts.append("[이번 곁 질문]")
    parts.append(text)
    return "\n".join(parts)


def ask(sid, text):
    s = store.session(sid)
    if not s:
        raise KeyError(sid)
    if engines.kind(s.get("backend")) == "codex":      # 곁 질문은 Claude Code 의 세션 갈래 기능을 쓴다 — Codex CLI 에는 없다
        raise RuntimeError("Codex 세션에서는 곁 질문을 쓸 수 없습니다")
    p = _procs.get(sid)
    if p and p[1].poll() is None:
        raise RuntimeError("곁 질문 하나가 아직 답하는 중입니다")
    qid = uuid.uuid4().hex[:12]
    item = {"qid": qid, "q": text, "a": "", "ts": time.time(), "done": False, "err": "", "cost": None, "ms": None, "tools": []}
    thread(sid).append(item)
    cwd = s.get("cwd") or (store.project(s.get("project")) or {}).get("path") or config.HOME
    has_tx = bool(transcript.find(sid, cwd))
    args = [config.CLAUDE_BIN, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--no-session-persistence", "--permission-mode", "dontAsk", "--allowedTools", "Read", "Grep", "Glob",
            "--max-turns", "8"]
    if has_tx:
        args += ["--resume", sid, "--fork-session", *transcript.rewind_args(sid, cwd)]
    backend = s.get("backend") or "claude"
    if engines.is_claude(s) and s.get("model"):
        args += ["--model", s["model"]]
    eff = engines.cli_effort(s)
    if eff:
        args += ["--effort", eff]
    env = runner.backend_env(backend, s.get("model"))
    try:
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
    except OSError as e:
        item.update(done=True, err="시작 실패: %s" % e)
        _save(sid)
        raise RuntimeError(item["err"])
    _procs[sid] = (qid, proc)
    proc.stdin.write(_prompt(sid, text).encode())
    proc.stdin.close()
    HUB.publish({"t": "btw", "sid": sid, "op": "start", "item": item}, sid)
    threading.Thread(target=_pump, args=(sid, item, proc), daemon=True).start()
    return item


def _pump(sid, item, proc):
    t0 = time.time()
    err_tail = []
    threading.Thread(target=lambda: [err_tail.append(l.decode("utf-8", "replace").rstrip()) for l in proc.stderr],
                     daemon=True).start()
    text_now = []          # 지금 흐르는 응답 글(마지막 응답 = 답)
    last_pub = 0
    try:
        for line in proc.stdout:
            try:
                o = json.loads(line)
            except ValueError:
                continue
            t = o.get("type")
            if t == "stream_event":
                ev = o.get("event") or {}
                if ev.get("type") == "message_start":
                    text_now.clear()
                d = ev.get("delta") or {}
                if ev.get("type") == "content_block_delta" and d.get("type") == "text_delta":
                    text_now.append(d.get("text") or "")
                    if time.time() - last_pub > 0.15:
                        last_pub = time.time()
                        HUB.publish({"t": "btw", "sid": sid, "op": "delta", "qid": item["qid"], "a": "".join(text_now)}, sid)
            elif t == "assistant":
                for b in (o.get("message") or {}).get("content") or []:
                    if b.get("type") == "tool_use":
                        label = runner.tool_label(b.get("name"), b.get("input") or {})
                        item["tools"].append(label)
                        HUB.publish({"t": "btw", "sid": sid, "op": "tool", "qid": item["qid"], "tool": label}, sid)
            elif t == "result":
                item["a"] = (o.get("result") or "".join(text_now)).strip()
                # Qwen4는 gpu2에서 돌아 돈이 들지 않는다(CLI가 모르는 모델을 비싼 값으로 셈) → 비용 안 보임
                item["cost"] = o.get("total_cost_usd") if engines.is_claude(store.session(sid)) else None
                if o.get("is_error") or o.get("subtype") not in (None, "success"):
                    item["err"] = (o.get("result") or o.get("subtype") or "오류")[:500]
    finally:
        rc = proc.wait()
        item["ms"] = int((time.time() - t0) * 1000)
        if not item["a"] and not item["err"]:
            item["a"] = "".join(text_now).strip()
        if rc and not item["a"] and not item["err"]:
            item["err"] = "멈춤" if rc in (-15, -9, 143) else ("종료 코드 %s: %s" % (rc, " / ".join(x for x in err_tail[-3:] if x)))[:500]
        item["done"] = True
        if item.get("cost") and engines.is_claude(store.session(sid)):
            s = store.session(sid) or {}
            store.update_session(sid, cost=round((s.get("cost") or 0.0) + item["cost"], 6))
        if _procs.get(sid, (None,))[0] == item["qid"]:
            _procs.pop(sid, None)
        _save(sid)
        HUB.publish({"t": "btw", "sid": sid, "op": "done", "item": item}, sid)
