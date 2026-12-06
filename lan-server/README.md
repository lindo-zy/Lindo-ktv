# 灵动 KTV 局域网点歌服务（lan-server）

跑在局域网里一台电脑（Windows / Linux / macOS）上的小服务。电视上的灵动 KTV App 连上它之后：

- **曲库查询**走电脑上的 `muse.db`（71 万首），电视不需要再下载 1GB 的曲库；
- **点歌**时如果电脑上还没有这首歌，由电脑去歌曲源取址、下载、解密、校验，存进歌曲仓库；
- 电视端把电脑上就绪的歌曲拉到本地后，用原有的本地播放链路播放。

歌曲文件也可以不放在电脑上：电视会先看**U 盘**、再看**局域网共享（NAS / SMB，电视直连）**上有没有这首歌，
两处都没有才来找电脑。共享在电视端「设置 → 局域网点歌 → 共享歌曲 (SMB)」里填地址和账号。

整体设计与取舍见仓库根目录的 [`docs/lan-mode.md`](../docs/lan-mode.md)。

只依赖 Python 3.8+ 标准库。AES 解密在 Windows 上用系统自带的 CNG，所以 **Windows 下不需要 pip install 任何东西**；
装了 `cryptography` 或 `pycryptodome` 时优先用它们。**非 Windows 系统需要先 `pip install cryptography`**，
否则下载到的加密歌曲无法解密（状态页会给出「没有可用的 AES 实现」）。

## 快速开始（Windows）

