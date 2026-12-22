"""긴 질의(사용자 요청) 한 덩이를 짧게 줄인 글 — 대화 위 「질의」 띠에 보이려고.

로컬 모델(Qwen4, tasksync.call_llm)로 줄이고, 원문 지문(sha1)으로 저장해 두어 같은 글은 다시 묻지 않는다.
"""
import hashlib
import json
import os
import threading

from . import config, tasksync

PATH = os.path.join(config.DATA, "qsum.json")
LIMIT = 2000
_lock = threading.Lock()
_busy = {}
_db = None

SYSTEM = ("너는 사용자가 코딩 도우미에게 보낸 요청을 한눈에 보이게 줄이는 사람이다. "
          "요청의 요점(무엇을 해 달라는지)을 빠짐없이, 한국어 존댓말 없는 짧은 명사형 항목으로 줄인다. "
          "항목은 1~6개, 항목마다 40자 이내. 요청에 없는 내용을 지어내지 않는다. 파일 이름·명령·식별자는 원문 그대로. "
          "한자·간체자를 쓰지 않는다. JSON 으로만 답한다: {\"title\": \"전체를 20자 이내로\", \"points\": [\"…\", …]}")


def _load():
    global _db
    if _db is None:
        try:
            with open(PATH, encoding="utf-8") as f:
                _db = json.load(f)
        except (OSError, ValueError):
            _db = {}
    return _db


def _save():
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_db, f, ensure_ascii=False)
    os.replace(tmp, PATH)


def key(text):
    return hashlib.sha1(text.strip().encode("utf-8")).hexdigest()


def cached(text):
    with _lock:
        return _load().get(key(text))


def summarize(text):
    """줄인 글 {title, points}. 모델이 안 되면 예외."""
    text = (text or "").strip()
    k = key(text)
    with _lock:
        hit = _load().get(k)
        if hit:
            return hit
        ev = _busy.get(k)
        mine = ev is None
        if mine:
            ev = _busy[k] = threading.Event()
    if not mine:
        ev.wait(120)
        hit = cached(text)
        if hit:
            return hit
        raise RuntimeError("요약을 만들지 못했습니다")
    try:
        data = tasksync.ask_json(SYSTEM, "요청 원문:\n\n" + text[:12000], {}, feature="qsum")
        pts = [str(p).strip()[:80] for p in (data.get("points") or []) if str(p).strip()][:6]
        out = {"title": str(data.get("title") or "").strip()[:40], "points": pts}
        if not out["title"] and not pts:
            raise RuntimeError("빈 요약")
        with _lock:
            db = _load()
            db[k] = out
            if len(db) > LIMIT:
                for old in list(db)[:len(db) - LIMIT]:
                    db.pop(old)
            _save()
        return out
    finally:
        with _lock:
            _busy.pop(k, None)
        ev.set()
