"""Where the data lives and how the server is set up.

Every setting can come from the command line, an environment variable or
config.json in the data folder, in that order. Nothing personal belongs in the
repository, so the data folder is always somewhere else.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import USER_AGENT

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8420
CONFIG_FILE = "config.json"
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
MIN_PASSWORD = 10
MAX_PASSWORD = 1000


class ConfigError(Exception):
    """A setting is wrong. The message is shown to the person as it is."""


def check_password_length(password: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ConfigError("The password needs {} to {} characters.".format(MIN_PASSWORD, MAX_PASSWORD))


def default_data_dir(platform: str = sys.platform, env: Optional[Dict[str, str]] = None) -> Path:
    env = os.environ if env is None else env
    if env.get("WATCHLIST_DATA"):
        return Path(env["WATCHLIST_DATA"]).expanduser()
    home = Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Watchlist"
    if platform.startswith("win"):
        base = env.get("LOCALAPPDATA") or env.get("APPDATA")
        return (Path(base) if base else home / "AppData" / "Local") / "Watchlist"
    base = env.get("XDG_DATA_HOME")
    return (Path(base) if base else home / ".local" / "share") / "watchlist"


def make_private_dir(path: Path) -> None:
    """Create a folder only its owner can open. Windows relies on the profile's own rules."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.chmod(0o700)
    except OSError:
        pass


def make_private_file(path: Path) -> None:
    try:
        path.chmod(0o600)
    except OSError:
        pass


@dataclass
class Config:
    data_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    allowed_hosts: List[str] = field(default_factory=list)
    password: Optional[str] = None
    password_hash: Optional[str] = None
    user_agent: str = USER_AGENT
    tmdb_read_access_token: Optional[str] = None
    demo: bool = False
    verbose: bool = False

    @property
    def has_password(self) -> bool:
        return bool(self.password or self.password_hash)

    @property
    def is_local(self) -> bool:
        return self.host in LOOPBACK

    @property
    def database(self) -> Path:
        return self.data_dir / "watchlist.db"

    @property
    def backups(self) -> Path:
        return self.data_dir / "backups"

    @property
    def cache(self) -> Path:
        """Answers and posters from the open data services. Safe to delete."""
        return self.data_dir / "cache"

    def check(self) -> None:
        if not 0 <= self.port <= 65535:
            raise ConfigError("The port must be a number from 1 to 65535.")
        if self.password:
            check_password_length(self.password)
        if not self.is_local and not self.has_password:
            raise ConfigError(
                "Refusing to listen on {} without a password.\n"
                "Anyone who can reach that address could read and change your list.\n"
                "Set WATCHLIST_PASSWORD, or run: python3 -m watchlist password".format(self.host)
            )


def split_list(value: Any) -> List[str]:
    parts = value if isinstance(value, list) else str(value or "").split(",")
    return [str(part).strip().lower() for part in parts if str(part).strip()]


def read_config_file(data_dir: Path) -> Dict[str, Any]:
    path = data_dir / CONFIG_FILE
    try:
        text = path.read_text("utf-8")
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise ConfigError("Cannot read {}: {}".format(path, error.strerror)) from error
    try:
        values = json.loads(text)
    except ValueError as error:
        raise ConfigError("{} is not valid JSON: {}".format(path, error)) from error
    if not isinstance(values, dict):
        raise ConfigError("{} must hold a JSON object.".format(path))
    return values


def write_config_file(data_dir: Path, changes: Dict[str, Any]) -> None:
    """Merge changes into config.json. A value of None removes the setting."""
    values = read_config_file(data_dir)
    for key, value in changes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    make_private_dir(data_dir)
    path = data_dir / CONFIG_FILE
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n", "utf-8")
    make_private_file(temporary)
    os.replace(temporary, path)


def _port(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ConfigError("The port must be a number, not {!r}.".format(value)) from None


def load(
    data_dir: Optional[str] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    allowed_hosts: Optional[List[str]] = None,
    demo: bool = False,
    verbose: bool = False,
    env: Optional[Dict[str, str]] = None,
) -> Config:
    env = os.environ if env is None else env
    folder = Path(data_dir).expanduser() if data_dir else default_data_dir(env=env)
    stored = {} if demo else read_config_file(folder)

    password = env.get("WATCHLIST_PASSWORD") or None
    password_file = env.get("WATCHLIST_PASSWORD_FILE")
    if not password and password_file:
        try:
            password = Path(password_file).expanduser().read_text("utf-8").strip() or None
        except OSError as error:
            raise ConfigError("Cannot read the password file: {}".format(error.strerror)) from error

    hosts = split_list(stored.get("allowed_hosts"))
    hosts += split_list(env.get("WATCHLIST_ALLOWED_HOSTS"))
    hosts += split_list(allowed_hosts or [])

    return Config(
        data_dir=folder,
        host=(host or env.get("WATCHLIST_HOST") or stored.get("host") or DEFAULT_HOST).strip(),
        port=_port(port if port is not None else env.get("WATCHLIST_PORT") or stored.get("port") or DEFAULT_PORT),
        allowed_hosts=sorted(set(hosts)),
        password=password,
        password_hash=None if password else stored.get("password_hash"),
        user_agent=str(env.get("WATCHLIST_USER_AGENT") or stored.get("user_agent") or USER_AGENT).strip(),
        tmdb_read_access_token=(
            env.get("WATCHLIST_TMDB_TOKEN") or stored.get("tmdb_read_access_token") or ""
        ).strip()
        or None,
        demo=demo,
        verbose=verbose,
    )
