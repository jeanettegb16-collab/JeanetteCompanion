# Setup Guide

## Prerequisites

- Windows 11
- Python 3.13+ installed and on PATH
- Git installed
- An OpenAI-compatible provider, either local (e.g. llama.cpp or Unsloth Studio) or remote
- A GPU and drivers if required by your local model server; Companion itself runs on CPU

## From Zero

```bat
:: 1. Navigate to project
cd /d D:\JeanetteCompanion

:: 2. Create virtual environment
python -m venv venv

:: 3. Activate it
call venv\Scripts\activate

:: 4. Install base dependencies
pip install -r requirements-base.txt

:: 5. Set UI_AUTH_TOKEN in .env, then run
python -m companion.main
```

## Configure inference in the UI

Open `http://127.0.0.1:8600`, unlock with `UI_AUTH_TOKEN`, and open **Inference**. The token is kept for the browser tab session; **Lock** clears it. The shell does not need internet access, but a remote provider still does.

1. Enter the provider's API base URL, including `/v1` (or the provider's equivalent) as needed. HTTP is accepted only for loopback; use HTTPS for remote providers.
2. Enter an API key only if the provider requires one. Save, then select a discovered model or enter its exact ID if `/models` isn't available. Save again to apply the model to chat requests.
3. Click **Test saved connection**. With a model ID it sends a short test prompt to that model; without one it checks `/models`.

Settings persist across restarts. A GUI-supplied key is write-only and stored with Windows DPAPI under the server's Windows user. Changing the base URL discards the previous key unless you supply a new one. **Use no API key on save** clears the key and disables legacy discovery for that saved configuration.

## Legacy configuration and Unsloth Studio restarts

If you restart Studio, the LLM server gets a new port and usually a new API key file.

- If you saved a provider in the UI, update its URL and optional key there.
- Otherwise update `inference.explicit.port` in `config\system.yaml`. If discovery is disabled, update `API_KEY_FILE` in `.env` as well.

With `ALLOW_KEY_DISCOVERY=1` (default), the companion scans `STUDIO_AUTH_DIR` (default: Studio's auth folder) for a valid key file at startup, so this step is usually automatic. Set `ALLOW_KEY_DISCOVERY=0` to make explicit configuration mandatory.

To find the new values: check Studio's backend log or run `netstat -ano | findstr LISTENING` and match the llama-server.exe PID.

## Troubleshooting

See `TROUBLESHOOTING.md`.
