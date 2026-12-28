"""업무 페르소나 — 사용자가 지금까지 나눈 대화 세션 전체에서 일하는 방식·선택할 때의 사고 흐름·질의 형태를 모델로 만든다.

추론은 로컬 Qwen4만 쓴다(Claude 선택지 없음 — 대량의 글을 읽는 일이라). 세 단계:
  1) 수치 추출(모델 없음): 대화 파일에서 내 글의 시각·길이·형태, 답을 읽고 다음 글까지 걸린 시간, 질문 카드(AskUserQuestion)의
     선택지와 고른 것, 중단·도구 거절을 뽑는다. 파일이 늘어난 부분만 읽는다. 대화 파일은 약 30일 뒤 지워지므로
     뽑은 것은 세션 기록(~/bridge-data/persona/sessions/<sid>.json)에 남겨 긴 기간의 흐름을 본다.
  2) 세션별 관찰(Qwen4): 내 글마다 행위 분류, 결정·교정·상시 규칙·성향 근거를 뽑는다. 새로 늘어난 글만 읽는다.
  3) 묶기(Qwen4): 관찰을 「원칙」으로 묶고(기존 원칙 + 새 관찰만 넘김), 수치·원칙을 모아 페르소나 초상·사고 흐름·
     자동화 후보를 정리한다(입력이 같으면 다시 부르지 않음).
자료: ~/bridge-data/persona/{sessions/<sid>.json, model.json}, 진행은 사건 {"t": "persona", …}.
"""
import concurrent.futures
import glob
import hashlib
import json
import os
import re
import statistics
import threading
import time
import traceback
import urllib.error

from . import checkpoint, config, digest, store, sumup, taskconv, tasksync

DIR = os.path.join(config.DATA, "persona")
SESS_DIR = os.path.join(DIR, "sessions")
MODEL_FILE = os.path.join(DIR, "model.json")
PUBLISH = None
WORKERS = 6
CHUNK_CHARS = 26000          # 세션별 관찰 한 번에 넘기는 글자 수
Q_MAX, A_TAIL = 2400, 500
FOLD_BATCH = 70              # 원칙 묶기 한 번에 넘기는 관찰 수
MAX_PRINCIPLES = 30

_lock = threading.Lock()     # _recs
_run_lock = threading.Lock()
_running = None
_recs = None                 # sid → 세션 기록
_scan_at = 0.0
_scan_busy = threading.Lock()

# 성향 축: 키, 왼쪽(-2), 오른쪽(+2)
TRAITS = [
    ("delegate", "하나하나 직접 정한다", "맡기고 결과만 본다"),
    ("speed", "완성도·검증이 먼저", "속도·일단 진행이 먼저"),
    ("detail", "짧고 함축적으로 지시", "길고 자세하게 지시"),
    ("explore", "검증된 방식을 지킨다", "새 방식·실험을 즐긴다"),
    ("evidence", "직관·감으로 판단", "수치·실측·근거를 요구"),
    ("risk", "신중하게 확인 뒤 진행", "과감하게 바로 진행"),
    ("cost", "비용·자원에 무심", "비용·자원 효율을 따진다"),
    ("scope", "요청한 것만 하길 바람", "알아서 넓혀 주길 바람"),
]
TRAIT_KEYS = [t[0] for t in TRAITS]
ACTS = ("new", "extend", "fix", "redirect", "ask", "decide", "approve", "hold", "info", "etc")
ACT_GROUP = {"new": "order", "extend": "order", "fix": "fix", "redirect": "fix", "ask": "ask", "decide": "decide", "approve": "decide",
             "hold": "etc", "info": "etc", "etc": "etc"}
GROUPS = ("order", "fix", "ask", "decide", "etc")
FIX_KINDS = ("scope", "misread", "quality", "noconfirm", "overask", "verbose", "fact", "format", "other")
PRIN_KINDS = ("decide", "avoid", "prefer", "process", "talk")
LEN_BINS = (20, 50, 100, 200, 400, 800, 2000)
GAP_BINS = (30, 120, 600, 3600, 21600)

F_QUOTE, F_ASK, F_ATTACH, F_LONG, F_LIST, F_REF, F_CODE = 1, 2, 4, 8, 16, 32, 64
_WANT = re.compile(rb'"type":\s*"(?:user|custom-title)"')
_REC = re.compile(r"권장|추천|recommend", re.I)
_MODEL = re.compile(rb'"model":\s*"([^"]+)"')
_AST = re.compile(rb'"role":\s*"assistant"')
_SIDE = re.compile(rb'"isSidechain":\s*true')
_TS = re.compile(rb'"timestamp":\s*"([^"]+)"')

SYSTEM_MAP = """너는 한 사람(사용자)이 AI 코딩 도우미와 일하는 방식을 연구하는 관찰자다. 한 대화 세션에서 사용자가 쓴 글들을 차례로 받는다.
글마다 번호(#숫자)가 있고, 그 글이 무엇에 대한 반응인지 알 수 있게 직전 도우미 답의 끝부분과, 도우미가 띄운 질문 카드에서
사용자가 고른 선택지가 함께 주어진다. 관찰 대상은 오직 사용자다(도우미의 글은 맥락일 뿐).

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"acts": [{"i": 글 번호, "act": "아래 행위 가운데 하나"}],
 "decisions": [{"i": 글 번호, "situation": "무엇을 정해야 했나", "chose": "고른 것", "over": "버린 대안(없으면 빈 글)",
                "reason": "사용자가 밝힌 까닭(밝히지 않았으면 빈 글)", "principle": "이 선택에서 드러난, 다른 일에도 통할 판단 기준 한 문장"}],
 "corrections": [{"i": 글 번호, "did": "도우미가 한 것", "wanted": "사용자가 바란 것", "kind": "아래 교정 종류 가운데 하나",
                  "rule": "도우미가 앞으로 지킬 규칙 한 문장"}],
 "rules": [{"i": 글 번호, "rule": "사용자가 앞으로 계속 지키라고 말한 규칙", "quote": "그 말 원문(60자 안)"}],
 "traits": {"delegate": {"score": 정수, "why": "근거 한 줄"}, "speed": …, "detail": …, "explore": …, "evidence": …, "risk": …, "cost": …, "scope": …},
 "style": ["사용자의 질의·지시 방식에서 눈에 띄는 특징(0~3개, 각 한 문장)"],
 "summary": "이 세션에서 사용자가 무엇을 하려 했고 어떻게 이끌었는지 2문장"}

행위(act) — 글마다 꼭 하나:
- new: 새 일을 시킨다          - extend: 하던 일에 덧붙이거나 다음 단계를 시킨다
- fix: 결과가 틀렸거나 마음에 안 들어 고치게 한다   - redirect: 방향·방법을 바꾸게 한다
- ask: 묻거나 설명·확인을 구한다  - decide: 도우미가 물은 것에 답해 고른다
- approve: 진행을 허락한다(「진행」「좋습니다」)     - hold: 멈추거나 미룬다
- info: 자료·사실·상황을 알려 준다  - etc: 그 밖
교정 종류(kind): scope(시키지 않은 것까지 함·범위 넘음) · misread(요청을 잘못 이해) · quality(결과 품질이 모자람) ·
noconfirm(묻지 않고 진행함) · overask(물을 필요 없는 것을 물음·진행이 더딤) · verbose(설명이 길거나 어려움) ·
fact(사실·수치가 틀림) · format(형식·언어·표현) · other
성향(traits) 점수는 -2 ~ +2의 정수. 이 대화에 근거가 없으면 그 축은 null.
- delegate: -2 하나하나 직접 정한다 ↔ +2 맡기고 결과만 본다
- speed: -2 완성도·검증이 먼저 ↔ +2 속도·일단 진행이 먼저
- detail: -2 짧고 함축적으로 지시 ↔ +2 길고 자세하게 지시
- explore: -2 검증된 방식을 지킨다 ↔ +2 새 방식·실험을 즐긴다
- evidence: -2 직관·감으로 판단 ↔ +2 수치·실측·근거를 요구
- risk: -2 신중하게 확인 뒤 진행 ↔ +2 과감하게 바로 진행
- cost: -2 비용·자원에 무심 ↔ +2 비용·자원 효율을 따진다
- scope: -2 요청한 것만 하길 바람 ↔ +2 알아서 넓혀 주길 바람
규칙:
- 기록에 있는 것만 쓴다. 추측으로 채우지 않는다. 해당이 없으면 빈 배열.
- decisions는 사용자가 실제로 여러 길 가운데 하나를 고른 경우만(질문 카드 선택 포함). 단순 승인은 넣지 않는다.
- corrections는 사용자가 도우미의 결과·행동을 바로잡은 경우만. 새 요청은 교정이 아니다.
- principle과 rule은 이 프로젝트의 고유 명칭 없이도 읽히는 일반 문장으로 쓴다."""

