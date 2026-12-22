"""「안전한 rm」 판별 — 「모두 허용」 세션에서 CLI가 안전 확인으로 따로 묻는 rm 을 Bridge가 대신 허용해도 되는지.

Claude Code CLI는 권한 우회(bypassPermissions)에서도 `bash -c '… rm …'`처럼 따옴표 안 스크립트의 rm 을 검사할 수 없으면
can_use_tool 로 묻는다(decision_reason_type = safetyCheck, 허용 규칙으로는 끌 수 없음).
여기서는 명령 글에서 rm 을 모두 찾아, **대상이 전부 고정 경로이고 /tmp 나 프로젝트 폴더 안**일 때만 True 를 돌려준다.
조금이라도 알 수 없으면 False — 그때는 지금처럼 사람에게 묻는다(잘못 허용하는 것보다 한 번 더 묻는 쪽).

허용하지 않는 것: 변수·$( )·`…`·~·.. ·중괄호·역슬래시가 섞인 대상, 뿌리 폴더 자체(/tmp, 프로젝트 폴더)나 그 바로 아래 전체(/tmp/*),
.git, 폴더 밖을 가리키는 심볼릭 링크, 어디로 가는지 알 수 없는 cd·source·eval 이 있는 명령의 상대 경로.
(CLI가 이 확인을 띄우는 흔한 까닭이 `source env.sh` 다 — 그래서 그런 명령에서는 절대 경로 대상만 통과한다.)
"""
import os
import re

TMP_ROOTS = ("/tmp", "/private/tmp")
REASON = re.compile(r"\bruns rm\b.*could not be checked", re.I)

_RM = re.compile(r"(?<![\w.\-])rm(?![\w.\-])")              # /bin/rm 도 잡는다(경로 속 「rm」 낱말도 잡히지만 그건 묻는 쪽으로 기운다)
_CD = re.compile(r"(?<![\w./\-])(?:cd|pushd)(?![\w.\-])([^;&|\n()`]*)")
_SOURCE = re.compile(r"(?<![\w./\-])(?:source|eval)(?![\w.\-])|(?:^|[;&|(\s'\"])\.\s+\S")
_REDIR = re.compile(r"\d*>>?\s*(?:/dev/null|&\d)|\d*<\s*/dev/null")
_END = re.compile(r"[;&|\n()`]")
_OPT = re.compile(r"^-(?:[rRfvdiI]+|-|-force|-recursive|-verbose)$")
_PATH = re.compile(r"^[A-Za-z0-9_./+@%=,:\-]*$")          # 마지막 낱말만 * ? 허용(아래에서 따로)
_LAST = re.compile(r"^[A-Za-z0-9_.+@%=,:\-*?]+$")


def _tokens(seg):
    """rm 뒤 글 → 낱말들. 따옴표로 통째 감싼 낱말은 벗기고, 끝에 붙은 닫는 따옴표(bash -c '…' 의 끝)에서 멈춘다."""
    out = []
    for t in seg.split():
        if len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0]:
            t = t[1:-1]
            if not t or '"' in t or "'" in t:
                return None
            out.append(t)
            continue
        if t[-1] in "\"'":
            t = t[:-1]
            if '"' in t or "'" in t:
                return None
            if t:
                out.append(t)
            break
        if '"' in t or "'" in t:
            return None
        out.append(t)
    return out


def _fixed(p):
    if not p or p.startswith("-") or not _PATH.match(p.replace("*", "").replace("?", "")):
        return False
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or ".." in parts:
        return False
    if any(("*" in x or "?" in x) for x in parts[:-1]) or not _LAST.match(parts[-1]):
        return False
    return True


def _inside(path, roots):
    """path(진짜 경로)가 뿌리들 가운데 하나의 **안쪽**(뿌리 자체는 아님)이면 (뿌리, 뿌리 아래 낱말들)"""
    for r in roots:
        if path.startswith(r + "/"):
            return r, [x for x in path[len(r) + 1:].split("/") if x]
    return None, None


def _target_ok(t, bases, roots, proj_roots):
    """대상 t 를 가능한 모든 현재 폴더(bases)에서 풀어 봐도 뿌리 안이어야 한다."""
    if not _fixed(t):
        return False
    glob = "*" in t or "?" in t
    cands = [t] if t.startswith("/") else [os.path.join(b, t) for b in bases]
    if not cands:
        return False
    for c in cands:
        c = os.path.normpath(c)
        parent, name = os.path.split(c)
        real_parent = os.path.realpath(parent)
        root, below = _inside(real_parent + "/" + name, roots)
        if root is None:
            return False
        if glob and len(below) < 2:               # /tmp/* · 프로젝트/* 처럼 뿌리 바로 아래 전체
            return False
        if root in proj_roots and below[0] == ".git":
            return False
        if not glob and os.path.islink(c):        # 링크 자체를 지우는 건 괜찮지만, 끝에 / 가 붙으면 가리키는 곳을 지운다
            if t.endswith("/") and _inside(os.path.realpath(c) + "/x", roots)[0] is None:
                return False
    return True


_ROOTISH = re.compile(r"^(?:|~|\$HOME|\$\{HOME\}|/(?:Users|Volumes)(?:/[^/]+)?"
                      r"|/(?:System|Library|Applications|usr|bin|sbin|etc|var|private|opt|cores|dev|tmp))$")


