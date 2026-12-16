# Configuration

**English** · [한국어](configuration.ko.md)

All settings are environment variables named `BRIDGE_*`. They are looked up in this order:

1. the process environment (for example the launchd plist),
2. `bridge.env` next to the installed `server/` folder — `deploy_mac.sh` copies your `deploy.env` there,
3. when running straight from a checkout, `deploy.env` in the repository root.

`deploy.env` is ignored by git. Start from `deploy.env.example`. After editing: `./deploy_mac.sh restart`.

## Server

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | Listen address. Keep it on loopback and use a reverse proxy |
| `BRIDGE_PORT` | `8198` | Listen port |
| `BRIDGE_DATA` | `~/bridge-data` | State, logins, uploads, logs, run folders |
| `BRIDGE_PUBLIC_URL` | *(empty)* | Public URL, shown in login links and settings |
| `BRIDGE_LOGIN_NAME` | `bridge` | Hidden username field on the login form (helps password managers) |
| `BRIDGE_CLAUDE` | `~/.local/bin/claude` | Claude Code CLI binary |
| `BRIDGE_TMUX_BIN` | auto-detected | tmux binary; empty = run holders detached |
| `BRIDGE_TMUX` | `bridge` (`bridge-<port>` on other ports) | tmux socket name |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | Where archived sessions are moved |
| `BRIDGE_LINK_DOMAIN` | *(empty)* | Links tab shows only this domain (and subdomains) by default; empty = all URLs |
| `BRIDGE_PATH_STRIP` | *(empty)* | Path prefix dropped when showing folders in the task map (e.g. `/Volumes/Work/`) |
| `BRIDGE_ENV_FILE` | *(unset)* | Read settings from this file instead of `bridge.env` |
| `BRIDGE_LANG` | `ko` | Default interface language (`ko` or `en`) until one is picked in Settings. Also sets the language of server messages and of text the local model writes for the UI |
| `BRIDGE_USAGE_KNOWN_ONLY` | *(unset)* | `1` = demo / screen-sharing mode: the 5-hour usage breakdown and the Dev server list only show Bridge project folders |

Only used by `deploy_mac.sh`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_DEST` | `~/opt/bridge` | Install folder |
| `BRIDGE_LABEL` | `io.github.gonni.bridge` | launchd job label |
| `PY` | `/opt/homebrew/bin/python3.13` | Python used by the launchd job |

## Local model

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_QWEN_BASE_URL` | `http://localhost:4000` | Anthropic-compatible gateway (`/v1/messages`) used by local sessions |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | File holding the gateway API key |
| `BRIDGE_QWEN_MODEL` | `qwen4-35b-a3b` | Model name on the gateway |
| `BRIDGE_LLM_URL` | `http://127.0.0.1:8001/v1/chat/completions` | OpenAI-style endpoint for task-map automation, summaries, Korean clean-up |
| `BRIDGE_TASKS_LLM_URL` / `BRIDGE_TASKS_LLM_MODEL` | `BRIDGE_LLM_URL` / `BRIDGE_QWEN_MODEL` | Override for the task map and summaries only |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | Messages API model for Claude analysis of Today's progress (tried first). Empty = never use the API |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | `output_config.effort` for that API call |
| `BRIDGE_ANTHROPIC_KEY` | (empty) | API key file for that call; empty = the `ant auth login` sign-in |
| `BRIDGE_ANT` | `ant` on PATH | Path to the `ant` CLI |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | `claude -p` model used when the API call fails (low credit, sign-in, network) |
| `BRIDGE_KOFIX_LLM_URL` / `BRIDGE_KOFIX_LLM_MODEL` | same | Override for Korean clean-up only |
| `BRIDGE_QWEN_METRICS` | *(empty)* | vLLM `/metrics` URL for the daily usage meter; empty = off |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | USD per million tokens — input, cached input, output — for the "if this were an API" estimate |
| `BRIDGE_QWEN_PRICE_BASIS` | a hosted 35B-class price | Label shown next to the estimate |
| `BRIDGE_USD_KRW` | `1450` | Exchange rate for the won figure |

## GPU box

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_GPUQ` | *(empty)* | Job queue API base URL ([gpu-api.md](gpu-api.md)) |
| `BRIDGE_GPU_STATUS` | *(empty)* | Hardware status API base URL |
| `BRIDGE_GPU_NAME` | `GPU` | Name shown in the UI for the GPU box |
| `BRIDGE_GPU_DASH_URL` | *(empty)* | Optional link to a fuller external dashboard |

With both URLs empty the GPU tab and the sidebar pill are hidden.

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
(default 30 minutes), safe-rm auto-allow for allow-all sessions (on by default — see architecture, Permission modes),
automatic titles (`auto_title`, on by default), days before an unopened conversation is archived
(`auto_archive_days`, default 3, 0 = off), app push (switched per device; subscriptions in `push/` — https only, and
on iPhone/iPad only from the app added to the home screen), interface language (`lang`: `ko` or `en`; overrides `BRIDGE_LANG`),
and per-project defaults. Task-map automation switches (auto-place, auto-sync, apply
immediately, minimum interval) are in the task map's ✦ menu.

## Data folder

```
~/bridge-data/                 (mode 700)
  state.json                   projects, sessions, settings
  auth.json  tokens.json       password hash (scrypt), login tokens
  uploads/<session>/           attachments
  runs/<session>.<time>/       holder ⇄ server files for a live CLI process (in.jsonl, out.jsonl, pid.json, rc)
  tasks/                       task map board, history, automation jobs
  btw/  summaries/  kofix/     side chats, flow summaries, clean-up results
  qwen_usage.json  rate.json   local-model daily usage, last seen Claude plan limits
  models.json  ctx_windows.json  model list and context sizes learned from the CLI
  push/                        app push VAPID key and subscribed devices (0600)
  filelinks.json               file links sent to other devices (0600, dropped when expired)
  qsum.json                    query-strip summaries (content hash → summary)
  tmp/                         scratch space for folder zips (deleted after sending)
  logs/                        server.log, audit.log, sessions/<id>.log
```

Conversations themselves are not stored here — they stay in Claude Code's `~/.claude/projects/`.
