"""Replay historical holdout in eight ordinal batches."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import mlflow
from sklearn.metrics import root_mean_squared_error
from check_snowflake import connect

NAME = "protein-affinity-modelo"
FEATURE = "MIN_DISTANCE_ANGSTROM"


def psi(reference, observed):
    ref = reference.dropna().to_numpy()
    test = observed.dropna().to_numpy()
    cuts = np.unique(np.quantile(ref, np.arange(1, 10) / 10))
    edges = [-np.inf, *cuts, np.inf]
    def proportions(values, missing):
        counts = np.r_[np.histogram(values, bins=edges)[0], missing] + 0.5
        return counts / counts.sum()
    p = proportions(ref, reference.isna().sum())
    q = proportions(test, observed.isna().sum())
    return float(np.sum((q-p)*np.log(q/p)))


def save(run, batch, phase, records):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS ANALYTICS.SIMULACION_LOTES
            (SIMULATION_ID VARCHAR, BATCH_ID INTEGER, PHASE VARCHAR,
             RECORDED_AT TIMESTAMP_LTZ, PAYLOAD VARIANT)""")
        cur.execute("""MERGE INTO ANALYTICS.SIMULACION_LOTES t
            USING (SELECT %s AS sim, %s AS batch, %s AS phase, PARSE_JSON(%s) AS payload) s
            ON t.SIMULATION_ID=s.sim AND t.BATCH_ID=s.batch AND t.PHASE=s.phase
            WHEN NOT MATCHED THEN INSERT VALUES (s.sim,s.batch,s.phase,CURRENT_TIMESTAMP(),s.payload)""",
            (run, batch, phase, json.dumps(records, allow_nan=False)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "score", "evaluate"])
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    run = args.output.name
    if args.phase == "prepare":
        data = pd.read_parquet(args.snapshot / "datos_modelado.parquet")
        meta = pd.read_parquet(args.snapshot / "metadatos_modelado.parquet")
        split = pd.read_parquet(args.snapshot / "split/asignacion.parquet")
        if not data.index.equals(meta.index) or not data.index.equals(split.index):
            raise ValueError("Desalineación del snapshot")
        features = json.loads((args.snapshot / "manifest.json").read_text())["predictors"]
        ids = split.index[split.PARTICION.eq("test")]
        ids = sorted(ids, key=lambda i: hashlib.sha256(str(meta.at[i, "OBSERVATION_ID"]).encode()).digest())
        data.loc[split.PARTICION.eq("train"), features].to_parquet(args.output / "reference.parquet")
        metadata = ["OBSERVATION_ID", "PDB_ID", "LIGAND_CHAINS_JSON", "RECEPTOR_CHAINS_JSON"]
        for batch, part in enumerate(np.array_split(ids, 8), 1):
            folder = args.output / str(batch)
            folder.mkdir(exist_ok=False)
            inputs = pd.concat([meta.loc[part, metadata], data.loc[part, features]], axis=1)
            if batch == 8:
                inputs[FEATURE] += 10
            inputs.to_parquet(folder / "inputs.parquet", index=False)
            meta.loc[part, ["OBSERVATION_ID"]].assign(PKD=data.loc[part, "PKD"]).to_parquet(folder / "labels.parquet", index=False)
        return
    if args.phase == "score":
        version = mlflow.MlflowClient().get_model_version_by_alias(NAME, "champion")
        model = mlflow.pyfunc.load_model(f"models:/{NAME}/{version.version}")
        reference = pd.read_parquet(args.output / "reference.parquet")
        features = model.metadata.signature.inputs.input_names()
    summaries = []
    for batch in range(1, 9):
        folder = args.output / str(batch)
        path = folder / "ranking.csv"
        if args.phase == "score":
            inputs = pd.read_parquet(folder / "inputs.parquet")
            pred = inputs[["OBSERVATION_ID", "PDB_ID", "LIGAND_CHAINS_JSON", "RECEPTOR_CHAINS_JSON"]].copy()
            pred["pkd_predicho"] = model.predict(inputs[features].astype(float))
            if not np.isfinite(pred.pkd_predicho).all():
                raise ValueError("Predicción no finita")
            pred = pred.sort_values(["pkd_predicho", "OBSERVATION_ID"], ascending=[False, True])
            pred["prioritario"] = np.arange(len(pred)) < len(pred)//5
            pred["version"] = version.version
            pred["run_id"] = version.run_id
            drift = {key: psi(reference[key], inputs[key]) for key in features if reference[key].notna().any()}
            metrics = {"batch":batch, "psi_feature_inducida":drift[FEATURE],
                       "alerta":drift[FEATURE]>0.25, "psi_por_feature":drift}
            if metrics["alerta"]:
                print(f"ALERTA lote {batch}: PSI de {FEATURE} = {drift[FEATURE]:.3f}", flush=True)
            save(run, batch, "ranking", {"predicciones":pred.to_dict("records"), "deriva":metrics})
            pred.to_csv(path,index=False)
            (folder/"drift.json").write_text(json.dumps(metrics,indent=2))
        else:
            pred = pd.read_csv(path)
            labels = pd.read_parquet(folder/"labels.parquet")
            joined = pred.merge(labels, on="OBSERVATION_ID", validate="one_to_one")
            if len(joined)!=len(pred) or len(joined)!=len(labels):
                raise ValueError("Etiquetas incompletas")
            n = len(joined)
            k = int(joined.prioritario.sum())
            positives = int(joined.PKD.ge(7).sum())
            hits = int(joined.loc[joined.prioritario,"PKD"].ge(7).sum())
            metrics = dict(batch=batch, rows=n, selected=k, positives=positives, hits=hits,
                           precision=hits/k, random_expected_hits=positives*k/n,
                           rmse=root_mean_squared_error(joined.PKD,joined.pkd_predicho))
            save(run,batch,"evaluation",metrics)
            drift=json.loads((folder/"drift.json").read_text())
            summaries.append({**metrics,"psi":drift["psi_feature_inducida"],"alerta":drift["alerta"]})
    if summaries:
        pd.DataFrame(summaries).to_csv(args.output/"summary.csv",index=False)


if __name__ == "__main__":
    main()
