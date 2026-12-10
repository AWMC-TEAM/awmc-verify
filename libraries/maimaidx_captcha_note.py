"""舞萌 DX 官方视觉风格「音符辨识」（Note Recognition）图形人机验证。

核心机制：
- 在网格中展示 4 / 6 / 9 / 12 个舞萌 DX 圆形屏幕画面（2× 超采样抗锯齿渲染），
  每格随机抽取不同的本地舞萌曲绘并压暗加径向暗角，杜绝 AI 跨格差分/聚类作弊。
- 严格遵循「唯一目标格 + 零歧义干扰格」规则：
  - 目标格包含且清晰无遮挡地呈现题目要求的官方舞萌音符特征；
  - 所有干扰格严禁出现任何可能与目标混淆的音符，高难度下主动构造同色/同类迷惑组合
    （如「绝赞滑条」题的干扰格同时放蓝色普通滑条 + 橙红绝赞 Tap），玩家 1 秒看穿而 AI 极易误判。
- 四档难度：
  - easy  ：2×2（4 格），基础题型（wifi / slide / hold / touch_hold / break）
  - medium：3×2（6 格），新增 ex / double_star / touch
  - hard  ：3×3（9 格），高杀伤力复合题型（break_slide / break_hold / break_wifi + 进阶题）
  - devil ：4×3（12 格），更高音符密度（4~6 个/格）+ 同色/同类强迷惑干扰组合
- 全部素材均来自本地 ``libraries/assets/captcha_notes/`` 与本地曲绘目录，零网络依赖；
  在无曲绘或无贴图的 CI 环境下自动降级为星空圆盘底与内置矢量音符，保证永不崩溃。
"""
import asyncio
import base64
import io
import math
import random
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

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

# 全部支持的 17 种题型（核心单盘交叉滑条追踪 + 11 种单特征 + 3 种高阶双特征交集 + 2 种舞萌硬核谱面配置）
ALL_TOPICS: Tuple[str, ...] = (
    'slide_trace',
    'wifi',
    'slide',
    'hold',
    'touch_hold',
    'break',
    'ex',
    'double_star',
    'touch',
    'break_slide',
    'break_hold',
    'break_wifi',
    'ex_and_break',
    'wifi_and_break',
    'touchhold_and_ex',
    'triple_each',
    'tail_collision',
)

# 各难度 9 格读谱模式可选题型池（未显式指定 topic 时：65% 出 slide_trace，35% 从下表抽取）
_DIFFICULTY_TOPICS: Dict[str, Tuple[str, ...]] = {
    'easy': ('wifi', 'slide', 'hold', 'touch_hold', 'break'),
    'medium': ('wifi', 'slide', 'hold', 'touch_hold', 'break', 'ex', 'double_star', 'touch'),
    'hard': (
        'tail_collision', 'triple_each',
        'ex_and_break', 'wifi_and_break', 'touchhold_and_ex',
        'break_slide', 'break_wifi',
    ),
    'devil': (
        'tail_collision', 'triple_each',
        'ex_and_break', 'wifi_and_break', 'touchhold_and_ex',
        'break_slide', 'break_wifi',
    ),
}

# 默认出题时单大圆盘「舞萌交叉滑条追踪」所占权重
_SLIDE_TRACE_WEIGHT: float = 0.65

# slide_trace 难度配置：(滑条总数, 目标滑条最少交叉次数, 曲线复杂度档位)
_SLIDE_TRACE_SPECS: Dict[str, Tuple[int, int, int]] = {
    'easy': (4, 2, 1),
    'medium': (5, 3, 2),
    'hard': (6, 5, 3),
    'devil': (7, 7, 4),
}

# slide_trace 目标星星类型 -> (简短名, 主标题高亮片段, question 星星名称)
_TRACE_STAR_META: Dict[str, Tuple[str, Tuple[Tuple[str, bool], ...], str]] = {
    'ex_star': (
        '保护套星星',
        (('顺着', False), ('【保护套星星】', True), ('的滑条，最终滑到几号键？', False)),
        '保护套星星',
    ),
    'double_star': (
        '双星',
        (('顺着', False), ('【双星】', True), ('的滑条，最终滑到几号键？', False)),
        '双星',
    ),
    'break_star': (
        '绝赞星',
        (('顺着', False), ('【绝赞星】', True), ('的滑条，最终滑到几号键？', False)),
        '绝赞星',
    ),
}

# 题型元信息：topic -> (简短名, 标题片段列表[(text, is_highlight), ...], 纯文本题干核心)
# 严禁在主标题、副标题与 question 文本中出现任何颜色词或形状描述词，零 AI 剧透
_TOPIC_META: Dict[str, Tuple[str, Tuple[Tuple[str, bool], ...], str]] = {
    'wifi': ('WiFi', (('找出唯一包含', False), ('【WiFi】', True), ('的那一格', False)), '包含【WiFi】'),
    'slide': ('Slide', (('找出唯一包含', False), ('【Slide】', True), ('的那一格', False)), '包含【Slide】'),
    'hold': ('Hold', (('找出唯一包含', False), ('【Hold】', True), ('的那一格', False)), '包含【Hold】'),
    'touch_hold': ('Touch Hold', (('找出唯一包含', False), ('【Touch Hold】', True), ('的那一格', False)), '包含【Touch Hold】'),
    'break': ('Break', (('找出唯一包含', False), ('【Break（绝赞）】', True), ('的那一格', False)), '包含【Break（绝赞）】'),
    'ex': ('EX 音符', (('找出唯一包含', False), ('【EX 音符（保护套）】', True), ('的那一格', False)), '包含【EX 音符（保护套）】'),
    'double_star': ('双星', (('找出唯一包含', False), ('【双星（Double Star）】', True), ('的那一格', False)), '包含【双星（Double Star）】'),
    'touch': ('普通 Touch', (('找出唯一包含', False), ('【普通 Touch】', True), ('的那一格', False)), '包含【普通 Touch】'),
    'break_slide': ('绝赞 Slide', (('找出唯一包含', False), ('【绝赞 Slide】', True), ('的那一格', False)), '包含【绝赞 Slide】'),
    'break_hold': ('绝赞 Hold', (('找出唯一包含', False), ('【绝赞 Hold】', True), ('的那一格', False)), '包含【绝赞 Hold】'),
    'break_wifi': ('绝赞 WiFi', (('找出唯一包含', False), ('【绝赞 WiFi】', True), ('的那一格', False)), '包含【绝赞 WiFi】'),
    'ex_and_break': (
        '保护套+绝赞',
        (('找出唯一同时包含', False), ('【保护套】', True), ('和', False), ('【绝赞】', True), ('的那一格', False)),
        '同时包含【保护套】和【绝赞】',
    ),
    'wifi_and_break': (
        'WiFi+绝赞',
        (('找出唯一同时包含', False), ('【WiFi】', True), ('和', False), ('【绝赞】', True), ('的那一格', False)),
        '同时包含【WiFi】和【绝赞】',
    ),
    'touchhold_and_ex': (
        'Touch Hold+保护套',
        (('找出唯一同时包含', False), ('【Touch Hold】', True), ('和', False), ('【保护套】', True), ('的那一格', False)),
        '同时包含【Touch Hold】和【保护套】',
    ),
    'triple_each': (
        '无理配置',
        (('找出唯一出现', False), ('【无理配置】', True), ('的那一格', False)),
        '出现【无理配置】',
    ),
    'tail_collision': (
        '撞尾',
        (('找出唯一出现', False), ('【撞尾】', True), ('的那一格', False)),
        '出现【撞尾】',
    ),
    'slide_trace': (
        '滑条追踪',
        (('顺着', False), ('【目标星星】', True), ('的滑条，最终滑到几号键？', False)),
        '顺着目标星星的滑条',
    ),
}

# 难度排版配置：(cols, rows, cell_size, gap, accent_rgb, min_notes, max_notes)
_LEVEL_SPECS: Dict[str, Tuple[int, int, int, int, Tuple[int, int, int], int, int]] = {
    'easy': (2, 2, 248, 16, (34, 168, 108), 2, 3),
    'medium': (3, 2, 228, 14, (36, 132, 226), 3, 4),
    'hard': (3, 3, 212, 14, (232, 126, 28), 3, 5),
    'devil': (4, 3, 196, 12, (196, 52, 122), 4, 6),
}

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_ASSETS_DIR = Path(__file__).resolve().parent / 'assets' / 'captcha_notes'
_DECOR_SPRITES_DIR = Path(__file__).resolve().parent / 'assets' / 'captcha_sprites'
_DECOR_EXCLUDE_PREFIXES = ('stamp_', 'badge_', 'hand_', 'note_', 'star_')
_IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.webp'})

# 8 个舞萌标准按键在屏幕坐标系（+x 向右，+y 向下）的角度（单位：度）
# 键 1 为右上 (-67.5°)，顺时针依次 1..8
_BUTTON_ANGLES_DEG: Tuple[float, ...] = tuple(-67.5 + 45.0 * k for k in range(8))

_CACHE_LOCK = threading.Lock()
_SPRITE_CACHE: Dict[str, Optional[Image.Image]] = {}
_DECOR_FILES_CACHE: Optional[List[Path]] = None
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.ImageFont] = {}
_COVER_FILES_CACHE: Dict[Path, List[Path]] = {}
_VIGNETTE_CACHE: Dict[int, Image.Image] = {}
_RING_OVERLAY_CACHE: Dict[int, Image.Image] = {}


@dataclass(frozen=True)
class NoteChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'note'
    mime_type: str = 'image/png'
    answer_hint: str = ''
    topic: str = ''

    def image_segment_uri(self) -> str:
        return 'base64://' + base64.b64encode(self.image).decode('ascii')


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


def normalize_topic(value: Optional[str]) -> Optional[str]:
    """规整题型别名，非法或空值返回 None。"""
    if not value:
        return None
    text = str(value).strip().lower().replace('-', '_').replace(' ', '_')
    aliases = {
        'fan': 'wifi', 'fan_slide': 'wifi', '扇形': 'wifi', '扇形滑条': 'wifi',
        'star_slide': 'slide', '星星滑条': 'slide', '滑条': 'slide',
        '长条': 'hold',
        'touchhold': 'touch_hold', '触摸长条': 'touch_hold', '四色触摸': 'touch_hold',
        '绝赞': 'break', 'break_tap': 'break',
        '保护套': 'ex', '白光': 'ex', 'ex_note': 'ex',
        'doublestar': 'double_star', '双层星': 'double_star', '套娃星': 'double_star', '双星': 'double_star',
        '触摸': 'touch',
        'breakslide': 'break_slide', '绝赞滑条': 'break_slide',
        'breakhold': 'break_hold', '绝赞长条': 'break_hold',
        'breakwifi': 'break_wifi', '绝赞wifi': 'break_wifi', '绝赞扇形': 'break_wifi',
        'ex_break': 'ex_and_break', 'break_and_ex': 'ex_and_break', '保护套绝赞': 'ex_and_break',
        'wifi_break': 'wifi_and_break', 'break_and_wifi': 'wifi_and_break', 'wifi绝赞': 'wifi_and_break',
        'touchhold_ex': 'touchhold_and_ex', 'ex_and_touchhold': 'touchhold_and_ex', 'touch_hold_and_ex': 'touchhold_and_ex',
        '无理三押': 'triple_each', '无理配置': 'triple_each', '无理': 'triple_each', '三押': 'triple_each', 'triple': 'triple_each', '3each': 'triple_each',
        '撞尾': 'tail_collision', 'tail': 'tail_collision', 'slide_collision': 'tail_collision',
        '滑条追踪': 'slide_trace', '交叉滑条': 'slide_trace', 'trace': 'slide_trace', 'slidetrace': 'slide_trace',
    }
    text = aliases.get(text, text)
    return text if text in ALL_TOPICS else None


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


def _load_sprite(filename: str) -> Optional[Image.Image]:
    """线程安全地从本地官方贴图目录读取并缓存 RGBA 贴图。"""
    with _CACHE_LOCK:
        if filename in _SPRITE_CACHE:
            cached = _SPRITE_CACHE[filename]
            return cached.copy() if cached is not None else None

    path = _ASSETS_DIR / filename
    loaded: Optional[Image.Image] = None
    if path.is_file():
        try:
            with Image.open(path) as im:
                loaded = im.convert('RGBA')
        except Exception:
            loaded = None
    with _CACHE_LOCK:
        _SPRITE_CACHE[filename] = loaded
    return loaded.copy() if loaded is not None else None


def _pick_header_mascot(rng: random.Random, max_w: int, max_h: int) -> Optional[Image.Image]:
    """从 captcha_sprites 目录挑一枚无文字的可爱舞萌角色/吉祥物贴图用于标题栏右侧点缀。"""
    global _DECOR_FILES_CACHE
    with _CACHE_LOCK:
        files = _DECOR_FILES_CACHE
    if files is None:
        if _DECOR_SPRITES_DIR.is_dir():
            files = sorted(
                p for p in _DECOR_SPRITES_DIR.iterdir()
                if p.is_file()
                and not p.name.startswith('.')
                and p.suffix.lower() in _IMAGE_EXTS
                and not p.name.lower().startswith(_DECOR_EXCLUDE_PREFIXES)
            )
        else:
            files = []
        with _CACHE_LOCK:
            _DECOR_FILES_CACHE = files

    if not files:
        return None

    for _ in range(4):
        path = rng.choice(files)
        try:
            with Image.open(path) as im:
                rgba = im.convert('RGBA')
            bbox = rgba.getbbox()
            if bbox:
                rgba = rgba.crop(bbox)
            if rgba.width <= 0 or rgba.height <= 0:
                continue
            scale = min(max_w / float(rgba.width), max_h / float(rgba.height))
            nw = max(8, int(round(rgba.width * scale)))
            nh = max(8, int(round(rgba.height * scale)))
            return rgba.resize((nw, nh), Image.Resampling.LANCZOS)
        except Exception:
            continue
    return None


# ---------------------------------------------------------------- 兜底矢量音符（无贴图目录时）