def catastrophic(cmd):
    """「모두 허용」 자동 허용에서도 사람에게 물을 rm — 대상이 뿌리 경로(/ · ~ · $HOME · /Users[/이름] · /Volumes/디스크 ·
    /System 같은 시스템 폴더, 또는 그 바로 아래 전체 /*)를 글자 그대로 가리킬 때만. 까닭 문자열, 아니면 None.
    (변수·$( ) 로 만들어지는 대상은 보지 않는다 — 그것까지 묻는 것이 CLI의 안전 확인이고, 이 함수는 그것을 대신 허용할 때의 마지막 보험)"""
    if not isinstance(cmd, str):
        return None
    for m in _RM.finditer(cmd):
        rest = cmd[m.end():m.end() + 4000]
        e = _END.search(rest)
        for t in (rest[:e.start()] if e else rest).split():
            t = t.strip("\"'")
            if not t or t.startswith("-"):
                continue
            n = t
            while True:                       # 끝의 / · /* · /. 을 벗겨 뿌리만 남긴다
                for suf in ("/*", "/.", "/"):
                    if n.endswith(suf):
                        n = n[:-len(suf)]
                        break
                else:
                    break
            if _ROOTISH.match(n):
                return "뿌리 경로를 지우는 rm: %s" % t[:60]
    return None


def rm_parts(cmd, limit=160):
    """명령 속 rm 부분들(「rm -f a b」)만 이어 붙인 짧은 글 — 자동 허용 흔적에 보일 설명. rm 이 없으면 빈 글."""
    out = []
    for m in _RM.finditer(cmd or ""):
        rest = cmd[m.end():m.end() + 400]
        e = re.search(r"[;&|\n]", rest)            # $( ) 대상은 그대로 보이게 — 괄호에서 끊지 않는다
        out.append(("rm" + (rest[:e.start()] if e else rest)).strip().rstrip("'\""))
    return " · ".join(" ".join(x.split()) for x in out)[:limit]


def check(cmd, cwd="", project=""):
    """(허용해도 되는가, 까닭). cwd = 세션 작업 폴더, project = 프로젝트 폴더."""
    if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 20000:
        return False, "명령을 읽을 수 없음"
    proj_roots = []
    for p in (project, cwd):
        if p and os.path.isabs(p):
            rp = os.path.realpath(p)
            if rp.count("/") >= 2 and rp not in proj_roots and rp != os.path.realpath(os.path.expanduser("~")):
                proj_roots.append(rp)                 # / 나 /Users 같은 얕은 폴더·홈 폴더는 프로젝트 뿌리로 치지 않는다
    roots = [os.path.realpath(r) for r in TMP_ROOTS]
    roots = sorted(dict.fromkeys(roots + proj_roots), key=len, reverse=True)   # 깊은 뿌리 먼저 — /tmp 아래에 있는 프로젝트도 프로젝트 규칙으로
    text = _REDIR.sub(" ", cmd)

    # 가능한 현재 폴더들: 세션 폴더에서 시작해 cd 를 차례로 따라간다. 알 수 없는 cd 가 하나라도 있으면 상대 경로는 못 믿는다.
    bases, known = [], True
    here = os.path.realpath(cwd) if cwd and os.path.isabs(cwd) else ""
    if here:
        bases.append(here)
    else:
        known = False
    for m in _CD.finditer(text):
        tk = _tokens(m.group(1))
        if not tk or len(tk) != 1 or not _PATH.match(tk[0]) or ".." in tk[0].split("/") or tk[0].startswith("-"):
            known = False
            break
        d = tk[0]
        nxt = [os.path.realpath(d)] if d.startswith("/") else [os.path.realpath(os.path.join(b, d)) for b in bases]
        for n in nxt:
            if n not in bases:
                bases.append(n)
    if _SOURCE.search(text):                          # 끌어온 스크립트·eval 이 폴더를 옮길 수 있다 — 상대 경로는 못 믿는다
        known = False
    if known:
        for b in bases:
            if b not in roots and _inside(b + "/x", roots)[0] is None:
                known = False                         # 뿌리 밖으로 나가는 cd 가 있다
                break

    found = []
    for m in _RM.finditer(text):
        rest = text[m.end():m.end() + 4000]
        if rest[:1] not in ("", " ", "\t"):
            return False, "rm 뒤를 읽을 수 없음"
        e = _END.search(rest)
        tk = _tokens(rest[:e.start()] if e else rest)
        if tk is None:
            return False, "rm 대상에 따옴표가 섞임"
        targets = [t for t in tk if not _OPT.match(t)]
        if not targets:
            return False, "rm 대상이 없음"
        for t in targets:
            if t.startswith("-"):
                return False, "모르는 rm 옵션 %s" % t[:20]
            if not t.startswith("/") and not known:
                return False, "현재 폴더를 알 수 없는 상대 경로 %s" % t[:60]
            if not _target_ok(t, bases, roots, proj_roots):
                return False, "/tmp·프로젝트 폴더 안의 고정 경로가 아님: %s" % t[:60]
            found.append(t)
    if not found:
        return False, "rm 을 찾지 못함"
    return True, "rm " + " ".join(found)[:200]
