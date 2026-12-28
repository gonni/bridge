# Configuration

**English** · [한국어](configuration.ko.md)

## Where settings go

| Order | Place | For |
| --- | --- | --- |
| 1 | **UI › Settings › Environment** or `bridge config` → `~/bridge-data/setup.json` | Models · GPU · public URL. Applies on save |
| 2 | Environment variables · `deploy.env` (copied to `bridge.env` on install) | Install values such as host · port · data folder |
| 3 | Defaults | With nothing set, Claude only (plus Codex if installed) |

- Higher rows win. Start `deploy.env` from `deploy.env.example`, and run `./deploy_mac.sh restart` after editing.
- Settable in the UI: the "Engines and models" and "GPU box" tables below + `BRIDGE_PUBLIC_URL` · `BRIDGE_LINK_DOMAIN` · `BRIDGE_USD_KRW`.
- Keys are stored in separate files (mode 600), not in `setup.json`; the UI shows only the last 4 characters.
- `bridge config` · `bridge config set NAME VALUE` · `bridge config unset NAME` · `bridge config key qwen|llm` · `bridge config check`.
- Running sessions use new values from their next start.

## Server

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_HOST` | `127.0.0.1` | Listen address. Keep it on loopback behind a reverse proxy |
| `BRIDGE_PORT` | `8198` | Listen port |
| `BRIDGE_DATA` | `~/bridge-data` | Data folder |
| `BRIDGE_PUBLIC_URL` | | Public URL (shown in login links · Settings) |
| `BRIDGE_LOGIN_NAME` | `bridge` | Hidden username on the login form (for password managers) |
| `BRIDGE_CLAUDE` | auto | Claude Code CLI path. `off` = disable the Claude engine |
| `BRIDGE_TMUX_BIN` | auto | tmux path. Empty = run the holder as a detached process |
| `BRIDGE_TMUX` | `bridge` | tmux socket name (`bridge-<port>` on other ports) |
| `BRIDGE_ARCHIVE` | `~/bridge-archive` | Where archived sessions are moved |
| `BRIDGE_LINK_DOMAIN` | | Your domain, shown by default in the Links tab |
| `BRIDGE_PATH_STRIP` | | Prefix to strip from folders in the task map (e.g. `/Volumes/Work/`) |
| `BRIDGE_LANG` | system language | Default UI language `ko` · `en` |
| `BRIDGE_USAGE_KNOWN_ONLY` | | `1` = demo mode: usage and dev-server lists show only Bridge projects |
| `BRIDGE_ENV_FILE` | | File to read instead of `bridge.env` |

Used only by `deploy_mac.sh`: `BRIDGE_DEST` (`~/opt/bridge`) · `BRIDGE_LABEL` (`io.github.gonni.bridge`) · `PY` (`/opt/homebrew/bin/python3.13`).

## Engines and models

`bridge models` shows what you can pick right now.

**Claude · Codex**

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_CLAUDE_MODELS` | | Add models missing from the CLI list. `model id=label,…` |
| `BRIDGE_CODEX` | PATH → ChatGPT app | Codex CLI path. `off` = disable |

**Local model (chat engine)** — the same Claude Code CLI pointed at your model server.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_QWEN_BASE_URL` | | Anthropic-style server (`/v1/messages`). **The engine exists only when set** |
| `BRIDGE_QWEN_KEY` | `~/.config/bridge/local-llm.key` | Key file |
| `BRIDGE_QWEN_MODELS` | `qwen4-35b-a3b` | `model=label,…` first is the default |
| `BRIDGE_QWEN_EFFORTS` | `--probe` result | `model=low/high/xhigh, *=…` |
| `BRIDGE_QWEN_CTX` | 1M | Context limit. `model=256K, *=131072`. At 100K+ the CLI auto-compacts before it |
| `BRIDGE_QWEN` | on if a URL is set | `on` · `off` |
| `BRIDGE_QWEN_LABEL` · `BRIDGE_QWEN_WHERE` | `Qwen` · GPU name | Engine button label · where it runs |

**Helper model** — titles · summaries · task map · At a glance etc.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_HELPER` | `llm` if a URL is set | `llm` · `claude` (uses plan limits) · `off` |
| `BRIDGE_LLM_URL` | | OpenAI-style endpoint (`…/v1/chat/completions`) |
| `BRIDGE_LLM_MODEL` | server default | Model to call |
| `BRIDGE_LLM_KEY` | local-model key | Key file (can be omitted on the same host) |
| `BRIDGE_LOCAL_LLMS` | the URL above | Several local models. `model=url(…/v1),…` earlier first. Follows whichever is up |
| `BRIDGE_LOCAL_LLM_HEALTH` | | Health-only URL (`model=http://gpu:8001/v1/models`). For models behind a gateway |
| `BRIDGE_LOCAL_LLM_EFFORT` | | `reasoning_effort` to send (`model=low`) |
| `BRIDGE_LLM_PARALLEL` | no cap | Max concurrent calls |
| `BRIDGE_HELPER_CLAUDE_MODEL` | `haiku` | Model when `claude` |
| `BRIDGE_HELPER_LABEL` | auto | Name shown in the UI |
| `BRIDGE_TASKS_LLM_URL` · `_MODEL` | same as above | Task map · summaries only |
| `BRIDGE_KOFIX_LLM_URL` · `_MODEL` | same as above | Korean clean-up only |

Which model each feature uses is chosen in the UI under **Settings › Background model — per feature** (active local model · only when a given model is up · Claude · off).

