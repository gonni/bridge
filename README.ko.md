# Bridge

[English](README.md) · **한국어**

**Claude Code와 내 로컬 LLM을 브라우저에서 부리는 작업대 — 완전한 원격 개발을 위해 만들었습니다.**

Bridge는 내 Mac에서 돌면서, 그 Mac을 어느 브라우저(휴대폰 포함)에서든 들어갈 수 있는 원격 코딩 작업장으로 만들어 줍니다.
세션 하나하나는 내 프로젝트 폴더에서 일하는 진짜 [Claude Code](https://claude.com/claude-code) 프로세스입니다.
세션마다 어떤 모델로 돌릴지 고르고 — Claude 또는 내 GPU 서버에서 돌리는 모델 — 대화 옆에서는 평소 ssh로 들어가 확인하던
것들을 바로 봅니다. GPU와 작업 줄 상태, 터미널, 파일, git, 그리고 여러 세션이 지금 무슨 일을 하고 있는지 정리해 주는 업무 지도.

![Bridge: 왼쪽은 코딩 세션, 오른쪽은 GPU 서버 상태](docs/images/hero.png)

## 왜 만들었나

원격에서 코딩 에이전트를 쓰려면 보통 여러 단계를 거칩니다. 웹 터미널을 열고, tmux에 붙고, CLI를 띄우고, 나중에 다른 곳에서
다시 붙습니다. 되기는 하지만 휴대폰에서는 불안하고, 파일을 붙이기 번거롭고, 로컬 모델을 돌리는 GPU가 바쁜지 보려면 창을 하나 더
열어야 합니다.

Bridge는 이 과정을 화면 하나로 바꿉니다.

- **세션마다 원하는 모델.** Claude 모델은 Claude Code CLI가 알려 주는 목록 그대로, 로컬 모델은 Anthropic 형식 관문을 거쳐서.
  모델·생각 세기(effort)·권한 방식을 입력창에서 바로 바꿉니다.
- **GPU·LLM 모니터링 내장.** 사용률, 전력, 누가 VRAM을 쓰는지, RAM, 작업 줄, 로컬 모델이 오늘 처리한 토큰 수.
- **업무 지도.** 주제와 단계를 그래프로 그리고, 그 일을 하는 대화를 연결해 두면 로컬 모델이 진행 상황을 맞춰 줍니다.
- **원격에 맞춘 세부 기능.** 서버가 다시 떠도 세션이 살아 있고, 연결이 끊겨도 턴은 계속 돌며, 파일은 끌어다 놓아 붙이고,
  통신 상태 표시가 느린 구간이 내 쪽인지 집 쪽인지 알려 줍니다.

## 둘러보기

### 세션마다 모델 고르기

| | |
| --- | --- |
| ![모델·권한·effort를 고르는 입력창](docs/images/composer.png) | 입력창에 고르기 단추 네 개가 있습니다. **엔진**(Claude 또는 로컬 모델), **모델**, **권한 방식**, **effort**. Claude 모델 목록과 모델마다 되는 effort 단계는 Claude Code CLI에서 직접 받아 오므로, 새 모델이 나와도 Bridge를 고칠 필요가 없습니다. 로컬 엔진은 같은 Claude Code CLI를 내 관문(예: vLLM 앞의 LiteLLM)으로 향하게 해서 돌립니다. |

권한 방식은 *모두 허용*, *편집 자동 허용*, *매번 묻기*, *계획 먼저*, *검토만*(읽기 전용 — 편집 도구를 막음), *자동 판단*입니다.
「매번 묻기」에서는 도구 실행이 카드로 떠서 답을 기다립니다.

![셸 명령에 대한 권한 요청 카드](docs/images/permission.png)

로컬 모델 세션에는 몇 가지가 더 있습니다. 내 장비의 모델은 한 번 더 불러도 돈이 들지 않기 때문입니다.
**심층** effort는 턴이 끝나면 자동 검토 턴을 한 번 더 돌리고, **울트라**는 먼저 읽기 전용 갈래 세 개(직접·비판·대안)를 돌린 뒤
본 세션이 비교·종합합니다. 「한국어 정제」 단추는 양자화된 다국어 모델이 한국어 답에 흘리는 한자·가나 낱말을 한국어로 바꿔 줍니다.

![로컬 Qwen4 모델로 도는 세션](docs/images/qwen-session.png)

### GPU·로컬 LLM 모니터링

<img src="docs/images/gpu-panel.png" width="420" align="right" alt="GPU 판">

GPU 판은 「지금 무거운 작업을 넣어도 되나?」에 한눈에 답합니다.

- 한 줄 판정(여유 / 사용 중 / 줄 서 있음 / 승인 대기) — 사이드바 맨 위에도 한 줄로 보입니다
- GPU별 카드: 사용률, 한도 대비 전력, 누가 쓰는지 나눈 VRAM(상주 모델·작업 줄 작업·그 밖)
- 보통 가장 먼저 모자라는 RAM
- 실행 중·대기 중 작업과 **승인 · 멈추기 · 빼기 · 기록** 단추 — 상주 LLM을 내려야 하는 작업은 승인을 기다립니다
- 최근 1시간 시간 띠: 바탕은 사용률, 막대는 작업 줄 작업
- 최근 끝난 작업과 스케줄러 기록

사이드바 아래에는 Claude 요금제 한도와 초기화 시각, 그리고 로컬 모델의 하루 사용량이 보입니다. 토큰·호출 수·캐시 적중률,
「유료 API였다면」 비용 추정, 시간대별 막대 — vLLM의 `/metrics`를 읽으므로 Bridge 밖에서 부른 호출까지 셉니다.

Bridge는 GPU 서버의 작은 HTTP API 두 개(작업 줄, 장비 상태)를 부릅니다. 형식은 [docs/gpu-api.ko.md](docs/gpu-api.ko.md)에
있고, `tools/mock_gpu.py`가 바로 돌려 볼 수 있는 가짜 서버입니다 — 이 문서의 화면도 그것으로 찍었습니다.

<br clear="right">

### 업무 지도

![업무 지도 전체: 주제마다 카드 하나](docs/images/tasks-overview.png)

주제마다 카드 하나에 진행률, 단계 띠, 막힌 단계, 다음에 시작할 수 있는 단계, 연결된 대화 수가 보입니다.
주제를 열면 그래프가 나옵니다.

![주제 그래프와 텍스트 칸, 프롬프트 칸](docs/images/tasks-graph.png)

- 단계는 나무 구조이고, 화살표는 「이것 다음」, 화살표 없는 형제는 병렬입니다. 상태는 잎에서 위로 집계됩니다.
- **텍스트 칸**은 같은 그래프를 Markdown이나 JSON으로 보여 줍니다. 글을 고치면 그래프가 미리 그려지고, 적용하면 되돌릴 수 있는
  한 묶음으로 저장됩니다.
- **프롬프트 칸**에 말로 지시하면(「빌드 점검 완료, 출시 다음에 보도자료 추가」) 로컬 모델이 그래프 조작으로 옮겨 바로 적용합니다.
  되돌릴 수 있습니다.
- **자동화:** 새 세션의 첫 턴이 끝나면 로컬 모델이 기존 단계에 연결할지, 새 주제로 등록하고 그래프를 짤지, 일회성 대화로 둘지
  정합니다. 연결된 대화의 턴이 끝나면 단계 상태와 기록을 맞춥니다. 한 일은 모두 되돌릴 수 있고, 「변경안만」으로 바꿀 수도 있습니다.

![단계 자세히: 상태·순서·연결 대화·진행 기록](docs/images/tasks-node.png)

명령줄 `tb`(`tb next`, `tb show`, `tb add`, `tb set` …)로 에이전트나 스크립트도 같은 지도를 씁니다.

### 그 밖의 작업 도구

| | |
| --- | --- |
| ![터미널 탭](docs/images/terminal.png) | **터미널** — 프로젝트 폴더의 진짜 셸(pty + WebSocket). 휴대폰용 보조 키 줄이 있습니다. |
| ![바뀐 파일과 비교](docs/images/git-diff.png) | **바뀐 파일** — 세션 폴더의 git 상태·기록·비교. |
| ![파일 탐색과 보기](docs/images/files.png) | **파일** — 둘러보고, 미리 보고, `@`로 프롬프트에 넣기. |
| ![곁 대화](docs/images/btw.png) | **곁 대화** — 돌고 있는 턴을 멈추지 않고 대화 내용에 대해 묻기. 세션을 읽기 전용으로 갈라 답만 받고, 대화 기록에는 남지 않습니다. |
| ![링크 탭](docs/images/links.png) | **링크** — 대화에 나온 모든 URL을 나온 순서대로, 출처(사용자·모델·도구)와 함께. 주소 속 토큰 값은 가립니다. |
| ![대화 흐름 요약](docs/images/summary.png) | **흐름 요약과 이어 가기** — 긴 세션을 로컬 모델이 요약·결정·규칙·남은 일로 정리합니다. 넘길 것을 골라 그 맥락으로 새 세션을 시작합니다. |
| ![토큰 사용량](docs/images/usage.png) | **토큰 사용량** — 세션의 맥락 크기, 프로젝트·모델별 입력/출력/캐시 합계. Claude Code의 대화 기록에서 직접 읽습니다. |
| ![통신 상태](docs/images/network.png) | **통신 상태** — 5초마다 왕복 시간을 재고, Cloudflare를 거치면 「내 쪽」과 「집 쪽」으로 나눠 보여 줍니다. |
| ![검토만](docs/images/readonly-review.png) | **검토만** — 두 엔진 모두에서 쓰는 읽기 전용 방식. 읽기·검색은 되고 편집 도구는 거절됩니다. |

그 밖에: 프로젝트별로 묶은 여러 세션 동시 진행, 고정·이름 바꾸기·옮기기·검색(⌘K), 끌어 놓기·붙여 넣기·단추로 파일 첨부(그림은
대화에 바로, 문서는 올린 뒤 경로로 전달), 도구 카드와 편집 비교가 붙는 실시간 출력, 작업 중에 보낸 메시지 대기열, `/명령`·`@파일`
자동 완성, 같은 폴더의 모든 Claude Code 대화 이어 하기(터미널·데스크톱 앱에서 시작한 것 포함), 체크섬을 확인하는 세션 보관(다른
디스크로 옮김), 프로젝트·세션 메모, 브라우저 알림, 밝은 화면과 어두운 화면.

![어두운 화면](docs/images/dark.png)

### 휴대폰에서

![휴대폰의 대화·세션 목록·업무 지도·GPU 판](docs/images/mobile.png)

## 구조

```
브라우저 ── https ── 역방향 프록시(nginx, Cloudflare …) ── 127.0.0.1:8198
                                                            │
      Bridge 서버(파이썬 표준 라이브러리만, launchd) ────────┤
        ├─ 세션마다 `claude -p --input-format stream-json` 프로세스 하나
        │    └─ tmux 안의 작은 붙잡이(holder)가 살려 둠. 서버와 붙잡이는 파일로만 주고받으므로
        │       서버가 죽거나 새로 배포되어도 돌던 턴은 계속된다
        ├─ 대화 기록은 Claude Code 자체 기록(~/.claude/projects/*.jsonl)
        │    → 같은 대화를 터미널이나 데스크톱 앱에서도 연다
        ├─ 웹 터미널: pty + WebSocket
        ├─ GPU 서버: 작업 줄 API + 상태 API(서버가 대신 부르고 캐시)
        └─ 로컬 모델: Claude Code → Anthropic 형식 관문 → vLLM 등
```

- **설치할 의존성이 없습니다.** 서버는 순수 파이썬, 화면은 ES 모듈과 함께 넣어 둔 라이브러리 네 개. 빌드 과정이 없습니다.
- **자료는 파일로 남습니다.** 상태는 `~/bridge-data`, 대화는 Claude Code가 두는 자리에 그대로.
- 자세한 것은 [docs/architecture.ko.md](docs/architecture.ko.md).

## 빠른 시작

필요한 것: macOS, Python 3.13(`/opt/homebrew/bin/python3.13`, 다르면 `PY=`로 지정), 로그인된 Claude Code CLI
(`~/.local/bin/claude`), `tmux`(권장 — 없어도 세션은 돌지만 tmux 창은 없습니다).

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env     # 선택: 공개 주소, 로컬 모델, GPU 서버
./deploy_mac.sh restart              # ~/opt/bridge 에 설치하고 launchd 작업을 등록해 띄움
bridge passwd                        # 로그인 비밀번호 정하기(10자 이상)
open http://127.0.0.1:8198/
```

설치하지 않고 둘러보려면 임시 자료 폴더로 그 자리에서 띄웁니다.

```bash
python3 tools/mock_gpu.py &                                   # 선택: 가짜 GPU 서버(:8394)
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try \
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 \
  python3 -m server.app &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try python3 bin/bridge login-link   # 한 번 쓰는 로그인 주소 출력
```

밖에서 들어오려면 `127.0.0.1:8198` 앞에 HTTPS 역방향 프록시를 둡니다. nginx 예시와 보안 점검 목록은
[docs/setup.ko.md](docs/setup.ko.md)에 있습니다.

## 문서

| | 한국어 | English |
| --- | --- | --- |
| 설치·역방향 프록시·보안 | [setup.ko.md](docs/setup.ko.md) | [setup.md](docs/setup.md) |
| 모든 설정(`BRIDGE_*`) | [configuration.ko.md](docs/configuration.ko.md) | [configuration.md](docs/configuration.md) |
| 구조와 내부 동작 | [architecture.ko.md](docs/architecture.ko.md) | [architecture.md](docs/architecture.md) |
| GPU 서버 API 형식 | [gpu-api.ko.md](docs/gpu-api.ko.md) | [gpu-api.md](docs/gpu-api.md) |

## 현재 상태와 한계

- **한 사람이 자기 장비에서 쓰는 도구입니다.** 로그인한 사람은 내 macOS 사용자 권한으로 명령을 돌릴 수 있습니다. 비밀번호와 주소를
  그만큼 조심해서 다루세요.
- 지금은 **macOS 전용**입니다(launchd, `caffeinate`, zsh 로그인 환경).
- **화면은 한국어**입니다. 문구가 아직 분리되어 있지 않습니다.
- 로컬 엔진은 화면에 **Qwen4**로 나옵니다. 이 모델을 중심으로 만들었기 때문입니다. 모델 이름·관문·주소는 설정이라 관문이 내주는
  어떤 모델이든 됩니다. effort 대응(`low / high / xhigh`)은 Qwen4의 생각 단계를 따릅니다.
- GPU 판은 [docs/gpu-api.ko.md](docs/gpu-api.ko.md)의 API 두 개가 있어야 합니다. 만든 사람이 쓰는 스케줄러는 이 저장소에 들어
  있지 않습니다. 설정이 없으면 GPU 탭은 숨겨집니다.

## 라이선스

[MIT](LICENSE). 함께 들어 있는 브라우저 라이브러리는 각자의 라이선스를 따릅니다 —
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Bridge는 독립 프로젝트이며 Anthropic이나 Qwen 제작자와 관계가 없습니다.
