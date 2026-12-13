"""舞萌 DX 官方视觉风格「主流角色 / 旅行伙伴辨识」（Chara Recognition）图形人机验证。

核心机制：
- 在 4 / 6 / 9 / 12 格精致舞萌圆形舞台卡片（2× 超采样抗锯齿渲染）中展示舞萌 DX 官方旅行伙伴立绘，
  每格对应一名互不重复的角色，玩家需找出题目指定的舞萌角色所在格子并回复编号。
- 全难度启用「舞萌清透蓝图双色调（Duotone）」漫画印刷风渲染网格区域（藏青 -> 天蓝 -> 纯白），
  彻底剥离发色/瞳色/肤色等百科文字线索，同时保留高对比度锐利线稿细节（发型、兽耳、服装、道具、神态），
  真人玩家 1 秒认出而视觉 AI 极难按颜色文本蒙猜；顶部标题栏保持清爽彩色风格。
- 严格遵循「画风与头身比一致 + 同类强迷惑 + 纯舞萌原创 + 零重复 + 零剧透」规则：
  - 独立划分 chibi（2~3.5 头身萌系）/ anime（5~7 头身正比）/ bear_ring（圆环头套熊）/ bear_hat（草帽熊）四套画风池；
  - 同一道题内目标格与干扰格严格锁定同一画风池，且全员为纯舞萌原创旅行伙伴（零外部联动）；
  - 同一角色在整张图中最多出现 1 格，绝不把目标角色的其他衣装塞进干扰格；
  - 题干仅点名角色中文名，绝不剧透发色、衣着、耳饰或物种特征。
- 四档难度：
  - easy  ：2×2（4 格），7 位最高知名度经典角色（等概率），目标优先使用经典基础立绘，清透冰蓝蓝图圆底
  - medium：3×2（6 格），全部 10 位主流角色（等概率），随机抽取任意官方版本衣装
  - hard  ：3×3（9 格），全部 10 位主流角色随机版本 + 均衡 5 深蓝图曲绘/4 冰蓝圆底 + 轻微角度倾斜（±8°）
  - devil ：4×3（12 格），12 格全员同画风高密度排布 + 随机版本 + 全深蓝图曲绘圆底 + 轻微缩放与旋转（±12°）
- 全部素材来自本地 ``libraries/assets/captcha_charas/`` 与本地曲绘目录，零网络依赖；
  在无素材目录的极端 CI 环境下自动降级为内置几何徽记兜底卡片，保证永不崩溃。
"""
import asyncio
import base64
import io
import json
import math
import random
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from ..config import log, maiconfig
except (ImportError, ValueError):  # 独立脚本 / importlib 单测
    import logging

    log = logging.getLogger(__name__)
    maiconfig = None

DIFFICULTIES: Tuple[str, ...] = ('easy', 'medium', 'hard', 'devil')
DIFFICULTY_LABELS: Dict[str, str] = {
    'easy': '简单',
    'medium': '中等',
    'hard': '困难',
    'devil': '魔鬼',
}

# 10 位主流可提问舞萌角色元数据：char_key -> (中文名, 分组, 兜底主题色)
CHAR_META: Dict[str, Tuple[str, str, Tuple[int, int, int]]] = {
    'salt': ('纱露朵', 'girl', (134, 168, 244)),
    'ras': ('拉兹', 'girl', (244, 122, 146)),
    'chiffon': ('雪纺', 'girl', (242, 196, 74)),
    'otohime': ('乙姬', 'girl', (236, 98, 134)),
    'shama': ('莎玛', 'girl', (78, 124, 178)),
    'milk': ('牛奶', 'girl', (96, 200, 176)),
    'kurohime': ('黑姬', 'girl', (148, 72, 118)),
    'mika': ('百合咲美香', 'girl', (168, 138, 226)),
    'derakkuma': ('迪拉熊', 'bear', (62, 174, 236)),
    'limekuma': ('青柠熊', 'bear', (118, 196, 86)),
}

ALL_CHAR_KEYS: Tuple[str, ...] = tuple(CHAR_META.keys())

# 8 位舞萌看板娘（medium/hard/devil 90% 均抽池）与 6 位最高知名度经典看板娘（easy 90% 均抽池）
ALL_GIRL_KEYS: Tuple[str, ...] = (
    'salt',
    'ras',
    'chiffon',
    'otohime',
    'shama',
    'milk',
    'kurohime',
    'mika',
)
EASY_GIRL_KEYS: Tuple[str, ...] = (
    'salt',
    'ras',
    'chiffon',
    'otohime',
    'shama',
    'milk',
)

# easy 难度可抽角色集（6 位经典看板娘 + 迪拉熊；默认随机按 90% 看板娘均抽 + 10% 迪拉熊）
EASY_CHAR_KEYS: Tuple[str, ...] = EASY_GIRL_KEYS + ('derakkuma',)

# 默认随机抽题中看板娘占比（其余 10% 抽 derakkuma；limekuma 仅支持显式传入 char_key 调用）
_DEFAULT_GIRL_WEIGHT = 0.90

# 难度排版配置：(cols, rows, cell_size, gap, accent_rgb)
_LEVEL_SPECS: Dict[str, Tuple[int, int, int, int, Tuple[int, int, int]]] = {
    'easy': (2, 2, 248, 16, (34, 168, 108)),
    'medium': (3, 2, 228, 14, (36, 132, 226)),
    'hard': (3, 3, 212, 14, (232, 126, 28)),
    'devil': (4, 3, 196, 12, (196, 52, 122)),
}

# 清透舞萌蓝图浅底渐变表（全部统一于冰蓝-天蓝-雪白单色系，无色相泄露，仅保留微弱明暗层次）
_BLUEPRINT_LIGHT_PALETTES: Tuple[Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]], ...] = (
    ((244, 248, 255), (218, 232, 249), (146, 180, 218)),
    ((240, 246, 255), (210, 226, 246), (138, 174, 214)),
    ((246, 250, 255), (222, 235, 250), (152, 184, 220)),
    ((238, 245, 254), (206, 223, 244), (132, 168, 210)),
    ((242, 248, 255), (214, 230, 248), (142, 178, 216)),
    ((245, 249, 255), (219, 233, 249), (148, 182, 219)),
)

# 舞萌蓝图双色调（Duotone）三段锚点：深藏青 -> 舞萌天蓝 -> 雪白
_DUOTONE_NAVY = np.array([24.0, 38.0, 66.0], dtype=np.float32)
_DUOTONE_MID = np.array([74.0, 118.0, 168.0], dtype=np.float32)
_DUOTONE_WHITE = np.array([248.0, 251.0, 255.0], dtype=np.float32)

