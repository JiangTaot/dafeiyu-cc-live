# 大肥鱼直播（C.C. AI 虚拟主播系统）项目总览文档

> **虚拟形象**：2 头身 Q 版《Code Geass 反叛的鲁路修》C.C.  
> **目标平台**：B站直播（在 `app/config.json` 中配置房间号），通过 OBS / 哔哩哔哩直播姬「浏览器源」透明叠加输出  
> **整理日期**：2026-12-15

---

## 1. 项目定位与核心能力

**大肥鱼直播**是一套运行在本地 Windows（单卡 RTX 4060 8GB）上的 AI 虚拟主播实时互动系统。系统将 **B站实时弹幕/礼物/点赞**、**人设化 AI 大脑**、**实时联网工具**、**传统文化紫微星象图鉴（含直播合规护栏）**、**本地高表现力 TTS 语音** 与 **21 套透明背景 VP9 WebM 角色动画** 串联为低延迟的直播闭环。

### 核心特性一览
- **21 套透明角色动画（22 个 `.webm` 资产）**：640×360 / 24fps / VP9 Alpha 通道，支持根据弹幕语义、礼物、点赞、思考状态自动切换动作，以及无方向翻转变形的左右独立侧身来回漫步。
- **C.C. 专属人设与实时联网**：以 DeepSeek（`deepseek-flash`）为主、本地 Ollama（`qwen2.5:7b`）为备，内置天气（Open-Meteo）、Tavily AI 搜索与多源资讯聚合，口语化 1~2 句短回复，适合实时口播。
- **本地 Qwen3-TTS 定制声线 + Edge-TTS 兜底**：本地 GPU 推理定制 C.C. 清冷御姐声线（端口 `8789`），服务未启动时自动无缝降级至 Edge-TTS。
- **紫微星象图鉴（传统文化趣味互动）**：接入 `https://ziwei.jtworld.cn` 真实排盘与解读接口，支持 12 宫格星盘展示、三方四正高亮、C.C. 思考态过渡与精简口播、专用日志与观众反馈自动关联，并内置完整的 B 站直播合规规则（总开关、防刷屏冷却、敏感话题软拒答、去迷信化提示词与免责声明）。
- **无遮挡响应式舞台布局**：左大右小分栏（左侧星盘、右侧底部小比例 C.C.、气泡紧贴人物头顶 8px 固定间距），OBS / 直播姬缩放浏览器源时不会出现间距被拉大或气泡遮挡星盘的问题。

---

## 2. 系统架构与数据流

> 可视化架构图见：`docs/dafeiyu-live-architecture.drawio.png`（源文件 `docs/dafeiyu-live-architecture.drawio`）

```mermaid
flowchart LR
    Bili["B站直播间\n弹幕 / 礼物 / 点赞"] -->|bili_danmu.py| Server["主服务 app/server.py\n(aiohttp :8788)"]
    Admin["中控台 /admin\n手动测试 / 状态 / 合规开关"] -->|HTTP API| Server

    Server -->|普通对话| Brain["AI 大脑 app/brain.py\nDeepSeek / Ollama"]
    Brain <-->|实时检索| Tools["实时工具 app/tools.py\n天气 / Tavily / 资讯"]

    Server -->|含完整年月日时| Ziwei["紫微模块 app/ziwei.py"]
    Ziwei <-->|parse-birth / charts / interpret| ZiweiAPI["https://ziwei.jtworld.cn"]
    Ziwei --> Brain

    Server -->|文本转语音| Voice["语音模块 app/voice.py"]
    Voice -->|优先| QwenTTS["本地 Qwen3-TTS (:8789)"]
    Voice -->|兜底| EdgeTTS["Edge-TTS"]

    Server -->|WebSocket /ws| Stage["透明舞台页 stage.html\n(OBS / 直播姬浏览器源)"]
    Server -->|静态资源 /pet_assets & /audio| Stage
    Server -->|日志落盘| Logs["logs/chat_*.log\nlogs/ziwei/ziwei_*.jsonl"]
```

---

## 3. 目录结构说明