**At a glance — analysing with Claude**

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_DIGEST_API_MODEL` | `claude-opus-5-5` | Messages API model tried first. Empty = no API |
| `BRIDGE_DIGEST_API_EFFORT` | `medium` | Effort for that call |
| `BRIDGE_ANTHROPIC_KEY` | `ant auth login` | API key file |
| `BRIDGE_ANT` | PATH | `ant` command path |
| `BRIDGE_DIGEST_CLAUDE_MODEL` | `sonnet` | `claude -p` model when the API fails |

**Usage · limits**

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_QWEN_METRICS` | | vLLM `/metrics` URL. Empty = count only calls Bridge made |
| `BRIDGE_QWEN_PRICE` | `0.14,0.05,1.00` | "If this were an API" prices (USD per 1M tokens: input, cached input, output) |
| `BRIDGE_QWEN_PRICE_BASIS` | 35B-class public price | Description of the price basis |
| `BRIDGE_USD_KRW` | `1450` | Exchange rate |
| `BRIDGE_RATE_PROBE` | on | At start, check with Haiku if no limit values are known. `off` = disable |

## GPU box

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_GPU_MODE` | auto | `api` · `ssh` · `local` (`nvidia-smi` on this machine) · `off` |
| `BRIDGE_GPU_SSH` | | `user@host` (port as `host:2222`). Key login required, nothing to install on the box |
| `BRIDGE_GPUQ` | | Job queue API ([GPU box API](gpu-api.md)) |
| `BRIDGE_GPU_STATUS` | | Hardware status API |
| `BRIDGE_GPU_NAME` | `GPU` | Display name |
| `BRIDGE_GPU_DASH_URL` | | Link to an external dashboard |

With nothing set the GPU tab is hidden. The job queue (running · queued · approval) appears only with the job queue API.

## MCP servers

| Variable | Default | Meaning |
| --- | --- | --- |
| `BRIDGE_MCP_PRESETS` | `<data folder>/mcp_presets.json` | Preset server list (JSON array) |

One entry: `{"name", "label", "desc", "type": "http"|"stdio", "url" or "command"·"args", "header", "header_prefix", "key_hint", "key_url", "doc_url"}`.
With `header`, a key field appears and `header_prefix + key` goes into that header.

## In-app settings

Changed in the **Settings** dialog and stored in `state.json` (shared by all devices).

| Setting | Default | Meaning |
| --- | --- | --- |
| New-session defaults | Claude · allow all | Engine · model · permission mode · effort |
| `instance_name` | | Name for this Bridge (next to the logo · tab title) |
| `lang` | `BRIDGE_LANG` | UI language |
| `enter_sends` | on | Enter sends (always a newline on phones) |
| `auto_allow_bypass` | on | In "allow all" sessions, also approve CLI safety checks (only root-path `rm` is asked) |
| `auto_safe_rm` | on | When the above is off: approve only `rm` of fixed paths in `/tmp` · the project |
| `auto_resume` | on | Resume Claude turns that stopped at the limit after the reset |
| `auto_pick` | off | If the resumed work needs a choice, let the persona choose and continue (default for new schedules) |
| `auto_pick_risky` | off | Also make choices that cannot be undone, such as a deploy or push |
| `auto_refresh` | on | Master switch for automatic work (titles · task map · At a glance · query summaries) |
| `auto_title` | on | Automatic conversation titles |
| `llm_routes` | | Helper model per feature (background model) |
| `auto_archive_days` | `3` | Archive conversations not opened for this long. `0` = off |
| `idle_minutes` | `30` | Minutes before a quiet CLI process is stopped. `0` = never |
| `project_view` · `project_groups` | all | Sidebar project view (all · by group) and the group list |
| App push | off | Per device. https only; on iPhone, from the home-screen app |

Task-map automation switches are in the task map's ✦ menu; per-project defaults, to-dos and plans are in the project window.

## Variables Bridge sets

| Variable | Where | Meaning |
| --- | --- | --- |
| `BRIDGE_SESSION=1` | Tools a session runs | Tells scripts they run inside Bridge (`deploy_mac.sh restart` there only schedules) |
| `BRIDGE_TERMINAL=1` | Web terminal | Same as above |
| `BRIDGE_LAUNCHD_LABEL` | launchd | Tells the server it can restart itself |

## Data folder

```
~/bridge-data/                  (mode 700)
  state.json                    projects · sessions · in-app settings
  setup.json                    environment settings (600, no keys)
  auth.json  tokens.json        password hash · login tokens
  uploads/<session>/            attachments
  runs/<session>.<time>/        files exchanged between a live CLI and the server
  schedule.json                 scheduled messages
  checkpoints/                  restore points (and saved copies of folders without git)
  tasks/                        task map
  digest/  persona/             At a glance · persona
  planreview/                   persona reviews of plans
  btw/  summaries/  kofix/      side chats · flow summaries · Korean clean-up
  decide.json  qsum.json        decision helper · query summaries
  qwen_usage.json  rate.json    local-model usage · Claude limits
  models.json  ctx_windows.json  efforts.json   model list · context sizes · effort levels
  codex/                        Codex session thread ids
  mcp_presets.json  mcp_checks.json   MCP presets · connection-test results
  push/  filelinks.json         app push (600) · file links (600)
  tmp/                          temporary folder zips
  logs/                         server.log · audit.log · sessions/<id>.log
```

Conversations themselves stay in Claude Code's `~/.claude/projects/`.
