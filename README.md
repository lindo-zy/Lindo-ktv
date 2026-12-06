<p align="center">
  <img src="app/src/main/res/drawable-nodpi/ktv_logo.png" width="132" alt="灵动 KTV Logo">
</p>

<h1 align="center">灵动 KTV · Lindo KTV</h1>

<p align="center"><b>电视大屏当舞台，手机扫码当点歌台 —— 开机即唱的开源 KTV</b></p>

<p align="center">
  <a href="https://github.com/lindo-zy/Lindo-ktv/releases"><img src="https://img.shields.io/github/v/tag/lindo-zy/Lindo-ktv?label=release&amp;style=flat-square&amp;color=2f81f7&amp;sort=semver" alt="release"></a>
  <img src="https://img.shields.io/badge/platform-Android%20TV%20%7C%20Mobile-3DDC84?style=flat-square&amp;logo=android&amp;logoColor=white" alt="platform">
  <img src="https://img.shields.io/badge/Android-4.4%2B%20(API%2019)-3DDC84?style=flat-square" alt="minSdk">
  <img src="https://img.shields.io/badge/Kotlin-1.9.22-7F52FF?style=flat-square&amp;logo=kotlin&amp;logoColor=white" alt="kotlin">
  <img src="https://img.shields.io/badge/Gradle-8.13-02303A?style=flat-square&amp;logo=gradle&amp;logoColor=white" alt="gradle">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-学习交流%20%2F%20禁止商用-orange?style=flat-square" alt="license"></a>
</p>

<p align="center">
  <a href="https://github.com/lindo-zy/Lindo-ktv/stargazers"><img src="https://img.shields.io/github/stars/lindo-zy/Lindo-ktv?style=flat-square&amp;logo=github&amp;label=stars" alt="stars"></a>
  <a href="https://github.com/lindo-zy/Lindo-ktv/forks"><img src="https://img.shields.io/github/forks/lindo-zy/Lindo-ktv?style=flat-square&amp;logo=github&amp;label=forks" alt="forks"></a>
  <a href="https://github.com/lindo-zy/Lindo-ktv/issues"><img src="https://img.shields.io/github/issues/lindo-zy/Lindo-ktv?style=flat-square&amp;color=e05d44" alt="issues"></a>
  <img src="https://img.shields.io/github/last-commit/lindo-zy/Lindo-ktv?style=flat-square&amp;color=6f42c1" alt="last commit">
  <a href="https://gitee.com/weishilong/maidong-ktv"><img src="https://img.shields.io/badge/legacy-weishilong%2Fmaidong--ktv-C71D23?style=flat-square&amp;logo=gitee&amp;logoColor=white" alt="麦动 KTV 历史仓库"></a>
</p>

<p align="center"><i>遥控器点歌 · 手机扫码 · 原伴唱切换 · 边下边唱 · 开源无广告</i></p>

---

## 🎤 这是什么

**灵动 KTV** 是一套跑在 Android TV / 电视盒子 / 横屏一体机上的**本地 KTV 点歌应用**：电视负责出画面与声音，手机扫一下屏幕上的二维码就变成点歌台 —— 不用机顶盒、不用点歌机、不用另买曲库硬盘。

- **电视端**：遥控器方向键 + 确认键走完全程，点歌 → 排队 → 下载 → 播放 → 切歌，全程不碰鼠标。
- **手机端**：同一局域网内打开内置网页，搜歌、点歌、置顶、切原伴唱、调均衡器，比遥控器打字快十倍。
- **曲库**（`feature/lan-song-server` 分支，v1.6.4 起）：**局域网点歌** —— 约 71 万首的曲库只放在电脑上的 `lan-server` 里，电视端是纯壳，通过网络查曲库；歌曲文件按「U 盘 → 局域网共享（SMB）→ 电脑端」的顺序获取，电脑上也没有时由电脑去歌曲源下载。`master` 分支仍是官方 Muse 曲库同步 + 本地 SQLite。
- **播放**：IJK 内核优先硬解，边下边唱不卡顿，片头、原伴唱、音轨切换按 KTV 习惯做全。

一句话：**把「KTV 包厢」搬回客厅，只花一台电视的钱。**