```text
dafeiyu-cc-live/
├── app/                              # 核心运行代码（主服务端口 8788）
│   ├── server.py                     # aiohttp 主服务：HTTP/WS、队列调度、动作映射、紫微合规控制
│   ├── brain.py                      # C.C. 人设提示词、DeepSeek/Ollama 对话、紫微合规口播改写
│   ├── tools.py                      # 实时工具：Open-Meteo 天气、Tavily 搜索、资讯抓取
│   ├── voice.py                      # TTS 封装：本地 Qwen3-TTS (8789) 优先 + Edge-TTS 兜底
│   ├── bili_danmu.py                 # B站直播间 WebSocket 弹幕/礼物/点赞监听
│   ├── ziwei.py                      # 紫微星象模块：时间识别与归一化、ziwei.jtworld.cn 接口、日志与反馈追踪
│   ├── config.json                   # 持久化配置（直播间房间号、自动连接开关）
│   ├── static/
│   │   ├── stage.html                # OBS / 直播姬透明舞台页（http://127.0.0.1:8788/）
│   │   └── admin.html                # 本地测试与运维中控台（http://127.0.0.1:8788/admin）
│   └── audio_cache/                  # TTS 生成音频缓存（自动滚动保留最近 30 条）
├── pet_assets/                       # 运行时透明动画资产（640×360, 24fps, VP9 Alpha）
│   ├── cc_*_alpha.webm               # 22 个动作动画文件（对应 21 套动作，含左右独立跑步）
│   ├── cc_cutout_rgba.png            # 静态兜底透明立绘
│   └── source/                       # 母版图与关键帧原图（制作新动作时复用）
├── logs/                             # 运行日志
│   ├── chat_YYYY-MM-DD.log/.jsonl    # 日常弹幕/礼物/回复流水日志
│   └── ziwei/
│       └── ziwei_YYYY-MM-DD.log/.jsonl # 紫微排盘记录与观众反馈关联日志
├── scripts/                          # 资产处理与实验脚本
│   ├── deflicker_webm.py             # VP9 透明视频去闪烁 / 去紫边 / 净黑底后处理脚本
│   └── comfy_experiments/            # 历史 ComfyUI 工作流 JSON 与批处理实验归档
├── docs/                             # 项目文档与架构图
│   ├── PROJECT_OVERVIEW.md           # 本文档（项目整体说明）
│   ├── dafeiyu-live-architecture.drawio
│   └── dafeiyu-live-architecture.drawio.png
├── tools/
│   └── installers/                   # OBS / 哔哩哔哩直播姬安装包归档
├── livehime/                         # 哔哩哔哩直播姬本地程序目录
├── 参考/                              # 外部参考项目（dsh-pet、xiaoyu-live）
├── .venv/                            # 项目 Python 虚拟环境
├── .gitignore                        # Git 忽略规则（日志、缓存、安装包、虚拟环境等）
├── README.md                         # 快速入门说明
└── 启动本地测试.bat                    # 一键启动 Qwen3-TTS + 直播主服务并打开中控台
```

---

## 4. 核心功能模块详解

### 4.1 主服务与动作调度（`app/server.py`）
- **单队列串行播报**：所有来自 B 站或中控台的弹幕、礼物、点赞事件统一进入异步队列，避免并发抢话与语音重叠。
- **智能动作映射（`pick_action_state`）**：根据事件类型（礼物/点赞）和弹幕/回复文本关键词，自动为每轮互动选择最贴合语境的 C.C. 动作（如提到披萨触发 `pizza`，打招呼触发 `wave`，致谢触发 `bow`，思考/排盘触发 `think` 等）。
- **日常日志**：每轮互动自动写入 `logs/chat_YYYY-MM-DD.log`（可读文本）与 `.jsonl`（结构化 JSON）。

### 4.2 AI 大脑与实时工具（`app/brain.py`、`app/tools.py`）
- **人设约束**：严格保持《Code Geass》C.C. 慵懒、从容、微毒舌的口吻，禁止普通主播腔与括号动作描写；普通回复控制在 1~2 句（≤42 字），保证语音播报紧凑自然。
- **模型配置**：
  - 默认主模型：DeepSeek（`deepseek-flash`），从项目根目录 `.env` 读取 `DEEPSEEK_API_KEY`（也支持通过 `EXTRA_ENV_PATH` 复用外部 `.env`）。
  - 本地兜底模型：Ollama（`http://127.0.0.1:11434/api/chat`，默认 `qwen2.5:7b`）。
- **实时工具（`gather_context`）**：在需要天气、实时科技/财经/热点资讯时自动抓取参考资料并注入上下文，要求 C.C. 先讲清事实与来源、再以人设口吻点评。

