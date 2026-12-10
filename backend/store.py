"""AWMC-Verify 线程安全内存 ChallengeStore 与 HMAC-SHA256 一次性 pass_token 签发/验签。

安全特性：
- 一次性 challenge token，核验通过或次数耗尽/过期即立刻销毁，杜绝重放攻击；
- 支持可配置 TTL（默认 90s）与最大尝试次数（默认 1 次，可配 1~5 次）；
- 核验通过后签发短期 HMAC-SHA256 签名 ``pass_token``，服务端 ``validate_pass`` 采用
  常量时间验签 + jti 一次性消费表，供业务表单提交时二次核验。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + padding).encode("ascii"))


@dataclass
class ChallengeRecord:
    token: str
    kind: str
    public_type: str
    difficulty: str
    answer: str
    created_at: float
    expires_at: float
    max_attempts: int
    attempts_used: int = 0


@dataclass(frozen=True)
class VerifyResult:
    ok: bool
    status: str  # passed | wrong | exhausted | expired | invalid
    message: str
    pass_token: Optional[str] = None
    pass_expires_at: Optional[int] = None
    attempts_left: Optional[int] = None
    kind: Optional[str] = None
    elapsed_ms: Optional[int] = None


@dataclass(frozen=True)
class PassValidationResult:
    valid: bool
    expires_at: Optional[int] = None
    issued_at: Optional[int] = None
    kind: Optional[str] = None
    difficulty: Optional[str] = None
    elapsed_ms: Optional[int] = None
    reason: Optional[str] = None


class ChallengeStore:
    """线程安全内存挑战与一次性通行凭证存储。"""

    def __init__(
        self,
        *,
        secret_key: Optional[str] = None,
        default_ttl_seconds: int = 90,
        pass_ttl_seconds: int = 300,
        max_challenges: int = 10000,
        max_passes: int = 20000,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        raw_secret = (
            secret_key
            or os.environ.get("AWMC_VERIFY_SECRET", "").strip()
            or os.environ.get("MAIMAI_CAPTCHA_SECRET", "").strip()
        )
        self._secret: bytes = (
            raw_secret.encode("utf-8") if raw_secret else secrets.token_bytes(32)
        )
        self._default_ttl = max(15, int(default_ttl_seconds))
        self._pass_ttl = max(30, int(pass_ttl_seconds))
        self._max_challenges = max(100, int(max_challenges))
        self._max_passes = max(100, int(max_passes))
        self._clock = clock or time.time

        self._lock = threading.RLock()
        self._challenges: Dict[str, ChallengeRecord] = {}
        self._active_passes: Dict[str, float] = {}

    def _now(self) -> float:
        return float(self._clock())

    def _prune_locked(self, now: float) -> None:
        expired_tokens = [
            tok for tok, rec in self._challenges.items() if rec.expires_at <= now
        ]
        for tok in expired_tokens:
            self._challenges.pop(tok, None)

        if len(self._challenges) > self._max_challenges:
            overflow = len(self._challenges) - self._max_challenges
            oldest = sorted(self._challenges.items(), key=lambda kv: kv[1].created_at)[:overflow]
            for tok, _ in oldest:
                self._challenges.pop(tok, None)

        expired_passes = [jti for jti, exp in self._active_passes.items() if exp <= now]
        for jti in expired_passes:
            self._active_passes.pop(jti, None)

        if len(self._active_passes) > self._max_passes:
            overflow = len(self._active_passes) - self._max_passes
            oldest_passes = sorted(self._active_passes.items(), key=lambda kv: kv[1])[:overflow]
            for jti, _ in oldest_passes:
                self._active_passes.pop(jti, None)

    def create(
        self,
        *,
        kind: str,
        public_type: str,
        difficulty: str,
        answer: str,
        ttl_seconds: Optional[int] = None,
        max_attempts: int = 1,
    ) -> ChallengeRecord:
        now = self._now()
        ttl = self._default_ttl if ttl_seconds is None else max(15, min(600, int(ttl_seconds)))
        attempts = max(1, min(5, int(max_attempts)))
        token = secrets.token_urlsafe(24)

        record = ChallengeRecord(
            token=token,
            kind=str(kind),
            public_type=str(public_type),
            difficulty=str(difficulty),
            answer=str(answer),
            created_at=now,
            expires_at=now + ttl,
            max_attempts=attempts,
            attempts_used=0,
        )

        with self._lock:
            self._prune_locked(now)
            self._challenges[token] = record
        return record

    def _sign_pass_token_locked(
        self,
        *,
        now: float,
        kind: str,
        difficulty: str,
        elapsed_ms: Optional[int],
    ) -> tuple[str, int]:
        jti = secrets.token_urlsafe(18)
        iat = int(now)
        exp = int(now + self._pass_ttl)
        payload = {
            "iss": "awmc-verify",
            "jti": jti,
            "kind": kind,
            "difficulty": difficulty,
            "iat": iat,
            "exp": exp,
        }
        if elapsed_ms is not None:
            payload["elapsed_ms"] = int(elapsed_ms)

        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = _b64url_encode(payload_bytes)
        sig = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        token = f"{payload_b64}.{_b64url_encode(sig)}"
        self._active_passes[jti] = float(exp)
        return token, exp

    def verify(
        self,
        *,
        token: str,
        answer: str,
        elapsed_ms: Optional[int] = None,
        answer_matcher: Optional[Callable[[str, str], bool]] = None,
    ) -> VerifyResult:
        now = self._now()
        token_clean = str(token or "").strip()
        if not token_clean:
            return VerifyResult(ok=False, status="invalid", message="缺少验证凭证，请刷新题目后重试。")

        with self._lock:
            record = self._challenges.get(token_clean)
            if record is None:
                self._prune_locked(now)
                return VerifyResult(
                    ok=False,
                    status="invalid",
                    message="验证凭证无效或已被消费，请重新获取题目。",
                )

            if record.expires_at <= now:
                self._challenges.pop(token_clean, None)
                self._prune_locked(now)
                return VerifyResult(
                    ok=False,
                    status="expired",
                    attempts_left=0,
                    kind=record.kind,
                    message="验证题目已过期，请点击刷新获取新题。",
                )

            server_elapsed_ms = max(0, int((now - record.created_at) * 1000))
            final_elapsed_ms = (
                max(0, int(elapsed_ms))
                if elapsed_ms is not None and elapsed_ms >= 0
                else server_elapsed_ms
            )

            matcher = answer_matcher or (lambda exp, got: str(exp).strip() == str(got).strip())
            matched = bool(matcher(record.answer, str(answer or "")))

            if matched:
                self._challenges.pop(token_clean, None)
                pass_token, pass_exp = self._sign_pass_token_locked(
                    now=now,
                    kind=record.kind,
                    difficulty=record.difficulty,
                    elapsed_ms=final_elapsed_ms,
                )
                return VerifyResult(
                    ok=True,
                    status="passed",
                    pass_token=pass_token,
                    pass_expires_at=pass_exp,
                    attempts_left=max(0, record.max_attempts - record.attempts_used - 1),
                    kind=record.kind,
                    elapsed_ms=final_elapsed_ms,
                    message="人机验证已通过。",
                )

            record.attempts_used += 1
            attempts_left = max(0, record.max_attempts - record.attempts_used)
            if attempts_left <= 0:
                self._challenges.pop(token_clean, None)
                return VerifyResult(
                    ok=False,
                    status="exhausted",
                    attempts_left=0,
                    kind=record.kind,
                    elapsed_ms=final_elapsed_ms,
                    message="回答错误，本题尝试次数已用完，请刷新新题。",
                )

            return VerifyResult(
                ok=False,
                status="wrong",
                attempts_left=attempts_left,
                kind=record.kind,
                elapsed_ms=final_elapsed_ms,
                message=f"回答不正确，还可重试 {attempts_left} 次。",
            )

    def validate_pass(self, pass_token: str, *, consume: bool = True) -> PassValidationResult:
        """服务端一次性验签 ``pass_token``。"""
        now = self._now()
        raw = str(pass_token or "").strip()
        if not raw or "." not in raw:
            return PassValidationResult(valid=False, reason="malformed_token")

        parts = raw.split(".")
        if len(parts) != 2:
            return PassValidationResult(valid=False, reason="malformed_token")

        payload_b64, sig_b64 = parts
        expected_sig = hmac.new(
            self._secret, payload_b64.encode("ascii"), hashlib.sha256
        ).digest()
        try:
            got_sig = _b64url_decode(sig_b64)
        except Exception:
            return PassValidationResult(valid=False, reason="invalid_signature")

        if not hmac.compare_digest(expected_sig, got_sig):
            return PassValidationResult(valid=False, reason="invalid_signature")

        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return PassValidationResult(valid=False, reason="invalid_payload")

        if not isinstance(payload, dict) or payload.get("iss") != "awmc-verify":
            return PassValidationResult(valid=False, reason="invalid_issuer")

        jti = str(payload.get("jti") or "")
        exp = int(payload.get("exp") or 0)
        iat = int(payload.get("iat") or 0)
        if not jti or exp <= int(now):
            with self._lock:
                self._active_passes.pop(jti, None)
            return PassValidationResult(valid=False, expires_at=exp or None, reason="expired")

        with self._lock:
            self._prune_locked(now)
            stored_exp = self._active_passes.get(jti)
            if stored_exp is None:
                return PassValidationResult(
                    valid=False,
                    expires_at=exp,
                    reason="already_consumed_or_unknown",
                )
            if stored_exp <= now:
                self._active_passes.pop(jti, None)
                return PassValidationResult(valid=False, expires_at=exp, reason="expired")
            if consume:
                self._active_passes.pop(jti, None)

        return PassValidationResult(
            valid=True,
            expires_at=exp,
            issued_at=iat or None,
            kind=str(payload.get("kind") or "") or None,
            difficulty=str(payload.get("difficulty") or "") or None,
            elapsed_ms=(
                int(payload["elapsed_ms"])
                if payload.get("elapsed_ms") is not None
                else None
            ),
        )

    def stats(self) -> Dict[str, int]:
        now = self._now()
        with self._lock:
            self._prune_locked(now)
            return {
                "active_challenges": len(self._challenges),
                "active_pass_tokens": len(self._active_passes),
            }
