"""프로젝트의 HTML을 「그려진 화면」으로 미리 보기 — 밖에서(원격) 작업할 때 Mac의 파일을 브라우저로 바로 열어 볼 수 없어서.

  · 화면이 /api/preview-token 으로 그 폴더(프로젝트·세션 작업 폴더)의 열쇠를 받고, /p/<열쇠>/<경로> 를 iframe·새 탭으로 연다.
    경로 주소라서 페이지 안의 상대 경로(./style.css, ../img/a.png, ES 모듈)가 그대로 풀린다.
  · 이 주소의 응답에는 `Content-Security-Policy: sandbox allow-scripts …`(allow-same-origin 없음)를 붙인다 →
    페이지의 스크립트는 돌지만 Bridge 와 다른 출처(이름 없는 출처)로 취급되어 Bridge 쿠키·API 에 닿지 못한다.
    그래서 로그인 쿠키 대신 열쇠가 권한이다: 추측할 수 없는 값, 그 폴더 읽기만, TTL 동안만(쓸 때마다 늘어남), 서버가 다시 뜨면 모두 사라짐.
  · 점으로 시작하는 파일·폴더(.env · .git 등)는 내주지 않는다.
  · 이름 없는 출처에서는 localStorage·sessionStorage 가 예외를 던져 많은 페이지가 멈춘다 → HTML 에 메모리 대체품을 끼워 넣는다.
"""
import json
import mimetypes
import os
import secrets
import threading
import time

from . import config

TTL = 6 * 3600
_tokens = {}            # 열쇠 → {"root", "exp"}
_by_root = {}
_lock = threading.Lock()

CSP = ("sandbox allow-scripts allow-forms allow-modals allow-popups allow-pointer-lock allow-downloads; "
       "frame-ancestors 'self'")
SHIM = (b"<script>(function(){function M(){var d={};return{getItem:function(k){return Object.prototype.hasOwnProperty.call(d,k)?d[k]:null},"
        b"setItem:function(k,v){d[k]=String(v)},removeItem:function(k){delete d[k]},clear:function(){d={}},"
        b"key:function(i){return Object.keys(d)[i]||null},get length(){return Object.keys(d).length}}}"
        b"['localStorage','sessionStorage'].forEach(function(n){try{window[n].getItem('_')}catch(e){"
        b"try{Object.defineProperty(window,n,{value:M(),configurable:true})}catch(_){}}})})();</script>")
