# -*- coding: utf-8 -*-
"""How each alert type is presented: name, category and plain explanation.

Kept apart from the rules so wording can change without touching detection, and
so alerts stored before a type was described still read well.
"""
from dataclasses import dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class AlertInfo:
    title: str
    category: str  # threat, connectivity, host or monitoring
    explanation: str = ""
    common_causes: Tuple[str, ...] = ()


CATEGORIES = ("threat", "connectivity", "host", "monitoring")

_CATALOG: Dict[str, AlertInfo] = {
    # ── possible threats ─────────────────────────────────────────────────────
    "PORT_SCAN_OUTBOUND": AlertInfo(
        "Possible outbound port scan", "threat",
        "A program on this PC tried many ports on one host, which is how scanners look for open services.",
        ("A network scanner you are running", "Some games, remote-desktop and file-sharing tools"),
    ),
    "PORT_SCAN_INBOUND": AlertInfo(
        "Possible inbound port scan", "threat",
        "Another host tried many ports on this PC, which is how scanners look for open services.",
        ("A vulnerability scanner or monitoring tool on your network", "Router features that check devices"),
    ),
    "HOST_SWEEP": AlertInfo(
        "Possible network sweep", "threat",
        "A program on this PC tried the same port on many hosts. Self-spreading malware does this, and so do inventory tools.",
        ("Network inventory or printer discovery", "File-sharing programs that use one fixed port"),
    ),
    "CONNECTION_BURST": AlertInfo(
        "Unusual number of new connections", "threat",
        "This PC opened far more connections than usual for it.",
        ("Opening many browser tabs", "Software updates or cloud sync", "Developer tools and load tests"),
    ),
    "FAILED_CONNECTIONS": AlertInfo(
        "Repeated connection failures", "threat",
        "Many connection attempts from this PC were refused or never answered.",
        ("A service that is down or was moved", "A VPN or firewall blocking a program", "Being offline"),
    ),
    "UPLOAD_SURGE": AlertInfo(
        "Unusual outbound traffic", "threat",
        "This PC sent much more data than usual for a full minute.",
        ("Backups and cloud sync", "Video calls or live streaming", "Uploading large files"),
    ),
    "DOWNLOAD_SURGE": AlertInfo(
        "Unusual inbound traffic", "threat",
        "This PC received much more data than usual for a full minute.",
        ("Software or game downloads", "Streaming video"),
    ),
    "ICMP_SURGE": AlertInfo(
        "Unusual ping traffic", "threat",
        "Ping (ICMP) packets stayed far above their usual rate.",
        ("Network diagnostics such as continuous ping", "Device discovery tools"),
    ),
    "DNS_SURGE": AlertInfo(
        "Unusual DNS traffic", "threat",
        "Name lookups (DNS) stayed far above their usual rate. Some malware hides data in DNS.",
        ("A browser restoring many tabs", "Ad blockers refreshing lists", "Running your own DNS server"),
    ),
    "SYN_FLOOD": AlertInfo(
        "Possible SYN flood", "threat",
        "Connection requests reached this PC much faster than normal clients send them, which can be an attempt to overload it.",
        ("Load testing", "A very busy server running on this PC", "A fast port scan"),
    ),
    # ── connectivity ─────────────────────────────────────────────────────────
    "TARGET_UNREACHABLE": AlertInfo(
        "Target unreachable", "connectivity",
        "The probe target stopped answering for several probes in a row.",
        ("The internet connection is down", "The target or a firewall blocks ping"),
    ),
    "PACKET_LOSS_HIGH": AlertInfo(
        "Packet loss", "connectivity",
        "Part of the pings to the probe target were lost over several probes.",
        ("Weak Wi-Fi", "A congested connection", "A provider problem"),
    ),
    "LATENCY_HIGH": AlertInfo(
        "High latency", "connectivity",
        "Replies from the probe target take longer than the limit.",
        ("A congested connection", "Weak Wi-Fi", "A VPN"),
    ),
    # ── host ─────────────────────────────────────────────────────────────────
    "CPU_HIGH": AlertInfo("High CPU use", "host"),
    "MEMORY_HIGH": AlertInfo("High memory use", "host"),
    "DISK_HIGH": AlertInfo("Disk nearly full", "host"),
    # ── the monitor itself ───────────────────────────────────────────────────
    "LATENCY_STALE": AlertInfo("Probe data out of date", "monitoring"),
    "SYSTEM_COLLECTOR_DEGRADED": AlertInfo("System monitoring degraded", "monitoring"),
    "NETWORK_COLLECTOR_DEGRADED": AlertInfo("Network monitoring degraded", "monitoring"),
}


def describe(alert_type: str) -> AlertInfo:
    """Presentation for a type, with a readable fallback for unknown ones."""
    info = _CATALOG.get(alert_type)
    if info is not None:
        return info
    return AlertInfo(alert_type.replace("_", " ").capitalize(), "monitoring")


def types_in(category: str) -> List[str]:
    return [alert_type for alert_type, info in _CATALOG.items() if info.category == category]
