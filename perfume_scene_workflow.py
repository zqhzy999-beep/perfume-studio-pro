#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
香水商品图自动精修与场景化布景工作流 (Perfume Scene Retouch & Staging Workflow)
================================================================================
核心能力：
1. 批量读取 JPG/PNG/WebP 原图与 CSV/JSON 产品配置（支持单瓶、同款多瓶、不同款多瓶、单盒及多瓶多盒混排）。
2. 逐实例精细抠图（瓶盖归入对应瓶体、相邻瓶盒解粘连、边缘去白边与去残色、保留玻璃透光与原图遮挡关系），
   保存逐实例蒙版与合成 Alpha 蒙版。
3. 场景化实景布景规划与生成：
   - 优先使用产品资料（香调、香料、使用场景、偏好色、可用道具、主推款）；缺失资料时严格不编造香调/卖点，
     基于商品配色使用中性道具并记录缺失项。
   - 同款多图复用一致场景设定与光线方向；多款同框统一布景（主推款定调/共通线索/试香台或礼赠陈列）。
   - 复用项目已有火山引擎方舟豆包 Seedream 4.0 图像生成 API；服务不可用时回退至已配置的实景素材库
     (studio_backgrounds/)；两者均不可用时标记「待生成背景」，绝不输出纯色或纯渐变背景。
4. 整体刚性等比缩放、扩图/裁剪与清晰度保守增强，输出恰好 1200 × 1200 像素 sRGB 商品图（默认 PNG，可选 JPEG）。
5. 全维度自动质检（尺寸、安全边距、漏瓶漏盒、粘连、毛边/残色、玻璃透景、标签模糊、道具遮挡、光影一致性），
   输出逐实例蒙版、合成预览、原图与成品对照图以及 report.json / report.csv。
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import logging
import math
import os
import sys
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
import requests
from PIL import Image, ImageCms, ImageDraw, ImageFilter, ImageOps

try:
    from rembg import new_session, remove
except ImportError:
    new_session = None
    remove = None


SUPPORTED_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
TARGET_SIZE = 1200
DEFAULT_ARK_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_ARK_MODEL_ID = "doubao-seedream-4-0-20260415"

BASE_DIR = Path(__file__).resolve().parent
MODELS_DIR = BASE_DIR / ".models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("U2NET_HOME", str(MODELS_DIR))


# ========================== 数据结构 ==========================
@dataclass
class SkuInfo:
    sku_id: str
    product_name: str = ""
    fragrance_notes: str = ""
    ingredients: str = ""
    usage_scene: str = ""
    preferred_colors: List[str] = field(default_factory=list)
    allowed_props: List[str] = field(default_factory=list)
    is_hero: bool = False
    expected_bottles: Optional[int] = None
    expected_boxes: Optional[int] = None


@dataclass
class InstanceRecord:
    instance_id: int
    category: str  # "bottle" or "box"
    bbox: Tuple[int, int, int, int]  # x, y, w, h in original image
    area: int
    solidity: float
    touches_orig_edge: bool
    has_cap_merged: bool
    mask_path: str = ""


@dataclass
class ScenePlan:
    scene_id: str
    scent_family: str  # "citrus_fresh", "floral_soft", "woody_amber", "oriental_luxe", "neutral_studio"
    scene_title: str
    tabletop_and_space: str
    lighting_style: str
    light_direction: str  # "left", "right", "front"
    color_palette: List[str]
    props: List[str]
    prop_count: int
    prompt: str
    used_fragrance_data: str
    missing_fields: List[str]
    sku_reused: bool = False


@dataclass
class ImageReport:
    filename: str
    input_path: str
    skus: List[str]
    detected_bottles: int
    detected_boxes: int
    retained_bottles: int
    retained_boxes: int
    used_fragrance_data: str
    missing_fields: List[str]
    scene_title: str
    scene_source: str  # "doubao_seedream", "local_real_backdrop", "none"
    color_palette: List[str]
    props: List[str]
    output_path: str
    alpha_mask_path: str
    instance_mask_paths: List[str]
    preview_path: str
    comparison_path: str
    status: str  # "完成", "待复核", "待生成背景", "失败"
    review_reasons: List[str]
    metrics: Dict[str, Any] = field(default_factory=dict)


# ========================== 工具函数：环境与 sRGB ==========================
def load_ark_credentials(base_dir: Path = BASE_DIR) -> Tuple[str, str, str]:
    """从环境变量、.env 或项目已有 app_config.json 读取火山引擎方舟配置"""
    api_key = os.environ.get("ARK_API_KEY", os.environ.get("VOLC_ARK_API_KEY", "")).strip()
    model_id = os.environ.get("ARK_MODEL_ID", "").strip()
    base_url = os.environ.get("ARK_BASE_URL", DEFAULT_ARK_BASE_URL).strip()

    env_path = base_dir / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in ("ARK_API_KEY", "VOLC_ARK_API_KEY") and not api_key:
                api_key = v
            elif k == "ARK_MODEL_ID" and not model_id:
                model_id = v
            elif k == "ARK_BASE_URL" and v:
                base_url = v

    if not api_key:
        try:
            sys.path.insert(0, str(base_dir))
            import perfume_studio_app as legacy_app  # type: ignore

            cfg = legacy_app.AppConfigManager()
            api_key = str(cfg.config.get("ark_api_key", "")).strip()
            if not model_id:
                model_id = str(cfg.config.get("ark_model_id", "")).strip()
            if cfg.config.get("ark_base_url"):
                base_url = str(cfg.config.get("ark_base_url")).strip()
        except Exception:
            pass

    if not model_id:
        model_id = DEFAULT_ARK_MODEL_ID
    return api_key, model_id, base_url


def get_srgb_icc_bytes() -> bytes:
    """生成标准 sRGB ICC 配置文件字节流，确保输出图片严格带有 sRGB 色彩空间标记"""
    profile = ImageCms.createProfile("sRGB")
    return ImageCms.ImageCmsProfile(profile).tobytes()


def convert_to_srgb(img: Image.Image) -> Image.Image:
    """将输入图片安全转换至 sRGB 色彩空间"""
    icc = img.info.get("icc_profile")
    rgb = img.convert("RGB")
    if icc:
        try:
            src_profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            dst_profile = ImageCms.createProfile("sRGB")
            rgb = ImageCms.profileToProfile(rgb, src_profile, dst_profile, outputMode="RGB")
        except Exception:
            pass
    return rgb