# 深蓝图压暗曲绘底三段锚点（保持与角色一致的蓝图色系，同时足够沉稳衬托高对比立绘）
_COVER_DUOTONE_DARK = np.array([15.0, 26.0, 48.0], dtype=np.float32)
_COVER_DUOTONE_MID = np.array([42.0, 70.0, 112.0], dtype=np.float32)
_COVER_DUOTONE_LIGHT = np.array([112.0, 148.0, 192.0], dtype=np.float32)

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_ASSETS_DIR = Path(__file__).resolve().parent / 'assets' / 'captcha_charas'
_MANIFEST_PATH = _ASSETS_DIR / 'manifest.json'
_IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.webp'})

_CACHE_LOCK = threading.Lock()
_MANIFEST_CACHE: Optional[List[Dict[str, object]]] = None
_SPRITE_CACHE: Dict[str, Optional[Image.Image]] = {}
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.ImageFont] = {}
_COVER_FILES_CACHE: Dict[Path, List[Path]] = {}
_VIGNETTE_CACHE: Dict[int, Image.Image] = {}
_SHADOW_DISC_CACHE: Dict[int, Image.Image] = {}


@dataclass(frozen=True)
class CharaChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'chara'
    mime_type: str = 'image/png'
    answer_hint: str = ''
    char_key: str = ''
    char_name: str = ''

    def image_segment_uri(self) -> str:
        return 'base64://' + base64.b64encode(self.image).decode('ascii')


@dataclass(frozen=True)
class _CellEntry:
    char_key: str
    name_zh: str
    group: str
    sprite_file: Optional[str]
    is_target: bool
    palette_idx: int
    use_cover: bool
    angle_deg: float
    scale_factor: float


def normalize_difficulty(value) -> str:
    """将任意难度别名规整为 easy / medium / hard / devil，未知值回落 easy。"""
    text = str(value or '').strip().lower()
    aliases = {
        '简单': 'easy', '容易': 'easy', '基础': 'easy', 'e': 'easy', '1': 'easy',
        '中等': 'medium', '普通': 'medium', '一般': 'medium', 'm': 'medium', '2': 'medium',
        '困难': 'hard', '难': 'hard', '高难': 'hard', 'h': 'hard', '3': 'hard',
        '魔鬼': 'devil', '地狱': 'devil', '恶魔': 'devil', 'hell': 'devil', 'd': 'devil', '4': 'devil',
    }
    text = aliases.get(text, text)
    return text if text in DIFFICULTIES else 'easy'


def normalize_char_key(value: Optional[str]) -> Optional[str]:
    """规整角色标识或中/日文别名为标准 char_key，非法或空值返回 None。"""
    if not value:
        return None
    text = str(value).strip().lower().replace('-', '_').replace(' ', '')
    aliases = {
        'salt': 'salt', '纱露朵': 'salt', '盐': 'salt', 'ソルト': 'salt',
        'ras': 'ras', '拉兹': 'ras', 'ラズ': 'ras',
        'chiffon': 'chiffon', '雪纺': 'chiffon', 'シフォン': 'chiffon',
        'otohime': 'otohime', '乙姬': 'otohime', '乙姫': 'otohime',
        'shama': 'shama', '莎玛': 'shama', 'しゃま': 'shama',
        'milk': 'milk', '牛奶': 'milk', 'みるく': 'milk',
        'kurohime': 'kurohime', '黑姬': 'kurohime', '黒姫': 'kurohime',
        'mika': 'mika', '百合咲美香': 'mika', '美香': 'mika', '百合咲ミカ': 'mika', 'ミカ': 'mika',
        'derakkuma': 'derakkuma', 'kuma': 'derakkuma', '迪拉熊': 'derakkuma', 'でらっくま': 'derakkuma',
        'limekuma': 'limekuma', 'lime': 'limekuma', '青柠熊': 'limekuma', 'らいむっくま': 'limekuma',
    }
    key = aliases.get(text, text)
    return key if key in CHAR_META else None


def _static_root() -> Path:
    configured = str(getattr(maiconfig, 'maimaidxpath', '') or '').strip() if maiconfig else ''
    if configured:
        p = Path(configured)
        if p.exists():
            return p
    return _PLUGIN_ROOT / 'static'


def _list_cover_files() -> List[Path]:
    for base in (_static_root() / 'mai' / 'cover', _PLUGIN_ROOT / 'static' / 'mai' / 'cover'):
        if not base.is_dir():
            continue
        with _CACHE_LOCK:
            cached = _COVER_FILES_CACHE.get(base)
            if cached is not None:
                return cached
        files = sorted(
            p for p in base.iterdir()
            if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in _IMAGE_EXTS
        )
        with _CACHE_LOCK:
            _COVER_FILES_CACHE[base] = files
        if files:
            return files
    return []


def _load_font(kind: str, size: int) -> ImageFont.ImageFont:
    """加载字体：kind='cn' 优先圆体中文，kind='num' 优先 Torus 数字字体，带多级回退。"""
    key = (kind, size)
    with _CACHE_LOCK:
        cached = _FONT_CACHE.get(key)
        if cached is not None:
            return cached

    font_dir = _static_root() / 'font'
    fallback_font_dir = _PLUGIN_ROOT / 'static' / 'font'

    if kind == 'num':
        candidates = [
            font_dir / 'Torus SemiBold.otf',
            fallback_font_dir / 'Torus SemiBold.otf',
            font_dir / 'ResourceHanRoundedCN-Bold.ttf',
            fallback_font_dir / 'ResourceHanRoundedCN-Bold.ttf',
            Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf'),
            Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
        ]
    else:
        candidates = [
            font_dir / 'ResourceHanRoundedCN-Bold.ttf',
            fallback_font_dir / 'ResourceHanRoundedCN-Bold.ttf',
            font_dir / 'MapleMono-NF-CN-SemiBold.ttf',
            fallback_font_dir / 'MapleMono-NF-CN-SemiBold.ttf',
            font_dir / 'ShangguMonoSC-Regular.otf',
            fallback_font_dir / 'ShangguMonoSC-Regular.otf',
            Path('/System/Library/Fonts/PingFang.ttc'),
            Path('/System/Library/Fonts/STHeiti Medium.ttc'),
            Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc'),
            Path('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc'),
            Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
        ]

    loaded: Optional[ImageFont.ImageFont] = None
    for path in candidates:
        if path.is_file():
            try:
                loaded = ImageFont.truetype(str(path), size=size)
                break
            except Exception:
                continue
    if loaded is None:
        loaded = ImageFont.load_default()
    else:
        with _CACHE_LOCK:
            _FONT_CACHE[key] = loaded
    return loaded


