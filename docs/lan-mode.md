# 局域网点歌设计

> 分支：`feature/lan-song-server`　版本：1.6.4（versionCode 47）　状态：已实现，待上电视验收

## 1. 目标与范围

局域网里的电脑上运行一个服务，电视上的 App 只是一个**壳**：展示曲库、点歌、播放。

- **曲库**（`muse.db`，约 71 万首、约 1GB）只放在电脑上，App 不再安装、同步、保存任何曲库数据库文件。
- **歌曲文件**有三种来源，电视按顺序自动选择：**U 盘** → **局域网共享（SMB）** → **电脑端服务（HTTP）**；电脑上也没有时，由电脑去歌曲源下载、解密、校验。
- 电视可自动发现电脑上的服务，也可以手动填地址；共享的地址、账号在设置页填写。

不在本版范围（见第 10 节）：电视直接流式播放共享 / 电脑上的歌（现在是先拉到本机再播）、服务端队列、SMB 加密传输、SMB 3.1.1。

## 2. 总体架构

```mermaid
flowchart LR
  subgraph TV["电视 / 盒子（App，壳）"]
    UI["电视界面 + 手机点歌页"]
    CAT["SongCatalog<br/>曲库查询（HTTP）"]
    SRC["SongSources<br/>U 盘索引 + 共享索引"]
    SMB["SmbClient<br/>内建 SMB 2/3 客户端"]
    PROXY["SmbStreamProxy<br/>本机回环代理 :18790"]
    DL["SongOkDownloadManager<br/>拉取 + 校验（不变）"]
    P["IJK 播放本地文件（不变）"]
  end
  subgraph PC["电脑（lan-server，Python 标准库）"]
    API["HTTP API :8787"]
    CATDB["catalog.py<br/>只读 SQLite"]
    STORE["songstore.py<br/>歌曲仓库 + 下载队列"]
    FILES["/files Range 文件服务"]
  end
  USB[("U 盘<br/>编号.ts")]
  NAS[("NAS / 电脑共享<br/>编号.ts")]
  DB[("muse.db")]
  NET(("歌曲源 / CDN"))
  CAT -- "POST /api/catalog/query" --> API
  API --> CATDB --> DB
  UI -- "点歌" --> SRC
  SRC -- "原地播放" --> USB
  SRC -- "扫描 / 读文件" --> SMB --> NAS
  DL -- "http://127.0.0.1:18790/…" --> PROXY --> SMB
  SRC -- "都没有" --> API
  API --> STORE
  STORE -. "缺失时" .-> NET
  DL -- "GET /files/编号.ts" --> FILES
  DL -- "校验通过并落盘" --> P
```

| 歌曲在哪 | 电视怎么取 | 是否占本机空间 |
|---|---|---|
| 本机已下载（缓存） | 直接播放 | 已占 |
| U 盘（按曲库命名） | **原地播放**，不复制 | 不占 |
| 局域网共享（SMB） | 电视直连共享，经本机回环代理拉到本机后播放 | 占（与已下载歌曲同一套自动清理） |
| 电脑端服务 | `prepare` 让电脑准备（缺就下载），再经 HTTP 拉到本机 | 占（同上） |

查找顺序就是表里的顺序：本机缓存 → U 盘 → 共享 → 电脑端。

**曲库命名**：`muse.db` 的 `songs.filename` 列，即 `编号.ts`（约 70 万首）和 `编号.mp3`。U 盘和共享上的歌曲文件必须按这个命名才会被认出来（可以放在任意子目录）。

## 3. 关键流程

### 3.1 浏览与点歌

```mermaid
sequenceDiagram
  autonumber
  actor U as 用户（遥控器/手机）
  participant TV as App
  participant PC as lan-server
  participant NAS as SMB 共享
  U->>TV: 搜索 / 浏览
  TV->>PC: POST /api/catalog/query
  PC-->>TV: columns + rows
  U->>TV: 点歌
  alt 本机缓存或 U 盘上有
    TV->>TV: 直接播放（U 盘文件原地播放）
  else 共享索引里有
    TV->>NAS: 打开文件、分块读
    TV->>TV: 本机代理 http://127.0.0.1:18790/smb/<口令>/<路径>
    TV->>TV: 现有下载器拉取 → 校验 → 落盘 → 播放
  else 都没有
    TV->>PC: POST /api/songs/编号.ts/prepare
    PC-->>TV: status（缺文件时电脑去下载，电视每秒查一次进度）
    TV->>PC: GET /files/编号.ts（支持 Range）
    TV->>TV: 校验 → 落盘 → 播放
  end
```

