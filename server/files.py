"""프로젝트 폴더 둘러보기·파일 미리 보기·git 변경 보기·@파일 찾기.

경로는 항상 프로젝트 뿌리(또는 세션 첨부 폴더) 안으로 묶는다 — 심볼릭 링크로 밖을 가리켜도 realpath 로 막는다.
"""
import mimetypes
import os
import subprocess
import time

TEXT_MAX = 1_500_000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".next", "dist", "build", ".cache",
             ".DS_Store", ".idea", ".turbo", ".pytest_cache", ".mypy_cache", "target"}

EXT_LANG = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".jsx": "javascript", ".json": "json", ".md": "markdown", ".html": "xml", ".htm": "xml",
    ".css": "css", ".scss": "scss", ".sh": "bash", ".zsh": "bash", ".bash": "bash", ".yml": "yaml", ".yaml": "yaml",
    ".toml": "ini", ".ini": "ini", ".cfg": "ini", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin",
    ".swift": "swift", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".cs": "csharp", ".rb": "ruby",
    ".php": "php", ".sql": "sql", ".xml": "xml", ".svg": "xml", ".lua": "lua", ".gd": "gdscript", ".glsl": "glsl",
    ".vue": "xml", ".dockerfile": "dockerfile", ".txt": "plaintext", ".log": "plaintext", ".csv": "plaintext",
}


class PathError(Exception):
    pass


def resolve(root, rel):
    root_r = os.path.realpath(root)
    p = os.path.realpath(os.path.join(root_r, (rel or "").lstrip("/")))
    if p != root_r and not p.startswith(root_r.rstrip(os.sep) + os.sep):   # 뿌리가 「/」(Mac 전체)여도
        raise PathError("프로젝트 밖 경로입니다")
    return p


def listdir(root, rel):
    p = resolve(root, rel)
    if not os.path.isdir(p):
        raise PathError("폴더가 아닙니다")
    items = []
    with os.scandir(p) as it:
        for e in it:
            if e.name in (".DS_Store",):
                continue
            try:
                st = e.stat(follow_symlinks=True)
                isdir = e.is_dir(follow_symlinks=True)
            except OSError:
                continue
            items.append({"name": e.name, "dir": isdir, "size": 0 if isdir else st.st_size, "mtime": st.st_mtime,
                          "hidden": e.name.startswith(".")})
    items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    root_r = os.path.realpath(root)
    return {"path": os.path.relpath(p, root_r) if p != root_r else "", "items": items[:3000],
            "truncated": len(items) > 3000}


def kind_of(path):
    mt, _ = mimetypes.guess_type(path)
    ext = os.path.splitext(path)[1].lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".avif"):
        return "image", mt or "image/png"
    if ext == ".svg":
        return "svg", "image/svg+xml"
    if ext == ".pdf":
        return "pdf", "application/pdf"
    if ext in (".mp4", ".webm", ".mov"):
        return "video", mt or "video/mp4"
    if ext in (".mp3", ".wav", ".ogg", ".flac", ".m4a"):
        return "audio", mt or "audio/mpeg"
    return "file", mt or "application/octet-stream"


def is_text(path, sample=None):
    try:
        if sample is None:
            with open(path, "rb") as f:
                sample = f.read(8192)
        if b"\0" in sample:
            return False
        sample.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start > len(sample) - 4   # 잘린 다바이트 글자만 문제면 글로 본다
    except OSError:
        return False


def read(root, rel):
    p = resolve(root, rel)
    if not os.path.isfile(p):
        raise PathError("파일이 아닙니다")
    st = os.stat(p)
    kind, mt = kind_of(p)
    out = {"path": rel, "size": st.st_size, "mtime": st.st_mtime, "kind": kind, "mime": mt}
    if kind in ("file", "svg") and is_text(p):
        with open(p, "rb") as f:
            data = f.read(TEXT_MAX)
        out["kind"] = "text"
        out["text"] = data.decode("utf-8", "replace")
        out["truncated"] = st.st_size > TEXT_MAX
        ext = os.path.splitext(p)[1].lower()
        base = os.path.basename(p).lower()
        out["lang"] = EXT_LANG.get(ext) or ("dockerfile" if base == "dockerfile" else
                                           "makefile" if base == "makefile" else "plaintext")
        if kind == "svg":
            out["svg"] = True
    return out