def _fallback_tap(color: Tuple[int, int, int], size: int = 124) -> Image.Image:
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pad = int(size * 0.08)
    d.ellipse([pad, pad, size - pad, size - pad], outline=(255, 255, 255, 255), width=max(4, size // 14))
    p2 = int(size * 0.14)
    d.ellipse([p2, p2, size - p2, size - p2], outline=color + (255,), width=max(8, size // 7))
    return im


def _fallback_hold(color: Tuple[int, int, int], w: int = 98, h: int = 160) -> Image.Image:
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = [
        (w * 0.5, h * 0.06),
        (w * 0.88, h * 0.22),
        (w * 0.88, h * 0.78),
        (w * 0.5, h * 0.94),
        (w * 0.12, h * 0.78),
        (w * 0.12, h * 0.22),
    ]
    d.polygon(pts, fill=color + (235,), outline=(255, 255, 255, 255))
    inner = [
        (w * 0.5, h * 0.20),
        (w * 0.70, h * 0.30),
        (w * 0.70, h * 0.70),
        (w * 0.5, h * 0.80),
        (w * 0.30, h * 0.70),
        (w * 0.30, h * 0.30),
    ]
    d.polygon(inner, fill=(18, 22, 34, 210))
    return im


def _fallback_star(color: Tuple[int, int, int], double: bool = False, size: int = 124) -> Image.Image:
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    cx = cy = size / 2.0

    def _star_pts(r_out: float, r_in: float, rot_deg: float) -> List[Tuple[float, float]]:
        pts = []
        for i in range(10):
            ang = math.radians(rot_deg + i * 36.0)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        return pts

    if double:
        d.polygon(_star_pts(size * 0.44, size * 0.24, -54.0), fill=color + (235,), outline=(255, 255, 255, 255))
    d.polygon(_star_pts(size * 0.44, size * 0.21, -90.0), fill=color + (255,), outline=(255, 255, 255, 255))
    d.polygon(_star_pts(size * 0.24, size * 0.11, -90.0), fill=(18, 24, 38, 220))
    return im


def _fallback_slide_arrow(color: Tuple[int, int, int], w: int = 70, h: int = 94) -> Image.Image:
    """箭头朝左 `<`，与官方 Slide_00.png 一致。"""
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pts = [
        (w * 0.82, h * 0.08),
        (w * 0.44, h * 0.08),
        (w * 0.14, h * 0.50),
        (w * 0.44, h * 0.92),
        (w * 0.82, h * 0.92),
        (w * 0.52, h * 0.50),
    ]
    d.polygon(pts, fill=color + (255,), outline=(18, 24, 38, 240))
    return im


def _fallback_touch_petal(color: Tuple[int, int, int], solid: bool = False, w: int = 112, h: int = 82) -> Image.Image:
    """花瓣尖端朝上，与官方 UI_NOTES_Touch_01.png 一致。"""
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    outer = [(w * 0.50, h * 0.12), (w * 0.92, h * 0.88), (w * 0.08, h * 0.88)]
    d.polygon(outer, fill=color + (245,), outline=(255, 255, 255, 255))
    if not solid:
        inner = [(w * 0.50, h * 0.38), (w * 0.72, h * 0.76), (w * 0.28, h * 0.76)]
        d.polygon(inner, fill=(0, 0, 0, 0))
    return im


def _fallback_touch_point(color: Tuple[int, int, int], size: int = 32) -> Image.Image:
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse([4, 4, size - 4, size - 4], fill=color + (255,), outline=(255, 255, 255, 255), width=2)
    return im


def _get_note_sprite(name: str, fallback_fn) -> Image.Image:
    sp = _load_sprite(name)
    return sp if sp is not None else fallback_fn()


# ---------------------------------------------------------------- 音符合成与 2× 渲染引擎

def _scale_to_width(im: Image.Image, target_w: int) -> Image.Image:
    w, h = im.size
    scale = max(1.0, float(target_w)) / max(1.0, float(w))
    nw = max(4, int(round(w * scale)))
    nh = max(4, int(round(h * scale)))
    return im.resize((nw, nh), Image.Resampling.LANCZOS)


def _scale_to_max(im: Image.Image, target_max: int) -> Image.Image:
    w, h = im.size
    scale = max(1.0, float(target_max)) / max(1.0, float(max(w, h)))
    nw = max(4, int(round(w * scale)))
    nh = max(4, int(round(h * scale)))
    return im.resize((nw, nh), Image.Resampling.LANCZOS)


def _add_note_shadow(sprite: Image.Image) -> Image.Image:
    """给普通音符加一层克制自然的实机微投影，与收敛后的 EX 保护套视觉层次保持一致。"""
    w, h = sprite.size
    pad = max(4, int(max(w, h) * 0.08))
    canvas = Image.new('RGBA', (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    sh = Image.new('RGBA', (w, h), (8, 12, 24, 255))
    sh.putalpha(sprite.getchannel('A').point(lambda v: int(v * 0.42)))
    sh_layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    sh_layer.alpha_composite(sh, (pad + 1, pad + 2))
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=max(1.5, max(w, h) * 0.025)))
    canvas.alpha_composite(sh_layer)
    canvas.alpha_composite(sprite, (pad, pad))
    return canvas


def _compose_ex_sprite(base: Image.Image, ex_mask_name: str) -> Image.Image:
    """将主音符与官方 *_Ex_00.png 白光保护套合成：收敛为贴近实机的 1.12× 柔和白边，避免过曝探照灯效应。"""
    ex_mask = _load_sprite(ex_mask_name)
    bw, bh = base.size
    pad = max(10, int(max(bw, bh) * 0.18))
    cw = bw + pad * 2
    ch = bh + pad * 2
    canvas = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))

    if ex_mask is not None:
        # 贴近实机比例：1.12× 柔和白光保护套，舞萌玩家一眼可辨但不致全图过曝
        ew = max(4, int(round(bw * 1.12)))
        eh = max(4, int(round(bh * 1.12)))
        ex_big = ex_mask.resize((ew, eh), Image.Resampling.LANCZOS)
        gx = (cw - ew) // 2
        gy = (ch - eh) // 2

        # 单层柔和白光外晕（适中透明度）
        glow_layer = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
        alpha = ex_big.getchannel('A')
        soft_a = alpha.point(lambda v: min(255, int(v * 0.85)))
        soft_white = Image.new('RGBA', (ew, eh), (242, 249, 255, 255))
        soft_white.putalpha(soft_a)
        glow_layer.alpha_composite(soft_white, (gx, gy))
        soft_halo = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(2.8, max(bw, bh) * 0.045)))
        canvas.alpha_composite(soft_halo)

        # 单层清晰实机白色保护套外环
        rim_a = alpha.point(lambda v: min(255, int(v * 0.96)))
        rim_white = Image.new('RGBA', (ew, eh), (248, 252, 255, 255))
        rim_white.putalpha(rim_a)
        canvas.alpha_composite(rim_white, (gx, gy))

        # 主音符保持自然 0.96× 比例居中放入保护套内
        inner_w = max(4, int(round(bw * 0.96)))
        inner_h = max(4, int(round(bh * 0.96)))
        inner = base.resize((inner_w, inner_h), Image.Resampling.LANCZOS)
        canvas.alpha_composite(inner, ((cw - inner_w) // 2, (ch - inner_h) // 2))

        # 顶层极淡高光过渡
        sheen_w = max(4, int(round(bw * 1.04)))
        sheen_h = max(4, int(round(bh * 1.04)))
        sheen = ex_mask.resize((sheen_w, sheen_h), Image.Resampling.LANCZOS)
        sa = sheen.getchannel('A').point(lambda v: int(v * 0.24))
        sheen.putalpha(sa)
        canvas.alpha_composite(sheen, ((cw - sheen_w) // 2, (ch - sheen_h) // 2))
    else:
        base_a = base.getchannel('A')
        halo_a = base_a.filter(ImageFilter.MaxFilter(size=max(5, (bw // 14) | 1)))
        glow = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
        white = Image.new('RGBA', (bw, bh), (246, 252, 255, 255))
        white.putalpha(halo_a.point(lambda v: int(v * 0.85)))
        glow.alpha_composite(white, (pad, pad))
        blur = glow.filter(ImageFilter.GaussianBlur(radius=max(3.0, bw * 0.045)))
        canvas.alpha_composite(blur)
        canvas.alpha_composite(glow)
        canvas.alpha_composite(base, (pad, pad))

    return canvas


def _paste_centered(canvas: Image.Image, sprite: Image.Image, cx: float, cy: float) -> None:
    px = int(round(cx - sprite.width / 2.0))
    py = int(round(cy - sprite.height / 2.0))
    canvas.alpha_composite(sprite, (px, py))


def _rotate_sprite(sprite: Image.Image, pil_ccw_deg: float) -> Image.Image:
    if abs(pil_ccw_deg % 360.0) < 0.01:
        return sprite
    return sprite.rotate(pil_ccw_deg, resample=Image.Resampling.BICUBIC, expand=True)


def _button_pos(cx: float, cy: float, radius: float, btn_idx: int) -> Tuple[float, float]:
    ang = math.radians(_BUTTON_ANGLES_DEG[btn_idx % 8])
    return cx + radius * math.cos(ang), cy + radius * math.sin(ang)


def _build_touch_sprite(kind: str, target_span: int) -> Image.Image:
    """合成完整的 4 瓣 Touch 或 4 色 Touch Hold（2× 高清，花瓣尖端全部指向中心点）。

    - 普通 Touch（cyan / each）：花瓣位于 0°/90°/180°/270°（上下左右），空心单色花瓣指向中心点，外轮廓呈正方框。
    - Touch Hold（hold）：四色实心花瓣（红/黄/绿/蓝）位于 ±45°/±135°（右上红/右下黄/左下绿/左上蓝）指向中心白点，
      外轮廓呈经典舞萌四色菱形，并带柔和白光衬底，与普通 Touch 形态色彩双重区分！
    """
    canvas_size = max(32, int(round(target_span * 1.25)))
    canvas = Image.new('RGBA', (canvas_size, canvas_size), (0, 0, 0, 0))
    cx = cy = canvas_size / 2.0

    petal_w = max(14, int(round(target_span * 0.56)))
    dot_size = max(8, int(round(target_span * 0.22)))

    if kind == 'hold':
        # 舞萌官方四色顺序（右上红 04，右下黄 03，左下绿 02，左上蓝 01）
        specs = [
            (-45.0, 'UI_NOTES_Touch_Hold_04.png', (236, 76, 48)),
            (45.0, 'UI_NOTES_Touch_Hold_03.png', (246, 214, 42)),
            (135.0, 'UI_NOTES_Touch_Hold_02.png', (48, 198, 102)),
            (-135.0, 'UI_NOTES_Touch_Hold_01.png', (38, 166, 246)),
        ]
        # 柔和深底 + 轻微白光衬托四色菱形
        glow = Image.new('RGBA', (canvas_size, canvas_size), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        hr = target_span * 0.52
        diamond = [(cx, cy - hr), (cx + hr, cy), (cx, cy + hr), (cx - hr, cy)]
        gd.polygon(diamond, fill=(255, 255, 255, 42), outline=(255, 255, 255, 130))
        glow = glow.filter(ImageFilter.GaussianBlur(radius=max(2.0, target_span * 0.035)))
        canvas.alpha_composite(glow)

        dist = target_span * 0.285
        for y_deg, fname, rgb in specs:
            petal = _get_note_sprite(fname, lambda c=rgb: _fallback_touch_petal(c, solid=True))
            petal = _scale_to_width(petal, petal_w)
            # 花瓣素材尖端朝上 (0,-1)；旋转 phi = 90 - y_deg 后尖端严格指向中心 (-cos y, -sin y)
            rot = _rotate_sprite(petal, 90.0 - y_deg)
            rad = math.radians(y_deg)
            px = cx + dist * math.cos(rad)
            py = cy + dist * math.sin(rad)
            _paste_centered(canvas, rot, px, py)

        dot = _get_note_sprite('UI_NOTES_Touch_Hold_Point.png', lambda: _fallback_touch_point((245, 248, 255)))
        dot = _scale_to_max(dot, dot_size)
        _paste_centered(canvas, dot, cx, cy)
    else:
        is_each = (kind == 'each')
        fname = 'UI_NOTES_Touch_Each_01.png' if is_each else 'UI_NOTES_Touch_01.png'
        dot_name = 'UI_NOTES_Touch_Each_Point.png' if is_each else 'UI_NOTES_Touch_Point.png'
        rgb = (246, 224, 48) if is_each else (36, 210, 248)
        base_petal = _get_note_sprite(fname, lambda: _fallback_touch_petal(rgb, solid=False))
        base_petal = _scale_to_width(base_petal, petal_w)
        dist = target_span * 0.295
        for y_deg in (-90.0, 0.0, 90.0, 180.0):
            rot = _rotate_sprite(base_petal, 90.0 - y_deg)
            rad = math.radians(y_deg)
            px = cx + dist * math.cos(rad)
            py = cy + dist * math.sin(rad)
            _paste_centered(canvas, rot, px, py)

        dot = _get_note_sprite(dot_name, lambda: _fallback_touch_point(rgb))
        dot = _scale_to_max(dot, dot_size)
        _paste_centered(canvas, dot, cx, cy)

    return canvas


def _draw_slide_track(
    canvas: Image.Image,
    cx: float,
    cy: float,
    ring_r: float,
    start_btn: int,
    end_btn: int,
    *,
    variant: str = 'normal',  # 'normal' | 'each' | 'break'
    curved: bool = False,
) -> None:
    """绘制从 start_btn 到 end_btn 的官方箭头滑条轨道（严格校准箭头朝向前进方向，绝不倒指）。"""
    sx, sy = _button_pos(cx, cy, ring_r, start_btn)
    ex, ey = _button_pos(cx, cy, ring_r, end_btn)

    sprite_map = {
        'normal': ('Slide_00.png', (24, 218, 255)),
        'each': ('Slide_Each_00.png', (252, 224, 38)),
        'break': ('BreakSlide_00.png', (255, 92, 24)),
    }
    fname, fallback_rgb = sprite_map.get(variant, sprite_map['normal'])
    raw_arrow = _get_note_sprite(fname, lambda: _fallback_slide_arrow(fallback_rgb))
    # 箭头大小约与判定环匹配，清晰醒目
    arrow_h = max(18, int(round(ring_r * 0.30)))
    arrow_w = max(14, int(round(arrow_h * raw_arrow.width / max(1, raw_arrow.height))))
    arrow = raw_arrow.resize((arrow_w, arrow_h), Image.Resampling.LANCZOS)

    # 给箭头准备一层微暗投影，提高在曲绘上的锐利对比度
    shadow = Image.new('RGBA', arrow.size, (8, 12, 24, 255))
    shadow.putalpha(arrow.getchannel('A').point(lambda v: int(v * 0.55)))

    # 决定沿直线还是轻微内弧采样点
    diff_cw = (end_btn - start_btn) % 8
    use_arc = curved and diff_cw in (2, 3, 5, 6)

    if use_arc:
        a0 = math.radians(_BUTTON_ANGLES_DEG[start_btn % 8])
        # 走较短一侧弧线
        if diff_cw <= 3:
            delta = math.radians(45.0 * diff_cw)
        else:
            delta = -math.radians(45.0 * (8 - diff_cw))
        arc_r = ring_r * 0.86

        def _point(t: float) -> Tuple[float, float]:
            ang = a0 + delta * t
            # 首尾平滑衔接回 ring_r，中段沿内弧 arc_r
            blend = math.sin(math.pi * t)
            r_cur = ring_r * (1.0 - 0.14 * blend)
            return cx + r_cur * math.cos(ang), cy + r_cur * math.sin(ang)

        count = 5 if min(diff_cw, 8 - diff_cw) == 2 else 6
    else:
        def _point(t: float) -> Tuple[float, float]:
            return sx + (ex - sx) * t, sy + (ey - sy) * t

        chord_len = math.hypot(ex - sx, ey - sy)
        count = 5 if chord_len < ring_r * 1.65 else 6

    # 从终点向起点绘制，使前导箭头视觉层次更自然
    for idx in range(count - 1, -1, -1):
        t = 0.21 + 0.69 * (idx / max(1, count - 1))
        px, py = _point(t)
        nx, ny = _point(min(1.0, t + 0.02))
        dx, dy = nx - px, ny - py
        dir_deg = math.degrees(math.atan2(dy, dx))
        # Slide_00 原始朝左 (-1, 0)；PIL 逆时针旋转 phi = 180 - dir_deg 后严格指向 (cos dir, sin dir)
        pil_rot = 180.0 - dir_deg
        rot_sh = _rotate_sprite(shadow, pil_rot)
        rot_ar = _rotate_sprite(arrow, pil_rot)
        _paste_centered(canvas, rot_sh, px + 2.0, py + 3.0)
        _paste_centered(canvas, rot_ar, px, py)


def _draw_wifi_fan(
    canvas: Image.Image,
    cx: float,
    cy: float,
    ring_r: float,
    start_btn: int,
    *,
    is_break: bool = False,
) -> None:
    """2× 超采样绘制高还原度舞萌经典 WiFi 扇形滑条（由窄渐宽的 6 道亮色 V 形宽扇面条纹 + 微缝三股质感）。

    从按钮 start_btn 向对面三个连续按钮 (k+3, k+4, k+5) 扩散，配合官方 Star_00 / BreakStar_00 星星头。
    """
    sx, sy = _button_pos(cx, cy, ring_r * 0.96, start_btn)
    ex_mid, ey_mid = _button_pos(cx, cy, ring_r * 0.96, (start_btn + 4) % 8)
    ex_left, ey_left = _button_pos(cx, cy, ring_r * 0.94, (start_btn + 3) % 8)
    ex_right, ey_right = _button_pos(cx, cy, ring_r * 0.94, (start_btn + 5) % 8)

    dx = ex_mid - sx
    dy = ey_mid - sy
    length = math.hypot(dx, dy)
    if length < 1.0:
        return
    ux, uy = dx / length, dy / length  # 主轴单位向量（指向对面 k+4）
    px, py = -uy, ux  # 垂直主轴的横向单位向量

    # 扇形左右边界最大半宽（对应 k+3 与 k+5 相对于主轴的横向投影）
    half_span_end = max(
        abs((ex_left - sx) * px + (ey_left - sy) * py),
        abs((ex_right - sx) * px + (ey_right - sy) * py),
    ) * 0.92

    if is_break:
        cone_rgba = (255, 86, 20, 46)
        glow_rgba = (255, 92, 16, 130)
        outline_rgba = (36, 10, 4, 245)
        body_rgba = (255, 92, 22, 250)
        core_rgba = (255, 214, 78, 250)
    else:
        cone_rgba = (20, 216, 255, 44)
        glow_rgba = (24, 210, 255, 128)
        outline_rgba = (6, 28, 46, 245)
        body_rgba = (20, 218, 255, 250)
        core_rgba = (196, 252, 255, 248)

    layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)

    # 1) 极柔和的扇形光锥衬底，第一时间传达「三股扩散扇面」结构
    cone_pts = [
        (sx + ux * length * 0.14, sy + uy * length * 0.14),
        (ex_left * 0.92 + sx * 0.08, ey_left * 0.92 + sy * 0.08),
        (ex_mid * 0.96 + sx * 0.04, ey_mid * 0.96 + sy * 0.04),
        (ex_right * 0.92 + sx * 0.08, ey_right * 0.92 + sy * 0.08),
    ]
    ld.polygon(cone_pts, fill=cone_rgba)

    # 2) 6 道由窄渐宽的经典舞萌 WiFi V 形宽条纹（带外发光、黑描边、亮色主体、白芯高光）
    glow_layer = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)

    ribs = 6
    base_thick = max(8.0, ring_r * 0.085)

    def _chevron_poly(t_pos: float, half_w: float, thick: float, poke: float) -> List[Tuple[float, float]]:
        # 前沿中心尖端 -> 右翼前沿 -> 右翼后沿 -> 后沿中心凹口 -> 左翼后沿 -> 左翼前沿
        ax = sx + ux * (length * t_pos)
        ay = sy + uy * (length * t_pos)
        front_c = (ax + ux * (poke + thick * 0.55), ay + uy * (poke + thick * 0.55))
        back_c = (ax + ux * (poke - thick * 0.55), ay + uy * (poke - thick * 0.55))
        wing_back = -poke * 0.72
        rf = (ax + ux * (wing_back + thick * 0.50) + px * half_w, ay + uy * (wing_back + thick * 0.50) + py * half_w)
        rb = (ax + ux * (wing_back - thick * 0.50) + px * half_w, ay + uy * (wing_back - thick * 0.50) + py * half_w)
        lf = (ax + ux * (wing_back + thick * 0.50) - px * half_w, ay + uy * (wing_back + thick * 0.50) - py * half_w)
        lb = (ax + ux * (wing_back - thick * 0.50) - px * half_w, ay + uy * (wing_back - thick * 0.50) - py * half_w)
        return [front_c, rf, rb, back_c, lb, lf]

    for i in range(ribs):
        t = 0.20 + 0.67 * (i / (ribs - 1))
        half_w = ring_r * 0.14 + (half_span_end - ring_r * 0.14) * ((t - 0.14) / 0.78)
        thick = base_thick * (0.86 + 0.30 * (i / (ribs - 1)))
        poke = ring_r * (0.045 + 0.055 * (i / (ribs - 1)))

        # 外发光轮廓
        gd.polygon(_chevron_poly(t, half_w + 4.0, thick + 7.0, poke), fill=glow_rgba)
        # 锐利暗描边
        ld.polygon(_chevron_poly(t, half_w + 2.6, thick + 5.2, poke), fill=outline_rgba)
        # 饱和色主体
        ld.polygon(_chevron_poly(t, half_w, thick, poke), fill=body_rgba)
        # 内部亮芯高光带（让蓝色/橙红在暗曲绘上闪闪发亮）
        ld.polygon(_chevron_poly(t, max(4.0, half_w - 4.0), max(3.0, thick * 0.40), poke), fill=core_rgba)

    # 3) 两条细微三股分割线（呼应舞萌三股扇形 WiFi 的视觉纹理，不打断整体连贯感）
    for frac in (-0.33, 0.33):
        x_end = ex_mid + px * (half_span_end * frac * 1.05)
        y_end = ey_mid + py * (half_span_end * frac * 1.05)
        x_st = sx + ux * (length * 0.17) + px * (ring_r * 0.05 * frac)
        y_st = sy + uy * (length * 0.17) + py * (ring_r * 0.05 * frac)
        ld.line([(x_st, y_st), (x_end, y_end)], fill=(12, 18, 30, 125), width=max(2, int(round(ring_r * 0.018))))

    glow_blur = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(3.5, ring_r * 0.04)))
    canvas.alpha_composite(glow_blur)
    canvas.alpha_composite(layer)


# ---------------------------------------------------------------- 圆盘背景与舞萌判定环

def _get_vignette_mask(d2: int) -> Image.Image:
    """缓存 2× 圆形径向暗角遮罩，压暗边缘使外圈判定环与音符极其醒目。"""
    with _CACHE_LOCK:
        cached = _VIGNETTE_CACHE.get(d2)
        if cached is not None:
            return cached
    yy, xx = np.ogrid[:d2, :d2]
    c = (d2 - 1) / 2.0
    dist = np.sqrt(((xx - c) / (d2 * 0.5)) ** 2 + ((yy - c) / (d2 * 0.5)) ** 2)
    # 中心轻暗角，边缘渐深至 ~55% 黑色叠加，兼顾实机曲绘质感与音符可读性
    alpha = np.clip((dist - 0.34) / 0.70, 0.0, 1.0) ** 1.65 * 142.0
    rgba = np.zeros((d2, d2, 4), dtype=np.uint8)
    rgba[..., 0] = 8
    rgba[..., 1] = 12
    rgba[..., 2] = 24
    rgba[..., 3] = alpha.astype(np.uint8)
    img = Image.fromarray(rgba, mode='RGBA')
    with _CACHE_LOCK:
        _VIGNETTE_CACHE[d2] = img
    return img


def _get_ring_overlay(d2: int) -> Image.Image:
    """缓存 2× 超采样舞萌 DX 8 键判定圆环 + 8 个按键判定点 + 精致白边机身外环。"""
    with _CACHE_LOCK:
        cached = _RING_OVERLAY_CACHE.get(d2)
        if cached is not None:
            return cached

    img = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = d2 / 2.0
    margin = 6
    ring_r = (d2 / 2.0 - margin) * 0.80

    # 判定环柔和外光晕
    glow = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse(
        [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
        outline=(190, 224, 255, 130),
        width=max(6, int(round(d2 * 0.022))),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(2.5, d2 * 0.01)))
    img.alpha_composite(glow)

    # 判定环主线（柔和银白，细而锐利）
    ring_w = max(3, int(round(d2 * 0.010)))
    d.ellipse(
        [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r],
        outline=(235, 244, 255, 220),
        width=ring_w,
    )

    # 内圈极淡辅助环（舞萌 B 触摸区暗示）
    inner_r = ring_r * 0.48
    d.ellipse(
        [cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r],
        outline=(195, 216, 245, 42),
        width=max(2, ring_w // 2),
    )

    # 8 个标准按键判定点
    dot_r = max(4.5, d2 * 0.016)
    for k in range(8):
        bx, by = _button_pos(cx, cy, ring_r, k)
        d.ellipse(
            [bx - dot_r - 2, by - dot_r - 2, bx + dot_r + 2, by + dot_r + 2],
            fill=(18, 28, 48, 215),
        )
        d.ellipse(
            [bx - dot_r, by - dot_r, bx + dot_r, by + dot_r],
            fill=(248, 252, 255, 245),
        )

    # 屏幕外框白边 + 淡蓝机身外描边（呼应 maimaidx_captcha_mirror 唱片质感）
    d.ellipse([margin, margin, d2 - margin, d2 - margin], outline=(255, 255, 255, 248), width=8)
    d.ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], outline=(176, 198, 228, 225), width=3)

    with _CACHE_LOCK:
        _RING_OVERLAY_CACHE[d2] = img
    return img


def _make_starry_fallback_bg(d2: int, rng: random.Random) -> Image.Image:
    """无曲绘目录（如 CI 环境）时的深蓝紫星空径向圆盘兜底背景。"""
    yy, xx = np.ogrid[:d2, :d2]
    c = (d2 - 1) / 2.0
    dist = np.clip(np.sqrt(((xx - c) / (d2 * 0.5)) ** 2 + ((yy - c) / (d2 * 0.5)) ** 2), 0.0, 1.0)
    # 每格随机微调深蓝/深紫/深靛色调
    inner_rgb = np.array([rng.randint(24, 48), rng.randint(34, 62), rng.randint(74, 112)], dtype=np.float32)
    outer_rgb = np.array([rng.randint(10, 20), rng.randint(14, 26), rng.randint(34, 52)], dtype=np.float32)
    t = dist[..., None] ** 1.2
    rgb = np.clip(inner_rgb * (1.0 - t) + outer_rgb * t, 0, 255).astype(np.uint8)
    im = Image.fromarray(rgb, mode='RGB').convert('RGBA')
    d = ImageDraw.Draw(im)
    for _ in range(36):
        sx = rng.randint(int(d2 * 0.1), int(d2 * 0.9))
        sy = rng.randint(int(d2 * 0.1), int(d2 * 0.9))
        sr = rng.uniform(1.0, 2.6)
        alpha = rng.randint(60, 155)
        d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(210, 232, 255, alpha))
    return im


def _make_glass_glare_overlay(d2: int, rng: random.Random) -> Image.Image:
    """生成街机机台亚克力/玻璃面板的柔和斜向反光高光条，增强实机感并提高 CV 抠图成本。"""
    glare = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glare)
    # 两条柔和斜向反光带（约 -32° 斜角，每格位置微调）
    shift = rng.uniform(-0.14, 0.14) * d2
    band_specs = [
        (0.24 * d2 + shift, 0.09 * d2, rng.randint(18, 28)),
        (0.42 * d2 + shift, 0.038 * d2, rng.randint(12, 20)),
    ]
    for offset, half_w, alpha in band_specs:
        pts = [
            (-d2 * 0.2, offset + d2 * 0.45 - half_w),
            (d2 * 1.2, offset - d2 * 0.35 - half_w),
            (d2 * 1.2, offset - d2 * 0.35 + half_w),
            (-d2 * 0.2, offset + d2 * 0.45 + half_w),
        ]
        gd.polygon(pts, fill=(238, 246, 255, alpha))
    return glare.filter(ImageFilter.GaussianBlur(radius=max(6.0, d2 * 0.028)))


def _make_disc_background(
    d2: int,
    cover_path: Optional[Path],
    rng: random.Random,
    *,
    brightness_range: Tuple[float, float] = (0.44, 0.50),
    ring_ratio: float = 0.80,
) -> Image.Image:
    """生成 2× 超采样实机亮背景曲绘圆盘（高亮度实机曲绘 + 柔和径向暗角 + 斜向机台玻璃微反光 + 判定环）。"""
    bg: Optional[Image.Image] = None
    if cover_path is not None:
        try:
            with Image.open(cover_path) as raw:
                w, h = raw.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                sq = raw.crop((left, top, left + side, top + side)).convert('RGB')
                sq = sq.resize((d2, d2), Image.Resampling.LANCZOS)
                sq = ImageEnhance.Color(sq).enhance(rng.uniform(0.84, 0.96))
                sq = ImageEnhance.Brightness(sq).enhance(rng.uniform(brightness_range[0], brightness_range[1]))
                bg = sq.convert('RGBA')
        except Exception:
            bg = None

    if bg is None:
        bg = _make_starry_fallback_bg(d2, rng)

    bg.alpha_composite(_get_vignette_mask(d2))
    bg.alpha_composite(_make_glass_glare_overlay(d2, rng))

    # 裁成抗锯齿正圆
    margin = 6
    mask = Image.new('L', (d2, d2), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([margin, margin, d2 - margin, d2 - margin], fill=255)
    disc = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    disc.paste(bg, (0, 0), mask)
    if abs(ring_ratio - 0.80) < 1e-4:
        disc.alpha_composite(_get_ring_overlay(d2))
    return disc


# ---------------------------------------------------------------- 音符数据结构与防重叠排布器

@dataclass
class _NoteItem:
    category: str  # 'tap' | 'hold' | 'star' | 'slide' | 'wifi' | 'touch' | 'touch_hold'
    variant: str   # 'pink' | 'each' | 'break' | 'blue' | 'cyan' | 'hold'
    ex: bool = False
    double: bool = False
    btn: int = 0
    end_btn: int = 0
    curved: bool = False
    touch_slot: Optional[int] = None  # None 表示圆心 C，0..7 表示内圈 B 区对应方位
    approach_r: float = 0.94  # 相对判定环半径的实机飞行进度 (0.58~0.98)
    is_target: bool = False


def _point_to_segment_dist(
    px: float, py: float, ax: float, ay: float, bx: float, by: float,
) -> float:
    """点 (px, py) 到线段 AB 的欧氏距离。"""
    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq < 1e-9:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _unit_btn_pos(btn_idx: int) -> Tuple[float, float]:
    ang = math.radians(_BUTTON_ANGLES_DEG[btn_idx % 8])
    return math.cos(ang), math.sin(ang)


class _SlotPlanner:
    """管理单格内 8 个外环按钮槽位 + 内圈 Touch 槽位，严格几何防重叠。"""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.used_buttons: Set[int] = set()
        self.used_inner_sectors: Set[int] = set()
        self.center_busy: bool = False
        self.has_wifi: bool = False
        # 归一化坐标（单位圆 ring_r=1）中的已占用滑条折线段列表，供 Touch 距离避让
        self.track_segments: List[Tuple[float, float, float, float]] = []
        self.items: List[_NoteItem] = []

    def free_buttons(self) -> List[int]:
        return [b for b in range(8) if b not in self.used_buttons]

    def _arc_intermediate_buttons(self, start_btn: int, end_btn: int) -> List[int]:
        """返回沿较短圆弧从 start_btn 到 end_btn 途经的中间按钮索引。"""
        diff_cw = (end_btn - start_btn) % 8
        if diff_cw <= 4:
            return [(start_btn + k) % 8 for k in range(1, diff_cw)]
        return [(start_btn - k) % 8 for k in range(1, 8 - diff_cw)]

    def can_place_wifi(self, start_btn: int) -> bool:
        needed = {start_btn % 8, (start_btn + 3) % 8, (start_btn + 4) % 8, (start_btn + 5) % 8}
        if needed & self.used_buttons:
            return False
        if self.center_busy or self.has_wifi:
            return False
        return True

    def add_wifi(self, *, is_break: bool, is_target: bool = False) -> bool:
        candidates = list(range(8))
        self.rng.shuffle(candidates)
        for b in candidates:
            if not self.can_place_wifi(b):
                continue
            self.used_buttons.update({b, (b + 3) % 8, (b + 4) % 8, (b + 5) % 8})
            # WiFi 扇面占据整个屏幕内圈，禁止再叠加任何内圈 Touch，保持绝对清爽无遮挡
            self.used_inner_sectors.update(range(8))
            self.center_busy = True
            self.has_wifi = True
            self.items.append(_NoteItem(
                category='wifi',
                variant='break' if is_break else 'blue',
                btn=b,
                end_btn=(b + 4) % 8,
                is_target=is_target,
            ))
            return True
        return False

    def add_slide(
        self,
        *,
        variant: str = 'normal',
        double_head: bool = False,
        ex_head: bool = False,
        is_target: bool = False,
    ) -> bool:
        free = set(self.free_buttons())
        if len(free) < 2:
            return False
        pairs: List[Tuple[int, int, bool, List[int]]] = []
        for s in free:
            for step in (3, 4, 5, 2, 6):
                e = (s + step) % 8
                if e not in free:
                    continue
                crosses_center = step in (3, 4, 5)
                # 判断是否走弧线：步长 2/6 必走弧线，步长 3/5 可按概率走弧线
                curved = (step in (2, 6)) or (step in (3, 5) and self.rng.random() < 0.30)
                mid_btns = self._arc_intermediate_buttons(s, e) if curved else []
                # 弧线经过的中间按键也必须空闲，绝不允许普通 Tap/Hold 压在滑条箭头上！
                if curved and any(mb not in free for mb in mid_btns):
                    if step in (2, 6):
                        continue
                    # 步长 3/5 若弧线中间按键被占，则退回直线
                    curved = False
                    mid_btns = []
                if (not curved) and crosses_center and self.center_busy:
                    continue
                # 检查已有内圈 Touch 或 Hold 尾部是否与滑条轨迹冲突
                if self._slide_hits_existing_inner(s, e, curved):
                    continue
                pairs.append((s, e, curved, mid_btns))

        if not pairs:
            return False

        self.rng.shuffle(pairs)
        # 目标滑条优先选长距离跨度 (3/4/5) 直线或大弧，令箭头最多最醒目
        if is_target:
            pairs.sort(key=lambda item: (0 if ((item[1] - item[0]) % 8) in (3, 4, 5) else 1, 0 if not item[2] else 1))
        s, e, curved, mid_btns = pairs[0]
        step = (e - s) % 8
        self.used_buttons.add(s)
        self.used_buttons.add(e)
        self.used_inner_sectors.add(s)
        self.used_inner_sectors.add(e)
        for mb in mid_btns:
            self.used_buttons.add(mb)
            self.used_inner_sectors.add(mb)

        if not curved:
            ax, ay = _unit_btn_pos(s)
            bx, by = _unit_btn_pos(e)
            self.track_segments.append((ax, ay, bx, by))
            if step in (3, 4, 5):
                self.center_busy = True
        else:
            # 弧线分段记录用于几何避让
            pts = [_unit_btn_pos(s)]
            for mb in mid_btns:
                mx, my = _unit_btn_pos(mb)
                pts.append((mx * 0.86, my * 0.86))
            pts.append(_unit_btn_pos(e))
            for i in range(len(pts) - 1):
                self.track_segments.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]))

        self.items.append(_NoteItem(
            category='slide',
            variant=variant,
            ex=ex_head,
            double=double_head,
            btn=s,
            end_btn=e,
            curved=curved,
            is_target=is_target,
        ))
        return True

    def add_tail_collision_slide(
        self,
        *,
        slide_variant: str = 'normal',
        tail_tap_variant: str = 'pink',
        is_target: bool = True,
    ) -> bool:
        """放置一根清晰的 Slide 并在其终点按键 dst 外环 (0.96R) 刻意放置撞尾 Tap。"""
        if not self.add_slide(variant=slide_variant, is_target=is_target):
            return False
        slide_item = self.items[-1]
        dst = slide_item.end_btn
        self.items.append(_NoteItem(
            category='tap',
            variant=tail_tap_variant,
            ex=False,
            btn=dst,
            approach_r=0.96,
            is_target=is_target,
        ))
        return True

    def _has_center_touch(self) -> bool:
        return any(it.category in ('touch', 'touch_hold') and it.touch_slot is None for it in self.items)

    def _slide_hits_existing_inner(self, s: int, e: int, curved: bool) -> bool:
        inner_items = [it for it in self.items if it.category in ('touch', 'touch_hold', 'hold', 'tap', 'star')]
        if not inner_items:
            return False
        segs: List[Tuple[float, float, float, float]] = []
        if not curved:
            ax, ay = _unit_btn_pos(s)
            bx, by = _unit_btn_pos(e)
            segs.append((ax, ay, bx, by))
        else:
            mids = self._arc_intermediate_buttons(s, e)
            pts = [_unit_btn_pos(s)] + [(x * 0.86, y * 0.86) for x, y in (_unit_btn_pos(m) for m in mids)] + [_unit_btn_pos(e)]
            for i in range(len(pts) - 1):
                segs.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]))
        for it in inner_items:
            if it.category == 'hold':
                ux, uy = _unit_btn_pos(it.btn)
                hx, hy = ux * it.approach_r, uy * it.approach_r
                for ax, ay, bx, by in segs:
                    if _point_to_segment_dist(hx, hy, ax, ay, bx, by) < 0.36:
                        return True
            elif it.category in ('tap', 'star'):
                ux, uy = _unit_btn_pos(it.btn)
                px, py = ux * it.approach_r, uy * it.approach_r
                for ax, ay, bx, by in segs:
                    if _point_to_segment_dist(px, py, ax, ay, bx, by) < 0.34:
                        return True
            else:
                if it.touch_slot is None:
                    tx, ty = 0.0, 0.0
                else:
                    ux, uy = _unit_btn_pos(it.touch_slot)
                    tx, ty = ux * 0.44, uy * 0.44
                for ax, ay, bx, by in segs:
                    if _point_to_segment_dist(tx, ty, ax, ay, bx, by) < 0.48:
                        return True
        return False

    def _point_clear_for_ring_note(self, btn: int, r_frac: float, *, min_track: float, min_touch: float, min_center: float) -> bool:
        ux, uy = _unit_btn_pos(btn)
        px, py = ux * r_frac, uy * r_frac
        if self._has_center_touch() and r_frac < min_center:
            return False
        if self.has_wifi and r_frac < 0.78:
            return False
        for ax, ay, bx, by in self.track_segments:
            if _point_to_segment_dist(px, py, ax, ay, bx, by) < min_track:
                return False
        for it in self.items:
            if it.category in ('touch', 'touch_hold') and it.touch_slot is not None:
                tx, ty = _unit_btn_pos(it.touch_slot)
                if math.hypot(px - tx * 0.44, py - ty * 0.44) < min_touch:
                    return False
        return True

    def _pick_approach_radius(
        self,
        btn: int,
        *,
        r_min: float,
        r_max: float,
        fixed_r: Optional[float],
        min_track: float,
        min_touch: float,
        min_center: float,
    ) -> Optional[float]:
        if fixed_r is not None:
            if self._point_clear_for_ring_note(btn, fixed_r, min_track=min_track, min_touch=min_touch, min_center=min_center):
                return fixed_r
            return None
        # 在 [r_min, r_max] 间随机采样实机飞行进度半径，确保不与 Touch / Slide / WiFi 碰撞
        for _ in range(8):
            cand = self.rng.uniform(r_min, r_max)
            if self._point_clear_for_ring_note(btn, cand, min_track=min_track, min_touch=min_touch, min_center=min_center):
                return cand
        for cand in (r_max, (r_min + r_max) * 0.5):
            if self._point_clear_for_ring_note(btn, cand, min_track=min_track, min_touch=min_touch, min_center=min_center):
                return cand
        return None

    def _touch_pos_clear(self, tx: float, ty: float) -> bool:
        """检查归一化内圈点 (tx, ty) 是否与全部滑条轨迹及飞行音符保持足够间距。"""
        for ax, ay, bx, by in self.track_segments:
            if _point_to_segment_dist(tx, ty, ax, ay, bx, by) < 0.48:
                return False
        for it in self.items:
            if it.category in ('tap', 'star', 'hold'):
                ux, uy = _unit_btn_pos(it.btn)
                min_d = 0.54 if it.category == 'hold' else 0.48
                if math.hypot(tx - ux * it.approach_r, ty - uy * it.approach_r) < min_d:
                    return False
        return True

    def add_hold(
        self,
        *,
        variant: str = 'pink',
        ex: bool = False,
        approach_r: Optional[float] = None,
        is_target: bool = False,
    ) -> bool:
        # Hold 中心在 [0.60, 0.80] 间分布（外端头对应约 0.78R~0.98R 实机飞行进度）
        free = self.free_buttons()
        if not free:
            return False
        self.rng.shuffle(free)
        free.sort(key=lambda b: 0 if b not in self.used_inner_sectors else 1)
        for b in free:
            chosen_r = self._pick_approach_radius(
                b,
                r_min=0.60,
                r_max=0.80,
                fixed_r=approach_r,
                min_track=0.36,
                min_touch=0.56,
                min_center=0.68,
            )
            if chosen_r is None:
                continue
            self.used_buttons.add(b)
            self.used_inner_sectors.add(b)
            self.items.append(_NoteItem(
                category='hold',
                variant=variant,
                ex=ex,
                btn=b,
                approach_r=chosen_r,
                is_target=is_target,
            ))
            return True
        return False

    def add_tap(
        self,
        *,
        variant: str = 'pink',
        ex: bool = False,
        approach_r: Optional[float] = None,
        is_target: bool = False,
    ) -> bool:
        free = self.free_buttons()
        if not free:
            return False
        self.rng.shuffle(free)
        for b in free:
            chosen_r = self._pick_approach_radius(
                b,
                r_min=0.58,
                r_max=0.98,
                fixed_r=approach_r,
                min_track=0.34,
                min_touch=0.48,
                min_center=0.72,
            )
            if chosen_r is None:
                continue
            self.used_buttons.add(b)
            self.items.append(_NoteItem(
                category='tap',
                variant=variant,
                ex=ex,
                btn=b,
                approach_r=chosen_r,
                is_target=is_target,
            ))
            return True
        return False

    def add_star(
        self,
        *,
        variant: str = 'blue',
        double: bool = False,
        ex: bool = False,
        approach_r: Optional[float] = None,
        is_target: bool = False,
    ) -> bool:
        free = self.free_buttons()
        if not free:
            return False
        self.rng.shuffle(free)
        for b in free:
            chosen_r = self._pick_approach_radius(
                b,
                r_min=0.58,
                r_max=0.98,
                fixed_r=approach_r,
                min_track=0.34,
                min_touch=0.48,
                min_center=0.72,
            )
            if chosen_r is None:
                continue
            self.used_buttons.add(b)
            self.items.append(_NoteItem(
                category='star',
                variant=variant,
                double=double,
                ex=ex,
                btn=b,
                approach_r=chosen_r,
                is_target=is_target,
            ))
            return True
        return False

    def add_touch(self, *, is_hold: bool = False, variant: str = 'cyan', is_target: bool = False) -> bool:
        if self.has_wifi:
            return False
        # 若中心空闲且远离所有滑条轨迹，放圆心 C 最经典、最醒目、绝不与外环音符重叠
        if not self.center_busy and self._touch_pos_clear(0.0, 0.0):
            self.center_busy = True
            self.items.append(_NoteItem(
                category='touch_hold' if is_hold else 'touch',
                variant='hold' if is_hold else variant,
                touch_slot=None,
                is_target=is_target,
            ))
            return True

        # 否则挑一个既在空闲扇区、又与所有滑条轨迹保持足够距离的 B 区内圈位置
        free_sectors: List[int] = []
        for k in range(8):
            if k in self.used_inner_sectors:
                continue
            ux, uy = _unit_btn_pos(k)
            if self._touch_pos_clear(ux * 0.44, uy * 0.44):
                free_sectors.append(k)
        if not free_sectors:
            return False
        self.rng.shuffle(free_sectors)
        free_sectors.sort(
            key=lambda k: (
                0 if ((k - 1) % 8 not in self.used_inner_sectors and (k + 1) % 8 not in self.used_inner_sectors) else 1
            )
        )
        slot = free_sectors[0]
        self.used_inner_sectors.update({slot, (slot - 1) % 8, (slot + 1) % 8})
        self.items.append(_NoteItem(
            category='touch_hold' if is_hold else 'touch',
            variant='hold' if is_hold else variant,
            touch_slot=slot,
            is_target=is_target,
        ))
        return True


