"""OpenVINO device discovery and NPU -> GPU -> CPU fallback order.

Nothing here imports openvino or numpy at module import time.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import suppress
from functools import lru_cache

from . import ovfetch

AUTO_DEVICE = "auto"
DEFAULT_ORDER: tuple[str, ...] = ("NPU", "GPU", "CPU")


def kind_of(device: str) -> str:
    """Device family without an OpenVINO index suffix (e.g. 'GPU.0' -> 'GPU')."""
    return device.split(".", 1)[0].upper()


@lru_cache(maxsize=1)
def available() -> tuple[str, ...]:
    """OpenVINO device names visible on this machine, or `("CPU",)` if probing fails."""
    with suppress(ovfetch.OvfetchError):
        ovfetch.preload()
    try:
        import openvino as ov

        found = tuple(str(name) for name in ov.Core().available_devices)
    except Exception:  # noqa: BLE001 - broken drivers or missing openvino fall back to CPU
        return ("CPU",)
    return found or ("CPU",)


def candidates(
    requested: str = AUTO_DEVICE,
    order: tuple[str, ...] = DEFAULT_ORDER,
    available_devices: Sequence[str] | None = None,
) -> list[str]:
    """Ordered OpenVINO devices to try, always ending with CPU as a fallback."""
    present = tuple(available_devices) if available_devices is not None else available()
    present_kinds = {kind_of(name) for name in present}
    cleaned = (requested or AUTO_DEVICE).strip()

    if cleaned.lower() == AUTO_DEVICE:
        chosen = [dev for dev in order if kind_of(dev) in present_kinds]
        if not any(kind_of(dev) == "CPU" for dev in chosen):
            chosen.append("CPU")
        return chosen

    req_kind = kind_of(cleaned)
    order_kinds = [kind_of(dev) for dev in order]
    tail = order[order_kinds.index(req_kind) + 1 :] if req_kind in order_kinds else order

    result = [cleaned]
    seen_kinds = {req_kind}
    for dev in tail:
        dev_kind = kind_of(dev)
        if dev_kind in seen_kinds:
            continue
        if dev_kind in present_kinds or dev_kind == "CPU":
            result.append(dev)
            seen_kinds.add(dev_kind)
    if "CPU" not in seen_kinds:
        result.append("CPU")
    return result


def pick(
    requested: str = AUTO_DEVICE,
    order: tuple[str, ...] = DEFAULT_ORDER,
    available_devices: Sequence[str] | None = None,
) -> str:
    """The first candidate device for `requested`."""
    return candidates(requested, order=order, available_devices=available_devices)[0]
