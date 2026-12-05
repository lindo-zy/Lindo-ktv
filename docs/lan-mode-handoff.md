# 局域网点歌：交接说明

> 分支：`feature/lan-song-server`　版本：1.6.4（versionCode 47）　更新：2026-12-05
> 设计与接口见 [lan-mode.md](lan-mode.md)；本文只讲**现状、怎么验证、还剩什么、接手时要注意什么**。

## 1. 一句话现状

电脑上运行 `lan-server`（Python 标准库，无需装依赖），电视上的 App 只是一个壳：曲库（`muse.db`，约 71 万首）只在电脑上，
电视通过网络查曲库；歌曲文件按 **本机缓存 → U 盘 → 局域网共享（SMB，电视直连）→ 电脑端服务** 的顺序获取，
电脑上也没有时由电脑去歌曲源下载、解密、校验。

**代码已全部提交在本地分支，未推送、未发布。** 四个提交：

| 提交 | 内容 |
|---|---|
| `4fd44f1` | 设计图 |
| `9f75bdf` | 电脑端服务 `lan-server` |
| `96c3b43` | 电视端改成纯壳 + 三种歌曲来源（U 盘 / SMB / 电脑端）+ 设置页 + 测试 |
| `458ad2f` | 修复 SMB 表单窗口过矮（「密码」「域」两行被裁掉且滚不到） |

## 2. 已经做到什么程度

| 层 | 内容 | 结果 |
|---|---|---|
| 电脑端单元测试 | 解密与校验、取址协议（模拟歌曲源）、Range 语义、仓库状态机、取消下载 | **73 / 73 通过** |
| 电脑端真实数据 | 仓库根目录的 `muse.db`（710,978 首）查询；真实下载并解密一首歌（`7428386.ts`，52MB） | 通过 |
| 电视端 JVM 测试 | `LanServerClient` 15、`LanServerDiscovery` 6、`LanSongFetcher` 9、`SongCatalog` 13、`SmbCrypto` 11、`SmbClient` 8、`SmbSongSource` 15、`SongFileValidator` 2 | **80 / 80 通过** |
| 电视端 ↔ 真实电脑端 | `RealLanServerTest` 对着带真实 `muse.db` 的 `lan-server` | 通过 |
| SMB 协议 | 对 impacket 测试服务器：3.0.2 强制签名、2.1 强制签名、2.1 / 2.0.2 不强制、来宾；错误口令 / 共享不存在 / 端口不通 | 通过（签名由 impacket 独立校验） |
| 构建 | `assembleDebug`、`assembleRelease`；`lintRelease` 的 `NewApi` 为 0 | 通过 |
| 模拟器冒烟（Android 11 TV 1080p，release 包） | 启动不崩；手填服务地址后连上真实电脑端（「已连接 … · 曲库 710978 首」）；设置页「局域网点歌」五项与副标题完整显示；SMB 表单六项一屏可见、触屏逐栏输入各归各位；填 `10.0.2.2:14453` 保存后立即显示「已连接 …/SONGS · 4 首歌曲」（电视端内建 SMB 客户端在设备上完成登录、扫描、建索引） | 通过（**点歌取歌的链路还没在模拟器上走**，见第 4 节） |

提交后用恢复的代码重跑过：JVM 80 项、电脑端 73 项全部通过（对着真实电脑端服务和真实 SMB 测试服务器）。
本机的测试包：`maidong-ktv-1.6.4-局域网点歌-双ABI-release.apk`（仓库根目录，不入库；用本机的**测试密钥**签名，见第 6 节第 12 条）。

## 3. 怎么构建、怎么跑测试

### 3.1 电视端

