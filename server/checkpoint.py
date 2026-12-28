"""되돌릴 지점 — 페르소나가 대신 고르기 전(server/autopick.py), 또는 사용자가 누른 때의 「코드 + 대화」를 저장하고 그 지점으로 되돌린다.

지점 하나 = 커밋 하나(코드) + 대화 기록 속 답 하나의 uuid(맥락). 세션마다 checkpoints/<sid>.json 에 둔다.

코드 저장
  · 세션 폴더가 git 저장소면 지금 브랜치에 커밋한다(.gitignore 를 따르고, 새 파일 중 비밀 파일·큰 파일·안쪽 저장소는 뺀다.
    훅·서명은 건너뛴다). 바뀐 것이 없으면 새 커밋 없이 HEAD 를 지점으로 쓴다.
  · 병합·리베이스 도중이면 브랜치를 건드리지 않고 보관용 커밋(refs/bridge/cp/<id>)만 만든다.
  · git 저장소가 아니면 그 폴더에 .git 을 만들지 않고, Bridge 자료 폴더의 별도 저장소(checkpoints/shadow/<해시>.git)에 커밋한다 —
    글로 된 파일만(그림·영상·모델 파일과 1MB 넘는 것은 뺌).
  · 어느 쪽이든 refs/bridge/cp/<id> 가 커밋을 붙잡아 브랜치가 바뀌어도 사라지지 않는다.
코드 되돌리기
  · 먼저 지금 상태를 보관용 커밋으로 남긴다(「되돌리기 직전」 지점 — 되돌리기를 다시 취소할 수 있다).
  · 그 지점과 다른 파일만 바꾸고 그 뒤 생긴 파일은 지운다. 브랜치·커밋 기록은 옮기지 않는다(차이는 커밋 안 된 변경으로 보인다).
  · 보관하지 못한 파일(비밀·큰 파일)은 덮어쓰거나 지우지 않는다.
대화 되돌리기
  · Claude Code 의 --resume-session-at 으로 그 답까지만 잇는다. 같은 세션이고, 뒤 내용은 기록 파일에 갈래로 남는다(transcript.rewind_args).
  · 그 지점 뒤에 대화가 압축됐으면 CLI 가 찾지 못한다 → 그 지점까지의 기록을 복사한 새 세션으로 연다.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

from . import config, engines, runner, store, transcript

DIR = os.path.join(config.DATA, "checkpoints")
SHADOW = os.path.join(DIR, "shadow")
PUBLISH = None                  # app.main 이 HUB.publish 를 넣어 준다
KEEP = 80                       # 세션마다 남기는 지점 수(넘으면 오래된 것부터 목록에서 뺀다 — 커밋은 그대로)
BIG = 50 * 1024 * 1024          # git 저장소: 새 파일이 이보다 크면 커밋에 넣지 않는다
BIG_SHADOW = 1024 * 1024        # 별도 저장소: 글 파일만이라 작게
SHADOW_MAX = 400 * 1024 * 1024  # 별도 저장소에 처음 담을 양의 한도
SHADOW_FILES = 30000
GIT_TIMEOUT = 120

_SECRET = re.compile(r"(?:^|/)(?:\.env(?:\.[^/]*)?|\.netrc|\.npmrc|\.pypirc|id_(?:rsa|dsa|ecdsa|ed25519)|credentials(?:\.json)?|"
                     r"client_secret[^/]*\.json|service[-_]account[^/]*\.json|secrets?\.(?:json|ya?ml|toml|txt|env)|tokens?(?:\.(?:json|txt))?|"
                     r"[^/]+\.(?:pem|key|p12|pfx|jks|keystore))$", re.I)
_SECRET_OK = re.compile(r"\.(?:example|sample|template|dist)$", re.I)
_MEDIA = re.compile(r"\.(?:png|jpe?g|gif|webp|heic|bmp|tiff?|ico|icns|psd|mp4|mov|webm|mkv|avi|mp3|wav|flac|ogg|m4a|aac|glb|gltf|fbx|obj|blend\d?|"
                    r"npz|npy|pt|pth|onnx|safetensors|gguf|bin|zip|gz|tgz|xz|bz2|7z|rar|tar|dmg|pkg|exe|dll|so|dylib|a|o|class|jar|wasm|pyc|"
                    r"pdf|docx?|xlsx?|pptx?|hwpx?|ttf|otf|woff2?|db|sqlite3?|parquet|pak|ktx2?|exr|hdr)$", re.I)
_SKIP_DIRS = ("node_modules/", ".venv/", "venv/", "__pycache__/", ".next/", "dist/", "build/", ".cache/", ".DS_Store")

_lock = threading.RLock()
_repo_locks = {}


class Fail(RuntimeError):
    """저장하거나 되돌리지 못한 까닭(화면에 그대로 보인다)."""


# ---------------------------------------------------------------- 목록

def _path(sid):
    return os.path.join(DIR, sid + ".json")


def items(sid):
    with _lock:
        try:
            with open(_path(sid), encoding="utf-8") as f:
                return json.load(f).get("items") or []
        except (OSError, ValueError):
            return []


def _save(sid, lst):
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = _path(sid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"items": lst[-KEEP:]}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _path(sid))


def find(sid, cid):
    return next((x for x in items(sid) if x["id"] == cid), None)


def update(sid, cid, **kw):
    with _lock:
        lst = items(sid)
        for x in lst:
            if x["id"] == cid:
                x.update(kw)
        _save(sid, lst)
    pub(sid)


def pub(sid):
    if PUBLISH:
        try:
            PUBLISH({"t": "cp", "sid": sid, "cps": items(sid)}, sid)
        except Exception:
            pass


def picked_tools(sid):
    """페르소나가 대신 답한 질문 카드의 tool_use id — 페르소나 분석이 제 답을 사용자의 답으로 배우지 않게(server/persona.py)."""
    return {x.get("tool") for x in items(sid) if x.get("kind") == "auto" and x.get("tool")}


# ---------------------------------------------------------------- git

class Repo:
    def __init__(self, top, gitdir=None):
        self.top = top
        self.gitdir = gitdir                 # 별도 저장소일 때만

    @property
    def shadow(self):
        return bool(self.gitdir)

    def git(self, *args, inp=None, env=None, ok=(0,), timeout=GIT_TIMEOUT):
        verb = next((a for i, a in enumerate(args) if a != "-c" and (i == 0 or args[i - 1] != "-c")), "")
        e = {k: v for k, v in runner.base_env().items() if not k.startswith("GIT_")}
        e.update(GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1", LC_ALL="C")
        if self.shadow:
            e.update(GIT_DIR=self.gitdir, GIT_WORK_TREE=self.top)
        e.update(env or {})
        try:
            r = subprocess.run(["git", "-c", "core.quotepath=off", "-c", "advice.addEmbeddedRepo=false", "-c", "core.safecrlf=false", *args],
                               cwd=self.top, env=e, input=inp, stdin=subprocess.DEVNULL if inp is None else None,
                               capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Fail("git %s 이 %d초 안에 끝나지 않았습니다" % (verb, timeout))
        except OSError as x:
            raise Fail("git 을 실행하지 못했습니다: %s" % x)
        if ok is not None and r.returncode not in ok:
            raise Fail("git %s 실패: %s" % (verb, (r.stderr or r.stdout).decode("utf-8", "replace").strip()[-300:]))
        return r

    def out(self, *args, **kw):
        return self.git(*args, **kw).stdout.decode("utf-8", "surrogateescape").strip()

    def names(self, *args, **kw):
        return [x for x in self.git(*args, **kw).stdout.decode("utf-8", "surrogateescape").split("\0") if x]

    def head(self):
        return self.out("rev-parse", "-q", "--verify", "HEAD", ok=(0, 1))

    def branch(self):
        return self.out("symbolic-ref", "-q", "--short", "HEAD", ok=(0, 1))

    def gitpath(self, name):
        p = self.out("rev-parse", "--git-path", name)
        return p if os.path.isabs(p) else os.path.join(self.top, p)


def repo_lock(top):
    with _lock:
        return _repo_locks.setdefault(top, threading.RLock())


def repo_of(cwd, create=True):
    """그 폴더의 저장소. git 이 아니면(또는 홈·디스크 뿌리째 저장소면) Bridge 자료 폴더의 별도 저장소."""
    cwd = os.path.realpath(cwd)
    if not os.path.isdir(cwd):
        raise Fail("작업 폴더가 없습니다: %s" % cwd)
    top = Repo(cwd).out("rev-parse", "--show-toplevel", ok=(0, 128))
    if top and os.path.realpath(top) not in ("/", os.path.realpath(config.HOME)):
        return Repo(os.path.realpath(top))
    if cwd in ("/", os.path.realpath(config.HOME)) or re.match(r"^/Volumes/[^/]+$", cwd):
        raise Fail("홈·디스크 맨 위 폴더는 통째로 저장하지 않습니다")
    gd = os.path.join(SHADOW, hashlib.sha1(cwd.encode()).hexdigest()[:16] + ".git")
    r = Repo(cwd, gd)
    if not os.path.isdir(gd):
        if not create:
            return r
        os.makedirs(SHADOW, mode=0o700, exist_ok=True)
        Repo(cwd).git("init", "-q", "--bare", gd)
        with open(os.path.join(gd, "bridge-folder"), "w", encoding="utf-8") as f:   # 어느 폴더의 것인지
            f.write(cwd + "\n")
    return r


def _untracked(repo):
    """새 파일 → (담을 것, [(뺀 것, 까닭)])."""
    args = ["ls-files", "-o", "--exclude-standard", "-z"]
    if repo.shadow:
        for d in _SKIP_DIRS:
            args += ["-x", d]
    keep, skip, total = [], [], 0
    for p in repo.names(*args):
        if p.endswith("/"):
            skip.append((p, "안쪽 git 저장소"))
            continue
        if _SECRET.search(p) and not _SECRET_OK.search(p):
            skip.append((p, "비밀 파일로 보임"))
            continue
        try:
            st = os.lstat(os.path.join(repo.top, p))
        except OSError:
            continue
        if repo.shadow and _MEDIA.search(p):
            skip.append((p, "그림·영상·묶음 파일"))
        elif st.st_size > (BIG_SHADOW if repo.shadow else BIG):
            skip.append((p, "큰 파일"))
        else:
            keep.append(p)
            total += st.st_size
    if repo.shadow and (total > SHADOW_MAX or len(keep) > SHADOW_FILES):
        raise Fail("폴더가 너무 커서 저장하지 못했습니다(글 파일 %d개 · %dMB) — git 저장소로 만들고 .gitignore 를 두면 됩니다" % (len(keep), total // 1048576))
    return keep, skip


def _add(repo, keep, env=None):
    if repo.names("ls-files", "-z", env=env):          # 추적하는 파일이 하나도 없으면 add -u 가 오류를 낸다
        repo.git("add", "-u", "--", ".", env=env)
    if keep:
        repo.git("add", "--pathspec-from-file=-", "--pathspec-file-nul", inp="\0".join(keep).encode("utf-8", "surrogateescape"), env=env)


def _ident(repo):
    if repo.shadow or not repo.out("config", "user.email", ok=(0, 1)):
        return ["-c", "user.name=Bridge", "-c", "user.email=bridge@localhost"]
    return []


def _mid_operation(repo):
    return any(os.path.exists(repo.gitpath(n)) for n in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")) \
        or bool(repo.names("ls-files", "-u", "-z"))


def _hold(repo, cid, commit):
    repo.git("update-ref", "refs/bridge/cp/" + cid, commit)


def snapshot(repo, msg, cid=None):
    """브랜치·스테이지를 건드리지 않고 지금 상태를 커밋 하나로 → (커밋, 뺀 것). cid 를 주면 ref 로 붙잡는다."""
    keep, skip = _untracked(repo)
    idx = repo.gitpath("index")
    tmp = idx + ".bridge-%s" % uuid.uuid4().hex[:8]
    try:
        if os.path.exists(idx):
            shutil.copy2(idx, tmp)
        env = {"GIT_INDEX_FILE": tmp}
        _add(repo, keep, env)
        tree = repo.out("write-tree", env=env)
        head = repo.head()
        c = repo.out(*_ident(repo), "commit-tree", tree, *(["-p", head] if head else []), "-m", msg)
    finally:
        for p in (tmp, tmp + ".lock"):
            if os.path.exists(p):
                os.remove(p)
    if cid:
        _hold(repo, cid, c)
    return c, skip


def commit(repo, msg, cid):
    """지금 상태를 커밋한다 → {"commit", "made", "branch", "files", "skipped", "shadow", "top", "aside"}"""
    with repo_lock(repo.top):
        if _mid_operation(repo):              # 병합·리베이스 도중 — 거기에 커밋을 끼워 넣지 않는다
            c, skip = snapshot(repo, msg, cid)
            return _info(repo, c, True, skip, aside=True)
        before = repo.head()
        keep, skip = _untracked(repo)
        idx = repo.gitpath("index")
        bak = idx + ".bridge-bak"
        had = os.path.exists(idx)
        if had:
            shutil.copy2(idx, bak)
        try:
            _add(repo, keep)
            made = not before or repo.git("diff", "--cached", "--quiet", ok=(0, 1)).returncode == 1
            if made:
                repo.git(*_ident(repo), "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "--allow-empty", "-m", msg)
        except Fail:
            if had:                           # 스테이지를 원래대로
                os.replace(bak, idx)
            raise
        finally:
            if os.path.exists(bak):
                os.remove(bak)
        c = repo.head()
        _hold(repo, cid, c)
        return _info(repo, c, made, skip, before=before)


def _info(repo, c, made, skip, aside=False, before=""):
    n = 0
    if made:
        base = before or repo.head() if aside else before
        n = len(repo.names("diff", "--name-only", "-z", base, c)) if base else len(repo.names("ls-tree", "-r", "--name-only", "-z", c))
    return {"commit": c, "made": bool(made), "branch": "" if repo.shadow else repo.branch(), "files": n, "shadow": repo.shadow, "top": repo.top,
            "aside": aside, "skipped_n": len(skip), "skipped": [{"p": p, "why": w} for p, w in skip if w != "그림·영상·묶음 파일"][:30]}


def _changes(repo, frm, to):
    """[(상태, 경로)] — frm 에서 to 로 가며 바뀐 것(이름 바꾸기는 지움+생김으로)."""
    raw = repo.names("diff", "--name-status", "--no-renames", "--ignore-submodules=all", "-z", frm, to)
    return [(raw[i][0], raw[i + 1]) for i in range(0, len(raw) - 1, 2)]


def restore(repo, target, now):
    """작업 폴더를 target 커밋의 내용으로. now = 방금 남긴 지금 상태의 커밋(여기 없는 파일은 건드리지 않는다).
    → {"back": 되돌린 수, "gone": 지운 수, "kept": [건드리지 않은 경로]}"""
    back, gone, kept = [], [], []
    for st, p in _changes(repo, target, now):
        full = os.path.join(repo.top, p)
        if st == "A":
            gone.append(p)
        elif st == "D" and os.path.lexists(full):     # 지금 있지만 보관에서 빠진 파일 — 덮으면 잃는다
            kept.append(p)
        else:
            back.append(p)
    for p in gone:                                    # 먼저 지운다(파일 자리에 폴더가 생긴 경우 등)
        full = os.path.join(repo.top, p)
        try:
            os.remove(full)
        except FileNotFoundError:
            pass
        except OSError as e:
            raise Fail("「%s」를 지우지 못했습니다: %s" % (p, e))
        d = os.path.dirname(full)
        while d != repo.top and d.startswith(repo.top + os.sep):
            try:
                os.rmdir(d)                           # 빈 폴더만
            except OSError:
                break
            d = os.path.dirname(d)
    if back:
        repo.git("restore", "--source=" + target, "--worktree", "--pathspec-from-file=-", "--pathspec-file-nul",
                 inp="\0".join(back).encode("utf-8", "surrogateescape"))
    return {"back": len(back), "gone": len(gone), "kept": kept[:50]}


# ---------------------------------------------------------------- 지점 만들기

def _cwd(s):
    return s.get("cwd") or (store.project(s.get("project")) or {}).get("path") or ""


def create(sid, kind="manual", tool=None, picks=None, note="", ask=None):
    """지금을 되돌릴 지점으로. kind: auto(페르소나가 고르기 직전) · manual · undo(되돌리기 직전).
    tool = 떠 있는 질문 카드의 tool_use id(그 카드까지를 대화 지점으로). 코드를 저장하지 못하면 Fail — 지점도 만들지 않는다."""
    s = store.session(sid)
    if not s:
        raise Fail("세션이 없습니다")
    cwd = _cwd(s)
    at = None
    for _ in range(20):                      # 카드가 막 떴으면 기록 파일에 적힐 때까지 잠깐 기다린다
        at = transcript.tip(sid, cwd, tool)
        if at or not tool:
            break
        time.sleep(0.25)
    if tool and not at:
        raise Fail("대화 기록에서 질문 카드를 찾지 못했습니다")
    cid = uuid.uuid4().hex[:12]
    title = re.sub(r"\s+", " ", s.get("title") or "세션")[:60]
    repo = repo_of(cwd)
    if kind == "undo":
        with repo_lock(repo.top):
            c, skip = snapshot(repo, "Bridge: 되돌리기 직전 — %s" % title, cid)
            code = _info(repo, c, False, skip, aside=True)
    else:
        what = "페르소나 자동 선택 전" if kind == "auto" else "되돌릴 지점"
        body = "\n".join("- %s" % q["q"] for q in picks or [])
        code = commit(repo, "Bridge 체크포인트: %s — %s%s\n\nBridge-Session: %s\nBridge-Checkpoint: %s"
                      % (what, title, "\n\n" + body if body else "", sid, cid), cid)
    x = {"id": cid, "ts": time.time(), "kind": kind, "at": at, "tool": tool, "picks": picks or [], "ask": ask, "note": note, "code": code}
    with _lock:
        lst = items(sid)
        lst.append(x)
        _save(sid, lst)
    pub(sid)
    return x


# ---------------------------------------------------------------- 되돌리기

def _repo_for(x):
    """지점을 저장한 그 저장소 — 세션 폴더가 그 뒤 git 저장소가 됐더라도."""
    c = x["code"]
    if not os.path.isdir(c["top"]):
        raise Fail("작업 폴더가 없습니다: %s" % c["top"])
    if not c["shadow"]:
        return Repo(c["top"])
    return Repo(c["top"], os.path.join(SHADOW, hashlib.sha1(c["top"].encode()).hexdigest()[:16] + ".git"))


def others(sid, x):
    """같은 폴더에서 그 지점 뒤에 일한 다른 세션 — 코드를 되돌리면 그 작업도 함께 되돌아간다."""
    top = x["code"]["top"] + os.sep
    out = []
    for s in store.sessions():
        if s["id"] == sid or not (os.path.realpath(_cwd(s) or "/") + os.sep).startswith(top):
            continue
        busy = runner.activity_of(s["id"]) == "busy"
        if busy or (s.get("updated") or 0) > x["ts"]:
            out.append({"id": s["id"], "title": s.get("title") or "", "busy": busy})
    return out


def preview(sid, cid):
    """되돌리면 무엇이 바뀌나(화면 확인용) — 파일 목록 · 그 뒤 커밋 · 함께 되돌아갈 다른 세션."""
    x = find(sid, cid)
    if not x:
        raise Fail("없는 지점입니다")
    repo = _repo_for(x)
    with repo_lock(repo.top):
        now, _ = snapshot(repo, "Bridge: 비교")
        ch = _changes(repo, x["code"]["commit"], now)
    kept = {p for st, p in ch if st == "D" and os.path.lexists(os.path.join(repo.top, p))}
    word = {"A": "gone", "D": "back"}
    files = [{"p": p, "do": word.get(st, "edit")} for st, p in ch if p not in kept]
    log = [] if repo.shadow else repo.out("log", "--format=%h %s", "-n", "30", x["code"]["commit"] + "..HEAD", ok=(0, 128)).splitlines()
    return {"files": files[:300], "n": len(files), "kept": sorted(kept)[:30], "commits": log, "others": others(sid, x),
            "chat": chat_way(sid, x)}


def chat_way(sid, x):
    """대화를 어떻게 되돌리나: here(이 세션에서) · new(압축된 뒤라 새 세션으로) · none(못 함)"""
    s = store.session(sid) or {}
    if not x.get("at") or engines.kind(s.get("backend")) == "codex":
        return "none"
    w = transcript.where(sid, _cwd(s), x["at"])
    return {"ok": "here", "compacted": "new"}.get(w, "none")


def _stop(sid):
    """그 세션의 프로세스를 내린다 — 다음 메시지에서 되돌린 지점으로 다시 띄운다."""
    from . import deep
    deep.cancel(sid)
    r = runner.RUNS.get(sid)
    if not r or not r.alive():
        return
    if r.state == "busy":
        try:
            r.interrupt()
        except Exception:
            pass
        time.sleep(0.8)
    r.stop("앞 지점으로 되돌림")
    t0 = time.time()
    while r.alive() and time.time() - t0 < 14:
        time.sleep(0.1)
    if r.alive():
        r.kill()
        t0 = time.time()
        while r.alive() and time.time() - t0 < 5:
            time.sleep(0.1)
    if r.alive():
        raise Fail("세션이 멈추지 않아 되돌리지 못했습니다 — 잠시 뒤 다시 하세요")


def _copy_until(s, at):
    """그 답까지의 기록을 복사한 새 세션(압축 전 지점) → 새 세션 id"""
    old, new = s["id"], str(uuid.uuid4())
    src = transcript.find(old, _cwd(s))
    dst = os.path.join(os.path.dirname(src), new + ".jsonl")
    a, b = ('"%s"' % old).encode(), ('"%s"' % new).encode()
    mark, hit = ('"uuid":"%s"' % at).encode(), False
    with open(src, "rb") as f, open(dst + ".part", "wb") as g:
        for line in f:
            g.write(line.replace(b'"sessionId":' + a, b'"sessionId":' + b))
            if mark in line.replace(b'"uuid": "', b'"uuid":"'):
                hit = True
                break
    if not hit:
        os.remove(dst + ".part")
        raise Fail("대화 기록에서 그 지점을 찾지 못했습니다")
    os.replace(dst + ".part", dst)
    store.add_session(new, s.get("project"), s.get("backend") or "claude", model=s.get("model") or "", mode=s.get("mode") or "",
                      effort=s.get("effort") or "", title=((s.get("title") or "") + " (되돌린 지점)")[:120], cwd=_cwd(s), imported=True)
    return new


def rewind(sid, cid, what="both", force=False):
    """그 지점으로 되돌린다. what: both · chat · code → {"sid": 이어 갈 세션, "code": …, "undo": 지점 id}"""
    if what not in ("both", "chat", "code"):
        raise Fail("what 은 both · chat · code 가운데 하나입니다")
    s, x = store.session(sid), find(sid, cid)
    if not s or not x:
        raise Fail("없는 지점입니다")
    way = chat_way(sid, x)
    if what != "code" and way == "none":
        raise Fail("이 지점의 대화는 되돌릴 수 없습니다 — 코드만 되돌리세요")
    if what != "chat" and not force:
        busy = [o for o in others(sid, x) if o["busy"]]
        if busy:
            raise Fail("같은 폴더에서 다른 세션이 작업 중입니다(%s) — 끝난 뒤 되돌리세요" % ", ".join("「%s」" % (o["title"] or "세션") for o in busy[:3]))
    _stop(sid)
    undo = create(sid, "undo", note=cid)
    res = {"sid": sid, "undo": undo["id"], "code": None}
    if what != "chat":
        repo = _repo_for(x)
        with repo_lock(repo.top):
            now = undo["code"]["commit"]
            if repo.top != undo["code"]["top"] or repo.shadow != undo["code"]["shadow"]:
                now, _ = snapshot(repo, "Bridge: 되돌리기 직전", undo["id"])     # 저장소가 달라졌으면 그쪽에도 남긴다
            res["code"] = restore(repo, x["code"]["commit"], now)
    if what != "code":
        to = sid
        if way == "new":
            to = res["sid"] = _copy_until(s, x["at"])
        else:
            store.update_session(sid, rewind={"at": x["at"], "leaf": transcript.leaf(sid, _cwd(s))})
        store.update_session(to, limit_hit=None, limit_reset=None, interrupted="", needs_action="", review_due=False,
                             rewind_ask={"cp": cid, "input": x["ask"]} if x.get("ask") and x["kind"] == "auto" else None)
        if to != sid:                          # 새 세션에서도 같은 지점들을 쓸 수 있게
            with _lock:
                _save(to, [i for i in items(sid) if i["ts"] <= x["ts"]])
    store.update_session(res["sid"], rewound={"cp": cid, "undo": undo["id"], "what": what, "ts": x["ts"], "at": time.time(), "from": sid})
    if PUBLISH:
        if res["sid"] != sid:
            PUBLISH({"t": "state"})
        runner.get_run(res["sid"]).publish_sess()
        PUBLISH({"t": "rewound", "sid": sid, "to": res["sid"]}, sid)
    return res


def tag(sid):
    """되돌린 뒤 첫 메시지 앞에 붙일 알림(모델이 지금 파일·대화가 어느 시점인지 알게) — 없으면 빈 글. app.deliver 가 부른다."""
    s = store.session(sid) or {}
    w = s.get("rewound")
    if not w:
        return ""
    asked = bool(s.get("rewind_ask"))
    store.update_session(sid, rewound=None, rewind_ask=None)
    when = time.strftime("%m-%d %H:%M", time.localtime(w["ts"]))
    msg = {"both": "사용자가 대화와 작업 폴더를 %s 지점으로 함께 되돌렸습니다. 그 뒤에 했던 일은 없던 것으로 보고, 파일은 다시 읽어 확인하세요." % when,
           "chat": "사용자가 대화만 %s 지점으로 되돌렸습니다. 작업 폴더에는 그 뒤에 한 수정이 남아 있으니 파일을 다시 읽어 지금 상태부터 확인하세요." % when,
           "code": "사용자가 작업 폴더의 파일을 %s 지점으로 되돌렸습니다. 그 뒤에 고친 내용은 사라졌으니 파일을 다시 읽어 확인하세요." % when}[w["what"]]
    if asked and w["what"] != "code":
        msg += " 떠 있던 질문은 아직 답하지 않은 상태로 돌아갔고, 아래가 사용자가 직접 고른 답입니다."
    return "<bridge-rewind>[%s]</bridge-rewind>\n" % msg


def drop(sid):
    """세션을 목록에서 지울 때 — 지점 목록만 치운다(커밋·별도 저장소는 남는다)."""
    try:
        os.remove(_path(sid))
    except OSError:
        pass
