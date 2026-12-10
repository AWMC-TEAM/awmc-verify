"""统一视觉人机验证引擎：调度舞萌专项（音符辨识 + 防聚类曲绘镜像）/ 细线追踪 / 图形计数 / 动态噪点及多选随机池。

支持单选与逗号分隔的多选随机池（如 ``"maimai,wire"``、``"maimai,wire,nyan"``）：
- ``maimai``：舞萌谱面音符辨识（WiFi / EX 保护套 / 绝赞 / Touch Hold / 绝赞滑条 / 双特征交集 / 无理三押等，默认主力）；
- ``wire``：防 GPT 单色折返交叉细线追踪；
- ``nyan``：原版 NyanCaptcha 几何图形计数（保留）；
- ``mirror``：舞萌曲绘镜像找不同（保留为手动可选项，不进默认池）；
- ``motion``：动态噪点视差 GIF（保留为手动可选项，不进默认池）；
- 兼容保留 ``note``（等价 ``maimai``）与 ``mixed``（默认混合池：``maimai,wire,nyan``）。
"""
from __future__ import annotations

import base64
import random
import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

try:
    from . import (
        maimaidx_captcha_chara as _chara,
        maimaidx_captcha_mirror as _mirror,
        maimaidx_captcha_motion as _motion,
        maimaidx_captcha_note as _note,
        maimaidx_captcha_wire as _wire,
        maimaidx_nyancaptcha as _nyan,
    )
except (ImportError, ValueError):
    import maimaidx_captcha_chara as _chara
    import maimaidx_captcha_mirror as _mirror
    import maimaidx_captcha_motion as _motion
    import maimaidx_captcha_note as _note
    import maimaidx_captcha_wire as _wire
    import maimaidx_nyancaptcha as _nyan

DIFFICULTIES: Tuple[str, ...] = ('easy', 'medium', 'hard', 'devil')
DIFFICULTY_LABELS: Dict[str, str] = {
    'easy': '简单',
    'medium': '中等',
    'hard': '困难',
    'devil': '魔鬼',
}

# 面向管理后台多选面板的选项（maimai=舞萌蓝图角色主力，note/mirror/motion 保留手动可选不进默认池）
PRIMARY_VISUAL_TYPES: Tuple[str, ...] = ('maimai', 'wire', 'note', 'nyan', 'motion', 'mirror')
PRIMARY_JOIN_TYPES: Tuple[str, ...] = ('maimai', 'wire', 'note', 'nyan', 'motion', 'mirror', 'math', 'captcha')

VISUAL_CAPTCHA_TYPES: Tuple[str, ...] = ('maimai', 'chara', 'note', 'mirror', 'wire', 'motion', 'nyan', 'mixed')
JOIN_CAPTCHA_TYPES: Tuple[str, ...] = ('maimai', 'chara', 'note', 'mirror', 'wire', 'motion', 'nyan', 'mixed', 'math', 'captcha')

# 默认配置：
# - 入群验证默认舞萌专项（maimai）
# - 签到与邮箱验证默认舞萌专项 + 细线追踪随机（maimai,wire），不含 motion
# - 人机验证挑战默认舞萌专项 + 细线追踪 + 原版图形计数（maimai,wire,nyan），不含 motion
DEFAULT_JOIN_CAPTCHA_TYPE = 'maimai'
DEFAULT_GATE_CAPTCHA_TYPE = 'maimai,wire'
DEFAULT_CHALLENGE_CAPTCHA_TYPE = 'maimai,wire,nyan'

CAPTCHA_TYPE_LABELS: Dict[str, str] = {
    'maimai': '舞萌验证',
    'chara': '舞萌角色',
    'note': '舞萌音符',
    'mirror': '镜像找不同',
    'wire': '细线追踪',
    'motion': '动态噪点',
    'nyan': '图形计数',
    'mixed': '默认混合',
    'math': '算术运算',
    'captcha': '4位字符验证码',
}

