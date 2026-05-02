"""
Per-device seq_id gap detector.
Maintains in-memory state of the last seen seq_id per device.
Detects: missing messages, device reboots, out-of-order delivery.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from threading import Lock
from typing import Optional

log = logging.getLogger(__name__)


@dataclass
class DeviceSeqState:
    last_seq_id:   Optional[int] = None
    gap_count:     int = 0
    reboot_count:  int = 0   # seq_id went backwards


class GapDetector:
    def __init__(self) -> None:
        self._state: dict[str, DeviceSeqState] = {}
        self._lock = Lock()

    def check(self, device_id: str, seq_id: int) -> Optional[str]:
        """
        Compare incoming seq_id against last known.
        Returns a human-readable gap description if a gap was detected, else None.
        Thread-safe (called from asyncio MQTT task but also from background jobs).
        """
        with self._lock:
            state = self._state.setdefault(device_id, DeviceSeqState())

            if state.last_seq_id is None:
                # First message from this device
                state.last_seq_id = seq_id
                return None

            expected = state.last_seq_id + 1
            delta = seq_id - state.last_seq_id

            if delta == 1:
                # Happy path
                state.last_seq_id = seq_id
                return None

            if delta <= 0:
                # seq_id went backwards → device reboot or wrap-around
                state.reboot_count += 1
                state.last_seq_id = seq_id
                msg = (
                    f"seq_id went backwards: expected ~{expected}, "
                    f"got {seq_id} (reboot or wrap)"
                )
                log.warning("Gap detected (reboot)", extra={"device_id": device_id, "detail": msg})
                return msg

            # delta > 1 → messages were lost
            lost = delta - 1
            state.gap_count += 1
            state.last_seq_id = seq_id
            msg = f"seq_id gap: expected {expected}, got {seq_id} ({lost} messages lost)"
            log.warning("Gap detected (loss)", extra={"device_id": device_id, "detail": msg})
            return msg

    def get_gap_count(self, device_id: str) -> int:
        with self._lock:
            return self._state.get(device_id, DeviceSeqState()).gap_count

    def get_all_states(self) -> dict[str, DeviceSeqState]:
        with self._lock:
            return dict(self._state)

    def reset_device(self, device_id: str) -> None:
        with self._lock:
            self._state.pop(device_id, None)


# Module-level singleton — shared across pipeline stages and background jobs
gap_detector = GapDetector()
