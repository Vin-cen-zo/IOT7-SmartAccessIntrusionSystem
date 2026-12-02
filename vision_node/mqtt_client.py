"""Klien MQTT untuk Vision Node menggunakan paho-mqtt v2 (QoS 0, retain=False)."""

from __future__ import annotations

import json
import logging
import threading
from typing import Any, Optional

import paho.mqtt.client as mqtt

logger = logging.getLogger(__name__)


class VisionMqttClient:
    """Publisher MQTT non-blocking ke topik `security/vision/result`."""

    def __init__(
        self,
        broker_ip: str,
        broker_port: int = 1883,
        topic: str = "security/vision/result",
        client_id: str = "vision_node_laptop",
        keepalive: int = 60,
    ) -> None:
        self.broker_ip = broker_ip
        self.broker_port = int(broker_port)
        self.topic = topic
        self.client_id = client_id
        self.keepalive = keepalive

        self._connected = threading.Event()
        self._client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=self.client_id,
            protocol=mqtt.MQTTv311,
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.reconnect_delay_set(min_delay=1, max_delay=10)

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def _on_connect(
        self,
        client: mqtt.Client,
        userdata: Any,
        flags: mqtt.ConnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: Optional[mqtt.Properties],
    ) -> None:
        if reason_code == 0:
            self._connected.set()
            logger.info(
                "[MQTT] Terhubung ke broker %s:%d", self.broker_ip, self.broker_port
            )
        else:
            self._connected.clear()
            logger.error("[MQTT] Gagal terhubung, reason_code=%s", reason_code)

    def _on_disconnect(
        self,
        client: mqtt.Client,
        userdata: Any,
        disconnect_flags: mqtt.DisconnectFlags,
        reason_code: mqtt.ReasonCode,
        properties: Optional[mqtt.Properties],
    ) -> None:
        self._connected.clear()
        logger.warning("[MQTT] Terputus dari broker (reason_code=%s)", reason_code)

    def start(self) -> None:
        """Mulai koneksi non-blocking dan thread network loop paho-mqtt."""
        logger.info(
            "[MQTT] Menghubungkan ke broker %s:%d...", self.broker_ip, self.broker_port
        )
        try:
            self._client.connect_async(self.broker_ip, self.broker_port, self.keepalive)
            self._client.loop_start()
        except Exception as exc:
            logger.error("[MQTT] Error saat memulai koneksi: %s", exc)

    def stop(self) -> None:
        """Hentikan network loop dan putuskan koneksi dengan bersih."""
        try:
            self._client.disconnect()
        finally:
            self._client.loop_stop()
            self._connected.clear()

    def publish_result(self, payload: dict[str, Any]) -> bool:
        """Publish payload hasil pengenalan wajah dengan QoS 0 dan retain=False."""
        encoded = json.dumps(payload, separators=(",", ":"))
        if not self.is_connected:
            logger.warning(
                "[MQTT] Broker belum terhubung, payload tidak dikirim: %s", encoded
            )
            return False

        # Kontrak wajib docs/architecture.md: QoS 0 dan retain=False
        info = self._client.publish(self.topic, payload=encoded, qos=0, retain=False)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            logger.info("[MQTT TX] %s -> %s", self.topic, encoded)
            return True

        logger.error("[MQTT TX] Gagal publish (rc=%s): %s", info.rc, encoded)
        return False