CAPTCHA_TYPE_SHORT_DESCS: Dict[str, str] = {
    'maimai': '舞萌蓝图单色主流角色辨识（纱露朵/拉兹/雪纺/乙姬/莎玛/牛奶/黑姬/百合咲美香/迪拉熊，推荐主力）',
    'chara': '舞萌蓝图单色主流角色辨识（同 maimai）',
    'note': '舞萌官方谱面音符与交叉滑条追踪（单大圆盘滑条追踪 / 撞尾 / 无理配置 / WiFi / EX 保护套）',
    'mirror': '舞萌曲绘镜像找不同（已加外圈音符，保留可选，默认不勾）',
    'wire': '单色密集有机缠绕曲线追踪（无平台防 AI 追踪）',
    'motion': '3px 护眼动态噪点视差 GIF（单帧全雪花，AI 0% 破解率，可按需勾选）',
    'nyan': '原版 NyanCaptcha 几何图形条件计数（需已安装 Go 二进制）',
    'mixed': '舞萌验证 + 细线追踪 + 可用图形计数随机抽取（不含动图与镜像）',
    'math': '简单四则算术题（纯文字）',
    'captcha': '4 位防混淆英数字符（纯文字）',
}

_VISUAL_ALIASES: Dict[str, str] = {
    'maimai': 'maimai', 'mai': 'maimai', '舞萌': 'maimai', '舞萌验证': 'maimai', '舞萌专项': 'maimai',
    'chara': 'chara', 'char': 'chara', 'partner': 'chara', '角色': 'chara', '舞萌角色': 'chara',
    '旅行伙伴': 'chara', '伙伴': 'chara', '搭档': 'chara', '看板娘': 'chara',
    'note': 'note', 'notes': 'note', '音符': 'note', '舞萌音符': 'note', '谱面': 'note', 'wifi': 'note',
    'mirror': 'mirror', 'flip': 'mirror', '镜像': 'mirror', '镜像找不同': 'mirror',
    '找不同': 'mirror', '翻转': 'mirror', '曲绘': 'mirror', '贴图': 'mirror',
    'wire': 'wire', 'line': 'wire', 'path': 'wire', 'trace': 'wire',
    '连线': 'wire', '细线': 'wire', '细线追踪': 'wire', '交叉': 'wire', '走线': 'wire', '路线': 'wire',
    'motion': 'motion', 'gif': 'motion', '动图': 'motion', '动态': 'motion',
    '噪点': 'motion', '动态噪点': 'motion', '雪花': 'motion',
    'nyan': 'nyan', 'nyancaptcha': 'nyan', '图形': 'nyan', '数图形': 'nyan',
    '图形计数': 'nyan', '几何': 'nyan', '原版': 'nyan', '旧版': 'nyan',
    'mixed': 'mixed', 'mix': 'mixed', 'random': 'mixed',
    '混合': 'mixed', '随机': 'mixed', '随机混合': 'mixed', '综合': 'mixed', '全套': 'mixed',
}

_TEXT_ALIASES: Dict[str, str] = {
    'math': 'math', '算术': 'math', '算术题': 'math', '数学': 'math', '计算': 'math',
    'captcha': 'captcha', '字符': 'captcha', '验证码': 'captcha', '字符验证码': 'captcha',
}

_MULTI_SEP_RE = re.compile(r'[,，、;；+/|\s]+')


@dataclass(frozen=True)
class CaptchaChallenge:
    question: str
    answer: str
    image: bytes
    difficulty: str
    kind: str = 'note'
    mime_type: str = 'image/png'
    answer_hint: str = ''

    def image_segment_uri(self) -> str:
        return 'base64://' + base64.b64encode(self.image).decode('ascii')


def normalize_difficulty(value, *, default: str = 'easy') -> str:
    text = str(value or '').strip().lower()
    aliases = {
        '简单': 'easy', '易': 'easy', 'e': 'easy', '1': 'easy',
        '中等': 'medium', '普通': 'medium', '中': 'medium', 'm': 'medium', '2': 'medium',
        '困难': 'hard', '难': 'hard', 'h': 'hard', '3': 'hard',
        '魔鬼': 'devil', '地狱': 'devil', '恶魔': 'devil', 'd': 'devil', '4': 'devil',
    }
    text = aliases.get(text, text)
    if text in DIFFICULTIES:
        return text
    return default if default in DIFFICULTIES else 'easy'