# ---------------------------------------------------------------- 严格零歧义题型场景生成器（含反孤品均衡 + 双特征交集 + 无理三押）

def _build_cell_plan(
    topic: str,
    level: str,
    *,
    is_target: bool,
    rng: random.Random,
    distractor_role: Optional[str] = None,
) -> List[_NoteItem]:
    """根据题型、难度与分配的角色构造单格音符清单：目标格清晰无遮挡，干扰格零歧义且带反孤品舞萌大件。"""
    _, _, _, _, _, min_n, max_n = _LEVEL_SPECS[level]
    desired_count = rng.randint(min_n, max_n)
    planner = _SlotPlanner(rng)
    role = distractor_role or ''

    # 辅助：安全放置一个不违背当前题型禁令的高存在感「舞萌大件」
    def _place_showcase(kind: str) -> None:
        if kind == 'wifi':
            planner.add_wifi(is_break=False)
        elif kind == 'touch_hold':
            planner.add_touch(is_hold=True)
        elif kind == 'double_star_slide':
            if rng.random() < 0.65:
                planner.add_slide(variant=rng.choice(['normal', 'each']), double_head=True)
            else:
                planner.add_star(variant=rng.choice(['blue', 'each']), double=True)
        elif kind == 'double_star_non_each':
            if rng.random() < 0.60:
                planner.add_slide(variant='normal', double_head=True)
            else:
                planner.add_star(variant='blue', double=True)
        elif kind == 'ex_note':
            if rng.random() < 0.50:
                planner.add_tap(variant=rng.choice(['pink', 'each', 'break']), ex=True)
            else:
                planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True)
        elif kind == 'ex_tap_only':
            planner.add_tap(variant=rng.choice(['pink', 'each', 'break']), ex=True)
        elif kind == 'ex_non_break':
            if rng.random() < 0.55:
                planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True)
            else:
                planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True)
        elif kind == 'ex_pink':
            if rng.random() < 0.60:
                planner.add_tap(variant='pink', ex=True)
            else:
                planner.add_hold(variant='pink', ex=True)
        elif kind == 'break_slide':
            planner.add_slide(variant='break')
        elif kind == 'break_hold':
            planner.add_hold(variant='break')
        elif kind == 'touch_note':
            planner.add_touch(is_hold=False, variant=rng.choice(['cyan', 'each']))
        elif kind == 'touch_cyan':
            planner.add_touch(is_hold=False, variant='cyan')
        elif kind == 'slide_note':
            planner.add_slide(variant=rng.choice(['normal', 'each']))
        elif kind == 'slide_normal':
            planner.add_slide(variant='normal')
        elif kind == 'slide_each':
            planner.add_slide(variant='each')
        elif kind == 'hold_note':
            planner.add_hold(variant=rng.choice(['pink', 'each']))
        elif kind == 'single_star_slide':
            planner.add_slide(variant=rng.choice(['normal', 'each']), double_head=False)
        elif kind == 'single_star':
            planner.add_star(variant=rng.choice(['blue', 'each', 'pink']), double=False)
        elif kind == 'slide_plus_break':
            planner.add_slide(variant=rng.choice(['normal', 'each']))
            planner.add_tap(variant='break')
        elif kind == 'slide_plus_break_hold':
            planner.add_slide(variant=rng.choice(['normal', 'each']))
            planner.add_hold(variant='break')
        elif kind == 'wifi_plus_break':
            planner.add_wifi(is_break=False)
            planner.add_tap(variant='break')
        elif kind == 'touch_hold_plus_break':
            planner.add_touch(is_hold=True)
            planner.add_tap(variant='break')
        elif kind == 'ex_plus_slide_break':
            planner.add_slide(variant=rng.choice(['normal', 'each']))
            planner.add_tap(variant='break', ex=True)
        elif kind == 'hold_plus_break':
            planner.add_hold(variant=rng.choice(['pink', 'each']))
            planner.add_tap(variant='break')
            if level == 'devil' and rng.random() < 0.50:
                planner.add_tap(variant='break')
        elif kind == 'ex_hold_plus_break':
            planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True)
            planner.add_tap(variant='break')
        elif kind == 'double_star_plus_break':
            planner.add_slide(variant=rng.choice(['normal', 'each']), double_head=True)
            planner.add_tap(variant='break')
        elif kind == 'blue_wifi_plus_break':
            planner.add_wifi(is_break=False)
            planner.add_tap(variant='break')
        elif kind == 'blue_wifi_plus_break_hold':
            planner.add_wifi(is_break=False)
            planner.add_hold(variant='break')
        elif kind == 'ex_plus_blue_wifi':
            planner.add_wifi(is_break=False)
            planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True)

    # ---------------- 1) 放置目标格核心音符 或 干扰格专属大件/反孤品角色 ----------------
    if is_target:
        if topic == 'wifi':
            planner.add_wifi(is_break=False, is_target=True)
        elif topic == 'slide':
            planner.add_slide(variant=rng.choice(['normal', 'each']), is_target=True)
        elif topic == 'hold':
            planner.add_hold(variant=rng.choice(['pink', 'each']), is_target=True)
            if desired_count >= 4 and rng.random() < 0.35:
                planner.add_hold(variant=rng.choice(['pink', 'each']), is_target=True)
        elif topic == 'touch_hold':
            planner.add_touch(is_hold=True, is_target=True)
        elif topic == 'break':
            choice = rng.choice(['tap', 'tap', 'hold'])
            if choice == 'hold':
                planner.add_hold(variant='break', is_target=True)
            else:
                planner.add_tap(variant='break', is_target=True)
            if desired_count >= 4 and rng.random() < 0.35:
                planner.add_tap(variant='break', is_target=True)
        elif topic == 'ex':
            ex_kind = rng.choice(['tap', 'tap', 'hold', 'break_tap', 'star'])
            if ex_kind == 'hold':
                planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
            elif ex_kind == 'break_tap':
                planner.add_tap(variant='break', ex=True, is_target=True)
            elif ex_kind == 'star':
                planner.add_star(variant=rng.choice(['blue', 'each']), ex=True, is_target=True)
            else:
                planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
            # 克制数量（仅约 30% 放第 2 个 EX），避免目标格因多个白环变成全场焦点
            if desired_count >= 4 and rng.random() < 0.30:
                planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
        elif topic == 'double_star':
            ds_var = rng.choice(['blue', 'each', 'break'])
            if rng.random() < 0.50:
                slide_var = 'break' if ds_var == 'break' else ('each' if ds_var == 'each' else 'normal')
                planner.add_slide(variant=slide_var, double_head=True, is_target=True)
            else:
                planner.add_star(variant=ds_var, double=True, is_target=True)
        elif topic == 'touch':
            planner.add_touch(is_hold=False, variant=rng.choice(['cyan', 'each']), is_target=True)
        elif topic == 'break_slide':
            planner.add_slide(variant='break', is_target=True)
        elif topic == 'break_hold':
            planner.add_hold(variant='break', is_target=True)
        elif topic == 'break_wifi':
            planner.add_wifi(is_break=True, is_target=True)
        elif topic == 'ex_and_break':
            # 视觉能量反转：目标格使用常规尺寸的普通 EX Tap/Hold + 普通 Break Tap/Hold，不叠巨型 Break Slide 避免鹤立鸡群
            if rng.random() < 0.60:
                planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
            else:
                planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
            if rng.random() < 0.72:
                planner.add_tap(variant='break', is_target=True)
            else:
                planner.add_hold(variant='break', is_target=True)
        elif topic == 'wifi_and_break':
            # 视觉能量反转：目标格用普通蓝 WiFi + 1 枚常规 Break Tap/Hold，不额外堆砌过曝大件
            planner.add_wifi(is_break=False, is_target=True)
            if rng.random() < 0.75:
                planner.add_tap(variant='break', is_target=True)
            else:
                planner.add_hold(variant='break', is_target=True)
        elif topic == 'touchhold_and_ex':
            # 视觉能量反转：目标格用 Touch Hold + 1 枚柔和 EX 音符，整体视觉显著性低于干扰格大件组合
            planner.add_touch(is_hold=True, is_target=True)
            if rng.random() < 0.65:
                planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
            else:
                planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True, is_target=True)
        elif topic == 'triple_each':
            # 目标格：3 个（魔鬼 3~4 个）同拍同半径黄色 Each（无理配置！）
            each_count = 4 if (level == 'devil' and rng.random() < 0.35) else 3
            sync_r = rng.uniform(0.76, 0.96)
            for _ in range(each_count):
                planner.add_tap(variant='each', approach_r=sync_r, is_target=True)
            # 顺带放 1 个非 Each 大件或不同半径粉 Tap，使画面丰满度与干扰格完全持平
            if rng.random() < 0.65:
                _place_showcase(rng.choice(['touch_hold', 'touch_cyan', 'slide_normal']))
        elif topic == 'tail_collision':
            # 目标格：一根清晰的 Slide，终点按键 dst 外环 (0.96R) 刻意放一颗高对比度 Tap 构成典型「撞尾」
            slide_var = rng.choice(['normal', 'normal', 'each'])
            tap_var = rng.choice(['pink', 'each', 'break']) if slide_var == 'normal' else rng.choice(['pink', 'break'])
            planner.add_tail_collision_slide(slide_variant=slide_var, tail_tap_variant=tap_var, is_target=True)
    else:
        # 干扰格按预先分配的反孤品 / 双特征单边角色放置核心音符
        if topic == 'ex_and_break':
            if role == 'only_ex':
                # 只含保护套，严禁任何绝赞（且禁 Touch Hold 防红花瓣联想）
                if rng.random() < 0.55:
                    planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True)
                else:
                    planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True)
                if rng.random() < 0.65:
                    _place_showcase(rng.choice(['wifi', 'double_star_slide', 'touch_note', 'slide_note']))
            elif role == 'only_break':
                # 只含绝赞，严禁任何保护套（刻意保留 Break Slide / WiFi 等高存在感大件压过目标格！）
                b_pick = rng.choice(['tap', 'hold', 'slide', 'slide'])
                if b_pick == 'hold':
                    planner.add_hold(variant='break')
                elif b_pick == 'slide':
                    planner.add_slide(variant='break')
                else:
                    planner.add_tap(variant='break')
                    if rng.random() < 0.50:
                        planner.add_tap(variant='break')
                if b_pick != 'slide' and rng.random() < 0.65:
                    _place_showcase(rng.choice(['wifi', 'double_star_slide', 'touch_note']))
            else:
                _place_showcase(rng.choice(['wifi', 'double_star_slide', 'touch_note']))
        elif topic == 'wifi_and_break':
            if role == 'only_wifi':
                # 只含蓝色 WiFi，严禁任何绝赞
                planner.add_wifi(is_break=False)
                if rng.random() < 0.55:
                    planner.add_tap(variant=rng.choice(['pink', 'each']), ex=True)
            elif role == 'only_break':
                # 只含绝赞，严禁任何 WiFi
                b_pick = rng.choice(['tap', 'hold', 'slide', 'slide'])
                if b_pick == 'hold':
                    planner.add_hold(variant='break')
                elif b_pick == 'slide':
                    planner.add_slide(variant='break')
                else:
                    planner.add_tap(variant='break')
                if b_pick != 'slide' and rng.random() < 0.60:
                    _place_showcase(rng.choice(['double_star_slide', 'ex_non_break', 'touch_note']))
            else:
                _place_showcase(rng.choice(['touch_hold', 'double_star_slide', 'ex_non_break']))
        elif topic == 'touchhold_and_ex':
            if role == 'only_touchhold':
                # 只含 Touch Hold，严禁任何 EX（搭配 Break Slide 等大件令干扰格更热闹）
                planner.add_touch(is_hold=True)
                if rng.random() < 0.65:
                    _place_showcase(rng.choice(['slide_note', 'break_slide', 'break_slide', 'hold_note']))
            elif role == 'only_ex':
                # 只含 EX 保护套，严禁 Touch Hold（刻意搭普通蓝/黄 Touch 或蓝 WiFi 迷惑 AI！）
                if rng.random() < 0.60:
                    planner.add_tap(variant=rng.choice(['pink', 'each', 'break']), ex=True)
                else:
                    planner.add_hold(variant=rng.choice(['pink', 'each']), ex=True)
                _place_showcase(rng.choice(['touch_note', 'touch_note', 'wifi', 'double_star_slide']))
            else:
                _place_showcase(rng.choice(['wifi', 'break_slide', 'double_star_slide', 'touch_note']))
        elif topic == 'triple_each':
            # 干扰格核心策略：2 个黄 Each 同半径双押 + 其他半径 1~2 个粉 Tap/蓝星，使每格圆圈总数高度一致！
            def _pick_diff_radius(base_r: float) -> float:
                for _ in range(8):
                    cand = rng.uniform(0.58, 0.96)
                    if abs(cand - base_r) >= 0.14:
                        return cand
                return 0.62 if base_r > 0.78 else 0.94

            if role == 'two_each':
                sync_r = rng.uniform(0.76, 0.96)
                planner.add_tap(variant='each', approach_r=sync_r)
                planner.add_tap(variant='each', approach_r=sync_r)
                # 在不同飞行半径补放 1~2 个粉 Tap / 蓝星，彻底打破「圆圈总数」捷径
                extra_n = rng.choice([1, 2])
                for _ in range(extra_n):
                    other_r = _pick_diff_radius(sync_r)
                    if rng.random() < 0.72:
                        planner.add_tap(variant='pink', approach_r=other_r)
                    else:
                        planner.add_star(variant='blue', approach_r=other_r)
                if rng.random() < 0.65:
                    _place_showcase(rng.choice(['touch_hold', 'slide_normal', 'touch_cyan', 'ex_pink']))
            else:
                sync_r = rng.uniform(0.76, 0.96)
                if rng.random() < 0.55:
                    planner.add_tap(variant='each', approach_r=sync_r)
                # 补足 2 个不同半径粉 Tap / 蓝星，让圆圈数量与其他格一致
                for _ in range(2):
                    other_r = _pick_diff_radius(sync_r)
                    if rng.random() < 0.70:
                        planner.add_tap(variant='pink', approach_r=other_r)
                    else:
                        planner.add_star(variant='blue', approach_r=other_r)
                _place_showcase(rng.choice(['wifi', 'touch_hold', 'double_star_non_each', 'ex_pink', 'slide_normal']))
        else:
            # 单特征题型的反孤品角色：直接放置已校验安全的舞萌大件
            if role:
                _place_showcase(role)
            if topic == 'break':
                # 绝赞题干扰格再额外补一枚黄双押/粉 Tap，强化色相干扰
                if rng.random() < 0.70:
                    planner.add_tap(variant='each')

    # ---------------- 2) 按安全允许池补齐剩余音符数量 ----------------
    def _add_safe_filler() -> bool:
        if topic == 'wifi':
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'touch_cyan', 'touch_each']
            if not is_target:
                pool.extend(['slide_normal', 'slide_each'])
        elif topic == 'slide':
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'touch_cyan', 'touch_each']
        elif topic == 'hold':
            pool = ['tap_pink', 'tap_each', 'slide_normal', 'slide_each', 'touch_cyan', 'touch_each']
        elif topic == 'touch_hold':
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each']
            if not is_target:
                pool.extend(['touch_cyan', 'touch_each'])
        elif topic == 'break':
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan', 'touch_each']
        elif topic == 'ex':
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'double_star':
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'star_blue', 'star_each', 'star_pink', 'slide_normal']
        elif topic == 'touch':
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each']
        elif topic == 'break_slide':
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'hold_break', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'break_hold':
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'break_wifi':
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'ex_and_break':
            # 非目标格绝不新增任何 EX 或 Break，严守单边约束
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'wifi_and_break':
            # 非目标格绝不新增任何 WiFi 或 Break
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'touchhold_and_ex':
            # 非目标格绝不新增任何 Touch Hold 或 EX
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'slide_normal', 'slide_each', 'touch_cyan']
        elif topic == 'triple_each':
            # 绝不新增任何 Each 或 Break（保持目标格恰为 3~4 Each，干扰格严格 <=2 Each）
            pool = ['tap_pink', 'hold_pink', 'slide_normal', 'touch_cyan']
        elif topic == 'tail_collision':
            # 撞尾题安全填充池：正常通过 _SlotPlanner 避让，绝不落到任何滑条/WiFi 终点按键
            pool = ['tap_pink', 'tap_each', 'tap_break', 'hold_pink', 'hold_each', 'touch_cyan']
        else:
            pool = ['tap_pink', 'tap_each', 'hold_pink', 'touch_cyan']

        has_track = any(it.category in ('slide', 'wifi') for it in planner.items)
        has_touch = any(it.category in ('touch', 'touch_hold') for it in planner.items)
        filtered = [
            p for p in pool
            if not (has_track and p.startswith(('slide_', 'wifi_')))
            and not (has_touch and p.startswith('touch_'))
        ]
        if not filtered:
            filtered = ['tap_pink'] if topic == 'triple_each' else ['tap_pink', 'tap_each']

        rng.shuffle(filtered)
        for pick in filtered:
            if pick == 'tap_pink' and planner.add_tap(variant='pink'):
                return True
            if pick == 'tap_each' and planner.add_tap(variant='each'):
                return True
            if pick == 'tap_break' and planner.add_tap(variant='break'):
                return True
            if pick == 'hold_pink' and planner.add_hold(variant='pink'):
                return True
            if pick == 'hold_each' and planner.add_hold(variant='each'):
                return True
            if pick == 'hold_break' and planner.add_hold(variant='break'):
                return True
            if pick == 'star_blue' and planner.add_star(variant='blue'):
                return True
            if pick == 'star_each' and planner.add_star(variant='each'):
                return True
            if pick == 'star_pink' and planner.add_star(variant='pink'):
                return True
            if pick == 'slide_normal' and planner.add_slide(variant='normal'):
                return True
            if pick == 'slide_each' and planner.add_slide(variant='each'):
                return True
            if pick == 'touch_cyan' and planner.add_touch(is_hold=False, variant='cyan'):
                return True
            if pick == 'touch_each' and planner.add_touch(is_hold=False, variant='each'):
                return True
        return False

    guard = 0
    while len(planner.items) < desired_count and guard < 12:
        guard += 1
        if not _add_safe_filler():
            break

    return planner.items


