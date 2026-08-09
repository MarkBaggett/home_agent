"""SEC573 interface layer for later lessons.

Do not use this module in the early lessons. Its purpose is to demonstrate what
an interface hides once MCP, guardrails, and controller context management make
the raw LangChain loop distract from the security lesson.

Provides:

- ``MCPConnection`` — streamable HTTP MCP client (long-lived server URL).
- ``MCPStdioConnection`` — stdio MCP client (spawns a local server subprocess).
"""

from __future__ import annotations

import asyncio
import os
import sys
import warnings
from pathlib import Path
from typing import Any


def content_to_text(content: Any) -> str:
    """Return readable text from string or Responses API content blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            item.get("text", str(item)) if isinstance(item, dict) else str(item)
            for item in content
        )
    return str(content)


class MCPConnectionError(RuntimeError):
    """Raised when the synchronous MCP wrapper cannot connect or call a tool."""


class _LangChainToolMixin:
    """Shared LangChain StructuredTool export for MCP wrappers."""

    def list_tools(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def invoke(self, tool_name: str, args: dict[str, Any]) -> Any:
        raise NotImplementedError

    def langchain_tools(self) -> list[Any]:
        """Return LangChain tool objects for the connected MCP tools."""
        from langchain_core.tools import StructuredTool

        tools = []
        for tool_info in self.list_tools():
            tool_name = tool_info["name"]
            description = tool_info.get("description") or f"MCP tool {tool_name}"
            args_schema = _normalize_json_schema(tool_info.get("input_schema"), tool_name)

            # Default-arg binding so each tool keeps its own name (not the loop var).
            def call_mcp_tool(_name: str = tool_name, **kwargs: Any) -> Any:
                return self.invoke(_name, kwargs)

            call_mcp_tool.__name__ = tool_name
            call_mcp_tool.__doc__ = description
            tools.append(
                StructuredTool(
                    name=tool_name,
                    description=description,
                    args_schema=args_schema,
                    func=call_mcp_tool,
                )
            )
        return tools


class MCPConnection(_LangChainToolMixin):
    """Synchronous classroom wrapper around real streamable HTTP MCP servers.

    MCP clients use async transports and session setup internally. This object
    hides only that event-loop plumbing while keeping the security model visible:
    students still connect to a server, list tools, bind tools, inspect tool
    calls, invoke named tools, and send tool results back to the model.
    """

    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 30.0,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.url = url
        self.timeout_seconds = timeout_seconds
        self.headers = headers or {}
        self._tool_cache: list[dict[str, Any]] | None = None

    def list_tools(self) -> list[dict[str, Any]]:
        """Return the MCP tools available through this connection."""
        if self._tool_cache is None:
            self._tool_cache = self._run(self._list_tools_async())
        return list(self._tool_cache)

    def invoke(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Run one MCP tool synchronously by name."""
        known_tools = {tool["name"] for tool in self.list_tools()}
        if tool_name not in known_tools:
            raise MCPConnectionError(
                f"Unknown MCP tool {tool_name!r}. Known tools: {sorted(known_tools)}"
            )
        return self._run(self._call_tool_async(tool_name, args))

    async def _list_tools_async(self) -> list[dict[str, Any]]:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        try:
            async with streamablehttp_client(self.url, headers=self.headers) as (
                read_stream,
                write_stream,
                _,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.list_tools()
        except Exception as error:
            raise MCPConnectionError(
                f"Could not list tools from MCP server {self.url!r}: {error}"
            ) from error

        return [_tool_to_dict(tool) for tool in result.tools]

    async def _call_tool_async(self, tool_name: str, args: dict[str, Any]) -> Any:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        try:
            async with streamablehttp_client(self.url, headers=self.headers) as (
                read_stream,
                write_stream,
                _,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, args)
        except Exception as error:
            raise MCPConnectionError(
                f"Could not call MCP tool {tool_name!r} on server {self.url!r}: {error}"
            ) from error

        return _mcp_result_to_python(result)

    def _run(self, coroutine: Any) -> Any:
        try:
            with asyncio.Runner() as runner:
                return runner.run(coroutine)
        except RuntimeError as error:
            raise MCPConnectionError(
                "MCPConnection is designed for normal synchronous scripts. "
                "It cannot run inside an already-running event loop."
            ) from error

    def close(self) -> None:
        """HTTP mode opens a session per call; nothing to close."""
        return None

    def __enter__(self) -> MCPConnection:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


class MCPStdioConnection(_LangChainToolMixin):
    """Synchronous wrapper around a local MCP server over stdio.

    Spawns the server as a subprocess and keeps one MCP session open for the
    life of this object (required for efficient multi-tool agent runs).

    Example::

        script = Path(__file__).parent / "google_mcp_server_stdio.py"
        with MCPStdioConnection(script) as mcp:
            print(mcp.list_tools())
            print(mcp.invoke("list_accounts", {}))
    """

    def __init__(
        self,
        server_script: str | Path,
        *,
        python_executable: str | None = None,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.server_script = Path(server_script).resolve()
        self.python_executable = python_executable or sys.executable
        self.cwd = Path(cwd).resolve() if cwd else self.server_script.parent
        self.env = env
        self.timeout_seconds = timeout_seconds
        self.url = f"stdio:{self.server_script}"

        self._tool_cache: list[dict[str, Any]] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._session: Any = None
        self._stdio_cm: Any = None
        self._session_cm: Any = None
        self._opened = False

    def open(self) -> None:
        """Start the stdio server subprocess and initialize the MCP session."""
        if self._opened:
            return
        if not self.server_script.is_file():
            raise MCPConnectionError(
                f"MCP stdio server script not found: {self.server_script}"
            )
        self._loop = asyncio.new_event_loop()
        try:
            self._loop.run_until_complete(self._open_async())
            self._opened = True
        except Exception:
            self._force_cleanup_loop()
            raise

    async def _open_async(self) -> None:
        # FastMCP / authlib emit AuthlibDeprecationWarning on server import.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            from mcp import ClientSession
            from mcp.client.stdio import StdioServerParameters, stdio_client

        # Inherit the parent environment so Google credentials paths resolve.
        child_env = os.environ.copy()
        if self.env:
            child_env.update(self.env)
        # Quieter child process (still may print FastMCP banner on stderr).
        child_env.setdefault("PYTHONWARNINGS", "ignore::DeprecationWarning")

        params = StdioServerParameters(
            command=self.python_executable,
            args=[str(self.server_script)],
            env=child_env,
            cwd=str(self.cwd),
        )
        try:
            self._stdio_cm = stdio_client(params)
            read_stream, write_stream = await self._stdio_cm.__aenter__()
            self._session_cm = ClientSession(read_stream, write_stream)
            self._session = await self._session_cm.__aenter__()
            await self._session.initialize()
        except Exception as error:
            await self._close_async_best_effort()
            raise MCPConnectionError(
                f"Could not start stdio MCP server {self.server_script!r}: {error}"
            ) from error

    def list_tools(self) -> list[dict[str, Any]]:
        """Return the MCP tools available through this connection."""
        self.open()
        if self._tool_cache is None:
            self._tool_cache = self._run(self._list_tools_async())
        return list(self._tool_cache)

    def invoke(self, tool_name: str, args: dict[str, Any]) -> Any:
        """Run one MCP tool synchronously by name on the open session."""
        self.open()
        known_tools = {tool["name"] for tool in self.list_tools()}
        if tool_name not in known_tools:
            raise MCPConnectionError(
                f"Unknown MCP tool {tool_name!r}. Known tools: {sorted(known_tools)}"
            )
        return self._run(self._call_tool_async(tool_name, args))

    async def _list_tools_async(self) -> list[dict[str, Any]]:
        assert self._session is not None
        try:
            result = await self._session.list_tools()
        except Exception as error:
            raise MCPConnectionError(
                f"Could not list tools from stdio MCP server {self.server_script!r}: {error}"
            ) from error
        return [_tool_to_dict(tool) for tool in result.tools]

    async def _call_tool_async(self, tool_name: str, args: dict[str, Any]) -> Any:
        assert self._session is not None
        try:
            result = await self._session.call_tool(tool_name, args)
        except Exception as error:
            raise MCPConnectionError(
                f"Could not call MCP tool {tool_name!r} on stdio server "
                f"{self.server_script!r}: {error}"
            ) from error
        return _mcp_result_to_python(result)

    def _run(self, coroutine: Any) -> Any:
        if self._loop is None:
            raise MCPConnectionError("MCP stdio session is not open.")
        try:
            return self._loop.run_until_complete(coroutine)
        except RuntimeError as error:
            raise MCPConnectionError(
                "MCPStdioConnection cannot run inside an already-running event loop."
            ) from error

    async def _close_async_best_effort(self) -> None:
        if self._session_cm is not None:
            try:
                await self._session_cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._session_cm = None
            self._session = None
        if self._stdio_cm is not None:
            try:
                await self._stdio_cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._stdio_cm = None

    def close(self) -> None:
        """Shut down the MCP session and stdio subprocess."""
        if not self._opened and self._loop is None:
            return
        if self._loop is not None and self._loop.is_running():
            # Should not happen with sync API; best-effort.
            return
        if self._loop is not None:
            try:
                self._loop.run_until_complete(self._close_async_best_effort())
            except Exception:
                pass
            self._force_cleanup_loop()
        self._opened = False
        self._tool_cache = None

    def _force_cleanup_loop(self) -> None:
        if self._loop is not None:
            try:
                self._loop.close()
            except Exception:
                pass
            self._loop = None

    def __enter__(self) -> MCPStdioConnection:
        self.open()
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _tool_to_dict(tool: Any) -> dict[str, Any]:
    input_schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None) or {}
    return {
        "name": getattr(tool, "name", ""),
        "description": getattr(tool, "description", "") or "",
        "input_schema": input_schema,
    }


def _normalize_json_schema(schema: Any, tool_name: str) -> dict[str, Any]:
    if not isinstance(schema, dict) or not schema:
        return {"title": f"{tool_name}_args", "type": "object", "properties": {}}
    normalized = dict(schema)
    normalized.setdefault("title", f"{tool_name}_args")
    normalized.setdefault("type", "object")
    normalized.setdefault("properties", {})
    return normalized


def _mcp_result_to_python(result: Any) -> Any:
    structured_content = getattr(result, "structuredContent", None) or getattr(
        result, "structured_content", None
    )
    if structured_content is not None:
        return structured_content

    content_items = getattr(result, "content", None)
    if not content_items:
        return ""

    rendered_items = []
    for item in content_items:
        if hasattr(item, "text"):
            rendered_items.append(item.text)
        elif hasattr(item, "data"):
            rendered_items.append(item.data)
        elif hasattr(item, "model_dump"):
            rendered_items.append(item.model_dump())
        else:
            rendered_items.append(str(item))

    if len(rendered_items) == 1:
        return rendered_items[0]
    return rendered_items
