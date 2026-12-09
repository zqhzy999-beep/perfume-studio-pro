#!/usr/bin/env bash
# ==============================================================================
# macOS Google Chrome 调试模式启动脚本（WhatsApp Web 专用持久化实例）
# - 使用独立的 --user-data-dir，不会干扰你日常使用的 Chrome
# - 首次启动扫码登录 WhatsApp Web 后，Cookie / IndexedDB 永久保留，重启不掉线
# - 开放本机 127.0.0.1:9222 调试端口（仅限本机访问，安全可控）
# ==============================================================================

set -euo pipefail

CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE_DIR="$HOME/.wa_crm_chrome_profile"
DEBUG_PORT="9222"

if [[ ! -x "$CHROME_BIN" ]]; then
  echo "❌ 未找到 Google Chrome：$CHROME_BIN"
  exit 1
fi

mkdir -p "$PROFILE_DIR"

# 如果 9222 端口已经启动了调试 Chrome，直接提示并退出
if curl -sS "http://127.0.0.1:${DEBUG_PORT}/json/version" >/dev/null 2>&1; then
  echo "✅ 调试模式 Chrome 已在端口 ${DEBUG_PORT} 运行中，无需重复启动。"
  exit 0
fi

echo "🚀 正在启动 WhatsApp Web 专用调试 Chrome（端口: ${DEBUG_PORT}）..."
echo "📁 独立持久化配置目录: ${PROFILE_DIR}"

nohup "$CHROME_BIN" \
  --remote-debugging-port="$DEBUG_PORT" \
  --remote-debugging-address=127.0.0.1 \
  --user-data-dir="$PROFILE_DIR" \
  --no-first-run \
  --no-default-browser-check \
  --disable-background-timer-throttling \
  --disable-backgrounding-occluded-windows \
  --disable-renderer-backgrounding \
  "https://web.whatsapp.com/" \
  >/tmp/wa_crm_chrome_debug.log 2>&1 &

sleep 2
if curl -sS "http://127.0.0.1:${DEBUG_PORT}/json/version" >/dev/null 2>&1; then
  echo "✅ Chrome 调试端口 http://127.0.0.1:${DEBUG_PORT} 已就绪！"
  echo "💡 首次使用请在弹出的 Chrome 窗口中扫码登录 WhatsApp Web。"
else
  echo "⚠️ Chrome 正在启动，请稍候几秒后确认窗口是否已打开 WhatsApp Web。"
fi
