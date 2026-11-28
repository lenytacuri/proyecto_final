"""Seed an empty MLflow registry from the versioned SVR reference."""
from pathlib import Path

import mlflow
from mlflow.exceptions import MlflowException

NAME = "protein-affinity-modelo"
REFERENCE = "72fe83523ad74823a97ba08087442c50"
FIXTURE = Path(__file__).resolve().parents[1] / "tests/fixtures/svr"


def main():
    client = mlflow.MlflowClient()
    try:
        registered = client.get_registered_model(NAME)
    except MlflowException as exc:
        if exc.error_code != "RESOURCE_DOES_NOT_EXIST":
            raise
    else:
        champion = registered.aliases.get("champion")
        if champion:
            print(f"Champion existente: versión {champion}")
            return
        raise RuntimeError("Existe un modelo registrado sin alias champion. Asigna el alias antes de continuar.")

    mlflow.set_experiment("protein-affinity")
    with mlflow.start_run(run_name="referencia_svr_pset3") as run:
        mlflow.log_metric("test_rmse", 1.5846640384508475)
        mlflow.log_artifacts(str(FIXTURE), artifact_path="pipeline")
        version = mlflow.register_model(f"runs:/{run.info.run_id}/pipeline", NAME)
        client.set_model_version_tag(NAME, version.version, "reference_run_id", REFERENCE)
        client.set_registered_model_alias(NAME, "champion", version.version)
        print(f"Champion inicial: versión {version.version}")


if __name__ == "__main__":
    main()
