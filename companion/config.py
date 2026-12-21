"""
Configuration loader for Jeanette\'s Companion.

Public interface:
    load_config() -> dict
        Loads and merges all configuration sources (system.yaml, .env).
        Returns a single config dictionary.

    get_project_root() -> str
        Returns the absolute path to the project root.

Raises:
    FileNotFoundError: if required config files are missing
    ValueError: if required config values are absent or malformed
"""

import os
import yaml
from dotenv import load_dotenv


def get_project_root() -> str:
    """Return the absolute path to the project root."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config() -> dict:
    """
    Load all configuration into a single dictionary.

    Sources (in priority order):
        1. .env file (environment variables)
        2. config/system.yaml (main configuration)

    Returns:
        dict with keys: server, inference, context, paths, env
    """
    root = get_project_root()

    # Load .env
    env_path = os.path.join(root, ".env")
    load_dotenv(env_path)

    # Load system.yaml
    system_path = os.path.join(root, "config", "system.yaml")
    if not os.path.exists(system_path):
        raise FileNotFoundError(f"Required config not found: {system_path}")

    with open(system_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}

    # Override with environment variables where applicable
    config["env"] = {
        "host": os.getenv("HOST", config.get("server", {}).get("host", "127.0.0.1")),
        "port": int(os.getenv("PORT", config.get("server", {}).get("port", 8600))),
        "ui_auth_token": os.getenv("UI_AUTH_TOKEN", ""),
        "api_key_file": os.getenv("API_KEY_FILE", ""),
    }

    # Resolve relative paths against project root
    paths = config.get("paths", {})
    for key, value in paths.items():
        if value and not os.path.isabs(value):
            paths[key] = os.path.join(root, value)

    local_path = os.path.join(paths.get('data', os.path.join(root, 'data')), 'local-inference', 'config.yaml')
    if os.path.isfile(local_path):
        with open(local_path, encoding='utf-8-sig') as f:
            config['local_inference'] = yaml.safe_load(f) or {}

    return config