1. 安装 Python 3（勾选 *Add python.exe to PATH*），或从 [python.org](https://www.python.org/downloads/windows/) 下载安装。
2. 准备曲库 `muse.db`：放到 `lan-server/muse.db`，或仓库根目录的 `muse.db`（与 App 同步下来的官方曲库是同一个文件）。
3. 双击 `start.bat`（或在本目录执行 `python lan_server.py`）。

```
灵动 KTV 局域网点歌服务已启动
  电视端地址：http://192.168.31.105:8787
  电视端操作：设置 → 局域网点歌 → 搜索电脑上的服务（搜不到就选「服务地址」手动填）
  曲库：可用，710978 首歌曲  (D:\github\Lindo-ktv\muse.db)
  歌曲仓库：D:\github\Lindo-ktv\lan-server\data\songs
```

4. 首次运行 Windows 会弹「防火墙」提示：**勾选「专用网络」并点「允许访问」**，否则电视连不上。
   如果网络被识别为「公用网络」，要么把它改成「专用网络」，要么手动放行端口（见下文）。
5. 电视端：设置 → 局域网点歌 → 「搜索电脑上的服务」→ 选中你的电脑。
   同一页的「曲库服务」一行会显示已连接的服务名和曲库规模。

浏览器打开 `http://<电脑IP>:8787/` 可以看到状态页（曲库概况、已缓存歌曲、正在下载的任务）。
`http://<电脑IP>:8787/pick` 是**点歌台**：搜索曲库、点歌入队、实时查看已点队列（手机 / 电脑浏览器都能用）。
队列持久化在 `data/queue.json`，电脑或电视重启都不丢。

## 命令行与配置

```
python lan_server.py [--db muse.db] [--songs DIR] [--port 8787] [--no-strict-url]
                    [--smb-port 14450] [--smb-root DIR] [--no-smb]
```

优先级：命令行 > 环境变量 > `lan-server/config.json` > 内置默认值。
把 `config.example.json` 复制成 `config.json` 后按需修改：

| 字段 | 默认 | 说明 |
|---|---|---|
| `port` | `8787` | HTTP 与 UDP 发现共用的端口 |
| `db` | 自动查找 | 曲库数据库路径，相对路径以 `lan-server/` 为基准 |
| `songs_dir` | `data/songs` | 歌曲仓库（电脑上已下载的歌曲） |
| `resolution` | `720` | 向歌曲源请求的清晰度 |
| `strict_url_check` | `true` | 拒绝歌曲源返回的广告地址与文件名不符的地址，**不要关** |
| `smb_enabled` | `true` | 是否随服务启动内置 SMB 共享（需 `impacket`） |
| `smb_port` | `14450` | SMB 监听端口（445 需管理员且常被系统占用） |
| `smb_share` | `SONGS` | SMB 共享名 |
| `smb_root` | 同 `songs_dir` | SMB 共享目录 |
| `smb_user` / `smb_password` | 空 | 留空为来宾可读；填了则要求 NTLMv2 登录 |

环境变量：`KTV_LAN_DB`、`KTV_LAN_SONGS_DIR`、`KTV_LAN_PORT`、`KTV_RESOLUTION`、
`KTV_MAC` / `KTV_SN`（设备身份，未配置时随机生成并保存到 `data/device.json`）、
`KTV_SOURCE` / `KTV_APP_ID` / `KTV_APP_KEY` / `KTV_SDK_KEY`。

⚠️ **歌曲源密钥与设备 SN 属敏感信息，不入库**（2026-12-06 起）：必须在
`lan-server/config.json`（已 gitignore，模板见 `config.example.json`）或上述环境变量中
配置，缺失时启动直接报错。TS 解密密钥表同样不入库，放 `lan-server/local_keys.json`
（模板见 `local_keys.example.json`，可用 `KTV_DECRYPT_KEYS_FILE` 指定路径）。
详见仓库根 `AGENTS.md`「敏感信息管理」。

`config.json`、`data/` 都是本机数据，已被 `.gitignore` 忽略，不会被提交。

## 接口

全部是普通 HTTP/1.1，电视端用 `HttpURLConnection` 直连，没有任何依赖。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/ping` | 握手：`{ok, name, version, port, addresses:[…], catalog:{available, path, songs, singers, error}, songs_cached, downloading:[…]}` |
| POST | `/api/catalog/query` | 请求体 `{"sql": "SELECT …", "args": [...]}`，返回 `{ok, columns, rows}`。只读：只放行 `SELECT` / `WITH` 单条语句，最多 1000 个参数、5000 行、30 秒 |
| GET | `/api/songs/{文件名}` | 歌曲状态：`missing`（电脑上没有）/ `downloading`（带 `progress`、`received`、`total`）/ `ready`（带 `url`、`size`）/ `failed`（带 `error`） |
| POST | `/api/songs/{文件名}/prepare` | 没有就排队下载，立即返回当前状态（就绪 200，否则 202） |
| POST | `/api/songs/{文件名}/cancel` | 取消这首歌正在进行的下载，返回当前状态（带 `cancelled`） |
| GET | `/files/{文件名}` | 歌曲文件本体，支持单段 `Range`（`206` / 不满足 `416`），供电视端多线程下载 |
| POST | `/api/queue` | 点歌入队：请求体 `{"file","by","title","singer"}`，返回 `{ok, item}`（201） |
| GET | `/api/queue` | 队列列表：`{ok, items:[{id,file,title,singer,by,added_at}]}` |
| GET | `/api/queue/next` | 队头待播：`{ok, item}`，队列空时 `item` 为 `null` |
| POST | `/api/queue/{id}/done` | 播完出队：`{ok, removed}` |
| DELETE | `/api/queue/{id}` | 删除队列中的某一项：`{ok, removed}` |
| POST | `/api/queue/{id}/top` | 置顶：`{ok, moved}`（已在队头或不存在时为 false） |
| POST | `/api/queue/clear` | 清空整个队列：`{ok, cleared}` |
| GET | `/api/lists` | 歌单概要：`{ok, lists:[{id,name,count,created_at}]}` |
| POST | `/api/lists` | 新建歌单：`{"name"}`，返回 `{ok, list}`（201） |
| GET | `/api/lists/{id}` | 歌单详情（含 `items`） |
| POST | `/api/lists/{id}/rename` | 改名：`{"name"}` |
| DELETE | `/api/lists/{id}` | 删除歌单（不删歌曲缓存） |
| POST | `/api/lists/{id}/items` | 加歌：`{"file","title","singer"}`；同文件已在歌单内返回 409 |
| DELETE | `/api/lists/{id}/items/{文件名}` | 从歌单移除一首 |
| POST | `/api/lists/{id}/enqueue` | 整单推入点歌队列：`{ok, queued}` |
| GET | `/api/admin/stats` | 后台概览：曲库、缓存数量与占用、下载中、队列、歌单、SMB 状态 |
| GET | `/api/admin/cached` | 已缓存文件列表（含大小，按大小降序） |
| POST | `/api/admin/cache-status` | 批量查缓存：`{"files":[…]} → {ok, cached:{文件名:大小}}`，只查当前结果页，避免整表下发 |
| DELETE | `/api/cache/{文件名}` | 删除一首歌的本地缓存（电视再点会重新下载） |
| UDP | 同端口 | 收到内容含 `ktv-lan-discover` 的数据报后，向来源地址单播应答 `/api/ping` 的内容并附带 `"type":"ktv-lan-server"` |

## 管理后台 `/admin`

`http://<电脑IP>:8787/admin` 是后台管理页（**局域网直接访问，不做登录**），四个标签：

- **搜歌**：按歌名 / 歌手 / 文件名搜曲库，结果直接标「已缓存 / 未缓存」，可勾选批量下歌、批量点歌、加入歌单
- **下载管理**：正在下载（进度 + 取消）、已缓存列表（按占用排序 + 删除）
- **歌单与队列**：自定义歌单的增删改、整单下歌 / 整单推入队列；当前点歌队列的置顶、删除、清空
- **曲库**：曲库总数 / 歌手数 / 缓存占用、占用最大的缓存清理

歌单持久化在 `data/playlists.json`（原子落盘），点歌队列在 `data/queue.json`。

> ⚠️ 后台没有登录，只适合可信家庭局域网。**不要把 8787 端口映射到公网**。

## 内置 SMB 共享

后端启动时会**同时**把歌曲目录以只读方式共享出去（默认端口 `14450`，共享名 `SONGS`，来宾可读），
这样电视端既可以用 HTTP，也可以直接从 SMB 扫描到「已经下载好的歌曲」，不必等电脑端下载。

```bash
python lan_server.py --songs "D:/KTV"            # 同时启动 HTTP(8787) 与 SMB(14450)
python lan_server.py --smb-root "D:/KTV" --smb-port 14450
python lan_server.py --no-smb                    # 只跑 HTTP
```

需要 `pip install impacket`；没装时 SMB 自动跳过，曲库查询 / 下载 / HTTP 文件服务不受影响。
端口用 14450 而不是 445：445 需要管理员权限且通常已被 Windows 系统 SMB 占用。

电视端在「设置 → 局域网共享」填 `192.168.x.x` + 端口 `14450` + 共享名 `SONGS` 即可。

> SMB 共享的是整个歌曲目录，**只放歌曲**，不要在里面留配置、脚本或隐私文件。

访问限制（防浏览器里的网页跨站调用）：`Host` 必须是 IP 或 `localhost`；带 `Origin` 时来源主机也必须是 IP。
文件名只接受曲库里的 `songs.filename`（字母数字开头，单段，带扩展名），杜绝路径穿越。

## 电脑端做了哪些保证

- **歌曲源协议**与 App 内 `ktv_api.js` 完全一致（同样的参数顺序、签名、只带 `Host` 与 `Accept` 的「干净请求」），
  非 200 等 3 秒重试一次；取到的地址先过广告闸门（`*.ac16.vip`、`/ad_files/`、`my_ad_video`、`.ts` 文件名必须等于点歌编号），
  跟随跳转后的最终地址再校验一次。
- **下载 → 解密 → 校验**在一条后台线程里排队进行（歌曲源对并发敏感，排队比并发稳）；
  解密移植自 App 的 `TsDecryptor.kt`（三张密钥表由该文件生成，测试会比对），校验移植自 `SongFileValidator.kt`
  （≥6MB、TS 同步字节、从头尾 PTS 算时长 ≥60 秒），试听片段、广告、残缺文件都会被拒绝并清理。
- 单首失败自动重试 3 次（每次重新取址）；失败记录保留 10 分钟，避免同一首坏歌被反复触发。
- 临时文件（`*.download` / `*.decrypted`）启动时清理；下载中途关掉服务不会留下半截的「正式」文件。

## 常见问题

**电视搜不到电脑**
- 确认两者在同一网段、路由器没有开「AP 隔离」；电脑的防火墙已放行（专用网络）。
- 手动放行端口（管理员 PowerShell）：
  `New-NetFirewallRule -DisplayName "灵动KTV局域网点歌" -Direction Inbound -Protocol TCP,UDP -LocalPort 8787 -Action Allow -Profile Private,Domain`
- 路由器不转发广播时，在电视端选「手动输入地址」，填启动窗口里的「电视端地址」。
- 启动窗口列出多个地址时（装了虚拟网卡 / 代理软件），用排在第一个的那个。

**搜索到了但「曲库服务」一行仍显示未连接**：多半是防火墙；`ping` 通不代表端口通，可在手机浏览器打开 `http://电脑IP:8787/api/ping` 验证。

**点歌后一直「电脑下载中」**：打开 `http://电脑IP:8787/` 看「正在下载」与失败原因。常见：
- 电脑开了全局代理（TUN 模式）：歌曲源按出口 IP 识别设备，出口 IP 变了会被拒绝。把歌曲源设为直连，或暂时关掉代理。
- 歌曲源试用窗口到期：与 App 直接下载时的表现一致。

**曲库不可用**：用 `--db` 指定 `muse.db`；文件损坏时换一份好的。Windows 上要替换正在使用的 `muse.db`，先停止服务。

**电视端「共享歌曲 (SMB)」连接失败**：副标题会写明原因（用户名或密码不对、服务器上没有这个共享、连不上等）。
只支持 SMB 2.0.2 / 2.1 / 3.0 / 3.0.2，不支持 SMB1 与 3.1.1；服务器要求加密传输时也连不上。
共享里的歌曲要按曲库命名（`编号.ts` / `编号.mp3`）才会被认出来。

**换端口**：`config.json` 的 `port` 或 `--port`；电视端重新搜索或改手动地址。

## 测试

```
cd lan-server
python -B -m unittest discover -s tests
```

`tests/test_catalog.py` 里的 `RealCatalogTest` 会在仓库根目录存在真实 `muse.db` 时，用它跑电视端实际会发送的语句
（不存在时自动跳过）。其余测试全部使用内存里合成的 TS 与本机回环上的假歌曲源 / 假 CDN，不访问外网。
