from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

# vendor identified by a namespace prefix among the device's NETCONF capabilities.
_VENDOR_NAMESPACE_PREFIXES = {
    "http://cisco.com/": "Cisco",
    "http://yang.juniper.net/": "Juniper",
    "http://www.arista.com/yang/": "Arista",
}

# vendor keyword that may appear in a pre-auth SSH banner (weakest signal, vendor-only).
_BANNER_VENDOR_KEYWORDS = {
    "cisco": "Cisco",
    "juniper": "Juniper",
    "arista": "Arista",
}

# detected vendor -> logical driver key (matches SSHDriver's netmiko device_type).
VENDOR_DRIVER_MAP = {
    "Cisco": "cisco_ios",
}

_SHOW_VERSION_OS_RE = re.compile(r"Version ([\d.]+)")
_SHOW_VERSION_MODEL_RE = re.compile(r"^cisco (\S+) \(", re.MULTILINE)
_SHOW_VERSION_VENDOR_RE = re.compile(r"\bcisco\b", re.IGNORECASE)


@dataclass
class DetectionResult:
    vendor: Optional[str]
    model: Optional[str]
    os_version: Optional[str]
    driver: Optional[str]
    manual_selection_required: bool
    reason: Optional[str] = None


def _vendor_from_capabilities(capabilities: list[str]) -> Optional[str]:
    for capability in capabilities:
        for prefix, vendor in _VENDOR_NAMESPACE_PREFIXES.items():
            if capability.startswith(prefix):
                return vendor
    return None


def _vendor_from_banner(banner: str) -> Optional[str]:
    lowered = banner.lower()
    for keyword, vendor in _BANNER_VENDOR_KEYWORDS.items():
        if keyword in lowered:
            return vendor
    return None


def _parse_show_version(output: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Return (vendor, model, os_version) parsed from 'show version' output."""
    vendor = "Cisco" if _SHOW_VERSION_VENDOR_RE.search(output) else None
    model_match = _SHOW_VERSION_MODEL_RE.search(output)
    model = model_match.group(1) if model_match else None
    os_match = _SHOW_VERSION_OS_RE.search(output)
    os_version = os_match.group(1) if os_match else None
    return vendor, model, os_version


def detect_device(
    ssh_banner: Optional[str] = None,
    show_version_output: Optional[str] = None,
    netconf_capabilities: Optional[list[str]] = None,
) -> DetectionResult:
    """Identify vendor/model/os_version from whatever device responses are available.

    Combines up to three signals -- NETCONF capabilities, 'show version' output, and an
    SSH pre-auth banner -- any of which may be missing or unrecognized. When detection
    can't confidently determine both vendor and model, manual_selection_required is set
    instead of raising an error.
    """
    vendor: Optional[str] = None
    model: Optional[str] = None
    os_version: Optional[str] = None

    if netconf_capabilities:
        vendor = _vendor_from_capabilities(netconf_capabilities)

    if show_version_output:
        sv_vendor, model, os_version = _parse_show_version(show_version_output)
        vendor = vendor or sv_vendor

    if vendor is None and ssh_banner:
        vendor = _vendor_from_banner(ssh_banner)

    driver = VENDOR_DRIVER_MAP.get(vendor) if vendor else None

    missing = [name for name, value in (("vendor", vendor), ("model", model)) if value is None]
    if missing:
        return DetectionResult(
            vendor=vendor,
            model=model,
            os_version=os_version,
            driver=driver,
            manual_selection_required=True,
            reason=f"Nije moguće utvrditi: {', '.join(missing)} -- potreban ručni izbor",
        )

    return DetectionResult(
        vendor=vendor,
        model=model,
        os_version=os_version,
        driver=driver,
        manual_selection_required=False,
    )