def _assign_distractor_roles(topic: str, level: str, count: int, rng: random.Random) -> List[str]:
    """为全部 count 个干扰格均衡分配「反孤品大件」或「双特征单边迷惑」角色。"""
    if count <= 0:
        return []

    # 双特征交集题：强制至少 2 格仅含 A、至少 2 格仅含 B（当总干扰格 >= 4 时）
    if topic == 'ex_and_break':
        n_a = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_b = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_a = min(n_a, count - 1)
        n_b = min(n_b, count - n_a)
        roles = ['only_ex'] * n_a + ['only_break'] * n_b + ['neither'] * max(0, count - n_a - n_b)
        rng.shuffle(roles)
        return roles

    if topic == 'wifi_and_break':
        n_a = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_b = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_a = min(n_a, count - 1)
        n_b = min(n_b, count - n_a)
        roles = ['only_wifi'] * n_a + ['only_break'] * n_b + ['neither'] * max(0, count - n_a - n_b)
        rng.shuffle(roles)
        return roles

    if topic == 'touchhold_and_ex':
        n_a = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_b = max(2, count // 3 + (1 if count >= 8 else 0)) if count >= 4 else 1
        n_a = min(n_a, count - 1)
        n_b = min(n_b, count - n_a)
        roles = ['only_touchhold'] * n_a + ['only_ex'] * n_b + ['neither'] * max(0, count - n_a - n_b)
        rng.shuffle(roles)
        return roles

    if topic == 'triple_each':
        # 大部分干扰格为标准合法双押（2 个黄 Each + 舞萌大件），少量为 0~1 Each + 舞萌大件
        n_two = max(2, int(round(count * 0.72))) if count >= 3 else count
        n_two = min(n_two, count)
        roles = ['two_each'] * n_two + ['low_each'] * (count - n_two)
        rng.shuffle(roles)
        return roles

    # 单特征题型：按安全高存在感大件清单轮转分配，彻底杜绝「唯一怪格」孤品效应
    rosters: Dict[str, List[str]] = {
        'wifi': ['touch_hold', 'double_star_slide', 'ex_note', 'break_slide', 'touch_note', 'slide_note'],
        'slide': ['touch_hold', 'ex_note', 'break_hold', 'touch_note', 'hold_note'],
        'hold': ['wifi', 'double_star_slide', 'ex_tap_only', 'break_slide', 'touch_note'],
        'touch_hold': ['touch_note', 'wifi', 'double_star_slide', 'ex_note', 'break_slide', 'touch_note'],
        'break': ['wifi', 'double_star_slide', 'ex_non_break', 'touch_note', 'slide_each'],
        'ex': ['wifi', 'touch_hold', 'double_star_slide', 'break_slide', 'touch_note', 'break_hold'],
        'double_star': ['single_star_slide', 'wifi', 'touch_hold', 'ex_note', 'break_slide', 'single_star'],
        'touch': ['wifi', 'double_star_slide', 'ex_note', 'break_slide', 'break_hold'],
        'break_slide': ['slide_plus_break', 'slide_plus_break_hold', 'wifi_plus_break', 'touch_hold_plus_break', 'ex_plus_slide_break'],
        'break_hold': ['hold_plus_break', 'wifi_plus_break', 'touch_hold_plus_break', 'ex_hold_plus_break', 'double_star_plus_break'],
        'break_wifi': ['blue_wifi_plus_break', 'blue_wifi_plus_break_hold', 'touch_hold_plus_break', 'ex_plus_blue_wifi', 'slide_plus_break'],
        'tail_collision': ['slide_note', 'break_slide', 'double_star_slide', 'wifi', 'slide_plus_break', 'touch_hold'],
    }
    base_roster = list(rosters.get(topic, ['wifi', 'touch_hold', 'ex_note', 'slide_note']))
    # 保证核心高混淆项必在前半段出现
    if topic in ('touch_hold', 'double_star', 'break_slide', 'break_hold', 'break_wifi', 'tail_collision'):
        head = base_roster[:2]
        tail = base_roster[2:]
        rng.shuffle(tail)
        cycle = head + tail
    else:
        cycle = base_roster
        rng.shuffle(cycle)

    roles: List[str] = []
    for i in range(count):
        roles.append(cycle[i % len(cycle)])
    rng.shuffle(roles)
    return roles


def _plan_puzzle_cells(
    topic: str,
    level: str,
    answer_index: int,
    total: int,
    rng: random.Random,
) -> List[List[_NoteItem]]:
    """整体规划全盘 total 个格子的音符方案（目标格唯一 + 干扰格反孤品/单边均衡）。"""
    distractor_roles = _assign_distractor_roles(topic, level, total - 1, rng)
    role_iter = iter(distractor_roles)
    plans: List[List[_NoteItem]] = []
    for idx in range(total):
        if idx == answer_index:
            plans.append(_build_cell_plan(topic, level, is_target=True, rng=rng))
        else:
            plans.append(_build_cell_plan(topic, level, is_target=False, rng=rng, distractor_role=next(role_iter)))
    return plans


# ---------------------------------------------------------------- 单格 2× 渲染

def _render_single_disc(
    disc_d: int,
    items: Sequence[_NoteItem],
    cover_path: Optional[Path],
    rng: random.Random,
) -> Image.Image:
    """2× 超采样渲染单个舞萌圆形屏幕，再 LANCZOS 降采样到 disc_d。"""
    d2 = disc_d * 2
    canvas = _make_disc_background(d2, cover_path, rng)
    cx = cy = d2 / 2.0
    margin = 6
    ring_r = (d2 / 2.0 - margin) * 0.80

    # 各音符基准尺寸（相对判定环半径，保证魔鬼 196px 格内仍清晰锐利）
    tap_size = max(26, int(round(ring_r * 0.38)))
    star_size = max(28, int(round(ring_r * 0.42)))
    double_star_size = max(32, int(round(ring_r * 0.46)))
    hold_w = max(24, int(round(ring_r * 0.34)))
    touch_span = max(36, int(round(ring_r * 0.62)))
    touch_hold_span = max(40, int(round(ring_r * 0.66)))

    def _build_star_head(variant: str, double: bool, ex: bool, scale_mul: float = 1.0) -> Image.Image:
        if variant == 'break':
            fname = 'BreakStar_Double_00.png' if double else 'BreakStar_00.png'
            ex_name = 'Star_Ex_Double_00.png' if double else 'BreakStar_Ex_00.png'
            rgb = (255, 92, 28)
        elif variant == 'each':
            fname = 'Star_Each_Double_00.png' if double else 'Star_Each_00.png'
            ex_name = 'Star_Ex_Double_00.png' if double else 'Star_Ex_00.png'
            rgb = (252, 214, 42)
        elif variant == 'pink':
            fname = 'Star_Pink_00.png'
            ex_name = 'Star_Ex_00.png'
            rgb = (246, 92, 168)
        else:
            fname = 'Star_Double_00.png' if double else 'Star_00.png'
            ex_name = 'Star_Ex_Double_00.png' if double else 'Star_Ex_00.png'
            rgb = (36, 198, 255)
        raw = _get_note_sprite(fname, lambda: _fallback_star(rgb, double=double))
        base_sz = double_star_size if double else star_size
        sized = _scale_to_max(raw, max(18, int(round(base_sz * scale_mul))))
        return _compose_ex_sprite(sized, ex_name) if ex else _add_note_shadow(sized)

    # 分层绘制：1) WiFi 与 Slide 轨迹底层 -> 2) Touch/TouchHold -> 3) Hold -> 4) Tap/Star/Slide头/WiFi头
    # Layer 1: WiFi 扇面与 Slide 箭头轨道
    for it in items:
        if it.category == 'wifi':
            _draw_wifi_fan(canvas, cx, cy, ring_r, it.btn, is_break=(it.variant == 'break'))
        elif it.category == 'slide':
            _draw_slide_track(
                canvas, cx, cy, ring_r, it.btn, it.end_btn,
                variant=it.variant,
                curved=it.curved,
            )

    # Layer 2: Touch 与 Touch Hold（圆盘内部）
    for it in items:
        if it.category in ('touch', 'touch_hold'):
            is_hold = (it.category == 'touch_hold')
            span = touch_hold_span if is_hold else touch_span
            sp = _build_touch_sprite('hold' if is_hold else it.variant, span)
            if it.touch_slot is None:
                tx, ty = cx, cy
            else:
                tx, ty = _button_pos(cx, cy, ring_r * 0.44, it.touch_slot)
            _paste_centered(canvas, sp, tx, ty)

    # Layer 3: Hold 六角长条（沿对应按钮径向实机飞行进度分布 + 透视缩放）
    for it in items:
        if it.category == 'hold':
            if it.variant == 'break':
                fname, ex_name, rgb = 'BreakHold_00.png', 'BreakHold_Ex_00.png', (255, 92, 26)
            elif it.variant == 'each':
                fname, ex_name, rgb = 'Hold_Each_00.png', 'Hold_Ex_00.png', (250, 206, 36)
            else:
                fname, ex_name, rgb = 'Hold_00.png', 'Hold_Ex_00.png', (244, 78, 152)
            raw = _get_note_sprite(fname, lambda c=rgb: _fallback_hold(c))
            # 实机透视缩放：靠近中心略缩至 0.84×，接近外环为 1.00×
            p_scale = 0.84 + 0.16 * max(0.0, min(1.0, (it.approach_r - 0.60) / 0.20))
            sized = _scale_to_width(raw, max(18, int(round(hold_w * p_scale))))
            sized = _compose_ex_sprite(sized, ex_name) if it.ex else _add_note_shadow(sized)
            ang_deg = _BUTTON_ANGLES_DEG[it.btn % 8]
            rot = _rotate_sprite(sized, 90.0 - ang_deg)
            hx, hy = _button_pos(cx, cy, ring_r * it.approach_r, it.btn)
            _paste_centered(canvas, rot, hx, hy)

    # Layer 4: Tap / Break / Star / Slide头 / WiFi头（按实机飞行进度半径与透视缩放绘制）
    for it in items:
        if it.category == 'tap':
            if it.variant == 'break':
                fname, ex_name, rgb = 'Break_00.png', 'Break_Ex_00.png', (255, 92, 26)
            elif it.variant == 'each':
                fname, ex_name, rgb = 'Tap_Each_00.png', 'Tap_Ex_00.png', (252, 208, 36)
            else:
                fname, ex_name, rgb = 'Tap_00.png', 'Tap_Ex_00.png', (244, 78, 154)
            raw = _get_note_sprite(fname, lambda c=rgb: _fallback_tap(c))
            p_scale = 0.80 + 0.20 * max(0.0, min(1.0, (it.approach_r - 0.58) / 0.40))
            sized = _scale_to_max(raw, max(18, int(round(tap_size * p_scale))))
            sized = _compose_ex_sprite(sized, ex_name) if it.ex else _add_note_shadow(sized)
            tx, ty = _button_pos(cx, cy, ring_r * it.approach_r, it.btn)
            _paste_centered(canvas, sized, tx, ty)

        elif it.category == 'star':
            p_scale = 0.80 + 0.20 * max(0.0, min(1.0, (it.approach_r - 0.58) / 0.40))
            sp = _build_star_head(it.variant, it.double, it.ex, scale_mul=p_scale)
            sp = _rotate_sprite(sp, rng.uniform(-24.0, 24.0))
            tx, ty = _button_pos(cx, cy, ring_r * it.approach_r, it.btn)
            _paste_centered(canvas, sp, tx, ty)

        elif it.category == 'slide':
            head_var = 'break' if it.variant == 'break' else ('each' if it.variant == 'each' else 'blue')
            sp = _build_star_head(head_var, it.double, it.ex, scale_mul=1.0)
            sp = _rotate_sprite(sp, rng.uniform(-18.0, 18.0))
            tx, ty = _button_pos(cx, cy, ring_r * 0.96, it.btn)
            _paste_centered(canvas, sp, tx, ty)

        elif it.category == 'wifi':
            head_var = 'break' if it.variant == 'break' else 'blue'
            sp = _build_star_head(head_var, False, False, scale_mul=1.0)
            tx, ty = _button_pos(cx, cy, ring_r * 0.96, it.btn)
            _paste_centered(canvas, sp, tx, ty)

    # 裁剪至圆形边界内防止极端旋转溢出外环，再重描一次最外白边保证锐利
    final_mask = Image.new('L', (d2, d2), 0)
    fmd = ImageDraw.Draw(final_mask)
    fmd.ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], fill=255)
    clipped = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    clipped.paste(canvas, (0, 0), final_mask)

    cd = ImageDraw.Draw(clipped)
    cd.ellipse([margin, margin, d2 - margin, d2 - margin], outline=(255, 255, 255, 248), width=8)
    cd.ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], outline=(176, 198, 228, 225), width=3)

    return clipped.resize((disc_d, disc_d), Image.Resampling.LANCZOS)


