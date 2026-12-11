# 구조

[English](architecture.md) · **한국어**

```
브라우저 ── https ── 역방향 프록시 ── 127.0.0.1:8198  Bridge 서버(server/app.py, ThreadingHTTPServer)
                                        │
                                        ├─ REST + SSE(상태, 실시간 출력, 권한 요청)
                                        ├─ WebSocket(웹 터미널, pty)
                                        │
                 세션마다               │
     ┌──────────────────────────────────┴──────────┐
     │ tmux -L bridge  ·  세션 b-<id>              │
     │   holder.py ── claude -p (stream-json) ─────┼──→ Anthropic  또는  로컬 관문 → vLLM
     │      ⇅ ~/bridge-data/runs/<id>.<시각>/ 파일 │
     └─────────────────────────────────────────────┘
                                        │
                                        ├─ ~/.claude/projects/*.jsonl   대화 기록(Bridge는 읽기만)
                                        ├─ GPU 서버: 작업 줄 API + 상태 API
                                        └─ 로컬 모델: /v1/chat/completions(업무 지도·요약), /metrics(사용량)
```

## 설계에서 고른 것

**엔진은 Claude Code, Bridge는 조종석.** 세션은 `claude -p --input-format stream-json --output-format stream-json
--permission-prompt-tool stdio` 프로세스입니다. Bridge는 사용자 메시지를 JSON 줄로 보내고 돌아오는 것(글자, 도구 호출, 결과,
권한 요청)을 그립니다. 에이전트를 다시 만들지 않으므로 CLI의 새 기능 — 모델, effort 단계, 슬래시 명령, MCP 서버, 스킬 — 이
저절로 따라옵니다. 모델 목록과 모델마다 되는 effort 단계는 CLI의 `initialize` 응답에서 받습니다.

**대화 기록을 복사하지 않습니다.** 기록은 Claude Code의 `~/.claude/projects/<폴더>/<세션>.jsonl`을 그대로 읽습니다.
Bridge에서 시작한 대화를 터미널(`claude --resume`)이나 데스크톱 앱에서 이어 갈 수 있고 그 반대도 됩니다. 「이어 하기」는 어디서
시작했든 그 폴더의 모든 대화를 보여 줍니다. 토큰 사용량·링크 탭·요약·업무 지도도 같은 파일을 늘어난 부분만 읽습니다(읽은 위치를 기억).

**로컬 모델은 또 하나의 엔진일 뿐, 다른 코드 경로가 아닙니다.** 로컬 세션은 같은 CLI에 `ANTHROPIC_BASE_URL`·인증 토큰·모든
모델 별칭을 내 관문으로 돌린 것입니다. 도구·권한·이어 하기는 똑같이 동작합니다.

**표준 라이브러리만.** `http.server`, `threading`, `pty`, `subprocess`, `json`. 화면은 손으로 쓴 ES 모듈입니다.
빌드도 `pip install`도 없고, 배포는 `rsync`입니다.

## 서버가 죽어도 살아남는 세션

CLI 프로세스는 서버의 자식이 아닙니다. `server/holder.py`가 전용 소켓의 tmux 세션(`tmux -L bridge`) 안에서 띄우고,
양쪽은 실행 폴더의 파일로만 주고받습니다.

| 파일 | 쓰는 쪽 | 내용 |
| --- | --- | --- |
| `spec.json` | 서버 | 인자, 작업 폴더, 환경 |
| `in.jsonl` | 서버 | CLI의 stdin으로 갈 줄. `{"type": "bridge_close"}`면 입력을 닫음 |
| `out.jsonl` | 붙잡이 | CLI의 stdout 그대로 |
| `pid.json`, `rc` | 붙잡이 | 프로세스 번호, 다 쓴 뒤의 종료 코드 |
| `bridge.json` | 서버 | `out.jsonl`을 어디까지 처리했는지 |

서버가 멈춰도 — 충돌, `SIGKILL`, 새 배포, launchd 재시작 — 턴은 그대로 계속됩니다. 다시 뜬 서버는 살아 있는 실행 폴더를 찾아
`out.jsonl`을 처음부터 조용히 다시 읽어 메모리 상태(돌던 턴, 쓰다 만 글자, 답하지 않은 권한 카드)를 되살리고, 기록해 둔 위치
뒤부터 평소처럼 처리합니다. 그래서 아무것도 두 번 세지 않습니다. 서버가 없는 동안 뜬 권한 요청도 돌아왔을 때 그대로 기다리고 있습니다.

그 결과:

- `./deploy_mac.sh restart`는 언제 해도 안전합니다. Bridge 자신을 고치고 있는 세션 안에서도 됩니다. 세션이나 웹 터미널 안에서는
  `restart.request` 파일만 남기고, 서버가 launchd로 스스로 다시 뜹니다.
