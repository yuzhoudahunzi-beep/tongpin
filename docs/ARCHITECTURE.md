# 🧠 同频听 · 技术架构与同步协议

> 这份文档写给想改代码、想照着做「别的平台一起听」的人。如果你想看怎么用，去 [USER_GUIDE.md](USER_GUIDE.md)。

## 1. 为什么能「0 延迟」

OOPZ / 各种语音软件的「共享音频」本质是**采集声卡 → 编码成流 → 传给对方 → 再解码播放**：多了一次编码、网络传输和缓冲，所以两边听到的永远差那么几百毫秒到几秒，而且你点暂停，对方可能已经多听了三秒。

同频听的思路完全不同：

- **不传任何音频**。每个人都是本机汽水音乐在放歌，音质是原生的。
- **只同步一条时间线**：`当前是哪首歌` + `这首歌第 0 秒对应的服务器时间`。两边各自用 `当前时间 - epoch` 就能算出「现在应该播到第几秒」，所以理论上误差只取决于两家电脑的系统时钟（毫秒级）。
- 网页端算出来的进度是**参考线**，真实出声位置靠各端上报自己汽水真正出声的时刻来校准，最后锁定到**最晚出声的那一位**——先出声的人等一下后出声的人。

## 2. 房间与时间线模型

服务器里每个房间的状态只有：

```jsonc
{
  "now": {
    "track_id": "7409…",          // 汽水音乐 track_id
    "title": "花开花落",
    "artist": "邓涵屿",
    "duration_ms": 245000,
    "by": "c-3f2a",               // 点歌人 cid
    "by_name": "阿蓝",
    "epoch_ms": 1766200000000,    // 这首歌「第 0 秒」对应的服务器时间（毫秒）
    "paused": false,
    "paused_pos_ms": 0,
    "pick_ms": 1766200000000      // 点歌时刻
  }
}
```

当前进度公式：

```text
paused == true  → pos = paused_pos_ms
paused == false → pos = (now_ms() - epoch_ms)    // 超过 duration_ms 视为放完
```

各端网页上显示的「我 vs 你相差多少」就是 `pos(我) - pos(你)`。

### 状态迁移

| 事件 | 服务器动作 |
|---|---|
| `pick` | 新建 `now`：`epoch_ms = pick_ms = 当前服务器时间`，`paused=false`，广播 `now` |
| `pause` | 把当前 `now_ms - epoch_ms` 记进 `paused_pos_ms`，置 `paused=true`，广播 `now` |
| `resume` | `epoch_ms = now_ms - paused_pos_ms`，`paused=false`，广播 `now` |
| `started{at}` | 仅当 `epoch_ms < at ≤ epoch_ms + 20000` 时把 `epoch_ms` 推到 `at`（后出声者把时间线往后推），广播 `now` |

> `started` 的 ±20 秒窗口用来防止「上一首歌迟到的上报」或时钟错乱把时间线带歪。

## 3. WebSocket 协议（`sync_server.py`）

- 地址：`ws://<host>:8790/ws`；消息全部是 UTF-8 JSON，字段 `t` 为类型。
- 服务端只依赖 `aiohttp`，`python sync_server.py --port 8790` 即可单独跑在公网服务器上；桌面客户端里也内置了同一个 `build_app()`。
- 其他端点：`GET /`（一小段说明页）、`GET /health`（健康检查）。

### 客户端 → 服务器

| `t` | 载荷 | 说明 |
|---|---|---|
| `hello` | `{room, cid, name}` | 加入房间（房间不存在则新建）。房间码 4–12 位字母数字 |
| `pick` | `{track:{track_id,title,artist,duration_ms}}` | 点歌，全员切歌 |
| `pause` | — | 全员暂停 |
| `resume` | — | 全员继续 |
| `started` | `{at}` | 「我这边汽水真正出声了，第 0 秒 = 服务器时间 at」 |
| `my_state` | `{state}` | 上报自己的播放快照（曲目、进度、平台、是否对齐），服务器转发给其他人显示 |
| `ping` | `{id, c}` | 心跳 / 时钟校准 |

### 服务器 → 客户端

