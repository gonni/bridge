"""프로젝트에서 만든 기획서(HTML) 찾기 — 프로젝트 창 「기획서」 칸과 읽기·검토 화면(web/js/plans.js)이 쓴다.

기획서는 대개 docs/ 아래 HTML 한 장(또는 폴더/index.html)이고, 대화에서 바로 쓰거나 만드는 스크립트가 굽는다.
그래서 대화 기록의 Write 만 보지 않고 폴더를 훑어 <title> 로 가른다:
  plan  제목·이름에 기획·계획·설계·제안·시안… 이 있거나, 사용자가 기획 문서로 지정한 것
  doc   보고서·검토·조사… 이거나 docs/ 같은 문서 폴더에 있는 것
  page  그 밖(앱 화면·시험 자료 등)
글 뽑기(text)는 검토(server/planreview.py)에 넘길 본문 — 화면에 보이는 글만, 절 제목·표·목록 모양을 남긴다.
"""
import hashlib
import html
import os
import re
import threading
import time
from html.parser import HTMLParser

from . import projinfo, store, transcript

EXT = (".html", ".htm")
MAX_DEPTH = 7
MAX_SEC = 4.0                # 아주 큰 폴더에서 화면이 멈추지 않게
MAX_DOCS = 400
HEAD_BYTES = 200000          # <title> 을 찾으려고 읽는 앞부분
SKIP = projinfo.SKIP_DIRS | {"fixtures", "Pods", "DerivedData", "site-packages", "coverage", "storybook-static"}

_ko_plan = r"기획|계획|설계|제안|개선안|시안|로드맵|명세|요구 ?사항|전략"
_en_plan = r"plans?|planning|proposals?|specs?|specification|(?:re)?design|roadmap|prd|gdd|brief|concept|monetization|strategy"
_en_doc = r"reports?|reviews?|analysis|audit|summary|research|study|comparison"
PLAN = re.compile(r"%s|(?<![a-z])(?:%s)(?![a-z])" % (_ko_plan, _en_plan), re.I)
DOC = re.compile(r"보고|검토|진단|조사|분석|검수|비교|현황|정리|(?<![a-z])(?:%s)(?![a-z])" % _en_doc, re.I)
TEMPLATE = re.compile(r"\{\{|__[A-Z]+__|<%")
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
H1 = re.compile(r"<h1[^>]*>(.*?)</h1>", re.S | re.I)

_lock = threading.Lock()
_titles = {}                 # 경로 → (mtime, size, 제목)
_texts = {}                  # 경로 → (mtime, size, 뽑은 글)


class NotPlan(LookupError):
    """기획서로 열 수 없는 경로."""


# ---------- 찾기 ----------

def _title(path, st):
    hit = _titles.get(path)
    if hit and hit[:2] == (st.st_mtime, st.st_size):
        return hit[2]
    try:
        with open(path, "rb") as f:
            s = f.read(HEAD_BYTES).decode("utf-8", "ignore")
    except OSError:
        return ""
    m = TITLE.search(s)
    t = m.group(1) if m else ""
    if not t.strip():
        m = H1.search(s)
        t = re.sub(r"<[^>]+>", " ", m.group(1)) if m else ""
    t = re.sub(r"\s+", " ", html.unescape(t)).strip()[:200]
    if len(_titles) > 5000:
        _titles.clear()
    _titles[path] = (st.st_mtime, st.st_size, t)
    return t


def kind_of(rel, title):
    """plan | doc | page — 제목이 가장 믿을 만하고, 없으면 파일(폴더) 이름."""
    parts = rel.split("/")
    stem = os.path.splitext(parts[-1])[0]
    name = parts[-2] if stem.lower() == "index" and len(parts) > 1 else stem
    if not title or TEMPLATE.search(title) or stem.endswith(".tpl") or stem == "template":
        return "page"
    if PLAN.search(title) or PLAN.search(name):
        return "plan"
    if DOC.search(title) or DOC.search(name) or any(x.lower() in projinfo.PLAN_DIRS for x in parts[:-1]):
        return "doc"
    return "page"


