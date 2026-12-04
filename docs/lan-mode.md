# 局域网点歌（电脑端服务）设计

> 分支：`feature/lan-song-server`　版本：1.6.4　状态：已实现（一期）

## 1. 目标与范围

电脑（Windows）上运行一个局域网服务，电视上的 App 只做三件事：展示曲库、发起点歌、播放。
歌曲缺失时由**电脑端**去下载，电视不再直接访问歌曲源，也不再需要在本机安装约 1GB 的曲库数据库。

一期范围：

- 曲库查询（搜索、榜单、歌手、歌单、语种等）全部改由电脑端提供，电视端现有界面与手机点歌页不变。
- 点歌时电脑端保证歌曲就绪（缺失则下载、解密、校验），电视端经局域网拉取后播放。
- 电视端可自动发现电脑上的服务，也可以手动填写地址。

不在一期范围（见第 10 节）：电视流式直读、服务端队列、SMB/NAS 直读。

## 2. 总体架构

```mermaid
flowchart LR
  subgraph TV["电视 / 盒子（App，壳）"]
    UI["电视界面 + 手机点歌页"]
    Q["已点队列 / 播放状态机（不变）"]
    P["IJK 播放本地文件（不变）"]
    LDB["LanMuseDatabase<br/>替换曲库查询原语"]
    LF["LanSongFetcher<br/>prepare + 轮询进度"]
    DL["SongOkDownloadManager<br/>局域网拉取 + 校验"]
  end
  subgraph PC["Windows（lan-server，Python 标准库）"]
    API["HTTP API :8787"]
    CAT["catalog.py<br/>只读 SQLite"]
    STORE["songstore.py<br/>歌曲仓库 + 下载队列"]
    SRC["songsource.py<br/>取址"]
    DEC["tsdecrypt.py<br/>加密 TS 解密"]
    FILES["/files Range 文件服务"]
    UDP["UDP :8787 发现应答"]
  end
  DB[("muse.db<br/>约 71 万首")]
  SONGS[("data/songs/<br/>编号.ts")]
  NET(("歌曲源 / CDN"))
  LDB -- "POST /api/catalog/query" --> API
  UI -- "点歌" --> Q
  Q --> LF
  LF -- "POST /api/songs/{id}/prepare<br/>GET /api/songs/{id}" --> API
  API --> CAT
  CAT --> DB
  API --> STORE
  STORE -. "缺失时" .-> SRC
  SRC --> NET
  NET -- "TS 文件" --> STORE
  STORE --> DEC
  DEC --> SONGS
  LF -. "就绪" .-> DL
  DL -- "GET /files/{文件名}" --> FILES
  FILES --> SONGS
  DL -- "校验通过并落盘" --> P
```

纯文本版：

```
┌──────────── 电视（App，壳）────────────┐          ┌──────────── Windows（lan-server）────────────┐
│ 界面 / 手机点歌页 / 已点队列 / 播放     │   HTTP   │ 曲库查询（muse.db，只读）                     │
│  ├ 搜索、榜单、歌手、歌单 ──────────────┼─────────▶│ 歌曲仓库 data/songs/<编号>.<扩展名>            │
│  ├ 点歌 ──▶ prepare ───────────────────┼─────────▶│   缺失 → 取址 → 下载 → 解密 → 校验 → 落盘     │
│  ├ 轮询进度 ◀──────────────────────────┼──────────│ 就绪                                           │
│  ├ 局域网拉取文件 ◀────────────────────┼──────────│ Range 文件服务                                 │
│  └ 本地校验 → 播放（现有流程不变）      │          │ UDP 8787 发现应答                              │
└───────────────────────────────────────┘          └───────────────────────────────────────────────┘
```

