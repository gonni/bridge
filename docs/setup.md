# Setup

**English** · [한국어](setup.ko.md)

## Requirements

| | |
| --- | --- |
| macOS | launchd runs the server; `caffeinate` keeps the Mac awake while a turn is running |
| Python 3 | developed and tested with Homebrew Python 3.13. No packages to install — standard library only |
| Claude Code CLI | signed in (`claude auth login`). Found automatically (or set it under Environment / `BRIDGE_CLAUDE`) |
| tmux | recommended. Sessions are held inside `tmux -L bridge`; without tmux they run detached instead |
| git | for the "changed files" tab |

Register these only if you have them. Without one, only that feature is missing; everything else works.

- **A local model or company gateway** that speaks the Anthropic Messages API (for example LiteLLM in front of vLLM).
- **A background model** for titles, summaries, the task map and Today's progress: an OpenAI-style `/v1/chat/completions`
  endpoint, or Claude (uses your plan limits), or none.
- **A GPU** you can reach over SSH (`nvidia-smi`), or the APIs in [gpu-api.md](gpu-api.md).
- **The Codex CLI**, signed in with `codex login`.

## First-time setup

After installing and signing in, open **Settings (gear) › Environment**. Turn on what you use and press "Save and
check" to test the connection right away.

| You have | Set |
| --- | --- |
| Claude only | Nothing. Leave the background model "Off" (or pick "Claude") |
| A local model or gateway | Turn on local models: URL, key, model names. Point the background model at its `/v1/chat/completions` |
| A GPU box | "Read nvidia-smi over SSH" with `user@host` — first check that `ssh user@host nvidia-smi` works without a password |

From a terminal use `bridge config` instead (`bridge config set BRIDGE_GPU_SSH me@gpu-box`, `bridge config check`).
The same values can live in `deploy.env`, but values set in the UI win.

## Install

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env      # edit: see configuration.md
./deploy_mac.sh restart
bridge passwd
```

`deploy_mac.sh`:

1. copies `server/`, `web/`, `bin/` to `~/opt/bridge` (launchd should not read code from an external volume),
2. copies `deploy.env` to `~/opt/bridge/bridge.env` so the server and the `bridge` / `tb` commands share one config,
3. writes `~/Library/LaunchAgents/<label>.plist` and links `bridge` and `tb` into `~/.local/bin`.

Plain `./deploy_mac.sh` only copies files; `restart` (re)loads the launchd job. Day to day:

```bash
./deploy_mac.sh              # copy files only — web/ changes apply on browser refresh
./deploy_mac.sh restart      # after changing server/ or deploy.env. Running turns survive (see architecture.md)
./deploy_mac.sh restart-now  # immediate launchd bootout → bootstrap
bridge status                # server health, password set?, logged-in devices
bridge login-link            # 10-minute one-time login URL (first login, forgotten password)
bridge logout-all
```

Different Python? `PY=/usr/local/bin/python3 ./deploy_mac.sh`. The `bridge` and `tb` scripts have a Homebrew
shebang; run them as `python3 ~/opt/bridge/bin/bridge …` if that path does not exist on your machine.

## Local model

These values are the same as the "Local models" and "Background model" fields under Environment. Bridge starts the same Claude Code CLI with `ANTHROPIC_BASE_URL` pointed at your gateway and every model alias mapped
to one model name:

```
BRIDGE_QWEN_BASE_URL=http://localhost:4000         # gateway that serves /v1/messages
BRIDGE_QWEN_KEY=~/.config/bridge/local-llm.key     # file containing the gateway API key
BRIDGE_QWEN_MODELS="qwen4-35b-a3b=Qwen4 35B, qwen3.8-27b=Qwen3.8 27B"   # models on the gateway (first = default)
BRIDGE_LLM_URL=http://gpu-box:8001/v1/chat/completions
BRIDGE_QWEN_METRICS=http://gpu-box:8001/metrics    # optional: daily usage meter (vLLM Prometheus metrics)
```

Notes from running Qwen4 this way:

- Effort is passed as `reasoning_effort`. Models accept different levels (Qwen4 takes `low`, `high`, `xhigh`), so the
  UI lists only what the chosen model accepts. `bridge models --probe` sends each level to the gateway once and records
  the ones that work; set `BRIDGE_QWEN_EFFORTS` to state them yourself.
- `deep` and `ultra` are Bridge-side tiers built from extra calls, not model settings.
- Bridge sets `CLAUDE_CODE_ATTRIBUTION_HEADER=0` for local sessions so the system prompt stays byte-identical and the
  server's prefix cache keeps hitting.

## Codex

With the Codex CLI installed and `codex login` done, **Codex** appears in the engine list. Its models and effort levels
are the ones Codex itself reports. What differs from Claude Code:

- No per-tool approval. The permission mode is the sandbox — allow all, write in the work folder only, auto review, or
  review only (read-only).
- Answers arrive a block at a time, not character by character. Side questions and desktop hand-off are not available.
- Transcripts are written to the same place in the same format as other sessions, so lists, search, summaries and usage
  keep working.

## Reaching it from outside

The server listens on `127.0.0.1:8198` only. Put an HTTPS reverse proxy in front. Things the proxy must do:

- pass WebSocket upgrades (terminal) and keep long responses open (server-sent events),
- turn off response buffering,
- send `X-Forwarded-Proto: https` so the login cookie is marked `Secure`,
- allow large request bodies if you attach big files (up to 300 MB; Cloudflare caps a single request at 100 MB).

nginx, dedicated hostname:

```nginx
upstream bridge_app {
    server 127.0.0.1:8198;       # from a Docker container: host.docker.internal:8198 (IPv4 only)
    keepalive 32;
}