def _load_manifest() -> List[Dict[str, object]]:
    """线程安全地读取并缓存角色素材清单，缺失或为空时返回空列表（自动走兜底）。"""
    global _MANIFEST_CACHE
    with _CACHE_LOCK:
        if _MANIFEST_CACHE is not None:
            return _MANIFEST_CACHE

    entries: List[Dict[str, object]] = []
    if _MANIFEST_PATH.is_file():
        try:
            raw = json.loads(_MANIFEST_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    fname = str(item.get('file') or '').strip()
                    if not fname or not (_ASSETS_DIR / fname).is_file():
                        continue
                    entries.append(item)
        except Exception as exc:
            log.warning(f'[captcha_chara] 读取 manifest 失败，将使用兜底徽记: {exc}')
            entries = []

    with _CACHE_LOCK:
        _MANIFEST_CACHE = entries
    return entries


def _apply_blueprint_duotone(
    im: Image.Image,
    *,
    for_cover: bool = False,
) -> Image.Image:
    """将角色立绘或背景映射为高清晰度舞萌蓝图双色调（藏青 -> 天蓝 -> 纯白），剥离发色/瞳色且保留锐利线稿。"""
    rgba = im.convert('RGBA')
    arr = np.asarray(rgba, dtype=np.float32)
    alpha = arr[..., 3]
    lum = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]) / 255.0

    if for_cover:
        # 曲绘圆底：温和压暗映射至深蓝图色阶
        t = np.clip(lum, 0.0, 1.0) ** 1.08
        c0, c1, c2 = _COVER_DUOTONE_DARK, _COVER_DUOTONE_MID, _COVER_DUOTONE_LIGHT
    else:
        # 角色立绘：对有效像素做温和百分位对比度拉伸 + 线稿微压实，避免淡色角色发灰发白
        valid = lum[alpha > 20.0]
        if valid.size >= 32:
            lo = min(float(np.percentile(valid, 2.0)), 0.22)
            hi = max(float(np.percentile(valid, 98.0)), 0.86)
            span = max(0.28, hi - lo)
            t = np.clip((lum - lo) / span, 0.0, 1.0)
        else:
            t = np.clip(lum, 0.0, 1.0)
        # 轻微伽马压实中暗部，使线稿、睫毛、衣褶与轮廓更加清晰锐利
        t = t ** 1.10
        c0, c1, c2 = _DUOTONE_NAVY, _DUOTONE_MID, _DUOTONE_WHITE

    low_mask = (t < 0.5)[..., None]
    w_low = np.clip(t * 2.0, 0.0, 1.0)[..., None]
    w_high = np.clip((t - 0.5) * 2.0, 0.0, 1.0)[..., None]

    rgb_low = c0 * (1.0 - w_low) + c1 * w_low
    rgb_high = c1 * (1.0 - w_high) + c2 * w_high
    mapped_rgb = np.where(low_mask, rgb_low, rgb_high)

    out_arr = np.empty_like(arr, dtype=np.uint8)
    out_arr[..., :3] = np.clip(mapped_rgb, 0.0, 255.0).astype(np.uint8)
    out_arr[..., 3] = np.clip(alpha, 0.0, 255.0).astype(np.uint8)
    out_img = Image.fromarray(out_arr, mode='RGBA')

    if not for_cover:
        # 仅对 RGB 通道做极轻柔的漫画线稿锐化，保留原始透明边抗锯齿
        r_ch, g_ch, b_ch, a_ch = out_img.split()
        sharp_rgb = Image.merge('RGB', (r_ch, g_ch, b_ch)).filter(
            ImageFilter.UnsharpMask(radius=0.9, percent=95, threshold=3)
        )
        sr, sg, sb = sharp_rgb.split()
        out_img = Image.merge('RGBA', (sr, sg, sb, a_ch))

    return out_img


def _load_chara_sprite(filename: str) -> Optional[Image.Image]:
    """线程安全地加载并缓存舞萌蓝图双色调 RGBA 立绘。"""
    with _CACHE_LOCK:
        if filename in _SPRITE_CACHE:
            cached = _SPRITE_CACHE[filename]
            return cached.copy() if cached is not None else None

    path = _ASSETS_DIR / filename
    loaded: Optional[Image.Image] = None
    if path.is_file():
        try:
            with Image.open(path) as im:
                loaded = _apply_blueprint_duotone(im.convert('RGBA'), for_cover=False)
        except Exception:
            loaded = None

    with _CACHE_LOCK:
        _SPRITE_CACHE[filename] = loaded
    return loaded.copy() if loaded is not None else None


# ---------------------------------------------------------------- 无素材兜底几何徽记

_FALLBACK_DISTRACTORS: Tuple[Tuple[str, str, str, Tuple[int, int, int]], ...] = (
    ('fb_girl_1', '伙伴A', 'girl', (232, 134, 178)),
    ('fb_girl_2', '伙伴B', 'girl', (114, 176, 232)),
    ('fb_girl_3', '伙伴C', 'girl', (146, 206, 138)),
    ('fb_girl_4', '伙伴D', 'girl', (238, 172, 92)),
    ('fb_girl_5', '伙伴E', 'girl', (178, 140, 224)),
    ('fb_girl_6', '伙伴F', 'girl', (104, 198, 202)),
    ('fb_bear_1', '变装熊A', 'bear', (120, 156, 212)),
    ('fb_bear_2', '变装熊B', 'bear', (224, 148, 92)),
    ('fb_bear_3', '变装熊C', 'bear', (112, 188, 146)),
    ('fb_bear_4', '变装熊D', 'bear', (214, 118, 148)),
    ('fb_bear_5', '变装熊E', 'bear', (168, 136, 214)),
    ('fb_bear_6', '变装熊F', 'bear', (218, 192, 86)),
    ('fb_bear_7', '变装熊G', 'bear', (92, 182, 204)),
    ('fb_bear_8', '变装熊H', 'bear', (188, 146, 118)),
    ('fb_bear_9', '变装熊I', 'bear', (148, 174, 108)),
    ('fb_bear_10', '变装熊J', 'bear', (206, 132, 188)),
    ('fb_bear_11', '变装熊K', 'bear', (126, 142, 198)),
)


