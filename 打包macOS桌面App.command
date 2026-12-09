#!/bin/bash
set -e

cd "/Users/crewfisher/Desktop/anti项目文件/自动化修图"
source .venv/bin/activate

echo "=================================================="
echo "   正在打包 PerfumeStudioPro.app (macOS 独立应用)"
echo "=================================================="

pip install --upgrade pyinstaller customtkinter requests

pyinstaller \
    --noconfirm \
    --windowed \
    --onedir \
    --name "PerfumeStudioPro" \
    --collect-all customtkinter \
    --collect-all rembg \
    perfume_studio_app.py

echo ""
echo "✅ 打包完成！生成的 macOS 应用程序位于："
echo "   /Users/crewfisher/Desktop/anti项目文件/自动化修图/dist/PerfumeStudioPro.app"
open dist
