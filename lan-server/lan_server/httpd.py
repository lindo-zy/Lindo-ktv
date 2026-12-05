"""HTTP 接口：曲库查询、歌曲状态与准备下载、Range 文件服务、状态页。"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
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
                 playlists: Playlists, name: str, version: str) -> None:
        self.config = config
        self.catalog = catalog
        self.store = store
        self.queue = queue
        self.playlists = playlists
        self.name = name
        self.version = version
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
<style>
body{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#17052f;color:#eee;margin:0;padding:24px}
h1{font-size:22px;margin:0 0 4px} .muted{color:#b9a8d6;font-size:14px}
.card{background:rgba(255,255,255,.07);border-radius:12px;padding:16px 20px;margin-top:16px}
table{border-collapse:collapse;width:100%} td,th{padding:6px 10px;text-align:left;font-size:14px}
.bar{background:#39215f;border-radius:8px;height:10px;width:180px;display:inline-block;vertical-align:middle}
.bar i{display:block;height:10px;border-radius:8px;background:#9c4dff}
code{background:rgba(0,0,0,.35);padding:2px 6px;border-radius:4px}
</style></head><body>
<h1>麦动 KTV 局域网点歌服务</h1>
<div class="muted">电视端：设置 → 局域网点歌 → 开启 → 搜索电脑上的服务。</div>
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


ADMIN_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>麦动 KTV 后台</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
*{box-sizing:border-box}
body{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#17052f;color:#eee;margin:0;padding:18px 22px}
header{display:flex;align-items:baseline;gap:12px;margin-bottom:14px}
h1{font-size:20px;margin:0}
.hint{color:#a99bc9;font-size:13px}
nav{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap}
nav button{background:#3a2463;color:#d9cff2;border:0;border-radius:8px;padding:9px 18px;font-size:15px;cursor:pointer}
nav button.on{background:#8b5cf6;color:#fff}
section{display:none} section.on{display:block}
.row{display:flex;gap:8px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
input,select{background:#1f1138;color:#eee;border:1px solid #4a2f78;border-radius:8px;padding:9px 10px;font-size:14px}
input[type=text]{flex:1;min-width:180px}
button.b{background:#8b5cf6;color:#fff;border:0;border-radius:8px;padding:9px 16px;font-size:14px;cursor:pointer}
button.g{background:#3a2463;color:#e6dcff;border:0;border-radius:8px;padding:9px 16px;font-size:14px;cursor:pointer}
button.d{background:#7f1d1d;color:#fecaca;border:0;border-radius:8px;padding:9px 16px;font-size:14px;cursor:pointer}
button.x{padding:4px 10px;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;text-align:left;border-bottom:1px solid #2c1a4d}
th{color:#b9a8d6;font-weight:500;font-size:12px}
tr:hover td{background:#20113a}
.card{background:#1f1138;border:1px solid #3f2568;border-radius:10px;padding:14px 16px;margin-bottom:12px}
.tag{display:inline-block;padding:1px 7px;border-radius:6px;font-size:12px}
.tag.ok{background:#065f46;color:#a7f3d0}
.tag.no{background:#3a2463;color:#c4b5fd}
.bar{background:#39215f;border-radius:6px;height:8px;width:110px;display:inline-block;vertical-align:middle;overflow:hidden}
.bar i{display:block;height:8px;background:#9c4dff}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}
.kpi{background:#1f1138;border:1px solid #3f2568;border-radius:10px;padding:12px 14px;font-size:13px;color:#b9a8d6}
.kpi b{display:block;font-size:22px;margin-top:4px;color:#eee}
.two{display:grid;grid-template-columns:250px 1fr;gap:14px}
.lists .item{padding:9px 11px;border-radius:8px;cursor:pointer;margin-bottom:4px;background:#241341;font-size:14px}
.lists .item.on{background:#5b21b6}
.empty{color:#a99bc9;font-size:13px;padding:10px}
code{background:#0f0620;padding:1px 5px;border-radius:4px;font-size:12px}
</style></head><body>
<header><h1>麦动 KTV 后台</h1><span class="hint">局域网直接访问 · 无需登录</span><span class="hint" id="msg" style="margin-left:auto"></span></header>
<nav>
<button data-tab="search" class="on">搜歌</button>
<button data-tab="download">下载管理</button>
<button data-tab="lists">歌单与队列</button>
<button data-tab="catalog">曲库</button>
</nav>

<section id="search" class="on">
<div class="row">
<select id="stype"><option value="name">歌名</option><option value="singer">歌手</option><option value="file">文件名</option></select>
<input type="text" id="q" placeholder="输入关键字后回车">
<button class="b" id="go">搜索</button>
<span class="hint" id="sres"></span>
</div>
<div class="row">
<button class="g" id="selall">全选</button>
<button class="b" id="batchdl">批量下歌</button>
<button class="g" id="batchq">批量点歌</button>
<select id="addsel"><option value="">加入歌单…</option></select>
<span class="hint">下歌 = 提前下到电脑缓存；点歌 = 加入点歌队列</span>
</div>
<table id="stbl"><thead><tr><th style="width:30px"></th><th>歌名</th><th>歌手</th><th>文件名</th><th>缓存</th><th style="width:170px">操作</th></tr></thead>
<tbody><tr><td colspan="6" class="empty">输入关键字搜索曲库</td></tr></tbody></table>
</section>

<section id="download">
<div class="grid">
<div class="kpi">下载中<b id="kActive">0</b></div>
<div class="kpi">已缓存<b id="kCached">0</b></div>
<div class="kpi">缓存占用<b id="kBytes">-</b></div>
<div class="kpi">队列<b id="kQueue">0</b></div>
</div>
<div class="card"><div class="row" style="margin:0"><b style="font-size:15px">正在下载</b><span class="hint">单线程排队，前面的下完才轮到下一首</span></div><div id="active"><div class="empty">没有正在下载的歌曲</div></div></div>
<div class="card"><div class="row" style="margin:0 0 8px"><b style="font-size:15px">已缓存</b><input type="text" id="cfilter" placeholder="过滤文件名" style="max-width:220px;flex:0"><button class="g" id="crefresh">刷新</button></div><div id="cached"><div class="empty">加载中…</div></div></div>
</section>

<section id="lists">
<div class="two">
<div class="card lists">
<div class="row" style="margin:0 0 8px"><b style="font-size:15px">我的歌单</b></div>
<div class="row" style="margin:0 0 10px"><input type="text" id="newlist" placeholder="新歌单名" style="min-width:0"><button class="b x" id="mklist">新建</button></div>
<div id="listbox"><div class="empty">还没有歌单</div></div>
</div>
<div class="card">
<div class="row" style="margin:0 0 10px"><b style="font-size:15px" id="ltitle">未选择歌单</b>
<button class="g x" id="lrename">改名</button><button class="d x" id="ldel">删除歌单</button><button class="b x" id="lenq">整单推入队列</button></div>
<div id="ldetail"><div class="empty">左侧选一个歌单</div></div>
</div>
</div>
<div class="card">
<div class="row" style="margin:0 0 8px"><b style="font-size:15px">当前点歌队列</b><span class="hint" id="qhint"></span><button class="d x" id="qclear">清空</button></div>
<div id="queue"><div class="empty">队列为空</div></div>
</div>
</section>

<section id="catalog">
<div class="grid">
<div class="kpi">曲库歌曲<b id="cSongs">-</b></div>
<div class="kpi">曲库歌手<b id="cSingers">-</b></div>
<div class="kpi">已缓存<b id="cCached">0</b></div>
<div class="kpi">缓存占用<b id="cBytes">-</b></div>
</div>
<div class="card"><b style="font-size:15px">曲库信息</b><div id="cinfo" class="hint" style="margin-top:8px">-</div></div>
<div class="card"><div class="row" style="margin:0 0 8px"><b style="font-size:15px">缓存清理</b><button class="g x" id="cfresh2">刷新</button><span class="hint">按占用从大到小；删掉后电视再点会自动重新下载</span></div><div id="cbig"></div></div>
</section>

<script>
const $=s=>document.querySelector(s), $$=s=>Array.prototype.slice.call(document.querySelectorAll(s));
let tab='search', results=[], cachedMap={}, lists=[], curList=null, stats={};
function esc(v){return String(v==null?'':v).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function sz(n){n=Number(n)||0;if(n>=1073741824)return (n/1073741824).toFixed(1)+' GB';if(n>=1048576)return (n/1048576).toFixed(1)+' MB';if(n>=1024)return (n/1024).toFixed(0)+' KB';return n+' B';}
let msgTimer=0;
function flash(t){$('#msg').textContent=t;clearTimeout(msgTimer);msgTimer=setTimeout(function(){$('#msg').textContent='';},3500);}
async function api(path,opt){
  const r=await fetch(path,opt||{});
  let d; try{d=await r.json();}catch(e){throw new Error('服务返回了非 JSON 内容');}
  if(!d.ok) throw new Error(d.error||('HTTP '+r.status));
  return d;
}
function postJSON(path,body){return api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body||{})});}

const SQL={
name:"SELECT s.name,s.filename,(SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singers FROM songs s WHERE s.deleted_at IS NULL AND s.name LIKE ? LIMIT 60",
file:"SELECT s.name,s.filename,(SELECT group_concat(sg.name,'、') FROM song_singer_relations ssr INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE ssr.song_id=s.id) AS singers FROM songs s WHERE s.deleted_at IS NULL AND s.filename LIKE ? LIMIT 60",
singer:"SELECT DISTINCT s.name,s.filename,(SELECT group_concat(sg2.name,'、') FROM song_singer_relations ssr2 INNER JOIN singers sg2 ON sg2.id=ssr2.singer_id WHERE ssr2.song_id=s.id) AS singers FROM songs s INNER JOIN song_singer_relations ssr ON ssr.song_id=s.id INNER JOIN singers sg ON sg.id=ssr.singer_id WHERE s.deleted_at IS NULL AND sg.name LIKE ? LIMIT 60"
};

async function search(){
  const kw=$('#q').value.trim(); if(!kw){flash('先输入关键字');return;}
  $('#sres').textContent='搜索中…';
  try{
    const d=await api('/api/catalog/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sql:SQL[$('#stype').value],args:['%'+kw+'%']})});
    results=(d.rows||[]).map(function(r){return {name:r[0],file:r[1],singer:r[2]||''};});
    if(!results.length){$('#sres').textContent='没有找到';$('#stbl tbody').innerHTML='<tr><td colspan="6" class="empty">没有找到相关歌曲</td></tr>';return;}
    const cs=await api('/api/admin/cache-status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({files:results.map(function(x){return x.file;})})});
    cachedMap=cs.cached||{};
    $('#sres').textContent='共 '+results.length+' 首';
    renderResults();
  }catch(e){$('#sres').textContent='搜索失败：'+e.message;}
}
function renderResults(){
  $('#stbl tbody').innerHTML=results.map(function(x,i){
    const c=cachedMap[x.file];
    return '<tr><td><input type="checkbox" class="pick" data-i="'+i+'"></td>'+
    '<td>'+esc(x.name)+'</td><td class="hint">'+esc(x.singer)+'</td><td><code>'+esc(x.file)+'</code></td>'+
    '<td>'+(c?'<span class="tag ok">已缓存 '+sz(c)+'</span>':'<span class="tag no">未缓存</span>')+'</td>'+
    '<td><button class="g x" data-dl="'+i+'">下歌</button> <button class="b x" data-q="'+i+'">点歌</button> <button class="g x" data-add="'+i+'">+歌单</button></td></tr>';
  }).join('');
}
function picked(){return $$('#stbl .pick:checked').map(function(cb){return results[Number(cb.dataset.i)];}).filter(Boolean);}

async function downloadOne(file){
  try{await api('/api/songs/'+encodeURIComponent(file)+'/prepare',{method:'POST'});return true;}catch(e){return false;}
}
async function queueOne(it){
  try{await postJSON('/api/queue',{file:it.file,title:it.name,singer:it.singer,by:'后台'});return true;}catch(e){return false;}
}
async function batchDownload(){
  const items=picked(); if(!items.length){flash('先勾选歌曲');return;}
  flash('正在提交 '+items.length+' 首下载…');
  let ok=0; for(const it of items){ if(await downloadOne(it.file)) ok++; }
  flash('已提交 '+ok+' / '+items.length+' 首下载');
  loadDownload(); loadCached();
}
async function batchQueue(){
  const items=picked(); if(!items.length){flash('先勾选歌曲');return;}
  let ok=0; for(const it of items){ if(await queueOne(it)) ok++; }
  flash('已点歌 '+ok+' / '+items.length+' 首');
  loadDownload();
}

async function loadDownload(){
  try{
    const d=await api('/api/admin/stats'); stats=d;
    $('#kActive').textContent=(d.downloading||[]).length;
    $('#kCached').textContent=d.cache_count||0;
    $('#kBytes').textContent=sz(d.cache_bytes);
    $('#kQueue').textContent=d.queue||0;
    const c=d.catalog||{};
    $('#cSongs').textContent=c.available?c.songs:'-';
    $('#cSingers').textContent=c.available?c.singers:'-';
    $('#cCached').textContent=d.cache_count||0;
    $('#cBytes').textContent=sz(d.cache_bytes);
    $('#cinfo').innerHTML='曲库：'+(c.available?'可用':'不可用')+'<br>路径：'+esc(c.path||'-')+'<br>缓存目录：'+esc(d.songs_dir||'-')+'<br>服务：'+esc(d.name||'')+' v'+esc(d.version||'');
    const act=d.downloading||[];
    $('#active').innerHTML=act.length?act.map(function(s){
      return '<div class="card" style="margin:8px 0;padding:10px 12px"><code>'+esc(s.file)+'</code> '+
        '<span class="bar"><i style="width:'+Math.max(0,Math.min(100,s.progress||0))+'%"></i></span> '+(s.progress||0)+'% '+
        '<span class="hint">'+sz(s.received)+' / '+sz(s.total)+'</span>'+
        (s.error?' <span class="tag no">'+esc(s.error)+'</span>':'')+
        ' <button class="d x" data-cancel="'+esc(s.file)+'">取消</button></div>';
    }).join(''):'<div class="empty">没有正在下载的歌曲</div>';
  }catch(e){flash('状态读取失败：'+e.message);}
}
async function loadCached(){
  try{
    const d=await api('/api/admin/cached');
    const kw=($('#cfilter').value||'').trim().toLowerCase();
    const rows=(d.files||[]).filter(function(f){return !kw||f.file.toLowerCase().indexOf(kw)>=0;});
    const html=rows.length?('<table><thead><tr><th>文件</th><th>大小</th><th style="width:80px"></th></tr></thead><tbody>'+
      rows.slice(0,300).map(function(f){return '<tr><td><code>'+esc(f.file)+'</code></td><td class="hint">'+sz(f.size)+'</td><td><button class="d x" data-del="'+esc(f.file)+'">删除</button></td></tr>';}).join('')+
      '</tbody></table>'+(rows.length>300?'<div class="hint" style="padding:8px">仅显示前 300 条，共 '+rows.length+' 首（用过滤框缩小范围）</div>':'')):'<div class="empty">没有已缓存的歌曲</div>';
    $('#cached').innerHTML=html;
    $('#cbig').innerHTML=rows.length?('<table><thead><tr><th>文件</th><th>大小</th><th style="width:80px"></th></tr></thead><tbody>'+
      rows.slice(0,15).map(function(f){return '<tr><td><code>'+esc(f.file)+'</code></td><td class="hint">'+sz(f.size)+'</td><td><button class="d x" data-del="'+esc(f.file)+'">删除</button></td></tr>';}).join('')+'</tbody></table>'):'<div class="empty">没有已缓存的歌曲</div>';
  }catch(e){$('#cached').innerHTML='<div class="empty">读取失败：'+esc(e.message)+'</div>';}
}

async function loadLists(){
  try{
    const d=await api('/api/lists'); lists=d.lists||[];
    $('#listbox').innerHTML=lists.length?lists.map(function(l){
      return '<div class="item'+(l.id===curList?' on':'')+'" data-list="'+esc(l.id)+'">'+esc(l.name)+' <span class="hint">'+l.count+' 首</span></div>';
    }).join(''):'<div class="empty">还没有歌单</div>';
    $('#addsel').innerHTML='<option value="">加入歌单…</option>'+lists.map(function(l){return '<option value="'+esc(l.id)+'">'+esc(l.name)+'</option>';}).join('');
  }catch(e){$('#listbox').innerHTML='<div class="empty">读取失败：'+esc(e.message)+'</div>';}
}
async function selectList(id){
  curList=id;
  try{
    const d=await api('/api/lists/'+encodeURIComponent(id));
    const l=d.list; $('#ltitle').textContent=l.name;
    $('#ldetail').innerHTML=l.items.length?('<table><thead><tr><th>歌名</th><th>歌手</th><th>文件</th><th style="width:150px"></th></tr></thead><tbody>'+
      l.items.map(function(it){
        return '<tr><td>'+esc(it.title||'-')+'</td><td class="hint">'+esc(it.singer||'')+'</td><td><code>'+esc(it.file)+'</code></td>'+
        '<td><button class="g x" data-ldl="'+esc(it.file)+'">下歌</button> <button class="d x" data-lrm="'+esc(it.file)+'">移除</button></td></tr>';
      }).join('')+'</tbody></table>'):'<div class="empty">歌单还是空的：到上面搜歌，选中歌单后点「+歌单」</div>';
    loadLists();
  }catch(e){flash('读取歌单失败：'+e.message);}
}

async function loadQueue(){
  try{
    const d=await api('/api/queue'); const items=d.items||[];
    $('#qhint').textContent=items.length?('共 '+items.length+' 首，电视播完自动出队'):'';
    $('#queue').innerHTML=items.length?items.map(function(it,i){
      return '<div class="card" style="margin:6px 0;padding:9px 12px;display:flex;align-items:center;gap:10px">'+
        '<span class="hint" style="min-width:26px">'+(i+1)+'.</span>'+
        '<span style="flex:1">'+esc(it.title||it.file)+' <span class="hint">'+esc(it.singer||'')+(it.by?' · '+esc(it.by):'')+'</span></span>'+
        '<button class="g x" data-top="'+esc(it.id)+'">置顶</button>'+
        '<button class="d x" data-qrm="'+esc(it.id)+'">删除</button></div>';
    }).join(''):'<div class="empty">队列为空</div>';
  }catch(e){}
}

$$('nav button').forEach(function(b){b.onclick=function(){
  tab=b.dataset.tab;
  $$('nav button').forEach(function(x){x.classList.toggle('on',x===b);});
  $$('section').forEach(function(s){s.classList.toggle('on',s.id===tab);});
  if(tab==='download'){loadDownload();loadCached();}
  if(tab==='lists'){loadLists();loadQueue();}
  if(tab==='catalog'){loadDownload();loadCached();}
};});

$('#go').onclick=search;
$('#q').addEventListener('keydown',function(e){if(e.key==='Enter')search();});
$('#selall').onclick=function(){const cbs=$$('#stbl .pick');const on=cbs.some(function(c){return !c.checked;});cbs.forEach(function(c){c.checked=on;});};
$('#batchdl').onclick=batchDownload;
$('#batchq').onclick=batchQueue;
$('#stbl tbody').addEventListener('click',async function(e){
  const b=e.target.closest('button'); if(!b) return;
  const i=Number(b.dataset.dl||b.dataset.q||b.dataset.add);
  const it=results[i]; if(!it) return;
  if(b.dataset.dl!==undefined){flash('下歌中…');flash(await downloadOne(it.file)?'已加入下载队列':'提交失败');loadDownload();}
  else if(b.dataset.q!==undefined){flash(await queueOne(it)?'已点歌':'点歌失败');loadDownload();}
  else if(b.dataset.add!==undefined){
    const lid=$('#addsel').value; if(!lid){flash('先在右侧选择要加入的歌单');return;}
    try{await postJSON('/api/lists/'+encodeURIComponent(lid)+'/items',{file:it.file,title:it.name,singer:it.singer});flash('已加入歌单');if(curList===lid)selectList(lid);}
    catch(err){flash('加入失败：'+err.message);}
  }
});
$('#crefresh').onclick=loadCached;
$('#cfilter').addEventListener('input',loadCached);
$('#cached').addEventListener('click',function(e){const b=e.target.closest('button[data-del]');if(b)delCache(b.dataset.del);});
$('#cbig').addEventListener('click',function(e){const b=e.target.closest('button[data-del]');if(b)delCache(b.dataset.del);});
$('#active').addEventListener('click',async function(e){
  const b=e.target.closest('button[data-cancel]'); if(!b) return;
  try{await api('/api/songs/'+encodeURIComponent(b.dataset.cancel)+'/cancel',{method:'POST'});flash('已取消');loadDownload();}catch(err){flash('取消失败：'+err.message);}
});
async function delCache(file){
  if(!confirm('删除缓存：'+file+'\\n删除后电视再点这首歌会重新下载。')) return;
  try{await api('/api/cache/'+encodeURIComponent(file),{method:'DELETE'});flash('已删除缓存');loadDownload();loadCached();}
  catch(e){flash('删除失败：'+e.message);}
}
$('#mklist').onclick=async function(){
  const name=$('#newlist').value.trim(); if(!name){flash('输入歌单名');return;}
  try{const d=await postJSON('/api/lists',{name:name});$('#newlist').value='';await loadLists();selectList(d.list.id);flash('已创建');}
  catch(e){flash('创建失败：'+e.message);}
};
$('#listbox').addEventListener('click',function(e){const it=e.target.closest('.item');if(it)selectList(it.dataset.list);});
$('#ldetail').addEventListener('click',async function(e){
  const b=e.target.closest('button'); if(!b||!curList) return;
  if(b.dataset.ldl!==undefined){flash(await downloadOne(b.dataset.ldl)?'已加入下载队列':'提交失败');loadDownload();}
  if(b.dataset.lrm!==undefined){
    try{await api('/api/lists/'+encodeURIComponent(curList)+'/items/'+encodeURIComponent(b.dataset.lrm),{method:'DELETE'});selectList(curList);}
    catch(err){flash('移除失败：'+err.message);}
  }
});
$('#lrename').onclick=async function(){
  if(!curList){flash('先选歌单');return;}
  const cur=(lists.filter(function(l){return l.id===curList;})[0]||{}).name||'';
  const name=prompt('歌单新名称',cur); if(!name) return;
  try{await postJSON('/api/lists/'+encodeURIComponent(curList)+'/rename',{name:name});await selectList(curList);flash('已改名');}
  catch(e){flash('改名失败：'+e.message);}
};
$('#ldel').onclick=async function(){
  if(!curList){flash('先选歌单');return;}
  if(!confirm('删除这个歌单？（只删歌单，不删歌曲缓存）')) return;
  try{await api('/api/lists/'+encodeURIComponent(curList),{method:'DELETE'});curList=null;$('#ltitle').textContent='未选择歌单';$('#ldetail').innerHTML='<div class="empty">左侧选一个歌单</div>';await loadLists();flash('已删除歌单');}
  catch(e){flash('删除失败：'+e.message);}
};
$('#lenq').onclick=async function(){
  if(!curList){flash('先选歌单');return;}
  try{const d=await postJSON('/api/lists/'+encodeURIComponent(curList)+'/enqueue');flash('已推入队列 '+d.queued+' 首');loadQueue();loadDownload();}
  catch(e){flash('推入失败：'+e.message);}
};
$('#queue').addEventListener('click',async function(e){
  const b=e.target.closest('button'); if(!b) return;
  if(b.dataset.top!==undefined){try{await api('/api/queue/'+encodeURIComponent(b.dataset.top)+'/top',{method:'POST'});loadQueue();}catch(err){flash('置顶失败');}}
  if(b.dataset.qrm!==undefined){try{await api('/api/queue/'+encodeURIComponent(b.dataset.qrm),{method:'DELETE'});loadQueue();}catch(err){flash('删除失败');}}
});
$('#qclear').onclick=async function(){
  if(!confirm('清空整个点歌队列？')) return;
  try{await postJSON('/api/queue/clear');loadQueue();flash('已清空');}catch(e){flash('清空失败：'+e.message);}
};
$('#cfresh2').onclick=loadCached;

loadDownload(); loadCached(); loadLists();
setInterval(function(){if(tab==='download'||tab==='catalog'){loadDownload();}},3000);
setInterval(function(){if(tab==='lists'){loadQueue();}},3000);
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
        if method in ("GET", "HEAD") and path in ("/", "/index.html"):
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
        if method in ("GET", "HEAD") and path in ("/admin", "/admin/"):
            return self._send_bytes(
                ADMIN_PAGE.encode("utf-8"), 200, "text/html; charset=utf-8",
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

    def _admin_cached(self) -> None:
        rows = [{"file": name, "size": self._song_size(name)}
                for name in self.app.store.cached_names()]
        rows.sort(key=lambda row: row["size"], reverse=True)
        self._send_json({"ok": True, "files": rows})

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
