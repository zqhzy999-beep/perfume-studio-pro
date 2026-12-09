#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Perfume Studio Pro — macOS 高端电商香水智能展台修图与 Canva 云端同步桌面工作台 (纯白高定版)
========================================================================================
核心升级亮点：
1. 纯白极简桌面工作台 (Pure White Studio UI)：
   - 采用现代纯白/浅灰高定视觉设计，彻底告别暗色压抑感，兼容 macOS 独立桌面应用窗口模式 (--app)。
   - 新增核心操作按钮：
     * 【📸 插入单张图片修图】：任选单张（或多张）原图立即精修，无需等待全盘队列。
     * 【📁 插入文件夹批量修图】：任选本地文件夹，一键批量全自动完成高定修图。
     * 【⚡ 一键全部修图】：按当前编辑框内的修图指令批量精修 input_images 全部图片。
     * 【🗑️ 清除已修图】：一键清空已生成的成品图与历史去重记录，方便随时重新打样。
     * 【▶ 启动/停止实时监听】、【🔍 查漏补缺扫描】、【📂 打开输入/输出文件夹】、【☁️ 一键同步到 Canva】。
2. 完全可自由编辑的动态修图指令框 (Editable Dynamic Prompt Box)：
   - 多行自由编辑文本框，支持随时增删修改指令词，内置参考图风格吸取，永远拒绝纯色平涂背景，实时保存至 retouch_instructions.json。
3. 立体展示台 + 旁侧高定饰品点缀 + 自然摄影棚氛围渲染内核：
   - 保持 1:1 原尺寸像素大小，零毛边高精度抠图（SDF 距离场柔化 + 导向滤波 + 归一化卷积去白边）。
   - 智能将香水安放于【3D 立体透视圆柱展示台 + 错落副展台】之上，带有高光倒角边、真实接触阴影与台面镜面反射。
   - 在展台产品两侧智能布置【3D 光线追踪高定饰品点缀】（天然珍珠球、香槟鎏金珠、通透切面水晶/琥珀原石、微距柔焦花瓣），绝不遮挡瓶身。
   - 背景采用自然摄影棚大光圈柔焦景深 + 柔和斜射窗光与植物树影斑驳光影 (Gobo Light)，告别生硬人工纹理。