# 기획서 읽기 화면(web/js/plans.js)이 ?rv=1 로 열 때만 넣는다 — 이름 없는 출처라 바깥에서 문서 안을 만질 수 없어서, 문서 안에서 글자리를 찾아
# 칠하고 옮겨 간다. 받는 말: marks(칠할 글들) · go(그 글로 가기) · scroll(자리 되돌리기), 보내는 말: ready · hit(칠한 곳을 누름) · at(지금 자리).
# 글자·숫자만 남겨 견준다 — server/plandocs.py bare 와 같은 규칙
LOCATOR = r"""<script>(function(){
var P=window.parent;if(P===window)return;var ix=null,marks=[],W=/[\p{L}\p{N}]/u;
function say(o){o.bridge='doc';P.postMessage(o,'*')}
function build(){var s='',at=[],w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT,{acceptNode:function(n){
return /^(SCRIPT|STYLE|TEMPLATE|NOSCRIPT)$/.test(n.parentNode.nodeName)?NodeFilter.FILTER_REJECT:NodeFilter.FILTER_ACCEPT}}),n;
while((n=w.nextNode())){var t=n.data,i=0;while(i<t.length){var c=String.fromCodePoint(t.codePointAt(i));if(W.test(c)){var l=c.toLowerCase();for(var k=0;k<l.length;k++){s+=l[k];at.push([n,i,c.length])}}i+=c.length}}
return{s:s,at:at}}
function bare(q){return Array.from(q).filter(function(c){return W.test(c)}).join('').toLowerCase()}
function seen(r){var b=r.getClientRects();for(var i=0;i<b.length;i++)if(b[i].width&&b[i].height)return true;return false}
function find(q,head){if(!ix)ix=build();q=bare(q||'');if(!q)return null;var i=-1,first=null;
while((i=ix.s.indexOf(q,i+1))>=0){var a=ix.at[i],z=ix.at[i+q.length-1],r=document.createRange();r.setStart(a[0],a[1]);r.setEnd(z[0],z[1]+z[2]);
var h=a[0].parentElement;if(seen(r)&&(!head||h.closest('h1,h2,h3,h4,h5,h6')))return r;first=first||r}
if(first&&!seen(first))for(var e=first.startContainer.parentElement;e;e=e.parentElement)if(e.nodeName==='DETAILS')e.open=true;
return first}
function paint(name,rs){if(window.CSS&&CSS.highlights&&window.Highlight){if(rs.length)CSS.highlights.set(name,new Highlight(...rs));else CSS.highlights.delete(name)}}
addEventListener('message',function(e){if(e.source!==P||!e.data||e.data.bridge!=='rv')return;var d=e.data;
if(d.t==='marks'){marks=[];(d.list||[]).forEach(function(m){var r=find(m.q,m.head);if(r&&!m.head)marks.push([m.id,r])});paint('bridge-rv',marks.map(function(m){return m[1]}))}
else if(d.t==='go'){var r=find(d.q,d.head);if(r){paint('bridge-rv-on',[r]);var b=r.getBoundingClientRect();
if(!(window.CSS&&CSS.highlights)){var s=getSelection();s.removeAllRanges();s.addRange(r)}
r.startContainer.parentElement.scrollIntoView({block:b.height>innerHeight?'start':'center',behavior:'smooth'})}say({t:'went',ok:!!r})}
else if(d.t==='scroll')scrollTo({top:d.y||0,behavior:'instant'})});
addEventListener('click',function(e){for(var i=0;i<marks.length;i++){var b=marks[i][1].getClientRects();for(var k=0;k<b.length;k++)
if(e.clientX>=b[k].left&&e.clientX<=b[k].right&&e.clientY>=b[k].top&&e.clientY<=b[k].bottom){say({t:'hit',id:marks[i][0]});return}}});
var tm=0;addEventListener('scroll',function(){if(!tm)tm=setTimeout(function(){tm=0;say({t:'at',y:scrollY})},200)},{passive:true});
function ready(e){ix=null;say({t:'ready',done:!!e})}
addEventListener('load',ready);addEventListener('DOMContentLoaded',function(){var s=document.createElement('style');
s.textContent='::highlight(bridge-rv){background-color:rgba(255,196,0,.32);color:inherit}::highlight(bridge-rv-on){background-color:rgba(255,140,0,.6);color:inherit}';
document.head.appendChild(s);ready()})})();</script>""".encode("utf-8")
TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html", ".htm": "text/html",
         ".json": "application/json", ".wasm": "application/wasm", ".glb": "model/gltf-binary", ".gltf": "model/gltf+json",
         ".svg": "image/svg+xml", ".webmanifest": "application/manifest+json", ".map": "application/json", ".md": "text/plain",
         ".txt": "text/plain", ".csv": "text/plain", ".xml": "application/xml", ".ktx2": "image/ktx2", ".hdr": "application/octet-stream"}


class Denied(Exception):
    pass


# ---------- 파일 하나 링크(다른 기기로 보내기) — 고른 기간 동안, 서버가 다시 떠도 유지(DATA/filelinks.json)
LINKS = os.path.join(config.DATA, "filelinks.json")
TTLS = {"1h": 3600, "6h": 6 * 3600, "1d": 86400, "7d": 7 * 86400}
_files = None


def _flinks():
    global _files
    if _files is None:
        try:
            with open(LINKS, encoding="utf-8") as f:
                _files = json.load(f)
        except (OSError, ValueError):
            _files = {}
    now = time.time()
    for k in [k for k, v in _files.items() if v["exp"] < now]:
        _files.pop(k)
    return _files


def _flinks_save():
    tmp = LINKS + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(_files, f, ensure_ascii=False)
    os.replace(tmp, LINKS)


def grant_file(path, ttl="1d"):
    path = os.path.realpath(path)
    if not os.path.isfile(path):
        raise Denied("파일이 없습니다")
    sec = TTLS.get(ttl) or TTLS["1d"]
    with _lock:
        d = _flinks()
        tok = secrets.token_urlsafe(24)
        d[tok] = {"path": path, "exp": time.time() + sec, "created": time.time()}
        _flinks_save()
    return tok, d[tok]["exp"]


