# Jarvis Workshop

A voice assistant for your Windows PC with swappable AI brains, a 3D galaxy of your own notes, and real control of the machine it runs on.

You talk, it answers out loud, and when you ask it to do something it does it: opens programs, moves windows, reads files, runs commands, watches your screen, starts background coding jobs. It runs on your PC, from one folder, with no installer and no account.

![Jarvis Workshop answering a question from the sample notes, then focusing a note](docs/demo.gif)

## What it does

**Talks and listens**
- Wake word ("Jarvis", changeable), push-to-talk, or typed questions.
- Three voice options: the browser's built-in voice (works with nothing installed), Azure neural voices, or a local OpenAI-style speech server for a cloned voice.
- Optional live voice (Azure OpenAI realtime): instant replies you can interrupt mid-sentence.
- Spoken settings: "talk faster", "change your wake word to Friday", "call me Boss", "give shorter answers".

**Swappable brains**
- Any OpenAI-compatible model: OpenRouter, Google Gemini, Ollama, or a model server on your PC (LiteLLM, LM Studio, vLLM).
- Keep several brains and switch by voice: "switch to your uncensored brain", "switch back".
- A backup model answers when the main one is slow or down. The badge on screen always shows the model that actually answered.

**Knows your notes**
- Point it at a folder of Markdown notes (an Obsidian vault works as is). It indexes them read-only, answers from them, and shows where the answer came from.
- The notes become a 3D galaxy you can orbit, search and click through. Shift-click two notes to trace the path between them.

**Controls the PC**
- 49 built-in tools: run commands, read and write files, open programs and URLs, window and mouse control, clipboard, screenshots, "look at my screen", webcam, system status, network checks, document reading, weather, web search, reminders, macros, workspace modes ("coding mode", "focus mode"), long-term memory.
- Uses the MCP servers you already have configured for Claude Code or OpenCode.
- Hands long tasks to a background coding agent (Claude Code or OpenCode) and reports back out loud when it finishes.
- 201 role presets ("act as a code reviewer") and a plugin folder for your own tools.

**Extras**
- Hand-tracking hologram mode: orbit the galaxy with a pinch (MediaPipe, runs in the browser).
- Installs as an app with its own window and taskbar icon.
- Settings screen for everything, with export, import and reset.

## Screenshots

| | |
|---|---|
| ![The notes galaxy](docs/hud.png) The notes galaxy | ![A note in focus](docs/focus.png) A note and its connections |
| ![Brain settings](docs/settings-brains.png) Brains: model, backup model, switch phrases | ![Voice settings](docs/settings-voice.png) Voice settings |
| ![Action settings](docs/settings-actions.png) Actions: tools, MCP servers, background jobs | |

All screenshots show the sample notes that ship in `sample-notes/`.

## Quick start

