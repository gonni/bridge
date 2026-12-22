"""한국어 정제 — Qwen4 답에 섞인 한자·간체자·가나·키릴 등 외국 문자 낱말을 한국어로 바꾼다.

신의눈(all_seeing_eye ase/llm.py `_han_clean`) 방식을 옮김:
  문장을 통째로 고치라고 하면 Qwen4가 같은 문장을 그대로 돌려준다(12-06 신의눈 실측) →
  섞인 낱말만 뽑아 「낱말 → 한국어」 대응표를 JSON 스키마(ko는 한글만 허용하는 정규식)로 받고, 바꿔 넣기는 코드가 한다.
  못 고친 낱말이 남으면 한 번 더 묻는다. 「기(起)」처럼 한글 뒤 괄호에 단 한자는 바꾸면 「기(기)」가 되므로 겹친 괄호를 뺀다.
코드 블록(```)·인라인 코드(`…`)·URL은 건드리지 않는다. 그리스 문자(μ·Δ·π)는 코딩 글에서 제대로 쓰이므로 잡지 않는다.
결과는 세션마다 원문 지문(sha1) → 고친 글로 `~/bridge-data/kofix/<sid>.json`에 남겨, 다시 열어도 정제본을 보인다.
"""
import json
import os
import re
import threading
import urllib.request

from . import config, llmroute, llmstate, qwenuse





# 한자(통합·확장 A·호환)·가나·키릴·아랍·히브리·태국·데바나가리 — 한국어 서술에 섞이면 안 되는 글자
RUN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3040-\u30ff\u0400-\u04ff\u0590-\u05ff\u0600-\u06ff\u0e00-\u0e7f\u0900-\u097f]+")   # 코드값으로 적는다 — 글자로 쓰면 정규화(NFC)로 호환 한자 U+F900이 U+8C48로 바뀌어 한글까지 잡힘
_PROTECT = re.compile(r"`[^`\n]+`|https?://\S+")
_FENCE = re.compile(r"^\s*(```|~~~)")

SYS = """한국어 문장 속에 섞여 들어간 중국어(한자·간체자)·일본어·러시아어 등 외국 문자 낱말을 한국어로 옮깁니다.
items의 각 항목에는 섞인 낱말(word)과 그 낱말이 나온 문장(context)이 있습니다.
각 낱말을 문장 속 뜻에 맞는 한국어(한글) 낱말로 옮겨 ko에 적습니다. ko에는 한글·숫자·띄어쓰기만 씁니다(한자·가나 금지).
고유 이름이면 널리 쓰이는 한글 표기로 적습니다. 입력과 같은 순서로 모두 답합니다.
예) 认购 → 청약, закрыт → 닫혔다, 这么大的 → 이렇게 큰, 外围 → 주변, 能力 → 능력, 每一步 → 각 단계, 不正确 → 틀린, 上是 → 상으로"""
SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {
    # ko에 정규식 제한 — 없으면 고집스러운 낱말을 그대로 돌려준다(신의눈 12-06 실측)
    "type": "object", "properties": {"word": {"type": "string"},
                                     "ko": {"type": "string", "pattern": "^[가-힣0-9A-Za-z ·]{1,40}$"}},
    "required": ["word", "ko"]}}}, "required": ["items"]}

_lock = threading.Lock()


def count(text):
    return sum(len(RUN.findall(_PROTECT.sub(" ", ln))) for ln in _prose_lines(text or ""))


def _prose_lines(text):
    """코드 블록 밖의 줄."""
    fence = False
    for ln in text.split("\n"):
        if _FENCE.match(ln):
            fence = not fence
            continue
        if not fence:
            yield ln


def _words(text):
    """(낱말, 문맥 줄) — 코드·URL 밖에서만."""
    out = {}
    for ln in _prose_lines(text):
        for w in RUN.findall(_PROTECT.sub(" ", ln)):
            out.setdefault(w, ln.strip()[:300])
    return out


