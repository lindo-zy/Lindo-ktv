"""服务装配与启动入口。"""
from __future__ import annotations

import logging
import socket
import sys

from .catalog import Catalog
from .config import Config, load_config
from .discovery import DiscoveryResponder
from .httpd import LanApp, LanHttpServer, local_ipv4_addresses
from .playlists import Playlists
from .queue import PlayQueue
from .smbshare import SmbShare
from .songmeta import SongMeta
from .songsource import SongSource
from .songstore import SongStore

VERSION = "1.0.0"
LOG = logging.getLogger("lan_server")


def build_app(config: Config) -> "tuple[LanApp, SongStore]":
    catalog = Catalog(str(config.db_path))
    source = SongSource(
        app_id=config.app_id,
        app_key=config.app_key,
        sdk_key=config.sdk_key,
        ver=config.ver,
        vn=config.vn,
        mac=config.device_mac,
        sn=config.device_sn,
        host=config.source,
        resolution=config.resolution,
    )
    store = SongStore(str(config.songs_dir), source, strict_url_check=config.strict_url_check,
                      songmeta=SongMeta(str(config.song_meta_path)))
    queue = PlayQueue(str(config.queue_path))
    playlists = Playlists(str(config.playlists_path))
    name = socket.gethostname().split(".")[0] or "PC"
    return LanApp(config, catalog, store, queue, playlists, name, VERSION,
                  songmeta=store.songmeta, ffmpeg=store.ffmpeg), store


def _print_banner(config: Config, app: LanApp, share: "SmbShare | None" = None) -> None:
    catalog = app.catalog.info()
    print()
    print("麦动 KTV 局域网点歌服务已启动")
    addresses = local_ipv4_addresses() or ["127.0.0.1"]
    print("  电视端地址：http://%s:%d" % (addresses[0], config.port))
    for address in addresses[1:]:
        print("              http://%s:%d  （其它网卡，电视连不上时再试）" % (address, config.port))
    print("  电视端操作：设置 → 局域网点歌 → 搜索电脑上的服务（搜不到就选「服务地址」手动填）")
    if catalog["available"] and not catalog["error"]:
        print("  曲库：可用，%s 首歌曲  (%s)" % (catalog["songs"], catalog["path"]))
    else:
        reason = catalog["error"] or "找不到文件"
        print("  曲库：不可用（%s）%s" % (catalog["path"], "： " + reason if reason != "找不到文件" else ""))
        print("        请用 --db 指定 muse.db 的路径，或把 muse.db 放到 lan-server 目录。")
    print("  歌曲仓库：%s" % app.store.songs_dir)
    if share is not None and share.started:
        print("  SMB 共享：\\\\%s\\%s  （端口 %d，只读）" % (addresses[0], share.share, share.port))
        print("           电视端填这个地址，可直接扫描到已下载的歌曲，不必等 HTTP")
    elif share is not None:
        print("  SMB 共享：未启动（%s）" % share.error)
    print()
    print("  首次运行若弹出 Windows 防火墙提示，请勾选「专用网络」并允许，否则电视连不上。")
    print("  按 Ctrl+C 退出。")
    print()


def main(argv=None) -> int:
    try:
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
    except (OSError, ValueError):
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        config = load_config(argv)
    except (ValueError, OSError) as error:
        print("配置错误：%s" % error, file=sys.stderr)
        return 2

    app, store = build_app(config)
    try:
        server = LanHttpServer(("0.0.0.0", config.port), app)
    except OSError as error:
        print("无法监听端口 %d（%s）。服务可能已经在运行，或端口被其它程序占用。" % (config.port, error),
              file=sys.stderr)
        return 1

    store.start()
    discovery = DiscoveryResponder(config.port, app.info)
    try:
        discovery.bind()
        discovery.start()
    except OSError as error:
        LOG.warning("UDP %d 端口无法监听，自动发现不可用（%s），电视端需要手动填写地址。", config.port, error)

    share = None
    if config.smb_enabled:
        share = SmbShare(
            str(config.smb_root or config.songs_dir),
            config.smb_port,
            share=config.smb_share,
            user=config.smb_user,
            password=config.smb_password,
        )
        if share.start():
            LOG.info("SMB 共享已启动：\\\\0.0.0.0\\%s -> %s (%d)", share.share, share.root, share.port)
        app.smb = share

    _print_banner(config, app, share)
    LOG.info("listening on 0.0.0.0:%d, discovery=%s", config.port, discovery.is_alive())
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n正在退出…")
    finally:
        server.server_close()
        discovery.stop()
        if share is not None:
            share.stop()
        store.stop()
        app.catalog.close()
    return 0
