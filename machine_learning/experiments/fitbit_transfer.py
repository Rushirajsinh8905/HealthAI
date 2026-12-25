"""Test transfer from synthetic HealthAI records to Fitbit, predicting steps only."""

import json

import numpy as np
import torch
from pytorch_forecasting import TemporalFusionTransformer
from pytorch_forecasting.data.encoders import TorchNormalizer
from pytorch_forecasting.metrics import MAE
from sklearn.linear_model import Ridge
from torch import nn

from machine_learning.experiments.common import ROOT, SEED, synthetic
from machine_learning.experiments.compare import (
    LENGTH,
    WEEK,
    SmallTFT,
    predict,
    train_network,
)
from machine_learning.experiments.fitbit import MEMBER, SHA, read_archive


class StepsTFT(SmallTFT):
    """Keep the benchmark's architecture and calendar decoder, change the inputs."""

    def __init__(self):
        nn.Module.__init__(self)
        variables = ["Steps", *WEEK]
        self.model = TemporalFusionTransformer(
            output_transformer=TorchNormalizer(method="identity"),
            hidden_size=16,
            hidden_continuous_size=4,
            lstm_layers=1,
            dropout=0.1,
            attention_head_size=2,
            output_size=1,
            loss=MAE(),
            max_encoder_length=LENGTH,
            x_reals=variables,
            time_varying_reals_encoder=variables,
            time_varying_reals_decoder=WEEK,
        )


def examples(df, first, stop):
    """Each sample uses 28 days plus the next day's observed step target."""
    inputs, targets, counts = [], [], []
    for _, group in df.groupby("UserID"):
        group = group.sort_values("Date")
        if len(group) <= LENGTH:
            continue
        dates = group.Date.to_numpy(dtype="datetime64[D]")
        assert np.all(np.diff(dates).astype(int) > 0)
        idx = np.arange(max(first, LENGTH), min(stop, len(group)))
        idx = idx[(dates[idx] - dates[idx - LENGTH]).astype(int) == LENGTH]
        if not len(idx):
            continue
        # Use thousands of steps for the network, then report error in steps.
        steps = group.Steps.to_numpy(dtype="float32") / 1000
        angle = group.Date.dt.dayofweek.to_numpy() * (2 * np.pi / 7)
        features = np.column_stack([steps, np.sin(angle), np.cos(angle)])
        inputs.append(features[idx[:, None] - np.arange(LENGTH, 0, -1)])
        targets.append(steps[idx])
        counts.append(len(idx))
    x = np.concatenate(inputs).astype("float32")
    return (x, x[:, -7:, 0].mean(1), np.concatenate(targets)), counts


def evaluate(samples, counts, ridge, tft, previous):
    x, mean, y = samples
    preds = {
        "previous_day": previous,
        "mean7": mean,
        "ridge": mean + ridge.predict(x.reshape(len(x), -1)),
        "compact_tft": mean + predict(tft, x),
    }
    assert sum(counts) == len(y)
    return {
        "profiles": len(counts),
        "forecasts": len(y),
        "zero_targets": int((y == 0).sum()),
        "mae_steps": {
            name: round(float(np.abs(np.maximum(pred, 0) - y).mean()) * 1000, 2)
            for name, pred in preds.items()
        },
    }


def main():
    torch.set_num_threads(3)
    frame, (train_ids, val_ids, test_ids) = synthetic()
    train, _ = examples(frame[frame.UserID.isin(train_ids)], 28, 54)
    val, _ = examples(frame[frame.UserID.isin(val_ids)], 54, 72)
    test, test_counts = examples(frame[frame.UserID.isin(test_ids)], 72, 90)
    center, scale = train[0][:, :, 0].mean(), train[0][:, :, 0].std()

    def adapt(samples):
        # The temporal step input stays in thousands of steps for the previous-day
        # baseline. Train on copies normalized from synthetic training windows only.
        x, mean, y = samples
        x = x.copy()
        x[:, :, 0] = (x[:, :, 0] - center) / scale
        return x, mean, y

    x, base, y = adapt(train)
    ridge = Ridge(alpha=1.0).fit(x.reshape(len(x), -1), y - base)
    tft, epoch = train_network(StepsTFT, (x, base, y), adapt(val), 5)

    def results(samples, counts):
        return evaluate(adapt(samples), counts, ridge, tft, samples[0][:, -1, 0])

    # No Fitbit rows are used for fitting, scaling, or checkpoint selection.
    daily = read_archive(ROOT / "data/external/fitbit.zip").rename(
        columns={"Id": "UserID", "date": "Date", "StepTotal": "Steps"}
    )
    external, ext_counts = examples(daily, LENGTH, len(daily))
    report = {
        "target": "next-day recorded steps",
        "history_days": LENGTH,
        "training": "synthetic HealthAI data only",
        "seed": SEED,
        "selected_epoch": epoch,
        "train_windows": len(y),
        "validation_windows": len(val[2]),
        "synthetic_test": results(test, test_counts),
        "fitbit_external": results(external, ext_counts),
        "fitbit_member": MEMBER,
        "sha256": SHA,
    }
    text = json.dumps(report, indent=2, allow_nan=False)
    (ROOT / "machine_learning/reports/fitbit_transfer.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
