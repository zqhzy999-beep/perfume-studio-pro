#!/bin/bash
set -e

cd "/Users/crewfisher/Desktop/anti项目文件/自动化修图"

echo "=================================================="
echo "   Perfume Studio Pro — 高定香水修图桌面工作台"
echo "=================================================="

# 1. 激活虚拟环境
if [ ! -d ".venv" ]; then
    echo "[1/2] 首次运行，正在创建 Python 虚拟环境..."
    python3 -m venv .venv
    source .venv/bin/activate
    echo "[2/2] 正在安装图像处理依赖库..."
    pip install --upgrade pip
    pip install -r requirements.txt
else
    source .venv/bin/activate
fi

mkdir -p input_images output_images/logs

# 2. 清理可能残留的旧版空白窗口进程
pkill -f "perfume_studio_app.py" 2>/dev/null || true

echo "正在启动 Perfume Studio Pro 独立桌面工作台窗口..."
python perfume_studio_app.py --mode gui
