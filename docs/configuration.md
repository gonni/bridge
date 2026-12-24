# Configuration

**English** · [한국어](configuration.ko.md)

All settings are environment variables named `BRIDGE_*`. They are looked up in this order:

1. the process environment (for example the launchd plist),
2. `bridge.env` next to the installed `server/` folder — `deploy_mac.sh` copies your `deploy.env` there,
3. when running straight from a checkout, `deploy.env` in the repository root.

`deploy.env` is ignored by git. Start from `deploy.env.example`. After editing: `./deploy_mac.sh restart`.

## Environment settings in the UI

Models, the background model and the GPU can be set under **Settings › Environment** without editing a file. With nothing
set, only Claude (and Codex, if installed) shows up — no local model or GPU is required.

```
UI (Environment) · bridge config   →   setup.json in the data folder   (wins; applied as soon as it is saved)
deploy.env · environment           →   values chosen at install time
nothing                            →   defaults (Claude only)
```

- Names are the same `BRIDGE_*` variables as below: everything in the "Engines and models" and "GPU" tables, plus
  `BRIDGE_PUBLIC_URL`, `BRIDGE_LINK_DOMAIN` and `BRIDGE_USD_KRW`.
- Keys are never stored in `setup.json`; they go to their own files (mode 600). The UI only shows the last four characters.
- From a terminal: `bridge config` (show), `bridge config set NAME VALUE`, `bridge config unset NAME`,
  `bridge config key qwen|llm`, `bridge config check` (test connections). A running server follows within seconds.
- Sessions that are already running pick up new values the next time they start.

## Server

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | Listen address. Keep it on loopback and use a reverse proxy |
| `BRIDGE_PORT` | `8198` | Listen port |
| `BRIDGE_DATA` | `~/bridge-data` | State, logins, uploads, logs, run folders |
| `BRIDGE_PUBLIC_URL` | *(empty)* | Public URL, shown in login links and settings |
| `BRIDGE_LOGIN_NAME` | `bridge` | Hidden username field on the login form (helps password managers) |
| `BRIDGE_CLAUDE` | auto-detected | Claude Code CLI binary; `off` disables the Claude engine |
| `BRIDGE_TMUX_BIN` | auto-detected | tmux binary; empty = run holders detached |
| `BRIDGE_TMUX` | `bridge` (`bridge-<port>` on other ports) | tmux socket name |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | Where archived sessions are moved |
| `BRIDGE_LINK_DOMAIN` | *(empty)* | Links tab shows only this domain (and subdomains) by default; empty = all URLs |
| `BRIDGE_PATH_STRIP` | *(empty)* | Path prefix dropped when showing folders in the task map (e.g. `/Volumes/Work/`) |
| `BRIDGE_ENV_FILE` | *(unset)* | Read settings from this file instead of `bridge.env` |
| `BRIDGE_LANG` | system language | Default interface language (`ko` or `en`) until one is picked in Settings. Also sets the language of server messages and of text the local model writes for the UI |
| `BRIDGE_USAGE_KNOWN_ONLY` | *(unset)* | `1` = demo / screen-sharing mode: the 5-hour usage breakdown and the Dev server list only show Bridge project folders |