```bash
# JDK 17 + Android SDK（platforms;android-35、build-tools、platform-tools）
# sdk.dir 写在 local.properties（不入库）。
# 注意 gradle.properties 也在 .gitignore 里：新克隆出来要自己建，至少要有下面三项，
# 否则 androidx 依赖解析不过 / 新版 SDK 会报 compileSdk 警告：
#   org.gradle.jvmargs=-Xmx4g -Dfile.encoding=UTF-8
#   android.suppressUnsupportedCompileSdk=35
#   android.useAndroidX=true
./gradlew :app:assembleDebug :app:assembleRelease
./gradlew :app:lintRelease        # 发布构建的闸门是 NewApi 必须为 0；另有 6 个 master 上就存在的旧错误

# 单元测试（不连外部服务时，SMB / 真实服务两类测试会自动跳过）
./gradlew :app:testDebugUnitTest

# 连真实电脑端服务 + SMB 测试服务器跑全量（80 项）
./gradlew :app:testDebugUnitTest \
  -Dktv.lan.server=http://127.0.0.1:18787 \
  -Dktv.smb.test=127.0.0.1 -Dktv.smb.logs=<测试服务器日志所在目录>
```

`-Dktv.smb.logs` 是可选的：给了的话签名测试会去读服务器日志，断言每个请求都是 `SIGNATURE OK`、没有 `BAD SIGNATURE`；
日志文件名固定为 `smb_signing3.log`、`smb_signing21.log`。

### 3.2 电脑端

```bash
cd lan-server
python -B -m unittest discover -s tests          # 73 项，纯标准库

# 起一个带真实曲库的服务供联调（曲库默认读仓库根目录的 muse.db，该文件不入库）
python lan_server.py --port 18787 --songs <歌曲仓库目录>
```

Windows 上可以双击 `lan-server/start.bat`。首次运行会弹防火墙授权，需要允许「专用网络」，否则电视连不上。
配置优先级：命令行 > 环境变量 > `lan-server/config.json` > 默认值，见 [lan-server/README.md](../lan-server/README.md)。

### 3.3 SMB 测试服务器

需要 `pip install impacket`（本机装在用户态虚拟环境里即可）。

```bash
python app/src/test/smb/smb_fixture.py <共享目录>                       # 生成确定性的测试文件（会清空该目录）
python app/src/test/smb/smb_test_server.py <共享目录> 14450 signing3  ktv secret123
python app/src/test/smb/smb_test_server.py <共享目录> 14451 signing21 ktv secret123
python app/src/test/smb/smb_test_server.py <共享目录> 14452 plain            # 来宾
python app/src/test/smb/smb_test_server.py <共享目录> 14453 plain     ktv secret123
python app/src/test/smb/smb_test_server.py <共享目录> 14454 plain002  ktv secret123
```

端口、模式、账号是固定的（测试里写死），共享名固定为 `SONGS`。排查协议问题时加环境变量 `SMB_TEST_LOG=INFO` 看 impacket 的处理日志。
服务器只监听 127.0.0.1，所以电视端的 JVM 测试只能在电脑本机跑。

### 3.4 模拟器冒烟（本机已建好的环境）

- AVD 名 `ktv`（Android 11 TV，1080p，`tv_1080p` profile），无窗口启动后序列号 `emulator-5554`。
- 模拟器里访问电脑上的服务用 `10.0.2.2`（例如 `10.0.2.2:18787`、SMB 服务器 `10.0.2.2:14453`）。
- 用 `adb shell input tap` 驱动界面时，**输入法弹出后弹窗会被顶起，按写死的坐标点会点错**；
  用 `uiautomator dump` 按控件文字定位再点。

## 4. 还没验证的（接手后优先做）

按优先级排。前两项做完之前不要发包给用户。