- 붙잡이는 `SIGHUP`을 무시하고 턴이 도는 동안 `caffeinate -i`를 잡아 둡니다. 서버가 내려가 있어도 Mac이 턴 도중에 잠들지 않습니다.
- 막지 못하는 것: 재부팅·로그아웃(다음 메시지에서 `--resume`으로 이어 감), 그리고 서버의 자식인 웹 터미널과 곁 대화.
- 들여다보기: `tmux -L bridge ls`, `tmux -L bridge attach -t <이름>`.

조용한 프로세스는 쉬는 시간 한도(기본 30분)가 지나면 내립니다. 대화는 남아 있고 다음 메시지가 `--resume`으로 새 프로세스를 띄웁니다.

## 권한 방식

도구 권한 요청은 stdio 제어 메시지로 와서 카드로 보이고, 답도 같은 길로 돌아갑니다. 방식은 CLI의 권한 방식에 Bridge가 만든 하나를
더한 것입니다.

- **검토만**은 CLI를 `--permission-mode dontAsk`, `--disallowedTools Edit Write MultiEdit NotebookEdit`, 덧붙인
  읽기 전용 지시로 띄우고 메시지마다 꼬리표를 붙입니다. 거부 목록은 띄울 때만 들어가므로, 이 방식으로 바꾸거나 풀면 쉬는 프로세스를
  다시 띄웁니다.

## 곁 대화, 심층, 울트라

셋 다 같은 방법을 씁니다. `claude -p --resume <세션> --fork-session --no-session-persistence`에 읽기 전용 도구만.
갈래는 대화 전체를 보고, 프롬프트 캐시를 함께 쓰며, 아무것도 남기지 않습니다.

- **곁 대화**는 본 턴이 도는 동안 질문에 답합니다.
- **울트라**(로컬 모델)는 관점이 다른 갈래 세 개를 먼저 돌리고, 그 초안을 사용자 메시지 뒤에 붙여 본 세션이 비교한 뒤 실행하게 합니다.
- **심층**(로컬 모델)은 턴이 끝나면 자동 검토 메시지를 한 번 보냅니다.

## 업무 지도

`server/tasks.py`가 보드를 가집니다. 나무 구조의 노드, 형제 사이의 연결선, 잎에서 올려 계산하는 상태, 모든 변경을 되돌릴 수 있게
하는 조작 기록. 화면·텍스트 칸·프롬프트 칸·`tb`·자동화 어느 쪽에서 고치든 같은 조작(`add`·`update`·`log`·`link`·`edge`·
`move`·`remove`)의 묶음입니다.

`server/tasksync.py`는 자동화를 작업 스레드 하나로 차례로 돌립니다. 코딩 세션과 함께 쓰는 로컬 모델에 겹쳐 보내지 않기 위해서입니다.
새 대화 자리 정하기, 턴 끝 동기화(45초 모아서, 노드마다 간격 제한), 그래프 짜기, 프롬프트 칸 지시 옮기기. 모델의 답은 사본에 조작
하나씩 먼저 적용해 보고, 틀린 조작은 묶음 전체를 실패시키지 않고 뺍니다.

## GPU 판

브라우저는 어디에나 있을 수 있으므로, 서버가 GPU 서버의 API 두 개를 대신 부르고(2초 캐시) 한 줄 판정과 함께 하나로 합칩니다.
사용률은 10초마다 재서 1시간 분량을 시간 띠용으로 들고 있습니다. 승인과 취소는 작업 줄 API로 넘깁니다.
[gpu-api.ko.md](gpu-api.ko.md) 참고.

## 소스 지도

```
server/
  app.py         HTTP 경로, SSE 허브, 화면 파일, 로그인 검사
  runner.py      세션 수명, CLI 프로토콜, 권한 흐름, 모델 목록, 스스로 다시 뜨기
  holder.py      tmux 안에서 CLI 프로세스 하나를 살려 둠(혼자 도는 파일, 표준 라이브러리만)
  transcript.py  Claude Code 대화 기록 읽기            usage.py   토큰 집계
  store.py       state.json(프로젝트·세션·설정)        auth.py    비밀번호·토큰·1회용 링크
  files.py  term.py  links.py  archive.py               파일/git, pty 터미널, URL 목록, 보관
  btw.py  deep.py  sumup.py  kofix.py                   곁 대화, 심층/울트라, 흐름 요약, 한국어 정제
  tasks.py  tasksync.py  taskapi.py  taskconv.py        업무 지도 보드, 자동화, API, 대화 읽기
  gpu2.py  qwenuse.py                                   GPU 서버 클라이언트, 로컬 모델 하루 사용량
  config.py                                             설정
web/             index.html, js/(ES 모듈), css/, vendor/(xterm, marked, highlight.js, DOMPurify)
bin/             bridge(관리 명령), tb(업무 지도 명령줄)
tools/           mock_gpu.py
tests/           서버를 따로 띄워 도는 전 구간 시험
```
