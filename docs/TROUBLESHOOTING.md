# Troubleshooting

## "Config loading failed" on startup

- Check that `config/system.yaml` exists and is valid YAML
- Check that `.env` exists in the project root
- Run `python -c "from companion.config import load_config; print(load_config())"` to see the full error

## "Port already in use"

- Something else is using port 8600. Change it in `config/system.yaml` -> `server.port`
- Or find and stop the other process: `netstat -ano | findstr 8600`

## "LLM unreachable" / ConnectionError

- Is the inference server running? Check Studio or your llama-server process
- Is the port in `system.yaml` correct? (Changes after Studio restart)
- Is the API key file path in `.env` correct and does the file exist?
- Test manually: open `http://127.0.0.1:<port>/health` in a browser (should return 200)

## Venv issues

- Make sure you activated the venv: `call venv\Scripts\activate`
- If packages are missing: `pip install -r requirements-base.txt`
- If Python version mismatch: delete venv folder, recreate with `python -m venv venv`