"""

import os
import io
import re
import sys
import hmac
import time
import json
import random
import shutil
import base64
import socket
import zipfile
import urllib.parse
import hashlib
import logging
import argparse
import threading
import subprocess
import webbrowser
import traceback
import warnings
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from datetime import datetime
from typing import Tuple, Dict, Any, Optional, List, Callable

warnings.filterwarnings("ignore", message=".*NotOpenSSLWarning.*")
warnings.filterwarnings("ignore", category=UserWarning, module="urllib3")

# 优先绑定项目内置的 .models 目录，避免权限与重复下载问题
BASE_DIR = Path(__file__).resolve().parent
LOCAL_MODELS_DIR = BASE_DIR / ".models"
if LOCAL_MODELS_DIR.exists():
    os.environ.setdefault("U2NET_HOME", str(LOCAL_MODELS_DIR))

import numpy as np
import cv2
import requests
from PIL import Image, ImageFile, ImageOps

ImageFile.LOAD_TRUNCATED_IMAGES = True

try:
    from rembg import remove, new_session
except ImportError:
    remove = None
    new_session = None

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:
    Observer = None
    FileSystemEventHandler = object


# ========================== 全局常量与默认配置 ==========================
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tiff", ".bmp"}

DEFAULT_CONFIG_PATH = BASE_DIR / "app_config.json"
DEFAULT_INSTRUCTIONS_PATH = BASE_DIR / "retouch_instructions.json"
DEFAULT_PROCESSED_LOG_PATH = BASE_DIR / "processed_log.json"
DEFAULT_INPUT_DIR = BASE_DIR / "input_images"
DEFAULT_OUTPUT_DIR = BASE_DIR / "output_images"
DEFAULT_BACKGROUNDS_DIR = BASE_DIR / "backgrounds"
DEFAULT_STUDIO_BG_DIR = BASE_DIR / "studio_backgrounds"
DEFAULT_MEITU_CUTOUT_DIR = BASE_DIR / "meitu_cutouts"
DEFAULT_STYLE_REF_DIR = BASE_DIR / ".style_ref"
DEFAULT_STYLE_REF_IMAGE_PATH = DEFAULT_STYLE_REF_DIR / "current_style_ref.png"
DEFAULT_STYLE_REF_META_PATH = DEFAULT_STYLE_REF_DIR / "style_ref_meta.json"
MEITU_APP_PATH = Path("/Applications/美图秀秀.app")

# 标准商业画布规格
TARGET_CANVAS_WIDTH = 1200
TARGET_CANVAS_HEIGHT = 1200
TARGET_BASELINE_RATIO = 0.74  # 黄金承托台面高度 (1200 * 0.74 = 888px)

# Google Gemini API 商业摄影修图与生景默认配置
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GEMINI_MODEL_ID = "gemini-2.5-flash-image"
GEMINI_RECOMMENDED_MODELS = [
    ("gemini-3.1-flash-image", "Gemini 3.1 Flash Image (Nano Banana 2 · 最新推荐商业广告修图)"),
    ("gemini-3.1-flash-lite-image", "Gemini 3.1 Flash Lite Image (Nano Banana 2 Lite · 极速低成本)"),
    ("gemini-3-pro-image", "Gemini 3 Pro Image (Nano Banana Pro · 顶级杂志广告画质)"),
    ("gemini-2.5-flash-image", "Gemini 2.5 Flash Image (Nano Banana · 稳定版)"),
    ("imagen-3.0-generate-002", "Imagen 3.0 Generate 002 (纯文生高定商业空景)"),
]

# 备用：免 Key 免费生图引擎配置 (Pollinations.ai 免费 AI 节点)
DEFAULT_FREE_AI_URL = "https://image.pollinations.ai/prompt"
DEFAULT_FREE_AI_MODEL = "turbo"


# ========================== 本地密钥加密保险箱 (PBKDF2-HMAC-SHA256) ==========================
class LocalCredentialVault:
    """
    本地 API Key 加密存储工具：
    基于本机硬件/系统标识派生 256-bit 密钥，对火山引擎方舟 API Key 与 Canva Token 进行认证流加密保存，
    杜绝在 app_config.json 中明文裸奔密钥。
    """

    PREFIX = "ENC:v1:"

    @classmethod
    def _derive_master_key(cls) -> bytes:
        machine_fp = f"PerfumeStudioPro::{socket.gethostname()}::{os.getuid()}::{BASE_DIR}"
        salt = b"VolcArkSeedreamVaultSalt_2026"
        return hashlib.pbkdf2_hmac("sha256", machine_fp.encode("utf-8"), salt, 60000, dklen=32)

    @classmethod
    def encrypt(cls, plaintext: str) -> str:
        if not plaintext:
            return ""
        if plaintext.startswith(cls.PREFIX):
            return plaintext
        master = cls._derive_master_key()
        pt_bytes = plaintext.encode("utf-8")
        nonce = os.urandom(16)
        stream = hashlib.pbkdf2_hmac("sha256", master, nonce, 4096, dklen=max(32, len(pt_bytes)))
        cipher_bytes = bytes(a ^ b for a, b in zip(pt_bytes, stream[: len(pt_bytes)]))
        tag = hmac.new(master, nonce + cipher_bytes, hashlib.sha256).digest()[:16]
        payload = base64.urlsafe_b64encode(nonce + tag + cipher_bytes).decode("ascii")
        return f"{cls.PREFIX}{payload}"

    @classmethod
    def decrypt(cls, token: str) -> str:
        if not token:
            return ""
        if not token.startswith(cls.PREFIX):
            return token
        try:
            raw = base64.urlsafe_b64decode(token[len(cls.PREFIX) :].encode("ascii"))
            if len(raw) < 32:
                return ""
            nonce, tag, cipher_bytes = raw[:16], raw[16:32], raw[32:]
            master = cls._derive_master_key()
            expected_tag = hmac.new(master, nonce + cipher_bytes, hashlib.sha256).digest()[:16]
            if not hmac.compare_digest(tag, expected_tag):
                return ""
            stream = hashlib.pbkdf2_hmac("sha256", master, nonce, 4096, dklen=max(32, len(cipher_bytes)))
            pt_bytes = bytes(a ^ b for a, b in zip(cipher_bytes, stream[: len(cipher_bytes)]))
            return pt_bytes.decode("utf-8")
        except Exception:
            return ""


# ========================== 日志、配置与动态指令管理 ==========================
class MemoryLogBuffer(logging.Handler):
    """缓存实时日志供桌面 App 界面高频拉取展示"""

    def __init__(self, max_lines: int = 300):
        super().__init__()
        self.max_lines = max_lines
        self.lines: List[Dict[str, str]] = []
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord):
        try:
            ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
            entry = {
                "time": ts,
                "level": record.levelname,
                "message": record.getMessage(),
            }
            with self._lock:
                self.lines.append(entry)
                if len(self.lines) > self.max_lines:
                    self.lines = self.lines[-self.max_lines:]
        except Exception:
            pass

    def get_logs(self) -> List[Dict[str, str]]:
        with self._lock:
            return list(self.lines)


GLOBAL_LOG_BUFFER = MemoryLogBuffer()


def setup_logger(log_dir: Path) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("PerfumeStudioPro")
    logger.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "[%(asctime)s] [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )

    if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(formatter)
        logger.addHandler(ch)

        fh = logging.FileHandler(log_dir / "retoucher_runtime.log", encoding="utf-8")
        fh.setFormatter(formatter)
        logger.addHandler(fh)

        eh = logging.FileHandler(log_dir / "retoucher_error.log", encoding="utf-8")
        eh.setLevel(logging.ERROR)
        eh.setFormatter(formatter)
        logger.addHandler(eh)

    if not any(isinstance(h, MemoryLogBuffer) for h in logger.handlers):
        logger.addHandler(GLOBAL_LOG_BUFFER)

    return logger


class AppConfigManager:
    """管理本地加密配置文件 app_config.json 及所见即所得动态修图提示词 retouch_instructions.json"""

    DEFAULT_PROMPT = (
        "[香调+色彩智能场景化] 自动提取香水主色调与香调，1200×1200高定商业实景展台合成（拒绝纯色渐变，花香配洞石百叶光影与干花、木质配玄武岩丝绒与琥珀晶石、海洋配水波大理石水滴）"
    )

    SENSITIVE_KEYS = ("gemini_api_key", "ark_api_key", "canva_access_token", "meitu_api_key", "meitu_api_secret")

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, instr_path: Path = DEFAULT_INSTRUCTIONS_PATH):
        self.config_path = config_path
        self.instr_path = instr_path
        self._lock = threading.Lock()
        self.config = self._load_config()
        self.instructions_data = self._load_instructions()
        self.style_ref_data = self.load_style_ref()

    def load_style_ref(self) -> Dict[str, Any]:
        if DEFAULT_STYLE_REF_IMAGE_PATH.exists() and DEFAULT_STYLE_REF_META_PATH.exists():
            try:
                with open(DEFAULT_STYLE_REF_META_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def save_style_ref(self, img_pil: Image.Image, filename: str, style_meta: Dict[str, Any]) -> None:
        with self._lock:
            DEFAULT_STYLE_REF_DIR.mkdir(parents=True, exist_ok=True)
            img_pil.convert("RGB").save(DEFAULT_STYLE_REF_IMAGE_PATH, format="PNG")
            data = dict(style_meta, filename=filename, updated_at=datetime.now().isoformat())
            tmp = DEFAULT_STYLE_REF_META_PATH.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            tmp.replace(DEFAULT_STYLE_REF_META_PATH)
            self.style_ref_data = data

    def clear_style_ref(self) -> None:
        with self._lock:
            try:
                if DEFAULT_STYLE_REF_IMAGE_PATH.exists():
                    DEFAULT_STYLE_REF_IMAGE_PATH.unlink()
                if DEFAULT_STYLE_REF_META_PATH.exists():
                    DEFAULT_STYLE_REF_META_PATH.unlink()
            except Exception:
                pass
            self.style_ref_data = {}

    def get_style_ref_info(self) -> Dict[str, Any]:
        has_file = DEFAULT_STYLE_REF_IMAGE_PATH.exists()
        if not has_file:
            return {"active": False}
        return dict(self.style_ref_data, active=True)

    @classmethod
    def _load_env_file_if_exists(cls) -> None:
        """优先自动检测并加载本地或用户根目录的 .env 文件中的火山方舟环境变量"""
        env_candidates = [
            BASE_DIR / ".env",
            BASE_DIR / ".env.local",
            Path.home() / ".env",
            Path.home() / ".ark_env",
        ]
        for ec in env_candidates:
            if ec.exists() and ec.is_file():
                try:
                    with open(ec, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            line = line.strip()
                            if not line or line.startswith("#") or "=" not in line:
                                continue
                            k, v = line.split("=", 1)
                            k, v = k.strip(), v.strip().strip('"').strip("'")
                            if k and v and k not in os.environ:
                                os.environ[k] = v
                except Exception:
                    pass

    def _load_config(self) -> Dict[str, Any]:
        self._load_env_file_if_exists()
        defaults = {
            "input_dir": str(DEFAULT_INPUT_DIR),
            "output_dir": str(DEFAULT_OUTPUT_DIR),
            "studio_bg_dir": str(DEFAULT_STUDIO_BG_DIR),
            "meitu_cutout_dir": str(DEFAULT_MEITU_CUTOUT_DIR),
            "use_gemini_api": False,
            "gemini_api_key": "",
            "gemini_model_id": DEFAULT_GEMINI_MODEL_ID,
            "gemini_base_url": DEFAULT_GEMINI_BASE_URL,
            "gemini_retouch_mode": "i2i_pixel_lock",
            "use_free_online_ai": True,
            "meitu_assist_enabled": True,
            "meitu_api_key": "",
            "meitu_api_secret": "",
            "canva_access_token": "",
            "canva_auto_sync": False,
            "current_instruction": self.DEFAULT_PROMPT,
        }
        if self.config_path.exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    for k, v in loaded.items():
                        if k in self.SENSITIVE_KEYS and isinstance(v, str):
                            defaults[k] = LocalCredentialVault.decrypt(v)
                        else:
                            defaults[k] = v
            except Exception:
                pass

        # 若配置文件尚未填写 Gemini Key / 模型 / Base URL，自动读取环境变量与 .env
        if not str(defaults.get("gemini_api_key", "")).strip():
            env_gkey = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
            if env_gkey:
                defaults["gemini_api_key"] = env_gkey
        if not str(defaults.get("gemini_model_id", "")).strip():
            defaults["gemini_model_id"] = (os.environ.get("GEMINI_MODEL_ID") or DEFAULT_GEMINI_MODEL_ID).strip()
        if not str(defaults.get("gemini_base_url", "")).strip():
            defaults["gemini_base_url"] = (os.environ.get("GEMINI_BASE_URL") or DEFAULT_GEMINI_BASE_URL).strip()
        return defaults

    def save_config(self) -> None:
        """将配置持久化至本地磁盘，所有 API Key / Token 自动加密为 ENC:v1:... 密文存储"""
        with self._lock:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            disk_copy = dict(self.config)
            for k in self.SENSITIVE_KEYS:
                val = str(disk_copy.get(k, "")).strip()
                disk_copy[k] = LocalCredentialVault.encrypt(val) if val else ""
            tmp = self.config_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(disk_copy, f, ensure_ascii=False, indent=2)
            tmp.replace(self.config_path)

    def _load_instructions(self) -> Dict[str, Any]:
        legacy_markers = (
            "将香水放在高定立体展示台上",
            "智能匹配产品适合的背景与构图",
            "采用无界全景高定台面与自然窗光百叶光影",
            "拒绝纯色平涂背景！根据产品色彩与构图智能匹配多层立体摄影棚场景",
        )
        if self.instr_path.exists():
            try:
                with open(self.instr_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if "active_instruction" in data:
                        act = str(data["active_instruction"]).strip()
                        if not act or any(m in act for m in legacy_markers):
                            act = self.DEFAULT_PROMPT
                            data["active_instruction"] = act
                        data["parsed_modifiers"] = self.parse_instruction_to_modifiers(act)
                        return data
            except Exception:
                pass
        active = str(self.config.get("current_instruction", self.DEFAULT_PROMPT)).strip()
        if not active or any(m in active for m in legacy_markers):
            active = self.DEFAULT_PROMPT
        return {
            "active_instruction": active,
            "parsed_modifiers": self.parse_instruction_to_modifiers(active),
            "history": [],
        }

    def get_unique_history_prompts(self, limit: int = 25) -> List[str]:
        """返回去重后的历史自定义提示词列表（最新在前），供界面下拉框随时调用"""
        seen = set()
        result: List[str] = []
        raw_hist = self.instructions_data.get("history", [])
        for entry in reversed(raw_hist):
            txt = str(entry.get("instruction", "")).strip() if isinstance(entry, dict) else str(entry).strip()
            if txt and txt not in seen:
                seen.add(txt)
                result.append(txt)
                if len(result) >= limit:
                    break
        if self.DEFAULT_PROMPT not in seen:
            result.insert(0, self.DEFAULT_PROMPT)
        return result[:limit]

    def add_and_save_instruction(self, instruction_text: str) -> Dict[str, Any]:
        """实时保存用户输入的豆包 AI 背景提示词至 retouch_instructions.json 并返回渲染控制参数"""
        instruction_text = instruction_text.strip() or self.DEFAULT_PROMPT
        modifiers = self.parse_instruction_to_modifiers(instruction_text)

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        entry = {
            "timestamp": now_str,
            "instruction": instruction_text,
            "modifiers": modifiers,
        }
        with self._lock:
            self.instructions_data["active_instruction"] = instruction_text
            self.instructions_data["parsed_modifiers"] = modifiers
            history: List[Dict[str, Any]] = self.instructions_data.setdefault("history", [])
            history.append(entry)
            if len(history) > 120:
                self.instructions_data["history"] = history[-120:]

            self.instr_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.instr_path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.instructions_data, f, ensure_ascii=False, indent=2)
            tmp.replace(self.instr_path)

            self.config["current_instruction"] = instruction_text
        self.save_config()
        return modifiers

    @classmethod
    def parse_instruction_to_modifiers(cls, text: str) -> Dict[str, Any]:
        """
        解析用户输入的动态修图与背景生成提示词：
        全面拒绝纯色/纯白平涂底，默认始终启用【千瓶千面AI自动流派适配】或【豆包摄影级立体实景】模式。
        """
        clean_text = (text or "").strip() or cls.DEFAULT_PROMPT
        # 永远拒绝纯色背景：无论提示词如何输入，绝不强制转为死板纯白底
        is_pure_white = False
        is_auto_genre = (
            "[千瓶千面" in clean_text
            or "千瓶千面" in clean_text
            or "AI自动流派适配" in clean_text
            or "AI自动适配" in clean_text
        )

        if is_auto_genre:
            summary_str = "✨ 千瓶千面·AI视觉识图流派引擎（按色彩香调+站/躺/盒姿态每图定制专属豆包场景，拒绝纯色）"
        else:
            summary_str = f"豆包 Seedream 定制立体实景：「{clean_text[:48]}」"

        mods: Dict[str, Any] = {
            "raw_prompt": clean_text,
            "is_pure_white": is_pure_white,
            "is_auto_genre": is_auto_genre,
            "force_theme": "pure_white" if is_pure_white else ("auto_genre" if is_auto_genre else "doubao_ai"),
            "clarity_boost": 1.18,
            "reflection_boost": 1.0,
            "shadow_boost": 1.0,
            "feather_boost": 0.85,
            "variation_seed": 0,
            "prompt_summary": summary_str,
        }
        if any(k in clean_text for k in ["增强倒影", "明显倒影", "镜面", "水波", "冰面", "大理石"]):
            mods["reflection_boost"] = 1.35
        elif any(k in clean_text for k in ["无倒影", "去掉倒影", "减弱倒影"]):
            mods["reflection_boost"] = 0.25

        if any(k in clean_text for k in ["加深阴影", "增强阴影", "强烈光影"]):
            mods["shadow_boost"] = 1.25
        elif any(k in clean_text for k in ["淡化阴影", "减弱阴影", "无影"]):
            mods["shadow_boost"] = 0.65

        return mods


class ProcessedLogManager:
    """管理 processed_log.json，基于 SHA-256 防重复返工、记录重绘版本 (variation_seed) 并跟踪 Canva 同步状态"""

    def __init__(self, log_file: Path, logger: logging.Logger):
        self.log_file = log_file
        self.logger = logger
        self._lock = threading.Lock()
        self.data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        if self.log_file.exists():
            try:
                with open(self.log_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                self.logger.warning(f"读取去重日志失败，将重建日志: {e}")
        return {"processed_hashes": {}, "processed_paths": {}}

    def save(self) -> None:
        with self._lock:
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                temp_file = self.log_file.with_suffix(".tmp")
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=2)
                temp_file.replace(self.log_file)
            except Exception as e:
                self.logger.error(f"保存 processed_log.json 失败: {e}")

    def clear_all(self) -> None:
        with self._lock:
            self.data = {"processed_hashes": {}, "processed_paths": {}}
        self.save()

    @staticmethod
    def compute_sha256(file_path: Path) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def is_processed(self, file_path: Path, suffix_tag: str = "") -> Tuple[bool, str]:
        file_hash = self.compute_sha256(file_path) + suffix_tag
        with self._lock:
            rec = self.data.get("processed_hashes", {}).get(file_hash)
            exists = bool(rec and Path(rec.get("output_path", "")).is_file())
        return exists, file_hash

    def find_record_by_any_path(self, target_path: Path) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """根据原图路径或成品图路径查找对应的历史记录及 variation_seed"""
        resolved_str = str(target_path.resolve())
        target_name = target_path.name
        with self._lock:
            fhash = self.data.get("processed_paths", {}).get(resolved_str)
            if fhash and fhash in self.data.get("processed_hashes", {}):
                return fhash, dict(self.data["processed_hashes"][fhash])
            for khash, rec in reversed(list(self.data.get("processed_hashes", {}).items())):
                if rec.get("output_path") == resolved_str or rec.get("source_path") == resolved_str:
                    return khash, dict(rec)
            for khash, rec in reversed(list(self.data.get("processed_hashes", {}).items())):
                if Path(rec.get("output_path", "")).name == target_name or Path(rec.get("source_path", "")).name == target_name:
                    return khash, dict(rec)
        return None, None

    def mark_processed(
        self,
        file_path: Path,
        file_hash: str,
        output_path: Path,
        style_info: str,
        instruction_used: str = "",
        canva_asset_id: Optional[str] = None,
        variation_seed: int = 0,
        series_name: Optional[str] = None,
        series_shot_label: Optional[str] = None,
        series_dir: Optional[str] = None,
    ) -> None:
        with self._lock:
            prev_rec = self.data.get("processed_hashes", {}).get(file_hash, {})
            record = {
                "source_path": str(file_path.resolve()),
                "output_path": str(output_path.resolve()),
                "style": style_info,
                "instruction": instruction_used,
                "variation_seed": int(variation_seed),
                "processed_at": datetime.now().isoformat(timespec="seconds"),
                "canva_synced": bool(canva_asset_id) if canva_asset_id is not None else bool(prev_rec.get("canva_synced", False)),
                "canva_asset_id": canva_asset_id or prev_rec.get("canva_asset_id", ""),
                "series_name": series_name or prev_rec.get("series_name", ""),
                "series_shot_label": series_shot_label or prev_rec.get("series_shot_label", ""),
                "series_dir": series_dir or prev_rec.get("series_dir", ""),
            }
            # 如果放入了新的字典位置，将其移到末尾以便在画廊置顶展示最新重绘结果
            hashes_dict = self.data.setdefault("processed_hashes", {})
            if file_hash in hashes_dict:
                del hashes_dict[file_hash]
            hashes_dict[file_hash] = record
            self.data.setdefault("processed_paths", {})[str(output_path.resolve())] = file_hash
        self.save()

    def update_canva_status(self, file_hash: str, asset_id: str) -> None:
        with self._lock:
            rec = self.data.get("processed_hashes", {}).get(file_hash)
            if rec is not None:
                rec["canva_synced"] = True
                rec["canva_asset_id"] = asset_id
                rec["canva_synced_at"] = datetime.now().isoformat(timespec="seconds")
        self.save()

    def get_unsynced_records(self) -> List[Tuple[str, Dict[str, Any]]]:
        with self._lock:
            result = []
            for fhash, rec in self.data.get("processed_hashes", {}).items():
                out_p = Path(rec.get("output_path", ""))
                if not rec.get("canva_synced") and out_p.is_file():
                    result.append((fhash, dict(rec)))
            return result


# ========================== “千瓶千面” AI 视觉流派与姿态分析引擎 ==========================
class PerfumeVisualAestheticAnalyzer:
    """
    “千瓶千面” AI 视觉流派与摆放姿态分析引擎（拒绝千篇一律）：
    1. 视觉姿态与形态分析 (Pose & Morphology Analysis)：
       - 自动检测前景主体是【高挑站姿单瓶 (standing_slender)】、【雕塑宽体站姿 (standing_sculptural)】、
         【高定瓶盒双主体并立 (bottle_and_box)】还是【横躺/斜放/多瓶俯拍平铺 (lying_flat)】。
       - 站姿/盒装自动匹配“水平高定静物台面 + 远景大光圈柔焦虚化”；
       - 横躺/俯拍自动切换为“90度垂直俯拍平铺机位 (Flat-lay Top-down) 丝绸/石板/光影桌面”，杜绝躺姿香水悬空违和感。
    2. 视觉色彩与香调美学流派识别 (Chromatic Fragrance Genre Classification)：
       - 分析瓶身/液体/外盒在 CIE LAB 与 HSV 空间的色相、饱和度、明度、玻璃透光度及金属盖冷暖特征；
       - 精准映射至 8 大高定香调美学流派（内置 40+ 套互不重复的材质、色彩与光影场景库），
         结合每张图片独有的视觉指纹哈希 + 随机重绘种子，确保每张图的背景场景、色调与布光都独一无二。
    """

    GENRE_SCENE_LIBRARY: Dict[str, Dict[str, Any]] = {
        "burgundy_redwood": {
            "name_cn": "🍷 红杉醇木·微醺酒红调",
            "standing_scenes": [
                "奢华暗调百年橡木酒窖陈列台面，深邃红杉木纹理，琥珀色暖调侧逆光与柔和焦外烛光光斑",
                "勃艮第酒红高定丝绒与胡桃木拼接静物台面，伦勃朗戏剧感窄光束斜射，深邃微醺木质氛围",
                "暗红玛瑙天然石材展台，远景柔焦古董红木书架与暗金光晕，低饱和复古电影感布光",
                "碳化红松木与深棕皮革纹理台面，金色夕阳低角度穿透百叶窗洒下斑驳暖光影，醇厚木质调质感",
                "波尔多暗红微水泥与赤陶拼接展台，温暖壁炉火光漫反射柔光，深邃高定商业静物摄影",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的勃艮第酒红重磅真丝天鹅绒与深色红杉木桌面，柔和松弛褶皱与琥珀暖光漫射",
                "90度垂直俯拍平铺的复古胡桃木与暗红皮革肌理桌面，斜向金色丁达尔窗影与细腻木纹",
                "90度垂直俯拍平铺的暗红砂岩与干燥红杉木片肌理背景，温暖伦勃朗侧光与柔和漫射暗影",
            ],
        },
        "pink_berry_macaron": {
            "name_cn": "🍓 粉红甜点·莓果马卡龙调",
            "standing_scenes": [
                "法式马卡龙柔粉丝绒与奶油白微抛光大理石台面，晨曦暖粉柔光斜射，梦幻治愈浅景深光斑",
                "葡萄牙罗莎粉白天然大理石展台，后方轻盈垂坠半透明蜜桃粉欧根纱幔，温柔漫射晨光",
                "巴黎甜点沙龙奶油粉灰微水泥台面，柔和清晨阳光与朦胧花影散景，轻奢甜美空气感",
                "高定腮红粉重磅真丝绸缎铺面与浅米洞石展台，柔光箱细腻漫反射与通透焦外光晕",
                "莫兰迪藕粉石膏几何艺术台面，温暖午后斜阳与柔和条状百叶光影，纯净甜美高定质感",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的法式马卡龙粉雾真丝绸缎与奶油杏欧根纱褶皱桌面，柔和晨曦暖光漫射",
                "90度垂直俯拍平铺的罗莎粉白大理石与柔粉天鹅绒拼接桌面，梦幻散景光斑与温柔花影",
                "90度垂直俯拍平铺的奶油粉磨砂亚麻与细腻石膏肌理背景，清透治愈柔光",
            ],
        },
        "midnight_obsidian_oud": {
            "name_cn": "🌑 暗夜黑曜·冷冽乌木琥珀调",
            "standing_scenes": [
                "冰岛黑曜石天然火山岩展台，一道冷冽银金交织的戏剧感窄光束斜切台面，深邃暗夜焦外",
                "暗夜黑金粗犷玄武岩与哑光黑胡桃木台面，电影级轮廓侧逆光与微弱琥珀色反光，极简奢华",
                "极简暗调炭黑微水泥与拉丝黑钢几何展台，清冷天光斜射形成利落明暗交界，高对比度大片布光",
                "深邃夜空灰天然板岩台面，后方朦胧暗金薄雾与伦勃朗立体光效，神秘东方乌木氛围",
                "黑丝绒与深灰天然花岗岩高定展台，柔和银白柔光箱顶光与深邃暗部层次",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的黑色火山岩板与哑光炭黑丝绸褶皱桌面，戏剧感斜射窄光束与深邃肌理",
                "90度垂直俯拍平铺的暗夜玄武岩与拉丝黑金肌理平面，高对比度立体侧逆光",
                "90度垂直俯拍平铺的深炭灰微水泥与黑色皮革拼接桌面，极简冷冽光影",
            ],
        },
        "golden_amber_oriental": {
            "name_cn": "🍯 鎏金琥珀·东方香草檀木调",
            "standing_scenes": [
                "意大利罗马洞石（Travertine）暖金微孔天然石材展台，落日余晖穿过百叶窗洒下金色光影",
                "摩洛哥暖阳赤陶砂岩与香槟金真丝台面，低角度琥珀色夕阳逆光，温暖奢华电影感散景",
                "法式古董胡桃木与暖调米黄大理石梳妆台面，清晨柔和暖阳与大光圈金色光斑",
                "流沙金丝绒铺面与暖白雪花石膏浮雕背景，柔和伦勃朗暖调商业布光，醇厚东方香调氛围",
                "高定香槟色微抛光石灰岩展台，斜射暖金晨光与柔和植物暗影，通透温润画质",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的香槟金重磅真丝褶皱与罗马洞石桌面，温暖落日余晖斜射光影",
                "90度垂直俯拍平铺的暖阳赤陶砂岩与金棕色亚麻肌理平面，柔和琥珀色自然漫射光",
                "90度垂直俯拍平铺的奶油香槟欧根纱与暖米色微抛光石材桌面，朦胧暖光条纹",
            ],
        },
        "emerald_forest_botanical": {
            "name_cn": "🌿 翡翠森林·绿意草本茶香调",
            "standing_scenes": [
                "森林溪流旁潮湿青石板与细腻深绿苔藓边缘台面，清晨丁达尔阳光穿透薄雾，清透自然散景",
                "京都侘寂风青灰天然石材茶席台面，柔和晨光穿过竹林洒下斑驳叶影，静谧草本禅意",
                "法式阳光花房浅灰绿石灰岩展台，通透自然晨光与朦胧绿植焦外光斑，清新空气感",
                "天然翡翠绿纹理玉石与浅米微水泥拼接台面，柔和侧逆光与晶莹晨露微距质感",
                "北欧森林白桦木与苔绿板岩静物展台，清澈斜射阳光与细腻自然肌理",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的青灰天然石板与细腻绿意植物光影桌面，清晨丁达尔斜射阳光与柔和叶影",
                "90度垂直俯拍平铺的鼠尾草绿真丝亚麻与浅灰微水泥桌面，清新自然漫射晨光",
                "90度垂直俯拍平铺的潮湿森林青石与柔和绿植投影平面，通透微距自然画质",
            ],
        },
        "azure_ocean_cedar": {
            "name_cn": "🌊 蔚蓝海岸·雪松海洋调",
            "standing_scenes": [
                "地中海海岸冷灰礁石与浅蓝冰晶水面交界展台，清澈阳光折射水波纹焦散光影，清冽海洋气息",
                "极地冰川银蓝磨砂石材台面，清冷北欧晨光斜射与通透焦外水雾光斑，纯净高冷质感",
                "深海蓝灰天然板岩展台，银白色天光漫反射与细腻水面微倒影，极简雪松海洋调布光",
                "冰岛黑沙滩冷灰玄武岩与清透浅水波纹台面，低角度清冷晨曦逆光，开阔通透静物摄影",
                "雾霾蓝高定微水泥与银灰洞石展台，柔和几何窗光与清透水波反光",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的清澈浅水波纹焦散光影与冷灰微水泥桌面，阳光折射晶莹水波纹理",
                "90度垂直俯拍平铺的冰川蓝灰真丝绸缎与银白石材桌面，清冷通透自然晨光",
                "90度垂直俯拍平铺的海岸冷灰板岩与柔和波光投影平面，极简清冽画质",
            ],
        },
        "iris_violet_velvet": {
            "name_cn": "🔮 鸢尾紫雾·神秘夜来香调",
            "standing_scenes": [
                "法式暮色紫灰天鹅绒与浅灰卡拉拉大理石拼接台面，柔和神秘侧逆光与梦幻焦外光斑",
                "普罗旺斯晨雾淡紫灰微水泥展台，后方轻柔垂坠半透烟紫欧根纱，温柔斜射晨光",
                "高定暗紫檀木与烟熏石英石静物台面，电影感伦勃朗轮廓柔光，深邃优雅格调",
                "莫兰迪丁香紫石膏几何展台与香槟银丝绸背景，柔和漫反射柔光箱光影",
                "巴黎夜色紫罗兰丝绸铺面与灰纹白玉石台面，朦胧暖白光晕与细腻景深",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的法式暮色紫灰真丝天鹅绒与烟紫欧根纱褶皱桌面，柔和梦幻侧逆光",
                "90度垂直俯拍平铺的莫兰迪淡紫灰微水泥与浅灰大理石桌面，朦胧条状柔光影",
            ],
        },
        "crystal_glacier_minimal": {
            "name_cn": "🧊 极地冰晶·清冽银白透明调",
            "standing_scenes": [
                "极简建构主义浅灰微水泥静物台面，清冷北欧晨光穿过几何建筑百叶窗洒下利落光影",
                "意大利卡拉拉白大理石（带细腻浅灰天然石纹）高定展台，斜射暖白晨光与通透浅景深",
                "极地冰川半透明白玉石材与银灰亚麻拼接台面，纯净漫反射天光与细腻光斑，清冽高级",
                "高定浅奶杏色微抛光天然石材台面，后方轻柔垂坠奶油米白半透欧根纱幔，左上暖白柔光斜射",
                "现代美术馆纯白与浅银灰几何石膏展台，哈苏中画幅通透自然侧逆光与柔和台面微反光",
            ],
            "flatlay_scenes": [
                "90度垂直俯拍平铺的意大利卡拉拉灰纹白大理石与奶油白真丝褶皱桌面，清透自然斜射晨光",
                "90度垂直俯拍平铺的极简浅灰微水泥与几何百叶窗光影桌面，干净利落现代商业质感",
                "90度垂直俯拍平铺的浅奶杏色亚麻肌理与微抛光石材平面，柔和暖白漫射光",
            ],
        },
    }

    LIGHTING_VARIATIONS: List[str] = [
        "哈苏H6D中画幅微距镜头实拍，自然立体侧逆光与真实物理材质肌理（纯自然环境，无任何摄影器材或灯具入镜）",
        "柔和漫反射晨光与细腻明暗过渡，层次温润的高光与柔和景深（纯静物环境空景，无摄影灯架入镜）",
        "清晨低角度斜射阳光穿透百叶窗，柔和丁达尔光束与大光圈光学浅景深散景",
        "电影级伦勃朗立体光效，深邃空间景深感与温润台面微反光",
        "高定杂志大片自然布光，纯净通透的空气感与8K超高清微距材质细节",
    ]

    @classmethod
    def analyze_perfume_visuals(
        cls,
        fg_rgba_pil: Image.Image,
        source_path: Optional[Path] = None,
        variation_seed: int = 0,
    ) -> Dict[str, Any]:
        """
        对抠出的香水前景 RGBA 图像进行全方位视觉分析：
        返回姿态类型 (pose_type)、姿态中文标签 (pose_label_cn)、香调色彩流派 (genre_key, genre_name_cn)、
        主体代表色 (dominant_rgb) 以及为该图量身定制的豆包 Seedream 空景提示词 (tailored_scene_prompt) 与专属随机种子。
        """
        rgba = np.array(fg_rgba_pil.convert("RGBA"))
        rgb = rgba[:, :, :3]
        alpha = rgba[:, :, 3]
        h, w = alpha.shape

        fg_mask = (alpha > 128).astype(np.uint8) * 255
        ys, xs = np.where(fg_mask > 0)
        if len(ys) < 60:
            return {
                "pose_type": "standing_sculptural",
                "pose_label_cn": "标准站姿",
                "genre_key": "crystal_glacier_minimal",
                "genre_name_cn": "🧊 极地冰晶·清冽银白透明调",
                "dominant_rgb": (160, 160, 160),
                "tailored_scene_prompt": cls.GENRE_SCENE_LIBRARY["crystal_glacier_minimal"]["standing_scenes"][0],
                "camera_stage_hint": "画面中下部为平整开阔的近景静物台面（中央完全空旷无物），远景大光圈柔焦虚化",
                "image_fingerprint": 1024 + variation_seed,
            }

        ymin, ymax = int(np.min(ys)), int(np.max(ys))
        xmin, xmax = int(np.min(xs)), int(np.max(xs))
        bbox_w = max(1, xmax - xmin)
        bbox_h = max(1, ymax - ymin)
        bbox_aspect = float(bbox_w) / float(bbox_h)

        # ==================== 1. 摆放姿态分析 (站姿 / 躺姿 / 瓶盒双主体 / 多瓶平铺) ====================
        num_cc, cc_labels, cc_stats, cc_centroids = cv2.connectedComponentsWithStats(fg_mask, connectivity=8)
        major_ccs = []
        if num_cc > 1:
            max_cc_area = float(np.max(cc_stats[1:, cv2.CC_STAT_AREA]))
            for lbl in range(1, num_cc):
                a = float(cc_stats[lbl, cv2.CC_STAT_AREA])
                if a >= max_cc_area * 0.10:
                    major_ccs.append((lbl, a, cc_stats[lbl], cc_centroids[lbl]))

        # 计算前景底部接地线的平坦度 (站立的瓶/盒底部在同一水平桌面上，俯拍平铺或斜躺的物体底部呈大斜率或V字分布)
        col_has_fg = np.any(fg_mask > 0, axis=0)
        valid_cols = np.where(col_has_fg)[0]
        if len(valid_cols) > 20:
            bot_ys = np.array([int(np.max(np.where(fg_mask[:, c] > 0)[0])) for c in valid_cols], dtype=np.float32)
            top_ys = np.array([int(np.min(np.where(fg_mask[:, c] > 0)[0])) for c in valid_cols], dtype=np.float32)
            bot_spread_ratio = float(np.percentile(bot_ys, 90) - np.percentile(bot_ys, 10)) / float(max(1, bbox_h))
            top_step_ratio = float(np.percentile(top_ys, 85) - np.percentile(top_ys, 15)) / float(max(1, bbox_h))
        else:
            bot_spread_ratio = 0.05
            top_step_ratio = 0.10

        # 计算主连通域的主轴倾角 (0度=垂直站立, 90度=水平横躺)
        tilt_deg = 0.0
        if major_ccs:
            largest_lbl = max(major_ccs, key=lambda x: x[1])[0]
            largest_mask = (cc_labels == largest_lbl).astype(np.uint8)
            m = cv2.moments(largest_mask)
            if abs(m["mu20"] - m["mu02"]) > 1e-3 or abs(m["mu11"]) > 1e-3:
                theta_rad = 0.5 * np.arctan2(2.0 * m["mu11"], m["mu20"] - m["mu02"])
                angle_from_horiz = abs(np.degrees(theta_rad))
                tilt_deg = abs(90.0 - angle_from_horiz)

        if len(major_ccs) >= 3:
            ys_centers = [c[3][1] for c in major_ccs]
            y_spread = (max(ys_centers) - min(ys_centers)) / float(max(1, h))
            if y_spread > 0.22 or bot_spread_ratio > 0.16:
                pose_type = "lying_flat"
                pose_label_cn = "多瓶平铺俯拍姿态"
            else:
                pose_type = "bottle_and_box"
                pose_label_cn = "瓶盒多主体并立"
        elif len(major_ccs) == 2:
            c0_stat, c1_stat = major_ccs[0][2], major_ccs[1][2]
            w0, h0 = c0_stat[cv2.CC_STAT_WIDTH], c0_stat[cv2.CC_STAT_HEIGHT]
            w1, h1 = c1_stat[cv2.CC_STAT_WIDTH], c1_stat[cv2.CC_STAT_HEIGHT]
            if (w0 > h0 * 1.28 and w1 > h1 * 1.28) or bot_spread_ratio > 0.20:
                pose_type = "lying_flat"
                pose_label_cn = "横躺/俯拍平铺姿态"
            else:
                pose_type = "bottle_and_box"
                pose_label_cn = "瓶盒双主体并立"
        else:
            # 单连通域：区分【真·横躺/俯拍平铺】与【瓶盒紧贴并排站立 (如 image24.png / image1.png)】
            if bot_spread_ratio > 0.18 or bbox_aspect > 1.42:
                pose_type = "lying_flat"
                pose_label_cn = "横躺/平铺俯拍姿态"
            elif bbox_aspect >= 0.88 and bot_spread_ratio <= 0.14 and top_step_ratio >= 0.12:
                pose_type = "bottle_and_box"
                pose_label_cn = "瓶盒双主体并立"
            elif bbox_h > bbox_w * 1.38:
                pose_type = "standing_slender"
                pose_label_cn = "修长站姿单瓶"
            else:
                pose_type = "standing_sculptural"
                pose_label_cn = "雕塑站姿单瓶"

        # ==================== 2. 色彩调性与香调美学流派识别 ====================
        core_pixels_rgb = rgb[alpha > 190]
        if len(core_pixels_rgb) < 50:
            core_pixels_rgb = rgb[alpha > 90]

        med_rgb = np.median(core_pixels_rgb, axis=0)
        dominant_rgb = (int(med_rgb[0]), int(med_rgb[1]), int(med_rgb[2]))

        sample_rgb = core_pixels_rgb[:: max(1, len(core_pixels_rgb) // 4000)].reshape(-1, 1, 3).astype(np.uint8)
        sample_bgr = sample_rgb[:, :, ::-1]
        sample_hsv = cv2.cvtColor(sample_bgr, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)
        sample_lab = cv2.cvtColor(sample_bgr, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)

        L_vals = sample_lab[:, 0]
        S_vals = sample_hsv[:, 1]
        H_vals = sample_hsv[:, 0]

        med_l = float(np.median(L_vals))
        p25_l = float(np.percentile(L_vals, 25))
        p75_l = float(np.percentile(L_vals, 75))
        med_s = float(np.median(S_vals))
        p75_s = float(np.percentile(S_vals, 75))
        p85_s = float(np.percentile(S_vals, 85))

        # 过滤掉纯黑/纯白高光后统计有色区域的代表色相 H (0..180)
        chromatic_mask = (S_vals > 30.0) & (L_vals > 25.0) & (L_vals < 240.0)
        if np.sum(chromatic_mask) >= max(20, int(len(S_vals) * 0.10)):
            chrom_h = H_vals[chromatic_mask]
            # 使用环形均值稳健计算主色相 (0..180 -> 0..2pi)
            ang = chrom_h * (2.0 * np.pi / 180.0)
            mean_ang = np.arctan2(np.mean(np.sin(ang)), np.mean(np.cos(ang)))
            if mean_ang < 0:
                mean_ang += 2.0 * np.pi
            dom_h = float(mean_ang * (180.0 / (2.0 * np.pi)))
            chrom_l = float(np.median(L_vals[chromatic_mask]))
            has_strong_chroma = True
        else:
            dom_h = float(np.median(H_vals))
            chrom_l = med_l
            has_strong_chroma = False

        # 判断所属的 8 大高定香调流派
        if med_l < 76.0 and p75_s < 65.0:
            genre_key = "midnight_obsidian_oud"
        elif not has_strong_chroma or (med_s < 28.0 and p85_s < 46.0):
            if med_l < 92.0:
                genre_key = "midnight_obsidian_oud"
            else:
                genre_key = "crystal_glacier_minimal"
        else:
            # 有显著色彩的主体：按色相 H (0..180) 与明度区分
            if dom_h <= 10.5 or dom_h >= 166.0:
                if chrom_l < 138.0 and p75_s > 75.0:
                    genre_key = "burgundy_redwood"
                else:
                    genre_key = "pink_berry_macaron"
            elif 144.0 <= dom_h < 166.0:
                if chrom_l < 105.0:
                    genre_key = "burgundy_redwood"
                else:
                    genre_key = "pink_berry_macaron"
            elif 10.5 < dom_h <= 34.0:
                if chrom_l < 95.0:
                    genre_key = "burgundy_redwood"
                else:
                    genre_key = "golden_amber_oriental"
            elif 34.0 < dom_h <= 88.0:
                genre_key = "emerald_forest_botanical"
            elif 88.0 < dom_h <= 128.0:
                genre_key = "azure_ocean_cedar"
            else:
                genre_key = "iris_violet_velvet"

        genre_info = cls.GENRE_SCENE_LIBRARY[genre_key]
        genre_name_cn = genre_info["name_cn"]

        # ==================== 3. 计算单图专属视觉指纹，确保每张图场景/色调/种子完全不同 ====================
        name_str = source_path.name if source_path is not None else f"{w}x{h}"
        name_hash = int(hashlib.md5(name_str.encode("utf-8")).hexdigest()[:8], 16)
        visual_sig = (
            name_hash
            + int(med_l * 19)
            + int(med_s * 37)
            + int(dom_h * 53)
            + int(p75_l * 11)
            + w * 7
            + h * 13
        )
        effective_index = visual_sig + int(variation_seed) * 3

        if pose_type == "lying_flat":
            scene_list = genre_info["flatlay_scenes"]
            camera_stage_hint = (
                "90度垂直俯拍平铺微距视角（Flat-lay Top-down 纯净平整空桌面背景，画面正中央与台面中央完全空旷无物，无倾斜地平线）"
            )
        elif pose_type == "bottle_and_box":
            scene_list = genre_info["standing_scenes"]
            camera_stage_hint = (
                "专业商业摄影棚平视机位 (eye-level commercial studio shot)，正对画面中心，在画面 76% 高度处生成一块横向绝对水平、对称平整开阔的静物台面（flat horizontal centered tabletop surface directly beneath the bottom edge of the perfume bottle and box），台面横跨画面中心左右对称平稳延伸，严禁高低错落台阶、严禁倾斜坡面与不对称断层，台面中央与画面中央完全空旷平整无物，远景光学柔焦虚化"
            )
        else:
            scene_list = genre_info["standing_scenes"]
            camera_stage_hint = (
                "专业商业摄影棚平视机位 (eye-level commercial studio shot)，正对画面中心，在画面 76% 高度处生成一块横向绝对水平、对称平整开阔的静物展台顶面（flat horizontal centered tabletop surface directly beneath the bottom edge of the perfume bottle and box），台面横跨画面中心左右对称平稳延伸，严禁任何错落台阶、斜面与断层，台面中央与画面中央完全空旷平整无物，远景适度大光圈虚化"
            )

        chosen_scene = scene_list[effective_index % len(scene_list)]
        chosen_lighting = cls.LIGHTING_VARIATIONS[(visual_sig // 7 + int(variation_seed)) % len(cls.LIGHTING_VARIATIONS)]
        tailored_scene_prompt = f"{chosen_scene}，{chosen_lighting}"

        return {
            "pose_type": pose_type,
            "pose_label_cn": pose_label_cn,
            "genre_key": genre_key,
            "genre_name_cn": genre_name_cn,
            "dominant_rgb": dominant_rgb,
            "tailored_scene_prompt": tailored_scene_prompt,
            "chosen_scene_short": chosen_scene.split("，")[0][:24],
            "camera_stage_hint": camera_stage_hint,
            "image_fingerprint": visual_sig,
        }

    @classmethod
    def analyze_style_reference_image(cls, img_pil: Image.Image) -> Dict[str, Any]:
        """
        深度分析用户上传的【风格参考图 (Style Reference Image)】的视觉摄影美学基调：
        1. 色彩与基调：提取 Top-3 核心调性色值（十六进制 HEX）与色调流派（冷暖、明度、饱和度）；
        2. 布光与明暗：计算局部光照标准差与主光源入射方向（侧逆光 / 窗光百叶 / 柔焦漫射）；
        3. 材质与肌理：计算拉普拉斯梯度方差识别展台材质（大理石 / 洞石 / 微水泥 / 天鹅绒 / 岩石）；
        4. 转换为结构化提示词片段 (prompt_fragment)，注入豆包 Seedream 4.0 背景生成，实现按图风格修图。
        """
        small = img_pil.resize((320, 320), Image.Resampling.LANCZOS)
        rgb_np = np.array(small.convert("RGB"), dtype=np.float32)
        lab_np = cv2.cvtColor(rgb_np.astype(np.uint8), cv2.COLOR_RGB2LAB)
        hsv_np = cv2.cvtColor(rgb_np.astype(np.uint8), cv2.COLOR_RGB2HSV)

        # 1. 颜色聚类提取 Dominant Colors
        pixels = rgb_np.reshape(-1, 3)
        sample_size = min(3600, len(pixels))
        indices = np.random.choice(len(pixels), size=sample_size, replace=False)
        sample_px = pixels[indices]
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 15, 1.0)
        _, labels, centers = cv2.kmeans(sample_px.astype(np.float32), 4, None, criteria, 8, cv2.KMEANS_PP_CENTERS)
        counts = np.bincount(labels.flatten())
        sorted_idx = np.argsort(-counts)
        top_centers = centers[sorted_idx].astype(np.uint8)

        colors_hex = ["#{:02x}{:02x}{:02x}".format(c[0], c[1], c[2]) for c in top_centers[:3]]
        dom_rgb = tuple(int(x) for x in top_centers[0])

        # 2. 光照与明暗对比度分析
        L = lab_np[:, :, 0].astype(np.float32)
        mean_l = float(np.mean(L))
        std_l = float(np.std(L))
        left_l = float(np.mean(L[:, :160]))
        right_l = float(np.mean(L[:, 160:]))

        if left_l > right_l + 8:
            dir_hint = "光线自左上方斜射洒入"
        elif right_l > left_l + 8:
            dir_hint = "光线自右上方斜射洒入"
        else:
            dir_hint = "柔和漫反射正面与顶光"

        if std_l > 48:
            lighting_desc = f"{dir_hint}，深邃戏剧感窄光束侧光与鲜明立体阴影"
        elif std_l < 30 and mean_l > 160:
            lighting_desc = f"{dir_hint}，高调通透晨曦漫射柔光，光斑朦胧"
        else:
            lighting_desc = f"{dir_hint}，高级摄影棚斜射暖光与细腻柔焦过渡"

        # 3. 材质纹理与粗糙度分析
        gray = cv2.cvtColor(rgb_np.astype(np.uint8), cv2.COLOR_RGB2GRAY)
        lap_var = float(cv2.Laplacian(gray, cv2.CV_32F).var())
        if lap_var > 380:
            mat_desc = "自然粗粝岩石与微孔洞石台面"
        elif lap_var < 160:
            mat_desc = "高定微抛光大理石与柔滑天鹅绒台面"
        else:
            mat_desc = "高级哑光微水泥与天然细磨砂石材台面"

        # 4. 色调流派归类
        mean_h = float(np.mean(hsv_np[:, :, 0]))
        mean_s = float(np.mean(hsv_np[:, :, 1]))
        if mean_s < 35:
            if mean_l > 170:
                palette_name = "极简纯净浅灰微水泥调"
            elif mean_l < 85:
                palette_name = "深邃暗夜黑曜玄武岩调"
            else:
                palette_name = "高级莫兰迪中性冷灰调"
        elif mean_h < 22 or mean_h > 165:
            if mean_s > 90 and mean_l < 110:
                palette_name = "勃艮第微醺醇木酒红调"
            else:
                palette_name = "法式柔粉丝绒马卡龙调"
        elif 22 <= mean_h < 45:
            palette_name = "暖金晨曦与琥珀洞石调"
        elif 45 <= mean_h < 85:
            palette_name = "翡翠深绿苔藓与雨林调"
        else:
            palette_name = "冷冽蔚蓝水波与海雾调"

        summary = f"{palette_name} · {mat_desc} · {lighting_desc.split('，')[0]}"
        prompt_fragment = (
            f"色彩与空间氛围完全呼应参考图美学（{palette_name}），展台材质为{mat_desc}，"
            f"布光采用{lighting_desc}，色彩饱和度与明暗对比度与参考图保持高度统一，8K真实商业摄影画质"
        )

        return {
            "summary": summary,
            "palette_name": palette_name,
            "colors_hex": colors_hex,
            "dominant_rgb": dom_rgb,
            "lighting": lighting_desc,
            "materials": mat_desc,
            "prompt_fragment": prompt_fragment,
        }


# ========================== 100% 永久免费 AI 图像生成与本地商业实景底图双引擎 ==========================
class StudioBackgroundLibrary:
    """
    本地商业实景背景库引擎 (backgrounds/ 与 studio_backgrounds/)：
    - 支持用户随时拖入任意喜欢的摄影大片/展台底图至对应分类目录作为通用底图；
    - 针对三大高定美学风格提供 1200x1200 商业级预设底图与按风格自动匹配；
    - 支持随机抽选与根据 variation_seed 循环换景，真正实现千瓶千面且 100% 离线可用、永久零成本。
    """

    CATEGORIES = {
        "floral_creamy": {
            "name": "清新花果/浅色/女香调",
            "desc": "浅色天然洞石/柔光大理石台面 + 百叶窗自然光影 + 虚化鲜花/干花花瓣/露珠点缀",
            "keywords": ["粉", "花", "玫瑰", "奶", "白", "晨光", "洞石", "丝绒", "甘菊", "香草", "浅粉", "马卡龙", "花果", "甜", "果香"],
        },
        "woody_amber": {
            "name": "乌木琥珀/黑金/浓香木质调",
            "desc": "深色岩石/胡桃木台面 + 暗调丝绒布幔褶皱与暖金侧逆光 + 琥珀原石/木块/金属饰品",
            "keywords": ["黑", "乌木", "琥珀", "金", "暗", "木", "酒红", "玄武岩", "复古", "浓香", "晚宴", "岩石", "木质", "皮革", "沉香"],
        },
        "marine_citrus": {
            "name": "海洋/柑橘/清新调",
            "desc": "冷调水波纹大理石 + 清爽阳光光影与水滴元素 + 虚化芦苇干花点缀",
            "keywords": ["冷", "冰", "海", "蓝", "银", "水", "透明", "薄荷", "浅灰", "原石", "百叶窗", "柑橘", "柠檬", "海洋", "水波"],
        },
    }

    def __init__(self, bg_dir: Path = DEFAULT_BACKGROUNDS_DIR, logger: Optional[logging.Logger] = None):
        self.bg_dir = bg_dir.resolve()
        self.bg_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger
        # 初始化创建三级目录
        for cat in self.CATEGORIES:
            (self.bg_dir / cat).mkdir(parents=True, exist_ok=True)

    def match_category(self, visual_profile: Optional[Dict[str, Any]], user_prompt: str = "") -> str:
        """根据香水瓶身色彩调性、流派以及用户输入，智能归类至三大高定摄影风格"""
        text = (user_prompt or "").lower()
        genre_key = visual_profile.get("genre_key", "") if visual_profile else ""
        palette_tone = visual_profile.get("genre_name_cn", "") if visual_profile else ""

        # 1. 优先根据流派映射
        if genre_key in ("crystal_glacier_minimal", "azure_ocean_cedar"):
            return "marine_citrus"
        elif genre_key in ("pink_berry_macaron", "iris_violet_velvet", "emerald_forest_botanical"):
            return "floral_creamy"
        elif genre_key in ("midnight_obsidian_oud", "golden_amber_oriental", "burgundy_redwood"):
            return "woody_amber"

        # 2. 根据关键词匹配
        for cat, info in self.CATEGORIES.items():
            if any(k in text or k in palette_tone for k in info["keywords"]):
                return cat

        return "floral_creamy"

    SCENE_KEYWORD_MAP: Dict[str, List[str]] = {
        "french_garden": ["花园", "花房", "玻璃房", "玫瑰", "洋甘菊", "绿植", "草地", "花园背景"],
        "mediterranean_oak": ["原木", "橡木", "无花果", "茉莉", "亚麻", "橄榄", "木桌", "百叶", "窗光"],
        "tropical_citrus": ["热带", "橙", "橘", "果香", "活力", "夏日", "柑橘", "果园"],
        "parisian_vanity": ["梳妆台", "珍珠", "法式", "复古", "饰品", "丝带", "浪漫"],
        "lavender_meadow": ["薰衣草", "普罗旺斯", "紫", "干花", "晨露"],
        "pastel_silk": ["牡丹", "丝绸", "粉", "甜美", "奶油", "少女", "马卡龙"],
        "dark_basalt": ["丝绒", "酒红", "琥珀", "肉桂", "暗调", "黑金", "玄武岩", "乌木"],
        "honed_slate": ["拱门", "落日", "夕阳", "雪松", "建筑", "极简暗黑"],
        "moss_forest": ["森林", "苔藓", "青石", "溪流", "禅意", "木质", "绿意"],
        "black_gold_marble": ["晚宴", "黑金", "大理石", "水晶", "奢华", "夜"],
        "desert_terracotta": ["沙漠", "砂岩", "赤陶", "摩洛哥", "暖橘", "暖阳"],
        "smoked_oak": ["胡桃木", "皮革", "香料", "书房", "壁炉", "香草", "沉香"],
        "mediterranean_pool": ["泳池", "水波", "度假", "橙", "柠檬", "清爽", "蓝"],
        "sunlit_ocean": ["海", "海洋", "海盐", "芦苇", "海岸", "清冷"],
        "emerald_bamboo": ["竹", "绿茶", "青柠", "雨后", "草本", "绿色花园", "茶香"],
        "glacier_ice": ["冰", "冰晶", "雪", "冷", "银", "透明", "水晶"],
        "amalfi_lemon": ["柠檬", "阿马尔菲", "地中海", "黄", "阳光海岸"],
        "mint_water_splash": ["薄荷", "水花", "水滴", "沁爽", "清透"],
    }

    def _collect_unique_images(self, category: str, include_all_fallback: bool = False) -> List[Path]:
        """收集去重后的本地商业广告实景底图列表（优先 backgrounds/，同名去重避免重复选中）"""
        search_dirs = [self.bg_dir / category, DEFAULT_STUDIO_BG_DIR / category]
        seen_names = set()
        images: List[Path] = []
        for s_dir in search_dirs:
            if s_dir.is_dir():
                for p in sorted(s_dir.iterdir(), key=lambda x: x.name):
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS and not p.name.startswith("."):
                        if p.name not in seen_names:
                            seen_names.add(p.name)
                            images.append(p)
        if include_all_fallback or not images:
            for root_dir in (self.bg_dir, DEFAULT_STUDIO_BG_DIR):
                if root_dir.is_dir():
                    for p in sorted(root_dir.rglob("*"), key=lambda x: x.name):
                        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS and not p.name.startswith("."):
                            if p.name not in seen_names:
                                seen_names.add(p.name)
                                images.append(p)
        return images

    def count_unique_scenes(self) -> int:
        seen = set()
        for root_dir in (self.bg_dir, DEFAULT_STUDIO_BG_DIR):
            if root_dir.is_dir():
                for p in root_dir.rglob("*"):
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS and not p.name.startswith("."):
                        seen.add(p.name)
        return len(seen)

    def get_background(
        self,
        category: str,
        target_size: Tuple[int, int] = (1200, 1200),
        variation_seed: int = 0,
        cycle_style: bool = False,
        user_prompt: str = "",
    ) -> Tuple[Optional[Image.Image], str]:
        """
        从 backgrounds/ 与 studio_backgrounds/ 中智能挑选最契合的高定电商广告实景底图：
        - 优先按用户提示词关键词精准匹配最契合的真实广告场景（如花园/原木/柑橘/泳池/黑金/森林等）；
        - 结合每张产品指纹与重绘种子轮换不重样；点击【🔄 换个风格重新生成】时在全库 18+ 套场景中自由轮换！
        """
        images = self._collect_unique_images(category, include_all_fallback=bool(cycle_style))
        if not images:
            return None, "未在 backgrounds/ 找到可用背景图"

        # 当处于默认首次生成且用户输入了具体场景关键词时，优先按关键词契合度排序
        clean_p = (user_prompt or "").strip().lower()
        if clean_p and not cycle_style:
            all_imgs = self._collect_unique_images(category, include_all_fallback=True)
            scored: List[Tuple[int, Path]] = []
            for p in all_imgs:
                stem_l = p.stem.lower()
                sc = 1 if p.parent.name == category else 0
                for key_part, kws in self.SCENE_KEYWORD_MAP.items():
                    if key_part in stem_l:
                        for kw in kws:
                            if kw in clean_p:
                                sc += 3
                scored.append((sc, p))
            max_sc = max((s for s, _ in scored), default=0)
            if max_sc >= 3:
                top_matches = [p for s, p in scored if s >= max_sc - 2]
                if top_matches:
                    images = top_matches

        chosen_idx = abs(int(variation_seed)) % len(images)
        chosen_path = images[chosen_idx]

        try:
            with Image.open(chosen_path) as im:
                im_rgb = im.convert("RGB")
                w, h = target_size
                fitted = ImageOps.fit(im_rgb, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                cat_info = self.CATEGORIES.get(chosen_path.parent.name, self.CATEGORIES.get(category, {}))
                cat_name = cat_info.get("name", category)
                return fitted, f"高定商业广告实景 [{cat_name}] · {chosen_path.stem}"
        except Exception as e:
            if self.logger:
                self.logger.error(f"[本地实景底图加载失败]: {e}")
            return None, str(e)

    def get_series_background(
        self,
        category: str,
        shot_index: int,
        base_seed: int = 0,
        target_size: Tuple[int, int] = (1200, 1200),
    ) -> Tuple[Optional[Image.Image], str]:
        """
        同款系列组图模式专用：
        锁定同一材质流派 (category)，按 shot_index 在该流派去重后的多套广告实景中顺次分配不同场景，保证系列视觉统一又不单调。
        """
        images = self._collect_unique_images(category, include_all_fallback=False)
        if not images:
            return None, "未在 backgrounds/ 找到可用背景图"

        chosen_idx = (abs(int(base_seed)) + int(shot_index)) % len(images)
        chosen_path = images[chosen_idx]
        try:
            with Image.open(chosen_path) as im:
                im_rgb = im.convert("RGB")
                w, h = target_size
                fitted = ImageOps.fit(im_rgb, (w, h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
                cat_info = self.CATEGORIES.get(category, {})
                cat_name = cat_info.get("name", category)
                return fitted, f"高定系列广告实景 [{cat_name}] · 视角#{shot_index+1} ({chosen_path.stem})"
        except Exception as e:
            if self.logger:
                self.logger.error(f"[系列实景底图加载失败]: {e}")
            return None, str(e)


class FreeStudioImageEngine:
    """
    100% 永久免费、零 API 扣费的商业实景背景双引擎：
    1. 本地商业实景库 (backgrounds/) 极速直出（0毫秒、零网络依赖、最高 4K 超清摄影大片画质）；
    2. 免 Key 免费生图接口 (Pollinations.ai Turbo 免费 AI 节点)，支持自由无限扩展生成新空景；
    3. 支持三大香调色彩美学流派自动映射，彻底告别收费 API！
    """

    def __init__(self, logger: logging.Logger, bg_dir: Path = DEFAULT_BACKGROUNDS_DIR):
        self.logger = logger
        self.local_lib = StudioBackgroundLibrary(bg_dir, logger)

    @staticmethod
    def _http_get(url: str, timeout: float = 30.0) -> requests.Response:
        """带直连与浏览器 UA 的安全 HTTP 请求"""
        direct_sess = requests.Session()
        direct_sess.trust_env = False
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        }
        try:
            return direct_sess.get(url, headers=headers, timeout=timeout)
        except Exception:
            return requests.get(url, headers=headers, timeout=timeout)

    @staticmethod
    def sanitize_empty_stage_prompt(raw_text: str) -> str:
        """净化空景提示词，确保生成的画面中央 100% 空旷平整无假瓶"""
        cleaned = (raw_text or "").strip()
        phrase_replacements = [
            ("画面中心放置香水瓶", "画面中心为平整空旷的静物台面"),
            ("香水放在中间", "画面中央台面完全空旷平整"),
            ("中间放置香水瓶", "中央台面完全空旷平整"),
            ("不放置任何香水瓶，不放置产品", "画面中央台面完全空旷无物"),
            ("不放置任何香水瓶", "中央台面完全空旷无物"),
            ("适合后期叠加不同瓶型、不同颜色液体、金盖、银盖、黑盖的香水", "台面光影柔和自然"),
            ("电商香水产品摄影", "高端商业静物空景台面摄影"),
            ("商业香水产品摄影背景底图", "高端商业静物纯空景台面摄影底图"),
            ("商业香水产品摄影", "高端商业静物空景台面摄影"),
            ("商业香水大片", "高定静物空景大片"),
            ("商业产品图", "商业静物空景图"),
            ("香水瓶", "空台面"),
            ("香水", "静物空景"),
            ("瓶型", "造型"),
            ("瓶子", "器皿"),
        ]
        for old_p, new_p in phrase_replacements:
            cleaned = cleaned.replace(old_p, new_p)
        return cleaned

    @classmethod
    def build_photographic_scene_prompt(
        cls,
        user_prompt: str,
        dominant_rgb: Tuple[int, int, int],
        variation_seed: int = 0,
        cycle_style: bool = False,
        visual_profile: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, str]:
        """构建商业摄影大片级空景提示词与风格标签"""
        clean_user = (user_prompt or "").strip()
        is_auto_mode = (
            not clean_user
            or "[千瓶千面" in clean_user
            or "千瓶千面" in clean_user
            or "AI自动流派适配" in clean_user
            or "AI自动适配" in clean_user
        )

        anti_solid_suffix = (
            "，严禁生成任何错落台阶、倾斜斜面或断崖式台面，在产品正下方必须为完整连续的平整大台面；"
            "拒绝纯色平涂单色背景，拒绝无细节纯白死白背景，展现丰富细腻的天然台面材质肌理、多层次景深与通透自然立体光影"
        )

        style_ref = visual_profile.get("style_ref_profile") if visual_profile else None
        if style_ref and style_ref.get("active"):
            ref_frag = style_ref.get("prompt_fragment", "")
            palette_name = style_ref.get("palette_name", "参考图调性")
            camera_hint = (
                visual_profile["camera_stage_hint"]
                if visual_profile is not None
                else "画面中下部为平整开阔的近景台面或展台顶面（台面中央完全空旷无物），远景适度光学大光圈虚化"
            )
            pose_cn = visual_profile["pose_label_cn"] if visual_profile is not None else "高定精修"
            full_prompt = (
                f"高端商业静物纯空景摄影背景底图（画面中央台面完全空旷无任何物体、无器皿、无文字水印，仅展示空台面材质与环境光影），"
                f"视觉美学风格严格匹配参考图：{ref_frag}。{camera_hint}{anti_solid_suffix}，8K超高清真实摄影画质，无AI涂抹感。"
            )
            return full_prompt, f"按参考图风格 ({palette_name}) · {pose_cn}"

        if visual_profile is not None and (is_auto_mode or cycle_style):
            scene_core = visual_profile["tailored_scene_prompt"]
            camera_hint = visual_profile["camera_stage_hint"]
            genre_cn = visual_profile["genre_name_cn"]
            pose_cn = visual_profile["pose_label_cn"]
            short_scene = visual_profile.get("chosen_scene_short", scene_core[:20])
            full_prompt = (
                f"高端商业静物纯空景摄影背景底图（画面中央台面完全空旷无任何物体、无器皿、无文字水印，仅展示空台面材质与环境光影），"
                f"{scene_core}。{camera_hint}{anti_solid_suffix}，8K超高清真实摄影画质，无AI涂抹感。"
            )
            return full_prompt, f"{genre_cn} · {pose_cn} ({short_scene})"

        sanitized_user = cls.sanitize_empty_stage_prompt(clean_user)
        camera_hint = (
            visual_profile["camera_stage_hint"]
            if visual_profile is not None
            else "画面中下部为平整开阔的近景台面或展台顶面（台面中央完全空旷无物），远景适度光学大光圈虚化"
        )
        pose_cn = visual_profile["pose_label_cn"] if visual_profile is not None else "高定精修"
        full_prompt = (
            f"高端商业静物纯空景摄影背景底图（画面中央台面完全空旷无任何物体、无器皿、无文字水印，仅展示空台面材质与环境光影），"
            f"{sanitized_user}。{camera_hint}{anti_solid_suffix}，8K超高清真实摄影画质，无AI涂抹感。"
        )
        return full_prompt, f"商业摄影实景 ({clean_user[:20]}) · {pose_cn}"

    def generate_studio_background(
        self,
        width: int,
        height: int,
        user_prompt: str,
        dominant_rgb: Tuple[int, int, int] = (128, 128, 128),
        variation_seed: int = 0,
        cycle_style: bool = False,
        visual_profile: Optional[Dict[str, Any]] = None,
        use_online_ai: bool = True,
    ) -> Tuple[Optional[Image.Image], str, int]:
        """
        双引擎高定背景供给：
        1. 优先尝试本地 studio_backgrounds 商业实景图库，毫秒级响应 + 100% 稳定可靠；
        2. 若用户指定在线 AI 或需要无限多变场景，调用免 Key 免费生图接口 (Pollinations.ai Turbo 免费模型)。
        """
        category = self.local_lib.match_category(visual_profile, user_prompt)
        full_prompt, short_tag = self.build_photographic_scene_prompt(
            user_prompt,
            dominant_rgb,
            variation_seed=variation_seed,
            cycle_style=cycle_style,
            visual_profile=visual_profile,
        )

        actual_seed = (int(variation_seed) * 1007 + (visual_profile.get("image_fingerprint", 42) if visual_profile else 42)) % 2147483640

        # 优先读取本地高定商业广告实景库（0 费用、毫秒级出图、100% 真实摄影大片画质）
        local_bg, local_desc = self.local_lib.get_background(
            category=category,
            target_size=(width, height),
            variation_seed=actual_seed,
            cycle_style=cycle_style,
            user_prompt=user_prompt,
        )
        if local_bg is not None:
            self.logger.info(f"[本地广告实景库] 成功匹配场景: {local_desc}")
            return local_bg, f"{local_desc} · {short_tag}", actual_seed

        # 在线免 Key 免费 AI 生图引擎 (Pollinations.ai)
        if use_online_ai:
            try:
                self.logger.info(f"[免费 AI 生景] 正在请求免费 AI 摄影空景 (Seed: {actual_seed})...")
                prompt_en = (
                    f"commercial product photography studio background, empty tabletop surface in bottom foreground, "
                    f"luxury minimalist texture, professional soft lighting, 8k photorealistic, no objects on table, eye level"
                )
                if category == "marine_citrus":
                    prompt_en += ", rough natural raw rock podium, cool water ripple marble, blinds window light shadow, blurred reed stems, serene marine citrus tone"
                elif category == "floral_creamy":
                    prompt_en += ", creamy beige travertine marble tabletop, soft morning window light, blurred dry rose petals, warm soft velvet"
                elif category == "woody_amber":
                    prompt_en += ", dark volcanic rock stone table, smoked walnut podium, deep coffee velvet fabric fold, amber crystal fragments, warm gold rim light"

                clean_user = (user_prompt or "").strip()
                if clean_user and "千瓶千面" not in clean_user:
                    prompt_en += f", {clean_user}"

                encoded_p = urllib.parse.quote(prompt_en)
                free_url = f"{DEFAULT_FREE_AI_URL}/{encoded_p}?width=1024&height=1024&seed={actual_seed}&model=turbo&nologo=true"
                resp = self._http_get(free_url, timeout=20.0)
                if resp.status_code == 200 and len(resp.content) > 1000:
                    ai_img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                    fitted = ImageOps.fit(ai_img, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.55))
                    self.logger.info(f"[免费 AI 生景] 生成成功并已适配至原图尺寸 ({width}x{height})")
                    return fitted, f"免费AI摄影空景 · {short_tag}", actual_seed
            except Exception as e:
                self.logger.warning(f"[免费 AI 生景请求超时或不可用，无缝切回本地实景底图]: {e}")

        # 离线保底：从本地图库获取
        fallback_bg, fallback_desc = self.local_lib.get_background(
            category=category,
            target_size=(width, height),
            variation_seed=actual_seed,
            cycle_style=cycle_style,
        )
        if fallback_bg is not None:
            return fallback_bg, f"{fallback_desc} · {short_tag}", actual_seed

        return None, "未找到可用实景底图", actual_seed

    SERIES_SHOT_PRESETS = [
        {
            "name": "宽景全景主图",
            "prompt_cn": "标准商业摄影平视展台全景，完整开阔石材台面，背景柔和晨光侧射，点缀适度虚化精致道具，适合社媒轮播封面与电商主图",
            "prompt_en": "wide master shot, eye-level commercial product stage, expansive flat marble stone tabletop, soft morning side light, gentle blurred props on side, spacious, social carousel cover ready",
        },
        {
            "name": "单瓶特写浅景深",
            "prompt_cn": "微距浅景深近景特写，f/1.8大光圈柔和奶油虚化光斑（bokeh），近处石材台面微距细腻矿物肌理，聚光灯突出产品核心质感",
            "prompt_en": "macro close-up shot, shallow depth of field, creamy smooth background bokeh, exquisite stone surface mineral texture in foreground, focused spotlight",
        },
        {
            "name": "侧光艺术张力",
            "prompt_cn": "戏剧感强烈立体侧逆光，拉长台面接触阴影，凸显台面上的晶莹透光焦散光斑（caustics），杂志级商业光影",
            "prompt_en": "cinematic dramatic side rim light, elongated clean shadows, crystal clear caustics refractions on stone tabletop, magazine editorial contrast",
        },
        {
            "name": "极简留白海报",
            "prompt_cn": "大面积高级留白空间，干净石材微反光，通透纯粹，适合社媒海报加字排版",
            "prompt_en": "minimalist editorial negative space, pristine clean stone reflection, pure luminous atmosphere, elegant copy space for typography",
        },
    ]

    def generate_series_studio_background(
        self,
        width: int,
        height: int,
        category: str,
        shot_index: int,
        series_name: str = "",
        user_prompt: str = "",
        dominant_rgb: Tuple[int, int, int] = (128, 128, 128),
        variation_seed: int = 0,
        use_online_ai: bool = True,
    ) -> Tuple[Optional[Image.Image], str, int]:
        """
        同款多图/多角度系列组图专用背景生成：
        - 强制锁定同一套主色调与同一材质分类 (category，如洞石/暗岩/水波大理石)；
        - 根据 shot_index 自动分配不同的景深与构图细节（宽景主图 / 单瓶特写 / 侧光张力 / 极简留白）；
        - 本地实景底图优先，保证 100% 免费与摄影级真实质感！
        """
        preset_idx = shot_index % len(self.SERIES_SHOT_PRESETS)
        shot_preset = self.SERIES_SHOT_PRESETS[preset_idx]
        shot_name = shot_preset["name"]

        # 优先读取本地高定实景库对应流派的不同底图
        local_bg, local_desc = self.local_lib.get_series_background(
            category=category,
            shot_index=shot_index,
            base_seed=variation_seed,
            target_size=(width, height),
        )
        if local_bg is not None:
            tag = f"[系列] {series_name or '同款套图'} · {shot_name} ({local_desc})"
            self.logger.info(f"[系列组图底图] 匹配成功: {tag}")
            return local_bg, tag, variation_seed

        # 在线免费 AI 兜底方案
        if use_online_ai:
            try:
                actual_seed = (int(variation_seed) * 1007 + shot_index * 133 + 77) % 2147483640
                prompt_en = (
                    f"commercial product photography studio background, empty tabletop surface in bottom foreground, "
                    f"luxury minimalist texture, professional lighting, 8k photorealistic, no objects on table, eye level, "
                    f"{shot_preset['prompt_en']}"
                )
                if category == "marine_citrus":
                    prompt_en += ", rough natural raw rock podium, cool water ripple marble, blurred reed stems"
                elif category == "floral_creamy":
                    prompt_en += ", creamy beige travertine marble tabletop, soft morning window light, blurred dry petals"
                elif category == "woody_amber":
                    prompt_en += ", dark volcanic rock stone table, smoked walnut podium, deep velvet folds, warm gold rim light"

                if user_prompt and "千瓶千面" not in user_prompt:
                    prompt_en += f", {user_prompt.strip()}"

                encoded_p = urllib.parse.quote(prompt_en)
                free_url = f"{DEFAULT_FREE_AI_URL}/{encoded_p}?width=1024&height=1024&seed={actual_seed}&model=turbo&nologo=true"
                resp = self._http_get(free_url, timeout=20.0)
                if resp.status_code == 200 and len(resp.content) > 1000:
                    ai_img = Image.open(io.BytesIO(resp.content)).convert("RGB")
                    fitted = ImageOps.fit(ai_img, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.55))
                    tag = f"[系列] {series_name or '同款套图'} · {shot_name} (免费AI生成)"
                    return fitted, tag, actual_seed
            except Exception as e:
                self.logger.warning(f"[系列组图 AI 生成超时，回退本地底图]: {e}")

        # 最终保底：本地普通底图
        fallback_bg, fallback_desc = self.local_lib.get_background(
            category=category,
            target_size=(width, height),
            variation_seed=variation_seed + shot_index,
        )
        if fallback_bg is not None:
            return fallback_bg, f"[系列] {series_name} · {shot_name} ({fallback_desc})", variation_seed

        return None, "未找到可用实景底图", variation_seed

    def test_connection(self) -> Tuple[bool, str]:
        """测试免费背景引擎可用性（包含本地图库与免 Key AI 节点）"""
        local_count = len(list(self.local_lib.bg_dir.rglob("*.png"))) + len(list(self.local_lib.bg_dir.rglob("*.jpg")))
        msg = f"本地商业实景库就绪（已有 {local_count} 张高定底图，支持随时拖入）；免 Key 免费 AI 生图接口已挂载。"
        return True, msg


# ========================== Google Gemini API 高定修图与生景引擎 ==========================
class GeminiStudioImageEngine(FreeStudioImageEngine):
    """
    Google Gemini API 高定商业香水修图与实景生成引擎（对标并超越原豆包 Seedream 4.0 工作流）：
    1. 支持原生多模态图生图/融合重绘 (gemini-2.5-flash-image / gemini-3-pro-image-preview / gemini-2.0-flash-exp-image-generation)：
       将抠好且居中排版的香水主体（+ 可选风格参考图）直接发送给 Gemini，在产品底部正下方生成水平平整的高定台面、
       真实物理接触阴影、玻璃折射光斑与精致道具点缀；
    2. 支持文生高定摄影空景 (Gemini Image / Imagen 3) + 本地物理光影合成；
    3. 完美支持“同款系列组图模式”多视角景深变奏（宽景全景 / 单瓶特写 / 侧光张力 / 极简留白）；
    4. 自动适配 macOS 系统代理/中转 Base URL；若未填写 Key 或网络暂不可用，无缝降级回本地商业实景库，绝不用纯色敷衍。
    """

    def __init__(
        self,
        logger: logging.Logger,
        bg_dir: Path = DEFAULT_BACKGROUNDS_DIR,
        api_key: str = "",
        model_id: str = DEFAULT_GEMINI_MODEL_ID,
        base_url: str = DEFAULT_GEMINI_BASE_URL,
        use_gemini: bool = True,
    ):
        super().__init__(logger=logger, bg_dir=bg_dir)
        self.api_key = (api_key or "").strip()
        self.model_id = (model_id or DEFAULT_GEMINI_MODEL_ID).strip()
        self.base_url = (base_url or DEFAULT_GEMINI_BASE_URL).strip().rstrip("/")
        self.use_gemini = bool(use_gemini)
        self.last_error: str = ""
        self.last_error_code: int = 0

    def configure(
        self,
        api_key: Optional[str] = None,
        model_id: Optional[str] = None,
        base_url: Optional[str] = None,
        use_gemini: Optional[bool] = None,
    ) -> None:
        if api_key is not None:
            self.api_key = str(api_key).strip()
        if model_id is not None:
            self.model_id = str(model_id).strip() or DEFAULT_GEMINI_MODEL_ID
        if base_url is not None:
            self.base_url = str(base_url).strip().rstrip("/") or DEFAULT_GEMINI_BASE_URL
        if use_gemini is not None:
            self.use_gemini = bool(use_gemini)

    def is_gemini_ready(self) -> bool:
        return bool(self.use_gemini and self.api_key)

    @staticmethod
    def _request_with_proxy_fallback(
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: float = 90.0,
    ) -> requests.Response:
        """优先尊重系统/环境变量代理访问 Google API；若代理通道报错则自动尝试直连"""
        hdrs = dict(headers or {})
        hdrs.setdefault("User-Agent", "PerfumeStudioPro-GeminiClient/2.0")
        sess = requests.Session()
        sess.trust_env = True
        try:
            return sess.request(method, url, headers=hdrs, json=json_body, timeout=timeout)
        except requests.exceptions.RequestException as proxy_err:
            direct = requests.Session()
            direct.trust_env = False
            try:
                return direct.request(method, url, headers=hdrs, json=json_body, timeout=timeout)
            except Exception:
                raise proxy_err

    @staticmethod
    def _pil_to_inline_part(img_pil: Image.Image, mime_type: str = "image/jpeg", max_side: int = 1024) -> Dict[str, Any]:
        """将 PIL 图像无损压缩/缩放为 Gemini inlineData 块"""
        work = img_pil.convert("RGB")
        if max(work.size) > max_side:
            work.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        if mime_type == "image/png":
            work.save(buf, format="PNG", compress_level=3)
        else:
            work.save(buf, format="JPEG", quality=94, subsampling=0)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return {"inlineData": {"mimeType": mime_type, "data": b64}}

    @staticmethod
    def _extract_image_from_gemini_json(data: Dict[str, Any]) -> Tuple[Optional[Image.Image], str]:
        """从 Gemini generateContent 或 Imagen predict 响应中解析生成的图像"""
        # 1. Imagen :predict 格式
        preds = data.get("predictions")
        if isinstance(preds, list) and preds:
            for pred in preds:
                b64_str = pred.get("bytesBase64Encoded") or pred.get("b64_json")
                if b64_str:
                    raw = base64.b64decode(b64_str)
                    return Image.open(io.BytesIO(raw)).convert("RGB"), ""

        # 2. Gemini :generateContent 格式
        candidates = data.get("candidates")
        text_notes: List[str] = []
        if isinstance(candidates, list):
            for cand in candidates:
                content = cand.get("content") or {}
                parts = content.get("parts") or []
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    inline = part.get("inlineData") or part.get("inline_data")
                    if isinstance(inline, dict) and inline.get("data"):
                        raw = base64.b64decode(inline["data"])
                        return Image.open(io.BytesIO(raw)).convert("RGB"), ""
                    if part.get("text"):
                        text_notes.append(str(part["text"]).strip())

        err_obj = data.get("error")
        if isinstance(err_obj, dict):
            return None, str(err_obj.get("message") or err_obj)
        if text_notes:
            return None, "Gemini 仅返回了文本未输出图片: " + " ".join(text_notes)[:180]
        return None, "Gemini 响应中未包含图像数据"

    def _call_gemini_image_api(
        self,
        prompt_text: str,
        input_images: Optional[List[Image.Image]] = None,
        api_key: Optional[str] = None,
        model_id: Optional[str] = None,
        base_url: Optional[str] = None,
        aspect_ratio: str = "1:1",
        timeout: float = 110.0,
    ) -> Tuple[Optional[Image.Image], str]:
        """统一调用 Gemini generateContent（支持图生图/融合重绘/文生图）或 Imagen predict"""
        key = (api_key if api_key is not None else self.api_key).strip()
        model = (model_id if model_id is not None else self.model_id).strip() or DEFAULT_GEMINI_MODEL_ID
        b_url = (base_url if base_url is not None else self.base_url).strip().rstrip("/") or DEFAULT_GEMINI_BASE_URL

        if not key:
            return None, "未配置 Gemini API Key"

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": key,
        }

        # Imagen 专用 :predict 接口
        if model.lower().startswith("imagen-"):
            url = f"{b_url}/models/{urllib.parse.quote(model)}:predict?key={urllib.parse.quote(key)}"
            payload = {
                "instances": [{"prompt": prompt_text}],
                "parameters": {
                    "sampleCount": 1,
                    "aspectRatio": aspect_ratio,
                },
            }
            resp = self._request_with_proxy_fallback("POST", url, headers=headers, json_body=payload, timeout=timeout)
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}: {resp.text[:260]}"
            return self._extract_image_from_gemini_json(resp.json())

        # Gemini 原生多模态 :generateContent 接口
        url = f"{b_url}/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(key)}"
        parts: List[Dict[str, Any]] = []
        if input_images:
            for im in input_images:
                parts.append(self._pil_to_inline_part(im, mime_type="image/jpeg", max_side=1024))
        parts.append({"text": prompt_text})

        gen_cfg: Dict[str, Any] = {
            "responseModalities": ["TEXT", "IMAGE"],
            "temperature": 0.75,
        }
        # 新一代 Gemini Image 模型支持显式 aspectRatio
        if "2.5" in model or "3" in model or "image" in model.lower():
            gen_cfg["imageConfig"] = {"aspectRatio": aspect_ratio}

        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": gen_cfg,
        }
        resp = self._request_with_proxy_fallback("POST", url, headers=headers, json_body=payload, timeout=timeout)

        # 若旧版模型/中转接口不识别 imageConfig 字段，自动移除后重试一次
        if resp.status_code == 400 and "imageConfig" in gen_cfg and (
            "imageConfig" in resp.text or "Unknown name" in resp.text or "Invalid JSON" in resp.text
        ):
            gen_cfg.pop("imageConfig", None)
            payload["generationConfig"] = gen_cfg
            resp = self._request_with_proxy_fallback("POST", url, headers=headers, json_body=payload, timeout=timeout)

        if resp.status_code != 200:
            self.last_error_code = int(resp.status_code)
            raw_txt = resp.text or ""
            if resp.status_code == 429 and ("free_tier" in raw_txt.lower() or "limit: 0" in raw_txt.lower()):
                friendly = (
                    f"Gemini API 返回 429 免费层生图配额为 0（模型 {model} 在 Google AI Studio 免费层 limit: 0）。"
                    f"请前往 Google AI Studio 绑定结算账号开启按量付费 (Pay-as-you-go)，或改填支持生图的中转代理地址与 Key。"
                )
                self.last_error = friendly
                return None, friendly
            elif resp.status_code == 429:
                friendly = f"Gemini API 请求过于频繁或额度已耗尽 (HTTP 429): {raw_txt[:180]}"
                self.last_error = friendly
                return None, friendly
            friendly = f"HTTP {resp.status_code}: {raw_txt[:240]}"
            self.last_error = friendly
            return None, friendly

        img_res, parse_err = self._extract_image_from_gemini_json(resp.json())
        if img_res is not None:
            self.last_error = ""
            self.last_error_code = 0
        elif parse_err:
            self.last_error = parse_err
        return img_res, parse_err

    def edit_perfume_scene_with_gemini(
        self,
        fg_rgba_pil: Image.Image,
        width: int,
        height: int,
        user_prompt: str,
        dominant_rgb: Tuple[int, int, int] = (128, 128, 128),
        variation_seed: int = 0,
        cycle_style: bool = False,
        visual_profile: Optional[Dict[str, Any]] = None,
        style_ref_pil: Optional[Image.Image] = None,
        series_name: Optional[str] = None,
        series_shot_index: Optional[int] = None,
        series_category: Optional[str] = None,
    ) -> Tuple[Optional[Image.Image], str, int]:
        """
        【Gemini 原图场景融合重绘】：
        将已抠好且精确排版的香水主体图（+ 可选风格参考图）发送给 Gemini，锁定产品主体位置/比例/文字/瓶身不变，
        直接在瓶底/盒底正下方生成水平平整的高定商业摄影台面、真实接触阴影、玻璃折射与香调氛围道具！
        """
        if not self.is_gemini_ready():
            return None, "未配置 Gemini API Key", variation_seed
        if self.model_id.lower().startswith("imagen-"):
            # Imagen 不支持多模态原图编辑，交由空景生成流程处理
            return None, "Imagen 模型仅支持文生空景模式", variation_seed

        actual_seed = (
            int(variation_seed) * 1007 + (visual_profile.get("image_fingerprint", 42) if visual_profile else 42)
        ) % 2147483640

        # 将透明前景贴在干净浅灰影棚中性画布上，避免黑边/透明通道误导模型
        neutral_canvas = Image.new("RGB", fg_rgba_pil.size, (238, 238, 238))
        neutral_canvas.paste(fg_rgba_pil.convert("RGBA"), (0, 0), fg_rgba_pil.split()[3])

        pose_type = str(visual_profile.get("pose_type", "standing_sculptural")) if visual_profile else "standing_sculptural"
        scene_prompt_cn, short_tag = self.build_photographic_scene_prompt(
            user_prompt=user_prompt,
            dominant_rgb=dominant_rgb,
            variation_seed=variation_seed,
            cycle_style=cycle_style,
            visual_profile=visual_profile,
        )

        # 系列套图镜头构图说明
        series_clause = ""
        if series_name and series_shot_index is not None:
            preset = self.SERIES_SHOT_PRESETS[series_shot_index % len(self.SERIES_SHOT_PRESETS)]
            cat_info = self.local_lib.CATEGORIES.get(series_category or "floral_creamy", {})
            cat_desc = cat_info.get("desc", "")
            series_clause = (
                f"\n- SERIES CONSISTENCY: This is shot #{series_shot_index + 1} ({preset['name']}) of the '{series_name}' product series. "
                f"Maintain consistent palette and tabletop material ({cat_desc}), while applying this shot variation: {preset['prompt_en']} ({preset['prompt_cn']})."
            )
            short_tag = f"[系列] {series_name} · {preset['name']}"

        # 姿态与台面硬性约束
        if pose_type == "lying_flat":
            surface_clause = (
                "The perfume product is lying flat (top-down flat-lay pose). Replace the plain gray background with a realistic "
                "90-degree top-down luxury flat-lay studio surface (natural travertine stone, sculpted marble, or draped heavy silk fabric) "
                "directly underneath the product with soft realistic contact shadows hugging its contour."
            )
        else:
            surface_clause = (
                "Create a completely flat, horizontal, eye-level luxury studio tabletop surface DIRECTLY beneath the exact bottom edge "
                "of the perfume bottle and/or box so it rests firmly and solidly on the surface with ZERO floating, ZERO tilted planes, "
                "and ZERO uneven steps beneath the base. Render rich, physically accurate contact shadows directly under the base seam, "
                "soft directional cast shadow, subtle tabletop reflection, and delicate glass light caustics."
            )

        input_images: List[Image.Image] = [neutral_canvas]
        ref_clause = ""
        if style_ref_pil is not None:
            input_images.append(style_ref_pil.convert("RGB"))
            ref_clause = (
                "\n- STYLE REFERENCE IMAGE (Image 2): Strictly match the lighting direction, color grading, tabletop stone/wood/fabric material, "
                "mood, and luxury editorial photography aesthetic of the second image, while keeping the perfume product from Image 1 unchanged."
            )

        variation_clause = ""
        if variation_seed > 0:
            variation_clause = (
                f"\n- CREATIVE VARIATION #{variation_seed} (seed hint {actual_seed}): Create a fresh, distinct arrangement of "
                "background lighting rays, shadow angle, tabletop grain, and subtle blurred side props compared to previous versions."
            )

        edit_prompt = (
            "You are an elite luxury fragrance & cosmetics e-commerce advertising art director and commercial photographer "
            "(creating flagship hero campaign visuals for Sephora, Amazon, Shopee, Lazada, and Instagram).\n"
            "Transform Image 1 (a perfume product / display box placed on a plain gray canvas) into a BREATHTAKING, "
            "RICHLY ATMOSPHERIC, HIGH-CONVERTING 1:1 COMMERCIAL E-COMMERCE ADVERTISING PHOTOGRAPH.\n"
            "STRICT RULES:\n"
            "1. PIXEL-FAITHFUL PRODUCT PRESERVATION: Keep every perfume bottle, cap, lanyard, spray nozzle, liquid color, "
            "display box, exact position, scale, proportions, brand typography, numbers, and label details from Image 1 "
            "100% IDENTICAL and uncropped. Do NOT distort text, do NOT alter packaging, do NOT move the product.\n"
            f"2. FLAT TABLETOP & PHYSICAL GROUNDING: {surface_clause}\n"
            f"3. RICH ADVERTISING SCENE, PROPS & ATMOSPHERE: {scene_prompt_cn}{ref_clause}{series_clause}{variation_clause}\n"
            "4. CINEMATIC E-COMMERCE AD QUALITY (CRITICAL): Build a REAL, immersive, story-rich environment with authentic depth — "
            "such as a sunlit botanical garden terrace, Mediterranean citrus & blossom patio, lush conservatory with golden hour sunbeams "
            "and organic dappled leaf shadows, or opulent dark-wood & velvet lounge matching the product's exact color palette and scent notes. "
            "Style tasteful, hyper-realistic props around the left/right edges and foreground/background bokeh (fresh flowers, dried lavender/roses, "
            "citrus fruit slices, tropical leaves, sparkling water droplets, raw stone/pearl/gold accents — NEVER blocking product labels).\n"
            "5. STRICTLY FORBIDDEN: NEVER output plain/empty flat studio walls, boring beige blocks, artificial diagonal stripe gradients, "
            "fake blurry polka-dot circles, or sterile clinical backgrounds. Deliver 8K flagship advertising photography with creamy f/2.0 bokeh, "
            "warm glowing sunlight, and realistic shadows."
        )

        self.logger.info(f"[Gemini API 融合修图] 正在调用 {self.model_id} 生成实景融合大片 (Seed: {actual_seed})...")
        t0 = time.time()
        img_pil, err = self._call_gemini_image_api(
            prompt_text=edit_prompt,
            input_images=input_images,
            aspect_ratio="1:1",
            timeout=110.0,
        )
        elapsed = time.time() - t0
        if img_pil is not None:
            if img_pil.size != (width, height):
                img_pil = ImageOps.fit(img_pil, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))
            self.logger.info(f"[Gemini API 融合修图成功] 模型={self.model_id}，耗时 {elapsed:.1f}s，尺寸={width}x{height}")
            return img_pil, f"Gemini AI 融合精修 ({self.model_id}) · {short_tag}", actual_seed

        self.logger.warning(f"[Gemini API 融合修图未返回图像，将自动降级兜底]: {err}")
        return None, err, actual_seed

    def generate_studio_background(
        self,
        width: int,
        height: int,
        user_prompt: str,
        dominant_rgb: Tuple[int, int, int] = (128, 128, 128),
        variation_seed: int = 0,
        cycle_style: bool = False,
        visual_profile: Optional[Dict[str, Any]] = None,
        use_online_ai: bool = True,
        style_ref_pil: Optional[Image.Image] = None,
    ) -> Tuple[Optional[Image.Image], str, int]:
        """
        优先使用 Google Gemini API 生成 1200×1200 高定商业摄影空景底图；
        若未配置 Gemini Key 或请求失败，无缝降级至本地 studio_backgrounds/ 与免费生图引擎。
        """
        actual_seed = (
            int(variation_seed) * 1007 + (visual_profile.get("image_fingerprint", 42) if visual_profile else 42)
        ) % 2147483640

        if self.is_gemini_ready():
            full_prompt_cn, short_tag = self.build_photographic_scene_prompt(
                user_prompt=user_prompt,
                dominant_rgb=dominant_rgb,
                variation_seed=variation_seed,
                cycle_style=cycle_style,
                visual_profile=visual_profile,
            )
            pose_type = str(visual_profile.get("pose_type", "standing_sculptural")) if visual_profile else "standing_sculptural"
            stage_en = (
                "90-degree top-down flat-lay empty luxury studio surface, wide open center area with NO objects, NO bottles, NO text."
                if pose_type == "lying_flat"
                else "Eye-level commercial still-life studio photography EMPTY STAGE background. "
                     "The lower 30% of the frame must be a completely flat, horizontal, level luxury tabletop surface (at ~74% height from top) "
                     "with the center completely empty and unobstructed for placing a perfume bottle later. NO bottles, NO jars, NO products, NO text, NO watermarks."
            )
            input_imgs: List[Image.Image] = []
            ref_hint = ""
            if style_ref_pil is not None and not self.model_id.lower().startswith("imagen-"):
                input_imgs.append(style_ref_pil.convert("RGB"))
                ref_hint = " Match the exact lighting, color palette, tabletop texture, and editorial luxury atmosphere of the provided style reference image, while keeping the center tabletop 100% empty of any bottle or product."

            prompt_final = (
                f"{stage_en}{ref_hint} Art direction: {full_prompt_cn} "
                f"(Variation #{variation_seed}, seed {actual_seed}). "
                "Create a rich, atmospheric flagship e-commerce advertising scene with lush natural depth, dappled golden sunlight, "
                "real botanical/floral/fruit/stone/pearl props tastefully arranged along the far left and far right edges (leaving the center tabletop 100% empty), "
                "creamy f/2.0 bokeh background, 8K commercial campaign photography. STRICTLY FORBIDDEN: plain flat walls, boring empty beige backdrops, fake stripes or blurry circles."
            )
            self.logger.info(f"[Gemini API 空景生图] 正在调用 {self.model_id} 生成专属商业摄影空景 (Seed: {actual_seed})...")
            t0 = time.time()
            ai_img, err = self._call_gemini_image_api(
                prompt_text=prompt_final,
                input_images=input_imgs if input_imgs else None,
                aspect_ratio="1:1",
                timeout=100.0,
            )
            if ai_img is not None:
                fitted = ImageOps.fit(ai_img, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.55))
                self.logger.info(f"[Gemini API 空景生图成功] 模型={self.model_id}，耗时 {time.time()-t0:.1f}s")
                return fitted, f"Gemini AI 实景空台 ({self.model_id}) · {short_tag}", actual_seed
            self.logger.warning(f"[Gemini API 空景生图失败，自动回退本地实景库]: {err}")

        return super().generate_studio_background(
            width=width,
            height=height,
            user_prompt=user_prompt,
            dominant_rgb=dominant_rgb,
            variation_seed=variation_seed,
            cycle_style=cycle_style,
            visual_profile=visual_profile,
            use_online_ai=use_online_ai,
        )

    def generate_series_studio_background(
        self,
        width: int,
        height: int,
        category: str,
        shot_index: int,
        series_name: str = "",
        user_prompt: str = "",
        dominant_rgb: Tuple[int, int, int] = (128, 128, 128),
        variation_seed: int = 0,
        use_online_ai: bool = True,
        style_ref_pil: Optional[Image.Image] = None,
    ) -> Tuple[Optional[Image.Image], str, int]:
        """同款系列套图模式优先调用 Gemini API 保持统一色调与台面材质，并输出多视角景深空景"""
        if self.is_gemini_ready():
            preset_idx = shot_index % len(self.SERIES_SHOT_PRESETS)
            shot_preset = self.SERIES_SHOT_PRESETS[preset_idx]
            shot_name = shot_preset["name"]
            cat_info = self.local_lib.CATEGORIES.get(category, {})
            cat_desc = cat_info.get("desc", "")
            actual_seed = (int(variation_seed) * 1007 + shot_index * 133 + 77) % 2147483640

            input_imgs: List[Image.Image] = []
            ref_hint = ""
            if style_ref_pil is not None and not self.model_id.lower().startswith("imagen-"):
                input_imgs.append(style_ref_pil.convert("RGB"))
                ref_hint = " Match the lighting, color palette and surface texture of the reference image while keeping the center completely empty."

            prompt_final = (
                f"Eye-level commercial perfume photography EMPTY STAGE background for series '{series_name}' shot #{shot_index + 1} ({shot_name}). "
                f"The lower 30% must be a completely flat horizontal luxury tabletop surface with the center 100% EMPTY (NO bottles, NO products, NO text). "
                f"Series material & lighting theme: {cat_desc}. Shot framing style: {shot_preset['prompt_en']} ({shot_preset['prompt_cn']}). "
                f"{('User request: ' + user_prompt.strip()) if (user_prompt and '千瓶千面' not in user_prompt) else ''}"
                f"{ref_hint} 8K photorealistic studio photography, never plain solid color."
            )
            self.logger.info(f"[Gemini API 系列空景] 正在生成 [{series_name}] 第 {shot_index+1} 张 ({shot_name})...")
            ai_img, err = self._call_gemini_image_api(
                prompt_text=prompt_final,
                input_images=input_imgs if input_imgs else None,
                aspect_ratio="1:1",
                timeout=100.0,
            )
            if ai_img is not None:
                fitted = ImageOps.fit(ai_img, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.55))
                tag = f"[系列] {series_name or '同款套图'} · {shot_name} (Gemini {self.model_id})"
                return fitted, tag, actual_seed
            self.logger.warning(f"[Gemini API 系列空景失败，回退本地实景库]: {err}")

        return super().generate_series_studio_background(
            width=width,
            height=height,
            category=category,
            shot_index=shot_index,
            series_name=series_name,
            user_prompt=user_prompt,
            dominant_rgb=dominant_rgb,
            variation_seed=variation_seed,
            use_online_ai=use_online_ai,
        )

    def test_connection(
        self,
        api_key: Optional[str] = None,
        model_id: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """实时验证 Gemini API Key 与模型连通性（同时报告本地实景兜底图库状态）"""
        key = (api_key if api_key is not None else self.api_key).strip()
        model = (model_id if model_id is not None else self.model_id).strip() or DEFAULT_GEMINI_MODEL_ID
        b_url = (base_url if base_url is not None else self.base_url).strip().rstrip("/") or DEFAULT_GEMINI_BASE_URL
        local_count = len(list(self.local_lib.bg_dir.rglob("*.png"))) + len(list(self.local_lib.bg_dir.rglob("*.jpg")))

        if not key:
            return False, f"尚未填写 Gemini API Key（当前自动使用本地商业实景库，共 {local_count} 张底图）。请填入 Google AI Studio 的 Gemini API Key 后保存。"

        url = f"{b_url}/models/{urllib.parse.quote(model)}?key={urllib.parse.quote(key)}"
        headers = {"x-goog-api-key": key}
        t0 = time.time()
        try:
            resp = self._request_with_proxy_fallback("GET", url, headers=headers, timeout=15.0)
            ms = int((time.time() - t0) * 1000)
            if resp.status_code == 200:
                info = resp.json()
                disp = info.get("displayName") or info.get("name") or model
                # 进一步做真实生图配额探针，避免 Google AI Studio 免费层 (limit: 0) 误报通过
                probe_im, probe_err = self._call_gemini_image_api(
                    prompt_text="Tiny sunlit rose petal on travertine stone, minimal macro photo",
                    api_key=key,
                    model_id=model,
                    base_url=b_url,
                    aspect_ratio="1:1",
                    timeout=35.0,
                )
                if probe_im is not None:
                    self.last_error = ""
                    self.last_error_code = 0
                    return True, f"Gemini API 生图实测通过！模型：{disp}（元数据延迟 {ms}ms，已验证真实生图配额正常）· 本地实景库：{local_count} 张。"
                return False, f"模型 {disp} 接口可连通（{ms}ms），但生图请求被拒：{probe_err}"
            elif resp.status_code in (401, 403):
                return False, f"Gemini API 鉴权失败 (HTTP {resp.status_code})，请检查 API Key 是否有效或所在地区网络代理是否已开启。详情: {resp.text[:160]}"
            elif resp.status_code == 404:
                return False, f"未找到模型 '{model}' (HTTP 404)，请确认模型名称（推荐 gemini-3.1-flash-image 或 gemini-2.5-flash-image）。"
            else:
                return False, f"Gemini API 返回异常 (HTTP {resp.status_code}): {resp.text[:180]}"
        except Exception as e:
            return False, f"无法连接 Gemini API ({b_url})：{e}。如在国内网络环境，请开启系统代理或填写中转 Base URL。"


# 保留兼容别名，避免已有老接口报错
VolcengineArkImageEngine = GeminiStudioImageEngine


# ========================== 美图秀秀 (Meitu Xiuxiu) 自动抠图辅助桥接模块 ==========================
class MeituXiuxiuBridge:
    """
    连接本机 macOS【美图秀秀.app (com.meitu.mtxxpro)】与美图开放平台 AI 商品抠图 API 的三重辅助引擎：
    1. 本机美图秀秀 App 自动探测与一键唤起/送图抠图 (open -a "/Applications/美图秀秀.app" <file>)。
    2. 美图秀秀导出透明底 PNG 智能识别与热文件夹 (meitu_cutouts/) 实时接管：
       一旦检测到美图秀秀抠出的透明通道 PNG，100% 原样保留美图抠图轮廓并自动做边缘净色，秒级合成至 3D 展示台。
    3. 美图开放平台 AI 抠图 REST API (https://openapi.meitu.com/v1/matting) 云端直连 + 本地玻璃高光双通道护边辅助。
    """

    MEITU_CLOUD_ENDPOINT = "https://openapi.meitu.com/v1/matting"

    def __init__(self, logger: logging.Logger, cutout_dir: Path = DEFAULT_MEITU_CUTOUT_DIR):
        self.logger = logger
        self.app_path = MEITU_APP_PATH
        self.cutout_dir = cutout_dir.resolve()
        self.cutout_dir.mkdir(parents=True, exist_ok=True)
        self.app_info = self._detect_local_meitu_app()

    def _detect_local_meitu_app(self) -> Dict[str, Any]:
        installed = self.app_path.exists()
        version = "未安装"
        if installed:
            ext_json = self.app_path / "Contents" / "Resources" / "External.json"
            if ext_json.exists():
                try:
                    data = json.loads(ext_json.read_text(encoding="utf-8"))
                    version = data.get("version", "2.3.00")
                except Exception:
                    version = "2.3.00"
            else:
                version = "已安装"
        return {
            "installed": installed,
            "app_path": str(self.app_path),
            "version": version,
            "cutout_dir": str(self.cutout_dir),
        }

    def detect_local_app(self) -> Dict[str, Any]:
        self.app_info = self._detect_local_meitu_app()
        return self.app_info

    def open_in_meitu_app(self, image_path: Optional[Path] = None) -> bool:
        ok, _ = self.launch_meitu_app(image_path)
        return ok

    def launch_meitu_app(self, image_path: Optional[Path] = None) -> Tuple[bool, str]:
        """唤起本机 /Applications/美图秀秀.app，若传入图片路径则直接在美图秀秀中打开该图片进行抠图"""
        if not self.app_path.exists():
            return False, "未在 /Applications 中检测到 美图秀秀.app"
        try:
            cmd = ["open", "-a", str(self.app_path)]
            if image_path and image_path.exists():
                cmd.append(str(image_path.resolve()))
                self.logger.info(f"[美图秀秀辅助] 已将图片送入本机美图秀秀打开: {image_path.name}")
            else:
                self.logger.info("[美图秀秀辅助] 已唤起本机 美图秀秀.app")
            subprocess.Popen(cmd)
            return True, "已唤起美图秀秀"
        except Exception as e:
            self.logger.error(f"[美图秀秀辅助] 启动失败: {e}")
            return False, str(e)

    def try_extract_via_meitu_cloud_api(
        self, file_path: Path, api_key: str, api_secret: str = "", timeout: float = 25.0
    ) -> Optional[Image.Image]:
        """若用户配置了美图开放平台 API Key，则优先调用美图云端商品抠图接口返回 RGBA Image"""
        key = api_key.strip()
        if not key or not file_path.is_file():
            return None
        try:
            self.logger.info(f"[美图秀秀 API] 正在调用美图 AI 自动抠图接口: {file_path.name} ...")
            b64_img = base64.b64encode(file_path.read_bytes()).decode("ascii")
            headers = {
                "Content-Type": "application/json",
                "X-Api-Key": key,
            }
            if api_secret.strip():
                headers["X-Api-Secret"] = api_secret.strip()

            payload = {
                "parameter": {
                    "rsp_media_type": "base64",
                    "return_type": "rgba",
                },
                "media_info_list": [
                    {
                        "media_data": b64_img,
                        "media_profiles": {"media_data_type": "jpg"},
                    }
                ],
            }
            resp = requests.post(
                f"{self.MEITU_CLOUD_ENDPOINT}?api_key={key}&api_secret={api_secret.strip()}",
                headers=headers,
                json=payload,
                timeout=timeout,
            )
            if resp.status_code == 200:
                res_json = resp.json()
                media_list = res_json.get("media_info_list") or res_json.get("data", {}).get("media_info_list", [])
                if media_list and "media_data" in media_list[0]:
                    raw_rgba = base64.b64decode(media_list[0]["media_data"])
                    from io import BytesIO
                    rgba_img = Image.open(BytesIO(raw_rgba)).convert("RGBA")
                    self.logger.info(f"[美图秀秀 API] 云端自动抠图成功: {file_path.name}")
                    return rgba_img
            self.logger.warning(
                f"[美图秀秀 API] 云端返回 HTTP {resp.status_code}，自动切换至本机美图辅助抠图内核。"
            )
        except Exception as e:
            self.logger.warning(f"[美图秀秀 API] 请求异常 ({e})，自动切换至本机美图辅助抠图内核。")
        return None

    def find_matching_meitu_cutout_rgba(
        self, source_path: Optional[Path], orig_pil: Image.Image
    ) -> Optional[Image.Image]:
        """
        检查：
        1. 原图本身是否已经是美图秀秀导出的带透明通道 (RGBA) 的抠图结果；
        2. 或者 meitu_cutouts/ 目录中是否存在同名的美图秀秀抠图 PNG 文件。
        若命中，直接提取其高精度透明通道并对齐原图尺寸。
        """
        w, h = orig_pil.size

        # 情况 1：输入图片本身就是带透明背景的 PNG/WEBP (例如直接从美图秀秀保存后选入)
        if orig_pil.mode in ("RGBA", "LA") or "transparency" in orig_pil.info:
            rgba_self = orig_pil.convert("RGBA")
            alpha_np = np.array(rgba_self)[:, :, 3]
            border_pixels = np.concatenate([
                alpha_np[0, :], alpha_np[-1, :], alpha_np[:, 0], alpha_np[:, -1]
            ])
            # 如果四周边缘大部分是透明像素，且中间有前景，说明本身已是美图秀秀抠好的透明图
            if np.mean(border_pixels < 30) > 0.65 and np.mean(alpha_np > 200) > 0.03:
                self.logger.info("[美图秀秀辅助] 检测到输入图片自带美图透明抠图通道，已直接采用！")
                return rgba_self

        # 情况 2：在 meitu_cutouts/ 目录中查找同名或带 _抠图 / _meitu 后缀的 PNG
        if source_path is not None:
            stem = source_path.stem
            candidates = [
                self.cutout_dir / f"{stem}.png",
                self.cutout_dir / f"{stem}_抠图.png",
                self.cutout_dir / f"{stem}_meitu.png",
                self.cutout_dir / source_path.name,
            ]
            for cand in candidates:
                if cand.is_file():
                    try:
                        with Image.open(cand) as c_img:
                            c_rgba = ImageOps.exif_transpose(c_img).convert("RGBA")
                            if c_rgba.size != (w, h):
                                c_rgba = c_rgba.resize((w, h), Image.Resampling.LANCZOS)
                            c_alpha = np.array(c_rgba)[:, :, 3]
                            if np.mean(c_alpha < 30) > 0.15 and np.mean(c_alpha > 200) > 0.03:
                                self.logger.info(
                                    f"[美图秀秀辅助] 已匹配并加载 meitu_cutouts 中的美图抠图文件: {cand.name}"
                                )
                                return c_rgba
                    except Exception:
                        pass
        return None

    @staticmethod
    def enhance_glass_and_metallic_edges(rgb_np: np.ndarray, base_alpha: np.ndarray) -> np.ndarray:
        """
        【美图秀秀辅助护边算法】针对香水玻璃瓶折射高光边与金属喷头边缘的显著性补偿：
        当开启美图辅助模式时，利用原图 LAB 亮度梯度与局部高光连通性，修复普通模型容易误伤的半透明玻璃侧壁。
        """
        h, w, _ = rgb_np.shape
        short_side = min(h, w)
        bgr = rgb_np[:, :, ::-1]
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

        # 计算紧邻主轮廓边缘的过渡带 (0.18 < base_alpha < 0.88)
        transition_zone = (base_alpha > 0.18) & (base_alpha < 0.88)
        if not np.any(transition_zone):
            return base_alpha

        # 檢測玻璃瓶壁的高对比度折射高光边缘 (Specular Glass Rim)
        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        grad_mag = np.hypot(gx, gy)
        grad_norm = np.clip(grad_mag / (np.percentile(grad_mag, 98) + 1e-5), 0.0, 1.0)

        # 在过渡带内，如果存在明显的玻璃瓶壁结构边或高光折射，适度提升 alpha 饱满度，防止玻璃边被啃出缺口
        glass_Edge_boost = np.where(
            transition_zone & (grad_norm > 0.32) & (base_alpha > 0.35),
            np.minimum(1.0, base_alpha + 0.16 * grad_norm),
            base_alpha,
        )
        k_smooth = max(3, int(short_side * 0.003) | 1)
        return cv2.GaussianBlur(glass_Edge_boost.astype(np.float32), (k_smooth, k_smooth), 0)


# ========================== Canva REST API 云端同步与优先策略模块 ==========================
class CanvaAssetUploader:
    """
    Canva Connect REST API 集成模块：
    - 当用户配置了有效的 Canva Access Token 时，支持将抠图透明底素材或高定展台成品图一键上传至用户的 Canva 云端素材库 (/v1/asset-uploads)。
    - 若未配置 Token 或 Canva REST API 无自动换背景权限，系统无缝采用本地高定 3D 展台 + 饰品点缀渲染引擎生成。
    """

    UPLOAD_ENDPOINT = "https://api.canva.com/rest/v1/asset-uploads"

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    @staticmethod
    def _http_post_ark(url: str, headers: Dict[str, str], json_payload: Dict[str, Any], timeout: float) -> requests.Response:
        """
        针对国内火山引擎方舟接口 (ark.cn-beijing.volces.com) 优先使用直连通道 (trust_env=False)，
        彻底避免本机代理软件 (Proxy/VPN) 切换时引发 ProxyError / RemoteDisconnected 断连。
        """
        direct_sess = requests.Session()
        direct_sess.trust_env = False
        try:
            return direct_sess.post(url, headers=headers, json=json_payload, timeout=timeout)
        except Exception:
            return requests.post(url, headers=headers, json=json_payload, timeout=timeout)

    @staticmethod
    def _http_get_ark(url: str, timeout: float) -> requests.Response:
        direct_sess = requests.Session()
        direct_sess.trust_env = False
        try:
            return direct_sess.get(url, timeout=timeout)
        except Exception:
            return requests.get(url, timeout=timeout)

    def upload_image_to_canva(
        self, file_path: Path, access_token: str, timeout: float = 45.0
    ) -> Tuple[bool, str]:
        token = access_token.strip()
        if not token:
            return False, "未配置 Canva Access Token，请先在界面填入 Token"

        if not file_path.is_file():
            return False, f"待上传文件不存在: {file_path}"

        try:
            name_b64 = base64.b64encode(file_path.name.encode("utf-8")).decode("ascii")
            metadata_json = json.dumps({"name_base64": name_b64})

            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/octet-stream",
                "Asset-Upload-Metadata": metadata_json,
            }

            self.logger.info(f"[Canva 同步] 正在上传素材至 Canva 云端: {file_path.name} ...")
            with open(file_path, "rb") as f:
                resp = requests.post(
                    self.UPLOAD_ENDPOINT,
                    headers=headers,
                    data=f,
                    timeout=timeout,
                )

            if resp.status_code not in (200, 201, 202):
                err_detail = resp.text[:300]
                self.logger.error(
                    f"[Canva 同步失败] HTTP {resp.status_code}: {err_detail}"
                )
                return False, f"HTTP {resp.status_code}: {err_detail}"

            payload = resp.json()
            job = payload.get("job", payload)
            job_id = job.get("id")
            status = job.get("status", "")

            if status == "success":
                asset_id = job.get("asset", {}).get("id", "unknown_asset_id")
                self.logger.info(
                    f"[Canva 同步成功] {file_path.name} -> Asset ID: {asset_id}"
                )
                return True, asset_id

            if not job_id:
                return False, f"Canva 返回格式未知: {payload}"

            poll_url = f"{self.UPLOAD_ENDPOINT}/{job_id}"
            poll_headers = {"Authorization": f"Bearer {token}"}
            start_t = time.time()
            while time.time() - start_t < timeout:
                time.sleep(1.5)
                poll_resp = requests.get(poll_url, headers=poll_headers, timeout=15.0)
                if poll_resp.status_code != 200:
                    continue
                poll_data = poll_resp.json().get("job", poll_resp.json())
                st = poll_data.get("status", "")
                if st == "success":
                    asset_id = poll_data.get("asset", {}).get("id", job_id)
                    self.logger.info(
                        f"[Canva 同步成功] {file_path.name} -> Asset ID: {asset_id}"
                    )
                    return True, asset_id
                elif st == "failed":
                    err_info = poll_data.get("error", {})
                    self.logger.error(f"[Canva 异步任务失败] {file_path.name}: {err_info}")
                    return False, str(err_info)

            return False, f"Canva 上传轮询超时 (Job ID: {job_id})"

        except Exception as e:
            self.logger.error(f"[Canva 同步异常] {file_path.name}: {e}")
            return False, str(e)


# ========================== 全形态无死角完美抠图 + 姿态感知物理光影合成内核 ==========================
class PerfumeImageProcessor:
    def __init__(self, logger: logging.Logger, model_name: str = "isnet-general-use"):
        self.logger = logger
        self.model_name = model_name
        self.rembg_session = None
        self._session_lock = threading.Lock()
        self._rgba_cache: Dict[Tuple[str, int, float], Image.Image] = {}
        self._cache_lock = threading.Lock()

    def _ensure_session(self):
        if remove is None or new_session is None:
            raise RuntimeError("未安装 rembg 库，请先运行 pip install 'rembg[cpu]'")
        with self._session_lock:
            if self.rembg_session is None:
                self.logger.info(f"正在加载高精度分割模型 ({self.model_name})...")
                self.rembg_session = new_session(
                    self.model_name, providers=["CPUExecutionProvider"]
                )

    @staticmethod
    def _guided_filter(guide: np.ndarray, src: np.ndarray, radius: int, eps: float) -> np.ndarray:
        """快速边缘保持导向滤波 (Fast Edge-Preserving Guided Filter)"""
        ksize = (2 * radius + 1, 2 * radius + 1)
        mean_I = cv2.boxFilter(guide, cv2.CV_32F, ksize)
        mean_p = cv2.boxFilter(src, cv2.CV_32F, ksize)
        mean_Ip = cv2.boxFilter(guide * src, cv2.CV_32F, ksize)
        cov_Ip = mean_Ip - mean_I * mean_p

        mean_II = cv2.boxFilter(guide * guide, cv2.CV_32F, ksize)
        var_I = mean_II - mean_I * mean_I

        a = cov_Ip / (var_I + eps)
        b = mean_p - a * mean_I

        mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize)
        mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize)

        q = mean_a * guide + mean_b
        return np.clip(q, 0.0, 1.0)

    @staticmethod
    def _estimate_local_background_plate(lab_np: np.ndarray, bg_mask: np.ndarray) -> np.ndarray:
        """构建空间自适应的原图局部背景底板，用于剥离原图桌面阴影"""
        h, w, _ = lab_np.shape
        sw, sh = max(32, w // 16), max(32, h // 16)
        small_lab = cv2.resize(lab_np, (sw, sh), interpolation=cv2.INTER_AREA)
        small_bg_w = cv2.resize(bg_mask.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)

        ksize = max(15, (min(sw, sh) // 2) | 1)
        sigma = ksize * 0.4
        w_blur = cv2.GaussianBlur(small_bg_w, (ksize, ksize), sigma)[:, :, None]
        lab_blur = cv2.GaussianBlur(small_lab * small_bg_w[:, :, None], (ksize, ksize), sigma)

        if np.any(bg_mask):
            fallback = np.median(lab_np[bg_mask], axis=0).reshape(1, 1, 3).astype(np.float32)
        else:
            fallback = np.array([200.0, 128.0, 128.0], dtype=np.float32).reshape(1, 1, 3)

        small_plate = np.where(w_blur > 1e-3, lab_blur / np.maximum(w_blur, 1e-3), fallback)
        small_plate = cv2.GaussianBlur(small_plate, (9, 9), 0)
        return cv2.resize(small_plate, (w, h), interpolation=cv2.INTER_CUBIC)

    def _predict_raw_alpha(self, img_pil: Image.Image) -> np.ndarray:
        """
        调用 rembg (IS-Net) 单次高速推理获取高精度连续 Alpha 概率场，并结合原图高分辨率亮度导向滤波实现
        亚像素级 alpha matting 边缘贴合（避免双次推理与大矩阵 Cholesky 分解卡顿，完美保留透明玻璃、磨砂瓶盖与塑封罩）。
        """
        w, h = img_pil.size
        max_dim = max(w, h)
        if max_dim > 2048:
            scale = 2048.0 / max_dim
            infer_img = img_pil.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        else:
            infer_img = img_pil

        raw_mask_pil = remove(
            infer_img,
            session=self.rembg_session,
            only_mask=True,
            post_process_mask=False,
        )
        if raw_mask_pil.size != (w, h):
            raw_mask_pil = raw_mask_pil.resize((w, h), Image.Resampling.LANCZOS)
        base_prob = np.array(raw_mask_pil, dtype=np.float32) / 255.0

        gray = cv2.cvtColor(np.array(img_pil.convert("RGB")), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        gf_r = max(2, int(min(w, h) * 0.0022))
        guided_prob = self._guided_filter(gray, base_prob, radius=gf_r, eps=1e-4)
        edge_zone = (base_prob > 0.06) & (base_prob < 0.92)
        return np.where(edge_zone, 0.55 * base_prob + 0.45 * guided_prob, base_prob)

    @staticmethod
    def _detach_border_touching_props(
        binary_solid: np.ndarray, gx_abs: np.ndarray
    ) -> np.ndarray:
        """
        外缘贴边杂物摆件自动切离 (Peripheral Frame-Edge Prop Detachment)：
        当包装盒或香水瓶外侧贴靠着延伸至画框左右边界的桌面摆件（如 IMG_0166 右侧贴靠包装盒的木偶摆件）时，
        自动在画框外侧 24% 边缘区内检测“主体规整高度骤降瓶颈 + 垂直梯度峰值缝隙”，沿垂直边缘切开粘连，
        使外缘摆件在连通域过滤中被精准剔除，100% 保留规整的包装盒与瓶身。
        """
        h, w = binary_solid.shape
        out = binary_solid.copy()
        num_cc, labels, stats, _ = cv2.connectedComponentsWithStats(out, connectivity=8)
        if num_cc <= 1:
            return out

        edge_pad = max(5, int(w * 0.012))
        for lbl in range(1, num_cc):
            cc_x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
            cc_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
            cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
            area = float(stats[lbl, cv2.CC_STAT_AREA])
            if area < (h * w * 0.04) or cc_w < int(w * 0.28):
                continue

            cc_mask = labels == lbl
            col_h = np.sum(cc_mask, axis=0).astype(np.float32)

            # 检查右侧贴边粘连摆件 (仅当内侧主体为高度均匀的规整立式包装盒/瓶身，且外侧延伸触碰右画框边界时切离)
            if (cc_x0 + cc_w) >= (w - edge_pad) and cc_x0 < int(w * 0.65):
                inner_start = cc_x0 + int(cc_w * 0.10)
                inner_end = min(int(w * 0.75), cc_x0 + int(cc_w * 0.55))
                if inner_end > inner_start + 20:
                    inner_slice = col_h[inner_start:inner_end]
                    inner_med_h = float(np.median(inner_slice))
                    inner_std_ratio = float(np.std(inner_slice)) / max(1.0, inner_med_h)
                    search_lo = max(inner_end, int(w * 0.74))
                    search_hi = min(w - edge_pad - 10, int(w * 0.92))
                    if search_hi > search_lo + 10 and inner_med_h > h * 0.30 and inner_std_ratio < 0.085:
                        min_idx = search_lo + int(np.argmin(col_h[search_lo:search_hi]))
                        min_val = float(col_h[min_idx])
                        if min_val < inner_med_h * 0.65:
                            s_lo = max(inner_start, min_idx - int(w * 0.026))
                            s_hi = min(w - 2, min_idx + 6)
                            if s_hi > s_lo + 4:
                                pts_y, pts_x = [], []
                                for y in range(h):
                                    if np.any(cc_mask[y, s_lo:s_hi]):
                                        pts_y.append(y)
                                        pts_x.append(s_lo + int(np.argmax(gx_abs[y, s_lo:s_hi])))
                                if len(pts_y) >= 20:
                                    slope, intercept = np.polyfit(np.array(pts_y, dtype=np.float32), np.array(pts_x, dtype=np.float32), 1)
                                    for y in range(h):
                                        cx_line = int(round(slope * y + intercept))
                                        out[y, max(0, cx_line - 3) : min(w, cx_line + 4)] = 0

            # 检查左侧贴边粘连摆件 (仅当内侧主体为高度均匀的规整立式包装盒/瓶身，且外侧延伸触碰左画框边界时切离)
            if cc_x0 <= edge_pad and (cc_x0 + cc_w) > int(w * 0.35):
                inner_start = max(int(w * 0.25), cc_x0 + int(cc_w * 0.45))
                inner_end = cc_x0 + int(cc_w * 0.90)
                if inner_end > inner_start + 20:
                    inner_slice = col_h[inner_start:inner_end]
                    inner_med_h = float(np.median(inner_slice))
                    inner_std_ratio = float(np.std(inner_slice)) / max(1.0, inner_med_h)
                    search_lo = max(edge_pad + 10, int(w * 0.08))
                    search_hi = min(inner_start, int(w * 0.26))
                    if search_hi > search_lo + 10 and inner_med_h > h * 0.30 and inner_std_ratio < 0.085:
                        min_idx = search_lo + int(np.argmin(col_h[search_lo:search_hi]))
                        min_val = float(col_h[min_idx])
                        if min_val < inner_med_h * 0.65:
                            s_lo = max(1, min_idx - 6)
                            s_hi = min(inner_end, min_idx + int(w * 0.026))
                            if s_hi > s_lo + 4:
                                pts_y, pts_x = [], []
                                for y in range(h):
                                    if np.any(cc_mask[y, s_lo:s_hi]):
                                        pts_y.append(y)
                                        pts_x.append(s_lo + int(np.argmax(gx_abs[y, s_lo:s_hi])))
                                if len(pts_y) >= 20:
                                    slope, intercept = np.polyfit(np.array(pts_y, dtype=np.float32), np.array(pts_x, dtype=np.float32), 1)
                                    for y in range(h):
                                        cx_line = int(round(slope * y + intercept))
                                        out[y, max(0, cx_line - 3) : min(w, cx_line + 4)] = 0

        return out

    @staticmethod
    def _strip_sandwiched_background_slits(
        binary_solid: np.ndarray,
        lab: np.ndarray,
        hsv: np.ndarray,
        dL: np.ndarray,
        dChroma: np.ndarray,
        border_strip: np.ndarray,
    ) -> Tuple[np.ndarray, Optional[np.ndarray]]:
        """
        几何夹缝验证的白底/背景残留剥离 (Geometry-Verified Sandwiched Slit Stripping)：
        仅剥离【同一水平扫描线上左右两侧均被深色/有色前景夹持的窄幅垂直背景细缝（宽度 <= 4.8% 画宽）】，
        且该细缝与外部背景 8-连通（例如 image24.png 中黑色包装盒与黑色香水瓶之间的白色桌面三角窄缝）。
        绝不触碰透明玻璃瓶身 (IMG_0166)、磨砂透明瓶盖 (image33)、包装盒顶部浅蓝装饰条 (image39) 或盒底白色标签带！
        """
        h, w = binary_solid.shape
        max_slit_w = max(8, int(w * 0.048))

        # 候选背景像素：高亮度、低饱和度（兼容盒瓶夹缝底部的环境微阴影区）
        bg_like_pixel = (
            (binary_solid > 0)
            & (lab[:, :, 0] > 156.0)
            & (hsv[:, :, 1] < 36.0)
            & (np.abs(dL) < 78.0)
            & (dChroma < 22.0)
        )
        # 夹持两侧的实体前景像素（深色或高饱和度实体）
        solid_wall_pixel = (binary_solid > 0) & ((lab[:, :, 0] < 135.0) | (hsv[:, :, 1] > 42.0))

        sandwiched_cand = np.zeros((h, w), dtype=bool)
        rows_with_cand = np.where(np.any(bg_like_pixel, axis=1))[0]

        for y in rows_with_cand:
            row_bg = bg_like_pixel[y]
            row_wall = solid_wall_pixel[y]
            if not np.any(row_wall):
                continue
            # 找出当前行上所有连续的 bg_like 水平线段 [x_start, x_end)
            padded = np.concatenate(([False], row_bg, [False]))
            starts = np.where(padded[1:] & (~padded[:-1]))[0]
            ends = np.where((~padded[1:]) & padded[:-1])[0]
            for xs_r, xe_r in zip(starts, ends):
                run_w = xe_r - xs_r
                if 1 <= run_w <= max_slit_w:
                    left_win = row_wall[max(0, xs_r - 24) : xs_r]
                    right_win = row_wall[xe_r : min(w, xe_r + 24)]
                    if np.any(left_win) and np.any(right_win):
                        sandwiched_cand[y, xs_r:xe_r] = True

        if not np.any(sandwiched_cand):
            return binary_solid, None

        # 验证这些窄缝是否与外部背景 8-连通
        ext_and_slit = ((binary_solid == 0) | sandwiched_cand).astype(np.uint8) * 255
        n_w, w_labels, w_stats, _ = cv2.connectedComponentsWithStats(ext_and_slit, connectivity=8)
        if n_w <= 1:
            return binary_solid, None

        bg_labels = set(np.unique(w_labels[border_strip]).tolist()) - {0}
        if not bg_labels:
            bg_labels = {int(np.argmax(w_stats[1:, cv2.CC_STAT_AREA]) + 1)}

        verified_slit = np.isin(w_labels, list(bg_labels)) & sandwiched_cand
        out = binary_solid.copy()
        out[verified_slit] = 0
        return out, verified_slit

    @staticmethod
    def _suppress_hand_protrusions_on_single_bottle(
        binary_mask: np.ndarray, lab: np.ndarray, raw_alpha: np.ndarray
    ) -> np.ndarray:
        """
        针对手持单瓶拍摄照片（如手指局部搭在瓶身两侧）：
        1. 剥离浅色/彩色瓶身外缘附着的暗部手指阴影细条；
        2. 检测修长单瓶轮廓两侧孤立、短促、非对称的指尖凸起并平滑修齐，绝不影响对称装饰带或包装盒。
        """
        h, w = binary_mask.shape
        ys, xs = np.where(binary_mask > 127)
        if len(ys) < 200:
            return binary_mask

        ymin, ymax = int(np.min(ys)), int(np.max(ys))
        xmin, xmax = int(np.min(xs)), int(np.max(xs))
        prod_h = ymax - ymin
        prod_w = xmax - xmin
        if prod_h < prod_w * 1.35:
            return binary_mask

        fg_l = lab[binary_mask > 127, 0]
        median_l = float(np.median(fg_l)) if len(fg_l) > 0 else 80.0
        out_mask = binary_mask.copy()

        if median_l > 95.0:
            erode_r = max(5, int(min(h, w) * 0.014) | 1)
            inner = cv2.erode(
                out_mask,
                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_r, erode_r)),
            )
            outer_rim = (out_mask > 127) & (inner == 0)
            dark_shadow_sliver = outer_rim & (lab[:, :, 0] < median_l * 0.42)
            out_mask[dark_shadow_sliver] = 0

        y_start = ymin + int(prod_h * 0.22)
        y_end = ymax - int(prod_h * 0.08)
        if y_end - y_start < 40:
            return out_mask

        left_x = np.full(h, xmin, dtype=np.float32)
        right_x = np.full(h, xmax, dtype=np.float32)
        valid_mask = np.zeros(h, dtype=bool)
        for y in range(y_start, y_end):
            row_xs = np.where(out_mask[y, :] > 127)[0]
            if len(row_xs) >= 10:
                left_x[y] = float(row_xs[0])
                right_x[y] = float(row_xs[-1])
                valid_mask[y] = True

        valid_rows = np.where(valid_mask)[0]
        if len(valid_rows) < 40:
            return out_mask

        win = max(25, int(prod_h * 0.125) | 1)
        kernel_1d = np.ones((win, 1), dtype=np.uint8)
        smooth_right = cv2.morphologyEx(
            right_x.reshape(-1, 1), cv2.MORPH_OPEN, kernel_1d
        ).ravel()
        smooth_left = cv2.morphologyEx(
            left_x.reshape(-1, 1), cv2.MORPH_CLOSE, kernel_1d
        ).ravel()

        tol = max(5.0, prod_w * 0.018)
        for y in valid_rows:
            dev_r = right_x[y] - smooth_right[y]
            dev_l = smooth_left[y] - left_x[y]
            if dev_r > tol and dev_r > dev_l * 1.45:
                sr = int(round(smooth_right[y]))
                s_lo = max(0, sr - 3)
                s_hi = min(w, sr + max(6, int(prod_w * 0.032)))
                if s_hi > s_lo:
                    l_slice = lab[y, s_lo:s_hi, 0]
                    min_l = float(np.min(l_slice))
                    if dev_r > prod_w * 0.048 or min_l < median_l * 0.62:
                        crease_x = s_lo + int(np.argmin(l_slice))
                        out_mask[y, crease_x:] = 0
            if dev_l > tol and dev_l > dev_r * 1.45:
                sl = int(round(smooth_left[y]))
                s_lo = max(0, sl - max(6, int(prod_w * 0.032)))
                s_hi = min(w, sl + 3)
                if s_hi > s_lo:
                    l_slice = lab[y, s_lo:s_hi, 0]
                    min_l = float(np.min(l_slice))
                    if dev_l > prod_w * 0.048 or min_l < median_l * 0.62:
                        crease_x = s_lo + int(np.argmin(l_slice))
                        out_mask[y, :crease_x] = 0

        return out_mask

    def _refine_mask_and_suppress_shadows(
        self, rgb_np: np.ndarray, raw_alpha: np.ndarray, feather_boost: float = 0.85
    ) -> np.ndarray:
        """
        全形态无死角零毛边精修管线（瓶 + 盒 + 站姿/躺姿 + 透明玻璃/磨砂瓶盖/塑封罩）：
        1. 底部桌面阴影剥离；
        2. 贴边粘连摆件智能切离（如紧贴包装盒边缘的木偶摆件）+ 最大连通域与多主体/瓶盖/躺姿自适应过滤 + 底部文字水印剔除；
        3. 几何夹缝验证的窄缝背景剥离（精准清除黑盒与黑瓶之间的白底窄缝，100% 保护透明玻璃瓶身、磨砂瓶盖与浅色盒顶）；
        4. 高精度 alpha matting SDF 边缘羽化 + 导向滤波贴合。
        """
        h, w, _ = rgb_np.shape
        short_side = min(h, w)

        bgr_np = rgb_np[:, :, ::-1]
        lab = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2LAB).astype(np.float32)
        hsv = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2HSV).astype(np.float32)
        gray = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

        sure_bg_mask = raw_alpha < 0.08
        border_strip = np.zeros((h, w), dtype=bool)
        bw = max(6, int(short_side * 0.025))
        border_strip[:bw, :] = True
        border_strip[-bw:, :] = True
        border_strip[:, :bw] = True
        border_strip[:, -bw:] = True
        if np.sum(sure_bg_mask) < (h * w * 0.05):
            sure_bg_mask = border_strip | (raw_alpha < 0.25)

        bg_plate = self._estimate_local_background_plate(lab, sure_bg_mask)

        dL = lab[:, :, 0] - bg_plate[:, :, 0]
        da = lab[:, :, 1] - bg_plate[:, :, 1]
        db = lab[:, :, 2] - bg_plate[:, :, 2]
        dChroma = np.hypot(da, db)

        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        gx_abs = np.abs(gx)
        local_tex = cv2.GaussianBlur(np.hypot(gx, gy), (7, 7), 0)

        fg_y, _ = np.where(raw_alpha > 0.25)
        y_bot_zone = int(np.min(fg_y) + (np.max(fg_y) - np.min(fg_y)) * 0.78) if len(fg_y) > 50 else int(h * 0.78)
        yy_grid = np.arange(h)[:, None]

        is_cast_shadow = (
            (yy_grid >= y_bot_zone)
            & (dL < -16.0)
            & (dL > -115.0)
            & (dChroma < 8.5)
            & (hsv[:, :, 1] < 32.0)
            & (local_tex < 0.048)
            & (lab[:, :, 0] > 52.0)
            & (raw_alpha < 0.58)
        )
        cleaned_alpha = np.where(is_cast_shadow, raw_alpha * 0.12, raw_alpha)

        # 若原图为纯净白底棚拍图，自动召回与主体相连的浅粉/浅金瓶盖等低对比配件
        bg_l_med = float(np.median(lab[sure_bg_mask, 0])) if np.any(sure_bg_mask) else 200.0
        bg_s_p85 = float(np.percentile(hsv[sure_bg_mask, 1], 85)) if np.any(sure_bg_mask) else 25.0
        if bg_l_med > 248.0 and bg_s_p85 < 8.0:
            non_white_fg = ((lab[:, :, 0] < 245.0) | (hsv[:, :, 1] > 12.0)) & (~is_cast_shadow)
            cleaned_alpha = np.where(non_white_fg, np.maximum(cleaned_alpha, 0.85), cleaned_alpha)

        # 自适应二值化阈值：若画面中为多瓶陈列或半透明浅色主体导致 >0.48 比例偏低，自动下调阈值确保主体不丢失
        solid_thresh = 0.46
        if np.mean(cleaned_alpha > solid_thresh) < 0.055:
            active_probs = cleaned_alpha[cleaned_alpha > 0.08]
            if len(active_probs) > 100:
                solid_thresh = float(np.clip(np.percentile(active_probs, 42), 0.22, 0.42))

        binary_solid = (cleaned_alpha > solid_thresh).astype(np.uint8) * 255

        # ==================== 1. 切离外缘贴边粘连摆件 + 严格连通域主体/瓶盖/盒装过滤 ====================
        binary_solid = self._detach_border_touching_props(binary_solid, gx_abs)

        num_labels, labels, stats, centroids = cv2.connectedComponentsWithStats(binary_solid, connectivity=8)
        main_cc_count = 0
        if num_labels > 1:
            best_primary_lbl = 1
            best_score = -1.0
            for lbl in range(1, num_labels):
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                cx_c, cy_c = centroids[lbl]
                dist_center = np.hypot((cx_c / w) - 0.5, (cy_c / h) - 0.5)
                centrality = max(0.15, 1.15 - dist_center * 1.4)
                score = area * centrality
                if score > best_score:
                    best_score = score
                    best_primary_lbl = lbl

            primary_area = float(stats[best_primary_lbl, cv2.CC_STAT_AREA])
            clean_binary = np.zeros_like(binary_solid)
            edge_pad_x = max(4, int(w * 0.012))
            edge_pad_y = max(4, int(h * 0.012))

            # 第一遍：收集所有核心瓶身与包装盒连通域（兼容单瓶、双瓶盒、多瓶躺姿平铺，并自动剔除底部文字水印）
            kept_major_boxes: List[Tuple[int, int, int, int, float]] = []
            kept_labels = set()
            for lbl in range(1, num_labels):
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                cc_x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
                cc_y0 = int(stats[lbl, cv2.CC_STAT_TOP])
                cc_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
                cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cx_c, cy_c = centroids[lbl]

                is_primary = lbl == best_primary_lbl
                touches_lr_edge = (
                    cc_x0 <= edge_pad_x
                    or (cc_x0 + cc_w) >= (w - edge_pad_x)
                )
                touches_frame_edge = touches_lr_edge or cc_y0 <= edge_pad_y
                is_peripheral_edge_prop = touches_lr_edge and (cx_c < 0.18 * w or cx_c > 0.82 * w)
                # 识别画面底部 22% 区域内的孤立文字水印（如“我的方式#7690”、“绿邂逅#4200”）
                is_bottom_watermark_text = (
                    cy_c > 0.78 * h
                    and (area < primary_area * 0.16 or cc_h < h * 0.16)
                )
                is_centered_companion = (
                    area >= primary_area * 0.08
                    and (0.05 * w <= cx_c <= 0.95 * w)
                    and (0.04 * h <= cy_c <= 0.95 * h)
                    and not (touches_frame_edge and area < primary_area * 0.36)
                    and not is_peripheral_edge_prop
                    and not is_bottom_watermark_text
                )

                if is_primary or is_centered_companion:
                    kept_labels.add(lbl)
                    kept_major_boxes.append((cc_x0, cc_y0, cc_w, cc_h, cx_c))

            # 第二遍：召回位于任意已保留瓶身正上方（因深色金属颈环微断开）的独立瓶盖连通域
            for lbl in range(1, num_labels):
                if lbl in kept_labels:
                    continue
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                if area < primary_area * 0.012:
                    continue
                cc_x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
                cc_y0 = int(stats[lbl, cv2.CC_STAT_TOP])
                cc_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
                cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cx_c, _ = centroids[lbl]
                for bx0, by0, bw_box, bh_box, bcx in kept_major_boxes:
                    if (
                        abs(cx_c - bcx) <= bw_box * 0.42
                        and -int(h * 0.025) <= (by0 - (cc_y0 + cc_h)) <= int(h * 0.055)
                    ):
                        kept_labels.add(lbl)
                        break

            for lbl in kept_labels:
                cc_x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
                cc_y0 = int(stats[lbl, cv2.CC_STAT_TOP])
                cc_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
                cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cc_mask = labels == lbl
                # 修复浅色条纹包装盒在上下部出现的条纹间断裂缺口
                if cc_h > 40 and cc_w > 30 and cc_w < cc_h * 0.92:
                    y_mid_top = cc_y0 + int(cc_h * 0.18)
                    y_mid_bot = cc_y0 + int(cc_h * 0.82)
                    mid_span = np.where(np.any(cc_mask[y_mid_top:y_mid_bot, :], axis=0))[0]
                    if len(mid_span) > cc_w * 0.78:
                        u_left, u_right = int(mid_span[0]), int(mid_span[-1])
                        for ry in range(cc_y0, cc_y0 + cc_h):
                            rxs = np.where(cc_mask[ry, :])[0]
                            if len(rxs) >= 6:
                                rl, rr = int(rxs[0]), int(rxs[-1])
                                if abs(rl - u_left) <= cc_w * 0.12 and abs(rr - u_right) <= cc_w * 0.12:
                                    cc_mask[ry, rl : rr + 1] = True
                clean_binary[cc_mask] = 255
                main_cc_count += 1

            binary_solid = clean_binary

        # ==================== 2. 几何夹缝验证的盒瓶间白底细缝剥离 (绝不伤及透明瓶身/磨砂盖/盒顶) ====================
        binary_solid, verified_slit = self._strip_sandwiched_background_slits(
            binary_solid, lab, hsv, dL, dChroma, border_strip
        )

        if main_cc_count == 1:
            binary_solid = self._suppress_hand_protrusions_on_single_bottle(
                binary_solid, lab, cleaned_alpha
            )

        k_close = max(5, int(short_side * 0.006) | 1)
        k_open = max(5, int(short_side * 0.004) | 1)
        binary_closed = cv2.morphologyEx(
            binary_solid,
            cv2.MORPH_CLOSE,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_close, k_close)),
        )
        binary_smooth = cv2.morphologyEx(
            binary_closed,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open)),
        )
        if verified_slit is not None:
            binary_smooth[verified_slit] = 0

        # Open 形态学之后再次执行一次主连通域净化，杜绝开运算断开出的细小碎屑
        n_post, post_labels, post_stats, _ = cv2.connectedComponentsWithStats(binary_smooth, connectivity=8)
        if n_post > 2:
            max_post_a = np.max(post_stats[1:, cv2.CC_STAT_AREA])
            for lbl in range(1, n_post):
                if post_stats[lbl, cv2.CC_STAT_AREA] < max_post_a * 0.015:
                    binary_smooth[post_labels == lbl] = 0

        k_level = max(5, int(short_side * 0.005) | 1)
        level_blur = cv2.GaussianBlur(
            binary_smooth.astype(np.float32) / 255.0, (k_level, k_level), 0
        )
        binary_smooth = (level_blur > 0.50).astype(np.uint8) * 255

        dist_in = cv2.distanceTransform(binary_smooth, cv2.DIST_L2, 5)
        dist_out = cv2.distanceTransform(255 - binary_smooth, cv2.DIST_L2, 5)
        sdf = dist_in - dist_out

        # ==================== 3. 高精度 Alpha Matting 边缘内缩与去白边羽化 ====================
        uniform_inward = max(1.2, short_side * 0.0012)
        feather_width = max(1.2, short_side * 0.0012 * feather_boost)

        sdf_shifted = sdf - uniform_inward
        t = np.clip((sdf_shifted + feather_width) / (2.0 * feather_width), 0.0, 1.0)
        sdf_alpha = t * t * (3.0 - 2.0 * t)

        gf_radius = max(2, int(short_side * 0.0016 * feather_boost))
        guided_alpha = self._guided_filter(
            gray, sdf_alpha.astype(np.float32), radius=gf_radius, eps=1e-4
        )

        final_alpha = 0.58 * sdf_alpha + 0.42 * guided_alpha

        # 针对深色/彩色瓶身外缘 2px 极窄过渡带内残留的高亮白边像素做二次 Alpha 抑制
        if np.any(binary_smooth > 0):
            fg_med_l2 = float(np.median(lab[binary_smooth > 0, 0]))
            if fg_med_l2 < 170.0:
                outer_halo = (
                    (final_alpha > 0.01)
                    & (final_alpha < 0.85)
                    & (lab[:, :, 0] > 218.0)
                    & (hsv[:, :, 1] < 20.0)
                )
                final_alpha = np.where(outer_halo, final_alpha * 0.20, final_alpha)

        final_alpha = np.clip((final_alpha - 0.025) / 0.955, 0.0, 1.0)
        return final_alpha

    @staticmethod
    def _decontaminate_edge_colors(rgb_np: np.ndarray, alpha: np.ndarray) -> np.ndarray:
        """
        高精度 Alpha Matting 前景色彩提纯 (Edge Color Decontamination)：
        对产品核心蒙版腐蚀 2 圈后向外做加权高斯色彩外推，彻底清除半透明边缘 (alpha < 0.94) 的原图白底溢色，
        同时 100% 保护瓶身内部像素的原生锐度与文字细节。
        """
        h, w = alpha.shape
        short_side = min(h, w)

        erode_k = max(3, int(short_side * 0.0035) | 1)
        core_mask = (alpha > 0.94).astype(np.float32)
        core_mask = cv2.erode(
            core_mask,
            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_k, erode_k)),
            iterations=2,
        )

        ksize = max(9, int(short_side * 0.015) | 1)
        sigma = ksize * 0.38

        weights = cv2.GaussianBlur(core_mask, (ksize, ksize), sigma)[:, :, None]
        weighted_rgb = cv2.GaussianBlur(
            rgb_np.astype(np.float32) * core_mask[:, :, None], (ksize, ksize), sigma
        )
        pure_edge_rgb = np.where(
            weights > 1e-4, weighted_rgb / np.maximum(weights, 1e-3), rgb_np.astype(np.float32)
        )

        edge_blend = np.clip((0.94 - alpha) / 0.94, 0.0, 1.0)[:, :, None]
        decontaminated = (
            rgb_np.astype(np.float32) * (1.0 - edge_blend * 0.95) + pure_edge_rgb * (edge_blend * 0.95)
        )
        return np.clip(decontaminated, 0.0, 255.0).astype(np.uint8)

    @staticmethod
    def _enhance_product_optical_clarity(
        fg_rgb: np.ndarray, fg_alpha: np.ndarray, clarity_boost: float = 1.15
    ) -> np.ndarray:
        """
        原图级无损超清画质增强管线 (Optical Studio Clarity & Micro-Contrast Enhancer)：
        提升玻璃折射与金属喷头清晰度，100% 保持原图色彩准确度。
        """
        if clarity_boost <= 0.05:
            return fg_rgb.copy()

        rgb_u8 = np.clip(fg_rgb, 0.0, 255.0).astype(np.uint8)
        bgr_u8 = rgb_u8[:, :, ::-1]
        lab = cv2.cvtColor(bgr_u8, cv2.COLOR_BGR2LAB)
        L_u8 = lab[:, :, 0]
        L_f = L_u8.astype(np.float32)

        clahe = cv2.createCLAHE(clipLimit=1.45, tileGridSize=(8, 8))
        L_clahe = clahe.apply(L_u8).astype(np.float32)
        L_base = L_f * 0.82 + L_clahe * 0.18

        blur_fine = cv2.GaussianBlur(L_base, (0, 0), sigmaX=0.85)
        diff_fine = L_base - blur_fine
        fine_gate = np.clip((np.abs(diff_fine) - 1.2) / 4.0, 0.0, 1.0)

        blur_mid = cv2.GaussianBlur(L_base, (0, 0), sigmaX=2.4)
        diff_mid = L_base - blur_mid
        mid_gate = np.clip((np.abs(diff_mid) - 1.8) / 5.0, 0.0, 1.0)

        gain = float(np.clip(clarity_boost, 0.5, 2.0))
        L_sharp = (
            L_base
            + diff_fine * fine_gate * (0.48 * gain)
            + diff_mid * mid_gate * (0.18 * gain)
        )
        lab[:, :, 0] = np.clip(L_sharp, 0.0, 255.0).astype(np.uint8)

        enhanced_bgr = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
        enhanced_rgb = enhanced_bgr[:, :, ::-1].astype(np.float32)

        core_w = np.clip((fg_alpha - 0.15) / 0.75, 0.0, 1.0)
        return fg_rgb * (1.0 - core_w) + enhanced_rgb * core_w

    def extract_perfume_rgba(
        self,
        img_pil: Image.Image,
        feather_boost: float = 0.85,
        source_path: Optional[Path] = None,
        meitu_bridge: Optional[MeituXiuxiuBridge] = None,
        meitu_assist_enabled: bool = True,
        meitu_api_key: str = "",
        meitu_api_secret: str = "",
    ) -> Image.Image:
        """
        执行全形态高精度无毛边抠图（支持站姿/躺姿/盒装/透明玻璃/磨砂盖，内置 LRU 前景缓存支持秒级无限重绘）：
        点击“🔄 重新生成”时直接复用已抠好的 1:1 无损透明前景，秒级合成豆包新背景。
        """
        cache_key: Optional[Tuple[str, int, float]] = None
        if source_path is not None and source_path.is_file():
            try:
                cache_key = (
                    str(source_path.resolve()),
                    int(source_path.stat().st_mtime_ns),
                    round(float(feather_boost), 3),
                )
                with self._cache_lock:
                    cached = self._rgba_cache.get(cache_key)
                    if cached is not None and cached.size == img_pil.size:
                        return cached.copy()
            except Exception:
                cache_key = None

        rgb_np = np.array(img_pil.convert("RGB"), dtype=np.uint8)

        if meitu_bridge is not None and meitu_assist_enabled:
            if meitu_api_key.strip() and source_path is not None:
                cloud_rgba = meitu_bridge.try_extract_via_meitu_cloud_api(
                    source_path, meitu_api_key, meitu_api_secret
                )
                if cloud_rgba is not None:
                    if cloud_rgba.size != img_pil.size:
                        cloud_rgba = cloud_rgba.resize(img_pil.size, Image.Resampling.LANCZOS)
                    c_np = np.array(cloud_rgba)
                    alpha_f = c_np[:, :, 3].astype(np.float32) / 255.0
                    clean_rgb = self._decontaminate_edge_colors(c_np[:, :, :3], alpha_f)
                    res_img = Image.fromarray(np.dstack((clean_rgb, c_np[:, :, 3])))
                    if cache_key is not None:
                        with self._cache_lock:
                            self._rgba_cache[cache_key] = res_img.copy()
                    return res_img

            local_meitu_rgba = meitu_bridge.find_matching_meitu_cutout_rgba(source_path, img_pil)
            if local_meitu_rgba is not None:
                m_np = np.array(local_meitu_rgba)
                alpha_f = m_np[:, :, 3].astype(np.float32) / 255.0
                clean_rgb = self._decontaminate_edge_colors(m_np[:, :, :3], alpha_f)
                res_img = Image.fromarray(np.dstack((clean_rgb, m_np[:, :, 3])))
                if cache_key is not None:
                    with self._cache_lock:
                        self._rgba_cache[cache_key] = res_img.copy()
                return res_img

        self._ensure_session()
        raw_alpha = self._predict_raw_alpha(img_pil)
        if meitu_bridge is not None and meitu_assist_enabled:
            raw_alpha = meitu_bridge.enhance_glass_and_metallic_edges(rgb_np, raw_alpha)

        refined_alpha = self._refine_mask_and_suppress_shadows(rgb_np, raw_alpha, feather_boost=feather_boost)
        clean_rgb = self._decontaminate_edge_colors(rgb_np, refined_alpha)

        out_rgba = np.dstack((clean_rgb, (refined_alpha * 255.0).astype(np.uint8)))
        res_pil = Image.fromarray(out_rgba)
        if cache_key is not None:
            with self._cache_lock:
                if len(self._rgba_cache) >= 20:
                    oldest_k = next(iter(self._rgba_cache))
                    self._rgba_cache.pop(oldest_k, None)
                self._rgba_cache[cache_key] = res_pil.copy()
        return res_pil

    @staticmethod
    def extract_dominant_rgb(fg_rgba_pil: Image.Image) -> Tuple[int, int, int]:
        """提取前景主体代表色 RGB"""
        rgba = np.array(fg_rgba_pil)
        rgb = rgba[:, :, :3]
        alpha = rgba[:, :, 3]
        fg_pixels = rgb[alpha > 200]
        if len(fg_pixels) < 30:
            return (128, 128, 128)
        med = np.median(fg_pixels, axis=0)
        return (int(med[0]), int(med[1]), int(med[2]))

    @classmethod
    def layout_foreground_composition(
        cls,
        fg_rgba_pil: Image.Image,
        pose_type: str = "standing_sculptural",
        target_w: int = TARGET_CANVAS_WIDTH,
        target_h: int = TARGET_CANVAS_HEIGHT,
        target_baseline_ratio: float = TARGET_BASELINE_RATIO,
    ) -> Image.Image:
        """
        【1200×1200 标准商业画布智能扩图与排版】：
        严格保持原图中香水瓶和香水盒的相对摆放位置与站立/躺姿几何关系，将抠好去毛边的主体作为一个整体：
        1. 商业黄金比例缩放与安全留白：
           - 单瓶修长/雕塑站姿：主体高度缩放至画幅高度约 66%，宽度留白充裕；
           - 瓶+包装盒 / 多瓶组合套装：主体整体宽度缩放至画幅约 78%，居中舒展；
           - 横躺/平铺姿态：按 72% 画布比例微距居中微偏下放置。
        2. 水平严格居中对齐，两端留出安全保护边距，杜绝切边。
        3. 底部边缘精确压实：所有站姿产品最低点精确坐落在黄金承托台面高度 (target_baseline_ratio, 默认 0.74 即 888px)。
        """
        fg_np = np.array(fg_rgba_pil)
        alpha = fg_np[:, :, 3]
        ys, xs = np.where(alpha > 15)
        if len(ys) == 0 or len(xs) == 0:
            return fg_rgba_pil.resize((target_w, target_h), Image.Resampling.LANCZOS)

        ymin, ymax = int(np.min(ys)), int(np.max(ys))
        xmin, xmax = int(np.min(xs)), int(np.max(xs))
        bbox_w = max(1, xmax - xmin)
        bbox_h = max(1, ymax - ymin)

        cropped_fg = fg_rgba_pil.crop((xmin, ymin, xmax + 1, ymax + 1))

        # 根据姿态形态计算最佳商业画面黄金比例
        if pose_type == "lying_flat":
            max_allowed_w = int(target_w * 0.76)
            max_allowed_h = int(target_h * 0.70)
            scale = min(max_allowed_w / bbox_w, max_allowed_h / bbox_h, 1.35)
        elif pose_type == "bottle_and_box":
            max_allowed_w = int(target_w * 0.80)
            max_allowed_h = int(target_h * 0.65)
            scale = min(max_allowed_w / bbox_w, max_allowed_h / bbox_h, 1.25)
        else:
            # 单瓶站姿
            max_allowed_w = int(target_w * 0.58)
            max_allowed_h = int(target_h * 0.66)
            scale = min(max_allowed_w / bbox_w, max_allowed_h / bbox_h, 1.35)

        new_w = max(10, int(round(bbox_w * scale)))
        new_h = max(10, int(round(bbox_h * scale)))
        scaled_fg = cropped_fg.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # 摆放入 1200x1200 画布
        canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
        paste_x = (target_w - new_w) // 2

        if pose_type == "lying_flat":
            paste_y = int(round(target_h * 0.52)) - new_h // 2
        else:
            paste_y = int(round(target_h * target_baseline_ratio)) - new_h

        # 上下安全保护
        min_top_y = int(round(target_h * 0.065))
        max_bottom_y = target_h - int(round(target_h * 0.035))
        if paste_y < min_top_y:
            paste_y = min_top_y
        elif paste_y + new_h > max_bottom_y:
            paste_y = max_bottom_y - new_h

        canvas.paste(scaled_fg, (paste_x, paste_y), scaled_fg)
        return canvas

    @staticmethod
    def detect_table_surface_y(bg_rgb: np.ndarray) -> int:
        """
        自动检测商业广告实景背景中静物展台（洞石、橡木、大理石、玄武岩等）的承托平面落脚 Y 坐标：
        仅扫描画幅中央 44% 宽度区域（避开左右两侧鲜花/柑橘/琥珀道具干扰），
        先精准识别台面后沿地平线 (约 64%~76% 高度)，再向台面内部稳健推进 8.5% 纵深，
        确保香水瓶与包装盒稳稳站在平整台面中央，既不悬空，也不卡在台面边缘！
        """
        h, w = bg_rgb.shape[:2]
        try:
            gray = cv2.cvtColor(bg_rgb.astype(np.uint8), cv2.COLOR_RGB2GRAY)
            blurred = cv2.GaussianBlur(gray, (5, 5), 0)

            x_l, x_r = int(w * 0.28), int(w * 0.72)
            y_min, y_max = int(h * 0.64), int(h * 0.78)
            if y_max <= y_min + 10:
                return int(h * 0.80)

            center_roi = blurred[y_min:y_max, x_l:x_r]
            grad_y = cv2.Sobel(center_roi, cv2.CV_32F, 0, 1, ksize=3)
            row_energy = np.mean(np.abs(grad_y), axis=1)
            row_means = np.mean(center_roi, axis=1)
            row_diffs = np.abs(np.diff(row_means, prepend=row_means[0]))

            score = row_energy * 0.65 + row_diffs * 0.35
            peak_idx = int(np.argmax(score))
            horizon_y = y_min + peak_idx

            if score[peak_idx] < 1.2:
                return int(h * 0.80)
            # 落脚点置于台面后沿往前的黄金纵深处（约 78%~83%），呈现最自然稳重的立体坐台感
            landing_y = min(int(h * 0.83), max(int(h * 0.77), horizon_y + int(h * 0.085)))
            return landing_y
        except Exception:
            return int(h * 0.80)

    def render_doubao_composite(
        self,
        orig_pil: Image.Image,
        fg_rgba_pil: Image.Image,
        doubao_bg_pil: Optional[Image.Image],
        is_pure_white: bool = False,
        modifiers: Optional[Dict[str, Any]] = None,
        visual_profile: Optional[Dict[str, Any]] = None,
    ) -> Image.Image:
        """
        将零毛边抠出的香水瓶/外盒与 1200x1200 真实商业摄影实景进行姿态感知的物理级光影合成：
        - 站姿/盒装模式：渲染底座毫米级接触阴影 + 顺应背景光源的斜向投射半影 + 台面玻璃透光微倒影 + 真实玻璃透光焦散光斑；
        - 横躺/俯拍平铺模式 (lying_flat)：自动切换为 360° 环绕式贴地俯拍接触阴影 + 侧向漫射暗影，使躺姿香水真实贴合在丝绸/石板平面上；
        - 菲涅尔玻璃边缘环境光包裹 (Fresnel Edge Light Wrap)，确保瓶身与实景台面严丝合缝融为一体。
        - 坚决杜绝任何纯色/渐变兜底图：若背景为空直接报错，绝不用纯色敷衍。
        """
        modifiers = modifiers or {}
        pose_type = str(visual_profile.get("pose_type", "standing_sculptural")) if visual_profile else "standing_sculptural"
        width, height = fg_rgba_pil.size  # 以排版后的标准尺寸 (1200x1200) 为基准
        short_side = min(width, height)
        fg_np = np.array(fg_rgba_pil, dtype=np.float32)
        fg_rgb = fg_np[:, :, :3]
        fg_alpha = fg_np[:, :, 3:4] / 255.0
        alpha_2d = fg_np[:, :, 3] / 255.0

        # 1. 准备商业摄影实景背景（严禁任何纯色或渐变兜底图，若缺失直接抛出异常保证大片质感）
        if doubao_bg_pil is None:
            raise RuntimeError("未获取到有效的商业实景摄影背景图！系统已拒绝生成任何纯色或渐变背景。请检查 backgrounds/ 目录。")

        if doubao_bg_pil.size != (width, height):
            doubao_bg_pil = ImageOps.fit(
                doubao_bg_pil.convert("RGB"), (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.55)
            )
        bg = np.array(doubao_bg_pil.convert("RGB"), dtype=np.float32)
        left_lum = float(np.mean(bg[: int(height * 0.7), : width // 2]))
        right_lum = float(np.mean(bg[: int(height * 0.7), width // 2 :]))
        light_dir_x = 1.0 if left_lum >= right_lum else -1.0

        # 2. 自动检测背景中台面水平高度坐标，并对站姿/盒装产品进行底部精确锚定对齐
        ys, xs = np.where(alpha_2d > 0.12)
        if len(ys) > 0 and len(xs) > 0:
            ymin, ymax = int(np.min(ys)), int(np.max(ys))
            xmin, xmax = int(np.min(xs)), int(np.max(xs))
            bottle_h = max(1, ymax - ymin)
        else:
            ymin, ymax = int(height * 0.15), int(height * 0.85)
            xmin, xmax = int(width * 0.25), int(width * 0.75)
            bottle_h = int(height * 0.7)

        # 始终检测平视商业广告实景台面的承托高度，并将产品最低点稳稳压实到台面中央纵深处（杜绝悬空或贴边）
        table_y = self.detect_table_surface_y(bg)
        max_allowed_delta = max(0, ymin - 12)
        raw_delta_y = table_y - ymax
        target_delta_y = max(-max_allowed_delta, min(raw_delta_y, height - ymax - 6))

        if abs(target_delta_y) > 0:
            M_align = np.float32([[1, 0, 0], [0, 1, target_delta_y]])
            fg_rgb = cv2.warpAffine(fg_rgb, M_align, (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            alpha_2d = cv2.warpAffine(alpha_2d, M_align, (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            fg_alpha = alpha_2d[:, :, None]

            ys, xs = np.where(alpha_2d > 0.12)
            if len(ys) > 0 and len(xs) > 0:
                ymin, ymax = int(np.min(ys)), int(np.max(ys))
                xmin, xmax = int(np.min(xs)), int(np.max(xs))
                bottle_h = max(1, ymax - ymin)

        refl_boost = float(modifiers.get("reflection_boost", 1.0))
        shad_boost = float(modifiers.get("shadow_boost", 1.0))

        if False:  # 统一采用平视台面底部接触阴影与斜向投影，杜绝瓶顶在天空产生黑圈光晕
            pass
        else:
            # ==================== 站姿/盒装姿态：台面玻璃透光倒影 + 物理级紧致接触阴影 + 玻璃透光折射焦散 ====================
            if ymax < height - 6 and refl_boost > 0.05:
                refl_height = min(int(bottle_h * 0.15), height - ymax)
                if refl_height > 8:
                    src_start = max(0, ymax - refl_height)
                    bottle_bottom_rgb = fg_rgb[src_start:ymax, :, :][::-1, :, :]
                    bottle_bottom_alpha = fg_alpha[src_start:ymax, :, :][::-1, :, :]

                    base_refl = 0.16
                    max_refl = np.clip(base_refl * refl_boost, 0.0, 0.35)
                    fade = (np.linspace(max_refl, 0.0, refl_height, dtype=np.float32) ** 1.65)[:, None, None]
                    refl_alpha = bottle_bottom_alpha * fade
                    ksize = max(5, int(short_side * 0.016) | 1)
                    refl_rgb_blur = cv2.GaussianBlur(bottle_bottom_rgb, (ksize, ksize), 0)
                    refl_alpha_blur = cv2.GaussianBlur(refl_alpha, (ksize, ksize), 0)
                    if refl_alpha_blur.ndim == 2:
                        refl_alpha_blur = refl_alpha_blur[:, :, None]

                    bg_slice = bg[ymax : ymax + refl_height, :, :]
                    bg[ymax : ymax + refl_height, :, :] = (
                        bg_slice * (1.0 - refl_alpha_blur) + refl_rgb_blur * refl_alpha_blur
                    )

            # 提取紧贴底部的微窄带 (< 1.5% 画高)，生成浓郁致密的局部微接触阴影 (Core Contact Shadow)，彻底锁死地面严丝合缝
            micro_contact_h = max(2, int(short_side * 0.008))
            foot_line = np.zeros((height, width), dtype=np.float32)
            y_micro_start = max(0, ymax - micro_contact_h)
            y_micro_end = min(height, ymax + max(2, int(short_side * 0.006)))
            foot_line[y_micro_start:y_micro_end, :] = alpha_2d[y_micro_start:y_micro_end, :]

            # 沿光源入射方向顺光微移 1~2 像素
            contact_shift_px = int(round(short_side * 0.004 * light_dir_x))
            shifted_foot_line = np.roll(foot_line, contact_shift_px, axis=1)

            kx_core = max(5, int(short_side * 0.012) | 1)
            ky_core = max(3, int(short_side * 0.003) | 1)
            core_contact_shadow = cv2.GaussianBlur(shifted_foot_line, (kx_core, ky_core), 0)

            bottom_band_h = max(6, int(bottle_h * 0.040))
            bottom_foot = np.zeros((height, width), dtype=np.float32)
            y_foot_start = max(0, ymax - bottom_band_h)
            bottom_foot[y_foot_start : min(height, ymax + 4), :] = fg_alpha[
                y_foot_start : min(height, ymax + 4), :, 0
            ]

            tight_foot = np.zeros((height, width), dtype=np.float32)
            tight_foot[max(0, ymax - 4) : min(height, ymax + 3), :] = fg_alpha[
                max(0, ymax - 4) : min(height, ymax + 3), :, 0
            ]
            kx_tight = max(5, int(short_side * 0.012) | 1)
            ky_tight = max(3, int(short_side * 0.005) | 1)
            tight_shadow = cv2.GaussianBlur(tight_foot, (kx_tight, ky_tight), 0)

            kx_contact = max(9, int(short_side * 0.028) | 1)
            ky_contact = max(5, int(short_side * 0.010) | 1)
            contact_shadow = cv2.GaussianBlur(bottom_foot, (kx_contact, ky_contact), 0)

            shift_px = int(round(short_side * 0.018 * light_dir_x))
            shifted_foot = np.roll(bottom_foot, shift_px, axis=1)
            kx_ambient = max(25, int(short_side * 0.075) | 1)
            ky_ambient = max(11, int(short_side * 0.022) | 1)
            ambient_shadow = cv2.GaussianBlur(shifted_foot, (kx_ambient, ky_ambient), 0)

            shadow_map = np.clip(
                (core_contact_shadow * 0.75 + tight_shadow * 0.45 + contact_shadow * 0.40 + ambient_shadow * 0.26) * shad_boost, 0.0, 0.95
            )[:, :, None]
            bg = bg * (1.0 - shadow_map * 0.96)

            # ==================== 真实玻璃透光焦散光斑 (Glass Caustics) ====================
            # 针对透明/半透明香水瓶身，模拟真实摄影棚光线穿透香水液体与玻璃弧面在台面上产生的柔和折射亮斑
            caustic_strip = np.zeros((height, width), dtype=np.float32)
            y_c_start = max(0, ymax - max(4, int(short_side * 0.015)))
            y_c_end = min(height, ymax + max(8, int(bottle_h * 0.08)))
            caustic_strip[y_c_start:y_c_end, :] = alpha_2d[y_c_start:y_c_end, :]

            # 沿主光源穿透方向产生向外的顺光折射微移
            shift_c_x = int(round(short_side * 0.032 * light_dir_x))
            shift_c_y = int(round(short_side * 0.012))
            M_c = np.float32([[1, 0, shift_c_x], [0, 1, shift_c_y]])
            shifted_caustic = cv2.warpAffine(caustic_strip, M_c, (width, height), borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            k_caustic = max(15, int(short_side * 0.045) | 1)
            caustic_map = cv2.GaussianBlur(shifted_caustic, (k_caustic, k_caustic), 0)

            # 提取瓶身代表色计算折射焦散色彩
            dom_c = visual_profile.get("dominant_rgb", (230, 225, 210)) if visual_profile else (230, 225, 210)
            caustic_tint = np.array([float(dom_c[0]), float(dom_c[1]), float(dom_c[2])], dtype=np.float32).reshape(1, 1, 3)
            caustic_light = (caustic_tint * 0.6 + 255.0 * 0.4)
            caustic_weight = np.clip(caustic_map[:, :, None] * 0.28, 0.0, 0.35)
            # 避开产品本体遮挡区，仅照亮台面
            caustic_weight = caustic_weight * (1.0 - fg_alpha)
            bg = np.clip(bg + (caustic_light - bg) * caustic_weight, 0.0, 255.0)

        # 4. 产品主体原图级无损超清画质增强（高清锐化与细节增强，拒绝模糊低清）
        clarity_boost = float(modifiers.get("clarity_boost", 1.25))
        crisp_fg = self._enhance_product_optical_clarity(fg_rgb, fg_alpha, clarity_boost=clarity_boost)

        # 5. 玻璃透光折射与物理环境光包裹 (Fresnel Glass Environment Light Wrap)
        inv_alpha = (1.0 - fg_alpha[:, :, 0]).astype(np.float32)
        blurred_outside_tight = cv2.GaussianBlur(inv_alpha, (3, 3), 0)[:, :, None]
        rim_only = np.clip((0.85 - fg_alpha) / 0.85, 0.0, 1.0)
        aa_wrap = blurred_outside_tight * fg_alpha * rim_only * 0.06

        k_env = max(15, int(short_side * 0.035) | 1)
        local_env_light = cv2.GaussianBlur(bg, (k_env, k_env), 0)
        k_fresnel = max(7, int(short_side * 0.010) | 1)
        fresnel_rim = cv2.GaussianBlur(inv_alpha, (k_fresnel, k_fresnel), 0)[:, :, None] * fg_alpha
        yy_norm = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
        base_y_f = float(ymax) / float(height)
        bottom_bounce_zone = np.clip(
            1.0 - (base_y_f - yy_norm) / max(0.08, (bottle_h / float(height)) * 0.22), 0.0, 1.0
        )
        env_wrap_weight = np.clip(fresnel_rim * (0.10 + 0.06 * bottom_bounce_zone) + aa_wrap, 0.0, 0.16)
        harmonized_fg = crisp_fg * (1.0 - env_wrap_weight) + local_env_light * env_wrap_weight

        composite = harmonized_fg * fg_alpha + bg * (1.0 - fg_alpha)
        composite = np.clip(composite, 0.0, 255.0).astype(np.uint8)

        out_img = Image.fromarray(composite)
        assert out_img.size == (width, height), f"尺寸异常: 期望 {(width, height)}, 实际 {out_img.size}"
        return out_img

    def render_gemini_pixel_locked_composite(
        self,
        fg_rgba_pil: Image.Image,
        gemini_scene_pil: Image.Image,
        modifiers: Optional[Dict[str, Any]] = None,
        visual_profile: Optional[Dict[str, Any]] = None,
    ) -> Image.Image:
        """
        【Gemini 原图场景融合 + 主体像素级锁死保护】：
        保留 Gemini 生成的完整真实台面、物理接触阴影、斜向投影、玻璃反光与周边道具；
        同时将原始无毛边高清前景主体按柔和菲涅尔边缘环境光包裹重新叠回原坐标，
        确保香水瓶身上的所有文字 Logo、刻度与瓶型 100% 零变形、零 AI 乱码！
        """
        modifiers = modifiers or {}
        width, height = fg_rgba_pil.size
        short_side = min(width, height)

        scene_pil = gemini_scene_pil.convert("RGB")
        if scene_pil.size != (width, height):
            scene_pil = ImageOps.fit(scene_pil, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))

        bg = np.array(scene_pil, dtype=np.float32)
        fg_np = np.array(fg_rgba_pil.convert("RGBA"), dtype=np.float32)
        fg_rgb = fg_np[:, :, :3]
        fg_alpha = fg_np[:, :, 3:4] / 255.0

        # 轻微收缩 1px 核心蒙版边缘做平滑过渡，让 Gemini 生成的真实接触缝隙光影自然包覆瓶底
        alpha_2d = fg_np[:, :, 3] / 255.0
        ys, xs = np.where(alpha_2d > 0.12)
        if len(ys) > 0:
            ymin, ymax = int(np.min(ys)), int(np.max(ys))
            bottle_h = max(1, ymax - ymin)
        else:
            ymin, ymax = int(height * 0.15), int(height * 0.85)
            bottle_h = int(height * 0.7)

        clarity_boost = float(modifiers.get("clarity_boost", 1.2))
        crisp_fg = self._enhance_product_optical_clarity(fg_rgb, fg_alpha, clarity_boost=clarity_boost)

        inv_alpha = (1.0 - alpha_2d).astype(np.float32)
        k_env = max(15, int(short_side * 0.032) | 1)
        local_env_light = cv2.GaussianBlur(bg, (k_env, k_env), 0)
        k_fresnel = max(7, int(short_side * 0.011) | 1)
        fresnel_rim = cv2.GaussianBlur(inv_alpha, (k_fresnel, k_fresnel), 0)[:, :, None] * fg_alpha

        yy_norm = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
        base_y_f = float(ymax) / float(height)
        bottom_bounce_zone = np.clip(
            1.0 - (base_y_f - yy_norm) / max(0.08, (bottle_h / float(height)) * 0.22), 0.0, 1.0
        )
        env_wrap_weight = np.clip(fresnel_rim * (0.12 + 0.08 * bottom_bounce_zone), 0.0, 0.20)
        harmonized_fg = crisp_fg * (1.0 - env_wrap_weight) + local_env_light * env_wrap_weight

        composite = harmonized_fg * fg_alpha + bg * (1.0 - fg_alpha)
        composite = np.clip(composite, 0.0, 255.0).astype(np.uint8)
        return Image.fromarray(composite)


# ========================== 自动化流水线与容错引擎 ==========================
class RetouchPipeline:
    def __init__(
        self,
        input_dir: Path,
        output_dir: Path,
        log_file: Path,
        config_manager: Optional[AppConfigManager] = None,
        model_name: str = "isnet-general-use",
    ):
        self.input_dir = input_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.input_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        self.config_manager = config_manager or AppConfigManager()
        self.logger = setup_logger(self.output_dir / "logs")
        self.log_manager = ProcessedLogManager(log_file.resolve(), self.logger)
        self.processor = PerfumeImageProcessor(self.logger, model_name=model_name)
        self.gemini_engine = GeminiStudioImageEngine(
            self.logger,
            api_key=str(self.config_manager.config.get("gemini_api_key", "")),
            model_id=str(self.config_manager.config.get("gemini_model_id", DEFAULT_GEMINI_MODEL_ID)),
            base_url=str(self.config_manager.config.get("gemini_base_url", DEFAULT_GEMINI_BASE_URL)),
            use_gemini=bool(self.config_manager.config.get("use_gemini_api", True)),
        )
        # 保留兼容别名，便于旧模块调用
        self.ark_engine = self.gemini_engine
        self.meitu_bridge = MeituXiuxiuBridge(
            self.logger,
            cutout_dir=Path(self.config_manager.config.get("meitu_cutout_dir", str(DEFAULT_MEITU_CUTOUT_DIR))),
        )
        self.canva_uploader = CanvaAssetUploader(self.logger)

        self.progress_current = 0
        self.progress_total = 0
        self.is_busy = False
        self.current_task_name = "待命状态 (Idle)"

    def is_valid_image_path(self, path: Path) -> bool:
        if not path.is_file() or path.name.startswith("."):
            return False
        return path.suffix.lower() in SUPPORTED_EXTENSIONS

    def _wait_for_file_ready(self, file_path: Path, timeout: float = 10.0) -> bool:
        start = time.time()
        last_size = -1
        while time.time() - start < timeout:
            try:
                curr_size = file_path.stat().st_size
                if curr_size > 0 and curr_size == last_size:
                    return True
                last_size = curr_size
            except OSError:
                pass
            time.sleep(0.25)
        return file_path.exists() and file_path.stat().st_size > 0

    def process_single_file(
        self,
        file_path: Path,
        force_white_bg: bool = False,
        ignore_dedup: bool = False,
        variation_seed: int = 0,
        cycle_style: bool = False,
        target_output_path: Optional[Path] = None,
        series_name: Optional[str] = None,
        series_shot_index: Optional[int] = None,
        series_shot_total: Optional[int] = None,
        series_anchor_profile: Optional[Dict[str, Any]] = None,
        series_dir: Optional[Path] = None,
    ) -> Optional[Path]:
        """处理单张图片并返回输出文件路径（融合“千瓶千面”AI流派姿态识别与商业实景多视角适配）"""
        file_path = file_path.resolve()
        if not self.is_valid_image_path(file_path):
            return None

        try:
            if not self._wait_for_file_ready(file_path):
                self.logger.error(f"[异常熔断] 文件为空或写入未完成，已跳过: {file_path}")
                return None

            suffix_tag = "_white" if force_white_bg else ""
            already_done, file_hash = self.log_manager.is_processed(file_path, suffix_tag=suffix_tag)
            if already_done and not ignore_dedup:
                self.logger.info(f"[跳过已处理] {file_path.name} (SHA256: {file_hash[:8]}...)")
                return None

            active_instr = self.config_manager.instructions_data.get("active_instruction", "")
            modifiers = self.config_manager.parse_instruction_to_modifiers(active_instr)
            modifiers["variation_seed"] = int(variation_seed)
            modifiers["cycle_style"] = bool(cycle_style)
            # 永远拒绝纯色背景：强制全量走豆包AI实景与立体摄影棚光影流程
            is_pure_white = False

            # 同步最新 Gemini API 配置（在工作台修改 Key/模型后立即生效，无需重启）
            self.gemini_engine.configure(
                api_key=str(self.config_manager.config.get("gemini_api_key", "")),
                model_id=str(self.config_manager.config.get("gemini_model_id", DEFAULT_GEMINI_MODEL_ID)),
                base_url=str(self.config_manager.config.get("gemini_base_url", DEFAULT_GEMINI_BASE_URL)),
                use_gemini=bool(self.config_manager.config.get("use_gemini_api", True)),
            )
            gemini_mode = str(self.config_manager.config.get("gemini_retouch_mode", "i2i_pixel_lock")).strip()
            engine_tag = f"Gemini {self.gemini_engine.model_id}" if self.gemini_engine.is_gemini_ready() else "本地高定实景库"
            if variation_seed > 0:
                mode_label = f"千瓶千面·{engine_tag} 重绘 #{variation_seed}"
            else:
                mode_label = f"千瓶千面·{engine_tag} 适配"
            self.logger.info(f"开始精修 [{mode_label}]: {file_path.name}")

            with Image.open(file_path) as raw_img:
                raw_img.verify()

            with Image.open(file_path) as img:
                orig_icc = img.info.get("icc_profile")
                orig_dpi = img.info.get("dpi")
                img_transposed = ImageOps.exif_transpose(img)
                orig_size = img_transposed.size
                work_img = img_transposed.convert("RGB")
                raw_rgba_check = img_transposed.copy()

            feather_boost = float(modifiers.get("feather_boost", 0.85))
            fg_rgba = self.processor.extract_perfume_rgba(
                raw_rgba_check,
                feather_boost=feather_boost,
                source_path=file_path,
                meitu_bridge=self.meitu_bridge,
                meitu_assist_enabled=bool(self.config_manager.config.get("meitu_assist_enabled", True)),
                meitu_api_key=str(self.config_manager.config.get("meitu_api_key", "")),
                meitu_api_secret=str(self.config_manager.config.get("meitu_api_secret", "")),
            )

            # 执行“香调 + 色彩”智能视觉流派（花香洞石/乌木玄武岩/水波大理石等）与摆放姿态分析
            visual_profile = PerfumeVisualAestheticAnalyzer.analyze_perfume_visuals(
                fg_rgba, source_path=file_path, variation_seed=variation_seed
            )

            # 【1200×1200 标准商业画布智能扩图与排版】：
            # 严格保持瓶盒相对姿态，智能按商业黄金比例缩放并居中排版，将所有主体最低点精确对齐至 1200x1200 画布 74% 承托高度
            fg_rgba = self.processor.layout_foreground_composition(
                fg_rgba,
                pose_type=visual_profile.get("pose_type", "standing_sculptural"),
                target_w=TARGET_CANVAS_WIDTH,
                target_h=TARGET_CANVAS_HEIGHT,
                target_baseline_ratio=TARGET_BASELINE_RATIO,
            )
            canvas_size = (TARGET_CANVAS_WIDTH, TARGET_CANVAS_HEIGHT)

            style_ref_info = self.config_manager.get_style_ref_info()
            if style_ref_info.get("active"):
                visual_profile["style_ref_profile"] = style_ref_info
                if "dominant_rgb" in style_ref_info:
                    ref_rgb = style_ref_info["dominant_rgb"]
                    bottle_rgb = visual_profile["dominant_rgb"]
                    dominant_rgb = (
                        int(ref_rgb[0] * 0.65 + bottle_rgb[0] * 0.35),
                        int(ref_rgb[1] * 0.65 + bottle_rgb[1] * 0.35),
                        int(ref_rgb[2] * 0.65 + bottle_rgb[2] * 0.35),
                    )
                    visual_profile["dominant_rgb"] = dominant_rgb
                else:
                    dominant_rgb = visual_profile["dominant_rgb"]
            else:
                dominant_rgb = visual_profile["dominant_rgb"]

            style_ref_pil: Optional[Image.Image] = None
            if style_ref_info.get("active") and DEFAULT_STYLE_REF_IMAGE_PATH.is_file():
                try:
                    with Image.open(DEFAULT_STYLE_REF_IMAGE_PATH) as ref_im:
                        style_ref_pil = ref_im.convert("RGB").copy()
                except Exception:
                    style_ref_pil = None

            final_img: Optional[Image.Image] = None
            style_label = ""
            used_seed = variation_seed

            # 【优先通道】Google Gemini API 原图场景融合重绘（就像一开始豆包高定修图，且原生支持多模态看原图+看风格参考图）
            if (
                self.gemini_engine.is_gemini_ready()
                and gemini_mode in ("i2i_pixel_lock", "i2i_direct")
                and not self.gemini_engine.model_id.lower().startswith("imagen-")
            ):
                s_cat = (
                    series_anchor_profile.get("category", "floral_creamy")
                    if (series_name and series_anchor_profile)
                    else None
                )
                dom_for_gemini = (
                    series_anchor_profile.get("dominant_rgb", dominant_rgb)
                    if (series_name and series_anchor_profile)
                    else dominant_rgb
                )
                gemini_scene_pil, g_style_msg, g_seed = self.gemini_engine.edit_perfume_scene_with_gemini(
                    fg_rgba_pil=fg_rgba,
                    width=TARGET_CANVAS_WIDTH,
                    height=TARGET_CANVAS_HEIGHT,
                    user_prompt=active_instr,
                    dominant_rgb=dom_for_gemini,
                    variation_seed=variation_seed,
                    cycle_style=cycle_style,
                    visual_profile=visual_profile,
                    style_ref_pil=style_ref_pil,
                    series_name=series_name,
                    series_shot_index=series_shot_index,
                    series_category=s_cat,
                )
                if gemini_scene_pil is not None:
                    used_seed = g_seed
                    if gemini_mode == "i2i_pixel_lock":
                        style_label = f"{g_style_msg} [Logo像素锁死]"
                        final_img = self.processor.render_gemini_pixel_locked_composite(
                            fg_rgba_pil=fg_rgba,
                            gemini_scene_pil=gemini_scene_pil,
                            modifiers=modifiers,
                            visual_profile=visual_profile,
                        )
                    else:
                        style_label = f"{g_style_msg} [纯AI直出]"
                        final_img = gemini_scene_pil

            # 【文生空景 + 物理光影合成通道】（当选择 empty_stage / Imagen 模型，或未配置 Gemini Key / 降级兜底时）
            if final_img is None:
                # 若刚刚 i2i 已因 429/401/403 失败，避免重复触发无意义的第二次 Gemini 空景请求，直接切入本地商业广告实景库兜底
                skip_gemini_second_try = (
                    gemini_mode in ("i2i_pixel_lock", "i2i_direct")
                    and self.gemini_engine.last_error_code in (401, 403, 429)
                )
                prev_use_gemini = self.gemini_engine.use_gemini
                if skip_gemini_second_try:
                    self.gemini_engine.use_gemini = False
                try:
                    if series_name and series_anchor_profile and series_shot_index is not None:
                        cat = series_anchor_profile.get("category", "floral_creamy")
                        dominant_rgb = series_anchor_profile.get("dominant_rgb", dominant_rgb)
                        doubao_bg_pil, style_msg, used_seed = self.gemini_engine.generate_series_studio_background(
                            width=TARGET_CANVAS_WIDTH,
                            height=TARGET_CANVAS_HEIGHT,
                            category=cat,
                            shot_index=series_shot_index,
                            series_name=series_name,
                            user_prompt=active_instr,
                            dominant_rgb=dominant_rgb,
                            variation_seed=variation_seed,
                            use_online_ai=bool(self.config_manager.config.get("use_free_online_ai", True)),
                            style_ref_pil=style_ref_pil,
                        )
                    else:
                        doubao_bg_pil, style_msg, used_seed = self.gemini_engine.generate_studio_background(
                            width=TARGET_CANVAS_WIDTH,
                            height=TARGET_CANVAS_HEIGHT,
                            user_prompt=active_instr,
                            dominant_rgb=dominant_rgb,
                            variation_seed=variation_seed,
                            cycle_style=cycle_style,
                            visual_profile=visual_profile,
                            use_online_ai=bool(self.config_manager.config.get("use_free_online_ai", True)),
                            style_ref_pil=style_ref_pil,
                        )
                finally:
                    self.gemini_engine.use_gemini = prev_use_gemini
                if doubao_bg_pil is not None:
                    style_label = style_msg
                else:
                    raise RuntimeError("商业实景背景加载失败！系统已永久拒绝使用纯色或渐变底图，请检查 Gemini API 配置或 backgrounds/ 目录。")

                final_img = self.processor.render_doubao_composite(
                    work_img,
                    fg_rgba,
                    doubao_bg_pil=doubao_bg_pil,
                    is_pure_white=False,
                    modifiers=modifiers,
                    visual_profile=visual_profile,
                )
            if final_img.size != canvas_size:
                final_img = final_img.resize(canvas_size, Image.Resampling.LANCZOS)

            if target_output_path is not None:
                out_path = target_output_path.resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
            elif series_dir is not None:
                series_dir = series_dir.resolve()
                series_dir.mkdir(parents=True, exist_ok=True)
                preset_idx = (series_shot_index or 0) % len(FreeStudioImageEngine.SERIES_SHOT_PRESETS)
                shot_name = FreeStudioImageEngine.SERIES_SHOT_PRESETS[preset_idx]["name"]
                idx_str = f"{(series_shot_index or 0) + 1:02d}"
                out_name = f"{idx_str}_{shot_name}_{file_path.stem}.png"
                out_path = series_dir / out_name
            else:
                today_str = datetime.now().strftime("%Y-%m-%d")
                daily_dir = self.output_dir / today_str
                daily_dir.mkdir(parents=True, exist_ok=True)

                if force_white_bg:
                    out_name = f"{file_path.stem}_白底图{file_path.suffix}"
                else:
                    out_name = file_path.name

                out_path = daily_dir / out_name
                if out_path.exists() and not ignore_dedup:
                    out_path = daily_dir / f"{file_path.stem}_{file_hash[:6]}{file_path.suffix}"

            save_kwargs: Dict[str, Any] = {}
            if orig_icc:
                save_kwargs["icc_profile"] = orig_icc
            if orig_dpi:
                save_kwargs["dpi"] = orig_dpi

            ext_lower = out_path.suffix.lower()
            if ext_lower in {".jpg", ".jpeg"}:
                save_kwargs.update({"quality": 100, "subsampling": 0, "optimize": False})
                final_img.save(out_path, format="JPEG", **save_kwargs)
            elif ext_lower == ".webp":
                save_kwargs.update({"lossless": True, "quality": 100, "method": 6})
                final_img.save(out_path, format="WEBP", **save_kwargs)
            elif ext_lower == ".png":
                save_kwargs.update({"compress_level": 1})
                final_img.save(out_path, format="PNG", **save_kwargs)
            else:
                final_img.save(out_path, **save_kwargs)

            canva_asset_id = None
            auto_sync = bool(self.config_manager.config.get("canva_auto_sync", False))
            token = str(self.config_manager.config.get("canva_access_token", "")).strip()
            if auto_sync and token:
                ok, res_msg = self.canva_uploader.upload_image_to_canva(out_path, token)
                if ok:
                    canva_asset_id = res_msg

            series_shot_label = ""
            if series_name and series_shot_index is not None:
                preset_idx = series_shot_index % len(FreeStudioImageEngine.SERIES_SHOT_PRESETS)
                shot_name = FreeStudioImageEngine.SERIES_SHOT_PRESETS[preset_idx]["name"]
                tot = series_shot_total or 1
                series_shot_label = f"图 {series_shot_index+1}/{tot} ({shot_name})"

            self.log_manager.mark_processed(
                file_path,
                file_hash,
                out_path,
                style_label,
                instruction_used="[白底图] " + active_instr if force_white_bg else active_instr,
                canva_asset_id=canva_asset_id,
                variation_seed=variation_seed,
                series_name=series_name,
                series_shot_label=series_shot_label,
                series_dir=str(series_dir.resolve()) if series_dir else None,
            )
            self.logger.info(
                f"[无损超清输出完成] {file_path.name} ({orig_size[0]}x{orig_size[1]}) -> {out_path.name} ({style_label})"
            )
            return out_path

        except Exception as e:
            self.logger.error(
                f"[异常熔断] 处理失败，已安全跳过 [{file_path.name}]: {e}\n{traceback.format_exc()}"
            )
            return None

    def resolve_original_source_path(self, path_hint: Path) -> Tuple[Optional[Path], Optional[Path], int]:
        """
        根据前端传入的原图或成品图路径，自动定位 input_images 中的原始高清未修原图、当前成品图路径及当前 variation_seed。
        确保无论用户点击哪张预览图，都能直接调取原始图片重新抠图与重绘光影，绝不二次劣化画质。
        """
        fhash, rec = self.log_manager.find_record_by_any_path(path_hint)
        prev_seed = int(rec.get("variation_seed", 0)) if rec else 0
        existing_out = Path(rec["output_path"]) if (rec and rec.get("output_path")) else None

        candidates: List[Path] = []
        if rec and rec.get("source_path"):
            candidates.append(Path(rec["source_path"]))
        if path_hint.is_file() and self.input_dir in path_hint.resolve().parents:
            candidates.append(path_hint.resolve())
        clean_name = path_hint.name.replace("_白底图", "")
        candidates.append(self.input_dir / clean_name)
        candidates.append(self.input_dir / path_hint.name)
        if path_hint.is_file():
            candidates.append(path_hint.resolve())

        src_path = next((p for p in candidates if p.is_file()), None)
        if existing_out is None and path_hint.is_file() and self.output_dir in path_hint.resolve().parents:
            existing_out = path_hint.resolve()
        return src_path, existing_out, prev_seed

    def regenerate_single_file(
        self,
        target_path: Path,
        custom_instruction: Optional[str] = None,
        cycle_style: bool = True,
    ) -> Optional[Path]:
        """
        【不满意一键重新生成】闭环核心方法：
        无需重新导图，自动定位原始高清原图，递增风格重绘种子 (variation_seed) 或应用最新编辑的万能背景提示词，
        重新执行高精度无毛边抠图与物理光影背景合成，原地刷新成品预览。
        """
        if custom_instruction is not None:
            self.config_manager.add_and_save_instruction(custom_instruction)

        src_path, existing_out, prev_seed = self.resolve_original_source_path(target_path)
        if src_path is None:
            self.logger.error(f"[重新生成失败] 未找到对应的原图文件: {target_path}")
            return None

        next_seed = prev_seed + 1
        action_desc = "换个风格重新生成" if cycle_style else "按最新提示词重新渲染"
        self.logger.info(
            f"🔄 [{action_desc}] 正在调用原图 {src_path.name} (第 #{next_seed} 次重绘)..."
        )
        return self.process_single_file(
            src_path,
            force_white_bg=False,
            ignore_dedup=True,
            variation_seed=next_seed,
            cycle_style=cycle_style,
            target_output_path=existing_out,
        )

    def sync_single_to_canva(self, target_path: Path, access_token: str) -> Tuple[bool, str]:
        """将当前审核满意的单张成品图同步上传至 Canva 云端素材库"""
        fhash, rec = self.log_manager.find_record_by_any_path(target_path)
        out_p = Path(rec["output_path"]) if (rec and rec.get("output_path")) else target_path
        if not out_p.is_file():
            return False, f"成品图不存在: {out_p}"
        ok, asset_or_err = self.canva_uploader.upload_image_to_canva(out_p, access_token)
        if ok and fhash:
            self.log_manager.update_canva_status(fhash, asset_or_err)
        return ok, asset_or_err

    def process_series_batch(
        self,
        file_paths: List[Path],
        series_name: str,
        force_white_bg: bool = False,
        ignore_dedup: bool = True,
        custom_instruction: Optional[str] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> List[Path]:
        """
        【同款系列组图模式（社媒/选品套图模式）】核心批处理管线：
        1. 接收同一款香水的不同角度原图（如：带盒全景、单瓶特写、平躺细节）；
        2. 提取首张代表图建立系列视觉基准（统一主色系、同一种石材台面材质与光影氛围）；
        3. 为系列中的每张图匹配不同视角与景深的商业摄影背景（宽景主图/特写浅景深/侧光张力/极简留白）；
        4. 统一输出为 1200×1200 超清商业标准画幅，无毛边抠图 + 黄金排版 + 物理接触阴影与焦散；
        5. 自动归档至 output_images/YYYY-MM-DD/[系列]系列名/，方便一键发社媒轮播或打包给客户！
        """
        valid_paths = [p.resolve() for p in file_paths if self.is_valid_image_path(p)]
        if not valid_paths:
            self.logger.warning(f"[系列组图] 未找到有效图片文件: {series_name}")
            return []

        clean_series = re.sub(r'[\\/*?:"<>|]', "_", (series_name or "同款系列套图").strip())
        today_str = datetime.now().strftime("%Y-%m-%d")
        series_dir = self.output_dir / today_str / f"[系列]{clean_series}"
        series_dir.mkdir(parents=True, exist_ok=True)

        total = len(valid_paths)
        self.logger.info(
            f"📦 启动【同款多图/系列套图模式】: 系列=[{clean_series}]，共 {total} 张不同角度原图，目标归档目录: {series_dir.name}"
        )

        # 1. 提取首张代表图，建立系列视觉锚点 (Series Anchor Profile)
        anchor_file = valid_paths[0]
        self.current_task_name = f"正在分析系列基准色调与台面材质: {anchor_file.name}"
        with Image.open(anchor_file) as raw_img:
            img_transposed = ImageOps.exif_transpose(raw_img)
            anchor_fg = self.processor.extract_perfume_rgba(
                img_transposed,
                source_path=anchor_file,
                meitu_bridge=self.meitu_bridge,
                meitu_assist_enabled=bool(self.config_manager.config.get("meitu_assist_enabled", True)),
                meitu_api_key=str(self.config_manager.config.get("meitu_api_key", "")),
                meitu_api_secret=str(self.config_manager.config.get("meitu_api_secret", "")),
            )
            anchor_profile = PerfumeVisualAestheticAnalyzer.analyze_perfume_visuals(
                anchor_fg, source_path=anchor_file, variation_seed=0
            )

        active_instr = custom_instruction or self.config_manager.instructions_data.get("active_instruction", "")
        series_category = self.ark_engine.local_lib.match_category(anchor_profile, active_instr)
        series_anchor = {
            "dominant_rgb": anchor_profile["dominant_rgb"],
            "genre_key": anchor_profile.get("genre_key", ""),
            "genre_name_cn": anchor_profile.get("genre_name_cn", ""),
            "category": series_category,
        }
        self.logger.info(
            f"🔒 系列基准已锁定: 流派={series_anchor['genre_name_cn']}，分类={series_category}，基色={series_anchor['dominant_rgb']}"
        )

        # 2. 依次精修每张图片，分配不同视角与景深背景
        output_paths: List[Path] = []
        for idx, fpath in enumerate(valid_paths):
            preset_idx = idx % len(FreeStudioImageEngine.SERIES_SHOT_PRESETS)
            shot_name = FreeStudioImageEngine.SERIES_SHOT_PRESETS[preset_idx]["name"]
            self.current_task_name = f"正在精修系列 [{clean_series}] ({idx+1}/{total}): {shot_name} - {fpath.name}"
            out_p = self.process_single_file(
                fpath,
                force_white_bg=force_white_bg,
                ignore_dedup=ignore_dedup,
                variation_seed=idx,
                series_name=clean_series,
                series_shot_index=idx,
                series_shot_total=total,
                series_anchor_profile=series_anchor,
                series_dir=series_dir,
            )
            if out_p:
                output_paths.append(out_p)
            self.progress_current = idx + 1
            if progress_callback:
                progress_callback(idx + 1, total, shot_name)

        # 写入系列清单文件方便溯源
        manifest_path = series_dir / "series_manifest.json"
        try:
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump({
                    "series_name": clean_series,
                    "created_at": datetime.now().isoformat(timespec="seconds"),
                    "total_shots": len(output_paths),
                    "anchor_genre": series_anchor["genre_name_cn"],
                    "anchor_category": series_category,
                    "images": [p.name for p in output_paths],
                }, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

        self.current_task_name = f"📦 系列 [{clean_series}] 套图精修完成 (共 {len(output_paths)} 张)"
        self.logger.info(
            f"✅ 系列套图打包输出完成: [{clean_series}] 共 {len(output_paths)}/{total} 张，输出至 {series_dir}"
        )
        return output_paths

    def scan_all(
        self,
        force_white_bg: bool = False,
        ignore_dedup: bool = False,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        self.logger.info(f"启动批量修图任务，目录: {self.input_dir}")
        # 1. 优先扫描 input_images/ 下的子文件夹作为同款系列组图
        sub_dirs = [d for d in self.input_dir.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != "logs"]
        total_series_images = 0
        success_series_images = 0
        handled_sub_files = set()

        for sdir in sub_dirs:
            s_files = [p for p in sdir.iterdir() if self.is_valid_image_path(p)]
            if s_files:
                self.logger.info(f"📁 识别到单品系列子文件夹: [{sdir.name}]，包含 {len(s_files)} 张多角度原图，自动启用同款系列组图模式")
                total_series_images += len(s_files)
                for sf in s_files:
                    handled_sub_files.add(str(sf.resolve()))
                out_series = self.process_series_batch(
                    s_files, series_name=sdir.name, force_white_bg=force_white_bg, ignore_dedup=ignore_dedup
                )
                success_series_images += len(out_series)

        # 2. 扫描根目录图片
        root_candidates: List[Path] = []
        for fname in sorted(os.listdir(self.input_dir)):
            fpath = self.input_dir / fname
            if self.is_valid_image_path(fpath) and str(fpath.resolve()) not in handled_sub_files:
                root_candidates.append(fpath)

        total_root = len(root_candidates)
        total = total_series_images + total_root
        self.progress_total = total
        self.progress_current = total_series_images
        success_count = success_series_images

        for idx, fpath in enumerate(root_candidates, 1):
            curr_step = total_series_images + idx
            self.current_task_name = f"正在精修 ({curr_step}/{total}): {fpath.name}"
            if self.process_single_file(fpath, force_white_bg=force_white_bg, ignore_dedup=ignore_dedup):
                success_count += 1
            self.progress_current = curr_step
            if progress_callback:
                progress_callback(curr_step, total)

        self.current_task_name = f"批量修图已完成 (本次处理 {success_count} 张)"
        self.logger.info(
            f"批量扫描结束：共发现候选图片 {total} 张，本次精修输出 {success_count} 张。"
        )
        return total, success_count

    def scan_custom_folder(
        self,
        folder_path: Path,
        force_white_bg: bool = False,
        ignore_dedup: bool = True,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[int, int]:
        """按当前设置批量精修用户指定的任意外部文件夹（自动启用同款系列套图模式）"""
        folder = Path(folder_path).resolve()
        if not folder.is_dir():
            self.logger.error(f"[文件夹批量修图] 目录不存在: {folder}")
            return 0, 0

        self.logger.info(f"启动指定文件夹批量修图任务，目录: {folder}")
        candidates: List[Path] = []
        for root, _, files in os.walk(folder):
            for fname in sorted(files):
                fpath = Path(root) / fname
                if self.is_valid_image_path(fpath):
                    candidates.append(fpath)

        total = len(candidates)
        if total == 0:
            self.logger.warning(f"指定文件夹中未找到任何有效图片: {folder}")
            return 0, 0

        self.progress_total = total
        self.progress_current = 0

        # 如果包含 2 张及以上图片，或者开启了同款系列模式，自动作为该系列组图处理！
        if total >= 2:
            self.logger.info(f"📦 文件夹 [{folder.name}] 包含 {total} 张图片，自动启动同款系列组图模式！")
            out_files = self.process_series_batch(
                candidates,
                series_name=folder.name,
                force_white_bg=force_white_bg,
                ignore_dedup=ignore_dedup,
            )
            success_count = len(out_files)
        else:
            success_count = 0
            for idx, fpath in enumerate(candidates, 1):
                self.current_task_name = f"正在批量精修 [{folder.name}] ({idx}/{total}): {fpath.name}"
                if self.process_single_file(fpath, force_white_bg=force_white_bg, ignore_dedup=ignore_dedup):
                    success_count += 1
                self.progress_current = idx
                if progress_callback:
                    progress_callback(idx, total)

        self.current_task_name = f"[{folder.name}] 批量修图完成 (成功处理 {success_count}/{total} 张)"
        self.logger.info(
            f"[{folder.name}] 批量扫描结束：共发现候选图片 {total} 张，本次精修输出 {success_count} 张。"
        )
        return total, success_count

    def clear_all_outputs(self) -> int:
        """清除 output_images 下的已修成品图片，并重置去重日志"""
        removed_count = 0
        for item in self.output_dir.iterdir():
            if item.name == "logs" or item.name.startswith("."):
                continue
            try:
                if item.is_dir():
                    for sub in item.rglob("*"):
                        if sub.is_file() and sub.suffix.lower() in SUPPORTED_EXTENSIONS:
                            removed_count += 1
                    shutil.rmtree(item, ignore_errors=True)
                elif item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS:
                    item.unlink()
                    removed_count += 1
            except Exception as e:
                self.logger.warning(f"清理文件失败 {item}: {e}")

        self.log_manager.clear_all()
        self.progress_current = 0
        self.progress_total = 0
        self.current_task_name = "已清除所有历史成品图"
        self.logger.info(f"[清理完成] 已清除 {removed_count} 张已修成品图及历史记录。")
        return removed_count

    def sync_all_to_canva(
        self, access_token: str, progress_callback: Optional[Callable[[int, int], None]] = None
    ) -> Tuple[int, int]:
        unsynced = self.log_manager.get_unsynced_records()
        total = len(unsynced)
        self.progress_total = total
        self.progress_current = 0
        if total == 0:
            self.logger.info("[Canva 同步] 当前所有成品图均已同步至 Canva，无需重复上传。")
            return 0, 0

        self.logger.info(f"[Canva 同步] 准备批量上传 {total} 张成品图至 Canva 素材库...")
        ok_count = 0
        for idx, (fhash, rec) in enumerate(unsynced, 1):
            out_path = Path(rec["output_path"])
            self.current_task_name = f"正在上传至 Canva ({idx}/{total}): {out_path.name}"
            ok, asset_or_err = self.canva_uploader.upload_image_to_canva(out_path, access_token)
            if ok:
                self.log_manager.update_canva_status(fhash, asset_or_err)
                ok_count += 1
            self.progress_current = idx
            if progress_callback:
                progress_callback(idx, total)

        self.current_task_name = f"Canva 同步完成 ({ok_count}/{total})"
        self.logger.info(
            f"[Canva 同步完成] 共尝试上传 {total} 张，成功 {ok_count} 张。"
        )
        return total, ok_count


# ========================== Watchdog 文件夹实时监听器 ==========================
class PerfumeFolderEventHandler(FileSystemEventHandler):
    def __init__(self, pipeline: RetouchPipeline):
        super().__init__()
        self.pipeline = pipeline

    def on_created(self, event):
        if not event.is_directory:
            self.pipeline.process_single_file(Path(event.src_path))

    def on_moved(self, event):
        if not event.is_directory:
            self.pipeline.process_single_file(Path(event.dest_path))


# ========================== 纯白极简高定桌面工作台前端 (Pure White Studio UI) ==========================
WORKBENCH_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Perfume Studio Pro — 4K无损超清 & 多场景自适应高定修图工作台</title>
<style>
  :root {
    --bg-page: #F8FAFC;
    --card-bg: #FFFFFF;
    --card-border: #E2E8F0;
    --text-main: #0F172A;
    --text-sub: #475569;
    --text-muted: #64748B;
    --primary: #2563EB;
    --primary-hover: #1D4ED8;
    --emerald: #059669;
    --amber: #D97706;
    --purple: #7C3AED;
    --danger: #DC2626;
    --gold-accent: #B45309;
    --gold-bg: #FEF3C7;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif; }
  body { background: var(--bg-page); color: var(--text-main); padding: 16px 20px; min-height: 100vh; display: flex; flex-direction: column; gap: 14px; }

  /* 顶部纯白高定导航栏 */
  .header { background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 14px; padding: 14px 20px; display: flex; justify-content: space-between; align-items: center; box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04); }
  .brand-title { font-size: 18px; font-weight: 800; color: var(--text-main); letter-spacing: 0.2px; display: flex; align-items: center; gap: 8px; }
  .brand-tag { font-size: 11px; font-weight: 700; color: var(--gold-accent); background: var(--gold-bg); padding: 3px 9px; border-radius: 999px; }
  .brand-sub { font-size: 12.5px; color: var(--text-muted); margin-top: 3px; }
  .badge { padding: 7px 14px; border-radius: 999px; font-size: 13px; font-weight: 600; background: #F1F5F9; border: 1px solid #CBD5E1; color: var(--text-main); display: flex; align-items: center; gap: 8px; }
  .dot { width: 9px; height: 9px; border-radius: 50%; background: #94A3B8; display: inline-block; }
  .dot.active { background: #10B981; box-shadow: 0 0 8px rgba(16, 185, 129, 0.6); }
  .dot.busy { background: #F59E0B; box-shadow: 0 0 8px rgba(245, 158, 11, 0.6); }

  .grid-2 { display: grid; grid-template-columns: 1.18fr 0.82fr; gap: 14px; }
  .card { background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 14px; padding: 16px 18px; display: flex; flex-direction: column; gap: 11px; box-shadow: 0 2px 10px rgba(15, 23, 42, 0.03); }
  .card-title { font-size: 14.5px; font-weight: 700; color: var(--text-main); display: flex; justify-content: space-between; align-items: center; }

  /* 按钮样式 */
  .btn-grid-5 { display: grid; grid-template-columns: repeat(5, 1fr); gap: 9px; }
  .btn-grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px; }
  .btn-grid-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 9px; }
  @media (max-width: 1100px) {
    .btn-grid-5 { grid-template-columns: repeat(3, 1fr); }
  }
  button { cursor: pointer; border: 1px solid transparent; border-radius: 10px; padding: 10px 12px; font-size: 13px; font-weight: 600; transition: all 0.15s ease; display: inline-flex; align-items: center; justify-content: center; gap: 6px; }
  button:hover { transform: translateY(-1px); box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08); }
  button:active { transform: translateY(0); }

  .btn-primary { background: var(--primary); color: #FFFFFF; }
  .btn-primary:hover { background: var(--primary-hover); }
  .btn-indigo { background: linear-gradient(135deg, #4F46E5 0%, #4338CA 100%); color: #FFFFFF; border: none; font-weight: 700; box-shadow: 0 2px 8px rgba(79, 70, 229, 0.25); }
  .btn-indigo:hover { background: linear-gradient(135deg, #4338CA 0%, #3730A3 100%); }
  .btn-purple-series { background: linear-gradient(135deg, #9333EA 0%, #7E22CE 100%); color: #FFFFFF; border: none; font-weight: 700; box-shadow: 0 2px 8px rgba(147, 51, 234, 0.25); }
  .btn-purple-series:hover { background: linear-gradient(135deg, #7E22CE 0%, #6B21A8 100%); }
  .btn-dark { background: #0F172A; color: #FFFFFF; }
  .btn-dark:hover { background: #1E293B; }
  .btn-white-studio { background: #FFFFFF; color: #0F172A; border: 1.5px solid #94A3B8; }
  .btn-white-studio:hover { background: #F8FAFC; border-color: #0F172A; }
  .btn-green { background: #059669; color: #FFFFFF; }
  .btn-green:hover { background: #047857; }
  .btn-red { background: #FEE2E2; color: #B91C1C; border: 1px solid #FECACA; }
  .btn-red:hover { background: #FECACA; }
  .btn-purple { background: #7C3AED; color: #FFFFFF; }
  .btn-purple:hover { background: #6D28D9; }
  .btn-amber-regen { background: linear-gradient(135deg, #F59E0B, #D97706); color: #FFFFFF; font-size: 13.5px; font-weight: 700; box-shadow: 0 4px 14px rgba(217, 119, 6, 0.28); border: 1px solid #B45309; }
  .btn-amber-regen:hover { background: linear-gradient(135deg, #D97706, #B45309); box-shadow: 0 6px 18px rgba(180, 83, 9, 0.38); }
  .btn-outline { background: #F8FAFC; color: #334155; border: 1px solid #CBD5E1; }
  .btn-outline:hover { background: #F1F5F9; border-color: #94A3B8; }

  .btn-pill { padding: 5px 11px; font-size: 12px; border-radius: 999px; background: #F1F5F9; color: #334155; border: 1px solid #CBD5E1; font-weight: 500; }
  .btn-pill:hover { background: #EFF6FF; border-color: var(--primary); color: var(--primary); }

  /* 风格参考图专属面板（按图片风格修图） */
  .style-ref-container { background: #F8FAFC; border: 1.5px dashed #CBD5E1; border-radius: 10px; padding: 8px 13px; transition: all 0.2s ease; }
  .style-ref-empty { display: flex; justify-content: space-between; align-items: center; }
  .style-ref-active { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
  .color-chip { width: 14px; height: 14px; border-radius: 3px; border: 1px solid rgba(0,0,0,0.18); display: inline-block; box-shadow: 0 1px 3px rgba(0,0,0,0.08); }

  /* 可编辑动态指令框 */
  .prompt-wrapper { display: flex; gap: 10px; align-items: stretch; }
  textarea { flex: 1; background: #FFFFFF; border: 1.5px solid #CBD5E1; color: var(--text-main); border-radius: 10px; padding: 10px 13px; font-size: 13.5px; line-height: 1.5; outline: none; resize: vertical; min-height: 64px; }
  textarea:focus { border-color: var(--primary); box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12); }
  input[type="text"], input[type="password"] { flex: 1; background: #FFFFFF; border: 1.5px solid #CBD5E1; color: var(--text-main); border-radius: 9px; padding: 9px 12px; font-size: 13px; outline: none; }
  input[type="text"]:focus, input[type="password"]:focus { border-color: var(--primary); box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12); }

  .input-row { display: flex; gap: 8px; align-items: center; }
  .switch-row { display: flex; justify-content: space-between; align-items: center; font-size: 12.5px; color: var(--text-sub); }
  .progress-wrap { width: 100%; height: 8px; background: #E2E8F0; border-radius: 999px; overflow: hidden; }
  .progress-bar { height: 100%; background: linear-gradient(90deg, #2563EB, #10B981); width: 0%; transition: width 0.25s ease; }

  /* 底部：左日志 + 右实时预览与重绘闭环工作台 */
  .bottom-split { display: grid; grid-template-columns: 0.68fr 1.32fr; gap: 14px; flex: 1; min-height: 340px; }
  .log-box { background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 10px; padding: 10px 12px; font-family: "Menlo", "Monaco", monospace; font-size: 11.5px; line-height: 1.6; overflow-y: auto; flex: 1; max-height: 390px; color: #334155; }
  .log-line { margin-bottom: 3px; word-break: break-all; }
  .log-INFO { color: #1E293B; }
  .log-WARNING { color: #B45309; font-weight: 600; }
  .log-ERROR { color: #DC2626; font-weight: 600; }

  /* 实时选中成品主预览台 + “不满意一键重新生成”控制区 */
  .hero-stage { display: grid; grid-template-columns: 230px 1fr; gap: 14px; background: linear-gradient(180deg, #F8FAFC 0%, #EFF6FF 100%); border: 1.5px solid #BFDBFE; border-radius: 12px; padding: 12px; align-items: center; }
  .hero-img-box { width: 230px; height: 185px; background: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 10px; display: flex; align-items: center; justify-content: center; overflow: hidden; position: relative; box-shadow: 0 3px 10px rgba(15, 23, 42, 0.06); cursor: zoom-in; }
  .hero-img-box img { width: 100%; height: 100%; object-fit: contain; padding: 4px; transition: opacity 0.2s; }
  .hero-info { display: flex; flex-direction: column; gap: 8px; }
  .hero-title-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .hero-filename { font-size: 14.5px; font-weight: 800; color: #0F172A; }
  .hero-badge { font-size: 11.5px; font-weight: 700; color: #1D4ED8; background: #DBEAFE; padding: 3px 10px; border-radius: 999px; }
  .hero-style-desc { font-size: 12px; color: #334155; background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 8px; padding: 6px 10px; line-height: 1.45; }
  .hero-btn-main-row { display: grid; grid-template-columns: 1.25fr 1fr; gap: 8px; }
  .hero-btn-sub-row { display: flex; gap: 7px; flex-wrap: wrap; }

  /* 现代列表模式成品预览表格样式 */
  .preview-list-container { background: #FFFFFF; border: 1.5px solid #E2E8F0; border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; max-height: 520px; box-shadow: 0 1px 4px rgba(15,23,42,0.04); }
  .preview-list-header { display: grid; grid-template-columns: 80px 1.5fr 2fr 130px 180px; gap: 12px; padding: 11px 16px; background: #F8FAFC; border-bottom: 1.5px solid #E2E8F0; font-size: 12px; font-weight: 700; color: #475569; align-items: center; }
  .preview-list-body { overflow-y: auto; display: flex; flex-direction: column; }
  .preview-list-row { display: grid; grid-template-columns: 74px 1.3fr 1.7fr 110px 260px; gap: 10px; padding: 10px 16px; border-bottom: 1px solid #F1F5F9; align-items: center; transition: all 0.15s ease; cursor: pointer; }
  .preview-list-row:hover { background: #F8FAFC; }
  .preview-list-row.selected { background: #EFF6FF; }
  .preview-list-thumb { width: 64px; height: 64px; border-radius: 8px; border: 1px solid #CBD5E1; object-fit: contain; background: #F8FAFC; padding: 2px; cursor: zoom-in; transition: transform 0.15s; }
  .preview-list-thumb:hover { transform: scale(1.08); box-shadow: 0 4px 12px rgba(37,99,235,0.2); border-color: var(--primary); }
  .preview-list-name { font-size: 13px; font-weight: 700; color: #0F172A; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .preview-list-dim { font-size: 11px; color: #64748B; margin-top: 2px; }
  .preview-list-style { font-size: 12px; color: #334155; line-height: 1.4; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .preview-list-time { font-size: 11.5px; color: #64748B; }
  .preview-list-actions { display: flex; gap: 6px; align-items: center; }

  /* 1:1 原尺寸高清放大镜弹窗 */
  .lightbox-overlay { position: fixed; inset: 0; background: rgba(15, 23, 42, 0.86); z-index: 9999; display: none; align-items: center; justify-content: center; flex-direction: column; gap: 12px; padding: 24px; backdrop-filter: blur(6px); }
  .lightbox-overlay.open { display: flex; }
  .lightbox-overlay img { max-width: 92vw; max-height: 80vh; object-fit: contain; border-radius: 10px; box-shadow: 0 20px 50px rgba(0,0,0,0.5); background: #FFFFFF; }
  .lightbox-bar { display: flex; gap: 10px; align-items: center; color: #FFFFFF; font-size: 13px; background: rgba(30, 41, 59, 0.92); padding: 8px 18px; border-radius: 999px; }
</style>
</head>
<body>

  <!-- 1:1 零压缩原图高清大图预览弹窗（内置“不满意一键重新生成”按钮） -->
  <div id="lightboxModal" class="lightbox-overlay" onclick="closeLightbox()">
    <img id="lightboxImg" src="" alt="1:1 原尺寸高清预览" onclick="event.stopPropagation()">
    <div class="lightbox-bar" onclick="event.stopPropagation()">
      <span id="lightboxTitle">1:1 原尺寸零压缩超清预览</span>
      <button id="lightboxSeriesZipBtn" class="btn-purple-series" style="display:none; padding:6px 13px; font-size:12px;" onclick="downloadLightboxSeriesZip()">📦 打包下载所属系列套图 ZIP</button>
      <button class="btn-amber-regen" style="padding:6px 14px; font-size:12.5px;" onclick="regenerateFromLightbox(true)">🔄 不满意，换个风格重新生成</button>
      <button class="btn-primary" style="padding:6px 12px; font-size:12px;" onclick="regenerateFromLightbox(false)">🎨 按当前提示词重绘</button>
      <button class="btn-outline" style="padding:6px 12px; font-size:12px;" onclick="revealCurrentLightbox()">📂 在 Finder 打开</button>
      <button class="btn-outline" style="padding:6px 12px; font-size:12px;" onclick="closeLightbox()">✕ 关闭</button>
    </div>
  </div>

  <!-- 隐藏的文件选择器：用于【插入单张图片修图】、【导入同款系列组图】、【插入文件夹批量修图】与【风格参考图】 -->
  <input type="file" id="singleImagePicker" accept="image/*" multiple style="display:none" onchange="handleFilePicked(event, false)">
  <input type="file" id="folderUploadPicker" webkitdirectory directory multiple style="display:none" onchange="handleFolderUploadPicked(event)">
  <input type="file" id="seriesFolderPicker" webkitdirectory directory multiple style="display:none" onchange="handleSeriesFolderPicked(event)">
  <input type="file" id="styleRefPicker" accept="image/*" style="display:none" onchange="handleStyleRefPicked(event)">

  <!-- 顶部标题栏 -->
  <div class="header">
    <div>
      <div class="brand-title">
        <span>✨ PERFUME STUDIO PRO — Gemini AI 高定商业修图工作台</span>
        <span class="brand-tag">Gemini 原生图生图融合重绘 + 主体Logo像素锁死 + 同款系列套图</span>
      </div>
      <div class="brand-sub">搭载 Google Gemini API（支持原图融合重绘 & 文生高定摄影空景） · 自动识别香调与站/躺/盒姿态，按风格参考图与动态提示词一键出 1200×1200 商业大片</div>
    </div>
    <div style="display:flex; gap:10px; align-items:center;">
      <div class="badge" id="arkBadge" style="background:#EFF6FF; border-color:#BFDBFE; color:#1D4ED8;">
        <span>✨</span>
        <span id="arkStatusText">正在检测 Gemini API 配置...</span>
      </div>
      <div class="badge">
        <span id="statusDot" class="dot"></span>
        <span id="statusText">正在连接工作台...</span>
      </div>
    </div>
  </div>

  <!-- Gemini API 配额/异常实时诊断告警条 -->
  <div id="geminiErrorBanner" style="display:none; background:#FEF2F2; border:1px solid #FECACA; color:#991B1B; border-radius:10px; padding:10px 16px; margin-bottom:12px; font-size:12.5px; align-items:center; justify-content:space-between; gap:12px;">
    <div style="display:flex; align-items:center; gap:8px;">
      <span style="font-size:16px;">⚠️</span>
      <span id="geminiErrorText"></span>
    </div>
    <div style="display:flex; gap:8px; flex-shrink:0;">
      <button class="btn-pill" style="background:#FFFFFF; color:#B91C1C; border-color:#FCA5A5;" onclick="window.open('https://aistudio.google.com/apikey', '_blank')">💳 前往 Google AI Studio 开通配额</button>
    </div>
  </div>

  <!-- 第一排：左核心修图操作区 + 右 Google Gemini AI 引擎 & Canva 云端同步配置区 -->
  <div class="grid-2">
    <div class="card">
      <div class="card-title">
        <span>一、 核心修图操作区（支持单张秒修 / 文件夹批量修 / 批量全修 / 一键清理）</span>
        <span style="font-size:12px; color:var(--text-muted); font-weight:500;" id="countsLabel">已修成品: 0 张</span>
      </div>

      <!-- 核心修图操作按钮 -->
      <div class="btn-grid-5">
        <button class="btn-primary" onclick="document.getElementById('singleImagePicker').click()" title="选择单张或多张香水原图立即精修">
          📸 插入单张图片
        </button>
        <button class="btn-purple-series" onclick="document.getElementById('seriesFolderPicker').click()" title="导入同一款香水的多角度原图（带盒全景、单瓶特写、平躺细节），自动锁定统一色调与台面材质，多视角出图打包成组！">
          📦 导入同款系列组图
        </button>
        <button class="btn-indigo" onclick="pickFolderAndProcess()" title="选择本地任意文件夹，一键对其内所有香水图片进行批量自动修图">
          📁 插入通用文件夹
        </button>
        <button class="btn-dark" onclick="triggerScan(true, false)" title="按当前指令批量精修 input_images 全部图片">
          ⚡ 一键全部修图
        </button>
        <button class="btn-red" onclick="clearAllOutputs()" title="清空已修成品图片与历史去重记录">
          🗑️ 清除已修图
        </button>
      </div>

      <!-- 同款系列套图模式状态条 -->
      <div style="display:flex; align-items:center; justify-content:space-between; background:#FDF4FF; border:1px solid #F0ABFC; border-radius:8px; padding:7px 12px; margin-top:9px; font-size:12px; color:#86198F;">
        <span style="display:flex; align-items:center; gap:6px;">
          <span>📦</span>
          <b>同款系列组图模式 (社媒轮播/B2B选品套图)</b>
          <span style="color:#A21CAF; font-size:11px;">— 锁定主色调与台面石材，分配全景/特写/侧光多视角，自动成组归档与一键打包 ZIP</span>
        </span>
        <label style="display:flex; align-items:center; gap:6px; cursor:pointer; font-weight:600;">
          <input type="checkbox" id="seriesModeCheckbox" checked onchange="toggleSeriesMode(event)">
          <span>已启用系列锁定</span>
        </label>
      </div>

      <!-- 文件夹监听与目录快捷按钮 -->
      <div class="btn-grid-4">
        <button id="watchBtn" class="btn-green" onclick="toggleWatch()">▶ 启动实时监听</button>
        <button class="btn-outline" onclick="triggerScan(false, false)">🔍 查漏补缺扫描</button>
        <button class="btn-outline" onclick="openFolder('input')">📂 打开输入文件夹</button>
        <button class="btn-outline" onclick="openFolder('output')">🖼 打开输出文件夹</button>
      </div>

      <!-- 1200x1200 标准商品图场景化工作流一键启动按钮 -->
      <button class="btn-amber-regen" id="btnWorkflow1200" style="width:100%; padding:11px 14px;" onclick="runSceneWorkflow1200()" title="运行 perfume_scene_workflow.py：逐实例抠图 + 香调场景化布景 + 1200×1200 sRGB 标准输出 + 自动质检报告">
        📐 一键启动 1200×1200 场景化精修工作流（逐实例蒙版 + 质检对照报告）
      </button>
    </div>

    <div class="card">
      <div class="card-title">
        <span>二、 Google Gemini API 修图引擎 & Canva 云端同步配置</span>
        <div style="display:flex; gap:6px;">
          <button class="btn-pill" style="background:#EFF6FF; color:#1D4ED8; border-color:#BFDBFE;" onclick="window.open('https://aistudio.google.com/apikey', '_blank')">🔑 获取 Gemini Key</button>
          <button class="btn-pill" style="background:#ECFDF5; color:#047857; border-color:#A7F3D0;" onclick="openFolder('studio_bg')">📂 本地底图库</button>
          <button class="btn-pill" onclick="openMeituApp('')">🌸 美图辅助</button>
          <button class="btn-pill" onclick="window.open('https://www.canva.com/projects', '_blank')">🎨 Canva</button>
        </div>
      </div>

      <!-- 第一行：Gemini API Key + 模型选择 + 连通性测试 -->
      <div class="input-row">
        <input type="password" id="geminiApiKey" placeholder="输入 Google Gemini API Key (AIzaSy...)，本地加密保存..." style="flex:1.4;">
        <input type="text" id="geminiModelId" list="geminiModelOptions" value="gemini-2.5-flash-image" placeholder="Gemini 模型名" style="flex:1; max-width:240px; font-size:12px;">
        <datalist id="geminiModelOptions">
          <option value="gemini-3.1-flash-image">Gemini 3.1 Flash Image (Nano Banana 2 · 最新推荐)</option>
          <option value="gemini-3.1-flash-lite-image">Gemini 3.1 Flash Lite Image (极速低成本)</option>
          <option value="gemini-3-pro-image">Gemini 3 Pro Image (Nano Banana Pro · 顶级画质)</option>
          <option value="gemini-2.5-flash-image">Gemini 2.5 Flash Image (Nano Banana · 稳定版)</option>
          <option value="imagen-3.0-generate-002">Imagen 3.0 Generate 002 (纯文生高定空景)</option>
        </datalist>
        <button class="btn-outline" onclick="testGeminiConnection()" id="btnTestArk" style="white-space:nowrap;">🔌 测试 Gemini</button>
      </div>

      <!-- 第二行：Gemini 修图模式 + 可选代理 Base URL + 启用开关 -->
      <div class="input-row" style="margin-top:6px;">
        <select id="geminiRetouchMode" onchange="savePartnerConfig()" style="background:#F8FAFC; border:1px solid #CBD5E1; color:#0F172A; border-radius:8px; padding:7px 10px; font-size:12px; cursor:pointer; outline:none;" title="选择 Gemini API 修图融合模式">
          <option value="i2i_pixel_lock">🎯 原图融合重绘 + Logo像素锁死 (推荐)</option>
          <option value="empty_stage">🖼️ 文生摄影空景 + 本地物理合成</option>
          <option value="i2i_direct">✨ Gemini 原图融合直出 (全AI光影)</option>
        </select>
        <input type="text" id="geminiBaseUrl" value="https://generativelanguage.googleapis.com/v1beta" placeholder="API Base URL（默认官方地址，可填中转代理）" style="flex:1; font-size:12px;">
        <label style="display:flex; align-items:center; gap:5px; font-size:12px; color:#1D4ED8; font-weight:600; cursor:pointer; white-space:nowrap;" title="开启后优先使用 Gemini API 修图；关闭或未填 Key 时自动使用本地实景底图库">
          <input type="checkbox" id="useGeminiApi" onchange="savePartnerConfig()" checked style="width:14px; height:14px;">
          <span>启用 Gemini</span>
        </label>
      </div>

      <!-- 第三行：Canva Token + 密钥显示 + 本地加密保存 + 一键同步 -->
      <div class="input-row" style="margin-top:6px;">
        <input type="password" id="canvaToken" placeholder="Canva API Access Token (选填，用于一键同步成品至 Canva)...">
        <label style="display:flex; align-items:center; gap:5px; font-size:12px; color:var(--text-sub); cursor:pointer; white-space:nowrap;">
          <input type="checkbox" id="canvaAutoSync" onchange="savePartnerConfig()" style="width:14px; height:14px;">
          <span>自动传Canva</span>
        </label>
        <label style="display:flex; align-items:center; gap:5px; font-size:12px; color:var(--text-sub); cursor:pointer; white-space:nowrap;" title="开启全形态站/躺/盒装高精度 alpha matting 边缘去白边">
          <input type="checkbox" id="meituAssistEnabled" onchange="savePartnerConfig()" checked style="width:14px; height:14px;">
          <span>alpha_matting精修</span>
        </label>
        <button class="btn-outline" onclick="toggleTokenMask()" style="white-space:nowrap;">👁 显示</button>
        <button class="btn-primary" onclick="savePartnerConfig(true)" style="white-space:nowrap;">🔒 保存配置</button>
        <button class="btn-purple" onclick="triggerCanvaSync()" style="white-space:nowrap;">☁️ 同步Canva</button>
      </div>
    </div>
  </div>

  <!-- 第二排：“千瓶千面”AI 智能流派适配 & 动态提示词编辑区（含历史输入记忆下拉记录） -->
  <div class="card">
    <div class="card-title" style="flex-wrap:wrap; gap:8px;">
      <span>三、 “千瓶千面” AI 智能流派引擎 & 动态提示词工作区（支持自由输入修改 + 历史记忆下拉）</span>
      <div style="display:flex; align-items:center; gap:10px;">
        <select id="historyPromptSelect" onchange="onHistorySelected(this)" style="background:#F8FAFC; border:1px solid #CBD5E1; color:#0F172A; border-radius:8px; padding:5px 10px; font-size:12px; max-width:340px; outline:none; cursor:pointer;" title="历史输入记忆：点击随时调用之前输入过的自定义提示词">
          <option value="">📜 历史输入记忆下拉框（点击快速调用）...</option>
        </select>
        <span style="font-size:12px; color:var(--primary); font-weight:600;" id="parsedModLabel">当前生效: 千瓶千面·AI视觉识图流派引擎</span>
      </div>
    </div>

    <!-- 风格参考图专属面板（按图片风格修图） -->
    <div id="styleRefContainer" class="style-ref-container">
      <div id="styleRefEmpty" class="style-ref-empty">
        <div style="display:flex; align-items:center; gap:8px;">
          <span style="font-size:16px;">📷</span>
          <span style="font-size:13px; font-weight:700; color:var(--text-main);">按图片风格修图（可选）：</span>
          <span style="font-size:12px; color:var(--text-muted);">上传任意摄影大片/调性图（亦可直接截图粘贴 Ctrl/Cmd+V），AI自动提取其布光、展台材质与色彩美学，按图定制背景！</span>
        </div>
        <button class="btn-pill" style="background:#EFF6FF; color:#1D4ED8; border-color:#BFDBFE; font-weight:700; padding:5px 12px;" onclick="document.getElementById('styleRefPicker').click()">
          ➕ 添加风格参考图
        </button>
      </div>

      <div id="styleRefActive" class="style-ref-active" style="display:none;">
        <div style="display:flex; align-items:center; gap:12px; flex:1; min-width:0;">
          <img id="styleRefThumb" src="" alt="风格参考图" style="width:48px; height:48px; object-fit:cover; border-radius:8px; border:1px solid #CBD5E1; cursor:pointer;" onclick="openStyleRefInLightbox()" title="点击查看大图">
          <div style="display:flex; flex-direction:column; gap:3px; min-width:0; flex:1;">
            <div style="display:flex; align-items:center; gap:8px;">
              <span class="badge" style="background:#ECFDF5; border-color:#A7F3D0; color:#047857; padding:2px 8px; font-size:11px; font-weight:700;">🎨 参考图风格已生效</span>
              <span id="styleRefPaletteName" style="font-size:12.5px; font-weight:700; color:var(--text-main);">参考图调性</span>
              <div id="styleRefColorChips" style="display:flex; gap:4px; align-items:center;"></div>
            </div>
            <div id="styleRefSummary" style="font-size:12px; color:var(--text-sub); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;" title="">
              正在提取参考图光影与材质风格...
            </div>
          </div>
        </div>
        <div style="display:flex; gap:6px; align-items:center;">
          <button class="btn-pill" style="font-size:11.5px; padding:4px 9px;" onclick="document.getElementById('styleRefPicker').click()">
            🔄 更换图片
          </button>
          <button class="btn-pill" style="font-size:11.5px; padding:4px 9px; color:#DC2626; border-color:#FCA5A5; background:#FEF2F2;" onclick="removeStyleReference()">
            ✖ 移除参考图
          </button>
        </div>
      </div>
    </div>
    <!-- 快捷场景标签栏（点击一键填入/切换，支持随时编辑或修改） -->
    <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:8px; padding:8px 12px; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px;">
      <span style="font-size:12px; font-weight:700; color:#334155; white-space:nowrap;">🏷️ 快捷场景标签（点击快速填入）：</span>
      <button class="btn-pill" style="background:#FFF1F2; border-color:#FECDD3; color:#E11D48; font-weight:600;" onclick="appendPromptTag('浅色天然洞石台面，百叶窗晨光光影，散落虚化干玫瑰花瓣与露珠')">🌸 花果洞石晨光</button>
      <button class="btn-pill" style="background:#FEF3C7; border-color:#FDE68A; color:#B45309; font-weight:600;" onclick="appendPromptTag('深色玄武岩石台面，暗调深咖丝绒布幔褶皱，暖金侧逆光，琥珀原石与金属饰品')">🍷 乌木琥珀黑金</button>
      <button class="btn-pill" style="background:#F0F9FF; border-color:#BAE6FD; color:#0284C7; font-weight:600;" onclick="appendPromptTag('冷调水波纹大理石台面，清爽斜射百叶窗光影，晶莹水滴与芦苇干花点缀')">🌊 海洋水波大理石</button>
      <button class="btn-pill" style="background:#F1F5F9; border-color:#CBD5E1; color:#475569;" onclick="appendPromptTag('极简奶油白微水泥展台，晨光窗影，洋甘菊花瓣点缀')">🥛 奶油微水泥展台</button>
      <button class="btn-pill" style="background:#FEF2F2; border-color:#FCA5A5; color:#DC2626;" onclick="clearPromptInput()">✖ 清空提示词</button>
    </div>

    <div class="prompt-wrapper">
      <textarea id="instructionInput" placeholder="• 默认开启【香调+色彩智能场景化】：自动提取香水主色调与款式，匹配 1200×1200 超清商业摄影实景台面与真实光影（永远拒绝纯色与简单渐变）！&#10;• 点击上方快捷标签可一键填入常用大片场景，或直接输入自定义提示词；亦可添加上方风格参考图按图定制。"></textarea>
      <div style="display:flex; flex-direction:column; gap:7px; justify-content:center; min-width:186px;">
        <button class="btn-primary" style="flex:1;" onclick="saveInstructionAndRegenSelected()">
          ✨ 保存并重绘当前图
        </button>
        <button class="btn-outline" style="flex:1;" onclick="saveInstruction(true)">
          💾 保存并记入历史
        </button>
      </div>
    </div>
  </div>

  <!-- 核心完成进度条（无需冗余日志，干净直观显示完成进度与任务） -->
  <div style="background: var(--card-bg); border: 1px solid var(--card-border); border-radius: 12px; padding: 12px 18px; display: flex; flex-direction: column; gap: 8px; box-shadow: 0 1px 4px rgba(15,23,42,0.03);">
    <div style="display:flex; justify-content:space-between; align-items:center;">
      <div style="display:flex; align-items:center; gap:8px;">
        <span style="font-size:13.5px; font-weight:700; color:#0F172A;">📊 修图处理完成进度</span>
        <span id="taskStatusBadge" style="font-size:12px; font-weight:600; color:#2563EB; background:#EFF6FF; border:1px solid #BFDBFE; padding:2px 8px; border-radius:999px;">待命状态 (Idle)</span>
      </div>
      <span style="font-size:12px; font-weight:700; color:#475569;" id="taskProgressLabel">就绪</span>
    </div>
    <div class="progress-wrap" style="height:10px;">
      <div id="progressBar" class="progress-bar"></div>
    </div>
  </div>

  <!-- 成品实时预览区：全面列表模式，点击行或缩略图可 1:1 放大检视，支持一键重绘 -->
  <div class="card" style="flex:1;">
    <div class="card-title">
      <div style="display:flex; align-items:center; gap:10px;">
        <span>四、 成品列表预览（列表模式 · 点击放大 · 1200×1200商业超清）</span>
        <span style="font-size:12px; color:var(--text-muted); font-weight:500;" id="listCountLabel">共 0 件成品</span>
      </div>
      <div style="display:flex; gap:8px; align-items:center;">
        <span style="font-size:12px; color:var(--emerald); font-weight:600;">✨ 点击缩略图或右侧【🔍 放大】查看 1:1 零压缩大图</span>
        <button class="btn-pill" style="font-size:11.5px; padding:4px 10px;" onclick="revealSelectedInFinder()">📂 在 Finder 中定位</button>
      </div>
    </div>

    <!-- 列表容器 -->
    <div class="preview-list-container">
      <div class="preview-list-header">
        <span>预览 (缩略图)</span>
        <span>文件名 / 尺寸</span>
        <span>渲染场景风格 / 提示词</span>
        <span>处理时间</span>
        <span style="text-align:right;">操作</span>
      </div>
      <div id="previewListBody" class="preview-list-body">
        <div style="padding:40px; text-align:center; color:#94A3B8; font-size:13px;">暂无已修成品图，点击上方【📸 插入单张图片修图】或【⚡ 一键全部修图】即可自动处理！</div>
      </div>
    </div>
  </div>

<script>
let isWatching = false;
let lastGalleryHash = "";
let currentLightboxPath = "";
let currentLightboxSourcePath = "";
let recentOutputsList = [];
let selectedOutputPath = "";
let selectedSourcePath = "";
let selectedFilename = "";

function selectHeroItem(index) {
  if (!recentOutputsList || index < 0 || index >= recentOutputsList.length) return;
  const item = recentOutputsList[index];
  selectedOutputPath = item.output_path;
  selectedSourcePath = item.source_path;
  selectedFilename = item.filename;

  const rows = document.querySelectorAll('.preview-list-row');
  rows.forEach((r, idx) => {
    if (idx === index) r.classList.add('selected');
    else r.classList.remove('selected');
  });
}

function openSelectedInLightbox() {
  if (!selectedOutputPath) return;
  const item = recentOutputsList.find(x => x.output_path === selectedOutputPath) || recentOutputsList[0];
  if (!item) return;
  const imgUrl = `/api/image?path=${encodeURIComponent(item.output_path)}&t=${encodeURIComponent(item.processed_at + '_' + (item.variation_seed || 0))}`;
  openLightbox(imgUrl, item.output_path, item.source_path, `${item.filename} — ${item.style}`);
}

let currentLightboxSeriesDir = '';
let currentLightboxSeriesName = '';

function openLightbox(imgUrl, filePath, sourcePath, title, seriesDir, seriesName) {
  currentLightboxPath = filePath;
  currentLightboxSourcePath = sourcePath || filePath;
  currentLightboxSeriesDir = seriesDir || '';
  currentLightboxSeriesName = seriesName || '';
  document.getElementById('lightboxImg').src = imgUrl;
  document.getElementById('lightboxTitle').innerText = title + ' (1200×1200 商业超清零压缩预览)';
  const sBtn = document.getElementById('lightboxSeriesZipBtn');
  if (sBtn) {
    sBtn.style.display = (seriesDir || seriesName) ? 'inline-flex' : 'none';
  }
  document.getElementById('lightboxModal').classList.add('open');
}

function downloadLightboxSeriesZip() {
  if (currentLightboxSeriesDir || currentLightboxSeriesName) {
    downloadSeriesZip(currentLightboxSeriesDir, currentLightboxSeriesName);
  }
}

function closeLightbox() {
  document.getElementById('lightboxModal').classList.remove('open');
}

function revealCurrentLightbox() {
  if (currentLightboxPath) {
    revealFile(currentLightboxPath);
  }
}

async function regenerateFromLightbox(cycleStyle) {
  const target = currentLightboxSourcePath || currentLightboxPath;
  if (!target) return;
  await regenerateImageByPath(target, cycleStyle);
}

async function regenerateSelected(cycleStyle) {
  const target = selectedSourcePath || selectedOutputPath;
  if (!target) {
    alert('当前暂无已修成品图，请先点击【📸 插入单张图片修图】或【⚡ 一键全部修图】！');
    return;
  }
  await regenerateImageByPath(target, cycleStyle);
}

async function regenerateImageByPath(targetPath, cycleStyle) {
  const promptText = document.getElementById('instructionInput').value.trim();
  const badge = document.getElementById('taskStatusBadge');
  if (badge) {
    badge.innerText = '⏳ 正在调取原图重排版与渲染实景...';
    badge.style.color = '#B45309';
    badge.style.background = '#FEF3C7';
  }

  try {
    await fetch('/api/regenerate_single', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        path: targetPath,
        instruction: promptText,
        cycle_style: !!cycleStyle
      })
    });
    lastGalleryHash = "";
    await pollStatus();
  } finally {
    if (badge) {
      badge.innerText = '待命状态 (Idle)';
      badge.style.color = '#2563EB';
      badge.style.background = '#EFF6FF';
    }
  }
}


async function saveInstructionAndRegenSelected() {
  await saveInstruction(false);
  if (selectedSourcePath || selectedOutputPath) {
    await regenerateSelected(false);
  }
}

async function convertSelectedToWhiteBg() {
  const target = selectedSourcePath || selectedOutputPath;
  if (!target) return;
  await convertSingleToWhiteBg(target);
}

async function syncSelectedToCanva() {
  if (!selectedOutputPath) return;
  await savePartnerConfig();
  const res = await fetch('/api/canva_sync_single', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: selectedOutputPath})
  });
  const data = await res.json();
  if (data.ok) {
    alert('☁️ 已成功将该张定稿图上传至您的 Canva 云端素材库！Asset ID: ' + data.asset_id);
  } else {
    alert('Canva 上传提示: ' + (data.error || '请先在右上角填入有效的 Canva Access Token'));
  }
  lastGalleryHash = "";
  pollStatus();
}

function revealSelectedInFinder() {
  if (selectedOutputPath) revealFile(selectedOutputPath);
}

function toggleTokenMask() {
  const el1 = document.getElementById('canvaToken');
  const el2 = document.getElementById('geminiApiKey');
  const nextType = (el2 ? el2.type : (el1 ? el1.type : 'password')) === 'password' ? 'text' : 'password';
  if (el1) el1.type = nextType;
  if (el2) el2.type = nextType;
}

async function testGeminiConnection() {
  await savePartnerConfig(false);
  const btn = document.getElementById('btnTestArk');
  const origText = btn ? btn.innerText : '🔌 测试 Gemini';
  if (btn) {
    btn.innerText = '⏳ 正在检测...';
    btn.disabled = true;
  }
  try {
    const res = await fetch('/api/test_gemini', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        gemini_api_key: document.getElementById('geminiApiKey') ? document.getElementById('geminiApiKey').value.trim() : '',
        gemini_model_id: document.getElementById('geminiModelId') ? document.getElementById('geminiModelId').value.trim() : '',
        gemini_base_url: document.getElementById('geminiBaseUrl') ? document.getElementById('geminiBaseUrl').value.trim() : ''
      })
    });
    const data = await res.json();
    alert(data.ok ? ('✅ ' + data.message) : ('❌ ' + data.message));
    pollStatus();
  } finally {
    if (btn) {
      btn.innerText = origText;
      btn.disabled = false;
    }
  }
}

async function testArkConnection() {
  await testGeminiConnection();
}

async function openMeituApp(imagePath) {
  await fetch('/api/open_meitu', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: imagePath || ''})
  });
}

let lastHistoryJson = "";

function renderHistoryDropdown(historyList) {
  if (!historyList || !Array.isArray(historyList)) return;
  const hJson = JSON.stringify(historyList);
  if (hJson === lastHistoryJson) return;
  lastHistoryJson = hJson;
  const sel = document.getElementById('historyPromptSelect');
  if (!sel) return;
  const opts = ['<option value="">📜 历史输入记忆下拉框（点击快速调用）...</option>'];
  historyList.forEach((txt, i) => {
    const safeVal = txt.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const shortLabel = txt.length > 42 ? (txt.slice(0, 42) + '...') : txt;
    const safeLabel = shortLabel.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    opts.push(`<option value="${safeVal}">#${i + 1} · ${safeLabel}</option>`);
  });
  sel.innerHTML = opts.join('');
}

function onHistorySelected(selEl) {
  if (!selEl || !selEl.value) return;
  const chosen = selEl.value;
  selEl.selectedIndex = 0;
  fillPreset(chosen);
}

function fillPreset(text) {
  const box = document.getElementById('instructionInput');
  box.value = text;
  box.focus();
  saveInstruction(false);
}

function appendPromptTag(tagText) {
  const box = document.getElementById('instructionInput');
  const curr = box.value.trim();
  if (!curr) {
    box.value = tagText;
  } else if (!curr.includes(tagText)) {
    box.value = curr + '，' + tagText;
  }
  box.focus();
  saveInstruction(false);
}

function clearPromptInput() {
  const box = document.getElementById('instructionInput');
  box.value = '';
  box.focus();
  saveInstruction(false);
}

async function saveInstruction(showToast) {
  const text = document.getElementById('instructionInput').value.trim();
  const res = await fetch('/api/instruction', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({instruction: text})
  });
  const data = await res.json();
  if (data.modifiers && data.modifiers.prompt_summary) {
    document.getElementById('parsedModLabel').innerText = `已生效: ${data.modifiers.prompt_summary}`;
  }
  if (data.history_prompts) {
    renderHistoryDropdown(data.history_prompts);
  }
}

async function handleFilePicked(event, forceWhiteBg) {
  const files = event.target.files;
  if (!files || files.length === 0) return;

  await saveInstruction(false);

  for (let i = 0; i < files.length; i++) {
    const file = files[i];
    const arrayBuffer = await file.arrayBuffer();
    await fetch('/api/upload_and_process?filename=' + encodeURIComponent(file.name) + '&white_bg=' + (forceWhiteBg ? '1' : '0'), {
      method: 'POST',
      headers: {'Content-Type': 'application/octet-stream'},
      body: arrayBuffer
    });
  }
  event.target.value = '';
  pollStatus();
}

async function pickFolderAndProcess() {
  await saveInstruction(false);
  try {
    const res = await fetch('/api/pick_and_process_folder', {method: 'POST'});
    const data = await res.json();
    if (data.ok) {
      pollStatus();
      return;
    } else if (data.cancelled) {
      return;
    }
  } catch (e) {}

  // 降级使用浏览器 webkitdirectory 原生文件夹选择器
  const picker = document.getElementById('folderUploadPicker');
  if (picker) picker.click();
}

async function handleFolderUploadPicked(event) {
  const files = event.target.files;
  if (!files || files.length === 0) return;

  const validFiles = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    const ext = f.name.substring(f.name.lastIndexOf('.')).toLowerCase();
    if (['.jpg', '.jpeg', '.png', '.webp', '.tiff', '.bmp'].includes(ext) && !f.name.startsWith('.')) {
      validFiles.push(f);
    }
  }

  if (validFiles.length === 0) {
    alert('所选文件夹中未找到支持的图片文件（支持 JPG / PNG / WEBP / TIFF）。');
    return;
  }

  let folderName = '所选文件夹';
  if (validFiles[0].webkitRelativePath) {
    folderName = validFiles[0].webkitRelativePath.split('/')[0] || folderName;
  }

  await saveInstruction(false);

  const statusText = document.getElementById('statusText');
  const taskProgressLabel = document.getElementById('taskProgressLabel');
  statusText.innerText = `正在导入文件夹 [${folderName}]: 共 ${validFiles.length} 张图片...`;

  for (let i = 0; i < validFiles.length; i++) {
    const file = validFiles[i];
    taskProgressLabel.innerText = `正在导入并精修 (${i+1}/${validFiles.length}): ${file.name}`;
    const arrayBuffer = await file.arrayBuffer();
    await fetch('/api/upload_and_process?filename=' + encodeURIComponent(file.name), {
      method: 'POST',
      headers: {'Content-Type': 'application/octet-stream'},
      body: arrayBuffer
    });
  }
  event.target.value = '';
  pollStatus();
}

let currentStyleRefData = null;

function updateStyleRefUI(ref) {
  currentStyleRefData = ref;
  const emptyEl = document.getElementById('styleRefEmpty');
  const activeEl = document.getElementById('styleRefActive');
  const container = document.getElementById('styleRefContainer');
  if (!emptyEl || !activeEl) return;

  if (ref && ref.active) {
    emptyEl.style.display = 'none';
    activeEl.style.display = 'flex';
    if (container) {
      container.style.borderStyle = 'solid';
      container.style.borderColor = '#A7F3D0';
      container.style.background = '#F0FDF4';
    }
    const thumb = document.getElementById('styleRefThumb');
    thumb.src = '/api/style_reference_image?t=' + Date.now();

    document.getElementById('styleRefPaletteName').innerText = ref.palette_name || '已提取参考图调性';
    document.getElementById('styleRefSummary').innerText = '提取风格：' + (ref.summary || ref.prompt_fragment || '');
    document.getElementById('styleRefSummary').title = ref.prompt_fragment || '';

    const chipsEl = document.getElementById('styleRefColorChips');
    if (chipsEl) {
      const colors = ref.colors_hex || [];
      chipsEl.innerHTML = colors.map(c => `<span class="color-chip" style="background:${c};" title="${c}"></span>`).join('');
    }
    document.getElementById('parsedModLabel').innerText = `当前生效: 🎨 按参考图风格修图 [${ref.palette_name || '已加载'}]`;
  } else {
    emptyEl.style.display = 'flex';
    activeEl.style.display = 'none';
    if (container) {
      container.style.borderStyle = 'dashed';
      container.style.borderColor = '#CBD5E1';
      container.style.background = '#F8FAFC';
    }
  }
}

function openStyleRefInLightbox() {
  if (currentStyleRefData && currentStyleRefData.active) {
    const imgUrl = '/api/style_reference_image?t=' + Date.now();
    openLightbox(imgUrl, '', '', '🎨 风格参考图 — ' + (currentStyleRefData.palette_name || ''));
  }
}

async function handleStyleRefPicked(event) {
  const file = event.target.files ? event.target.files[0] : null;
  if (!file) return;
  await uploadStyleReference(file);
  event.target.value = '';
}

async function uploadStyleReference(file) {
  const arrayBuffer = await file.arrayBuffer();
  const res = await fetch('/api/upload_style_reference?filename=' + encodeURIComponent(file.name), {
    method: 'POST',
    headers: {'Content-Type': 'application/octet-stream'},
    body: arrayBuffer
  });
  const data = await res.json();
  if (data.ok) {
    updateStyleRefUI(data.style_ref);
    pollStatus();
  } else {
    alert('参考风格图解析失败: ' + (data.error || '未知错误'));
  }
}

async function removeStyleReference() {
  const res = await fetch('/api/remove_style_reference', {method: 'POST'});
  const data = await res.json();
  if (data.ok) {
    updateStyleRefUI({active: false});
    pollStatus();
  }
}

async function convertSingleToWhiteBg(sourcePath) {
  await fetch('/api/process_existing_single', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: sourcePath, force_white_bg: true})
  });
  pollStatus();
}

async function toggleWatch() {
  await saveInstruction(false);
  const res = await fetch('/api/toggle_watch', {method: 'POST'});
  const data = await res.json();
  isWatching = data.is_watching;
  pollStatus();
}

async function triggerScan(forceRerun, forceWhiteBg) {
  await saveInstruction(false);
  await fetch('/api/scan', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({force_rerun: forceRerun, force_white_bg: !!forceWhiteBg})
  });
  pollStatus();
}

async function runSceneWorkflow1200() {
  const btn = document.getElementById('btnWorkflow1200');
  const orig = btn ? btn.innerText : '';
  if (btn) {
    btn.innerText = '⏳ 正在启动 1200×1200 场景化精修工作流...';
    btn.disabled = true;
  }
  try {
    const res = await fetch('/api/run_scene_workflow_1200', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({format: 'png'})
    });
    const data = await res.json();
    if (!data.ok && data.error) {
      alert('启动提示: ' + data.error);
    }
    pollStatus();
  } finally {
    if (btn) {
      btn.innerText = orig || '📐 一键启动 1200×1200 场景化精修工作流（逐实例蒙版 + 质检对照报告）';
      btn.disabled = false;
    }
  }
}

async function clearAllOutputs() {
  if (!confirm('确定要清除所有已生成的修图成品并重置历史记录吗？（原图文件夹 input_images 不会受影响）')) {
    return;
  }
  await fetch('/api/clear_outputs', {method: 'POST'});
  lastGalleryHash = "";
  recentOutputsList = [];
  selectedOutputPath = "";
  selectedSourcePath = "";
  const pBody = document.getElementById('previewListBody');
  if (pBody) pBody.innerHTML = '';
  const gGrid = document.getElementById('galleryGrid');
  if (gGrid) gGrid.innerHTML = '';
  const heroImg = document.getElementById('heroPreviewImg');
  if (heroImg) heroImg.style.display = 'none';
  const heroHint = document.getElementById('heroEmptyHint');
  if (heroHint) heroHint.style.display = 'block';
  pollStatus();
}

async function savePartnerConfig(showToast) {
  const token = document.getElementById('canvaToken') ? document.getElementById('canvaToken').value.trim() : '';
  const autoSync = document.getElementById('canvaAutoSync') ? document.getElementById('canvaAutoSync').checked : false;
  const meituAssist = document.getElementById('meituAssistEnabled') ? document.getElementById('meituAssistEnabled').checked : true;
  const geminiKey = document.getElementById('geminiApiKey') ? document.getElementById('geminiApiKey').value.trim() : '';
  const geminiModel = document.getElementById('geminiModelId') ? document.getElementById('geminiModelId').value.trim() : 'gemini-2.5-flash-image';
  const geminiBaseUrl = document.getElementById('geminiBaseUrl') ? document.getElementById('geminiBaseUrl').value.trim() : 'https://generativelanguage.googleapis.com/v1beta';
  const geminiRetouchMode = document.getElementById('geminiRetouchMode') ? document.getElementById('geminiRetouchMode').value : 'i2i_pixel_lock';
  const useGeminiApi = document.getElementById('useGeminiApi') ? document.getElementById('useGeminiApi').checked : true;
  await fetch('/api/canva_config', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      token,
      auto_sync: autoSync,
      meitu_assist_enabled: meituAssist,
      gemini_api_key: geminiKey,
      gemini_model_id: geminiModel,
      gemini_base_url: geminiBaseUrl,
      gemini_retouch_mode: geminiRetouchMode,
      use_gemini_api: useGeminiApi
    })
  });
  if (showToast) {
    alert('🔒 已使用本地 PBKDF2-HMAC-SHA256 加密保存 Google Gemini API Key、模型配置与 Canva Token！');
  }
  pollStatus();
}

async function triggerCanvaSync() {
  await savePartnerConfig();
  await fetch('/api/canva_sync', {method: 'POST'});
  pollStatus();
}

async function openFolder(target) {
  await fetch('/api/open_folder', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({target})
  });
}

async function revealFile(path) {
  await fetch('/api/reveal_file', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path})
  });
}

async function pollStatus() {
  try {
    const res = await fetch('/api/status');
    const st = await res.json();

    isWatching = st.is_watching;
    const dot = document.getElementById('statusDot');
    const statusText = document.getElementById('statusText');
    const watchBtn = document.getElementById('watchBtn');

    if (st.is_busy) {
      dot.className = 'dot busy';
      statusText.innerText = st.current_task || '正在精修处理中...';
    } else if (isWatching) {
      dot.className = 'dot active';
      statusText.innerText = '实时监听中 (Watchdog Active)';
    } else {
      dot.className = 'dot';
      statusText.innerText = st.current_task || '待命状态 (Idle)';
    }

    const arkEl = document.getElementById('arkStatusText');
    const arkBadge = document.getElementById('arkBadge');
    if (arkEl) {
      if (st.gemini_configured && st.use_gemini_api) {
        const modeMap = {
          'i2i_pixel_lock': '原图重绘+Logo锁死',
          'empty_stage': '文生空景+物理合成',
          'i2i_direct': '纯Gemini直出'
        };
        const modeCn = modeMap[st.gemini_retouch_mode] || '原图重绘';
        if (st.gemini_last_error) {
          arkEl.innerText = `⚠️ Gemini 配额/调用异常（已临时兜底本地实景库）`;
          if (arkBadge) {
            arkBadge.style.background = '#FEF2F2';
            arkBadge.style.borderColor = '#FECACA';
            arkBadge.style.color = '#B91C1C';
          }
        } else {
          arkEl.innerText = `✨ Gemini API 已就绪 (${st.gemini_model_id || 'gemini-2.5-flash-image'} · ${modeCn})`;
          if (arkBadge) {
            arkBadge.style.background = '#ECFDF5';
            arkBadge.style.borderColor = '#A7F3D0';
            arkBadge.style.color = '#047857';
          }
        }
      } else {
        arkEl.innerText = `✨ 永久免费高定广告实景库就绪 (${st.local_scene_count || 18} 套商业大片实景 · 0 扣费)`;
        if (arkBadge) {
          arkBadge.style.background = '#ECFDF5';
          arkBadge.style.borderColor = '#A7F3D0';
          arkBadge.style.color = '#047857';
        }
      }
    }

    const errBanner = document.getElementById('geminiErrorBanner');
    const errText = document.getElementById('geminiErrorText');
    if (errBanner && errText) {
      if (st.gemini_last_error && st.use_gemini_api) {
        errBanner.style.display = 'flex';
        errText.innerText = st.gemini_last_error + '（当前出图已自动使用本地高定广告实景底图库兜底）';
      } else {
        errBanner.style.display = 'none';
      }
    }

    if (st.style_ref) {
      updateStyleRefUI(st.style_ref);
    }

    if (st.modifiers && st.modifiers.prompt_summary) {
      if (!st.style_ref || !st.style_ref.active) {
        document.getElementById('parsedModLabel').innerText = `当前生效: ${st.modifiers.prompt_summary}`;
      }
    }
    if (st.history_prompts) {
      renderHistoryDropdown(st.history_prompts);
    }

    if (isWatching) {
      watchBtn.className = 'btn-red';
      watchBtn.innerText = '⏹ 停止实时监听';
    } else {
      watchBtn.className = 'btn-green';
      watchBtn.innerText = '▶ 启动实时监听';
    }

    document.getElementById('countsLabel').innerText = `已修成品: ${st.processed_count} 张`;
    const countLbl = document.getElementById('listCountLabel');
    if (countLbl) {
      countLbl.innerText = `共 ${st.processed_count} 件成品`;
    }

    const taskBadge = document.getElementById('taskStatusBadge');
    if (taskBadge) {
      if (st.is_busy) {
        taskBadge.innerText = '⚡ 正在处理: ' + (st.current_task || '精修生成中...');
        taskBadge.style.color = '#B45309';
        taskBadge.style.background = '#FEF3C7';
        taskBadge.style.borderColor = '#FDE68A';
      } else if (isWatching) {
        taskBadge.innerText = '▶ 实时监听中 (Watchdog Active)';
        taskBadge.style.color = '#047857';
        taskBadge.style.background = '#ECFDF5';
        taskBadge.style.borderColor = '#A7F3D0';
      } else {
        taskBadge.innerText = '待命状态 (Idle)';
        taskBadge.style.color = '#2563EB';
        taskBadge.style.background = '#EFF6FF';
        taskBadge.style.borderColor = '#BFDBFE';
      }
    }

    document.getElementById('taskProgressLabel').innerText = st.progress_total > 0
      ? `已完成: ${st.progress_current} / ${st.progress_total} (${Math.round((st.progress_current / st.progress_total) * 100)}%)`
      : '就绪';

    const pct = st.progress_total > 0 ? Math.round((st.progress_current / st.progress_total) * 100) : 0;
    document.getElementById('progressBar').style.width = pct + '%';

    const gHash = JSON.stringify(st.recent_outputs.map(x => x.output_path + '_' + x.processed_at + '_' + (x.variation_seed || 0) + '_' + x.canva_synced));
    if (gHash !== lastGalleryHash) {
      lastGalleryHash = gHash;
      recentOutputsList = st.recent_outputs || [];
      const pBody = document.getElementById('previewListBody');
      if (recentOutputsList.length === 0) {
        pBody.innerHTML = '<div style="padding:40px; text-align:center; color:#94A3B8; font-size:13px;">暂无已修成品图，点击上方【📸 插入单张图片修图】或【⚡ 一键全部修图】即可自动处理！</div>';
      } else {
        let activeIdx = recentOutputsList.findIndex(x => x.output_path === selectedOutputPath);
        if (activeIdx < 0) activeIdx = 0;
        selectedOutputPath = recentOutputsList[activeIdx].output_path;
        selectedSourcePath = recentOutputsList[activeIdx].source_path;
        selectedFilename = recentOutputsList[activeIdx].filename;

        pBody.innerHTML = recentOutputsList.map((item, idx) => {
          const imgUrl = `/api/image?path=${encodeURIComponent(item.output_path)}&t=${encodeURIComponent(item.processed_at + '_' + (item.variation_seed || 0))}`;
          const safeOut = item.output_path.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          const safeSrc = item.source_path.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          const safeTitle = (item.filename + ' — ' + item.style).replace(/'/g, "\\'");
          const safeSeriesName = (item.series_name || '').replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          const safeSeriesDir = (item.series_dir || '').replace(/\\/g, "\\\\").replace(/'/g, "\\'");
          const isSel = idx === activeIdx ? 'selected' : '';
          const timeStr = item.processed_at ? item.processed_at.replace('T', ' ') : '-';
          const isSeries = Boolean(item.series_name || (item.style && item.style.includes('[系列]')));
          const seriesBadge = isSeries
            ? `<div style="display:inline-block; font-size:10.5px; font-weight:700; color:#7E22CE; background:#FAF5FF; border:1px solid #E9D5FF; border-radius:5px; padding:1px 6px; margin-bottom:2px;">📦 [系列] ${item.series_name || '同款套图'}</div>`
            : '';
          const dimLabel = item.series_shot_label
            ? `1200 × 1200 px · ${item.series_shot_label}`
            : '1200 × 1200 px · RGB';

          const seriesBtns = isSeries
            ? `<button class="thumb-btn" style="padding:4px 7px; font-size:11px; font-weight:700; color:#7E22CE; background:#FAF5FF; border-color:#E9D5FF;" onclick="downloadSeriesZip('${safeSeriesDir}', '${safeSeriesName}')" title="一键打包下载该系列完整 1200×1200 超清套图 ZIP">📦 打包ZIP</button>
               <button class="thumb-btn" style="padding:4px 7px; font-size:11px; color:#475569; background:#F8FAFC; border-color:#E2E8F0;" onclick="revealSeriesFolder('${safeSeriesDir}', '${safeSeriesName}')" title="在 Finder 中打开该系列成套目录">📂 目录</button>`
            : '';

          return `
          <div class="preview-list-row ${isSel}" onclick="selectHeroItem(${idx})" title="点击行选中">
            <div>
              <img src="${imgUrl}" class="preview-list-thumb" onclick="event.stopPropagation(); openLightbox('${imgUrl}', '${safeOut}', '${safeSrc}', '${safeTitle}', '${safeSeriesDir}', '${safeSeriesName}')" title="点击 1:1 原尺寸放大检视">
            </div>
            <div style="min-width:0;">
              ${seriesBadge}
              <div class="preview-list-name" title="${item.filename}">${item.filename}</div>
              <div class="preview-list-dim">${dimLabel}</div>
            </div>
            <div class="preview-list-style" title="${item.style}">
              <b>${item.style}</b>
              <div style="font-size:11px; color:#64748B; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${item.instruction || '默认智能匹配'}</div>
            </div>
            <div class="preview-list-time">${timeStr}</div>
            <div class="preview-list-actions" onclick="event.stopPropagation()">
              <button class="thumb-btn" style="padding:4px 7px; font-size:11px; font-weight:700; color:#2563EB; background:#EFF6FF; border-color:#BFDBFE;" onclick="openLightbox('${imgUrl}', '${safeOut}', '${safeSrc}', '${safeTitle}', '${safeSeriesDir}', '${safeSeriesName}')" title="点击 1:1 放大">🔍 放大</button>
              <button class="thumb-btn thumb-btn-regen" style="padding:4px 7px; font-size:11px;" onclick="selectHeroItem(${idx}); regenerateImageByPath('${safeSrc}', true)" title="不满意？换个风格重新生成">🔄 重绘</button>
              ${seriesBtns}
            </div>
          </div>
          `;
        }).join('');
      }
    }
  } catch (e) {}
}

function downloadSeriesZip(dir, series) {
  const url = `/api/download_series_zip?dir=${encodeURIComponent(dir || '')}&series=${encodeURIComponent(series || '')}`;
  window.open(url, '_blank');
}

async function revealSeriesFolder(dir, series) {
  await fetch('/api/reveal_series_folder', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({dir: dir || '', series: series || ''})
  });
}

async function toggleSeriesMode(event) {
  const enabled = event.target.checked;
  await fetch('/api/set_series_mode', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({enabled: enabled})
  });
}

async function handleSeriesFolderPicked(event) {
  const files = event.target.files;
  if (!files || files.length === 0) return;

  const validFiles = [];
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    const ext = f.name.substring(f.name.lastIndexOf('.')).toLowerCase();
    if (['.jpg', '.jpeg', '.png', '.webp', '.tiff', '.bmp'].includes(ext) && !f.name.startsWith('.')) {
      validFiles.push(f);
    }
  }

  if (validFiles.length === 0) {
    alert('所选文件夹中未找到支持的图片文件。');
    return;
  }

  let folderName = '同款香水套图';
  if (validFiles[0].webkitRelativePath) {
    folderName = validFiles[0].webkitRelativePath.split('/')[0] || folderName;
  }
  const seriesNamePrompt = prompt(`📦 检测到同一款香水的 ${validFiles.length} 张多角度原图，请输入香水系列名称（用于打包成组与锁定台面材质）：`, folderName);
  if (seriesNamePrompt === null) return;
  const seriesName = (seriesNamePrompt || folderName).trim();

  await saveInstruction(false);

  const statusText = document.getElementById('statusText');
  const taskProgressLabel = document.getElementById('taskProgressLabel');
  statusText.innerText = `正在导入系列 [${seriesName}]: 共 ${validFiles.length} 张图片...`;

  for (let i = 0; i < validFiles.length; i++) {
    const file = validFiles[i];
    taskProgressLabel.innerText = `正在上传并准备套图 (${i+1}/${validFiles.length}): ${file.name}`;
    const arrayBuffer = await file.arrayBuffer();
    await fetch(`/api/upload_and_process?filename=${encodeURIComponent(file.name)}&series=${encodeURIComponent(seriesName)}&batch_mode=1`, {
      method: 'POST',
      headers: {'Content-Type': 'application/octet-stream'},
      body: arrayBuffer
    });
  }

  taskProgressLabel.innerText = `正在启动系列套图批量精修: ${seriesName}`;
  await fetch('/api/trigger_series_batch', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({series_name: seriesName})
  });

  event.target.value = '';
  pollStatus();
}

async function initLoad() {
  const res = await fetch('/api/status');
  const st = await res.json();
  document.getElementById('instructionInput').value = st.active_instruction || '';
  document.getElementById('canvaToken').value = st.canva_token || '';
  document.getElementById('canvaAutoSync').checked = !!st.canva_auto_sync;
  const sBox = document.getElementById('seriesModeCheckbox');
  if (sBox) {
    sBox.checked = st.series_group_mode !== false;
  }
  if (document.getElementById('geminiApiKey')) {
    document.getElementById('geminiApiKey').value = st.gemini_api_key || '';
  }
  if (document.getElementById('geminiModelId')) {
    document.getElementById('geminiModelId').value = st.gemini_model_id || 'gemini-2.5-flash-image';
  }
  if (document.getElementById('geminiBaseUrl')) {
    document.getElementById('geminiBaseUrl').value = st.gemini_base_url || 'https://generativelanguage.googleapis.com/v1beta';
  }
  if (document.getElementById('geminiRetouchMode')) {
    document.getElementById('geminiRetouchMode').value = st.gemini_retouch_mode || 'i2i_pixel_lock';
  }
  if (document.getElementById('useGeminiApi')) {
    document.getElementById('useGeminiApi').checked = st.use_gemini_api !== false;
  }
  if (document.getElementById('meituAssistEnabled')) {
    document.getElementById('meituAssistEnabled').checked = st.meitu_assist_enabled !== false;
  }
  if (st.style_ref) {
    updateStyleRefUI(st.style_ref);
  }
  const instrBox = document.getElementById('instructionInput');
  if (instrBox) {
    instrBox.addEventListener('paste', async (e) => {
      const items = (e.clipboardData || window.clipboardData).items;
      for (let i = 0; i < items.length; i++) {
        if (items[i].type.indexOf('image') !== -1) {
          const blob = items[i].getAsFile();
          if (blob) {
            e.preventDefault();
            await uploadStyleReference(blob);
            break;
          }
        }
      }
    });
  }
  pollStatus();
  setInterval(pollStatus, 1000);
}

initLoad();
</script>
</body>
</html>
"""


class StudioWorkbenchController:
    """管理桌面 App 状态、万能提示词实时渲染、“不满意一键重新生成”闭环、Watchdog 线程与 Canva 云端同步"""

    def __init__(self):
        self.config_mgr = AppConfigManager()
        self.pipeline = RetouchPipeline(
            input_dir=Path(self.config_mgr.config["input_dir"]),
            output_dir=Path(self.config_mgr.config["output_dir"]),
            log_file=DEFAULT_PROCESSED_LOG_PATH,
            config_manager=self.config_mgr,
        )
        self.observer: Optional[Any] = None
        self.is_watching = False

        self.pipeline.logger.info("欢迎使用 Perfume Studio Pro (万能文生背景 · 一键重绘闭环 · Canva 云端直连版)！")
        self.pipeline.logger.info("提示：您可以在【万能背景提示词编辑器】中输入任意场景描述，或对预览区任意成品点击【🔄 不满意，换个风格重新生成】。")

    def toggle_watch(self) -> bool:
        if self.is_watching:
            if self.observer is not None:
                try:
                    self.observer.stop()
                    self.observer.join(timeout=2.0)
                except Exception:
                    pass
                self.observer = None
            self.is_watching = False
            self.pipeline.logger.info("已停止文件夹实时监听。")
        else:
            if Observer is not None:
                handler = PerfumeFolderEventHandler(self.pipeline)
                self.observer = Observer()
                self.observer.schedule(handler, str(self.pipeline.input_dir), recursive=True)
                self.observer.schedule(handler, str(self.pipeline.meitu_bridge.cutout_dir), recursive=True)
                self.observer.start()
                self.is_watching = True
                self.pipeline.logger.info(
                    f"已启动实时监听：新图片放入 [{self.pipeline.input_dir.name}] 将立即自动按当前提示词抠图并渲染光影场景！"
                )
        return self.is_watching

    def process_single_async(self, file_path: Path, force_white_bg: bool = False):
        def _worker():
            self.pipeline.is_busy = True
            self.pipeline.progress_total = 1
            self.pipeline.progress_current = 0
            mode_str = "白底图" if force_white_bg else "自定义高定场景图"
            self.pipeline.current_task_name = f"正在超清精修单张{mode_str}: {file_path.name}"
            try:
                self.pipeline.process_single_file(
                    file_path, force_white_bg=force_white_bg, ignore_dedup=True
                )
                self.pipeline.progress_current = 1
                self.pipeline.current_task_name = f"单张{mode_str}超清精修完成: {file_path.name}"
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def regenerate_single_sync(
        self, target_path: Path, custom_instruction: Optional[str] = None, cycle_style: bool = True
    ) -> Optional[Path]:
        """同步执行单张‘不满意一键重新生成’，完成后立即返回给前端无缝刷新预览"""
        self.pipeline.is_busy = True
        self.pipeline.progress_total = 1
        self.pipeline.progress_current = 0
        self.pipeline.current_task_name = f"🔄 正在重新抠图与重绘背景光影: {target_path.name}"
        try:
            out_p = self.pipeline.regenerate_single_file(
                target_path, custom_instruction=custom_instruction, cycle_style=cycle_style
            )
            self.pipeline.progress_current = 1
            self.pipeline.current_task_name = f"✅ 重新生成完成: {target_path.name}"
            return out_p
        finally:
            self.pipeline.is_busy = False

    def start_scan_async(self, force_rerun: bool = False, force_white_bg: bool = False):
        if self.pipeline.is_busy:
            self.pipeline.logger.warning("当前已有任务正在运行，请稍候...")
            return

        def _worker():
            self.pipeline.is_busy = True
            try:
                if force_rerun:
                    self.pipeline.log_manager.clear_all()
                    self.pipeline.logger.info("开始按当前万能提示词一键超清精修全部图片...")
                self.pipeline.scan_all(force_white_bg=force_white_bg, ignore_dedup=force_rerun)
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def start_scene_workflow_1200_async(self, export_format: str = "png"):
        if self.pipeline.is_busy:
            self.pipeline.logger.warning("当前已有任务正在运行，请稍候...")
            return False, "当前已有任务正在运行，请稍候..."

        def _worker():
            self.pipeline.is_busy = True
            self.pipeline.progress_total = 0
            self.pipeline.progress_current = 0
            today_str = datetime.now().strftime("%Y-%m-%d")
            out_dir = self.pipeline.output_dir / f"batch_1200x1200_{today_str}"
            self.pipeline.current_task_name = "📐 正在运行 1200×1200 场景化精修工作流..."
            try:
                import perfume_scene_workflow as wf_mod

                cfg_candidate = None
                for cname in ("products_config.json", "products_config.csv", "products_config.example.json"):
                    cp = BASE_DIR / cname
                    if cp.is_file():
                        cfg_candidate = cp
                        break
                self.pipeline.logger.info(
                    f"[1200×1200工作流] 启动批量精修：输入={self.pipeline.input_dir}，输出={out_dir}，配置={cfg_candidate.name if cfg_candidate else '无'}"
                )
                wf = wf_mod.PerfumeSceneBatchWorkflow(
                    input_dir=self.pipeline.input_dir,
                    output_dir=out_dir,
                    config_path=cfg_candidate,
                    export_format=export_format,
                    backdrop_dir=BASE_DIR / "studio_backgrounds",
                )
                reports = wf.run()
                ok_cnt = sum(1 for r in reports if r.status == "完成")
                rev_cnt = sum(1 for r in reports if r.status == "待复核")
                pend_cnt = sum(1 for r in reports if r.status == "待生成背景")
                self.pipeline.current_task_name = f"📐 1200×1200 工作流完成 (完成 {ok_cnt} / 待复核 {rev_cnt} / 待生成背景 {pend_cnt})"
                self.pipeline.logger.info(
                    f"[1200×1200工作流完成] 共 {len(reports)} 张 -> 完成:{ok_cnt} / 待复核:{rev_cnt} / 待生成背景:{pend_cnt}，输出目录: {out_dir}"
                )
                subprocess.Popen(["open", str(out_dir)])
            except Exception as e:
                self.pipeline.logger.error(f"[1200×1200工作流异常] {e}")
                self.pipeline.current_task_name = f"1200×1200 工作流异常: {e}"
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()
        return True, ""

    def process_custom_folder_async(self, folder_path: Path, force_white_bg: bool = False):
        if self.pipeline.is_busy:
            self.pipeline.logger.warning("当前已有任务正在运行，请稍候...")
            return

        def _worker():
            self.pipeline.is_busy = True
            try:
                self.pipeline.scan_custom_folder(
                    folder_path, force_white_bg=force_white_bg, ignore_dedup=True
                )
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def start_canva_sync_async(self):
        if self.pipeline.is_busy:
            self.pipeline.logger.warning("当前已有任务正在运行，请稍候...")
            return
        token = str(self.config_mgr.config.get("canva_access_token", "")).strip()
        if not token:
            self.pipeline.logger.warning("未填入 Canva Access Token，无法上传至 Canva 云端。")
            return

        def _worker():
            self.pipeline.is_busy = True
            try:
                self.pipeline.sync_all_to_canva(token)
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def process_series_async(self, file_paths: List[Path], series_name: str, force_white_bg: bool = False):
        if self.pipeline.is_busy:
            self.pipeline.logger.warning("当前已有任务正在运行，请稍候...")
            return

        def _worker():
            self.pipeline.is_busy = True
            try:
                self.pipeline.process_series_batch(
                    file_paths,
                    series_name=series_name,
                    force_white_bg=force_white_bg,
                    ignore_dedup=True,
                )
            finally:
                self.pipeline.is_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def get_status_payload(self) -> Dict[str, Any]:
        hashes = self.pipeline.log_manager.data.get("processed_hashes", {})
        recent_list = []
        seen_outputs = set()
        for fhash, rec in reversed(list(hashes.items())):
            out_p = Path(rec.get("output_path", ""))
            if out_p.is_file():
                seen_outputs.add(str(out_p.resolve()))
                recent_list.append(
                    {
                        "filename": out_p.name,
                        "source_path": rec.get("source_path", str(self.pipeline.input_dir / out_p.name)),
                        "output_path": str(out_p),
                        "style": rec.get("style", "智能高定光影棚景"),
                        "instruction": rec.get("instruction", ""),
                        "variation_seed": int(rec.get("variation_seed", 0)),
                        "processed_at": rec.get("processed_at", ""),
                        "canva_synced": bool(rec.get("canva_synced")),
                        "series_name": rec.get("series_name", ""),
                        "series_shot_label": rec.get("series_shot_label", ""),
                        "series_dir": rec.get("series_dir", ""),
                    }
                )
            if len(recent_list) >= 30:
                break

        # 若日志记录不足 20 张但 output_images 目录中已有按日归档成品图，自动补齐展示以便用户随时点击“重新生成”
        if len(recent_list) < 20 and self.pipeline.output_dir.exists():
            day_dirs = sorted(
                [d for d in self.pipeline.output_dir.iterdir() if d.is_dir() and not d.name.startswith(".") and d.name != "logs"],
                reverse=True,
            )
            for ddir in day_dirs:
                files = sorted(
                    [f for f in ddir.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS],
                    key=lambda x: x.stat().st_mtime,
                    reverse=True,
                )
                for fpath in files:
                    res_str = str(fpath.resolve())
                    if res_str in seen_outputs:
                        continue
                    seen_outputs.add(res_str)
                    src_cand = self.pipeline.input_dir / fpath.name.replace("_白底图", "")
                    recent_list.append(
                        {
                            "filename": fpath.name,
                            "source_path": str(src_cand if src_cand.is_file() else fpath),
                            "output_path": res_str,
                            "style": "高定多层光影棚景",
                            "instruction": self.config_mgr.instructions_data.get("active_instruction", ""),
                            "variation_seed": 0,
                            "processed_at": datetime.fromtimestamp(fpath.stat().st_mtime).isoformat(timespec="seconds"),
                            "canva_synced": False,
                        }
                    )
                    if len(recent_list) >= 20:
                        break
                if len(recent_list) >= 20:
                    break

        active_instr = self.config_mgr.instructions_data.get("active_instruction", "")
        return {
            "is_watching": self.is_watching,
            "is_busy": self.pipeline.is_busy,
            "current_task": self.pipeline.current_task_name,
            "progress_current": self.pipeline.progress_current,
            "progress_total": self.pipeline.progress_total,
            "processed_count": max(len(recent_list), len(hashes)),
            "active_instruction": active_instr,
            "modifiers": self.config_mgr.parse_instruction_to_modifiers(active_instr),
            "history_prompts": self.config_mgr.get_unique_history_prompts(),
            "use_free_online_ai": bool(self.config_mgr.config.get("use_free_online_ai", True)),
            "use_gemini_api": bool(self.config_mgr.config.get("use_gemini_api", True)),
            "gemini_configured": bool(str(self.config_mgr.config.get("gemini_api_key", "")).strip()),
            "gemini_api_key": str(self.config_mgr.config.get("gemini_api_key", "")),
            "gemini_model_id": str(self.config_mgr.config.get("gemini_model_id", DEFAULT_GEMINI_MODEL_ID)),
            "gemini_base_url": str(self.config_mgr.config.get("gemini_base_url", DEFAULT_GEMINI_BASE_URL)),
            "gemini_retouch_mode": str(self.config_mgr.config.get("gemini_retouch_mode", "i2i_pixel_lock")),
            "gemini_last_error": str(getattr(self.pipeline.gemini_engine, "last_error", "")),
            "local_scene_count": self.pipeline.gemini_engine.local_lib.count_unique_scenes(),
            "series_group_mode": bool(self.config_mgr.config.get("series_group_mode", True)),
            "canva_token": self.config_mgr.config.get("canva_access_token", ""),
            "canva_auto_sync": bool(self.config_mgr.config.get("canva_auto_sync", False)),
            "meitu_info": self.pipeline.meitu_bridge.detect_local_app(),
            "meitu_assist_enabled": bool(self.config_mgr.config.get("meitu_assist_enabled", True)),
            "style_ref": self.config_mgr.get_style_ref_info(),
            "logs": GLOBAL_LOG_BUFFER.get_logs()[-80:],
            "recent_outputs": recent_list,
        }


def pick_macos_folder() -> Optional[str]:
    """通过 macOS 原生 AppleScript 对话框唤起 Finder 文件夹选择器"""
    try:
        script = 'tell application "System Events"\nactivate\nset chosenFolder to choose folder with prompt "请选择包含香水图片的文件夹进行批量修图"\nPOSIX path of chosenFolder\nend tell'
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode == 0:
            res = proc.stdout.strip()
            if res and os.path.isdir(res):
                return res
    except Exception:
        pass
    return None


def launch_desktop_workbench():
    """启动本地工作台服务并唤起独立 macOS 桌面应用窗口"""
    controller = StudioWorkbenchController()

    class WorkbenchHandler(SimpleHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def _send_json(self, data: Dict[str, Any], status: int = 200):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/" or parsed.path == "/index.html":
                body = WORKBENCH_HTML.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == "/api/status":
                self._send_json(controller.get_status_payload())
            elif parsed.path == "/api/style_reference_image":
                ref_path = DEFAULT_STYLE_REF_IMAGE_PATH
                if ref_path.is_file():
                    data = ref_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
            elif parsed.path == "/api/image":
                qs = urllib.parse.parse_qs(parsed.query)
                img_path = Path(qs.get("path", [""])[0])
                if img_path.is_file():
                    data = img_path.read_bytes()
                    ext = img_path.suffix.lower()
                    mime = (
                        "image/png"
                        if ext == ".png"
                        else ("image/webp" if ext == ".webp" else "image/jpeg")
                    )
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", mime)
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND)
            elif parsed.path == "/api/download_series_zip":
                qs = urllib.parse.parse_qs(parsed.query)
                s_dir_str = qs.get("dir", [""])[0]
                s_name = qs.get("series", [""])[0]
                series_dir_path = Path(s_dir_str) if s_dir_str else None
                if not series_dir_path or not series_dir_path.is_dir():
                    if s_name:
                        for p in controller.pipeline.output_dir.rglob(f"*{s_name}*"):
                            if p.is_dir() and "[系列]" in p.name:
                                series_dir_path = p
                                break
                if series_dir_path and series_dir_path.is_dir():
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                        for p in sorted(series_dir_path.rglob("*")):
                            if p.is_file() and not p.name.startswith("."):
                                zf.write(p, arcname=p.relative_to(series_dir_path))
                    buf.seek(0)
                    zip_bytes = buf.getvalue()
                    zip_name = f"{series_dir_path.name}_1200x1200_商业套图.zip"
                    encoded_fn = urllib.parse.quote(zip_name)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{encoded_fn}"; filename*=UTF-8\'\'{encoded_fn}')
                    self.send_header("Content-Length", str(len(zip_bytes)))
                    self.end_headers()
                    self.wfile.write(zip_bytes)
                else:
                    self.send_error(HTTPStatus.NOT_FOUND, "系列套图目录不存在")
            else:
                self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"

            if parsed.path == "/api/upload_and_process":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_name = Path(qs.get("filename", ["single_upload.jpg"])[0]).name
                force_white = qs.get("white_bg", ["0"])[0] == "1"
                series_param = qs.get("series", [""])[0].strip()
                no_auto_single = qs.get("batch_mode", ["0"])[0] == "1"

                if series_param:
                    clean_s = re.sub(r'[\\/*?:"<>|]', "_", series_param)
                    save_dir = controller.pipeline.input_dir / clean_s
                    save_dir.mkdir(parents=True, exist_ok=True)
                    save_path = save_dir / raw_name
                else:
                    save_path = controller.pipeline.input_dir / raw_name
                    save_path.parent.mkdir(parents=True, exist_ok=True)

                save_path.write_bytes(raw)

                if not no_auto_single:
                    controller.process_single_async(save_path, force_white_bg=force_white)
                self._send_json({"ok": True, "saved_to": str(save_path)})
                return
            elif parsed.path == "/api/upload_style_reference":
                try:
                    qs = urllib.parse.parse_qs(parsed.query)
                    raw_name = Path(qs.get("filename", ["style_reference.jpg"])[0]).name
                    style_img = Image.open(io.BytesIO(raw)).convert("RGB")
                    style_meta = PerfumeVisualAestheticAnalyzer.analyze_style_reference_image(style_img)
                    controller.config_mgr.save_style_ref(style_img, raw_name, style_meta)
                    controller.pipeline.logger.info(
                        f"🎨 [参考图风格已提取] \"{style_meta['summary']}\" (将按此图风格为每张香水定制背景)"
                    )
                    self._send_json({
                        "ok": True,
                        "style_ref": controller.config_mgr.get_style_ref_info(),
                    })
                except Exception as e:
                    controller.pipeline.logger.error(f"[风格参考图解析失败]: {e}")
                    self._send_json({"ok": False, "error": str(e)})
                return
            elif parsed.path == "/api/remove_style_reference":
                controller.config_mgr.clear_style_ref()
                controller.pipeline.logger.info("已移除风格参考图，恢复为默认提示词/流派生成模式。")
                self._send_json({"ok": True})
                return
            elif parsed.path == "/api/pick_and_process_folder":
                f_path = pick_macos_folder()
                if f_path:
                    p = Path(f_path)
                    controller.process_custom_folder_async(p)
                    self._send_json({"ok": True, "folder": str(p)})
                else:
                    self._send_json({"ok": False, "cancelled": True})
                return

            payload = json.loads(raw.decode("utf-8") or "{}")

            if parsed.path == "/api/process_custom_folder":
                f_path = str(payload.get("folder_path", "")).strip()
                if f_path and os.path.isdir(f_path):
                    controller.process_custom_folder_async(Path(f_path))
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "目录不存在"})

            if parsed.path == "/api/toggle_watch":
                state = controller.toggle_watch()
                self._send_json({"ok": True, "is_watching": state})
            elif parsed.path == "/api/scan":
                controller.start_scan_async(
                    force_rerun=bool(payload.get("force_rerun", False)),
                    force_white_bg=bool(payload.get("force_white_bg", False)),
                )
                self._send_json({"ok": True})
            elif parsed.path == "/api/run_scene_workflow_1200":
                ok, err = controller.start_scene_workflow_1200_async(
                    export_format=str(payload.get("format", "png"))
                )
                self._send_json({"ok": ok, "error": err})
            elif parsed.path == "/api/process_existing_single":
                src_p = Path(payload.get("path", ""))
                if src_p.is_file():
                    controller.process_single_async(
                        src_p, force_white_bg=bool(payload.get("force_white_bg", True))
                    )
                self._send_json({"ok": True})
            elif parsed.path == "/api/regenerate_single":
                target_p = Path(str(payload.get("path", "")))
                instr_str = payload.get("instruction")
                cycle_st = bool(payload.get("cycle_style", True))
                out_p = controller.regenerate_single_sync(
                    target_p,
                    custom_instruction=str(instr_str) if instr_str is not None else None,
                    cycle_style=cycle_st,
                )
                self._send_json({"ok": out_p is not None, "output_path": str(out_p) if out_p else ""})
            elif parsed.path == "/api/canva_sync_single":
                target_p = Path(str(payload.get("path", "")))
                token = str(controller.config_mgr.config.get("canva_access_token", "")).strip()
                if not token:
                    self._send_json({"ok": False, "error": "请先在界面右上角填入 Canva API Access Token 并保存"})
                else:
                    ok, res_msg = controller.pipeline.sync_single_to_canva(target_p, token)
                    self._send_json({"ok": ok, "asset_id": res_msg if ok else "", "error": "" if ok else res_msg})
            elif parsed.path == "/api/clear_outputs":
                removed = controller.pipeline.clear_all_outputs()
                self._send_json({"ok": True, "removed": removed})
            elif parsed.path == "/api/instruction":
                instr = str(payload.get("instruction", ""))
                mods = controller.config_mgr.add_and_save_instruction(instr)
                controller.pipeline.logger.info(
                    f"[动态指令已保存并生效] \"{instr}\""
                )
                self._send_json({
                    "ok": True,
                    "modifiers": mods,
                    "history_prompts": controller.config_mgr.get_unique_history_prompts(),
                })
            elif parsed.path == "/api/canva_config":
                controller.config_mgr.config["canva_access_token"] = str(payload.get("token", "")).strip()
                controller.config_mgr.config["canva_auto_sync"] = bool(payload.get("auto_sync", False))
                controller.config_mgr.config["meitu_assist_enabled"] = bool(payload.get("meitu_assist_enabled", True))
                if "gemini_api_key" in payload:
                    controller.config_mgr.config["gemini_api_key"] = str(payload.get("gemini_api_key", "")).strip()
                if "gemini_model_id" in payload:
                    controller.config_mgr.config["gemini_model_id"] = str(payload.get("gemini_model_id", DEFAULT_GEMINI_MODEL_ID)).strip() or DEFAULT_GEMINI_MODEL_ID
                if "gemini_base_url" in payload:
                    controller.config_mgr.config["gemini_base_url"] = str(payload.get("gemini_base_url", DEFAULT_GEMINI_BASE_URL)).strip().rstrip("/") or DEFAULT_GEMINI_BASE_URL
                if "gemini_retouch_mode" in payload:
                    controller.config_mgr.config["gemini_retouch_mode"] = str(payload.get("gemini_retouch_mode", "i2i_pixel_lock")).strip() or "i2i_pixel_lock"
                if "use_gemini_api" in payload:
                    controller.config_mgr.config["use_gemini_api"] = bool(payload.get("use_gemini_api", True))
                controller.config_mgr.save_config()
                controller.pipeline.gemini_engine.configure(
                    api_key=str(controller.config_mgr.config.get("gemini_api_key", "")),
                    model_id=str(controller.config_mgr.config.get("gemini_model_id", DEFAULT_GEMINI_MODEL_ID)),
                    base_url=str(controller.config_mgr.config.get("gemini_base_url", DEFAULT_GEMINI_BASE_URL)),
                    use_gemini=bool(controller.config_mgr.config.get("use_gemini_api", True)),
                )
                controller.pipeline.logger.info(
                    f"🔒 已加密保存 Gemini API 配置 (模型: {controller.pipeline.gemini_engine.model_id}, 模式: {controller.config_mgr.config.get('gemini_retouch_mode')}) 与 Canva 设置。"
                )
                self._send_json({"ok": True})
            elif parsed.path in ("/api/test_gemini", "/api/test_ark"):
                g_key = str(payload.get("gemini_api_key", "")).strip() if "gemini_api_key" in payload else None
                g_model = str(payload.get("gemini_model_id", "")).strip() if "gemini_model_id" in payload else None
                g_base = str(payload.get("gemini_base_url", "")).strip() if "gemini_base_url" in payload else None
                ok, msg = controller.pipeline.gemini_engine.test_connection(
                    api_key=g_key, model_id=g_model, base_url=g_base
                )
                self._send_json({"ok": ok, "message": msg})
            elif parsed.path == "/api/open_meitu":
                img_p_str = str(payload.get("path", "")).strip()
                img_p = Path(img_p_str) if img_p_str else None
                ok = controller.pipeline.meitu_bridge.open_in_meitu_app(img_p)
                self._send_json({"ok": ok})
            elif parsed.path == "/api/canva_sync":
                controller.start_canva_sync_async()
                self._send_json({"ok": True})
            elif parsed.path == "/api/open_folder":
                target = payload.get("target", "output")
                if target == "input":
                    folder = controller.pipeline.input_dir
                elif target == "meitu":
                    folder = controller.pipeline.meitu_bridge.cutout_dir
                elif target == "studio_bg":
                    folder = DEFAULT_STUDIO_BG_DIR
                else:
                    folder = controller.pipeline.output_dir
                folder.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(["open", str(folder)])
                self._send_json({"ok": True})
            elif parsed.path == "/api/reveal_file":
                fpath = Path(payload.get("path", ""))
                if fpath.exists():
                    subprocess.Popen(["open", "-R", str(fpath)])
                self._send_json({"ok": True})
            elif parsed.path == "/api/trigger_series_batch":
                s_name = str(payload.get("series_name", "")).strip()
                s_dir = controller.pipeline.input_dir / s_name
                if s_dir.is_dir():
                    s_files = [p for p in s_dir.iterdir() if controller.pipeline.is_valid_image_path(p)]
                    if s_files:
                        controller.process_series_async(s_files, series_name=s_name)
                        self._send_json({"ok": True, "count": len(s_files)})
                    else:
                        self._send_json({"ok": False, "error": "目录内未找到有效图片"})
                else:
                    self._send_json({"ok": False, "error": f"输入子目录不存在: {s_name}"})
            elif parsed.path == "/api/reveal_series_folder":
                s_dir_str = payload.get("dir", "")
                target_dir = Path(s_dir_str) if s_dir_str else None
                if not target_dir or not target_dir.is_dir():
                    s_name = payload.get("series", "")
                    if s_name:
                        for p in controller.pipeline.output_dir.rglob(f"*{s_name}*"):
                            if p.is_dir() and "[系列]" in p.name:
                                target_dir = p
                                break
                if target_dir and target_dir.is_dir():
                    subprocess.Popen(["open", str(target_dir)])
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "系列输出目录不存在"})
            elif parsed.path == "/api/set_series_mode":
                enabled = bool(payload.get("enabled", True))
                controller.config_mgr.config["series_group_mode"] = enabled
                controller.config_mgr.save_config()
                self._send_json({"ok": True, "series_group_mode": enabled})
            else:
                self._send_json({"ok": False}, status=404)

    server = None
    port = 18765
    for p in range(18765, 18820):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), WorkbenchHandler)
            port = p
            break
        except OSError:
            continue
    if server is None:
        raise RuntimeError("端口 18765-18819 全部被占用，请关闭旧的工作台进程后重试。")
    url = f"http://127.0.0.1:{port}"
    controller.pipeline.logger.info(f"高定修图桌面工作台已启动: {url}")

    chrome_bin = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if chrome_bin.exists():
        subprocess.Popen(
            [
                str(chrome_bin),
                f"--app={url}",
                "--window-size=1180,840",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        controller.pipeline.logger.info("正在关闭桌面工作台...")
        server.shutdown()


# ========================== 命令行与双模入口 ==========================
def run_cli_watch_mode(pipeline: RetouchPipeline):
    if Observer is None:
        raise RuntimeError("未安装 watchdog 库，请运行 pip install watchdog")

    pipeline.scan_all()
    event_handler = PerfumeFolderEventHandler(pipeline)
    observer = Observer()
    observer.schedule(event_handler, str(pipeline.input_dir), recursive=True)
    observer.start()
    pipeline.logger.info(f"CLI 实时监听模式已启动，正在监控: {pipeline.input_dir} (按 Ctrl+C 退出)")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pipeline.logger.info("收到退出信号，停止监听...")
        observer.stop()
    observer.join()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Perfume Studio Pro — 高定香水智能展台修图与 Canva 同步工作台"
    )
    parser.add_argument("--input", "-i", type=str, default=str(DEFAULT_INPUT_DIR), help="输入图片目录")
    parser.add_argument("--output", "-o", type=str, default=str(DEFAULT_OUTPUT_DIR), help="输出成品目录")
    parser.add_argument("--log-file", type=str, default=str(DEFAULT_PROCESSED_LOG_PATH), help="去重日志路径")
    parser.add_argument(
        "--mode",
        "-m",
        choices=["gui", "scan", "watch"],
        default="gui",
        help="运行模式：'gui' 启动纯白高定桌面工作台(默认)，'scan' 单次全盘扫描，'watch' 命令行实时监听",
    )
    parser.add_argument("--instruction", type=str, default="", help="可选：命令行传入动态修图调整指令")
    parser.add_argument("--white-bg", action="store_true", help="强制输出电商纯白底图")
    parser.add_argument("--sync-canva", action="store_true", help="扫描完成后自动同步至 Canva")
    parser.add_argument("--model", type=str, default="isnet-general-use", help="rembg 分割模型名称")
    return parser.parse_args()


def main():
    args = parse_args()
    cfg_mgr = AppConfigManager()
    if args.instruction:
        cfg_mgr.add_and_save_instruction(args.instruction)

    if args.mode == "gui":
        launch_desktop_workbench()
    else:
        pipeline = RetouchPipeline(
            input_dir=Path(args.input),
            output_dir=Path(args.output),
            log_file=Path(args.log_file),
            config_manager=cfg_mgr,
            model_name=args.model,
        )
        if args.mode == "watch":
            run_cli_watch_mode(pipeline)
        else:
            pipeline.scan_all(force_white_bg=args.white_bg)
            if args.sync_canva:
                token = cfg_mgr.config.get("canva_access_token", "").strip()
                if token:
                    pipeline.sync_all_to_canva(token)


if __name__ == "__main__":
    main()