### 3.2 失败与降级

| 情况 | 电视端 |
|---|---|
| 电脑服务未启动 / 地址变了 | 提示"未连接到电脑端曲库"；启动时自动发现一次并更新地址，之后每 15 秒后台重试。已下载的歌曲、U 盘歌曲不受影响 |
| 共享没连上（NAS 没开机、口令错） | 设置页显示原因；每 2 分钟后台重试一次，日志不重复记。该共享上的歌自动改由电脑端提供 |
| 共享上的文件读一半断了 | 下载器沿用原有的断点续传与重试；SMB 客户端下一次读写时自动重连 |
| U 盘上的文件损坏 | 不删 U 盘上的文件，改走共享 / 电脑端重新下载 |
| 歌曲源取址失败（电脑端） | `status=failed` 带原因，电视提示"电脑端准备失败"，歌曲不进已点 |
| 局域网拉取中断 | 现有下载器的断点续传与重试（共享歌曲的地址跨重启不变，重启后能接着下） |

## 4. 接口定义

全部为 HTTP + JSON，仅监听局域网，无鉴权（见第 8 节）。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/ping` | 握手：服务名、版本、各网卡地址、曲库是否可用、歌曲数、已缓存数 |
| `POST` | `/api/catalog/query` | 曲库查询，请求 `{"sql": "...", "args": [...]}` |
| `GET` | `/api/songs/{file}` | 歌曲状态 |
| `POST` | `/api/songs/{file}/prepare` | 缺失则开始下载，立即返回当前状态 |
| `POST` | `/api/songs/{file}/cancel` | 取消正在进行的下载 |
| `GET` | `/files/{file}` | 歌曲文件，支持 `Range`、`HEAD` |
| `GET` | `/api/status` | 运行状况：活动下载及进度 |
| `GET` | `/` | 简易状态页（电脑浏览器打开） |
| UDP | `:8787` | 收到 `ktv-lan-discover` 时单播应答服务信息 |

`{file}` 就是曲库里的 `songs.filename`（例如 `4100007.ts`），去掉扩展名即歌曲源用的编号。

`POST /api/catalog/query`：

```json
// 请求
{"sql": "SELECT s.id, s.name ... WHERE s.deleted_at IS NULL AND (s.name_trim LIKE ?) LIMIT ? OFFSET ?",
 "args": ["%朋友%", 20, 0]}
// 响应：单元格保持 SQLite 类型（数字 / 字符串 / null）
{"ok": true, "columns": ["id", "name"], "rows": [["a03ed2f2-…", "一帘好梦"]]}
// 失败
{"ok": false, "code": "BAD_SQL", "error": "only SELECT is allowed"}
```

`GET /api/songs/{file}` 与 `POST .../prepare`：

```json
{"ok": true, "file": "4100007.ts", "status": "downloading",
 "progress": 37, "received": 26214400, "total": 70800000,
 "size": 0, "url": "/files/4100007.ts", "error": ""}
```

`status` 取值：`missing`（未下载）、`downloading`、`ready`、`failed`。

## 5. 电脑端设计

### 5.1 目录

```
lan-server/
  lan_server.py          入口：python lan_server.py [--db muse.db] [--songs DIR] [--port 8787]
  start.bat              Windows 双击启动
  lan_server/            httpd / catalog / songstore / songsource / tsdecrypt / discovery / config
  tests/                 单元测试与协议契约测试
  data/                  运行期数据（不入库）
    songs/               歌曲仓库
    device.json          歌曲源用的设备标识，首次运行生成