def rgb_to_hex(rgb: Tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(int(rgb[0]), int(rgb[1]), int(rgb[2]))


# ========================== 一、读取产品配置 (CSV / JSON) ==========================
class ProductCatalog:
    """加载 CSV 或 JSON 产品资料，按文件名关联一个或多个 SKU"""

    def __init__(self, config_path: Optional[Path] = None):
        self.by_filename: Dict[str, List[SkuInfo]] = {}
        self.by_stem: Dict[str, List[SkuInfo]] = {}
        if config_path is not None and config_path.is_file():
            self._load(config_path)

    @staticmethod
    def _parse_list(val: Any) -> List[str]:
        if val is None:
            return []
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x).strip()]
        s = str(val).strip()
        if not s:
            return []
        for sep in ("|", "；", ";", "、", ","):
            if sep in s:
                return [x.strip() for x in s.split(sep) if x.strip()]
        return [s]

    @staticmethod
    def _parse_bool(val: Any) -> bool:
        if isinstance(val, bool):
            return val
        return str(val).strip().lower() in {"1", "true", "yes", "y", "是", "主推"}

    @staticmethod
    def _parse_opt_int(val: Any) -> Optional[int]:
        if val is None or str(val).strip() == "":
            return None
        try:
            return int(float(str(val).strip()))
        except Exception:
            return None

    def _register(self, filename: str, sku: SkuInfo) -> None:
        fname = Path(filename).name.strip()
        if not fname:
            return
        self.by_filename.setdefault(fname, []).append(sku)
        fname_l = fname.lower()
        if fname_l != fname:
            self.by_filename.setdefault(fname_l, []).append(sku)
        self.by_stem.setdefault(Path(fname).stem.lower(), []).append(sku)

    def _sku_from_dict(self, d: Dict[str, Any], idx: int = 1) -> SkuInfo:
        sku_id = str(d.get("sku_id") or d.get("sku") or d.get("id") or f"SKU-{idx}").strip()
        return SkuInfo(
            sku_id=sku_id,
            product_name=str(d.get("product_name") or d.get("name") or d.get("产品名称") or "").strip(),
            fragrance_notes=str(d.get("fragrance_notes") or d.get("notes") or d.get("香调") or "").strip(),
            ingredients=str(d.get("ingredients") or d.get("香料") or "").strip(),
            usage_scene=str(d.get("usage_scene") or d.get("scene") or d.get("使用场景") or "").strip(),
            preferred_colors=self._parse_list(d.get("preferred_colors") or d.get("偏好色")),
            allowed_props=self._parse_list(d.get("allowed_props") or d.get("可用道具")),
            is_hero=self._parse_bool(d.get("is_hero") if "is_hero" in d else d.get("是否为主推款", False)),
            expected_bottles=self._parse_opt_int(d.get("expected_bottles") or d.get("预期瓶数")),
            expected_boxes=self._parse_opt_int(d.get("expected_boxes") or d.get("预期盒数")),
        )

    def _load(self, path: Path) -> None:
        ext = path.suffix.lower()
        if ext == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if "items" in raw and isinstance(raw["items"], list):
                    entries = raw["items"]
                    for entry in entries:
                        fname = entry.get("filename") or entry.get("file") or ""
                        skus = entry.get("skus") or [entry]
                        for idx, sd in enumerate(skus, 1):
                            self._register(fname, self._sku_from_dict(sd, idx))
                else:
                    for fname, val in raw.items():
                        if isinstance(val, list):
                            for idx, sd in enumerate(val, 1):
                                self._register(fname, self._sku_from_dict(sd, idx))
                        elif isinstance(val, dict):
                            self._register(fname, self._sku_from_dict(val, 1))
            elif isinstance(raw, list):
                for entry in raw:
                    fname = entry.get("filename") or entry.get("file") or ""
                    skus = entry.get("skus") or [entry]
                    for idx, sd in enumerate(skus, 1):
                        self._register(fname, self._sku_from_dict(sd, idx))
        elif ext == ".csv":
            with open(path, "r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for idx, row in enumerate(reader, 1):
                    fname = (row.get("filename") or row.get("file") or row.get("文件名") or "").strip()
                    if fname:
                        self._register(fname, self._sku_from_dict(row, idx))
        else:
            raise ValueError(f"不支持的产品配置格式: {path.suffix}（仅支持 .json 或 .csv）")

    def get_skus_for_file(self, file_path: Path) -> List[SkuInfo]:
        if file_path.name in self.by_filename:
            return list(self.by_filename[file_path.name])
        if file_path.name.lower() in self.by_filename:
            return list(self.by_filename[file_path.name.lower()])
        if file_path.stem.lower() in self.by_stem:
            return list(self.by_stem[file_path.stem.lower()])
        return []


# ========================== 三、精细抠图、逐实例分割与透明玻璃精修 ==========================
class InstanceSegmenter:
    """
    复用项目已有 IS-Net (rembg) 能力，实现：
    - 逐个识别香水瓶和包装盒（相邻粘连自动切离、瓶盖归入对应瓶体、底部数字/文字目录水印剔除）
    - 保存逐实例蒙版与合成 Alpha 蒙版
    - 透明/半透明玻璃细化蒙版 + 边缘去白边与去残色
    - 评估原图主体受光方向与清晰度
    """

    def __init__(self, logger: logging.Logger, model_name: str = "isnet-general-use"):
        self.logger = logger
        self.model_name = model_name
        self._session = None

    def _ensure_session(self) -> None:
        if remove is None or new_session is None:
            raise RuntimeError("未安装 rembg，请先执行 pip install 'rembg[cpu]'")
        if self._session is None:
            self.logger.info(f"正在加载高精度主体分割模型 ({self.model_name})...")
            self._session = new_session(self.model_name, providers=["CPUExecutionProvider"])

    @staticmethod
    def _guided_filter(guide: np.ndarray, src: np.ndarray, radius: int, eps: float) -> np.ndarray:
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
        return np.clip(mean_a * guide + mean_b, 0.0, 1.0)

    @staticmethod
    def _decontaminate_edge_colors(rgb_np: np.ndarray, alpha: np.ndarray) -> np.ndarray:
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
        decontam = rgb_np.astype(np.float32) * (1.0 - edge_blend * 0.94) + pure_edge_rgb * (edge_blend * 0.94)
        return np.clip(decontam, 0.0, 255.0).astype(np.uint8)

    @staticmethod
    def _estimate_local_bg_plate(lab_np: np.ndarray, bg_mask: np.ndarray) -> np.ndarray:
        h, w, _ = lab_np.shape
        sw, sh = max(32, w // 16), max(32, h // 16)
        small_lab = cv2.resize(lab_np, (sw, sh), interpolation=cv2.INTER_AREA)
        small_w = cv2.resize(bg_mask.astype(np.float32), (sw, sh), interpolation=cv2.INTER_AREA)
        ksize = max(15, (min(sw, sh) // 2) | 1)
        sigma = ksize * 0.4
        w_blur = cv2.GaussianBlur(small_w, (ksize, ksize), sigma)[:, :, None]
        lab_blur = cv2.GaussianBlur(small_lab * small_w[:, :, None], (ksize, ksize), sigma)
        fallback = (
            np.median(lab_np[bg_mask], axis=0).reshape(1, 1, 3).astype(np.float32)
            if np.any(bg_mask)
            else np.array([220.0, 128.0, 128.0], dtype=np.float32).reshape(1, 1, 3)
        )
        plate = np.where(w_blur > 1e-3, lab_blur / np.maximum(w_blur, 1e-3), fallback)
        plate = cv2.GaussianBlur(plate, (9, 9), 0)
        return cv2.resize(plate, (w, h), interpolation=cv2.INTER_CUBIC)

    @staticmethod
    def _strip_sandwiched_bg_slits(
        binary: np.ndarray,
        lab: np.ndarray,
        hsv: np.ndarray,
        dL: np.ndarray,
        dChroma: np.ndarray,
        border_strip: np.ndarray,
    ) -> Tuple[np.ndarray, Optional[np.ndarray]]:
        """剥离相邻瓶盒之间夹带的窄幅原背景细缝（不伤及透明瓶身与浅色盒面）"""
        h, w = binary.shape
        max_slit_w = max(8, int(w * 0.046))
        bg_like = (
            (binary > 0)
            & (lab[:, :, 0] > 160.0)
            & (hsv[:, :, 1] < 36.0)
            & (np.abs(dL) < 72.0)
            & (dChroma < 20.0)
        )
        solid_wall = (binary > 0) & ((lab[:, :, 0] < 135.0) | (hsv[:, :, 1] > 40.0))
        cand = np.zeros((h, w), dtype=bool)
        for y in np.where(np.any(bg_like, axis=1))[0]:
            row_bg = bg_like[y]
            row_wall = solid_wall[y]
            if not np.any(row_wall):
                continue
            padded = np.concatenate(([False], row_bg, [False]))
            starts = np.where(padded[1:] & (~padded[:-1]))[0]
            ends = np.where((~padded[1:]) & padded[:-1])[0]
            for xs_r, xe_r in zip(starts, ends):
                if 1 <= (xe_r - xs_r) <= max_slit_w:
                    if np.any(row_wall[max(0, xs_r - 22) : xs_r]) and np.any(row_wall[xe_r : min(w, xe_r + 22)]):
                        cand[y, xs_r:xe_r] = True
        if not np.any(cand):
            return binary, None
        ext_and_slit = ((binary == 0) | cand).astype(np.uint8) * 255
        n_w, w_labels, w_stats, _ = cv2.connectedComponentsWithStats(ext_and_slit, connectivity=8)
        if n_w <= 1:
            return binary, None
        bg_labels = set(np.unique(w_labels[border_strip]).tolist()) - {0}
        if not bg_labels:
            bg_labels = {int(np.argmax(w_stats[1:, cv2.CC_STAT_AREA]) + 1)}
        verified = np.isin(w_labels, list(bg_labels)) & cand
        out = binary.copy()
        out[verified] = 0
        return out, verified

    @staticmethod
    def _split_touching_instances(
        cc_mask: np.ndarray, gx_abs: np.ndarray
    ) -> List[np.ndarray]:
        """
        检查宽幅连通域是否存在相邻瓶体或瓶盒轻微粘连：
        通过列高度谷值 (column height valley) + 垂直梯度峰值检查，在不删除任何商品像素的前提下，
        将其精确拆分为独立实例蒙版（用于逐实例保存与计数核对）。
        """
        ys, xs = np.where(cc_mask > 0)
        if len(ys) < 200:
            return [cc_mask]
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        cw, ch = x1 - x0 + 1, y1 - y0 + 1
        # 只有宽高比明显偏宽（疑似两件及以上并排粘连）才尝试谷值切分
        if cw < ch * 1.15:
            return [cc_mask]

        col_h = np.sum(cc_mask[:, x0 : x1 + 1] > 0, axis=0).astype(np.float32)
        smooth_h = cv2.GaussianBlur(col_h.reshape(1, -1), (max(7, int(cw * 0.04) | 1), 1), 0).ravel()

        # 在中部 18%~82% 范围内寻找明显高度深谷（谷值 < 两侧峰值的 55%）
        lo = int(cw * 0.18)
        hi = int(cw * 0.82)
        if hi <= lo + 10:
            return [cc_mask]

        min_rel = lo + int(np.argmin(smooth_h[lo:hi]))
        left_peak = float(np.max(smooth_h[:min_rel])) if min_rel > 0 else 0.0
        right_peak = float(np.max(smooth_h[min_rel:])) if min_rel < cw else 0.0
        valley_h = float(smooth_h[min_rel])

        if left_peak > ch * 0.45 and right_peak > ch * 0.45 and valley_h < min(left_peak, right_peak) * 0.58:
            cut_x = x0 + min_rel
            # 在谷值附近 ±10px 找最强垂直边界微调切分位置
            s_lo = max(x0 + 5, cut_x - 10)
            s_hi = min(x1 - 5, cut_x + 10)
            if s_hi > s_lo:
                col_grad = np.mean(gx_abs[y0 : y1 + 1, s_lo:s_hi], axis=0)
                cut_x = s_lo + int(np.argmax(col_grad))
            left_m = cc_mask.copy()
            left_m[:, cut_x:] = 0
            right_m = cc_mask.copy()
            right_m[:, :cut_x] = 0
            if np.sum(left_m > 0) > 400 and np.sum(right_m > 0) > 400:
                return (
                    InstanceSegmenter._split_touching_instances(left_m, gx_abs)
                    + InstanceSegmenter._split_touching_instances(right_m, gx_abs)
                )
        return [cc_mask]

    @staticmethod
    def _classify_instance(mask: np.ndarray) -> Tuple[str, float]:
        """根据几何饱满度 (solidity)、顶部轮廓收窄特征区分包装盒 (box) 与香水瓶 (bottle)"""
        ys, xs = np.where(mask > 0)
        if len(ys) < 30:
            return "bottle", 0.5
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        bw, bh = max(1, x1 - x0 + 1), max(1, y1 - y0 + 1)
        area = int(np.sum(mask > 0))
        rect_fill = float(area) / float(bw * bh)

        # 检查顶部 18% 区域的平均宽度与中部 40%~75% 平均宽度之比（瓶子通常有瓶盖/瓶颈收窄）
        top_slice = mask[y0 : y0 + max(3, int(bh * 0.18)), x0 : x1 + 1]
        mid_slice = mask[y0 + int(bh * 0.40) : y0 + max(4, int(bh * 0.78)), x0 : x1 + 1]
        top_w = float(np.mean(np.sum(top_slice > 0, axis=1))) if top_slice.size else 0.0
        mid_w = float(np.mean(np.sum(mid_slice > 0, axis=1))) if mid_slice.size else 1.0
        top_to_mid_ratio = top_w / max(1.0, mid_w)

        # 包装盒通常矩形填充率高 (>= 0.84) 且顶部几乎不收窄 (>= 0.80)
        if rect_fill >= 0.84 and top_to_mid_ratio >= 0.80:
            return "box", rect_fill
        if rect_fill >= 0.90 and top_to_mid_ratio >= 0.72:
            return "box", rect_fill
        return "bottle", rect_fill

    def segment_and_refine(
        self, img_srgb: Image.Image
    ) -> Tuple[Image.Image, np.ndarray, List[Tuple[InstanceRecord, np.ndarray]], Dict[str, Any]]:
        """
        返回：
        - fg_rgba_pil: 1:1 精细抠图结果 (RGBA，含透明玻璃透光细化与边缘去残色)
        - final_alpha: float32 [0..1] 合成 Alpha 蒙版
        - instances: List[(InstanceRecord, binary_mask_u8)] 逐实例分割结果
        - diag: 诊断指标（受光方向、玻璃稳定性、边缘残色、清晰度、疑似粘连等）
        """
        self._ensure_session()
        rgb_np = np.array(img_srgb.convert("RGB"), dtype=np.uint8)
        h, w, _ = rgb_np.shape
        short_side = min(h, w)

        # 1. IS-Net 连续概率场推理 + 导向滤波贴合
        max_dim = max(w, h)
        if max_dim > 2048:
            scale = 2048.0 / max_dim
            infer_img = img_srgb.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        else:
            infer_img = img_srgb
        raw_mask_pil = remove(infer_img, session=self._session, only_mask=True, post_process_mask=False)
        if raw_mask_pil.size != (w, h):
            raw_mask_pil = raw_mask_pil.resize((w, h), Image.Resampling.LANCZOS)
        base_prob = np.array(raw_mask_pil, dtype=np.float32) / 255.0

        bgr_np = rgb_np[:, :, ::-1]
        lab = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2LAB).astype(np.float32)
        hsv = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2HSV).astype(np.float32)
        gray = cv2.cvtColor(bgr_np, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255.0

        gf_r = max(2, int(short_side * 0.0022))
        guided_prob = self._guided_filter(gray, base_prob, radius=gf_r, eps=1e-4)
        edge_zone = (base_prob > 0.06) & (base_prob < 0.92)
        raw_alpha = np.where(edge_zone, 0.55 * base_prob + 0.45 * guided_prob, base_prob)

        # 2. 原图局部背景估计与桌面投影抑制
        sure_bg = raw_alpha < 0.08
        border_strip = np.zeros((h, w), dtype=bool)
        bw = max(5, int(short_side * 0.02))
        border_strip[:bw, :] = True
        border_strip[-bw:, :] = True
        border_strip[:, :bw] = True
        border_strip[:, -bw:] = True
        if np.sum(sure_bg) < h * w * 0.05:
            sure_bg = border_strip | (raw_alpha < 0.25)

        bg_plate = self._estimate_local_bg_plate(lab, sure_bg)
        dL = lab[:, :, 0] - bg_plate[:, :, 0]
        dChroma = np.hypot(lab[:, :, 1] - bg_plate[:, :, 1], lab[:, :, 2] - bg_plate[:, :, 2])

        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        gx_abs = np.abs(gx)
        local_tex = cv2.GaussianBlur(np.hypot(gx, gy), (7, 7), 0)

        fg_ys, _ = np.where(raw_alpha > 0.25)
        y_bot_zone = int(fg_ys.min() + (fg_ys.max() - fg_ys.min()) * 0.78) if len(fg_ys) > 50 else int(h * 0.78)
        yy_grid = np.arange(h)[:, None]
        is_cast_shadow = (
            (yy_grid >= y_bot_zone)
            & (dL < -14.0)
            & (dL > -115.0)
            & (dChroma < 9.0)
            & (hsv[:, :, 1] < 32.0)
            & (local_tex < 0.048)
            & (lab[:, :, 0] > 50.0)
            & (raw_alpha < 0.58)
        )
        cleaned_alpha = np.where(is_cast_shadow, raw_alpha * 0.10, raw_alpha)

        # 均匀棚拍背景下的漏盒召回与盒面内部补全：
        # 当原图四周背景色较均匀（棚拍白/浅灰底），且画面中存在强色差包装盒（如被主瓶遮挡的深色/彩印外盒）
        # 被显著性模型漏检时，结合色差图召回非底部水印区内的强对比实体包装盒。
        bg_l_std = float(np.std(lab[sure_bg, 0])) if np.any(sure_bg) else 50.0
        bg_c_std = float(np.std(hsv[sure_bg, 1])) if np.any(sure_bg) else 50.0
        if bg_l_std < 18.0 and bg_c_std < 14.0:
            # 识别底部目录编号文字区，避免召回底部黑字水印
            fg_top_ref = int(fg_ys.min()) if len(fg_ys) > 50 else int(h * 0.15)
            fg_bot_ref = int(fg_ys.max()) if len(fg_ys) > 50 else int(h * 0.78)
            in_product_band = (yy_grid >= max(0, fg_top_ref - int(h * 0.12))) & (yy_grid <= min(h - 1, fg_bot_ref + int(h * 0.02)))
            strong_fg_contrast = ((np.abs(dL) > 22.0) | (dChroma > 16.0)) & (~is_cast_shadow) & in_product_band
            # 仅召回较大块连续实体（排除细小文字笔画）
            strong_u8 = strong_fg_contrast.astype(np.uint8) * 255
            k_blk = max(7, int(short_side * 0.008) | 1)
            strong_opened = cv2.morphologyEx(strong_u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (k_blk, k_blk)))
            n_s, s_lbls, s_stats, _ = cv2.connectedComponentsWithStats(strong_opened, connectivity=8)
            recalled_box_mask = np.zeros((h, w), dtype=bool)
            for sl in range(1, n_s):
                if s_stats[sl, cv2.CC_STAT_AREA] >= h * w * 0.015:
                    recalled_box_mask |= (s_lbls == sl)
            if np.any(recalled_box_mask):
                cleaned_alpha = np.where(recalled_box_mask, np.maximum(cleaned_alpha, 0.88), cleaned_alpha)

        # 纯白底原图自动保护浅色瓶盖/白盒边缘
        bg_l_med = float(np.median(lab[sure_bg, 0])) if np.any(sure_bg) else 220.0
        bg_s_p85 = float(np.percentile(hsv[sure_bg, 1], 85)) if np.any(sure_bg) else 20.0
        if bg_l_med > 248.0 and bg_s_p85 < 8.0:
            non_white_fg = ((lab[:, :, 0] < 245.0) | (hsv[:, :, 1] > 12.0)) & (~is_cast_shadow)
            cleaned_alpha = np.where(non_white_fg, np.maximum(cleaned_alpha, 0.85), cleaned_alpha)

        solid_thresh = 0.46
        if np.mean(cleaned_alpha > solid_thresh) < 0.04:
            act = cleaned_alpha[cleaned_alpha > 0.08]
            if len(act) > 80:
                solid_thresh = float(np.clip(np.percentile(act, 40), 0.22, 0.42))
        binary_solid = (cleaned_alpha > solid_thresh).astype(np.uint8) * 255

        # 3. 连通域筛选：保留全部真实商品（单瓶/多瓶/多盒），剔除底部目录文字水印与细小噪点
        num_cc, labels, stats, centroids = cv2.connectedComponentsWithStats(binary_solid, connectivity=8)
        kept_ccs: List[Tuple[int, np.ndarray]] = []
        cap_merged_map: Dict[int, bool] = {}

        if num_cc > 1:
            areas = stats[1:, cv2.CC_STAT_AREA].astype(np.float32)
            max_area = float(np.max(areas))

            # 第一遍：收集所有主体商品连通域（允许同款小瓶等最小达到主体的 4.5%）
            primary_candidates: List[int] = []
            for lbl in range(1, num_cc):
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                cc_x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
                cc_y0 = int(stats[lbl, cv2.CC_STAT_TOP])
                cc_w = int(stats[lbl, cv2.CC_STAT_WIDTH])
                cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cx_c, cy_c = centroids[lbl]

                # 过滤底部 20% 区域的目录编号文字（例如 "124414# 125ml", "790826#"）
                is_bottom_catalog_text = (
                    cy_c > 0.78 * h
                    and (cc_h < 0.14 * h or area < max_area * 0.09)
                    and (area / float(max(1, cc_w * cc_h)) < 0.62)
                )
                if is_bottom_catalog_text:
                    continue
                if area >= max(350.0, max_area * 0.045):
                    primary_candidates.append(lbl)

            if not primary_candidates:
                primary_candidates = [int(np.argmax(areas)) + 1]

            # 构建主体掩码字典，并将正上方微断开的瓶盖归并至对应瓶体
            cc_masks: Dict[int, np.ndarray] = {}
            for lbl in primary_candidates:
                cc_masks[lbl] = (labels == lbl).astype(np.uint8) * 255
                cap_merged_map[lbl] = False

            for lbl in range(1, num_cc):
                if lbl in cc_masks:
                    continue
                area = float(stats[lbl, cv2.CC_STAT_AREA])
                if area < max(120.0, max_area * 0.008):
                    continue
                cc_y0 = int(stats[lbl, cv2.CC_STAT_TOP])
                cc_h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
                cx_c, _ = centroids[lbl]
                # 检查是否位于某个主体正上方（瓶盖归入对应瓶体）
                best_parent = None
                best_dist = 1e9
                for plbl in primary_candidates:
                    px0 = int(stats[plbl, cv2.CC_STAT_LEFT])
                    py0 = int(stats[plbl, cv2.CC_STAT_TOP])
                    pw = int(stats[plbl, cv2.CC_STAT_WIDTH])
                    pcx = px0 + pw * 0.5
                    gap_y = py0 - (cc_y0 + cc_h)
                    if abs(cx_c - pcx) <= pw * 0.45 and -int(h * 0.03) <= gap_y <= int(h * 0.06):
                        dist = abs(cx_c - pcx) + abs(gap_y)
                        if dist < best_dist:
                            best_dist = dist
                            best_parent = plbl
                if best_parent is not None:
                    cc_masks[best_parent][labels == lbl] = 255
                    cap_merged_map[best_parent] = True

            for plbl, m in cc_masks.items():
                kept_ccs.append((plbl, m))

        # 合并为完整前景二值图、填补包装盒/瓶身内部封闭空洞并剥离夹缝残余
        combined_binary = np.zeros((h, w), dtype=np.uint8)
        filled_ccs: List[Tuple[int, np.ndarray]] = []
        for plbl, m in kept_ccs:
            ff_mask = np.zeros((h + 2, w + 2), dtype=np.uint8)
            inv_m = cv2.bitwise_not(m)
            cv2.floodFill(inv_m, ff_mask, (0, 0), 0)
            m_filled = cv2.bitwise_or(m, inv_m)
            filled_ccs.append((plbl, m_filled))
            combined_binary = np.maximum(combined_binary, m_filled)
        kept_ccs = filled_ccs

        combined_binary, verified_slit = self._strip_sandwiched_bg_slits(
            combined_binary, lab, hsv, dL, dChroma, border_strip
        )

        # 形态学平滑（温和参数避免破坏盒角与瓶盖锐利轮廓）
        k_close = max(3, int(short_side * 0.004) | 1)
        k_open = max(3, int(short_side * 0.003) | 1)
        binary_smooth = cv2.morphologyEx(
            combined_binary, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_close, k_close))
        )
        binary_smooth = cv2.morphologyEx(
            binary_smooth, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_open, k_open))
        )
        if verified_slit is not None:
            binary_smooth[verified_slit] = 0

        # 4. 逐实例提取（含相邻粘连检测与拆分）
        raw_instances: List[Tuple[np.ndarray, bool]] = []
        suspected_adhesion = False
        for plbl, m in kept_ccs:
            refined_m = cv2.bitwise_and(m, binary_smooth)
            if np.sum(refined_m > 0) < 250:
                continue
            parts = self._split_touching_instances(refined_m, gx_abs)
            if len(parts) > 1:
                suspected_adhesion = True
            for part_m in parts:
                raw_instances.append((part_m, cap_merged_map.get(plbl, False)))

        # 按从左到右顺序排列实例编号
        def _inst_sort_key(item: Tuple[np.ndarray, bool]) -> Tuple[int, int]:
            ys_i, xs_i = np.where(item[0] > 0)
            return (int(xs_i.min()) if len(xs_i) else 0, int(ys_i.min()) if len(ys_i) else 0)

        raw_instances.sort(key=_inst_sort_key)

        instances: List[Tuple[InstanceRecord, np.ndarray]] = []
        edge_tol = max(3, int(short_side * 0.004))
        for idx, (inst_m, cap_merged) in enumerate(raw_instances, 1):
            ys_i, xs_i = np.where(inst_m > 0)
            if len(ys_i) < 200:
                continue
            x0, x1 = int(xs_i.min()), int(xs_i.max())
            y0, y1 = int(ys_i.min()), int(ys_i.max())
            cat, sol = self._classify_instance(inst_m)
            touches_edge = (x0 <= edge_tol) or (y0 <= edge_tol) or (x1 >= w - 1 - edge_tol) or (y1 >= h - 1 - edge_tol)
            rec = InstanceRecord(
                instance_id=idx,
                category=cat,
                bbox=(x0, y0, x1 - x0 + 1, y1 - y0 + 1),
                area=int(np.sum(inst_m > 0)),
                solidity=round(sol, 3),
                touches_orig_edge=bool(touches_edge),
                has_cap_merged=bool(cap_merged),
            )
            instances.append((rec, inst_m))

        # 5. 生成亚像素级精修 Alpha 蒙版（保留盒角锐度、瓶盖高光与透明玻璃透景）
        dist_in = cv2.distanceTransform(binary_smooth, cv2.DIST_L2, 5)
        dist_out = cv2.distanceTransform(255 - binary_smooth, cv2.DIST_L2, 5)
        sdf = dist_in - dist_out

        uniform_inward = max(0.9, short_side * 0.0010)
        feather_width = max(1.0, short_side * 0.0010)
        t = np.clip((sdf - uniform_inward + feather_width) / (2.0 * feather_width), 0.0, 1.0)
        sdf_alpha = t * t * (3.0 - 2.0 * t)
        guided_alpha = self._guided_filter(gray, sdf_alpha.astype(np.float32), radius=max(2, int(short_side * 0.0014)), eps=1e-4)
        final_alpha = 0.58 * sdf_alpha + 0.42 * guided_alpha

        # 透明/半透明玻璃区域柔化透景：仅作用于瓶体实例内部、低饱和高亮且无文字强纹理的纯透玻璃区
        glass_unstable = False
        glass_pixels_ratio = 0.0
        bottle_union = np.zeros((h, w), dtype=bool)
        for rec, inst_m in instances:
            if rec.category == "bottle":
                bottle_union |= (inst_m > 0)

        if np.any(bottle_union):
            # 识别透明玻璃内部（与背景色差小、低饱和、非高光文字边界）
            clear_glass_cand = (
                bottle_union
                & (dist_in > max(4.0, short_side * 0.006))
                & (lab[:, :, 0] > 168.0)
                & (hsv[:, :, 1] < 24.0)
                & (np.abs(dL) < 42.0)
                & (dChroma < 14.0)
                & (local_tex < 0.035)
            )
            glass_pixels_ratio = float(np.sum(clear_glass_cand)) / float(max(1, np.sum(bottle_union)))
            if 0.03 < glass_pixels_ratio < 0.68:
                # 温和透景：保留 82% 原玻璃质感，让 18% 新背景自然透过，绝不冲淡标签与液体层次
                glass_soft = cv2.GaussianBlur(clear_glass_cand.astype(np.float32), (11, 11), 0)
                final_alpha = np.where(glass_soft > 0.05, final_alpha * (1.0 - 0.18 * glass_soft), final_alpha)
            elif glass_pixels_ratio >= 0.68:
                glass_unstable = True

        # 抑制深色主体最外缘 2px 白边残晕
        if np.any(binary_smooth > 0) and float(np.median(lab[binary_smooth > 0, 0])) < 175.0:
            outer_halo = (final_alpha > 0.01) & (final_alpha < 0.84) & (lab[:, :, 0] > 218.0) & (hsv[:, :, 1] < 20.0)
            final_alpha = np.where(outer_halo, final_alpha * 0.18, final_alpha)

        final_alpha = np.clip((final_alpha - 0.02) / 0.96, 0.0, 1.0)
        clean_rgb = self._decontaminate_edge_colors(rgb_np, final_alpha)
        fg_rgba_pil = Image.fromarray(np.dstack((clean_rgb, (final_alpha * 255.0).astype(np.uint8))))

        # 6. 诊断统计：受光方向、标签清晰度 (Laplacian)、边缘残色率
        fg_mask_bool = final_alpha > 0.85
        light_direction = "front"
        if np.any(fg_mask_bool):
            fys, fxs = np.where(fg_mask_bool)
            mid_x = int(np.median(fxs))
            left_l = float(np.mean(lab[fg_mask_bool & (np.arange(w)[None, :] < mid_x), 0])) if np.any(fxs < mid_x) else 128.0
            right_l = float(np.mean(lab[fg_mask_bool & (np.arange(w)[None, :] >= mid_x), 0])) if np.any(fxs >= mid_x) else 128.0
            if left_l - right_l > 6.5:
                light_direction = "left"
            elif right_l - left_l > 6.5:
                light_direction = "right"

        # 计算主体内部清晰度（标准化到 1000px 参考尺度）
        lap_var = 0.0
        if np.any(fg_mask_bool):
            fys, fxs = np.where(fg_mask_bool)
            crop_g = (gray[fys.min() : fys.max() + 1, fxs.min() : fxs.max() + 1] * 255.0).astype(np.uint8)
            if crop_g.size > 400:
                lap = cv2.Laplacian(crop_g, cv2.CV_32F)
                lap_var = float(lap.var())

        # 检测边缘白边/残色比例
        rim_zone = (final_alpha > 0.10) & (final_alpha < 0.78)
        rim_halo_ratio = 0.0
        if np.sum(rim_zone) > 30:
            rim_halo_ratio = float(
                np.mean((lab[rim_zone, 0] > 232.0) & (hsv[rim_zone, 1] < 16.0) & (np.abs(dL[rim_zone]) < 18.0))
            )

        diag = {
            "light_direction": light_direction,
            "laplacian_var": round(lap_var, 2),
            "rim_halo_ratio": round(rim_halo_ratio, 4),
            "glass_pixels_ratio": round(glass_pixels_ratio, 4),
            "glass_unstable": glass_unstable,
            "suspected_adhesion": suspected_adhesion,
            "orig_size": [w, h],
        }
        return fg_rgba_pil, final_alpha, instances, diag


