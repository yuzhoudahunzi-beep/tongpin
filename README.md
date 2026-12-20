<p align="center">
  <img src="docs/images/banner.svg" alt="同频听 · 一起听" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white" alt="platform">
  <img src="https://img.shields.io/badge/python-3.10%2B-3776A8?logo=python&logoColor=white" alt="python">
  <img src="https://img.shields.io/badge/version-v2.0.0-E4572E" alt="version">
  <img src="https://img.shields.io/badge/license-MIT-2E8B57" alt="license">
  <img src="https://img.shields.io/badge/SMTC-%E4%B8%8D%E9%9C%80%E8%A6%81-17150F" alt="no smtc">
</p>

<p align="center"><b>和朋友 0 延迟「一起听」——谁点歌，全房间的汽水音乐一起切到那首、一起从头播。</b></p>

<p align="center">OOPZ 的共享音频是把声音转成流传给别人，所以总有延迟；<br>同频听不传音频流，只在每个人自己的电脑上放歌，然后把「播到第几秒」对齐。</p>

<p align="center">
  <a href="../../releases/latest"><img src="https://img.shields.io/badge/%E2%AC%87%EF%B8%8F%20%E4%B8%8B%E8%BD%BD%E5%AE%89%E8%A3%85%E5%8C%85-v2.0.0-E4572E?style=for-the-badge&labelColor=17150F" alt="下载安装包"></a>
  <a href="../../blob/main/docs/USER_GUIDE.md"><img src="https://img.shields.io/badge/%E7%94%A8%E6%88%B7%E6%89%8B%E5%86%8C-USER__GUIDE-17150F?style=for-the-badge" alt="用户手册"></a>
  <a href="../../blob/main/docs/ARCHITECTURE.md"><img src="https://img.shields.io/badge/%E6%8A%80%E6%9C%AF%E6%9E%B6%E6%9E%84-ARCHITECTURE-17150F?style=for-the-badge" alt="技术架构"></a>
</p>

---

## 📸 界面

<p align="center">
  <img src="docs/images/ui-room.png" alt="同频听 · 一起听 界面" width="720">
</p>
<p align="center"><sub>房间码 K8PBH · 正在一起听《花开花落》· 进度差 +0.12s 已对齐</sub></p>

<details>
<summary>未加入房间时的界面（创建 / 加入房间）</summary>
<p align="center"><img src="docs/images/ui-join.png" alt="未加入房间" width="720"></p>
</details>

---

## ✨ 它是什么

**同频听（TongPin）** 是一个 Windows 桌面小软件，用来和朋友在一个房间里「一起听歌」：

| | |
|---|---|
| 🎵 **真正的「一起听」** | 房间里**任何人**粘贴一首汽水音乐的分享链接点歌 → **所有**人的汽水音乐自动切到这首歌，从头开始播 |
| ⚡ **0 延迟** | 不传音频流。每个人都是本机放歌，只对齐「当前播到第几秒」，不存在「你听的我两秒后才听到」 |
| ⏯️ **全员暂停 / 继续** | 点一下「暂停全员」，所有人的汽水音乐一起停，再点继续一起走 |
| 🧭 **自动对齐** | 慢的一方不用做任何事：先出声的人等一等后出声的人；超前的一方自动「微暂停」一下追平 |
| 🪟 **不用 SMTC** | 系统媒体会话（SMTC）坏了也能用：直接读汽水音乐播放窗口里的 `00:29 / 04:05`（Windows UI Automation） |
| 🏠 **内置同步服务器** | 同一个 Wi‑Fi 下，房主的软件自动开好同步服务器（`ws://你的IP:8790/ws`），朋友填上就能用 |
| 📦 **安装包一键装** | 自带 PyInstaller 单文件 exe + Inno Setup 安装包，安装后自动创建桌面快捷方式、常驻托盘 |
| 🔗 **追踪不弹窗** | 点歌后即使汽水音乐在后台/最小化也能把它切过去（luna:// deep link） |

> 目前音源平台：**汽水音乐（Windows 版）**。架构里的同步层与平台无关，其它平台可沿用同一套方案扩展。

---

## 🚀 快速开始

### 方式 A：下载安装包（推荐）

