#!/bin/bash
set -e

cd "/Users/crewfisher/Desktop/anti项目文件/自动化修图"

echo "================================================================"
echo "   香水商品图自动精修与场景化布景 — 1200x1200 一键批处理"
echo "================================================================"

if [ ! -d ".venv" ]; then
    echo "[1/2] 首次运行，正在创建 Python 虚拟环境..."
    python3 -m venv .venv
    source .venv/bin/activate
    echo "[2/2] 正在安装依赖..."
    pip install --upgrade pip
    pip install -r requirements.txt
else
    source .venv/bin/activate
fi

mkdir -p input_images output_images

TODAY=$(date +"%Y-%m-%d")
OUT_DIR="./output_images/batch_1200x1200_${TODAY}"

# 自动检测产品资料配置文件（优先使用用户自定义的 products_config.json / .csv）
CFG_ARG=""
if [ -f "./products_config.json" ]; then
    CFG_ARG="--config ./products_config.json"
    echo "已加载产品配置: products_config.json"
elif [ -f "./products_config.csv" ]; then
    CFG_ARG="--config ./products_config.csv"
    echo "已加载产品配置: products_config.csv"
elif [ -f "./products_config.example.json" ]; then
    CFG_ARG="--config ./products_config.example.json"
    echo "已加载示例配置: products_config.example.json"
fi

echo "输入目录: ./input_images"
echo "输出目录: ${OUT_DIR}"
echo "----------------------------------------------------------------"

python perfume_scene_workflow.py \
    --input-dir "./input_images" \
    --output-dir "${OUT_DIR}" \
    ${CFG_ARG} \
    --format png \
    --backdrop-dir "./studio_backgrounds"

echo "================================================================"
echo "批处理完成！正在打开输出目录与质检报告..."
open "${OUT_DIR}"
if [ -f "${OUT_DIR}/report.csv" ]; then
    open -R "${OUT_DIR}/report.csv"
fi
read -p "按回车键关闭窗口..."
