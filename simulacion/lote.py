"""Run in the training container. Prepare, score and evaluate in separate calls."""
import argparse
import json
import math
from pathlib import Path

import mlflow
import pandas as pd
from sklearn.metrics import root_mean_squared_error

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("phase", choices=["prepare", "score", "evaluate"])
parser.add_argument("snapshot", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--size", type=int, default=20)
args = parser.parse_args()
out = args.output
out.mkdir(parents=True, exist_ok=True)
ranking = out / "ranking.csv"
if args.phase == "prepare":
    data = pd.read_parquet(args.snapshot / "datos_modelado.parquet")
    meta = pd.read_parquet(args.snapshot / "metadatos_modelado.parquet")
    split = pd.read_parquet(args.snapshot / "split/asignacion.parquet")
    assert data.index.equals(meta.index) and data.index.equals(split.index)
    ids = split.index[split.PARTICION.eq("test")]
    if not 5 <= args.size <= len(ids):
        parser.error("--size must be between 5 and the test size")
    ids = ids[:args.size]
    features = json.loads((args.snapshot / "manifest.json").read_text())["predictors"]
    metadata = ["OBSERVATION_ID", "PDB_ID", "LIGAND_CHAINS_JSON", "RECEPTOR_CHAINS_JSON"]
    for file, frame in {
        "inputs.parquet": pd.concat([meta.loc[ids, metadata], data.loc[ids, features]], axis=1),
        "labels.parquet": meta.loc[ids, ["OBSERVATION_ID"]].assign(PKD=data.loc[ids, "PKD"]),
    }.items():
        path = out / file
        if path.exists():
            raise FileExistsError(path)
        frame.to_parquet(path, index=False)
elif args.phase == "score":
    inputs = pd.read_parquet(out / "inputs.parquet")
    name = "protein-affinity-modelo"
    version = mlflow.MlflowClient().get_model_version_by_alias(name, "champion")
    model = mlflow.pyfunc.load_model(f"models:/{name}/{version.version}")
    columns = model.metadata.signature.inputs.input_names()
    result = inputs[["OBSERVATION_ID", "PDB_ID", "LIGAND_CHAINS_JSON", "RECEPTOR_CHAINS_JSON"]].copy()
    result["pkd_predicho"] = model.predict(inputs[columns].astype(float))
    if not result.pkd_predicho.map(math.isfinite).all():
        raise ValueError("Predicción no finita")
    result = result.sort_values(["pkd_predicho", "OBSERVATION_ID"], ascending=[False, True])
    result["prioritario"] = [i < len(result) // 5 for i in range(len(result))]
    result["version"] = version.version
    result["run_id"] = version.run_id
    result.to_csv(ranking, index=False, mode="x")
else:
    predictions = pd.read_csv(ranking)
    labels = pd.read_parquet(out / "labels.parquet")
    joined = predictions.merge(labels, on="OBSERVATION_ID", validate="one_to_one")
    if len(joined) != len(predictions) or len(joined) != len(labels):
        raise ValueError("Etiquetas incompletas")
    selected = joined[joined.prioritario]
    hits = int(selected.PKD.ge(7).sum())
    report = dict(rows=len(joined), selected=len(selected), hits=hits,
                  precision=hits / len(selected),
                  positives=int(joined.PKD.ge(7).sum()),
                  rmse=root_mean_squared_error(joined.PKD, joined.pkd_predicho))
    report["random_expected_hits"] = report["positives"] * len(selected) / len(joined)
    with (out / "metrics.json").open("x") as file:
        json.dump(report, file, indent=2)
    print(json.dumps(report))
