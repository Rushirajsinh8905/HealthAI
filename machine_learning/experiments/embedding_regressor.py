"""Reconstruction of the early LSTM + dense approach. Separate time-only protocol."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from machine_learning.training.lstm_autoencoder import (
    DAYS,
    DEFAULT_CSV,
    RESULTS,
    ROOT,
    EmbeddingGenerator,
    keras,
)


def examples(frame, encoder, day):
    """One window per profile. Day numbers are one-based."""
    target = frame[frame.time_idx == day - 1].set_index("UserID")["Health_Score"]
    history = frame[frame.time_idx.between(day - DAYS - 1, day - 2)]
    x = encoder.generate(history).set_index("UserID")
    weekly = history.groupby("UserID").tail(7).groupby("UserID").Health_Score.mean()
    return x.to_numpy(), target.loc[x.index].to_numpy(), weekly.loc[x.index].to_numpy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--encoder-dir",
        type=Path,
        default=ROOT / "machine_learning/models/profile_encoder",
    )
    args = parser.parse_args()
    keras.utils.set_random_seed(42)
    frame = pd.read_csv(DEFAULT_CSV).sort_values(["UserID", "Date"])
    encoder = EmbeddingGenerator(args.encoder_dir)
    # The encoder was selected using reconstruction on days 1-30 only.
    # Each profile contributes one target to each period. No claim of unseen-user accuracy.
    x, y, _ = examples(frame, encoder, 31)
    vx, vy, _ = examples(frame, encoder, 55)
    center, scale = float(y.mean()), float(y.std())
    head = keras.Sequential(
        [
            keras.Input((x.shape[1],)),
            keras.layers.Dense(64, activation="relu"),
            keras.layers.Dropout(0.2),
            keras.layers.Dense(32, activation="relu"),
            keras.layers.Dense(1),
        ]
    )
    head.compile(optimizer="adam", loss="mse")
    history = head.fit(
        x,
        (y - center) / scale,
        validation_data=(vx, (vy - center) / scale),
        epochs=80,
        batch_size=32,
        verbose=0,
        callbacks=[
            keras.callbacks.EarlyStopping(
                monitor="val_loss", patience=10, restore_best_weights=True
            )
        ],
    )
    out = RESULTS / "embedding_regressor"
    out.mkdir(parents=True, exist_ok=True)
    head.save(out / "head.keras")
    (out / "target_scale.json").write_text(
        json.dumps({"mean": center, "std": scale}, indent=2) + "\n"
    )
    tx, ty, weekly = examples(frame, encoder, 73)
    pred = head.predict(tx, verbose=0).reshape(-1) * scale + center
    report = dict(
        protocol="Reconstructed dense head. Same synthetic profiles. One target per period.",
        target_days=[31, 55, 73],
        selected_epoch=int(np.argmin(history.history["val_loss"])) + 1,
        test_forecasts=len(ty),
        test_mae=float(np.abs(pred - ty).mean()),
        mean7_mae=float(np.abs(weekly - ty).mean()),
    )
    output = json.dumps(report, indent=2, allow_nan=False)
    (out / "report.json").write_text(output + "\n")
    print(output)


if __name__ == "__main__":
    main()
