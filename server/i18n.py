"""화면 언어(ko · en) — 서버 쪽.

  · lang(): 설정(store.settings()["lang"], 기본 BRIDGE_LANG)
  · page(html): index.html 의 lang · data-lang 과 로그인 칸 글
  · tr(msg): 화면에 보내는 오류·알림 글(한국어 원문)을 영어로 — 사전(EN)과 자리 표시 무늬(PAT)로 찾고, 없으면 원문
  · llm_rule(): 로컬 모델에 보내는 지시 끝에 붙이는 「영어로 써라」 한 줄(ko 면 빈 글)
"""
import re

from . import config

PAGE = {
    'lang="ko" data-lang="ko"': 'lang="en" data-lang="en"',
    "Claude Code · Codex · 내 모델 원격 작업대": "Remote workbench for Claude Code, Codex and your own models",
    'placeholder="비밀번호"': 'placeholder="Password"',
    ">들어가기<": ">Sign in<",
}


def lang():
    try:
        from . import store
        v = store.settings().get("lang")
    except Exception:
        v = None
    return v if v in ("ko", "en") else config.LANG


def en():
    return lang() == "en"


def page(html):
    if not en():
        return html
    for k, v in PAGE.items():
        html = html.replace(k, v)
    return html


# ---- 오류·알림 글. 열쇠 = 한국어 원문, {} = 아무 글(%s·%d 로 채워진 자리)
from .i18n_en import EN   # 한국어 원문 → 영어(자리 표시 {})
_pat = []


def _compile():
    _pat.clear()
    for k, v in EN.items():
        if "{}" in k:
            rx = "^" + re.escape(k).replace(r"\{\}", "(.*?)") + "$"
            _pat.append((re.compile(rx, re.S), v))


_memo = {}


def tr(msg):
    if not msg or not isinstance(msg, str) or not re.search("[가-힣]", msg) or not en():
        return msg
    hit = EN.get(msg)
    if hit is not None:
        return hit
    if msg in _memo:
        return _memo[msg]
    out = _tr(msg)
    if len(_memo) > 4000:
        _memo.clear()
    _memo[msg] = out
    return out


def _tr(msg):
    if not _pat and any("{}" in k for k in EN):
        _compile()
    for rx, v in _pat:
        m = rx.match(msg)
        if m:
            out = v
            for g in m.groups():
                out = out.replace("{}", tr(g) if re.search("[가-힣]", g or "") else g, 1)
            return out
    return msg


def llm_rule():
    """로컬 모델 지시(시스템 글) 끝에 붙인다 — 지시는 한국어로 써 두고 답만 영어로"""
    if not en():
        return ""
    return ("\n\nLANGUAGE OVERRIDE: the user interface is in English. Write every natural-language value you produce "
            "(titles, summaries, points, descriptions, notes) in clear English, even where the instructions above say Korean. "
            "Keep file names, commands and identifiers as they are.")


def deep(obj, keys):
    """응답 안쪽의 라벨 칸(keys 이름)만 화면 언어로 — 사용자·모델이 쓴 글은 사전에 없어 그대로 남는다"""
    if not en():
        return obj
    if isinstance(obj, dict):
        return {k: (tr(v) if k in keys and isinstance(v, str) else deep(v, keys)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [deep(v, keys) for v in obj]
    return obj


def user_rule():
    """로컬 모델 질문(사용자 글) 끝에 붙인다 — 한국어 자료가 길면 시스템 끝의 규칙만으로는 한국어로 답하는 일이 잦다"""
    if not en():
        return ""
    return "\n\n[Reply language: English. Every natural-language value in your JSON answer must be written in English, even when the material above is Korean.]"
