"""Init-скрипт: готовит ASF.json и IPC.config в volume до старта ArchiSteamFarm."""

import json
import os
import sys
from pathlib import Path

DEFAULTS = {"Headless": True, "IPC": True, "AutoRestart": False, "UpdateChannel": 0}
IPC_CONFIG = {"Kestrel": {"Endpoints": {"HTTP": {"Url": "http://*:1242"}}}}


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(path: Path, data: dict) -> None:
    # Работающий ASF следит за файлом и перезапускается при любой записи, поэтому без изменений не трогаем
    if _read(path) != data:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def write_configs(config_dir: Path, ipc_password: str) -> None:
    config_dir.mkdir(parents=True, exist_ok=True)
    asf_json = config_dir / "ASF.json"
    # ASF при старте убирает из файла значения по умолчанию (IPC: true). Вернём их - он перезапустится при каждом up
    _write(asf_json, (_read(asf_json) or DEFAULTS) | {"IPCPassword": ipc_password})
    _write(config_dir / "IPC.config", IPC_CONFIG)


def main() -> None:
    password = os.environ.get("ASF_IPC_PASSWORD", "")
    if not password:
        sys.exit("ASF_IPC_PASSWORD не задан в .env")
    if len(os.environ.get("ASF_CRYPTKEY", "")) < 32:
        sys.exit("ASF_CRYPTKEY в .env должен быть не короче 32 символов")
    write_configs(Path(os.environ.get("ASF_CONFIG_DIR", "/app/config")), password)
    print("ASF.json и IPC.config готовы")


if __name__ == "__main__":
    main()