server {
    listen 443 ssl;
    server_name bridge.example.com;
    # ssl_certificate … ;

    client_max_body_size 300m;

    location / {
        proxy_pass http://bridge_app;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;   # map $http_upgrade $connection_upgrade { default upgrade; '' ''; }
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
    location = /login { access_log off; proxy_pass http://bridge_app; proxy_set_header Host $host; proxy_set_header X-Forwarded-Proto $scheme; }
}
```

Use the keep-alive upstream rather than `proxy_pass http://host:8198` directly: opening a new connection per request
through a container-to-host hop dropped 10–25 % of asset requests under load in the author's setup.

Serving under a sub-path (`https://example.com/code/`) also works: strip the prefix in the proxy and add
`proxy_set_header X-Forwarded-Prefix /code;`. Bridge then prefixes asset URLs, the cookie path and redirects. A
dedicated hostname is still the better choice — a sub-path shares its origin with everything else on that host.

Then set `BRIDGE_PUBLIC_URL=https://bridge.example.com` in `deploy.env` and `./deploy_mac.sh restart`.

## Security checklist

Bridge is a remote shell with a nice face. Anyone who gets in can run commands as your macOS user.

- Use a long password (`bridge passwd`, 10 characters minimum is enforced). Repeated failures are throttled.
- Serve it over HTTPS only, on its own hostname. Consider an extra gate in front (Cloudflare Access, VPN, IP allow-list).
- Login sets a 30-day `HttpOnly; Secure; SameSite=Strict` cookie. Every write request must carry `X-Bridge: 1` and
  come from the same origin.
- "Allow all" lets the model run tools without asking. In unfamiliar repositories use "ask every time" or
  "auto-accept edits".
- On a shared computer, log out when done (Settings → log out, or `bridge logout-all` from the Mac).
- Don't drive the same session from the web and from the terminal/desktop app at the same time — the transcript forks.
- `~/bridge-data` is created with mode 700. It holds the password hash, login tokens and uploads.

## Tests

Tests start their own server on a spare port with a temporary data folder. Most of them run real model turns.

```bash
python3 tests/smoke_api.py        # login, sessions, permission cards, uploads, terminal (one Claude Haiku turn)
python3 tests/survive_test.py     # kill the server mid-turn and re-attach
python3 tests/archive_test.py     # session archiving, no model needed
node tests/tasktext_test.mjs      # task map text ⇄ graph, no model needed
python3 tests/readonly_test.py    # review-only mode (Claude and/or local model)
python3 tests/deep_test.py        # deep / ultra tiers (local model)
python3 tests/taskprompt_test.py  # task map prompt bar (local model)
```

A test server uses its own tmux socket, `bridge-<port>`; clean up with `tmux -L bridge-<port> kill-server` if a test
is interrupted.
