"""管理后台页面：白色主题的单页后台。

功能：搜歌（批量下歌 / 点歌 / 加歌单）、下载管理、歌单与队列、曲库统计与清理。
沿用「零依赖、单文件内嵌」的做法：纯 HTML + 内联 CSS/JS，不引用任何外部资源，
所以能直接塞进 Content-Security-Policy: default-src 'none' 的严格策略里。
"""

ADMIN_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>麦动 KTV 后台</title>
<style>
:root{
--bg:#f5f6f8;--card:#fff;--line:#e7e9ee;--line2:#d9dce4;
--text:#16181d;--sub:#6b7280;--brand:#6d28d9;--brand-h:#5b21b6;--brand-soft:#f4f0ff;
--ok:#15803d;--ok-bg:#e9f8ef;--bad:#b91c1c;--bad-bg:#fdeeee;--warn:#b45309;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:400 14px/1.55 system-ui,-apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1,h2,h3,p{margin:0}
button{font-family:inherit}
header{background:var(--card);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:10}
.bar{height:58px;padding:0 24px;display:flex;align-items:center;gap:12px;max-width:1200px;margin:0 auto}
.logo{width:30px;height:30px;border-radius:9px;background:var(--brand);color:#fff;
display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:500;flex:none}
.brand{display:flex;align-items:center;gap:10px;font-size:15px;font-weight:500;letter-spacing:.2px}
.conn{margin-left:auto;display:flex;align-items:center;gap:7px;font-size:12.5px;color:var(--sub)}
.conn-dot{width:7px;height:7px;border-radius:50%;background:#c3c7d1}
.conn-dot.on{background:#22c55e;box-shadow:0 0 0 3px rgba(34,197,94,.14)}
.conn-dot.off{background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.12)}
.toast{font-size:12.5px;color:var(--brand);background:var(--brand-soft);
padding:4px 10px;border-radius:999px;opacity:0;transition:opacity .2s;white-space:nowrap}
.toast.show{opacity:1}
.tabs{max-width:1200px;margin:0 auto;padding:0 24px;display:flex;gap:2px}
.tab{appearance:none;background:none;border:0;border-bottom:2px solid transparent;
padding:11px 14px 12px;font-size:13.5px;color:var(--sub);cursor:pointer;transition:color .15s}
.tab:hover{color:var(--text)}
.tab.on{color:var(--brand);border-bottom-color:var(--brand);font-weight:500}
main{max-width:1200px;margin:0 auto;padding:20px 24px 48px}
.page{display:none}.page.on{display:block}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:16px 18px;margin-bottom:16px}
.card-head{display:flex;align-items:center;gap:10px;margin-bottom:14px;flex-wrap:wrap}
.card-head h2{font-size:13.5px;font-weight:500}
.head-tools{margin-left:auto;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.hint{color:var(--sub);font-size:12.5px}
.btn{height:34px;padding:0 14px;border-radius:8px;border:1px solid var(--line2);background:#fff;
color:var(--text);font-size:13.5px;cursor:pointer;transition:background .15s,border-color .15s}
.btn:hover{background:#f7f8fa;border-color:#c9ced9}
.btn:active{transform:translateY(.5px)}
.btn.primary{background:var(--brand);border-color:var(--brand);color:#fff}
.btn.primary:hover{background:var(--brand-h);border-color:var(--brand-h)}
.btn.danger{color:var(--bad);border-color:#f0cfcf}
.btn.danger:hover{background:var(--bad-bg)}
.btn.sm{height:28px;padding:0 10px;font-size:12.5px;border-radius:6px}
input[type=text],select{height:36px;border:1px solid var(--line2);border-radius:8px;
padding:0 12px;font-size:13.5px;background:#fff;color:var(--text);font-family:inherit}
input[type=text]::placeholder{color:#a2a8b4}
input[type=text]:focus,select:focus{outline:none;border-color:var(--brand);
box-shadow:0 0 0 3px rgba(109,40,217,.12)}
.searchrow{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.searchrow select{width:104px;flex:none}
.input-wrap{position:relative;flex:1;min-width:220px}
.input-wrap svg{position:absolute;left:11px;top:50%;transform:translateY(-50%);
width:16px;height:16px;color:#9aa0ac;pointer-events:none}
.input-wrap input{width:100%;padding-left:34px}
.toolrow{display:flex;align-items:center;gap:8px;margin-top:12px;flex-wrap:wrap}
.toolrow .spacer{flex:1}
.toolrow select{height:34px}
.chk{display:inline-flex;align-items:center;gap:7px;font-size:13px;color:var(--sub);cursor:pointer;
padding:0 4px}
.chk input{width:15px;height:15px;accent-color:var(--brand);cursor:pointer}
.tablewrap{margin-top:6px;overflow-x:auto}
table{width:100%;border-collapse:separate;border-spacing:0}
th{font-size:12px;font-weight:500;color:var(--sub);text-align:left;
padding:9px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:10px;border-bottom:1px solid #f1f2f5;font-size:13.5px;vertical-align:middle}
tbody tr:last-child td{border-bottom:0}
tbody tr:hover td{background:#fafbfc}
td.strong{font-weight:500}
td.sub{color:var(--sub)}
.col-check{width:34px}
.col-act{white-space:nowrap}
.col-act .btn+.btn{margin-left:6px}
code{font-family:ui-monospace,Consolas,"Courier New",monospace;font-size:12px;
background:#f3f4f7;color:#3f4450;padding:2px 6px;border-radius:5px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:2px 9px;border-radius:999px;font-size:12px}
.pill::before{content:'';width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
.pill.ok{background:var(--ok-bg);color:var(--ok)}
.pill.no{background:#f1f2f5;color:var(--sub)}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px 16px;display:flex;align-items:center;gap:12px}
.kpi-ic{width:36px;height:36px;border-radius:10px;display:flex;align-items:center;justify-content:center;flex:none}
.kpi-ic svg{width:18px;height:18px}
.i1{background:#eef2ff;color:#4f46e5}
.i2{background:var(--ok-bg);color:var(--ok)}
.i3{background:#fdf3e3;color:var(--warn)}
.i4{background:var(--brand-soft);color:var(--brand)}
.kpi-l{display:block;font-size:12.5px;color:var(--sub)}
.kpi b{font-size:22px;font-weight:500;line-height:1.25}
.dl-row{display:flex;align-items:center;gap:12px;padding:11px 0;border-bottom:1px solid #f1f2f5}
.dl-row:last-child{border-bottom:0}
.dl-main{flex:1;min-width:0;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.dl-main code{max-width:38%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.progress{height:6px;background:#eef0f4;border-radius:999px;overflow:hidden;flex:1;min-width:90px}
.progress i{display:block;height:100%;background:var(--brand);border-radius:999px}
.pct{font-size:12.5px;color:var(--sub);min-width:34px;text-align:right}
.split{display:grid;grid-template-columns:264px 1fr;gap:16px;align-items:start}
.newlist{display:flex;gap:8px;margin-bottom:12px}
.newlist input{flex:1;min-width:0;height:34px}
.list-item{display:flex;align-items:center;gap:8px;padding:9px 11px;border-radius:8px;
cursor:pointer;font-size:13.5px;transition:background .12s}
.list-item:hover{background:#f7f8fa}
.list-item.on{background:var(--brand-soft);color:var(--brand);font-weight:500}
.list-item .count{margin-left:auto;font-size:12px;color:var(--sub)}
.list-item.on .count{color:var(--brand)}
.q-row{display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid #f1f2f5}
.q-row:last-child{border-bottom:0}
.q-idx{width:24px;flex:none;color:#a2a8b4;font-size:12.5px;font-variant-numeric:tabular-nums}
.q-main{flex:1;min-width:0}
.q-main .t{font-size:13.5px}
.q-main .s{font-size:12.5px;color:var(--sub)}
.empty{text-align:center;padding:32px 12px;color:var(--sub)}
.empty svg{width:30px;height:30px;color:#c9ced9;margin-bottom:8px}
.empty p{font-size:13px}
.info-list{display:grid;grid-template-columns:78px 1fr;gap:7px 14px;font-size:13px}
.info-list dt{color:var(--sub)}
.info-list dd{margin:0;word-break:break-all}
@media (max-width:900px){
.kpis{grid-template-columns:repeat(2,1fr)}
.split{grid-template-columns:1fr}
}
</style></head><body>
<header>
<div class="bar">
<div class="brand"><span class="logo">麦</span>麦动 KTV 后台</div>
<div class="toast" id="msg"></div>
<div class="conn"><span class="conn-dot" id="connDot"></span><span id="connText">连接中…</span></div>
</div>
<nav class="tabs">
<button class="tab on" data-tab="search">搜歌</button>
<button class="tab" data-tab="download">下载管理</button>
<button class="tab" data-tab="lists">歌单与队列</button>
<button class="tab" data-tab="catalog">曲库</button>
</nav>
</header>

<main>
<section id="search" class="page on">
<div class="card">
<div class="searchrow">
<select id="stype"><option value="name">歌名</option><option value="singer">歌手</option><option value="file">文件名</option></select>
<div class="input-wrap">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
<input type="text" id="q" placeholder="搜歌名、歌手或文件名，回车搜索">
</div>
<button class="btn primary" id="go">搜索</button>
<span class="hint" id="sres"></span>
</div>
<div class="toolrow">
<label class="chk"><input type="checkbox" id="selall"><span>全选</span></label>
<span class="spacer"></span>
<button class="btn" id="batchdl">批量下歌</button>
<button class="btn" id="batchq">批量点歌</button>
<select id="addsel"><option value="">加入歌单…</option></select>
</div>
<div class="tablewrap">
<table id="stbl"><thead><tr>
<th class="col-check"></th><th>歌名</th><th>歌手</th><th>文件名</th><th>缓存</th><th class="col-act">操作</th>
</tr></thead><tbody><tr><td colspan="6"><div class="empty">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
<p>输入关键字搜索曲库</p></div></td></tr></tbody></table>
</div>
</div>
</section>

<section id="download" class="page">
<div class="kpis">
<div class="kpi"><span class="kpi-ic i1"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14"/></svg></span><div><span class="kpi-l">下载中</span><b id="kActive">0</b></div></div>
<div class="kpi"><span class="kpi-ic i2"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7.5h16M4 12h16M4 16.5h10"/></svg></span><div><span class="kpi-l">已缓存</span><b id="kCached">0</b></div></div>
<div class="kpi"><span class="kpi-ic i3"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V9M10 19V5M16 19v-7M22 19H2"/></svg></span><div><span class="kpi-l">缓存占用</span><b id="kBytes">-</b></div></div>
<div class="kpi"><span class="kpi-ic i4"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01"/></svg></span><div><span class="kpi-l">队列</span><b id="kQueue">0</b></div></div>
</div>
<div class="card">
<div class="card-head"><h2>正在下载</h2><span class="hint">单线程排队，前面的下完才轮到下一首</span></div>
<div id="active"></div>
</div>
<div class="card">
<div class="card-head"><h2>已缓存</h2>
<div class="head-tools">
<input type="text" id="cfilter" placeholder="过滤文件名" style="width:200px;height:32px">
<button class="btn sm" id="crefresh">刷新</button>
</div></div>
<div id="cached"></div>
</div>
</section>

<section id="lists" class="page">
<div class="split">
<div class="card">
<div class="card-head"><h2>我的歌单</h2></div>
<div class="newlist"><input type="text" id="newlist" placeholder="新歌单名称"><button class="btn sm primary" id="mklist">新建</button></div>
<div id="listbox"></div>
</div>
<div class="card">
<div class="card-head"><h2 id="ltitle">未选择歌单</h2>
<div class="head-tools">
<button class="btn sm" id="lrename">改名</button>
<button class="btn sm danger" id="ldel">删除</button>
<button class="btn sm primary" id="lenq">整单推入队列</button>
</div></div>
<div id="ldetail"></div>
</div>
</div>
<div class="card">
<div class="card-head"><h2>当前点歌队列</h2><span class="hint" id="qhint"></span>
<div class="head-tools"><button class="btn sm danger" id="qclear">清空</button></div></div>
<div id="queue"></div>
</div>
</section>

<section id="catalog" class="page">
<div class="kpis">
<div class="kpi"><span class="kpi-ic i1"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V6l10-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="19" cy="16" r="3"/></svg></span><div><span class="kpi-l">曲库歌曲</span><b id="cSongs">-</b></div></div>
<div class="kpi"><span class="kpi-ic i4"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="4"/><path d="M4.5 20a7.5 7.5 0 0115 0"/></svg></span><div><span class="kpi-l">曲库歌手</span><b id="cSingers">-</b></div></div>
<div class="kpi"><span class="kpi-ic i2"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7.5h16M4 12h16M4 16.5h10"/></svg></span><div><span class="kpi-l">已缓存</span><b id="cCached">0</b></div></div>
<div class="kpi"><span class="kpi-ic i3"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V9M10 19V5M16 19v-7M22 19H2"/></svg></span><div><span class="kpi-l">缓存占用</span><b id="cBytes">-</b></div></div>
</div>
<div class="card">
<div class="card-head"><h2>曲库信息</h2></div>
<dl class="info-list" id="cinfo"></dl>
</div>
<div class="card">
<div class="card-head"><h2>缓存清理</h2><span class="hint">按占用从大到小；删掉后电视再点会自动重新下载</span>
<div class="head-tools"><button class="btn sm" id="cfresh2">刷新</button></div></div>
<div id="cbig"></div>
</div>
</section>
</main>

<script>
const $=s=>document.querySelector(s), $$=s=>Array.prototype.slice.call(document.querySelectorAll(s));
let tab='search', results=[], cachedMap={}, lists=[], curList=null;
function esc(v){return String(v==null?'':v).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function sz(n){n=Number(n)||0;if(n>=1073741824)return (n/1073741824).toFixed(1)+' GB';if(n>=1048576)return (n/1048576).toFixed(1)+' MB';if(n>=1024)return (n/1024).toFixed(0)+' KB';return n+' B';}
let msgTimer=0;
function flash(t){const el=$('#msg');el.textContent=t;el.classList.add('show');clearTimeout(msgTimer);msgTimer=setTimeout(function(){el.classList.remove('show');},3500);}
function emptyRow(cols,text,icon){return '<div class="empty"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="'+icon+'"/></svg><p>'+text+'</p></div>';}
const EMPTY_ICON='M4 7.5h16M4 12h16M4 16.5h10';
async function api(path,opt){
  const r=await fetch(path,opt||{}); let d;
  try{d=await r.json();}catch(e){throw new Error('服务返回了非 JSON 内容');}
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
    if(!results.length){$('#sres').textContent='没有找到';$('#stbl tbody').innerHTML='<tr><td colspan="6">'+emptyRow(6,'没有找到相关歌曲','M9 18V6l10-2v12')+'</td></tr>';return;}
    const cs=await api('/api/admin/cache-status',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({files:results.map(function(x){return x.file;})})});
    cachedMap=cs.cached||{};
    $('#sres').textContent='共 '+results.length+' 首';
    renderResults();
  }catch(e){$('#sres').textContent='搜索失败：'+e.message;}
}
function renderResults(){
  $('#stbl tbody').innerHTML=results.map(function(x,i){
    const c=cachedMap[x.file];
    return '<tr><td class="col-check"><input type="checkbox" class="pick" data-i="'+i+'"></td>'+
    '<td class="strong">'+esc(x.name)+'</td><td class="sub">'+esc(x.singer)+'</td>'+
    '<td><code>'+esc(x.file)+'</code></td>'+
    '<td>'+(c?'<span class="pill ok">已缓存 '+sz(c)+'</span>':'<span class="pill no">未缓存</span>')+'</td>'+
    '<td class="col-act"><button class="btn sm" data-dl="'+i+'">下歌</button><button class="btn sm primary" data-q="'+i+'">点歌</button><button class="btn sm" data-add="'+i+'">加入歌单</button></td></tr>';
  }).join('');
}
function picked(){return $$('#stbl .pick:checked').map(function(cb){return results[Number(cb.dataset.i)];}).filter(Boolean);}

async function downloadOne(file){try{await api('/api/songs/'+encodeURIComponent(file)+'/prepare',{method:'POST'});return true;}catch(e){return false;}}
async function queueOne(it){try{await postJSON('/api/queue',{file:it.file,title:it.name,singer:it.singer,by:'后台'});return true;}catch(e){return false;}}
async function batchDownload(){
  const items=picked(); if(!items.length){flash('先勾选歌曲');return;}
  flash('正在提交 '+items.length+' 首下载…');
  let ok=0; for(const it of items){ if(await downloadOne(it.file)) ok++; }
  flash('已提交 '+ok+' / '+items.length+' 首下载'); loadDownload(); loadCached();
}
async function batchQueue(){
  const items=picked(); if(!items.length){flash('先勾选歌曲');return;}
  let ok=0; for(const it of items){ if(await queueOne(it)) ok++; }
  flash('已点歌 '+ok+' / '+items.length+' 首'); loadDownload();
}

async function loadDownload(){
  try{
    const d=await api('/api/admin/stats');
    $('#connDot').className='conn-dot on';
    $('#connText').textContent='服务在线 · '+esc(d.version||'');
    $('#kActive').textContent=(d.downloading||[]).length;
    $('#kCached').textContent=d.cache_count||0;
    $('#kBytes').textContent=sz(d.cache_bytes);
    $('#kQueue').textContent=d.queue||0;
    const c=d.catalog||{};
    $('#cSongs').textContent=c.available?c.songs:'-';
    $('#cSingers').textContent=c.available?c.singers:'-';
    $('#cCached').textContent=d.cache_count||0;
    $('#cBytes').textContent=sz(d.cache_bytes);
    $('#cinfo').innerHTML='<dt>曲库</dt><dd>'+(c.available?'可用':'不可用')+'</dd>'+
      '<dt>路径</dt><dd>'+esc(c.path||'-')+'</dd>'+
      '<dt>缓存目录</dt><dd>'+esc(d.songs_dir||'-')+'</dd>'+
      '<dt>服务端</dt><dd>'+esc(d.name||'')+' <span class="hint">v'+esc(d.version||'')+'</span></dd>';
    const act=d.downloading||[];
    $('#active').innerHTML=act.length?act.map(function(s){
      const p=Math.max(0,Math.min(100,s.progress||0));
      return '<div class="dl-row"><div class="dl-main"><code>'+esc(s.file)+'</code>'+
        '<div class="progress"><i style="width:'+p+'%"></i></div><span class="pct">'+p+'%</span>'+
        '<span class="hint">'+sz(s.received)+' / '+sz(s.total)+'</span></div>'+
        (s.error?'<span class="pill no">'+esc(s.error)+'</span>':'')+
        '<button class="btn sm danger" data-cancel="'+esc(s.file)+'">取消</button></div>';
    }).join(''):emptyRow(0,'没有正在下载的歌曲',EMPTY_ICON);
  }catch(e){
    $('#connDot').className='conn-dot off';
    $('#connText').textContent='连接失败';
  }
}
async function loadCached(){
  try{
    const d=await api('/api/admin/cached');
    const kw=($('#cfilter').value||'').trim().toLowerCase();
    const rows=(d.files||[]).filter(function(f){return !kw||f.file.toLowerCase().indexOf(kw)>=0;});
    const head='<table><thead><tr><th>文件</th><th style="width:110px">大小</th><th class="col-act"></th></tr></thead><tbody>';
    const body=rows.slice(0,300).map(function(f){
      return '<tr><td><code>'+esc(f.file)+'</code></td><td class="sub">'+sz(f.size)+'</td>'+
        '<td class="col-act"><button class="btn sm danger" data-del="'+esc(f.file)+'">删除</button></td></tr>';
    }).join('');
    const more=rows.length>300?'<div class="hint" style="padding:10px 0">仅显示前 300 条，共 '+rows.length+' 首（用过滤框缩小范围）</div>':'';
    $('#cached').innerHTML=rows.length?(head+body+'</tbody></table>'+more):emptyRow(0,'没有已缓存的歌曲',EMPTY_ICON);
    $('#cbig').innerHTML=rows.length?(head+rows.slice(0,15).map(function(f){
      return '<tr><td><code>'+esc(f.file)+'</code></td><td class="sub">'+sz(f.size)+'</td>'+
        '<td class="col-act"><button class="btn sm danger" data-del="'+esc(f.file)+'">删除</button></td></tr>';
    }).join('')+'</tbody></table>'):emptyRow(0,'没有已缓存的歌曲',EMPTY_ICON);
  }catch(e){$('#cached').innerHTML=emptyRow(0,'读取失败：'+esc(e.message),EMPTY_ICON);}
}

async function loadLists(){
  try{
    const d=await api('/api/lists'); lists=d.lists||[];
    $('#listbox').innerHTML=lists.length?lists.map(function(l){
      return '<div class="list-item'+(l.id===curList?' on':'')+'" data-list="'+esc(l.id)+'">'+esc(l.name)+'<span class="count">'+l.count+' 首</span></div>';
    }).join(''):emptyRow(0,'还没有歌单','M12 5v14M5 12h14');
    $('#addsel').innerHTML='<option value="">加入歌单…</option>'+lists.map(function(l){return '<option value="'+esc(l.id)+'">'+esc(l.name)+'</option>';}).join('');
  }catch(e){$('#listbox').innerHTML=emptyRow(0,'读取失败：'+esc(e.message),EMPTY_ICON);}
}
async function selectList(id){
  curList=id;
  try{
    const d=await api('/api/lists/'+encodeURIComponent(id));
    const l=d.list; $('#ltitle').textContent=l.name;
    $('#ldetail').innerHTML=l.items.length?('<div class="tablewrap"><table><thead><tr><th>歌名</th><th>歌手</th><th>文件</th><th class="col-act"></th></tr></thead><tbody>'+
      l.items.map(function(it){
        return '<tr><td class="strong">'+esc(it.title||'-')+'</td><td class="sub">'+esc(it.singer||'')+'</td><td><code>'+esc(it.file)+'</code></td>'+
        '<td class="col-act"><button class="btn sm" data-ldl="'+esc(it.file)+'">下歌</button><button class="btn sm danger" data-lrm="'+esc(it.file)+'">移除</button></td></tr>';
      }).join('')+'</tbody></table></div>'):emptyRow(0,'歌单还是空的：先在「搜歌」页勾选歌曲，再选择这个歌单加入','M12 5v14M5 12h14');
    loadLists();
  }catch(e){flash('读取歌单失败：'+e.message);}
}

async function loadQueue(){
  try{
    const d=await api('/api/queue'); const items=d.items||[];
    $('#qhint').textContent=items.length?('共 '+items.length+' 首，电视播完自动出队'):'';
    $('#queue').innerHTML=items.length?items.map(function(it,i){
      return '<div class="q-row"><span class="q-idx">'+(i+1)+'</span>'+
        '<div class="q-main"><div class="t">'+esc(it.title||it.file)+'</div>'+
        '<div class="s">'+esc(it.singer||'')+(it.by?' · '+esc(it.by):'')+'</div></div>'+
        '<button class="btn sm" data-top="'+esc(it.id)+'">置顶</button>'+
        '<button class="btn sm danger" data-qrm="'+esc(it.id)+'">删除</button></div>';
    }).join(''):emptyRow(0,'队列为空，去「搜歌」页点歌吧','M9 18V6l10-2v12');
    if(items.length) $('#kQueue').textContent=items.length;
  }catch(e){}
}

$$('.tab').forEach(function(b){b.onclick=function(){
  tab=b.dataset.tab;
  $$('.tab').forEach(function(x){x.classList.toggle('on',x===b);});
  $$('.page').forEach(function(s){s.classList.toggle('on',s.id===tab);});
  if(tab==='download'){loadDownload();loadCached();}
  if(tab==='lists'){loadLists();loadQueue();}
  if(tab==='catalog'){loadDownload();loadCached();}
};});

$('#go').onclick=search;
$('#q').addEventListener('keydown',function(e){if(e.key==='Enter')search();});
$('#selall').onchange=function(){
  const on=$('#selall').checked;
  $$('#stbl .pick').forEach(function(c){c.checked=on;});
};
$('#batchdl').onclick=batchDownload;
$('#batchq').onclick=batchQueue;
$('#stbl tbody').addEventListener('click',async function(e){
  const b=e.target.closest('button'); if(!b) return;
  const i=Number(b.dataset.dl||b.dataset.q||b.dataset.add);
  const it=results[i]; if(!it) return;
  if(b.dataset.dl!==undefined){flash('正在下歌…');flash(await downloadOne(it.file)?'已加入下载队列':'提交失败');loadDownload();}
  else if(b.dataset.q!==undefined){flash(await queueOne(it)?'已点歌':'点歌失败');loadDownload();}
  else if(b.dataset.add!==undefined){
    const lid=$('#addsel').value; if(!lid){flash('先在上方选择要加入的歌单');return;}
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
$('#listbox').addEventListener('click',function(e){const it=e.target.closest('.list-item');if(it)selectList(it.dataset.list);});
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
  try{await api('/api/lists/'+encodeURIComponent(curList),{method:'DELETE'});curList=null;$('#ltitle').textContent='未选择歌单';$('#ldetail').innerHTML=emptyRow(0,'左侧选一个歌单',EMPTY_ICON);await loadLists();flash('已删除歌单');}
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
