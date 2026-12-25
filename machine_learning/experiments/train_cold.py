"""Fit day 1, 3 and 7 models and replay signup through the real serving code."""

import json
from datetime import timedelta

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from backend.forecasting import MODELS, PARTS, SHORT_WINDOWS, Forecaster, Observation

from .common import CSV, begin, digest, metrics, record, save, synthetic


def fit():
    begin("healthai-onboarding")
    frame, (train_ids, val_ids, test_ids) = synthetic()
    g = frame.groupby("UserID")
    day = g.cumcount() + 1
    y = g.Health_Score.shift(-1)
    weekday = pd.get_dummies(frame.Date.dt.dayofweek, prefix="day", dtype=float)
    results = {}
    artifact = {"components": PARTS, "dataset_sha256": digest(CSV), "models": {}}
    np.testing.assert_allclose(frame[PARTS].sum(axis=1), frame.Health_Score, atol=1e-5)
    for n in SHORT_WINDOWS:
        rolling = g.Health_Score.rolling(n).mean().droplevel(0)
        x = pd.concat([rolling, frame[PARTS], weekday], axis=1)
        mask = frame.UserID.isin(train_ids) & day.between(n, 53)
        pipeline = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(
            x.loc[mask], y[mask]
        )
        scaler, estimator = pipeline.steps[0][1], pipeline.steps[1][1]
        coefs = estimator.coef_ / scaler.scale_
        artifact["models"][str(n)] = {
            "coefs": coefs.tolist(),
            "intercept": float(estimator.intercept_ - scaler.mean_ @ coefs),
        }
        scores = {}
        for label, ids, start in [("validation", val_ids, 54), ("test", test_ids, 72)]:
            mask = frame.UserID.isin(ids) & day.between(start, start + 17)
            pred = pipeline.predict(x.loc[mask])
            scores.update(metrics(y[mask], pred, label))
            np.testing.assert_allclose(
                pred,
                x.loc[mask].to_numpy() @ coefs
                + artifact["models"][str(n)]["intercept"],
                atol=1e-6,
            )
        results[str(n)] = scores
    path = MODELS / "ridge_short.json"
    path.write_text(json.dumps(artifact, indent=2) + "\n")
    model = Forecaster()
    truth, predictions, averages, repeat = [], [], [], []
    # Simulate signup on day 72. Earlier days are unavailable, including to the API.
    for _, group in frame[frame.UserID.isin(test_ids)].groupby("UserID"):
        rows = group.tail(19)
        history = []
        for row, actual in zip(
            rows.itertuples(index=False), rows.Health_Score.iloc[1:]
        ):
            current = Observation(
                row.Date.date(), tuple(getattr(row, k) for k in PARTS)
            )
            result = model.predict(history, current)
            assert (
                result["forecast_date"] == (current.day + timedelta(days=1)).isoformat()
            )
            history.append(current)
            truth.append(actual)
            predictions.append(result["forecast_score"])
            averages.append(
                np.mean([v.score for v in history[-result["history_days_used"] :]])
            )
            repeat.append(current.score)
    replay = (
        metrics(truth, predictions, "ridge")
        | metrics(truth, averages, "mean")
        | metrics(truth, repeat, "repeat")
    )
    replay.update(metrics(truth[::18], predictions[::18], "first"))
    replay["relative_mae_reduction"] = 1 - replay["ridge_mae"] / replay["mean_mae"]
    report = save("onboarding", {"by_window": results, "replay": replay})
    record(
        "signup",
        {
            "train_profiles": 800,
            "test_profiles": 100,
            "window": "1,3,7",
            "dataset_sha256": artifact["dataset_sha256"],
            "alpha": 1,
        },
        replay,
        report,
    )
    print(replay)


if __name__ == "__main__":
    fit()
