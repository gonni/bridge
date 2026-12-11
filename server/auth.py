"""로그인 — 비밀번호(scrypt 해시만 저장) + 30일 쿠키, 실패 횟수 제한, Mac에서만 만드는 1회용 로그인 링크.

이 서비스는 Mac에서 명령을 실행하는 에이전트를 조종하므로 인터넷으로 열리는 문은 비밀번호 하나뿐이다.
- 비밀번호 원문은 어디에도 남기지 않는다(auth.json 은 해시, 600).
- 쿠키 토큰도 서버에는 해시로만 둔다.
- 1회용 링크(bin/bridge login-link)는 Mac 셸에서만 만들 수 있다 — 비밀번호를 잊었을 때·처음 설정할 때.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from . import config

_lock = threading.Lock()
COOKIE = "bridge_s"
_fail_ip = {}      # ip -> [시각…]
_fail_all = []


def _file(name):
    return os.path.join(config.DATA, name)


def _read(name, default):
    try:
        with open(_file(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write(name, obj):
    p = _file(name)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, p)
    os.chmod(p, 0o600)


# ---------- 비밀번호 ----------

def _hash_pw(pw, salt=None, n=2 ** 15, r=8, p=1):
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)
    return "scrypt$%d$%d$%d$%s$%s" % (n, r, p, salt.hex(), h.hex())


def has_password():
    return bool(_read("auth.json", {}).get("hash"))


def set_password(pw):
    if len(pw) < 10:
        raise ValueError("비밀번호는 10자 이상이어야 합니다")
    with _lock:
        _write("auth.json", {"hash": _hash_pw(pw), "updated": time.time()})


def check_password(pw):
    rec = _read("auth.json", {})
    h = rec.get("hash")
    if not h or not pw:
        return False
    try:
        _, n, r, p, salt, want = h.split("$")
        got = _hash_pw(pw, bytes.fromhex(salt), int(n), int(r), int(p)).split("$")[-1]
    except Exception:
        return False
    return hmac.compare_digest(got, want)


# ---------- 실패 제한 ----------

def login_blocked(ip):
    now = time.time()
    with _lock:
        lst = [t for t in _fail_ip.get(ip, []) if now - t < 900]
        _fail_ip[ip] = lst
        _fail_all[:] = [t for t in _fail_all if now - t < 3600]
        if len(lst) >= 6:
            return "로그인 실패가 많아 15분 동안 막혔습니다"
        if len(_fail_all) >= 30:
            return "전체 로그인 실패가 많아 1시간 동안 막혔습니다(Mac에서 bin/bridge login-link 로 들어올 수 있습니다)"
    return None


def note_fail(ip):
    now = time.time()
    with _lock:
        _fail_ip.setdefault(ip, []).append(now)
        _fail_all.append(now)
    _log("login-fail ip=%s" % ip)


def _log(msg):
    try:
        with open(os.path.join(config.DATA, "logs", "auth.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


# ---------- 쿠키 세션 ----------

def _th(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def new_session(ip, ua, how):
    tok = secrets.token_urlsafe(32)
    with _lock:
        db = _read("tokens.json", {})
        now = time.time()
        db = {k: v for k, v in db.items() if now - v.get("last", 0) < config.SESSION_DAYS * 86400}
        db[_th(tok)] = {"created": now, "last": now, "ip": ip, "ua": (ua or "")[:160], "how": how}
        _write("tokens.json", db)
    _log("login ok ip=%s how=%s ua=%s" % (ip, how, (ua or "")[:80]))
    return tok


_touch_cache = {}


def check_token(tok):
    if not tok:
        return False
    k = _th(tok)
    now = time.time()
    c = _touch_cache.get(k)
    if c and now - c < 60:
        return True
    with _lock:
        db = _read("tokens.json", {})
        rec = db.get(k)
        if not rec or now - rec.get("last", 0) > config.SESSION_DAYS * 86400:
            _touch_cache.pop(k, None)
            return False
        rec["last"] = now
        _write("tokens.json", db)
    _touch_cache[k] = now
    return True


def drop_token(tok):
    with _lock:
        db = _read("tokens.json", {})
        db.pop(_th(tok or ""), None)
        _write("tokens.json", db)
    _touch_cache.pop(_th(tok or ""), None)


def drop_all():
    with _lock:
        _write("tokens.json", {})
    _touch_cache.clear()
    _log("logout-all")


def token_count():
    return len(_read("tokens.json", {}))


# ---------- 1회용 로그인 링크 ----------

def make_magic(minutes=10):
    tok = secrets.token_urlsafe(24)
    with _lock:
        db = _read("magic.json", {})
        now = time.time()
        db = {k: v for k, v in db.items() if v > now}
        db[_th(tok)] = now + minutes * 60
        _write("magic.json", db)
    return tok


def use_magic(tok):
    with _lock:
        db = _read("magic.json", {})
        exp = db.pop(_th(tok or ""), None)
        _write("magic.json", db)
    return bool(exp and exp > time.time())