def parse_captcha_type(value, *, allow_text_types: bool = False) -> Optional[str]:
    text = str(value or '').strip().lower()
    if not text:
        return None
    if text in _VISUAL_ALIASES:
        return _VISUAL_ALIASES[text]
    if allow_text_types and text in _TEXT_ALIASES:
        return _TEXT_ALIASES[text]
    if allow_text_types:
        if any(k in text for k in ('字符', 'captcha')):
            return 'captcha'
        if any(k in text for k in ('算术', '数学', 'math')):
            return 'math'
    if any(k in text for k in ('舞萌角色', '角色', '伙伴', '搭档', 'chara')):
        return 'chara'
    if any(k in text for k in ('舞萌音符', '音符', 'note')):
        return 'note'
    if any(k in text for k in ('舞萌', 'maimai')):
        return 'maimai'
    if any(k in text for k in ('镜像', '翻转', '找不同', '曲绘', '贴图', 'mirror')):
        return 'mirror'
    if any(k in text for k in ('连线', '细线', '交叉', '走线', 'wire')):
        return 'wire'
    if any(k in text for k in ('动图', '动态', '噪点', '雪花', 'gif', 'motion')):
        return 'motion'
    if any(k in text for k in ('混合', '随机', '综合', 'mix')):
        return 'mixed'
    if any(k in text for k in ('图形', '几何', 'nyan', '原版', '旧版')):
        return 'nyan'
    return None


def _split_raw_types(value: Union[str, Sequence[str], None]) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        tokens: List[str] = []
        for item in value:
            tokens.extend(t for t in _MULTI_SEP_RE.split(str(item or '').strip()) if t)
        return tokens
    text = str(value).strip()
    if not text:
        return []
    return [t for t in _MULTI_SEP_RE.split(text) if t]


def parse_captcha_types(
    value: Union[str, Sequence[str], None],
    *,
    allow_text_types: bool = False,
) -> Optional[List[str]]:
    """解析单选或多选题型列表（支持逗号/空格/+/顿号分隔或数组）。任一项非法或为空返回 None。"""
    tokens = _split_raw_types(value)
    if not tokens:
        return None
    result: List[str] = []
    seen = set()
    for token in tokens:
        parsed = parse_captcha_type(token, allow_text_types=allow_text_types)
        if parsed is None:
            return None
        if parsed not in seen:
            seen.add(parsed)
            result.append(parsed)
    return result or None


def serialize_captcha_types(types: Iterable[str]) -> str:
    deduped = list(dict.fromkeys(str(t).strip().lower() for t in types if str(t).strip()))
    return ','.join(deduped)


def normalize_captcha_types(
    value: Union[str, Sequence[str], None],
    *,
    allow_text_types: bool = False,
    default: str = DEFAULT_GATE_CAPTCHA_TYPE,
) -> List[str]:
    parsed = parse_captcha_types(value, allow_text_types=allow_text_types)
    if parsed:
        return parsed
    fallback = parse_captcha_types(default, allow_text_types=allow_text_types)
    return fallback or ['maimai']


def normalize_captcha_type(
    value: Union[str, Sequence[str], None],
    *,
    allow_text_types: bool = False,
    default: str = DEFAULT_GATE_CAPTCHA_TYPE,
) -> str:
    """规范化为单选或逗号分隔多选字符串（例如 ``'maimai'`` 或 ``'maimai,wire'``）。"""
    return serialize_captcha_types(
        normalize_captcha_types(value, allow_text_types=allow_text_types, default=default)
    )


def is_visual_type(value) -> bool:
    """单选为视觉题型，或多选池中至少包含一项视觉题型时返回 True。"""
    parsed = parse_captcha_types(value, allow_text_types=True)
    if not parsed:
        return False
    return any(item in VISUAL_CAPTCHA_TYPES for item in parsed)


