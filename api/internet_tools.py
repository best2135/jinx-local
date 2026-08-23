"""Opt-in internet and MCP tools for locally inferred chat.

This module performs outbound I/O only after the caller has resolved the
conversation's effective internet setting to ``True``. Tool selection and
answer generation remain in the local Ollama model; this layer only executes
the explicitly exposed tools and returns bounded text results.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from ddgs import DDGS
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

_MAX_FETCH_BYTES = 1_500_000
_MAX_TOOL_TEXT = 12_000
_USER_AGENT = "JinxLocal/1.0 (+local opt-in web tools)"
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")


class InternetToolError(RuntimeError):
    pass


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "noscript", "svg"}:
            self._hidden += 1
        elif tag in {"p", "br", "li", "h1", "h2", "h3", "h4", "article", "section"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "noscript", "svg"} and self._hidden:
            self._hidden -= 1
        elif tag in {"p", "li", "article", "section"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)

    def text(self) -> str:
        return re.sub(r"\n{3,}", "\n\n", " ".join(self.parts)).strip()


@dataclass(frozen=True)
class Tool:
    spec: dict[str, Any]
    call: Callable[[dict[str, Any]], Awaitable[str]]


def _bounded(value: Any, limit: int = _MAX_TOOL_TEXT) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit]


def _validate_web_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InternetToolError("Only http:// and https:// URLs can be fetched.")
    return url


def _validate_public_web_url(raw_url: str) -> str:
    url = _validate_web_url(raw_url)
    host = urlparse(url).hostname
    if not host:
        raise InternetToolError("The page URL needs a hostname.")
    try:
        addresses = {row[4][0] for row in socket.getaddrinfo(host, None)}
    except socket.gaierror as exc:
        raise InternetToolError("The page hostname could not be resolved.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise InternetToolError("Web page fetching cannot access private or local network addresses.")
    return url


async def _web_search(arguments: dict[str, Any]) -> str:
    query = str(arguments.get("query") or "").strip()
    if not query:
        raise InternetToolError("A search query is required.")
    max_results = min(8, max(1, int(arguments.get("max_results") or 5)))

    def search() -> list[dict[str, str]]:
        rows = DDGS(timeout=15).text(query, max_results=max_results)
        return [
            {
                "title": str(row.get("title") or "Untitled"),
                "url": str(row.get("href") or row.get("url") or ""),
                "snippet": str(row.get("body") or row.get("snippet") or ""),
            }
            for row in rows
        ]

    return _bounded({"query": query, "results": await asyncio.to_thread(search)})


async def _web_fetch(arguments: dict[str, Any]) -> str:
    url = _validate_public_web_url(str(arguments.get("url") or ""))

    def fetch() -> dict[str, str]:
        current_url = url
        response = None
        for _ in range(6):
            response = requests.get(
                current_url,
                headers={"User-Agent": _USER_AGENT, "Accept": "text/html,text/plain,application/json"},
                timeout=(8, 20),
                stream=True,
                allow_redirects=False,
            )
            if response.is_redirect or response.is_permanent_redirect:
                location = response.headers.get("location")
                response.close()
                if not location:
                    raise InternetToolError("The page returned an invalid redirect.")
                current_url = _validate_public_web_url(urljoin(current_url, location))
                continue
            break
        if response is None or response.is_redirect or response.is_permanent_redirect:
            if response is not None:
                response.close()
            raise InternetToolError("The page redirected too many times.")
        with response:
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_content(32_768):
                content.extend(chunk)
                if len(content) >= _MAX_FETCH_BYTES:
                    break
            final_url = _validate_public_web_url(response.url)
            raw = bytes(content).decode(response.encoding or "utf-8", "replace")
            content_type = response.headers.get("content-type", "").lower()
            if "html" in content_type:
                parser = _TextExtractor()
                parser.feed(raw)
                raw = parser.text()
            return {"url": final_url, "content": raw[:_MAX_TOOL_TEXT]}

    return _bounded(await asyncio.to_thread(fetch))


def _mcp_name(server_name: str, tool_name: str) -> str:
    safe_server = _SAFE_NAME_RE.sub("_", server_name.strip()).strip("_") or "server"
    safe_tool = _SAFE_NAME_RE.sub("_", tool_name.strip()).strip("_") or "tool"
    return f"mcp__{safe_server[:28]}__{safe_tool[:40]}"


async def _list_mcp_server_tools(server: dict[str, Any]) -> list[Tool]:
    name = str(server.get("name") or "MCP server").strip()
    url = _validate_web_url(str(server.get("url") or ""))
    async with streamable_http_client(url) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            response = await session.list_tools()

    tools: list[Tool] = []
    for remote_tool in response.tools:
        exposed_name = _mcp_name(name, remote_tool.name)

        async def call(arguments: dict[str, Any], *, remote_name: str = remote_tool.name) -> str:
            async with streamable_http_client(url) as (read_stream, write_stream, _):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.call_tool(remote_name, arguments)
            content = []
            for item in result.content:
                text = getattr(item, "text", None)
                content.append(text if isinstance(text, str) else item.model_dump(mode="json"))
            return _bounded({"server": name, "tool": remote_name, "content": content})

        tools.append(
            Tool(
                spec={
                    "type": "function",
                    "function": {
                        "name": exposed_name,
                        "description": f"{name}: {remote_tool.description or remote_tool.name}",
                        "parameters": remote_tool.inputSchema,
                    },
                },
                call=call,
            )
        )
    return tools


async def available_tools(
    mcp_servers: list[dict[str, Any]],
    *,
    allow_web_search: bool = True,
    allow_web_fetch: bool = True,
    allowed_mcp_urls: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Tool], list[str]]:
    tools: list[Tool] = []
    if allow_web_search:
        tools.append(Tool(
            spec={
                "type": "function",
                "function": {
                    "name": "web_search",
                    "description": "Search the public web for current information. Returns titles, URLs, and snippets.",
                    "parameters": {
                        "type": "object",
                        "required": ["query"],
                        "properties": {
                            "query": {"type": "string", "description": "The search query."},
                            "max_results": {"type": "integer", "minimum": 1, "maximum": 8},
                        },
                    },
                },
            },
            call=_web_search,
        ))
    if allow_web_fetch:
        tools.append(Tool(
            spec={
                "type": "function",
                "function": {
                    "name": "web_fetch",
                    "description": "Fetch and read a public HTTP or HTTPS page by URL.",
                    "parameters": {
                        "type": "object",
                        "required": ["url"],
                        "properties": {"url": {"type": "string", "description": "The page URL."}},
                    },
                },
            },
            call=_web_fetch,
        ))
    warnings: list[str] = []
    enabled_servers = [server for server in mcp_servers if server.get("enabled") is True]
    if allowed_mcp_urls is not None:
        from api.character_store import canonicalize_mcp_url

        filtered_servers = []
        for server in enabled_servers:
            try:
                canonical_url = canonicalize_mcp_url(server.get("url"))
            except ValueError:
                continue
            if canonical_url in allowed_mcp_urls:
                filtered_servers.append(server)
        enabled_servers = filtered_servers
    if enabled_servers:
        results = await asyncio.gather(
            *(asyncio.wait_for(_list_mcp_server_tools(server), timeout=12) for server in enabled_servers),
            return_exceptions=True,
        )
        for server, result in zip(enabled_servers, results, strict=True):
            if isinstance(result, BaseException):
                print(
                    "[api/internet-tools] MCP discovery failed for "
                    f"{server.get('name') or 'MCP server'}: {type(result).__name__}"
                )
                warnings.append(f"{server.get('name') or 'MCP server'} is unavailable.")
            else:
                tools.extend(result)
    registry = {str(tool.spec["function"]["name"]): tool for tool in tools}
    return [tool.spec for tool in tools], registry, warnings


async def execute_tool(registry: dict[str, Tool], name: str, arguments: dict[str, Any]) -> str:
    tool = registry.get(name)
    if tool is None:
        return _bounded({"error": f"Tool {name!r} is unavailable."})
    try:
        return await asyncio.wait_for(tool.call(arguments), timeout=45)
    except Exception as exc:
        print(f"[api/internet-tools] tool {name!r} failed: {type(exc).__name__}")
        return _bounded({"error": "The external tool is unavailable."})
