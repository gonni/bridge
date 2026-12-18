# Bridge

**English** · [한국어](README.ko.md)

**A browser workbench for Claude Code and your local LLM — built for fully remote development.**

Bridge runs on your Mac and turns it into a remote coding station you reach from any browser, phone included.
Each session is a real [Claude Code](https://claude.com/claude-code) process working in one of your project folders.
For every session you choose which model drives it — Claude, or a model served from your own GPU box — and next to
the conversation you get the things you would otherwise SSH in for: GPU and job-queue status, a terminal, files, git,
and a task map that keeps track of what all those sessions are actually working on.

![Bridge: a coding session on the left, the GPU box on the right](docs/images/en/hero.png)

> The UI comes in **English and Korean** — pick one under Settings → Language (or `BRIDGE_LANG=en`). Every screenshot
> here is the English UI on a demo project; the [Korean README](README.ko.md) shows the Korean UI.

## Why

The usual way to code remotely with an agent is a chain: open a web terminal, attach tmux, start the CLI, and re-attach
from somewhere else later. It works, but it is fragile on a phone, awkward for attaching files, and you still need a
second window to see whether the GPU that serves your local model is busy.

Bridge replaces that chain with one page:

- **Any model, per session.** Claude models as the Claude Code CLI reports them, your own models (Qwen and the like,
  several at once) through an Anthropic-compatible gateway, or Codex through the Codex CLI. Switch model, reasoning
  effort and permission mode from the composer.
- **Decision helper.** The background model pulls the "which way should I go?" buried at the end of a long answer into
  multiple choice, in a separate window (header button or `/decide`). The summary stays out of the conversation; only
  your choices are sent to the session.
- **Fits your setup.** Claude alone is enough. Register a local model, a company gateway, Codex or a GPU — whatever you
  have — under **Settings › Environment**; changes apply on save, without restarting the server. A GPU can be read over
  SSH with nothing installed on the box.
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
| ![Composer with model, permission and effort selectors](docs/images/en/composer.png) | The composer carries four selectors: **engine** (Claude, a local model, or Codex), **model**, **permission mode** and **effort**. Effort lists only the levels the chosen model accepts. The Claude model list and the effort levels each model supports are read from the Claude Code CLI itself, so new models appear without a Bridge update. The local backend runs the same Claude Code CLI pointed at your gateway (for example LiteLLM in front of vLLM). |

Permission modes: *allow all*, *auto-accept edits*, *ask every time*, *plan first*, *review only* (read-only — edit
tools are blocked), and *auto*. With "ask every time", tool calls wait for you in a card:

![A permission request card for a shell command](docs/images/en/permission.png)

Sessions on the local model get a few extras, because a self-hosted model is free to call again:
**deep** effort adds an automatic self-review turn, **ultra** first runs three read-only branches (direct, critical,
alternative) and lets the main session merge them. A "clean up Korean" button rewrites stray CJK/Kana tokens that
quantised multilingual models sometimes leak into Korean text.

![A session running on the local Qwen4 model](docs/images/en/qwen-session.png)

### GPU and local-LLM monitoring

<img src="docs/images/en/gpu-panel.png" width="420" align="right" alt="GPU panel">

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

![Task map overview: one card per topic](docs/images/en/tasks-overview.png)

Every topic is a card with progress, a strip of steps, what is blocked, what can start next, and how many
conversations are attached. Open a topic to get its graph:

![A topic graph with its text view and prompt bar](docs/images/en/tasks-graph.png)

- Steps form a tree; arrows mean "after", siblings without arrows run in parallel. Status rolls up from the leaves.
- The **text pane** shows the same graph as Markdown or JSON. Edit the text and the graph previews the change;
  apply it and the edit becomes one undoable batch.
- The **prompt bar** takes instructions in plain language ("mark build check done, add a press release after
  launch"); the local model turns them into graph operations, applied immediately and undoable.
- **Automation:** when the first turn of a new session ends, the local model decides whether it belongs to an existing
  step, deserves a new topic (and drafts its graph), or is a one-off. When a linked conversation finishes a turn, the
  step's status and log are synced. Everything it does can be reverted, or switched to "propose only".

![Step details: status, order, linked conversations, log](docs/images/en/tasks-node.png)

A `tb` command-line client (`tb next`, `tb show`, `tb add`, `tb set`, …) gives agents and scripts the same board.

### Today's progress

With several sessions running at once it is easy to miss which one is waiting for you. **Today's progress** (sidebar
"At a glance") has the local model read the conversations that moved today and lay out, per session, **where it stands ·
what you need to decide (with the options offered) · what is left · what got done today**, plus a ranked **look at
these first** list across sessions. Open permission/question cards and "working" badges are added live, without a model.

- Transcripts are read incrementally, and each session's state is stored; a refresh sends only **the new part of the
  conversation** together with the previous state. Sessions with nothing new cost no model call.
- The local model is the default. If it is unreachable, or you pick "Claude", Claude does the analysis: first through
  the Messages API (your `ant auth login` sign-in or an API key file, billed to API credits), and if that fails — low
  credit, sign-in, network — through `claude -p` on your subscription (no tools, no CLAUDE.md). The automatic refresh
  when you open the page only ever uses the local model.
- `claude -p` runs launched by other programs (non-Bridge `sdk-*` entrypoints) are left out. Ranges: today, 24 h, 3 days.


### Work persona

**Work persona** (sidebar "Persona") reads every conversation you have had and models **how you work**. Numbers come
straight from the transcripts; anything that needs reading for meaning is done by the local model only (there is no
Claude option — the volume is large).

- **Charts:** a trait spectrum (delegate ↔ control, speed ↔ polish and six more axes) · weekday × hour activity ·
  messages per day · what your messages do (instruct, correct, ask, decide …) and the weekly mix · what follows what
  within a session · message length · time from the assistant's reply to your next message · how often you take the
  recommended option on question cards and how long you take to answer · why you corrected the assistant · weekly
  trends. Every chart has a table view.
- **Written by the model:** an archetype and portrait · the steps you go through when choosing · **principles** backed
  by evidence (decisions, corrections and standing rules clustered together, each linking back to its sessions) ·
  request style · what you value · what you end up correcting · **automation candidates** ("at this kind of fork I
  would choose …", graded *safe to delegate / propose then confirm / decide myself*). The candidates are for review
  only; Bridge does not act on them yet.
- Transcripts are read incrementally and the model only ever sees **new messages**. Extracted numbers and observations
  are stored separately, so the long-term picture survives after old transcripts are deleted. Messages copied into a
  resumed session are counted once.

### Language

The interface is available in English and Korean. Choose it under **Settings → Language** (shared by all your
devices) or set the default with `BRIDGE_LANG=en|ko`. The choice also applies to error and notification text from the
server and to everything the local model writes for the UI — conversation titles, prompt summaries, flow summaries,
task-map updates and progress reports — and the context handoff message that starts a follow-up session.

### MCP servers

The "MCP" page manages the external tools (MCP servers) your sessions get. Bridge keeps no config of its own: it reads
Claude Code's (user and local scope in `~/.claude.json`, a project's `.mcp.json`) and edits it through
`claude mcp add-json` / `remove`, so the terminal `claude` sees the same servers. New sessions (Claude or local model)
pick them up.

- **Add, edit, remove** HTTP, SSE or stdio servers in any scope: all projects / this project only / shared `.mcp.json`.
  Secrets (header and env values) are never sent back to the browser (last four characters only); leaving one blank on
  edit keeps it. The config goes to the CLI on stdin, so keys never appear on a command line.
- **Connection test**: Bridge connects itself (initialize → tools/list) and shows the server name and version, the tool
  list (read-only hints, parameters) and the server's instructions. A 401 shows the server's own message. Works before saving.
- **Seen in sessions**: what Claude Code reported at session start, including claude.ai connectors and plugin servers.
- **Apply**: sessions started before a change can be restarted from the page (idle ones now, busy ones after the turn);
  they come back with the new config on the next message and the conversation continues.
- **Presets**: list servers in `~/bridge-data/mcp_presets.json` (or `BRIDGE_MCP_PRESETS`) to add them with just a key.

### The rest of the workbench

| | |
| --- | --- |
| ![Terminal tab](docs/images/en/terminal.png) | **Terminal** — a real shell in the project folder (pty over WebSocket). It opens as a dock under the conversation (Ctrl+`), resizable and maximisable, with an extra key row for phones. |
| ![Changed files with diff](docs/images/en/git-diff.png) | **Changed files** — git status, history and diffs for the session's folder. |
| ![File browser and viewer](docs/images/en/files.png) | **Files** — browse, preview, and drop a file into the prompt as an `@` reference. HTML files open as the **rendered page** (with the folder's CSS, JS and images, auto-reload on change, phone and tablet widths, and a link for a new tab). |
| ![Side chat](docs/images/en/btw.png) | **Side chat** — ask a question about the conversation without interrupting the running turn. It forks the session read-only and leaves no trace in the transcript. |
| ![Links tab](docs/images/en/links.png) | **Links** — every URL that appeared in the conversation, in order, with its source (you, the model, a tool). Tokens in query strings are masked. |
| ![Conversation summary](docs/images/en/summary.png) | **Flow summary and handoff** — the local model summarises a long session into overview, decisions, rules and open items; pick what to carry over and start a fresh session with that context. |
| ![Token usage](docs/images/en/usage.png) | **Token usage** — context size per session, and input/output/cache totals per project and per model, read from Claude Code's own transcripts. |
| ![Network status](docs/images/en/network.png) | **Connection status** — round-trip time every 5 s, split into "your side" and "home side" when served through Cloudflare. |
| ![Review-only mode](docs/images/en/readonly-review.png) | **Review only** — a read-only mode for every engine: the model can read and search, edit tools are refused. |
| ![Claude limits and 5-hour usage](docs/images/en/limits.png) | **Plan limits** — the Claude 5-hour and 7-day windows with reset times, and which projects and conversations used the current 5-hour window, ranked by share. |
| ![Dev server relay](docs/images/en/devserver.png) | **Dev server** — a dev server running on the Mac (localhost:5173 and the like), relayed under a `/l/<key>/` address so it also opens on a phone. |
| ![Settings](docs/images/en/settings.png) | **Settings** — defaults for new sessions, interface language, app push for this device, and list upkeep (automatic titles, auto-archive). |

**List and layout:** a status bar at the bottom shows latency, per-GPU core and VRAM use, the Claude 5-hour and 7-day
limits, the local model's tokens today, and how many sessions are working, waiting for you, or done. The dot on each
session row is its state (working red, needs an answer orange, done green). Titles are rewritten by the local model to
match the conversation (a title you set yourself is left alone); conversations you have not opened for a few days move
to an Archive view and come back when you find and open them. In the prompt, `@` also picks another conversation and
attaches its summary or full text as reference material. The pinned "query" strip above the conversation shows a long
prompt as the local model's short summary, with a "Full" toggle for the whole text. Clicking the Claude limit shows which
projects and conversations used the current 5-hour window, ranked by share.

**Working remotely:** the panel's **Dev server** tab relays a dev server running on the Mac (localhost:5173 and the like)
under a `/l/<key>/` address so it opens on a phone too (lists listening ports; six hours). The Files tab can open files
outside projects ("whole Mac" root and open-by-path), download a folder as zip, take files and folders by drag and drop,
and make a no-login **link** to one file (1 hour to 7 days, revocable) for another device. Turn on **app push** in
settings to get a notification when a session finishes or waits for you, even with the browser closed (on iPhone, from
the app added to the home screen).

Also: several sessions at once grouped by project, pin / rename / move / search (⌘K), attach files by drag, paste or
button (images go inline, documents are uploaded and passed by path), streaming output with tool cards and diffs,
a message queue while the model is working, `/command` and `@file` completion, resume of any Claude Code conversation
in the folder (including ones started in the terminal or desktop app), session archiving to another disk with
checksum verification, per-project and per-session notes, browser notifications, and light and dark themes.

![Dark theme](docs/images/en/dark.png)

### On a phone

![Chat, session list, task map and GPU panel on a phone](docs/images/en/mobile.png)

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
        ├─ local models: Claude Code → Anthropic-compatible gateway → vLLM (or similar)
        └─ Codex: adapter (codexshim) → codex exec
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
cp deploy.env.example deploy.env     # optional: public URL etc. — models and the GPU can be set in the UI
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
- **Two UI languages, English and Korean.** The language setting also switches server messages and what the local
  model writes (titles, summaries, progress reports). Text already stored — older titles and summaries — stays in the
  language it was written in.
- The gateway engine was built around Qwen, but model names, gateway, endpoints and effort levels are all settings, so
  any model your gateway serves will work. Helper features (titles, summaries) still say "Qwen4" in a few labels.
- The Codex engine has no per-tool approval — the permission mode is its sandbox — and no side questions or desktop
  hand-off.
- The GPU panel needs the two APIs in [docs/gpu-api.md](docs/gpu-api.md). The scheduler used by the author is not part
  of this repository; without those settings the GPU tab is simply hidden.

## License

[MIT](LICENSE). Bundled browser libraries keep their own licenses — see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Bridge is an independent project and is not affiliated with
Anthropic or the Qwen authors.