def _git(root, *args, timeout=10):
    r = subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=timeout)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def git_status(root):
    rc, out, err = _git(root, "rev-parse", "--show-toplevel")
    if rc != 0:
        return {"git": False}
    top = out.strip()
    rc, br, _ = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    rc, out, err = _git(root, "status", "--porcelain=v1", "-uall", "--", ".")
    files = []
    for line in out.splitlines()[:2000]:
        if len(line) < 4:
            continue
        x, y, name = line[0], line[1], line[3:]
        if " -> " in name:
            name = name.split(" -> ", 1)[1]
        name = name.strip('"')
        files.append({"x": x, "y": y, "path": name})
    rc, ahead, _ = _git(root, "rev-list", "--left-right", "--count", "@{u}...HEAD")
    ab = ahead.split() if rc == 0 else []
    rc, log, _ = _git(root, "log", "-8", "--pretty=format:%h\t%ar\t%s")
    rel_root = os.path.relpath(os.path.realpath(root), os.path.realpath(top))
    return {"git": True, "top": top, "branch": br.strip(), "files": files, "rel_root": "" if rel_root == "." else rel_root,
            "behind": int(ab[0]) if len(ab) == 2 else None, "ahead": int(ab[1]) if len(ab) == 2 else None,
            "log": [dict(zip(("hash", "when", "subject"), l.split("\t", 2))) for l in log.splitlines() if l]}


def git_diff(root, path=None, staged=False):
    st = git_status(root)
    if not st.get("git"):
        return {"git": False, "diff": ""}
    top = st["top"]
    args = ["diff", "--no-color", "--no-ext-diff", "-M"]
    if staged:
        args.append("--cached")
    if path:
        args += ["--", path]
    rc, out, err = _git(top, *args, timeout=20)
    if path and not out.strip():
        # 새 파일(추적 안 됨) — 내용 전체를 추가로 보여 준다
        full = os.path.join(top, path)
        if os.path.isfile(full) and is_text(full):
            with open(full, "rb") as f:
                data = f.read(400_000).decode("utf-8", "replace")
            out = "--- /dev/null\n+++ b/%s\n@@ 새 파일 @@\n" % path + "".join("+" + l + "\n" for l in data.splitlines())
    if len(out) > 1_500_000:
        out = out[:1_500_000] + "\n…(잘림)"
    return {"git": True, "diff": out}


_search_cache = {}


def file_index(root):
    c = _search_cache.get(root)
    if c and time.time() - c[0] < 30:
        return c[1]
    files = []
    rc, out, _ = (1, "", "")
    try:
        rc, out, _ = _git(root, "ls-files", "-co", "--exclude-standard", timeout=8)
    except Exception:
        rc = 1
    if rc == 0 and out:
        files = out.splitlines()[:50000]
    else:
        base = os.path.realpath(root)
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
            for f in fn:
                files.append(os.path.relpath(os.path.join(dp, f), base))
                if len(files) > 30000:
                    break
            if len(files) > 30000:
                break
    _search_cache[root] = (time.time(), files)
    return files


def search(root, q, limit=30):
    q = (q or "").lower().strip()
    files = file_index(root)
    if not q:
        return files[:limit]
    scored = []
    for f in files:
        fl = f.lower()
        base = fl.rsplit("/", 1)[-1]
        if q in base:
            s = 0 if base.startswith(q) else 1
        elif q in fl:
            s = 2
        else:
            # 글자 순서대로 들어 있으면 느슨하게
            i = 0
            for ch in fl:
                if i < len(q) and ch == q[i]:
                    i += 1
            if i < len(q):
                continue
            s = 3
        scored.append((s, len(f), f))
    scored.sort()
    return [f for _, _, f in scored[:limit]]
