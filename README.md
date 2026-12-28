# Bridge

**English** · [한국어](README.ko.md)

**A remote workbench for Claude Code and your local LLM, in one browser tab.**

Run Bridge on your Mac and you can code on that Mac from any browser, phone included.
Each session is a real [Claude Code](https://claude.com/claude-code) process running in one of your project folders.

![Bridge: a coding session on the left, the GPU box on the right](docs/images/en/hero.png)

## Why use it

| | |
| --- | --- |
| **Pick a model per session** | Claude · a local model on your GPU (Qwen and the like) · Codex. Switch model, effort and permission mode from the composer |
| **Turns survive disconnects** | Work keeps going when the server restarts or the browser closes |
| **Auto-resume at the limit** | When the Claude limit resets, Bridge sends "continue" for you |
| **Persona chooses · restore** | If the resumed work needs a choice, your persona can make it (opt-in). The code is committed first, so you can take the conversation and code back to that point |
| **Decision helper** | Turns the "which way should I go?" at the end of a long answer into multiple choice |
| **At a glance** | For every session that moved today: where it stands · what you need to decide · what is left |
| **Task map** | A graph of topics and steps, linked to conversations and kept in sync |
| **Plans · persona review** | Collects the HTML plans made in a project and reviews them as you, a first-time user, a developer and more |
| **Project window** | Plans · to-dos · created docs · URLs for each project in one place |
| **GPU monitoring** | Utilisation · VRAM · RAM · job queue · local-model usage |
| **Remote tools** | Terminal · files · git · dev-server relay · file links · app push |

Each feature, with screenshots, is described in the [feature guide](docs/features.md).

## Quick start

**Requirements:** macOS · Python 3.13 · Claude Code CLI signed in · tmux (recommended)

```bash
git clone https://github.com/gonni/bridge.git && cd bridge
./deploy_mac.sh restart     # installs to ~/opt/bridge and starts it with launchd
bridge passwd               # login password (10+ characters)
open http://127.0.0.1:8198/
```

After logging in, register whatever you have under **Settings › Environment**. Claude alone is enough.

Look around without installing (with a fake GPU box):

```bash
python3 tools/mock_gpu.py &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try \
BRIDGE_GPUQ=http://127.0.0.1:8394 BRIDGE_GPU_STATUS=http://127.0.0.1:8394 \
  python3 -m server.app &
BRIDGE_PORT=8299 BRIDGE_DATA=/tmp/bridge-try python3 bin/bridge login-link   # one-time login URL
```

To reach it from outside, put an HTTPS reverse proxy in front → [setup guide](docs/setup.md#reaching-it-from-outside)

## Documentation

| Document | Contents |
| --- | --- |
| [Feature guide](docs/features.md) | What each screen does and how to use it |
| [Setup](docs/setup.md) | Install · first setup · reverse proxy · security · tests |
| [Configuration](docs/configuration.md) | Every `BRIDGE_*` value and the in-app settings |
| [Architecture](docs/architecture.md) | Internals (for people changing the code) |
| [GPU box API](docs/gpu-api.md) | The API the GPU panel reads |

한국어: [README.ko.md](README.ko.md) · `docs/*.ko.md`

## Good to know

- **One person, their own Mac.** Whoever logs in can run commands as your macOS user.
- **macOS only** (launchd · caffeinate · zsh).
- The UI is **English · Korean**. Titles and summaries already stored stay in the language they were written in.
- The local-model engine was built around Qwen, but any model your model server serves will work.
- The Codex engine has no per-tool approval (permission mode = sandbox) and no side chat.
- The GPU panel needs SSH access for `nvidia-smi` or the [GPU box API](docs/gpu-api.md). The author's scheduler is not in this repository.

## License

[MIT](LICENSE). Bundled browser libraries keep their own licenses — see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
Bridge is an independent project and is not affiliated with Anthropic or the Qwen authors.
