#!/usr/bin/env bash
# ==============================================================================
# 每日 17:00 外贸香水 WhatsApp CRM 定时调度入口脚本（由 macOS launchd 调用）
# 流水线：
#   1. 检测/拉起本地持久化调试 Chrome (127.0.0.1:9222)
#   2. 阶段一：运行 wa_scraper.py 抓取当日一对一 WhatsApp 对话 -> today_chats.json
#   3. 预拉取：运行 notion_sync.py --export-profiles 导出匹配老客户历史档案 -> existing_profiles.json
#   4. 阶段二 + 阶段三：
#      - 优先自动调用本机 Antigravity CLI（agy / agentapi）零 API 费用完成业务推理并执行 notion_sync.py
#      - 若未安装 agy CLI（且未启用 Antigravity 内置定时自动化），发送 macOS 系统通知提醒一键触发 /daily-wa-crm
# ==============================================================================

set -euo pipefail

PROJECT_ROOT="/Users/crewfisher/Desktop/anti项目文件/自动化修图"
WA_DIR="${PROJECT_ROOT}/wa_crm"
PYTHON_BIN="${PROJECT_ROOT}/.venv/bin/python"
LOG_DIR="${WA_DIR}/logs"
DATA_DIR="${WA_DIR}/data"
TODAY_CHATS="${DATA_DIR}/today_chats.json"
WORKFLOW_MD="${PROJECT_ROOT}/.agent/workflows/daily-wa-crm.md"

mkdir -p "$LOG_DIR" "$DATA_DIR"

# 加载 wa_crm/.env（如存在）
if [[ -f "${WA_DIR}/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "${WA_DIR}/.env"
  set +a
fi

CHROME_CDP_URL="${CHROME_CDP_URL:-http://127.0.0.1:9222}"

notify_macos() {
  local title="$1"
  local msg="$2"
  osascript -e "display notification \"${msg//\"/\\\"}\" with title \"${title//\"/\\\"}\" sound name \"Glass\"" >/dev/null 2>&1 || true
}

echo "======================================================================"
echo "[$(date '+%Y-%m-%d %H:%M:%S')] 开始执行每日 17:00 WhatsApp CRM 自动化流水线"
echo "======================================================================"

# 1. 确保调试模式 Chrome 正在运行
if ! curl -sS "${CHROME_CDP_URL}/json/version" >/dev/null 2>&1; then
  echo "[INFO] 未检测到调试 Chrome (${CHROME_CDP_URL})，尝试自动启动..."
  bash "${WA_DIR}/start_chrome_debug.command" || true
  sleep 5
fi

# 2. 阶段一：抓取当天一对一客户对话
echo "[STAGE 1] 运行 wa_scraper.py ..."
if ! "$PYTHON_BIN" "${WA_DIR}/wa_scraper.py" --cdp-url "$CHROME_CDP_URL" --output "$TODAY_CHATS"; then
  echo "[ERROR] 阶段一抓取失败，终止后续流程。"
  exit 1
fi

# 检查今日抓取客户数
TOTAL_CHATS="$("$PYTHON_BIN" -c 'import json,sys; d=json.load(open(sys.argv[1], encoding="utf-8")); print(d.get("total_chats", 0))' "$TODAY_CHATS")"
echo "[STAGE 1] 今日共抓取一对一客户对话: ${TOTAL_CHATS} 位"

if [[ "$TOTAL_CHATS" -eq 0 ]]; then
  echo "[INFO] 今日无新增客户聊天，跳过分析与 Notion 写入。"
  notify_macos "外贸香水 WhatsApp CRM" "今日无新增一对一客户聊天，无需更新 Notion。"
  exit 0
fi

# 3. 预拉取老客户 Notion 历史静态档案（供阶段二增量融合）
if [[ -n "${NOTION_TOKEN:-}" && "${NOTION_TOKEN}" != *"在此填入"* && -n "${NOTION_PARENT_PAGE_ID:-}" && "${NOTION_PARENT_PAGE_ID}" != *"在此填入"* ]]; then
  echo "[STAGE 1.5] 导出 Notion 匹配老客户历史静态档案..."
  "$PYTHON_BIN" "${WA_DIR}/notion_sync.py" --export-profiles || echo "[WARN] 历史档案导出失败（将按新档案继续）"
else
  echo "[WARN] 尚未在 wa_crm/.env 中配置真实 NOTION_TOKEN / NOTION_PARENT_PAGE_ID，跳过历史档案导出。"
fi

# 4. 阶段二 + 阶段三：触发 Antigravity 进行零费用业务分析并同步 Notion
PROMPT_TEXT="请严格按照工作流文件 ${WORKFLOW_MD} 执行【阶段二】与【阶段三】：阶段一已经抓取完毕，请直接读取 ${TODAY_CHATS} 与 ${DATA_DIR}/existing_profiles.json（若有），分析今日全部 ${TOTAL_CHATS} 位外贸香水客户并生成 ${DATA_DIR}/crm_updates.json，然后执行 ${PYTHON_BIN} ${WA_DIR}/notion_sync.py 完成 Notion 增量同步并发送 macOS 系统通知。"

AGY_BIN="${AGY_CLI_BIN:-$(command -v agy 2>/dev/null || true)}"
AGENTAPI_BIN="${HOME}/.gemini/antigravity/bin/agentapi"

if [[ -n "$AGY_BIN" && -x "$AGY_BIN" ]]; then
  echo "[STAGE 2+3] 检测到 Antigravity CLI (${AGY_BIN})，正在无人值守触发分析与 Notion 同步..."
  cd "$PROJECT_ROOT"
  "$AGY_BIN" -p "$PROMPT_TEXT"
  echo "[DONE] 全流程执行完毕。"
elif [[ -x "$AGENTAPI_BIN" && -n "${ANTIGRAVITY_LS_ADDRESS:-}" && -n "${ANTIGRAVITY_CSRF_TOKEN:-}" ]]; then
  echo "[STAGE 2+3] 检测到 agentapi 会话环境，正在创建自动化分析会话..."
  "$AGENTAPI_BIN" new-conversation --title="每日外贸 WhatsApp CRM 同步 ($(date '+%Y-%m-%d'))" "$PROMPT_TEXT"
  echo "[DONE] 已提交至 Antigravity 后台执行。"
else
  echo "[INFO] 阶段一抓取已完成（共 ${TOTAL_CHATS} 位客户）。"
  echo "[HINT] 当前 launchd 独立环境中未检测到 agy CLI；建议配合 Antigravity 内置定时自动化（每天 17:02 自动接管阶段二+三），或打开 Antigravity 运行 /daily-wa-crm。"
  notify_macos "WhatsApp 抓取完成（${TOTAL_CHATS} 位客户）" "已生成 today_chats.json。如未启用 Antigravity 自动分析，请在 Antigravity 中输入 /daily-wa-crm 完成分析与 Notion 同步。"
fi
