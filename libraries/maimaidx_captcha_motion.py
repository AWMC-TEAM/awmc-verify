"""动态噪点 / 运动视差验证码（Random-Dot Kinematogram / Motion CAPTCHA）。

原理：
- 全图铺满均匀随机的二值高对比噪点格（深炭黑 + 亮白，cell_size = 2~3px），
  前景粗体数字蒙版与背景采用**完全同分布**的独立随机噪点纹理，且蒙版对齐到
  噪点格边界（无描边、无亮度差、无半格切边）。
- 任意单帧截屏与纯均匀随机噪点统计等价，VLM/OCR 看单帧无法读取数字；
- 循环播放 GIF（loop=0）时，前景噪点与背景噪点以不同速度/方向平移，人眼借助
  运动视差在 0.5 秒内即可清晰读出移动显现的数字。

设计为完全独立模块，支持通过 ``importlib`` 脱离 NoneBot 直接加载和测试。
"""
from __future__ import annotations

import asyncio
import base64
import io
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from ..config import maiconfig
except (ImportError, ValueError):  # 独立脚本 / 测试环境
    maiconfig = None

DIFFICULTIES: Tuple[str, ...] = ('easy', 'medium', 'hard', 'devil')
DIFFICULTY_LABELS: Dict[str, str] = {
    'easy': '简单',
    'medium': '中等',
    'hard': '困难',
    'devil': '魔鬼',
}
_DIFFICULTY_ALIASES: Dict[str, str] = {
    '简单': 'easy',
    '中等': 'medium',
    '普通': 'medium',
    '困难': 'hard',
    '难': 'hard',
    '魔鬼': 'devil',
    '地狱': 'devil',
    '恶魔': 'devil',
    'e': 'easy',
    'm': 'medium',
    'h': 'hard',
    'd': 'devil',
    '1': 'easy',
    '2': 'medium',
    '3': 'hard',
    '4': 'devil',
}

# 排除 0 和 1：绝无前导 0，且 2~9 在粗体运动噪点中辨识度最高、不易混淆。
_DIGITS = '23456789'

# 高对比护眼 2 色调色板（柔炭黑 + 柔亮白）：保持约 12.5:1 高对比度让运动轮廓
# 0.3 秒立体浮出，同时降低纯黑纯白高速滚动时的屏幕眩光，且 GIF LZW 体积最小。
_BG_DARK = (28, 32, 40)
_FG_LIGHT = (236, 240, 246)
_PALETTE: List[int] = list(_BG_DARK) + list(_FG_LIGHT) + [0] * (256 * 3 - 6)

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_PROJECT_FONT_NAMES: Tuple[str, ...] = (
    'FOT-NewRodin Pro EB.otf',
    'ResourceHanRoundedCN-Bold.ttf',
    'MapleMono-NF-CN-SemiBold.ttf',
    'FOT-NewRodin Pro B.otf',
)
_SYSTEM_FONT_PATHS: Tuple[str, ...] = (
    '/System/Library/Fonts/Supplemental/Arial Bold.ttf',
    '/System/Library/Fonts/HelveticaNeue.ttc',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',
    '/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf',
)

_FONT_PATH_CACHE: Optional[str] = None
_FONT_PATH_RESOLVED: bool = False
_FONT_CACHE: Dict[Tuple[Optional[str], int], ImageFont.ImageFont] = {}


@dataclass(frozen=True)
class _DifficultySpec:
    name: str
    digits: int
    width: int
    height: int
    cell_size: int
    frames: int
    duration_ms: int
    font_size: int
    tilt_deg: float
    y_offset_px: int
    frame_jitter_px: int
    motion_mode: str


_SPECS: Dict[str, _DifficultySpec] = {
    'easy': _DifficultySpec(
        name='easy',
        digits=3,
        width=300,
        height=120,
        cell_size=3,
        frames=20,
        duration_ms=65,
        font_size=102,
        tilt_deg=0.0,
        y_offset_px=0,
        frame_jitter_px=0,
        motion_mode='static_bg',
    ),
    'medium': _DifficultySpec(
        name='medium',
        digits=4,
        width=340,
        height=124,
        cell_size=3,
        frames=20,
        duration_ms=70,
        font_size=88,
        tilt_deg=0.0,
        y_offset_px=0,
        frame_jitter_px=0,
        motion_mode='opposite_h',
    ),
    'hard': _DifficultySpec(
        name='hard',
        digits=4,
        width=340,
        height=124,
        cell_size=2,
        frames=22,
        duration_ms=70,
        font_size=84,
        tilt_deg=5.0,
        y_offset_px=5,
        frame_jitter_px=0,
        motion_mode='orthogonal',
    ),
    'devil': _DifficultySpec(
        name='devil',
        digits=5,
        width=380,
        height=128,
        cell_size=2,
        frames=24,
        duration_ms=65,
        font_size=76,
        tilt_deg=8.0,
        y_offset_px=5,
        frame_jitter_px=1,
        motion_mode='counterflow',
    ),
}

