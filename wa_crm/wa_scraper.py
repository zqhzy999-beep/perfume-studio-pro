#!/usr/bin/env python3
"""
阶段一：WhatsApp Web 本地全自动抓取脚本 (wa_scraper.py)
======================================================================
功能：
1. 通过 Playwright CDP 接管本地已登录的 Google Chrome（默认 http://127.0.0.1:9222）
2. 仅遍历当天有新消息的【一对一私人客户对话】，自动跳过群聊、社区、频道及自己
3. 兼容置顶聊天（Pinned）与 WhatsApp Web 虚拟滚动列表（#pane-side）
4. 逐一点击打开右侧 Contact Info（联系人信息）抽屉栏，提取完整【国际区号+电话号码】与【客户名字/昵称】
5. 提取当天完整聊天记录（含文本、引用回复及图片/文档/语音等媒体标记），保存为 today_chats.json
6. 全程只读、不发消息，内置防风控人类随机延时（Jitter）
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# ------------------------------------------------------------------------------
# 路径与环境配置加载
# ------------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
DEFAULT_OUTPUT = DATA_DIR / "today_chats.json"


def load_env_file(env_path: Path) -> None:
    """加载 wa_crm/.env（优先用 python-dotenv，缺失时降级为内置解析器）。"""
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
logger = logging.getLogger("wa_scraper")


# ------------------------------------------------------------------------------
# 纯函数工具（时间戳判定 / 国际号码提取与标准化 / 文本格式化）
# ------------------------------------------------------------------------------
TODAY_TIME_PATTERNS = [
    # 24 小时制：09:15, 16:59
    re.compile(r"^\d{1,2}:\d{2}$"),
    # 12 小时制（英文）：2:30 PM, 9:05 am, 2:30 p.m.
    re.compile(r"^\d{1,2}:\d{2}\s*[ap]\.?m\.?$", re.IGNORECASE),
    # 中文时段格式：上午9:05, 下午 2:30, 凌晨1:10, 中午12:05, 晚上8:20
    re.compile(r"^(上午|下午|凌晨|中午|晚上|清晨|傍晚)\s*\d{1,2}:\d{2}$"),
    # 刚刚 / Just now
    re.compile(r"^(刚刚|剛剛|just\s*now|now)$", re.IGNORECASE),
]

INTL_PHONE_RE = re.compile(
    r"(?<!\d)(\+\d{1,3}(?:[\s\-\u00a0]?\(?\d{1,5}\)?){2,5})(?!\d)"
)

GROUP_DRAWER_KEYWORDS = (
    "group info",
    "群组信息",
    "群組資訊",
    "community info",
    "社区信息",
    "社群資訊",
    "channel info",
    "频道信息",
    "頻道資訊",
    "exit group",
    "退出群组",
    "退出群組",
    "add member",
    "添加成员",
    "新增成員",
)

CONTACT_DRAWER_TITLES = (
    "contact info",
    "联系人信息",
    "聯絡人資訊",
    "business info",
    "商业信息",
    "商業資訊",
)

TODAY_DIVIDER_LABELS = {"today", "今天", "今日"}
SELF_CHAT_MARKERS = ("(you)", "(自己)", "(你)", "message yourself", "给自己发消息")


def is_today_timestamp(ts_text: str) -> bool:
    """判断 WhatsApp 左侧聊天列表的时间字符串是否为【今天】。"""
    if not ts_text:
        return False
    cleaned = ts_text.strip().replace("\u202f", " ").replace("\u00a0", " ")
    for pattern in TODAY_TIME_PATTERNS:
        if pattern.match(cleaned):
            return True
    return False


def normalize_phone(raw_phone: str) -> str:
    """标准化国际电话号码（仅保留前导 + 和数字），便于 Notion 去重匹配。"""
    if not raw_phone:
        return ""
    raw = raw_phone.strip()
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7 or len(digits) > 15:
        return ""
    return f"+{digits}" if has_plus else f"+{digits}"


def format_phone_display(raw_phone: str) -> str:
    """清理不可见空格，返回整洁可读的国际号码字符串。"""
    if not raw_phone:
        return ""
    cleaned = re.sub(r"[\u200e\u200f\u202a-\u202e\u00a0]+", " ", raw_phone)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def is_phone_like(text: str) -> bool:
    """判断字符串主体是否为电话号码。"""
    if not text:
        return False
    cleaned = format_phone_display(text)
    if not cleaned.startswith("+"):
        return False
    digits = re.sub(r"\D", "", cleaned)
    non_phone_chars = re.sub(r"[\d\+\-\s\(\)]", "", cleaned)
    return 7 <= len(digits) <= 15 and len(non_phone_chars) == 0


def extract_phone_and_name_from_drawer_lines(
    lines: List[str],
    fallback_title: str = "",
) -> Tuple[str, str, str, str]:
    """
    从右侧 Contact Info 抽屉栏的文本行中解析：
    返回 (customer_name, push_name, phone_display, phone_normalized)
    """
    cleaned_lines: List[str] = []
    for line in lines:
        s = re.sub(r"[\u200e\u200f\u202a-\u202e\u00a0]+", " ", line or "").strip()
        if s:
            cleaned_lines.append(s)

    phone_display = ""
    phone_normalized = ""
    push_name = ""
    saved_name = ""

    # 1. 提取国际区号 + 电话号码
    for line in cleaned_lines:
        match = INTL_PHONE_RE.search(line)
        if match:
            candidate = format_phone_display(match.group(1))
            norm = normalize_phone(candidate)
            if norm:
                phone_display = candidate
                phone_normalized = norm
                break

    # 若 fallback_title 本身是号码（未保存联系人），也做兜底提取
    if not phone_normalized and fallback_title:
        match = INTL_PHONE_RE.search(fallback_title)
        if match:
            candidate = format_phone_display(match.group(1))
            norm = normalize_phone(candidate)
            if norm:
                phone_display = candidate
                phone_normalized = norm

    # 2. 提取 PushName（WhatsApp 个人昵称，通常以 "~" 开头）
    for line in cleaned_lines:
        if line.startswith("~") and len(line) > 1:
            candidate = line.lstrip("~").strip()
            if candidate and not is_phone_like(candidate):
                push_name = candidate
                break

    # 3. 提取保存的联系人名字（排除抽屉标题、按钮文字、号码和 ~PushName）
    ignore_exact = {
        "contact info",
        "联系人信息",
        "聯絡人資訊",
        "business info",
        "商业信息",
        "商業資訊",
        "search",
        "搜索",
        "audio",
        "语音",
        "video",
        "视频",
        "about",
        "个性签名",
        "about and phone number",
        "个性签名和电话号码",
        "media, links and docs",
        "媒体、链接和文档",
        "starred messages",
        "星标消息",
        "mute notifications",
        "静音通知",
        "disappearing messages",
        "阅后即焚消息",
        "encryption",
        "加密",
        "business account",
        "商业帐号",
        "商业账号",
    }

    # 仅在抽屉顶部区域（前 10 行）寻找客户主名称
    for line in cleaned_lines[:10]:
        low = line.lower()
        if low in ignore_exact:
            continue
        if line.startswith("~"):
            continue
        if is_phone_like(line):
            continue
        if INTL_PHONE_RE.search(line) and len(re.sub(r"[\d\+\-\s\(\)]", "", line)) < 3:
            continue
        # 过滤在线状态/最后上线提示
        if low.startswith(("last seen", "online", "typing", "最后上线", "在线", "正在输入")):
            continue
        saved_name = line
        break

    # 4. 组合最终客户名字
    fb_clean = format_phone_display(fallback_title)
    if saved_name:
        customer_name = saved_name
    elif fb_clean and not is_phone_like(fb_clean):
        customer_name = fb_clean
    elif push_name:
        customer_name = push_name
    elif phone_display:
        customer_name = phone_display
    else:
        customer_name = fb_clean or "未知客户"

    return customer_name, push_name, phone_display, phone_normalized


def is_group_drawer(lines: List[str]) -> bool:
    """通过右侧抽屉栏内容判断是否为群聊/社区/频道。"""
    joined = "\n".join(lines[:30]).lower()
    for kw in GROUP_DRAWER_KEYWORDS:
        if kw in joined:
            return True
    # 检查类似 "Group · 12 members" / "群组 · 12 位成员"
    if re.search(r"\b(group|群组|群組)\s*[·•\-]\s*\d+", joined):
        return True
    if re.search(r"\b\d+\s*(members|participants|位成员|位成員)\b", joined):
        return True
    return False


def is_self_chat(title: str, drawer_lines: List[str]) -> bool:
    """判断是否为“给自己发消息”的备忘聊天。"""
    t_low = (title or "").lower()
    if any(m in t_low for m in SELF_CHAT_MARKERS):
        return True
    joined = " ".join(drawer_lines[:8]).lower()
    if any(m in joined for m in SELF_CHAT_MARKERS):
        return True
    return False


def build_transcript(messages: List[Dict[str, Any]]) -> str:
    """将结构化消息列表渲染为便于 Antigravity 阅读分析的对话文本。"""
    lines: List[str] = []
    for msg in messages:
        role = "客户" if msg.get("sender") == "customer" else "我方"
        t = msg.get("time") or ""
        prefix = f"[{t}] {role}" if t else role
        parts: List[str] = []
        if msg.get("quoted_text"):
            parts.append(f"(回复: {msg['quoted_text'][:80]})")
        if msg.get("media_tags"):
            parts.append(" ".join(msg["media_tags"]))
        if msg.get("text"):
            parts.append(msg["text"])
        body = " ".join(p for p in parts if p).strip() or "[空消息]"
        lines.append(f"{prefix}: {body}")
    return "\n".join(lines)


def send_macos_notification(title: str, message: str) -> None:
    """发送 macOS 原生系统通知。"""
    safe_title = title.replace('"', '\\"')
    safe_msg = message.replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}"'
    try:
        subprocess.run(["osascript", "-e", script], check=False, timeout=5)
    except Exception:
        pass


def human_sleep(min_s: float, max_s: float) -> None:
    """模拟人类操作节奏的随机延迟（防风控）。"""
    time.sleep(random.uniform(min_s, max_s))


# ------------------------------------------------------------------------------
# Playwright DOM 交互核心逻辑
# ------------------------------------------------------------------------------
def get_visible_sidebar_rows(page: Any) -> List[Dict[str, Any]]:
    """读取当前 #pane-side 视口内可见的聊天行（按屏幕 Y 坐标自上而下排序）。"""
    return page.evaluate(
        """() => {
            const pane = document.querySelector('#pane-side');
            if (!pane) return [];
            let rows = Array.from(pane.querySelectorAll('div[role="listitem"]'));
            if (rows.length === 0) {
                rows = Array.from(pane.querySelectorAll('div[role="row"]'));
            }
            const paneRect = pane.getBoundingClientRect();
            const results = [];

            for (const row of rows) {
                const rect = row.getBoundingClientRect();
                if (rect.height < 20 || rect.bottom < paneRect.top - 10 || rect.top > paneRect.bottom + 10) {
                    continue;
                }

                // 标题（联系人名或号码）
                const titleEl = row.querySelector('span[title][dir="auto"], span[dir="auto"][title]');
                const title = titleEl ? (titleEl.getAttribute('title') || titleEl.innerText || '').trim() : '';

                // 右上角时间戳
                let timeText = '';
                const textSpans = Array.from(row.querySelectorAll('div[role="gridcell"] > div > div:last-child, span, div'));
                for (const el of textSpans) {
                    if (el.children.length > 0) continue;
                    const txt = (el.innerText || '').trim();
                    if (!txt || txt.length > 20) continue;
                    if (/^(\\d{1,2}:\\d{2}(\\s*[ap]\\.?m\\.?)?|(上午|下午|凌晨|中午|晚上|清晨|傍晚)\\s*\\d{1,2}:\\d{2}|昨天|Yesterday|刚刚|Just now|\\d{4}[\\/\\-]\\d{1,2}[\\/\\-]\\d{1,2}|\\d{1,2}[\\/\\-]\\d{1,2}[\\/\\-]\\d{2,4}|星期[一二三四五六日天]|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)$/i.test(txt)) {
                        timeText = txt;
                        break;
                    }
                }

                const isPinned = Boolean(
                    row.querySelector('span[data-icon="pinned"], span[data-icon="pinned2"], span[data-icon="pin"]')
                );
                const isGroupHint = Boolean(
                    row.querySelector(
                        'span[data-icon="default-group"], span[data-icon="default-group-refreshed"], ' +
                        'span[data-icon="community-refreshed"], span[data-icon="newsletter-outline"], ' +
                        'span[data-icon="default-broadcast"]'
                    )
                );

                results.push({
                    title,
                    timeText,
                    isPinned,
                    isGroupHint,
                    top: rect.top,
                    clickX: rect.left + Math.min(rect.width * 0.45, 180),
                    clickY: rect.top + rect.height / 2,
                });
            }

            results.sort((a, b) => a.top - b.top);
            return results;
        }"""
    )


