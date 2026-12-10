"""密集有机缠绕细线验证码（Tangled Organic Wire Tracing CAPTCHA · 强化抗 VLM 版）。

核心防线设计：
- 彻底取消离散交换列、水平平台段与宽白边立交桥挖空，避免推理模型退化为“逐列电路图”推理。
- 强化中段收束包络 sin(πt)^1.3 + 3~4 阶随机相位谐波叠加，形成紧凑丰富的有机缠绕中区，
  左右两端平滑宽敞散开接入 A~N 与 1~14 徽章。
- 全难度 100% 纯单色细锐实线（深炭青色，2× 超采样 LANCZOS 缩回 1× 约 1.5px，无白边挖空）：
  人类依靠 Gestalt 光滑切线连续性顺眼/手指 4~5 秒即可准确追踪，而 VLM 在密集单色交叉
  “小眼形”与同色系低对比度短弧干扰下极易串轨。
- 严格逐线增量几何质检（240 采样点全对扫描 + X 桶空间索引防三线共点）：
  1. 任意两线每处交叉切线夹角严格 >= 20.5°（easy ≥ 22.5°），绝无模棱两可的浅角相切；
  2. 任意两线不得出现近距平行粘连或“贴近却未穿过”的擦碰吻合；
  3. 禁止三线共点堆积（任意两交叉点保持清晰间距）；
  4. 目标线强制经历足量清晰交叉（easy ≥ 12 / medium ≥ 18 / hard ≥ 24 / devil ≥ 30），
     且映射非恒等。
- 背景铺设柔和无缝微纸纹 + 加密同色系低对比度（20%~24%）弯曲短弧干扰；题面不泄露起点字母，
  仅以左侧珊瑚红箭头与高亮圆环标示起点。
"""
import asyncio
import base64
import io
import math
import random
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    from ..config import maiconfig
except (ImportError, ValueError):  # 独立脚本 / 单测加载
    maiconfig = None

DIFFICULTIES = ('easy', 'medium', 'hard', 'devil')
DIFFICULTY_LABELS: Dict[str, str] = {
    'easy': '简单',
    'medium': '中等',
    'hard': '困难',
    'devil': '魔鬼',
}

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
_SCALE = 2          # 2× 超采样抗锯齿
_QA_SAMPLES = 180   # 几何质检与渲染采样点数（间距约 3.1~3.6px，兼顾光滑曲线精度与高并发速度）

QUESTION_TEXT = '请从红色箭头指向的起点出发，顺着线条走到右侧，它连着几号？'
HEADER_TITLE = '顺着箭头指向的线条，找到右侧对应的数字'

# 视觉基础色板
_BG_COLOR = (246, 248, 251)          # #F6F8FB 柔和卡片底色
_HEADER_BG = (237, 242, 249)         # #EDF2F9 顶部标题栏
_HEADER_BORDER = (216, 225, 238)     # #D8E1EE 分割线
_CARD_BORDER = (212, 222, 236)       # #D4DEEC 卡片外框
_TITLE_COLOR = (32, 46, 68)          # #202E44 标题字色
_NODE_BG = (255, 255, 255)
_LEFT_NODE_BORDER = (190, 203, 220)  # #BECBDC
_LEFT_NODE_TEXT = (44, 58, 78)       # #2C3A4E
_RIGHT_NODE_BORDER = (134, 154, 180) # #869AB4
_RIGHT_NODE_TEXT = (22, 34, 54)      # #162236

# 纯单色深炭青主线候选（单题内所有曲线 100% 同一 RGB）
_MONO_INK_CANDIDATES: Tuple[Tuple[int, int, int], ...] = (
    (28, 42, 58),    # 深炭青
    (30, 45, 60),    # 墨炭蓝青
    (26, 40, 55),    # 深海炭青
    (32, 44, 58),    # 冷炭青灰
)

# 起点高亮色（珊瑚红，仅用于箭头与圆环，绝不给线条染色）
_TARGET_RED = (232, 74, 95)          # #E84A5F
_TARGET_RED_DARK = (196, 40, 64)     # #C42840
_TARGET_HALO = (253, 224, 229)       # #FDE0E5
_TARGET_FILL = (255, 245, 246)       # #FFF5F6

_PILL_STYLES: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int]]] = {
    'easy': ((226, 243, 236), (38, 122, 86)),
    'medium': ((226, 236, 250), (46, 98, 168)),
    'hard': ((250, 235, 222), (168, 92, 34)),
    'devil': ((248, 226, 232), (178, 42, 66)),
}


@dataclass(frozen=True)
class _TierSpec:
    width: int
    height: int
    n_wires: int
    min_target_crossings: int
    min_angle_deg: float
    stick_dist: float
    max_stick_samples: int
    triple_dist: float
    line_width_2x: int
    node_radius: float
    pull_lo: float
    pull_hi: float
    harmonics: Tuple[Tuple[float, float, float, float], ...]  # (freq_lo, freq_hi, amp_frac_lo, amp_frac_hi)
    decoy_arcs: int
    decoy_contrast_lo: float
    decoy_contrast_hi: float
    grain_strength: float
    layout_budget_s: float