def _draw_fallback_emblem(char_key: str, group: str, size: int = 180) -> Image.Image:
    """在极端无素材 CI 环境下，根据 char_key 确定性绘制不重样的几何徽记，保证永不崩溃。"""
    if char_key in CHAR_META:
        base_rgb = CHAR_META[char_key][2]
    else:
        fb_map = {k: col for k, _, _, col in _FALLBACK_DISTRACTORS}
        base_rgb = fb_map.get(char_key, (124, 162, 218))

    seed_val = sum((i + 1) * ord(ch) for i, ch in enumerate(char_key))
    shape_idx = seed_val % 6

    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = cy = size / 2.0
    r = size * 0.36

    if group == 'bear':
        # 熊耳圆环剪影 + 内部不同几何记号
        ear_r = r * 0.34
        d.ellipse([cx - r * 0.78 - ear_r, cy - r * 0.72 - ear_r, cx - r * 0.78 + ear_r, cy - r * 0.72 + ear_r],
                  fill=base_rgb + (245,), outline=(255, 255, 255, 255), width=4)
        d.ellipse([cx + r * 0.78 - ear_r, cy - r * 0.72 - ear_r, cx + r * 0.78 + ear_r, cy - r * 0.72 + ear_r],
                  fill=base_rgb + (245,), outline=(255, 255, 255, 255), width=4)
        d.ellipse([cx - r, cy - r, cx + r, cy + r],
                  fill=(255, 255, 255, 248), outline=base_rgb + (255,), width=max(8, size // 16))
        inner_r = r * 0.42
        if shape_idx % 3 == 0:
            d.polygon([(cx, cy - inner_r), (cx + inner_r, cy), (cx, cy + inner_r), (cx - inner_r, cy)],
                      fill=base_rgb + (235,))
        elif shape_idx % 3 == 1:
            d.ellipse([cx - inner_r * 0.85, cy - inner_r * 0.85, cx + inner_r * 0.85, cy + inner_r * 0.85],
                      fill=base_rgb + (235,))
        else:
            d.rounded_rectangle([cx - inner_r, cy - inner_r * 0.65, cx + inner_r, cy + inner_r * 0.65],
                                radius=10, fill=base_rgb + (235,))
    else:
        # 多边形 / 星形徽记
        if shape_idx == 0:
            pts = [(cx + (r if i % 2 == 0 else r * 0.48) * math.cos(math.radians(-90 + i * 36)),
                    cy + (r if i % 2 == 0 else r * 0.48) * math.sin(math.radians(-90 + i * 36)))
                   for i in range(10)]
            d.polygon(pts, fill=base_rgb + (245,), outline=(255, 255, 255, 255))
        elif shape_idx == 1:
            pts = [(cx + r * math.cos(math.radians(-90 + i * 60)),
                    cy + r * math.sin(math.radians(-90 + i * 60))) for i in range(6)]
            d.polygon(pts, fill=base_rgb + (245,), outline=(255, 255, 255, 255))
        elif shape_idx == 2:
            pts = [(cx, cy - r), (cx + r * 0.88, cy), (cx, cy + r), (cx - r * 0.88, cy)]
            d.polygon(pts, fill=base_rgb + (245,), outline=(255, 255, 255, 255))
        elif shape_idx == 3:
            pts = [(cx + r * math.cos(math.radians(-90 + i * 120)),
                    cy + r * math.sin(math.radians(-90 + i * 120))) for i in range(3)]
            d.polygon(pts, fill=base_rgb + (245,), outline=(255, 255, 255, 255))
        elif shape_idx == 4:
            pts = [(cx + (r if i % 2 == 0 else r * 0.54) * math.cos(math.radians(-90 + i * 45)),
                    cy + (r if i % 2 == 0 else r * 0.54) * math.sin(math.radians(-90 + i * 45)))
                   for i in range(8)]
            d.polygon(pts, fill=base_rgb + (245,), outline=(255, 255, 255, 255))
        else:
            d.ellipse([cx - r, cy - r, cx + r, cy + r],
                      fill=base_rgb + (245,), outline=(255, 255, 255, 255), width=6)
        ir = r * 0.34
        d.ellipse([cx - ir, cy - ir, cx + ir, cy + ir], fill=(255, 255, 255, 235))

    return im


# ---------------------------------------------------------------- 抽样与题目规划

def _pick_variant_file(
    variants: Sequence[Dict[str, object]],
    *,
    prefer_classic: bool,
    rng: random.Random,
) -> Optional[str]:
    if not variants:
        return None
    if prefer_classic:
        classics = [v for v in variants if bool(v.get('classic'))]
        if classics:
            return str(rng.choice(classics)['file'])
    return str(rng.choice(variants)['file'])


def _plan_cells(
    level: str,
    target_key: str,
    answer_index: int,
    total: int,
    rng: random.Random,
) -> Tuple[str, List[_CellEntry]]:
    """规划全盘 total 个格子的角色分布，严格保证「同画风/头身比一致 + 同类强迷惑 + 全图零重复角色」。"""
    manifest = _load_manifest()

    # 按 char_key 聚合可用立绘，同时按 (char_key, style) 聚合实现画风池严格隔离
    by_char: Dict[str, List[Dict[str, object]]] = {}
    by_char_style: Dict[Tuple[str, str], List[Dict[str, object]]] = {}
    char_info: Dict[str, Tuple[str, str]] = {}
    for item in manifest:
        ck = str(item.get('char_key') or '').strip()
        if not ck:
            continue
        grp = str(item.get('group') or 'girl')
        st = str(item.get('style') or ('bear_ring' if grp == 'bear' else 'anime'))
        by_char.setdefault(ck, []).append(item)
        by_char_style.setdefault((ck, st), []).append(item)
        if ck not in char_info:
            char_info[ck] = (str(item.get('name_zh') or ck), grp)

    target_name, target_group, _ = CHAR_META[target_key]
    prefer_classic = (level == 'easy')

    # 1) 先确定目标立绘及其画风 style
    #    - easy：优先经典款（让玩家 0.5 秒认出）；
    #    - medium/hard/devil：derakkuma 优先使用带姿态/道具的版本装扮（100103/200101/300104/350701），
    #      避免素白基础款 chara-101 被 AI 用“唯一无装饰物”排除法命中；其余角色全版本随机。
    target_variants = by_char.get(target_key, [])
    target_item: Optional[Dict[str, object]] = None
    if target_variants:
        if prefer_classic:
            classics = [v for v in target_variants if bool(v.get('classic'))]
            target_item = rng.choice(classics) if classics else rng.choice(target_variants)
        elif target_key == 'derakkuma':
            decorated = [v for v in target_variants if not bool(v.get('classic'))]
            target_item = rng.choice(decorated) if decorated else rng.choice(target_variants)
        else:
            target_item = rng.choice(target_variants)

    target_file = str(target_item['file']) if target_item is not None else None
    target_style = (
        str(target_item.get('style') or ('bear_ring' if target_group == 'bear' else 'anime'))
        if target_item is not None
        else ('bear_ring' if target_group == 'bear' else 'anime')
    )

    # 2) 构建分层干扰候选池：
    #    第一优先级：与目标完全相同的画风池 style（chibi / anime / bear_ring / bear_hat）
    #    第二优先级：同 group 的其他画风（仅 bear_hat 青柠熊在抽完柠檬熊后用 bear_ring 补足）
    #    第三优先级：其他 group（仅在素材缺失的极端情况下兜底）
    same_style_keys: List[str] = []
    same_group_other_style_keys: List[str] = []
    other_group_keys: List[str] = []

    if by_char:
        for ck, (_, grp) in char_info.items():
            if ck == target_key:
                continue
            if (ck, target_style) in by_char_style:
                same_style_keys.append(ck)
            elif grp == target_group:
                same_group_other_style_keys.append(ck)
            else:
                other_group_keys.append(ck)
    else:
        # 无本地素材时的兜底角色池
        for ck, (nm, grp, _) in CHAR_META.items():
            if ck == target_key:
                continue
            char_info[ck] = (nm, grp)
            (same_style_keys if grp == target_group else other_group_keys).append(ck)
        for ck, nm, grp, _ in _FALLBACK_DISTRACTORS:
            char_info[ck] = (nm, grp)
            (same_style_keys if grp == target_group else other_group_keys).append(ck)

    rng.shuffle(same_style_keys)
    rng.shuffle(same_group_other_style_keys)
    rng.shuffle(other_group_keys)

    need_distractors = total - 1
    chosen_distractors: List[str] = same_style_keys[:need_distractors]
    if len(chosen_distractors) < need_distractors:
        shortfall = need_distractors - len(chosen_distractors)
        chosen_distractors.extend(same_group_other_style_keys[:shortfall])
    if len(chosen_distractors) < need_distractors:
        shortfall = need_distractors - len(chosen_distractors)
        chosen_distractors.extend(other_group_keys[:shortfall])
    # 极端防崩溃补位（理论上不会触发）
    while len(chosen_distractors) < need_distractors:
        idx = len(chosen_distractors) + 1
        fb_k = f'fb_extra_{idx}'
        char_info[fb_k] = (f'伙伴{idx}', target_group)
        chosen_distractors.append(fb_k)

    rng.shuffle(chosen_distractors)

    # 每格分配不同蓝图浅底微调索引
    palette_order = list(range(len(_BLUEPRINT_LIGHT_PALETTES)))
    rng.shuffle(palette_order)

    # hard：均衡混用 5 格深蓝图曲绘圆底 + 4 格清透冰蓝圆底（杜绝孤品亮/暗格），devil：全深蓝图曲绘圆底
    if level == 'hard':
        cover_count = (total + 1) // 2
        cover_flags = [True] * cover_count + [False] * (total - cover_count)
        rng.shuffle(cover_flags)
    elif level == 'devil':
        cover_flags = [True] * total
    else:
        cover_flags = [False] * total

    # 目标和干扰项使用相同的姿态分布，避免固定素材逐像素重复。
    dist_iter = iter(chosen_distractors)
    entries: List[_CellEntry] = []

    for idx in range(total):
        is_target = (idx == answer_index)
        if is_target:
            ck, nm, grp, sprite_file = target_key, target_name, target_group, target_file
        else:
            ck = next(dist_iter)
            nm, grp = char_info[ck]
            # 干扰格严格优先从与目标一致的 style 立绘中抽取，杜绝画风/头身比混搭
            styled_variants = by_char_style.get((ck, target_style)) or by_char.get(ck, ())
            sprite_file = _pick_variant_file(
                styled_variants,
                prefer_classic=prefer_classic,
                rng=rng,
            )

        use_cover = cover_flags[idx]
        if level == 'medium':
            angle = rng.uniform(-5.0, 5.0)
            scale = rng.uniform(0.96, 1.00)
        elif level == 'hard':
            sign = -1.0 if rng.random() < 0.5 else 1.0
            angle = sign * rng.uniform(3.0, 8.0)
            scale = rng.uniform(0.94, 1.00)
        elif level == 'devil':
            sign = -1.0 if rng.random() < 0.5 else 1.0
            angle = sign * rng.uniform(4.0, 12.0)
            scale = rng.uniform(0.88, 1.00)
        else:
            angle = 0.0
            scale = 1.0

        entries.append(
            _CellEntry(
                char_key=ck,
                name_zh=nm,
                group=grp,
                sprite_file=sprite_file,
                is_target=is_target,
                palette_idx=palette_order[idx % len(palette_order)],
                use_cover=use_cover,
                angle_deg=angle,
                scale_factor=scale,
            )
        )

    return target_name, entries


# ---------------------------------------------------------------- 2× 圆形舞台渲染

def _get_vignette_mask(d2: int) -> Image.Image:
    """缓存 2× 圆形柔和暗角，压暗曲绘边缘令中心角色立绘更加醒目。"""
    with _CACHE_LOCK:
        cached = _VIGNETTE_CACHE.get(d2)
        if cached is not None:
            return cached
    yy, xx = np.ogrid[:d2, :d2]
    c = (d2 - 1) / 2.0
    dist = np.sqrt(((xx - c) / (d2 * 0.5)) ** 2 + ((yy - c) / (d2 * 0.5)) ** 2)
    alpha = np.clip((dist - 0.30) / 0.72, 0.0, 1.0) ** 1.55 * 140.0
    rgba = np.zeros((d2, d2, 4), dtype=np.uint8)
    rgba[..., 0] = 10
    rgba[..., 1] = 16
    rgba[..., 2] = 30
    rgba[..., 3] = alpha.astype(np.uint8)
    img = Image.fromarray(rgba, mode='RGBA')
    with _CACHE_LOCK:
        _VIGNETTE_CACHE[d2] = img
    return img


def _make_blueprint_light_disc_bg(
    d2: int,
    palette_idx: int,
    cover_path: Optional[Path] = None,
) -> Image.Image:
    """绘制清透冰蓝白双色调舞萌蓝图圆形底托，叠加柔和淡雅的蓝图曲绘暗纹与 8 按键圆环。"""
    top_rgb, bot_rgb, ring_rgb = _BLUEPRINT_LIGHT_PALETTES[palette_idx % len(_BLUEPRINT_LIGHT_PALETTES)]
    top = np.array(top_rgb, dtype=np.float32)
    bot = np.array(bot_rgb, dtype=np.float32)
    t = np.linspace(0.0, 1.0, d2, dtype=np.float32)[:, None, None]
    grad = np.clip(top * (1.0 - t) + bot * t, 0, 255)

    # 若有本地曲绘，叠一层极柔和的浅冰蓝蓝图曲绘纹理微底，提升每格精致度与单色背景丰富度
    if cover_path is not None:
        try:
            with Image.open(cover_path) as im:
                rgb = im.convert('RGB')
            w, h = rgb.size
            side = min(w, h)
            left = (w - side) // 2
            top_y = (h - side) // 2
            sq = rgb.crop((left, top_y, left + side, top_y + side)).resize((d2, d2), Image.Resampling.LANCZOS)
            sq = sq.filter(ImageFilter.GaussianBlur(radius=max(3.0, d2 * 0.011)))
            arr = np.asarray(sq, dtype=np.float32)
            lum = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]) / 255.0
            # 映射到浅雾蓝 -> 纯冰白，仅以 24% 轻柔融合，绝不干扰前景藏青角色线稿
            tex_dark = np.array([152.0, 184.0, 222.0], dtype=np.float32)
            tex_light = np.array([248.0, 251.0, 255.0], dtype=np.float32)
            tex_rgb = tex_dark * (1.0 - lum[..., None]) + tex_light * lum[..., None]
            grad = grad * 0.76 + tex_rgb * 0.24
        except Exception:
            pass

    # 柔和中心雪白聚光提亮，让深藏青双色调立绘在中心区极其通透醒目、0.5 秒一眼认出
    yy, xx = np.ogrid[:d2, :d2]
    c = (d2 - 1) / 2.0
    r_norm = np.sqrt(((xx - c) / (d2 * 0.5)) ** 2 + ((yy - c) / (d2 * 0.5)) ** 2)
    glow = np.clip(1.0 - r_norm / 0.80, 0.0, 1.0) ** 1.75 * 0.48
    blended = np.clip(grad * (1.0 - glow[..., None]) + 252.0 * glow[..., None], 0, 255).astype(np.uint8)

    base = Image.fromarray(blended, mode='RGB').convert('RGBA')
    draw = ImageDraw.Draw(base)
    margin = 10
    inner_m = int(round(d2 * 0.085))
    # 细微蓝图内圆与淡淡同心虚环，营造清透设计蓝图质感
    draw.ellipse([inner_m, inner_m, d2 - inner_m, d2 - inner_m], outline=(146, 180, 218, 175), width=3)
    mid_m = int(round(d2 * 0.14))
    draw.ellipse([mid_m, mid_m, d2 - mid_m, d2 - mid_m], outline=(255, 255, 255, 175), width=2)
    dot_r = (d2 / 2.0 - inner_m)
    cx = cy = d2 / 2.0
    for k in range(8):
        ang = math.radians(-67.5 + 45.0 * k)
        dx = cx + dot_r * math.cos(ang)
        dy = cy + dot_r * math.sin(ang)
        dr = max(3, int(round(d2 * 0.011)))
        draw.ellipse([dx - dr, dy - dr, dx + dr, dy + dr], fill=(248, 251, 255, 235), outline=ring_rgb + (210,), width=2)

    mask = Image.new('L', (d2, d2), 0)
    ImageDraw.Draw(mask).ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], fill=255)
    out = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out