def file_links(path=None):
    with _lock:
        d = _flinks()
        rp = os.path.realpath(path) if path else None
        return [{"token": k, "path": v["path"], "name": os.path.basename(v["path"]), "exp": v["exp"], "created": v["created"]}
                for k, v in sorted(d.items(), key=lambda kv: -kv[1]["created"]) if not rp or v["path"] == rp]


def revoke_file(tok):
    with _lock:
        d = _flinks()
        hit = d.pop(tok, None)
        if hit:
            _flinks_save()
        return bool(hit)


def grant(root):
    """폴더 하나 열쇠(HTML 미리 보기) — 6시간, 쓸 때마다 늘어남, 메모리에만"""
    root = os.path.realpath(root)
    now = time.time()
    with _lock:
        for k in [k for k, v in _tokens.items() if v["exp"] < now]:
            _by_root.pop(_tokens.pop(k)["root"], None)
        tok = _by_root.get(root)
        if tok and tok in _tokens:
            _tokens[tok]["exp"] = now + TTL
            return tok
        tok = secrets.token_urlsafe(24)
        _tokens[tok] = {"root": root, "exp": now + TTL}
        _by_root[root] = tok
        return tok


def resolve(tok, rel):
    """열쇠와 경로 → 내줄 파일의 실제 경로. 안 되면 Denied."""
    now = time.time()
    with _lock:
        f = _flinks().get(tok)
        if f:      # 파일 하나 링크 — 그 파일 이름으로만 열린다(같은 폴더의 다른 파일은 안 됨), 기간을 늘리지 않음
            if (rel or "") not in ("", os.path.basename(f["path"])) or not os.path.isfile(f["path"]):
                raise Denied("파일이 없습니다")
            return f["path"]
        t = _tokens.get(tok)
        if not t or t["exp"] < now:
            raise Denied("미리 보기 열쇠가 만료됐습니다 — Bridge 화면에서 다시 여세요")
        t["exp"] = now + TTL
        root = t["root"]
    parts = [p for p in (rel or "").split("/") if p not in ("", ".")]
    if any(p == ".." or p.startswith(".") for p in parts):
        raise Denied("내줄 수 없는 경로입니다")
    p = os.path.realpath(os.path.join(root, *parts))
    if p != root and not p.startswith(root + os.sep):
        raise Denied("폴더 밖 경로입니다")
    if os.path.isdir(p):
        p = os.path.join(p, "index.html")
    if not os.path.isfile(p):
        raise Denied("파일이 없습니다")
    return p


def ctype(path):
    ext = os.path.splitext(path)[1].lower()
    t = TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"
    if t.startswith("text/") or t in ("application/json", "application/xml", "image/svg+xml", "application/manifest+json"):
        t += "; charset=utf-8"
    return t


def html_bytes(path, locate=False):
    """HTML 본문 + 저장소 대체품(맨 앞 <head> 바로 뒤, 없으면 맨 앞). locate = 글자리 찾기(LOCATOR)도"""
    with open(path, "rb") as f:
        data = f.read()
    add = SHIM + LOCATOR if locate else SHIM
    low = data[:4096].lower()
    i = low.find(b"<head")
    if i >= 0:
        j = low.find(b">", i)
        if j >= 0:
            return data[:j + 1] + add + data[j + 1:]
    i = low.find(b"<!doctype")
    if i >= 0:
        j = low.find(b">", i)
        if j >= 0:
            return data[:j + 1] + add + data[j + 1:]
    return add + data


_latest = {}


def latest_mtime(path, limit=3000):
    """이 파일이 든 폴더 아래에서 가장 최근에 바뀐 시각(자동 새로 고침용) — 점 폴더·node_modules 는 건너뜀, 1초 캐시"""
    d = os.path.dirname(path)
    hit = _latest.get(d)
    now = time.time()
    if hit and now - hit[0] < 1.0:
        return hit[1]
    best, n = 0.0, 0
    for dp, dn, fn in os.walk(d):
        dn[:] = [x for x in dn if not x.startswith(".") and x not in ("node_modules", "__pycache__")]
        for f in fn:
            if f.startswith("."):
                continue
            try:
                best = max(best, os.stat(os.path.join(dp, f)).st_mtime)
            except OSError:
                pass
            n += 1
            if n >= limit:
                break
        if n >= limit:
            break
    if len(_latest) > 200:
        _latest.clear()
    _latest[d] = (now, best)
    return best
