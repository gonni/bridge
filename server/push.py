"""앱 푸시(Web Push) — 브라우저 탭을 닫아 두어도 휴대폰·컴퓨터에 「끝남·응답 필요·오류」 알림을 띄운다.

방식(설치할 것 없음, 표준 라이브러리만):
  · 브라우저(서비스 워커 web/sw.js)가 구독하면 푸시 서비스(Chrome = Google, Safari = Apple, Firefox = Mozilla)의 주소를 준다.
  · 알릴 일이 생기면 서버가 그 주소로 **빈 푸시**(본문 없음)를 보낸다 — VAPID 서명(ES256)만 붙인다.
    본문을 넣으려면 aes128gcm 암호화가 필요한데 표준 라이브러리에 AES-GCM이 없다. 그래서 내용은 푸시 서비스를 거치지 않고,
    서비스 워커가 깨어나 Bridge에서 직접 가져온다(/api/push/pull, 로그인 쿠키). 세션 제목 같은 내용이 Google·Apple로 가지 않는다.
  · 서명용 P-256 계산은 아래에 직접 구현(ECDSA, 키 생성). 열쇠는 ~/bridge-data/push/vapid.json(600).
  · 어느 탭이든 Bridge 화면을 보고 있으면(최근 40초 안에 화면이 보인다고 알림) 보내지 않는다.
iPhone·iPad는 Safari에서 「홈 화면에 추가」한 Bridge 앱에서 켜야 한다(iOS 16.4+ 제약).
"""
import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request

from . import config, i18n

DIR = os.path.join(config.DATA, "push")
_lock = threading.Lock()
_visible = {"t": 0.0}
VISIBLE_GRACE = 40

# ---------------------------------------------------------------- P-256
P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A = P - 3
B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,
     0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2:
        if (y1 + y2) % P == 0:
            return None
        lam = (3 * x1 * x1 + A) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    return x3, (lam * (x1 - x3) - y1) % P


def _mul(k, pt=G):
    r = None
    while k:
        if k & 1:
            r = _add(r, pt)
        pt = _add(pt, pt)
        k >>= 1
    return r


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _pub_bytes(d):
    x, y = _mul(d)
    return b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def sign(d, msg):
    """ECDSA P-256 / SHA-256 → r||s(64바이트, JWS 형식)"""
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = _mul(k)[0] % N
        if not r:
            continue
        s = pow(k, -1, N) * (z + r * d) % N
        if s:
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify(pub, msg, sig):
    """시험용 확인"""
    x, y = int.from_bytes(pub[1:33], "big"), int.from_bytes(pub[33:], "big")
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if not (0 < r < N and 0 < s < N):
        return False
    z = int.from_bytes(hashlib.sha256(msg).digest(), "big")
    w = pow(s, -1, N)
    pt = _add(_mul(z * w % N), _mul(r * w % N, (x, y)))
    return pt is not None and pt[0] % N == r


