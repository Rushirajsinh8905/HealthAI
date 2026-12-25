"""Reproducible splits and local experiment logging, shared by the CLI tools."""

import hashlib
import json
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CSV = ROOT / "data/health_lifestyle_dataset.csv"
REPORTS = ROOT / "machine_learning/reports"
SEED = 42


def synthetic():
    frame = (
        pd.read_csv(CSV, parse_dates=["Date"])
        .sort_values(["UserID", "Date"])
        .reset_index(drop=True)
    )
    groups = frame.groupby("UserID")
    if (
        groups.ngroups != 1000
        or not groups.size().eq(90).all()
        or not groups.Date.diff().dropna().eq(pd.Timedelta(days=1)).all()
        or not groups.Date.min().nunique() == 1
    ):
        raise ValueError(
            "Expected aligned synthetic profiles with 90 consecutive days."
        )
    ids = np.random.default_rng(SEED).permutation(frame.UserID.unique())
    return frame, np.split(ids, [800, 900])


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def begin(experiment):
    # Keep all runs on the developer machine. Never send health records to a tracker.
    mlflow.set_tracking_uri((ROOT / "mlruns").as_uri())
    mlflow.set_experiment(experiment)


def record(name, params, metrics, artifact=None):
    with mlflow.start_run(run_name=name):
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        if artifact:
            mlflow.log_artifact(str(artifact))


def save(name, obj):
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{name}.json"
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n")
    return path


def metrics(y, pred, prefix):
    errors = np.asarray(pred) - np.asarray(y)
    if len(y) == 0 or not np.isfinite(errors).all():
        raise ValueError("No valid evaluation")
    return {
        f"{prefix}_mae": float(np.abs(errors).mean()),
        f"{prefix}_rmse": float(np.sqrt(np.mean(errors**2))),
        f"{prefix}_n": len(y),
    }
