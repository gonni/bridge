"""세션 보관 — 대화 기록을 Mac 내장 디스크에서 SSD 보관 폴더로 옮긴다(지우지 않음).

  보관하기: ~/.claude/projects/<폴더>/<sid>.jsonl (+ 같은 이름 폴더: 서브에이전트·큰 도구 결과)를
            ROOT/<프로젝트>/<날짜>_<제목>_<sid 앞 8자>/ 로 복사 → 크기·sha256 확인 → 원본 삭제.
            같은 폴더에 사람이 읽는 conversation.md(질의·응답 글만)와 meta.json(세션 정보·원래 위치·지문),
            Bridge 부속 기록(요약·곁 대화)도 함께 둔다.
  꺼내기:   원래 자리로 되돌려 복사·확인 → 보관 폴더 삭제. 보관된 세션에 메시지를 보내면 자동으로 꺼낸다.
  보관 중에도 화면에서 대화를 읽을 수 있다 — transcript.find / taskconv.find 가 보관 위치를 함께 찾는다.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import threading
import time

from . import config, store

ROOT = os.path.expanduser(os.environ.get("BRIDGE_ARCHIVE", "~/bridge-archive"))
_lock = threading.Lock()


class ArchiveError(Exception):
    pass


def _safe(s, n=40):
    s = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", " ", s or "").strip()
    s = re.sub(r"\s+", " ", s)
    return (s[:n].rstrip() or "untitled")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _tree(path):
    """폴더 안 파일 {상대경로: 크기}"""
    out = {}
    for d, _, fs in os.walk(path):
        for f in fs:
            p = os.path.join(d, f)
            out[os.path.relpath(p, path)] = os.path.getsize(p)
    return out


def located(sid):
    """보관된 대화 기록 경로(없으면 None)"""
    s = store.session(sid)
    a = s and s.get("archive")
    if not a:
        return None
    p = os.path.join(a.get("path", ""), sid + ".jsonl")
    return p if os.path.exists(p) else None


def _local(ts):
    try:
        return datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except Exception:
        return ""


def _export_md(src, dst, s, proj):
    """질의·응답 글만 뽑은 읽기용 문서(도구 호출·결과는 뺌)"""
    from . import taskconv
    lines = ["# " + (s.get("title") or "제목 없음"), "",
             "- 프로젝트: %s (%s)" % ((proj or {}).get("name", "?"), (proj or {}).get("path", "?")),
             "- 세션: `%s` · 엔진: %s" % (s["id"], "Qwen4" if s.get("backend") == "qwen" else "Claude"),
             "- 보관: %s" % time.strftime("%Y-%m-%d %H:%M")]
    if s.get("note"):
        lines += ["- 메모: " + s["note"].replace("\n", " / ")]
    lines.append("")
    n = 0
    with open(src, "rb") as f:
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
                n += 1
                lines += ["", "---", "", "## %d. 질의 · %s" % (n, _local(d.get("timestamp"))), "", t.strip(), ""]
                continue
            a = taskconv._assistant_text(d)
            if a:
                lines += ["**응답**", "", a.strip(), ""]
    with open(dst, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return n


def archive(sid):
    from . import runner, transcript
    with _lock:
        s = store.session(sid)
        if not s:
            raise ArchiveError("세션이 없습니다")
        if s.get("archive"):
            return s["archive"]
        r = runner.get_run(sid, create=False)
        if r and r.state in ("busy", "starting"):
            raise ArchiveError("작업 중인 세션은 보관할 수 없습니다 — 끝난 뒤 다시 하세요")
        if r and r.alive():
            r.stop("보관")
        src = transcript.find(sid, s.get("cwd"))
        if not src:                                   # 대화 기록이 없는(아직 첫 메시지 전) 세션 — 목록에서만 숨김
            store.update_session(sid, archived=True)
            return None
        proj = store.project(s.get("project")) or {}
        day = time.strftime("%Y-%m-%d", time.localtime(s.get("updated") or time.time()))
        dst = os.path.join(ROOT, _safe(proj.get("name") or "프로젝트 없음", 30), "%s_%s_%s" % (day, _safe(s.get("title")), sid[:8]))
        os.makedirs(dst, exist_ok=True)
        side = src[:-6]                               # <sid>/ 폴더(서브에이전트·도구 결과)
        moved = [(src, os.path.join(dst, sid + ".jsonl"))]
        if os.path.isdir(side):
            moved.append((side, os.path.join(dst, sid)))
        sha = _sha(src)
        for a, b in moved:
            if os.path.isdir(a):
                shutil.copytree(a, b, dirs_exist_ok=True)
                if _tree(a) != _tree(b):
                    raise ArchiveError("복사 확인 실패: " + a)
            else:
                shutil.copy2(a, b)
        if _sha(moved[0][1]) != sha:
            raise ArchiveError("복사 확인 실패(지문 다름) — 원본은 그대로 둡니다")
        extras = []
        for sub in ("summaries", "btw"):
            p = os.path.join(config.DATA, sub, sid + ".json")
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(dst, sub + ".json"))
                extras.append(sub)
        turns = 0
        try:
            turns = _export_md(moved[0][1], os.path.join(dst, "conversation.md"), s, proj)
        except Exception as e:                        # 읽기용 문서는 덤 — 실패해도 보관은 진행
            print("archive md", sid, e, flush=True)
        size = os.path.getsize(src) + sum(_tree(side).values() if os.path.isdir(side) else [0])
        rec = {"path": dst, "orig": src, "ts": time.time(), "bytes": size, "sha256": sha, "turns": turns}
        with open(os.path.join(dst, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"session": s, "project": proj, "archive": rec, "extras": extras}, f, ensure_ascii=False, indent=1)
        # 확인이 끝났으니 내장 디스크의 원본을 지운다
        os.remove(src)
        if os.path.isdir(side):
            shutil.rmtree(side)
        transcript._path_cache.pop(sid, None)
        store.update_session(sid, archived=True, archive=rec)
        store.save(force=True)
        return rec


def restore(sid):
    from . import transcript
    with _lock:
        s = store.session(sid)
        if not s:
            raise ArchiveError("세션이 없습니다")
        a = s.get("archive")
        if not a:
            store.update_session(sid, archived=False)
            return None
        src = os.path.join(a["path"], sid + ".jsonl")
        if not os.path.exists(src):
            raise ArchiveError("보관 폴더에 대화 기록이 없습니다: " + a["path"])
        dst = a.get("orig") or os.path.join(config.CLAUDE_PROJECTS, transcript.encode_cwd(s.get("cwd") or ""), sid + ".jsonl")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.exists(dst):
            raise ArchiveError("원래 자리에 같은 대화 파일이 이미 있습니다 — 확인이 필요합니다: " + dst)
        shutil.copy2(src, dst)
        if _sha(dst) != _sha(src):
            os.remove(dst)
            raise ArchiveError("되돌리기 확인 실패(지문 다름)")
        side = os.path.join(a["path"], sid)
        if os.path.isdir(side):
            shutil.copytree(side, dst[:-6], dirs_exist_ok=True)
        shutil.rmtree(a["path"])
        parent = os.path.dirname(a["path"])
        try:
            os.rmdir(parent)                          # 프로젝트 폴더가 비었으면 지움
        except OSError:
            pass
        transcript._path_cache.pop(sid, None)
        store.update_session(sid, archived=False, archive=None)
        store.save(force=True)
        return dst


def listing():
    """보관함 화면용 — 보관된 세션 목록"""
    out = []
    for s in store.sessions():
        if not s.get("archived"):
            continue
        a = s.get("archive") or {}
        out.append({"id": s["id"], "title": s.get("title") or "", "project": s.get("project"), "backend": s.get("backend"),
                    "updated": s.get("updated"), "note": s.get("note") or "", "archived_at": a.get("ts"),
                    "path": a.get("path"), "bytes": a.get("bytes"), "turns": a.get("turns"), "moved": bool(a)})
    out.sort(key=lambda x: x.get("archived_at") or x.get("updated") or 0, reverse=True)
    return {"root": ROOT, "items": out}
