# -*- coding: utf-8 -*-
"""A short, bounded memory of TCP connection attempts seen in packet headers.

Holds addresses and ports for about a minute, in memory only. Nothing here is
written to disk; a rule that fires copies a few values into its alert.
"""
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

import psutil

BUCKET_SECONDS = 10
WINDOW_SECONDS = 60

# A scan or flood can name any number of addresses, so every collection is capped.
# The caps are far above any alert limit.
_MAX_SOURCES = 2_000
_MAX_PORTS_PER_SOURCE = 256
_MAX_ATTEMPTS = 20_000

# (local port, remote address, remote port)
Attempt = Tuple[int, str, int]


@dataclass(frozen=True)
class TcpEvent:
    """A SYN, or the reset that refuses one."""

    kind: str  # SYN or REFUSED
    src: str
    dst: str
    src_port: int
    dst_port: int


@dataclass
class _Bucket:
    syn_in: int = 0
    ports_by_source: Dict[str, Set[int]] = field(default_factory=dict)
    attempts_out: Set[Attempt] = field(default_factory=set)
    refused: Set[Attempt] = field(default_factory=set)


@dataclass
class TcpSnapshot:
    """The last minute, merged."""

    ports_by_source: Dict[str, Set[int]] = field(default_factory=dict)
    attempts_out: Set[Attempt] = field(default_factory=set)
    refused: Set[Attempt] = field(default_factory=set)
    # Inbound attempts per second and distinct sources in the last full bucket.
    syn_in_per_second: float = 0.0
    syn_in_sources: int = 0
    sources_capped: bool = False


class _LocalAddresses:
    """This machine's addresses, refreshed now and then."""

    def __init__(self, ttl: float = 30.0) -> None:
        self._ttl = ttl
        self._expires = 0.0
        self._addresses: Set[str] = set()

    def __call__(self) -> Set[str]:
        now = time.monotonic()
        if now >= self._expires:
            self._expires = now + self._ttl
            try:
                self._addresses = {
                    entry.address.split("%")[0]
                    for entries in psutil.net_if_addrs().values()
                    for entry in entries
                }
            except Exception:
                pass  # keep the previous set
        return self._addresses


class TcpActivity:
    """Fed by the capture thread, read by the detection loop."""

    def __init__(self, local_addresses: Optional[Callable[[], Set[str]]] = None) -> None:
        self._local_addresses = local_addresses or _LocalAddresses()
        self._lock = threading.Lock()
        self._buckets: Dict[int, _Bucket] = {}

    def record(self, event: TcpEvent, now: Optional[float] = None) -> None:
        local = self._local_addresses()
        outbound = event.src in local
        inbound = event.dst in local
        # Skips traffic to ourselves, and other machines' traffic in promiscuous mode.
        if outbound == inbound:
            return

        index = int((now if now is not None else time.time()) // BUCKET_SECONDS)
        with self._lock:
            bucket = self._buckets.get(index)
            if bucket is None:
                bucket = self._buckets[index] = _Bucket()
                oldest = index - WINDOW_SECONDS // BUCKET_SECONDS
                for stale in [i for i in self._buckets if i < oldest or i > index]:
                    del self._buckets[stale]

            if event.kind == "REFUSED":
                # Only replies to our own attempts. Refusals this PC sends out are
                # its answer to someone else's, already counted as inbound.
                if inbound and len(bucket.refused) < _MAX_ATTEMPTS:
                    bucket.refused.add((event.dst_port, event.src, event.src_port))
            elif outbound:
                if len(bucket.attempts_out) < _MAX_ATTEMPTS:
                    bucket.attempts_out.add((event.src_port, event.dst, event.dst_port))
            else:
                bucket.syn_in += 1
                ports = bucket.ports_by_source.get(event.src)
                if ports is None:
                    if len(bucket.ports_by_source) >= _MAX_SOURCES:
                        return
                    ports = bucket.ports_by_source[event.src] = set()
                if len(ports) < _MAX_PORTS_PER_SOURCE:
                    ports.add(event.dst_port)

    def snapshot(self, now: float) -> TcpSnapshot:
        current = int(now // BUCKET_SECONDS)
        oldest = current - WINDOW_SECONDS // BUCKET_SECONDS + 1
        merged = TcpSnapshot()
        with self._lock:
            for index, bucket in self._buckets.items():
                if not oldest <= index <= current:
                    continue
                merged.attempts_out |= bucket.attempts_out
                merged.refused |= bucket.refused
                for source, ports in bucket.ports_by_source.items():
                    merged.ports_by_source.setdefault(source, set()).update(ports)
            full = self._buckets.get(current - 1)
            if full is not None:
                merged.syn_in_per_second = full.syn_in / BUCKET_SECONDS
                merged.syn_in_sources = len(full.ports_by_source)
                merged.sources_capped = merged.syn_in_sources >= _MAX_SOURCES
        return merged


def top_values(values: List, limit: int = 10) -> str:
    """A short readable list: the first few, then how many more there are."""
    shown = ", ".join(str(v) for v in values[:limit])
    extra = len(values) - limit
    return f"{shown} and {extra} more" if extra > 0 else shown
