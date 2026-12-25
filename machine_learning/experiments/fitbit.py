"""Independent next-day steps experiment. Does not validate the synthetic score."""

import argparse
import hashlib
import io
import zipfile
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .common import ROOT, SEED, begin, metrics, record, save

SOURCE = "https://www.kaggle.com/datasets/arashnic/fitbit"
DOWNLOAD = "https://www.kaggle.com/api/v1/datasets/download/arashnic/fitbit"
MEMBER = "mturkfitbit_export_4.12.16-5.12.16/Fitabase Data 4.12.16-5.12.16/dailySteps_merged.csv"
SHA = "6142382005ae485049a701b0b0e7099ee594af26cf05667928e034e45446a601"


def read_archive(archive):
    if not archive.exists():
        archive.parent.mkdir(parents=True, exist_ok=True)
        with httpx.stream(
            "GET", DOWNLOAD, follow_redirects=True, timeout=120
        ) as response:
            response.raise_for_status()
            temp = archive.with_suffix(".part")
            with temp.open("wb") as f:
                for chunk in response.iter_bytes():
                    f.write(chunk)
            temp.replace(archive)
    with zipfile.ZipFile(archive) as z:
        content = z.read(MEMBER)
    if hashlib.sha256(content).hexdigest() != SHA:
        raise ValueError("Unexpected daily steps source. Check the data release.")
    data = pd.read_csv(io.BytesIO(content))
    data["date"] = pd.to_datetime(data.ActivityDay, format="%m/%d/%Y")
    if data.duplicated(["Id", "date"]).any() or data.StepTotal.isna().any():
        raise ValueError("Ambiguous or missing daily total")
    return data.sort_values(["Id", "date"]).reset_index(drop=True)


def evaluate(data):
    begin("healthai-fitbit-steps")
    ids = np.random.default_rng(SEED).permutation(data.Id.unique())
    folds = np.array_split(ids, 5)
    grp = data.groupby("Id")
    tomorrow = grp.StepTotal.shift(-1)
    target_day = grp.date.shift(-1)
    # Reject gaps and require seven observations before each forecast.
    eligible = (target_day - data.date).dt.days.eq(1) & (
        data.date - grp.date.shift(6)
    ).dt.days.eq(6)
    average = grp.StepTotal.rolling(7).mean().droplevel(0)
    weekday = pd.get_dummies(data.date.dt.dayofweek, dtype=float, prefix="day")
    x = pd.concat([data.StepTotal, average.rename("mean7"), weekday], axis=1)
    dates = sorted(data.date.unique())
    dev, final = dates[-14], dates[-7]
    params = {
        "source": SOURCE,
        "sha256": SHA,
        "rows": len(data),
        "ids": len(ids),
        "target": "next-day recorded step total",
        "seed": SEED,
        "window": 7,
        "folds": 5,
        "test_start": str(pd.Timestamp(final).date()),
        "zero_step_rows_retained": int(data.StepTotal.eq(0).sum()),
    }
    # Rotate the held-out profiles so every eligible tracker contributes once.
    forecast = pd.Series(np.nan, index=data.index)
    for i, test in enumerate(folds):
        val = folds[(i + 1) % len(folds)]
        train = ~data.Id.isin(np.concatenate([test, val]))
        mask = eligible & train & (target_day < dev)
        model = make_pipeline(StandardScaler(), Ridge(alpha=1.0)).fit(
            x.loc[mask], tomorrow[mask]
        )
        holdout = eligible & (
            (data.Id.isin(test) & (target_day >= final))
            | (data.Id.isin(val) & (target_day >= dev) & (target_day < final))
        )
        assert forecast[holdout].isna().all()
        forecast.loc[holdout] = model.predict(x.loc[holdout])
    assert forecast.notna().equals(eligible & (target_day >= dev))
    results = {}
    for label, selected in [
        ("validation", (target_day >= dev) & (target_day < final)),
        ("test", target_day >= final),
    ]:
        mask = eligible & selected
        results[label + "_profiles"] = int(data.loc[mask, "Id"].nunique())
        for name, pred in [
            ("ridge", forecast[mask]),
            ("mean", average[mask]),
            ("repeat", data.StepTotal[mask]),
        ]:
            results.update(metrics(tomorrow[mask], pred, label + "_" + name))
    report = save("fitbit_steps", {"protocol": params, "metrics": results})
    record("steps-5-fold", params, results, report)
    print(params, results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--archive", type=Path, default=ROOT / "data/external/fitbit.zip"
    )
    evaluate(read_archive(parser.parse_args().archive))