SYSTEM_FOLD = """너는 한 사용자의 일하는 원칙을 정리하는 분석가다. 「지금까지의 원칙」 목록과, 여러 대화에서 새로 모은 「관찰」
(사용자의 결정에서 드러난 판단 기준 · 도우미를 바로잡으며 요구한 규칙 · 사용자가 직접 말한 상시 규칙)을 받는다.
관찰마다 어느 원칙의 근거인지 정한다. 맞는 원칙이 없고 그 관찰이 일반적인 원칙이 될 만하면 새 원칙을 만든다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"assign": {"o1": "P3", "o2": "N1", "o3": ""},
 "new": [{"key": "N1", "title": "짧은 이름(20자 안)", "statement": "원칙 한 문장 — 「~할 때는 ~한다」처럼 행동으로", "kind": "decide|avoid|prefer|process|talk"}],
 "revise": [{"id": "P3", "title": "…", "statement": "새 근거까지 담아 더 정확해진 문장"}]}
- assign에는 받은 관찰 모두를 넣는다. 값은 기존 원칙 id(P숫자), 새 원칙 key(N숫자), 어디에도 안 맞고 한 번뿐인 사정이면 빈 글.
- 특정 프로젝트·화면·파일·수치에만 해당하는 지시(주소를 무엇으로, 색을 무엇으로 같은 것)는 원칙이 아니다 — 빈 글로 둔다.
  「프로젝트 고유 규칙」처럼 이것저것 담는 원칙을 만들지 않는다.
- 뜻이 같은 원칙을 또 만들지 않는다. 새 원칙은 꼭 필요할 때만, 프로젝트 고유 명칭 없이 일반 문장으로.
- statement는 한 문장, 90자 안. 사례를 덧붙여 문장을 늘리지 않는다 — 여러 내용을 「~하고, ~하며」로 잇지 않는다.
- kind: decide(무엇을 고르는 기준) · avoid(하지 말 것) · prefer(선호하는 방식·결과물) · process(일을 진행하는 순서·방법) · talk(보고·소통 방식)
- revise는 문장이 틀렸거나 너무 좁을 때만(없으면 빈 배열). 고친 문장도 한 문장, 90자 안."""

SYSTEM_MERGE = """한 사용자의 일하는 원칙 목록을 받는다. 뜻이 겹치는 원칙들을 하나로 합쳐 목록을 줄인다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나: {"merge": [{"into": "P1", "from": ["P7", "P9"], "title": "합친 이름(20자 안)", "statement": "합친 원칙 한 문장(90자 안)"}]}
- 같은 뜻이거나 한 원칙의 다른 표현인 것을 합친다. 근거가 많은 쪽을 into로. 합칠 것이 없으면 빈 배열.
- into와 from에는 받은 id만 쓴다. 합친 문장에 여러 내용을 이어 붙이지 않는다."""

SYSTEM_PORTRAIT = """너는 한 사용자가 AI 코딩 도우미와 일하는 방식을 모델로 만드는 분석가다. 수치 통계, 성향 축 점수, 근거가 쌓인 원칙,
교정 사례, 질의 방식 관찰, 주마다의 세션 요약을 받는다. 이 사람을 대신해 판단해야 하는 도우미가 읽고 따라 할 수 있게 정리한다.

""" + tasksync.LANG_RULE + """

출력은 JSON 하나:
{"archetype": "이 사람의 일하는 유형을 나타내는 짧은 이름(12자 안)",
 "tagline": "한 문장 요약",
 "portrait": "4~6문장 — 어떻게 일을 시키고, 무엇을 중시하고, 어디서 개입하는지",
 "request_style": ["질의·지시 형태의 특징 3~5개"],
 "thinking_flow": [{"step": "단계 이름(10자 안)", "desc": "선택해야 할 때 이 단계에서 무엇을 보고 어떻게 판단하는지 한 문장"}],
 "values": ["중시하는 것 3~6개"],
 "friction": ["거슬려 하거나 바로잡게 되는 것 3~6개"],
 "playbook": [{"when": "도우미가 이런 갈림길·질문에 닿았을 때", "then": "사용자라면 이렇게 정한다", "basis": "근거(수치·원칙 이름)", "level": "auto|suggest|ask"}],
 "evolution": [{"period": "받은 주 이름 그대로", "note": "그 주에 보인 변화·특징 한 문장"}]}
- thinking_flow는 3~6단계, 실제 결정 사례에서 되풀이된 순서로.
- playbook은 최대 12개. 「도우미가 사용자에게 물어보게 되는 갈림길」을 when에 쓴다(일반적인 작업 수칙이 아니라 선택 상황).
  level: auto(세션 10개 이상에서 같은 선택이 되풀이됐고 틀려도 쉽게 되돌릴 수 있어 묻지 않고 진행해도 됨) ·
  suggest(이 답을 기본으로 내놓고 확인받기 — 근거가 있지만 예외가 있었거나 세션 수가 적음) ·
  ask(사람이 꼭 정해야 함 — 돈·삭제·공개·배포·되돌리기 어려운 일, 방향·취향이 걸린 일, 근거가 엇갈리는 일).
  level을 후하게 주지 않는다. auto는 전체의 3분의 1을 넘지 않게 하고, 망설여지면 한 단계 조심스러운 쪽으로.
- 받은 자료에 없는 것을 지어내지 않는다. 수치를 말할 때는 받은 수치를 그대로 쓴다."""


class QwenDown(Exception):
    pass


def _pub(ev):
    if PUBLISH:
        try:
            PUBLISH(ev)
        except Exception:
            pass


_load_json, _save_json, _epoch = digest._load_json, digest._save_json, digest._epoch


# ======================================================================== 1) 수치 추출

def _load_recs():
    global _recs
    with _lock:
        if _recs is None:
            _recs = {}
            for p in glob.glob(os.path.join(SESS_DIR, "*.json")):
                r = _load_json(p)
                if isinstance(r, dict) and r.get("sid"):
                    _recs[r["sid"]] = r
        return _recs


def _save_rec(rec):
    _save_json(os.path.join(SESS_DIR, rec["sid"] + ".json"), rec)


def _new_rec(sid, path):
    return {"sid": sid, "path": path, "size": 0, "entry": "", "cwd": "", "title": "", "title_q": "", "msgs": [], "asks": [],
            "interrupts": [], "rejects": [], "models": {}, "la": 0.0, "pend": {}, "obs": None, "obs_n": 0}


_NOT_HUMAN = ("<task-notification>", "<side-sessions-event>", "<scheduled-task", "<bash-input>", "<bash-stdout>", "<local-command", "<command-name>", "[Orca:",
              "[Bridge 자동 이어 하기]", "[Bridge auto-resume]")
_ATTACH = re.compile(r"<attachments>.*?</attachments>", re.S)
_PASTED = re.compile(r"<pasted_content[^>]*>(.*?)</pasted_content>", re.S)