# ---------------------------------------------------------------- 整图卡片排版（与 mirror 统一质感）

def _draw_gradient_background(width: int, height: int) -> Image.Image:
    """绘制柔和明亮的舞萌淡蓝白渐变背景。"""
    top = np.array([242, 247, 255], dtype=np.float32)
    bot = np.array([232, 239, 250], dtype=np.float32)
    t = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    grad = np.clip(top * (1.0 - t) + bot * t, 0, 255).astype(np.uint8)
    arr = np.broadcast_to(grad, (height, width, 3)).copy()
    return Image.fromarray(arr, mode='RGB')


def _make_antialiased_shadow_disc(diameter: int) -> Image.Image:
    pad = 6
    d2 = (diameter + pad * 2) * 2
    img = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([pad * 2, pad * 2, d2 - pad * 2, d2 - pad * 2], fill=(142, 162, 196, 118))
    img = img.filter(ImageFilter.GaussianBlur(radius=4.0))
    return img.resize((diameter + pad * 2, diameter + pad * 2), Image.Resampling.LANCZOS)


def _draw_number_badge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    radius: int,
    label: str,
    font: ImageFont.ImageFont,
) -> None:
    """在格子左上角绘制固定正立的高对比度编号徽章。"""
    draw.ellipse([cx - radius - 2, cy - radius - 2, cx + radius + 2, cy + radius + 2], fill=(255, 255, 255))
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(34, 50, 92))
    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2.0 - bbox[0]
    ty = cy - th / 2.0 - bbox[1]
    draw.text((tx, ty), label, fill=(255, 255, 255), font=font)


