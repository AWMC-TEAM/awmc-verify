"""舞萌曲绘 / 贴图「镜像找不同」（Mirror Odd-One-Out）图形人机验证。

核心机制：
- 在网格中展示同一张高不对称度的舞萌素材（贴图 / 曲绘 / 头像 / 兜底矢量），
  其中恰有 1 格经过水平镜像翻转，其余格均为正向（按难度施加不同旋转/微调）。
- 三层混合素材池（按约 45% 内置 ui.wmc.pub 舞萌贴图 + 40% 本地舞萌曲绘 + 15% 本地舞萌头像
  混合抽选），某源不可用时自动平滑降级；极端无素材环境下回退到内置 6 种高不对称手性矢量图，
  保证 100% 永不失败。
- 曲绘与头像在抽选时执行 NumPy 实时不对称度与旋转手性校验，并做轻量内存缓存，避免抽到对称图。
- 四档难度：
  - easy  ：2×2（4 格，同角度 0°）
  - medium：2×3（6 格，正交旋转加每格 ±5° 微调）
  - hard  ：3×3（9 格，按 15° 分区随机旋转，区内独立微调）
  - devil ：3×4（12 格，任意角度旋转 + 极轻微缩放/亮度变化防简单像素哈希比对）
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
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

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
SOURCES: Tuple[str, ...] = ('sprite', 'cover', 'icon', 'vector')

# 混合素材默认抽选权重：优先舞萌常见曲绘（95%），少量搭配精选贴图（5%）
_SOURCE_WEIGHTS: Dict[str, float] = {
    'cover': 0.95,
    'sprite': 0.05,
}
_COMMON_COVER_GENRES = frozenset({
    '舞萌',
    'niconico & VOCALOID',
    '流行&动漫',
    '东方Project',
    '音击&中二节奏',
})
_PREFERRED_COVERS_CACHE: Dict[Path, List[Path]] = {}

# 难度配置：(cols, rows, cell_size, gap, badge_accent_rgb, subtitle_with_notes, subtitle_no_notes)
_LEVEL_SPECS: Dict[str, Tuple[int, int, int, int, Tuple[int, int, int], str, str]] = {
    'easy': (
        2, 2, 224, 16, (34, 168, 108),
        '忽略外圈音符，找出唯一左右镜像翻转的{subject}（回复 1~4）',
        '所有{subject}角度相同，找出唯一左右镜像翻转的一格（回复 1~4）',
    ),
    'medium': (
        3, 2, 198, 14, (36, 132, 226),
        '忽略外圈音符与旋转，找出唯一左右镜像翻转的{subject}（回复 1~6）',
        '忽略旋转角度与微弱缩放，找出唯一左右镜像翻转的{subject}（回复 1~6）',
    ),
    'hard': (
        3, 3, 184, 14, (232, 126, 28),
        '忽略外圈音符与旋转，找出唯一左右镜像翻转的{subject}（回复 1~9）',
        '忽略任意旋转角度，找出唯一左右镜像翻转的{subject}（回复 1~9）',
    ),
    'devil': (
        4, 3, 170, 12, (196, 52, 122),
        '忽略外圈音符与旋转，找出唯一左右镜像翻转的{subject}（回复 1~12）',
        '忽略旋转角度与微弱缩放，找出唯一左右镜像翻转的{subject}（回复 1~12）',
    ),
}

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_SPRITES_DIR = Path(__file__).resolve().parent / 'assets' / 'captcha_sprites'
_NOTES_DIR = Path(__file__).resolve().parent / 'assets' / 'captcha_notes'
_IMAGE_EXTS = frozenset({'.png', '.jpg', '.jpeg', '.webp'})

# 官方舞萌外圈音符清单：(文件名, 是否按按键径向旋转)
_OUTER_NOTE_FILES: Tuple[Tuple[str, bool], ...] = (
    ('Tap_00.png', False),
    ('Tap_Each_00.png', False),
    ('Break_00.png', False),
    ('Star_00.png', False),
    ('Star_Each_00.png', False),
    ('Star_Pink_00.png', False),
    ('BreakStar_00.png', False),
    ('Hold_00.png', True),
    ('Hold_Each_00.png', True),
    ('BreakHold_00.png', True),
)
# 舞萌标准 8 键方位角（度，数学坐标系：0°=正右，顺时针增加；1号键=22.5°顺时针自12点，即 -67.5°）
_MAIMAI_8_ANGLES: Tuple[float, ...] = tuple(-67.5 + i * 45.0 for i in range(8))

# 轻量内存缓存（线程安全），避免每次出题重复扫描目录或反复读取对称曲绘
_CACHE_LOCK = threading.Lock()
_DIR_FILES_CACHE: Dict[Path, List[Path]] = {}
_VERIFIED_GOOD_CACHE: Dict[str, List[Path]] = {'cover': [], 'icon': []}
_VERIFIED_GOOD_SET: Dict[str, Set[Path]] = {'cover': set(), 'icon': set()}
_VERIFIED_BAD_SET: Dict[str, Set[Path]] = {'cover': set(), 'icon': set()}
_MAX_BAD_CACHE = 4000
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}
_NOTE_ASSETS_CACHE: Optional[List[Tuple[Image.Image, bool]]] = None

# 48×48 圆形遮罩缓存（用于快速不对称度校验）
def _make_circle_mask(size: int, radius: float) -> np.ndarray:
    c = (size - 1) / 2.0
    yy, xx = np.ogrid[:size, :size]
    return ((xx - c) ** 2 + (yy - c) ** 2) <= (radius ** 2)


_EVAL_SIZE = 48
_COVER_EVAL_MASK = _make_circle_mask(_EVAL_SIZE, 22.0)
_ICON_EVAL_MASK = _make_circle_mask(_EVAL_SIZE, 19.0)  # 避开头像最外圈对称花边


@dataclass(frozen=True)
class MirrorChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'mirror'
    mime_type: str = 'image/png'
    answer_hint: str = ''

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


def _static_root() -> Path:
    configured = str(getattr(maiconfig, 'maimaidxpath', '') or '').strip() if maiconfig else ''
    if configured:
        p = Path(configured)
        if p.exists():
            return p
    return _PLUGIN_ROOT / 'static'


def _list_images(directory: Path) -> List[Path]:
    if not directory.is_dir():
        return []
    with _CACHE_LOCK:
        cached = _DIR_FILES_CACHE.get(directory)
        if cached is not None:
            return cached
    files = sorted(
        p for p in directory.iterdir()
        if p.is_file() and not p.name.startswith('.') and p.suffix.lower() in _IMAGE_EXTS
    )
    with _CACHE_LOCK:
        _DIR_FILES_CACHE[directory] = files
    return files


def _load_font(kind: str, size: int) -> ImageFont.ImageFont:
    """加载字体：kind='cn' 优先圆体中文，kind='num' 优先 Torus 数字字体，均带多级回退。"""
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


# ---------------------------------------------------------------- 不对称度实时校验

def evaluate_square_asymmetry(im: Image.Image, *, mode: str = 'cover') -> Tuple[bool, float, float]:
    """用 48×48 NumPy 快速评估方形曲绘/头像的左右不对称度与旋转手性。

    返回 ``(是否合格, lr_mae, min_rot_mae)``。
    """
    mask = _ICON_EVAL_MASK if mode == 'icon' else _COVER_EVAL_MASK
    small = im.convert('RGB').resize((_EVAL_SIZE, _EVAL_SIZE), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.float32) / 255.0

    pixels = arr[mask]
    lum_mean = float(pixels.mean())
    lum_std = float(pixels.mean(axis=1).std())
    # 拒绝过暗、过白或纯色低对比度素材
    if lum_mean < 0.14 or lum_mean > 0.92 or lum_std < 0.12:
        return False, 0.0, 0.0

    mir = arr[:, ::-1, :]
    lr_mae = float(np.abs(arr - mir)[mask].mean())
    # 同时检查 90°/180°/270° 旋转后的镜像相似度，排除对角对称素材
    min_rot_mae = lr_mae
    for k in (1, 2, 3):
        rot_mir = np.rot90(mir, k=k)
        mae = float(np.abs(arr - rot_mir)[mask].mean())
        if mae < min_rot_mae:
            min_rot_mae = mae

    lr_thresh = 0.24 if mode == 'cover' else 0.22
    rot_thresh = 0.20 if mode == 'cover' else 0.18
    passed = (lr_mae >= lr_thresh) and (min_rot_mae >= rot_thresh)
    return passed, lr_mae, min_rot_mae


# ---------------------------------------------------------------- 内置 6 种高清手性矢量兜底素材

def _draw_vector_thumbs_up(s: int) -> Image.Image:
    """1. 强不对称大拇指手套徽章（带袖口扣子与翘起大拇指）。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # 蓝色袖口在左下
    d.rounded_rectangle([int(s * 0.10), int(s * 0.44), int(s * 0.30), int(s * 0.84)],
                        radius=int(s * 0.06), fill=(62, 138, 245, 255), outline=(28, 52, 96, 255), width=max(3, s // 40))
    d.ellipse([int(s * 0.16), int(s * 0.66), int(s * 0.24), int(s * 0.74)], fill=(255, 224, 96, 255))
    # 竖起的大拇指（偏左上方弯曲）
    d.polygon([
        (int(s * 0.30), int(s * 0.48)),
        (int(s * 0.42), int(s * 0.16)),
        (int(s * 0.56), int(s * 0.16)),
        (int(s * 0.55), int(s * 0.42)),
    ], fill=(255, 214, 152, 255))
    d.ellipse([int(s * 0.41), int(s * 0.11), int(s * 0.57), int(s * 0.26)],
              fill=(255, 214, 152, 255), outline=(42, 46, 62, 255), width=max(3, s // 40))
    # 握拳手掌主体（偏右）
    d.rounded_rectangle([int(s * 0.28), int(s * 0.40), int(s * 0.86), int(s * 0.84)],
                        radius=int(s * 0.14), fill=(255, 214, 152, 255), outline=(42, 46, 62, 255), width=max(3, s // 40))
    # 重画拇指轮廓衔接
    d.line([(int(s * 0.30), int(s * 0.46)), (int(s * 0.42), int(s * 0.17))], fill=(42, 46, 62, 255), width=max(3, s // 40))
    d.line([(int(s * 0.56), int(s * 0.19)), (int(s * 0.54), int(s * 0.40))], fill=(42, 46, 62, 255), width=max(3, s // 40))
    # 右侧三道手指缝线
    for fy in (0.53, 0.64, 0.74):
        d.line([(int(s * 0.66), int(s * fy)), (int(s * 0.84), int(s * fy))],
               fill=(176, 122, 74, 255), width=max(2, s // 55))
    return im


def _draw_vector_teapot(s: int) -> Image.Image:
    """2. 带长壶嘴（左）与环形壶把（右）的强手性茶壶。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ow = max(3, s // 38)
    ink = (42, 48, 68, 255)
    # 左侧弯曲壶嘴
    d.polygon([
        (int(s * 0.32), int(s * 0.58)),
        (int(s * 0.12), int(s * 0.36)),
        (int(s * 0.17), int(s * 0.28)),
        (int(s * 0.36), int(s * 0.46)),
    ], fill=(255, 134, 108, 255), outline=ink)
    # 右侧大弯把
    d.arc([int(s * 0.58), int(s * 0.36), int(s * 0.90), int(s * 0.76)],
          start=-85, end=95, fill=(235, 96, 74, 255), width=max(8, s // 14))
    # 壶身
    d.ellipse([int(s * 0.24), int(s * 0.32), int(s * 0.76), int(s * 0.84)],
              fill=(255, 146, 118, 255), outline=ink, width=ow)
    # 壶盖与顶珠
    d.chord([int(s * 0.32), int(s * 0.22), int(s * 0.68), int(s * 0.44)],
            start=180, end=360, fill=(255, 206, 92, 255), outline=ink, width=ow)
    d.ellipse([int(s * 0.45), int(s * 0.15), int(s * 0.55), int(s * 0.25)],
              fill=(255, 224, 118, 255), outline=ink, width=ow)
    # 壶身斜饰纹（增强色彩不对称）
    d.ellipse([int(s * 0.36), int(s * 0.50), int(s * 0.54), int(s * 0.68)],
              fill=(255, 240, 200, 255))
    return im


def _draw_vector_jet(s: int) -> Image.Image:
    """3. 不对称斜翼飞机（单侧副翼 + 偏心尾翼 + 彩条）。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ow = max(3, s // 42)
    ink = (32, 46, 78, 255)
    # 主机翼（长上翼 + 短下翼，强手性）
    d.polygon([
        (int(s * 0.32), int(s * 0.52)),
        (int(s * 0.60), int(s * 0.14)),
        (int(s * 0.72), int(s * 0.18)),
        (int(s * 0.56), int(s * 0.56)),
    ], fill=(82, 168, 255, 255), outline=ink)
    # 机身（指向右上）
    d.polygon([
        (int(s * 0.14), int(s * 0.64)),
        (int(s * 0.86), int(s * 0.34)),
        (int(s * 0.88), int(s * 0.46)),
        (int(s * 0.22), int(s * 0.78)),
    ], fill=(248, 250, 255, 255), outline=ink)
    # 红色高垂尾
    d.polygon([
        (int(s * 0.14), int(s * 0.64)),
        (int(s * 0.10), int(s * 0.34)),
        (int(s * 0.24), int(s * 0.38)),
        (int(s * 0.30), int(s * 0.58)),
    ], fill=(244, 88, 108, 255), outline=ink)
    # 蓝色驾驶舱窗
    d.ellipse([int(s * 0.58), int(s * 0.38), int(s * 0.74), int(s * 0.50)],
              fill=(42, 204, 212, 255), outline=ink, width=ow)
    # 右下橙色小推进翼
    d.polygon([
        (int(s * 0.44), int(s * 0.66)),
        (int(s * 0.66), int(s * 0.84)),
        (int(s * 0.76), int(s * 0.78)),
        (int(s * 0.58), int(s * 0.58)),
    ], fill=(255, 178, 56, 255), outline=ink)
    return im


def _draw_vector_hook_arrow(s: int) -> Image.Image:
    """4. 单边拐弯折钩箭头徽章（J 型拐弯 + 尾端星星，任意旋转均可辨镜像）。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (38, 42, 66, 255)
    # 粗 L/J 型转弯箭杆
    d.polygon([
        (int(s * 0.20), int(s * 0.22)),
        (int(s * 0.38), int(s * 0.22)),
        (int(s * 0.38), int(s * 0.56)),
        (int(s * 0.62), int(s * 0.56)),
        (int(s * 0.62), int(s * 0.40)),
        (int(s * 0.88), int(s * 0.65)),
        (int(s * 0.62), int(s * 0.88)),
        (int(s * 0.62), int(s * 0.73)),
        (int(s * 0.20), int(s * 0.73)),
    ], fill=(64, 198, 142, 255), outline=ink)
    # 顶端亮黄方块饰扣
    d.rounded_rectangle([int(s * 0.16), int(s * 0.14), int(s * 0.42), int(s * 0.30)],
                        radius=int(s * 0.04), fill=(255, 204, 68, 255), outline=ink, width=max(3, s // 42))
    # 右上角的粉色圆点（强化手性参照）
    d.ellipse([int(s * 0.62), int(s * 0.16), int(s * 0.82), int(s * 0.36)],
              fill=(255, 112, 166, 255), outline=ink, width=max(3, s // 42))
    return im


def _draw_vector_music_flag(s: int) -> Image.Image:
    """5. 飘带八分音符旗帜（单侧飘旗 + 斜椭符头）。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (42, 34, 68, 255)
    ow = max(3, s // 38)
    # 音符竖杆
    d.rounded_rectangle([int(s * 0.42), int(s * 0.16), int(s * 0.54), int(s * 0.74)],
                        radius=int(s * 0.04), fill=(138, 92, 246, 255), outline=ink, width=ow)
    # 右侧波浪双飘旗
    d.polygon([
        (int(s * 0.52), int(s * 0.18)),
        (int(s * 0.86), int(s * 0.26)),
        (int(s * 0.74), int(s * 0.40)),
        (int(s * 0.86), int(s * 0.52)),
        (int(s * 0.52), int(s * 0.46)),
    ], fill=(255, 118, 184, 255), outline=ink)
    # 左下饱满符头
    d.ellipse([int(s * 0.18), int(s * 0.58), int(s * 0.56), int(s * 0.86)],
              fill=(138, 92, 246, 255), outline=ink, width=ow)
    d.ellipse([int(s * 0.26), int(s * 0.64), int(s * 0.38), int(s * 0.74)],
              fill=(228, 212, 255, 255))
    return im


def _draw_vector_crescent_star(s: int) -> Image.Image:
    """6. 偏心弯月与大小双星（弯月开口朝右，大星偏右上，小星偏右下）。"""
    im = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    ink = (42, 46, 78, 255)
    # 弯月通过临时遮罩绘制
    moon = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    md = ImageDraw.Draw(moon)
    md.ellipse([int(s * 0.12), int(s * 0.16), int(s * 0.70), int(s * 0.84)],
               fill=(255, 206, 64, 255), outline=ink, width=max(3, s // 40))
    md.ellipse([int(s * 0.34), int(s * 0.14), int(s * 0.86), int(s * 0.76)],
               fill=(0, 0, 0, 0))
    im.alpha_composite(moon)

    def _star(cx: float, cy: float, r_out: float, r_in: float, color: Tuple[int, int, int, int]) -> None:
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            r = r_out if i % 2 == 0 else r_in
            pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
        d.polygon(pts, fill=color, outline=ink)

    _star(s * 0.68, s * 0.34, s * 0.20, s * 0.09, (92, 186, 255, 255))
    _star(s * 0.74, s * 0.72, s * 0.12, s * 0.055, (255, 118, 168, 255))
    return im


_VECTOR_BUILDERS = (
    _draw_vector_thumbs_up,
    _draw_vector_teapot,
    _draw_vector_jet,
    _draw_vector_hook_arrow,
    _draw_vector_music_flag,
    _draw_vector_crescent_star,
)


# ---------------------------------------------------------------- 素材加载与复合加工

def _add_sticker_outline(sprite: Image.Image, pad: int = 5) -> Image.Image:
    """给透明贴图加一圈干净的白色贴纸描边 + 轻微投影，叠在曲绘上清晰醒目。"""
    rgba = sprite.convert('RGBA')
    w, h = rgba.size
    canvas = Image.new('RGBA', (w + pad * 2, h + pad * 2), (0, 0, 0, 0))
    alpha = rgba.getchannel('A')
    expanded = Image.new('L', canvas.size, 0)
    expanded.paste(alpha, (pad, pad))
    # 白色轮廓扩张
    outline_mask = expanded.filter(ImageFilter.MaxFilter(size=pad * 2 + 1))
    shadow_mask = outline_mask.filter(ImageFilter.GaussianBlur(radius=2.2))

    shadow = Image.new('RGBA', canvas.size, (20, 28, 48, 0))
    shadow.putalpha(shadow_mask.point(lambda v: int(v * 0.42)))
    canvas.alpha_composite(shadow, (0, 2))

    white_rim = Image.new('RGBA', canvas.size, (255, 255, 255, 0))
    white_rim.putalpha(outline_mask)
    canvas.alpha_composite(white_rim)
    canvas.alpha_composite(rgba, (pad, pad))
    return canvas


def _pick_header_mascot(rng: random.Random) -> Optional[Image.Image]:
    """从内置贴图库中挑一枚可爱的舞萌角色/熊贴图用于顶部标题栏右侧点缀（避开文字贴纸/徽章/手势）。"""
    sprites = _list_images(_SPRITES_DIR)
    if not sprites:
        return None
    pool = [p for p in sprites if not p.name.startswith(('stamp_', 'badge_', 'hand_'))]
    if not pool:
        return None
    for _ in range(4):
        path = rng.choice(pool)
        try:
            with Image.open(path) as im:
                rgba = im.convert('RGBA')
            bbox = rgba.getbbox()
            if bbox:
                rgba = rgba.crop(bbox)
            return rgba
        except Exception:
            continue
    return None


def _load_note_assets() -> List[Tuple[Image.Image, bool]]:
    """加载并缓存官方舞萌音符贴图；若目录不存在则返回空列表（安静跳过）。"""
    global _NOTE_ASSETS_CACHE
    with _CACHE_LOCK:
        if _NOTE_ASSETS_CACHE is not None:
            return _NOTE_ASSETS_CACHE

    loaded: List[Tuple[Image.Image, bool]] = []
    if _NOTES_DIR.is_dir():
        for fname, is_radial in _OUTER_NOTE_FILES:
            path = _NOTES_DIR / fname
            if not path.is_file():
                continue
            try:
                with Image.open(path) as im:
                    rgba = im.convert('RGBA')
                bbox = rgba.getbbox()
                if bbox:
                    rgba = rgba.crop(bbox)
                loaded.append((rgba, is_radial))
            except Exception:
                continue

    with _CACHE_LOCK:
        _NOTE_ASSETS_CACHE = loaded
    return loaded


def _pick_sprite_asset(rng: random.Random) -> Optional[Tuple[Image.Image, bool]]:
    """返回 (RGBA 贴图, is_circular_photo=False)。"""
    sprites = _list_images(_SPRITES_DIR)
    if not sprites:
        return None
    for _ in range(6):
        path = rng.choice(sprites)
        try:
            with Image.open(path) as im:
                return im.convert('RGBA'), False
        except Exception:
            continue
    return None


def _preferred_cover_files(directory: Path) -> List[Path]:
    """优先筛选舞萌常见/主流曲绘（排除宴谱与冷门占位图），读取 music_data.json 一次并缓存。"""
    with _CACHE_LOCK:
        cached = _PREFERRED_COVERS_CACHE.get(directory)
        if cached is not None:
            return cached

    all_files = _list_images(directory)
    if not all_files:
        return []
    by_stem = {p.stem: p for p in all_files}
    preferred: List[Path] = []
    seen: Set[Path] = set()
    music_file = _static_root() / 'music_data.json'
    if not music_file.is_file():
        music_file = _PLUGIN_ROOT / 'static' / 'music_data.json'
    if music_file.is_file():
        try:
            import json
            raw = json.loads(music_file.read_text(encoding='utf-8'))
            if isinstance(raw, list):
                for song in raw:
                    if not isinstance(song, dict):
                        continue
                    sid_str = str(song.get('id', '')).strip()
                    if not sid_str.isdigit():
                        continue
                    sid = int(sid_str)
                    if sid >= 100000 or str(song.get('type', '')).upper() == 'UTAGE':
                        continue
                    basic = song.get('basic_info') or {}
                    genre = str(basic.get('genre', '') or '')
                    if genre == '宴会場':
                        continue
                    # 优先常见主流曲风（舞萌 / VOCALOID / 流行&动漫 / 东方 / 音击中二）
                    if genre and genre not in _COMMON_COVER_GENRES:
                        continue
                    path = by_stem.get(sid_str) or by_stem.get(str(sid % 10000))
                    if path is not None and path not in seen:
                        seen.add(path)
                        preferred.append(path)
        except Exception:
            preferred = []

    result = preferred if len(preferred) >= 30 else all_files
    with _CACHE_LOCK:
        _PREFERRED_COVERS_CACHE[directory] = result
    return result


def _pick_verified_photo(mode: str, rng: random.Random) -> Optional[Tuple[Image.Image, float]]:
    """从 cover / icon 目录抽取通过不对称度校验的图片，带线程安全内存缓存。"""
    directory = _static_root() / 'mai' / mode
    files = _preferred_cover_files(directory) if mode == 'cover' else _list_images(directory)
    if not files:
        return None

    with _CACHE_LOCK:
        good_list = list(_VERIFIED_GOOD_CACHE[mode])
        bad_set = set(_VERIFIED_BAD_SET[mode])
        good_set = set(_VERIFIED_GOOD_SET[mode])

    # 当缓存池已有足够多的优质素材时，75% 直接命中缓存，25% 探索新图持续丰富缓存池
    if len(good_list) >= 24 and rng.random() < 0.75:
        for _ in range(4):
            path = rng.choice(good_list)
            try:
                with Image.open(path) as im:
                    img = im.convert('RGBA')
                _, lr_mae, _ = evaluate_square_asymmetry(img, mode=mode)
                return img, lr_mae
            except Exception:
                continue

    # 在未淘汰的候选文件中实时抽检（最多尝试 28 次）
    unseen_or_good = [p for p in files if p not in bad_set]
    if not unseen_or_good:
        unseen_or_good = files
    sample_count = min(28, len(unseen_or_good))
    probes = rng.sample(unseen_or_good, sample_count)

    for path in probes:
        try:
            with Image.open(path) as im:
                img = im.convert('RGBA')
            ok, lr_mae, _ = evaluate_square_asymmetry(img, mode=mode)
            if ok:
                with _CACHE_LOCK:
                    if path not in _VERIFIED_GOOD_SET[mode]:
                        _VERIFIED_GOOD_SET[mode].add(path)
                        _VERIFIED_GOOD_CACHE[mode].append(path)
                return img, lr_mae
            else:
                with _CACHE_LOCK:
                    if path not in good_set and len(_VERIFIED_BAD_SET[mode]) < _MAX_BAD_CACHE:
                        _VERIFIED_BAD_SET[mode].add(path)
        except Exception:
            continue

    # 若本轮抽检未命中，回落到已验证通过的缓存池
    if good_list:
        path = rng.choice(good_list)
        try:
            with Image.open(path) as im:
                img = im.convert('RGBA')
            return img, 0.25
        except Exception:
            pass
    return None


def _prepare_circular_disc(photo: Image.Image, diameter: int, *, overlay_sprite: Optional[Image.Image] = None) -> Image.Image:
    """将方形曲绘/头像裁切为超采样正圆唱片样式（含白边+柔和描边，可选叠加贴纸），供无锯齿旋转。"""
    d2 = diameter * 2  # 2x 超采样工作画布
    # 居中裁成正方形
    w, h = photo.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    sq = photo.crop((left, top, left + side, top + side)).convert('RGBA')
    sq = sq.resize((d2, d2), Image.Resampling.LANCZOS)

    # 超采样抗锯齿正圆遮罩（略留 4px 边距给外描边，避免旋转时贴边锯齿）
    margin = 6
    mask = Image.new('L', (d2, d2), 0)
    md = ImageDraw.Draw(mask)
    md.ellipse([margin, margin, d2 - margin, d2 - margin], fill=255)

    disc = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    disc.paste(sq, (0, 0), mask)

    # 细腻白色内环 + 淡蓝外描边，呈现舞萌圆形机台唱片质感
    dd = ImageDraw.Draw(disc)
    dd.ellipse([margin, margin, d2 - margin, d2 - margin], outline=(255, 255, 255, 245), width=8)
    dd.ellipse([margin - 2, margin - 2, d2 - margin + 2, d2 - margin + 2], outline=(182, 200, 228, 220), width=3)

    # 曲绘复合贴纸模式：在圆盘右下内侧贴一枚带白边的强不对称舞萌贴图
    if overlay_sprite is not None:
        sticker_max = int(d2 * 0.40)
        st = overlay_sprite.copy()
        st.thumbnail((sticker_max, sticker_max), Image.Resampling.LANCZOS)
        st = _add_sticker_outline(st, pad=6)
        # 放置在圆盘右下方但完整位于圆内（防止旋转裁切）
        sx = int(d2 * 0.56 - st.width * 0.25)
        sy = int(d2 * 0.56 - st.height * 0.25)
        sx = max(margin + 12, min(d2 - margin - 12 - st.width, sx))
        sy = max(margin + 12, min(d2 - margin - 12 - st.height, sy))
        disc.alpha_composite(st, (sx, sy))

    return disc


def _prepare_sprite_canvas(sprite: Image.Image, diameter: int) -> Image.Image:
    """将透明贴图/矢量缩放并居中放入 2× 正方形画布，确保任意角度旋转永不裁切主体。"""
    d2 = diameter * 2
    rgba = sprite.convert('RGBA')
    bbox = rgba.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    # 旋转最大外接圆限制：主体对角线 <= 0.86 * d2，确保贴在圆形托盘上 360° 都不出界
    diag = math.hypot(rgba.width, rgba.height)
    target_diag = d2 * 0.84
    scale = min(target_diag / max(1.0, diag), (d2 * 0.78) / max(1, max(rgba.width, rgba.height)))
    nw = max(1, int(round(rgba.width * scale)))
    nh = max(1, int(round(rgba.height * scale)))
    resized = rgba.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    canvas.paste(resized, ((d2 - nw) // 2, (d2 - nh) // 2), resized)
    return canvas


def _select_asset(rng: random.Random, source: Optional[str], disc_diameter: int) -> Tuple[Image.Image, bool, str]:
    """按三层混合池策略选取并预处理素材，返回 ``(2x RGBA 画布, is_photo_disc, actual_source)``。"""
    requested = str(source or '').strip().lower() or None
    if requested not in (None, 'sprite', 'cover', 'icon', 'vector'):
        requested = None

    if requested == 'vector':
        builder = rng.choice(_VECTOR_BUILDERS)
        vec = builder(disc_diameter * 2)
        return _prepare_sprite_canvas(vec, disc_diameter), False, 'vector'

    # 决定候选尝试顺序
    order: List[str] = []
    if requested is not None:
        order.append(requested)
    else:
        avail: List[Tuple[str, float]] = []
        if _list_images(_static_root() / 'mai' / 'cover'):
            avail.append(('cover', _SOURCE_WEIGHTS['cover']))
        if _list_images(_SPRITES_DIR):
            avail.append(('sprite', _SOURCE_WEIGHTS['sprite']))
        if not avail and _list_images(_static_root() / 'mai' / 'icon'):
            avail.append(('icon', 1.0))

        while avail:
            total = sum(w for _, w in avail)
            pick_v = rng.uniform(0.0, total)
            acc = 0.0
            chosen_idx = 0
            for idx, (_, w) in enumerate(avail):
                acc += w
                if pick_v <= acc:
                    chosen_idx = idx
                    break
            name, _ = avail.pop(chosen_idx)
            order.append(name)

    # 无论是否指定 source，都把其他可用源作为降级备份（曲绘优先）
    for fallback in ('cover', 'sprite', 'icon'):
        if fallback not in order:
            order.append(fallback)

    for src in order:
        if src == 'sprite':
            picked = _pick_sprite_asset(rng)
            if picked is not None:
                img, _ = picked
                return _prepare_sprite_canvas(img, disc_diameter), False, 'sprite'
        elif src in ('cover', 'icon'):
            picked_photo = _pick_verified_photo(src, rng)
            if picked_photo is not None:
                img, _lr_mae = picked_photo
                # 曲绘圆盘保持主体纯净清晰，外圈由每格独立的舞萌判定环+官方音符装饰
                return _prepare_circular_disc(img, disc_diameter, overlay_sprite=None), True, src

    # 最终兜底：内置程序化高不对称矢量图形（永不失败）
    builder = rng.choice(_VECTOR_BUILDERS)
    vec = builder(disc_diameter * 2)
    return _prepare_sprite_canvas(vec, disc_diameter), False, 'vector'


# ---------------------------------------------------------------- 角度排布与渲染

def _choose_angles(level: str, total: int, rng: random.Random) -> List[float]:
    if level == 'easy':
        return [0.0] * total
    if level == 'medium':
        # 保证 4 种正交角度充分覆盖，不出现全员同一角度
        base = [0, 90, 180, 270]
        angles = list(base)
        while len(angles) < total:
            angles.append(rng.choice(base))
        rng.shuffle(angles)
        return [(a + rng.uniform(-5.0, 5.0)) % 360 for a in angles[:total]]
    # hard / devil：0°~345° 每 15° 一档，尽量分散不扎堆
    all_angles = list(range(0, 360, 15))
    rng.shuffle(all_angles)
    return [(a + rng.uniform(-6.0, 6.0)) % 360 for a in all_angles[:total]]


def _render_cell_subject(
    base_2x: Image.Image,
    target_d: int,
    angle: float,
    *,
    scale_factor: float = 1.0,
    brightness: float = 1.0,
) -> Image.Image:
    """对 2× 素材施加旋转、微缩放与微亮度调整，再 LANCZOS 降采样到 target_d。"""
    work = base_2x
    if angle % 360 != 0:
        work = work.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
    out_size = max(16, int(round(target_d * scale_factor)))
    out = work.resize((out_size, out_size), Image.Resampling.LANCZOS)
    if abs(brightness - 1.0) > 0.005:
        rgb = ImageEnhance.Brightness(out.convert('RGB')).enhance(brightness)
        rgb.putalpha(out.getchannel('A'))
        out = rgb
    return out


def _draw_gradient_background(width: int, height: int) -> Image.Image:
    """绘制柔和明亮的舞萌淡蓝白渐变背景。"""
    top = np.array([242, 247, 255], dtype=np.float32)
    bot = np.array([232, 239, 250], dtype=np.float32)
    t = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    grad = np.clip(top * (1.0 - t) + bot * t, 0, 255).astype(np.uint8)
    arr = np.broadcast_to(grad, (height, width, 3)).copy()
    return Image.fromarray(arr, mode='RGB')


def _draw_number_badge(
    draw: ImageDraw.ImageDraw,
    cx: int,
    cy: int,
    radius: int,
    label: str,
    font: ImageFont.ImageFont,
) -> None:
    """在格子左上角绘制固定正立的高对比度编号徽章。"""
    # 外白环 + 深海蓝底
    draw.ellipse([cx - radius - 2, cy - radius - 2, cx + radius + 2, cy + radius + 2], fill=(255, 255, 255))
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(34, 50, 92))
    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2.0 - bbox[0]
    ty = cy - th / 2.0 - bbox[1]
    draw.text((tx, ty), label, fill=(255, 255, 255), font=font)


def _make_antialiased_tray(
    diameter: int,
    fill: Tuple[int, int, int, int],
    outline: Optional[Tuple[int, int, int, int]] = None,
    outline_width: int = 2,
) -> Image.Image:
    """2× 超采样抗锯齿圆形托盘/底影，消除 1× 椭圆描边锯齿。"""
    pad = 4
    d2 = (diameter + pad * 2) * 2
    img = Image.new('RGBA', (d2, d2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    box = [pad * 2, pad * 2, d2 - pad * 2, d2 - pad * 2]
    if outline is not None:
        d.ellipse(box, fill=fill, outline=outline, width=outline_width * 2)
    else:
        d.ellipse(box, fill=fill)
    return img.resize((diameter + pad * 2, diameter + pad * 2), Image.Resampling.LANCZOS)


def _make_judgment_ring_overlay(disc_d: int) -> Image.Image:
    """2× 超采样绘制极细腻半透明舞萌 8 键判定环与 8 个按键判定点，单次生成供全格复用。"""
    pad = 8
    size = disc_d + pad * 2
    s2 = size * 2
    img = Image.new('RGBA', (s2, s2), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = cy = s2 / 2.0
    ring_r = disc_d * 0.445 * 2.0

    # 极细外暗描边 + 半透明纯白判定环，保证深浅曲绘上都精致清晰
    box = [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r]
    d.ellipse(box, outline=(22, 36, 68, 96), width=5)
    d.ellipse(box, outline=(255, 255, 255, 205), width=3)

    # 8 键标准方位判定点
    dot_r = max(4.0, disc_d * 0.022 * 2.0)
    for deg in _MAIMAI_8_ANGLES:
        rad = math.radians(deg)
        px = cx + ring_r * math.cos(rad)
        py = cy + ring_r * math.sin(rad)
        d.ellipse([px - dot_r - 1.5, py - dot_r - 1.5, px + dot_r + 1.5, py + dot_r + 1.5], fill=(28, 44, 78, 130))
        d.ellipse([px - dot_r, py - dot_r, px + dot_r, py + dot_r], fill=(255, 255, 255, 225))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def _plan_cell_note_slots(total: int, rng: random.Random) -> List[Tuple[int, ...]]:
    """为每个格子分配互不相同的 2~3 个舞萌按键槽位，打破跨格像素聚类。"""
    used: Set[Tuple[int, ...]] = set()
    plans: List[Tuple[int, ...]] = []
    slots = list(range(8))
    for _ in range(total):
        chosen: Optional[Tuple[int, ...]] = None
        for _attempt in range(30):
            k = rng.choice((2, 3))
            cand = tuple(sorted(rng.sample(slots, k)))
            if cand not in used:
                chosen = cand
                break
        if chosen is None:
            chosen = tuple(sorted(rng.sample(slots, rng.choice((2, 3)))))
        used.add(chosen)
        plans.append(chosen)
    return plans


def _overlay_outer_notes(
    canvas: Image.Image,
    cell_cx: float,
    cell_cy: float,
    disc_d: int,
    slot_indices: Sequence[int],
    note_assets: Sequence[Tuple[Image.Image, bool]],
    rng: random.Random,
) -> None:
    """在圆盘外圈判定环上随机按键槽位贴 2~3 枚正向舞萌音符，绝不遮挡中心主体。"""
    if not note_assets or not slot_indices:
        return
    ring_r = disc_d * 0.445
    note_size = max(22, int(round(disc_d * 0.19)))
    hold_size = max(24, int(round(disc_d * 0.21)))

    # 同一格尽量选用不同种类的音符，增强每格独特纹理
    if len(note_assets) >= len(slot_indices):
        picked_notes = rng.sample(list(note_assets), len(slot_indices))
    else:
        picked_notes = [rng.choice(note_assets) for _ in slot_indices]

    for slot_idx, (note_im, is_radial) in zip(slot_indices, picked_notes):
        deg = _MAIMAI_8_ANGLES[slot_idx]
        rad = math.radians(deg)
        nx = cell_cx + ring_r * math.cos(rad)
        ny = cell_cy + ring_r * math.sin(rad)

        im = note_im.copy()
        max_dim = hold_size if is_radial else note_size
        im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        if is_radial:
            # Hold 条沿圆环切线贴合外缘，不向圆心侵入遮挡曲绘主体
            rot_deg = -deg
            im = im.rotate(rot_deg, resample=Image.Resampling.BICUBIC, expand=True)

        px = int(round(nx - im.width / 2.0))
        py = int(round(ny - im.height / 2.0))
        canvas.alpha_composite(im, (px, py))


def _render_grid_image(
    level: str,
    base_2x: Image.Image,
    is_photo_disc: bool,
    answer_index: int,
    angles: Sequence[float],
    rng: random.Random,
) -> Tuple[bytes, bool]:
    cols, rows, cell_size, gap, accent_rgb, sub_with_notes, sub_no_notes = _LEVEL_SPECS[level]
    note_assets = _load_note_assets()
    has_notes = bool(note_assets)
    subject_word = '曲绘' if is_photo_disc else '图案'
    subtitle = (sub_with_notes if has_notes else sub_no_notes).format(subject=subject_word)

    pad_x = 22
    pad_bottom = 20
    header_h = 90

    grid_w = cols * cell_size + (cols - 1) * gap
    grid_h = rows * cell_size + (rows - 1) * gap
    width = grid_w + pad_x * 2
    height = header_h + grid_h + pad_bottom

    canvas = _draw_gradient_background(width, height).convert('RGBA')
    draw = ImageDraw.Draw(canvas)

    # 顶部标题卡片条
    header_box = [pad_x, 12, width - pad_x, header_h - 10]
    draw.rounded_rectangle(header_box, radius=14, fill=(255, 255, 255, 248), outline=(212, 224, 242, 255), width=2)

    # 顶部标题卡片右侧：萌系舞萌角色/熊点缀（预留空间绝不压字）
    mascot = _pick_header_mascot(rng)
    deco_reserve = 0
    if mascot is not None:
        header_inner_h = (header_h - 10) - 12
        max_deco = min(60, header_inner_h - 8)
        deco_im = mascot.copy()
        deco_im.thumbnail((max_deco, max_deco), Image.Resampling.LANCZOS)
        deco_x = (width - pad_x) - deco_im.width - 12
        deco_y = 12 + (header_inner_h - deco_im.height) // 2
        canvas.alpha_composite(deco_im, (deco_x, deco_y))
        deco_reserve = deco_im.width + 20

    # 难度胶囊标签
    tag_text = DIFFICULTY_LABELS[level]
    tag_font = _load_font('cn', 16)
    tb = draw.textbbox((0, 0), tag_text, font=tag_font)
    tag_w = (tb[2] - tb[0]) + 22
    tag_h = 26
    tag_x0 = pad_x + 14
    tag_y0 = 22
    draw.rounded_rectangle([tag_x0, tag_y0, tag_x0 + tag_w, tag_y0 + tag_h], radius=13, fill=accent_rgb)
    draw.text(
        (tag_x0 + (tag_w - (tb[2] - tb[0])) / 2 - tb[0], tag_y0 + (tag_h - (tb[3] - tb[1])) / 2 - tb[1]),
        tag_text,
        fill=(255, 255, 255),
        font=tag_font,
    )

    # 主标题（根据右侧角色点缀留白自动适配字号，绝不压图）
    title_text = '找出唯一【左右镜像翻转】的那一格'
    title_x = tag_x0 + tag_w + 10
    text_right_limit = (width - pad_x - 12) - deco_reserve
    avail_title_w = max(120, text_right_limit - title_x)
    title_size = 21
    title_font = _load_font('cn', title_size)
    while title_size > 13 and draw.textbbox((0, 0), title_text, font=title_font)[2] > avail_title_w:
        title_size -= 1
        title_font = _load_font('cn', title_size)
    ttb = draw.textbbox((0, 0), title_text, font=title_font)
    draw.text(
        (title_x, tag_y0 + (tag_h - (ttb[3] - ttb[1])) / 2 - ttb[1]),
        title_text,
        fill=(26, 36, 62),
        font=title_font,
    )

    # 副标题（留足上下呼吸间距，且不压右侧角色贴图）
    sub_size = 13
    sub_font = _load_font('cn', sub_size)
    avail_sub_w = max(160, text_right_limit - (pad_x + 14))
    while sub_size > 10 and draw.textbbox((0, 0), subtitle, font=sub_font)[2] > avail_sub_w:
        sub_size -= 1
        sub_font = _load_font('cn', sub_size)
    stb = draw.textbbox((0, 0), subtitle, font=sub_font)
    sub_y = 55 - stb[1]
    draw.text((pad_x + 14, sub_y), subtitle, fill=(92, 106, 134), font=sub_font)

    # 准备正向与镜像 2× 素材
    mirrored_2x = ImageOps.mirror(base_2x)
    disc_d = int(cell_size * 0.84)
    tray_pad = (cell_size - disc_d) // 2
    badge_r = 16 if cell_size >= 184 else 15
    badge_font = _load_font('num', 19 if cell_size >= 184 else 17)

    # 给透明贴图挑一组柔和干净的浅色托盘底色（全格统一，防止泄露答案），2× 超采样抗锯齿一次复用
    tray_fill, tray_outline = rng.choice([
        ((244, 248, 255, 255), (206, 222, 246, 255)),
        ((254, 247, 252, 255), (242, 212, 232, 255)),
        ((245, 252, 249, 255), (202, 234, 220, 255)),
        ((255, 250, 242, 255), (244, 224, 194, 255)),
    ])
    if is_photo_disc:
        tray_img = _make_antialiased_tray(disc_d, fill=(168, 184, 212, 108), outline=None)
    else:
        tray_img = _make_antialiased_tray(disc_d, fill=tray_fill, outline=tray_outline, outline_width=2)

    # 舞萌 8 键外圈判定环 + 每格互异音符槽位规划
    ring_overlay = _make_judgment_ring_overlay(disc_d) if has_notes else None
    note_slots_per_cell = _plan_cell_note_slots(cols * rows, rng) if has_notes else []

    min_scale = {'medium': 0.97, 'hard': 0.95, 'devil': 0.92}.get(level, 1.0)
    for idx in range(cols * rows):
        r, c = divmod(idx, cols)
        x0 = pad_x + c * (cell_size + gap)
        y0 = header_h + r * (cell_size + gap)
        x1 = x0 + cell_size
        y1 = y0 + cell_size

        # 卡片柔和阴影 + 圆角白底卡片
        draw.rounded_rectangle([x0 + 2, y0 + 4, x1 + 2, y1 + 4], radius=16, fill=(182, 198, 224, 95))
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(255, 255, 255, 255), outline=(214, 225, 242, 255), width=2)

        # 抗锯齿圆形托盘 / 底影
        tx0 = x0 + tray_pad - 4
        ty0 = y0 + tray_pad - 4
        if is_photo_disc:
            canvas.alpha_composite(tray_img, (tx0 + 2, ty0 + 4))
        else:
            canvas.alpha_composite(tray_img, (tx0, ty0))

        is_answer = (idx == answer_index)
        src_2x = mirrored_2x if is_answer else base_2x
        # 同一题内独立等比缩小，不改变手性，也不放大裁切主体。
        scale_factor = rng.uniform(min_scale, 1.0) if min_scale < 1.0 else 1.0
        brightness = rng.uniform(0.94, 1.06) if level == 'devil' else 1.0

        rendered = _render_cell_subject(
            src_2x,
            disc_d,
            angles[idx],
            scale_factor=scale_factor,
            brightness=brightness,
        )
        jitter_x = rng.randint(-2, 2) if level == 'devil' else 0
        jitter_y = rng.randint(-2, 2) if level == 'devil' else 0
        px = x0 + (cell_size - rendered.width) // 2 + jitter_x
        py = y0 + (cell_size - rendered.height) // 2 + jitter_y
        canvas.alpha_composite(rendered, (px, py))

        # 在旋转/镜像渲染之后叠加正向舞萌外圈判定环 + 每格互不相同的 2~3 枚音符（防 AI 跨格聚类）
        if ring_overlay is not None:
            rx0 = x0 + tray_pad - 8
            ry0 = y0 + tray_pad - 8
            canvas.alpha_composite(ring_overlay, (rx0, ry0))
            _overlay_outer_notes(
                canvas,
                x0 + cell_size / 2.0,
                y0 + cell_size / 2.0,
                disc_d,
                note_slots_per_cell[idx],
                note_assets,
                rng,
            )

        # 左上角固定正立编号圆徽章（始终置顶）
        _draw_number_badge(draw, x0 + badge_r + 8, y0 + badge_r + 8, badge_r, str(idx + 1), badge_font)

    out = io.BytesIO()
    canvas.convert('RGB').save(out, format='PNG', optimize=True)
    return out.getvalue(), has_notes


def generate_sync(
    difficulty: str = 'easy',
    *,
    rng: Optional[random.Random] = None,
    source: Optional[str] = None,
) -> MirrorChallenge:
    """同步生成一道「镜像找不同」人机验证题。"""
    level = normalize_difficulty(difficulty)
    r = rng if rng is not None else random.Random()
    cols, rows, cell_size, _, _, _, _ = _LEVEL_SPECS[level]
    total = cols * rows
    disc_d = int(cell_size * 0.84)

    base_2x, is_photo_disc, _actual_source = _select_asset(r, source, disc_d)
    answer_index = r.randrange(total)
    angles = _choose_angles(level, total, r)
    png_bytes, has_notes = _render_grid_image(level, base_2x, is_photo_disc, answer_index, angles, r)

    answer = str(answer_index + 1)
    subject_word = '曲绘' if is_photo_disc else '图案'
    if level == 'easy':
        ignore_hint = '（忽略外圈音符）' if has_notes else ''
    else:
        ignore_hint = '（忽略外圈音符与旋转）' if has_notes else '（忽略旋转角度）'
    question = f'请找出图中唯一【左右镜像翻转】的{subject_word}{ignore_hint}，直接回复编号（1~{total}）'
    answer_hint = f'回复 1~{total} 中的一个数字'

    return MirrorChallenge(
        question=question,
        answer=answer,
        image=png_bytes,
        difficulty=level,
        kind='mirror',
        mime_type='image/png',
        answer_hint=answer_hint,
    )


async def generate(difficulty: str = 'easy', *, source: Optional[str] = None) -> MirrorChallenge:
    """异步生成一道「镜像找不同」人机验证题（放到工作线程渲染，不阻塞事件循环）。"""
    return await asyncio.to_thread(generate_sync, difficulty, source=source)
