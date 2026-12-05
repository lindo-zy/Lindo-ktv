"""电视端内建 SMB 客户端（app/src/main/java/com/local/ktv/SmbClient.kt）的测试服务器。

基于 impacket，只监听本机回环；在 impacket 自带实现之上打了几处补丁，支持三种模式：

- ``plain``     ：协商 SMB 2.1，不强制签名（impacket 默认只会协商 2.0.2）。不带账号参数启动时就是「来宾共享」。
- ``plain002``  ：同上，但协商最老的 SMB 2.0.2。
- ``signing21`` ：协商 SMB 2.1 并**强制签名**（HMAC-SHA256）。
- ``signing3``  ：协商 SMB 3.0.2 并**强制签名**（AES-CMAC + KDF）。

两种签名模式下，服务器用 impacket 自己的 HMAC-SHA256 / AES-CMAC / KDF 校验客户端每个请求的签名，
签名不对就直接断开并打印 ``BAD SIGNATURE`` —— 所以客户端的签名是否正确，是由另一套独立实现来判定的，
而不是自己验证自己。每验过一个请求打印一行 ``SIGNATURE OK``。

    用法（需要 ``pip install impacket``）::

        python smb_test_server.py <共享目录> <端口> <plain|plain002|signing21|signing3> [用户名 密码] [监听地址]

    共享名固定为 ``SONGS``；账号由 NTLMv2 校验（服务器自己算响应并与客户端发来的比较）。
    监听地址默认 ``127.0.0.1``（只给本机单测用）；要供电视等其它设备联调时传 ``0.0.0.0``，
    此时端口需 ≥1024（445 已被系统 SMB 占用、且 <1024 需管理员）。
    准备好后打印 ``READY``。
"""
import hashlib
import hmac
import os
import logging
import struct
import sys

# 默认只打印验签结果；排查协议问题时设 SMB_TEST_LOG=INFO 看 impacket 自己的处理日志
logging.basicConfig(level=os.environ.get("SMB_TEST_LOG", "CRITICAL"))

from impacket import crypto, ntlm  # noqa: E402
from impacket import smb3structs as smb2  # noqa: E402
from impacket.smbserver import SMB2Commands, SMBSERVER, SimpleSMBServer  # noqa: E402

if sys.platform == "win32":
    # impacket 在 Windows 上打开只读共享里的文件时会把二进制标志弄丢（smb2Create 里 `if readOnly: mode = os.O_RDONLY`），
    # 结果按文本模式读：遇到 0x1A 当文件结束、CRLF 被吞。这个进程只做测试服务，直接让所有 os.open 都走二进制。
    _os_open = os.open

    def _binary_open(path, flags, *args):
        return _os_open(path, flags | os.O_BINARY, *args)

    os.open = _binary_open

DIALECTS = {
    "plain": smb2.SMB2_DIALECT_21,
    "plain002": smb2.SMB2_DIALECT_002,
    "signing21": smb2.SMB2_DIALECT_21,
    "signing3": smb2.SMB2_DIALECT_302,
}


def request_signature(key: bytes, unsigned: bytes, mode: str) -> bytes:
    """按方言用 impacket 自己的实现算出客户端请求应有的签名。"""
    if mode == "signing3":
        signing_key = crypto.KDF_CounterMode(key, b"SMB2AESCMAC\x00", b"SmbSign\x00", 128)
        return crypto.AES_CMAC(signing_key, unsigned, len(unsigned))
    return hmac.new(key, unsigned, hashlib.sha256).digest()[:16]


