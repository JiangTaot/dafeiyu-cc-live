# 大肥鱼直播 · C.C. AI 虚拟主播系统

基于 **aiohttp + WebSocket + DeepSeek + 本地 Qwen3-TTS + ComfyUI (MiniMax-H3 原生透明 WebM)** 打造的本地 AI 虚拟主播直播系统，支持 B站直播间实时弹幕/礼物互动、全自动屏幕漫步、21 套 Q 版 C.C. 透明动画，以及带直播合规护栏的传统文化紫微星象图鉴。

> 完整架构、接口清单、合规规则与透明动画生产规范请查阅：**[项目总览文档](docs/PROJECT_OVERVIEW.md)**。

## 目录结构

```text
大肥鱼直播/
├── app/                        # 核心运行代码（端口 8788）
│   ├── server.py               # 主服务：HTTP / WebSocket / 弹幕队列 / 动作映射
│   ├── brain.py                # AI 大脑：DeepSeek / Ollama 人设对话与工具调用
│   ├── tools.py                # 实时工具：天气查询 / Tavily AI 搜索 / 信息渠道聚合
│   ├── voice.py                # 语音合成：本地 Qwen3-TTS (8789) + Edge-TTS 兜底
│   ├── bili_danmu.py           # B站直播间实时弹幕 / 礼物 / 点赞接入
│   ├── config.json             # 直播间房间号与自动连接配置
│   ├── static/
│   │   ├── stage.html          # OBS / 直播姬透明舞台页（http://127.0.0.1:8788/）
│   │   └── admin.html          # 本地测试中控台（http://127.0.0.1:8788/admin）
│   └── audio_cache/            # TTS 语音缓存（自动滚动保留最近 30 条）
├── pet_assets/                 # 运行时透明动画资产（640×360, 24fps, VP9 Alpha）
│   ├── cc_*_alpha.webm         # 22 个动作动画（21 套动作，含左右独立跑步）
│   ├── cc_cutout_rgba.png      # 静态兜底透明立绘
│   └── source/                 # 形象母版图与关键帧原图（制作新动作时复用）
├── logs/                       # 每日互动日志（chat_YYYY-MM-DD.log / .jsonl）
├── scripts/                    # 资产处理与 ComfyUI 实验脚本
│   ├── deflicker_webm.py       # VP9 透明视频去闪烁 / 去紫边 / 净黑底后处理
│   └── comfy_experiments/      # 历史 ComfyUI 工作流与对比实验脚本归档
├── docs/                       # 架构图与项目文档
│   ├── dafeiyu-live-architecture.drawio
│   └── dafeiyu-live-architecture.drawio.png
├── tools/
│   └── installers/             # 直播软件安装包归档（OBS / 直播姬）
├── livehime/                   # 哔哩哔哩直播姬本地程序目录
├── 参考/                        # 参考项目（dsh-pet 等）
├── .venv/                      # Python 虚拟环境
├── .gitignore
├── README.md
└── 启动本地测试.bat              # 一键启动 Qwen3-TTS + 直播服务并打开中控台
```

## 快速启动

1. 双击根目录 **`启动本地测试.bat`**，会自动拉起：
   - 本地 `Qwen3-TTS` 语音服务：`http://127.0.0.1:8789`
   - 直播主服务：`http://127.0.0.1:8788`
2. 浏览器访问中控台：**`http://127.0.0.1:8788/admin`**
3. OBS / 哔哩哔哩直播姬添加「浏览器源」：**`http://127.0.0.1:8788/`**（透明背景，勾选“由 OBS 控制音频”或避免与桌面音频重复采集）。

## 21 套 C.C. 动作清单

| 分组 | 动作（`pet_assets/cc_*_alpha.webm`） |
|---|---|
| 基础与漫步 | `idle` 待机、`talk` 说话、`happy` 开心、`run_left` / `run_right` 来回跑 |
| 人设与日常 | `pizza` 吃披萨、`sigh` 叹气、`smug` 坏笑、`sleepy` 打盹、`think` 托腮思考、`stretch` 伸懒腰、`lookaround` 东张西望 |
| 情绪与才艺 | `tsundere` 傲娇生气、`shy` 害羞惊讶、`scared` 吓一跳、`dance` 摇摆舞 |
| 直播互动 | `wave` 挥手致意、`bow` 优雅致谢、`giggle` 捂袖轻笑、`jump` 雀跃欢呼、`dizzy` 眩晕扶额、`spin` 轻盈转圈 |

## 显存管理提示（8GB RTX 4060）

- 使用 ComfyUI 生成新动作视频前，请先停止 `Qwen3-TTS`（释放约 4GB 显存）。
- 生成完毕后，调用 `POST http://127.0.0.1:8188/free` 卸载 ComfyUI 模型，再重启 `Qwen3-TTS` 与直播服务。
