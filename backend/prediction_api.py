"""HealthAI FastAPI entry point for daily scoring, forecasting and retrieval-augmented chat."""

import logging
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field

# Keep the original "cd backend && uvicorn prediction_api:app" entry point.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.chat_router import router as chat_router
from backend.forecasting import PARTS, Forecaster, Observation
from backend.history import bearer, previous_days, verify
from backend.rag_service import rag
from machine_learning.inference.complete_what_if import (
    CHECKPOINT_PATH,
    DATA_PATH,
    build_dataset,
    get_prediction_and_explanation,
    load_data,
    load_tft_model,
)

log = logging.getLogger("uvicorn.error")
DEMO_USER_ID = int(os.getenv("DEMO_USER_ID", "100"))
TIMEZONE = ZoneInfo(os.getenv("HEALTHAI_TIMEZONE", "Asia/Kolkata"))

HEALTH_TARGETS = {
    "Sleep_Hours": {
        "target": 8.0,
        "direction": "increase",
        "unit": "hrs",
        "test_values": [5.0, 6.0, 6.5, 7.0, 7.5, 8.0, 8.5, 9.0],
    },
    "Steps": {
        "target": 8000,
        "direction": "increase",
        "unit": "steps",
        "test_values": [2000, 3000, 4000, 5000, 6000, 7000, 8000, 10000, 12000],
    },
    "Exercise_Minutes": {
        "target": 30.0,
        "direction": "increase",
        "unit": "min",
        "test_values": [0, 10, 15, 20, 30, 45, 60, 75, 90],
    },
    "Water_Intake_L": {
        "target": 2.5,
        "direction": "increase",
        "unit": "L",
        "test_values": [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5],
    },
    "Stress_Level": {
        "target": 3.0,
        "direction": "decrease",
        "unit": "/10",
        "test_values": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    },
    "Mood_Score": {
        "target": 8.0,
        "direction": "increase",
        "unit": "/10",
        "test_values": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
    },
    "Social_Media_Usage": {
        "target": 2.0,
        "direction": "decrease",
        "unit": "hrs",
        "test_values": [0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0],
    },
}

# The grid tests model sensitivity. Values are illustrative, never prescriptions.
TIPS = {
    key: f"Compare the simulated {key.replace('_', ' ').lower()} with the original seven days."
    for key in HEALTH_TARGETS
}