### 4.3 语音合成（`app/voice.py`）
- **默认引擎**：`auto`（优先调用本地 `Qwen3-TTS` `http://127.0.0.1:8789/speak`，使用野上由加奈风格 C.C. 声线指令；超时或未启动时自动切换 `Edge-TTS` `zh-CN-XiaoxiaoNeural`）。
- **音频缓存**：输出至 `app/audio_cache/`，自动清理仅保留最近 30 条，避免磁盘膨胀。

### 4.4 B 站弹幕接入（`app/bili_danmu.py`）
- 通过 `app/config.json`（参考 `app/config.example.json`）配置直播间房间号与 `auto_connect` 自动连接开关。
- 支持在中控台随时动态切换房间号、手动连接或断开直播间。

### 4.5 紫微星象图鉴与 B 站合规护栏（`app/ziwei.py` + `server.py` + `brain.py`）
- **严格触发条件**：仅当弹幕包含**明确完整的年月日时**才触发（不触发时完全沉默，不主动提及）：
  - 支持公历/农历、全角冒号（如 `1995年6月15日 14：30`）、10/12 位紧凑数字串（如 `199506151430`）。
- **完整接口链路（`https://ziwei.jtworld.cn`）**：
  1. 命中触发后立即向舞台广播 `ziwei_thinking`，C.C. 切换为 `think` 托腮思考动作并弹出提示气泡。
  2. 依次调用 `/api/parse-birth`（自动兼容 `minute: null` 兜底为 `0`）→ `/api/charts` → `/api/interpret`（支持 `格局总评`、`事业`、`财运`、`感情`、`健康`、`大运` 维度）。
  3. 提取第二阶段核心结论，交由 `brain.reply_ziwei()` 改写为 85~125 字精简口播版，同步驱动舞台展示 4×4 十二宫星盘与语音朗读。
- **专用日志与反馈闭环**：
  - 每次排盘写入 `logs/ziwei/ziwei_YYYY-MM-DD.log` 和 `.jsonl`（含 `chart_id`、生辰、五行局、命宫主星、网站解读摘要与 C.C. 口播内容）。
  - 自动捕获同一观众后续弹幕（含反馈词 15 分钟内，或普通追评 3 分钟内）并标注情感倾向（`positive` / `negative` / `neutral`），中控台也支持手动 `👍/👎` 标记。
- **B 站直播合规护栏**：
  - **去迷信化人设提示词**：定位为「传统文化性格与趋势模型（类似古风 MBTI）」，严禁宿命论、铁口直断、投资/医疗建议，并带理性娱乐收尾。
  - **敏感话题软拒答**：命中医疗、生死、赌博、炒股等高风险关键词时直接礼貌婉拒，不调接口、不展示星盘。
  - **防刷屏与一键熔断**：中控台内置「传统文化星盘总开关」与全局冷却时长（默认 `180s`，支持 `0s / 60s / 180s / 300s` 切换，测试用 `0s`、正式开播建议 `180s`）。
  - **舞台柔和文案与免责声明**：标题统一使用「✨ 传统文化星象图鉴 / 性格与趋势参考」，底部固定显示「✨ 传统文化兴趣展示 · 仅供娱乐参考，请相信科学，不作为现实决策依据」。

### 4.6 舞台页与中控台（`stage.html` / `admin.html`）
- **舞台页（`http://127.0.0.1:8788/`）**：
  - 透明背景，专为 OBS / 直播姬浏览器源设计。
  - **星盘展示模式布局**：左侧大星盘（`left: 16px; top: 16px; bottom: 16px; width: calc(68% - 24px)`），固定 `16px` 安全间隔，右侧底部小比例 C.C.（`height: min(48vh, 32vw)`，展示星盘时缩放到 `0.78` 并停靠右下角）。
  - **防遮挡动态气泡**：JS 函数 `anchorBubbleAbovePet()` 根据 C.C. 实际渲染高度，将气泡固定锚定在头顶上方 `8px` 处，并监听窗口 `resize` 实时重算，确保在 OBS/直播姬任意拉伸缩放下间距不变形、气泡绝不遮挡左侧星盘。
- **中控台（`http://127.0.0.1:8788/admin`）**：
  - 集成实时静音预览窗（`/?muted=1&v=21`）、21 套动作一键测试按钮、模拟弹幕/礼物/点赞发送、B站房间连接控制、AI 引擎/TTS 引擎切换、紫微一键测试/收起/合规开关与冷却设置、以及紫微排盘与用户反馈实时日志面板。

