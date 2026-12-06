"""lan-server 配置：命令行 > 环境变量 > config.json > 内置默认值。"""
from __future__ import annotations

import argparse
import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

PACKAGE_ROOT = Path(__file__).resolve().parent  # lan-server/lan_server
SERVER_ROOT = PACKAGE_ROOT.parent               # lan-server/
REPO_ROOT = SERVER_ROOT.parent                  # 仓库根

DEFAULT_PORT = 8787
DEFAULT_RESOLUTION = "720"
DEFAULT_SONGS_DIR = "data/songs"
# ⚠️ 歌曲源密钥与设备 SN 属敏感信息，一律不硬编码（见 AGENTS.md「敏感信息管理」）。
# 取值顺序：环境变量 KTV_SOURCE / KTV_APP_ID / KTV_APP_KEY / KTV_SDK_KEY / KTV_SN
# > config.json（lan-server/config.json，已 gitignore）> 缺失则启动报错。
# 真实值参考仓库根 secrets.properties（App 侧同一套），本机已有 lan-server/config.json。
DEFAULT_SOURCE = ""
DEFAULT_APP_ID = ""
DEFAULT_APP_KEY = ""
DEFAULT_SDK_KEY = ""
DEFAULT_VER = "2.0"
DEFAULT_VN = "4.1.3.03281430"
# 设备 SN 未配置时随机生成并保存到 data/device.json（注意：随机 SN 无法对上
# 源站账号体系，会被风控；正式部署必须在 config.json 里配置注册过的 sn）。
DEFAULT_SN = ""


@dataclass
class Config:
    db_path: Path
    songs_dir: Path
    port: int = DEFAULT_PORT
    source: str = DEFAULT_SOURCE
    resolution: str = DEFAULT_RESOLUTION
    strict_url_check: bool = True
    app_id: str = DEFAULT_APP_ID
    app_key: str = DEFAULT_APP_KEY
    sdk_key: str = DEFAULT_SDK_KEY
    ver: str = DEFAULT_VER
    vn: str = DEFAULT_VN
    device_mac: str = ""
    device_sn: str = DEFAULT_SN
    queue_path: Path = Path("data/queue.json")
    playlists_path: Path = Path("data/playlists.json")
    # 缓存歌曲的显示元数据（改名映射 / 声道模式 / 转码标记），曲库只读所以单独存 JSON
    song_meta_path: Path = Path("data/song_meta.json")
    # 内置 SMB 共享：电视端已有 SMB 取歌能力，共享「歌曲目录」后下载好的歌可直接被扫描到
    smb_enabled: bool = True
    smb_port: int = 14450
    smb_share: str = "SONGS"
    smb_root: Optional[Path] = None
    smb_user: str = ""
    smb_password: str = ""


def _read_json_config() -> dict:
    path = SERVER_ROOT / "config.json"
    if not path.is_file():
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _first(*values: Optional[str]) -> Optional[str]:
    for value in values:
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return None


def _resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = SERVER_ROOT / path
    return path.resolve()


def _default_db_path() -> Path:
    for candidate in (SERVER_ROOT / "muse.db", REPO_ROOT / "muse.db"):
        if candidate.is_file():
            return candidate.resolve()
    return (REPO_ROOT / "muse.db").resolve()