def _human(d):
    """사람이 직접 쓴 글이면 (글, 첨부 여부), 아니면 (None, False). 자동 알림·명령 출력은 뺀다."""
    u = taskconv._user_text(d)
    u = sumup.clean_user(u) if u is not None else None
    if not u or u.startswith(_NOT_HUMAN):
        return None, False
    v = _ATTACH.sub("", u)
    v = _PASTED.sub(lambda m: "(붙여 넣은 자료 %d자)" % len(m.group(1)), v).strip()
    return (v or None), v != u


def _flags(u, d, attach=False):
    f = F_ATTACH if attach else 0
    if "「" in u or "“" in u or '"' in u:
        f |= F_QUOTE
    if "?" in u or re.search(r"(까요|나요|ㄴ가요|는지|을까|ㄹ까)\s*[.?]?\s*$", u, re.M):
        f |= F_ASK
    c = (d.get("message") or {}).get("content")
    if (isinstance(c, list) and any(isinstance(b, dict) and b.get("type") in ("image", "document") for b in c)) or "[Image" in u:
        f |= F_ATTACH
    lines = [x for x in u.split("\n") if x.strip()]
    if len(lines) >= 4:
        f |= F_LONG
    if sum(1 for x in lines if re.match(r"\s*(?:[-*•]|\d+[.)])\s", x)) >= 2:
        f |= F_LIST
    if re.search(r"https?://|(?:^|\s)[~/][\w.\-]+/[\w.\-/]+", u):
        f |= F_REF
    if "`" in u:
        f |= F_CODE
    return f


def _line_ts(raw):
    i = raw.rfind(b'"timestamp"')
    m = _TS.match(raw, i) if i >= 0 else None
    return _epoch(m.group(1).decode("ascii", "replace")) if m else 0.0


def _scan_file(sid, path, rec):
    """대화 파일의 늘어난 부분에서 수치를 뽑아 기록에 더한다. 바뀌었으면 True."""
    st = os.stat(path)
    if rec and rec["size"] == st.st_size:
        return rec, False
    if not rec or st.st_size < rec["size"]:
        rec = _new_rec(sid, path)        # 처음이거나 파일이 다시 쓰였다
    rec["path"] = path
    with open(path, "rb") as f:
        f.seek(rec["size"])
        data = f.read(st.st_size - rec["size"])
    cut = data.rfind(b"\n")
    if cut < 0:
        return rec, False
    off = rec["size"]
    msgs, pend = rec["msgs"], rec["pend"]
    for raw in data[:cut + 1].split(b"\n")[:-1]:
        pos = off
        off += len(raw) + 1
        if not raw.strip():
            continue
        head = raw[:700]
        if _AST.search(head):                                  # 도우미 줄 — 시각·모델만(통째로 읽지 않는다)
            if _SIDE.search(head):
                continue
            ts = _line_ts(raw)
            if ts:
                rec["la"] = max(rec["la"], ts)
            m = _MODEL.search(head)
            if m:
                k = m.group(1).decode("ascii", "replace")
                rec["models"][k] = rec["models"].get(k, 0) + 1
            if b"AskUserQuestion" in raw:
                try:
                    d = json.loads(raw)
                    for b in (d.get("message") or {}).get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "AskUserQuestion":
                            pend[b.get("id") or ""] = ts
                except ValueError:
                    pass
            continue
        if not _WANT.search(raw) and rec["entry"] and rec["cwd"]:
            continue
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if not rec["entry"] and d.get("entrypoint"):
            rec["entry"] = d["entrypoint"]
        if not rec["cwd"] and d.get("cwd"):
            rec["cwd"] = d["cwd"]
        if d.get("type") == "custom-title" and d.get("customTitle"):
            rec["title"] = d["customTitle"]
            continue
        if d.get("type") != "user" or d.get("isSidechain") or d.get("isCompactSummary"):
            continue
        ts = _epoch(d.get("timestamp"))
        c = (d.get("message") or {}).get("content")
        if isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
            tur = d.get("toolUseResult")
            if isinstance(tur, dict) and isinstance(tur.get("questions"), list) and isinstance(tur.get("answers"), dict):
                tid = next((b.get("tool_use_id") for b in c if isinstance(b, dict) and b.get("type") == "tool_result"), "")
                t0 = pend.pop(tid, 0)
                if tid in checkpoint.picked_tools(sid):      # 페르소나가 대신 고른 답(server/autopick.py)은 배우지 않는다
                    continue
                for q in tur["questions"]:
                    if not isinstance(q, dict):
                        continue
                    opts = [str(o.get("label") or "") for o in q.get("options") or [] if isinstance(o, dict)]
                    ans = str(tur["answers"].get(q.get("question")) or "")
                    rec["asks"].append({"t": ts, "wait": round(ts - t0) if t0 and ts >= t0 else None, "q": str(q.get("question") or "")[:400],
                                        "header": str(q.get("header") or ""), "opts": opts,
                                        "rec": next((i for i, o in enumerate(opts) if _REC.search(o)), -1),
                                        "pick": opts.index(ans) if ans in opts else -1, "ans": ans[:300], "multi": bool(q.get("multiSelect"))})
            else:
                for b in c:
                    t = b.get("content") if isinstance(b, dict) else None
                    if isinstance(t, str) and "The user doesn't want to proceed with this tool use" in t:
                        rec["rejects"].append(ts)
            continue
        txt = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text")
        if txt.lstrip().startswith("[Request interrupted"):
            rec["interrupts"].append(ts)
            continue
        u, att = _human(d)
        if not u:
            continue
        la = rec["la"]
        if msgs and msgs[-1][5] is None and la >= msgs[-1][1]:
            msgs[-1][5] = round(la - msgs[-1][1])            # 앞 글에 도우미가 일한 시간
        gap = round(ts - la) if la and ts >= la and msgs else None   # 도우미가 멈춘 뒤 내 다음 글까지
        msgs.append([pos, ts, len(u), _flags(u, d, att), gap, None])
        if not rec["title_q"]:
            rec["title_q"] = u.split("\n")[0][:80]
    if msgs and msgs[-1][5] is None and rec["la"] >= msgs[-1][1]:
        msgs[-1][5] = round(rec["la"] - msgs[-1][1])
    rec["size"] = off
    if len(pend) > 20:
        rec["pend"] = dict(list(pend.items())[-20:])
    return rec, True


def scan():
    """모든 대화 파일을 훑어 세션 기록을 최신으로. 돌려줌: 바뀐 세션 수"""
    global _scan_at
    recs = _load_recs()
    changed = 0
    paths = glob.glob(os.path.join(config.CLAUDE_PROJECTS, "*", "*.jsonl"))
    with _scan_busy:
        for path in paths:
            if taskconv.TEMP_PAT.search(os.path.basename(os.path.dirname(path))):
                continue
            sid = os.path.basename(path)[:-6]
            try:
                with _lock:
                    old = recs.get(sid)
                rec, ch = _scan_file(sid, path, old)
            except OSError:
                continue
            if not ch and old is not None:
                continue
            s = store.session(sid)
            rec["bridge"] = bool(s)
            if s:
                rec["title"] = s.get("title") or rec["title"]
                rec["backend"] = s.get("backend") or "claude"
            # 사람이 한 대화만: Bridge 세션이거나 대화형으로 연 것(프로그램이 띄운 sdk-* 는 뺀다)
            rec["human"] = bool(s) or not (rec.get("entry") or "").startswith("sdk")
            with _lock:
                recs[sid] = rec
            if rec["human"] and rec["msgs"]:
                _save_rec(rec)
                changed += 1
            elif old is None:
                _save_rec(rec)          # 다시 훑지 않게 크기만 기억
        _scan_at = time.time()
    return changed


