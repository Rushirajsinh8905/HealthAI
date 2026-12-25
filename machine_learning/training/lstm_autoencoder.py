"""30-day profile embeddings. Adapted from the team's Week 4 Keras autoencoder."""

import argparse
import json
import os
from pathlib import Path

os.environ.setdefault("KERAS_BACKEND", "torch")

import keras
import numpy as np
import pandas as pd
from keras.callbacks import EarlyStopping, ReduceLROnPlateau
from keras.layers import (
    LSTM,
    BatchNormalization,
    Dense,
    Input,
    RepeatVector,
    TimeDistributed,
)
from keras.models import Model
from keras.optimizers import Adam
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CSV = ROOT / "data/health_lifestyle_dataset.csv"
RESULTS = ROOT / "machine_learning/results"
DAYS = 30
ORIGINAL = [
    "Sleep_Hours",
    "Steps",
    "Heart_Rate_Avg",
    "Calories_Intake",
    "Mood_Score",
    "Water_Intake_L",
    "Sleep_Quality",
    "Exercise_Minutes",
    "Work_Hours",
    "Physical_Activity_Hours",
    "Social_Media_Usage",
]
# The current CSV lacks sleep quality and work hours. Do not fabricate either.
CURRENT = [
    ("final_calories" if key == "Calories_Intake" else key)
    for key in ORIGINAL
    if key not in {"Sleep_Quality", "Work_Hours"}
]


def sequences(frame, features, *, latest=False):
    """Return one complete, consecutive window per user for reconstruction."""
    if "UserID" not in frame:
        frame = frame.rename(columns={"User_Id": "UserID"})
    data = frame[["UserID", "Date", *features]].copy()
    data["Date"] = pd.to_datetime(data.Date, errors="raise")
    data = data.sort_values(["UserID", "Date"])
    if (
        data[["UserID", "Date"]].isna().any().any()
        or data.duplicated(["UserID", "Date"]).any()
    ):
        raise ValueError("Invalid user IDs or dates")
    users = data.groupby("UserID", sort=True)
    chosen = users.tail(DAYS) if latest else users.head(DAYS)
    grouped = chosen.groupby("UserID", sort=True)
    if (
        chosen.empty
        or not grouped.size().eq(DAYS).all()
        or not grouped.Date.diff().dropna().eq(pd.Timedelta(days=1)).all()
    ):
        raise ValueError("Each profile needs 30 consecutive observations")
    raw = chosen[features].to_numpy(dtype=np.float32).reshape(-1, DAYS, len(features))
    if not np.isfinite(raw).all():
        raise ValueError("Check missing or non-finite features")
    return chosen.UserID.unique(), raw


class HealthLSTMTrainer:
    def __init__(self, embedding_dim=128, lstm_units=256):
        self.embedding_dim = embedding_dim
        self.lstm_units = lstm_units
        self.scaler = StandardScaler()

    def build_model(self, sequence_length, n_features):
        input_layer = Input(shape=(sequence_length, n_features))
        lstm1 = LSTM(
            self.lstm_units, return_sequences=True, dropout=0.2, recurrent_dropout=0.2
        )(input_layer)
        lstm1_bn = BatchNormalization()(lstm1)
        lstm2 = LSTM(
            self.lstm_units // 2,
            return_sequences=True,
            dropout=0.2,
            recurrent_dropout=0.2,
        )(lstm1_bn)
        lstm2_bn = BatchNormalization()(lstm2)
        embedding = LSTM(self.embedding_dim, return_sequences=False, dropout=0.2)(
            lstm2_bn
        )
        embedding_bn = BatchNormalization()(embedding)
        repeat_vector = RepeatVector(sequence_length)(embedding_bn)
        lstm3 = LSTM(
            self.embedding_dim,
            return_sequences=True,
            dropout=0.2,
            recurrent_dropout=0.2,
        )(repeat_vector)
        lstm3_bn = BatchNormalization()(lstm3)
        lstm4 = LSTM(
            self.lstm_units // 2,
            return_sequences=True,
            dropout=0.2,
            recurrent_dropout=0.2,
        )(lstm3_bn)
        lstm4_bn = BatchNormalization()(lstm4)
        lstm5 = LSTM(
            self.lstm_units, return_sequences=True, dropout=0.2, recurrent_dropout=0.2
        )(lstm4_bn)
        output = TimeDistributed(Dense(n_features, activation="linear"))(lstm5)
        autoencoder = Model(
            inputs=input_layer, outputs=output, name="health_lstm_autoencoder"
        )
        encoder = Model(
            inputs=input_layer, outputs=embedding_bn, name="health_lstm_encoder"
        )
        return autoencoder, encoder

    def fit(self, raw, output, features, epochs=200, batch_size=32):
        keras.utils.set_random_seed(42)
        # Separate profiles before estimating means and variances.
        train, valid = train_test_split(raw, test_size=0.2, random_state=42)
        width = len(features)
        self.scaler.fit(train.reshape(-1, width))

        def normalize(x):
            return self.scaler.transform(x.reshape(-1, width)).reshape(x.shape)

        x, val = normalize(train), normalize(valid)
        model, encoder = self.build_model(DAYS, width)
        model.compile(optimizer=Adam(learning_rate=0.001), loss="mse", metrics=["mae"])
        history = model.fit(
            x,
            x,
            validation_data=(val, val),
            epochs=epochs,
            batch_size=batch_size,
            callbacks=[
                EarlyStopping(
                    monitor="val_loss", patience=20, restore_best_weights=True
                ),
                ReduceLROnPlateau(
                    monitor="val_loss", factor=0.5, patience=10, min_lr=1e-7
                ),
            ],
            verbose=2,
        )
        output.mkdir(parents=True, exist_ok=True)
        model.save(output / "autoencoder.keras")
        encoder.save(output / "encoder.keras")
        metadata = dict(
            features=features,
            days=DAYS,
            mean=self.scaler.mean_.tolist(),
            scale=self.scaler.scale_.tolist(),
            train_profiles=len(train),
            validation_profiles=len(valid),
            embedding_dim=self.embedding_dim,
            seed=42,
            epochs_run=len(history.history["val_loss"]),
            selected_epoch=int(np.argmin(history.history["val_loss"])) + 1,
            best_validation_mse=float(min(history.history["val_loss"])),
        )
        (output / "preprocessing.json").write_text(
            json.dumps(metadata, indent=2, allow_nan=False) + "\n"
        )