def _walk(root, others):
    """root 아래 HTML 파일 — 다른 프로젝트로 등록된 하위 폴더는 그쪽 것이라 건너뛴다."""
    t0, out = time.time(), []
    for dp, dn, fn in os.walk(root):
        depth = dp[len(root):].count(os.sep)
        if depth >= MAX_DEPTH or time.time() - t0 > MAX_SEC:
            dn[:] = []
        dn[:] = [d for d in dn if d not in SKIP and not d.startswith(".") and os.path.join(dp, d) not in others]
        out += [os.path.join(dp, f) for f in fn if f.lower().endswith(EXT) and not f.startswith(".")]
    return out


def _rank(d):
    return not d["pinned"], not any(x.lower() in projinfo.PLAN_DIRS for x in d["rel"].split("/")[:-1]), d["rel"].count("/")


def find(p):
    """[{path, rel, title, kind, mtime, size, pinned, copies}] — 지정한 것 먼저, 그다음 최근 고친 순."""
    root = os.path.realpath(p["path"])
    if not os.path.isdir(root):
        return []
    others = {os.path.realpath(x["path"]) for x in store.projects() if x["id"] != p["id"]} - {root}
    pinned = {os.path.realpath(projinfo._abs(root, x)) for x in p.get("plan_docs") or []}
    seen = {}
    for path in _walk(root, others):
        try:
            st = os.stat(path)
        except OSError:
            continue
        rel = projinfo._rel(root, path)
        title = _title(path, st)
        pin = path in pinned
        d = {"path": path, "rel": rel, "title": title or os.path.basename(path), "kind": "plan" if pin else kind_of(rel, title),
             "mtime": st.st_mtime, "size": st.st_size, "pinned": pin}
        # 같은 제목의 문서는 사본(보기 폴더에 복사한 것 · 굽기 전 원본)으로 보고 하나만 — 지정한 것, 문서 폴더, 얕은 경로 순. 앱 화면은 판마다 제목이 같아 묶지 않는다
        k = title if d["kind"] != "page" else path
        old = seen.get(k)
        if old is None:
            seen[k] = dict(d, copies=[])
        elif _rank(d) < _rank(old):
            seen[k] = dict(d, copies=old["copies"] + [old["rel"]])
        else:
            old["copies"].append(rel)
    out = list(seen.values())
    out.sort(key=lambda d: (not d["pinned"], -d["mtime"]))
    return out[:MAX_DOCS]


def resolve(p, rel):
    """프로젝트 안 HTML 의 실제 경로. 밖이거나 HTML 이 아니면 NotPlan."""
    root = os.path.realpath(p["path"])
    path = os.path.realpath(os.path.join(root, str(rel or "")))
    if not path.startswith(root + os.sep) or not path.lower().endswith(EXT):
        raise NotPlan("이 프로젝트의 HTML 문서가 아닙니다")
    if not os.path.isfile(path):
        raise NotPlan("파일이 없습니다")
    return path


def origins(p, docs):
    """{rel: {"sid", "title"}} — 문서를 처음 다룬(쓰거나 명령에 적은) 대화. 대화 기록을 읽으므로 처음에는 몇 초 걸린다."""
    sess = [s for s in store.sessions() if s.get("project") == p["id"]]
    names = []                                         # (문서에서 찾을 끝 경로, rel)
    for d in docs:
        parts = d["rel"].split("/")
        # index.html 은 이름만으로 가릴 수 없다 — 폴더 이름까지
        names.append(("/".join(parts[-2:]) if parts[-1].lower().startswith("index.") and len(parts) > 1 else parts[-1], d["rel"]))
    out = {}
    for s in sess:
        tp = transcript.find(s["id"], s.get("cwd") or p["path"])
        c = tp and projinfo._scan_writes(tp)
        if not c:
            continue
        for tok, ts in list(c["html"].items()):
            for name, rel in names:
                if tok == name or tok.endswith("/" + name):
                    if rel not in out or ts < out[rel]["first"]:
                        out[rel] = {"sid": s["id"], "title": s.get("title") or "", "first": ts}
    return out