_skip = {}                   # sid → 다른 세션 파일에도 있는(이어 받기·갈래로 복사된) 글 번호


def _humans():
    """사람이 한 대화의 기록. 이어 받은 세션에 복사된 앞부분은 먼저 생긴 세션 것으로 치고 _skip에 적는다."""
    global _skip
    with _lock:
        recs = [r for r in (_recs or {}).values() if r.get("human") and r.get("msgs")]
    recs.sort(key=lambda r: (r["msgs"][0][1], len(r["msgs"]), r["sid"]))
    seen, skip = set(), {}
    for r in recs:
        sk = set()
        for i, m in enumerate(r["msgs"]):
            k = (m[1], m[2])
            if k in seen:
                sk.add(i)
            else:
                seen.add(k)
        skip[r["sid"]] = sk
    _skip = skip
    return [r for r in recs if len(skip[r["sid"]]) < len(r["msgs"])]


def _own(rec):
    """이 세션에서 처음 나온 글 번호들"""
    sk = _skip.get(rec["sid"]) or ()
    return [i for i in range(len(rec["msgs"])) if i not in sk]


# ======================================================================== 2) 세션별 관찰(Qwen4)

def qwen_ok():
    return digest.qwen_ok("persona")


def _ask(system, prompt, acc, max_tokens=9000):
    """Qwen4에 묻고 JSON을 받는다(깨지면 한 번 더)."""
    last = None
    for attempt in range(2):
        try:
            raw, usage = tasksync.call_llm(system, prompt, temperature=0.2 if attempt else 0.3, max_tokens=max_tokens, feature="persona")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            raise QwenDown(str(e))
        acc["calls"] += 1
        acc["prompt"] += usage.get("prompt_tokens") or 0
        acc["completion"] += usage.get("completion_tokens") or 0
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return digest._fix_hanja(data) if tasksync._has_hanja(data) else data
        except ValueError as e:
            last = e
    raise ValueError("Qwen4 답을 JSON으로 읽지 못했습니다(%s)" % last)


def _hm(ep):
    return time.strftime("%m-%d %H:%M", time.localtime(ep)) if ep else ""


def _ask_line(a):
    opts = " / ".join(a["opts"])
    how = "선택지에 없는 답을 직접 씀" if a["pick"] < 0 else ("추천안" if a["pick"] == a["rec"] else "추천이 아닌 선택지" if a["rec"] >= 0 else "선택지")
    return "[질문 카드] 「%s」 선택지: %s → 사용자가 고른 것: 「%s」(%s)" % (a["q"][:300], opts, a["ans"][:200], how)


def _session_blocks(rec, start_i):
    """start_i번째 글부터의 글 묶음. [(i, 글)] — 글마다 직전 도우미 답의 끝과 그 사이 질문 카드를 붙인다."""
    msgs = rec["msgs"]
    first = max(0, start_i - 1)
    offs = {m[0]: i for i, m in enumerate(msgs) if i >= first}
    with open(rec["path"], "rb") as f:
        f.seek(msgs[first][0])
        data = f.read(max(0, rec["size"] - msgs[first][0]))
    off, cur, qs, ans = msgs[first][0], None, {}, {}
    for raw in data.split(b"\n"):
        pos = off
        off += len(raw) + 1
        if pos in offs:
            cur = offs[pos]
            try:
                qs[cur] = _human(json.loads(raw))[0] or ""
            except ValueError:
                qs[cur] = ""
            continue
        if cur is None or not _AST.search(raw[:700]):
            continue
        try:
            a = taskconv._assistant_text(json.loads(raw))
        except ValueError:
            a = None
        if a:
            ans.setdefault(cur, []).append(a)
    asks = sorted(rec["asks"], key=lambda a: a["t"])
    out = []
    sk = _skip.get(rec["sid"]) or ()
    for i in range(start_i, len(msgs)):
        q = qs.get(i)
        if not q or i in sk:
            continue
        parts = ["\n### #%d · %s" % (i, _hm(msgs[i][1]))]
        if i > 0:
            prev = "\n".join(ans.get(i - 1) or []).strip()
            if prev:
                parts.append("[직전 도우미 답의 끝]\n" + ("…" + prev[-A_TAIL:] if len(prev) > A_TAIL else prev))
            parts += [_ask_line(a) for a in asks if msgs[i - 1][1] <= a["t"] <= msgs[i][1]]
        parts.append("[사용자 #%d]\n%s" % (i, q[:Q_MAX] + ("…(줄임, 전체 %d자)" % len(q) if len(q) > Q_MAX else "")))
        out.append((i, "\n".join(parts) + "\n"))
    tail = [a for a in asks if a["t"] > msgs[-1][1]]
    if tail and out:
        out[-1] = (out[-1][0], out[-1][1] + "\n(그 뒤)\n" + "\n".join(_ask_line(a) for a in tail) + "\n")
    return out


def _s(v, n=300):
    return str(v or "").strip()[:n]


def _norm_obs(m, valid):
    """모델 답을 다듬는다. valid = 이번에 넘긴 글 번호 집합"""
    def idx(x):
        try:
            i = int(x.get("i"))
        except (TypeError, ValueError, AttributeError):
            return None
        return i if i in valid else None

    def rows(key):
        return [x for x in (m.get(key) if isinstance(m.get(key), list) else []) if isinstance(x, dict)]
    acts = {}
    for x in rows("acts"):
        i, a = idx(x), _s(x.get("act"), 20).lower()
        if i is not None:
            acts[i] = a if a in ACTS else "etc"
    decs = [{"i": idx(x), "situation": _s(x.get("situation")), "chose": _s(x.get("chose")), "over": _s(x.get("over")),
             "reason": _s(x.get("reason")), "principle": _s(x.get("principle"))}
            for x in rows("decisions") if idx(x) is not None and _s(x.get("principle"))][:12]
    cors = [{"i": idx(x), "did": _s(x.get("did")), "wanted": _s(x.get("wanted")),
             "kind": _s(x.get("kind"), 20).lower() if _s(x.get("kind"), 20).lower() in FIX_KINDS else "other", "rule": _s(x.get("rule"))}
            for x in rows("corrections") if idx(x) is not None and _s(x.get("rule"))][:12]
    rules = [{"i": idx(x), "rule": _s(x.get("rule")), "quote": _s(x.get("quote"), 120)}
             for x in rows("rules") if idx(x) is not None and _s(x.get("rule"))][:8]
    traits = {}
    tr = m.get("traits") if isinstance(m.get("traits"), dict) else {}
    for k in TRAIT_KEYS:
        v = tr.get(k)
        if isinstance(v, dict) and isinstance(v.get("score"), (int, float)) and not isinstance(v.get("score"), bool):
            traits[k] = {"score": max(-2, min(2, int(round(v["score"])))), "why": _s(v.get("why"), 200)}
    style = [_s(x, 200) for x in (m.get("style") if isinstance(m.get("style"), list) else []) if _s(x)][:3]
    return {"acts": acts, "decisions": decs, "corrections": cors, "rules": rules, "traits": traits, "style": style, "summary": _s(m.get("summary"), 400)}