def is_multi_type(value) -> bool:
    parsed = parse_captcha_types(value, allow_text_types=True) or []
    return len(parsed) > 1 or 'mixed' in parsed


def type_label(captcha_type: Union[str, Sequence[str]]) -> str:
    parsed = parse_captcha_types(captcha_type, allow_text_types=True)
    if not parsed:
        key = str(captcha_type or '').strip().lower()
        return CAPTCHA_TYPE_LABELS.get(key, key or CAPTCHA_TYPE_LABELS['maimai'])
    if len(parsed) == 1:
        return CAPTCHA_TYPE_LABELS.get(parsed[0], parsed[0])
    return ' + '.join(CAPTCHA_TYPE_LABELS.get(item, item) for item in parsed)


def available(captcha_type: Union[str, Sequence[str]] = DEFAULT_GATE_CAPTCHA_TYPE) -> bool:
    items = normalize_captcha_types(captcha_type, allow_text_types=True)
    if len(items) == 1 and items[0] == 'nyan':
        return _nyan.available()
    return True


def nyancaptcha_available() -> bool:
    return _nyan.available()


def _wrap(challenge, *, default_kind: str, default_mime: str, default_hint: str) -> Optional[CaptchaChallenge]:
    if challenge is None:
        return None
    return CaptchaChallenge(
        question=str(challenge.question),
        answer=str(challenge.answer),
        image=bytes(challenge.image),
        difficulty=str(challenge.difficulty),
        kind=str(getattr(challenge, 'kind', '') or default_kind),
        mime_type=str(getattr(challenge, 'mime_type', '') or default_mime),
        answer_hint=str(getattr(challenge, 'answer_hint', '') or default_hint),
    )


def _expand_visual_pool(raw_types: Sequence[str]) -> List[str]:
    """展开多选视觉题型池（mixed 展开为 maimai + wire + 可用 nyan，默认不含 motion）。"""
    pool: List[str] = []
    seen = set()
    for item in raw_types:
        if item == 'mixed':
            expanded = ['maimai', 'wire']
            if _nyan.available():
                expanded.append('nyan')
            for sub in expanded:
                if sub not in seen:
                    seen.add(sub)
                    pool.append(sub)
        elif item in VISUAL_CAPTCHA_TYPES and item not in seen:
            seen.add(item)
            pool.append(item)
    return pool


async def _generate_single(
    kind: str,
    level: str,
    *,
    exclude_kind: Optional[str] = None,
    picker: random.Random,
) -> Optional[CaptchaChallenge]:
    if kind == 'maimai':
        kind = 'chara'

    if kind == 'chara':
        res = await _chara.generate(level)
        return _wrap(res, default_kind='chara', default_mime='image/png', default_hint='直接回复格子编号')
    if kind == 'note':
        res = await _note.generate(level)
        return _wrap(res, default_kind='note', default_mime='image/png', default_hint='直接回复格子编号')
    if kind == 'mirror':
        res = await _mirror.generate(level)
        return _wrap(res, default_kind='mirror', default_mime='image/png', default_hint='直接回复格子编号')
    if kind == 'wire':
        res = await _wire.generate(level)
        return _wrap(res, default_kind='wire', default_mime='image/png', default_hint='直接回复右侧对应的数字')
    if kind == 'motion':
        res = await _motion.generate(level)
        return _wrap(res, default_kind='motion', default_mime='image/gif', default_hint='直接回复动图中显示的数字')
    if kind == 'nyan':
        res = await _nyan.generate(level)
        return _wrap(
            res,
            default_kind='nyan',
            default_mime='image/png',
            default_hint='直接回复一个数字（图形个数）',
        )
    return None


