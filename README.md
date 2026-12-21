# Jeanette's Companion

A locally hosted chat and roleplay application for OpenAI-compatible inference providers. Character Chat supports editable cards and personas, inspectable prompts, and durable transcripts. Cross-conversation memory, Companion tool execution, voice, and scheduled autonomy are not implemented.

See [Status](STATUS.md), [Architecture](docs/ARCHITECTURE.md), and [Roadmap](ROADMAP.md).

## Quick start (Windows)

From the repository root, with Python 3.13:

```bat
py -3.13 -m venv venv
venv/Scripts/python.exe -m pip install -r requirements-base.txt
set UI_AUTH_TOKEN=replace-with-a-long-random-local-token
venv/Scripts/python.exe -m companion.main
```

Open <http://127.0.0.1:8600/> and enter the UI token. Configure your provider in **Inference**. The experimental [Local Inference workspace](docs/LOCAL-INFERENCE.md) manages installed engines without switching Chat's provider. Keep credentials and personal edits to shipped defaults local.

## Checkpoint tests

The tests use synthetic data and do not require weights or provider credentials. Browser tests require Node 22+ and Chromium or Edge. Set `COMPANION_BROWSER` and `COMPANION_CHROMIUM` to its executable. The main browser suite requires `playwright-core`; install it with `npm install --no-save --no-package-lock playwright-core@1.64.1`. Set `COMPANION_TEST_PYTHON` if your Python is outside the repository's `venv`.

```bat
venv/Scripts/python.exe -m unittest discover -s tests
node tests/browser_smoke.cjs
node tests/local_inference_browser.cjs
```

See the [persistence audit](docs/PERSISTENCE-MEMORY.md) for what gets saved and how it enters context.
