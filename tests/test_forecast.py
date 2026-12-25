import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import history
from backend.forecasting import PARTS, Forecaster, Observation
from backend.prediction_api import app
from machine_learning.inference.complete_what_if import forecast_rows

UID = "3d7bde80-1168-45a7-bbd7-c34cdc595201"
OTHER = "934dda2c-ac38-42cb-8d60-0cf5a9803c34"
HEADERS = {"Authorization": "Bearer test-session"}
BODY = json.loads((Path(__file__).parent.parent / "docs/checkin.json").read_text())
TODAY = date.fromisoformat(BODY["checkin_date"])


@pytest.fixture
def api():
    with TestClient(app) as c:
        yield c


def row(offset):
    return {
        "user_id": UID,
        "date": str(TODAY - timedelta(days=offset)),
        **{k.lower(): BODY[k] for k in PARTS},
    }


@pytest.fixture
def supabase(monkeypatch):
    requests = []
    rows = [row(i) for i in range(1, 28)]

    def handle(req):
        requests.append(req)
        assert req.headers["Authorization"] == "Bearer test-session"
        assert req.headers["apikey"] == "test-key"
        if req.url.path == "/auth/v1/user":
            return httpx.Response(200, json={"id": UID})
        assert req.url.path == "/rest/v1/daily_logs"
        assert req.url.params["user_id"] == "eq." + UID
        assert req.url.params["limit"] == "27"
        assert (
            req.url.params["and"]
            == f"(date.gte.{TODAY - timedelta(days=27)},date.lt.{TODAY})"
        )
        assert "health_score" not in req.url.params["select"]
        return httpx.Response(200, json=rows)

    monkeypatch.setenv("SUPABASE_URL", "https://example.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-key")
    original = httpx.AsyncClient
    monkeypatch.setattr(
        history.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handle), **kw),
    )
    return requests, rows


def test_first_checkin_no_lookup(api, supabase):
    result = api.post(
        "/predict?rule_based_score=71", json=BODY | {"user_id": OTHER}
    ).json()
    assert result["final_score"] == 71
    assert result["model"] == "ridge_1d"
    assert result["forecast_date"] == str(TODAY + timedelta(days=1))
    assert result["user_id_used"] is None
    assert result["tft_health_score"] is None
    assert not supabase[0]
    rec = api.post("/recommend", json=BODY).json()
    assert rec["baseline_score"] == result["forecast_score"]
    assert all(r["delta"] > 0 for r in rec["recommendations"])


@pytest.mark.parametrize(
    "length,used", [(1, 1), (2, 1), (3, 3), (6, 3), (7, 7), (27, 7), (28, 28)]
)
def test_signed_in_windows(api, supabase, length, used):
    requests, rows = supabase
    del rows[length - 1 :]
    response = api.post(
        "/predict?mode=personal", headers=HEADERS, json=BODY | {"user_id": UID}
    )
    assert response.status_code == 200, response.text
    assert len(requests) == 2
    result = response.json()
    assert result["user_id_used"] == UID and result["history_days_used"] == used
    assert result["model"] == f"ridge_{used}d"
    assert result["data_source"] == "supabase"
    assert (
        api.post("/recommend", headers=HEADERS, json=BODY).json()["forecast_score"]
        == result["forecast_score"]
    )


def test_missing_day_restarts(api, supabase):
    supabase[1][0]["diet_score"] = None
    assert (
        api.post("/predict", headers=HEADERS, json=BODY).json()["history_days_used"]
        == 1
    )


def test_wrong_user_does_not_read(api, supabase):
    assert (
        api.post(
            "/predict", headers=HEADERS, json=BODY | {"user_id": OTHER}
        ).status_code
        == 403
    )
    assert len(supabase[0]) == 1
    assert api.post("/predict?mode=personal", json=BODY).status_code == 401
    assert (
        api.post(
            "/predict", headers={"Authorization": "Bad value"}, json=BODY
        ).status_code
        == 401
    )
    assert api.post("/chat/embed/profile", json={"user_id": OTHER}).status_code == 401


@pytest.mark.parametrize(
    "change", [{"user_id": OTHER}, {"date": str(TODAY)}, {"date": row(2)["date"]}]
)
def test_reject_inconsistent_upstream(api, supabase, change):
    supabase[1][0].update(change)
    assert api.post("/predict", headers=HEADERS, json=BODY).status_code == 503


def test_unavailable_and_incomplete(api):
    assert api.post("/predict", headers=HEADERS, json=BODY).status_code == 503
    assert api.post("/predict?mode=demo", json=BODY).status_code == 503
    assert api.post("/predict", json=dict(BODY, Sleep_Hours=26)).status_code == 422
    assert (
        api.post(
            "/predict", json={k: v for k, v in BODY.items() if k != "Diet_Score"}
        ).status_code
        == 422
    )


def test_forecast_only_uses_past():
    now = Observation(TODAY, tuple(BODY[k] for k in PARTS))
    previous = [Observation(TODAY - timedelta(days=1), now.components)]
    model = Forecaster()
    result = model.predict(previous, now)
    assert (
        model.predict(
            previous + [now, Observation(TODAY + timedelta(days=1), (0,) * 5)], now
        )
        == result
    )


def test_real_checkpoint_input_window(monkeypatch):
    monkeypatch.setenv("ENABLE_TFT_DEMO", "true")
    with TestClient(app) as client:
        demo = app.state.demo
        window = forecast_rows(demo.frame)
        assert len(window) == 29 and window.Date.iloc[-1] - window.Date.iloc[
            -2
        ] == timedelta(days=1)
        with pytest.raises(ValueError):
            forecast_rows(demo.frame.tail(27))
        a = client.post("/predict?mode=demo", json=BODY).json()
        b = client.post(
            "/predict?mode=demo", json=BODY | {"Sleep_Hours": 9, "Steps": 12000}
        ).json()
        assert a["tft_health_score"] != b["tft_health_score"]
        assert a["user_id_used"] == 100 and a["model"] == "tft_demo"
        _, weights, attention = demo.infer(demo.frame)
        assert list(weights) == demo.model.encoder_variables
        assert len(attention) == 28
        result = client.post("/recommend?mode=demo", json=BODY).json()
        assert result["baseline_score"] == a["forecast_score"]
        assert 0 < len(result["recommendations"]) <= 3
        assert all(r["delta"] > 0 for r in result["recommendations"])