def get_main_header_info(page: Any) -> Dict[str, Any]:
    """读取当前打开的聊天窗口顶部 header 信息（用于快速识别群聊与确认切换成功）。"""
    return page.evaluate(
        """() => {
            const header = document.querySelector('#main header');
            if (!header) return { title: '', subtitle: '', headerClickX: 0, headerClickY: 0 };
            const titleEl = header.querySelector('span[title], div[role="button"] span[dir="auto"]');
            const title = titleEl ? (titleEl.getAttribute('title') || titleEl.innerText || '').trim() : '';
            const allText = (header.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean);
            const subtitle = allText.length > 1 ? allText.slice(1).join(' | ') : '';
            const target = titleEl || header.querySelector('div[role="button"]') || header;
            const rect = target.getBoundingClientRect();
            return {
                title,
                subtitle,
                headerClickX: rect.left + Math.max(rect.width / 2, 20),
                headerClickY: rect.top + rect.height / 2,
            };
        }"""
    )


def open_and_read_contact_drawer(
    page: Any,
    min_delay: float,
    max_delay: float,
) -> List[str]:
    """点击聊天顶部标题栏打开右侧 Contact Info 抽屉，读取文本行后关闭抽屉。"""
    header_info = get_main_header_info(page)
    if header_info["headerClickX"] <= 0:
        return []

    # 点击聊天顶部进入右侧抽屉
    page.mouse.click(header_info["headerClickX"], header_info["headerClickY"])
    human_sleep(max(0.7, min_delay * 0.6), max(1.5, max_delay * 0.6))

    # 读取右侧抽屉（位于 #main 右侧的第三栏）
    drawer_lines: List[str] = page.evaluate(
        """() => {
            const main = document.querySelector('#main');
            if (!main) return [];
            const mainRect = main.getBoundingClientRect();

            // 寻找位于 #main 右侧且高度大于 300px 的抽屉容器
            const candidates = Array.from(document.querySelectorAll('div, section, aside')).filter(el => {
                if (el.id === 'main' || el.id === 'pane-side' || el.contains(main)) return false;
                const r = el.getBoundingClientRect();
                return r.left >= mainRect.right - 20 && r.width >= 240 && r.height >= 300;
            });

            if (candidates.length === 0) return [];
            // 取包含文本最完整的外层抽屉容器
            candidates.sort((a, b) => (b.innerText || '').length - (a.innerText || '').length);
            const drawer = candidates[0];
            return (drawer.innerText || '')
                .split('\\n')
                .map(s => s.trim())
                .filter(Boolean);
        }"""
    )

    # 关闭右侧抽屉，保持界面干净
    closed = page.evaluate(
        """() => {
            const main = document.querySelector('#main');
            if (!main) return false;
            const mainRect = main.getBoundingClientRect();
            const btns = Array.from(document.querySelectorAll('button, div[role="button"]'));
            for (const b of btns) {
                const r = b.getBoundingClientRect();
                if (r.left < mainRect.right - 20 || r.top > 120) continue;
                const label = (b.getAttribute('aria-label') || '').toLowerCase();
                const hasX = Boolean(b.querySelector('span[data-icon="x"], span[data-icon="close"]'));
                if (hasX || label.includes('close') || label.includes('关闭') || label.includes('關閉')) {
                    b.click();
                    return true;
                }
            }
            return false;
        }"""
    )
    if not closed:
        page.keyboard.press("Escape")
    human_sleep(0.35, 0.75)

    return drawer_lines