# ---------------------------------------------------------------- 저장
def _read(name, default):
    try:
        with open(os.path.join(DIR, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(name, obj):
    os.makedirs(DIR, mode=0o700, exist_ok=True)
    tmp = os.path.join(DIR, name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(DIR, name))


def keys():
    with _lock:
        k = _read("vapid.json", None)
        if not k or not k.get("d"):
            d = secrets.randbelow(N - 1) + 1
            k = {"d": "%064x" % d, "created": time.time()}
            _write("vapid.json", k)
        d = int(k["d"], 16)
        return d, _pub_bytes(d)


def public_key():
    return b64u(keys()[1])


def _sid_of(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


def subs():
    return _read("subs.json", {})


def subscribe(sub, label=""):
    ep = (sub or {}).get("endpoint") or ""
    u = urllib.parse.urlparse(ep)
    if u.scheme != "https" or not u.netloc:
        raise ValueError("구독 주소가 이상합니다")
    with _lock:
        db = _read("subs.json", {})
        sid = _sid_of(ep)
        db[sid] = {"endpoint": ep, "label": (label or "")[:80], "since": time.time(), "queue": [], "fails": 0}
        _write("subs.json", db)
    return sid


def unsubscribe(endpoint=None, sid=None):
    with _lock:
        db = _read("subs.json", {})
        db.pop(sid or _sid_of(endpoint or ""), None)
        _write("subs.json", db)


def seen_visible():
    """화면이 보이는 탭이 있다(net.js 가 5초마다 알림)"""
    _visible["t"] = time.time()


def _jwt(aud, d, pub):
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    sub = config.PUBLIC_URL if config.PUBLIC_URL.startswith("https://") else "mailto:bridge@localhost"
    body = b64u(json.dumps({"aud": aud, "exp": int(time.time()) + 12 * 3600, "sub": sub}).encode())
    msg = (head + "." + body).encode()
    return head + "." + body + "." + b64u(sign(d, msg))


def _send_one(sid, sub, d, pub):
    u = urllib.parse.urlparse(sub["endpoint"])
    aud = "%s://%s" % (u.scheme, u.netloc)
    req = urllib.request.Request(sub["endpoint"], data=b"", method="POST", headers={
        "TTL": "86400", "Urgency": "high", "Content-Length": "0",
        "Authorization": "vapid t=%s, k=%s" % (_jwt(aud, d, pub), b64u(pub))})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        print("push send", sid, type(e).__name__, e, flush=True)
        return 0


def notify(title, body="", url="", tag="", force=False):
    """구독한 모든 기기에 알림 하나. 화면을 보고 있으면 건너뜀(force = 시험 알림). → 보낸 기기 수"""
    if not force and time.time() - _visible["t"] < VISIBLE_GRACE:
        return 0
    with _lock:
        db = _read("subs.json", {})
        if not db:
            return 0
        item = {"id": secrets.token_hex(6), "ts": time.time(), "title": title[:120], "body": body[:300], "url": url, "tag": tag}
        for s in db.values():
            s["queue"] = ([x for x in s.get("queue", []) if time.time() - x["ts"] < 3600] + [item])[-10:]
        _write("subs.json", db)
    threading.Thread(target=_deliver, args=(list(db.keys()),), daemon=True).start()
    return len(db)


def _deliver(ids):
    d, pub = keys()
    for sid in ids:
        sub = subs().get(sid)
        if not sub:
            continue
        code = _send_one(sid, sub, d, pub)
        with _lock:
            db = _read("subs.json", {})
            s = db.get(sid)
            if not s:
                continue
            if code in (404, 410):           # 브라우저가 구독을 버림
                db.pop(sid, None)
                print("push drop", sid, code, flush=True)
            elif 200 <= code < 300:
                s["fails"], s["ok"] = 0, time.time()
            else:
                s["fails"] = s.get("fails", 0) + 1
                s["last_err"] = code
                print("push fail", sid, code, flush=True)
            _write("subs.json", db)


def pull(endpoint):
    """서비스 워커가 깨어나 가져가는 알림(가져가면 지움)"""
    with _lock:
        db = _read("subs.json", {})
        s = db.get(_sid_of(endpoint or ""))
        if not s:
            return []
        q, s["queue"] = s.get("queue", []), []
        _write("subs.json", db)
    return [x for x in q if time.time() - x["ts"] < 3600]


def public_list():
    return [{"id": k, "label": v.get("label") or "", "since": v.get("since"), "ok": v.get("ok"), "fails": v.get("fails", 0),
             "host": urllib.parse.urlparse(v["endpoint"]).netloc} for k, v in subs().items()]


# ---------------------------------------------------------------- 세션 사건 → 알림
TEXT = {"done": "끝났습니다", "ask": "응답을 기다립니다", "error": "오류로 멈췄습니다"}
_last = {}


def on_event(ev, project_name=lambda pid: ""):
    if ev.get("t") != "sess" or ev.get("quiet") or ev.get("why") not in TEXT:
        return
    sid, s = ev.get("sid"), ev.get("sess") or {}
    key = sid + ev["why"]
    if time.time() - _last.get(key, 0) < 5:
        return
    _last[key] = time.time()
    if not subs():
        return
    notify("%s — %s" % (s.get("title") or i18n.tr("세션"), i18n.tr(TEXT[ev["why"]])), project_name(s.get("project")) or "",
           url="#/s/%s" % sid, tag=sid)