_ORTHOGONAL_VELOCITIES: Tuple[Tuple[Tuple[int, int], Tuple[int, int]], ...] = (
    ((1, 0), (0, 1)),
    ((1, 0), (0, -1)),
    ((-1, 0), (0, 1)),
    ((-1, 0), (0, -1)),
    ((1, 0), (-1, 0)),
    ((-1, 0), (1, 0)),
    ((1, 1), (1, -1)),
    ((1, -1), (-1, -1)),
)

_COUNTERFLOW_VELOCITIES: Tuple[Tuple[Tuple[int, int], Tuple[int, int]], ...] = (
    ((1, 0), (-1, 0)),
    ((-1, 0), (1, 0)),
    ((1, 1), (-1, -1)),
    ((1, -1), (-1, 1)),
    ((-1, 1), (1, -1)),
    ((-1, -1), (1, 1)),
)


@dataclass(frozen=True)
class MotionChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'motion'
    mime_type: str = 'image/gif'
    answer_hint: str = ''

    def image_segment_uri(self) -> str:
        return 'base64://' + base64.b64encode(self.image).decode('ascii')


def normalize_difficulty(value: object) -> str:
    text = str(value or '').strip().lower()
    text = _DIFFICULTY_ALIASES.get(text, text)
    return text if text in _SPECS else 'easy'


def available() -> bool:
    return True


def _resolve_font_path() -> Optional[str]:
    global _FONT_PATH_CACHE, _FONT_PATH_RESOLVED
    if _FONT_PATH_RESOLVED:
        return _FONT_PATH_CACHE

    candidates: List[Path] = []
    static_root = str(getattr(maiconfig, 'maimaidxpath', '') or '').strip() if maiconfig else ''
    if static_root:
        for name in _PROJECT_FONT_NAMES:
            candidates.append(Path(static_root) / 'font' / name)
    for name in _PROJECT_FONT_NAMES:
        candidates.append(_PLUGIN_ROOT / 'static' / 'font' / name)
    for sys_path in _SYSTEM_FONT_PATHS:
        candidates.append(Path(sys_path))

    for path in candidates:
        if path.is_file():
            try:
                ImageFont.truetype(str(path), 48)
            except Exception:
                continue
            _FONT_PATH_CACHE = str(path)
            _FONT_PATH_RESOLVED = True
            return _FONT_PATH_CACHE

    _FONT_PATH_CACHE = None
    _FONT_PATH_RESOLVED = True
    return None


def _load_font(size: int) -> Tuple[ImageFont.ImageFont, bool]:
    """返回 ``(font, is_fallback)``。"""
    path = _resolve_font_path()
    key = (path, size)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached, path is None

    if path is not None:
        font = ImageFont.truetype(path, size)
        _FONT_CACHE[key] = font
        return font, False

    try:
        font = ImageFont.load_default(size=size)
    except TypeError:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font, True


def _render_single_glyph(
    digit: str,
    font: ImageFont.ImageFont,
    *,
    is_fallback: bool,
    tilt_deg: float,
    rng: random.Random,
) -> Image.Image:
    """渲染单个粗体数字（灰度蒙版，紧裁剪）。"""
    pad = 24
    # 用临时画布测字形边界
    probe = Image.new('L', (1, 1), 0)
    probe_draw = ImageDraw.Draw(probe)
    stroke_w = 2 if is_fallback else 1
    try:
        bbox = probe_draw.textbbox((0, 0), digit, font=font, stroke_width=stroke_w)
    except TypeError:
        bbox = probe_draw.textbbox((0, 0), digit, font=font)
        stroke_w = 0

    gw = max(1, bbox[2] - bbox[0])
    gh = max(1, bbox[3] - bbox[1])
    canvas = Image.new('L', (gw + pad * 2, gh + pad * 2), 0)
    draw = ImageDraw.Draw(canvas)
    ox = pad - bbox[0]
    oy = pad - bbox[1]
    if stroke_w:
        draw.text((ox, oy), digit, fill=255, font=font, stroke_width=stroke_w, stroke_fill=255)
    else:
        draw.text((ox, oy), digit, fill=255, font=font)
        if is_fallback:
            canvas = canvas.filter(ImageFilter.MaxFilter(3))

    if tilt_deg > 0.0:
        sign = rng.choice((-1.0, 1.0))
        angle = sign * rng.uniform(tilt_deg * 0.45, tilt_deg)
        canvas = canvas.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=0)

    cropped_box = canvas.getbbox()
    if cropped_box is None:
        return canvas
    return canvas.crop(cropped_box)