1. 到本仓库的 [**Releases**](../../releases/latest) 页面下载 `TongPin_Setup_v2.0.exe`（就是 `同频听_安装包_v2.0.exe`，Release 资产名用英文避免乱码）
2. 双击安装 → 桌面上会出现「同频听」快捷方式（默认装在 `%LOCALAPPDATA%\Programs\同频听`，不需要管理员权限）
3. 打开它，会自动弹出界面 `http://127.0.0.1:8765` 并在托盘常驻

> 前提：电脑上装了 **汽水音乐（Windows 版）** 并已登录、能正常出声。

### 方式 B：直接跑源码（开发 / 调试）

```powershell
git clone https://github.com/yuzhoudahunzi-beep/tongpin.git
cd tongpin\app\client
pip install -r requirements.txt
python tongpin.py            # 打开界面 http://127.0.0.1:8765
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--port 8765` | 本地网页界面端口 |
| `--sync-port 8790` | 内置同步服务器端口（房主用） |
| `--no-local-server` | 不启动内置同步服务器 |
| `--server ws://IP:8790/ws` | 指定要连接的同步服务器（跨网 / 别人当房主时） |
| `--room XXXXX --name 阿蓝` | 启动后直接进房间 |
| `--no-browser` / `--no-tray` | 不自动开浏览器 / 不显示托盘 |

---

## 🎧 怎么用（4 步）

1. **开房间**：填昵称 → 点「创建房间」，把 **5 位房间码** 发给朋友（点「复制邀请」会自动带上服务器地址）
2. **朋友进来**：朋友打开同频听 → 填同一个昵称和房间码 → 「加入房间」
   - 同一个 Wi‑Fi：服务器地址不用填（房主界面里显示了 `ws://192.168.x.x:8790/ws`，发给朋友填上即可；首次防火墙弹窗点「允许」）
3. **点歌**：在汽水音乐里找到想听的歌 → 歌曲右侧「⋯」→ **分享** → **复制链接** → 粘贴到同频听输入框 → 点 **「点歌 · 全员切歌」**
   → 所有人的汽水音乐自动切到这首歌，一起从第 0 秒出声
4. **对齐 / 暂停**：「暂停全员」一起停；界面上的 `+0.12s 已对齐` 就是两边的实时进度差。自动对齐默认开着，谁快了就自己微暂停等一下

📖 更详细的图文说明：[docs/USER_GUIDE.md](docs/USER_GUIDE.md)

---

## 🧠 原理一图看懂

```mermaid
flowchart LR
  U["任何一个人<br/>粘贴汽水分享链接 → 点歌"] --> S["同步服务器（房间 K8PBH）<br/>now = { 歌曲, epoch_ms }"]
  S -- "WebSocket 广播 now" --> A["阿蓝的客户端"]
  S -- "WebSocket 广播 now" --> B["小鹿的客户端"]
  A --> A2["luna:// deep link<br/>→ 阿蓝的汽水音乐切歌"]
  B --> B2["luna:// deep link<br/>→ 小鹿的汽水音乐切歌"]
  A2 -- "峰值检测：出声了吗？<br/>started(at)" --> S
  B2 -- "峰值检测：出声了吗？<br/>started(at)" --> S
  S -- "epoch_ms = 最后出声那位的时间<br/>进度所有人一样" --> A
  S -- "epoch_ms = 最后出声那位的时间" --> B
```

**时间线模型**——房间当前进度 = `now_ms - epoch_ms`（暂停时 = `paused_pos_ms`）：

```text
t0        pick 发出 → 服务器设 epoch = t0 → 广播 now
t0+1.4s   阿蓝的汽水出声 → 上报 started(at = t0+1.4s) → 服务器 epoch 推到 t0+1.4s
t0+1.9s   小鹿的汽水出声 → 上报 started(at = t0+1.9s) → 服务器 epoch 推到 t0+1.9s
→ 此刻房间进度 = now - epoch；阿蓝超前 0.5s → 自动「点暂停 → 等 0.5s → 点继续」微调追平
→ 落后的一方不会被打断，等下一次点歌（或手动拖一下）就会自然对齐
```

> 详细协议、汽水适配的每个坑与解法（为什么不能用 SMTC、为什么暂停时音频会话还是 ACTIVE、为什么 deeplink 打开的是「歌曲详情页」……）都写在 👉 [**docs/ARCHITECTURE.md**](docs/ARCHITECTURE.md)