def _render_grid_image(
    level: str,
    topic: str,
    cell_plans: Sequence[Sequence[_NoteItem]],
    cover_paths: Sequence[Optional[Path]],
    rng: random.Random,
) -> bytes:
    cols, rows, cell_size, gap, accent_rgb, _, _ = _LEVEL_SPECS[level]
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

    # 标题栏右侧随机装饰一枚舞萌角色/吉祥物小贴图（留足安全边距，绝不遮挡文字与下方音符圆盘）
    mascot_max_h = (header_bot - header_top) - 10
    mascot_max_w = 64 if width >= 620 else 54
    mascot = _pick_header_mascot(rng, mascot_max_w, mascot_max_h)
    right_reserve = 14
    if mascot is not None:
        mx = (width - pad_x) - 12 - mascot.width
        my = header_top + ((header_bot - header_top) - mascot.height) // 2
        # 轻柔贴纸投影
        m_shadow = Image.new('RGBA', mascot.size, (42, 58, 92, 255))
        m_shadow.putalpha(mascot.getchannel('A').point(lambda v: int(v * 0.22)))
        m_shadow = m_shadow.filter(ImageFilter.GaussianBlur(radius=1.5))
        canvas.alpha_composite(m_shadow, (mx + 1, my + 2))
        canvas.alpha_composite(mascot, (mx, my))
        right_reserve = mascot.width + 24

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

    # 主标题（自动适配宽度防裁切，支持单特征与双特征多高亮片段）
    _short_name, title_segments, _question_core = _TOPIC_META[topic]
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

    # 副标题（简洁不剧透颜色/形状特征，严格在右侧装饰贴图左侧结束）
    subtitle = f'观察各格舞萌音符，回复对应格子编号（1~{total}）'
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

        # 2× 超采样舞萌屏幕圆盘
        disc = _render_single_disc(disc_d, cell_plans[idx], cover_paths[idx], rng)
        canvas.alpha_composite(disc, (x0 + disc_pad, y0 + disc_pad))

        # 左上角固定正立编号徽章
        _draw_number_badge(draw, x0 + badge_r + 8, y0 + badge_r + 8, badge_r, str(idx + 1), badge_font)

    out = io.BytesIO()
    canvas.convert('RGB').save(out, format='PNG', optimize=True)
    return out.getvalue()


# ---------------------------------------------------------------- 单大圆盘「舞萌交叉滑条追踪」（slide_trace）

@dataclass
class _TraceSlide:
    start_btn: int
    end_btn: int
    p0: Tuple[float, float]
    c1: Tuple[float, float]
    c2: Tuple[float, float]
    p3: Tuple[float, float]
    pts: List[Tuple[float, float]]       # 规划用等弧长采样点（单位圆 ring_r = 1.0）
    tangents: List[Tuple[float, float]]  # 对应单位切向量
    arc_len: float
    is_target: bool = False
    star_kind: str = 'normal'            # 'normal' | 'ex_star' | 'double_star' | 'break_star'


def _clamp_point_radius(x: float, y: float, max_r: float) -> Tuple[float, float]:
    r = math.hypot(x, y)
    if r > max_r and r > 1e-9:
        s = max_r / r
        return x * s, y * s
    return x, y


def _sample_cubic_bezier(
    p0: Tuple[float, float],
    c1: Tuple[float, float],
    c2: Tuple[float, float],
    p3: Tuple[float, float],
    steps: int = 40,
) -> List[Tuple[float, float]]:
    pts: List[Tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / float(steps)
        u = 1.0 - t
        u2, u3 = u * u, u * u * u
        t2, t3 = t * t, t * t * t
        x = u3 * p0[0] + 3.0 * u2 * t * c1[0] + 3.0 * u * t2 * c2[0] + t3 * p3[0]
        y = u3 * p0[1] + 3.0 * u2 * t * c1[1] + 3.0 * u * t2 * c2[1] + t3 * p3[1]
        pts.append((x, y))
    return pts


def _resample_uniform(raw_pts: Sequence[Tuple[float, float]], step: float = 0.095) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]], float]:
    """将曲线按等弧长重采样并返回 (pts, unit_tangents, total_arc_len)。"""
    cum = [0.0]
    for i in range(1, len(raw_pts)):
        d = math.hypot(raw_pts[i][0] - raw_pts[i - 1][0], raw_pts[i][1] - raw_pts[i - 1][1])
        cum.append(cum[-1] + d)
    total_len = cum[-1]
    if total_len < 1e-6:
        return list(raw_pts), [(1.0, 0.0)] * len(raw_pts), 0.0

    n_seg = max(10, int(round(total_len / step)))
    pts: List[Tuple[float, float]] = []
    j = 0
    for k in range(n_seg + 1):
        target_s = total_len * (k / float(n_seg))
        while j + 1 < len(cum) - 1 and cum[j + 1] < target_s:
            j += 1
        seg_d = cum[j + 1] - cum[j]
        frac = 0.0 if seg_d < 1e-9 else max(0.0, min(1.0, (target_s - cum[j]) / seg_d))
        x = raw_pts[j][0] + (raw_pts[j + 1][0] - raw_pts[j][0]) * frac
        y = raw_pts[j][1] + (raw_pts[j + 1][1] - raw_pts[j][1]) * frac
        pts.append((x, y))

    tangents: List[Tuple[float, float]] = []
    n = len(pts)
    for k in range(n):
        p_prev = pts[max(0, k - 1)]
        p_next = pts[min(n - 1, k + 1)]
        dx = p_next[0] - p_prev[0]
        dy = p_next[1] - p_prev[1]
        norm = math.hypot(dx, dy)
        if norm < 1e-9:
            tangents.append((1.0, 0.0))
        else:
            tangents.append((dx / norm, dy / norm))
    return pts, tangents, total_len


def _segments_intersect(
    a1: Tuple[float, float],
    a2: Tuple[float, float],
    b1: Tuple[float, float],
    b2: Tuple[float, float],
) -> Optional[Tuple[float, float]]:
    """二维闭线段相交检测，返回交点 (x, y) 或 None。"""
    ax, ay = a2[0] - a1[0], a2[1] - a1[1]
    bx, by = b2[0] - b1[0], b2[1] - b1[1]
    denom = ax * by - ay * bx
    if abs(denom) < 1e-9:
        return None
    cx, cy = b1[0] - a1[0], b1[1] - a1[1]
    t = (cx * by - cy * bx) / denom
    u = (cx * ay - cy * ax) / denom
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return a1[0] + t * ax, a1[1] + t * ay
    return None


def _build_candidate_curve(
    start_btn: int,
    end_btn: int,
    complexity: int,
    rng: random.Random,
    *,
    force_s_wave: bool = False,
) -> Optional[_TraceSlide]:
    """生成一条平滑弯曲/S弯/大弧舞萌滑条曲线，自带内界、曲率与无自交质检。"""
    p0 = _unit_btn_pos(start_btn)
    p3 = _unit_btn_pos(end_btn)
    dx, dy = p3[0] - p0[0], p3[1] - p0[1]
    chord = math.hypot(dx, dy)
    if chord < 0.35:
        return None
    ux, uy = dx / chord, dy / chord
    nx, ny = -uy, ux
    in0 = (-p0[0], -p0[1])
    in3 = (-p3[0], -p3[1])

    if force_s_wave:
        style = 1
    else:
        styles = [0, 1, 2] if complexity <= 2 else [1, 1, 2, 0, 3]
        style = rng.choice(styles)
    sign = rng.choice((-1.0, 1.0))

    if style == 0:
        # 优雅大弧线
        bow = rng.uniform(0.32, 0.78)
        c1 = (p0[0] * 0.62 + p3[0] * 0.18 + sign * bow * nx, p0[1] * 0.62 + p3[1] * 0.18 + sign * bow * ny)
        c2 = (p0[0] * 0.18 + p3[0] * 0.62 + sign * bow * nx, p0[1] * 0.18 + p3[1] * 0.62 + sign * bow * ny)
    elif style == 1:
        # 经典舞萌 S / Z 型双弯曲线（极易与其他滑条产生 2 次大夹角干净交叉）
        s1 = rng.uniform(0.50, 0.96) if complexity >= 3 else rng.uniform(0.38, 0.78)
        s2 = rng.uniform(0.50, 0.96) if complexity >= 3 else rng.uniform(0.38, 0.78)
        c1 = (p0[0] * 0.54 + p3[0] * 0.14 + sign * s1 * nx + 0.16 * in0[0],
              p0[1] * 0.54 + p3[1] * 0.14 + sign * s1 * ny + 0.16 * in0[1])
        c2 = (p0[0] * 0.14 + p3[0] * 0.54 - sign * s2 * nx + 0.16 * in3[0],
              p0[1] * 0.14 + p3[1] * 0.54 - sign * s2 * ny + 0.16 * in3[1])
    elif style == 2:
        # 穿心深弧弯折
        ang = rng.uniform(0.0, math.tau)
        rq = rng.uniform(0.18, 0.60)
        qx, qy = rq * math.cos(ang), rq * math.sin(ang)
        c1 = (0.45 * p0[0] + 0.55 * qx + 0.22 * in0[0], 0.45 * p0[1] + 0.55 * qy + 0.22 * in0[1])
        c2 = (0.45 * p3[0] + 0.55 * qx + 0.22 * in3[0], 0.45 * p3[1] + 0.55 * qy + 0.22 * in3[1])
    else:
        # 高难度大跨度双控制点回旋弯
        a1 = rng.uniform(0.0, math.tau)
        a2 = a1 + sign * rng.uniform(1.2, 2.4)
        r1 = rng.uniform(0.30, 0.74)
        r2 = rng.uniform(0.30, 0.74)
        c1 = (r1 * math.cos(a1), r1 * math.sin(a1))
        c2 = (r2 * math.cos(a2), r2 * math.sin(a2))

    c1 = _clamp_point_radius(c1[0], c1[1], 0.90)
    c2 = _clamp_point_radius(c2[0], c2[1], 0.90)

    raw = _sample_cubic_bezier(p0, c1, c2, p3, steps=40)
    # 质检 1：内部点全部安全位于判定环内 (r <= 0.93)
    for px, py in raw[3:-3]:
        if math.hypot(px, py) > 0.93:
            return None

    pts, tangents, arc_len = _resample_uniform(raw, step=0.095)
    # 质检 2：长度合理
    if arc_len < 0.95 or arc_len > 2.95:
        return None

    # 质检 3：曲率平滑（无尖锐折角）
    for k in range(len(tangents) - 1):
        dot = tangents[k][0] * tangents[k + 1][0] + tangents[k][1] * tangents[k + 1][1]
        if dot < 0.74:
            return None

    # 质检 4：无自相交或自我贴近打结
    n = len(pts)
    for i in range(n):
        for j in range(i + 4, n):
            if math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) < 0.16:
                return None

    return _TraceSlide(
        start_btn=start_btn,
        end_btn=end_btn,
        p0=p0,
        c1=c1,
        c2=c2,
        p3=p3,
        pts=pts,
        tangents=tangents,
        arc_len=arc_len,
    )


