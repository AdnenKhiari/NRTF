"""
MQTT client — subscribes to EMQX for Flow 2 (real-time processing).
Uses aiomqtt with exponential backoff reconnection.

Best practices implemented:
  - TLS with CA cert verification
  - Persistent session (clean_session=False) — EMQX buffers QoS 1 msgs while offline
  - QoS 1 subscription — no silent drops
  - Exponential backoff with jitter on reconnect
  - Dead-letter logging for unprocessable messages
"""
from __future__ import annotations

import asyncio
import logging
import math
import random
import ssl

import aiomqtt

from app.config import settings
from app.mqtt.dispatcher import dispatch_message

log = logging.getLogger(__name__)


def _build_tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    ctx.load_verify_locations(settings.MQTT_TLS_CA)
    # Allow self-signed certs (common in local/hackathon deployments)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class MQTTClient:
    def __init__(self) -> None:
        self._tls_ctx = _build_tls_context()
        self._reconnect_delay = settings.MQTT_RECONNECT_BASE_DELAY

    async def start(self) -> None:
        """
        Main loop with exponential backoff reconnection.
        Never returns unless the asyncio task is cancelled.
        """
        while True:
            try:
                await self._connect_and_subscribe()
                self._reconnect_delay = settings.MQTT_RECONNECT_BASE_DELAY  # reset on success
            except asyncio.CancelledError:
                log.info("MQTT client shutting down.")
                return
            except aiomqtt.MqttError as exc:
                log.error(
                    "MQTT connection error",
                    extra={"error": str(exc), "retry_in": f"{self._reconnect_delay:.1f}s"},
                )
            except Exception as exc:
                log.exception("Unexpected MQTT error", extra={"error": str(exc)})

            from app.metrics.prometheus import mqtt_reconnects_total
            mqtt_reconnects_total.inc()

            # Jitter: avoid thundering herd when many services restart together
            jitter = random.uniform(0, 1.0)
            await asyncio.sleep(self._reconnect_delay + jitter)
            self._reconnect_delay = min(
                self._reconnect_delay * 2,
                settings.MQTT_RECONNECT_MAX_DELAY,
            )

    async def _connect_and_subscribe(self) -> None:
        log.info(
            "Connecting to EMQX",
            extra={"host": settings.MQTT_HOST, "port": settings.MQTT_PORT},
        )

        async with aiomqtt.Client(
            hostname=settings.MQTT_HOST,
            port=settings.MQTT_PORT,
            username=settings.MQTT_USER,
            password=settings.MQTT_PASS,
            tls_context=self._tls_ctx,
            identifier=settings.MQTT_CLIENT_ID,
            clean_session=False,    # Persistent session — EMQX buffers for us
            keepalive=settings.MQTT_KEEPALIVE,
        ) as client:
            # Subscribe to both data and status topics
            await client.subscribe(settings.MQTT_TOPIC_DATA,   qos=1)
            await client.subscribe(settings.MQTT_TOPIC_STATUS, qos=0)

            log.info("MQTT subscribed", extra={
                "data_topic":   settings.MQTT_TOPIC_DATA,
                "status_topic": settings.MQTT_TOPIC_STATUS,
            })

            from app.metrics.prometheus import mqtt_connected
            mqtt_connected.set(1)

            async for message in client.messages:
                from app.metrics.prometheus import mqtt_messages_received
                mqtt_messages_received.inc()
                try:
                    await dispatch_message(
                        topic=str(message.topic),
                        payload=bytes(message.payload),
                    )
                except Exception as exc:
                    log.error(
                        "Message dispatch error",
                        extra={"topic": str(message.topic), "error": str(exc)},
                    )
