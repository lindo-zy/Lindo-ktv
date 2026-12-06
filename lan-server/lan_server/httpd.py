"""HTTP 接口：曲库查询、歌曲状态与准备下载、Range 文件服务、状态页。"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import struct
import subprocess
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional, Tuple

from .catalog import Catalog, QueryError
from .songstore import SongStore, valid_name

LOG = logging.getLogger("lan_server.http")

MAX_BODY_BYTES = 1 << 20
FILE_CHUNK = 256 * 1024
from .playlists import Playlists
from .admin_page import ADMIN_PAGE

CONTENT_TYPES = {
    ".ts": "video/mp2t",
    ".ls": "video/mp2t",
    ".mp4": "video/mp4",
    ".mkv": "video/x-matroska",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
}

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


class RangeNotSatisfiable(Exception):
    pass


def parse_range(header: Optional[str], size: int) -> Optional[Tuple[int, int]]:
    """解析单段 Range，返回 [start, end] 闭区间；没有或语法不对返回 None（按整文件处理）。"""
    if not header:
        return None
    match = _RANGE_RE.match(header.strip())
    if not match:
        return None
    start_text, end_text = match.group(1), match.group(2)
    if start_text == "" and end_text == "":
        return None
    if start_text == "":
        length = int(end_text)
        if length == 0:
            raise RangeNotSatisfiable()
        start = max(0, size - length)
        end = size - 1
    else:
        start = int(start_text)
        end = min(int(end_text), size - 1) if end_text else size - 1
    if start >= size or start > end:
        raise RangeNotSatisfiable()
    return start, end


def _address_rank(address: str) -> tuple:
    """把最像真实局域网的地址排在前面。代理软件的 TUN 网卡（198.18.0.0/15 假 IP 段）、
    链路本地地址（169.254.0.0/16）和 WSL / Hyper-V 虚拟交换机（通常是 172.20~31 段）排后面。"""
    try:
        a, b = int(address.split(".")[0]), int(address.split(".")[1])
    except (IndexError, ValueError):
        return (9, address)
    if a == 198 and b in (18, 19):
        return (2, address)
    if a == 169 and b == 254:
        return (3, address)
    if a == 172 and 20 <= b <= 31:
        return (1, address)
    return (0, address)


def local_ipv4_addresses() -> list:
    """本机的局域网 IPv4 地址，用于启动时打印电视端要填的地址。"""
    result = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            address = info[4][0]
            if not address.startswith("127.") and address not in result:
                result.append(address)
    except OSError:
        pass
    if not result:
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.connect(("10.255.255.255", 1))  # UDP 的 connect 不发包，只为取出口地址
            result.append(probe.getsockname()[0])
            probe.close()
        except OSError:
            pass
    result.sort(key=_address_rank)
    return result


class LanApp:
    """处理器与服务内部对象的连接点。"""

    def __init__(self, config, catalog: Catalog, store: SongStore, queue,
                 playlists: Playlists, name: str, version: str,
                 songmeta=None, ffmpeg: "str | None" = None) -> None:
        self.config = config
        self.catalog = catalog
        self.store = store
        self.queue = queue
        self.playlists = playlists
        self.name = name
        self.version = version
        # 缓存歌曲的显示元数据（改名/声道/转码标记）；测试或未启用时为 None
        self.songmeta = songmeta
        # ffmpeg 可执行文件路径（预览时长兜底探测用）；未探测到时为 None
        self.ffmpeg = ffmpeg
        # 由 app.main 在启动内置 SMB 共享后挂上；未启用时为 None。
        self.smb = None

    def info(self) -> dict:
        return {
            "ok": True,
            "name": self.name,
            "version": self.version,
            "port": self.config.port,
            # 电脑可能有多个网卡：电视端优先挑与自己同网段的地址，其次用 UDP 应答的来源地址
            "addresses": local_ipv4_addresses(),
            "catalog": self.catalog.info(),
            "songs_dir": self.store.songs_dir,
            "songs_cached": len(self.store.cached_names()),
            "downloading": self.store.active(),
            "queue": self.queue.count(),
            "lists": len(self.playlists.summary()),
            "smb": self.smb.info() if self.smb else None,
        }


STATUS_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>麦动 KTV 局域网点歌服务</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#17052f;color:#eee;margin:0;padding:24px}
h1{font-size:22px;margin:0 0 4px} .muted{color:#b9a8d6;font-size:14px}
.card{background:rgba(255,255,255,.07);border-radius:12px;padding:16px 20px;margin-top:16px}
table{border-collapse:collapse;width:100%} td,th{padding:6px 10px;text-align:left;font-size:14px}
.bar{background:#39215f;border-radius:8px;height:10px;width:180px;display:inline-block;vertical-align:middle}
.bar i{display:block;height:10px;border-radius:8px;background:#9c4dff}
code{background:rgba(0,0,0,.35);padding:2px 6px;border-radius:4px}
.admin-link{display:inline-block;margin-top:14px;padding:10px 18px;border-radius:9px;
background:#8b5cf6;color:#fff;text-decoration:none;font-size:15px}
.admin-link:hover{background:#7c3aed}
</style></head><body>
<h1>麦动 KTV 局域网点歌服务</h1>
<div class="muted">电视端：设置 → 局域网点歌 → 开启 → 搜索电脑上的服务。</div>
<a class="admin-link" href="/admin">管理后台（下载管理 / 曲库 / 状态）→</a>
<div class="card" id="info">加载中…</div>
<script>
function esc(v){return String(v==null?'':v).replace(/[&<>"]/g,function(c){return({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'})[c];});}
function pct(p){return '<span class="bar"><i style="width:'+Math.max(0,Math.min(100,Number(p)||0))+'%"></i></span>';}
function mb(n){n=Number(n)||0;return n?(n/1048576).toFixed(1)+' MB':'-';}
function render(d){
  var c=d.catalog||{}; var rows=(d.downloading||[]).map(function(s){
    return '<tr><td><code>'+esc(s.file)+'</code></td><td>'+pct(s.progress)+' '+esc(s.progress)+'%</td><td>'+mb(s.received)+' / '+mb(s.total)+'</td><td>'+esc(s.error||'')+'</td></tr>';
  }).join('') || '<tr><td colspan="4" class="muted">没有正在下载的歌曲</td></tr>';
  document.getElementById('info').innerHTML =
    '<table><tr><th>服务</th><td>'+esc(d.name)+' <span class="muted">v'+esc(d.version)+'</span></td></tr>'+
    '<tr><th>曲库</th><td>'+(c.available?('可用，'+esc(c.songs)+' 首歌曲，'+esc(c.singers)+' 位歌手'):('不可用'+(c.error?'：'+esc(c.error):'')))+'<br><span class="muted">'+esc(c.path)+'</span></td></tr>'+
    '<tr><th>歌曲仓库</th><td>已缓存 '+esc(d.songs_cached)+' 首<br><span class="muted">'+esc(d.songs_dir)+'</span></td></tr></table>'+
    '<h3 style="font-size:16px;margin:16px 0 6px">正在下载</h3><table>'+rows+'</table>';
}
function tick(){fetch('/api/status',{cache:'no-store'}).then(function(r){return r.json();}).then(render).catch(function(){
  document.getElementById('info').textContent='读取状态失败，服务可能正在退出。';});}
tick(); setInterval(tick, 2000);
</script></body></html>
"""