def _validate_pair_and_count_crossings(
    cand: _TraceSlide,
    other: _TraceSlide,
    *,
    min_cross_deg: float = 29.0,
) -> Optional[List[Tuple[float, float]]]:
    """校验两条滑条无相切粘连/无并行贴合/端点离入角分离，通过则返回交点列表，否则返回 None。"""
    cos_limit = math.cos(math.radians(min_cross_deg))

    # 若共享某端（如 A 终点 = B 起点），要求抵达与出发方向夹角 >= 34°，绝不顺滑接成一条
    if cand.end_btn == other.start_btn:
        dot = abs(cand.tangents[-1][0] * other.tangents[0][0] + cand.tangents[-1][1] * other.tangents[0][1])
        if dot > math.cos(math.radians(34.0)):
            return None
    if cand.start_btn == other.end_btn:
        dot = abs(cand.tangents[0][0] * other.tangents[-1][0] + cand.tangents[0][1] * other.tangents[-1][1])
        if dot > math.cos(math.radians(34.0)):
            return None

    na, nb = len(cand.pts), len(other.pts)
    crossings: List[Tuple[float, float]] = []

    # 1) 精确线段相交检测与交角检验（跳过共享起终点的首尾端点相接处，该处已由上方离入角校验）
    for i in range(na - 1):
        ta = (i + 0.5) / float(na - 1)
        a1, a2 = cand.pts[i], cand.pts[i + 1]
        ua = cand.tangents[i]
        for j in range(nb - 1):
            if (cand.end_btn == other.start_btn and i >= na - 2 and j <= 1) or (
                cand.start_btn == other.end_btn and i <= 1 and j >= nb - 2
            ):
                continue
            tb = (j + 0.5) / float(nb - 1)
            b1, b2 = other.pts[j], other.pts[j + 1]
            hit = _segments_intersect(a1, a2, b1, b2)
            if hit is not None:
                if ta < 0.08 or ta > 0.92 or tb < 0.08 or tb > 0.92:
                    return None
                ub = other.tangents[j]
                dot = abs(ua[0] * ub[0] + ua[1] * ub[1])
                if dot > cos_limit:
                    return None
                if not any(math.hypot(hit[0] - cx, hit[1] - cy) < 0.08 for cx, cy in crossings):
                    crossings.append(hit)

    # 2) 防近距离并行粘连（中段不允许几乎平行地紧挨着走）
    for i in range(2, na - 2):
        px, py = cand.pts[i]
        ua = cand.tangents[i]
        for j in range(2, nb - 2):
            qx, qy = other.pts[j]
            if abs(px - qx) > 0.09 or abs(py - qy) > 0.09:
                continue
            if math.hypot(px - qx, py - qy) < 0.085:
                ub = other.tangents[j]
                dot = abs(ua[0] * ub[0] + ua[1] * ub[1])
                if dot > cos_limit:
                    return None

    return crossings


def _pick_interleaving_endpoints(n_slides: int, rng: random.Random) -> Tuple[List[int], List[int]]:
    """按圆周拓扑生成起终点各不相同的配对：目标滑条横跨圆心，干扰滑条无反向重弦且大比例交错目标弦。"""
    s0 = rng.randrange(8)
    step0 = rng.choice((3, 4, 5))
    e0 = (s0 + step0) % 8

    # 将剩余 6 个按键按目标弦 (s0, e0) 划分为左右两半弧
    side_a: List[int] = []
    side_b: List[int] = []
    cur = (s0 + 1) % 8
    while cur != e0:
        side_a.append(cur)
        cur = (cur + 1) % 8
    cur = (e0 + 1) % 8
    while cur != s0:
        side_b.append(cur)
        cur = (cur + 1) % 8

    rem_starts = [b for b in range(8) if b != s0]
    rem_ends = [b for b in range(8) if b != e0]

    best_pair: Optional[Tuple[int, List[int], List[int]]] = None
    for _ in range(45):
        st_pick = rng.sample(rem_starts, n_slides - 1)
        en_pick = rng.sample(rem_ends, n_slides - 1)
        for _fix in range(10):
            if all(st_pick[i] != en_pick[i] for i in range(n_slides - 1)):
                break
            rng.shuffle(en_pick)
        if any(st_pick[i] == en_pick[i] for i in range(n_slides - 1)):
            continue
        all_pairs = [(s0, e0)] + list(zip(st_pick, en_pick))
        # 严格禁止两滑条互为反向同弦 (a->b 与 b->a)，杜绝迎头贴合
        pair_set = set(all_pairs)
        if any((e_b, s_b) in pair_set for s_b, e_b in all_pairs):
            continue

        interleaves = sum(
            1 for s_b, e_b in zip(st_pick, en_pick)
            if (s_b in side_a and e_b in side_b) or (s_b in side_b and e_b in side_a)
        )
        short_pen = sum(1 for s_b, e_b in zip(st_pick, en_pick) if min((e_b - s_b) % 8, (s_b - e_b) % 8) < 2)
        score = interleaves * 4 - short_pen * 3
        if best_pair is None or score > best_pair[0]:
            best_pair = (score, [s0] + st_pick, [e0] + en_pick)
            if interleaves >= min(n_slides - 1, 4) and short_pen == 0:
                break

    if best_pair is not None:
        return best_pair[1], best_pair[2]
    # 无反向重弦保底排列（固定平移 +3 环绕，绝对无自环无 2-cycle）
    starts = [(s0 + k) % 8 for k in range(n_slides)]
    ends = [(b + 3) % 8 for b in starts]
    return starts, ends


def _plan_slide_trace(
    level: str,
    rng: random.Random,
) -> Tuple[List[_TraceSlide], str, str, List[_NoteItem]]:
    """生成单大圆盘交叉滑条追踪题盘，返回 (slides, slide_color, target_star_kind, ambient_notes)。"""
    n_slides, min_target_crossings, complexity = _SLIDE_TRACE_SPECS[level]
    slide_color = rng.choice(('normal', 'each'))
    if level == 'easy':
        target_star_kind = rng.choice(('ex_star', 'double_star', 'break_star'))
    else:
        target_star_kind = rng.choice(('ex_star', 'double_star'))

    best_layout: Optional[Tuple[int, List[_TraceSlide]]] = None

    for _attempt in range(28):
        starts, ends = _pick_interleaving_endpoints(n_slides, rng)

        # 构造目标滑条（高难度偏向舒展的 S 弯，极易产生大角度多次交叉）
        target_slide: Optional[_TraceSlide] = None
        for t_try in range(16):
            cand = _build_candidate_curve(
                starts[0], ends[0], max(2, complexity), rng,
                force_s_wave=(complexity >= 3 and t_try < 10),
            )
            if cand is not None and cand.arc_len >= 1.55:
                cand.is_target = True
                cand.star_kind = target_star_kind
                target_slide = cand
                break
        if target_slide is None:
            continue

        slides: List[_TraceSlide] = [target_slide]
        target_cross_pts: List[Tuple[float, float]] = []
        all_cross_pts: List[Tuple[float, float]] = []
        failed = False

        for idx in range(1, n_slides):
            best_cand: Optional[Tuple[int, _TraceSlide, List[Tuple[float, float]], List[Tuple[float, float]]]] = None
            need_more_target = len(target_cross_pts) < min_target_crossings

            for _try in range(24):
                cand = _build_candidate_curve(starts[idx], ends[idx], complexity, rng)
                if cand is None:
                    continue
                valid = True
                new_t_hits: List[Tuple[float, float]] = []
                new_all_hits: List[Tuple[float, float]] = []
                for existing in slides:
                    # 目标滑条的每一处交叉严格 >= 32°；干扰间保持 >= 24° 防粘连
                    req_deg = 32.0 if existing.is_target else 24.0
                    hits = _validate_pair_and_count_crossings(cand, existing, min_cross_deg=req_deg)
                    if hits is None:
                        valid = False
                        break
                    for hx, hy in hits:
                        # 目标滑条上的交点保持 >= 0.12 间距，避免交叉扎堆影响人类目视追踪
                        if existing.is_target:
                            if any(math.hypot(hx - ax, hy - ay) < 0.12 for ax, ay in target_cross_pts) or any(
                                math.hypot(hx - ax, hy - ay) < 0.12 for ax, ay in new_t_hits
                            ):
                                valid = False
                                break
                            new_t_hits.append((hx, hy))
                        else:
                            if any(math.hypot(hx - ax, hy - ay) < 0.06 for ax, ay in target_cross_pts):
                                valid = False
                                break
                        new_all_hits.append((hx, hy))
                    if not valid:
                        break
                if not valid:
                    continue

                score = len(new_t_hits) * (16 if need_more_target else 5) + len(new_all_hits) * 2
                if best_cand is None or score > best_cand[0]:
                    best_cand = (score, cand, new_t_hits, new_all_hits)
                    if len(new_t_hits) >= (2 if (complexity >= 3 and need_more_target) else 1) and score >= 16:
                        break

            if best_cand is None:
                failed = True
                break
            _, chosen_slide, new_t, new_a = best_cand
            slides.append(chosen_slide)
            target_cross_pts.extend(new_t)
            all_cross_pts.extend(new_a)

        if failed:
            continue

        t_cross = len(target_cross_pts)
        if best_layout is None or t_cross > best_layout[0]:
            best_layout = (t_cross, slides)
        if t_cross >= min_target_crossings:
            break

    if best_layout is None:
        # 几何对称保底交错布局（+3 弦旋转对称，任意两弦交叉角均 >= 45°，绝不粘连）
        rot = rng.randrange(8)
        slides = []
        for idx in range(n_slides):
            s_b = (rot + idx) % 8
            e_b = (s_b + 3) % 8
            p0, p3 = _unit_btn_pos(s_b), _unit_btn_pos(e_b)
            c1 = (p0[0] * 0.55, p0[1] * 0.55)
            c2 = (p3[0] * 0.55, p3[1] * 0.55)
            raw = _sample_cubic_bezier(p0, c1, c2, p3, steps=40)
            pts, tangs, alen = _resample_uniform(raw, step=0.095)
            slides.append(_TraceSlide(
                start_btn=s_b, end_btn=e_b, p0=p0, c1=c1, c2=c2, p3=p3,
                pts=pts, tangents=tangs, arc_len=alen,
                is_target=(idx == 0),
                star_kind=target_star_kind if idx == 0 else 'normal',
            ))
    else:
        slides = best_layout[1]

    # 在安全空白处点缀 1~2 枚普通飞行 Tap / 蓝 Touch 增添实机谱面感（绝不遮挡任何滑条箭头或星星）
    ambient_notes: List[_NoteItem] = []
    occupied_btns = {sl.start_btn for sl in slides} | {sl.end_btn for sl in slides}
    all_curve_pts = [pt for sl in slides for pt in sl.pts]

    def _clear_of_curves(px: float, py: float, min_d: float) -> bool:
        for cx, cy in all_curve_pts:
            if math.hypot(px - cx, py - cy) < min_d:
                return False
        return True

    if _clear_of_curves(0.0, 0.0, 0.30):
        ambient_notes.append(_NoteItem(category='touch', variant='cyan', touch_slot=None))
    else:
        cand_slots = list(range(8))
        rng.shuffle(cand_slots)
        for k in cand_slots:
            ux, uy = _unit_btn_pos(k)
            if _clear_of_curves(ux * 0.44, uy * 0.44, 0.28):
                ambient_notes.append(_NoteItem(category='touch', variant='cyan', touch_slot=k))
                break

    # 尝试在未占用的按钮轨道放 1~2 枚普通飞行 Tap（同时与已放置的空地 Touch 保持 >= 0.42 安全间距）
    touch_pos: Optional[Tuple[float, float]] = None
    for amb in ambient_notes:
        if amb.category == 'touch':
            if amb.touch_slot is None:
                touch_pos = (0.0, 0.0)
            else:
                tx, ty = _unit_btn_pos(amb.touch_slot)
                touch_pos = (tx * 0.44, ty * 0.44)

    free_tap_btns = [b for b in range(8) if b not in occupied_btns]
    rng.shuffle(free_tap_btns)
    for b in free_tap_btns:
        if len(ambient_notes) >= 2:
            break
        ux, uy = _unit_btn_pos(b)
        for _ in range(6):
            r_try = rng.uniform(0.64, 0.90)
            px, py = ux * r_try, uy * r_try
            if touch_pos is not None and math.hypot(px - touch_pos[0], py - touch_pos[1]) < 0.42:
                continue
            if _clear_of_curves(px, py, 0.24):
                ambient_notes.append(_NoteItem(category='tap', variant='pink', btn=b, approach_r=r_try))
                break

    return slides, slide_color, target_star_kind, ambient_notes


