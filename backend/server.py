"""AWMC-Verify FastAPI 验证服务端。

提供：
- ``GET  /``                         重定向至 ``/demo``
- ``GET  /demo``                     开发者游乐场页面
- ``/static/*``                      静态托管 ``frontend/``（含 ``awmc-verify.js``）
- ``GET  /health``                   服务健康检查
- ``GET  /api/captcha/types``        返回支持的 5 种视觉题型与难度列表
- ``POST /api/captcha/challenge``    签发一次性视觉验证码题目（返回 data URL 与智能作答元数据）
- ``POST /api/captcha/verify``       校验用户作答并签发短期 HMAC-SHA256 ``pass_token``
- ``POST /api/captcha/validate-pass`` 业务后端提交表单时执行一次性服务端验签
"""
from __future__ import annotations

import argparse
import base64
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

try:
    from .engine_adapter import DIFFICULTIES, WEB_CAPTCHA_TYPES, CaptchaEngineAdapter, default_adapter
    from .store import ChallengeStore
except ImportError:
    from engine_adapter import DIFFICULTIES, WEB_CAPTCHA_TYPES, CaptchaEngineAdapter, default_adapter  # type: ignore[no-redef]
    from store import ChallengeStore  # type: ignore[no-redef]

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"


class ChallengeRequest(BaseModel):
    types: Union[List[str], str] = Field(
        default_factory=lambda: ["maimai", "wire"],
        description="单选或多选题型列表，支持数组或逗号分隔字符串。",
    )
    difficulty: str = Field(
        default="medium",
        description="难度档位：easy / medium / hard / devil。",
    )
    max_attempts: int = Field(
        default=1,
        ge=1,
        le=5,
        description="单题最大允许尝试次数（1~5）。",
    )
    ttl_seconds: int = Field(
        default=90,
        ge=15,
        le=600,
        description="题目有效期（秒，默认 90）。",
    )
    exclude_kind: Optional[str] = Field(
        default=None,
        description="可选：多选随机池中尽量避开的上一题内部 kind。",
    )


def _policy_cap(name: str, low: int, high: int) -> int:
    value = int(os.environ.get(name, high))
    if not low <= value <= high:
        raise ValueError(f"{name} must be in [{low}, {high}]")
    return value


@dataclass(frozen=True)
class ChallengePolicy:
    """Deployment limits, independent of the widget and its client-supplied hints."""

    types: Tuple[str, ...]
    min_difficulty: str
    max_attempts: int
    max_ttl: int

    @classmethod
    def from_env(cls) -> ChallengePolicy:
        raw = os.environ.get("AWMC_VERIFY_TYPES")
        pool = tuple(dict.fromkeys(t.strip().lower() for t in raw.split(","))) if raw is not None else ()
        if any(t not in WEB_CAPTCHA_TYPES for t in pool):
            raise ValueError("AWMC_VERIFY_TYPES must list valid public challenge types")
        floor = os.environ.get("AWMC_VERIFY_MIN_DIFFICULTY", "easy").strip().lower()
        if floor not in DIFFICULTIES:
            raise ValueError("Invalid AWMC_VERIFY_MIN_DIFFICULTY")
        return cls(
            types=pool,
            min_difficulty=floor,
            max_attempts=_policy_cap("AWMC_VERIFY_MAX_ATTEMPTS", 1, 5),
            max_ttl=_policy_cap("AWMC_VERIFY_MAX_TTL_SECONDS", 15, 600),
        )

    def difficulty(self, requested: str) -> str:
        return DIFFICULTIES[max(DIFFICULTIES.index(requested), DIFFICULTIES.index(self.min_difficulty))]


class VerifyRequest(BaseModel):
    token: str = Field(..., min_length=1, description="题目签发时返回的一次性 challenge token。")
    answer: str = Field(..., description="用户提交的答案。")
    elapsed_ms: Optional[int] = Field(
        default=None,
        ge=0,
        description="客户端记录的作答耗时（毫秒）。",
    )


class ValidatePassRequest(BaseModel):
    pass_token: str = Field(..., min_length=1, description="核验通过后签发的 HMAC-SHA256 pass_token。")


