from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class DeviceInfo(BaseModel):
    device_id:     str
    first_seen:    datetime
    last_seen:     Optional[datetime] = None
    last_seq_id:   Optional[int]      = None
    gap_count:     int = 0
    message_count: int = 0
    is_online:     bool = False
    metadata:      dict = {}


class DeviceStatus(BaseModel):
    """Payload published by device to iot/reteq/{id}/status every 30s."""
    device_id:     str
    online:        bool
    heap_free:     Optional[int]   = None   # bytes
    buffer_fill:   Optional[float] = None   # 0.0–1.0
    rssi_dbm:      Optional[int]   = None
    uptime_s:      Optional[int]   = None
    timestamp:     Optional[datetime] = None


class DeviceHealthSummary(BaseModel):
    device_id:    str
    is_online:    bool
    last_seen:    Optional[datetime]
    uptime_pct:   Optional[float]
    gap_count:    int
    msg_count:    int
    last_seq_id:  Optional[int]