> **仓库说明**：灵动 KTV 当前仓库为 [github.com/lindo-zy/Lindo-ktv](https://github.com/lindo-zy/Lindo-ktv)。
> **历史仓库致敬**：[gitee.com/weishilong/maidong-ktv](https://gitee.com/weishilong/maidong-ktv) 保留了项目发展过程中的麦动 KTV 仓库与版本记录。
> **内容框架来源**：[gitee.com/yangyachao-X/maidong-ktv](https://gitee.com/yangyachao-X/maidong-ktv) —— 本项目在其界面与功能框架基础上，用 **DSH（DeepSeek Harness）** 重写了内核与数据源（曲库同步、歌曲源接入、设备认证、风控应对、远程日志、广告拦截）。

## ✨ 为什么值得一试

| | |
|---|---|
| 🖥 **双端联动** | 电视出画面，手机点歌；已点 / 已唱 / 正在唱实时同步，多人抢麦不打架 |
| 🎮 **遥控器优先** | 焦点环、方向键导航、长按快捷操作全链路适配，老人小孩都会用 |
| ⏱ **边下边唱** | 已下载直接入队；未下载的后台下载，完成后自动接上队列，不打断当前这首歌 |
| 🎚 **原唱 / 伴唱** | 一键切音轨，切换时保留播放进度与暂停状态，不用从头再来 |
| 🌐 **局域网点歌** | 电脑上跑 `lan-server` 管曲库和下载，电视只做壳；歌曲还可以直接来自 U 盘或 NAS 共享 |
| 🧩 **一份 APK 通吃** | 同时打包 `armeabi-v7a` 与 `arm64-v8a`，老盒子新电视都能装 |

## 🕹 功能总览

### 点歌与检索
- 首页聚合**热门排行、新歌、歌名、歌星、常唱、收藏、分类、本地歌曲**入口。
- 全网检索 + 本地过滤，支持语种筛选、分页浏览、首字母键盘快搜。
- 歌星页按头像标签分类，进歌手主页直接看 TA 的全部曲目。
- 支持**批量点歌、置顶、收藏 / 取消收藏**，已点列表可调整顺序。

### 播放与演唱
- IJK 播放器负责本地与下载歌曲，小窗与全屏无缝切换，翻页点歌不断流。
- 播放 / 暂停 / 切歌 / 重唱 / 进度拖动，全部遥控器可达。
- **原唱 ↔ 伴唱**实时切换，音轨状态跟随暂停恢复。
- 片头信息、播放提示、暂停常驻提示按大屏观看距离重新排版。
- 内置均衡器，以及画面比例、自动全屏、音画同步等偏好设置。

### 手机点歌（局域网）
- 电视端启动本地 HTTP 服务并生成二维码，手机扫码即用，**无需安装 App**。
- 手机端可搜歌、点歌、切歌、切原伴唱、调均衡器、查看已点队列。
- 与服务端同源，操作结果与电视端界面**实时互相同步**。

### 局域网点歌（电脑端服务）

- 电脑上运行 `lan-server`（Python 标准库，无需安装依赖），把曲库数据库 `muse.db` 放在仓库根目录（或用 `--db` 指定）。Windows 可双击 `lan-server/start.bat`。
- 电视端：设置 → 局域网点歌 →「搜索电脑上的服务」；路由器不转发广播时选「服务地址」手填 `IP:端口`。
- 歌曲文件有三种来源，电视自动按顺序选择：**U 盘**（按曲库命名 `编号.ts` / `编号.mp3`，原地播放不复制）→ **局域网共享**（NAS / 电脑共享，电视内置 SMB 客户端直连，在「共享歌曲 (SMB)」里填地址和账号）→ **电脑端服务**（缺歌时由电脑去歌曲源下载、解密、校验，电视再拉取播放）。
- 设计、接口与剩余工作见 [`docs/lan-mode.md`](docs/lan-mode.md) 与 [`docs/lan-mode-handoff.md`](docs/lan-mode-handoff.md)。

### 曲库、更新与运维
- **曲库**：`feature/lan-song-server` 分支起曲库只在电脑端（见上一节）；`master` 分支为官方 Muse 同步（RSA 登录 + 增量文件校验）。两个分支都不把数据库文件放进代码仓库。
- **应用更新**：以 Release 标签作为版本号，发现更高版本时提示下载安装。
- **接口热更新**：歌曲接口逻辑独立在 `assets/mobile/ktv_api.js`，可不重新打包下发兼容版本。
- **远程日志**：异常可上报，便于定位线上设备问题（设置中可关闭）。

## 🧱 架构一览

```
┌──────────────────────── 电视端 (Android TV，局域网点歌分支) ──────────────────────┐
│  MainActivity ── 焦点 / 导航 / 播放编排                                          │
│      ├── SongLibrary · SongCatalog ── 曲库查询（HTTP → 电脑端，带缓存）           │
│      ├── SongSources ── U 盘索引 · SMB 共享索引 · 本机回环代理                    │
│      ├── SongOkDownloadManager ── 下载队列 · 断点续传 · 边下边唱                  │
│      ├── KtvVideoView (IJK) ── 解码 / 渲染 / 音轨切换                            │
│      └── LocalRemoteServer ── 局域网 HTTP 服务 + 二维码                          │
└──────────┬───────────────────────────────┬───────────────────┬──────────────────┘
           │ 曲库查询 / 取歌（HTTP）         │ 局域网扫码         │ SMB（电视直连）
   ┌───────▼─────────┐                ┌─────▼────────┐    ┌─────▼─────────┐
   │ lan-server（电脑）│                │ 手机浏览器    │    │ NAS / 电脑共享  │
   │  muse.db + 歌曲  │                │ (点歌台 / 遥控)│    └───────────────┘
   └───────┬─────────┘                └──────────────┘
           │ 缺歌时取播放地址并下载
   ┌───────▼─────────┐
   │ 歌曲源 / CDN     │──→ .ts 视频流 ──→ 电脑端解密、校验 ──→ 电视拉取 ──→ 播放
   └─────────────────┘
```

## 📥 下载与安装

**方式一：装现成 APK**

到 [Releases](https://github.com/lindo-zy/Lindo-ktv/releases) 下载最新 `.apk`，U 盘拷到电视安装，或用 adb；历史版本可在 [Gitee Releases](https://gitee.com/weishilong/maidong-ktv/releases) 查阅：

```bash
adb connect 192.168.1.x:5555            # 电视需先开启「网络调试」
adb install -r Lindo-ktv-release.apk
```

**方式二：自己编译源码** —— 见下一节。

> 局域网点歌分支：先在电脑上启动 `lan-server`，电视开机后自动连接并查询曲库（电脑没开机时已下载的歌曲和 U 盘歌曲不受影响，之后每 15 秒后台重试）。
> `master` 分支：首次启动需联网完成曲库初始化（视网络数十秒到数分钟）；之后断网也能浏览已同步的歌单。

## 🔧 从源码编译

### 环境要求

| 项目 | 要求 |
|---|---|
| JDK | OpenJDK **17** |
| Android SDK | `compileSdk 35` · `minSdk 19`（`master` 为 21）· `targetSdk 25` |
| Gradle | 使用仓库自带 wrapper（**8.13**），无需单独安装 |
| 系统 | Linux / macOS / Windows 命令行均可 |

> `gradle.properties` 不入库，新克隆后需要自己建一份，至少包含 `android.useAndroidX=true`、`android.suppressUnsupportedCompileSdk=35`
> 和 `org.gradle.jvmargs=-Xmx4g -Dfile.encoding=UTF-8`。

```bash
export ANDROID_HOME=/path/to/android-sdk
export ANDROID_SDK_ROOT=$ANDROID_HOME
yes | sdkmanager --licenses > /dev/null
sdkmanager "platforms;android-35" "build-tools;35.0.0" "platform-tools"
```

### 配置签名

`app/build.gradle` 默认读取**仓库上一级目录**的密钥文件：

```groovy
storeFile file("../../ktv_keystore.jks")
storePassword "123456"
keyAlias "ktv"
keyPassword "123456"
```

没有密钥就自己生成一份，或临时把 `signingConfigs.release` 换成 `signingConfigs.debug`：

```bash
keytool -genkeypair -v -keystore ../ktv_keystore.jks \
  -alias ktv -keyalg RSA -keysize 2048 -validity 10000 \
  -storepass 123456 -keypass 123456 \
  -dname "CN=Lindo KTV, OU=Dev, O=Lindo, L=Beijing, ST=Beijing, C=CN"
```

### 编译与安装

```bash
export JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64   # 按本机实际路径调整
./gradlew assembleRelease
adb install -r app/build/outputs/apk/release/app-release.apk
```

产物为已签名 release APK，内含 `armeabi-v7a` 与 `arm64-v8a` 双 ABI。

## 📁 目录结构

```
Lindo-ktv/
├── app/
│   ├── src/main/java/com/local/ktv/
│   │   ├── MainActivity.kt            # 主界面 / 播放 / 下载编排
│   │   ├── SongCatalog.kt             # 曲库查询（转成对电脑端服务的只读 SQL 请求）
│   │   ├── LanServerClient.kt         # 电脑端服务 HTTP 客户端
│   │   ├── LanServerDiscovery.kt      # 在局域网里搜索电脑端服务
│   │   ├── LanSongFetcher.kt          # 让电脑端准备歌曲，就绪后交给下载器
│   │   ├── SmbClient.kt / SmbCrypto.kt  # 内建只读 SMB 2/3 客户端
│   │   ├── SmbSongSource.kt           # U 盘索引 / 共享扫描索引 / 本机回环代理
│   │   ├── SongOkDownloadManager.kt   # 下载队列 · 断点续传
│   │   ├── LocalRemoteServer.kt       # 手机点歌 HTTP 服务
│   │   ├── KtvJsBridge.kt             # JS 桥（HTTP / RSA / 热更新）
│   │   └── player/                    # IJK 播放器封装 · 音轨切换
│   ├── src/main/assets/mobile/        # 手机点歌页（HTML / CSS / JS）
│   ├── src/main/jniLibs/              # IJK 双 ABI so
│   └── src/main/res/                  # 资源 / 证书
├── lan-server/                        # 电脑端服务（Python 标准库）：曲库查询 / 歌曲下载解密 / 文件服务 / 发现
├── docs/                              # 设计图（lan-mode.md）与交接说明（lan-mode-handoff.md）
└── build.gradle / settings.gradle / gradlew
```

## ❓ 常见问题

| 现象 | 处理 |
|---|---|
| 电视提示「未连接到电脑端曲库」 | 电脑上先启动 `lan-server`（首次运行允许防火墙「专用网络」）；电视端设置 → 局域网点歌 →「搜索电脑上的服务」，搜不到就选「服务地址」手填 `IP:8787` |
| 「共享歌曲 (SMB)」连接失败 | 设置页会写明原因（用户名或密码不对、服务器上没有这个共享、连不上）；只支持 SMB 2.0.2 / 2.1 / 3.0 / 3.0.2，不支持 SMB1 与 3.1.1，服务器要求加密传输时也连不上；歌曲要按曲库命名（`编号.ts` / `编号.mp3`）才会被认出来 |
| `master` 分支曲库初始化失败 | 确认电视能访问 `mconn.cherryonline.cn`；设置页提供「重置数据库」 |
| 点歌提示 403 / 拿不到播放地址 | 多为歌曲源对陌生出口 IP 的试用窗口到期，重启光猫更换公网 IP 后恢复 |
| 热更新脚本不生效 | 远端 `ktv_api.js` 必须保留 `KTV_BRIDGE_API: 8` 标记，否则内置版本优先 |
| 安装报 `NO_MATCHING_ABIS` | 用的是裁剪过 ABI 的包；本项目已同时打包 v7a 与 arm64 |
| 想改签名 / 精简 ABI | 编辑 `app/build.gradle` 的 `signingConfigs` 与 `ndk.abiFilters` 后重编 |

## 📜 许可与声明

本项目**完全免费、公开源码**，仅供个人学习与技术交流。完整条款见 [LICENSE](./LICENSE)，要点：

- **禁止任何形式的营利性使用**：不得打包售卖、硬件预装、收费技术支持，或以本软件承接商业 KTV 运营。
- **二次分发须保留本协议与原作者信息**，衍生版本同样必须免费、开源、禁止商用。
- **如果您是付费买到的本软件，说明您被骗了**，请立即向平台举报并申请退款。
- 本项目基于上游「[麦动 KTV](https://gitee.com/yangyachao-X/maidong-ktv)」的界面与功能框架改造，内核与数据源部分重写；上游框架版权归原作者所有，历史仓库 [weishilong/maidong-ktv](https://gitee.com/weishilong/maidong-ktv) 一并保留致敬。
- 歌曲、MV 及曲库内容版权归各版权方所有，请遵守所在地区法律法规。

## 🙏 致谢

- 上游框架作者 [yangyachao-X](https://gitee.com/yangyachao-X) 提供的界面与交互基础（[麦动 KTV](https://gitee.com/yangyachao-X/maidong-ktv)）
- [weishilong/maidong-ktv](https://gitee.com/weishilong/maidong-ktv) 承载了本项目的麦动 KTV 阶段历史，在此保留致敬
- [IJKPlayer](https://github.com/bilibili/ijkplayer) 提供的播放内核
- 所有提交 Issue、反馈机型兼容问题的使用者

<p align="center"><sub>如果这个项目帮你在客厅唱上了歌，欢迎点个 ⭐ Star</sub></p>
