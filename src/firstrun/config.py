"""Read and validate the optional firstrun.toml file."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError

CONFIG_FILENAME = "firstrun.toml"

_ALLOWED_KEYS = frozenset(
    {"timeout", "long_running_timeout", "skip", "sections", "env", "pass_env", "steps"}
)
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class Config:
    """Validated settings. Every field is optional in the TOML file."""

    timeout: int | None = None
    long_running_timeout: int | None = None
    skip: tuple[str, ...] = ()
    sections: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    pass_env: tuple[str, ...] = ()
    step_timeouts: Mapping[str, int] = field(default_factory=dict)

    def should_skip(self, command: str) -> bool:
        """True if any `skip` entry is an exact match or a substring of the command."""
        return any(pattern in command for pattern in self.skip)


def load_config(path: Path | None, *, required: bool = False) -> Config:
    """Load settings from `path`.

    A missing file is fine when it was merely the default location, but an
    error when the user named it explicitly (`required=True`): silently
    ignoring `--config typo.toml` would hide the mistake.
    """
    if path is None:
        return Config()
    if not path.is_file():
        if required:
            raise ConfigError(f"Config file not found: {path}")
        return Config()

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"Could not read config {path}: {error}") from error

    return _parse(raw)


def _parse(raw: dict[str, Any]) -> Config:
    unknown_top_level = set(raw) - {"firstrun"}
    if unknown_top_level:
        raise ConfigError(f"Unknown top-level config key(s): {_names(unknown_top_level)}")

    table = raw.get("firstrun", {})
    if not isinstance(table, dict):
        raise ConfigError("[firstrun] must be a table.")

    unknown = set(table) - _ALLOWED_KEYS
    if unknown:
        raise ConfigError(
            f"Unknown [firstrun] key(s): {_names(unknown)}. Allowed: {_names(_ALLOWED_KEYS)}."
        )

    return Config(
        timeout=_optional_seconds(table, "timeout"),
        long_running_timeout=_optional_seconds(table, "long_running_timeout"),
        skip=_string_list(table, "skip"),
        sections=_string_list(table, "sections"),
        env=_environment(table.get("env", {})),
        pass_env=_variable_names(table, "pass_env"),
        step_timeouts=_step_timeouts(table.get("steps", {})),
    )


def _names(keys: set[str] | frozenset[str]) -> str:
    return ", ".join(sorted(keys))


def _is_positive_int(value: object) -> bool:
    # bool is a subclass of int, and `timeout = true` should not mean 1 second.
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _optional_seconds(table: dict[str, Any], key: str) -> int | None:
    if key not in table:
        return None
    if not _is_positive_int(table[key]):
        raise ConfigError(f"firstrun.{key} must be a positive integer (seconds).")
    return int(table[key])


def _string_list(table: dict[str, Any], key: str) -> tuple[str, ...]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"firstrun.{key} must be a list of strings.")
    return tuple(value)


def _variable_names(table: dict[str, Any], key: str) -> tuple[str, ...]:
    names = _string_list(table, key)
    for name in names:
        if not _ENV_NAME.match(name):
            raise ConfigError(f"firstrun.{key} has an invalid variable name: {name!r}.")
    return names


def _environment(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ConfigError('firstrun.env must be a table of NAME = "value" pairs.')
    for name, item in value.items():
        if not _ENV_NAME.match(name):
            raise ConfigError(f"firstrun.env has an invalid variable name: {name!r}.")
        if not isinstance(item, str):
            raise ConfigError(f"firstrun.env.{name} must be a string.")
    return dict(value)


def _step_timeouts(value: object) -> dict[str, int]:
    if not isinstance(value, dict):
        raise ConfigError("firstrun.steps must be a table.")
    timeouts: dict[str, int] = {}
    for command, options in value.items():
        if not isinstance(options, dict) or set(options) - {"timeout"}:
            raise ConfigError(f'firstrun.steps."{command}" may only contain "timeout".')
        if "timeout" in options:
            if not _is_positive_int(options["timeout"]):
                raise ConfigError(f'firstrun.steps."{command}".timeout must be a positive integer.')
            timeouts[command] = int(options["timeout"])
    return timeouts
