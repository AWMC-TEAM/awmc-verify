"""AWMC-Verify 端到端 API 与安全闭环测试（使用 fastapi.testclient.TestClient）。"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

from fastapi.testclient import TestClient

KIT_ROOT = Path(__file__).resolve().parents[1]
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

from backend.engine_adapter import CaptchaEngineAdapter
from backend.server import create_app
from backend.store import ChallengeStore


def _decode_data_url(data_url: str) -> tuple[str, bytes]:
    assert data_url.startswith("data:"), f"expected data URL, got: {data_url[:40]}"
    header, b64 = data_url.split(",", 1)
    mime = header[len("data:") :].split(";", 1)[0]
    return mime, base64.b64decode(b64)


def test_static_demo_and_types() -> None:
    app = create_app(store=ChallengeStore(secret_key="test-secret-static"))
    client = TestClient(app)

    # Root redirects to /demo
    r_root = client.get("/", follow_redirects=False)
    assert r_root.status_code in (302, 307), f"unexpected root status: {r_root.status_code}"
    assert r_root.headers["location"] == "/demo"

    # Demo HTML & Web Component JS served
    r_demo = client.get("/demo")
    assert r_demo.status_code == 200
    assert "AWMC-Verify" in r_demo.text
    assert "<awmc-verify" in r_demo.text

    r_js = client.get("/static/awmc-verify.js")
    assert r_js.status_code == 200
    assert "awmc-verify" in r_js.text

    # Types catalog lists all 5 visual types
    r_types = client.get("/api/captcha/types")
    assert r_types.status_code == 200
    payload = r_types.json()
    assert payload["service"] == "AWMC-Verify"
    type_ids = [t["id"] for t in payload["types"]]
    assert type_ids == ["maimai", "wire", "note", "motion", "mirror"], type_ids
    diff_ids = [d["id"] for d in payload["difficulties"]]
    assert diff_ids == ["easy", "medium", "hard", "devil"], diff_ids


def test_all_five_types_generation_and_headers() -> None:
    store = ChallengeStore(secret_key="test-secret-5types")
    adapter = CaptchaEngineAdapter()
    app = create_app(adapter=adapter, store=store)
    client = TestClient(app)

    expected_specs = [
        ("maimai", "chara", "image/png", b"\x89PNG\r\n\x1a\n", "choice"),
        ("wire", "wire", "image/png", b"\x89PNG\r\n\x1a\n", "choice"),
        ("note", "note", "image/png", b"\x89PNG\r\n\x1a\n", "choice"),
        ("motion", "motion", "image/gif", b"GIF8", "digits"),
        ("mirror", "mirror", "image/png", b"\x89PNG\r\n\x1a\n", "choice"),
    ]

    for req_type, expected_kind, expected_mime, magic_prefix, expected_mode in expected_specs:
        resp = client.post(
            "/api/captcha/challenge",
            json={"types": [req_type], "difficulty": "medium", "max_attempts": 1, "ttl_seconds": 90},
        )
        assert resp.status_code == 200, f"{req_type} failed: {resp.text}"
        data = resp.json()
        assert data["kind"] == expected_kind, f"{req_type} got kind={data['kind']}"
        assert data["type"] == req_type
        assert data["mime_type"] == expected_mime
        assert data["input_mode"] == expected_mode
        assert data["token"]
        assert data["question"]

        mime, raw_bytes = _decode_data_url(data["image_data_url"])
        assert mime == expected_mime
        assert raw_bytes.startswith(magic_prefix), f"{req_type} bad magic: {raw_bytes[:10]!r}"
        assert len(raw_bytes) > 1024, f"{req_type} image unexpectedly tiny: {len(raw_bytes)}"

        # Check answer exists in store & matches UI option spec
        rec = store._challenges[data["token"]]
        if expected_mode == "choice":
            assert len(data["options"]) >= 4
            assert rec.answer in data["options"], f"{req_type} answer {rec.answer!r} not in {data['options']}"
        else:
            assert data["options"] == []
            assert data["digits"] == len(rec.answer)
            assert rec.answer.isdigit()


def test_retry_exhaustion_and_replay_block() -> None:
    store = ChallengeStore(secret_key="test-secret-retry")
    app = create_app(store=store)
    client = TestClient(app)

    # Issue a challenge with max_attempts = 2
    r_ch = client.post(
        "/api/captcha/challenge",
        json={"types": ["wire"], "difficulty": "easy", "max_attempts": 2, "ttl_seconds": 90},
    )
    assert r_ch.status_code == 200
    token = r_ch.json()["token"]
    correct_answer = store._challenges[token].answer
    wrong_answer = "99999" if correct_answer != "99999" else "88888"

    # First wrong answer -> status=wrong, attempts_left=1
    r_w1 = client.post(
        "/api/captcha/verify",
        json={"token": token, "answer": wrong_answer, "elapsed_ms": 1200},
    )
    assert r_w1.status_code == 200
    d1 = r_w1.json()
    assert d1["ok"] is False
    assert d1["status"] == "wrong"
    assert d1["attempts_left"] == 1
    assert "pass_token" not in d1

    # Second wrong answer -> status=exhausted, attempts_left=0, token deleted
    r_w2 = client.post(
        "/api/captcha/verify",
        json={"token": token, "answer": wrong_answer, "elapsed_ms": 2100},
    )
    assert r_w2.status_code == 200
    d2 = r_w2.json()
    assert d2["ok"] is False
    assert d2["status"] == "exhausted"
    assert d2["attempts_left"] == 0
    assert token not in store._challenges

    # Even submitting the correct answer afterwards is blocked as invalid
    r_w3 = client.post(
        "/api/captcha/verify",
        json={"token": token, "answer": correct_answer, "elapsed_ms": 2500},
    )
    assert r_w3.status_code == 200
    assert r_w3.json()["ok"] is False
    assert r_w3.json()["status"] == "invalid"


def test_verify_pass_token_and_one_time_validation() -> None:
    store = ChallengeStore(secret_key="test-secret-pass")
    app = create_app(store=store)
    client = TestClient(app)

    # Multi-type pool (comma-separated string & list both supported)
    r_ch = client.post(
        "/api/captcha/challenge",
        json={"types": ["maimai", "wire"], "difficulty": "medium", "max_attempts": 2, "ttl_seconds": 90},
    )
    assert r_ch.status_code == 200
    ch = r_ch.json()
    token = ch["token"]
    assert ch["type"] in ("maimai", "wire")
    correct_answer = store._challenges[token].answer

    # Correct verification -> issues HMAC-SHA256 pass_token & deletes challenge
    r_ok = client.post(
        "/api/captcha/verify",
        json={"token": token, "answer": correct_answer, "elapsed_ms": 2430},
    )
    assert r_ok.status_code == 200
    ok_data = r_ok.json()
    assert ok_data["ok"] is True
    assert ok_data["status"] == "passed"
    assert ok_data["elapsed_ms"] == 2430
    pass_token = ok_data["pass_token"]
    assert isinstance(pass_token, str) and "." in pass_token
    assert token not in store._challenges

    # Replay of the same challenge token must fail
    r_replay = client.post(
        "/api/captcha/verify",
        json={"token": token, "answer": correct_answer, "elapsed_ms": 2600},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["ok"] is False
    assert r_replay.json()["status"] == "invalid"

    # Tampered pass_token must be rejected
    tampered = pass_token[:-4] + ("AAAA" if not pass_token.endswith("AAAA") else "BBBB")
    r_tamper = client.post("/api/captcha/validate-pass", json={"pass_token": tampered})
    assert r_tamper.status_code == 200
    assert r_tamper.json()["valid"] is False

    # First server-side validate-pass -> valid=True
    r_val1 = client.post("/api/captcha/validate-pass", json={"pass_token": pass_token})
    assert r_val1.status_code == 200
    v1 = r_val1.json()
    assert v1["valid"] is True
    assert isinstance(v1["expires_at"], int)
    assert v1["elapsed_ms"] == 2430

    # Second server-side validate-pass -> one-time consumption blocks replay!
    r_val2 = client.post("/api/captcha/validate-pass", json={"pass_token": pass_token})
    assert r_val2.status_code == 200
    v2 = r_val2.json()
    assert v2["valid"] is False
    assert v2["reason"] == "already_consumed_or_unknown"


def test_ttl_expiration_and_invalid_type() -> None:
    now = [1_700_000_000.0]
    store = ChallengeStore(secret_key="test-secret-ttl", clock=lambda: now[0])
    app = create_app(store=store)
    client = TestClient(app)

    # Unsupported type returns 400
    r_bad = client.post("/api/captcha/challenge", json={"types": ["unknown_xyz"]})
    assert r_bad.status_code == 400

    # Create challenge with ttl=30s and advance virtual clock past expiry
    r_ch = client.post(
        "/api/captcha/challenge",
        json={"types": "motion", "difficulty": "easy", "ttl_seconds": 30},
    )
    assert r_ch.status_code == 200
    token = r_ch.json()["token"]
    correct_answer = store._challenges[token].answer

    now[0] += 31.0
    r_exp = client.post("/api/captcha/verify", json={"token": token, "answer": correct_answer})
    assert r_exp.status_code == 200
    d_exp = r_exp.json()
    assert d_exp["ok"] is False
    assert d_exp["status"] == "expired"
    assert token not in store._challenges


def run_all() -> None:
    tests = [
        test_static_demo_and_types,
        test_all_five_types_generation_and_headers,
        test_retry_exhaustion_and_replay_block,
        test_verify_pass_token_and_one_time_validation,
        test_ttl_expiration_and_invalid_type,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"ALL {len(tests)} AWMC-Verify E2E TESTS PASSED!")


if __name__ == "__main__":
    run_all()
