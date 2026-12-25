"""Score forecasts independent of HTTP, storage and model training."""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np

PARTS = ["Physical_Score", "Mental_Score", "Diet_Score", "Risk_Score", "Chronic_Score"]
MODELS = Path(__file__).resolve().parents[1] / "machine_learning" / "models"
SHORT_WINDOWS = (1, 3, 7)


@dataclass(frozen=True)
class Observation:
    day: date
    components: tuple[float, ...]

    def __post_init__(self):
        if len(self.components) != len(PARTS) or not np.isfinite(self.components).all():
            raise ValueError(
                "A dated observation requires all five finite component scores."
            )

    @property
    def score(self):
        return sum(self.components)


def recent_history(
    previous: list[Observation], today: Observation
) -> list[Observation]:
    """Today's request wins over a stored copy. Only include consecutive previous dates."""
    by_date = {item.day: item for item in previous if item.day < today.day}
    history = [today]
    for offset in range(1, 28):
        item = by_date.get(today.day - timedelta(days=offset))
        if item is None:
            break
        history.append(item)
    return history[::-1]


class Forecaster:
    def __init__(self, directory: Path = MODELS):
        short = json.loads((directory / "ridge_short.json").read_text())
        long = json.loads((directory / "ridge_28.json").read_text())
        if (
            short["components"] != PARTS
            or long["components"] != PARTS
            or short["dataset_sha256"] != long["dataset_sha256"]
        ):
            raise ValueError("Incompatible model schema or training data")
        self.short = short["models"]
        self.long = long
        for n in SHORT_WINDOWS:
            if len(self.short[str(n)]["coefs"]) != 13:
                raise ValueError("Invalid short-window model")
        if len(long["coefs"]) != 28 * 7:
            raise ValueError("Invalid 28-day model")

    def predict(self, previous: list[Observation], today: Observation) -> dict:
        history = recent_history(previous, today)
        days = max(n for n in (*SHORT_WINDOWS, 28) if n <= len(history))
        inputs = history[-days:]
        recent_mean = float(np.mean([row.score for row in inputs[-7:]]))
        if days == 28:
            model = self.long
            values = np.asarray([row.components for row in inputs])
            scaled = (values - model["mean"]) / model["std"]
            angle = np.asarray([row.day.weekday() for row in inputs]) * (2 * np.pi / 7)
            x = np.column_stack([scaled, np.sin(angle), np.cos(angle)]).flatten()
            offset = recent_mean
        else:
            model = self.short[str(days)]
            x = [recent_mean, *today.components, *np.eye(7)[today.day.weekday()]]
            offset = 0.0
        predicted = offset + model["intercept"] + np.dot(x, model["coefs"])
        return {
            "forecast_score": round(float(predicted), 2),
            "forecast_date": (today.day + timedelta(days=1)).isoformat(),
            "history_days_used": days,
            "model": f"ridge_{days}d",
        }