# ---------- 글 뽑기 ----------

class _Text(HTMLParser):
    DROP = {"script", "style", "template", "noscript", "head"}
    BLOCK = {"p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "ul", "ol", "dl", "dt", "dd", "table", "figure", "figcaption",
             "blockquote", "pre", "details", "summary", "form", "hr", "br", "address"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.drop, self.svg = [], 0, 0

    def handle_starttag(self, tag, attrs):
        if tag in self.DROP:
            self.drop += 1
        if self.drop:
            return
        if tag == "svg":
            self.svg += 1
            if self.svg == 1:
                self.out.append("\n[도식: ")
        elif self.svg:
            if tag in ("text", "tspan"):
                self.out.append(" ")
        elif re.fullmatch(r"h[1-6]", tag):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "tr":
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag == "img":
            alt = (dict(attrs).get("alt") or "").strip()
            self.out.append(" [그림%s] " % (": " + alt[:200] if alt else ""))
        elif tag in ("iframe", "video", "canvas"):
            self.out.append(" [움직이는 화면] ")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag in self.DROP or tag == "svg":
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in self.DROP:
            self.drop = max(0, self.drop - 1)
        elif self.drop:
            return
        elif tag == "svg":
            self.svg = max(0, self.svg - 1)
            if not self.svg:
                self.out.append("]\n")
        elif not self.svg and (tag in self.BLOCK or re.fullmatch(r"h[1-6]", tag)):
            self.out.append("\n")
        elif len(self.out) > 1 and self.out[-2].startswith("\n\n#") and re.fullmatch(r"\s*\d+\.?", self.out[-1]):
            self.out.append(" ")               # <h2><span>1</span>질문</h2> — 번호와 제목이 붙지 않게

    def handle_data(self, data):
        if not self.drop:
            self.out.append(re.sub(r"\s+", " ", data))


def extract(src):
    x = _Text()
    # 닫지 않은 <head> 가 본문까지 삼키지 않게: head 안의 script·style 만 버리고 <body> 부터 읽는다
    m = re.search(r"<body\b[^>]*>", src, re.I)
    x.feed(src[m.end():] if m else src)
    x.close()
    s = "".join(x.out)
    s = re.sub(r"\[도식:\s*\]", "[그림]", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" ?\n ?", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def text(path):
    """(본문 글, 지문) — 지문은 글의 것이라 꾸밈만 바뀌면 검토가 낡지 않는다."""
    st = os.stat(path)
    hit = _texts.get(path)
    if not hit or hit[:2] != (st.st_mtime, st.st_size):
        with open(path, encoding="utf-8", errors="replace") as f:
            s = extract(f.read())
        hit = (st.st_mtime, st.st_size, s, hashlib.sha1(s.encode("utf-8")).hexdigest()[:16])
        with _lock:
            if len(_texts) > 60:
                _texts.clear()
            _texts[path] = hit
    return hit[2], hit[3]


# ---------- 인용 맞춰 보기 — 화면 쪽 찾기(server/preview.py LOCATOR)와 같은 규칙: 글자·숫자만 남겨 견준다 ----------

def bare(s):
    return "".join(c.lower() for c in s if c.isalnum())


def anchor(quote, hay, least=6):
    """quote 가운데 본문(hay = bare(본문))에 실제로 있는 조각. 줄임표로 이은 인용은 가장 긴 조각. 없으면 ""."""
    q = (quote or "").strip()
    if len(bare(q)) >= least and bare(q) in hay:
        return q
    for x in sorted(re.split(r"…|\.{3}|\n|\|", q), key=len, reverse=True):
        x = x.strip()
        if len(bare(x)) >= max(least, 8) and bare(x) in hay:
            return x
    return ""