class CheckinData(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    Sleep_Hours: float = Field(ge=0, le=24)
    Steps: float = Field(ge=0)
    Exercise_Minutes: float = Field(ge=0, le=1440)
    Water_Intake_L: float = Field(ge=0)
    Mood_Score: float = Field(ge=0, le=10)
    Stress_Level: float = Field(ge=0, le=10)
    Social_Media_Usage: float = Field(ge=0, le=24)
    final_calories: float = Field(ge=0)
    final_protein: float = Field(ge=0)
    final_carbs: float = Field(ge=0)
    final_fat: float = Field(ge=0)
    posture_score: float = Field(ge=0)
    Diet_Quality: str = Field(min_length=1, max_length=80)
    Weight_kg: Optional[float] = Field(default=None, gt=0)
    Physical_Score: float = Field(default=0, ge=0, le=40)
    Mental_Score: float = Field(default=0, ge=0, le=15)
    Diet_Score: float = Field(default=0, ge=0, le=25)
    Risk_Score: float = Field(default=0, ge=0, le=15)
    Chronic_Score: float = Field(default=0, ge=0, le=5)
    user_id: str | None = None
    checkin_date: date | None = None


class DemoTFT:
    """The only path allowed to use a synthetic reference profile."""

    def __init__(self):
        self.model = load_tft_model(CHECKPOINT_PATH)
        self.frame = load_data(DATA_PATH, DEMO_USER_ID).tail(28).copy()
        if len(self.frame) != 28:
            raise ValueError("Choose a DEMO_USER_ID with 28 complete days")
        self.dataset = build_dataset(self.frame, self.model)

    def history(self, data):
        frame = self.frame.copy()
        idx = frame.index[-1]
        frame["Diet_Quality"] = frame["Diet_Quality"].astype(str)
        for key, value in data.model_dump(
            exclude_none=True, exclude_unset=True
        ).items():
            if key in frame.columns:
                frame.loc[idx, key] = value
        activity = data.Exercise_Minutes / 60
        active = activity + data.Steps / 10000
        frame.loc[idx, "Physical_Activity_Hours"] = activity
        frame.loc[idx, "active_time_hours"] = active
        frame.loc[idx, "sedentary_time_hours"] = max(0, 24 - data.Sleep_Hours - active)
        height = frame.loc[idx, "Height_cm"] / 100
        frame.loc[idx, "BMI"] = frame.loc[idx, "Weight_kg"] / height**2
        frame.loc[idx, "Health_Score"] = frame.loc[idx, PARTS].sum()
        return frame

    def infer(self, frame):
        return get_prediction_and_explanation(
            self.model, self.dataset, frame, DEMO_USER_ID
        )

    def predict(self, data, explain):
        frame = self.history(data)
        score, weights, attention = self.infer(frame)
        result = {
            "forecast_score": round(score, 2),
            "model": "tft_demo",
            "forecast_date": (
                frame.Date.iloc[-1].date() + timedelta(days=1)
            ).isoformat(),
            "history_days_used": 28,
            "user_id_used": DEMO_USER_ID,
            "data_source": "synthetic_demo",
        }
        if explain:
            choices = []
            for feature, spec in HEALTH_TARGETS.items():
                current = getattr(data, feature)
                direction = 1 if spec["direction"] == "increase" else -1
                best = 0
                for value in spec["test_values"]:
                    if not (
                        0
                        < (value - current) * direction
                        <= (spec["target"] - current) * direction
                    ):
                        continue
                    scenario = frame.copy()
                    scenario.loc[scenario.index[-7:], feature] = value
                    delta = round(self.infer(scenario)[0] - score, 2)
                    if delta > best:
                        best, target = delta, value
                if best > 0:
                    choices.append(
                        {
                            "feature": feature,
                            "current_value": current,
                            "target_value": target,
                            "unit": spec["unit"],
                            "previous_seven_day_mean": round(
                                float(frame[feature].tail(7).mean()), 2
                            ),
                            "delta": best,
                            "vsn_weight": round(weights[feature], 5),
                            "tip": TIPS[feature],
                        }
                    )
            result.update(
                recommendations=ranked(choices),
                explainability={
                    "top_features_by_vsn": [
                        {"feature": k, "weight": round(v, 5)}
                        for k, v in sorted(
                            weights.items(), key=lambda item: item[1], reverse=True
                        )[:5]
                    ],
                    "temporal_attention": [
                        {"days_ago": d, "weight": round(w, 5)} for d, w in attention[:5]
                    ],
                    "note": "Simulated effects over seven observed demo days. No causal interpretation.",
                },
            )
        return result


def ranked(items):
    return [
        dict(item, rank=i + 1)
        for i, item in enumerate(
            sorted(items, key=lambda r: r["delta"], reverse=True)[:3]
        )
    ]


def domain_scenarios(model, previous, today, result):
    """Ridge uses component scores. Never claim a raw habit's effect from this model."""
    choices = []
    for i, (key, cap) in enumerate(zip(PARTS[:3], [40, 15, 25])):
        current = today.components[i]
        if current >= cap:
            continue
        changed = list(today.components)
        changed[i] = min(current + 1, cap)
        outcome = model.predict(previous, Observation(today.day, tuple(changed)))
        delta = round(outcome["forecast_score"] - result["forecast_score"], 2)
        if delta > 0:
            choices.append(
                {
                    "feature": key,
                    "current_value": current,
                    "target_value": changed[i],
                    "delta": delta,
                    "tip": "Illustrative change in one component score.",
                }
            )
    result.update(
        recommendations=ranked(choices),
        explainability={
            "note": "One-component forecast sensitivity. These changes are hypothetical."
        },
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ridge = Forecaster()
    app.state.demo = None
    if os.getenv("ENABLE_TFT_DEMO", "true").lower() == "true":
        app.state.demo = DemoTFT()
    yield
    app.state.demo = None
    app.state.ridge = None


app = FastAPI(title="HealthAI Prediction API", version="5.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(filter(None, os.getenv("CORS_ORIGINS", "").split(","))),
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(chat_router)


@app.get("/")
async def health_check(request: Request):
    ready = bool(getattr(request.app.state, "ridge", None))
    if not ready:
        raise HTTPException(503, "Forecast models are loading")
    return {
        "status": "ok",
        "version": app.version,
        "model_loaded": ready,
        "tft_demo_loaded": request.app.state.demo is not None,
        "rag_enabled": bool(rag.enabled),
    }


Mode = Literal["auto", "personal", "demo"]


async def forecast(request, data, mode, credentials, explain=False):
    if request.headers.get("Authorization") and not credentials:
        raise HTTPException(401, "Expected a Bearer token")
    demo = mode == "demo"
    if demo:
        if request.app.state.demo is None:
            raise HTTPException(503, "Demo unavailable")
        return await run_in_threadpool(
            request.app.state.demo.predict, data, explain
        ), None

    missing = set(PARTS) - data.model_fields_set
    if missing:
        raise HTTPException(
            422, "Missing component scores: " + ", ".join(sorted(missing))
        )
    session = (
        await verify(credentials, data.user_id)
        if credentials or mode == "personal"
        else None
    )
    day = data.checkin_date or datetime.now(TIMEZONE).date()
    today = Observation(day, tuple(getattr(data, k) for k in PARTS))
    previous = await previous_days(session, day) if session else []
    model = request.app.state.ridge
    result = model.predict(previous, today)
    result["data_source"] = "supabase" if session else "single_checkin"
    result["user_id_used"] = session.user_id if session else None
    if explain:
        domain_scenarios(model, previous, today, result)
    return result, session


@app.post("/predict")
async def predict(
    request: Request,
    data: CheckinData,
    mode: Mode = "auto",
    rule_based_score: float | None = Query(None, ge=0, le=100),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    """Today's observed score and tomorrow's model forecast are separate values."""
    result, _ = await forecast(request, data, mode, credentials)
    observed = (
        rule_based_score
        if rule_based_score is not None
        else sum(getattr(data, k) for k in PARTS)
    )
    demo = result["model"] == "tft_demo"
    # Retain the original display-only blend exclusively in explicit demo mode.
    final = (
        (
            0.6 * result["forecast_score"] + 0.4 * observed
            if rule_based_score is not None
            else result["forecast_score"]
        )
        if demo
        else observed
    )
    return {
        **result,
        "rule_based_score": round(observed, 2),
        "final_score": round(final, 2),
        "tft_health_score": result["forecast_score"] if demo else None,
    }


@app.post("/recommend")
async def recommend(
    request: Request,
    data: CheckinData,
    background_tasks: BackgroundTasks,
    mode: Mode = "auto",
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    result, session = await forecast(request, data, mode, credentials, explain=True)
    result["baseline_score"] = result["forecast_score"]
    if session and rag.enabled:
        day = data.checkin_date or datetime.now(TIMEZONE).date()
        verified = data.model_copy(update={"user_id": session.user_id})
        background_tasks.add_task(
            _store_rag_embeddings, verified, result, day.isoformat()
        )
    return result


def _store_rag_embeddings(data: CheckinData, result: dict, date: str):
    """Runs in a background task after session verification."""
    if not data.user_id:
        return
    try:
        daily_log = {
            "date": date,
            "Sleep_Hours": data.Sleep_Hours,
            "Steps": data.Steps,
            "Exercise_Minutes": data.Exercise_Minutes,
            "Water_Intake_L": data.Water_Intake_L,
            "Mood_Score": data.Mood_Score,
            "Stress_Level": data.Stress_Level,
            "Diet_Quality": data.Diet_Quality,
            "final_calories": data.final_calories,
            "final_protein": data.final_protein,
            "final_carbs": data.final_carbs,
            "final_fat": data.final_fat,
        }
        scores = {
            "health_score": sum(getattr(data, k) for k in PARTS),
            "physical_score": data.Physical_Score,
            "mental_score": data.Mental_Score,
            "diet_score": data.Diet_Score,
            "risk_score": data.Risk_Score,
            "chronic_score": data.Chronic_Score,
        }

        rag.store_daily_log(data.user_id, daily_log, scores)

        recs = result.get("recommendations", [])
        rag.store_recommendations(
            user_id=data.user_id,
            baseline_score=result.get("baseline_score", 0),
            recommendations=recs,
            date=date,
        )

    except Exception:
        log.warning("Embedding storage failed")