| 位置 | 组件 | 职责 |
|---|---|---|
| 电脑 | `lan_server/httpd.py` | HTTP 接口、Range 文件服务、状态页 |
| 电脑 | `lan_server/catalog.py` | 只读 SQLite 查询，仅放行 `SELECT` |
| 电脑 | `lan_server/songstore.py` | 歌曲仓库、单线程下载队列、进度与状态 |
| 电脑 | `lan_server/songsource.py` | 歌曲源取址协议（与 App 内 JS 实现一致） |
| 电脑 | `lan_server/tsdecrypt.py` | 加密 TS 解密（移植自 `TsDecryptor.kt`） |
| 电脑 | `lan_server/discovery.py` | UDP 发现应答 |
| 电视 | `LanMuseDatabase` | 继承 `MuseDatabase`，把查询原语改为远程调用 |
| 电视 | `LanServerClient` | HTTP 客户端 |
| 电视 | `LanSongFetcher` | prepare、轮询进度、取消 |
| 电视 | `LanServerDiscovery` | UDP 广播发现服务 |

## 3. 关键流程

```mermaid
sequenceDiagram
  autonumber
  actor U as 用户（遥控器/手机）
  participant TV as App
  participant PC as lan-server
  participant SRC as 歌曲源 / CDN
  U->>TV: 搜索 / 浏览
  TV->>PC: POST /api/catalog/query
  PC-->>TV: columns + rows
  U->>TV: 点歌
  TV->>PC: POST /api/songs/4100007.ts/prepare
  alt 电脑已有文件
    PC-->>TV: status = ready
  else 电脑缺文件
    PC-->>TV: status = downloading
    PC->>SRC: i.php 取 token，do.php 取地址
    PC->>SRC: 下载 TS
    PC->>PC: 解密（如加密）→ 校验 → 落盘
    loop 每秒
      TV->>PC: GET /api/songs/4100007.ts
      PC-->>TV: status = downloading, progress
    end
    PC-->>TV: status = ready
  end
  TV->>PC: GET /files/4100007.ts（支持 Range）
  PC-->>TV: 文件内容
  TV->>TV: 校验（≥6MB、TS、≥60 秒）→ 加入已点 → 播放
```

失败与降级：

| 情况 | 电脑端 | 电视端 |
|---|---|---|
| 电脑服务未启动 / 地址变了 | — | 提示"未连接到电脑点歌服务"；启动时自动发现一次并更新地址 |
| 歌曲源取址失败 | `status=failed`，带原因 | 提示"电脑端获取失败：原因"，歌曲不进已点 |
| 下载中断 | 最多重试 3 次，每次重新取址 | 同上 |
| 文件校验不通过（试听片段、非 TS） | 删除临时文件，`status=failed` | 同上 |
| 局域网拉取中断 | — | 沿用现有下载器的断点续传与重试 |
| 电视已有本地文件 | 不参与 | 直接本地播放，行为与现在一致 |

## 4. 接口定义

全部为 HTTP + JSON，仅监听局域网，无鉴权（见第 8 节）。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/ping` | 握手与测试连接：服务名、版本、曲库是否可用、歌曲数、已缓存数 |
| `POST` | `/api/catalog/query` | 曲库查询，请求 `{"sql": "...", "args": [...]}` |
| `GET` | `/api/songs/{file}` | 歌曲状态 |
| `POST` | `/api/songs/{file}/prepare` | 缺失则开始下载，立即返回当前状态 |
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

`GET /api/songs/{file}` 与 `POST .../prepare` 返回同一结构：

```json
{"ok": true, "file": "4100007.ts", "status": "downloading",
 "progress": 37, "received": 26214400, "total": 70800000,
 "size": 0, "url": "/files/4100007.ts", "error": ""}