```

### 5.2 配置优先级

命令行 > 环境变量 > `lan-server/config.json` > 内置默认值。

| 项 | 默认 | 说明 |
|---|---|---|
| `db` | 仓库根目录的 `muse.db` | 曲库数据库，以只读方式打开 |
| `songs_dir` | `lan-server/data/songs` | 歌曲仓库 |
| `port` | `8787` | HTTP 与 UDP 共用 |
| `source` | 与 App 当前唯一歌曲源一致 | 可用 `KTV_SOURCE` 覆盖 |
| `resolution` | `720` | 与 App 一致 |
| `strict_url_check` | `true` | 拒绝广告域名与文件名和编号不符的地址 |

### 5.3 下载流水线（`songstore.py`）

1. 取地址：`i.php` 取 token，`/music/do.php` 取下载地址，参数与 App 内 JS 实现一致。
2. 下载到 `<文件名>.download`，256KB 分块，回调进度。
3. 偏移 500 处是加密签名时整文件解密（`tsdecrypt.py`）。
4. 校验：≥6MB、TS 同步字节、首尾 PTS 算出的时长 ≥60 秒，不通过则删除并记为失败。
5. 改名为正式文件，状态置 `ready`。

只有一个下载线程，按先来后到处理，避免对歌曲源并发请求。

### 5.4 AES 实现

解密用 AES-128-ECB、无填充。按顺序尝试 `cryptography`、`pycryptodome`，都没有时在 Windows 上回退到系统自带的 CNG（`bcrypt.dll`，经 `ctypes` 调用）。

### 5.5 曲库查询（`catalog.py`）

- 每线程一个连接，以 `mode=ro` 打开并执行 `PRAGMA query_only`。
- 只放行以 `SELECT` 或 `WITH` 开头的单条语句，最多 1000 个参数，最多返回 5000 行，单条查询超过 30 秒中断。
- 数据库文件被替换后，下一次查询自动重连。

### 5.6 发现（`discovery.py`）

UDP 8787 收到包含 `ktv-lan-discover` 的数据报时，向来源地址单播应答服务信息（含各网卡地址，电视优先选与自己同网段的）。电视端只收单播应答，不需要组播权限。

## 6. 电视端设计

### 6.1 文件

| 文件 | 职责 |
|---|---|
| `SongCatalog.kt` | 所有曲库查询（原 `MuseDatabase` 的 40 多个方法原样保留）改为 `POST /api/catalog/query`；60 秒结果缓存、4 秒熔断；主线程调用只读缓存、**绝不联网** |
| `LanServerClient.kt` | HTTP 客户端（`ping` / `query` / `songStatus` / `prepare` / `cancel` / `fileUrl`） |
| `LanServerDiscovery.kt` | 向各网卡的广播地址发送探测，收集 2.5 秒内的应答 |
| `LanSongFetcher.kt` | `prepare` → 每秒轮询 → 就绪后交给现有下载器；支持取消 |
| `TinyHttpServer.kt` | 极简 HTTP/1.1 服务（keep-alive、Range、流式应答）：SMB 回环代理与 JVM 测试的假服务器都用它 |
| `SmbClient.kt` / `SmbCrypto.kt` | 内建 SMB 2/3 客户端（见 6.3） |
| `SmbSongSource.kt` | `SmbStreamProxy`（回环代理）、`SmbSongSource`（连接 + 扫描 + 索引）、`SongSources`（U 盘索引与查找顺序） |
| `SongLibrary.kt` | 持有 `catalog`；`scanLocal()` 扫描本机 / 导入目录 / U 盘 |
| `SongOkDownloadManager.kt` | 新增 `urlProvider` 钩子：下载地址由外部来源给出，不再走歌曲源取址 |
| `KtvStore.kt` | 电脑端地址、共享参数、代理口令持久化到 `state.json` |
| `MainActivity.kt` | 设置页、点歌路由、U 盘原地播放、只删本机目录里的文件 |
| 已删除 | `MuseDatabase.kt`、`MuseDbSync.kt`、`DatabaseBootstrapper.kt`（曲库不再进 App） |

### 6.2 点歌路由

```
addToQueue(song) / play(song)
  └─ hasPlayableLocalFile(song)
        ├─ song.path 指向的文件在 → 本机播放（不变）
        └─ 不在 → adoptUsbSongFile：U 盘索引里有同名曲库文件 → 写回 song.path，原地播放
  └─ 都没有 → fetchSong(song)
        ├─ 共享索引里有 → downloadSong(song)   下载地址 = 本机代理 http://127.0.0.1:18790/smb/<口令>/<路径>
        ├─ 曲库里的歌       → LanSongFetcher.fetch(song)：电脑端 prepare + 轮询 → downloadSong(song)
        └─ 其它（网络曲库） → downloadSong(song)   原有在线取址
