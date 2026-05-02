from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel


class AlertSeverity(str, Enum):
    INFO     = "info"
    WARNING  = "warning"
    CRITICAL = "critical"


class AlertType(str, Enum):
    DEVICE_OFFLINE  = "device_offline"
    DEVICE_ONLINE   = "device_online"
    INVALID_DATA    = "invalid_data"
    SEQ_GAP         = "seq_gap"
    ANOMALY         = "anomaly"
    VALIDATION_FAIL = "validation_fail"
    SYSTEM          = "system"


class AlertEvent(BaseModel):
    alert_type: AlertType
    severity:   AlertSeverity
    device_id:  Optional[str] = None
    message:    str
    data:       Optional[dict[str, Any]] = None
    created_at: datetime
