"""Helpers for optional research-tool extras."""

from __future__ import annotations

INSTALL_HINT = "pip install -e '.[research-tools]'"


class MissingResearchTool(SystemExit):
    """Raised when an optional research tool is not installed."""


def require(module: str, extra_name: str | None = None):
    """Import *module* or exit with a clear install hint."""
    try:
        return __import__(module)
    except ImportError as exc:
        label = extra_name or module
        raise MissingResearchTool(
            f"{label} is not installed. Install optional research tools with: {INSTALL_HINT}"
        ) from exc
