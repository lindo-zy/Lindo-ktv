"""内建 SMB 共享：后端启动时把歌曲目录以只读方式共享给电视。

为什么需要它：电视端 App 已经能从 SMB 取歌，把「后端下载好的歌曲」放进同一个目录后，
App 不用等 HTTP 也能直接播，等于一份存储同时供两条链路使用。

impacket 不是标准库，所以这是**可选能力**：装了就自动起，没装就跳过并在启动横幅里说明，
不影响曲库查询、下载与 HTTP 文件服务。

复用了 ``app/src/test/smb/smb_test_server.py`` 里实测过的两处补丁：
  1. Windows 上只读共享读文件必须带 ``O_BINARY``，否则 0x1A 被当成 EOF、CRLF 被吞；
  2. impacket 默认只协商 SMB 2.0.2，这里抬到 2.1（电视端实测可用）。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from typing import Optional

LOG = logging.getLogger("lan_server.smb")

try:
    from impacket import ntlm
    from impacket import smb3structs as smb2
    from impacket.smbserver import SMB2Commands, SimpleSMBServer

    IMPACKET_AVAILABLE = True
except Exception:  # pragma: no cover - 取决于环境是否装了 impacket
    IMPACKET_AVAILABLE = False

_patched = threading.Lock()
_patch_done = False


def _patch_windows_binary_open() -> None:
    """impacket 在只读共享里用 os.O_RDONLY 打开文件，Windows 上会按文本模式读。"""
    if sys.platform != "win32" or getattr(os.open, "_ktv_binary", False):
        return
    original = os.open

    def binary_open(path, flags, *args):
        return original(path, flags | os.O_BINARY, *args)

    binary_open._ktv_binary = True  # type: ignore[attr-defined]
    os.open = binary_open  # type: ignore[assignment]


def _patch_dialect() -> None:
    """把协商结果抬到 SMB 2.1：impacket 默认只会给出 2.0.2。"""
    global _patch_done
    with _patched:
        if _patch_done:
            return
        original = SMB2Commands.smb2Negotiate

        def negotiate(conn_id, smb_server, recv_packet, is_smb1=False):
            result = original(conn_id, smb_server, recv_packet, is_smb1)
            for packet in result[1] or []:
                packet["Data"]["DialectRevision"] = smb2.SMB2_DIALECT_21
            return result

        SMB2Commands.smb2Negotiate = staticmethod(negotiate)
        _patch_done = True


class SmbShare:
    """只读 SMB 共享。``start()`` 立即返回，服务在自己的线程里跑。"""

    def __init__(self, root: str, port: int, share: str = "SONGS",
                 user: str = "", password: str = "") -> None:
        self.root = root
        self.port = port
        self.share = share
        self.user = user
        self.password = password
        self._server: Optional[object] = None
        self.error = ""
        self.started = False

    def start(self) -> bool:
        if not IMPACKET_AVAILABLE:
            self.error = "未安装 impacket，SMB 共享已跳过（pip install impacket 后自动启用）"
            return False
        if not os.path.isdir(self.root):
            self.error = "共享目录不存在：%s" % self.root
            return False
        try:
            _patch_windows_binary_open()
            _patch_dialect()
            server = SimpleSMBServer(listenAddress="0.0.0.0", listenPort=self.port)
            server.addShare(self.share, str(self.root), "Maidong KTV songs", "0", readOnly="yes")
            server.setSMB2Support(True)
            if self.user:
                server.getServer().addCredential(
                    self.user.lower(), 1000, "", ntlm.compute_nthash(self.password).hex()
                )
            # impacket 的 start() 末尾会 serve_forever()，是阻塞调用，必须放到后台线程，
            # 否则会把 HTTP 服务与启动横幅一起卡住（实测：端口在听，但请求永远得不到响应）。
            threading.Thread(target=server.start, name="ktv-smb", daemon=True).start()
            self._server = server
            self.started = True
            return True
        except OSError as error:
            self.error = "端口 %d 无法监听（被占用或权限不足）：%s" % (self.port, error)
            return False
        except Exception as error:  # impacket 内部异常类型不统一
            self.error = "SMB 共享启动失败：%s" % error
            return False

    def stop(self) -> None:
        if not self._server:
            return
        try:
            # impacket 的 stop() 只 server_close()，不会让 serve_forever 退出；
            # 先 shutdown 停循环，再关 socket，服务才真正停下来。
            inner = getattr(self._server, "_SimpleSMBServer__server", None)
            if inner is not None:
                inner.shutdown()
        except Exception:
            pass
        try:
            self._server.stop()  # type: ignore[attr-defined]
        except Exception:
            pass
        self._server = None
        self.started = False

    def info(self) -> dict:
        return {
            "enabled": IMPACKET_AVAILABLE,
            "running": self.started,
            "root": self.root,
            "port": self.port,
            "share": self.share,
            "anonymous": not self.user,
            "error": self.error,
        }
