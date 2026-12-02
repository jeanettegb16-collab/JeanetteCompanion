# Setup Guide

## Prerequisites

- Windows 11
- Python 3.13+ installed and on PATH
- Git installed
- A local LLM inference server running (llama.cpp / Unsloth Studio)
- NVIDIA GPU with CUDA drivers (for the LLM; companion itself runs on CPU)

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

:: 5. Configure your inference endpoint
::    Edit config\system.yaml -> set the correct port
::    Edit .env -> set API_KEY_FILE to the full path of your key file

:: 6. Run
python -m companion.main
```

## After Unsloth Studio Restart

If you restart Studio, the LLM server gets a new port and usually a new API key file.

1. `config\system.yaml` -> `inference.explicit.port` (new port) - always required
2. `.env` -> `API_KEY_FILE=` (new file path) - only needed if discovery is disabled

With `ALLOW_KEY_DISCOVERY=1` (default), the companion scans `STUDIO_AUTH_DIR` (default: Studio's auth folder) for a valid key file at startup, so this step is usually automatic. Set `ALLOW_KEY_DISCOVERY=0` to make explicit configuration mandatory.

To find the new values: check Studio's backend log or run `netstat -ano | findstr LISTENING` and match the llama-server.exe PID.

## Troubleshooting

See `TROUBLESHOOTING.md`.
