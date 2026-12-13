"""Экспорт exact model version из release manifest для локального API."""

import argparse
import json
from pathlib import Path

import joblib
import mlflow
from mlflow import MlflowClient

from housing_price.features import FEATURES, TARGET
from housing_price.orchestration_stages import atomic_output
from housing_price.registry import smoke_uri
from housing_price.train import BUNDLE_FORMAT_VERSION


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracking-uri", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    name, version = manifest["model_name"], str(manifest["model_version"])
    uri = f"models:/{name}/{version}"
    if manifest["resolved_model_uri"] != uri or not manifest["quality_gate"]["passed"]:
        parser.error("Нужен успешный manifest с exact URI")
    if manifest["decision"]["status"] not in {"approved", "rolled_back"}:
        parser.error("Manifest должен описывать выпуск или rollback")
    mlflow.set_tracking_uri(args.tracking_uri)
    mlflow.set_registry_uri(args.tracking_uri)
    record = MlflowClient().get_model_version(name, version)
    tags = record.tags
    if (
        tags.get("validation_status") != "passed"
        or tags.get("release_status") not in {"approved", "rolled_back"}
        or record.run_id != manifest["mlflow_run_id"]
        or any(tags.get(key) != manifest[key] for key in ("source_commit", "data_sha256"))
    ):
        parser.error("Registry не подтверждает происхождение и выпуск версии")
    smoke_uri(uri)
    model = mlflow.sklearn.load_model(uri)
    trained = MlflowClient().get_run(record.run_id).data.params
    bundle = {
        "format_version": BUNDLE_FORMAT_VERSION,
        "model": model,
        "features": list(FEATURES),
        "target": TARGET,
        "train": {"model": trained["model"], "seed": int(trained["seed"])},
        "split": {},
        "metrics": manifest["quality_gate"],
        "data": {"data_sha256": manifest["data_sha256"]},
        "release_identity": {
            "name": name,
            "version": version,
            "source_commit": tags["source_commit"],
        },
    }
    with atomic_output(args.output, replace=False) as temporary:
        joblib.dump(bundle, temporary)


if __name__ == "__main__":
    main()
