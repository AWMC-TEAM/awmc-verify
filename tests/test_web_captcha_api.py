"""AWMC-Verify 端到端 API 与安全闭环测试（使用 fastapi.testclient.TestClient）。"""
from __future__ import annotations

import base64
import os
import random
import sys
from pathlib import Path
from unittest.mock import patch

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


def test_server_owned_challenge_policy() -> None:
    limits = {
        "AWMC_VERIFY_TYPES": "wire,motion",
        "AWMC_VERIFY_MIN_DIFFICULTY": "medium",
        "AWMC_VERIFY_MAX_ATTEMPTS": "1",
        "AWMC_VERIFY_MAX_TTL_SECONDS": "60",
    }
    store = ChallengeStore(secret_key="test-policy")
    adapter = CaptchaEngineAdapter()
    with patch.dict(os.environ, limits):
        app = create_app(adapter=adapter, store=store)
    client = TestClient(app)
    defaults = client.get("/api/captcha/types").json()["defaults"]
    assert defaults == {"types": ["wire", "motion"], "difficulty": "medium",
                        "max_attempts": 1, "ttl_seconds": 60}

    with patch.object(adapter, "generate", wraps=adapter.generate) as generate:
        response = client.post("/api/captcha/challenge", json={
            "types": "mirror", "difficulty": "easy", "exclude_kind": "wire",
            "max_attempts": 5, "ttl_seconds": 600,
        })
        generate.assert_awaited_once_with(types=("wire", "motion"), difficulty="medium", exclude_kind=None)
    assert response.status_code == 200
    data = response.json()
    assert data["type"] in ("wire", "motion")
    assert data["difficulty"] == "medium"
    assert data["max_attempts"] == 1 and data["ttl_seconds"] == 60
    assert "answer" not in data
    record = store._challenges[data["token"]]
    assert record.expires_at - record.created_at == 60
    wrong = client.post("/api/captcha/verify", json={"token": record.token, "answer": ""})
    assert wrong.json()["status"] == "exhausted"
    assert record.token not in store._challenges

    # A minimum may raise difficulty, but never weaken a stronger request.
    stronger = client.post("/api/captcha/challenge", json={"difficulty": "hard", "ttl_seconds": 30})
    assert stronger.json()["difficulty"] == "hard" and stronger.json()["ttl_seconds"] == 30


def test_invalid_policy_fails_at_startup() -> None:
    for key, value in [
        ("TYPES", ""), ("TYPES", "wire,invalid"), ("MIN_DIFFICULTY", "invalid"),
        ("MAX_ATTEMPTS", "0"), ("MAX_TTL_SECONDS", "601"),
    ]:
        with patch.dict(os.environ, {"AWMC_VERIFY_" + key: value}):
            try:
                create_app()
            except ValueError:
                continue
            raise AssertionError(f"Expected invalid {key} to be rejected")


def test_choice_metadata_independent_of_answer() -> None:
    adapter = CaptchaEngineAdapter()
    for answer in ("1", "6"):
        mode, choices, digits = adapter._infer_input_spec("chara", "medium", "", "", answer)
        assert mode == "choice" and choices == tuple("123456") and digits is None
    try:
        adapter._infer_input_spec("chara", "medium", "", "", "7")
    except RuntimeError:
        return
    raise AssertionError("Inconsistent renderer metadata must stop issuance")


def test_grid_variation_preserves_layout() -> None:
    from libraries import maimaidx_captcha_chara as chara, maimaidx_captcha_mirror as mirror

    rng = random.Random(1234)
    for index in range(6):
        _, cells = chara._plan_cells("medium", "salt", index, 6, rng)
        assert [i for i, cell in enumerate(cells) if cell.is_target] == [index]
        assert all(-5 <= cell.angle_deg <= 5 and 0.96 <= cell.scale_factor <= 1 for cell in cells)
        assert len({cell.angle_deg for cell in cells}) == 6
    assert mirror._choose_angles("easy", 4, rng) == [0] * 4
    for difficulty, count in (("medium", 6), ("hard", 9), ("devil", 12)):
        angles = mirror._choose_angles(difficulty, count, rng)
        assert len(set(angles)) == count
        spacing, radius = (90, 5) if difficulty == "medium" else (15, 6)
        assert all(abs(a - round(a / spacing) * spacing) <= radius for a in angles)
        if difficulty == "medium":
            assert {round(a / 90) % 4 for a in angles} == {0, 1, 2, 3}
        # Verify that an asymmetric fallback shape stays inside the canvas.
        sprite = mirror._prepare_sprite_canvas(mirror._draw_vector_teapot(320), 160)
        for a in angles:
            image = mirror._render_cell_subject(sprite, 160, a)
            left, top, right, bottom = image.getbbox()
            assert 0 < left < right < image.width and 0 < top < bottom < image.height


def run_all() -> None:
    tests = [
        test_server_owned_challenge_policy,
        test_invalid_policy_fails_at_startup,
        test_choice_metadata_independent_of_answer,
        test_grid_variation_preserves_layout,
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