def _render_mask_grid(
    answer: str,
    spec: _DifficultySpec,
    rng: random.Random,
) -> np.ndarray:
    """将数字串渲染并量化到噪点格坐标系 ``(grid_h, grid_w)`` 的布尔蒙版。"""
    font, is_fallback = _load_font(spec.font_size)
    glyphs = [
        _render_single_glyph(
            ch,
            font,
            is_fallback=is_fallback,
            tilt_deg=spec.tilt_deg,
            rng=rng,
        )
        for ch in answer
    ]

    # 预留舒适的左右/上下安全边距，避免字形贴边或互相粘连，同时尽量放大字号。
    margin_x = 12
    margin_y = 10
    avail_w = spec.width - margin_x * 2
    avail_h = spec.height - margin_y * 2 - spec.y_offset_px * 2

    max_h = max(g.height for g in glyphs)
    gap_ratio = 0.15 if len(glyphs) <= 4 else 0.13
    avg_w = sum(g.width for g in glyphs) / len(glyphs)
    gap = max(8, int(round(avg_w * gap_ratio)))
    total_w = sum(g.width for g in glyphs) + gap * (len(glyphs) - 1)

    scale = 1.0
    if total_w > avail_w:
        scale = min(scale, avail_w / total_w)
    if max_h > avail_h:
        scale = min(scale, avail_h / max_h)

    if scale < 0.99:
        resized: List[Image.Image] = []
        for g in glyphs:
            nw = max(1, int(round(g.width * scale)))
            nh = max(1, int(round(g.height * scale)))
            resized.append(g.resize((nw, nh), Image.BICUBIC))
        glyphs = resized
        gap = max(6, int(round(gap * scale)))
        total_w = sum(g.width for g in glyphs) + gap * (len(glyphs) - 1)

    # 居中排布，每位数字可带独立垂直错位。
    mask_img = Image.new('L', (spec.width, spec.height), 0)
    cursor_x = (spec.width - total_w) // 2
    for idx, g in enumerate(glyphs):
        base_y = (spec.height - g.height) // 2
        if spec.y_offset_px > 0:
            # 交替方向加随机幅度，避免相邻位齐平同时不越界。
            direction = 1 if (idx % 2 == 0) else -1
            dy = direction * rng.randint(max(2, spec.y_offset_px // 2), spec.y_offset_px)
            y = max(margin_y, min(spec.height - margin_y - g.height, base_y + dy))
        else:
            y = base_y
        mask_img.paste(g, (cursor_x, y), g)
        cursor_x += g.width + gap

    # 严格对齐到噪点格 (grid_h, grid_w)：每格要么全前景要么全背景，杜绝单帧边界切格泄漏。
    cell = spec.cell_size
    grid_h = math.ceil(spec.height / cell)
    grid_w = math.ceil(spec.width / cell)
    padded_h = grid_h * cell
    padded_w = grid_w * cell

    pixel_mask = np.asarray(mask_img, dtype=np.uint8)
    if padded_h != spec.height or padded_w != spec.width:
        padded = np.zeros((padded_h, padded_w), dtype=np.uint8)
        padded[:spec.height, :spec.width] = pixel_mask
    else:
        padded = pixel_mask

    blocks = padded.reshape(grid_h, cell, grid_w, cell)
    return blocks.mean(axis=(1, 3)) >= 115.0


def _pick_velocities(
    spec: _DifficultySpec,
    rng: random.Random,
) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    """返回 ``(fg_vel, bg_vel)``，单位为 (dx, dy) 噪点格/帧。"""
    if spec.motion_mode == 'static_bg':
        return (1, 0), (0, 0)
    if spec.motion_mode == 'opposite_h':
        return (1, 0), (-1, 0)
    if spec.motion_mode == 'orthogonal':
        return rng.choice(_ORTHOGONAL_VELOCITIES)
    return rng.choice(_COUNTERFLOW_VELOCITIES)


def _balanced_noise_grid(
    np_rng: np.random.Generator,
    mask_grid: np.ndarray,
    *,
    check_mask: np.ndarray,
    max_attempts: int = 16,
) -> np.ndarray:
    """生成均匀随机 0/1 噪点格，并避免偶然抽样偏差导致单帧前景/背景亮度偏斜。"""
    grid_h, grid_w = mask_grid.shape
    total = grid_h * grid_w
    half = total // 2
    base = np.empty(total, dtype=np.uint8)
    base[:half] = 0
    base[half:] = 1
    best_grid: Optional[np.ndarray] = None
    best_err = 1.0
    for _ in range(max_attempts):
        np_rng.shuffle(base)
        candidate = base.reshape(grid_h, grid_w).copy()
        err = abs(float(candidate[check_mask].mean()) - 0.5)
        if err < best_err:
            best_err = err
            best_grid = candidate
        if err <= 0.005:
            return candidate
    assert best_grid is not None
    return best_grid


def _encode_motion_gif(
    mask_grid: np.ndarray,
    spec: _DifficultySpec,
    fg_vel: Tuple[int, int],
    bg_vel: Tuple[int, int],
    rng: random.Random,
) -> bytes:
    """合成循环播放的 P 模式调色板动画 GIF。"""
    np_rng = np.random.Generator(np.random.PCG64(rng.getrandbits(64)))

    # 前景与背景使用完全同分布的独立均匀随机噪点格，并抑制偶然亮度抽样偏斜。
    bg_grid = _balanced_noise_grid(np_rng, mask_grid, check_mask=~mask_grid)
    fg_grid = _balanced_noise_grid(np_rng, mask_grid, check_mask=mask_grid)

    fg_dx, fg_dy = fg_vel
    bg_dx, bg_dy = bg_vel
    cell = spec.cell_size
    height, width = spec.height, spec.width
    jitter = spec.frame_jitter_px

    frames: List[Image.Image] = []
    for t in range(spec.frames):
        bg_t = np.roll(bg_grid, shift=(t * bg_dy, t * bg_dx), axis=(0, 1)) if (bg_dx or bg_dy) else bg_grid
        fg_t = np.roll(fg_grid, shift=(t * fg_dy, t * fg_dx), axis=(0, 1))
        cell_frame = np.where(mask_grid, fg_t, bg_t)
        pixel_frame = np.repeat(np.repeat(cell_frame, cell, axis=0), cell, axis=1)[:height, :width]
        if jitter > 0:
            # 轻微 1px 全帧抖动：不破坏 2x2 块完整性（单帧零泄漏），同时干扰固定偏移帧差。
            jx = rng.randint(0, jitter)
            jy = rng.randint(0, jitter)
            if jx or jy:
                pixel_frame = np.roll(pixel_frame, shift=(jy, jx), axis=(0, 1))
        frame_img = Image.fromarray(pixel_frame, mode='P')
        frame_img.putpalette(_PALETTE)
        frames.append(frame_img)

    out = io.BytesIO()
    frames[0].save(
        out,
        format='GIF',
        save_all=True,
        append_images=frames[1:],
        loop=0,
        duration=spec.duration_ms,
        disposal=2,
        optimize=True,
    )
    return out.getvalue()


def generate_sync(
    difficulty: str = 'easy',
    *,
    rng: Optional[random.Random] = None,
) -> MotionChallenge:
    """同步生成一道动态噪点运动视差 GIF 验证码。"""
    level = normalize_difficulty(difficulty)
    spec = _SPECS[level]
    local_rng = rng if rng is not None else random.SystemRandom()

    answer = ''.join(local_rng.choice(_DIGITS) for _ in range(spec.digits))
    mask_grid = _render_mask_grid(answer, spec, local_rng)
    fg_vel, bg_vel = _pick_velocities(spec, local_rng)
    gif_bytes = _encode_motion_gif(mask_grid, spec, fg_vel, bg_vel, local_rng)

    n = spec.digits
    return MotionChallenge(
        question=f'请观看动图，回复图中移动显现的 {n} 位数字',
        answer=answer,
        image=gif_bytes,
        difficulty=level,
        kind='motion',
        mime_type='image/gif',
        answer_hint=f'直接回复动图中的 {n} 位数字',
    )


async def generate(difficulty: str = 'easy') -> MotionChallenge:
    """异步生成一道动态噪点运动视差 GIF 验证码（在线程中执行 CPU/编码工作）。"""
    return await asyncio.to_thread(generate_sync, difficulty)