def _analyze(rec, acc, fresh=False):
    """한 세션의 새로 늘어난 글을 읽어 관찰을 더한다."""
    msgs = rec["msgs"]
    obs = None if fresh else rec.get("obs")
    start = 0 if obs is None else min(rec.get("obs_n") or 0, len(msgs))
    if start >= len(msgs) and obs is not None:
        return False
    if obs is None:
        obs = {"acts": {}, "items": [], "traits": [], "style": [], "summary": "", "seq": 0}
    if not os.path.exists(rec["path"]):
        return False
    blocks = _session_blocks(rec, start)
    if not blocks:
        rec["obs"], rec["obs_n"] = obs, len(msgs)
        _save_rec(rec)
        return False
    chunks, cur, n = [], [], 0
    for b in blocks:
        if cur and n + len(b[1]) > CHUNK_CHARS:
            chunks.append(cur)
            cur, n = [], 0
        cur.append(b)
        n += len(b[1])
    chunks.append(cur)
    title = rec.get("title") or rec.get("title_q") or ""
    for k, ch in enumerate(chunks):
        head = "## 세션\n이름: %s\n폴더: %s\n사용자 글 %d개 가운데 #%d ~ #%d" % (title[:80], rec.get("cwd") or "", len(msgs), ch[0][0], ch[-1][0])
        if obs["summary"]:
            head += "\n\n## 이 세션의 앞부분 요약\n" + obs["summary"]
        m = _ask(SYSTEM_MAP, head + "\n\n## 사용자 글\n" + "".join(b[1] for b in ch) + "\n## 할 일\n위 사용자 글을 관찰해 JSON으로 답하라.", acc)
        o = _norm_obs(m, {b[0] for b in ch})
        for i, a in o["acts"].items():
            obs["acts"][str(i)] = a
        for kind, key in (("d", "decisions"), ("c", "corrections"), ("r", "rules")):
            for x in o[key]:
                obs["seq"] += 1
                obs["items"].append(dict(x, id="%s.%s%d" % (rec["sid"][:8], kind, obs["seq"]), k=kind, t=msgs[x["i"]][1]))
        if o["traits"]:
            obs["traits"].append({"t": msgs[ch[-1][0]][1], "n": len(ch), "v": o["traits"]})
        obs["style"] = (obs["style"] + o["style"])[-6:]
        obs["summary"] = o["summary"] or obs["summary"]
    rec["obs"], rec["obs_n"], rec["obs_at"] = obs, len(msgs), time.time()
    _save_rec(rec)
    return True


def _new_msgs(r):
    """아직 관찰하지 않은(이 세션에서 처음 나온) 글 수"""
    n0 = (r.get("obs_n") or 0) if r.get("obs") else 0
    return sum(1 for i in _own(r) if i >= n0)


def _pending(recs):
    return [r for r in recs if _new_msgs(r) and os.path.exists(r["path"])]


# ======================================================================== 3) 원칙 묶기 · 초상

def load_model():
    return _load_json(MODEL_FILE) or {"principles": [], "next": 1, "folded": {}, "portrait": None}


def _obs_text(x):
    if x["k"] == "d":
        return "(결정) %s | 상황: %s → %s" % (x["principle"], x["situation"][:120], x["chose"][:100])
    if x["k"] == "c":
        return "(교정) %s | 도우미: %s → 바란 것: %s" % (x["rule"], x["did"][:100], x["wanted"][:120])
    return "(상시 규칙) %s | 원문: %s" % (x["rule"], x.get("quote") or "")


def _fold(model, recs, acc, progress):
    """아직 묶지 않은 관찰을 원칙에 붙인다."""
    todo = []
    for r in recs:
        for x in ((r.get("obs") or {}).get("items") or []):
            if x["id"] not in model["folded"]:
                todo.append(x)
    todo.sort(key=lambda x: x["t"])
    ids = {p["id"] for p in model["principles"]}
    for b in range(0, len(todo), FOLD_BATCH):
        batch = todo[b:b + FOLD_BATCH]
        progress("원칙으로 묶는 중 %d/%d" % (min(b + FOLD_BATCH, len(todo)), len(todo)))
        keys = {"o%d" % (i + 1): x for i, x in enumerate(batch)}
        prompt = "## 지금까지의 원칙(%d개)\n%s\n\n## 새 관찰(%d개)\n%s\n\n## 할 일\n관찰마다 어느 원칙의 근거인지 정하라." % (
            len(model["principles"]),
            "\n".join("%s [%s] %s — %s" % (p["id"], p["kind"], p["title"], p["statement"]) for p in model["principles"]) or "(아직 없음)",
            len(batch), "\n".join("%s %s" % (k, _obs_text(x)) for k, x in keys.items()))
        m = _ask(SYSTEM_FOLD, prompt, acc, max_tokens=7000)
        newmap = {}
        for n in (m.get("new") if isinstance(m.get("new"), list) else []):
            if isinstance(n, dict) and _s(n.get("key"), 10) and _s(n.get("statement")):
                pid = "P%d" % model["next"]
                model["next"] += 1
                kind = _s(n.get("kind"), 12).lower()
                model["principles"].append({"id": pid, "title": _s(n.get("title"), 60) or _s(n.get("statement"), 30), "statement": _s(n.get("statement")),
                                            "kind": kind if kind in PRIN_KINDS else "prefer", "made": time.time()})
                ids.add(pid)
                newmap[_s(n.get("key"), 10)] = pid
        for rv in (m.get("revise") if isinstance(m.get("revise"), list) else []):
            if isinstance(rv, dict):
                p = next((p for p in model["principles"] if p["id"] == rv.get("id")), None)
                if p and _s(rv.get("statement")) and len(_s(rv.get("statement"))) <= 140:      # 사례를 이어 붙여 길어진 문장은 받지 않는다
                    p["statement"], p["title"] = _s(rv.get("statement")), _s(rv.get("title"), 60) or p["title"]
        asg = m.get("assign") if isinstance(m.get("assign"), dict) else {}
        for k, x in keys.items():
            v = str(asg.get(k) or "").strip()
            v = newmap.get(v, v)
            model["folded"][x["id"]] = v if v in ids else ""
        _save_json(MODEL_FILE, model)
    return len(todo)


def _evidence(model, recs):
    """원칙 id → 근거 관찰들(세션·시각 포함)"""
    ev = {}
    for r in recs:
        for x in ((r.get("obs") or {}).get("items") or []):
            pid = model["folded"].get(x["id"])
            if pid:
                ev.setdefault(pid, []).append(dict(x, sid=r["sid"]))
    return ev


def _merge(model, recs, acc):
    ev = _evidence(model, recs)
    if len(model["principles"]) <= MAX_PRINCIPLES:
        return
    lines = "\n".join("%s [%s] (근거 %d) %s — %s" % (p["id"], p["kind"], len(ev.get(p["id"], [])), p["title"], p["statement"]) for p in model["principles"])
    m = _ask(SYSTEM_MERGE, "## 원칙(%d개)\n%s\n\n## 할 일\n겹치는 원칙을 합쳐라." % (len(model["principles"]), lines), acc, max_tokens=5000)
    byid = {p["id"]: p for p in model["principles"]}
    for g in (m.get("merge") if isinstance(m.get("merge"), list) else []):
        if not isinstance(g, dict) or g.get("into") not in byid:
            continue
        frm = [f for f in (g.get("from") if isinstance(g.get("from"), list) else []) if f in byid and f != g["into"]]
        if not frm:
            continue
        p = byid[g["into"]]
        if _s(g.get("statement")) and len(_s(g.get("statement"))) <= 140:
            p["title"], p["statement"] = _s(g.get("title"), 60) or p["title"], _s(g.get("statement"))
        for f in frm:
            byid.pop(f, None)
            for oid, pid in model["folded"].items():
                if pid == f:
                    model["folded"][oid] = p["id"]
    model["principles"] = [p for p in model["principles"] if p["id"] in byid]
    # 그래도 많으면 근거가 가장 적은 것부터 보이지 않게(근거는 남는다)
    _save_json(MODEL_FILE, model)


def _week(ep):
    lt = time.localtime(ep)
    mon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)) - lt.tm_wday * 86400
    return time.strftime("%Y-%m-%d", time.localtime(mon + 3600))


def _week_label(k):
    return "%d/%d 주" % (int(k[5:7]), int(k[8:10]))