PICK_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>麦动 KTV 点歌台</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#17052f;color:#eee;margin:0;padding:20px}
h1{font-size:20px;margin:0 0 12px} h2{font-size:16px;margin:18px 0 8px;color:#c4b5fd}
.row{display:flex;gap:8px;margin-bottom:12px}
input{flex:1;padding:10px;border-radius:8px;border:1px solid #4a2f78;background:#1f1138;color:#eee;font-size:15px}
button{padding:10px 16px;border:0;border-radius:8px;background:#8b5cf6;color:#fff;font-size:15px;cursor:pointer}
button.ghost{background:#3a2463}
.card{background:#1f1138;border:1px solid #3f2568;border-radius:10px;padding:10px 12px;margin:6px 0;display:flex;justify-content:space-between;align-items:center;gap:10px}
.t{font-size:15px} .s{color:#a99bc9;font-size:13px}
.empty{color:#a99bc9;font-size:13px;padding:8px}
</style></head><body>
<h1>麦动 KTV 点歌台 <span class="s" id="qcount"></span></h1>
<div class="row"><input id="q" placeholder="搜歌名 / 歌手，回车搜索"><button id="go">搜索</button></div>
<div id="results"><div class="empty">输入关键字搜索曲库</div></div>
<h2>已点队列</h2>
<div id="queue"><div class="empty">队列为空</div></div>
<script>
const $=s=>document.querySelector(s);
function esc(v){return String(v==null?'':v).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}
async function search(){
  const kw=$('#q').value.trim(); if(!kw) return;
  $('#results').innerHTML='<div class="empty">搜索中…</div>';
  try{
    const sql="SELECT s.name, s.filename, (SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singers FROM songs s WHERE s.deleted_at IS NULL AND (s.name LIKE ? OR s.name_trim LIKE ?) LIMIT 30";
    const r=await fetch('/api/catalog/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sql,args:['%'+kw+'%','%'+kw+'%']})});
    const d=await r.json();
    if(!d.ok){$('#results').innerHTML='<div class="empty">'+esc(d.error||'搜索失败')+'</div>';return;}
    const rows=d.rows||[];
    if(!rows.length){$('#results').innerHTML='<div class="empty">没有找到</div>';return;}
    $('#results').innerHTML=rows.map(row=>{const name=esc(row[0]),fn=esc(row[1]),sg=esc(row[2]||'');
      return '<div class="card"><div><div class="t">'+name+'</div><div class="s">'+sg+'</div></div><button data-f="'+fn+'" data-n="'+name+'" data-s="'+sg+'">点歌</button></div>';}).join('');
  }catch(e){$('#results').innerHTML='<div class="empty">'+esc(e.message)+'</div>';}
}
async function addSong(file,title,singer){
  await fetch('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({file,title,singer})});
  loadQueue();
}
async function loadQueue(){
  try{const d=await (await fetch('/api/queue')).json(); const items=d.items||[];
    $('#qcount').textContent=items.length?('（已点 '+items.length+' 首）'):'';
    $('#queue').innerHTML=items.length?items.map(it=>'<div class="card"><div><div class="t">'+esc(it.title||it.file)+'</div><div class="s">'+esc(it.singer||'')+(it.by?' · '+esc(it.by)+' 点':'')+'</div></div></div>').join(''):'<div class="empty">队列为空</div>';
  }catch(e){}
}
$('#go').onclick=search; $('#q').addEventListener('keydown',e=>{if(e.key==='Enter')search();});
$('#results').addEventListener('click',e=>{const b=e.target.closest('button[data-f]'); if(b) addSong(b.dataset.f,b.dataset.n,b.dataset.s);});
loadQueue(); setInterval(loadQueue,2000);
</script></body></html>
"""


class LanRequestHandler(BaseHTTPRequestHandler):
    server_version = "MaidongLanServer/1.0"
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 60

    # ── 基础 ──────────────────────────────────────────────────────────────

    def log_message(self, format, *args) -> None:  # noqa: A002 - 父类签名
        LOG.debug("%s " + format, self.client_address[0], *args)

    @property
    def app(self) -> LanApp:
        return self.server.app  # type: ignore[attr-defined]

    def _send_bytes(self, body: bytes, status: int, content_type: str, extra: Optional[dict] = None) -> None:
        self._status = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, status, "application/json; charset=utf-8")

    def _error(self, status: int, code: str, message: str) -> None:
        self._send_json({"ok": False, "code": code, "error": message}, status)

    def _client_allowed(self) -> bool:
        """只接受指向 IP 或 localhost 的请求，挡住浏览器里的跨站页面和 DNS 重绑定。"""
        host = (self.headers.get("Host") or "").strip()
        hostname = host.split(":")[0].strip("[]").lower()
        if hostname and hostname != "localhost":
            try:
                ipaddress.ip_address(hostname)
            except ValueError:
                return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and origin != "null":
            parts = urllib.parse.urlsplit(origin)
            if parts.scheme != "http":
                return False
            origin_host = (parts.hostname or "").lower()
            if origin_host != "localhost":
                try:
                    ipaddress.ip_address(origin_host)
                except ValueError:
                    return False
        return True

    def _read_json_object(self) -> Optional[dict]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self._error(413, "BODY_TOO_LARGE", "请求体过大")
            return None
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            self._error(400, "BAD_JSON", "请求体不是合法的 JSON")
            return None
        if not isinstance(payload, dict):
            self._error(400, "BAD_JSON", "请求体必须是 JSON 对象")
            return None
        return payload

    # ── 路由 ──────────────────────────────────────────────────────────────

    def do_GET(self) -> None:
        self._route("GET")

    def do_HEAD(self) -> None:
        self._route("HEAD")

    def do_POST(self) -> None:
        self._route("POST")

    def do_DELETE(self) -> None:
        self._route("DELETE")

    def _route(self, method: str) -> None:
        started = time.monotonic()
        self._status = 0
        try:
            self._handle(method)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 客户端中途断开（例如下载器取消任务）：直接收工，不记错误。
            self.close_connection = True
        except Exception as error:
            LOG.exception("request failed: %s %s", method, self.path)
            try:
                self._error(500, "INTERNAL", "服务内部错误：%s" % error)
            except OSError:
                self.close_connection = True
        finally:
            LOG.info("%s %s -> %d (%d ms)", method, self.path.split("?")[0], self._status,
                     int((time.monotonic() - started) * 1000))

    def _handle(self, method: str) -> None:
        parts = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parts.path)
        if not self._client_allowed():
            return self._error(403, "BAD_ORIGIN", "请求来源无效")
        app = self.app
        if method in ("GET", "HEAD") and path in ("/", "/index.html", "/admin", "/admin/"):
            return self._send_bytes(
                ADMIN_PAGE.encode("utf-8"), 200, "text/html; charset=utf-8",
                {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                            "script-src 'unsafe-inline'; connect-src 'self'; media-src 'self'"},
            )
        if method in ("GET", "HEAD") and path == "/status":
            return self._send_bytes(
                STATUS_PAGE.encode("utf-8"), 200, "text/html; charset=utf-8",
                {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                            "script-src 'unsafe-inline'; connect-src 'self'"},
            )
        if method in ("GET", "HEAD") and path == "/pick":
            return self._send_bytes(
                PICK_PAGE.encode("utf-8"), 200, "text/html; charset=utf-8",
                {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                            "script-src 'unsafe-inline'; connect-src 'self'"},
            )
        if method == "GET" and path in ("/api/ping", "/api/status"):
            return self._send_json(app.info())
        if method == "POST" and path == "/api/catalog/query":
            return self._catalog_query()
        if path == "/api/queue":
            if method == "GET":
                return self._send_json({"ok": True, "items": app.queue.list()})
            if method == "POST":
                return self._queue_add()
            return self._error(405, "METHOD_NOT_ALLOWED", "请使用 GET 或 POST")
        if path == "/api/queue/next" and method == "GET":
            return self._send_json({"ok": True, "item": app.queue.next()})
        if path == "/api/queue/clear" and method == "POST":
            app.queue.clear()
            return self._send_json({"ok": True, "cleared": True})
        if path.startswith("/api/queue/") and path.endswith("/top") and method == "POST":
            item_id = path[len("/api/queue/"):-len("/top")]
            return self._send_json({"ok": True, "moved": app.queue.top(item_id)})
        if path.startswith("/api/queue/") and path.endswith("/done") and method == "POST":
            item_id = path[len("/api/queue/"):-len("/done")]
            return self._send_json({"ok": True, "removed": app.queue.done(item_id)})
        if path.startswith("/api/queue/") and method == "DELETE":
            item_id = path[len("/api/queue/"):]
            return self._send_json({"ok": True, "removed": app.queue.remove(item_id)})
        if path.startswith("/api/songs/") and "/" not in path[len("/api/songs/"):]:
            name = path[len("/api/songs/"):]
            if method == "GET" and valid_name(name):
                return self._send_json(app.store.status(name))
            return self._error(404, "NOT_FOUND", "歌曲不存在")
        if path.startswith("/api/songs/") and path.endswith("/prepare"):
            name = path[len("/api/songs/"):-len("/prepare")]
            return self._prepare(name)
        if path.startswith("/api/songs/") and path.endswith("/cancel"):
            name = path[len("/api/songs/"):-len("/cancel")]
            return self._cancel(name)
        # ── 管理后台（局域网直接访问，不做登录） ──
        if path == "/api/admin/stats" and method == "GET":
            return self._admin_stats()
        if path == "/api/admin/cached" and method == "GET":
            return self._admin_cached()
        if path == "/api/admin/cache-status" and method == "POST":
            return self._admin_cache_status()
        if path == "/api/admin/song/rename" and method == "POST":
            return self._rename_song()
        if path == "/api/admin/song/channel" and method == "POST":
            return self._set_channel()
        if path.startswith("/api/cache/") and method == "DELETE":
            return self._delete_cache(path[len("/api/cache/"):])
        if path == "/api/lists" or path.startswith("/api/lists/"):
            return self._lists(method, path)
        if method in ("GET", "HEAD") and path.startswith("/files/"):
            return self._send_file(method, path[len("/files/"):])
        return self._error(404, "NOT_FOUND", "接口不存在")

    def _catalog_query(self) -> None:
        payload = self._read_json_object()
        if payload is None:
            return
        try:
            columns, rows = self.app.catalog.query(payload.get("sql"), payload.get("args"))
        except QueryError as error:
            return self._error(400, "BAD_SQL", str(error))
        self._send_json({"ok": True, "columns": columns, "rows": rows})

    def _queue_add(self) -> None:
        payload = self._read_json_object()
        if payload is None:
            return
        name = str(payload.get("file") or "").strip()
        if not valid_name(name):
            return self._error(400, "BAD_FILE_NAME", "文件名不合法")
        item = self.app.queue.add(
            name,
            by=str(payload.get("by") or "").strip(),
            title=str(payload.get("title") or "").strip(),
            singer=str(payload.get("singer") or "").strip(),
        )
        self._send_json({"ok": True, "item": item}, 201)

    def _prepare(self, name: str) -> None:
        if self.command != "POST":
            return self._error(405, "METHOD_NOT_ALLOWED", "请使用 POST")
        if not valid_name(name):
            return self._error(400, "BAD_FILE_NAME", "文件名不合法")
        result = self.app.store.prepare(name)
        self._send_json(result, 200 if result.get("status") == "ready" else 202)

    def _cancel(self, name: str) -> None:
        """电视端不再需要这首歌（用户删掉了待下载项）时调用；正在传输的那个分段结束后停止。"""
        if self.command != "POST":
            return self._error(405, "METHOD_NOT_ALLOWED", "请使用 POST")
        if not valid_name(name):
            return self._error(400, "BAD_FILE_NAME", "文件名不合法")
        cancelled = self.app.store.cancel(name)
        result = self.app.store.status(name)
        result["cancelled"] = cancelled
        self._send_json(result)

    # ── 管理后台 ──────────────────────────────────────────────────────────

    def _song_size(self, name: str) -> int:
        try:
            return os.path.getsize(self.app.store.path_for(name))
        except OSError:
            return 0

    def _admin_stats(self) -> None:
        app = self.app
        names = app.store.cached_names()
        payload = app.info()
        payload["cache_count"] = len(names)
        payload["cache_bytes"] = sum(self._song_size(name) for name in names)
        payload["lists"] = app.playlists.summary()
        payload["queue_items"] = app.queue.list()
        self._send_json(payload)

    def _catalog_meta_for(self, files: list) -> dict:
        """按文件名批量查曲库元数据（歌名/歌手），改过名的沿映射回溯原名再查。

        返回 {当前文件名: {"name": 歌名, "singer": 歌手}}；曲库不可用或查不到时为 {}。
        """
        if not files or not self.app.catalog.available():
            return {}
        origins = {}
        if self.app.songmeta:
            origins = self.app.songmeta.origins(files)
        names = sorted({origins.get(name, name) for name in files})
        result = {}
        try:
            for start in range(0, len(names), 500):
                chunk = names[start:start + 500]
                placeholders = ",".join("?" * len(chunk))
                columns, rows = self.app.catalog.query(
                    "SELECT s.filename AS filename, s.name AS name, "
                    "group_concat(sg.name, '、') AS singer "
                    "FROM songs s "
                    "LEFT JOIN song_singer_relations ssr ON ssr.song_id = s.id AND ssr.deleted_at IS NULL "
                    "LEFT JOIN singers sg ON sg.id = ssr.singer_id AND sg.deleted_at IS NULL "
                    "WHERE s.deleted_at IS NULL AND s.filename IN (%s) GROUP BY s.id" % placeholders,
                    chunk,
                )
                if columns[:2] != ["filename", "name"]:
                    return {}
                for row in rows:
                    if not row or not row[0]:
                        continue
                    result[row[0]] = {"name": row[1] or "", "singer": row[2] or ""}
        except Exception:
            return {}
        # 映射回当前文件名：改过名的用曲库原名的结果
        return {name: result[origins.get(name, name)]
                for name in files if result.get(origins.get(name, name))}

    # 卡片时长的纯解析缓存（文件名 -> 毫秒）；进程内有效，重启重算
    _DURATION_CACHE: dict = {}

    def _mp4_duration_ms(self, path: str) -> int:
        """零依赖解析 MP4 的 mvhd box 拿时长（毫秒）；解析失败返回 0。"""
        try:
            with open(path, "rb") as handle:
                data = handle.read(4096)
        except OSError:
            return 0
        index = data.find(b"mvhd")
        if index < 0 or index + 28 > len(data):
            return 0
        try:
            version = data[index + 4]
            if version == 1:
                timescale = int.from_bytes(data[index + 24:index + 28], "big")
                duration = int.from_bytes(data[index + 28:index + 36], "big")
            else:
                timescale = int.from_bytes(data[index + 16:index + 20], "big")
                duration = int.from_bytes(data[index + 20:index + 24], "big")
            if timescale <= 0 or duration <= 0:
                return 0
            return int(duration * 1000 / timescale)
        except (ValueError, struct.error):
            return 0

    def _ffprobe_duration_ms(self, path: str) -> int:
        """MP4 解析失败时用 ffprobe 兜底（MKV 等其它容器）；没有 ffprobe 返回 0。"""
        if not self.app.ffmpeg:
            return 0
        ffprobe = os.path.join(os.path.dirname(self.app.ffmpeg),
                               "ffprobe.exe" if os.name == "nt" else "ffprobe")
        if not os.path.isfile(ffprobe):
            return 0
        try:
            completed = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", path],
                capture_output=True, text=True, timeout=20,
            )
            seconds = float(completed.stdout.strip().splitlines()[0])
            return int(seconds * 1000) if seconds > 0 else 0
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            return 0

    def _duration_of(self, name: str) -> int:
        cached = self._DURATION_CACHE.get(name)
        if cached is not None:
            return cached
        path = self.app.store.path_for(name)
        value = self._mp4_duration_ms(path) if os.path.isfile(path) else 0
        if value == 0:
            value = self._ffprobe_duration_ms(path)
        self._DURATION_CACHE[name] = value
        return value

    def _admin_cached(self) -> None:
        names = self.app.store.cached_names()
        meta = self._catalog_meta_for(names)
        channels = self.app.songmeta.channels() if self.app.songmeta else {}
        converted = self.app.songmeta.converted_set() if self.app.songmeta else set()
        rows = []
        for name in names:
            info = meta.get(name, {})
            display = info.get("name") or os.path.splitext(name)[0]
            path = self.app.store.path_for(name)
            try:
                mtime = os.path.getmtime(path) if os.path.isfile(path) else 0
            except OSError:
                mtime = 0
            rows.append({
                "file": name,
                "size": self._song_size(name),
                "mtime": int(mtime * 1000),
                "duration": self._duration_of(name),
                "name": display,
                "singer": info.get("singer", ""),
                "channel": channels.get(name, "自动"),
                "converted": name in converted,
                "renamed": bool(self.app.songmeta and self.app.songmeta.origin_of(name) != name),
            })
        # 最新下载（文件修改时间）排最前
        rows.sort(key=lambda row: (row["mtime"], row["file"]), reverse=True)
        self._send_json({"ok": True, "files": rows})

    _VALID_CHANNELS = ("自动", "左伴右原", "右伴左原", "全声道")

    def _rename_song(self) -> None:
        """给已缓存歌曲改名：真正重命名磁盘文件（曲库只读，不动 songs 表）。"""
        payload = self._read_json_object()
        if payload is None:
            return
        old = str(payload.get("file") or "").strip()
        new = str(payload.get("name") or "").strip()
        if not valid_name(old) or not valid_name(new):
            return self._error(400, "BAD_FILE_NAME", "新旧文件名不合法")
        if old == new:
            return self._send_json({"ok": True, "file": new, "unchanged": True})
        app = self.app
        old_path = app.store.path_for(old)
        new_path = app.store.path_for(new)
        if not os.path.isfile(old_path):
            return self._error(404, "NOT_FOUND", "没有这首歌的缓存")
        if os.path.exists(new_path):
            return self._error(409, "ALREADY_EXISTS", "新文件名已存在")
        try:
            os.rename(old_path, new_path)
        except OSError as error:
            return self._error(500, "RENAME_FAILED", "改名失败：%s" % error)
        if app.songmeta:
            app.songmeta.record_rename(new, old)
        self._DURATION_CACHE.pop(old, None)  # 新名下次访问时按需重算（内容没变，时长其实相同）
        LOG.info("renamed %s -> %s", old, new)
        self._send_json({"ok": True, "file": new, "origin": old})

    def _set_channel(self) -> None:
        """保存卡片上选的声道模式（自动/左伴右原/右伴左原/全声道）。"""
        payload = self._read_json_object()
        if payload is None:
            return
        name = str(payload.get("file") or "").strip()
        mode = str(payload.get("channel") or "").strip()
        if not valid_name(name):
            return self._error(400, "BAD_FILE_NAME", "文件名不合法")
        if mode not in self._VALID_CHANNELS:
            return self._error(400, "BAD_CHANNEL", "声道模式不合法")
        if not self.app.songmeta:
            return self._error(503, "NO_META_STORE", "元数据存储不可用")
        self.app.songmeta.set_channel(name, mode)
        self._send_json({"ok": True, "file": name, "channel": mode})

    def _admin_cache_status(self) -> None:
        """批量查「这些歌缓存了没有」，只查当前搜索结果那一页，避免整表下发。"""
        payload = self._read_json_object()
        if payload is None:
            return
        files = payload.get("files")
        if not isinstance(files, list):
            return self._error(400, "BAD_REQUEST", "files 必须是数组")
        cached = {}
        for raw in files[:500]:
            name = str(raw or "")
            if not valid_name(name):
                continue
            size = self._song_size(name)
            if size > 0:
                cached[name] = size
        self._send_json({"ok": True, "cached": cached})

    def _delete_cache(self, name: str) -> None:
        if not valid_name(name):
            return self._error(400, "BAD_FILE_NAME", "文件名不合法")
        path = self.app.store.path_for(name)
        if not os.path.isfile(path):
            return self._error(404, "NOT_FOUND", "没有这首歌的缓存")
        try:
            os.remove(path)
        except OSError as error:
            return self._error(500, "DELETE_FAILED", "删除失败：%s" % error)
        if self.app.songmeta:
            self.app.songmeta.remove(name)
        self._DURATION_CACHE.pop(name, None)
        for suffix in (".part", ".decrypted"):
            leftover = path + suffix
            if os.path.isfile(leftover):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
        # 状态以磁盘为准：文件没了，下次查询自然回到 missing，不用清内存。
        self._send_json({"ok": True, "removed": name})

    def _lists(self, method: str, path: str) -> None:
        app = self.app
        rest = [seg for seg in path.split("/") if seg][2:]  # 去掉 /api/lists

        if not rest:
            if method == "GET":
                return self._send_json({"ok": True, "lists": app.playlists.summary()})
            if method == "POST":
                payload = self._read_json_object()
                if payload is None:
                    return
                created = app.playlists.create(str(payload.get("name") or ""))
                if created is None:
                    return self._error(400, "BAD_NAME", "歌单名为空、过长，或歌单数量已满")
                return self._send_json({"ok": True, "list": created}, 201)
            return self._error(405, "METHOD_NOT_ALLOWED", "请使用 GET 或 POST")

        list_id, tail = rest[0], rest[1:]

        if not tail:
            if method == "GET":
                detail = app.playlists.get(list_id)
                if detail is None:
                    return self._error(404, "NOT_FOUND", "歌单不存在")
                return self._send_json({"ok": True, "list": detail})
            if method == "DELETE":
                return self._send_json({"ok": True, "removed": app.playlists.delete(list_id)})
            return self._error(405, "METHOD_NOT_ALLOWED", "请使用 GET 或 DELETE")

        action = tail[0]

        if len(tail) == 1 and action == "rename" and method == "POST":
            payload = self._read_json_object()
            if payload is None:
                return
            renamed = app.playlists.rename(list_id, str(payload.get("name") or ""))
            if renamed is None:
                return self._error(404, "NOT_FOUND", "歌单不存在或新名称为空")
            return self._send_json({"ok": True, "list": renamed})

        if len(tail) == 1 and action == "enqueue" and method == "POST":
            detail = app.playlists.get(list_id)
            if detail is None:
                return self._error(404, "NOT_FOUND", "歌单不存在")
            for item in detail["items"]:
                app.queue.add(item["file"], by="歌单·" + detail["name"],
                              title=str(item.get("title") or ""),
                              singer=str(item.get("singer") or ""))
            return self._send_json({"ok": True, "queued": len(detail["items"])})

        if len(tail) == 1 and action == "items" and method == "POST":
            payload = self._read_json_object()
            if payload is None:
                return
            name = str(payload.get("file") or "").strip()
            if not valid_name(name):
                return self._error(400, "BAD_FILE_NAME", "文件名不合法")
            added = app.playlists.add_item(
                list_id, name,
                title=str(payload.get("title") or ""),
                singer=str(payload.get("singer") or ""),
            )
            if added is None:
                return self._error(409, "DUPLICATE_OR_FULL", "歌单不存在、歌曲已在歌单内或已达上限")
            return self._send_json({"ok": True, "item": added}, 201)

        if len(tail) == 2 and action == "items" and method == "DELETE":
            return self._send_json({"ok": True, "removed": app.playlists.remove_item(list_id, tail[1])})

        return self._error(404, "NOT_FOUND", "歌单接口不存在")

    # ── 文件服务 ──────────────────────────────────────────────────────────

    def _send_file(self, method: str, name: str) -> None:
        if not valid_name(name):
            return self._error(404, "NOT_FOUND", "文件不存在")
        path = self.app.store.path_for(name)
        if not os.path.isfile(path):
            return self._error(404, "NOT_FOUND", "文件不存在")
        size = os.path.getsize(path)
        try:
            byte_range = parse_range(self.headers.get("Range"), size)
        except (RangeNotSatisfiable, ValueError):
            return self._send_bytes(b"", 416, "application/json; charset=utf-8",
                                    {"Content-Range": "bytes */%d" % size})
        start, end = byte_range if byte_range else (0, size - 1)
        length = end - start + 1 if size > 0 else 0
        content_type = CONTENT_TYPES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
        # 下载后已转成 MP4 容器的文件（仍保留 .ts 名）：按真实内容给 MIME，浏览器 <video> 才能播
        if (content_type == "video/mp2t" and self.app.songmeta
                and self.app.songmeta.is_converted(name)):
            content_type = "video/mp4"
        extra = {"Accept-Ranges": "bytes"}
        if byte_range:
            extra["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
        self._status = 206 if byte_range else 200
        self.send_response(self._status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        for header, value in extra.items():
            self.send_header(header, value)
        self.end_headers()
        if method == "HEAD" or length == 0:
            return
        with open(path, "rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                block = handle.read(min(FILE_CHUNK, remaining))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)


class LanHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 上 SO_REUSEADDR 会让两个进程绑到同一端口而不报错，这里关掉以便发现"已在运行"。
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, app: LanApp) -> None:
        super().__init__(address, LanRequestHandler)
        self.app = app
