"""UDP 发现：电视端向局域网广播 ``ktv-lan-discover``，服务收到后向来源地址单播应答。

只应答单播，电视端因此不需要组播接收权限（CHANGE_WIFI_MULTICAST_STATE）。
"""
from __future__ import annotations

import json
import logging
import socket
import threading
from typing import Callable

LOG = logging.getLogger("lan_server.discovery")

PROBE = b"ktv-lan-discover"
REPLY_TYPE = "ktv-lan-server"


class DiscoveryResponder(threading.Thread):
    def __init__(self, port: int, info_provider: Callable[[], dict]) -> None:
        super().__init__(name="lan-discovery", daemon=True)
        self._port = port
        self._info = info_provider
        self._stop = threading.Event()
        self._socket: socket.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def bind(self) -> None:
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("", self._port))
        self._socket.settimeout(0.5)

    @property
    def port(self) -> int:
        """实际监听的端口（传入 0 时由系统分配）。"""
        return int(self._socket.getsockname()[1])

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                data, address = self._socket.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if PROBE not in data:
                continue
            reply = dict(self._info())
            reply["type"] = REPLY_TYPE
            try:
                self._socket.sendto(json.dumps(reply, ensure_ascii=False).encode("utf-8"), address)
            except OSError as error:
                LOG.debug("discovery reply to %s failed: %s", address[0], error)

    def stop(self) -> None:
        self._stop.set()
        try:
            self._socket.close()
        except OSError:
            pass