def _portrait(model, recs, st, acc):
    ev = _evidence(model, recs)
    prs = sorted(model["principles"], key=lambda p: -len({x["sid"] for x in ev.get(p["id"], [])}))
    lines = []
    k = st["kpi"]
    lines.append("## 수치\n- 분석한 세션 %d개, 사용자 글 %d개, 활동한 날 %d일(%s ~ %s)" % (k["sessions"], k["msgs"], k["days"], k["first"], k["last"]))
    lines.append("- 글 길이 중앙값 %d자, 세션당 글 수 중앙값 %s개, 답을 받고 다음 글까지 중앙값 %s초" % (k["len_med"], k["per_session_med"], k["gap_med"]))
    a = st["asks"]
    if a["n"]:
        lines.append("- 질문 카드 %d건: 추천안이 있던 %d건 가운데 추천안 수락 %d건, 다른 선택지 %d건, 직접 입력 %d건. 답하는 데 중앙값 %s초"
                     % (a["n"], a["with_rec"], a["accept"], a["other"], a["custom"], a["wait_med"]))
    lines.append("- 중단 %d회, 도구 실행 거절 %d회" % (k["interrupts"], k["rejects"]))
    if st["acts"]["n"]:
        lines.append("- 글의 행위 비율: " + ", ".join("%s %d%%" % (x["label"], round(100 * x["n"] / st["acts"]["n"])) for x in st["acts"]["mix"] if x["n"]))
        lines.append("- 교정 종류: " + ", ".join("%s %d건" % (x["label"], x["n"]) for x in st["fixes"]["kinds"] if x["n"]))
    lines.append("\n## 성향 축(-2 ~ +2, 세션 평균)")
    for t in st["traits"]:
        if t["n"]:
            lines.append("- %s ↔ %s: %+.1f (근거 세션 %d개) 예: %s" % (t["left"], t["right"], t["mean"], t["n"], " / ".join(e["why"] for e in t["examples"][:3])))
    lines.append("\n## 근거가 쌓인 원칙")
    for p in prs[:24]:
        e = ev.get(p["id"], [])
        if e:
            lines.append("- %s — %s (근거 %d건, 세션 %d개)" % (p["title"], p["statement"], len(e), len({x["sid"] for x in e})))
    cors = sorted((dict(x, sid=r["sid"]) for r in recs for x in ((r.get("obs") or {}).get("items") or []) if x["k"] == "c"), key=lambda x: -x["t"])[:25]
    if cors:
        lines.append("\n## 최근 교정 사례\n" + "\n".join("- [%s] 도우미: %s → 바란 것: %s" % (x["kind"], x["did"][:100], x["wanted"][:120]) for x in cors))
    decs = sorted((x for r in recs for x in ((r.get("obs") or {}).get("items") or []) if x["k"] == "d"), key=lambda x: -x["t"])[:30]
    if decs:
        lines.append("\n## 최근 결정 사례\n" + "\n".join("- %s → 고른 것: %s%s" % (x["situation"][:110], x["chose"][:90], (" (까닭: %s)" % x["reason"][:90]) if x["reason"] else "") for x in decs))
    sty = [s for r in sorted(recs, key=lambda r: -r["msgs"][-1][1])[:40] for s in ((r.get("obs") or {}).get("style") or [])][:50]
    if sty:
        lines.append("\n## 질의·지시 방식 관찰\n" + "\n".join("- " + s for s in sty))
    weeks = {}
    for r in sorted(recs, key=lambda r: r["msgs"][-1][1]):
        sm = (r.get("obs") or {}).get("summary")
        if sm:
            weeks.setdefault(_week(r["msgs"][-1][1]), []).append(sm)
    lines.append("\n## 주마다의 세션 요약")
    for wk in sorted(weeks):
        row = next((w for w in st["weekly"] if w["week"] == wk), None)
        lines.append("### %s%s" % (_week_label(wk), (" — 글 %d개, 세션 %d개, 교정 비율 %s%%" % (row["msgs"], row["sessions"], row["fix_pct"] if row["fix_pct"] is not None else "?")) if row else ""))
        lines += ["- " + s[:220] for s in weeks[wk][-10:]]
    body = "\n".join(lines)
    key = hashlib.sha1(body.encode()).hexdigest()[:16]
    old = model.get("portrait") or {}
    if old.get("key") == key:
        return False
    m = _ask(SYSTEM_PORTRAIT, body + "\n\n## 할 일\n이 사용자의 업무 페르소나를 정리하라.", acc, max_tokens=7000)

    def strs(v, n):
        return [_s(x, 300) for x in (v if isinstance(v, list) else []) if _s(x)][:n]
    pb = [{"when": _s(x.get("when")), "then": _s(x.get("then")), "basis": _s(x.get("basis")),
           "level": _s(x.get("level"), 10).lower() if _s(x.get("level"), 10).lower() in ("auto", "suggest", "ask") else "ask"}
          for x in (m.get("playbook") if isinstance(m.get("playbook"), list) else []) if isinstance(x, dict) and _s(x.get("when")) and _s(x.get("then"))][:12]
    model["portrait"] = {
        "key": key, "t": time.time(), "archetype": _s(m.get("archetype"), 40), "tagline": _s(m.get("tagline"), 200), "portrait": _s(m.get("portrait"), 1200),
        "request_style": strs(m.get("request_style"), 6), "values": strs(m.get("values"), 7), "friction": strs(m.get("friction"), 7),
        "thinking_flow": [{"step": _s(x.get("step"), 30), "desc": _s(x.get("desc"))} for x in (m.get("thinking_flow") if isinstance(m.get("thinking_flow"), list) else [])
                          if isinstance(x, dict) and _s(x.get("step"))][:7],
        "playbook": pb,
        "evolution": [{"period": _s(x.get("period"), 30), "note": _s(x.get("note"))} for x in (m.get("evolution") if isinstance(m.get("evolution"), list) else [])
                      if isinstance(x, dict) and _s(x.get("note"))][:12]}
    _save_json(MODEL_FILE, model)
    return True


# ======================================================================== 통계(모델 없음)

ACT_KO = {"new": "새 일 지시", "extend": "덧붙임·다음 단계", "fix": "결과 교정", "redirect": "방향 전환", "ask": "질문·확인", "decide": "선택·결정",
          "approve": "승인·진행", "hold": "보류·중단", "info": "정보 제공", "etc": "그 밖"}
GROUP_KO = {"order": "지시", "fix": "교정·전환", "ask": "질문", "decide": "결정·승인", "etc": "그 밖"}
FIX_KO = {"scope": "범위를 넘음", "misread": "요청을 잘못 이해", "quality": "품질이 모자람", "noconfirm": "묻지 않고 진행", "overask": "불필요하게 물음·더딤",
          "verbose": "설명이 길거나 어려움", "fact": "사실·수치 오류", "format": "형식·언어·표현", "other": "그 밖"}
PRIN_KO = {"decide": "판단 기준", "avoid": "하지 말 것", "prefer": "선호", "process": "진행 방식", "talk": "보고·소통"}


def _med(v):
    return round(statistics.median(v)) if v else None


def _bins(vals, edges):
    out = [0] * (len(edges) + 1)
    for v in vals:
        out[next((i for i, e in enumerate(edges) if v <= e), len(edges))] += 1
    return out