def _make_cover_disc_bg(d2: int, cover_path: Optional[Path], palette_idx: int, rng: random.Random) -> Image.Image:
    """绘制蓝图双色调压暗虚化的本地舞萌曲绘圆形底托（无曲绘时回退深蓝图星空圆盘）。"""
    margin = 10
    bg: Optional[Image.Image] = None

    if cover_path is not None:
        try:
            with Image.open(cover_path) as im:
                rgb = im.convert('RGB')
            w, h = rgb.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            sq = rgb.crop((left, top, left + side, top + side)).resize((d2, d2), Image.Resampling.LANCZOS)
            sq = sq.filter(ImageFilter.GaussianBlur(radius=max(2.4, d2 * 0.0085)))
            bg = _apply_blueprint_duotone(sq, for_cover=True)
        except Exception:
            bg = None

    if bg is None:
        # 深藏青蓝图暗夜星空底（无曲绘时的兜底）
        dark_top = np.array([28, 48, 82], dtype=np.float32)
        dark_bot = np.array([15, 26, 48], dtype=np.float32)
        t = np.linspace(0.0, 1.0, d2, dtype=np.float32)[:, None, None]
        grad = np.clip(dark_top * (1.0 - t) + dark_bot * t, 0, 255).astype(np.uint8)
        arr = np.broadcast_to(grad, (d2, d2, 3)).copy()
        bg = Image.fromarray(arr, mode='RGB').convert('RGBA')
        sd = ImageDraw.Draw(bg)
        for _ in range(18):
            sx = rng.randint(20, d2 - 20)
            sy = rng.randint(20, d2 - 20)
            sr = rng.randint(2, 4)
            sd.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(210, 232, 255, rng.randint(65, 130)))

    # 叠柔和径向暗角 + 淡淡天蓝中心柔光，令深藏青线稿与高光都清晰醒目
    bg.alpha_composite(_get_vignette_mask(d2))
    soft_center = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    scd = ImageDraw.Draw(soft_center)
    cr = int(round(d2 * 0.35))
    cx = cy = d2 // 2
    scd.ellipse([cx - cr, cy - cr, cx + cr, cy + cr], fill=(238, 246, 255, 76))
    soft_center = soft_center.filter(ImageFilter.GaussianBlur(radius=max(12.0, d2 * 0.065)))
    bg.alpha_composite(soft_center)

    # 内圈细腻蓝图白光环
    inner_m = int(round(d2 * 0.08))
    ImageDraw.Draw(bg).ellipse([inner_m, inner_m, d2 - inner_m, d2 - inner_m], outline=(228, 240, 255, 128), width=3)

    mask = Image.new('L', (d2, d2), 0)
    ImageDraw.Draw(mask).ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], fill=255)
    out = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    out.paste(bg, (0, 0), mask)
    return out


