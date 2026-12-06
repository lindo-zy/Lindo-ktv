"""管理后台页面：白色主题的单页后台。

功能：搜歌（批量下歌 / 点歌 / 加歌单）、下载管理（卡片式，可预览/改名/声道切换）、
歌单与队列、曲库统计。二维码供手机扫码打开后台。
沿用「零依赖、单文件内嵌」的做法：纯 HTML + 内联 CSS/JS，不引用任何外部资源，
所以能直接塞进 Content-Security-Policy: default-src 'none' 的严格策略里。
"""

ADMIN_PAGE = r"""<!doctype html>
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
.qr-btn{display:flex;align-items:center;gap:5px;margin-left:auto;padding:5px 11px;border-radius:999px;
border:1px solid var(--line2);background:#fff;color:var(--sub);font-size:12.5px;cursor:pointer;flex:none}
.qr-btn:hover{color:var(--brand);border-color:var(--brand);background:var(--brand-soft)}
.qr-box{margin:14px auto 10px;width:216px;height:216px;padding:10px;border:1px solid var(--line);
border-radius:10px;background:#fff}
.qr-box svg{display:block;width:100%;height:100%;image-rendering:pixelated}
.qr-url{font-size:12.5px;color:var(--brand);word-break:break-all;font-variant-numeric:tabular-nums;padding:0 6px}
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

/* ── 下载管理：卡片网格 ── */
.grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px}
.song-card{background:#fff;border:1px solid var(--line);border-radius:12px;overflow:hidden;
transition:transform .14s,box-shadow .14s,border-color .14s;cursor:pointer;position:relative}
.song-card:hover{transform:translateY(-2px);box-shadow:0 8px 22px rgba(22,24,29,.09);border-color:#d6d0e8}
.song-card.playing{border-color:var(--brand);box-shadow:0 0 0 2px rgba(109,40,217,.16)}
.cover{height:104px;position:relative;overflow:hidden;background:linear-gradient(135deg,var(--c1),var(--c2))}
.cover:after{content:"";position:absolute;inset:0;
background:radial-gradient(circle at 78% 20%,rgba(255,255,255,.32),transparent 46%)}
.cover .glyph{position:absolute;right:8px;bottom:-16px;font-size:78px;line-height:1;
color:rgba(255,255,255,.22);font-weight:700;user-select:none}
.cover .no{position:absolute;left:9px;top:8px;font-size:11.5px;color:rgba(255,255,255,.9);
background:rgba(0,0,0,.16);padding:1px 7px;border-radius:6px}
.cover .dur{position:absolute;right:9px;top:8px;font-size:11px;color:#fff;
background:rgba(0,0,0,.28);padding:1px 6px;border-radius:6px;font-variant-numeric:tabular-nums}
.cover .play{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);
width:40px;height:40px;border-radius:50%;background:rgba(255,255,255,.94);color:var(--brand);
display:flex;align-items:center;justify-content:center;font-size:15px;padding-left:3px;
box-shadow:0 4px 12px rgba(0,0,0,.18);opacity:0;transition:opacity .15s;z-index:2}
.song-card:hover .cover .play,.song-card.playing .cover .play{opacity:1}
.cover .wave{position:absolute;left:10px;bottom:9px;display:none;align-items:flex-end;gap:2px;height:16px;z-index:2}
.song-card.playing .cover .wave{display:flex}
.cover .wave i{width:3px;background:#fff;border-radius:2px;animation:eq .8s ease-in-out infinite alternate}
.cover .wave i:nth-child(1){height:7px;animation-delay:0s}
.cover .wave i:nth-child(2){height:14px;animation-delay:.15s}
.cover .wave i:nth-child(3){height:10px;animation-delay:.3s}
.cover .wave i:nth-child(4){height:16px;animation-delay:.45s}
@keyframes eq{from{transform:scaleY(.45)}to{transform:scaleY(1)}}
.card-body{padding:11px 12px 10px}
.c-title{font-size:13.5px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;
display:flex;align-items:center;gap:6px}
.c-title .txt{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.c-title .tag{font-size:10px;background:var(--brand-soft);color:var(--brand);padding:1px 5px;border-radius:4px;flex:none}
.c-singer{font-size:12.5px;color:var(--sub);margin-top:1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.c-file{margin-top:7px;display:block;max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.c-meta{font-size:11.5px;color:#9aa0ac;margin-top:6px;display:flex;gap:8px;flex-wrap:wrap}
.c-actions{display:flex;align-items:center;gap:5px;margin-top:10px;padding-top:9px;border-top:1px solid #f1f2f5}
.mini{border:1px solid var(--line2);background:#fff;border-radius:6px;height:26px;padding:0 8px;
font-size:11.5px;color:var(--sub);cursor:pointer}
.mini:hover{background:#f7f8fa;color:var(--text)}
.mini.danger:hover{background:var(--bad-bg);color:var(--bad);border-color:#f0cfcf}
.play-badge{position:absolute;right:9px;bottom:9px;background:var(--brand);color:#fff;
font-size:10.5px;padding:2px 7px;border-radius:999px;z-index:2;display:none}
.song-card.playing .play-badge{display:block}
.pager{display:flex;align-items:center;justify-content:center;gap:6px;margin-top:18px;flex-wrap:wrap}
.pg{min-width:30px;height:30px;padding:0 8px;border:1px solid var(--line2);background:#fff;
border-radius:7px;font-size:12.5px;color:var(--text);cursor:pointer}
.pg:hover:not(:disabled){background:#f7f8fa}
.pg:disabled{opacity:.42;cursor:default}
.pg.on{background:var(--brand);border-color:var(--brand);color:#fff}
.pg-info{font-size:12.5px;color:var(--sub);margin-left:8px}

/* ── 播放器（居中悬浮小窗）── */
.player{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);width:min(560px,calc(100% - 32px));
background:#fff;border:1px solid var(--line2);border-radius:16px;box-shadow:0 24px 64px rgba(22,24,29,.3);
display:none;flex-direction:column;z-index:30;overflow:hidden}
.player.on{display:flex}
.p-cover{display:none}
.p-stage{position:relative;width:100%;aspect-ratio:16/9;background:#0c0c0e;display:flex;align-items:center;justify-content:center}
.p-video{width:100%;height:100%;object-fit:contain;background:#0c0c0e;display:block}
.p-close{position:absolute;right:10px;top:10px;z-index:3;width:28px;height:28px;border-radius:50%;
border:0;background:rgba(0,0,0,.5);color:#fff;cursor:pointer;font-size:18px;line-height:1;
display:flex;align-items:center;justify-content:center}
.p-close:hover{background:rgba(0,0,0,.75)}
.p-bottom{padding:13px 16px 15px}
.p-info{min-width:0;margin-bottom:10px}
.p-info .t{font-size:14px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.p-info .s{font-size:12px;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.ctrls{display:flex;align-items:center;gap:6px;flex:none}
.icobtn{width:30px;height:30px;border-radius:8px;border:1px solid var(--line2);background:#fff;
cursor:pointer;display:flex;align-items:center;justify-content:center;color:var(--text)}
.icobtn:hover{background:#f7f8fa}
.icobtn.main{width:36px;height:36px;background:var(--brand);border-color:var(--brand);color:#fff}
.icobtn svg{width:15px;height:15px}
.seek-wrap{width:100%;margin-bottom:10px}
.seek{height:16px;display:flex;align-items:center;cursor:pointer;position:relative;touch-action:none}
.seek .track{height:5px;width:100%;background:#eef0f4;border-radius:999px;overflow:hidden}
.seek .fill{height:100%;background:var(--brand);width:0%;border-radius:999px;pointer-events:none}
.seek .knob{position:absolute;left:0;top:50%;transform:translate(-50%,-50%);width:13px;height:13px;
border-radius:50%;background:#fff;border:2px solid var(--brand);box-shadow:0 1px 4px rgba(0,0,0,.2);pointer-events:none}
.times{display:flex;justify-content:space-between;font-size:11px;color:var(--sub);font-variant-numeric:tabular-nums;margin-top:2px}
.p-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.vocal{display:flex;border:1px solid var(--line2);border-radius:8px;overflow:hidden;flex:none;margin-left:auto}
.vocal button{height:28px;padding:0 10px;border:0;background:#fff;font-size:12px;color:var(--sub);cursor:pointer}
.vocal button.on{background:var(--brand);color:#fff}
.chan{display:flex;align-items:center;gap:6px;flex:none;font-size:12px;color:var(--sub)}
.chan select{height:28px;font-size:12px;padding:0 6px}

/* ── 弹窗 ── */
.mask{position:fixed;inset:0;background:rgba(22,24,29,.34);display:none;align-items:center;justify-content:center;z-index:40}
.mask.on{display:flex}
.modal{background:#fff;border-radius:14px;width:min(420px,calc(100% - 40px));padding:20px 22px;
box-shadow:0 18px 50px rgba(0,0,0,.2)}
.modal h3{font-size:15px;font-weight:500;margin-bottom:4px}
.modal .desc{font-size:12.5px;color:var(--sub);margin-bottom:14px}
.modal input{width:100%}
.modal .row{display:flex;justify-content:flex-end;gap:8px;margin-top:16px}
@media (max-width:1000px){.grid{grid-template-columns:repeat(4,minmax(0,1fr))}}
@media (max-width:900px){
.kpis{grid-template-columns:repeat(2,1fr)}
.split{grid-template-columns:1fr}
.grid{grid-template-columns:repeat(3,minmax(0,1fr))}
}
@media (max-width:560px){.vocal{margin-left:0}.chan{width:100%}}
</style></head><body>
<header>
<div class="bar">
<div class="brand"><span class="logo">麦</span>麦动 KTV 后台</div>
<div class="toast" id="msg"></div>
<button class="qr-btn" id="qrbtn" title="手机扫码打开本后台"><svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M3 3h8v8H3V3zm2 2v4h4V5H5zm8-2h8v8h-8V3zm2 2v4h4V5h-4zM3 13h8v8H3v-8zm2 2v4h4v-4H5zm13 0h3v3h-3v-3zm-5 5h3v3h-3v-3zm5 0h3v3h-3v-3z"/></svg><span>手机扫码</span></button>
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
<div class="card-head"><h2>已缓存</h2><span class="hint" id="csum"></span>
<div class="head-tools">
<input type="text" id="cfilter" placeholder="过滤歌名 / 歌手 / 文件名" style="width:210px;height:32px">
<select id="cpagesize" style="height:32px"><option value="20" selected>每页 20 首</option><option value="12">每页 12 首</option><option value="30">每页 30 首</option></select>
<button class="btn sm" id="crefresh">刷新</button>
</div></div>
<div class="toolrow"><span class="hint">点卡片预览 · 拖动卡片调整顺序（仅本次页面有效） · 进度条可拖动 · 支持原唱/伴唱与声道切换</span><span class="spacer"></span><span class="hint">共 <b id="ctotal">0</b> 首</span></div>
<div class="grid" id="cached"></div>
<div class="pager" id="cpager"></div>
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
</section>
</main>

<!-- 预览播放器（居中悬浮小窗，复用 /files/ 的 Range 流，支持拖动进度） -->
<div class="player" id="player">
<div class="p-stage">
<video id="audio" class="p-video" preload="metadata" playsinline></video>
<div class="p-cover" id="pcover">♪</div>
<button class="p-close" id="pclose" title="关闭">×</button>
</div>
<div class="p-bottom">
<div class="p-info"><div class="t" id="ptitle">—</div><div class="s" id="psinger">—</div></div>
<div class="seek-wrap">
<div class="seek" id="seek"><div class="track"><div class="fill" id="fill"></div></div><div class="knob" id="knob"></div></div>
<div class="times"><span id="tcur">0:00</span><span id="tdur">0:00</span></div>
</div>
<div class="p-row">
<div class="ctrls">
<button class="icobtn" id="prev" title="上一首"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 5h2v14H6zM19 5l-11 7 11 7z"/></svg></button>
<button class="icobtn main" id="toggle" title="播放/暂停"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5l11 7-11 7z"/></svg></button>
<button class="icobtn" id="next" title="下一首"><svg viewBox="0 0 24 24" fill="currentColor"><path d="M16 5h2v14h-2zM5 5l11 7-11 7z"/></svg></button>
</div>
<div class="vocal"><button class="on" data-v="original">原唱</button><button data-v="accompany">伴唱</button></div>
<div class="chan"><span>声道</span><select id="chan"><option>自动</option><option>左伴右原</option><option>右伴左原</option><option>全声道</option></select></div>
</div>
</div>
</div>

<!-- 改名弹窗 -->
<div class="mask" id="mask">
<div class="modal">
<h3>修改歌曲名称</h3>
<div class="desc" id="rdesc">改名后磁盘文件名会同步修改</div>
<input type="text" id="rname" maxlength="200">
<div class="row"><button class="btn" id="rcancel">取消</button><button class="btn primary" id="rsave">保存</button></div>
</div>
</div>

<!-- 扫码弹窗 -->
<div class="mask" id="qrmask">
<div class="modal" style="text-align:center">
<h3>手机扫码访问后台</h3>
<div class="desc">用手机相机或微信扫一扫，同一 WiFi 下即可打开</div>
<div id="qrbox" class="qr-box"></div>
<div class="qr-url" id="qrurl"></div>
<div class="row" style="justify-content:center"><button class="btn" id="qrclose">关闭</button></div>
</div>
</div>

<script>
const $=s=>document.querySelector(s), $$=s=>Array.prototype.slice.call(document.querySelectorAll(s));
let tab='search', results=[], cachedMap={}, lists=[], curList=null;
// 下载管理卡片：cachedRows 是当前过滤后的数据；cPage/cSize 控制分页。
let cachedRows=[], cPage=1, cSize=20, curSong=null;
let playing=false, seekSeeking=false;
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
const PALETTE=[['#7c3aed','#4f46e5'],['#db2777','#f97316'],['#0ea5e9','#2563eb'],['#059669','#0d9488'],
['#d97706','#dc2626'],['#8b5cf6','#ec4899'],['#334155','#0f172a'],['#0891b2','#3b82f6'],
['#be123c','#7c3aed'],['#65a30d','#059669']];
function fmtTime(s){s=Math.max(0,Math.floor(s));return Math.floor(s/60)+':'+String(s%60).padStart(2,'0');}
function hashIdx(file){let h=0;for(let i=0;i<file.length;i++)h=(h*31+file.charCodeAt(i))>>>0;return h%PALETTE.length;}

async function loadCached(){
  try{
    const d=await api('/api/admin/cached');
    cachedRows=(d.files||[]).slice();
    renderCards();
  }catch(e){$('#cached').innerHTML=emptyRow(0,'读取失败：'+esc(e.message),EMPTY_ICON);}
}
function filteredCached(){
  const kw=($('#cfilter').value||'').trim().toLowerCase();
  return cachedRows.filter(function(f){return !kw||((f.name||'')+' '+(f.singer||'')+' '+(f.file||'')).toLowerCase().indexOf(kw)>=0;});
}
function renderCards(){
  const rows=filteredCached(),pages=Math.max(1,Math.ceil(rows.length/cSize));
  if(cPage>pages)cPage=pages;
  const start=(cPage-1)*cSize,view=rows.slice(start,start+cSize);
  $('#ctotal').textContent=rows.length;
  $('#csum').textContent='共 '+rows.length+' 首 · 每页 '+cSize+' 首';
  $('#cached').innerHTML=view.length?view.map(function(f,i){
    const p=PALETTE[hashIdx(f.file)];
    const tags=(f.renamed?'<span class="tag">已改名</span>':'')+(f.converted?'<span class="tag">MP4</span>':'');
    return '<div class="song-card'+(curSong===f.file?' playing':'')+'" data-file="'+esc(f.file)+'">'+
      '<div class="cover" style="--c1:'+p[0]+';--c2:'+p[1]+'">'+
        '<span class="no">'+String(start+i+1).padStart(2,'0')+'</span>'+
        '<span class="dur">'+(f.duration?fmtTime(Math.round(f.duration/1000)):'--:--')+'</span>'+
        '<span class="glyph">♪</span><button class="play" data-act="play">▶</button>'+
        '<span class="wave"><i></i><i></i><i></i><i></i></span>'+
        '<span class="play-badge">播放中</span>'+
      '</div>'+
      '<div class="card-body"><div class="c-title"><span class="txt">'+esc(f.name||f.file)+'</span>'+tags+'</div>'+
      '<div class="c-singer">'+esc(f.singer||'')+'</div><code class="c-file">'+esc(f.file)+'</code>'+
      '<div class="c-meta"><span>'+sz(f.size)+'</span><span>'+esc(f.channel||'自动')+'</span></div>'+
      '<div class="c-actions"><button class="mini" data-act="preview">▶ 预览</button>'+
      '<button class="mini" data-act="rename">✎ 改名</button>'+
      '<button class="mini danger" data-act="del">删除</button></div></div></div>';
  }).join(''):emptyRow(0,'没有已缓存的歌曲',EMPTY_ICON);
  // 分页
  let h='<button class="pg" data-p="'+(cPage-1)+'"'+(cPage===1?' disabled':'')+'>‹ 上一页</button>';
  const win=[];for(let i=1;i<=pages;i++){if(i===1||i===pages||Math.abs(i-cPage)<=1)win.push(i);}
  let last=0;win.forEach(function(i){if(i-last>1)h+='<span class="pg" style="border:0;background:none">…</span>';
    h+='<button class="pg'+(i===cPage?' on':'')+'" data-p="'+i+'">'+i+'</button>';last=i;});
  h+='<button class="pg" data-p="'+(cPage+1)+'"'+(cPage===pages?' disabled':'')+'>下一页 ›</button>';
  h+='<span class="pg-info">第 '+cPage+' / '+pages+' 页</span>';
  $('#cpager').innerHTML=h;
}

// ── 预览播放器：复用 /files/ Range 流 ──
const audio=$('#audio');
function songByFile(file){return cachedRows.filter(function(f){return f.file===file;})[0];}
function openPlayer(file){
  const s=songByFile(file);if(!s)return;
  curSong=file;const p=PALETTE[hashIdx(file)];
  $('#pcover').style.setProperty('--c1',p[0]);$('#pcover').style.setProperty('--c2',p[1]);
  $('#pcover').textContent=(s.name||file).slice(0,1);
  $('#ptitle').textContent=s.name||file;$('#psinger').textContent=(s.singer||'')+' · '+file;
  audio.src='/files/'+encodeURIComponent(file);
  audio.load();playing=true;updatePlayIcon();
  // 声道默认取服务器保存值
  $('#chan').value=s.channel||'自动';
  $$('.vocal button').forEach(function(b){b.classList.toggle('on',b.dataset.v==='original');});
  $('#player').classList.add('on');renderCards();
  const pr=audio.play();if(pr&&pr.catch)pr.catch(function(){flash('浏览器阻止了自动播放，请点播放按钮');});
  flash('正在预览：'+(s.name||file));
}
function updatePlayIcon(){
  $('#toggle').innerHTML=playing?'<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5l11 7-11 7z"/></svg>'
    :'<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>';
}
function togglePlay(){
  if(!curSong)return;
  if(audio.paused){const pr=audio.play();if(pr&&pr.catch)pr.catch(function(){});playing=true;}
  else{audio.pause();playing=false;}
  updatePlayIcon();
}
function stepSong(d){
  const rows=filteredCached();if(!rows.length)return;
  let i=rows.findIndex(function(f){return f.file===curSong;});
  if(i<0)i=0;else i=(i+d+rows.length)%rows.length;
  openPlayer(rows[i].file);
}
$('#toggle').onclick=togglePlay;
$('#prev').onclick=function(){stepSong(-1);};
$('#next').onclick=function(){stepSong(1);};
$('#pclose').onclick=function(){
  audio.pause();playing=false;audio.removeAttribute('src');
  $('#player').classList.remove('on');curSong=null;renderCards();
};
audio.addEventListener('timeupdate',function(){
  if(seekSeeking)return;
  const dur=audio.duration||0,pct=dur?Math.min(100,audio.currentTime/dur*100):0;
  $('#fill').style.width=pct+'%';$('#knob').style.left=pct+'%';
  $('#tcur').textContent=fmtTime(audio.currentTime);$('#tdur').textContent=fmtTime(dur);
});
audio.addEventListener('ended',function(){playing=false;updatePlayIcon();});
audio.addEventListener('error',function(){flash('预览失败：浏览器无法解码该格式');});
// 进度条拖动
const seek=$('#seek');
function seekTo(e){const r=seek.getBoundingClientRect(),dur=audio.duration||0;
  if(!dur)return;audio.currentTime=Math.max(0,Math.min(1,(e.clientX-r.left)/r.width))*dur;
  $('#fill').style.width=((e.clientX-r.left)/r.width*100)+'%';$('#knob').style.left=((e.clientX-r.left)/r.width*100)+'%';
  $('#tcur').textContent=fmtTime(audio.currentTime);}
seek.addEventListener('pointerdown',function(e){if(!curSong||!audio.duration)return;
  seekSeeking=true;seek.setPointerCapture(e.pointerId);seekTo(e);});
seek.addEventListener('pointermove',function(e){if(seekSeeking)seekTo(e);});
seek.addEventListener('pointerup',function(){if(seekSeeking){seekSeeking=false;}});
// 原唱/伴唱：切 Web Audio 声道
let actx=null,srcNode=null,splitter=null,merger=null,gainL=null,gainR=null;
function ensureAudioGraph(){
  if(actx)return true;
  const AC=window.AudioContext||window.webkitAudioContext;if(!AC)return false;
  try{
    actx=new AC();srcNode=actx.createMediaElementSource(audio);
    splitter=actx.createChannelSplitter(2);merger=actx.createChannelMerger(2);
    gainL=actx.createGain();gainR=actx.createGain();
    srcNode.connect(splitter);splitter.connect(gainL,0);splitter.connect(gainR,1);
    gainL.connect(merger,0,0);gainR.connect(merger,0,1);merger.connect(actx.destination);
    return true;
  }catch(e){return false;}
}
function applyVocal(vocal,mode){
  if(!ensureAudioGraph())return;
  if(actx.state==='suspended')actx.resume();
  // 左伴右原：左声道=伴唱，右声道=原唱；右伴左原相反。原唱/伴唱只放对应声道。
  let left=1,right=1;
  const origOnRight=(mode==='自动'||mode==='左伴右原');
  if(vocal==='original'){if(origOnRight){left=0;right=1;}else{left=1;right=0;}}
  else if(vocal==='accompany'){if(origOnRight){left=1;right=0;}else{left=0;right=1;}}
  else if(mode==='全声道'){left=1;right=1;}
  gainL.gain.value=left;gainR.gain.value=right;
}
$$('.vocal button').forEach(function(b){b.onclick=function(){
  $$('.vocal button').forEach(function(x){x.classList.remove('on');});
  b.classList.add('on');applyVocal(b.dataset.v,$('#chan').value);
  flash('已切换：'+b.textContent);
};});
$('#chan').onchange=function(){
  const on=$('.vocal button.on'),v=on?on.dataset.v:'original';
  applyVocal(v,$('#chan').value);
  if(curSong)postJSON('/api/admin/song/channel',{file:curSong,channel:$('#chan').value}).catch(function(){});
  flash('声道模式：'+$('#chan').value);
};
// 改名
let renameFile=null;
function openRename(file){renameFile=file;const s=songByFile(file);
  $('#rname').value=s&&s.name&&s.name!==file?s.name:file;
  $('#rdesc').textContent='原文件名：'+file+'（将同步修改磁盘文件名）';
  $('#mask').classList.add('on');setTimeout(function(){$('#rname').focus();$('#rname').select();},30);}
$('#rcancel').onclick=function(){$('#mask').classList.remove('on');};
$('#rsave').onclick=async function(){
  const name=$('#rname').value.trim();if(!name){flash('名称不能为空');return;}
  if(!/[.][A-Za-z0-9]{1,8}$/.test(name)){flash('新名称需保留扩展名（如 .ts / .mp4）');return;}
  try{
    const d=await postJSON('/api/admin/song/rename',{file:renameFile,name:name});
    $('#mask').classList.remove('on');
    flash('已改名：'+renameFile+' → '+d.file);
    if(curSong===renameFile){curSong=d.file;}
    await loadDownload();await loadCached();
  }catch(e){flash('改名失败：'+e.message);}
};
$('#rname').addEventListener('keydown',function(e){if(e.key==='Enter')$('#rsave').click();if(e.key==='Escape')$('#rcancel').click();});
$('#mask').onclick=function(e){if(e.target===$('#mask'))$('#mask').classList.remove('on');};

// 卡片交互：预览 / 改名 / 删除
$('#cached').addEventListener('click',async function(e){
  const card=e.target.closest('.song-card');if(!card)return;
  const file=card.dataset.file,btn=e.target.closest('[data-act]'),act=btn?btn.dataset.act:'play';
  if(act==='play'||act==='preview')openPlayer(file);
  else if(act==='rename')openRename(file);
  else if(act==='del')delCache(file);
});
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
$('#cfilter').addEventListener('input',function(){cPage=1;renderCards();});
$('#cpagesize').onchange=function(){cSize=Number(this.value);cPage=1;renderCards();};
$('#cpager').addEventListener('click',function(e){const b=e.target.closest('.pg[data-p]');if(!b)return;cPage=Number(b.dataset.p);renderCards();});
$('#active').addEventListener('click',async function(e){
  const b=e.target.closest('button[data-cancel]'); if(!b) return;
  try{await api('/api/songs/'+encodeURIComponent(b.dataset.cancel)+'/cancel',{method:'POST'});flash('已取消');loadDownload();}catch(err){flash('取消失败：'+err.message);}
});
async function delCache(file){
  if(!confirm('删除缓存：'+file+'\n删除后电视再点这首歌会重新下载。')) return;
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

// ── 手机扫码访问：内嵌 QR 编码器（零依赖；字节模式，纠错 M，版本 1~6 自动）──
const QR=(function(){
  // 纠错 M：数据码字数 / 分块数（版本1~6）
  const DATA=[0,16,28,44,64,86,108], BLOCKS=[0,1,1,1,2,2,4];
  function gfMul(a,b){let r=0;for(;b>0;b>>>=1){if(b&1)r^=a;a<<=1;if(a&0x100)a^=0x11d;}return r;}
  function rsMul(p,q){const r=new Array(p.length+q.length-1).fill(0);
    for(let i=0;i<p.length;i++)for(let j=0;j<q.length;j++)r[i+j]^=gfMul(p[i],q[j]);return r;}
  function rsDivisors(deg){let r=[1];let root=1;for(let i=0;i<deg;i++){r=rsMul(r,[1,root]);root=gfMul(root,2);}
    return r.slice(1); /* 去掉首项系数（恒为 1），保留 deg 个系数供长除法 */}
  function rsRemainder(data,div){const deg=div.length;const res=new Array(deg).fill(0);
    for(const b of data){const f=b^res.shift();res.push(0);
      for(let i=0;i<deg;i++)res[i]^=gfMul(div[i],f);}return res;}
  function alignPos(ver){if(ver==1)return[];
    const size=ver*4+17;const numAlign=Math.floor(ver/7)+2;
    const step=Math.ceil((ver*4+4)/(numAlign*2-2))*2;
    const pos=[6];for(let i=size-7;pos.length<numAlign;i-=step)pos.splice(1,0,i);return pos;}
  function build(text){
    const bytes=new TextEncoder().encode(text);
    let ver=0,total=0,data=0;
    for(let v=1;v<=6;v++){ // 4bit模式 + 8bit长度 + 数据，与该版本数据码字容量比较
      let raw=(16*v+128)*v+64;
      if(v>=2){const numAlign=Math.floor(v/7)+2;raw-=(25*numAlign-10)*numAlign-55;if(v>=7)raw-=36;}
      total=Math.floor(raw/8);data=DATA[v];
      if(12+bytes.length*8<=data*8){ver=v;break;}
    }
    if(!ver)return null;
    const size=ver*4+17, isFunc=[];let modules=[];
    for(let y=0;y<size;y++){isFunc.push(new Array(size).fill(false));modules.push(new Array(size).fill(false));}
    function setF(x,y,dark){modules[y][x]=dark;isFunc[y][x]=true;}
    function drawFinder(cx,cy){for(let dy=-4;dy<=4;dy++)for(let dx=-4;dx<=4;dx++){
      const dist=Math.max(Math.abs(dx),Math.abs(dy));
      const x=cx+dx,y=cy+dy;
      if(x>=0&&x<size&&y>=0&&y<size)setF(x,y,dist!=2&&dist!=4);}}
    drawFinder(3,3);drawFinder(size-4,3);drawFinder(3,size-4);
    for(let i=8;i<size-8;i++){const dark=i%2==0;
      if(!isFunc[6][i])setF(i,6,dark);
      if(!isFunc[i][6])setF(6,i,dark);}
    const apos=alignPos(ver);
    for(const cy of apos)for(const cx of apos){
      if(isFunc[cy][cx])continue;
      for(let dy=-2;dy<=2;dy++)for(let dx=-2;dx<=2;dx++)
        setF(cx+dx,cy+dy,Math.max(Math.abs(dx),Math.abs(dy))!=1);}
    function drawFormat(mask){
      let data=mask;let rem=data;
      for(let i=0;i<10;i++)rem=(rem<<1)^((rem>>>9)*0x537);
      const bits=((data<<10)|rem)^0x5412;
      const bit=i=>(bits>>>i)&1;
      for(let i=0;i<=5;i++)setF(8,i,bit(i));
      setF(8,7,bit(6));setF(8,8,bit(7));setF(7,8,bit(8));
      for(let i=9;i<15;i++)setF(14-i,8,bit(i));
      for(let i=0;i<8;i++)setF(size-1-i,8,bit(i));
      for(let i=8;i<15;i++)setF(8,size-15+i,bit(i));
      setF(8,size-8,true);
    }
    drawFormat(0); // 先占位
    // 数据码字：0100 模式 + 8bit 长度 + 数据 + 终止符 + 补齐 + 0xEC/0x11 填充
    const capBits=data*8;
    const bits=[];const push=(v,n)=>{for(let i=n-1;i>=0;i--)bits.push((v>>>i)&1);};
    push(4,4);push(bytes.length,8);for(const b of bytes)push(b,8);
    push(0,Math.min(4,capBits-bits.length));
    while(bits.length%8)bits.push(0);
    let padToggle=true;
    while(bits.length<capBits){push(padToggle?0xEC:0x11,8);padToggle=!padToggle;}
    const dataWords=[];for(let i=0;i<bits.length;i+=8){
      let w=0;for(let j=0;j<8;j++)w=(w<<1)|bits[i+j];dataWords.push(w);}
    // 分块算 RS 纠错码，再按规范交错（数据码字在前，纠错码字在后）
    const nBlocks=BLOCKS[ver], eccTotal=total-data, perBlock=eccTotal/nBlocks;
    const perData=Math.floor(data/nBlocks);
    const div=rsDivisors(perBlock);
    let all=[];
    if(nBlocks==1){all=dataWords.concat(rsRemainder(dataWords,div));}
    else{
      const dataBlocks=[],eccBlocks=[];
      for(let i=0;i<nBlocks;i++){
        const part=dataWords.slice(i*perData,(i+1)*perData);
        dataBlocks.push(part);eccBlocks.push(rsRemainder(part,div));
      }
      for(let i=0;i<perData;i++)for(const blk of dataBlocks)all.push(blk[i]);
      for(let i=0;i<perBlock;i++)for(const blk of eccBlocks)all.push(blk[i]);
    }
    // 之字放置
    let idx=0;
    for(let right=size-1;right>=1;right-=2){
      if(right==6)right=5;
      for(let vert=0;vert<size;vert++){
        for(let j=0;j<2;j++){
          const x=right-j;
          const upward=((right+1)&2)==0;
          const y=upward?size-1-vert:vert;
          if(!isFunc[y][x]&&idx<all.length*8){
            modules[y][x]=((all[idx>>>3]>>>(7-(idx&7)))&1)!=0;idx++;
          }
        }
      }
    }
    function penalty(){
      let p=0;
      const line=lineArr=>{let run=1;
        for(let i=1;i<lineArr.length;i++){
          if(lineArr[i]===lineArr[i-1])run++;else{if(run>=5)p+=3+run-5;run=1;}}
        if(run>=5)p+=3+run-5;};
      for(let y=0;y<size;y++)line(modules[y]);
      for(let x=0;x<size;x++){const col=[];for(let y=0;y<size;y++)col.push(modules[y][x]);line(col);}
      for(let y=0;y<size-1;y++)for(let x=0;x<size-1;x++){
        const c=modules[y][x];
        if(c===modules[y][x+1]&&c===modules[y+1][x]&&c===modules[y+1][x+1])p+=3;}
      const pattern=[true,false,true,true,true,false,true];
      const check=(get)=>{for(let i=0;i+10<=size;i++){
        const seg=[];for(let k=0;k<7;k++)seg.push(get(i+k));
        let match=pattern.every((v,k)=>seg[k]===v);
        const lightBefore=i-1>=0?!get(i-1):false,lightAfter=i+7<size?!get(i+7):false;
        if(match&&(lightBefore||lightAfter))p+=40;
        let matchR=pattern.slice().reverse().every((v,k)=>seg[k]===v);
        if(matchR&&(lightBefore||lightAfter))p+=40;}};
      for(let y=0;y<size;y++)check(x=>modules[y][x]);
      for(let x=0;x<size;x++)check(y=>modules[y][x]);
      let dark=0;for(let y=0;y<size;y++)for(let x=0;x<size;x++)if(modules[y][x])dark++;
      p+=Math.floor(Math.abs(dark*100/(size*size)-50)/5)*10;
      return p;
    }
    let best=null,bestP=Infinity,bestMask=0;
    // 先保存之字放置后的原始数据位（未加掩码），每个掩码 = 数据位 XOR 掩码公式
    const raw=modules.map(r=>r.slice());
    function maskBit(m,x,y){
      switch(m){
        case 0:return (x+y)%2==0;
        case 1:return y%2==0;
        case 2:return x%3==0;
        case 3:return (x+y)%3==0;
        case 4:return (Math.floor(x/3)+Math.floor(y/2))%2==0;
        case 5:return (x*y)%2+(x*y)%3==0;
        case 6:return ((x*y)%2+(x*y)%3)%2==0;
        default:return ((x+y)%2+(x*y)%3)%2==0;
      }
    }
    for(let m=0;m<8;m++){
      for(let y=0;y<size;y++)for(let x=0;x<size;x++)
        if(!isFunc[y][x])modules[y][x]=raw[y][x]^maskBit(m,x,y);
      const p=penalty();
      if(p<bestP){bestP=p;bestMask=m;best=modules.map(r=>r.slice());}
    }
    // 用最优掩码的网格作为最终结果，并重画 format 信息
    modules=best;
    drawFormat(bestMask);
    return {size,modules};
  }
  return {build};
})();
let qrBuilt=false;
function qrShow(){
  $('#qrmask').classList.add('on');
  if(qrBuilt)return;
  fetch('/api/status',{cache:'no-store'}).then(r=>r.json()).then(d=>{
    const addrs=(d.addresses||[]).filter(a=>a&&a.indexOf('.')>0);
    const host=(location.hostname&&location.hostname!=='localhost')?location.hostname:(addrs[0]||location.hostname);
    const url='http://'+host+':'+location.port+'/';
    $('#qrurl').textContent=url;
    const qr=QR.build(url);
    if(!qr){$('#qrbox').innerHTML='<div style="font-size:12px;color:#b91c1c;padding:40px 0">二维码生成失败</div>';return;}
    let rects='';
    for(let y=0;y<qr.size;y++)for(let x=0;x<qr.size;x++)
      if(qr.modules[y][x])rects+='<rect x="'+x+'" y="'+y+'" width="1" height="1"/>';
    $('#qrbox').innerHTML='<svg viewBox="0 0 '+qr.size+' '+qr.size+'" shape-rendering="crispEdges">'+
      '<rect width="'+qr.size+'" height="'+qr.size+'" fill="#fff"/><g fill="#16181d">'+rects+'</g></svg>';
    qrBuilt=true;
  }).catch(function(){
    $('#qrurl').textContent='获取局域网地址失败，请确认手机与电脑同一网络';
  });
}
$('#qrbtn').onclick=qrShow;
$('#qrclose').onclick=function(){$('#qrmask').classList.remove('on');};
$('#qrmask').addEventListener('click',function(e){if(e.target===this)this.classList.remove('on');});

loadDownload(); loadCached(); loadLists();
setInterval(function(){if(tab==='download'||tab==='catalog'){loadDownload();}},3000);
setInterval(function(){if(tab==='lists'){loadQueue();}},3000);
</script></body></html>
"""
