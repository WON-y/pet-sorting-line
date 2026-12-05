"""config/settings.yaml을 읽는다. 환경 변수가 있으면 yaml 값보다 우선한다 (docs/spec/config.md)."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "config" / "settings.yaml"

# 환경 변수 → settings 키
ENV_OVERRIDES = {
    "GATEWAY_PORT": ("serial", "gateway_port"),
    "ARDUINO_PORT": ("serial", "arduino_port"),
    "ARDUINO_FIRMWARE": ("serial", "arduino_firmware"),
    "CAMERA_INDEX": ("vision", "camera_index"),
    "MQTT_HOST": ("mqtt", "host"),
    "MQTT_PORT": ("mqtt", "port"),
    "RECORD": ("app", "record"),
    "DB_PATH": ("dashboard", "db_path"),
}


def load_env_file(path: str | Path | None = None) -> list[str]:
    """저장소 맨 위 .env(KEY=VALUE 줄)를 환경 변수로 읽는다. 이미 있는 환경 변수는 덮어쓰지 않는다.

    python -m app이 시작할 때만 부른다 (pytest는 각자 컴퓨터의 .env를 읽지 않게).
    빈 값(KEY=)은 건너뛴다. 읽은 키 이름 목록을 돌려준다 (값은 기록하지 않음: 비밀 키).
    """
    f = Path(path) if path else ROOT / ".env"
    if not f.is_file():
        return []
    loaded = []
    for raw in f.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (s.strip() for s in line.split("=", 1))
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def load_settings(path: str | Path | None = None) -> dict[str, Any]:
    with open(path or DEFAULT_PATH, encoding="utf-8") as f:
        settings = yaml.safe_load(f) or {}
    for env, (section, key) in ENV_OVERRIDES.items():
        value = os.environ.get(env)
        if value:
            settings.setdefault(section, {})[key] = int(value) if key == "port" else value
    return settings
