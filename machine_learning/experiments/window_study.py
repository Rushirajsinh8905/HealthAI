"""Offline experiment for next-day lifestyle scores with short user histories.

Run with Python 3, pandas, numpy and scikit-learn. Reads the local CSV only.
The fitted models are temporary. This example does not change the app.
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

CSV = Path(__file__).resolve().parents[2] / "data/health_lifestyle_dataset.csv"
PARTS = ["Physical_Score", "Mental_Score", "Diet_Score", "Risk_Score", "Chronic_Score"]
WINDOWS = (1, 3, 7, 14, 28)
SERVE = (1, 3, 7)  # Longer windows are for comparison.


def features(rows, days):
    """Inputs available by the end of today. No future score or profile ID."""
    score = rows[PARTS].sum(axis=1, min_count=len(PARTS))
    mean = score.groupby(rows["UserID"]).rolling(days).mean().droplevel(0)
    weekday = pd.get_dummies(rows["Date"].dt.dayofweek, dtype=float)
    weekday = weekday.reindex(columns=range(7), fill_value=0.0).add_prefix("weekday_")
    return pd.concat([mean.rename("recent_mean"), rows[PARTS], weekday], axis=1)


def forecast_next_day(models, history):
    """Use one profile's most recent consecutive check-ins, including today.

    Input uses the CSV column names. Call only when today's check-in is present.
    A missing day starts a new run. Keep this estimate separate from today's score.
    """
    if history.empty:
        return None
    h = history[["UserID", "Date", *PARTS]].copy()
    h["Date"] = pd.to_datetime(h["Date"]).dt.normalize()
    if h.isna().any().any() or h.UserID.nunique() != 1 or h.Date.duplicated().any():
        raise ValueError(
            "Provide complete daily rows for exactly one profile, one per date."
        )
    h = h.sort_values("Date").reset_index(drop=True)
    start = h.index[h.Date.diff().ne(pd.Timedelta(days=1))][-1]
    days = max(n for n in SERVE if n <= len(h) - start)
    x = features(h.tail(days), days).tail(1)
    return {
        "forecast_date": (h.Date.iloc[-1] + pd.Timedelta(days=1)).date().isoformat(),
        "history_days_used": days,
        "forecast": round(float(models[days].predict(x)[0]), 2),
    }


def replay_onboarding(models, frame, ids):
    """Treat day 72 as signup for all test profiles. Discard all earlier records."""
    rows = frame[frame.UserID.isin(ids)].groupby("UserID").tail(19).copy()
    seen = rows.groupby("UserID").cumcount() + 1
    target = rows.groupby("UserID").Health_Score.shift(-1)
    predictions = pd.Series(np.nan, index=rows.index)
    rolling = pd.Series(np.nan, index=rows.index)
    for days in SERVE:
        # At each check-in, choose the longest available supported window.
        eligible = seen.between(days, 18)
        inputs = features(rows, days).loc[eligible]
        predictions.loc[eligible] = models[days].predict(inputs)
        rolling.loc[eligible] = inputs["recent_mean"]
    assert predictions.notna().equals(target.notna())
    assert rolling.notna().equals(target.notna())
    print("\nSimulated signup on day 72 | 100 unseen profiles | no previous history")
    for label, mask in [
        ("First check-in", seen == 1),
        ("All 18 forecasts per profile", seen <= 18),
    ]:
        error = (target[mask] - predictions[mask]).abs().mean()
        baseline = (target[mask] - rows.loc[mask, "Health_Score"]).abs().mean()
        matched = (target[mask] - rolling[mask]).abs().mean()
        print(
            f"{label} | n={mask.sum()} | repeat today MAE={baseline:.4f} | "
            f"rolling mean MAE={matched:.4f} | Ridge MAE={error:.4f} | "
            f"relative MAE reduction vs rolling mean={1 - error / matched:.1%}"
        )


def benchmark():
    frame = pd.read_csv(
        CSV, parse_dates=["Date"], usecols=["UserID", "Date", *PARTS, "Health_Score"]
    )
    frame = frame.sort_values(["UserID", "Date"]).reset_index(drop=True)
    groups = frame.groupby("UserID")
    if (
        groups.ngroups != 1000
        or not groups.size().eq(90).all()
        or not groups.Date.diff().dropna().eq(pd.Timedelta(days=1)).all()
        or frame.isna().any().any()
    ):
        raise ValueError(
            "This benchmark expects 1,000 complete 90-day synthetic profiles."
        )
    np.testing.assert_allclose(frame[PARTS].sum(axis=1), frame.Health_Score, atol=1e-5)
    ids = np.random.default_rng(42).permutation(frame.UserID.unique())
    train_ids, validation_ids, test_ids = np.split(ids, [800, 900])
    today = groups.cumcount() + 1
    tomorrow_score = groups.Health_Score.shift(-1)
    # A cutoff of 53 means that the latest training target is day 54.
    periods = {
        "Validation": frame.UserID.isin(validation_ids) & today.between(54, 71),
        "Test": frame.UserID.isin(test_ids) & today.between(72, 89),
    }
    models = {}
    print("Synthetic data | 800 training, 100 validation, 100 test profiles")
    print("History is limited to the last N observations at each forecast date.")
    print("Days  Split        Forecasts  Mean MAE  Ridge MAE")
    for days in WINDOWS:
        x = features(frame, days)
        train = frame.UserID.isin(train_ids) & today.between(days, 53)
        model = make_pipeline(StandardScaler(), Ridge(alpha=1.0))
        model.fit(x.loc[train], tomorrow_score[train])
        models[days] = model
        for name, mask in periods.items():
            target = tomorrow_score[mask].to_numpy()
            average = x.loc[mask, "recent_mean"].to_numpy()
            predicted = model.predict(x.loc[mask])
            mean_error = np.abs(target - average).mean()
            ridge_error = np.abs(target - predicted).mean()
            print(
                f"{days:4d}  {name:10s}  {len(target):9d}  {mean_error:8.4f}  {ridge_error:9.4f}"
            )

    replay_onboarding(models, frame, test_ids)
    # Compare online and batch features using one unseen profile and no target column.
    sample = frame.loc[frame.UserID.eq(test_ids[0]), ["UserID", "Date", *PARTS]].iloc[
        :72
    ]
    for count, expected in [(1, 1), (2, 1), (3, 3), (6, 3), (7, 7), (28, 7)]:
        answer = forecast_next_day(models, sample.tail(count))
        expected_score = models[expected].predict(features(sample, expected).tail(1))[0]
        assert answer["history_days_used"] == expected
        assert abs(answer["forecast"] - expected_score) < 0.0051
    assert forecast_next_day(models, sample.iloc[:0]) is None
    assert (
        forecast_next_day(models, sample.drop(sample.index[-2]))["history_days_used"]
        == 1
    )
    print("Example with only one check-in:", forecast_next_day(models, sample.tail(1)))
    return models


if __name__ == "__main__":
    benchmark()