# ========================== 二、配色提取与场景化布景规划 ==========================
class ScenePlanner:
    """
    基于产品资料（优先）与商品主配色（排除原背景、强高光、深阴影），为每张图规划实景布景：
    - 严禁纯色背景与纯渐变背景
    - 缺失香调/使用场景时严禁编造香调或卖点，改用中性道具并记录缺失项
    - 同 SKU 多图复用一致场景、主色与光线方向
    - 多款同框按「主推款 -> 共通线索 -> 试香台/礼赠陈列」策略统一布景
    """

    def __init__(self):
        self.sku_scene_cache: Dict[str, ScenePlan] = {}

    @staticmethod
    def extract_product_palette(fg_rgba_pil: Image.Image, k: int = 3) -> Dict[str, Any]:
        """从商品区域提取代表色（排除原背景、明显高光与深阴影）"""
        rgba = np.array(fg_rgba_pil.convert("RGBA"))
        rgb = rgba[:, :, :3]
        alpha = rgba[:, :, 3]
        fg_rgb = rgb[alpha > 205]
        if len(fg_rgb) < 50:
            fg_rgb = rgb[alpha > 100]
        if len(fg_rgb) < 10:
            return {"hex_colors": ["#C8BFA8", "#8A7E72"], "median_l": 140.0, "is_warm": True}

        bgr = fg_rgb[:, ::-1].reshape(-1, 1, 3)
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.float32)

        # 排除明显高光 (L > 240 且低饱和) 与深阴影 (L < 22)
        valid = (~((lab[:, 0] > 240.0) & (hsv[:, 1] < 22.0))) & (lab[:, 0] > 22.0)
        filtered_rgb = fg_rgb[valid] if np.sum(valid) > 40 else fg_rgb
        filtered_lab = lab[valid] if np.sum(valid) > 40 else lab

        # 均匀抽样做 KMeans 聚类
        step = max(1, len(filtered_rgb) // 3000)
        pts = filtered_rgb[::step].astype(np.float32)
        k_use = min(k, max(1, len(pts) // 20))
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
        _, labels_k, centers = cv2.kmeans(pts, k_use, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
        counts = np.bincount(labels_k.ravel(), minlength=k_use)
        order = np.argsort(-counts)
        hex_colors = [rgb_to_hex((int(centers[i][0]), int(centers[i][1]), int(centers[i][2]))) for i in order]

        med_l = float(np.median(filtered_lab[:, 0]))
        med_b = float(np.median(filtered_lab[:, 2]))
        return {
            "hex_colors": hex_colors,
            "median_l": round(med_l, 1),
            "is_warm": bool(med_b >= 131.0),
        }

    @staticmethod
    def _match_scent_family(notes: str, ingredients: str, usage: str) -> Optional[str]:
        text = f"{notes} {ingredients} {usage}".lower()
        if any(w in text for w in ["柑橘", "柠檬", "佛手柑", "橙花", "西柚", "海洋", "海盐", "水生", "通勤", "清新", "citrus", "marine"]):
            return "citrus_fresh"
        if any(w in text for w in ["花香", "玫瑰", "茉莉", "牡丹", "铃兰", "樱花", "果香", "莓果", "桃", "约会", "floral", "rose"]):
            return "floral_soft"
        if any(w in text for w in ["木质", "雪松", "檀香", "乌木", "沉香", "烟草", "皮革", "晚间", "聚会", "酒会", "woody", "oud", "amber"]):
            return "woody_amber"
        if any(w in text for w in ["东方", "香草", "琥珀", "焦糖", "美食", "礼赠", "秋冬", "vanilla", "gourmand", "oriental"]):
            return "oriental_luxe"
        return None

    def plan_scene(
        self,
        skus: List[SkuInfo],
        palette_info: Dict[str, Any],
        instance_count: int,
        light_direction: str,
        filename: str,
    ) -> ScenePlan:
        missing_fields: List[str] = []
        unique_sku_ids = list(dict.fromkeys([s.sku_id for s in skus])) if skus else []

        # 单款或同款多瓶：优先复用同一 SKU 的场景设定与主色
        if len(unique_sku_ids) == 1 and unique_sku_ids[0] in self.sku_scene_cache:
            cached = self.sku_scene_cache[unique_sku_ids[0]]
            return ScenePlan(
                scene_id=cached.scene_id,
                scent_family=cached.scent_family,
                scene_title=cached.scene_title,
                tabletop_and_space=cached.tabletop_and_space,
                lighting_style=cached.lighting_style,
                light_direction=cached.light_direction,
                color_palette=list(cached.color_palette),
                props=list(cached.props),
                prop_count=cached.prop_count,
                prompt=cached.prompt,
                used_fragrance_data=cached.used_fragrance_data,
                missing_fields=list(cached.missing_fields),
                sku_reused=True,
            )

        # 确定定调 SKU（单款 / 多款主推 / 共通线索 / 缺失资料）
        notes_used = ""
        ingredients_used = ""
        usage_used = ""
        preferred_colors: List[str] = []
        allowed_props: List[str] = []
        multi_sku_mode = len(unique_sku_ids) > 1
        used_data_desc = ""

        if not skus:
            missing_fields.extend(["未提供产品配置", "缺少香调", "缺少使用场景"])
            used_data_desc = "无产品资料（仅依据瓶身与包装实拍配色设计中性布景，未编造香调）"
        elif not multi_sku_mode:
            s = skus[0]
            notes_used = s.fragrance_notes
            ingredients_used = s.ingredients
            usage_used = s.usage_scene
            preferred_colors = list(s.preferred_colors)
            allowed_props = list(s.allowed_props)
            if not notes_used:
                missing_fields.append("缺少香调")
            if not usage_used:
                missing_fields.append("缺少使用场景")
            parts = []
            if notes_used:
                parts.append(f"香调:{notes_used}")
            if ingredients_used:
                parts.append(f"香料:{ingredients_used}")
            if usage_used:
                parts.append(f"场景:{usage_used}")
            used_data_desc = " / ".join(parts) if parts else "仅配置SKU名称，缺少香调与使用场景（中性布景，未编造香调）"
        else:
            heroes = [s for s in skus if s.is_hero]
            if heroes:
                h_sku = heroes[0]
                notes_used = h_sku.fragrance_notes
                ingredients_used = h_sku.ingredients
                usage_used = h_sku.usage_scene
                preferred_colors = list(h_sku.preferred_colors)
                allowed_props = list(h_sku.allowed_props)
                for other in skus:
                    if other.sku_id != h_sku.sku_id:
                        preferred_colors.extend(other.preferred_colors[:1])
                if not notes_used:
                    missing_fields.append("主推款缺少香调")
                if not usage_used:
                    missing_fields.append("主推款缺少使用场景")
                used_data_desc = f"多款同框-主推款[{h_sku.sku_id}]定调({notes_used or '无香调'}/{usage_used or '无场景'})"
            else:
                # 查找各款共有的使用场景或香调
                common_scenes = set.intersection(*[set(s.usage_scene.split()) for s in skus if s.usage_scene]) if all(s.usage_scene for s in skus) else set()
                common_notes = set.intersection(*[set(s.fragrance_notes.split()) for s in skus if s.fragrance_notes]) if all(s.fragrance_notes for s in skus) else set()
                if common_scenes or common_notes:
                    notes_used = " ".join(sorted(common_notes))
                    usage_used = " ".join(sorted(common_scenes))
                    used_data_desc = f"多款同框-共通线索({notes_used or '无共有香调'}/{usage_used or '无共有场景'})"
                else:
                    missing_fields.append("多款无主推且缺少共通香调/场景")
                    used_data_desc = "多款同框无共通线索（采用高端试香台/礼赠陈列中性布景）"
                for s in skus:
                    preferred_colors.extend(s.preferred_colors[:1])
                    allowed_props.extend(s.allowed_props[:1])

        # 匹配布景流派（严禁凭颜色编造香调！）
        scent_family = self._match_scent_family(notes_used, ingredients_used, usage_used)
        if scent_family is None:
            scent_family = "neutral_studio"

        # 根据主体数量决定道具组数 (1~3 组)
        prop_count = 1 if instance_count >= 3 else (2 if instance_count == 2 else 3)

        # 拉开明度对比，保障透明玻璃、浅色盒角与深色瓶盖轮廓清晰
        med_l = float(palette_info.get("median_l", 140.0))
        is_warm = bool(palette_info.get("is_warm", True))
        if med_l > 165.0:
            tone_contrast_hint = "台面与远景保持温和中明度与清晰光影层次，适当压低背景明度以清晰衬托透明玻璃与浅色盒角轮廓"
        elif med_l < 85.0:
            tone_contrast_hint = "远景中部带柔和漫反射亮光晕，清晰勾勒深色瓶盖与暗色瓶身轮廓，避免深色主体融入暗景"
        else:
            tone_contrast_hint = "背景与台面明度与主体适度拉开层次，确保瓶身玻璃、金属盖与盒角轮廓锐利清晰"

        light_dir_cn = {
            "left": "主光源从画面左上方自然斜射，右侧保留柔和过渡阴影",
            "right": "主光源从画面右上方自然斜射，左侧保留柔和过渡阴影",
            "front": "柔和漫反射侧逆自然光，层次立体温润",
        }.get(light_direction, "柔和自然侧光")

        if scent_family == "citrus_fresh":
            scene_title = "窗边晨光浅石材台面"
            tabletop = "阳光洒落的窗边浅米灰天然石灰岩台面，远景虚化百叶窗与清透室内空间"
            lighting = f"{light_dir_cn}，清晨柔和窗光与斑驳树影"
            default_props = ["远景边缘少量清翠柑橘叶", "台面后侧柔和浅米亚麻织物褶皱", "角落极简天然石材小托盘"]
            scene_palette = preferred_colors[:2] or ["#EAE6DF", "#C9D3C5", "#9AA89C"]
        elif scent_family == "floral_soft":
            scene_title = "柔光法式梳妆台"
            tabletop = "法式柔光浅奶杏大理石梳妆台面，远景大光圈虚化半透薄纱窗帘与复古石膏线空间"
            lighting = f"{light_dir_cn}，温柔漫射晨光与浪漫浅景深光斑"
            default_props = ["画面边缘散落少量与香调呼应的柔美花瓣", "台面侧后方垂坠柔和香槟丝绒织物", "远景低调哑光陶瓷小盘"]
            scene_palette = preferred_colors[:2] or ["#F1E7E2", "#DFC6C2", "#B89A96"]
        elif scent_family == "woody_amber":
            scene_title = "深胡桃木暖光陈列台"
            tabletop = "深胡桃木与哑光暗色天然石材拼接陈列台面，远景柔焦复古木质格栅与温暖室内空间"
            lighting = f"{light_dir_cn}，低角度琥珀暖侧光与深邃焦外光晕"
            default_props = ["台面侧后方低调拉丝黄铜小饰盘", "边缘少量深色天然木纹块", "远景暗调丝绒织物衬托"]
            scene_palette = preferred_colors[:2] or ["#5A4334", "#8F6B4E", "#2F2622"]
        elif scent_family == "oriental_luxe":
            scene_title = "暖调洞石与丝绒礼赠台"
            tabletop = "意大利暖调罗马洞石与香槟丝绒衬托的礼赠陈列台面，远景温暖室内柔焦空间"
            lighting = f"{light_dir_cn}，暖金斜射光线与细腻微反光"
            default_props = ["侧后方重磅香槟真丝织物褶皱", "边缘低调古董金托盘边角", "远景柔和暖光光斑"]
            scene_palette = preferred_colors[:2] or ["#D8C2A8", "#A8845E", "#6F543D"]
        else:
            # 中性布景（缺失香调/使用场景或多款无共通线索）：仅用托盘、织物、自然石材/木质，绝不编造花果香调
            if multi_sku_mode:
                scene_title = "高端试香台与礼赠陈列空间"
                tabletop = "宽阔平整的浅暖灰天然微水泥与木质拼接试香陈列台面，远景大光圈虚化现代精品店空间"
            elif is_warm:
                scene_title = "暖调天然石材与织物陈列台"
                tabletop = "温润浅卡其洞石与细腻亚麻织物拼接台面，远景虚化窗边柔和室内空间"
            else:
                scene_title = "清透窗边灰纹石材静物台"
                tabletop = "浅灰天然石材静物陈列台面，远景虚化建筑窗棂与柔和光影空间"
            lighting = f"{light_dir_cn}，自然通透窗光与柔和景深"
            default_props = ["台面侧后方极简天然石材或陶瓷托盘", "画面边缘柔和中性色亚麻织物褶皱", "远景自然窗格光影投影"]
            scene_palette = preferred_colors[:2] or (["#DDD4C7", "#B8A99A", "#8A7D70"] if is_warm else ["#DCE0E4", "#AEB6BE", "#7B8590"])

        chosen_props = (allowed_props[:prop_count] if allowed_props else default_props[:prop_count])
        props_text = "、".join(chosen_props)
        palette_text = "、".join(scene_palette[:3])

        # 构造空景摄影提示词（绝不出现“香水/香水瓶/瓶子/包装盒”等触发多余商品生成的词）
        prompt = (
            f"高端商业静物实景摄影空景背景，1:1正方形构图。{tabletop}。"
            f"画面中央下方为宽阔平整、完全空旷无物的近景展示台面（中央区域严禁放置任何器皿、立物、标签、商标或文字）。"
            f"场景主色调协调参考 {palette_text}，{tone_contrast_hint}。"
            f"{lighting}。仅在画面外围边缘或台面远侧后方点缀 {props_text}，比例与透视自然且远离画面中央留空区。"
            f"真实光学大光圈浅景深，背景自然虚化，8K超高清真实摄影材质质感，无AI涂抹感，无水印，无文字。"
        )

        scene_key = unique_sku_ids[0] if len(unique_sku_ids) == 1 else filename
        scene_id = hashlib.md5(f"{scene_key}:{scent_family}:{scene_title}".encode("utf-8")).hexdigest()[:10]
        plan = ScenePlan(
            scene_id=scene_id,
            scent_family=scent_family,
            scene_title=scene_title,
            tabletop_and_space=tabletop,
            lighting_style=lighting,
            light_direction=light_direction,
            color_palette=list(dict.fromkeys(scene_palette + palette_info.get("hex_colors", [])[:2])),
            props=chosen_props,
            prop_count=len(chosen_props),
            prompt=prompt,
            used_fragrance_data=used_data_desc,
            missing_fields=missing_fields,
            sku_reused=False,
        )
        if len(unique_sku_ids) == 1:
            self.sku_scene_cache[unique_sku_ids[0]] = plan
        return plan


# ========================== 背景生成与实景素材回退 ==========================
class SceneBackdropProvider:
    """
    1. 优先复用火山引擎方舟豆包 Seedream 4.0 生成 1024x1024 实景空景，并无损适配 1200x1200；
    2. API 不可用时，使用已配置的实景摄影素材库 (--backdrop-dir，默认 studio_backgrounds/)；
    3. 两者均不可用时返回 None，由流水线标记「待生成背景」，绝不输出纯色或纯渐变。
    """

    def __init__(
        self,
        logger: logging.Logger,
        api_key: str = "",
        model_id: str = DEFAULT_ARK_MODEL_ID,
        base_url: str = DEFAULT_ARK_BASE_URL,
        backdrop_dir: Optional[Path] = None,
        disable_ai: bool = False,
    ):
        self.logger = logger
        self.api_key = api_key.strip()
        self.model_id = model_id.strip() or DEFAULT_ARK_MODEL_ID
        self.base_url = base_url.strip() or DEFAULT_ARK_BASE_URL
        self.backdrop_dir = backdrop_dir
        self.disable_ai = disable_ai
        self._sku_backdrop_cache: Dict[str, Image.Image] = {}

    @staticmethod
    def _post_direct(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> requests.Response:
        sess = requests.Session()
        sess.trust_env = False
        try:
            return sess.post(url, headers=headers, json=payload, timeout=timeout)
        except Exception:
            return requests.post(url, headers=headers, json=payload, timeout=timeout)

    def _call_doubao_api(self, plan: ScenePlan, seed: int, timeout: float = 55.0) -> Optional[Image.Image]:
        if self.disable_ai or not self.api_key:
            return None
        endpoint = f"{self.base_url.rstrip('/')}/images/generations"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model_id,
            "prompt": plan.prompt,
            "size": "1024x1024",
            "seed": seed,
            "guidance_scale": 6.0,
            "response_format": "b64_json",
            "watermark": False,
        }
        try:
            resp = self._post_direct(endpoint, headers, payload, timeout=timeout)
            if resp.status_code == 400:
                resp = self._post_direct(
                    endpoint,
                    headers,
                    {"model": self.model_id, "prompt": plan.prompt, "size": "1024x1024", "response_format": "b64_json"},
                    timeout=timeout,
                )
            if resp.status_code != 200:
                self.logger.warning(f"[豆包API不可用] HTTP {resp.status_code}: {resp.text[:220]}")
                return None
            items = resp.json().get("data", [])
            if not items:
                return None
            first = items[0]
            if first.get("b64_json"):
                img = Image.open(io.BytesIO(base64.b64decode(first["b64_json"]))).convert("RGB")
                return ImageOps.fit(img, (TARGET_SIZE, TARGET_SIZE), method=Image.Resampling.LANCZOS)
            if first.get("url"):
                sess = requests.Session()
                sess.trust_env = False
                r_img = sess.get(first["url"], timeout=timeout)
                r_img.raise_for_status()
                img = Image.open(io.BytesIO(r_img.content)).convert("RGB")
                return ImageOps.fit(img, (TARGET_SIZE, TARGET_SIZE), method=Image.Resampling.LANCZOS)
        except Exception as e:
            self.logger.warning(f"[豆包API请求异常] {e}")
        return None

    def _load_local_real_backdrop(self, plan: ScenePlan) -> Optional[Image.Image]:
        if self.backdrop_dir is None or not self.backdrop_dir.is_dir():
            return None
        folder_map = {
            "citrus_fresh": ["clear_marine", "floral_creamy"],
            "floral_soft": ["floral_creamy", "clear_marine"],
            "woody_amber": ["woody_amber"],
            "oriental_luxe": ["woody_amber", "floral_creamy"],
            "neutral_studio": ["clear_marine", "floral_creamy", "woody_amber"],
        }
        candidates: List[Path] = []
        for sub in folder_map.get(plan.scent_family, []):
            sub_dir = self.backdrop_dir / sub
            if sub_dir.is_dir():
                candidates.extend(
                    sorted([p for p in sub_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS])
                )
        if not candidates:
            candidates = sorted(
                [p for p in self.backdrop_dir.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS]
            )
        if not candidates:
            return None
        idx = int(plan.scene_id, 16) % len(candidates)
        chosen = candidates[idx]
        self.logger.info(f"[实景素材回退] 使用已配置实景底图: {chosen.name}")
        img = convert_to_srgb(Image.open(chosen))
        return ImageOps.fit(img, (TARGET_SIZE, TARGET_SIZE), method=Image.Resampling.LANCZOS)

    def get_backdrop(self, plan: ScenePlan, filename: str) -> Tuple[Optional[Image.Image], str]:
        if plan.sku_reused and plan.scene_id in self._sku_backdrop_cache:
            return self._sku_backdrop_cache[plan.scene_id].copy(), "doubao_seedream"

        seed = int(hashlib.md5(f"{plan.scene_id}:{filename}".encode("utf-8")).hexdigest()[:8], 16) % 2147483640
        ai_bg = self._call_doubao_api(plan, seed=seed)
        if ai_bg is not None:
            self._sku_backdrop_cache[plan.scene_id] = ai_bg.copy()
            return ai_bg, "doubao_seedream"

        local_bg = self._load_local_real_backdrop(plan)
        if local_bg is not None:
            return local_bg, "local_real_backdrop"

        return None, "none"


# ========================== 四、扩图裁剪、清晰度处理与物理光影合成 ==========================
class CanvasComposer:
    """
    将全部可见瓶盒作为整体等比缩放与移动，合成到 1200 × 1200 sRGB 实景画布：
    - 默认主体组合最长边占 75%–85%，四周保留安全边距
    - 对商品做轻度降噪与保守锐化，严禁过度磨皮或伪造标签细节
    - 仅在商品底部添加自然物理接触阴影，绝不重绘商品本身
    """

    @staticmethod
    def _conservative_denoise_and_sharpen(fg_rgb: np.ndarray, fg_alpha: np.ndarray) -> np.ndarray:
        """轻度保边降噪 + 保守亮度微锐化，避免光晕和伪造文字细节"""
        u8 = np.clip(fg_rgb, 0, 255).astype(np.uint8)
        # 轻度保边双边滤波降噪
        denoised = cv2.bilateralFilter(u8, d=5, sigmaColor=14, sigmaSpace=14)
        blended = (u8.astype(np.float32) * 0.65 + denoised.astype(np.float32) * 0.35).astype(np.uint8)

        lab = cv2.cvtColor(blended[:, :, ::-1], cv2.COLOR_BGR2LAB)
        L_f = lab[:, :, 0].astype(np.float32)
        blur = cv2.GaussianBlur(L_f, (0, 0), sigmaX=0.9)
        diff = L_f - blur
        # 仅增强真实细节边，阈值过滤噪声并限制最大增益以防光晕
        gate = np.clip((np.abs(diff) - 1.8) / 4.5, 0.0, 1.0)
        L_sharp = np.clip(L_f + np.clip(diff * gate * 0.36, -12.0, 12.0), 0.0, 255.0)
        lab[:, :, 0] = L_sharp.astype(np.uint8)
        sharp_rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)[:, :, ::-1].astype(np.float32)

        core_w = np.clip((fg_alpha - 0.15) / 0.75, 0.0, 1.0)
        return fg_rgb * (1.0 - core_w) + sharp_rgb * core_w

    def compose_1200(
        self,
        fg_rgba_pil: Image.Image,
        instances: List[Tuple[InstanceRecord, np.ndarray]],
        backdrop_pil: Image.Image,
        light_direction: str = "left",
    ) -> Tuple[Image.Image, Dict[str, Any]]:
        fg_np = np.array(fg_rgba_pil.convert("RGBA"))
        alpha_u8 = fg_np[:, :, 3]
        ys, xs = np.where(alpha_u8 > 20)
        if len(ys) < 20:
            raise ValueError("未检测到有效商品主体像素")

        gx0, gx1 = int(xs.min()), int(xs.max())
        gy0, gy1 = int(ys.min()), int(ys.max())
        gw = max(1, gx1 - gx0 + 1)
        gh = max(1, gy1 - gy0 + 1)

        # 计算目标最长边占比 (75%~85%)，根据横排多瓶/纵向单瓶/瓶盒组合微调
        aspect = float(gw) / float(gh)
        if len(instances) >= 3 or aspect > 1.35:
            target_ratio = 0.82
        elif aspect < 0.72:
            target_ratio = 0.79
        else:
            target_ratio = 0.80

        max_side = max(gw, gh)
        scale = (TARGET_SIZE * target_ratio) / float(max_side)
        # 保守放大保护：避免低分辨率原图过度放大导致糊化
        conservative_upscale_capped = False
        if scale > 2.2:
            scale = 2.2
            conservative_upscale_capped = True

        new_w = max(1, int(round(gw * scale)))
        new_h = max(1, int(round(gh * scale)))

        # 确保安全边距至少 54px (4.5%)
        safe_pad = 54
        if new_w > TARGET_SIZE - 2 * safe_pad or new_h > TARGET_SIZE - 2 * safe_pad:
            adj = min((TARGET_SIZE - 2 * safe_pad) / float(new_w), (TARGET_SIZE - 2 * safe_pad) / float(new_h))
            scale *= adj
            new_w = max(1, int(round(gw * scale)))
            new_h = max(1, int(round(gh * scale)))

        crop_fg = fg_rgba_pil.crop((gx0, gy0, gx1 + 1, gy1 + 1))
        scaled_fg = crop_fg.resize((new_w, new_h), Image.Resampling.LANCZOS)

        # 水平居中，垂直略偏下（使商品稳稳落在台面上，底部留约 10%~14% 台面空间）
        paste_x = (TARGET_SIZE - new_w) // 2
        bottom_margin = max(safe_pad, int(round(TARGET_SIZE * 0.11)))
        paste_y = TARGET_SIZE - bottom_margin - new_h
        if paste_y < safe_pad:
            paste_y = (TARGET_SIZE - new_h) // 2

        canvas_fg = np.zeros((TARGET_SIZE, TARGET_SIZE, 4), dtype=np.float32)
        canvas_fg[paste_y : paste_y + new_h, paste_x : paste_x + new_w, :] = np.array(scaled_fg, dtype=np.float32)

        fg_rgb = canvas_fg[:, :, :3]
        fg_alpha = canvas_fg[:, :, 3:4] / 255.0
        alpha_2d = canvas_fg[:, :, 3] / 255.0

        bg = np.array(
            ImageOps.fit(backdrop_pil.convert("RGB"), (TARGET_SIZE, TARGET_SIZE), method=Image.Resampling.LANCZOS),
            dtype=np.float32,
        )

        # 轻微物理接触阴影 + 顺应主光源方向的柔和投影（仅作用于台面，绝不改变商品）
        ymax_c = paste_y + new_h
        bottom_band = max(8, int(new_h * 0.042))
        foot = np.zeros((TARGET_SIZE, TARGET_SIZE), dtype=np.float32)
        y_f0 = max(0, ymax_c - bottom_band)
        foot[y_f0 : min(TARGET_SIZE, ymax_c + 4), :] = alpha_2d[y_f0 : min(TARGET_SIZE, ymax_c + 4), :]

        tight_foot = np.zeros((TARGET_SIZE, TARGET_SIZE), dtype=np.float32)
        tight_foot[max(0, ymax_c - 5) : min(TARGET_SIZE, ymax_c + 3), :] = alpha_2d[
            max(0, ymax_c - 5) : min(TARGET_SIZE, ymax_c + 3), :
        ]

        tight_sh = cv2.GaussianBlur(tight_foot, (15, 7), 0)
        contact_sh = cv2.GaussianBlur(foot, (35, 13), 0)
        shift_dir = 1 if light_direction == "left" else (-1 if light_direction == "right" else 0)
        shifted_foot = np.roll(foot, shift_dir * 22, axis=1)
        ambient_sh = cv2.GaussianBlur(shifted_foot, (81, 25), 0)

        shadow_map = np.clip(tight_sh * 0.34 + contact_sh * 0.30 + ambient_sh * 0.18, 0.0, 0.66)[:, :, None]
        bg_shadowed = bg * (1.0 - shadow_map * 0.82)

        # 商品保守降噪与微锐化
        crisp_fg = self._conservative_denoise_and_sharpen(fg_rgb, fg_alpha)

        # 极轻度边缘环境光包裹，消除生硬贴图感（绝不改变内部标签/液体色彩）
        inv_a = (1.0 - alpha_2d).astype(np.float32)
        rim_mask = cv2.GaussianBlur(inv_a, (7, 7), 0)[:, :, None] * fg_alpha
        rim_only = np.clip((0.92 - fg_alpha) / 0.92, 0.0, 1.0)
        env_light = cv2.GaussianBlur(bg_shadowed, (31, 31), 0)
        wrap_w = np.clip(rim_mask * 0.08 + rim_mask * rim_only * 0.06, 0.0, 0.12)
        harmonized_fg = crisp_fg * (1.0 - wrap_w) + env_light * wrap_w

        comp = harmonized_fg * fg_alpha + bg_shadowed * (1.0 - fg_alpha)
        out_img = Image.fromarray(np.clip(comp, 0, 255).astype(np.uint8))

        # 计算合成后的安全边距与背景轮廓干扰度
        margins = {
            "left": paste_x,
            "right": TARGET_SIZE - (paste_x + new_w),
            "top": paste_y,
            "bottom": TARGET_SIZE - (paste_y + new_h),
        }
        # 检测背景在主体外轮廓 12px 环形带内是否出现高对比道具干扰
        dil = cv2.dilate((alpha_2d > 0.5).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)))
        outer_ring = (dil > 0) & (alpha_2d < 0.05)
        bg_gray = cv2.cvtColor(bg.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        bg_grad = np.hypot(cv2.Sobel(bg_gray, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(bg_gray, cv2.CV_32F, 0, 1, ksize=3))
        contour_clutter_score = float(np.percentile(bg_grad[outer_ring], 90)) if np.any(outer_ring) else 0.0

        # 检测背景主光源方向
        bg_left = float(np.mean(bg[: int(TARGET_SIZE * 0.7), : TARGET_SIZE // 2]))
        bg_right = float(np.mean(bg[: int(TARGET_SIZE * 0.7), TARGET_SIZE // 2 :]))
        bg_light_dir = "left" if (bg_left - bg_right > 8.0) else ("right" if (bg_right - bg_left > 8.0) else "front")

        # 验证每个实例是否全部落入 1200x1200 画布内
        retained_bottles = 0
        retained_boxes = 0
        for rec, _ in instances:
            ix, iy, iw, ih = rec.bbox
            nx0 = paste_x + (ix - gx0) * scale
            ny0 = paste_y + (iy - gy0) * scale
            nx1 = paste_x + (ix + iw - gx0) * scale
            ny1 = paste_y + (iy + ih - gy0) * scale
            if nx0 >= 0 and ny0 >= 0 and nx1 <= TARGET_SIZE and ny1 <= TARGET_SIZE:
                if rec.category == "bottle":
                    retained_bottles += 1
                else:
                    retained_boxes += 1

        comp_metrics = {
            "scale_factor": round(scale, 3),
            "longest_side_ratio": round(max(new_w, new_h) / float(TARGET_SIZE), 3),
            "margins_px": margins,
            "conservative_upscale_capped": conservative_upscale_capped,
            "contour_clutter_score": round(contour_clutter_score, 4),
            "bg_light_dir": bg_light_dir,
            "retained_bottles": retained_bottles,
            "retained_boxes": retained_boxes,
            "paste_box": [paste_x, paste_y, new_w, new_h],
        }
        return out_img, comp_metrics


# ========================== 五、自动质检与对照图生成 ==========================
class QualityAuditor:
    """自动执行全维度商品图质检，发现异常或无法可靠判断时标记「待复核」"""

    @staticmethod
    def audit(
        out_img: Optional[Image.Image],
        skus: List[SkuInfo],
        instances: List[Tuple[InstanceRecord, np.ndarray]],
        seg_diag: Dict[str, Any],
        comp_metrics: Dict[str, Any],
        scene_source: str,
    ) -> Tuple[str, List[str]]:
        if scene_source == "none" or out_img is None:
            return "待生成背景", ["背景生成服务不可用且未找到匹配实景素材（禁止纯色/渐变兜底）"]

        reasons: List[str] = []
        if out_img.size != (TARGET_SIZE, TARGET_SIZE):
            reasons.append(f"输出尺寸异常: {out_img.size} != ({TARGET_SIZE}, {TARGET_SIZE})")

        margins = comp_metrics.get("margins_px", {})
        if any(margins.get(k, 0) < 36 for k in ("left", "right", "top", "bottom")):
            reasons.append(f"安全边距不足: {margins}")

        if any(rec.touches_orig_edge for rec, _ in instances):
            reasons.append("原图商品已触碰或被画框边缘截断（已保留可见部分、未补画，需复核）")

        det_bottles = sum(1 for r, _ in instances if r.category == "bottle")
        det_boxes = sum(1 for r, _ in instances if r.category == "box")
        ret_bottles = int(comp_metrics.get("retained_bottles", 0))
        ret_boxes = int(comp_metrics.get("retained_boxes", 0))

        if ret_bottles < det_bottles or ret_boxes < det_boxes:
            reasons.append(f"部分实例未完整落入画布 (识别瓶{det_bottles}/盒{det_boxes} -> 保留瓶{ret_bottles}/盒{ret_boxes})")

        # 核对配置中的预期数量（疑似漏瓶/漏盒）
        exp_b = sum(s.expected_bottles for s in skus if s.expected_bottles is not None)
        exp_x = sum(s.expected_boxes for s in skus if s.expected_boxes is not None)
        if exp_b > 0 and det_bottles < exp_b:
            reasons.append(f"疑似漏瓶：配置预期 {exp_b} 瓶，实际识别 {det_bottles} 瓶")
        if exp_x > 0 and det_boxes < exp_x:
            reasons.append(f"疑似漏盒：配置预期 {exp_x} 盒，实际识别 {det_boxes} 盒")
        if len(skus) > 1 and (det_bottles + det_boxes) < len(skus):
            reasons.append(f"多SKU配置数量({len(skus)})大于识别到的实例总数({det_bottles + det_boxes})，疑似漏检或粘连")

        if seg_diag.get("suspected_adhesion"):
            reasons.append("检测到相邻瓶体或瓶盒紧贴粘连（已自动沿谷值拆分实例，建议复核交界处）")

        if seg_diag.get("rim_halo_ratio", 0.0) > 0.14:
            reasons.append(f"主体外缘疑似存在白边或原背景残色 (rim_halo={seg_diag['rim_halo_ratio']})")

        if seg_diag.get("glass_unstable"):
            reasons.append("大面积高透玻璃区域透景稳定性偏低，建议复核")

        orig_w, orig_h = seg_diag.get("orig_size", [1200, 1200])
        if min(orig_w, orig_h) < 420 or seg_diag.get("laplacian_var", 999.0) < 48.0:
            reasons.append(
                f"原图分辨率偏低或疑似标签模糊 (原尺寸 {orig_w}x{orig_h}, 清晰度={seg_diag.get('laplacian_var')})"
            )

        if comp_metrics.get("contour_clutter_score", 0.0) > 0.42:
            reasons.append(f"商品外轮廓紧邻区域存在较高对比背景纹理/道具干扰 ({comp_metrics['contour_clutter_score']})")

        subj_dir = seg_diag.get("light_direction", "front")
        bg_dir = comp_metrics.get("bg_light_dir", "front")
        if subj_dir in ("left", "right") and bg_dir in ("left", "right") and subj_dir != bg_dir:
            reasons.append(f"主体受光方向({subj_dir})与背景主光方向({bg_dir})不一致，建议复核光影协调度")

        status = "待复核" if reasons else "完成"
        return status, reasons


def render_instance_overlay(orig_srgb: Image.Image, instances: List[Tuple[InstanceRecord, np.ndarray]]) -> Image.Image:
    """绘制逐实例彩色轮廓与类别编号预览图"""
    vis = np.array(orig_srgb.convert("RGB")).copy()
    colors = [(37, 99, 235), (16, 185, 129), (217, 119, 6), (124, 58, 237), (220, 38, 38), (8, 145, 178)]
    for idx, (rec, inst_m) in enumerate(instances):
        c = colors[idx % len(colors)]
        contours, _ = cv2.findContours(inst_m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(vis, contours, -1, c, max(2, min(vis.shape[:2]) // 300))
        x, y, bw, bh = rec.bbox
        cv2.rectangle(vis, (x, y), (x + bw, y + bh), c, 2)
        label = f"#{rec.instance_id} {rec.category}"
        cv2.putText(vis, label, (x + 4, max(22, y + 22)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, c, 2, cv2.LINE_AA)
    return Image.fromarray(vis)


def render_comparison_sheet(
    orig_srgb: Image.Image,
    inst_overlay: Image.Image,
    final_1200: Optional[Image.Image],
    title_text: str,
) -> Image.Image:
    """生成「原图 | 逐实例分割预览 | 1200x1200 成品」三联对照图"""
    panel = 600
    header_h = 46
    sheet = Image.new("RGB", (panel * 3 + 32, panel + header_h + 16), (248, 250, 252))
    draw = ImageDraw.Draw(sheet)
    draw.text((16, 14), title_text, fill=(15, 23, 42))

    def _fit_panel(im: Image.Image) -> Image.Image:
        box = Image.new("RGB", (panel, panel), (241, 245, 249))
        cp = im.copy()
        cp.thumbnail((panel - 8, panel - 8), Image.Resampling.LANCZOS)
        box.paste(cp, ((panel - cp.width) // 2, (panel - cp.height) // 2))
        return box

    p1 = _fit_panel(orig_srgb)
    p2 = _fit_panel(inst_overlay)
    if final_1200 is not None:
        p3 = _fit_panel(final_1200)
    else:
        p3 = Image.new("RGB", (panel, panel), (226, 232, 240))
        ImageDraw.Draw(p3).text((180, 285), "PENDING BACKDROP", fill=(100, 116, 139))

    sheet.paste(p1, (8, header_h))
    sheet.paste(p2, (panel + 16, header_h))
    sheet.paste(p3, (panel * 2 + 24, header_h))
    return sheet


# ========================== 批量主流程 ==========================
class PerfumeSceneBatchWorkflow:
    def __init__(
        self,
        input_dir: Path,
        output_dir: Path,
        config_path: Optional[Path] = None,
        export_format: str = "png",
        backdrop_dir: Optional[Path] = None,
        disable_ai: bool = False,
    ):
        self.input_dir = input_dir.resolve()
        self.output_dir = output_dir.resolve()
        self.export_format = export_format.lower().strip()
        if self.export_format not in ("png", "jpg", "jpeg"):
            raise ValueError("export_format 仅支持 png 或 jpg")

        self.dirs = {
            "outputs": self.output_dir / "outputs",
            "masks": self.output_dir / "masks",
            "previews": self.output_dir / "previews",
            "comparisons": self.output_dir / "comparisons",
        }
        for d in self.dirs.values():
            d.mkdir(parents=True, exist_ok=True)

        self.logger = logging.getLogger("perfume_scene_workflow")
        self.logger.setLevel(logging.INFO)
        if not self.logger.handlers:
            h = logging.StreamHandler(sys.stdout)
            h.setFormatter(logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%H:%M:%S"))
            self.logger.addHandler(h)

        self.catalog = ProductCatalog(config_path)
        self.segmenter = InstanceSegmenter(self.logger)
        self.planner = ScenePlanner()
        api_key, model_id, base_url = load_ark_credentials()
        self.backdrop_provider = SceneBackdropProvider(
            self.logger,
            api_key=api_key,
            model_id=model_id,
            base_url=base_url,
            backdrop_dir=backdrop_dir,
            disable_ai=disable_ai,
        )
        self.composer = CanvasComposer()
        self.srgb_icc = get_srgb_icc_bytes()

    def _safe_output_stem(self, file_path: Path, seen_stems: Dict[str, int]) -> str:
        stem = file_path.stem
        if stem not in seen_stems:
            seen_stems[stem] = 1
            return stem
        seen_stems[stem] += 1
        ext_tag = file_path.suffix.lstrip(".").lower()
        return f"{stem}_{ext_tag}"

    def run(self) -> List[ImageReport]:
        files = sorted(
            [p for p in self.input_dir.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in SUPPORTED_EXTS]
        )
        self.logger.info(f"开始批量处理：输入目录 {self.input_dir}，共发现 {len(files)} 张商品图")
        reports: List[ImageReport] = []
        seen_stems: Dict[str, int] = {}

        for idx, fpath in enumerate(files, 1):
            safe_stem = self._safe_output_stem(fpath, seen_stems)
            self.logger.info(f"[{idx}/{len(files)}] 正在处理: {fpath.name}")
            try:
                rep = self._process_one(fpath, safe_stem)
                reports.append(rep)
                self.logger.info(
                    f"  -> 状态: {rep.status} | 识别: 瓶{rep.detected_bottles}/盒{rep.detected_boxes} | 场景: {rep.scene_title} ({rep.scene_source})"
                )
            except Exception as e:
                err_msg = f"{type(e).__name__}: {e}"
                self.logger.error(f"  -> 处理失败并已跳过 [{fpath.name}]: {err_msg}\n{traceback.format_exc()}")
                skus = self.catalog.get_skus_for_file(fpath)
                reports.append(
                    ImageReport(
                        filename=fpath.name,
                        input_path=str(fpath),
                        skus=[s.sku_id for s in skus],
                        detected_bottles=0,
                        detected_boxes=0,
                        retained_bottles=0,
                        retained_boxes=0,
                        used_fragrance_data="",
                        missing_fields=[],
                        scene_title="",
                        scene_source="none",
                        color_palette=[],
                        props=[],
                        output_path="",
                        alpha_mask_path="",
                        instance_mask_paths=[],
                        preview_path="",
                        comparison_path="",
                        status="失败",
                        review_reasons=[err_msg],
                    )
                )

        self._write_reports(reports)
        self.logger.info(f"批处理完成！报告已写入: {self.output_dir / 'report.json'} 与 {self.output_dir / 'report.csv'}")
        return reports

    def _process_one(self, fpath: Path, safe_stem: str) -> ImageReport:
        skus = self.catalog.get_skus_for_file(fpath)
        with Image.open(fpath) as raw_im:
            im_exif = ImageOps.exif_transpose(raw_im)
            orig_srgb = convert_to_srgb(im_exif)

        # 1. 精细抠图与逐实例分割
        fg_rgba, final_alpha, instances, seg_diag = self.segmenter.segment_and_refine(orig_srgb)

        # 保存合成 Alpha 蒙版与逐实例蒙版
        alpha_path = self.dirs["masks"] / f"{safe_stem}_alpha.png"
        Image.fromarray((final_alpha * 255.0).astype(np.uint8)).save(alpha_path)

        inst_mask_paths: List[str] = []
        for rec, inst_m in instances:
            mp = self.dirs["masks"] / f"{safe_stem}_inst_{rec.instance_id:02d}_{rec.category}.png"
            Image.fromarray(inst_m).save(mp)
            rec.mask_path = str(mp)
            inst_mask_paths.append(str(mp))

        # 保存逐实例轮廓预览
        inst_overlay = render_instance_overlay(orig_srgb, instances)
        preview_path = self.dirs["previews"] / f"{safe_stem}_instances_preview.jpg"
        inst_overlay.save(preview_path, format="JPEG", quality=92)

        # 2. 提取代表色并规划场景
        palette_info = self.planner.extract_product_palette(fg_rgba)
        plan = self.planner.plan_scene(
            skus=skus,
            palette_info=palette_info,
            instance_count=len(instances),
            light_direction=seg_diag["light_direction"],
            filename=fpath.name,
        )

        # 3. 获取实景背景（豆包 Seedream -> 已配置实景素材 -> 均不可用则标记待生成背景）
        backdrop_pil, scene_source = self.backdrop_provider.get_backdrop(plan, fpath.name)

        out_path_str = ""
        final_1200: Optional[Image.Image] = None
        comp_metrics: Dict[str, Any] = {}

        if backdrop_pil is not None:
            final_1200, comp_metrics = self.composer.compose_1200(
                fg_rgba_pil=fg_rgba,
                instances=instances,
                backdrop_pil=backdrop_pil,
                light_direction=plan.light_direction,
            )
            ext_out = ".png" if self.export_format == "png" else ".jpg"
            out_path = self.dirs["outputs"] / f"{safe_stem}_1200{ext_out}"
            if self.export_format == "png":
                final_1200.save(out_path, format="PNG", icc_profile=self.srgb_icc, compress_level=3)
            else:
                final_1200.save(out_path, format="JPEG", quality=95, subsampling=0, icc_profile=self.srgb_icc)
            out_path_str = str(out_path)
        else:
            # 不可用时保存透明抠图预览供后续补图，严禁以纯色/渐变充当成品
            pending_prev = self.dirs["previews"] / f"{safe_stem}_cutout_rgba.png"
            fg_rgba.save(pending_prev, format="PNG", icc_profile=self.srgb_icc)

        # 4. 自动质检与三联对照图
        status, review_reasons = QualityAuditor.audit(
            out_img=final_1200,
            skus=skus,
            instances=instances,
            seg_diag=seg_diag,
            comp_metrics=comp_metrics,
            scene_source=scene_source,
        )

        det_b = sum(1 for r, _ in instances if r.category == "bottle")
        det_x = sum(1 for r, _ in instances if r.category == "box")
        status_ascii = {"完成": "PASS", "待复核": "REVIEW", "待生成背景": "PENDING_BG", "失败": "FAIL"}.get(status, status)
        comp_title = f"{fpath.name} | {status_ascii} | Bottles:{det_b} Boxes:{det_x} | {scene_source} | 1200x1200 sRGB"
        comp_sheet = render_comparison_sheet(orig_srgb, inst_overlay, final_1200, comp_title)
        comp_path = self.dirs["comparisons"] / f"{safe_stem}_compare.jpg"
        comp_sheet.save(comp_path, format="JPEG", quality=92)

        return ImageReport(
            filename=fpath.name,
            input_path=str(fpath),
            skus=[s.sku_id for s in skus],
            detected_bottles=det_b,
            detected_boxes=det_x,
            retained_bottles=int(comp_metrics.get("retained_bottles", 0)),
            retained_boxes=int(comp_metrics.get("retained_boxes", 0)),
            used_fragrance_data=plan.used_fragrance_data,
            missing_fields=plan.missing_fields,
            scene_title=plan.scene_title,
            scene_source=scene_source,
            color_palette=plan.color_palette,
            props=plan.props,
            output_path=out_path_str,
            alpha_mask_path=str(alpha_path),
            instance_mask_paths=inst_mask_paths,
            preview_path=str(preview_path),
            comparison_path=str(comp_path),
            status=status,
            review_reasons=review_reasons,
            metrics={**seg_diag, **comp_metrics},
        )

    def _write_reports(self, reports: List[ImageReport]) -> None:
        json_path = self.output_dir / "report.json"
        payload = {
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "total": len(reports),
            "summary": {
                "完成": sum(1 for r in reports if r.status == "完成"),
                "待复核": sum(1 for r in reports if r.status == "待复核"),
                "待生成背景": sum(1 for r in reports if r.status == "待生成背景"),
                "失败": sum(1 for r in reports if r.status == "失败"),
            },
            "items": [asdict(r) for r in reports],
        }
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        csv_path = self.output_dir / "report.csv"
        fieldnames = [
            "filename",
            "skus",
            "detected_bottles",
            "detected_boxes",
            "retained_bottles",
            "retained_boxes",
            "used_fragrance_data",
            "missing_fields",
            "scene_title",
            "scene_source",
            "color_palette",
            "props",
            "output_path",
            "status",
            "review_reasons",
        ]
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in reports:
                writer.writerow(
                    {
                        "filename": r.filename,
                        "skus": "|".join(r.skus),
                        "detected_bottles": r.detected_bottles,
                        "detected_boxes": r.detected_boxes,
                        "retained_bottles": r.retained_bottles,
                        "retained_boxes": r.retained_boxes,
                        "used_fragrance_data": r.used_fragrance_data,
                        "missing_fields": "|".join(r.missing_fields),
                        "scene_title": r.scene_title,
                        "scene_source": r.scene_source,
                        "color_palette": "|".join(r.color_palette),
                        "props": "|".join(r.props),
                        "output_path": r.output_path,
                        "status": r.status,
                        "review_reasons": " ; ".join(r.review_reasons),
                    }
                )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="香水商品图自动精修与场景化布景工作流 (1200x1200 sRGB 批处理 CLI)"
    )
    parser.add_argument("--input-dir", "-i", type=str, required=True, help="原图输入目录 (支持 JPG/PNG/WebP)")
    parser.add_argument("--output-dir", "-o", type=str, required=True, help="输出目录（含 outputs/masks/previews/comparisons/report）")
    parser.add_argument("--config", "-c", type=str, default="", help="可选：CSV 或 JSON 产品资料配置文件路径")
    parser.add_argument("--format", "-f", choices=["png", "jpg"], default="png", help="导出格式：默认 png，可选 jpg")
    parser.add_argument(
        "--backdrop-dir",
        type=str,
        default=str(BASE_DIR / "studio_backgrounds"),
        help="可选：API 不可用时的实景素材回退目录（留空或传 none 则不回退，标记待生成背景）",
    )
    parser.add_argument("--no-ai", action="store_true", help="仅使用已配置实景素材（不请求豆包 API）")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg_path = Path(args.config) if args.config else None
    bd_arg = (args.backdrop_dir or "").strip()
    backdrop_dir = None if (not bd_arg or bd_arg.lower() == "none") else Path(bd_arg)

    wf = PerfumeSceneBatchWorkflow(
        input_dir=Path(args.input_dir),
        output_dir=Path(args.output_dir),
        config_path=cfg_path,
        export_format=args.format,
        backdrop_dir=backdrop_dir,
        disable_ai=bool(args.no_ai),
    )
    wf.run()


if __name__ == "__main__":
    main()