def scroll_up_to_cover_today(page: Any, max_scrolls: int = 6) -> None:
    """在当前对话 #main 向上适度滚动，确保覆盖今天完整聊天记录。"""
    for _ in range(max_scrolls):
        state = page.evaluate(
            """() => {
                const main = document.querySelector('#main');
                if (!main) return { done: true };
                // 查找消息滚动容器
                const scrollers = Array.from(main.querySelectorAll('div')).filter(el => {
                    const style = window.getComputedStyle(el);
                    return (style.overflowY === 'auto' || style.overflowY === 'scroll') && el.scrollHeight > el.clientHeight + 20;
                });
                if (scrollers.length === 0) return { done: true };
                scrollers.sort((a, b) => b.clientHeight - a.clientHeight);
                const scroller = scrollers[0];

                // 检查是否已看到“今天/TODAY”或更早日期分隔条
                const texts = Array.from(scroller.querySelectorAll('span, div'))
                    .filter(el => el.children.length === 0)
                    .map(el => (el.innerText || '').trim().toLowerCase());
                const hasDateChip = texts.some(t =>
                    t === 'today' || t === '今天' || t === '今日' ||
                    t === 'yesterday' || t === '昨天' ||
                    /^\\d{4}[\\/\\-]\\d{1,2}[\\/\\-]\\d{1,2}$/.test(t) ||
                    /^\\d{1,2}[\\/\\-]\\d{1,2}[\\/\\-]\\d{2,4}$/.test(t)
                );

                if (hasDateChip || scroller.scrollTop <= 5) {
                    return { done: true };
                }
                scroller.scrollTop = Math.max(0, scroller.scrollTop - Math.floor(scroller.clientHeight * 0.85));
                return { done: false };
            }"""
        )
        if state.get("done"):
            break
        human_sleep(0.5, 1.0)