1. **模拟器上把「点歌 → 取歌 → 播放」各走一遍**（连接、扫描、表单都已验证；下载与播放还没有在设备上跑过）：
   - SMB：设置里的共享已指向测试服务器（`10.0.2.2:14453` / `SONGS` / `ktv` / `secret123`）。把一首真实歌曲按曲库命名放进
     测试共享（如 `<共享目录>/real/7428386.ts`，文件在电脑端的歌曲仓库里），在「歌名」里搜到这首歌并点歌 →
     应提示「正在从共享下载…」→ 经本机回环代理（`127.0.0.1:18790`）拉取、校验、落盘、播放。
     注意测试共享里现成的 4 个文件都是几十 KB 到 1.5MB 的假数据，只能用来验证「文件无效 → 改走电脑端」这条失败分支。
   - 电脑端：先在设置里「断开」共享并删掉本机已下载的那首，再点同一首歌 → 提示「已通知电脑准备…」→ 电脑端 `prepare` 就绪后拉取播放。
   - U 盘：在模拟器里建 `/storage/<ID>/KTV/<曲库文件名>.ts`（需要 `adb root`），设置页「U 盘歌曲 → 重新扫描」后点歌，应原地播放、不复制。
   - 每一步看 `adb logcat` 有没有崩溃和 `MiliLog` 的告警。
2. **遥控器实际操作**（模拟器上只用触屏验证过）：设置页 → 局域网点歌 → 「添加」打开 SMB 表单后，初始焦点在「取消」；
   方向键进入各输入框、弹输入法、输入、退出的流程需要在真机或用 `adb shell input keyevent` 过一遍。
   电脑端连不上时 `LAN-CATALOG connect failed` 只记一次远程日志——这条去重逻辑很简单，但没有专门造「连不上」的场景复测过。
3. **手机点歌页回归**：扫码打开的手机点歌页，搜索 / 浏览 / 点歌现在都走电脑端曲库（在本地 HTTP 服务的线程里查），
   冷启动首屏、翻页、搜索需要实测；手机页 1 秒一次的状态轮询与曲库查询是否互相抢资源也要看一眼。4. **真机 / 真 NAS**（只能在电视上做）：
   - 真实 NAS、Windows 共享、Samba 的登录与读取（目前签名只对着 impacket 验过；只支持 SMB 2.0.2 / 2.1 / 3.0 / 3.0.2，
     不支持 SMB1 与 3.1.1；服务器要求「加密传输」时会连不上并在设置页提示）；
   - 遥控器在设置页、SMB 表单里的焦点顺序与输入法；720p 盒子上弹窗是否被裁切；
   - IJK 实际播放经 SMB / 电脑端取到的歌曲（播放链路与以前相同，但没有在电视上播过）；
   - 老盒子（Android 4.4 / 5.1，`minSdk 19`）：`NewApi` 为 0 只是静态保证，启动与点歌需要在老系统上跑一遍；
   - 大共享（几万到几十万个文件）的扫描耗时与界面响应。

## 5. 还没开发的功能

| 优先级 | 事项 | 说明 |
|---|---|---|
| 高 | 真实曲库在电视端的浏览体验 | 首页各入口（热门 / 歌名 / 歌星 / 分类 / 常唱…）全部走 `SongCatalog`；翻页缓存（`browsePageCache`）是按 60 秒结果缓存设计的，需要实测翻页与搜索首字母键盘的响应，必要时调缓存条数与超时 |
| 高 | 未连接电脑端时各页面的兜底 | 现在首页会提示「未连接到电脑端曲库」并每 15 秒后台重试；各子页面进入时的空态文案是否统一需要过一遍 |
| 中 | 流式直读 | 现在共享 / 电脑上的歌都是先拉到本机再播（决策 D2）。`SmbStreamProxy` 已支持 Range，电脑端 `/files` 也支持 Range，后续可让 IJK 直接播 `http://…`，不占本机空间 |
| 中 | 共享 / U 盘上按「歌手 + 歌名」命名的歌曲 | 现在只认曲库命名（`编号.ts` / `编号.mp3`）；可按 `songs.name + singers` 模糊匹配后对回曲库条目 |
| 中 | 扫描进度与体验 | 扫描在后台线程里逐层枚举（最多 12 层、40 万个文件），设置页只显示「正在扫描 N 个文件」；大共享可考虑增量扫描 / 记住上次结果 |
| 中 | 服务端点歌队列 | 手机或电脑浏览器直接点歌到电视，电视只负责播放（现在仍是电视本机的已点清单） |
| 低 | SMB 3.1.1、加密传输 | 3.1.1 需要预认证完整性；加密传输在 Samba `smb encrypt = required` 的环境下才需要 |
| 低 | 电脑端服务体验 | 开机自启 / 托盘；Go 版本（接口与目录划分不依赖 Python，可整体替换）；下载队列的优先级与并发 |
| 低 | 文档 | `README.en.md` 还没有同步成局域网模式；顶层 `README.md` 只加了局域网点歌的入口和说明 |

