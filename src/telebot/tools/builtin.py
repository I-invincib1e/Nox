"""Built-in safe Level 1 and Level 2 tools registered in the central ToolRegistry."""

from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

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


_MAX_HTTP_REDIRECTS = 5
_MAX_HTTP_RESPONSE_BYTES = 512_000
_MAX_MEMORY_CONTENT_CHARS = 1000
_MAX_MEMORY_TOPIC_CHARS = 120
_MAX_MEMORY_SAVES_PER_TURN = 3
_MAX_NOTE_WRITE_CHARS = 16_000
_MAX_NOTE_FILE_BYTES = 256_000
_MAX_NOTE_WRITES_PER_TURN = 3
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _assert_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        _assert_public_ip(ip.ipv4_mapped)
        return
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        raise PermissionDeniedError(f"Blocked request to non-public address {ip}.")


def _resolve_public_ips(host: str, port: int) -> list[str]:
    cleaned = host.strip().lower().rstrip(".")
    if (
        not cleaned
        or cleaned == "localhost"
        or cleaned.endswith((".localhost", ".local", ".internal", ".arpa"))
    ):
        raise PermissionDeniedError("Blocked request to local/internal host.")

    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        try:
            infos = socket.getaddrinfo(cleaned, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise PermissionDeniedError(f"DNS resolution failed for host {cleaned!r}.") from exc
        if not infos:
            raise PermissionDeniedError(f"No IP addresses resolved for host {cleaned!r}.")
        resolved: list[str] = []
        for info in infos:
            raw_addr = str(info[4][0]).split("%", 1)[0]
            addr = ipaddress.ip_address(raw_addr)
            _assert_public_ip(addr)
            if str(addr) not in resolved:
                resolved.append(str(addr))
        # Prefer IPv4 first when dual-stack resolves for broadest network compatibility
        v4 = [a for a in resolved if ":" not in a]
        v6 = [a for a in resolved if ":" in a]
        return v4 + v6

    _assert_public_ip(ip)
    return [str(ip)]


def _parse_and_pin_public_url(raw_url: str) -> tuple[str, str, dict[str, str], dict[str, Any]]:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ToolExecutionError("URL must start with http:// or https://.")
    if parsed.username or parsed.password:
        raise PermissionDeniedError("Embedded URL credentials are not permitted.")
    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ToolExecutionError(f"Invalid port in URL: {exc}") from exc

    default_port = 443 if parsed.scheme == "https" else 80
    effective_port = explicit_port or default_port
    host = parsed.hostname
    ips = _resolve_public_ips(host, effective_port)
    pinned_ip = ips[0]

    ip_netloc = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    host_header = f"[{host}]" if ":" in host else host
    if explicit_port is not None:
        ip_netloc = f"{ip_netloc}:{explicit_port}"
        host_header = f"{host_header}:{explicit_port}"

    pinned_url = urlunparse(
        (
            parsed.scheme,
            ip_netloc,
            parsed.path or "/",
            parsed.params,
            parsed.query,
            "",
        )
    )
    headers = {"Host": host_header}
    extensions: dict[str, Any] = {}
    if parsed.scheme == "https":
        try:
            ipaddress.ip_address(host.strip().rstrip("."))
        except ValueError:
            extensions["sni_hostname"] = host
    return parsed.geturl(), pinned_url, headers, extensions


def _validate_public_http_url(raw_url: str) -> str:
    """Validate URL scheme/host and fail closed on DNS failures or non-public IPs."""
    normalized, _, _, _ = _parse_and_pin_public_url(raw_url)
    return normalized


async def _fetch_public_url(
    client: httpx.AsyncClient,
    raw_url: str,
    *,
    params: dict[str, str] | None = None,
    max_redirects: int = _MAX_HTTP_REDIRECTS,
) -> httpx.Response:
    """Fetch a public HTTP(S) URL with per-hop SSRF validation, IP pinning, and no auto-redirects."""
    current_url = raw_url.strip()
    if params:
        current_url = str(httpx.URL(current_url).copy_merge_params(params))

    for _hop in range(max_redirects + 1):
        origin_url, pinned_url, req_headers, req_ext = _parse_and_pin_public_url(current_url)
        try:
            resp = await client.get(
                pinned_url,
                headers=req_headers,
                extensions=req_ext,
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise ToolExecutionError(f"HTTP fetch failed: {exc}") from exc

        if resp.status_code in _REDIRECT_STATUSES:
            location = (resp.headers.get("location") or "").strip()
            if not location:
                raise ToolExecutionError("HTTP redirect response missing Location header.")
            current_url = urljoin(origin_url, location)
            continue

        if len(resp.content) > _MAX_HTTP_RESPONSE_BYTES:
            raise ToolExecutionError(
                f"Remote response exceeds {_MAX_HTTP_RESPONSE_BYTES} byte limit."
            )
        try:
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise ToolExecutionError(
                f"HTTP request failed with status {exc.response.status_code}."
            ) from exc
        return resp

    raise PermissionDeniedError(f"Exceeded max redirect hops ({max_redirects}).")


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
        follow_redirects=False,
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
        if (
            ctx.untrusted_sources & {"webpage_reader", "web_search"}
            and "memory_save" not in ctx.approved_tools
        ):
            raise PermissionDeniedError(
                "Blocked memory_save in the same turn after reading untrusted web content."
            )
        write_count = ctx.write_counts.get("memory_save", 0)
        if write_count >= _MAX_MEMORY_SAVES_PER_TURN:
            raise ToolExecutionError(
                f"Per-turn memory_save limit ({_MAX_MEMORY_SAVES_PER_TURN}) reached."
            )

        default_scope = "personal" if ctx.is_private_owner else "group"
        raw_scope = str(args.get("scope") or "").strip().lower()
        requested_scope = raw_scope or default_scope
        if requested_scope == "personal" and not ctx.is_private_owner:
            raise PermissionDeniedError("Personal memory can only be saved in private owner mode.")
        if requested_scope not in {"personal", "group", "global"}:
            raise ToolExecutionError("scope must be 'personal', 'group', or 'global'.")
        if requested_scope == "global" and (
            args.get("confirm_global") is not True
            or (ctx.untrusted_sources and "memory_save" not in ctx.approved_tools)
        ):
            raise PermissionDeniedError(
                "Writing to 'global' memory requires explicit confirmation (confirm_global=true) "
                "so personal facts cannot leak to groups; default to scope='personal'."
            )

        cleaned_content = args["content"].strip()
        if not cleaned_content:
            raise ToolExecutionError("Memory content cannot be empty.")
        if len(cleaned_content) > _MAX_MEMORY_CONTENT_CHARS:
            raise ToolExecutionError(
                f"Memory content exceeds {_MAX_MEMORY_CONTENT_CHARS} character limit."
            )
        cleaned_topic = str(args.get("topic", "")).strip()
        if len(cleaned_topic) > _MAX_MEMORY_TOPIC_CHARS:
            raise ToolExecutionError(
                f"Memory topic exceeds {_MAX_MEMORY_TOPIC_CHARS} character limit."
            )

        confidence = 0.85 if ctx.is_private_owner else 0.65
        res = await memory.save_with_lifecycle(
            scope=requested_scope,
            content=cleaned_content,
            topic=cleaned_topic,
            subject_key=str(args.get("subject_key", "")),
            memory_kind=str(args.get("memory_kind", "semantic")),
            decay_tier=str(args.get("decay_tier", "standard")),
            chat_id=ctx.chat_id if requested_scope == "group" else None,
            source_chat_id=ctx.chat_id,
            source_title=ctx.chat_title,
            confidence=confidence,
            provenance="agent_tool",
        )
        ctx.write_counts["memory_save"] = write_count + 1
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
        resp = await _fetch_public_url(
            shared_http,
            "https://html.duckduckgo.com/html/",
            params={"q": query},
        )
        items = _parse_ddg_results(resp.text, limit=5)
        if not items:
            return f"No web results found for {query!r}."
        return "\n".join(
            f"- {title} ({url})\n  {snippet}" if snippet else f"- {title} ({url})"
            for title, url, snippet in items
        )

    async def tool_webpage_reader(args: dict[str, Any], ctx: ToolRunContext) -> str:
        resp = await _fetch_public_url(shared_http, args["url"])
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
        if (
            ctx.untrusted_sources & {"webpage_reader", "web_search"}
            and "note_writer" not in ctx.approved_tools
        ):
            raise PermissionDeniedError(
                "Blocked note_writer in the same turn after reading untrusted web content."
            )
        write_count = ctx.write_counts.get("note_writer", 0)
        if write_count >= _MAX_NOTE_WRITES_PER_TURN:
            raise ToolExecutionError(
                f"Per-turn note_writer limit ({_MAX_NOTE_WRITES_PER_TURN}) reached."
            )

        raw_name = Path(args["filename"]).name.strip()
        if not raw_name or raw_name in {".", ".."}:
            raise ToolExecutionError("Invalid note filename.")
        filename = raw_name if raw_name.endswith(".md") else f"{raw_name}.md"
        notes_root = (ctx.workspace_root / "data" / "notes").resolve()
        notes_root.mkdir(parents=True, exist_ok=True)
        target = (notes_root / filename).resolve()
        if not target.is_relative_to(notes_root):
            raise PermissionDeniedError("Invalid note path.")

        content = args["content"]
        if len(content) > _MAX_NOTE_WRITE_CHARS:
            raise ToolExecutionError(
                f"Note content exceeds {_MAX_NOTE_WRITE_CHARS} character limit per write."
            )
        mode = "a" if args.get("append", False) else "w"
        needs_sep = mode == "a" and target.exists() and target.stat().st_size > 0
        existing_bytes = target.stat().st_size if needs_sep else 0
        added_bytes = len(content.encode("utf-8")) + (1 if needs_sep else 0)
        if existing_bytes + added_bytes > _MAX_NOTE_FILE_BYTES:
            raise ToolExecutionError(
                f"Note file would exceed {_MAX_NOTE_FILE_BYTES} byte cap."
            )

        with target.open(mode, encoding="utf-8") as fh:
            if needs_sep:
                fh.write("\n")
            fh.write(content)
        ctx.write_counts["note_writer"] = write_count + 1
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
            description=(
                "Save or update a durable fact in scoped memory (deduplicates and supersedes conflicts). "
                "Defaults to 'personal' in private mode or 'group' in groups; 'global' requires confirm_global=true."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "scope": {"type": "string"},
                    "topic": {"type": "string"},
                    "subject_key": {"type": "string"},
                    "memory_kind": {"type": "string"},
                    "decay_tier": {"type": "string"},
                    "confirm_global": {"type": "boolean"},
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