def extract_today_messages(page: Any, today_str: str) -> List[Dict[str, Any]]:
    """提取当前打开的对话中【今天】的所有消息（区分客户与我方，保留媒体与引用上下文）。"""
    raw_items: List[Dict[str, Any]] = page.evaluate(
        """() => {
            const main = document.querySelector('#main');
            if (!main) return [];

            // 遍历 #main 下按 DOM 顺序排列的日期分隔条与消息节点
            const rows = Array.from(main.querySelectorAll('div[role="row"], div.message-in, div.message-out'));
            const seenMsgNodes = new Set();
            const events = [];

            for (const row of rows) {
                // 判断是否为消息气泡或其外层 row
                let msgNode = null;
                if (row.classList.contains('message-in') || row.classList.contains('message-out')) {
                    msgNode = row;
                } else {
                    msgNode = row.querySelector('div.message-in, div.message-out');
                }

                if (msgNode) {
                    if (seenMsgNodes.has(msgNode)) continue;
                    seenMsgNodes.add(msgNode);

                    const sender = msgNode.classList.contains('message-in') ? 'customer' : 'me';
                    const copyable = msgNode.querySelector('[data-pre-plain-text]');
                    const prePlain = copyable ? (copyable.getAttribute('data-pre-plain-text') || '') : '';

                    // 提取引用回复内容
                    let quotedText = '';
                    const quoteEl = msgNode.querySelector('div[aria-label*="Quoted"], div[role="button"] span.quoted-mention');
                    if (quoteEl) {
                        quotedText = (quoteEl.innerText || '').trim();
                    }

                    // 提取正文
                    const textParts = Array.from(msgNode.querySelectorAll('span.selectable-text'))
                        .map(el => (el.innerText || '').trim())
                        .filter(Boolean);
                    const text = textParts.join('\\n').trim();

                    // 提取消息时间戳
                    let msgTime = '';
                    const timeMatch = prePlain.match(/\\[([^\\]]+)\\]/);
                    if (timeMatch) {
                        msgTime = timeMatch[1].trim();
                    } else {
                        const metaSpans = Array.from(msgNode.querySelectorAll('span[dir="auto"], div[data-testid="msg-meta"] span'));
                        for (let i = metaSpans.length - 1; i >= 0; i--) {
                            const t = (metaSpans[i].innerText || '').trim();
                            if (/^(\\d{1,2}:\\d{2}(\\s*[ap]\\.?m\\.?)?|(上午|下午|凌晨|中午|晚上)\\s*\\d{1,2}:\\d{2})$/i.test(t)) {
                                msgTime = t;
                                break;
                            }
                        }
                    }

                    // 检测媒体类型（图片/视频/文档/语音/贴纸/商品卡片）
                    const mediaTags = [];
                    if (msgNode.querySelector('img[src^="blob:"], div[aria-label*="Open picture"], div[aria-label*="打开图片"]')) {
                        mediaTags.push('[图片/Image]');
                    }
                    if (msgNode.querySelector('span[data-icon="video-pip"], span[data-icon="media-play"]')) {
                        mediaTags.push('[视频/Video]');
                    }
                    if (msgNode.querySelector('span[data-icon="audio-play"], span[data-icon="ptt-status"], button[aria-label*="Play voice"], button[aria-label*="播放语音"]')) {
                        mediaTags.push('[语音消息/Voice]');
                    }
                    if (msgNode.querySelector('span[data-icon="document"], span[data-icon="document-PDF"], span[data-icon="audio-download"], div[title$=".pdf"], div[title$=".xlsx"], div[title$=".docx"]')) {
                        const docTitleEl = msgNode.querySelector('span[title*="."], div[title*="."]');
                        const docName = docTitleEl ? (docTitleEl.getAttribute('title') || '').trim() : '';
                        mediaTags.push(docName ? `[文档/Document: ${docName}]` : '[文档/Document]');
                    }
                    if (msgNode.querySelector('img[alt][class*="sticker"], canvas[aria-label*="Sticker"]')) {
                        mediaTags.push('[贴纸/Sticker]');
                    }

                    events.push({
                        kind: 'message',
                        sender,
                        time: msgTime,
                        prePlain,
                        text,
                        quoted_text: quotedText,
                        media_tags: mediaTags,
                    });
                } else {
                    // 检查是否为日期分隔条
                    const txt = (row.innerText || '').trim();
                    if (txt && txt.length <= 28) {
                        const low = txt.toLowerCase();
                        const isDateChip =
                            low === 'today' || low === '今天' || low === '今日' ||
                            low === 'yesterday' || low === '昨天' ||
                            /^\\d{4}[\\/\\-]\\d{1,2}[\\/\\-]\\d{1,2}$/.test(txt) ||
                            /^\\d{1,2}[\\/\\-]\\d{1,2}[\\/\\-]\\d{2,4}$/.test(txt) ||
                            /^(monday|tuesday|wednesday|thursday|friday|saturday|sunday|星期[一二三四五六日天]|周[一二三四五六日天])$/i.test(txt) ||
                            /^\\d{4}年\\d{1,2}月\\d{1,2}日$/.test(txt);
                        if (isDateChip) {
                            events.push({ kind: 'date_divider', label: txt });
                        }
                    }
                }
            }
            return events;
        }"""
    )

    # 根据日期分隔条筛选出【今天】的消息
    has_today_divider = any(
        ev["kind"] == "date_divider" and ev["label"].strip().lower() in TODAY_DIVIDER_LABELS
        for ev in raw_items
    )

    today_msgs: List[Dict[str, Any]] = []
    if has_today_divider:
        in_today = False
        for ev in raw_items:
            if ev["kind"] == "date_divider":
                in_today = ev["label"].strip().lower() in TODAY_DIVIDER_LABELS
            elif ev["kind"] == "message" and in_today:
                today_msgs.append(
                    {
                        "sender": ev["sender"],
                        "time": ev["time"],
                        "text": ev["text"],
                        "quoted_text": ev["quoted_text"],
                        "media_tags": ev["media_tags"],
                    }
                )
    else:
        # 若没有出现“今天”分隔条（例如会话刚好全屏都是今天），过滤掉明显早于今天的日期分隔条之前的消息
        last_divider_idx = -1
        for idx, ev in enumerate(raw_items):
            if ev["kind"] == "date_divider":
                last_divider_idx = idx
        candidate_slice = raw_items[last_divider_idx + 1 :] if last_divider_idx >= 0 else raw_items

        today_dt = dt.datetime.strptime(today_str, "%Y-%m-%d").date()
        # 匹配 prePlain 中可能出现的当日日期格式（如 12/4/2026, 4/12/2026, 2026/12/4, 2026-12-04）
        today_tokens = {
            today_str,
            f"{today_dt.year}/{today_dt.month}/{today_dt.day}",
            f"{today_dt.year}/{today_dt.month:02d}/{today_dt.day:02d}",
            f"{today_dt.month}/{today_dt.day}/{today_dt.year}",
            f"{today_dt.day}/{today_dt.month}/{today_dt.year}",
            f"{today_dt.month:02d}/{today_dt.day:02d}/{today_dt.year}",
            f"{today_dt.day:02d}/{today_dt.month:02d}/{today_dt.year}",
        }
        for ev in candidate_slice:
            if ev["kind"] != "message":
                continue
            pre = ev.get("prePlain") or ""
            # 若 prePlain 带日期且明显不是今天则跳过；若无法判断（无日期）但左侧列表明确是今天则保留
            has_any_date = bool(re.search(r"\d{1,4}[/\-]\d{1,2}[/\-]\d{1,4}", pre))
            if has_any_date and not any(tok in pre for tok in today_tokens):
                continue
            today_msgs.append(
                {
                    "sender": ev["sender"],
                    "time": ev["time"],
                    "text": ev["text"],
                    "quoted_text": ev["quoted_text"],
                    "media_tags": ev["media_tags"],
                }
            )

    return today_msgs


