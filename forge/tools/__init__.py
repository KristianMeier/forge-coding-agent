from .base import Permission, Tool, ToolContext, ToolError
from .files import EditFile, Glob, ListDir, ReadFile, WriteFile
from .search import FindSymbol, Grep
from .shell import Bash
from .todo import TodoWrite


def default_tools(web: bool = False) -> list[Tool]:
    """The standard tool set. ``web`` adds fetch_url (off by default)."""
    tools: list[Tool] = [ReadFile(), WriteFile(), EditFile(), ListDir(), Glob(), Grep(), FindSymbol(), Bash(),
                         TodoWrite()]
    if web:
        from .web import FetchUrl

        tools.append(FetchUrl())
    return tools


__all__ = ["Permission", "Tool", "ToolContext", "ToolError", "default_tools"]