def _load_device_identity(data_dir: Path, mac: Optional[str], sn: Optional[str]) -> tuple:
    """返回 (mac, sn)。未显式给 mac 时沿用 data/device.json 里的值，没有则生成一次。"""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "device.json"
    saved = {}
    if path.is_file():
        try:
            with open(path, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
        except (OSError, ValueError):
            saved = {}
    result_mac = mac or str(saved.get("mac") or "").strip() or secrets.token_hex(6)
    result_sn = sn or str(saved.get("sn") or "").strip() or DEFAULT_SN or secrets.token_hex(6)
    if saved.get("mac") != result_mac or saved.get("sn") != result_sn:
        try:
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({"mac": result_mac, "sn": result_sn}, handle, indent=2)
        except OSError:
            pass
    return result_mac, result_sn


def load_config(argv: Optional[List[str]] = None) -> Config:
    raw = _read_json_config()
    parser = argparse.ArgumentParser(
        prog="lan_server",
        description="麦动 KTV 局域网点歌服务：电脑端提供曲库查询与歌曲下载，电视端只做展示与播放。",
    )
    parser.add_argument("--db", help="曲库数据库 muse.db 路径（默认：lan-server/muse.db 或仓库根目录的 muse.db）")
    parser.add_argument("--songs", help="歌曲仓库目录（默认：lan-server/data/songs）")
    parser.add_argument("--port", type=int, help="HTTP 与 UDP 端口（默认 8787）")
    parser.add_argument("--no-strict-url", action="store_true", help="不校验歌曲源返回的地址（默认拒绝广告域名和文件名不符的地址）")
    parser.add_argument("--smb-port", type=int, help="内置 SMB 共享端口（默认 14450；445 需管理员且常被系统 SMB 占用）")
    parser.add_argument("--smb-root", help="SMB 共享目录（默认与 --songs 相同，即已下载的歌曲目录）")
    parser.add_argument("--no-smb", action="store_true", help="不启动内置 SMB 共享")
    args = parser.parse_args(argv)

    db_value = _first(args.db, os.environ.get("KTV_LAN_DB"), raw.get("db"))
    songs_value = _first(args.songs, os.environ.get("KTV_LAN_SONGS_DIR"), raw.get("songs_dir"), DEFAULT_SONGS_DIR)
    port_value = _first(args.port, os.environ.get("KTV_LAN_PORT"), raw.get("port"))
    strict = bool(raw.get("strict_url_check", True)) and not args.no_strict_url
    smb_port_value = _first(args.smb_port, os.environ.get("KTV_LAN_SMB_PORT"), raw.get("smb_port"))
    smb_root_value = _first(args.smb_root, os.environ.get("KTV_LAN_SMB_ROOT"), raw.get("smb_root"))
    smb_raw = str(raw.get("smb_enabled", os.environ.get("KTV_LAN_SMB", "1"))).strip().lower()
    smb_enabled = not args.no_smb and smb_raw not in ("0", "false", "no", "off")

    data_dir = SERVER_ROOT / "data"
    mac, sn = _load_device_identity(
        data_dir,
        _first(os.environ.get("KTV_MAC"), raw.get("mac")),
        _first(os.environ.get("KTV_SN"), raw.get("sn")),
    )

    config = Config(
        db_path=_resolve_path(db_value) if db_value else _default_db_path(),
        songs_dir=_resolve_path(songs_value or DEFAULT_SONGS_DIR),
        port=int(port_value) if port_value else DEFAULT_PORT,
        source=_first(os.environ.get("KTV_SOURCE"), raw.get("source"), DEFAULT_SOURCE) or DEFAULT_SOURCE,
        resolution=str(_first(os.environ.get("KTV_RESOLUTION"), raw.get("resolution"), DEFAULT_RESOLUTION) or DEFAULT_RESOLUTION),
        strict_url_check=strict,
        app_id=_first(os.environ.get("KTV_APP_ID"), raw.get("app_id"), DEFAULT_APP_ID) or DEFAULT_APP_ID,
        app_key=_first(os.environ.get("KTV_APP_KEY"), raw.get("app_key"), DEFAULT_APP_KEY) or DEFAULT_APP_KEY,
        sdk_key=_first(os.environ.get("KTV_SDK_KEY"), raw.get("sdk_key"), DEFAULT_SDK_KEY) or DEFAULT_SDK_KEY,        ver=str(_first(raw.get("ver"), DEFAULT_VER) or DEFAULT_VER),
        vn=str(_first(raw.get("vn"), DEFAULT_VN) or DEFAULT_VN),
        device_mac=mac,
        device_sn=sn,
        queue_path=data_dir / "queue.json",
        playlists_path=data_dir / "playlists.json",
        song_meta_path=data_dir / "song_meta.json",
        smb_enabled=smb_enabled,
        smb_port=int(smb_port_value) if smb_port_value else 14450,
        smb_share=str(_first(raw.get("smb_share"), "SONGS") or "SONGS"),
        smb_root=_resolve_path(smb_root_value) if smb_root_value else None,
        smb_user=str(raw.get("smb_user") or "").strip(),
        smb_password=str(raw.get("smb_password") or ""),
    )
    if not 1 <= config.port <= 65535:
        raise SystemExit("端口必须在 1~65535 之间")
    # 敏感配置缺失时启动即报错并给出指引（密钥不入库，必须走 config.json / 环境变量）。
    missing = [name for name, value in (
        ("source", config.source),
        ("app_id", config.app_id),
        ("app_key", config.app_key),
        ("sdk_key", config.sdk_key),
    ) if not value]
    if missing:
        raise SystemExit(
            "歌曲源敏感配置缺失: " + ", ".join(missing) +
            "。请在 lan-server/config.json（已 gitignore，模板见 config.example.json）"
            "或环境变量 KTV_SOURCE / KTV_APP_ID / KTV_APP_KEY / KTV_SDK_KEY 中配置，"
            "禁止把密钥硬编码进源码。")
    config.source = config.source.rstrip("/")
    return config
