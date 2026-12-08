"""Exceptions that carry a message meant for the person running firstrun."""


class FirstrunError(Exception):
    """A problem the user can act on (bad input, missing tool, clone failure).

    The CLI prints these without a traceback and exits with status 2. Anything
    that is *not* a FirstrunError is treated as a bug and surfaced differently.
    """


class ConfigError(FirstrunError):
    """The firstrun.toml file is unreadable or contains invalid settings."""
