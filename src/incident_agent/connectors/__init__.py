"""Read-only connectors. `discover` turns a folder into a list of tools."""

from .base import Tool, ToolError
from .discover import discover, fingerprint

__all__ = ["Tool", "ToolError", "discover", "fingerprint"]
