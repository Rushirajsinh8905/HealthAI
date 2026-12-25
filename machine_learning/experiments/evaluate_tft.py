"""Evaluate the bundled TFT on validation and test time periods."""

import hashlib
import json

import numpy as np
import torch
from pytorch_forecasting import TimeSeriesDataSet
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score

from machine_learning.inference.complete_what_if import (
    BUNDLED,
    DATA_PATH,
    RESULTS_DIR,
    load_data,
    load_tft_model,
)


def verify_file(path, expected):
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"{path.name} differs from the file used in this review.")


@torch.inference_mode()
def evaluate(model, params, frame, name, start, stop):
    """Forecast one day at a time using the preceding 28 observed days."""
    context = params["max_encoder_length"]
    rows = frame[frame.time_idx.between(start - context, stop - 1)].copy()
    dataset = TimeSeriesDataSet.from_parameters(
        params, rows, stop_randomization=True, predict=False
    )
    loader = dataset.to_dataloader(train=False, batch_size=128, num_workers=0)
    targets, forecasts, previous, weekly = [], [], [], []
    for x, (target, _) in loader:
        history = x["encoder_target"]
        targets.append(target.flatten())
        forecasts.append(model(x)["prediction"].flatten())
        previous.append(history[:, -1])
        weekly.append(history[:, -7:].double().mean(dim=1))

    truth = torch.cat(targets).numpy()
    expected = rows[rows.time_idx >= start].Health_Score.to_numpy()
    np.testing.assert_allclose(truth, expected, atol=1e-4)
    print(f"\n{name} | Days {start + 1}-{stop} | {len(truth):,} forecasts")
    print(f"{'Forecast':<22} {'MAE':>8} {'RMSE':>8} {'R²':>8}")
    report = {"forecasts": len(truth)}
    for label, values in [
        ("TFT", forecasts),
        ("Previous day", previous),
        ("Prior 7-day average", weekly),
    ]:
        pred = torch.cat(values).numpy()
        mae = mean_absolute_error(truth, pred)
        rmse = np.sqrt(mean_squared_error(truth, pred))
        report[label] = {
            "mae": float(mae),
            "rmse": float(rmse),
            "r2": float(r2_score(truth, pred)),
        }
        print(f"{label:<22} {mae:8.4f} {rmse:8.4f} {r2_score(truth, pred):8.4f}")
    return report


def main():
    verify_file(
        DATA_PATH, "df7d38adc8e5345da9acc6d409c0d80f1936b4bf31304f918899dfcfe592c867"
    )
    torch.set_num_threads(3)
    model = load_tft_model(BUNDLED)
    frame = load_data(DATA_PATH)
    results = {
        name: evaluate(model, model.dataset_parameters, frame, name, start, stop)
        for name, start, stop in [("Validation", 54, 72), ("Test", 72, 90)]
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / "original_tft.json").write_text(
        json.dumps(results, indent=2, allow_nan=False) + "\n"
    )


if __name__ == "__main__":
    main()