class EmbeddingGenerator:
    def __init__(self, directory):
        self.meta = json.loads((directory / "preprocessing.json").read_text())
        self.encoder = keras.models.load_model(
            directory / "encoder.keras", compile=False
        )

    def generate(self, frame, *, latest=False):
        ids, x = sequences(frame, self.meta["features"], latest=latest)
        scaled = (x - np.array(self.meta["mean"])) / np.array(self.meta["scale"])
        embeddings = self.encoder.predict(scaled.astype("float32"), verbose=0)
        if (
            embeddings.shape != (len(ids), self.meta["embedding_dim"])
            or not np.isfinite(embeddings).all()
        ):
            raise ValueError("Invalid encoder output")
        result = pd.DataFrame(
            embeddings, columns=[f"embedding_{i}" for i in range(embeddings.shape[1])]
        )
        result.insert(0, "UserID", ids)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument(
        "--original-schema", action="store_true", help="Use the 11 original columns"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--encoder-dir", type=Path, help="Load an existing encoder with --encode-only"
    )
    parser.add_argument("--epochs", type=int, default=200)
    parser.add_argument(
        "--smoke", action="store_true", help="One small training batch on 10 profiles"
    )
    parser.add_argument(
        "--encode-only", action="store_true", help="Reuse an existing encoder"
    )
    parser.add_argument("--user-id", help="Export one profile using --encode-only")
    parser.add_argument(
        "--latest",
        action="store_true",
        help="Export the most recent 30 days instead of the first",
    )
    args = parser.parse_args()
    if args.encoder_dir and not args.encode_only:
        parser.error("--encoder-dir requires --encode-only")
    if args.epochs < 1 or (args.user_id and not args.encode_only):
        parser.error("Use positive epochs and select a user only with --encode-only")
    output = args.output or RESULTS / (
        "lstm_smoke" if args.smoke else "lstm_autoencoder"
    )
    frame = pd.read_csv(args.csv)
    if "UserID" not in frame:
        frame = frame.rename(columns={"User_Id": "UserID"})
    if args.smoke and not args.encode_only:
        frame = frame[frame.UserID.isin(frame.UserID.unique()[:10])]
    if not args.encode_only:
        features = ORIGINAL if args.original_schema else CURRENT
        _, raw = sequences(frame, features)
        trainer = (
            HealthLSTMTrainer(embedding_dim=8, lstm_units=16)
            if args.smoke
            else HealthLSTMTrainer()
        )
        trainer.fit(raw, output, features, epochs=1 if args.smoke else args.epochs)
    if args.user_id:
        frame = frame[frame.UserID.astype(str) == args.user_id]
    output.mkdir(exist_ok=True, parents=True)
    result = EmbeddingGenerator(args.encoder_dir or output).generate(
        frame, latest=args.latest
    )
    dest = output / ("single_embedding.csv" if args.user_id else "user_embeddings.csv")
    result.to_csv(dest, index=False)
    print(
        f"Exported {len(result)} profile embeddings of size {len(result.columns) - 1} to {dest}"
    )


if __name__ == "__main__":
    main()