| `t` | 载荷 | 说明 |
|---|---|---|
| `welcome` | `{cid, room, now, s}` | 加入成功：房间成员列表 + 当前 `now` + 服务器时间 |
| `room` | `{t, code, members:[{cid,name,state,state_at}], …}` | 成员进出 / 状态变化时广播 |
| `now` | `{now}` | 时间线变化（点歌 / 暂停 / 继续 / 对齐）时广播 |
| `my_state` | `{cid, state, at}` | 转发别人的状态（`skip=cid` 不回发本人） |
| `pong` | `{id, c, s}` | 回应 `ping`，`c` 原样带回，用于估算时钟偏移与往返时延 |
| `error` | `{msg}` | 例如房间码不合法 |

## 4. 一次点歌的完整时序

```mermaid
sequenceDiagram
  participant A as 阿蓝（点歌）
  participant S as 同步服务器 room=K8PBH
  participant B as 小鹿（另一端）
  participant Q as 各自本机汽水音乐

  A->>S: pick {track: 花开花落}
  Note over S: now.epoch_ms = T0
  S-->>A: now
  S-->>B: now
  par 两端同时执行
    A->>Q: os.startfile("luna://luna.com/playing?track_id=…&media_type=track")
    B->>Q: os.startfile("luna://luna.com/playing?track_id=…&media_type=track")
  end
  Q-->>Q: 打开歌曲详情页 → 2.4s 后发 ESC 退回主界面 → 开始播放
  Note over A,B: SodaReader 轮询 pycaw 音频峰值：静音 → 出声 ⇒ 判定「开始播了」
  Q-->>A: 出声（T0 + 1.4s）
  A->>Q: started{at: T0+1.4s} → S: epoch_ms = T0+1.4s
  Q-->>B: 出声（T0 + 1.9s）
  B->>Q: started{at: T0+1.9s} → S: epoch_ms = T0+1.9s
  Note over A: 阿蓝此刻超前 ≈0.5s → 自动「点暂停 → 等 0.5s → 点继续」微调追平
  Note over A,B: 之后两边都按 pos = now - epoch_ms 走，误差锁定在 0.1–0.4s
```

### 4.1 为什么「第 0 秒」要等真正出声才上报

`os.startfile` 只是把 deeplink 丢给汽水，汽水还要：拉起窗口、打开歌曲详情页、退出详情页、缓冲、真正出声。这几步耗时跟机器状态有关（实测 1.4–1.8 秒不等），**不能拿点歌时间当第 0 秒**。所以每个客户端自己盯着音频峰值：

- 点歌后进入「跟随」状态：`follow_track`
- 峰值 `> 0.0004`（之前是静音）→ 认为出声了 → 上报 `started(at = 检测到出声的服务器时间)`
- 8 秒还没切过去 → 补发一次 deeplink；再失败 → 提示「没能切到《…》」

### 4.2 自动对齐（微暂停）

服务器的时间线永远对齐到**最晚出声**的人。其余人如果超前，就由各客户端自己「等一下」：

1. 实时用本机读数（`soda.local_pos_now`）和服务器参考 `now_ms - epoch_ms` 算差值 `drift`；
2. `drift` 超过阈值（约 0.3s）且本机在播时，对汽水窗口底部播放按钮 `PostMessage` 点击一次暂停 → `sleep(drift - 130ms)` → 再点一次继续；
3. 汽水没有可拖动的进度条接口，所以「落后」的客户端**不会**被打断——它只是等下一次点歌自然从头对齐，或者按界面提示手动拖一下进度条（`/api/align`）。

暂停 / 继续同理：对汽水播放按钮 `PostMessage` 鼠标点击（媒体键、APPCOMMAND 经实测对汽水无效）。

## 5. 汽水音乐适配层（`app/client/soda.py`）

> 为什么不用 SMTC？本机系统媒体会话（Windows SMTC）对汽水不可用/返回空，`smtc.py` 只保留作备用识别。汽水适配全部自研如下：

### 5.1 分享链接解析：`resolve_share(text)`

1. 从整段分享文案里抽出 URL（或裸短链 `qishui.douyin.com/s/xxxx`）；
2. 短链 302 跳转到 `music.douyin.com/qishui/share/track?track_id=…`（也支持直接贴带 `track_id=` 的链接），用正则 `_TID_RE` 拿 `track_id`；
3. 请求分享页 HTML（无需登录），用正则 `_TRACK_RE` 拿 `artists / duration(ms) / name`；失败再用 `og:title` 兜底；
4. 返回 `{track_id, title, artist, duration_ms, url}`。

### 5.2 切歌：`play_track(track_id)`

