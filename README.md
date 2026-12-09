# ✨ Perfume Studio Pro — macOS 电商香水自动化商业修图桌面工作台

一套面向电商平台（Shopee / Lazada / Amazon / Instagram / TikTok）及 B2B 选品套图的 **macOS 自动化香水商业修图桌面工作流**，支持 **100% 永久免费本地商业广告实景批量出大片**，同时可选接入 **Google Gemini API** 原生多模态融合修图。

## 核心功能亮点

- **1200×1200 标准商业画布智能排版**：自动识别单瓶、多瓶、瓶+包装盒及挂绳等全形态产品，按黄金比例居中扩图并将底边精确锚定在水平实景台面上。
- **全形态高精度无毛边抠图**：基于 `rembg (isnet-general-use)` + Alpha Matting 边缘净色与玻璃透明通道保护。
- **100% 永久免费商业广告实景引擎（内置 11 套 1200×1200 高清实景大片）**：
  - `backgrounds/floral_creamy/`：法式阳光玻璃花房玫瑰、地中海橄榄窗橡木、阳光热带血橙果园、柔粉丝绸牡丹；
  - `backgrounds/woody_amber/`：暗夜丝绒玄武岩琥珀、落日石拱门雪松、摩洛哥赤陶砂岩、复古胡桃木暖炉书房；
  - `backgrounds/marine_citrus/`：阳光泳池水波柑橘大理石、晨光海平面水波石灰岩、北欧极地冰晶石英。
  - 支持随时将任意新实景底图拖入 `backgrounds/` 无限扩充。
- **可选 Google Gemini API 融合修图引擎**：支持 `gemini-3.1-flash-image` / `gemini-3-pro-image` / `gemini-2.5-flash-image` / `imagen-3.0-generate-002`，支持「原图融合重绘 + Logo 像素锁死」与风格参考图视觉学习，API Key 通过本地 `PBKDF2-HMAC-SHA256` 加密保存。
- **单品「同款系列组图」一键打包 ZIP**：支持将同款香水的多角度原图放入子文件夹或通过控制台【📦 导入同款系列组图】，锁定统一色调与台面材质并分配多视角场景，自动成组归档与一键打包下载。
- **纯净列表模式桌面控制台**：实时百分比进度条、点击 1:1 零压缩原图放大检视、【🔄 换个风格重新生成】无限重绘、文件夹实时监听（Watchdog）与按日归档。

## 快速开始 (macOS)

```bash
# 1. 创建虚拟环境并安装依赖
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. 启动桌面工作台（或直接双击 启动香水修图工作台.command）
./.venv/bin/python perfume_studio_app.py --mode gui
```

## 安全说明

- 本地配置文件 `app_config.json` 与 `.env` 已通过 `.gitignore` 自动忽略，不会被提交至仓库。
- 如需启用 Google Gemini API，可在工作台右上角面板填入 Key（本地加密存储），或创建本地 `.env` 文件配置 `GEMINI_API_KEY=...`。