def _draw_trace_slide_arrows(
    canvas: Image.Image,
    cx: float,
    cy: float,
    ring_r: float,
    slide: _TraceSlide,
    slide_color: str,
) -> None:
    """用高精度贝塞尔采样沿等弧长均匀绘制精准校准方向的官方 Slide 箭头。"""
    fname, fallback_rgb = (
        ('Slide_Each_00.png', (252, 224, 38))
        if slide_color == 'each'
        else ('Slide_00.png', (24, 218, 255))
    )
    raw_arrow = _get_note_sprite(fname, lambda: _fallback_slide_arrow(fallback_rgb))
    arrow_h = max(20, int(round(ring_r * 0.142)))
    arrow_w = max(14, int(round(arrow_h * raw_arrow.width / max(1, raw_arrow.height))))
    arrow = raw_arrow.resize((arrow_w, arrow_h), Image.Resampling.LANCZOS)

    shadow = Image.new('RGBA', arrow.size, (6, 10, 22, 255))
    shadow.putalpha(arrow.getchannel('A').point(lambda v: int(v * 0.58)))

    # 渲染时使用 96 段高精度贝塞尔采样，切线平滑度满分
    dense_pts = _sample_cubic_bezier(slide.p0, slide.c1, slide.c2, slide.p3, steps=96)
    cum = [0.0]
    for i in range(1, len(dense_pts)):
        cum.append(cum[-1] + math.hypot(dense_pts[i][0] - dense_pts[i - 1][0], dense_pts[i][1] - dense_pts[i - 1][1]))
    total_u = cum[-1]
    if total_u < 0.35:
        return

    s_start = 0.15
    s_end = max(s_start + 0.12, total_u - 0.09)
    span = s_end - s_start
    step_u = 0.148
    count = max(5, int(round(span / step_u)) + 1)

    def _pt_at(sv: float) -> Tuple[float, float]:
        sv = max(0.0, min(total_u, sv))
        lo, hi = 0, len(cum) - 2
        while lo < hi:
            mid = (lo + hi) // 2
            if cum[mid + 1] < sv:
                lo = mid + 1
            else:
                hi = mid
        seg = cum[lo + 1] - cum[lo]
        frac = 0.0 if seg < 1e-9 else (sv - cum[lo]) / seg
        return (
            dense_pts[lo][0] + (dense_pts[lo + 1][0] - dense_pts[lo][0]) * frac,
            dense_pts[lo][1] + (dense_pts[lo + 1][1] - dense_pts[lo][1]) * frac,
        )

    # 底层极柔和的同色滑轨光带（帮助人眼在密集交叉处顺滑追踪连贯箭头流，但全同色不给 AI 任何提示）
    ribbon = Image.new('RGBA', canvas.size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(ribbon)
    ribbon_pts = [
        (cx + _pt_at(s_start + span * (k / 48.0))[0] * ring_r, cy + _pt_at(s_start + span * (k / 48.0))[1] * ring_r)
        for k in range(49)
    ]
    ribbon_rgba = (255, 224, 60, 72) if slide_color == 'each' else (48, 224, 255, 72)
    rd.line(ribbon_pts, fill=(8, 16, 30, 88), width=max(8, int(round(ring_r * 0.042))), joint='curve')
    rd.line(ribbon_pts, fill=ribbon_rgba, width=max(5, int(round(ring_r * 0.024))), joint='curve')
    canvas.alpha_composite(ribbon)

    for idx in range(count - 1, -1, -1):
        s_pos = s_start + span * (idx / float(max(1, count - 1)))
        ux, uy = _pt_at(s_pos)
        p1 = _pt_at(s_pos - 0.015)
        p2 = _pt_at(s_pos + 0.025)
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        dir_deg = math.degrees(math.atan2(dy, dx))
        pil_rot = 180.0 - dir_deg
        px = cx + ux * ring_r
        py = cy + uy * ring_r
        rot_sh = _rotate_sprite(shadow, pil_rot)
        rot_ar = _rotate_sprite(arrow, pil_rot)
        _paste_centered(canvas, rot_sh, px + 2.0, py + 3.0)
        _paste_centered(canvas, rot_ar, px, py)


def _render_slide_trace_image(
    level: str,
    slides: Sequence[_TraceSlide],
    slide_color: str,
    target_star_kind: str,
    ambient_notes: Sequence[_NoteItem],
    cover_path: Optional[Path],
    rng: random.Random,
) -> bytes:
    """渲染 520×596 单大号高清舞萌机台圆盘「交叉滑条追踪」验证码图片。"""
    _, _, _, _, accent_rgb, _, _ = _LEVEL_SPECS[level]
    width = 520
    header_h = 94
    pad_x = 22
    pad_bottom = 22
    card_size = width - pad_x * 2  # 476 × 476
    height = header_h + card_size + pad_bottom  # 592

    canvas = _draw_gradient_background(width, height).convert('RGBA')
    draw = ImageDraw.Draw(canvas)

    # ---------------- 顶部标题卡片条 ----------------
    header_top = 12
    header_bot = header_h - 10
    draw.rounded_rectangle(
        [pad_x, header_top, width - pad_x, header_bot],
        radius=14,
        fill=(255, 255, 255, 248),
        outline=(212, 224, 242, 255),
        width=2,
    )

    mascot_max_h = (header_bot - header_top) - 10
    mascot_max_w = 54
    mascot = _pick_header_mascot(rng, mascot_max_w, mascot_max_h)
    right_reserve = 14
    if mascot is not None:
        mx = (width - pad_x) - 10 - mascot.width
        my = header_top + ((header_bot - header_top) - mascot.height) // 2
        m_shadow = Image.new('RGBA', mascot.size, (42, 58, 92, 255))
        m_shadow.putalpha(mascot.getchannel('A').point(lambda v: int(v * 0.22)))
        m_shadow = m_shadow.filter(ImageFilter.GaussianBlur(radius=1.5))
        canvas.alpha_composite(m_shadow, (mx + 1, my + 2))
        canvas.alpha_composite(mascot, (mx, my))
        right_reserve = mascot.width + 20

    # 难度胶囊
    tag_text = DIFFICULTY_LABELS[level]
    tag_font = _load_font('cn', 16)
    tb = draw.textbbox((0, 0), tag_text, font=tag_font)
    tag_w = (tb[2] - tb[0]) + 20
    tag_h = 26
    tag_x0 = pad_x + 12
    tag_y0 = 23
    draw.rounded_rectangle([tag_x0, tag_y0, tag_x0 + tag_w, tag_y0 + tag_h], radius=13, fill=accent_rgb)
    draw.text(
        (tag_x0 + (tag_w - (tb[2] - tb[0])) / 2.0 - tb[0], tag_y0 + (tag_h - (tb[3] - tb[1])) / 2.0 - tb[1]),
        tag_text,
        fill=(255, 255, 255),
        font=tag_font,
    )

    # 主标题（零颜色/零形状剧透）
    _, title_segments, _ = _TRACE_STAR_META[target_star_kind]
    full_title = ''.join(seg for seg, _ in title_segments)
    title_x = tag_x0 + tag_w + 8
    avail_title_w = (width - pad_x - right_reserve) - title_x
    title_size = 20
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

    subtitle = '顺着目标星星的箭头方向追踪，回复终点按键编号（1~8）'
    sub_size = 13
    sub_font = _load_font('cn', sub_size)
    avail_sub_w = (width - pad_x - right_reserve) - (pad_x + 12)
    while sub_size > 10 and draw.textbbox((0, 0), subtitle, font=sub_font)[2] > avail_sub_w:
        sub_size -= 1
        sub_font = _load_font('cn', sub_size)
    stb = draw.textbbox((0, 0), subtitle, font=sub_font)
    draw.text((pad_x + 12, 58 - stb[1]), subtitle, fill=(92, 106, 134), font=sub_font)

    # ---------------- 主卡片容器 ----------------
    cx0, cy0 = pad_x, header_h
    cx1, cy1 = cx0 + card_size, cy0 + card_size
    draw.rounded_rectangle([cx0 + 2, cy0 + 4, cx1 + 2, cy1 + 4], radius=18, fill=(182, 198, 224, 98))
    draw.rounded_rectangle([cx0, cy0, cx1, cy1], radius=18, fill=(255, 255, 255, 255), outline=(214, 225, 242, 255), width=2)

    # ---------------- 2× 超采样大号舞萌机台屏幕 + 外圈 1~8 按键徽章 ----------------
    s2 = card_size * 2  # 952 × 952
    stage = Image.new('RGBA', (s2, s2), (0, 0, 0, 0))
    scx = scy = s2 / 2.0

    # 圆盘直径占卡片 82%（留足外圈空间给 8 个清晰 1~8 按键编号徽章）
    disc_d2 = int(round(s2 * 0.80))
    disc_r2 = disc_d2 / 2.0
    ring_r2 = (disc_r2 - 6.0) * 0.84

    # 柔和圆盘底影
    sh_layer = Image.new('RGBA', (s2, s2), (0, 0, 0, 0))
    shd = ImageDraw.Draw(sh_layer)
    shd.ellipse(
        [scx - disc_r2 + 4, scy - disc_r2 + 8, scx + disc_r2 + 4, scy + disc_r2 + 8],
        fill=(136, 158, 194, 118),
    )
    sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=9.0))
    stage.alpha_composite(sh_layer)

    # 42~48% 实机亮度曲绘 + 斜向玻璃微反光圆盘
    disc_bg = _make_disc_background(disc_d2, cover_path, rng, brightness_range=(0.42, 0.48), ring_ratio=0.84)
    # 绘制 2× 定制大盘判定环（带外指刻度线，精准呼应外圈 1~8 按键）
    dd = ImageDraw.Draw(disc_bg)
    dc = disc_d2 / 2.0

    glow_ring = Image.new('RGBA', (disc_d2, disc_d2), (0, 0, 0, 0))
    grd = ImageDraw.Draw(glow_ring)
    grd.ellipse([dc - ring_r2, dc - ring_r2, dc + ring_r2, dc + ring_r2], outline=(195, 228, 255, 130), width=14)
    glow_ring = glow_ring.filter(ImageFilter.GaussianBlur(radius=6.0))
    disc_bg.alpha_composite(glow_ring)

    dd.ellipse([dc - ring_r2, dc - ring_r2, dc + ring_r2, dc + ring_r2], outline=(238, 246, 255, 225), width=6)
    dd.ellipse([dc - ring_r2 * 0.48, dc - ring_r2 * 0.48, dc + ring_r2 * 0.48, dc + ring_r2 * 0.48],
               outline=(195, 218, 245, 42), width=3)

    # 8 个按键判定点 + 短刻度指引线
    dot_r = 9.0
    for k in range(8):
        ang = math.radians(_BUTTON_ANGLES_DEG[k])
        bx, by = dc + ring_r2 * math.cos(ang), dc + ring_r2 * math.sin(ang)
        ox, oy = dc + (disc_r2 - 12.0) * math.cos(ang), dc + (disc_r2 - 12.0) * math.sin(ang)
        dd.line([(bx, by), (ox, oy)], fill=(235, 245, 255, 145), width=4)
        dd.ellipse([bx - dot_r - 3, by - dot_r - 3, bx + dot_r + 3, by + dot_r + 3], fill=(16, 26, 46, 225))
        dd.ellipse([bx - dot_r, by - dot_r, bx + dot_r, by + dot_r], fill=(248, 252, 255, 250))

    # 1) 点缀用安全空地 Touch / Tap（底层不压滑条箭头）
    for amb in ambient_notes:
        if amb.category == 'touch':
            sp = _build_touch_sprite('cyan', int(round(ring_r2 * 0.34)))
            if amb.touch_slot is None:
                ax, ay = dc, dc
            else:
                ax, ay = _button_pos(dc, dc, ring_r2 * 0.44, amb.touch_slot)
            _paste_centered(disc_bg, sp, ax, ay)
        elif amb.category == 'tap':
            raw_t = _get_note_sprite('Tap_00.png', lambda: _fallback_tap((244, 78, 154)))
            t_sz = int(round(ring_r2 * 0.22))
            sp = _add_note_shadow(_scale_to_max(raw_t, t_sz))
            ax, ay = _button_pos(dc, dc, ring_r2 * amb.approach_r, amb.btn)
            _paste_centered(disc_bg, sp, ax, ay)

    # 2) 随机绘制顺序渲染全部同色交叉滑条（目标滑条不偏袒视觉层级）
    draw_order = list(slides)
    rng.shuffle(draw_order)
    for sl in draw_order:
        _draw_trace_slide_arrows(disc_bg, dc, dc, ring_r2, sl, slide_color)

    # 3) 绘制全部起点星星（干扰全为普通单层同色星，唯一目标为保护套星/双星/绝赞星）
    star_sz = max(36, int(round(ring_r2 * 0.28)))
    double_star_sz = max(40, int(round(ring_r2 * 0.31)))

    for sl in draw_order:
        if sl.star_kind == 'break_star':
            raw_s = _get_note_sprite('BreakStar_00.png', lambda: _fallback_star((255, 92, 28), double=False))
            sp = _add_note_shadow(_scale_to_max(raw_s, star_sz))
        elif sl.star_kind == 'double_star':
            if slide_color == 'each':
                raw_s = _get_note_sprite('Star_Each_Double_00.png', lambda: _fallback_star((252, 214, 42), double=True))
            else:
                raw_s = _get_note_sprite('Star_Double_00.png', lambda: _fallback_star((36, 198, 255), double=True))
            sp = _add_note_shadow(_scale_to_max(raw_s, double_star_sz))
        elif sl.star_kind == 'ex_star':
            if slide_color == 'each':
                raw_s = _get_note_sprite('Star_Each_00.png', lambda: _fallback_star((252, 214, 42), double=False))
            else:
                raw_s = _get_note_sprite('Star_00.png', lambda: _fallback_star((36, 198, 255), double=False))
            sp = _compose_ex_sprite(_scale_to_max(raw_s, star_sz), 'Star_Ex_00.png')
        else:
            if slide_color == 'each':
                raw_s = _get_note_sprite('Star_Each_00.png', lambda: _fallback_star((252, 214, 42), double=False))
            else:
                raw_s = _get_note_sprite('Star_00.png', lambda: _fallback_star((36, 198, 255), double=False))
            sp = _add_note_shadow(_scale_to_max(raw_s, star_sz))

        sp = _rotate_sprite(sp, rng.uniform(-16.0, 16.0))
        sx, sy = _button_pos(dc, dc, ring_r2 * 0.99, sl.start_btn)
        _paste_centered(disc_bg, sp, sx, sy)

    # 重描最外圈白边机身环
    final_mask = Image.new('L', (disc_d2, disc_d2), 0)
    fmd = ImageDraw.Draw(final_mask)
    fmd.ellipse([4, 4, disc_d2 - 4, disc_d2 - 4], fill=255)
    clipped = Image.new('RGBA', (disc_d2, disc_d2), (0, 0, 0, 0))
    clipped.paste(disc_bg, (0, 0), final_mask)
    cd = ImageDraw.Draw(clipped)
    cd.ellipse([6, 6, disc_d2 - 6, disc_d2 - 6], outline=(255, 255, 255, 250), width=10)
    cd.ellipse([3, 3, disc_d2 - 3, disc_d2 - 3], outline=(170, 196, 228, 230), width=4)

    off = (s2 - disc_d2) // 2
    stage.alpha_composite(clipped, (off, off))

    # 4) 外圈 8 个标准舞萌按键圆形编号徽章 1~8（高对比度、正立、绝不裁切）
    sd = ImageDraw.Draw(stage)
    badge_orbit_r = disc_r2 + 40.0
    badge_r2 = 34
    badge_font2 = _load_font('num', 40)
    for k in range(8):
        ang = math.radians(_BUTTON_ANGLES_DEG[k])
        bx = int(round(scx + badge_orbit_r * math.cos(ang)))
        by = int(round(scy + badge_orbit_r * math.sin(ang)))
        # 柔和投影 + 白边 + 深海蓝底
        sd.ellipse([bx - badge_r2 - 3, by - badge_r2 - 1, bx + badge_r2 + 3, by + badge_r2 + 5], fill=(142, 162, 196, 120))
        sd.ellipse([bx - badge_r2 - 4, by - badge_r2 - 4, bx + badge_r2 + 4, by + badge_r2 + 4], fill=(255, 255, 255, 255))
        sd.ellipse([bx - badge_r2, by - badge_r2, bx + badge_r2, by + badge_r2], fill=(32, 50, 96, 255))
        lbl = str(k + 1)
        lb = sd.textbbox((0, 0), lbl, font=badge_font2)
        tx = bx - (lb[2] - lb[0]) / 2.0 - lb[0]
        ty = by - (lb[3] - lb[1]) / 2.0 - lb[1]
        sd.text((tx, ty), lbl, fill=(255, 255, 255, 255), font=badge_font2)

    stage_1x = stage.resize((card_size, card_size), Image.Resampling.LANCZOS)
    canvas.alpha_composite(stage_1x, (cx0, cy0))

    out = io.BytesIO()
    canvas.convert('RGB').save(out, format='PNG', optimize=True)
    return out.getvalue()


def _generate_slide_trace(level: str, rng: random.Random) -> NoteChallenge:
    """生成一道单大圆盘「舞萌交叉滑条追踪」人机验证题。"""
    slides, slide_color, target_star_kind, ambient_notes = _plan_slide_trace(level, rng)
    target_slide = next(sl for sl in slides if sl.is_target)

    all_covers = _list_cover_files()
    cover_path = rng.choice(all_covers) if all_covers else None
    png_bytes = _render_slide_trace_image(level, slides, slide_color, target_star_kind, ambient_notes, cover_path, rng)

    _, _, star_label = _TRACE_STAR_META[target_star_kind]
    answer = str(target_slide.end_btn + 1)
    question = f'请顺着图中【{star_label}】的滑条方向追踪，直接回复终点按键编号（1~8）'
    answer_hint = '回复 1~8 中的一个按键编号'

    return NoteChallenge(
        question=question,
        answer=answer,
        image=png_bytes,
        difficulty=level,
        kind='note',
        mime_type='image/png',
        answer_hint=answer_hint,
        topic='slide_trace',
    )


# ---------------------------------------------------------------- 公开入口

def generate_sync(
    difficulty: str = 'easy',
    *,
    rng: Optional[random.Random] = None,
    topic: Optional[str] = None,
) -> NoteChallenge:
    """同步生成一道舞萌「音符辨识 / 交叉滑条追踪」人机验证题。"""
    level = normalize_difficulty(difficulty)
    r = rng if rng is not None else random.Random()

    chosen_topic = normalize_topic(topic)
    if chosen_topic is None:
        if r.random() < _SLIDE_TRACE_WEIGHT:
            chosen_topic = 'slide_trace'
        else:
            chosen_topic = r.choice(_DIFFICULTY_TOPICS[level])

    if chosen_topic == 'slide_trace':
        return _generate_slide_trace(level, r)

    cols, rows, _, _, _, _, _ = _LEVEL_SPECS[level]
    total = cols * rows
    answer_index = r.randrange(total)

    # 每格抽取互不相同的本地曲绘（避免 AI 跨格聚类）
    all_covers = _list_cover_files()
    if len(all_covers) >= total:
        selected_covers: List[Optional[Path]] = list(r.sample(all_covers, total))
    elif all_covers:
        selected_covers = [r.choice(all_covers) for _ in range(total)]
    else:
        selected_covers = [None] * total

    cell_plans = _plan_puzzle_cells(chosen_topic, level, answer_index, total, r)

    png_bytes = _render_grid_image(level, chosen_topic, cell_plans, selected_covers, r)

    _short_name, _segments, question_core = _TOPIC_META[chosen_topic]
    question = f'请找出图中唯一{question_core}的那一格，直接回复编号（1~{total}）'
    answer = str(answer_index + 1)
    answer_hint = f'回复 1~{total} 中的一个数字'

    return NoteChallenge(
        question=question,
        answer=answer,
        image=png_bytes,
        difficulty=level,
        kind='note',
        mime_type='image/png',
        answer_hint=answer_hint,
        topic=chosen_topic,
    )


async def generate(difficulty: str = 'easy', *, topic: Optional[str] = None) -> NoteChallenge:
    """异步生成一道舞萌「音符辨识」人机验证题（在工作线程渲染，不阻塞事件循环）。"""
    return await asyncio.to_thread(generate_sync, difficulty, topic=topic)