def _parse_cors_origins() -> List[str]:
    raw = os.environ.get("AWMC_VERIFY_CORS_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    return [item.strip() for item in raw.split(",") if item.strip()]


def create_app(
    *,
    adapter: Optional[CaptchaEngineAdapter] = None,
    store: Optional[ChallengeStore] = None,
    frontend_dir: Optional[Path] = None,
) -> FastAPI:
    """构建 AWMC-Verify FastAPI 应用实例，便于独立部署或单测注入自定义 Store。"""
    engine_adapter = adapter or default_adapter
    challenge_store = store or ChallengeStore()
    policy = ChallengePolicy.from_env()
    static_root = (frontend_dir or FRONTEND_DIR).resolve()

    application = FastAPI(
        title="AWMC-Verify",
        description="舞萌元素多模态抗 VLM 网页人机验证服务（Web Component + REST API）",
        version="0.1.0",
    )
    application.state.adapter = engine_adapter
    application.state.store = challenge_store

    origins = _parse_cors_origins()
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if static_root.is_dir():
        application.mount("/static", StaticFiles(directory=str(static_root)), name="static")

    @application.get("/", include_in_schema=False)
    async def root_redirect() -> RedirectResponse:
        return RedirectResponse(url="/demo", status_code=307)

    @application.get("/demo", include_in_schema=False)
    async def demo_page() -> FileResponse:
        demo_file = static_root / "demo.html"
        if not demo_file.is_file():
            raise HTTPException(status_code=404, detail="demo.html not found")
        return FileResponse(demo_file, media_type="text/html; charset=utf-8")

    @application.get("/health")
    async def health() -> Dict[str, Any]:
        return {
            "ok": True,
            "service": "AWMC-Verify",
            "version": "0.1.0",
            **challenge_store.stats(),
        }

    @application.get("/api/captcha/types")
    async def get_captcha_types() -> Dict[str, Any]:
        return {
            "service": "AWMC-Verify",
            "types": engine_adapter.list_types(),
            "difficulties": engine_adapter.list_difficulties(),
            "defaults": {
                "types": list(policy.types) or ["maimai", "wire"],
                "difficulty": policy.difficulty("medium"),
                "max_attempts": 1,
                "ttl_seconds": min(90, policy.max_ttl),
            },
        }

    @application.post("/api/captcha/challenge")
    async def create_challenge(req: ChallengeRequest) -> Dict[str, Any]:
        try:
            generated = await engine_adapter.generate(
                types=policy.types or req.types,
                difficulty=policy.difficulty(engine_adapter.normalize_difficulty(req.difficulty)),
                # A locked pool must not be narrowed by an untrusted previous-kind hint.
                exclude_kind=None if policy.types else req.exclude_kind,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail="生成验证码失败，请稍后重试。") from exc

        if ((policy.types and generated.public_type not in policy.types)
                or generated.difficulty not in DIFFICULTIES
                or generated.difficulty != policy.difficulty(generated.difficulty)):
            raise HTTPException(status_code=503, detail="验证码暂不可用，请稍后重试。")

        record = challenge_store.create(
            kind=generated.kind,
            public_type=generated.public_type,
            difficulty=generated.difficulty,
            answer=generated.answer,
            ttl_seconds=min(req.ttl_seconds, policy.max_ttl),
            max_attempts=min(req.max_attempts, policy.max_attempts),
        )

        image_b64 = base64.b64encode(generated.image).decode("ascii")
        image_data_url = f"data:{generated.mime_type};base64,{image_b64}"

        return {
            "token": record.token,
            "kind": generated.kind,
            "type": generated.public_type,
            "type_label": generated.type_label,
            "difficulty": generated.difficulty,
            "difficulty_label": generated.difficulty_label,
            "question": generated.question,
            "answer_hint": generated.answer_hint,
            "mime_type": generated.mime_type,
            "image_data_url": image_data_url,
            "input_mode": generated.input_mode,
            "options": list(generated.options),
            "digits": generated.digits,
            "ttl_seconds": int(round(record.expires_at - record.created_at)),
            "expires_at": int(record.expires_at),
            "max_attempts": record.max_attempts,
        }

    @application.post("/api/captcha/verify")
    async def verify_challenge(req: VerifyRequest) -> Dict[str, Any]:
        result = challenge_store.verify(
            token=req.token,
            answer=req.answer,
            elapsed_ms=req.elapsed_ms,
            answer_matcher=engine_adapter.answer_matches,
        )
        payload: Dict[str, Any] = {
            "ok": result.ok,
            "status": result.status,
            "message": result.message,
        }
        if result.pass_token is not None:
            payload["pass_token"] = result.pass_token
        if result.pass_expires_at is not None:
            payload["pass_expires_at"] = result.pass_expires_at
        if result.attempts_left is not None:
            payload["attempts_left"] = result.attempts_left
        if result.kind is not None:
            payload["kind"] = result.kind
        if result.elapsed_ms is not None:
            payload["elapsed_ms"] = result.elapsed_ms
        return payload

    @application.post("/api/captcha/validate-pass")
    async def validate_pass(req: ValidatePassRequest) -> Dict[str, Any]:
        res = challenge_store.validate_pass(req.pass_token, consume=True)
        payload: Dict[str, Any] = {"valid": res.valid}
        if res.expires_at is not None:
            payload["expires_at"] = res.expires_at
        if res.issued_at is not None:
            payload["issued_at"] = res.issued_at
        if res.kind is not None:
            payload["kind"] = res.kind
        if res.difficulty is not None:
            payload["difficulty"] = res.difficulty
        if res.elapsed_ms is not None:
            payload["elapsed_ms"] = res.elapsed_ms
        if res.reason is not None:
            payload["reason"] = res.reason
        return payload

    return application


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the AWMC-Verify server.")
    parser.add_argument("--host", default=os.environ.get("AWMC_VERIFY_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("AWMC_VERIFY_PORT", "8088")),
    )
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development.")
    args = parser.parse_args()

    import uvicorn

    uvicorn.run(
        "backend.server:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        app_dir=str(Path(__file__).resolve().parents[1]),
    )


if __name__ == "__main__":
    main()