You need Windows 10 or 11, [Python 3.10+](https://www.python.org/downloads/) and Chrome or Edge. The server itself uses only the Python standard library.

```powershell
git clone https://github.com/vyva360-byte/jarvis-workshop.git
cd jarvis-workshop

# one API key for the default brains (see "Brains" below for free and local options)
setx OPENROUTER_API_KEY "your-key-here"
# open a new terminal so the variable is visible, then:

python server.py
```

Open <http://127.0.0.1:4733/> in Chrome or Edge, allow the microphone, and say "Jarvis, what is the status of the Lighthouse app?"

On first run it creates `config.json` from `config.example.json` and indexes the sample notes. To run it hidden and open it as an app window, use `start-jarvis.vbs` (double-click) or `pwsh -File start-jarvis.ps1 -Open`.

Then open **Settings** (the gear):
- **Notes**: choose your own notes folder and press Re-index.
- **Brains**: pick your models.
- **Voice**: pick a voice.

## Brains

The defaults are two OpenRouter models, read with the key in `OPENROUTER_API_KEY`. Change them in **Settings > Brains**, or edit `config.json`.

| Source | What you need | Cost |
|---|---|---|
| OpenRouter | `OPENROUTER_API_KEY` | Per token, set by OpenRouter. Some models are free. |
| Google Gemini | `GEMINI_API_KEY` | Per token, with a free tier. |
| Ollama | [Ollama](https://ollama.com) running on this PC | Free, runs on your hardware. |
| A model server on this PC | Any OpenAI-compatible `/v1` address on localhost | Whatever that server costs you. |

Keys are never written to `config.json`. A brain's `api_key` is one of:
- `opencode:openrouter` or `opencode:google`: read from the environment variable above, or from OpenCode's `auth.json` if you use OpenCode.
- `env:MY_VARIABLE`: read from any environment variable you name.
- A plain key, for local servers that want one (for example `sk-local`).

Brains marked `chat_only` answer questions but are not given tools.

## Voice

| Option | Setup | Cost |
|---|---|---|
| Browser voice (default) | None | Free |
| Azure neural voices | Copy `azure-speech.example.json` to `azure-speech.json` and fill in your Azure Speech key and region | Azure Speech pricing |
| Local cloned voice | Any OpenAI-style `/v1/audio/speech` server on this PC; set `JARVIS_VOICESTUDIO_URL` to its address | Free, runs on your GPU |
| Live voice | Copy `azure-realtime.example.json` to `azure-realtime.json` and fill in your Azure OpenAI endpoint, key and realtime deployment | Azure OpenAI realtime audio pricing, billed per minute of audio |

Listening uses the browser's speech recognition, which is why Chrome or Edge is required.

## Actions and safety

Action mode lets the assistant run commands and change files on your PC with your user's permissions. That is the point of it, and it is also a risk. Turn it off in **Settings > Actions** if you only want answers.

- The server listens on `127.0.0.1` only and refuses requests from other origins.
- Key files and `config.json` are never served to the page, and keys never appear in exported settings.
- Your notes folder is read-only to the indexer.
- Background coding jobs run Claude Code or OpenCode with permission prompts skipped. Only start them on a machine you are comfortable handing to an agent.

## Optional Python packages

Nothing extra is needed to start. Some tools need a package and say so when it is missing:

```powershell
pip install psutil certifi pypdf python-docx python-pptx openpyxl   # system status, documents
pip install faster-whisper numpy                                    # meeting scribe (local transcription)
pip install opencv-python                                           # sentry (webcam motion)
pip install anthropic                                               # only for brains with "provider": "anthropic"
```

## Environment variables

| Variable | Purpose |
|---|---|
| `OPENROUTER_API_KEY`, `GEMINI_API_KEY` | Provider keys |
| `JARVIS_CONFIG` | Path to a different `config.json` |
| `JARVIS_LOCAL_BASE_URL`, `JARVIS_LOCAL_API_KEY` | Your local model server (default `http://127.0.0.1:4000/v1`) |
| `JARVIS_OLLAMA_URL` | Ollama address if not the default |
| `JARVIS_VOICESTUDIO_URL` | Local speech server address |
| `JARVIS_AZURE_KEY_FILE`, `JARVIS_REALTIME_KEY_FILE` | Different locations for the two Azure key files |
| `JARVIS_JOBS_DIR` | Where background job logs go |
| `JARVIS_STATE_MD` | A Markdown status file to include in the morning briefing |

## Project layout

```
server.py        the web server, brains, voice, settings and routing
actions.py       PC tools, MCP client, background agent jobs
extras.py        more tools: documents, memory, macros, workspaces, presets, plugins
reminders.py     reminders and timers
build.py         indexes the notes folder into the galaxy and the search index
viewer/          the page: HUD, galaxy, settings
presets/         201 role presets
sample-notes/    demo notes used until you choose your own folder
tests/           test suites
```

Your own data stays out of git: `config.json`, the key files, the generated index, memory, macros, jobs, captures and plugins are all in `.gitignore`.

## Tests

`test_features`, `test_realtime`, `test_tts`, `test_actions` and `test_extras` use mock servers and run anywhere:

```powershell
python tests\test_features.py
```

`test_settings`, `test_brains` and the browser suites call a real OpenAI-compatible model server on your PC. Tell them which one and which four model ids to use (see `tests/_env.py`):

```powershell
$env:JARVIS_TEST_BASE_URL = 'http://127.0.0.1:4000/v1'
$env:JARVIS_TEST_MODEL = 'model-a'; $env:JARVIS_TEST_FALLBACK = 'model-b'
$env:JARVIS_TEST_MODEL_2 = 'model-c'; $env:JARVIS_TEST_MODEL_3 = 'model-d'
python tests\test_settings.py
python tests\run_browser_actions.py tests/browser_settings_test.js
```

The browser suites need Node 22+ and Chrome. `live_voice_e2e.py` makes a real Azure realtime call and costs a few cents.

## Limits

- Windows only. The PC tools use PowerShell and Windows APIs.
- Chrome or Edge only, for speech recognition.
- One user, one machine. There is no login because it never leaves localhost; do not expose the port to a network.
- Hologram hands, webcam and screen-share features have had little testing on varied hardware.

## Credits and licences

Jarvis Workshop is released under the [MIT licence](LICENSE). Bundled third-party work keeps its own licence; see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md):

- Role presets from [modelscope/ultron](https://github.com/modelscope/ultron), Apache-2.0.
- [3d-force-graph](https://github.com/vasturiano/3d-force-graph), MIT.
- [MediaPipe Tasks Vision](https://github.com/google-ai-edge/mediapipe), Apache-2.0.

This is an independent hobby project. It is not affiliated with or endorsed by Marvel or Disney.