Only used by `deploy_mac.sh`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_DEST` | `~/opt/bridge` | Install folder |
| `BRIDGE_LABEL` | `io.github.gonni.bridge` | launchd job label |
| `PY` | `/opt/homebrew/bin/python3.13` | Python used by the launchd job |

## Engines and models

There are three engines: **Claude** (the Claude Code CLI), **local models** (the same CLI pointed at your gateway —
Qwen and the like) and **Codex** (the OpenAI Codex CLI). `bridge models` prints what can be picked right now.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_CLAUDE_MODELS` | *(empty)* | Extra Claude models that are not on the CLI's list: comma-separated `model id=label` |
| `BRIDGE_QWEN` | on when a URL is set | Force the gateway engine `on` or `off` |
| `BRIDGE_QWEN_BASE_URL` | *(empty)* | Anthropic-compatible gateway (`/v1/messages`) used by gateway-model sessions. The engine exists only when this is set |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | File holding the gateway API key |
| `BRIDGE_QWEN_MODELS` | `qwen4-35b-a3b` | Selectable local models: comma-separated `model name=label`, first is the default. The old single `BRIDGE_QWEN_MODEL` still works |
| `BRIDGE_QWEN_EFFORTS` | *(empty)* | Effort levels each model accepts: `model=low/high/xhigh, other=low/medium/high, *=…`. Empty = the `bridge models --probe` result, then a guess from the name |
| `BRIDGE_QWEN_CTX` | *(empty)* | Context limit (tokens) per model: `model=262144` or `model=256K` (K/M = ×1024), `*=131072` for the rest — the limit behind the context % bar. Local models get no limit from the CLI, so without this the bar is measured against 1M tokens. It is also passed to the CLI as `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (when ≥ 100000) so sessions auto-compact before the server's context runs out |
| `BRIDGE_QWEN_LABEL` / `BRIDGE_QWEN_WHERE` | `Qwen` / GPU name | Engine button label, and the word for where it runs (e.g. `local`, `in-house`) |
| `BRIDGE_CODEX` | `codex` on PATH → the ChatGPT app | Path to the Codex CLI; `off` disables the Codex engine. Models and effort levels come from Codex's own `~/.codex/models_cache.json` |
| `BRIDGE_HELPER` | `llm` when a URL is set, else `off` | What does the background work (titles, summaries, task map, Today's progress). `llm` = the endpoint below, `claude` = the Claude Code CLI (uses your plan limits), `off` = none (only those features are turned off) |
| `BRIDGE_HELPER_CLAUDE_MODEL` | `haiku` | Model used when the helper is `claude` |
| `BRIDGE_HELPER_LABEL` | automatic | Name shown for the background model |
| `BRIDGE_LLM_URL` | *(empty)* | OpenAI-style endpoint of the background model (`…/v1/chat/completions`) |
| `BRIDGE_LLM_MODEL` | the gateway default model | Model name to call on that endpoint |
| `BRIDGE_LLM_KEY` | *(empty)* | Key file for that endpoint. When empty and the endpoint is on the gateway's host, the gateway key is used |
| `BRIDGE_LOCAL_LLMS` | the single `BRIDGE_LLM_URL`/`BRIDGE_LLM_MODEL` | Several local models (when you swap models on one GPU): comma-separated `model name=URL (…/v1)`, first ones first. Each one's `/models` is watched (missing from the list = off), and per feature you pick "Active local model · Only when this model is up · Claude · Off" under **Settings › Background model**. Active = the first one that is up. "Only when …" pauses while another model is up and resumes once it is back. Korean clean-up and the decision helper's persona answers use local models only |
| `BRIDGE_LOCAL_LLM_HEALTH` | *(empty)* | Per-model URL used only to check that the model is up, e.g. `qwen4-35b-a3b=http://gpu:8001/v1/models`. Use it when `BRIDGE_LOCAL_LLMS` points at a gateway such as LiteLLM — the gateway's `/models` keeps listing the model even when its server is down |
| `BRIDGE_LOCAL_LLM_EFFORT` | *(empty)* | `reasoning_effort` sent with background calls — e.g. `model=low` for models that always reason |
| `BRIDGE_LLM_PARALLEL` | *(no cap)* | Most helper calls (summaries, clean-up, task map) in flight at once — for gateways that cap concurrent calls per key |
| `BRIDGE_TASKS_LLM_URL` / `BRIDGE_TASKS_LLM_MODEL` | `BRIDGE_LLM_URL` / `BRIDGE_QWEN_MODEL` | Override for the task map and summaries only |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | Messages API model for Claude analysis of Today's progress (tried first). Empty = never use the API |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | `output_config.effort` for that API call |
| `BRIDGE_ANTHROPIC_KEY` | (empty) | API key file for that call; empty = the `ant auth login` sign-in |
| `BRIDGE_ANT` | `ant` on PATH | Path to the `ant` CLI |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | `claude -p` model used when the API call fails (low credit, sign-in, network) |
| `BRIDGE_KOFIX_LLM_URL` / `BRIDGE_KOFIX_LLM_MODEL` | same | Override for Korean clean-up only |
| `BRIDGE_QWEN_METRICS` | *(empty)* | vLLM `/metrics` URL for the daily usage meter. Empty = Bridge counts on its own: tokens of the calls Bridge made, plus spend and the per-minute limit read from the gateway's (LiteLLM) response headers |
| `BRIDGE_RATE_PROBE` | on | At startup, if no Claude limit is known, send one word to Haiku to read it. `off` disables this (the “Check now” button in the status bar still works) |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | USD per million tokens — input, cached input, output — for the "if this were an API" estimate |
| `BRIDGE_QWEN_PRICE_BASIS` | a hosted 35B-class price | Label shown next to the estimate |
| `BRIDGE_USD_KRW` | `1450` | Exchange rate for the won figure |

