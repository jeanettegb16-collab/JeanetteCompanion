"""
Jeanette's Companion - Entry Point (M0-B)

Loads configuration, checks that the configured port is free, then starts
the FastAPI server with uvicorn.
"""

import logging
import socket
import sys


def _port_is_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    from companion.config import load_config, get_project_root

    try:
        config = load_config()
    except Exception as e:
        print(f"[FAIL] Config loading failed: {e}")
        sys.exit(1)

    host = config["env"]["host"]
    port = int(config["env"]["port"])

    print("Jeanette's Companion - starting (M0-B)")
    print("-" * 40)
    print(f"  [OK] Config loaded (root: {get_project_root()})")
    print(f"  [OK] Inference target: http://{config['inference']['explicit']['host']}:{config['inference']['explicit']['port']}/v1")

    if not _port_is_free(host, port):
        print(f"[FAIL] Port {port} on {host} is already in use.")
        print("       Stop the other process or change PORT in .env / config/system.yaml.")
        sys.exit(1)
    print(f"  [OK] Port {host}:{port} is free")

    from companion.server import create_app
    import uvicorn

    app = create_app(config)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
