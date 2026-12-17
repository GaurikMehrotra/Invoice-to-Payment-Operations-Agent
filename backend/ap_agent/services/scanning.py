"""Malware-scanning integration point. States: pending | clean | infected | unavailable | error.

A document is reported `clean` only when a scanner actually ran and said so. With no scanner configured the status is
`unavailable`, and AP_SCAN_UNAVAILABLE_POLICY decides: `block` (default for production; enforced) or `allow_dev`
(development-only bypass, visibly flagged on the invoice).
"""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from typing import Protocol

from ..config import get_settings


@dataclass
class ScanOutcome:
    status: str  # clean | infected | unavailable | error
    engine: str
    detail: str


class DocumentScanner(Protocol):
    name: str

    async def scan(self, data: bytes) -> ScanOutcome: ...


class ClamAVScanner:
    """clamd INSTREAM protocol over TCP (compatible with ClamAV and clamd-protocol scanners)."""

    name = "clamav"

    def __init__(self, host: str, port: int, timeout: float = 30.0, chunk: int = 64 * 1024):
        self.host, self.port, self.timeout, self.chunk = host, port, timeout, chunk

    async def scan(self, data: bytes) -> ScanOutcome:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), timeout=5)
        except (OSError, TimeoutError) as e:
            return ScanOutcome("unavailable", self.name, f"clamd not reachable: {type(e).__name__}")
        try:
            writer.write(b"zINSTREAM\0")
            for i in range(0, len(data), self.chunk):
                part = data[i:i + self.chunk]
                writer.write(struct.pack("!L", len(part)) + part)
            writer.write(struct.pack("!L", 0))
            await writer.drain()
            reply = (await asyncio.wait_for(reader.read(4096), timeout=self.timeout)).decode(errors="replace").strip("\0\n ")
        except (OSError, TimeoutError) as e:
            return ScanOutcome("error", self.name, f"scan failed: {type(e).__name__}")
        finally:
            writer.close()
        if reply.endswith("OK"):
            return ScanOutcome("clean", self.name, reply)
        if reply.endswith("FOUND"):
            return ScanOutcome("infected", self.name, reply)
        return ScanOutcome("error", self.name, reply[:300])


class UnavailableScanner:
    name = "none"

    async def scan(self, data: bytes) -> ScanOutcome:
        return ScanOutcome("unavailable", self.name, "no malware scanner configured (AP_SCANNER=none)")


def get_scanner() -> DocumentScanner:
    s = get_settings()
    if s.scanner == "clamav":
        return ClamAVScanner(s.clamav_host, s.clamav_port)
    return UnavailableScanner()


def may_proceed(status: str) -> tuple[bool, str]:
    """Processing policy for a scan status. Returns (allowed, reason)."""
    s = get_settings()
    if status == "clean":
        return True, "scanner reported clean"
    if status == "infected":
        return False, "scanner reported infected"
    if s.scan_unavailable_policy == "allow_dev" and s.scan_bypass_allowed:
        return True, f"DEVELOPMENT BYPASS: scan {status}; document was NOT malware-scanned"
    return False, f"scan {status}; policy blocks processing until a scan succeeds"