def patch(mode: str, stats: dict) -> None:
    """必须在构造 SimpleSMBServer 之前打补丁（分发表在构造时就绑定了处理函数）。"""
    forced = mode.startswith("signing")
    original_negotiate = SMB2Commands.smb2Negotiate

    def negotiate(conn_id, smb_server, recv_packet, is_smb1=False):
        result = original_negotiate(conn_id, smb_server, recv_packet, is_smb1)
        for packet in result[1] or []:
            packet["Data"]["DialectRevision"] = DIALECTS[mode]
            packet["Data"]["SecurityMode"] = 3 if forced else 1
        return result

    SMB2Commands.smb2Negotiate = staticmethod(negotiate)

    original_sign = SMBSERVER.signSMBv2

    # 参数名必须与原方法一致：服务器内部会用 padLength=… 的关键字形式调用。
    def sign_smb2(self, packet, signingSessionKey, padLength=0):
        if os.environ.get("SMB_TEST_DUMP") and packet["Command"] == smb2.SMB2_QUERY_DIRECTORY:
            print("DUMP-RESP command=14\n%s" % packet.getData().hex(), flush=True)
        if mode != "signing3":
            return original_sign(self, packet, signingSessionKey, padLength)
        packet["Signature"] = b"\x00" * 16
        packet["Flags"] |= smb2.SMB2_FLAGS_SIGNED
        data = packet.getData() + b"\x00" * padLength
        packet["Signature"] = request_signature(signingSessionKey, data, mode)

    SMBSERVER.signSMBv2 = sign_smb2

    original_process = SMBSERVER.processRequest

    def process_request(self, conn_id, data):
        if len(data) >= 68 and data[0:4] == b"\xfeSMB" and os.environ.get("SMB_TEST_DUMP"):
            # 排查协议问题：把 NEGOTIATE / SESSION_SETUP 的原样字节打出来
            command = struct.unpack("<H", data[12:14])[0]
            if command in (smb2.SMB2_NEGOTIATE, smb2.SMB2_SESSION_SETUP):
                print("DUMP command=%d len=%d\n%s" % (command, len(data), data.hex()), flush=True)
            elif command == smb2.SMB2_READ:
                print("READ-REQ length=%d offset=%d" % (struct.unpack("<I", data[68:72])[0], struct.unpack("<Q", data[72:80])[0]),
                      flush=True)
        if forced and len(data) >= 68 and data[0:4] == b"\xfeSMB":
            command = struct.unpack("<H", data[12:14])[0]
            flags = struct.unpack("<I", data[16:20])[0]
            # SMB2 头：状态 8、命令 12、标志 16、TreeId 36、SessionId 40、签名 48、正文 64
            key = self.getConnectionData(conn_id, False).get("SigningSessionKey", b"")
            if command not in (smb2.SMB2_NEGOTIATE, smb2.SMB2_SESSION_SETUP) and key:
                unsigned = data[:48] + b"\x00" * 16 + data[64:]
                expected = request_signature(key, unsigned, mode)
                if data[48:64] != expected or not flags & smb2.SMB2_FLAGS_SIGNED:
                    print("BAD SIGNATURE command=%d got=%s expected=%s key=%s flags=%#x" % (
                        command, data[48:64].hex(), expected.hex(), key.hex(), flags), flush=True)
                    raise Exception("bad signature")
                stats["verified"] += 1
                print("SIGNATURE OK command=%d total=%d" % (command, stats["verified"]), flush=True)
        return original_process(self, conn_id, data)

    SMBSERVER.processRequest = process_request


def main() -> None:
    share_dir, port, mode = sys.argv[1], int(sys.argv[2]), sys.argv[3]
    user = sys.argv[4] if len(sys.argv) > 4 else ""
    password = sys.argv[5] if len(sys.argv) > 5 else ""
    listen = sys.argv[6] if len(sys.argv) > 6 else "127.0.0.1"
    stats = {"verified": 0}
    patch(mode, stats)
    server = SimpleSMBServer(listenAddress=listen, listenPort=port)
    server.addShare("SONGS", share_dir, "ktv test", "0", readOnly="yes")
    server.setSMB2Support(True)
    if user:
        server.getServer().addCredential(user.lower(), 1000, "", ntlm.compute_nthash(password).hex())
    print("READY mode=%s port=%d share=%s user=%s" % (mode, port, share_dir, user or "<guest>"), flush=True)
    server.start()


if __name__ == "__main__":
    main()
