#!/usr/bin/env python3
"""
阶段三：Notion 客户文档全自动去重与增量同步脚本 (notion_sync.py)
======================================================================
功能：
1. --export-profiles：在阶段二分析前，读取 Notion 父页面下匹配今日聊天客户的历史静态档案
   （区域 A），导出为 existing_profiles.json 供 Antigravity 结合历史信息综合推理。
2. 默认同步模式：读取阶段二生成的 crm_updates.json，逐一在 Notion 父页面下检索去重：
   - 主键优先级：标准化国际号码（无号码时退化为客户名字）
   - 标题格式严格统一为：【最新客户分类】客户名字 - 客户号码（老客户自动刷新分类标签）
   - 新客户：自动创建双区结构文档（顶部静态档案表格 + 分隔线 + 底部最新跟进记录）
   - 老客户：
     * 区域 A（顶部静态档案表格）：原地 PATCH 更新各行内容，自动补充最新档案信息
     * 区域 B（分隔线下方历史记录）：保留全部历史记录不动，通过 Notion API `after=divider_id`
       将最新日期区块（📅 最近聊天日期：YYYY-MM-DD）精准置顶插入分隔线正下方
     * 同日重跑幂等保护：若分隔线正下方已存在同一天日期区块，自动替换为当日最新汇总而不重复堆叠
3. 支持 --dry-run 本地校验与模拟执行；同步完成后自动推送 macOS 系统通知。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

# ------------------------------------------------------------------------------
# 常量与环境配置
# ------------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_UPDATES_FILE = DATA_DIR / "crm_updates.json"
DEFAULT_CHATS_FILE = DATA_DIR / "today_chats.json"
DEFAULT_PROFILES_FILE = DATA_DIR / "existing_profiles.json"

NOTION_API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

# 严格八选一客户分类白名单
VALID_CATEGORIES = (
    "意向客户",
    "成交客户",
    "复购活跃客户",
    "待开发客户",
    "可能客户",
    "非客户群体",
    "休眠客户",
    "流失客户",
)

# 区域 A 静态档案表格行定义（固定顺序，便于原地 PATCH 更新与历史提取）
PROFILE_TABLE_FIELDS = [
    ("customer_identity", "客户名字 & 国际号码"),
    ("customer_positioning", "客户定位"),
    ("customer_category", "当前客户分类"),
    ("logistics_background", "物流与采购背景"),
    ("product_preferences", "产品偏好画像"),
    ("order_history_and_notes", "历史订单与关键备注汇总"),
]

DATE_HEADING_PREFIX = "📅 最近聊天日期："


def load_env_file(env_path: Path) -> None:
    """加载 wa_crm/.env 环境变量文件。"""
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=env_path, override=False)
        return
    except ImportError:
        pass

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


load_env_file(BASE_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("notion_sync")


# ------------------------------------------------------------------------------
# 纯函数工具：ID 格式化 / 号码与名称标准化 / 标题构建 / Notion Block 构造
# ------------------------------------------------------------------------------
def normalize_notion_id(raw: str) -> str:
    """从原始 UUID、32 位无横杠 ID 或 Notion 页面 URL 中提取标准 UUID。"""
    if not raw:
        return ""
    # 匹配 URL 或文本中最后出现的 32 位十六进制 ID（允许带连字符）
    cleaned = raw.strip()
    m = re.search(
        r"([0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12})",
        cleaned,
    )
    if not m:
        return cleaned
    hex32 = m.group(1).replace("-", "").lower()
    return f"{hex32[0:8]}-{hex32[8:12]}-{hex32[12:16]}-{hex32[16:20]}-{hex32[20:32]}"


def normalize_phone(raw_phone: str) -> str:
    """标准化国际号码为 +<digits>，用于唯一去重主键。"""
    if not raw_phone:
        return ""
    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) < 7 or len(digits) > 15:
        return ""
    return f"+{digits}"


def normalize_name_key(name: str) -> str:
    """标准化客户姓名（去空白、小写），用于无号码时的降级去重匹配。"""
    return re.sub(r"\s+", " ", (name or "").strip()).lower()


def extract_title_parts(page_title: str) -> Tuple[str, str, str]:
    """
    解析规范标题 `【客户分类】客户名字 - 客户号码`
    返回 (category, name, phone_normalized)
    """
    title = (page_title or "").strip()
    category = ""
    rest = title

    m_cat = re.match(r"^【([^】]+)】\s*(.*)$", title)
    if m_cat:
        category = m_cat.group(1).strip()
        rest = m_cat.group(2).strip()

    # 提取末尾国际号码
    phone_match = re.search(
        r"(\+\d{1,3}[\s\-]?\(?\d{1,5}\)?(?:[\s\-]?\d{2,5}){2,5})\s*$",
        rest,
    )
    phone_norm = ""
    name_part = rest
    if phone_match:
        phone_norm = normalize_phone(phone_match.group(1))
        name_part = rest[: phone_match.start()].rstrip(" -—–|·").strip()
    elif " - " in rest:
        left, right = rest.rsplit(" - ", 1)
        cand_phone = normalize_phone(right)
        if cand_phone:
            phone_norm = cand_phone
            name_part = left.strip()

    return category, name_part, phone_norm


def format_customer_page_title(
    category: str,
    customer_name: str,
    phone_display: str,
) -> str:
    """生成严格符合规范的 Notion 文档标题：【最新客户分类】客户名字 - 客户号码。"""
    cat = category.strip() if category and category.strip() in VALID_CATEGORIES else "意向客户"
    name = (customer_name or "").strip() or "未知客户"
    phone = (phone_display or "").strip()
    if phone and name != phone:
        return f"【{cat}】{name} - {phone}"
    return f"【{cat}】{name}"


def make_rich_text(
    text: str,
    bold: bool = False,
    italic: bool = False,
    color: str = "default",
) -> List[Dict[str, Any]]:
    """
    将长文本安全切分为符合 Notion API 限制（单段 <= 2000 字符）的 rich_text 数组。
    """
    content = str(text or "").strip()
    if not content:
        content = "—"
    chunks: List[Dict[str, Any]] = []
    max_len = 1900
    for i in range(0, len(content), max_len):
        seg = content[i : i + max_len]
        item: Dict[str, Any] = {
            "type": "text",
            "text": {"content": seg},
        }
        if bold or italic or color != "default":
            item["annotations"] = {
                "bold": bold,
                "italic": italic,
                "color": color,
            }
        chunks.append(item)
    return chunks


def extract_plain_text_from_rich_text(rt_list: List[Dict[str, Any]]) -> str:
    """从 Notion rich_text 数组中还原纯文本。"""
    return "".join(seg.get("plain_text", "") for seg in (rt_list or [])).strip()


def build_profile_row_values(record: Dict[str, Any]) -> List[Tuple[str, str]]:
    """将 crm_updates.json 单条客户记录映射为区域 A 静态档案 6 行 (标签, 值)。"""
    profile = record.get("profile") or {}
    name = (record.get("customer_name") or "").strip() or "未知客户"
    phone = (record.get("phone") or "").strip() or "未获取号码"
    identity_val = f"{name} | {phone}" if name != phone else phone

    category = (record.get("category") or profile.get("customer_category") or "意向客户").strip()
    if category not in VALID_CATEGORIES:
        logger.warning("客户 %s 的分类 '%s' 不在八选一白名单内，将回退为 '意向客户'。", name, category)
        category = "意向客户"

    positioning = (
        profile.get("customer_positioning")
        or record.get("customer_positioning")
        or "待进一步确认"
    )
    logistics = (
        profile.get("logistics_background")
        or record.get("logistics_background")
        or "待进一步确认（货代/首次进口/目标市场未明确）"
    )
    preferences = (
        profile.get("product_preferences")
        or record.get("product_preferences")
        or "待进一步确认"
    )
    orders_notes = (
        profile.get("order_history_and_notes")
        or record.get("order_history_and_notes")
        or "暂无历史订单记录"
    )

    return [
        ("客户名字 & 国际号码", identity_val),
        ("客户定位", str(positioning).strip()),
        ("当前客户分类", category),
        ("物流与采购背景", str(logistics).strip()),
        ("产品偏好画像", str(preferences).strip()),
        ("历史订单与关键备注汇总", str(orders_notes).strip()),
    ]


def build_area_a_blocks(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """构造区域 A：顶部静态客户核心档案表格 + 分隔线（Divider）。"""
    rows_data = build_profile_row_values(record)
    table_children: List[Dict[str, Any]] = [
        {
            "object": "block",
            "type": "table_row",
            "table_row": {
                "cells": [
                    make_rich_text("档案维度", bold=True),
                    make_rich_text("客户核心信息（自动增量维护）", bold=True),
                ]
            },
        }
    ]
    for label, value in rows_data:
        table_children.append(
            {
                "object": "block",
                "type": "table_row",
                "table_row": {
                    "cells": [
                        make_rich_text(label, bold=True),
                        make_rich_text(value),
                    ]
                },
            }
        )

    return [
        {
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": make_rich_text("📋 客户核心静态档案"),
            },
        },
        {
            "object": "block",
            "type": "table",
            "table": {
                "table_width": 2,
                "has_column_header": True,
                "has_row_header": True,
                "children": table_children,
            },
        },
        {
            "object": "block",
            "type": "divider",
            "divider": {},
        },
    ]


def build_daily_update_blocks(record: Dict[str, Any], default_date: str) -> List[Dict[str, Any]]:
    """
    构造区域 B 单次最新沟通记录区块（将精准插入 Divider 正下方，实现倒序追加）。
    包含：
      - 日期标题（📅 最近聊天日期：YYYY-MM-DD）
      - 1. 本次沟通进度总结
      - 2. 下一步推进策略建议
      - 3. 下一步跟进文案（英文双版本 A / B）
      - 4. 三步连续跟进时间计划表
    """
    daily = record.get("daily_update") or {}
    chat_date = (daily.get("chat_date") or record.get("chat_date") or default_date).strip()
    summary = (daily.get("communication_summary") or "今日沟通记录已同步，暂无额外摘要。").strip()
    strategy = (daily.get("next_step_strategy") or "持续跟进客户采购需求与报价反馈。").strip()

    drafts = daily.get("follow_up_messages") or {}
    msg_a = (
        drafts.get("version_a_consultative")
        or drafts.get("version_a")
        or "Hi, thank you for reaching out today. Please let me know your preferred fragrance styles and bottle specifications so I can send tailored wholesale/OEM options."
    ).strip()
    msg_b = (
        drafts.get("version_b_direct")
        or drafts.get("version_b")
        or "Hi, our best-selling stock is moving fast this week. Let me know the quantity you need so we can lock in factory pricing and reserve stock for you."
    ).strip()

    plan = daily.get("follow_up_schedule") or []
    # 如果阶段二漏了推算日期，兜底自动按 +2/+5/+9 天生成
    if not isinstance(plan, list) or len(plan) == 0:
        base_d = dt.datetime.strptime(chat_date, "%Y-%m-%d").date()
        plan = [
            {
                "step": "第 1 次跟进",
                "date": (base_d + dt.timedelta(days=2)).strftime("%Y-%m-%d"),
                "action": "针对本次沟通报价、目录或物流方案进行直接回访确认。",
            },
            {
                "step": "第 2 次破冰",
                "date": (base_d + dt.timedelta(days=5)).strftime("%Y-%m-%d"),
                "action": "发送新品香型清单、现货实拍视频或同市场畅销案例二次触达。",
            },
            {
                "step": "第 3 次促单",
                "date": (base_d + dt.timedelta(days=9)).strftime("%Y-%m-%d"),
                "action": "结合工厂排期截止、原料波动或阶梯优惠进行临门一脚促单。",
            },
        ]

    blocks: List[Dict[str, Any]] = [
        {
            "object": "block",
            "type": "heading_2",
            "heading_2": {
                "rich_text": make_rich_text(f"{DATE_HEADING_PREFIX}{chat_date}"),
                "color": "blue_background",
            },
        },
        {
            "object": "block",
            "type": "heading_3",
            "heading_3": {
                "rich_text": make_rich_text("1. 本次沟通进度总结"),
            },
        },
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": make_rich_text(summary),
            },
        },
        {
            "object": "block",
            "type": "heading_3",
            "heading_3": {
                "rich_text": make_rich_text("2. 下一步推进策略建议"),
            },
        },
        {
            "object": "block",
            "type": "callout",
            "callout": {
                "icon": {"type": "emoji", "emoji": "💡"},
                "color": "yellow_background",
                "rich_text": make_rich_text(strategy),
            },
        },
        {
            "object": "block",
            "type": "heading_3",
            "heading_3": {
                "rich_text": make_rich_text("3. 下一步跟进文案（英文双版本，可直接复制发送）"),
            },
        },
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": make_rich_text("版本 A（专业顾问引导型）：", bold=True),
            },
        },
        {
            "object": "block",
            "type": "callout",
            "callout": {
                "icon": {"type": "emoji", "emoji": "💬"},
                "color": "gray_background",
                "rich_text": make_rich_text(msg_a),
            },
        },
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": make_rich_text("版本 B（直接催单推进型）：", bold=True),
            },
        },
        {
            "object": "block",
            "type": "callout",
            "callout": {
                "icon": {"type": "emoji", "emoji": "⚡"},
                "color": "orange_background",
                "rich_text": make_rich_text(msg_b),
            },
        },
        {
            "object": "block",
            "type": "heading_3",
            "heading_3": {
                "rich_text": make_rich_text("4. 三步连续跟进时间计划表"),
            },
        },
    ]

    for idx, item in enumerate(plan[:3], start=1):
        step_label = (item.get("step") or f"第 {idx} 次跟进").strip()
        step_date = (item.get("date") or "").strip()
        step_action = (item.get("action") or "").strip()
        prefix = f"{step_label}（{step_date}）：" if step_date else f"{step_label}："
        blocks.append(
            {
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {
                    "rich_text": make_rich_text(prefix, bold=True)
                    + make_rich_text(step_action),
                },
            }
        )

    # 使用浅灰色视觉分隔行区分不同日期记录（保留页面唯一真正的 Divider 块作为区域 A/B 锚点）
    blocks.append(
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": make_rich_text(
                    "────────────────────────────────────────",
                    color="gray",
                ),
            },
        }
    )

    return blocks


def send_macos_notification(title: str, message: str) -> None:
    """发送 macOS 原生通知提醒用户查看 Notion。"""
    safe_title = title.replace('"', '\\"')
    safe_msg = message.replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}" sound name "Glass"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    except Exception:
        pass


# ------------------------------------------------------------------------------
# Notion REST API 客户端（含限流保护、429 重试与分页）
# ------------------------------------------------------------------------------
class NotionClient:
    def __init__(self, token: str, throttle_sec: float = 0.36) -> None:
        self.token = token.strip()
        self.throttle_sec = throttle_sec
        self._last_req_ts = 0.0
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Notion-Version": NOTION_VERSION,
            }
        )

    def _request(
        self,
        method: str,
        endpoint: str,
        payload: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        max_retries: int = 4,
    ) -> Dict[str, Any]:
        url = f"{NOTION_API_BASE}{endpoint}"
        for attempt in range(max_retries):
            elapsed = time.time() - self._last_req_ts
            if elapsed < self.throttle_sec:
                time.sleep(self.throttle_sec - elapsed)
            self._last_req_ts = time.time()

            resp = self.session.request(
                method=method,
                url=url,
                json=payload,
                params=params,
                timeout=30,
            )
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", "1.5"))
                logger.warning("触发 Notion API 限流 (429)，等待 %.1f 秒后重试...", retry_after)
                time.sleep(retry_after + 0.3)
                continue
            if resp.status_code >= 500 and attempt < max_retries - 1:
                wait_s = 1.5 * (attempt + 1)
                logger.warning(
                    "Notion 服务端临时错误 (%d)，等待 %.1f 秒后重试...",
                    resp.status_code,
                    wait_s,
                )
                time.sleep(wait_s)
                continue
            if not resp.ok:
                raise RuntimeError(
                    f"Notion API 请求失败 [{method} {endpoint}] HTTP {resp.status_code}: {resp.text}"
                )
            return resp.json()

        raise RuntimeError(f"Notion API 重试多次后仍失败: {method} {endpoint}")

    def list_block_children(self, block_id: str) -> List[Dict[str, Any]]:
        """分页拉取指定页面或区块下的全部直接子 Block。"""
        results: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            params: Dict[str, Any] = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            data = self._request("GET", f"/blocks/{block_id}/children", params=params)
            results.extend(data.get("results") or [])
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
        return results

    def list_child_pages(self, parent_page_id: str) -> List[Dict[str, str]]:
        """获取父页面下所有直接子文档（返回 id 与 title）。"""
        blocks = self.list_block_children(parent_page_id)
        pages: List[Dict[str, str]] = []
        for blk in blocks:
            if blk.get("type") == "child_page" and not blk.get("archived"):
                pages.append(
                    {
                        "page_id": blk["id"],
                        "title": (blk.get("child_page") or {}).get("title", ""),
                    }
                )
        return pages

    def create_page(
        self,
        parent_page_id: str,
        title: str,
        children: List[Dict[str, Any]],
    ) -> str:
        """在父页面下新建客户专属文档，返回新 page_id。"""
        first_batch = children[:100]
        payload = {
            "parent": {"type": "page_id", "page_id": parent_page_id},
            "icon": {"type": "emoji", "emoji": "🧴"},
            "properties": {
                "title": {
                    "title": make_rich_text(title),
                }
            },
            "children": first_batch,
        }
        data = self._request("POST", "/pages", payload=payload)
        page_id = data["id"]

        # 若初始块数超过 100，继续分批追加
        if len(children) > 100:
            self.append_block_children(page_id, children[100:])
        return page_id

    def update_page_title(self, page_id: str, new_title: str) -> None:
        """覆盖刷新文档标题（例如更新【最新客户分类】标签）。"""
        payload = {
            "properties": {
                "title": {
                    "title": make_rich_text(new_title),
                }
            }
        }
        self._request("PATCH", f"/pages/{page_id}", payload=payload)

    def update_table_row(self, row_block_id: str, label: str, value: str) -> None:
        """原地更新区域 A 静态档案表格的某一行。"""
        payload = {
            "table_row": {
                "cells": [
                    make_rich_text(label, bold=True),
                    make_rich_text(value),
                ]
            }
        }
        self._request("PATCH", f"/blocks/{row_block_id}", payload=payload)

    def append_block_children(
        self,
        parent_block_id: str,
        children: List[Dict[str, Any]],
        after_block_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        向页面追加块；当指定 after_block_id（如 divider_id）时，
        Notion 会将新块精准插入到 after_block_id 的正下方（实现区域 B 倒序置顶）！
        """
        all_created: List[Dict[str, Any]] = []
        cursor_after = after_block_id

        for i in range(0, len(children), 100):
            batch = children[i : i + 100]
            payload: Dict[str, Any] = {"children": batch}
            if cursor_after:
                payload["after"] = cursor_after
            data = self._request("PATCH", f"/blocks/{parent_block_id}/children", payload=payload)
            created = data.get("results") or []
            all_created.extend(created)
            if cursor_after and created:
                cursor_after = created[-1]["id"]

        return all_created

    def delete_block(self, block_id: str) -> None:
        """删除（归档）指定 Block（用于同日重跑时替换当天重复块）。"""
        self._request("DELETE", f"/blocks/{block_id}")