def _render_single_disc(
    disc_d: int,
    entry: _CellEntry,
    cover_path: Optional[Path],
    rng: random.Random,
) -> Image.Image:
    """2× 超采样渲染单个蓝图双色调角色圆形舞台，再 LANCZOS 降采样到 disc_d。"""
    d2 = disc_d * 2
    margin = 10

    if entry.use_cover:
        canvas = _make_cover_disc_bg(d2, cover_path, entry.palette_idx, rng)
    else:
        canvas = _make_blueprint_light_disc_bg(d2, entry.palette_idx, cover_path)

    # 加载蓝图双色调角色立绘或兜底几何徽记
    sprite: Optional[Image.Image] = None
    if entry.sprite_file:
        sprite = _load_chara_sprite(entry.sprite_file)
    if sprite is None:
        sprite = _apply_blueprint_duotone(
            _draw_fallback_emblem(entry.char_key, entry.group, size=180),
            for_cover=False,
        )

    # 先按旋转后的安全内接区域缩放角色立绘，保证绝不裁边、绝不破框
    usable_d = (d2 - margin * 2) * (0.80 if entry.group == 'girl' else 0.76) * entry.scale_factor
    if abs(entry.angle_deg) > 0.1:
        usable_d *= 0.94

    sw, sh = sprite.size
    diag = math.hypot(sw, sh)
    fit_by_box = usable_d / max(1.0, float(max(sw, sh)))
    fit_by_diag = ((d2 - margin * 2) * 0.90 * entry.scale_factor) / max(1.0, diag)
    scale = min(fit_by_box, fit_by_diag)
    nw = max(16, int(round(sw * scale)))
    nh = max(16, int(round(sh * scale)))
    resized = sprite.resize((nw, nh), Image.Resampling.LANCZOS)

    if abs(entry.angle_deg) > 0.1:
        resized = resized.rotate(entry.angle_deg, resample=Image.Resampling.BICUBIC, expand=True)

    px = (d2 - resized.width) // 2
    py = (d2 - resized.height) // 2

    # 贴纸外光晕与柔影：深蓝图曲绘底叠清晰雪白贴纸描边光晕，浅冰蓝底叠淡藏青投影
    alpha_ch = resized.getchannel('A')
    if entry.use_cover:
        halo_a = alpha_ch.filter(ImageFilter.MaxFilter(size=7))
        halo = Image.new('RGBA', resized.size, (248, 251, 255, 255))
        halo.putalpha(halo_a.point(lambda v: int(v * 0.68)))
        halo = halo.filter(ImageFilter.GaussianBlur(radius=3.8))
        canvas.alpha_composite(halo, (px, py))

        sh_img = Image.new('RGBA', resized.size, (12, 22, 42, 255))
        sh_img.putalpha(alpha_ch.point(lambda v: int(v * 0.34)))
        sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=3.5))
        canvas.alpha_composite(sh_img, (px + 2, py + 5))
    else:
        sh_img = Image.new('RGBA', resized.size, (34, 58, 96, 255))
        sh_img.putalpha(alpha_ch.point(lambda v: int(v * 0.22)))
        sh_img = sh_img.filter(ImageFilter.GaussianBlur(radius=3.2))
        canvas.alpha_composite(sh_img, (px + 2, py + 4))

    canvas.alpha_composite(resized, (px, py))

    # 圆形安全裁剪 + 锐利白框与蓝图细描边
    final_mask = Image.new('L', (d2, d2), 0)
    ImageDraw.Draw(final_mask).ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], fill=255)
    clipped = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    clipped.paste(canvas, (0, 0), final_mask)

    cd = ImageDraw.Draw(clipped)
    cd.ellipse([margin, margin, d2 - margin, d2 - margin], outline=(248, 251, 255, 250), width=8)
    _, _, ring_rgb = _BLUEPRINT_LIGHT_PALETTES[entry.palette_idx % len(_BLUEPRINT_LIGHT_PALETTES)]
    outer_ring = (146, 178, 214, 232) if entry.use_cover else (ring_rgb + (220,))
    cd.ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], outline=outer_ring, width=3)

    return clipped.resize((disc_d, disc_d), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- 整图卡片排版（与 note 统一质感）

def _draw_gradient_background(width: int, height: int) -> Image.Image:
    """绘制柔和明亮的舞萌淡蓝白渐变背景。"""
    top = np.array([242, 247, 255], dtype=np.float32)
    bot = np.array([232, 239, 250], dtype=np.float32)
    t = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    grad = np.clip(top * (1.0 - t) + bot * t, 0, 255).astype(np.uint8)
    arr = np.broadcast_to(grad, (height, width, 3)).copy()
    return Image.fromarray(arr, mode='RGB')


def _make_antialiased_shadow_disc(diameter: int) -> Image.Image:
    with _CACHE_LOCK:
        cached = _SHADOW_DISC_CACHE.get(diameter)
        if cached is not None:
            return cached
    pad = 6
    d2 = (diameter + pad * 2) * 2
    img = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([pad * 2, pad * 2, d2 - pad * 2, d2 - pad * 2], fill=(142, 162, 196, 112))
    img = img.filter(ImageFilter.GaussianBlur(radius=4.0))
    out = img.resize((diameter + pad * 2, diameter + pad * 2), Image.Resampling.LANCZOS)
    with _CACHE_LOCK:
        _SHADOW_DISC_CACHE[diameter] = out
    return out


def _draw_number_badge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    radius: int,
    label: str,
    font: ImageFont.ImageFont,
) -> None:
    """在格子左上角绘制固定正立的高对比度藏青编号徽章。"""
    draw.ellipse([cx - radius - 2, cy - radius - 2, cx + radius + 2, cy + radius + 2], fill=(255, 255, 255))
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(24, 38, 66))
    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2.0 - bbox[0]
    ty = cy - th / 2.0 - bbox[1]
    draw.text((tx, ty), label, fill=(255, 255, 255), font=font)


