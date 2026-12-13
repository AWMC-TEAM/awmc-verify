"""AWMC-Verify 视觉验证码引擎适配器。

优先从上级仓库 ``libraries/maimaidx_captcha_*`` 加载核心出题算法，也支持通过环境变量
独立运行：

- ``AWMC_VERIFY_LIB_DIR`` / ``MAIMAI_CAPTCHA_LIB_DIR``：指向包含 ``maimaidx_captcha_*.py`` 的目录；
- ``AWMC_VERIFY_STATIC_DIR`` / ``MAIMAI_CAPTCHA_STATIC_DIR``：指向静态资源根目录（字体 / 曲绘等）。
"""
from __future__ import annotations

import os
import re
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

WEB_CAPTCHA_TYPES: Tuple[str, ...] = ("maimai", "wire", "note", "motion", "mirror")
DIFFICULTIES: Tuple[str, ...] = ("easy", "medium", "hard", "devil")

DIFFICULTY_META: Tuple[Dict[str, str], ...] = (
    {"id": "easy", "label": "简单", "summary": "2×2 网格 / 8 线 / 3 位动图"},
    {"id": "medium", "label": "中等", "summary": "3×2 网格 / 10 线 / 4 位动图"},
    {"id": "hard", "label": "困难", "summary": "3×3 网格 / 12 线 / 4 位动图"},
    {"id": "devil", "label": "魔鬼", "summary": "4×3 网格 / 14 线 / 5 位动图"},
)

TYPE_CATALOG: Tuple[Dict[str, Any], ...] = (
    {
        "id": "maimai",
        "internal_kind": "chara",
        "label": "舞萌蓝图角色",
        "short_label": "蓝图角色",
        "description": "清透双色调蓝图印刷风舞萌主流旅行伙伴辨识，剥离发色/瞳色线索抗视觉模型蒙猜。",
        "media_type": "image/png",
        "input_mode": "choice",
        "recommended": True,
    },
    {
        "id": "wire",
        "internal_kind": "wire",
        "label": "有机细线追踪",
        "short_label": "细线追踪",
        "description": "全单色密集有机缠绕曲线追踪，无平台挖空，人眼 Gestalt 连续性秒追而 VLM 极易串轨。",
        "media_type": "image/png",
        "input_mode": "choice",
        "recommended": True,
    },
    {
        "id": "note",
        "internal_kind": "note",
        "label": "音符与交叉滑条",
        "short_label": "音符滑条",
        "description": "舞萌圆盘单大盘交叉滑条追踪与官方谱面音符特征辨识（WiFi / EX 保护套 / 绝赞等）。",
        "media_type": "image/png",
        "input_mode": "choice",
        "recommended": False,
    },
    {
        "id": "motion",
        "internal_kind": "motion",
        "label": "3px 护眼动态噪点",
        "short_label": "动态噪点",
        "description": "Random-Dot Kinematogram 动态视差 GIF，任意单帧纯雪花，播放时数字 0.3 秒立体浮现。",
        "media_type": "image/gif",
        "input_mode": "digits",
        "recommended": False,
    },
    {
        "id": "mirror",
        "internal_kind": "mirror",
        "label": "曲绘镜像找不同",
        "short_label": "镜像找不同",
        "description": "外圈音符干扰下的舞萌曲绘/贴图水平镜像手性辨识，高难度叠加任意角度旋转。",
        "media_type": "image/png",
        "input_mode": "choice",
        "recommended": False,
    },
)

_TYPE_BY_ID: Dict[str, Dict[str, Any]] = {item["id"]: item for item in TYPE_CATALOG}
_KIND_TO_PUBLIC_TYPE: Dict[str, str] = {
    "chara": "maimai",
    "maimai": "maimai",
    "wire": "wire",
    "note": "note",
    "motion": "motion",
    "mirror": "mirror",
}
_DIFFICULTY_LABELS: Dict[str, str] = {item["id"]: item["label"] for item in DIFFICULTY_META}

_GRID_COUNTS: Dict[str, int] = {"easy": 4, "medium": 6, "hard": 9, "devil": 12}
_WIRE_COUNTS: Dict[str, int] = {"easy": 8, "medium": 10, "hard": 12, "devil": 14}
_RANGE_RE = re.compile(r"1\s*[~～\-]\s*(\d{1,2})")