```

`downloadSong` 之后的「下载完成 → 本地文件播放」与以前完全相同。

### 6.3 内建 SMB 客户端

电视直接连 NAS / 电脑共享，不依赖任何第三方库，也不依赖系统是否带 SMB 功能。

- **只读**：协商 → NTLMv2 登录 → 连共享 → 列目录 / 读文件。不写、不删。
- **方言**：SMB 2.0.2 / 2.1 / 3.0 / 3.0.2。不支持 SMB1，也不支持 3.1.1。
- **签名**：只要填了账号就一律给请求签名（2.x 用 HMAC-SHA256，3.x 用 AES-CMAC），并校验服务端每个应答；没填账号是来宾会话，不签。
- **加密**：服务器要求加密传输（Samba 的 `smb encrypt = required`）时拒绝连接并提示。
- **登录**：没填域 / 工作组时用服务器自报的名字；账号密码错误提示"用户名或密码不对"。
- **读写**：所有请求在一把锁后面串行，一次最多读 63KB；连接断了下一次调用自动重连。
- **线程**：只能在后台线程调用。

### 6.4 共享扫描与回环代理

- 扫描在独立线程里逐层枚举共享（最多 12 层、40 万个文件），只记曲库命名的文件，建成「小写文件名 → 共享路径」的索引；同名只留一份。单个子目录读不了就跳过，配置的根目录打不开则报错。
- 扫描时机：App 启动、设置页保存 / 重新扫描、失败后每 2 分钟重试、网络恢复时。
- 本机代理只监听 `127.0.0.1:18790`（被占就顺延），地址形如 `http://127.0.0.1:18790/smb/<口令>/<路径>`。口令首次启动随机生成后保存在设置里，所以同一首歌的地址跨重启不变，下载器能断点续传。
- 代理支持 `Range`（区间、后缀、开口）、`HEAD`；文件不存在回 503，口令不对回 404。

### 6.5 设置页

设置 → 局域网点歌：

| 条目 | 行为 |
|---|---|
| 曲库服务 | 显示电脑端服务名、地址、曲库规模；操作"重新连接" |
| 搜索电脑上的服务 | 广播探测，多台时选一台 |
| 服务地址 | 手填 `IP[:端口]`，路由器不转发广播时用 |
| 共享歌曲 (SMB) | 显示连接 / 扫描状态与歌曲数；操作"添加 / 设置"打开表单（服务器、共享名、歌曲目录、用户名、密码、域），"保存并扫描"立即生效，"断开"停用 |
| U 盘歌曲 | 显示 U 盘上可原地播放的曲库歌曲数；操作"重新扫描" |

地址栏直接贴 `smb://主机/共享/目录` 或 `\\主机\共享\目录` 也能认。

设置 → 数据设置里的"U盘加歌"保持不变：U 盘上按"歌手+歌名"命名的歌曲会列在本地歌曲页。

### 6.6 线程约束

- 所有对电脑服务 / 共享的调用都在后台线程：浏览查询在 `io` 池，手机点歌页在本地 HTTP 服务的线程池，`prepare` 与轮询在 `ktv-lan` 线程，共享连接与扫描在 `ktv-smb-source` 线程，代理在 `ktv-smb-proxy-*` 线程。
- 主线程上的 `SongCatalog` 调用只读缓存；`SongSources` 的查找只做内存查表（U 盘的再加一次 `stat`）。

## 7. 关键决策

**D1 曲库只在电脑端。** `muse.db` 约 1GB，装进 App 既占空间又要同步；改为只读 SQL 透传后，App 的 40 多个查询原样保留，电脑端不维护第二套接口。安全边界由只读连接、`SELECT` 白名单、行数与时长限制保证。

**D2 共享上的歌先拉到本机再播，不直接流式播放。** 流式直读要改 `play`、`hasPlayableLocalFile`、重试、行状态等多处，而 IJK 对 HTTP TS 的拖动与稳定性没有电视无法验证。现在的做法只替换"下载地址从哪来"这一环，播放路径与以前完全相同，还能沿用下载后的文件校验（拦住共享上的坏文件）。回环代理已经支持 Range，以后要做流式直读时播放器直接用代理地址即可。

**D3 U 盘上的歌原地播放。** 与原有的"U盘加歌"一致，不复制、不占本机空间；也因此 App 只删本机歌曲目录里的文件，永远不动 U 盘上的。

