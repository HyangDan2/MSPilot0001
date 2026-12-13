"""Stage 04 integration: alpha training on seeded Mock data, registry,
prediction identity, session-closed hook, and API surface.

Mock metrics verify wiring/numerics only — predictive power stays
UNVERIFIED and every record is labelled data_kind=mock.
"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="module")
def trained(seeded_services):
    result = seeded_services.alpha.train(
        provider="mock", interval="5m", horizon=12, strategy_id="momentum"
    )
    return seeded_services, result


def test_alpha_train_registers_all_baselines_with_identity(trained):
    svc, result = trained
    assert result["data_kind"] == "mock"
    assert result["predictive_power"] == "UNVERIFIED"
    assert result["provenance"]["samples"] > 1000
    assert result["provenance"]["revision_policy"].startswith("first-print")
    assert "survivorship" in result["provenance"]["survivorship_note"]
    algorithms = {m["algorithm"] for m in result["models"]}
    assert algorithms == {
        "empirical_frequency",
        "logistic_regression",
        "decision_tree",
        "gradient_boosting",
    }
    models = svc.alpha.list_models()
    assert len(models) >= 4
    for model in models:
        assert model["provider"] == "mock"
        assert model["data_kind"] == "mock"
        assert model["dataset_id"]
        assert model["experiment_id"]
        assert model["model_version"].startswith("alpha-1.0.0+")
        assert model["predictive_power"].startswith("UNVERIFIED")
    recommended = [m for m in models if m["status"] == "recommended"]
    assert len(recommended) == 1
    detail = svc.alpha.get_model(recommended[0]["model_id"])
    assert detail["metrics"]["calibration_curve"] is not None
    assert detail["metrics"]["split"]["purged_train"] >= 0
    assert detail["artifact_summary"]["calibration_method"] in ("isotonic", "platt")


def test_alpha_ranking_candidates_identity_and_persistence(trained):
    svc, _result = trained
    model_id = svc.alpha.recommended_model_id("mock", "5m")
    assert model_id
    ranking = svc.alpha.predict_ranking(model_id)
    assert ranking["data_kind"] == "mock"
    assert ranking["predictive_power"] == "UNVERIFIED"
    assert ranking["candidates"], "latest momentum signals expected"
    for cand in ranking["candidates"]:
        assert cand["strategy_id"] == "momentum"
        assert cand["strategy_version"]
        # Separated quantities, never conflated.
        assert "score" in cand and "profit_probability" in cand
        assert "target_hit_probability" in cand
        assert "net_expected_return" in cand and "trading_cost" in cand
        if cand["abstain"]:
            assert cand["abstain_reason"]
            assert cand["rank"] is None
        else:
            assert cand["rank"] >= 1
            assert cand["profit_probability"] is not None
    rows = svc.store.query_bars(
        "SELECT COUNT(*), MIN(data_kind), MIN(provider) FROM alpha_predictions WHERE model_id = ?",
        [model_id],
    )
    assert rows[0][0] == len(ranking["candidates"])
    assert rows[0][1] == "mock" and rows[0][2] == "mock"


def test_session_closed_hook_emits_alpha_updated(trained):
    svc, _ = trained
    events = []
    original = svc.dispatcher.emit

    def capture(event_type, payload, dedup_key=None):
        events.append((event_type, payload))
        return original(event_type, payload, dedup_key=dedup_key)

    svc.dispatcher.emit = capture
    try:
        svc._alpha_on_session_closed(
            {"provider": "mock", "dataset_id": "mock-2026-12-01", "day": "2026-12-01"}
        )
    finally:
        svc.dispatcher.emit = original
    alpha_events = [p for t, p in events if t == "alpha.updated"]
    assert alpha_events, "recommended 5m model should alpha-rank on session close"
    assert alpha_events[0]["data_kind"] == "mock"
    assert alpha_events[0]["candidates"] > 0


def test_alpha_api_surface(tmp_path, monkeypatch):
    monkeypatch.setenv("MSP_DATA_DIR", str(tmp_path / "data"))
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        models = client.get("/api/v1/alpha/models")
        assert models.status_code == 200
        assert models.json() == []
        ranking = client.get("/api/v1/alpha/ranking?interval=5m")
        assert ranking.status_code == 200
        body = ranking.json()
        assert body["model_id"] is None
        assert body["candidates"] == []
        assert body["data_kind"] == "mock"
        missing = client.get("/api/v1/alpha/models/alpha-nope")
        assert missing.status_code == 404
        bad = client.post("/api/v1/jobs/alpha-train", json={"provider": "nope"})
        assert bad.status_code == 400
