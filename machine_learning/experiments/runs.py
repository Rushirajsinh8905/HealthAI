"""Show the newest completed run for each named model, reading local MLflow only."""

from mlflow import MlflowClient

from .common import ROOT


def main():
    client = MlflowClient(tracking_uri=(ROOT / "mlruns").as_uri())
    for experiment in client.search_experiments():
        if not experiment.name.startswith("healthai-"):
            continue
        print(experiment.name)
        seen = set()
        for run in client.search_runs(
            [experiment.experiment_id],
            filter_string="attributes.status = 'FINISHED'",
            order_by=["attributes.start_time DESC"],
        ):
            name = run.info.run_name
            if name in seen:
                continue
            seen.add(name)
            values = "  ".join(
                f"{k}={v:.4f}"
                for k, v in sorted(run.data.metrics.items())
                if k.endswith("mae") and not k.startswith("validation")
            )
            print(f"  {name:<16} {run.info.run_id[:8]}  {values}")


if __name__ == "__main__":
    main()