- 汽水注册了 `HKCU\Software\Classes\luna` 协议（逆自 `app.asar` 的 deeplink 路由）。
- `luna://luna.com/playing?track_id=<id>&media_type=track` 会让汽水切到这首歌并**从头播**；用 `os.startfile()` 触发，窗口在后台也能切。
- ⚠️ deeplink 打开的是「**歌曲详情页**」（没有进度条和时间文本），所以 2.4 秒后向窗口发 `ESC`（`WM_KEYDOWN 0x1B`，`send_escape(hwnd)`）退回主界面。
- ⚠️ 对**正在播的那一首**再发 deeplink 不会重头播：先切到临时歌 `DUMMY_TRACK_ID = 7701299646333765675`（《罗定八景》）顶走，约 0.8 秒后再切回目标歌。
- ⚠️ 连续点歌约二十次后汽水可能不再响应 deeplink（内部播放器状态问题）→ 重启汽水恢复，界面有提示。

### 5.3 识别当前平台（`winmedia.py` + `media.py` + `smtc.py`）

- 枚举可见 / 最小化的顶层窗口，按**进程名**归到平台：`sodamusic.exe` → 汽水；`cloudmusic.exe` → 网易云；`QQMusic.exe` → QQ 音乐；`kugou.exe` → 酷狗；再结合标题解析 `歌名 - 歌手`。
- `media.py:HybridMedia` 做调度：优先用各平台专用读取器（汽水走 `SodaReader`），SMTC 作为兜底；`mockmedia.py:MockMedia` 是一套假播放器（自走时钟），用于在没有汽水的机器上离线测试同步 / 对齐逻辑。
- 网易云 / QQ / 酷狗当前的「切歌」能力有限，**点歌全员切歌**目前只对汽水打通；界面顶部的「当前平台」徽章对四个平台都能识别。

### 5.4 不用 SMTC 读进度：`SodaReader`

不用系统媒体会话，改用三件套：

1. **窗口**：找类名 `Chrome_WidgetWin_1`、进程 `sodamusic.exe` 的窗口，拿 `hwnd`。
2. **在播判定**：`pycaw` 取该进程的 `IAudioMeterInformation.GetPeakValue()`。⚠️ 汽水暂停时音频会话仍然是 `ACTIVE`，**会话状态不可靠**，只能看峰值：`peak > 0.0004` 视为在播。
3. **进度与曲名**：`uiautomation` 走 Windows UI Automation 读窗口内文本节点：
   - 进度：只认 `TextControl` 且**全匹配** `mm:ss / mm:ss`（`_TIME_PAIR_RE`），排除音效分组里那个固定的「00:00 / 00:00」；
   - 歌名 / 歌手：以「关注 / 已关注」按钮为锚点，读它前面的歌曲标题与艺人文本；
   - 窗口隐藏 / 最小化到托盘时 Chromium 会关掉无障碍树 → 无障碍读不到时退回「自建时钟」（上次已知位置 + 流逝时间）推算进度，切歌后自动校准。

### 5.5 播放 / 暂停：`_click_play(hwnd)`

用 `PostMessage(hwnd, WM_LBUTTONDOWN/UP)` 点击窗口底部居中的播放/暂停按钮；按窗口客户区尺寸换算坐标。

## 6. 客户端内部（`tongpin.py`）

- **进程模型**：单进程 asyncio。三块服务跑在一起：
  1. 本地网页服务 `http://127.0.0.1:8765`（静态 `app/web/` + 下面这些 JSON API）；
  2. 内置同步服务器 `0.0.0.0:8790`（可 `--no-local-server` 关闭）；
  3. 同步客户端：连 `--server` 或本机 `ws://127.0.0.1:8790/ws`，收 `now / room / my_state`。
- **单实例**：启动时探测 8765 是否已有同频听，有则只打开浏览器并退出。
- **托盘**：`pystray` 图标（打开界面 / 退出），只在打包后的 exe 生效；`--no-tray` 关闭。
- **配置**：`~/.tongpin/config.json`（昵称、服务器地址、房间、自动对齐开关等）。