---

## 5. 21 套 C.C. 透明动画资产与生产流水线

### 5.1 动作资产清单（`pet_assets/cc_*_alpha.webm`）

所有运行时动画统一规格：**`640×360` · `24fps` · `VP9 (yuva420p)` · 透明背景 · `border_leak_frames = 0`**。

| 分组 | 动作状态名 | 文件名 | 典型触发场景 |
|---|---|---|---|
| **基础与漫步** | `idle` | `cc_idle_alpha.webm` | 默认待机呼吸与眨眼 |
| | `talk` | `cc_talk_alpha.webm` | 语音朗读口型动作 |
| | `happy` | `cc_happy_alpha.webm` | 开心、点赞、正向夸奖 |
| | `run`（左右独立） | `cc_run_left_alpha.webm` / `cc_run_right_alpha.webm` | 屏幕自动漫步或手动来回跑（无水平翻转变形） |
| **人设与日常** | `pizza` | `cc_pizza_alpha.webm` | 提到披萨、芝士、必胜客、吃饭 |
| | `sigh` | `cc_sigh_alpha.webm` | 无奈、叹气、敷衍调侃 |
| | `smug` | `cc_smug_alpha.webm` | 得意、坏笑、共犯者/Geass 话题 |
| | `sleepy` | `cc_sleepy_alpha.webm` | 困了、熬夜、摸鱼打盹 |
| | `think` | `cc_think_alpha.webm` | 思考问题、紫微排盘等待中 |
| | `stretch` | `cc_stretch_alpha.webm` | 伸懒腰、休息放松 |
| | `lookaround` | `cc_lookaround_alpha.webm` | 东张西望、冷场巡视 |
| **情绪与才艺** | `tsundere` | `cc_tsundere_alpha.webm` | 傲娇、嫌弃、被调戏 |
| | `shy` | `cc_shy_alpha.webm` | 害羞、脸红、被直球表白 |
| | `scared` | `cc_scared_alpha.webm` | 吓一跳、突发惊讶 |
| | `dance` | `cc_dance_alpha.webm` | 才艺摇摆舞、欢快气氛 |
| **直播互动** | `wave` | `cc_wave_alpha.webm` | 打招呼、欢迎入场、告别 |
| | `bow` | `cc_bow_alpha.webm` | 送礼致谢、优雅鞠躬 |
| | `giggle` | `cc_giggle_alpha.webm` | 捂袖轻笑、有趣弹幕 |
| | `jump` | `cc_jump_alpha.webm` | 雀跃欢呼、高光时刻 |
| | `dizzy` | `cc_dizzy_alpha.webm` | 眩晕扶额、离谱问题 |
| | `spin` | `cc_spin_alpha.webm` | 轻盈 360° 转圈展示 |

> 另附静态透明兜底图：`pet_assets/cc_cutout_rgba.png`；母版与关键帧原图归档于 `pet_assets/source/`。

### 5.2 标准化新动作生产规范（ComfyUI 本地 GPU）
经过多轮对比验证，本项目锁定以下最稳定、边缘最干净的透明动画生产方案（**不使用 Tela**）：
1. **底图规范**：使用 `pet_assets/source/` 下的无阴影纯品红底（`#F50C7B`）16:9 角色定妆图，设置**首帧 = 尾帧**锁定无缝循环。
2. **视频生成**：ComfyUI 原生 `MiniMaxH3ImageToVideo`，分辨率 `896×512`，`8 steps`，采用 3 段式赛璐璐简洁提示词。
   - **提示词避坑**：避免使用“旋转/飘逸/扬起”等易诱发彩色涡流残影的特效词，以及复杂道具或否定词。
3. **抠图与缩放**：工作流内串联 `RealESRGAN_x2plus` → `RMBG-2.0`（背景色 `#000000`）→ `AILab_ColorToMask`（`#F50C7B`, `threshold=60`）→ `ImageScale (640×360)` → `SaveWEBM`。
4. **后处理去闪烁**：运行 `scripts/deflicker_webm.py` 消除头发边缘高频闪烁、紫边与半透明噪点，并进行 Contact Sheet 视觉抽帧质检，确认 `border_leak_frames == 0` 后再放入 `pet_assets/`。

