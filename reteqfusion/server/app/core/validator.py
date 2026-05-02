"""
Physical range validation — mirrors firmware logic exactly.
Out-of-range values are set to None. The message is NEVER dropped.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

log = logging.getLogger(__name__)

# ── Physical range definitions ────────────────────────────────
# (min, max) — inclusive. None for one-sided bounds.
PHYSICAL_RANGES: dict[str, tuple[Optional[float], Optional[float]]] = {
    # DHT11
    "temperature_c": (-40.0,    85.0),
    "humidity_pct":  (0.0,      100.0),
    # MQ-2
    "gas_voltage_v": (0.0,      3.3),
    "gas_pct":       (0.0,      100.0),
    "voc_index":     (0.0,      500.0),
}


def validate_field(field: str, value: Any) -> tuple[Optional[float], Optional[str]]:
    """
    Returns (validated_value, error_message).
    validated_value is None if out of range or non-numeric.
    error_message is None when validation passes.
    """
    if value is None:
        return None, None

    if field not in PHYSICAL_RANGES:
        return value, None

    try:
        fval = float(value)
    except (TypeError, ValueError):
        return None, f"{field}: non-numeric value '{value}'"

    lo, hi = PHYSICAL_RANGES[field]

    if lo is not None and fval < lo:
        return None, f"{field}: {fval} below minimum {lo}"

    if hi is not None and fval > hi:
        return None, f"{field}: {fval} above maximum {hi}"

    return fval, None


def validate_reading(data: dict) -> tuple[dict, list[str]]:
    """
    Apply physical range checks to all sensor fields.
    Returns (cleaned_data, list_of_error_strings).
    Errors are logged and included in the payload for observability.
    """
    errors: list[str] = []
    cleaned = dict(data)

    for field in PHYSICAL_RANGES:
        value = data.get(field)
        validated, error = validate_field(field, value)
        cleaned[field] = validated
        if error:
            errors.append(error)
            log.warning(
                "Validation failure",
                extra={
                    "device_id": data.get("device_id"),
                    "field":     field,
                    "value":     value,
                    "error":     error,
                },
            )

    return cleaned, errors