def stats(recs, model=None):
    heat = [[0] * 24 for _ in range(7)]
    daily, weekly, lens, gaps, works = {}, {}, [], [], []
    hours = {}                     # (날, 시) → 세션 집합
    acts, groups_w, trans = dict.fromkeys(ACTS, 0), {}, {g: dict.fromkeys(GROUPS, 0) for g in GROUPS}
    fixes, fix_ex = dict.fromkeys(FIX_KINDS, 0), {}
    flags = dict.fromkeys((F_QUOTE, F_ASK, F_ATTACH, F_LONG, F_LIST, F_REF, F_CODE), 0)
    projects, entries, backends = {}, {}, {}
    trait_rows = {k: [] for k in TRAIT_KEYS}
    asks = []
    n_msgs = interrupts = rejects = 0
    seen_ev = set()
    for r in recs:
        msgs = r["msgs"]
        sk = _skip.get(r["sid"]) or ()
        proj = os.path.basename((r.get("cwd") or "").rstrip("/")) or "(모름)"
        ent = "Bridge" if r.get("bridge") else {"cli": "터미널", "claude-desktop": "데스크톱 앱"}.get(r.get("entry") or "", r.get("entry") or "그 밖")
        entries[ent] = entries.get(ent, 0) + 1
        qw = sum(v for k, v in (r.get("models") or {}).items() if "qwen" in k.lower())
        be = "Qwen4" if (r.get("backend") == "qwen" or qw > sum((r.get("models") or {}).values()) / 2) else "Claude"
        backends[be] = backends.get(be, 0) + 1
        obs = r.get("obs") or {}
        prev_g = None
        for i, (off, ts, n, fl, gap, work) in enumerate(msgs):
            if i in sk:
                continue
            lt = time.localtime(ts)
            heat[lt.tm_wday][lt.tm_hour] += 1
            day, wk = time.strftime("%Y-%m-%d", lt), _week(ts)
            d = daily.setdefault(day, {"msgs": 0, "chars": 0, "sids": set()})
            d["msgs"] += 1
            d["chars"] += n
            d["sids"].add(r["sid"])
            hours.setdefault((day, lt.tm_hour), set()).add(r["sid"])
            w = weekly.setdefault(wk, {"msgs": 0, "sids": set(), "lens": [], "acts": 0, "fix": 0, "ask_rec": 0, "ask_acc": 0, "interrupts": 0, "gaps": []})
            w["msgs"] += 1
            w["sids"].add(r["sid"])
            w["lens"].append(n)
            lens.append(n)
            if gap is not None:
                gaps.append(gap)
                w["gaps"].append(gap)
            if work is not None:
                works.append(work)
            for f in flags:
                if fl & f:
                    flags[f] += 1
            projects[proj] = projects.get(proj, 0) + 1
            a = (obs.get("acts") or {}).get(str(i))
            if a:
                acts[a] += 1
                g = ACT_GROUP[a]
                gw = groups_w.setdefault(wk, dict.fromkeys(GROUPS, 0))
                gw[g] += 1
                w["acts"] += 1
                w["fix"] += g == "fix"
                if prev_g:
                    trans[prev_g][g] += 1
                prev_g = g
            else:
                prev_g = None
        n_msgs += len(msgs) - len(sk)
        for t in r.get("rejects") or []:
            if ("j", t) not in seen_ev:
                seen_ev.add(("j", t))
                rejects += 1
        for t in r.get("interrupts") or []:
            if ("i", t) in seen_ev:
                continue
            seen_ev.add(("i", t))
            interrupts += 1
            if _week(t) in weekly:
                weekly[_week(t)]["interrupts"] += 1
        for a in r.get("asks") or []:
            if ("a", a["t"], a["q"][:40]) in seen_ev:
                continue
            seen_ev.add(("a", a["t"], a["q"][:40]))
            asks.append(dict(a, sid=r["sid"]))
            w = weekly.get(_week(a["t"]))
            if w and a["rec"] >= 0 and not a["multi"]:
                w["ask_rec"] += 1
                w["ask_acc"] += a["pick"] == a["rec"]
        for x in obs.get("items") or []:
            if x["k"] == "c":
                fixes[x["kind"]] += 1
                fix_ex.setdefault(x["kind"], []).append({"sid": r["sid"], "t": x["t"], "did": x["did"], "wanted": x["wanted"], "rule": x["rule"]})
        tv = obs.get("traits") or []
        for k in TRAIT_KEYS:
            sc = [(c["v"][k]["score"], c["n"], c["v"][k]["why"], c["t"]) for c in tv if k in c["v"]]
            if sc:
                tot = sum(x[1] for x in sc)
                trait_rows[k].append({"sid": r["sid"], "score": round(sum(x[0] * x[1] for x in sc) / tot, 2), "why": sc[-1][2], "t": sc[-1][3]})
    days = sorted(daily)
    conc = [len(v) for v in hours.values()]
    per_sess = [len(r["msgs"]) - len(_skip.get(r["sid"]) or ()) for r in recs]
    single = [a for a in asks if not a["multi"]]
    with_rec = [a for a in single if a["rec"] >= 0]
    waits = [a["wait"] for a in asks if a.get("wait") is not None]
    n_acts = sum(acts.values())
    wk_rows = []
    for wk in sorted(weekly):
        w = weekly[wk]
        gw = groups_w.get(wk) or {}
        wk_rows.append({"week": wk, "label": _week_label(wk), "msgs": w["msgs"], "sessions": len(w["sids"]), "len_med": _med(w["lens"]), "gap_med": _med(w["gaps"]),
                        "fix_pct": round(100 * w["fix"] / w["acts"], 1) if w["acts"] >= 5 else None,
                        "rec_pct": round(100 * w["ask_acc"] / w["ask_rec"]) if w["ask_rec"] >= 3 else None, "ask_rec": w["ask_rec"],
                        "interrupts": w["interrupts"], "groups": [gw.get(g, 0) for g in GROUPS]})
    traits = []
    for k, left, right in TRAITS:
        rows = sorted(trait_rows[k], key=lambda x: x["t"])
        sc = [x["score"] for x in rows]
        byw = {}
        for x in rows:
            byw.setdefault(_week(x["t"]), []).append(x["score"])
        traits.append({"key": k, "left": left, "right": right, "n": len(sc), "mean": round(statistics.fmean(sc), 2) if sc else None,
                       "sd": round(statistics.pstdev(sc), 2) if len(sc) > 1 else 0, "scores": sc,
                       "hist": [sum(1 for s in sc if round(s) == v) for v in (-2, -1, 0, 1, 2)],
                       "weekly": [{"week": w, "label": _week_label(w), "mean": round(statistics.fmean(v), 2), "n": len(v)} for w, v in sorted(byw.items())],
                       "examples": [{"sid": x["sid"], "score": x["score"], "why": x["why"], "t": x["t"]} for x in sorted(rows, key=lambda x: (-abs(x["score"]), -x["t"]))[:5]]})
    top = sorted(projects.items(), key=lambda x: -x[1])
    proj = [{"name": k, "n": v} for k, v in top[:8]] + ([{"name": "그 밖 %d곳" % (len(top) - 8), "n": sum(v for _, v in top[8:])}] if len(top) > 8 else [])
    return {
        "kpi": {"sessions": len(recs), "msgs": n_msgs, "days": len(days), "first": days[0] if days else "", "last": days[-1] if days else "",
                "len_med": _med(lens) or 0, "len_p90": round(sorted(lens)[int(len(lens) * .9)]) if lens else 0, "per_session_med": _med(per_sess),
                "gap_med": _med(gaps), "work_med": _med(works), "interrupts": interrupts, "rejects": rejects,
                "conc_med": _med(conc), "conc_max": max(conc) if conc else 0, "analyzed": sum(1 for r in recs if r.get("obs")),
                "analyzed_msgs": n_acts, "fix_pct": round(100 * (acts["fix"] + acts["redirect"]) / n_acts, 1) if n_acts else None},
        "heat": heat,
        "daily": [{"day": d, "msgs": daily[d]["msgs"], "sessions": len(daily[d]["sids"]), "chars": daily[d]["chars"],
                   "conc": max((len(v) for (dd, _), v in hours.items() if dd == d), default=0)} for d in days],
        "weekly": wk_rows,
        "lens": {"edges": list(LEN_BINS), "n": _bins(lens, LEN_BINS)},
        "gaps": {"edges": list(GAP_BINS), "n": _bins(gaps, GAP_BINS)},
        "flags": [{"label": lb, "n": flags[f]} for f, lb in ((F_ASK, "물음이 들어 있음"), (F_QUOTE, "인용·따옴표로 짚음"), (F_REF, "주소·경로를 줌"), (F_LONG, "네 줄 이상"),
                                                              (F_LIST, "목록으로 나열"), (F_CODE, "코드·명령 표기"), (F_ATTACH, "그림·파일 첨부"))],
        "acts": {"n": n_acts, "mix": [{"key": a, "label": ACT_KO[a], "n": acts[a]} for a in sorted(ACTS, key=lambda a: -acts[a])],
                 "groups": [{"key": g, "label": GROUP_KO[g]} for g in GROUPS],
                 "trans": [[trans[a][b] for b in GROUPS] for a in GROUPS]},
        "fixes": {"n": sum(fixes.values()), "kinds": [{"key": k, "label": FIX_KO[k], "n": fixes[k],
                                                       "examples": sorted(fix_ex.get(k, []), key=lambda x: -x["t"])[:4]} for k in sorted(FIX_KINDS, key=lambda k: -fixes[k])]},
        "asks": {"n": len(asks), "with_rec": len(with_rec), "accept": sum(1 for a in with_rec if a["pick"] == a["rec"]),
                 "other": sum(1 for a in with_rec if a["pick"] >= 0 and a["pick"] != a["rec"]), "custom": sum(1 for a in with_rec if a["pick"] < 0),
                 "no_rec": len(single) - len(with_rec), "multi": len(asks) - len(single), "wait_med": _med(waits),
                 "waits": {"edges": list(GAP_BINS), "n": _bins(waits, GAP_BINS)},
                 "by_pos": [sum(1 for a in single if a["pick"] == i) for i in range(4)] + [sum(1 for a in single if a["pick"] < 0)],
                 "recent": [{"sid": a["sid"], "t": a["t"], "q": a["q"][:200], "ans": a["ans"][:120], "how": "custom" if a["pick"] < 0 else "rec" if a["pick"] == a["rec"] else "other" if a["rec"] >= 0 else "plain",
                             "wait": a.get("wait")} for a in sorted(asks, key=lambda a: -a["t"])[:14]]},
        "traits": traits, "projects": proj,
        "entries": [{"name": k, "n": v} for k, v in sorted(entries.items(), key=lambda x: -x[1])],
        "backends": [{"name": k, "n": v} for k, v in sorted(backends.items(), key=lambda x: -x[1])],
    }