### 本地 HTTP API

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/state` | 全量状态：我 / 房间成员 / now / 时间差 / 设置 |
| POST | `/api/join` | `{room, name, server?}` 加入或创建房间 |
| POST | `/api/leave` | 离开房间 |
| POST | `/api/pick` | `{text}` 粘贴分享链接 → 解析 → 点歌，广播 `pick` |
| POST | `/api/toggle_pause` | 全员暂停 / 继续 |
| POST | `/api/align` | 手动立即对齐一次 |
| POST | `/api/calibrate` | 用本机真实读数校准时钟/进度 |
| POST | `/api/settings` | 保存设置（昵称、自动对齐等） |
| POST | `/api/new_code` | 换一个新房间码 |

### 客户端跟随状态机（`follow_track`）

```text
收到 now（新歌） ──▶ 标记 applied_pick_ms，切「跟随中」
   ├─ 发 play_track(track_id)（同一首 → 先 DUMMY 再切回；之后 2.4s 发 ESC 退详情页）
   ├─ 轮询峰值：静音→出声 ⇒ started(at=now)；状态 = 已对齐
   ├─ 8s 未出声 ⇒ 补发一次 deeplink
   └─ 再失败 ⇒ state = 失败，界面提示「没能切到《…》」
收到 now（pause/resume） ──▶ 对本机汽水播放按钮 PostMessage 点击
收到 now（epoch 被推后 / 对齐） ──▶ 重新计算 drift，必要时微暂停
```

## 7. 文件职责一览

| 文件 | 行数 | 职责 |
|---|---|---|
| `app/client/tongpin.py` | ~1050 | 主程序：CLI、本地网页服务、房间客户端、跟随 / 对齐、托盘 |
| `app/client/soda.py` | ~590 | 汽水音乐：链接解析、luna:// 切歌、UIA 读进度、峰值判在播、点击暂停 |
| `app/client/sync_server.py` | ~280 | 同步服务器：房间 + WebSocket 协议 |
| `app/client/winmedia.py` | ~515 | 通用窗口识别 + 标题解析（四个平台的名称/进度兜底） |
| `app/client/smtc.py` | ~280 | SMTC 媒体会话读取（备用方案） |
| `app/client/media.py` | ~90 | `HybridMedia`：调度专用读取器 / SMTC / 模拟器 |
| `app/client/mockmedia.py` | ~90 | `MockMedia`：自走时钟的假播放器，用于离线测试 |
| `app/web/*` | ~430 | 界面：原生 HTML/CSS/JS，无构建步骤，轮询 `/api/state` |

## 8. 打包链路

```text
app/client/*.py + app/web/ + app/icon.ico
        │  PyInstaller  · packaging/同频听.spec
        ▼
dist/同频听.exe  （onefile、windowed、upx；hiddenimports: soda/sync_server/winmedia/psutil；
                 collect_submodules: pycaw/uiautomation/comtypes/pystray）
        │  Inno Setup  · packaging/tongpin.iss  (AppId {A7C3E9B2-6F1D-4C58-9E2A-1B7D4C8F5A31})
        ▼
out/同频听_安装包_v2.0.exe  ·  默认装到 %LOCALAPPDATA%\Programs\同频听（无需管理员）
                             ·  任务：desktopicon（默认勾选，创建桌面快捷方式）、startupicon（可选，开机启动）
```

## 9. 踩过的坑 & 结论

| 现象 | 原因 | 最终做法 |
|---|---|---|
| SMTC 拿不到汽水播放状态 | 本机 SMTC 不好用 | 不用 SMTC：UIA 读窗口时间文本 |
| 汽水暂停后音频会话仍是 ACTIVE | 它们不释放会话 | 用峰值 `IAudioMeterInformation` 判定在播 |
| UIA 读到 `00:00 / 00:00` | 音效分组里也有时间文本 | 全匹配 `mm:ss / mm:ss` 且只收 TextControl |
| 后台/隐藏窗口读不到时间 | Chromium 关闭无障碍树 | 退回自建时钟，切歌后校准 |
| deeplink 切过去后没有进度条 | 打开的是「歌曲详情页」 | 2.4s 后发 `ESC` |
| 对同一首再点歌不重头播 | 汽水忽略重复 track | 先切 `DUMMY_TRACK_ID` 再切回 |
| 媒体键 / APPCOMMAND 暂停无效 | 汽水不响应 | `PostMessage` 点击窗口底部播放按钮 |
| 汽水没有拖进度条接口 | — | 只微调领先方（暂停 drift-130ms 再继续）；落后者等下首歌或手动拖 |
| 连续点歌约二十次后 deeplink 失灵 | 汽水内部状态 | 提示重启汽水 |