---

## 📁 仓库结构

```text
tongpin/
├── app/
│   ├── client/                 # Python 客户端（Windows）
│   │   ├── tongpin.py          # 主程序：本地网页服务 + 房间客户端 + 跟随/对齐逻辑 + 托盘
│   │   ├── soda.py             # 汽水音乐适配：分享链接解析 / luna:// 切歌 / UIA 读进度 / 峰值判在播 / 点击暂停
│   │   ├── sync_server.py      # 同步服务器（aiohttp WebSocket 房间，也可独立部署）
│   │   ├── winmedia.py         # 窗口识别兜底（进程名、窗口标题、音频会话）
│   │   ├── smtc.py             # SMTC 识别（可选，本机不好用就走窗口识别）
│   │   ├── media.py            # 平台识别调度（网易云 / QQ / 酷狗 / 汽水）
│   │   ├── mockmedia.py        # 假媒体，用于离线测试对齐逻辑
│   │   └── requirements.txt
│   ├── web/                    # 本地界面（纯 HTML + CSS + 原生 JS）
│   │   ├── index.html
│   │   ├── style.css
│   │   └── app.js
│   ├── icon.ico / icon.png
├── packaging/
│   ├── 同频听.spec              # PyInstaller 单文件打包配置
│   ├── tongpin.iss             # Inno Setup 安装包脚本（桌面快捷方式 / 卸载）
│   └── 使用说明.txt
├── docs/
│   ├── ARCHITECTURE.md         # 技术原理 & 同步协议 & 踩坑记录
│   ├── USER_GUIDE.md           # 使用说明（图文）
│   └── images/                 # banner、界面截图
├── LICENSE
└── README.md
```

---

## 🔨 自己打包 exe

```powershell
cd app\client
pip install -r requirements.txt
pip install pyinstaller

# 1) 单文件 exe（需要把 packaging\同频听.spec 放到项目根目录，路径按实际调整）
pyinstaller --noconfirm --clean 同频听.spec

# 2) 安装包（需要 Inno Setup 6+）
iscc packaging\tongpin.iss
```

打包产物：`dist\同频听.exe`（约 20 MB）与 `out\同频听_安装包_v2.0.exe`（约 22 MB）。

---

## ⚠️ 已知限制（实话实说）

- **只支持汽水音乐（Windows）**：切歌依赖汽水注册的 `luna://` 协议，读取进度依赖读它的窗口文字。
- **汽水请保持窗口开着**（可以最小化，别退到托盘之外）：窗口隐藏时 Chromium 会关掉无障碍树，读不到时间，此时进度用自建时钟推算，切歌后自动校准回来。
- **同频听不能拖汽水的进度条**：汽水没有可编程的进度条。落后太多只能按界面提示手动拖，或者等下一首点歌自动对齐；正常「一起听」场景由「先出声的等后出声的 + 超前微暂停」兜底。
- **少数会员专享歌曲可能切不过去**：界面会提示「没能切到《…》」，换一首即可。
- **连续点歌约二十次后汽水可能不再响应 deeplink**：把汽水音乐关掉重开一次即可恢复。
- **放完一首之后的自动接歌不同步**：歌曲播完后汽水会按各自推荐自动放下一首；目前只有「点歌」才会全员同步（自动接歌同步是后续计划）。
- **跨网络**需要公网同步服务器（或组网工具把 8790 端口互通），内置服务器只适合同一 Wi‑Fi。

---

## ✅ 已验证

- 真实汽水分享短链解析（歌名 / 歌手 / 时长）✓
- `luna://` deep link 切歌：点歌后约 1.4–1.8 秒新歌出声，峰值检测上报 ✓
- 稳态偏差 0.1–0.4 秒（受汽水界面秒级显示限制），自动对齐收敛 ✓
- 全员暂停 / 继续（PostMessage 点击汽水播放按钮）✓
- 安装包静默安装 → 桌面快捷方式 → 卸载全程通过 ✓

---

## 📄 License

[MIT](LICENSE) © 2026 yuzhoudahunzi-beep

<p align="center"><sub>TongPin · 同频听 —— 不传音频流，只对齐时间线。和 OOPZ 那种「你听的我两秒后才听到」说再见。</sub></p>