def _principles_view(model, recs):
    ev = _evidence(model, recs)
    titles = {r["sid"]: (r.get("title") or r.get("title_q") or "")[:60] for r in recs}
    out = []
    for p in model.get("principles") or []:
        e = sorted(ev.get(p["id"], []), key=lambda x: -x["t"])
        if not e:
            continue
        sids = {x["sid"] for x in e}
        out.append({"id": p["id"], "title": p["title"], "statement": p["statement"], "kind": p["kind"], "kind_ko": PRIN_KO.get(p["kind"], p["kind"]),
                    "n": len(e), "sessions": len(sids), "first": min(x["t"] for x in e), "last": e[0]["t"],
                    "by": {k: sum(1 for x in e if x["k"] == k) for k in ("d", "c", "r")},
                    "strength": "high" if len(sids) >= 5 else "mid" if len(sids) >= 3 else "low",
                    "evidence": [{"sid": x["sid"], "title": titles.get(x["sid"], ""), "t": x["t"], "k": x["k"],
                                  "text": (x.get("situation", "") + " → " + x.get("chose", "")) if x["k"] == "d"
                                  else (x.get("did", "") + " → " + x.get("wanted", "")) if x["k"] == "c" else (x.get("quote") or x.get("rule", ""))} for x in e[:6]]})
    out.sort(key=lambda p: (-p["sessions"], -p["n"]))
    return out


def view():
    """화면에 보낼 것 — 모델을 부르지 않는다."""
    _load_recs()
    if time.time() - _scan_at > 600 and _scan_busy.acquire(blocking=False):   # 가끔 조용히 다시 훑는다(수치만)
        _scan_busy.release()
        threading.Thread(target=_safe_scan, daemon=True).start()
    recs = _humans()
    model = load_model()
    with _run_lock:
        run = dict(_running) if _running else None
    pend = _pending(recs)
    return {"stats": stats(recs, model) if recs else None, "principles": _principles_view(model, recs), "portrait": model.get("portrait"),
            "last_run": model.get("last_run"), "running": run, "pending": len(pend), "pending_msgs": sum(_new_msgs(r) for r in pend),
            "scanned": _scan_at, "traits_def": [{"key": k, "left": a, "right": b} for k, a, b in TRAITS], "now": time.time()}


def _safe_scan():
    try:
        scan()
    except Exception:
        traceback.print_exc()


# ======================================================================== 실행

def start(fresh=False):
    global _running
    with _run_lock:
        if _running:
            return dict(_running), False
        _running = {"state": "running", "done": 0, "total": 0, "note": "대화 파일을 훑는 중", "t0": time.time()}
        snap = dict(_running)
    threading.Thread(target=_run, args=(bool(fresh),), daemon=True).start()
    return snap, True       # 실행이 바로 끝나(예: Qwen4 꺼짐) _running이 비어도 괜찮게 미리 떠 둔다


def _progress(**kw):
    with _run_lock:
        if _running is not None:
            _running.update(kw)
            ev = dict(_running)
        else:
            ev = dict(kw)
    _pub({"t": "persona", **ev})


def _run(fresh):
    global _running
    t0 = time.time()
    acc = {"calls": 0, "prompt": 0, "completion": 0}
    try:
        if not qwen_ok():
            raise QwenDown(digest.helper_down("persona"))
        scan()
        recs = _humans()
        todo = recs if fresh else _pending(recs)
        todo = [r for r in todo if os.path.exists(r["path"])]
        _progress(total=len(todo) + 2, done=0, note="세션 %d개를 읽는 중" % len(todo) if todo else "새로 읽을 세션 없음")
        errors, done = [], 0
        lock = threading.Lock()

        def one(r):
            a = {"calls": 0, "prompt": 0, "completion": 0}
            try:
                _analyze(r, a, fresh)
            finally:
                with lock:
                    for k in acc:
                        acc[k] += a[k]
        with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(one, r): r for r in todo}
            for f in concurrent.futures.as_completed(futs):
                try:
                    f.result()
                except QwenDown:
                    raise
                except Exception as e:
                    traceback.print_exc()
                    errors.append({"sid": futs[f]["sid"], "error": "%s: %s" % (type(e).__name__, e)})
                done += 1
                _progress(done=done)
        model = load_model()
        if fresh:
            model = {"principles": [], "next": 1, "folded": {}, "portrait": None, "last_run": model.get("last_run")}
        n_fold = _fold(model, recs, acc, lambda note: _progress(note=note))
        _merge(model, recs, acc)
        _progress(done=len(todo) + 1, note="페르소나를 정리하는 중")
        remade = _portrait(model, recs, stats(recs, model), acc) if any(r.get("obs") for r in recs) else False
        info = {"t": time.time(), "elapsed": round(time.time() - t0, 1), "analyzed": len(todo), "folded": n_fold, "portrait": remade,
                "usage": acc, "errors": errors}
        model["last_run"] = info
        _save_json(MODEL_FILE, model)
        with _run_lock:
            _running = None
        _pub({**info, "t": "persona", "state": "done", "at": info["t"]})
    except Exception as e:   # noqa — 화면에 그대로
        if not isinstance(e, QwenDown):
            traceback.print_exc()
        with _run_lock:
            _running = None
        _pub({"t": "persona", "state": "error", "error": str(e) if isinstance(e, QwenDown) else "%s: %s" % (type(e).__name__, e),
              "qwen_down": isinstance(e, QwenDown)})


def warm():
    try:
        scan()
    except Exception:
        traceback.print_exc()