def _draw_header_emblem(canvas: Image.Image, cx: int, cy: int, radius: int, accent_rgb: Tuple[int, int, int]) -> None:
    """在标题栏右侧绘制简约舞萌星环装饰徽章（纯几何无角色，杜绝剧透与干扰）。"""
    d2 = radius * 4 + 8
    em = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    d = ImageDraw.Draw(em)
    c = d2 / 2.0
    r = radius * 1.85
    # 柔和色底圆 + 白环 + 8 个小按键圆点 + 中央星芒
    tint = (
        int(accent_rgb[0] * 0.14 + 255 * 0.86),
        int(accent_rgb[1] * 0.14 + 255 * 0.86),
        int(accent_rgb[2] * 0.14 + 255 * 0.86),
        255,
    )
    d.ellipse([c - r, c - r, c + r, c + r], fill=tint, outline=accent_rgb + (185,), width=4)
    r_in = r * 0.74
    d.ellipse([c - r_in, c - r_in, c + r_in, c + r_in], outline=(255, 255, 255, 225), width=3)
    for k in range(8):
        ang = math.radians(-67.5 + 45.0 * k)
        px = c + r_in * math.cos(ang)
        py = c + r_in * math.sin(ang)
        d.ellipse([px - 3, py - 3, px + 3, py + 3], fill=accent_rgb + (210,))
    # 中央四角星芒
    star_pts = []
    for i in range(8):
        ang = math.radians(-90.0 + i * 45.0)
        sr = r * (0.44 if i % 2 == 0 else 0.17)
        star_pts.append((c + sr * math.cos(ang), c + sr * math.sin(ang)))
    d.polygon(star_pts, fill=accent_rgb + (235,), outline=(255, 255, 255, 240))
    small = em.resize((d2 // 2, d2 // 2), Image.Resampling.LANCZOS)
    canvas.alpha_composite(small, (cx - small.width // 2, cy - small.height // 2))


def _render_grid_image(
    level: str,
    target_name: str,
    entries: Sequence[_CellEntry],
    cover_paths: Sequence[Optional[Path]],
    rng: random.Random,
) -> bytes:
    cols, rows, cell_size, gap, accent_rgb = _LEVEL_SPECS[level]
    total = cols * rows
    pad_x = 22
    pad_bottom = 20
    header_h = 94

    grid_w = cols * cell_size + (cols - 1) * gap
    grid_h = rows * cell_size + (rows - 1) * gap
    width = grid_w + pad_x * 2
    height = header_h + grid_h + pad_bottom

    canvas = _draw_gradient_background(width, height).convert('RGBA')
    draw = ImageDraw.Draw(canvas)

    # 顶部标题卡片条
    header_top = 12
    header_bot = header_h - 10
    header_box = [pad_x, header_top, width - pad_x, header_bot]
    draw.rounded_rectangle(header_box, radius=14, fill=(255, 255, 255, 248), outline=(212, 224, 242, 255), width=2)

    # 右侧简约星环徽章（安全边距，绝不遮挡文字）
    emblem_r = 22 if width >= 620 else 19
    emblem_cx = (width - pad_x) - 16 - emblem_r
    emblem_cy = (header_top + header_bot) // 2
    _draw_header_emblem(canvas, emblem_cx, emblem_cy, emblem_r, accent_rgb)
    right_reserve = emblem_r * 2 + 28

    # 难度胶囊标签
    tag_text = DIFFICULTY_LABELS[level]
    tag_font = _load_font('cn', 16)
    tb = draw.textbbox((0, 0), tag_text, font=tag_font)
    tag_w = (tb[2] - tb[0]) + 22
    tag_h = 26
    tag_x0 = pad_x + 14
    tag_y0 = 23
    draw.rounded_rectangle([tag_x0, tag_y0, tag_x0 + tag_w, tag_y0 + tag_h], radius=13, fill=accent_rgb)
    draw.text(
        (tag_x0 + (tag_w - (tb[2] - tb[0])) / 2.0 - tb[0], tag_y0 + (tag_h - (tb[3] - tb[1])) / 2.0 - tb[1]),
        tag_text,
        fill=(255, 255, 255),
        font=tag_font,
    )

    # 主标题（纯正舞萌零剧透，自动适配宽度防裁切）
    title_segments = (('找出', False), (f'【{target_name}】', True), ('所在的那一格', False))
    full_title = ''.join(seg for seg, _ in title_segments)

    title_x = tag_x0 + tag_w + 10
    avail_title_w = (width - pad_x - right_reserve) - title_x
    title_size = 21
    title_font = _load_font('cn', title_size)
    while title_size > 12 and draw.textbbox((0, 0), full_title, font=title_font)[2] > avail_title_w:
        title_size -= 1
        title_font = _load_font('cn', title_size)

    ttb = draw.textbbox((0, 0), full_title, font=title_font)
    title_y = tag_y0 + (tag_h - (ttb[3] - ttb[1])) / 2.0 - ttb[1]

    cur_x = float(title_x)
    for seg_text, is_hl in title_segments:
        seg_color = accent_rgb if is_hl else (26, 36, 62)
        draw.text((cur_x, title_y), seg_text, fill=seg_color, font=title_font)
        seg_box = draw.textbbox((0, 0), seg_text, font=title_font)
        cur_x += (seg_box[2] - seg_box[0])

    # 副标题
    subtitle = f'观察各格舞萌旅行伙伴，回复对应格子编号（1~{total}）'
    sub_size = 13
    sub_font = _load_font('cn', sub_size)
    avail_sub_w = (width - pad_x - right_reserve) - (pad_x + 14)
    while sub_size > 10 and draw.textbbox((0, 0), subtitle, font=sub_font)[2] > avail_sub_w:
        sub_size -= 1
        sub_font = _load_font('cn', sub_size)
    stb = draw.textbbox((0, 0), subtitle, font=sub_font)
    sub_y = 58 - stb[1]
    draw.text((pad_x + 14, sub_y), subtitle, fill=(92, 106, 134), font=sub_font)

    # 单元格渲染
    disc_d = int(round(cell_size * 0.88))
    disc_pad = (cell_size - disc_d) // 2
    shadow_disc = _make_antialiased_shadow_disc(disc_d)
    badge_r = 16 if cell_size >= 212 else 15
    badge_font = _load_font('num', 19 if cell_size >= 212 else 17)

    for idx in range(total):
        r, c = divmod(idx, cols)
        x0 = pad_x + c * (cell_size + gap)
        y0 = header_h + r * (cell_size + gap)
        x1 = x0 + cell_size
        y1 = y0 + cell_size

        # 卡片柔和阴影 + 圆角白底卡片
        draw.rounded_rectangle([x0 + 2, y0 + 4, x1 + 2, y1 + 4], radius=16, fill=(182, 198, 224, 95))
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(255, 255, 255, 255), outline=(214, 225, 242, 255), width=2)

        # 圆盘底影
        sx0 = x0 + disc_pad - 6
        sy0 = y0 + disc_pad - 6
        canvas.alpha_composite(shadow_disc, (sx0 + 2, sy0 + 4))

        # 2× 超采样角色舞台圆盘
        disc = _render_single_disc(disc_d, entries[idx], cover_paths[idx], rng)
        canvas.alpha_composite(disc, (x0 + disc_pad, y0 + disc_pad))

        # 左上角固定正立编号徽章
        _draw_number_badge(draw, x0 + badge_r + 8, y0 + badge_r + 8, badge_r, str(idx + 1), badge_font)

    out = io.BytesIO()
    canvas.convert('RGB').save(out, format='PNG', optimize=True)
    return out.getvalue()


# ---------------------------------------------------------------- 公开入口

def _pick_default_char_key(level: str, rng: random.Random) -> str:
    """默认随机抽题权重：90% 均匀抽取舞萌看板娘（easy 6 位 / 其余 8 位），10% 抽取迪拉熊。"""
    if rng.random() < _DEFAULT_GIRL_WEIGHT:
        girl_pool = EASY_GIRL_KEYS if level == 'easy' else ALL_GIRL_KEYS
        return rng.choice(girl_pool)
    return 'derakkuma'


def generate_sync(
    difficulty: str = 'easy',
    *,
    rng: Optional[random.Random] = None,
    char_key: Optional[str] = None,
) -> CharaChallenge:
    """同步生成一道舞萌「主流角色辨识」人机验证题。"""
    level = normalize_difficulty(difficulty)
    r = rng if rng is not None else random.Random()

    chosen_key = normalize_char_key(char_key)
    if chosen_key is None:
        chosen_key = _pick_default_char_key(level, r)

    cols, rows, _, _, _ = _LEVEL_SPECS[level]
    total = cols * rows
    answer_index = r.randrange(total)

    # 全难度每格抽取互不相同的本地曲绘（easy/medium 作清透蓝图纹理微底，hard/devil 作深蓝图曲绘底）
    all_covers = _list_cover_files()
    if len(all_covers) >= total:
        selected_covers: List[Optional[Path]] = list(r.sample(all_covers, total))
    elif all_covers:
        selected_covers = [r.choice(all_covers) for _ in range(total)]
    else:
        selected_covers = [None] * total

    target_name, entries = _plan_cells(level, chosen_key, answer_index, total, r)
    png_bytes = _render_grid_image(level, target_name, entries, selected_covers, r)

    question = f'请找出图中【{target_name}】所在的那一格，直接回复编号（1~{total}）'
    answer = str(answer_index + 1)
    answer_hint = f'回复 1~{total} 中的一个数字'

    return CharaChallenge(
        question=question,
        answer=answer,
        image=png_bytes,
        difficulty=level,
        kind='chara',
        mime_type='image/png',
        answer_hint=answer_hint,
        char_key=chosen_key,
        char_name=target_name,
    )


async def generate(difficulty: str = 'easy', *, char_key: Optional[str] = None) -> CharaChallenge:
    """异步生成一道舞萌「主流角色辨识」人机验证题（在工作线程渲染，不阻塞事件循环）。"""
    return await asyncio.to_thread(generate_sync, difficulty, char_key=char_key)
