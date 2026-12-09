#!/bin/bash
set -e

cd "/Users/crewfisher/Desktop/anti项目文件/自动化修图"
source .venv/bin/activate

echo "正在清空历史去重记录并重新处理 input_images 中的所有图片..."
rm -f processed_log.json
python perfume_retoucher.py --mode scan
echo ""
echo "✅ 全部图片已重新处理完成！请前往 output_images 文件夹查看最新效果。"
