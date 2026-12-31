"""SSRF-resistant page fetching: public hosts only, pinned DNS, checked redirects, capped size."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import HTTPException, status

MAX_REDIRECTS = 3
MAX_BYTES = 1_000_000
ALLOWED_PORTS = {80, 443}


@dataclass(frozen=True)
class FetchedPage:
    url: str
    text: str
    content_type: str


def _reject(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour
        if embedded is not None:
            return _is_public(embedded)
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def resolve_public_url(raw_url: str) -> tuple[str, str]:
    """Return (url, ip) if every address behind the host is public; otherwise raise HTTP 400."""
    url = raw_url.strip()
    try:
        parsed = urlparse(url)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise _reject("Provide a valid http:// or https:// URL.") from exc
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host:
        raise _reject("Provide a valid http:// or https:// URL.")
    if parsed.username or parsed.password:
        raise _reject("URLs containing credentials are blocked.")
    if port not in ALLOWED_PORTS:
        raise _reject("Only ports 80 and 443 are allowed.")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        ips = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
    except (OSError, UnicodeError, ValueError) as exc:
        raise _reject("That host could not be resolved.") from exc
    if not ips or not all(_is_public(ip) for ip in ips):
        raise _reject("Private or internal addresses are blocked.")
    return url, str(ips[0])


async def fetch_public_page(url: str, user_agent: str, timeout_sec: float = 12.0) -> FetchedPage:
    """Fetch a page, connecting to the exact IP that was validated so DNS cannot change underneath."""
    current = url
    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            current, ip = await asyncio.to_thread(resolve_public_url, current)
            original = httpx.URL(current)
            async with client.stream(
                "GET",
                original.copy_with(host=ip),
                headers={"User-Agent": user_agent, "Host": original.netloc.decode("ascii")},
                extensions={"sni_hostname": original.raw_host.decode("ascii")},
            ) as resp:
                if resp.is_redirect and "location" in resp.headers:
                    current = urljoin(current, resp.headers["location"])
                    continue
                resp.raise_for_status()
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) >= MAX_BYTES:
                        break
                try:
                    text = bytes(body[:MAX_BYTES]).decode(resp.encoding or "utf-8", errors="replace")
                except LookupError:
                    text = bytes(body[:MAX_BYTES]).decode("utf-8", errors="replace")
                return FetchedPage(current, text, resp.headers.get("content-type", ""))
    raise _reject("Too many redirects while fetching URL.")
