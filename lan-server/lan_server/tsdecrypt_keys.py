"""AES 解密密钥表加载器（密钥本体不入库）。

⚠️ 密钥一律放 lan-server/local_keys.json（已 gitignore），模板见
lan-server/local_keys.example.json，格式：

    {
      "THUNDER_KEYS": ["<64位hex>", ...16 个],
      "HHC1_KEYS":    [...],
      "HHC2_KEYS":    [...]
    }

可用环境变量 KTV_DECRYPT_KEYS_FILE 指定其他路径。文件缺失时三张表为空元组，
tsdecrypt 会在实际解密时报出明确的错误提示。
"""

from __future__ import annotations

import json
import os

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent          # lan-server/lan_server
SERVER_ROOT = PACKAGE_ROOT.parent                       # lan-server/
REPO_ROOT = SERVER_ROOT.parent                          # 仓库根

TABLE_NAMES = ("THUNDER_KEYS", "HHC1_KEYS", "HHC2_KEYS")
_EXPECTED_COUNT = 16

_DEFAULT_KEY_FILE_CANDIDATES = (
    SERVER_ROOT / "local_keys.json",
    REPO_ROOT / "secrets" / "lan_server_keys.json",
)


def _key_file() -> Path:
    override = os.environ.get("KTV_DECRYPT_KEYS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    for candidate in _DEFAULT_KEY_FILE_CANDIDATES:
        if candidate.is_file():
            return candidate
    return _DEFAULT_KEY_FILE_CANDIDATES[0]


def _load_tables() -> dict:
    tables: dict = {name: () for name in TABLE_NAMES}
    path = _key_file()
    if not path.is_file():
        return tables
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return tables
    for name in TABLE_NAMES:
        entries = raw.get(name) or []
        cleaned = tuple(str(item).strip().lower() for item in entries if str(item).strip())
        if cleaned:
            tables[name] = cleaned
    return tables


_TABLES = _load_tables()

THUNDER_KEYS: tuple = _TABLES["THUNDER_KEYS"]
HHC1_KEYS: tuple = _TABLES["HHC1_KEYS"]
HHC2_KEYS: tuple = _TABLES["HHC2_KEYS"]


def keys_available() -> bool:
    """三张表都齐（各 16 把）才算可用；缺失时 tsdecrypt 会拒绝解密并给出指引。"""
    return all(
        len(table) == _EXPECTED_COUNT
        for table in (THUNDER_KEYS, HHC1_KEYS, HHC2_KEYS)
    )


def keys_hint() -> str:
    path = _key_file()
    return (
        f"解密密钥表不可用（THUNDER={len(THUNDER_KEYS)} HHC1={len(HHC1_KEYS)} "
        f"HHC2={len(HHC2_KEYS)}，应为各 16 把）。请把密钥表放入 {path}"
        f"（模板见 lan-server/local_keys.example.json，可用环境变量 "
        f"KTV_DECRYPT_KEYS_FILE 指定其他路径）。密钥文件不入库。"
    )
