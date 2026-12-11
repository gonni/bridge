# Bridge

**English** · [한국어](README.ko.md)

**A browser workbench for Claude Code and your local LLM — built for fully remote development.**

Bridge runs on your Mac and turns it into a remote coding station you reach from any browser, phone included.
Each session is a real [Claude Code](https://claude.com/claude-code) process working in one of your project folders.
For every session you choose which model drives it — Claude, or a model served from your own GPU box — and next to
the conversation you get the things you would otherwise SSH in for: GPU and job-queue status, a terminal, files, git,
and a task map that keeps track of what all those sessions are actually working on.

![Bridge: a coding session on the left, the GPU box on the right](docs/images/hero.png)

> The UI is currently Korean only. The captions below explain what each screen shows.

## Why

The usual way to code remotely with an agent is a chain: open a web terminal, attach tmux, start the CLI, and re-attach
from somewhere else later. It works, but it is fragile on a phone, awkward for attaching files, and you still need a
second window to see whether the GPU that serves your local model is busy.

Bridge replaces that chain with one page:

- **Any model, per session.** Claude models as the Claude Code CLI reports them, or your local model through an
  Anthropic-compatible gateway. Switch model, reasoning effort and permission mode from the composer.
- **GPU / LLM monitoring built in.** Utilisation, power, VRAM by owner, RAM, the job queue, and how many tokens your
  local model served today.
- **A task map.** A graph of topics and steps linked to the conversations that work on them, kept up to date by the
  local model.
- **Remote-first details.** Sessions survive server restarts, turns keep running when your connection drops, files
  attach by drag and drop, and a latency badge tells you whether the slow hop is your side or the home side.

## A tour

### Pick the model for each session

| | |
| --- | --- |
| ![Composer with model, permission and effort selectors](docs/images/composer.png) | The composer carries four selectors: **backend** (Claude or the local model), **model**, **permission mode** and **effort**. The Claude model list and the effort levels each model supports are read from the Claude Code CLI itself, so new models appear without a Bridge update. The local backend runs the same Claude Code CLI pointed at your gateway (for example LiteLLM in front of vLLM). |

Permission modes: *allow all*, *auto-accept edits*, *ask every time*, *plan first*, *review only* (read-only — edit
tools are blocked), and *auto*. With "ask every time", tool calls wait for you in a card:

![A permission request card for a shell command](docs/images/permission.png)

Sessions on the local model get a few extras, because a self-hosted model is free to call again:
**deep** effort adds an automatic self-review turn, **ultra** first runs three read-only branches (direct, critical,
alternative) and lets the main session merge them. A "clean up Korean" button rewrites stray CJK/Kana tokens that
quantised multilingual models sometimes leak into Korean text.

![A session running on the local Qwen4 model](docs/images/qwen-session.png)

### GPU and local-LLM monitoring

<img src="docs/images/gpu-panel.png" width="420" align="right" alt="GPU panel">

The GPU panel answers "can I start something heavy right now?" at a glance:

- one-line verdict (free / busy / queued / waiting for approval), also shown as a pill at the top of the sidebar
- per-GPU cards: utilisation, power against the limit, and VRAM split by owner (resident model, queue jobs, others)
- RAM, which is usually what runs out first
- running and queued jobs with **approve**, **stop**, **remove** and **log** actions — jobs that need to evict the
  resident LLM wait for your approval
- a one-hour timeline: utilisation in the background, queue jobs as bars
- recent jobs and scheduler events

The sidebar footer shows the Claude plan limits with reset times and a daily meter for the local model: tokens,
calls, cache hit ratio, an "if this were a paid API" cost estimate, and an hourly histogram — read from vLLM's
`/metrics`, so it also counts calls made outside Bridge.

Bridge talks to two small HTTP APIs on the GPU box (a job queue and a hardware status endpoint). Their shape is
documented in [docs/gpu-api.md](docs/gpu-api.md), and `tools/mock_gpu.py` is a runnable stand-in — the screenshots
here were taken against it.

<br clear="right">

### Task map

![Task map overview: one card per topic](docs/images/tasks-overview.png)

Every topic is a card with progress, a strip of steps, what is blocked, what can start next, and how many
conversations are attached. Open a topic to get its graph:

![A topic graph with its text view and prompt bar](docs/images/tasks-graph.png)

- Steps form a tree; arrows mean "after", siblings without arrows run in parallel. Status rolls up from the leaves.
- The **text pane** shows the same graph as Markdown or JSON. Edit the text and the graph previews the change;
  apply it and the edit becomes one undoable batch.
- The **prompt bar** takes instructions in plain language ("mark build check done, add a press release after
  launch"); the local model turns them into graph operations, applied immediately and undoable.
- **Automation:** when the first turn of a new session ends, the local model decides whether it belongs to an existing
  step, deserves a new topic (and drafts its graph), or is a one-off. When a linked conversation finishes a turn, the
  step's status and log are synced. Everything it does can be reverted, or switched to "propose only".

![Step details: status, order, linked conversations, log](docs/images/tasks-node.png)

A `tb` command-line client (`tb next`, `tb show`, `tb add`, `tb set`, …) gives agents and scripts the same board.

### The rest of the workbench

| | |
| --- | --- |
| ![Terminal tab](docs/images/terminal.png) | **Terminal** — a real shell in the project folder (pty over WebSocket), with an extra key row for phones. |
| ![Changed files with diff](docs/images/git-diff.png) | **Changed files** — git status, history and diffs for the session's folder. |
| ![File browser and viewer](docs/images/files.png) | **Files** — browse, preview, and drop a file into the prompt as an `@` reference. |
| ![Side chat](docs/images/btw.png) | **Side chat** — ask a question about the conversation without interrupting the running turn. It forks the session read-only and leaves no trace in the transcript. |
| ![Links tab](docs/images/links.png) | **Links** — every URL that appeared in the conversation, in order, with its source (you, the model, a tool). Tokens in query strings are masked. |
| ![Conversation summary](docs/images/summary.png) | **Flow summary and handoff** — the local model summarises a long session into overview, decisions, rules and open items; pick what to carry over and start a fresh session with that context. |
| ![Token usage](docs/images/usage.png) | **Token usage** — context size per session, and input/output/cache totals per project and per model, read from Claude Code's own transcripts. |
| ![Network status](docs/images/network.png) | **Connection status** — round-trip time every 5 s, split into "your side" and "home side" when served through Cloudflare. |
| ![Review-only mode](docs/images/readonly-review.png) | **Review only** — a read-only mode for both backends: the model can read and search, edit tools are refused. |

Also: several sessions at once grouped by project, pin / rename / move / search (⌘K), attach files by drag, paste or
button (images go inline, documents are uploaded and passed by path), streaming output with tool cards and diffs,
a message queue while the model is working, `/command` and `@file` completion, resume of any Claude Code conversation
in the folder (including ones started in the terminal or desktop app), session archiving to another disk with
checksum verification, per-project and per-session notes, browser notifications, and light and dark themes.

![Dark theme](docs/images/dark.png)

### On a phone

![Chat, session list, task map and GPU panel on a phone](docs/images/mobile.png)

## How it works

```
browser ── https ── reverse proxy (nginx, Cloudflare, …) ── 127.0.0.1:8198
                                                              │
      Bridge server (Python standard library only, launchd) ──┤
        ├─ one `claude -p --input-format stream-json` process per session
        │    └─ kept alive by a small holder inside tmux; server ⇄ holder talk through files,
        │       so the server can crash or redeploy while a turn keeps running
        ├─ transcripts are Claude Code's own ~/.claude/projects/*.jsonl
        │    → the same conversation opens in the terminal or the desktop app
        ├─ web terminal: pty + WebSocket
        ├─ GPU box: job-queue API + status API (polled and cached server-side)
        └─ local model: Claude Code → Anthropic-compatible gateway → vLLM (or similar)
```

- **No dependencies to install.** The server is plain Python; the web UI is plain ES modules with four vendored
  libraries. There is no build step.
- **Your data stays in files.** State lives under `~/bridge-data`; conversations stay where Claude Code keeps them.
- More in [docs/architecture.md](docs/architecture.md).

## Quick start

Requirements: macOS, Python 3.13 (`/opt/homebrew/bin/python3.13`; override with `PY=`), the Claude Code CLI signed in
(`~/.local/bin/claude`), and `tmux` (recommended — without it sessions still run, just without a tmux window).

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
cp deploy.env.example deploy.env     # optional: public URL, local model, GPU box
./deploy_mac.sh restart              # installs to ~/opt/bridge, registers a launchd job and starts it
bridge passwd                        # set the login password (10+ characters)
open http://127.0.0.1:8198/
```

To look around without installing anything, run it in place with a throw-away data folder:

```bash
python3 tools/mock_gpu.py &                                   # optional: fake GPU box on :8394
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try \
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 \
  python3 -m server.app &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try python3 bin/bridge login-link   # prints a one-time login URL
```

To reach it from outside, put an HTTPS reverse proxy in front of `127.0.0.1:8198` — see
[docs/setup.md](docs/setup.md) for an nginx example and the security checklist.

## Documentation

| | English | 한국어 |
| --- | --- | --- |
| Install, reverse proxy, security | [setup.md](docs/setup.md) | [setup.ko.md](docs/setup.ko.md) |
| All settings (`BRIDGE_*`) | [configuration.md](docs/configuration.md) | [configuration.ko.md](docs/configuration.ko.md) |
| Architecture and internals | [architecture.md](docs/architecture.md) | [architecture.ko.md](docs/architecture.ko.md) |
| GPU box API contract | [gpu-api.md](docs/gpu-api.md) | [gpu-api.ko.md](docs/gpu-api.ko.md) |

## Status and limits

- **Single user, your own machine.** Whoever logs in can run commands as your macOS user. Treat the password and the
  URL accordingly.
- **macOS only** for now (launchd, `caffeinate`, zsh login environment).
- **Korean UI.** Strings are not yet externalised.
- The local backend is labelled **Qwen4** in the UI because that is what it was built around; the model name, gateway
  and endpoints are settings, so any model your gateway serves will work. Effort mapping (`low / high / xhigh`) follows
  Qwen4's reasoning levels.
- The GPU panel needs the two APIs in [docs/gpu-api.md](docs/gpu-api.md). The scheduler used by the author is not part
  of this repository; without those settings the GPU tab is simply hidden.

## License

[MIT](LICENSE). Bundled browser libraries keep their own licenses — see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Bridge is an independent project and is not affiliated with
Anthropic or the Qwen authors.