```

`status` 取值：`missing`（未下载）、`downloading`、`ready`、`failed`。`url` 是相对路径，电视端拼上服务地址使用。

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

1. 取地址：`i.php` 取 token，`/music/do.php` 取下载地址。参数顺序、签名拼接、请求头与 App 内 JS 实现一致（只发 `Host` 与 `Accept: */*`）。`do.php` 返回非 200 时等 3 秒用同一 token 重试一次。
2. 下载到 `<文件名>.download`，256KB 分块，回调进度。
3. 偏移 500 处是加密签名时整文件解密（`tsdecrypt.py`），解密结果覆盖原文件。
4. 校验：≥6MB、TS 同步字节、首尾 PTS 算出的时长 ≥60 秒（移植自 `SongFileValidator.kt`），不通过则删除并记为失败。
5. 改名为正式文件，状态置 `ready`。

只有一个下载线程，按先来后到处理，避免对歌曲源并发请求。

### 5.4 AES 实现

解密用 AES-128-ECB、无填充。按顺序尝试 `cryptography`、`pycryptodome`，都没有时在 Windows 上回退到系统自带的 CNG（`bcrypt.dll`，经 `ctypes` 调用）。三者都不需要额外安装即可在 Windows 上运行。

### 5.5 曲库查询（`catalog.py`）

- 每线程一个连接，以 `mode=ro` 打开并执行 `PRAGMA query_only`。
- 只放行以 `SELECT` 或 `WITH` 开头的单条语句，最多 64 个参数，最多返回 5000 行，单条查询超过 30 秒中断。
- 数据库文件被替换（例如换了新版曲库）后，下一次查询自动重连。

### 5.6 发现（`discovery.py`）

UDP 8787 收到包含 `ktv-lan-discover` 的数据报时，向来源地址单播应答服务信息。电视端只收单播应答，因此不需要组播权限。

## 6. 电视端设计

### 6.1 改动点

| 文件 | 改动 |
|---|---|
| `MuseDatabase.kt` | 改为可继承；把 `Cursor` 访问抽象成 `Row`，`rows()` / `count()` 成为可覆盖的原语 |
| `LanMuseDatabase.kt`（新） | 覆盖原语，改为 `POST /api/catalog/query`；带 60 秒结果缓存；主线程调用只读缓存、绝不联网 |
| `LanServerClient.kt`（新） | `ping` / `query` / `songStatus` / `prepare` / `fileUrl` |
| `LanServerDiscovery.kt`（新） | 向各网卡的广播地址发送探测，收集 2.5 秒内的应答 |
| `LanSongFetcher.kt`（新） | prepare → 每秒轮询 → 就绪后交给现有下载器；支持取消 |
| `LanSettings.kt`（新）、`KtvStore.kt` | 开关、服务地址持久化到 `state.json` |
| `SongLibrary.kt` | `muse` 可在本地库与局域网库之间切换 |
| `SongOkDownloadManager.kt` | 新增 `lanSource` 钩子：重试时仍从电脑取，不回落到歌曲源 |
| `MainActivity.kt` | 设置页入口、点歌路由、启动提示、进度展示 |
| `app/build.gradle` | 版本 1.6.4 / versionCode 47 |

### 6.2 点歌路由

```
addToQueue(song)
  └─ 已有本地文件 → 直接进队列（不变）
  └─ 否则 → fetchSong(song)
        ├─ 局域网模式关闭 → downloadSong(song)        （现有在线取址）
        └─ 局域网模式开启 → LanSongFetcher.fetch(song)
              ├─ prepare + 轮询（独立线程 ktv-lan，不占 io 池）
              ├─ 就绪 → song.downloadUrl = 电脑文件地址 → downloadSong(song)
              └─ 失败 → 提示原因，不进已点
```

`play()` 遇到没有本地文件的当前歌曲时同样走 `fetchSong`，下载完成后由现有的 `switchToLocalPlayback` 接上。

### 6.3 线程约束

- 所有对电脑服务的调用都在后台线程：浏览查询在 `io` 池，手机点歌页在本地 HTTP 服务的线程池，prepare 与轮询在独立的 `ktv-lan` 线程。
- 轮询不占用 `SongOkDownloadManager` 的 `io` 线程，避免重现"切歌任务被长任务排队饿死"的老问题。
- `LanMuseDatabase` 在主线程被调用时只读缓存，未命中返回空并告警一次。

### 6.4 设置页

设置 → 局域网点歌：

| 条目 | 行为 |
|---|---|
| 局域网点歌（开关） | 开启后曲库与取歌改走电脑服务 |
| 电脑服务 | 显示当前服务名与地址；操作"搜索"弹出发现到的服务列表 |
| 手动输入地址 | 无法自动发现时填写 `http://IP:端口` |
| 测试连接 | 显示曲库歌曲数与已缓存歌曲数 |

开启局域网模式后，启动时若曲库不可用，提示改为"未连接到电脑点歌服务"，不再弹"安装曲库"。

## 7. 关键决策

**D1 队列留在电视端。** 已点队列、原伴唱、公放随机播等逻辑都在 `MainActivity` 的状态机里，改到服务端会同时动播放链路和手机点歌页，风险与一期目标不匹配。接口已按"电脑端无状态"设计，后续要做服务端队列不需要改传输层。

**D2 一期电视仍保留一份本地副本，播放走现有"下载完成 → 本地文件播放"路径。** 流式直读要改 `play`、`hasPlayableLocalFile`、重试、行状态等多处，并且 IJK 对 HTTP TS 的拖动与稳定性无法在没有电视的情况下验证。一期只替换"取址"这一环，播放路径与现在完全相同。电视存储紧张时可继续使用现有的"自动删歌 / 预留空间"设置。电脑端已经按 Range 文件服务实现，二期做流式直读时后端不需要改。

**D3 曲库查询用只读 SQL 透传，而不是在电脑端重写 40 多个查询接口。** App 的所有查询都收敛在 `rows()` / `count()` 两个原语里，透传可以原样保留搜索、筛选、分页行为，电脑端不维护第二份 SQL。安全边界由只读连接、`SELECT` 白名单、行数与时长限制保证。

**D4 后端用 Python 标准库。** 本机已有 Python 3.14，无需安装依赖；Go 需要额外装工具链。接口与目录划分不依赖 Python，后续可以换语言实现。

**D5 电脑端不发 `whoami` 心跳。** 只保留取址必需的两个请求。电视端自己的心跳逻辑不变。

## 8. 安全与边界

- 服务只应在可信家庭局域网使用，**不要做端口映射到公网**。
- 校验 `Host` 与 `Origin`：只接受 IP 字面量或 `localhost`，拒绝浏览器跨站请求。
- 曲库接口只读，歌曲目录之外的路径一律 404，文件名只允许字母、数字、点、下划线、连字符。
- Windows 首次运行会弹出防火墙授权，需要允许"专用网络"，否则电视连不上。
- 歌曲内容与解密密钥的版权风险与现有 App 相同，见仓库 LICENSE 与 README 声明。

## 9. 验证

| 层 | 内容 |
|---|---|
| 电脑端单元测试 | 解密与校验（合成 TS）、取址协议（模拟歌曲源，校验签名）、Range 语义、仓库状态机 |
| 电脑端真实数据 | 用仓库根目录的 `muse.db` 跑 App 实际使用的 SQL |
| 电视端 JVM 测试 | `LanServerClient`、`LanMuseDatabase` 行映射、`LanSongFetcher` 状态机（内置假服务） |
| 电视端构建 | `assembleDebug`、`lintRelease` 的 `NewApi` 为 0 |
| 联调 | 电脑端真实服务 + 电视端 JVM 客户端对同一个接口做契约测试 |
| 上机 | 需要在电视上确认：发现、搜索、点歌、播放、断开电脑后的提示 |

## 10. 二期候选

- 流式直读：电视不保存副本，直接播 `http://电脑:8787/files/…`。
- 服务端队列：手机或电脑浏览器直接点歌，电视只负责播放。
- 列表标记"电脑已缓存"，以及按需预取。
- SMB / NAS 目录作为额外歌曲仓库。