def _replace(text, mapping):
    lines, fence = [], False
    for ln in text.split("\n"):
        if _FENCE.match(ln):
            fence = not fence
            lines.append(ln)
            continue
        if fence or not RUN.search(ln):
            lines.append(ln)
            continue
        # 보호 구간(코드·URL)은 그대로, 나머지에서만 바꾼다
        parts, pos = [], 0
        for m in _PROTECT.finditer(ln):
            parts.append(("t", ln[pos:m.start()]))
            parts.append(("p", m.group(0)))
            pos = m.end()
        parts.append(("t", ln[pos:]))
        new = ""
        for kind, s in parts:
            if kind == "t":
                t = RUN.sub(lambda m: mapping.get(m.group(0), m.group(0)), s)
                if t != s:
                    t = re.sub(r"([가-힣]+)\s*\(\s*\1\s*\)", r"\1", t)   # 「기(起)」 → 「기(기)」 → 「기」
                    t = re.sub(r"(?<=\S) {2,}(?=\S)", " ", t)
                s = t
            new += s
        lines.append(new)
    return "\n".join(lines)


def _ask(batch):
    # 정제는 OpenAI 형식 로컬 모델로만 한다(낱말 단위 호출이 많다) — 설정의 「한국어 정제」 칸(server/llmroute.py)
    rt = llmroute.resolve("kofix", local_only=True)
    url = rt["url"]
    body = {"model": rt["model"], "temperature": 0.0, "max_tokens": 60 * len(batch) + 300,
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "system", "content": SYS},
                         {"role": "user", "content": json.dumps({"items": [{"word": w, "context": c} for w, c in batch]},
                                                                ensure_ascii=False)}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "kofix", "schema": SCHEMA}}}
    if rt.get("effort"):              # 추론이 늘 켜진 모델 — 짧게, 추론 몫만큼 한도를 늘린다
        body["reasoning_effort"] = rt["effort"]
        body["max_tokens"] += 2000
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=config.llm_headers(url))
    try:
        with config.llm_slot(), urllib.request.urlopen(req, timeout=120) as r:
            d = json.load(r)
            qwenuse.note_openai(url, body["model"], d, r.headers)
    except Exception as e:
        if llmstate.conn_error(e):
            llmstate.note_fail(e)
        raise
    llmstate.note_ok(rt["model"])
    got = json.loads(d["choices"][0]["message"]["content"]).get("items") or []
    # 순서로 짝짓는다 — Qwen4가 word 칸까지 한글로 바꿔 돌려줄 때가 있다(신의눈 실측)
    if len(got) == len(batch):
        return [(w, it) for (w, _), it in zip(batch, got)]
    return [(str(it.get("word") or ""), it) for it in got]


def fix(text):
    """→ {"text", "found"(처음 낱말 수), "left"(남은 낱말 수), "mapping"}"""
    words0 = _words(text)
    mapping = {}
    cur = text
    for _ in range(2):
        words = {w: c for w, c in _words(cur).items() if w not in mapping}
        if not words:
            break
        items = list(words.items())
        for i in range(0, len(items), 40):
            for w, it in _ask(items[i:i + 40]):
                ko = str(it.get("ko") or "").strip()
                if w in words and ko and not RUN.search(ko):
                    mapping[w] = ko
        cur = _replace(text, mapping)
    return {"text": cur, "found": len(words0), "left": len(_words(cur)), "mapping": mapping}


# ---------------------------------------------------------------- 세션별 저장
def _path(sid):
    d = os.path.join(config.DATA, "kofix")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, re.sub(r"[^0-9a-zA-Z-]", "", sid) + ".json")


def key(text):
    """원문 지문 — 브라우저(chat.js kofixKey)도 같은 값을 동기로 센다: UTF-16 코드 단위 FNV-1a 32비트 + 길이."""
    b = (text or "").encode("utf-16-le")
    hv = 0x811C9DC5
    for i in range(0, len(b), 2):
        hv ^= b[i] | (b[i + 1] << 8)
        hv = (hv * 0x01000193) & 0xFFFFFFFF
    return "%d-%08x" % (len(b) // 2, hv)


def saved(sid):
    try:
        with open(_path(sid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def fix_and_save(sid, text):
    k = key(text)
    have = saved(sid).get(k)
    if have:
        return {**have, "key": k, "cached": True}
    res = fix(text)
    rec = {"text": res["text"], "found": res["found"], "left": res["left"], "mapping": res["mapping"]}
    with _lock:
        d = saved(sid)
        d[k] = rec
        tmp = _path(sid) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, _path(sid))
    return {**rec, "key": k, "cached": False}
