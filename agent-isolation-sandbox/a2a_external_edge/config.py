import os
from pathlib import Path
from urllib.parse import urlparse


class ConfigError(RuntimeError):
    pass


def read_required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def release_version() -> str:
    return os.environ.get("CONNEXIN_RELEASE_VERSION", "development").strip() or "development"


def read_secret_file(path_env: str) -> str:
    path = Path(read_required_env(path_env))
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ConfigError(f"{path_env} cannot be read") from exc
    if not value:
        raise ConfigError(f"{path_env} is empty")
    return value


def validate_url(name: str, value: str, *, require_https: bool = False) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigError(f"{name} must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password:
        raise ConfigError(f"{name} must not contain user-info credentials")
    if require_https and parsed.scheme != "https":
        raise ConfigError(f"{name} must use HTTPS for external profile")
    return value.rstrip("/")


def edge_public_url() -> str:
    profile = os.environ.get("A2A_EDGE_PROFILE", "local").strip().lower()
    require_https = profile == "external"
    value = os.environ.get("A2A_PUBLIC_URL", "").strip() or read_required_env("A2A_EDGE_PUBLIC_URL")
    return validate_url("A2A_PUBLIC_URL", value, require_https=require_https)


def gateway_a2a_url() -> str:
    return validate_url("CONNEXIN_GATEWAY_A2A_URL", read_required_env("CONNEXIN_GATEWAY_A2A_URL"))


def allowed_remote_card_urls() -> set[str]:
    raw = os.environ.get("A2A_ALLOWED_REMOTE_CARD_URLS", "")
    return {validate_url("A2A_ALLOWED_REMOTE_CARD_URLS", item.strip()) for item in raw.split(",") if item.strip()}


def max_request_bytes() -> int:
    raw = os.environ.get("A2A_EDGE_MAX_REQUEST_BYTES", "16384")
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError("A2A_EDGE_MAX_REQUEST_BYTES must be an integer") from exc
    if value < 1024 or value > 1048576:
        raise ConfigError("A2A_EDGE_MAX_REQUEST_BYTES must be between 1024 and 1048576")
    return value