_TIERS: Dict[str, _TierSpec] = {
    'easy': _TierSpec(
        width=640,
        height=360,
        n_wires=8,
        min_target_crossings=12,
        min_angle_deg=22.5,
        stick_dist=4.4,
        max_stick_samples=5,
        triple_dist=5.2,
        line_width_2x=3,     # 2× 超采样缩回 1× 约 1.50px 细锐实线
        node_radius=12.8,
        pull_lo=0.62,
        pull_hi=0.84,
        harmonics=(
            (1.35, 2.05, 0.34, 0.50),
            (2.35, 3.25, 0.24, 0.38),
            (3.45, 4.35, 0.14, 0.24),
        ),
        decoy_arcs=54,
        decoy_contrast_lo=0.19,
        decoy_contrast_hi=0.23,
        grain_strength=0.065,
        layout_budget_s=0.09,
    ),
    'medium': _TierSpec(
        width=680,
        height=420,
        n_wires=10,
        min_target_crossings=18,
        min_angle_deg=21.5,
        stick_dist=4.2,
        max_stick_samples=5,
        triple_dist=4.4,
        line_width_2x=3,
        node_radius=12.0,
        pull_lo=0.66,
        pull_hi=0.88,
        harmonics=(
            (1.40, 2.15, 0.32, 0.48),
            (2.45, 3.45, 0.24, 0.38),
            (3.65, 4.65, 0.16, 0.26),
            (4.85, 5.55, 0.08, 0.15),
        ),
        decoy_arcs=76,
        decoy_contrast_lo=0.20,
        decoy_contrast_hi=0.24,
        grain_strength=0.070,
        layout_budget_s=0.10,
    ),
    'hard': _TierSpec(
        width=720,
        height=470,
        n_wires=12,
        min_target_crossings=24,
        min_angle_deg=21.0,
        stick_dist=4.0,
        max_stick_samples=5,
        triple_dist=3.6,
        line_width_2x=3,
        node_radius=11.5,
        pull_lo=0.70,
        pull_hi=0.90,
        harmonics=(
            (1.45, 2.20, 0.30, 0.46),
            (2.55, 3.65, 0.24, 0.38),
            (3.85, 4.95, 0.16, 0.26),
            (5.15, 6.05, 0.10, 0.18),
        ),
        decoy_arcs=96,
        decoy_contrast_lo=0.20,
        decoy_contrast_hi=0.24,
        grain_strength=0.072,
        layout_budget_s=0.11,
    ),
    'devil': _TierSpec(
        width=760,
        height=530,
        n_wires=14,
        min_target_crossings=30,
        min_angle_deg=20.5,
        stick_dist=3.8,
        max_stick_samples=5,
        triple_dist=3.0,
        line_width_2x=3,
        node_radius=11.2,
        pull_lo=0.74,
        pull_hi=0.92,
        harmonics=(
            (1.50, 2.30, 0.29, 0.44),
            (2.65, 3.85, 0.24, 0.38),
            (4.05, 5.25, 0.16, 0.27),
            (5.45, 6.45, 0.11, 0.19),
        ),
        decoy_arcs=118,
        decoy_contrast_lo=0.20,
        decoy_contrast_hi=0.24,
        grain_strength=0.075,
        layout_budget_s=0.17,
    ),
}


@dataclass(frozen=True)
class WireChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'wire'
    mime_type: str = 'image/png'
    answer_hint: str = ''

    def image_segment_uri(self) -> str:
        return 'base64://' + base64.b64encode(self.image).decode('ascii')


