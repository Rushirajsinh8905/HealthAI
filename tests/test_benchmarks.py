"""Check the published metrics and guard against time and profile leakage."""

import json

import numpy as np
import pytest

from backend.forecasting import PARTS, Forecaster, Observation
from machine_learning.experiments.common import REPORTS, synthetic
from machine_learning.experiments.compare import windows


@pytest.fixture(scope="module")
def dataset():
    return synthetic()


def test_temporal_and_user_holdout(dataset):
    frame, (train, val, test) = dataset
    assert len(set(train) | set(val) | set(test)) == 1000
    assert [len(x) for x in (train, val, test)] == [800, 100, 100]
    one = frame[frame.UserID == test[0]].copy()
    x, base, target = windows(one, test[:1], 72, 73)
    # Changing day 73's score must not affect the inputs for day 73.
    one.loc[one.index[72], ["Diet_Score", "Health_Score"]] += 5
    new_x, new_base, new_target = windows(one, test[:1], 72, 73)
    np.testing.assert_array_equal(x, new_x)
    np.testing.assert_array_equal(base, new_base)
    np.testing.assert_allclose(new_target, target + 5)


def test_serving_reproduces_28_day_benchmark(dataset):
    frame, (_, _, test) = dataset
    model = Forecaster()
    errors = []
    for _, group in frame[frame.UserID.isin(test)].groupby("UserID"):
        rows = [
            Observation(row.Date.date(), tuple(getattr(row, k) for k in PARTS))
            for row in group.itertuples()
        ]
        for i in range(72, 90):
            forecast = model.predict(rows[i - 28 : i - 1], rows[i - 1])
            assert forecast["model"] == "ridge_28d"
            errors.append(abs(forecast["forecast_score"] - rows[i].score))
    result = json.loads((REPORTS / "model_comparison.json").read_text())["results"][
        "Ridge"
    ]
    assert len(errors) == result["test_n"] == 1800
    assert np.mean(errors) == pytest.approx(result["test_mae"], abs=0.005)


def test_public_step_report_is_a_separate_target():
    result = json.loads((REPORTS / "fitbit_steps.json").read_text())
    assert result["protocol"]["target"] == "next-day recorded step total"
    assert result["metrics"]["test_profiles"] > 0
    assert result["metrics"]["test_ridge_n"] == result["metrics"]["test_mean_n"]


def test_reloaded_benchmark_models_match_report(dataset):
    from machine_learning.inference.benchmark import model_predictions

    frame, (_, _, ids) = dataset
    x, base, truth = windows(frame, ids, 72, 90)
    report = json.loads((REPORTS / "model_comparison.json").read_text())["results"]
    for name, values in model_predictions(x, base).items():
        assert np.mean(np.abs(values - truth)) == pytest.approx(
            report[name]["test_mae"], abs=1e-4
        )


def test_profile_encoder_and_calendar_gaps(dataset):
    from backend.forecasting import MODELS
    from machine_learning.training.lstm_autoencoder import (
        CURRENT,
        EmbeddingGenerator,
        sequences,
    )

    frame = dataset[0].iloc[:180]
    encoder = EmbeddingGenerator(MODELS / "profile_encoder")
    result = encoder.generate(frame, latest=True)
    assert result.shape == (2, 129)
    assert len(CURRENT) == 9
    assert np.isfinite(result.values).all()
    with pytest.raises(ValueError):
        sequences(frame.drop(index=2), CURRENT)