---

## 6. HTTP / WebSocket 接口参考

主服务监听 `http://127.0.0.1:8788`：

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/` | 透明直播舞台页（`stage.html`，支持 `?muted=1` 静音预览） |
| `GET` | `/admin` | 本地测试与运维中控台（`admin.html`） |
| `WS` | `/ws` | 舞台实时通信通道（推送对话、动作、音频 URL、漫步指令、星盘状态与结果） |
| `GET` | `/api/status` | 获取服务运行状态、当前 AI/TTS 引擎、B站连接状态及紫微开关/冷却剩余秒数 |
| `POST` | `/api/danmu` | 手动注入一条测试弹幕（`{user, text}`） |
| `POST` | `/api/event` | 手动触发礼物或点赞事件（`{type, user, text}`） |
| `POST` | `/api/state` | 手动切换 C.C. 动作状态（支持全部 21 套动作） |
| `POST` | `/api/roam` | 触发或控制屏幕漫步 |
| `POST` | `/api/settings` | 动态切换 AI 引擎（`deepseek`/`ollama`）与 TTS 引擎（`auto`/`qwen3_tts`/`edge_tts`） |
| `POST` | `/api/bili/connect` | 连接指定 B 站直播间并保存到 `config.json` |
| `POST` | `/api/bili/disconnect` | 断开当前 B 站直播间连接 |
| `GET` | `/api/ziwei/logs` | 读取当日紫微排盘与用户反馈日志列表 |
| `POST` | `/api/ziwei/feedback` | 为指定 `chart_id` 手动追加观众评价（`positive`/`negative`/`neutral`） |
| `POST` | `/api/ziwei/clear` | 立即收起舞台上的星盘面板 |
| `POST` | `/api/ziwei/settings` | 更新紫微合规总开关（`enabled`）与冷却时长（`cooldown_sec`） |
| `STATIC` | `/pet_assets/*` | 静态托管透明 WebM 动画与兜底 PNG |
| `STATIC` | `/audio/*` | 静态托管 TTS 生成的 `.wav` / `.mp3` 语音文件 |

---

## 7. 启动、推流与运维指南

### 7.1 日常一键启动
双击根目录 [`启动本地测试.bat`](../启动本地测试.bat)，脚本会依次执行：
1. 后台启动本地 `Qwen3-TTS` 语音服务（`http://127.0.0.1:8789`，闲置 1800s 自动释放）。
2. 自动在浏览器打开中控台 `http://127.0.0.1:8788/admin`。
3. 前台启动直播主服务 `app/server.py`（`http://127.0.0.1:8788`）。

### 7.2 OBS / 哔哩哔哩直播姬配置要点
- 添加「**浏览器源**」，URL 填写：`http://127.0.0.1:8788/`。
- 背景默认透明，无需绿幕色度键抠图。
- **更新前端代码后**：务必在浏览器源属性中点击「**刷新当前页面缓存**」（中控台按 `Ctrl + F5`），防止旧缓存导致布局异常。
- **音频防回声/爆音**：仅让浏览器源自身输出声音，避免与本地打开的带声舞台页重复采集；中控台内嵌预览已默认 `?muted=1`。

### 7.3 8GB 显存（RTX 4060）调度规范
- **制作新动作前**：先停止 `Qwen3-TTS`（可释放约 4GB 显存），再使用本地 ComfyUI（`http://127.0.0.1:8188`）生成视频，避免 OOM。
- **制作完成后**：先调用 `POST http://127.0.0.1:8188/free` 释放 ComfyUI 占用的显存，再重新启动 `Qwen3-TTS` 和直播主服务。

---

## 8. 后续演进建议（Roadmap）

1. **老动作画质统一升级**：将早期 `768×448` 批次的部分老动作按 `896×512` + `deflicker_webm.py` 新标准重制，进一步统一边缘锐度。
2. **多服装 / 换装体系**：复用当前 MiniMax-H3 流水线，扩展日常便服、节日限定皮肤及对应动作集。
3. **长期观众记忆**：基于 `logs/chat_*.jsonl` 建立轻量级常客记忆库，让 C.C. 能认出老“共犯者”并自然接梗。
4. **星盘交互深化**：在合规框架内支持“按指定维度追问”（例如同一位观众排盘后继续追问事业或感情维度，直接复用缓存 `chart_id` 秒级响应）。
