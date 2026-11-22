from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from ncclient.operations.errors import MissingCapabilityError, OperationError

from drivers.netconf import NetconfDriver

YANG_MODELS_DIR = Path(__file__).resolve().parent.parent / "yang_models"

# When no specific module is requested, prefer standard models over vendor-native ones.
PREFERRED_PREFIXES = ("ietf-", "openconfig-")

# Local fallback copies from https://github.com/YangModels/yang, keyed by (vendor, model).
LOCAL_CATALOG: dict[tuple[str, str], dict[str, Path]] = {
    ("Cisco", "CSR1000V"): {
        "ietf-interfaces": YANG_MODELS_DIR / "ietf" / "ietf-interfaces.yang",
        "ietf-ip": YANG_MODELS_DIR / "ietf" / "ietf-ip.yang",
    },
}

_MODULE_NAME_RE = re.compile(r"module=([^&]+)")


class YangModelNotFoundError(Exception):
    """Raised when no YANG model could be retrieved from the device or found locally."""


def extract_module_name(capability: str) -> Optional[str]:
    """Pull the module name out of a NETCONF capability URI (the ?module=... part)."""
    match = _MODULE_NAME_RE.search(capability)
    return match.group(1) if match else None


def select_preferred_module(available_modules: list[str]) -> str:
    """Pick a standard module (ietf-*, then openconfig-*) if present, else the first one."""
    if not available_modules:
        raise YangModelNotFoundError("Nema dostupnih YANG modula za izbor")
    for prefix in PREFERRED_PREFIXES:
        for name in available_modules:
            if name.startswith(prefix):
                return name
    return available_modules[0]


def list_vendors() -> list[str]:
    """Vendors with at least one locally bundled YANG model (FE03 manual-selection dialog)."""
    return sorted({vendor for vendor, _ in LOCAL_CATALOG})


def list_models(vendor: str) -> list[str]:
    """Models with a local YANG catalog entry for the given vendor, for the model dropdown."""
    return sorted(model for catalog_vendor, model in LOCAL_CATALOG if catalog_vendor == vendor)


def get_model_path(vendor: str, model: str, module_name: str) -> Path:
    """Return the local file path for a bundled YANG model, if one exists."""
    try:
        return LOCAL_CATALOG[(vendor, model)][module_name]
    except KeyError as exc:
        raise YangModelNotFoundError(
            f"Nema lokalne kopije modela '{module_name}' za {vendor}/{model}"
        ) from exc


def get_model(
    vendor: str,
    model: str,
    module_name: Optional[str] = None,
    netconf_driver: Optional[NetconfDriver] = None,
) -> str:
    """Return YANG model content for the given vendor/model.

    Automatic path (device recognized and connected): pull the schema live from
    the device via NETCONF get-schema. Manual path (vendor/model picked by hand,
    or get-schema unsupported/failed): fall back to the local YangModels catalog.
    """
    if netconf_driver is not None and netconf_driver._session is not None:
        schema_module = module_name or select_preferred_module(
            [
                name
                for name in (
                    extract_module_name(cap) for cap in netconf_driver.get_capabilities()
                )
                if name
            ]
        )
        try:
            return netconf_driver._session.get_schema(schema_module).data
        except (MissingCapabilityError, OperationError):
            pass  # get-schema not supported/failed -- fall back to local catalog

    catalog_entry = LOCAL_CATALOG.get((vendor, model))
    if not catalog_entry:
        raise YangModelNotFoundError(f"Nema poznatog YANG modela za {vendor}/{model}")

    resolved_name = module_name or select_preferred_module(list(catalog_entry))
    return get_model_path(vendor, model, resolved_name).read_text()