def scroll_sidebar_down(page: Any) -> bool:
    """向下滚动 #pane-side 列表，返回是否还能继续滚动。"""
    return bool(
        page.evaluate(
            """() => {
                const pane = document.querySelector('#pane-side');
                if (!pane) return false;
                const before = pane.scrollTop;
                const step = Math.max(260, Math.floor(pane.clientHeight * 0.65));
                pane.scrollTop = before + step;
                return pane.scrollTop > before + 2;
            }"""
        )
    )


def reset_sidebar_to_top(page: Any) -> None:
    """将左侧聊天列表滚回顶部，确保从最新对话开始遍历。"""
    page.evaluate(
        """() => {
            const pane = document.querySelector('#pane-side');
            if (pane) pane.scrollTop = 0;
        }"""
    )


def scrape_whatsapp_today(
    cdp_url: str,
    output_path: Path,
    target_date: str,
    max_chats: int = 120,
    min_delay: float = 1.2,
    max_delay: float = 2.8,
) -> Dict[str, Any]:
    """主抓取流程：接管本地 Chrome -> 遍历今天的一对一对话 -> 输出 today_chats.json。"""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "未安装 playwright，请先执行: .venv/bin/pip install playwright requests python-dotenv"
        ) from exc

    logger.info("正在通过 CDP 连接本地 Chrome: %s", cdp_url)

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(cdp_url, timeout=15000)
        except Exception as exc:
            msg = (
                f"无法连接 Chrome 调试端口 ({cdp_url})。请先运行 "
                f"wa_crm/start_chrome_debug.command 启动持久化调试 Chrome。"
            )
            logger.error("%s 详情: %s", msg, exc)
            send_macos_notification("WhatsApp CRM 抓取失败", msg)
            raise RuntimeError(msg) from exc

        # 查找已打开的 WhatsApp Web 标签页
        page = None
        for ctx in browser.contexts:
            for tab in ctx.pages:
                if "web.whatsapp.com" in (tab.url or ""):
                    page = tab
                    break
            if page:
                break

        if page is None:
            ctx = browser.contexts[0] if browser.contexts else browser.new_context()
            page = ctx.new_page()
            logger.info("未检测到已打开的 WhatsApp Web 标签页，正在打开 https://web.whatsapp.com/ ...")
            page.goto("https://web.whatsapp.com/", wait_until="domcontentloaded", timeout=30000)

        # 等待聊天列表出现（最多 35 秒）
        try:
            page.wait_for_selector("#pane-side", timeout=35000)
        except Exception as exc:
            qr_visible = bool(
                page.query_selector('canvas[aria-label*="QR"], div[data-ref], canvas')
            )
            if qr_visible:
                msg = "WhatsApp Web 处于未登录扫码状态，请先在调试 Chrome 窗口中扫码登录。"
            else:
                msg = "WhatsApp Web 加载超时，未找到聊天列表 (#pane-side)。"
            logger.error(msg)
            send_macos_notification("WhatsApp CRM 需要登录", msg)
            raise RuntimeError(msg) from exc

        logger.info("WhatsApp Web 已就绪，开始扫描 %s 当天的一对一私人对话...", target_date)
        reset_sidebar_to_top(page)
        human_sleep(1.0, 1.8)

        visited_sidebar_keys: Set[Tuple[str, str]] = set()
        seen_customer_keys: Set[str] = set()
        collected_chats: List[Dict[str, Any]] = []
        consecutive_non_today = 0
        stop_scanning = False

        while not stop_scanning and len(collected_chats) < max_chats:
            rows = get_visible_sidebar_rows(page)
            if not rows:
                logger.warning("左侧聊天列表为空或尚未渲染完成。")
                break

            processed_any_in_view = False

            for row in rows:
                title = row.get("title") or ""
                time_text = row.get("timeText") or ""
                is_pinned = bool(row.get("isPinned"))
                is_group_hint = bool(row.get("isGroupHint"))

                row_key = (title, time_text)
                if not title or row_key in visited_sidebar_keys:
                    continue
                visited_sidebar_keys.add(row_key)
                processed_any_in_view = True

                # 1. 判断是否为今天的消息（兼容置顶聊天）
                if not is_today_timestamp(time_text):
                    if is_pinned:
                        logger.debug("跳过非今日的置顶会话: %s (%s)", title, time_text)
                        continue
                    consecutive_non_today += 1
                    logger.debug(
                        "非今日会话 (%d/3): %s (%s)", consecutive_non_today, title, time_text
                    )
                    if consecutive_non_today >= 3:
                        logger.info("已连续遇到 3 个非今日普通会话，结束左侧列表扫描。")
                        stop_scanning = True
                        break
                    continue

                consecutive_non_today = 0

                # 2. 快速过滤明显的群聊/频道/社区/自己
                if is_group_hint:
                    logger.info("跳过群聊/频道（图标识别）: %s", title)
                    continue
                if any(m in title.lower() for m in SELF_CHAT_MARKERS):
                    logger.info("跳过个人备忘会话: %s", title)
                    continue

                # 3. 模拟人类点击进入该会话
                logger.info("正在进入会话: %s (最后时间: %s)", title, time_text)
                page.mouse.click(row["clickX"], row["clickY"])
                human_sleep(min_delay, max_delay)

                # 4. 检查顶部 header，过滤群聊
                header_info = get_main_header_info(page)
                subtitle_low = (header_info.get("subtitle") or "").lower()
                if any(
                    kw in subtitle_low
                    for kw in ("group info", "群组信息", "群組資訊", "participants", "位成员")
                ):
                    logger.info("跳过群聊（顶部副标题识别）: %s", title)
                    continue

                # 5. 点击打开右侧 Contact Info 抽屉栏提取国际区号+号码和姓名
                drawer_lines = open_and_read_contact_drawer(page, min_delay, max_delay)
                if is_group_drawer(drawer_lines):
                    logger.info("跳过群聊/社区（右侧抽屉识别）: %s", title)
                    continue
                if is_self_chat(title, drawer_lines):
                    logger.info("跳过个人备忘会话（右侧抽屉识别）: %s", title)
                    continue

                customer_name, push_name, phone_display, phone_normalized = (
                    extract_phone_and_name_from_drawer_lines(
                        drawer_lines,
                        fallback_title=header_info.get("title") or title,
                    )
                )

                dedup_key = phone_normalized or customer_name.strip().lower()
                if dedup_key in seen_customer_keys:
                    logger.debug("客户已在本次抓取中处理过，跳过重复: %s", dedup_key)
                    continue
                seen_customer_keys.add(dedup_key)

                # 6. 向上适度滚动并提取当天完整聊天记录
                scroll_up_to_cover_today(page, max_scrolls=6)
                messages = extract_today_messages(page, target_date)

                if not messages:
                    logger.info(
                        "会话 %s (%s) 未提取到今日有效消息，跳过。",
                        customer_name,
                        phone_display or "无号码",
                    )
                    continue

                chat_record = {
                    "customer_name": customer_name,
                    "push_name": push_name,
                    "phone": phone_display,
                    "phone_normalized": phone_normalized,
                    "sidebar_title": title,
                    "last_message_time": time_text,
                    "message_count_today": len(messages),
                    "messages": messages,
                    "transcript": build_transcript(messages),
                }
                collected_chats.append(chat_record)
                logger.info(
                    "✅ 已抓取客户: %s | 号码: %s | 今日消息数: %d",
                    customer_name,
                    phone_display or "未获取到号码",
                    len(messages),
                )

                if len(collected_chats) >= max_chats:
                    logger.warning("已达到单次最大抓取会话上限 (%d)，停止扫描。", max_chats)
                    stop_scanning = True
                    break

            if stop_scanning:
                break

            # 滚动左侧聊天列表继续检查下方会话
            can_scroll_more = scroll_sidebar_down(page)
            if not can_scroll_more:
                logger.info("左侧聊天列表已滚动到底部，扫描结束。")
                break
            if not processed_any_in_view:
                human_sleep(0.5, 0.9)
            else:
                human_sleep(0.8, 1.5)

        # 注意：不要调用 browser.close()，避免关闭用户正在使用的调试 Chrome！

    payload = {
        "scrape_date": target_date,
        "scrape_timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "total_chats": len(collected_chats),
        "chats": collected_chats,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info("🎉 抓取完成！共抓取 %d 位一对一客户，已保存至: %s", len(collected_chats), output_path)
    return payload


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="阶段一：接管本地 Chrome WhatsApp Web 抓取今日一对一客户对话"
    )
    parser.add_argument(
        "--cdp-url",
        default=os.environ.get("CHROME_CDP_URL", "http://127.0.0.1:9222"),
        help="Chrome 远程调试 CDP 地址（默认 http://127.0.0.1:9222）",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="输出 JSON 路径（默认 wa_crm/data/today_chats.json）",
    )
    parser.add_argument(
        "--date",
        default=dt.date.today().strftime("%Y-%m-%d"),
        help="目标日期 YYYY-MM-DD（默认当天）",
    )
    parser.add_argument(
        "--max-chats",
        type=int,
        default=int(os.environ.get("WA_MAX_CHATS", "120")),
        help="最大抓取会话数上限",
    )
    parser.add_argument(
        "--min-delay",
        type=float,
        default=float(os.environ.get("WA_MIN_DELAY", "1.2")),
        help="防风控最小随机延时（秒）",
    )
    parser.add_argument(
        "--max-delay",
        type=float,
        default=float(os.environ.get("WA_MAX_DELAY", "2.8")),
        help="防风控最大随机延时（秒）",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        scrape_whatsapp_today(
            cdp_url=args.cdp_url,
            output_path=Path(args.output),
            target_date=args.date,
            max_chats=args.max_chats,
            min_delay=args.min_delay,
            max_delay=args.max_delay,
        )
        return 0
    except Exception as exc:
        logger.error("wa_scraper.py 执行异常: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
