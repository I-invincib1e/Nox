"""Built-in safe Level 1 and Level 2 tools registered in the central ToolRegistry."""

from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from telebot.agent.permissions import (
    PermissionDeniedError,
    PermissionLevel,
    ToolRunContext,
    validate_workspace_path,
)
from telebot.agent.tool_registry import ToolExecutionError, ToolRegistry, ToolSpec
from telebot.memory.manager import MemoryManager


class _TextExtractor(HTMLParser):
    """Minimal stdlib HTML-to-text extractor skipping script and style elements."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif tag.lower() in {"p", "br", "div", "li", "h1", "h2", "h3", "tr"}:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self._chunks.append(text + " ")

    def text(self) -> str:
        raw = "".join(self._chunks)
        return re.sub(r"\n{3,}", "\n\n", raw).strip()


def _validate_public_http_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolExecutionError("URL must start with http:// or https://.")
    host = parsed.hostname.lower()
    if host in {"localhost"} or host.endswith((".local", ".internal")):
        raise PermissionDeniedError("Blocked request to local/internal host.")

    try:
        ip = ipaddress.ip_address(host)
        ips = [ip]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
            ips = [ipaddress.ip_address(info[4][0]) for info in infos]
        except OSError:
            ips = []

    for addr in ips:
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
        ):
            raise PermissionDeniedError(f"Blocked request to non-public address {addr}.")
    return parsed.geturl()


def _parse_ddg_results(html_text: str, limit: int = 5) -> list[tuple[str, str, str]]:
    results: list[tuple[str, str, str]] = []
    link_re = re.compile(
        r'<a[^>]*class="result__a"[^>]*href="(?P<url>[^"]+)"[^>]*>(?P<title>.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    snip_re = re.compile(
        r'<a[^>]*class="result__snippet"[^>]*>(?P<snip>.*?)</a>|'
        r'<div[^>]*class="result__snippet"[^>]*>(?P<snip2>.*?)</div>',
        re.IGNORECASE | re.DOTALL,
    )
    links = list(link_re.finditer(html_text))
    snips = list(snip_re.finditer(html_text))
    for idx, m in enumerate(links[:limit]):
        title = re.sub(r"<[^>]+>", "", m.group("title")).strip()
        url = m.group("url").strip()
        snippet = ""
        if idx < len(snips):
            raw_snip = snips[idx].group("snip") or snips[idx].group("snip2") or ""
            snippet = re.sub(r"<[^>]+>", "", raw_snip).strip()
        results.append((title, url, snippet))
    return results


def register_builtin_tools(
    registry: ToolRegistry,
    memory: MemoryManager,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> None:
    """Register Level 1 and Level 2 tools into the central ToolRegistry."""
    owns_http = http_client is None
    shared_http = http_client or httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers={"User-Agent": "TelebotAgent/0.1"},
    )
    # Attach reference for optional cleanup
    setattr(registry, "_http_client", shared_http if owns_http else None)

    async def tool_memory_search(args: dict[str, Any], ctx: ToolRunContext) -> str:
        query = args["query"]
        limit = min(10, max(1, int(args.get("limit", 5))))
        hits = await memory.search(
            query,
            chat_id=ctx.chat_id,
            include_personal=ctx.is_private_owner,
            limit=limit,
        )
        if not hits:
            return "No matching memories found."
        lines = []
        for item in hits:
            r = item.record
            lines.append(
                f"#{r.id} [{r.scope} | conf={r.confidence:.2f} | x{r.reinforce_count} | src={r.source_title or r.source_chat_id}] {r.content}"
            )
        return "\n".join(lines)

    async def tool_memory_save(args: dict[str, Any], ctx: ToolRunContext) -> str:
        requested_scope = str(args.get("scope", "global")).strip().lower()
        if requested_scope == "personal" and not ctx.is_private_owner:
            raise PermissionDeniedError("Personal memory can only be saved in private owner mode.")
        if requested_scope not in {"personal", "group", "global"}:
            raise ToolExecutionError("scope must be 'personal', 'group', or 'global'.")
        confidence = 0.85 if ctx.is_private_owner else 0.65
        res = await memory.save_with_lifecycle(
            scope=requested_scope,
            content=args["content"],
            topic=str(args.get("topic", "")),
            subject_key=str(args.get("subject_key", "")),
            memory_kind=str(args.get("memory_kind", "semantic")),
            decay_tier=str(args.get("decay_tier", "standard")),
            chat_id=ctx.chat_id if requested_scope == "group" else None,
            source_chat_id=ctx.chat_id,
            source_title=ctx.chat_title,
            confidence=confidence,
            provenance="agent_tool",
        )
        if res.record is None:
            return f"Ignored candidate memory ({res.reason})."
        rec = res.record
        if res.action == "reinforced":
            return f"Reinforced memory #{rec.id} in scope '{rec.scope}' (x{rec.reinforce_count}, conf={rec.confidence:.2f})."
        if res.action == "superseded":
            old_str = ", ".join(f"#{i}" for i in res.affected_ids)
            return f"Saved memory #{rec.id} in scope '{rec.scope}' (superseded {old_str})."
        return f"Saved memory #{rec.id} in scope '{rec.scope}'."

    async def tool_web_search(args: dict[str, Any], ctx: ToolRunContext) -> str:
        query = args["query"].strip()
        if not query:
            raise ToolExecutionError("Search query cannot be empty.")
        resp = await shared_http.get(
            "https://html.duckduckgo.com/html/",
            params={"q": query},
        )
        resp.raise_for_status()
        items = _parse_ddg_results(resp.text, limit=5)
        if not items:
            return f"No web results found for {query!r}."
        return "\n".join(
            f"- {title} ({url})\n  {snippet}" if snippet else f"- {title} ({url})"
            for title, url, snippet in items
        )

    async def tool_webpage_reader(args: dict[str, Any], ctx: ToolRunContext) -> str:
        safe_url = _validate_public_http_url(args["url"])
        resp = await shared_http.get(safe_url)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "").lower()
        if "html" in content_type:
            parser = _TextExtractor()
            parser.feed(resp.text)
            return parser.text() or "Page contained no readable text."
        if "text" in content_type or "json" in content_type:
            return resp.text
        raise ToolExecutionError(f"Unsupported webpage content-type: {content_type!r}")

    async def tool_workspace_file_reader(args: dict[str, Any], ctx: ToolRunContext) -> str:
        target = validate_workspace_path(args["path"], ctx.workspace_root)
        if not target.is_file():
            raise ToolExecutionError(f"File not found: {args['path']!r}")
        if target.stat().st_size > 256_000:
            raise ToolExecutionError("File exceeds 256 KB read limit.")
        return target.read_text(encoding="utf-8", errors="replace")

    async def tool_note_writer(args: dict[str, Any], ctx: ToolRunContext) -> str:
        filename = Path(args["filename"]).name
        if not filename.endswith(".md"):
            filename += ".md"
        notes_root = (ctx.workspace_root / "data" / "notes").resolve()
        notes_root.mkdir(parents=True, exist_ok=True)
        target = (notes_root / filename).resolve()
        if not target.is_relative_to(notes_root):
            raise PermissionDeniedError("Invalid note path.")
        mode = "a" if args.get("append", False) else "w"
        with target.open(mode, encoding="utf-8") as fh:
            if mode == "a" and target.exists() and target.stat().st_size > 0:
                fh.write("\n")
            fh.write(args["content"])
        return f"Wrote note to {target.relative_to(ctx.workspace_root.resolve())}."

    registry.register(
        ToolSpec(
            name="memory_search",
            description="Search long-term memories allowed in the current context.",
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query"],
            },
            permission_level=PermissionLevel.AUTOMATIC,
            timeout_seconds=5.0,
            max_output_chars=3000,
            handler=tool_memory_search,
        )
    )
    registry.register(
        ToolSpec(
            name="memory_save",
            description="Save or update a durable fact, preference, or decision in scoped memory (deduplicates and supersedes conflicts).",
            input_schema={
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "scope": {"type": "string"},
                    "topic": {"type": "string"},
                    "subject_key": {"type": "string"},
                    "memory_kind": {"type": "string"},
                    "decay_tier": {"type": "string"},
                },
                "required": ["content"],
            },
            permission_level=PermissionLevel.RESTRICTED,
            timeout_seconds=5.0,
            max_output_chars=500,
            handler=tool_memory_save,
        )
    )
    registry.register(
        ToolSpec(
            name="web_search",
            description="Search the public web for up-to-date facts and references.",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            permission_level=PermissionLevel.AUTOMATIC,
            timeout_seconds=12.0,
            max_output_chars=3500,
            handler=tool_web_search,
        )
    )
    registry.register(
        ToolSpec(
            name="webpage_reader",
            description="Fetch and extract readable text from a public HTTP/HTTPS URL.",
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
            permission_level=PermissionLevel.AUTOMATIC,
            timeout_seconds=12.0,
            max_output_chars=4000,
            handler=tool_webpage_reader,
        )
    )
    registry.register(
        ToolSpec(
            name="workspace_file_reader",
            description="Read a safe text or code file inside the permitted workspace.",
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            permission_level=PermissionLevel.AUTOMATIC,
            timeout_seconds=5.0,
            max_output_chars=4000,
            handler=tool_workspace_file_reader,
        )
    )
    registry.register(
        ToolSpec(
            name="note_writer",
            description="Create or append a markdown note under data/notes/.",
            input_schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "required": ["filename", "content"],
            },
            permission_level=PermissionLevel.RESTRICTED,
            timeout_seconds=5.0,
            max_output_chars=500,
            handler=tool_note_writer,
        )
    )