**D4 SMB 客户端内建、零依赖。** 系统的 SMB 功能因 ROM 而异（很多盒子根本没有），第三方库又会让包变大并引入 ABI 兼容问题；点歌只需要协商、登录、列目录、读文件四步。

**D5 后端用 Python 标准库。** Windows 上无需安装依赖；接口与目录划分不依赖 Python，后续可以换语言实现。

## 8. 安全与边界

- 电脑端服务只应在可信家庭局域网使用，**不要做端口映射到公网**。
- 校验 `Host` 与 `Origin`：只接受 IP 字面量或 `localhost`，拒绝浏览器跨站请求。
- 曲库接口只读，歌曲目录之外的路径一律 404。
- Windows 首次运行会弹出防火墙授权，需要允许"专用网络"，否则电视连不上。
- 共享建议用**只读账号**：客户端本身只读，但账号权限由服务器决定。
- 共享密码保存在电视本机的 `state.json` 里（与已点列表等运行状态同一文件），不上传。
- 本机 SMB 代理只监听回环地址，地址里带每次安装固定的随机口令。

## 9. 验证

| 层 | 内容 | 结果 |
|---|---|---|
| 电脑端单元测试 | 解密与校验（合成 TS）、取址协议（模拟歌曲源）、Range 语义、仓库状态机、取消下载 | 73 项通过 |
| 电脑端真实数据 | 仓库根目录的 `muse.db`（710,978 首） | 语种 / 热门 / 拼音 / 中文 / 歌手 / 排行 / 按文件名查均正确 |
| 电视端 JVM 测试 | `LanServerClient`、`SongCatalog`、`LanSongFetcher`、`LanServerDiscovery`、`TinyHttpServer` | 44 项通过 |
| 电视端 JVM ↔ 真实电脑端 | 带真实 `muse.db` 的 `lan-server` | 通过 |
| SMB 加密向量 | MD4（RFC 1320）、AES-CMAC（RFC 4493）、NTLMv2 与签名向量（用 impacket 预先算出） | 11 项通过 |
| SMB 客户端 | 对 impacket 测试服务器：SMB 3.0.2 强制签名、2.1 强制签名、2.1 / 2.0.2 不强制、来宾；登录、分页列目录、整文件读、随机访问、重连、并发；错误口令 / 共享不存在 / 端口不通 | 8 项通过 |
| SMB 签名 | 两种强制签名模式下，测试服务器用 impacket 自己的实现校验电视端发出的**每个**请求 | 累计验签数千个请求，0 个失败 |
| 共享来源与代理 | 扫描索引、整文件 / 各种 Range / 断点续传 / HEAD、错误码、地址解析、失败退避 | 15 项通过 |
| 电视端构建 | `assembleDebug`、`lintRelease` 的 `NewApi` 为 0 | 通过（`lintRelease` 另有 6 个 master 上就存在的旧错误，发布构建只跑 fatal 级检查） |

复现：

```bash
# 电脑端
cd lan-server && python -B -m unittest discover -s tests
python lan_server.py --port 18787 --songs <临时目录>

# SMB 测试服务器（需要 pip install impacket；共享内容用 smb_fixture.py 生成）
python app/src/test/smb/smb_test_server.py <共享目录> 14453 plain <用户> <密码>   # 其余模式见脚本开头

# 电视端
./gradlew :app:testDebugUnitTest \
  -Dktv.lan.server=http://127.0.0.1:18787 -Dktv.smb.test=127.0.0.1 \
  -Dktv.smb.logs=<测试服务器日志目录>
./gradlew :app:assembleDebug :app:lintRelease
```

**没有验证、需要上电视确认的**：真实 NAS / Windows / Samba 共享（SMB 签名只对着 impacket 验过，3.1.1 专用服务器会连不上）、遥控器在设置页的焦点与表单输入、IJK 实际播放、老盒子上扫描大共享的耗时。

## 10. 后续候选

- 流式直读：电视不保存副本，直接播本机代理地址或 `http://电脑:8787/files/…`。
- 服务端队列：手机或电脑浏览器直接点歌，电视只负责播放。
- SMB 3.1.1（需要预认证完整性）与加密传输。
- 共享 / U 盘上按"歌手+歌名"命名的歌曲也能匹配到曲库。