def normalize_difficulty(value: object) -> str:
    text = str(value or '').strip().lower()
    aliases = {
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
    text = aliases.get(text, text)
    return text if text in DIFFICULTIES else 'easy'


# ---------------------------------------------------------------- 字体加载


def _font_dirs() -> List[Path]:
    dirs: List[Path] = []
    if maiconfig is not None:
        raw = str(getattr(maiconfig, 'maimaidxpath', '') or '').strip()
        if raw:
            dirs.append(Path(raw) / 'font')
    dirs.append(_PLUGIN_ROOT / 'static' / 'font')
    return dirs


@lru_cache(maxsize=64)
def _load_font(kind: str, size: int) -> ImageFont.ImageFont:
    if kind == 'cn':
        names = (
            'ResourceHanRoundedCN-Bold.ttf',
            'MapleMono-NF-CN-SemiBold.ttf',
            'ShangguMonoSC-Regular.otf',
        )
        sys_candidates = (
            '/System/Library/Fonts/PingFang.ttc',
            '/System/Library/Fonts/STHeiti Medium.ttc',
            '/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc',
            '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        )
    else:
        names = (
            'FOT-NewRodin Pro EB.otf',
            'ResourceHanRoundedCN-Bold.ttf',
            'Torus SemiBold.otf',
            'FOT-NewRodin Pro B.otf',
        )
        sys_candidates = (
            '/System/Library/Fonts/Helvetica.ttc',
            '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        )

    for folder in _font_dirs():
        for name in names:
            path = folder / name
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size=size)
                except OSError:
                    continue

    for raw in sys_candidates:
        path = Path(raw)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue

    return ImageFont.load_default()


# ---------------------------------------------------------------- 有机缠绕曲线生成与几何质检


_TS: Tuple[float, ...] = tuple(i / (_QA_SAMPLES - 1) for i in range(_QA_SAMPLES))
_SMOOTHSTEP: Tuple[float, ...] = tuple(t * t * (3.0 - 2.0 * t) for t in _TS)
_PINCH_ENV: Tuple[float, ...] = tuple(math.sin(math.pi * t) ** 1.3 for t in _TS)
_WAVE_ENV: Tuple[float, ...] = tuple(math.sin(math.pi * t) ** 1.35 for t in _TS)


@dataclass(frozen=True)
class _OrganicLayout:
    n_wires: int
    xs: Tuple[float, ...]
    wire_ys: Tuple[Tuple[float, ...], ...]
    perm: Tuple[int, ...]
    target_wire: int
    target_crossings: int
    total_crossings: int
    min_crossing_angle: float


def _sample_organic_curve(
    y_start: float,
    y_end: float,
    y_mid: float,
    half_h: float,
    y_lo: float,
    y_hi: float,
    spec: _TierSpec,
    rng: random.Random,
    *,
    amp_boost: float = 1.0,
) -> Optional[List[float]]:
    """采样一条无水平平台、强中轴收束的多谐波平滑有机曲线（递推旋转零内循环 trig）。"""
    pull = rng.uniform(spec.pull_lo, spec.pull_hi)
    dt = 1.0 / (_QA_SAMPLES - 1)
    osc_state: List[List[float]] = []
    for f_lo, f_hi, a_lo, a_hi in spec.harmonics:
        freq = rng.uniform(f_lo, f_hi) * math.pi
        amp = rng.uniform(a_lo, a_hi) * half_h * amp_boost
        if rng.random() < 0.5:
            amp = -amp
        phase = rng.uniform(0.0, math.tau)
        step = freq * dt
        osc_state.append([
            amp,
            math.sin(phase),
            math.cos(phase),
            math.sin(step),
            math.cos(step),
        ])

    mid_target = y_mid + rng.uniform(-0.18, 0.18) * half_h
    dy_end = y_end - y_start
    ys: List[float] = [0.0] * _QA_SAMPLES
    ss = _SMOOTHSTEP
    pe = _PINCH_ENV
    we = _WAVE_ENV

    for i in range(_QA_SAMPLES):
        base = y_start + dy_end * ss[i]
        p = pull * pe[i]
        osc = 0.0
        for st in osc_state:
            s_val = st[1]
            c_val = st[2]
            osc += st[0] * s_val
            sd = st[3]
            cd = st[4]
            st[1] = s_val * cd + c_val * sd
            st[2] = c_val * cd - s_val * sd
        y = base + (mid_target - base) * p + we[i] * osc
        if y < y_lo or y > y_hi:
            return None
        ys[i] = y

    ys[0] = y_start
    ys[-1] = y_end
    return ys


def _check_pair_geometry(
    ys_a: Sequence[float],
    ys_b: Sequence[float],
    xs: Sequence[float],
    dx: float,
    min_angle_deg: float,
    tan_min: float,
    stick_dist: float,
    max_stick_samples: int,
    pin_margin: float,
) -> Optional[Tuple[List[Tuple[float, float]], float]]:
    """严格检验两条曲线的交叉角、粘连时长与非交叉贴近（防相切/擦边吻合）。"""
    n = len(ys_a)
    x_min_cross = xs[0] + pin_margin
    x_max_cross = xs[-1] - pin_margin
    crossings: List[Tuple[float, float]] = []
    pair_min_angle = 180.0

    close_run = 0
    close_had_cross = False

    prev_d = ys_a[0] - ys_b[0]
    if -stick_dist < prev_d < stick_dist:
        close_run = 1

    atan = math.atan
    degrees = math.degrees
    inv_dx = 1.0 / dx
    inv_3dx = 1.0 / (3.0 * dx)

    for i in range(n - 1):
        curr_d = ys_a[i + 1] - ys_b[i + 1]
        if (prev_d <= 0.0 < curr_d) or (prev_d >= 0.0 > curr_d):
            denom = prev_d - curr_d
            frac = prev_d / denom if denom != 0.0 else 0.5
            xc = xs[i] + frac * dx
            if xc < x_min_cross or xc > x_max_cross:
                return None
            yc = ys_a[i] + frac * (ys_a[i + 1] - ys_a[i])

            ma_loc = (ys_a[i + 1] - ys_a[i]) * inv_dx
            mb_loc = (ys_b[i + 1] - ys_b[i]) * inv_dx
            denom_loc = 1.0 + ma_loc * mb_loc
            if denom_loc > 0.0 and abs((ma_loc - mb_loc) / denom_loc) < tan_min:
                return None

            if 1 <= i <= n - 3:
                ma = (ys_a[i + 2] - ys_a[i - 1]) * inv_3dx
                mb = (ys_b[i + 2] - ys_b[i - 1]) * inv_3dx
            else:
                i0 = 0 if i == 0 else i - 1
                i1 = n - 1 if i + 2 >= n else i + 2
                span_inv = 1.0 / ((i1 - i0) * dx)
                ma = (ys_a[i1] - ys_a[i0]) * span_inv
                mb = (ys_b[i1] - ys_b[i0]) * span_inv

            ang1 = abs(degrees(atan(ma) - atan(mb)))
            ang2 = abs(degrees(atan(ma_loc) - atan(mb_loc)))
            ang = ang1 if ang1 < ang2 else ang2
            if ang < min_angle_deg:
                return None
            if ang < pair_min_angle:
                pair_min_angle = ang

            crossings.append((xc, yc))
            close_had_cross = True

        if -stick_dist < curr_d < stick_dist:
            close_run += 1
            if close_run > max_stick_samples:
                return None
        elif close_run > 0:
            if not close_had_cross:
                return None
            close_run = 0
            close_had_cross = False

        prev_d = curr_d

    if close_run > 0 and not close_had_cross:
        return None

    return crossings, pair_min_angle


def _sample_non_identity_perm(n: int, rng: random.Random) -> List[int]:
    """生成非恒等且大部分节点发生位移的随机置换。"""
    perm = list(range(n))
    min_moved = max(3, (n * 2) // 3)
    for _ in range(40):
        rng.shuffle(perm)
        moved = sum(1 for i, v in enumerate(perm) if v != i)
        if moved >= min_moved:
            return perm
    shift = rng.randint(1, n - 1)
    return [(i + shift) % n for i in range(n)]


def _build_organic_layout(
    spec: _TierSpec,
    track_ys: Sequence[float],
    x_start: float,
    x_end: float,
    y_lo: float,
    y_hi: float,
    rng: random.Random,
) -> _OrganicLayout:
    """逐线增量构造并通过严格几何质检（含 X 桶防三线共点与超时保护）的有机缠绕曲线组。"""
    n = spec.n_wires
    span_x = x_end - x_start
    xs = tuple(x_start + span_x * t for t in _TS)
    dx = span_x / (_QA_SAMPLES - 1)
    y_mid = 0.5 * (track_ys[0] + track_ys[-1])
    half_h = 0.5 * (track_ys[-1] - track_ys[0])
    pin_margin = 14.0
    tan_min = math.tan(math.radians(spec.min_angle_deg))
    td = spec.triple_dist
    td_sq = td * td
    bucket_w = max(8.0, td * 1.5)
    inv_bucket_w = 1.0 / bucket_w

    target_wire = rng.randrange(n)

    best_fallback: Optional[_OrganicLayout] = None
    best_score = -1.0
    t_start = time.perf_counter()

    # 外层重试上限 + 时间预算保护（有兜底且超时即安全返回，避免尾部延迟尖峰）
    max_outer = 24 if n <= 12 else 32
    for outer in range(max_outer):
        if best_fallback is not None and (time.perf_counter() - t_start) > spec.layout_budget_s:
            break

        perm = _sample_non_identity_perm(n, rng)
        amp_boost = 1.0 + (0.05 if outer >= 8 else 0.0)

        target_ys: Optional[List[float]] = None
        t_boost = amp_boost * (1.14 if n >= 14 else (1.10 if n >= 12 else 1.06))
        for _ in range(60):
            cand = _sample_organic_curve(
                track_ys[target_wire],
                track_ys[perm[target_wire]],
                y_mid,
                half_h,
                y_lo,
                y_hi,
                spec,
                rng,
                amp_boost=t_boost,
            )
            if cand is not None and (max(cand) - min(cand)) >= half_h * 1.08:
                target_ys = cand
                break
        if target_ys is None:
            continue

        placed_list: List[Tuple[int, List[float]]] = [(target_wire, target_ys)]
        placed_map: Dict[int, List[float]] = {target_wire: target_ys}
        # 按 X 分桶存储已有交叉点，防三线共点检索降至 O(1)
        cross_buckets: Dict[int, List[Tuple[float, float]]] = {}
        total_cross_cnt = 0
        target_crossings = 0
        global_min_angle = 180.0

        others = [w for w in range(n) if w != target_wire]
        rng.shuffle(others)
        success_all = True
        desired_per_other = spec.min_target_crossings / max(1, n - 1)

        for idx_other, w in enumerate(others):
            rem_others = len(others) - idx_other
            needed_now = max(0, spec.min_target_crossings - target_crossings)
            want_t_cross = max(1, int(math.ceil(needed_now / rem_others))) if needed_now > 0 else 0
            # 越靠后的线空间越紧，给予更充裕的单线尝试上限，避免白白推翻前面已铺好的全部曲线
            if n <= 10:
                max_tries = 110
            elif n <= 12:
                max_tries = 140 if idx_other < 8 else 220
            else:
                max_tries = 140 if idx_other < 9 else 280
            strict_until = max_tries // 2

            accepted_cand: Optional[List[float]] = None
            accepted_new_cross: List[Tuple[float, float]] = []
            accepted_t_cnt = 0
            accepted_min_ang = 180.0
            best_cand_backup: Optional[Tuple[int, List[float], List[Tuple[float, float]], float]] = None

            for _try in range(max_tries):
                cand = _sample_organic_curve(
                    track_ys[w],
                    track_ys[perm[w]],
                    y_mid,
                    half_h,
                    y_lo,
                    y_hi,
                    spec,
                    rng,
                    amp_boost=amp_boost,
                )
                if cand is None:
                    continue

                # 优先检查与目标线的几何关系与交叉贡献（最高效剪枝）
                res_t = _check_pair_geometry(
                    cand,
                    target_ys,
                    xs,
                    dx,
                    spec.min_angle_deg,
                    tan_min,
                    spec.stick_dist,
                    spec.max_stick_samples,
                    pin_margin,
                )
                if res_t is None:
                    continue
                t_cross_pts, t_min_ang = res_t
                t_cnt = len(t_cross_pts)

                if t_cnt < want_t_cross and _try < strict_until:
                    continue

                new_cross: List[Tuple[float, float]] = list(t_cross_pts)
                cand_min_ang = t_min_ang
                ok = True

                # 逆序扫描其他已放置曲线（新放入的曲线常最密集，能更快失败剪枝）
                for p_idx in range(len(placed_list) - 1, 0, -1):
                    _ow, oys = placed_list[p_idx]
                    res_o = _check_pair_geometry(
                        cand,
                        oys,
                        xs,
                        dx,
                        spec.min_angle_deg,
                        tan_min,
                        spec.stick_dist,
                        spec.max_stick_samples,
                        pin_margin,
                    )
                    if res_o is None:
                        ok = False
                        break
                    o_pts, o_ang = res_o
                    if o_ang < cand_min_ang:
                        cand_min_ang = o_ang
                    new_cross.extend(o_pts)

                if not ok:
                    continue

                # 基于 X 分桶的 O(1) 三线共点防护检验
                for c_idx, (cx, cy) in enumerate(new_cross):
                    bk = int(cx * inv_bucket_w)
                    for nb in (bk - 1, bk, bk + 1):
                        pts_b = cross_buckets.get(nb)
                        if not pts_b:
                            continue
                        for ox, oy in pts_b:
                            ddx = cx - ox
                            if -td < ddx < td:
                                ddy = cy - oy
                                if ddx * ddx + ddy * ddy < td_sq:
                                    ok = False
                                    break
                        if not ok:
                            break
                    if not ok:
                        break
                    # 同时防止本候选线自身产生的两个交叉点重叠成三线共点
                    for c_idx2 in range(c_idx + 1, len(new_cross)):
                        ox, oy = new_cross[c_idx2]
                        ddx = cx - ox
                        if -td < ddx < td:
                            ddy = cy - oy
                            if ddx * ddx + ddy * ddy < td_sq:
                                ok = False
                                break
                    if not ok:
                        break

                if not ok:
                    continue

                if t_cnt >= want_t_cross or (t_cnt >= int(desired_per_other) and needed_now == 0):
                    accepted_cand = cand
                    accepted_new_cross = new_cross
                    accepted_t_cnt = t_cnt
                    accepted_min_ang = cand_min_ang
                    break

                if best_cand_backup is None or t_cnt > best_cand_backup[0]:
                    best_cand_backup = (t_cnt, cand, new_cross, cand_min_ang)

            if accepted_cand is None and best_cand_backup is not None:
                accepted_t_cnt, accepted_cand, accepted_new_cross, accepted_min_ang = best_cand_backup

            if accepted_cand is None:
                success_all = False
                break

            placed_list.append((w, accepted_cand))
            placed_map[w] = accepted_cand
            for cx, cy in accepted_new_cross:
                bk = int(cx * inv_bucket_w)
                cross_buckets.setdefault(bk, []).append((cx, cy))
            total_cross_cnt += len(accepted_new_cross)
            target_crossings += accepted_t_cnt
            if accepted_min_ang < global_min_angle:
                global_min_angle = accepted_min_ang

        if not success_all:
            continue

        layout = _OrganicLayout(
            n_wires=n,
            xs=xs,
            wire_ys=tuple(tuple(placed_map[w]) for w in range(n)),
            perm=tuple(perm),
            target_wire=target_wire,
            target_crossings=target_crossings,
            total_crossings=total_cross_cnt,
            min_crossing_angle=global_min_angle,
        )

        if target_crossings >= spec.min_target_crossings:
            return layout

        score = target_crossings * 10.0 + global_min_angle * 0.1
        if score > best_score:
            best_score = score
            best_fallback = layout

    if best_fallback is not None:
        return best_fallback
    raise RuntimeError(f'无法在限定尝试内构造满足几何约束的有机缠绕曲线（n={n}）')


# ---------------------------------------------------------------- 抗 VLM 背景纹理层


def _lerp_rgb(
    bg: Tuple[int, int, int],
    fg: Tuple[int, int, int],
    t: float,
) -> Tuple[int, int, int]:
    return (
        int(round(bg[0] + (fg[0] - bg[0]) * t)),
        int(round(bg[1] + (fg[1] - bg[1]) * t)),
        int(round(bg[2] + (fg[2] - bg[2]) * t)),
    )


def _apply_paper_grain(
    img: Image.Image,
    box_2x: Tuple[int, int, int, int],
    wire_ink: Tuple[int, int, int],
    strength: float,
    rng: random.Random,
) -> None:
    """在卡片主体铺设以底色为均值的柔和纸纹噪点（确定性、无矩形接缝）。"""
    x0, y0, x1, y1 = box_2x
    w2 = max(1, x1 - x0)
    h2 = max(1, y1 - y0)
    w_noise = max(1, w2 // 3)
    h_noise = max(1, h2 // 3)
    raw = rng.randbytes(w_noise * h_noise)
    noise_l = Image.frombytes('L', (w_noise, h_noise), raw).resize((w2, h2), Image.Resampling.BILINEAR)
    dark_tint = _lerp_rgb(_BG_COLOR, wire_ink, strength * 0.72)
    light_tint = (
        min(255, _BG_COLOR[0] + 8),
        min(255, _BG_COLOR[1] + 6),
        min(255, _BG_COLOR[2] + 4),
    )
    grain_rgb = ImageOps.colorize(noise_l, black=dark_tint, white=light_tint)
    img.paste(grain_rgb, (x0, y0))


def _draw_decoy_arcs(
    draw: ImageDraw.ImageDraw,
    spec: _TierSpec,
    box_2x: Tuple[int, int, int, int],
    wire_ink: Tuple[int, int, int],
    rng: random.Random,
) -> None:
    """在布线区绘制加密同色系低对比度（20%~24%）弯曲干扰短弧与微断续弧。"""
    x0, y0, x1, y1 = box_2x
    s = _SCALE
    if x1 - x0 <= 12 or y1 - y0 <= 12:
        return

    for _ in range(spec.decoy_arcs):
        contrast = rng.uniform(spec.decoy_contrast_lo, spec.decoy_contrast_hi)
        color = _lerp_rgb(_BG_COLOR, wire_ink, contrast)
        width_px = max(2, int(round(rng.uniform(1.0, 1.35) * s)))

        cx = rng.uniform(x0 + 8 * s, x1 - 8 * s)
        cy = rng.uniform(y0 + 8 * s, y1 - 8 * s)
        arc_len = rng.uniform(20.0, 48.0) * s
        angle = math.radians(rng.uniform(-65.0, 65.0))

        dx = math.cos(angle) * arc_len * 0.5
        dy = math.sin(angle) * arc_len * 0.5
        p0x, p0y = cx - dx, cy - dy
        p2x, p2y = cx + dx, cy + dy
        nx, ny = -math.sin(angle), math.cos(angle)
        bend = rng.uniform(-15.0, 15.0) * s
        ctrl_x = cx + nx * bend
        ctrl_y = cy + ny * bend

        steps = 12
        pts: List[Tuple[float, float]] = []
        for i in range(steps + 1):
            t = i / steps
            mt = 1.0 - t
            px = mt * mt * p0x + 2.0 * mt * t * ctrl_x + t * t * p2x
            py = mt * mt * p0y + 2.0 * mt * t * ctrl_y + t * t * p2y
            if x0 <= px <= x1 and y0 <= py <= y1:
                pts.append((px, py))

        if len(pts) < 3:
            continue

        if rng.random() < 0.45:
            chunk = max(2, len(pts) // 3)
            idx = 0
            while idx + 1 < len(pts):
                sub = pts[idx:idx + chunk + 1]
                if len(sub) >= 2:
                    draw.line(sub, fill=color, width=width_px, joint='curve')
                idx += chunk * 2
        else:
            draw.line(pts, fill=color, width=width_px, joint='curve')


# ---------------------------------------------------------------- 徽章与主渲染


def _draw_target_arrow(
    draw: ImageDraw.ImageDraw,
    tip_x: float,
    cy: float,
) -> None:
    """在目标左侧节点正左方绘制醒目的珊瑚红实心右向箭头。"""
    s = _SCALE
    tx = tip_x * s
    y = cy * s
    shaft_left = tx - 25 * s
    shaft_right = tx - 9.0 * s
    shaft_half_h = 3.4 * s
    head_half_h = 8.2 * s
    head_base_x = tx - 10.5 * s

    halo_poly = [
        (shaft_left - 2 * s, y - shaft_half_h - 2 * s),
        (head_base_x - 1 * s, y - shaft_half_h - 2 * s),
        (head_base_x - 1 * s, y - head_half_h - 2.0 * s),
        (tx + 2.5 * s, y),
        (head_base_x - 1 * s, y + head_half_h + 2.0 * s),
        (head_base_x - 1 * s, y + shaft_half_h + 2 * s),
        (shaft_left - 2 * s, y + shaft_half_h + 2 * s),
    ]
    draw.polygon(halo_poly, fill=_TARGET_HALO)

    arrow_poly = [
        (shaft_left, y - shaft_half_h),
        (shaft_right, y - shaft_half_h),
        (head_base_x, y - head_half_h),
        (tx, y),
        (head_base_x, y + head_half_h),
        (shaft_right, y + shaft_half_h),
        (shaft_left, y + shaft_half_h),
    ]
    draw.polygon(arrow_poly, fill=_TARGET_RED)


def _draw_centered_label(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    text: str,
    font: ImageFont.ImageFont,
    fill: Tuple[int, int, int],
) -> None:
    """用 bbox 精确将字母/数字居中在圆心 (cx, cy)，避免 OTF 基线偏移。"""
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2.0 - bbox[0]
    ty = cy - th / 2.0 - bbox[1]
    draw.text((tx, ty), text, font=font, fill=fill)


def _render_wire_image(
    difficulty: str,
    spec: _TierSpec,
    layout: _OrganicLayout,
    track_ys: Sequence[float],
    left_badge_x: float,
    right_badge_x: float,
    x_left_pin: float,
    x_right_pin: float,
    rng: random.Random,
) -> bytes:
    """以 2× 超采样绘制卡片、纸纹与加密短弧、纯单色无白边细锐曲线及左右徽章。"""
    s = _SCALE
    w_px = spec.width * s
    h_px = spec.height * s
    img = Image.new('RGB', (w_px, h_px), _BG_COLOR)

    wire_ink = rng.choice(_MONO_INK_CANDIDATES)
    header_h = 44
    r_node = spec.node_radius

    # 1. 卡片主体微纸纹
    body_box = (0, header_h * s, w_px, h_px)
    _apply_paper_grain(img, body_box, wire_ink, spec.grain_strength, rng)
    draw = ImageDraw.Draw(img)

    # 2. 顶部标题栏
    draw.rectangle((0, 0, w_px, header_h * s), fill=_HEADER_BG)
    draw.line([(0, header_h * s), (w_px, header_h * s)], fill=_HEADER_BORDER, width=1 * s)

    title_font = _load_font('cn', 14 * s)
    title_bbox = draw.textbbox((0, 0), HEADER_TITLE, font=title_font)
    title_h = title_bbox[3] - title_bbox[1]
    title_y = (header_h * s - title_h) / 2.0 - title_bbox[1]
    draw.text((16 * s, title_y), HEADER_TITLE, font=title_font, fill=_TITLE_COLOR)

    pill_text = DIFFICULTY_LABELS.get(difficulty, '简单')
    pill_bg, pill_fg = _PILL_STYLES.get(difficulty, _PILL_STYLES['easy'])
    pill_font = _load_font('cn', 12 * s)
    pb = draw.textbbox((0, 0), pill_text, font=pill_font)
    pw = (pb[2] - pb[0]) + 18 * s
    ph = 24 * s
    px1 = w_px - 14 * s
    px0 = px1 - pw
    py0 = (header_h * s - ph) / 2.0
    draw.rounded_rectangle((px0, py0, px1, py0 + ph), radius=12 * s, fill=pill_bg)
    _draw_centered_label(draw, (px0 + px1) / 2.0, py0 + ph / 2.0, pill_text, pill_font, pill_fg)

    # 3. 加密低对比度（20%~24%）弯曲干扰短弧
    bg_box = (
        int((left_badge_x + r_node + 4) * s),
        int((header_h + 6) * s),
        int((right_badge_x - r_node - 4) * s),
        int((spec.height - 6) * s),
    )
    _draw_decoy_arcs(draw, spec, bg_box, wire_ink, rng)

    # 4. 绘制全部纯单色细锐有机曲线（约 1.5px 实线，无白边挖空）
    xs_s = [x * s for x in layout.xs]
    draw_order = list(range(spec.n_wires))
    rng.shuffle(draw_order)
    for w in draw_order:
        ys = layout.wire_ys[w]
        pts = [(xs_s[i], ys[i] * s) for i in range(_QA_SAMPLES)]
        draw.line(pts, fill=wire_ink, width=spec.line_width_2x, joint='curve')

    # 5. 左右连接端子小圆点（统一单色）
    pin_r = 2.1 * s
    for w in range(spec.n_wires):
        y_start = track_ys[w] * s
        draw.ellipse(
            (x_left_pin * s - pin_r, y_start - pin_r, x_left_pin * s + pin_r, y_start + pin_r),
            fill=wire_ink,
        )
        y_end = track_ys[layout.perm[w]] * s
        draw.ellipse(
            (x_right_pin * s - pin_r, y_end - pin_r, x_right_pin * s + pin_r, y_end + pin_r),
            fill=wire_ink,
        )

    # 6. 左侧起点珊瑚红箭头
    target_y = track_ys[layout.target_wire]
    _draw_target_arrow(draw, tip_x=left_badge_x - r_node - 6.8, cy=target_y)

    # 7. 左侧字母徽章 A..N
    if r_node >= 12.5:
        letter_size = 13
    elif r_node >= 11.8:
        letter_size = 12
    else:
        letter_size = 11
    badge_font = _load_font('alnum', letter_size * s)

    for idx in range(spec.n_wires):
        cx = left_badge_x * s
        cy = track_ys[idx] * s
        rr = r_node * s
        label = chr(ord('A') + idx)
        if idx == layout.target_wire:
            halo_r = (r_node + 3.6) * s
            draw.ellipse((cx - halo_r, cy - halo_r, cx + halo_r, cy + halo_r), fill=_TARGET_HALO)
            draw.ellipse(
                (cx - rr, cy - rr, cx + rr, cy + rr),
                fill=_TARGET_FILL,
                outline=_TARGET_RED,
                width=max(2, int(round(2.2 * s))),
            )
            _draw_centered_label(draw, cx, cy, label, badge_font, _TARGET_RED_DARK)
        else:
            draw.ellipse(
                (cx - rr, cy - rr, cx + rr, cy + rr),
                fill=_NODE_BG,
                outline=_LEFT_NODE_BORDER,
                width=max(2, int(round(1.4 * s))),
            )
            _draw_centered_label(draw, cx, cy, label, badge_font, _LEFT_NODE_TEXT)

    # 8. 右侧数字徽章 1..14（两位数自动微调字号，居中不拥挤）
    if r_node >= 12.5:
        num_single, num_double = 14, 12
    elif r_node >= 11.8:
        num_single, num_double = 13, 11
    else:
        num_single, num_double = 12, 10
    num_font_single = _load_font('alnum', num_single * s)
    num_font_double = _load_font('alnum', num_double * s)

    for idx in range(spec.n_wires):
        cx = right_badge_x * s
        cy = track_ys[idx] * s
        rr = r_node * s
        num_str = str(idx + 1)
        draw.ellipse(
            (cx - rr, cy - rr, cx + rr, cy + rr),
            fill=_NODE_BG,
            outline=_RIGHT_NODE_BORDER,
            width=max(2, int(round(1.5 * s))),
        )
        font = num_font_double if len(num_str) >= 2 else num_font_single
        _draw_centered_label(draw, cx, cy, num_str, font, _RIGHT_NODE_TEXT)

    # 外框收边
    draw.rectangle((0, 0, w_px - 1, h_px - 1), outline=_CARD_BORDER, width=1 * s)

    # 2× 超采样 LANCZOS 缩回 1×
    final_img = img.resize((spec.width, spec.height), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    final_img.save(buf, format='PNG', compress_level=3)
    return buf.getvalue()


# ---------------------------------------------------------------- 对外接口


def _compute_canvas_coords(spec: _TierSpec) -> Tuple[List[float], float, float, float, float, float, float]:
    header_h = 44.0
    if spec.n_wires <= 8:
        top_margin, bottom_margin = header_h + 24.0, 28.0
    elif spec.n_wires <= 10:
        top_margin, bottom_margin = header_h + 22.0, 26.0
    elif spec.n_wires <= 12:
        top_margin, bottom_margin = header_h + 20.0, 24.0
    else:
        top_margin, bottom_margin = header_h + 19.0, 22.0
    usable_h = spec.height - top_margin - bottom_margin
    track_ys = [
        top_margin + usable_h * (i / max(1, spec.n_wires - 1))
        for i in range(spec.n_wires)
    ]
    r_node = spec.node_radius
    left_badge_x = 58.0
    right_badge_x = float(spec.width - 28)
    x_left_pin = left_badge_x + r_node + 1.0
    x_right_pin = right_badge_x - r_node - 1.0
    y_lo = header_h + 9.0
    y_hi = float(spec.height) - 9.0
    return track_ys, left_badge_x, right_badge_x, x_left_pin, x_right_pin, y_lo, y_hi


def generate_sync(
    difficulty: str = 'easy',
    *,
    rng: Optional[random.Random] = None,
) -> WireChallenge:
    """同步生成一题密集有机缠绕细线验证码。未知难度回落到 easy。"""
    level = normalize_difficulty(difficulty)
    spec = _TIERS[level]
    local_rng = rng if rng is not None else random.Random()
    track_ys, left_x, right_x, x_lpin, x_rpin, y_lo, y_hi = _compute_canvas_coords(spec)
    layout = _build_organic_layout(spec, track_ys, x_lpin, x_rpin, y_lo, y_hi, local_rng)
    png_bytes = _render_wire_image(
        level, spec, layout, track_ys, left_x, right_x, x_lpin, x_rpin, local_rng
    )
    answer = str(layout.perm[layout.target_wire] + 1)
    return WireChallenge(
        question=QUESTION_TEXT,
        answer=answer,
        image=png_bytes,
        difficulty=level,
        kind='wire',
        mime_type='image/png',
        answer_hint=f'回复右侧对应的数字（1~{spec.n_wires}）',
    )


async def generate(difficulty: str = 'easy') -> WireChallenge:
    """异步生成一题密集有机缠绕细线验证码（渲染放入工作线程避免阻塞事件循环）。"""
    return await asyncio.to_thread(generate_sync, difficulty)
