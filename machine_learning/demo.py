"""Run the API in-process with synthetic inputs and all network integrations off."""

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient


def main():
    os.environ.update(PYTHON_DOTENV_DISABLED="1", ENABLE_TFT_DEMO="true")
    for key in (
        "GEMINI_API_KEY",
        "SUPABASE_URL",
        "SUPABASE_SERVICE_KEY",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_ANON_KEY",
    ):
        os.environ.pop(key, None)
    from backend.prediction_api import app

    root = Path(__file__).resolve().parents[1]
    checkin = json.loads((root / "docs/checkin.json").read_text())
    outputs = {}
    with TestClient(app) as client:
        for name, route in [
            ("first_day", "/predict"),
            ("components", "/recommend"),
            ("tft", "/recommend?mode=demo"),
        ]:
            response = client.post(route, json=checkin)
            response.raise_for_status()
            outputs[name] = response.json()
    path = root / "machine_learning/results/demo.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(outputs, indent=2, allow_nan=False) + "\n")
    first, demo = outputs["first_day"], outputs["tft"]
    print(
        f"Single check-in | Observed {first['final_score']} | Next-day Ridge {first['forecast_score']}"
    )
    print(
        f"Synthetic profile {demo['user_id_used']} | Next-day TFT {demo['forecast_score']}"
    )
    print(
        "Top encoder variables",
        ", ".join(v["feature"] for v in demo["explainability"]["top_features_by_vsn"]),
    )
    print(
        "Most attended lags",
        [v["days_ago"] for v in demo["explainability"]["temporal_attention"]],
    )
    print("Simulated seven-day changes, holding other inputs fixed")
    for rec in demo["recommendations"]:
        print(
            f"  {rec['feature']} set to {rec['target_value']} | {rec['delta']:+.2f} projected points"
        )
    if not demo["recommendations"]:
        print("  No positive change for this check-in")
    print(f"Full details saved to {path.relative_to(root)}")


if __name__ == "__main__":
    main()