## 6. 接手时必须知道的约定

这些约定在 `AGENTS.md` 第四节也有一份，改动前先看。

1. **曲库只在电脑端**。不要把 `muse.db` 打进 App、也不要让 App 再去同步曲库；`muse.db` 已加入 `.gitignore`（约 1GB，不要 `git add -A` 把它带进去；`ktv-dl/` 也未被忽略）。
2. **主线程不联网**。`SongCatalog` 在主线程上只读缓存；取址、`prepare`、轮询、SMB 连接与扫描都只在后台线程。
3. **只删 App 自己歌曲目录里的文件**（`MainActivity.isManagedSongFile`）。U 盘上的歌是原地播放，任何「清理缓存」都不能碰它。
4. **歌曲地址过闸门**：任何来源的播放地址都要过 `AdVideoFilter.isTrustedSongUrl`，判定不可信时同时删掉已落盘的文件。
5. **SMB 客户端**（`SmbClient` / `SmbCrypto`）是内建的、只读的：所有请求在同一把锁后面串行，一次最多读 63KB；填了账号就一律签名并校验应答；连接断了下一次调用自动重连。改协议必须同时改 `app/src/test/smb/smb_test_server.py` 和 `SmbClientTest`。
6. **本机回环代理**只监听 `127.0.0.1:18790`（被占就顺延），地址里带保存在设置里的随机口令，所以共享歌曲的下载地址跨重启不变、能断点续传。
7. **弹窗**：新弹窗用 `dialog.showForTv { fitDialogToScreen(...) }`，文字行必须 `wrap_content`；
   `TvFocusStyler.install` 会把控件设成「触摸不可获焦」，输入框不能走它（`installTree` 已跳过 `EditText`）。
8. **minSdk 是 19**（不是上游的 21），发布构建以 `NewApi` 为 0 作为闸门；高版本 API 的类不能写在字段初始化器里。
9. **Kotlin 块注释会嵌套**，注释里不要出现 `/*`。
10. **发布是手动操作**：没有明确指令时不建 Release、不打 tag、不传附件；推送前看 `AGENTS.md` 第一节。
11. **版本号**：当前 `1.6.4` / `versionCode 47`，还没有对外交付过。继续改动按 `AGENTS.md` 的规则先递增版本号，不要在同一个版本号下反复改动交付。
12. **签名**：`app/build.gradle` 读的是仓库上一级目录的 `ktv_keystore.jks`。开发机上这份是本地生成的**测试密钥**
    （不是正式密钥），用它签的包不能覆盖安装正式签名的版本；正式发布必须换回正式密钥。
13. **尽早提交**。2026-12-05 15:23–17:41 之间，本分支当时未提交的新文件（`SongCatalog.kt`、`SmbClient.kt` 等共 19 个）
    被本会话之外的操作从工作区删掉了，后来是靠会话工具调用记录逐条重放才恢复的。
    新文件写完就 `git add`，一个阶段做完就本地提交，不要长时间只留在工作区。
14. **敏感信息**：令牌只放在 `.git/config` 的远端 URL 里；远程日志域名不写进任何文档；歌曲源的 AppKey 等只留在代码里，不要抄进文档或回复。

## 7. 工作区里两处不是本功能留下的状态

- `tools/download_song.py`、`tools/emulator_lan_proxy.py`、`tools/test_song_url.py` 在索引里是「已暂存删除」，`.gitignore` 里加了 `tools/`。
  这两处是 2026-12-05 17:38 前后的外部改动，没有随 `96c3b43` 提交，由仓库所有者决定是否保留。
- `ktv-dl/` 是未跟踪目录，同样没有动。
