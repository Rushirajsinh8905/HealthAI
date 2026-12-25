"""Train the 28-day TFT and export the best validation checkpoint for inference."""

import argparse

import lightning.pytorch as pl
import torch
from lightning.pytorch import Trainer
from lightning.pytorch.callbacks import EarlyStopping, ModelCheckpoint
from pytorch_forecasting import TemporalFusionTransformer, TimeSeriesDataSet
from pytorch_forecasting.data import GroupNormalizer
from pytorch_forecasting.data.encoders import NaNLabelEncoder
from pytorch_forecasting.metrics import MAE

from machine_learning.inference.complete_what_if import (
    DATA_PATH,
    RESULTS_DIR,
    USER_ID,
    load_data,
)

ENCODER_LEN, PRED_LEN = 28, 1


def training_dataset(train_df):
    static_categoricals = [
        "Gender",
        "Occupation",
        "Country",
        "Smoking_Habit",
        "Alcohol_Consumption",
        "Diabetes",
        "Mental_Health_Condition",
        "under_treatment",
    ]

    static_reals = ["Age", "Height_cm"]

    time_varying_known_categoricals = ["day_of_week", "is_weekend", "Season"]
    time_varying_known_reals = ["month"]

    time_varying_unknown_categoricals = ["Diet_Quality"]

    time_varying_unknown_reals = [
        "Weight_kg",
        "BMI",
        "Sleep_Hours",
        "Exercise_Minutes",
        "Steps",
        "Heart_Rate_Avg",
        "Physical_Activity_Hours",
        "Mood_Score",
        "Stress_Level",
        "Social_Media_Usage",
        "final_calories",
        "final_protein",
        "final_carbs",
        "final_fat",
        "Water_Intake_L",
        "sedentary_time_hours",
        "active_time_hours",
        "posture_score",
        "Physical_Score",
        "Mental_Score",
        "Diet_Score",
        "Risk_Score",
        "Chronic_Score",
    ]

    TARGET = "Health_Score"

    categorical_encoders = {
        c: NaNLabelEncoder(add_nan=True)
        for c in static_categoricals
        + time_varying_known_categoricals
        + time_varying_unknown_categoricals
    }

    return TimeSeriesDataSet(
        train_df,
        time_idx="time_idx",
        target=TARGET,
        group_ids=["UserID"],
        max_encoder_length=ENCODER_LEN,
        max_prediction_length=PRED_LEN,
        static_categoricals=static_categoricals,
        static_reals=static_reals,
        time_varying_known_categoricals=time_varying_known_categoricals,
        time_varying_known_reals=time_varying_known_reals,
        time_varying_unknown_categoricals=time_varying_unknown_categoricals,
        time_varying_unknown_reals=time_varying_unknown_reals,
        categorical_encoders=categorical_encoders,
        target_normalizer=GroupNormalizer(groups=["UserID"], transformation="softplus"),
        add_relative_time_idx=True,
        add_target_scales=True,
        add_encoder_length=True,
    )


def fit(epochs=50, accelerator="cpu", smoke=False):
    pl.seed_everything(42, workers=True)
    torch.set_num_threads(3)
    frame = load_data(DATA_PATH)
    if smoke:
        if USER_ID not in frame.UserID.values:
            raise ValueError("Choose an existing synthetic DEMO_USER_ID")
        ids = [USER_ID, *frame.UserID.unique()[:8]]
        frame = frame[frame.UserID.isin(ids)].copy()
    if not frame.groupby("UserID").size().eq(90).all():
        raise ValueError("This split expects 90 consecutive days per profile")
    train = training_dataset(frame[frame.time_idx < 54].copy())
    # Drop the first 26 days. The resulting first 28 observations are history
    # only. Validation targets span days 55–72. Days 73–90 stay unseen.
    validation = TimeSeriesDataSet.from_dataset(
        train,
        frame[frame.time_idx.between(54 - ENCODER_LEN, 71)].copy(),
        stop_randomization=True,
    )
    tft = TemporalFusionTransformer.from_dataset(
        train,
        hidden_size=16 if smoke else 256,
        lstm_layers=2,
        attention_head_size=4,
        dropout=0.1,
        hidden_continuous_size=16,
        learning_rate=1e-3,
        loss=MAE(),
    )
    out = RESULTS_DIR / ("tft_smoke" if smoke else "tft")
    out.mkdir(exist_ok=True, parents=True)
    checkpoint = ModelCheckpoint(
        dirpath=out / "training",
        filename="best",
        monitor="val_loss",
        mode="min",
        save_top_k=1,
        enable_version_counter=False,
    )
    trainer = Trainer(
        default_root_dir=out,
        max_epochs=1 if smoke else epochs,
        accelerator="cpu" if smoke else accelerator,
        devices=1,
        gradient_clip_val=0.1,
        callbacks=[EarlyStopping(monitor="val_loss", patience=10), checkpoint],
        logger=False,
        enable_progress_bar=False,
        enable_model_summary=False,
        limit_train_batches=2 if smoke else 1.0,
        limit_val_batches=2 if smoke else 1.0,
    )
    trainer.fit(
        tft,
        train.to_dataloader(train=True, batch_size=8 if smoke else 128, num_workers=0),
        validation.to_dataloader(
            train=False, batch_size=8 if smoke else 256, num_workers=0
        ),
    )
    if not checkpoint.best_model_path:
        raise RuntimeError("No valid checkpoint was produced")
    saved = torch.load(
        checkpoint.best_model_path, map_location="cpu", weights_only=False
    )
    packed = {
        key: saved[key]
        for key in ("state_dict", "hyper_parameters", "dataset_parameters")
    }
    dest = out / "inference.ckpt"
    torch.save(packed, dest)
    print(f"Exported epoch {saved['epoch'] + 1} to {dest}")
    return dest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument(
        "--accelerator", choices=["cpu", "gpu", "mps", "auto"], default="cpu"
    )
    parser.add_argument(
        "--smoke", action="store_true", help="Tiny two-batch CPU integration test"
    )
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("Epochs must be positive")
    fit(args.epochs, args.accelerator, args.smoke)


if __name__ == "__main__":
    main()