async def generate(
    captcha_type: Union[str, Sequence[str]] = DEFAULT_GATE_CAPTCHA_TYPE,
    difficulty: str = 'easy',
    *,
    exclude_kind: Optional[str] = None,
    rng: Optional[random.Random] = None,
) -> Optional[CaptchaChallenge]:
    """按单选或多选随机池生成一道视觉验证码。

    - 单选 ``nyan`` 且未安装 Go 二进制时返回 None（由调用方回退文字题）；
    - 多选池中若某项（如 ``nyan``）暂不可用，自动回落池中其余可用项；
    - 传入 ``exclude_kind`` 时在多选池中尽量避免连续两题重复。
    """
    types = normalize_captcha_types(captcha_type, allow_text_types=False, default=DEFAULT_GATE_CAPTCHA_TYPE)
    pool = _expand_visual_pool(types)
    if not pool:
        return None
    level = normalize_difficulty(difficulty)
    picker = rng or random

    # 多选池过滤掉暂不可用的 nyan（仅当池中还有其他可用题型时）
    if len(pool) > 1 and 'nyan' in pool and not _nyan.available():
        pool = [item for item in pool if item != 'nyan']

    # 尽量避免与上一题完全重复（注意 maimai 可产 note/mirror）
    candidates = list(pool)
    if exclude_kind and len(candidates) > 1:
        def _matches_prev(item: str) -> bool:
            if item == exclude_kind:
                return True
            if item == 'maimai' and exclude_kind == 'chara':
                return True
            return False

        filtered = [item for item in candidates if not _matches_prev(item)]
        if filtered:
            candidates = filtered

    chosen = picker.choice(candidates)
    result = await _generate_single(chosen, level, exclude_kind=exclude_kind, picker=picker)
    if result is not None:
        return result

    # 仅在多选池里尝试池中其他可用项；单选 nyan 失败照常返回 None
    if len(pool) > 1:
        others = [item for item in pool if item != chosen]
        picker.shuffle(others)
        for alt in others:
            res = await _generate_single(alt, level, exclude_kind=exclude_kind, picker=picker)
            if res is not None:
                return res
    return None


def pick_join_type(
    verification_type: Union[str, Sequence[str]],
    *,
    rng: Optional[random.Random] = None,
) -> str:
    """入群验证多选池抽签：从勾选的全部题型（含视觉与文字 math/captcha）中随机选出本次出题类型。"""
    types = normalize_captcha_types(
        verification_type, allow_text_types=True, default=DEFAULT_JOIN_CAPTCHA_TYPE,
    )
    picker = rng or random
    return picker.choice(types)


# ---------------------------------------------------------------- 答案解析与匹配
_FULLWIDTH = str.maketrans('０１２３４５６７８９', '0123456789')
_SHORT_NUM_RE = re.compile(
    r'^\s*(?:答案(?:是)?|是|第|选|编号(?:是)?)?\s*([0-9]{1,6})\s*[个号格]?\s*[。!！]?\s*$'
)
_DIGIT_TOKEN_RE = re.compile(r'[0-9]{1,6}')


def extract_answer(text: str) -> Optional[str]:
    """从用户回复中提取数字答案（支持 1~6 位阿拉伯/全角数字，及小额中文数字）。"""
    raw = str(text or '').strip().translate(_FULLWIDTH)
    if not raw:
        return None
    m = _SHORT_NUM_RE.match(raw)
    if m:
        digits = m.group(1)
        return str(int(digits)) if digits.startswith('0') else digits
    fallback = _nyan.extract_answer(raw)
    if fallback is not None:
        return fallback
    tokens = _DIGIT_TOKEN_RE.findall(raw)
    if len(tokens) == 1 and len(raw) <= 16:
        token = tokens[0]
        return str(int(token)) if token.startswith('0') else token
    return None


def answer_matches(expected: str, raw: str) -> bool:
    got = extract_answer(raw)
    if got is None:
        return False
    exp = str(expected or '').strip().translate(_FULLWIDTH)
    if got == exp:
        return True
    if got.isdigit() and exp.isdigit():
        return int(got) == int(exp)
    return False


def looks_like_answer(text: str) -> bool:
    cleaned = str(text or '').strip()
    return 0 < len(cleaned) <= 14 and extract_answer(cleaned) is not None
