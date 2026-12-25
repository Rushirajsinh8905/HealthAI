"""Compare four fresh models using identical users, windows and available information."""

import argparse
import json
from copy import deepcopy

import numpy as np
import torch
from pytorch_forecasting import TemporalFusionTransformer
from pytorch_forecasting.data.encoders import TorchNormalizer
from pytorch_forecasting.metrics import MAE
from sklearn.linear_model import Ridge
from torch import nn
from xgboost import XGBRegressor

from .common import CSV, ROOT, SEED, begin, digest, metrics, record, save, synthetic

PARTS = ["Physical_Score", "Mental_Score", "Diet_Score", "Risk_Score", "Chronic_Score"]
WEEK = ["sin_weekday", "cos_weekday"]
LENGTH = 28
BATCH = 256


def windows(frame, ids, first, stop):
    """First and stop are zero-based target days. No target-day scores enter x."""
    data = frame.loc[frame.UserID.isin(ids)]
    raw = data[PARTS].to_numpy("float32").reshape(len(ids), 90, -1)
    scores = data.Health_Score.to_numpy("float32").reshape(len(ids), 90)
    np.testing.assert_allclose(raw.sum(2), scores, atol=2e-5)
    day = data.Date.dt.dayofweek.to_numpy().reshape(len(ids), 90)
    days = np.arange(first, stop)
    history = days[:, None] - np.arange(LENGTH, 0, -1)
    inputs = raw[:, history, :].reshape(-1, LENGTH, len(PARTS))
    angle = day[:, history].reshape(-1, LENGTH) * (2 * np.pi / 7)
    calendar = np.stack([np.sin(angle), np.cos(angle)], axis=2).astype("float32")
    baseline = inputs[:, -7:].sum(2).mean(1)
    y = scores[:, days].flatten()
    return np.concatenate([inputs, calendar], axis=2), baseline, y


class SmallTFT(nn.Module):
    def __init__(self):
        super().__init__()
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
            x_reals=PARTS + WEEK,
            time_varying_reals_encoder=PARTS + WEEK,
            time_varying_reals_decoder=WEEK,
        )

    def forward(self, x):
        n = len(x)
        # Only deterministic next-day calendar features are known in the decoder.
        decoder = torch.zeros_like(x[:, :1])
        angle = torch.atan2(x[:, -1, -2], x[:, -1, -1]) + 2 * np.pi / 7
        decoder[:, 0, -2] = angle.sin()
        decoder[:, 0, -1] = angle.cos()
        batch = dict(
            encoder_lengths=torch.full((n,), LENGTH),
            decoder_lengths=torch.ones(n, dtype=torch.long),
            encoder_cat=torch.empty(n, LENGTH, 0, dtype=torch.long),
            decoder_cat=torch.empty(n, 1, 0, dtype=torch.long),
            encoder_cont=x,
            decoder_cont=decoder,
            target_scale=torch.tensor([0.0, 1.0]).expand(n, 2),
        )
        return self.model(batch)["prediction"].flatten()


class LSTM(nn.Module):
    def __init__(self):
        super().__init__()
        self.rnn = nn.LSTM(len(PARTS + WEEK), 32, batch_first=True)
        self.output = nn.Linear(32, 1)

    def forward(self, x):
        sequence, _ = self.rnn(x)
        return self.output(sequence[:, -1]).flatten()


@torch.inference_mode()
def predict(model, array):
    model.eval()
    return torch.cat(
        [model(batch) for batch in torch.from_numpy(array).split(BATCH)]
    ).numpy()


def train_network(factory, train, val, epochs):
    torch.manual_seed(SEED)
    model = factory()
    optimizer = torch.optim.Adam(model.parameters(), lr=0.003)
    x, baseline, y = train
    v, vbase, vy = val
    x, target = torch.from_numpy(x), torch.from_numpy(y - baseline)
    best = float("inf")
    for epoch in range(epochs):
        model.train()
        for idx in torch.randperm(len(x)).split(BATCH):
            optimizer.zero_grad()
            loss = nn.functional.l1_loss(model(x[idx]), target[idx])
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
        error = np.abs(vbase + predict(model, v) - vy).mean()
        print(
            factory.__name__,
            epoch + 1,
            "validation MAE",
            round(float(error), 4),
            flush=True,
        )
        if error < best:
            best, state, selected = error, deepcopy(model.state_dict()), epoch + 1
    model.load_state_dict(state)
    return model, selected