@dataclass(frozen=True)
class GeneratedChallenge:
    """适配器归一化后的验证码题目对象。"""

    public_type: str
    kind: str
    type_label: str
    difficulty: str
    difficulty_label: str
    question: str
    answer: str
    answer_hint: str
    image: bytes
    mime_type: str
    input_mode: str
    options: Tuple[str, ...]
    digits: Optional[int]


def _resolve_lib_dir() -> Path:
    candidates: List[Path] = []
    for env_key in ("AWMC_VERIFY_LIB_DIR", "MAIMAI_CAPTCHA_LIB_DIR"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            candidates.append(Path(raw).expanduser().resolve())

    kit_root = Path(__file__).resolve().parents[1]
    repo_root = kit_root.parent
    candidates.extend(
        [
            kit_root / "libraries",
            repo_root / "libraries",
        ]
    )

    for path in candidates:
        if (path / "maimaidx_captcha_engine.py").is_file():
            return path

    searched = ", ".join(str(p) for p in candidates)
    raise RuntimeError(
        "无法找到 maimaidx_captcha_engine.py。"
        f"已搜索目录: {searched}。"
        "请设置环境变量 AWMC_VERIFY_LIB_DIR 或 MAIMAI_CAPTCHA_LIB_DIR 指向算法模块目录。"
    )


def _resolve_static_dir() -> Optional[Path]:
    for env_key in ("AWMC_VERIFY_STATIC_DIR", "MAIMAI_CAPTCHA_STATIC_DIR", "MAIMAIDXPATH"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    return None


def _ensure_nyan_stub_if_missing(lib_dir: Path) -> None:
    """独立运行时若未附带 Go 版 maimaidx_nyancaptcha.py，提供零依赖降级桩模块。"""
    if "maimaidx_nyancaptcha" in sys.modules:
        return
    if (lib_dir / "maimaidx_nyancaptcha.py").is_file():
        return

    stub = types.ModuleType("maimaidx_nyancaptcha")
    stub.available = lambda: False

    async def _unavailable(*_args: Any, **_kwargs: Any) -> None:
        return None

    stub.generate = _unavailable
    stub.extract_answer = lambda _text: None
    sys.modules["maimaidx_nyancaptcha"] = stub


class CaptchaEngineAdapter:
    """惰性加载底层舞萌视觉人机验证引擎并提供统一 Web 适配层。"""

    def __init__(
        self,
        lib_dir: Optional[Union[str, Path]] = None,
        static_dir: Optional[Union[str, Path]] = None,
    ) -> None:
        self._explicit_lib_dir = Path(lib_dir).expanduser().resolve() if lib_dir else None
        self._explicit_static_dir = Path(static_dir).expanduser().resolve() if static_dir else None
        self._engine: Optional[Any] = None
        self._loaded_lib_dir: Optional[Path] = None

    @property
    def lib_dir(self) -> Path:
        if self._loaded_lib_dir is not None:
            return self._loaded_lib_dir
        return self._explicit_lib_dir or _resolve_lib_dir()

    def _load_engine(self) -> Any:
        if self._engine is not None:
            return self._engine

        lib_dir = self._explicit_lib_dir or _resolve_lib_dir()
        lib_dir_str = str(lib_dir)
        if lib_dir_str not in sys.path:
            sys.path.insert(0, lib_dir_str)

        _ensure_nyan_stub_if_missing(lib_dir)

        import maimaidx_captcha_engine as engine  # type: ignore[import-not-found]

        static_dir = self._explicit_static_dir or _resolve_static_dir()
        if static_dir is not None:
            fake_cfg = types.SimpleNamespace(maimaidxpath=str(static_dir))
            for attr in ("_chara", "_note", "_mirror", "_wire", "_motion"):
                submod = getattr(engine, attr, None)
                if submod is not None and hasattr(submod, "maiconfig"):
                    setattr(submod, "maiconfig", fake_cfg)

        self._engine = engine
        self._loaded_lib_dir = lib_dir
        return engine

    def list_types(self) -> List[Dict[str, Any]]:
        return [dict(item) for item in TYPE_CATALOG]

    def list_difficulties(self) -> List[Dict[str, str]]:
        return [dict(item) for item in DIFFICULTY_META]

    def normalize_difficulty(self, value: Optional[str], *, default: str = "medium") -> str:
        engine = self._load_engine()
        return str(engine.normalize_difficulty(value, default=default))

    def normalize_types(
        self,
        raw_types: Union[str, Sequence[str], None],
        *,
        default: Sequence[str] = ("maimai", "wire"),
    ) -> List[str]:
        engine = self._load_engine()
        if raw_types is None or raw_types == "" or raw_types == []:
            return list(default)

        parsed = engine.parse_captcha_types(raw_types, allow_text_types=False)
        if not parsed:
            raise ValueError(
                f"不支持的验证码题型: {raw_types!r}。可选值: {', '.join(WEB_CAPTCHA_TYPES)}"
            )

        normalized: List[str] = []
        seen = set()
        for item in parsed:
            if item == "mixed":
                expanded = ["maimai", "wire"]
            elif item == "chara":
                expanded = ["maimai"]
            elif item in WEB_CAPTCHA_TYPES:
                expanded = [item]
            else:
                raise ValueError(
                    f"Web 组件不支持题型 {item!r}。可选值: {', '.join(WEB_CAPTCHA_TYPES)}"
                )
            for sub in expanded:
                if sub not in seen:
                    seen.add(sub)
                    normalized.append(sub)

        return normalized or list(default)

    def _infer_input_spec(
        self,
        kind: str,
        difficulty: str,
        question: str,
        answer_hint: str,
        answer: str,
    ) -> Tuple[str, Tuple[str, ...], Optional[int]]:
        if kind == "motion":
            digit_len = len(str(answer).strip()) or 4
            return "digits", (), digit_len

        max_choice: Optional[int] = None
        for text in (answer_hint, question):
            match = _RANGE_RE.search(text or "")
            if match:
                val = int(match.group(1))
                if 2 <= val <= 20:
                    max_choice = val
                    break

        if max_choice is None:
            if kind == "wire":
                max_choice = _WIRE_COUNTS.get(difficulty, 10)
            else:
                max_choice = _GRID_COUNTS.get(difficulty, 6)

        # The public option count must depend on the task, never on the secret.
        options = tuple(str(i) for i in range(1, max_choice + 1))
        if str(answer) not in options:
            raise RuntimeError("Challenge answer does not match its public choice range")
        return "choice", options, None

    async def generate(
        self,
        types: Union[str, Sequence[str], None] = ("maimai", "wire"),
        difficulty: str = "medium",
        *,
        exclude_kind: Optional[str] = None,
    ) -> GeneratedChallenge:
        engine = self._load_engine()
        norm_types = self.normalize_types(types)
        norm_diff = self.normalize_difficulty(difficulty, default="medium")

        exclude_internal = exclude_kind
        if exclude_internal == "maimai":
            exclude_internal = "chara"

        raw = await engine.generate(
            norm_types,
            norm_diff,
            exclude_kind=exclude_internal,
        )
        if raw is None:
            raise RuntimeError(f"生成验证码失败: types={norm_types}, difficulty={norm_diff}")

        kind = str(raw.kind)
        public_type = _KIND_TO_PUBLIC_TYPE.get(kind, kind)
        meta = _TYPE_BY_ID.get(public_type, {})
        input_mode, options, digits = self._infer_input_spec(
            kind=kind,
            difficulty=str(raw.difficulty),
            question=str(raw.question),
            answer_hint=str(raw.answer_hint),
            answer=str(raw.answer),
        )

        return GeneratedChallenge(
            public_type=public_type,
            kind=kind,
            type_label=str(meta.get("label") or public_type),
            difficulty=str(raw.difficulty),
            difficulty_label=_DIFFICULTY_LABELS.get(str(raw.difficulty), str(raw.difficulty)),
            question=str(raw.question),
            answer=str(raw.answer),
            answer_hint=str(raw.answer_hint),
            image=bytes(raw.image),
            mime_type=str(raw.mime_type or meta.get("media_type") or "image/png"),
            input_mode=input_mode,
            options=options,
            digits=digits,
        )

    def answer_matches(self, expected: str, raw: str) -> bool:
        engine = self._load_engine()
        return bool(engine.answer_matches(expected, raw))


default_adapter = CaptchaEngineAdapter()