# ------------------------------------------------------------------------------
# 客户检索去重 & 双区增量同步逻辑
# ------------------------------------------------------------------------------
def build_existing_page_index(
    child_pages: List[Dict[str, str]],
) -> Tuple[Dict[str, Dict[str, str]], Dict[str, Dict[str, str]]]:
    """
    为现有子页面建立双索引：
      1. phone_index: { phone_normalized -> page_info }（主索引）
      2. name_index:  { name_normalized  -> page_info }（无号码时的降级索引）
    """
    phone_index: Dict[str, Dict[str, str]] = {}
    name_index: Dict[str, Dict[str, str]] = {}

    for pg in child_pages:
        _, name_part, phone_norm = extract_title_parts(pg["title"])
        if phone_norm:
            phone_index[phone_norm] = pg
        if name_part:
            name_index[normalize_name_key(name_part)] = pg

    return phone_index, name_index


def find_existing_customer_page(
    phone_raw: str,
    customer_name: str,
    phone_index: Dict[str, Dict[str, str]],
    name_index: Dict[str, Dict[str, str]],
) -> Optional[Dict[str, str]]:
    """严格遵循去重规则：优先按国际号码匹配，无号码时退化为客户名字匹配。"""
    phone_norm = normalize_phone(phone_raw)
    if phone_norm and phone_norm in phone_index:
        return phone_index[phone_norm]

    if not phone_norm:
        name_key = normalize_name_key(customer_name)
        if name_key and name_key in name_index:
            return name_index[name_key]

    return None