def compare(epochs):
    torch.set_num_threads(3)
    begin("healthai-28-day")
    data, (train_ids, val_ids, test_ids) = synthetic()
    train = windows(data, train_ids, 28, 54)
    val = windows(data, val_ids, 54, 72)
    test = windows(data, test_ids, 72, 90)
    # Standardize component inputs using training windows only. All methods
    # learn the residual over the same seven-day mean, which is also reported.
    raw = train[0][:, :, :5].astype("float64")
    mean, std = raw.mean((0, 1)), raw.std((0, 1)).clip(min=1e-6)
    for x, _, _ in [train, val, test]:
        x[:, :, :5] = (x[:, :, :5] - mean) / std
    params = {
        "dataset_sha256": digest(CSV),
        "seed": SEED,
        "window": LENGTH,
        "train_n": len(train[0]),
        "train_profiles": 800,
        "validation_profiles": 100,
        "test_profiles": 100,
        "target": "next-day score minus prior seven-day average",
        "target_days": "29-54 / 55-72 / 73-90",
        "epochs_limit": epochs,
    }
    results = {}
    for name, method in [
        ("mean7", None),
        ("Ridge", Ridge(alpha=1.0)),
        (
            "XGBoost",
            XGBRegressor(
                n_estimators=100,
                max_depth=3,
                learning_rate=0.06,
                random_state=SEED,
                n_jobs=3,
            ),
        ),
        ("LSTM", LSTM),
        ("TFT", SmallTFT),
    ]:
        extra = {}
        if isinstance(method, type):
            model, selected = train_network(method, train, val, epochs)
            outputs = ROOT / "machine_learning/models/benchmark"
            outputs.mkdir(parents=True, exist_ok=True)
            torch.save(
                {
                    "state_dict": model.state_dict(),
                    "epoch": selected,
                    "components": PARTS,
                    "mean": mean.tolist(),
                    "std": std.tolist(),
                    "window": LENGTH,
                    "seed": SEED,
                    "dataset_sha256": params["dataset_sha256"],
                },
                outputs / f"{name.lower()}.pt",
            )
            extra = {
                "epoch": selected,
                "parameters": sum(p.numel() for p in model.parameters()),
            }
        elif method is not None:
            features, base, y = train
            method.fit(features.reshape(len(features), -1), y - base)
            if name == "XGBoost":
                outputs = ROOT / "machine_learning/models/benchmark"
                outputs.mkdir(parents=True, exist_ok=True)
                method.save_model(outputs / "xgboost.json")
                (outputs / "scaler.json").write_text(
                    json.dumps(
                        {
                            "mean": mean.tolist(),
                            "std": std.tolist(),
                            "components": PARTS,
                        }
                    )
                )
        if name == "Ridge":
            # Export a portable residual model, applied only to complete 28-day histories.
            artifact = {
                "components": PARTS,
                "mean": mean.tolist(),
                "std": std.tolist(),
                "coefs": method.coef_.tolist(),
                "intercept": float(method.intercept_),
                "dataset_sha256": params["dataset_sha256"],
            }
            (ROOT / "machine_learning/models/ridge_28.json").write_text(
                json.dumps(artifact, indent=2) + "\n"
            )
        result = {}
        for label, (features, base, y) in [("validation", val), ("test", test)]:
            prediction = base
            if isinstance(method, type):
                prediction = base + predict(model, features)
            elif method is not None:
                prediction = base + method.predict(features.reshape(len(features), -1))
            result.update(metrics(y, prediction, label))
        print(name, result, flush=True)
        record(name, params | extra, result)
        results[name] = result | extra
    save(
        "model_comparison",
        {
            "protocol": params,
            "results": results,
            "selected_by_validation_mae": min(
                results, key=lambda m: results[m]["validation_mae"]
            ),
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=5)
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("Provide at least one epoch")
    compare(args.epochs)