## GPU box

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_GPU_MODE` | derived from the values below | Where GPU information comes from. `api` = the box's JSON API, `ssh` = run `nvidia-smi` over SSH, `local` = `nvidia-smi` on this machine, `off` = none |
| `BRIDGE_GPU_SSH` | *(empty)* | Target for `ssh` (`user@host`, port as `host:2222`). Needs key-based login without a password. Nothing has to be installed on the box |
| `BRIDGE_GPUQ` | *(empty)* | Job queue API base URL ([gpu-api.md](gpu-api.md)) |
| `BRIDGE_GPU_STATUS` | *(empty)* | Hardware status API base URL |
| `BRIDGE_GPU_NAME` | `GPU` | Name shown in the UI for the GPU box |
| `BRIDGE_GPU_DASH_URL` | *(empty)* | Optional link to a fuller external dashboard |

With nothing set, the GPU tab and the status-bar GPU cell are hidden. With `ssh`, `local` or only the status API you
get hardware status (utilisation, VRAM, power, processes using the GPU); the job queue (running, waiting, approval)
appears only when the queue API is set.

## MCP servers

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_MCP_PRESETS` | `<data folder>/mcp_presets.json` | One-click server list (JSON array; the section is hidden when missing) |

Each entry: `{"name", "label", "desc", "type": "http"|"stdio", "url" or "command"/"args", "header", "header_prefix", "key_hint", "key_url", "doc_url"}`.
With `header`, the page shows a key field and sends `header_prefix + key` in that header. The server config itself is
Claude Code's (`~/.claude.json`, `.mcp.json`).

## Set by Bridge (read-only)

| Variable | Where | Meaning |
| --- | --- | --- |
| `BRIDGE_SESSION=1` | tools run by a session | Lets scripts know they run inside a Bridge session (`deploy_mac.sh restart` only schedules a restart there) |
| `BRIDGE_TERMINAL=1` | web terminal | Same, for the web terminal |
| `BRIDGE_LAUNCHD_LABEL` | launchd plist | Tells the server it may restart itself through launchd |

## Settings in the UI

Stored in `~/bridge-data/state.json` and shared across devices: default backend / model / permission mode / effort
for new sessions, project order (manual or by activity), idle timeout before a quiet CLI process is stopped
(default 30 minutes), safety-check auto-allow for allow-all sessions (`auto_allow_bypass`, on by default; when off, safe rm only — see architecture, Permission modes),
auto-resume of Claude turns that stopped at the usage limit (`auto_resume`, on by default — see architecture, Scheduled messages), automatic titles (`auto_title`, on by default), days before an unopened conversation is archived
(`auto_archive_days`, default 3, 0 = off), app push (switched per device; subscriptions in `push/` — https only, and
on iPhone/iPad only from the app added to the home screen), interface language (`lang`: `ko` or `en`; overrides `BRIDGE_LANG`),
and per-project defaults. Task-map automation switches (auto-place, auto-sync, apply
immediately, minimum interval) are in the task map's ✦ menu.

## Data folder

```
~/bridge-data/                 (mode 700)
  state.json                   projects, sessions, settings
  setup.json                   environment settings made in the UI (0600) — holds no keys
  auth.json  tokens.json       password hash (scrypt), login tokens
  uploads/<session>/           attachments
  runs/<session>.<time>/       holder ⇄ server files for a live CLI process (in.jsonl, out.jsonl, pid.json, rc)
  tasks/                       task map board, history, automation jobs
  btw/  summaries/  kofix/     side chats, flow summaries, clean-up results
  qwen_usage.json  rate.json   local-model daily usage, last seen Claude plan limits
  schedule.json                scheduled messages (sent to a session after the limit resets or at a set time)
  models.json  ctx_windows.json  model list and context sizes learned from the CLI
  efforts.json                 effort levels per local model, as checked by `bridge models --probe`
  codex/<session>.json         the thread id a Codex session resumes
  push/                        app push VAPID key and subscribed devices (0600)
  filelinks.json               file links sent to other devices (0600, dropped when expired)
  qsum.json                    query-strip summaries (content hash → summary)
  tmp/                         scratch space for folder zips (deleted after sending)
  logs/                        server.log, audit.log, sessions/<id>.log
```

Conversations themselves are not stored here — they stay in Claude Code's `~/.claude/projects/`.
