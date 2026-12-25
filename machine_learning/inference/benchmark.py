"""Run the saved benchmark models for one synthetic next-day forecast."""

import argparse
import json
from datetime import timedelta

import numpy as np
import torch
from xgboost import XGBRegressor

from backend.forecasting import MODELS, Forecaster, Observation
from machine_learning.experiments.common import synthetic
from machine_learning.experiments.compare import LSTM, PARTS, SmallTFT, predict, windows


def model_predictions(x, base):
    """Apply the training scalers and add the same seven-day baseline to each residual."""
    directory = MODELS / "benchmark"

    def normalize(config):
        if config["components"] != PARTS:
            raise ValueError("Unexpected component order")
        values = x.copy()
        values[:, :, :5] = (values[:, :, :5] - config["mean"]) / config["std"]
        return values

    output = {"mean7": base}
    for label, factory in [("LSTM", LSTM), ("TFT", SmallTFT)]:
        saved = torch.load(
            directory / f"{label.lower()}.pt", map_location="cpu", weights_only=True
        )
        model = factory()
        model.load_state_dict(saved["state_dict"])
        output[label] = base + predict(model, normalize(saved))
    model = XGBRegressor(n_jobs=2)
    model.load_model(directory / "xgboost.json")
    features = normalize(json.loads((directory / "scaler.json").read_text()))
    output["XGBoost"] = base + model.predict(features.reshape(len(x), -1))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--user-id", type=int, help="Default is the first held-out profile"
    )
    args = parser.parse_args()
    frame, (_, _, test) = synthetic()
    user = args.user_id if args.user_id is not None else int(test[0])
    if user not in test:
        parser.error(f"Choose a held-out profile such as {test[0]}")
    history = frame[frame.UserID == user]
    x, base, y = windows(history, np.array([user]), 72, 73)
    rows = [
        Observation(row.Date.date(), tuple(getattr(row, key) for key in PARTS))
        for row in history.iloc[44:72].itertuples()
    ]
    values = {k: float(v[0]) for k, v in model_predictions(x, base).items()}
    values["Ridge"] = Forecaster().predict(rows[:-1], rows[-1])["forecast_score"]
    print(
        json.dumps(
            dict(
                synthetic_user=user,
                target_date=str(rows[-1].day + timedelta(days=1)),
                predictions=values,
                observed=float(y[0]),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