def read_area_a_profile_from_page(
    client: NotionClient,
    page_id: str,
) -> Dict[str, str]:
    """读取已有客户文档顶部的区域 A 静态档案表格，供阶段二推理参考历史档案。"""
    top_blocks = client.list_block_children(page_id)
    table_id: Optional[str] = None
    for blk in top_blocks:
        if blk.get("type") == "divider":
            break
        if blk.get("type") == "table":
            table_id = blk["id"]
            break

    profile_map: Dict[str, str] = {}
    if not table_id:
        return profile_map

    rows = client.list_block_children(table_id)
    label_to_key = {label: key for key, label in PROFILE_TABLE_FIELDS}

    for row in rows:
        if row.get("type") != "table_row":
            continue
        cells = (row.get("table_row") or {}).get("cells") or []
        if len(cells) < 2:
            continue
        label = extract_plain_text_from_rich_text(cells[0])
        val = extract_plain_text_from_rich_text(cells[1])
        if label in label_to_key:
            profile_map[label_to_key[label]] = val

    return profile_map


def export_existing_profiles(
    client: NotionClient,
    parent_page_id: str,
    chats_file: Path,
    output_file: Path,
) -> Dict[str, Any]:
    """
    导出 Notion 中与今日聊天客户匹配的历史档案（区域 A），保存至 existing_profiles.json，
    使阶段二（Antigravity）能完整结合历史订单、货代背景与偏好画像做增量更新。
    """
    child_pages = client.list_child_pages(parent_page_id)
    phone_index, name_index = build_existing_page_index(child_pages)

    target_customers: List[Dict[str, str]] = []
    if chats_file.exists():
        chats_data = json.loads(chats_file.read_text(encoding="utf-8"))
        for ch in chats_data.get("chats") or []:
            target_customers.append(
                {
                    "customer_name": ch.get("customer_name") or "",
                    "phone": ch.get("phone_normalized") or ch.get("phone") or "",
                }
            )

    matched_profiles: List[Dict[str, Any]] = []
    seen_ids = set()

    if target_customers:
        for cust in target_customers:
            pg = find_existing_customer_page(
                cust["phone"], cust["customer_name"], phone_index, name_index
            )
            if not pg or pg["page_id"] in seen_ids:
                continue
            seen_ids.add(pg["page_id"])
            area_a = read_area_a_profile_from_page(client, pg["page_id"])
            matched_profiles.append(
                {
                    "page_id": pg["page_id"],
                    "current_title": pg["title"],
                    "phone_normalized": normalize_phone(cust["phone"]),
                    "customer_name": cust["customer_name"],
                    "existing_profile": area_a,
                }
            )
    else:
        # 若未提供 today_chats.json，则导出父页面下所有客户基础索引
        for pg in child_pages:
            cat, name_part, phone_norm = extract_title_parts(pg["title"])
            matched_profiles.append(
                {
                    "page_id": pg["page_id"],
                    "current_title": pg["title"],
                    "category": cat,
                    "customer_name": name_part,
                    "phone_normalized": phone_norm,
                }
            )

    payload = {
        "exported_at": dt.datetime.now().isoformat(timespec="seconds"),
        "parent_page_id": parent_page_id,
        "total_existing_pages": len(child_pages),
        "matched_count": len(matched_profiles),
        "profiles": matched_profiles,
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(
        "已导出 %d 位匹配老客户的历史档案至: %s（父页面总客户数: %d）",
        len(matched_profiles),
        output_file,
        len(child_pages),
    )
    return payload


def update_existing_customer_page(
    client: NotionClient,
    page_id: str,
    current_title: str,
    record: Dict[str, Any],
    default_date: str,
    overwrite_same_day: bool = True,
) -> None:
    """
    老客户增量更新：
    1. 刷新标题中的【最新客户分类】
    2. 原地 PATCH 更新区域 A 静态客户档案表格的 6 行内容
    3. 保留区域 B 全部历史记录不动，通过 after=divider_id 将最新日期记录置顶插入分隔线正下方
       （若当日重复运行且 overwrite_same_day=True，先移除同日旧块再插入最新内容）
    """
    new_title = format_customer_page_title(
        category=record.get("category") or "",
        customer_name=record.get("customer_name") or "",
        phone_display=record.get("phone") or "",
    )
    if new_title != current_title:
        logger.info("刷新客户文档标题: %s  ==>  %s", current_title, new_title)
        client.update_page_title(page_id, new_title)

    # 拉取页面顶级子块，定位区域 A 表格与区域 A/B 分隔线（第一个 divider）
    top_blocks = client.list_block_children(page_id)
    divider_idx: Optional[int] = None
    divider_id: Optional[str] = None
    table_id: Optional[str] = None

    for idx, blk in enumerate(top_blocks):
        btype = blk.get("type")
        if btype == "table" and divider_id is None and table_id is None:
            table_id = blk["id"]
        if btype == "divider" and divider_id is None:
            divider_idx = idx
            divider_id = blk["id"]
            break

    # 1. 更新区域 A 静态档案表格
    row_values = build_profile_row_values(record)
    if table_id:
        existing_rows = client.list_block_children(table_id)
        label_to_row_id: Dict[str, str] = {}
        for row in existing_rows:
            if row.get("type") != "table_row":
                continue
            cells = (row.get("table_row") or {}).get("cells") or []
            if cells:
                lbl = extract_plain_text_from_rich_text(cells[0])
                label_to_row_id[lbl] = row["id"]

        for label, val in row_values:
            if label in label_to_row_id:
                client.update_table_row(label_to_row_id[label], label, val)
            else:
                # 缺失行时补齐追加到表格尾部
                client.append_block_children(
                    table_id,
                    [
                        {
                            "object": "block",
                            "type": "table_row",
                            "table_row": {
                                "cells": [
                                    make_rich_text(label, bold=True),
                                    make_rich_text(val),
                                ]
                            },
                        }
                    ],
                )
    else:
        # 容错：若老页面被人工删除了表格/分隔线，则在顶部重建区域 A + 分隔线
        logger.warning("老客户文档 %s 缺少区域 A 静态表格，正在补建标准头部结构...", new_title)
        area_a = build_area_a_blocks(record)
        created = client.append_block_children(page_id, area_a)
        for blk in created:
            if blk.get("type") == "divider":
                divider_id = blk["id"]
        top_blocks = client.list_block_children(page_id)
        for idx, blk in enumerate(top_blocks):
            if blk.get("id") == divider_id:
                divider_idx = idx
                break

    # 2. 同日重跑幂等保护：若分隔线正下方第一条就是今天（同日期），清理同日旧块避免重复
    chat_date = (
        (record.get("daily_update") or {}).get("chat_date")
        or record.get("chat_date")
        or default_date
    ).strip()
    target_heading = f"{DATE_HEADING_PREFIX}{chat_date}"

    if overwrite_same_day and divider_idx is not None and divider_idx + 1 < len(top_blocks):
        first_after = top_blocks[divider_idx + 1]
        if first_after.get("type") == "heading_2":
            h2_text = extract_plain_text_from_rich_text(
                (first_after.get("heading_2") or {}).get("rich_text") or []
            )
            if h2_text == target_heading:
                logger.info("检测到 %s 已存在当日 (%s) 记录，正在原地刷新当日区块...", new_title, chat_date)
                blocks_to_delete: List[str] = [first_after["id"]]
                for blk in top_blocks[divider_idx + 2 :]:
                    if blk.get("type") == "heading_2":
                        next_h2 = extract_plain_text_from_rich_text(
                            (blk.get("heading_2") or {}).get("rich_text") or []
                        )
                        if next_h2.startswith(DATE_HEADING_PREFIX):
                            break
                    blocks_to_delete.append(blk["id"])
                for del_id in blocks_to_delete:
                    client.delete_block(del_id)

    # 3. 精准置顶插入区域 B 最新沟通区块（紧跟在 divider 正下方，历史记录纹丝不动）
    daily_blocks = build_daily_update_blocks(record, default_date=default_date)
    if divider_id:
        client.append_block_children(page_id, daily_blocks, after_block_id=divider_id)
    else:
        client.append_block_children(page_id, daily_blocks)


def sync_crm_updates(
    updates_file: Path,
    token: str,
    parent_page_id: str,
    dry_run: bool = False,
    overwrite_same_day: bool = True,
    notify: bool = True,
) -> Dict[str, int]:
    """主同步入口：读取 crm_updates.json -> 检索去重 -> 创建或增量更新 Notion 文档。"""
    if not updates_file.exists():
        raise FileNotFoundError(f"未找到阶段二输出文件: {updates_file}")

    raw_data = json.loads(updates_file.read_text(encoding="utf-8"))
    default_date = raw_data.get("analysis_date") or dt.date.today().strftime("%Y-%m-%d")
    customers = raw_data.get("customers") or []

    if not customers:
        logger.info("crm_updates.json 中今日无需要同步的客户记录。")
        if notify and not dry_run:
            send_macos_notification(
                "WhatsApp CRM 每日同步完成",
                f"{default_date} 今日无新增一对一客户聊天需要更新。",
            )
        return {"created": 0, "updated": 0, "failed": 0}

    if dry_run:
        logger.info("[DRY-RUN 模式] 开始校验 %d 条客户更新数据结构与 Notion Block 构造...", len(customers))
        for rec in customers:
            title = format_customer_page_title(
                rec.get("category") or "",
                rec.get("customer_name") or "",
                rec.get("phone") or "",
            )
            area_a = build_area_a_blocks(rec)
            area_b = build_daily_update_blocks(rec, default_date=default_date)
            logger.info(
                "  ✓ [模拟] 标题=%s | 区域A块数=%d | 区域B块数=%d",
                title,
                len(area_a),
                len(area_b),
            )
        return {"created": len(customers), "updated": 0, "failed": 0}

    if not token or "在此填入" in token:
        raise ValueError("请在 wa_crm/.env 中正确填写 NOTION_TOKEN！")
    if not parent_page_id or "在此填入" in parent_page_id:
        raise ValueError("请在 wa_crm/.env 中正确填写 NOTION_PARENT_PAGE_ID！")

    norm_parent_id = normalize_notion_id(parent_page_id)
    client = NotionClient(token=token)

    logger.info("正在拉取 Notion 父页面 (%s) 下的现有客户文档索引...", norm_parent_id)
    child_pages = client.list_child_pages(norm_parent_id)
    phone_index, name_index = build_existing_page_index(child_pages)
    logger.info("已索引现有客户文档 %d 篇。", len(child_pages))

    stats = {"created": 0, "updated": 0, "failed": 0}

    for rec in customers:
        cust_name = (rec.get("customer_name") or "").strip() or "未知客户"
        phone_raw = (rec.get("phone") or "").strip()
        try:
            existing = find_existing_customer_page(
                phone_raw, cust_name, phone_index, name_index
            )
            if existing:
                logger.info("命中老客户档案 -> 增量更新: %s", existing["title"])
                update_existing_customer_page(
                    client=client,
                    page_id=existing["page_id"],
                    current_title=existing["title"],
                    record=rec,
                    default_date=default_date,
                    overwrite_same_day=overwrite_same_day,
                )
                stats["updated"] += 1
            else:
                new_title = format_customer_page_title(
                    rec.get("category") or "", cust_name, phone_raw
                )
                logger.info("未命中历史档案 -> 新建客户文档: %s", new_title)
                full_blocks = build_area_a_blocks(rec) + build_daily_update_blocks(
                    rec, default_date=default_date
                )
                new_page_id = client.create_page(norm_parent_id, new_title, full_blocks)
                # 更新内存索引，防止同一批次出现重复号码/名字导致建两篇
                pg_info = {"page_id": new_page_id, "title": new_title}
                p_norm = normalize_phone(phone_raw)
                if p_norm:
                    phone_index[p_norm] = pg_info
                name_index[normalize_name_key(cust_name)] = pg_info
                stats["created"] += 1
        except Exception as exc:
            stats["failed"] += 1
            logger.error("同步客户 [%s | %s] 失败: %s", cust_name, phone_raw, exc)

    summary_msg = (
        f"{default_date} 同步完成：新建 {stats['created']} 份，"
        f"增量更新 {stats['updated']} 份，失败 {stats['failed']} 份。请前往 Notion 查看。"
    )
    logger.info("🎉 %s", summary_msg)
    if notify:
        send_macos_notification("外贸香水 WhatsApp CRM 已更新", summary_msg)

    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="阶段三：Notion 客户文档全自动去重与增量同步引擎"
    )
    parser.add_argument(
        "--updates-file",
        default=str(DEFAULT_UPDATES_FILE),
        help="阶段二输出的 crm_updates.json 路径",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("NOTION_TOKEN", ""),
        help="Notion Integration Token（默认读取 wa_crm/.env）",
    )
    parser.add_argument(
        "--parent-page-id",
        default=os.environ.get("NOTION_PARENT_PAGE_ID", ""),
        help="Notion 父页面 ID（默认读取 wa_crm/.env）",
    )
    parser.add_argument(
        "--export-profiles",
        action="store_true",
        help="仅导出 Notion 中匹配今日聊天客户的历史静态档案（供阶段二推理使用）",
    )
    parser.add_argument(
        "--chats-file",
        default=str(DEFAULT_CHATS_FILE),
        help="配合 --export-profiles 使用的 today_chats.json 路径",
    )
    parser.add_argument(
        "--profiles-output",
        default=str(DEFAULT_PROFILES_FILE),
        help="配合 --export-profiles 输出的 existing_profiles.json 路径",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="模拟运行，仅校验 JSON 结构与 Block 构造，不调用 Notion 网络 API",
    )
    parser.add_argument(
        "--keep-duplicate-date",
        action="store_true",
        help="同一天重复运行时保留旧块而不是原地替换",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="禁用完成后发送 macOS 系统通知",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        if args.export_profiles:
            if not args.token or "在此填入" in args.token:
                raise ValueError("请在 wa_crm/.env 中填写 NOTION_TOKEN 后再执行 --export-profiles")
            if not args.parent_page_id or "在此填入" in args.parent_page_id:
                raise ValueError("请在 wa_crm/.env 中填写 NOTION_PARENT_PAGE_ID 后再执行 --export-profiles")
            client = NotionClient(token=args.token)
            export_existing_profiles(
                client=client,
                parent_page_id=normalize_notion_id(args.parent_page_id),
                chats_file=Path(args.chats_file),
                output_file=Path(args.profiles_output),
            )
            return 0

        stats = sync_crm_updates(
            updates_file=Path(args.updates_file),
            token=args.token,
            parent_page_id=args.parent_page_id,
            dry_run=args.dry_run,
            overwrite_same_day=not args.keep_duplicate_date,
            notify=not args.no_notify,
        )
        return 0 if stats["failed"] == 0 else 2
    except Exception as exc:
        logger.error("notion_sync.py 执行失败: %s", exc)
        if not args.no_notify and not args.dry_run:
            send_macos_notification("Notion CRM 同步失败", str(exc)[:180])
        return 1


if __name__ == "__main__":
    sys.exit(main())
