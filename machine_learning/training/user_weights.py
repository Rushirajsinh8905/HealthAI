"""Explain the next day's forecast for a synthetic profile."""

import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd
import torch
from pytorch_forecasting import (
    TemporalFusionTransformer,
    TimeSeriesDataSet,
)

from machine_learning.inference.complete_what_if import (
    CHECKPOINT_PATH,
    DATA_PATH,
    USER_ID,
    build_dataset,
    forecast_rows,
    load_data,
    load_tft_model,
)

USER_ID_TO_ANALYZE = USER_ID


@dataclass
class TFTExplanation:
    user_id: int
    prediction: float
    top_encoder_features: List[Tuple[str, float]]
    top_static_features: List[Tuple[str, float]]
    top_attention_timesteps: List[Tuple[int, float]]


def explain_user(
    model: TemporalFusionTransformer,
    dataset: TimeSeriesDataSet,
    df: pd.DataFrame,
    user_id: int,
) -> Optional[TFTExplanation]:
    user_df = df[df["UserID"] == user_id].sort_values("time_idx")
    if len(user_df) < dataset.max_encoder_length:
        print("Not enough history for user")
        return None

    user_ds = TimeSeriesDataSet.from_dataset(
        dataset, forecast_rows(user_df), stop_randomization=True, predict=True
    )

    loader = user_ds.to_dataloader(train=False, batch_size=1, num_workers=0)

    with torch.no_grad():
        x, _ = next(iter(loader))
        raw_output = model(x)

    # Prediction
    prediction = float(raw_output["prediction"].squeeze().cpu().numpy())

    # Interpretability
    interpretation = model.interpret_output(raw_output, reduction="none")

    # Encoder variables
    enc_raw = interpretation["encoder_variables"][0]

    if enc_raw.ndim == 0:
        enc_imp = np.array([float(enc_raw.cpu().numpy())])
    elif enc_raw.ndim == 1:
        enc_imp = enc_raw.cpu().numpy()
    else:
        enc_imp = enc_raw.mean(0).cpu().numpy()

    enc_names = model.encoder_variables
    n = min(len(enc_names), len(enc_imp))
    top_encoder = sorted(
        zip(enc_names[:n], enc_imp[:n]), key=lambda x: x[1], reverse=True
    )[:10]

    # Static variables
    stat_raw = interpretation["static_variables"][0]
    stat_imp = stat_raw.cpu().numpy()

    stat_names = model.static_variables
    n = min(len(stat_names), len(stat_imp))

    top_static = sorted(
        zip(stat_names[:n], stat_imp[:n]), key=lambda x: x[1], reverse=True
    )[:10]

    # Temporal attention
    attn = interpretation["attention"][0]
    attn = attn.mean(-1).cpu().numpy() if attn.ndim > 1 else attn.cpu().numpy()

    top_time = sorted(
        [(i, attn[-(i + 1)]) for i in range(len(attn))],
        key=lambda x: x[1],
        reverse=True,
    )[:10]

    return TFTExplanation(
        user_id=user_id,
        prediction=round(prediction, 2),
        top_encoder_features=[(k, round(float(v), 3)) for k, v in top_encoder],
        top_static_features=[(k, round(float(v), 3)) for k, v in top_static],
        top_attention_timesteps=[(k, round(float(v), 3)) for k, v in top_time],
    )


def main():
    print("TFT")
    df = load_data(DATA_PATH, USER_ID_TO_ANALYZE)
    model = load_tft_model(CHECKPOINT_PATH)
    dataset = build_dataset(df, model)

    explanation = explain_user(
        model=model, dataset=dataset, df=df, user_id=USER_ID_TO_ANALYZE
    )

    print("\nRESULT")
    print(explanation)


if __name__ == "__main__":
    main()
