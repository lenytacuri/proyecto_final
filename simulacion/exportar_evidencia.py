"""Export the eight web batches and experiment tracking for the course delivery."""
import csv
import json
from pathlib import Path

import mlflow
import pandas as pd
from scipy.stats import ks_2samp
from check_snowflake import connect
from ocho_lotes import psi

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SNAPSHOT = Path("/snapshot")
BATCH_IDS = (
    "5ff3b9d8-3a5e-40f2-a125-0ae1115d5ace",
    "7ab757b1-6c20-43dd-8f8f-f71c0cb2f20d",
    "00779b67-48f0-4aa6-b595-04a98734607c",
    "8d1a4c91-fca1-486b-b88e-deb20d7e615c",
    "7364fcc1-76da-4099-84bf-73def4664cf9",
    "494438c9-822a-4a51-9ac6-f4da12d9f12a",
    "e2f723c3-da88-4642-bbf3-64854cd30f40",
    "282188d7-bb0c-4595-b0cc-f9700c7b7a7e",
)


def main():
    names = json.loads((SNAPSHOT/"manifest.json").read_text())["predictors"]
    split = pd.read_parquet(SNAPSHOT/"split/asignacion.parquet")
    data = pd.read_parquet(SNAPSHOT/"datos_modelado.parquet",columns=names)
    if not data.index.equals(split.index):
        raise ValueError("Training snapshot not aligned")
    train = data.loc[split.PARTICION.eq("train")].astype(float)
    predictions, monitoring, alerts = [], [], []
    with connect() as conn, conn.cursor() as cur:
        for number, bid in enumerate(BATCH_IDS,1):
            cur.execute("""SELECT b.INPUTS,b.RESULT,l.LABELS,l.EVALUATION,m.METRICS
                FROM ANALYTICS.LOTES_INFERENCIA b
                JOIN ANALYTICS.ETIQUETAS_LOTES_WEB l USING(BATCH_ID)
                JOIN ANALYTICS.MONITOREO_WEB m USING(BATCH_ID)
                WHERE b.BATCH_ID=%s AND b.STATUS='completed'""", (bid,))
            records = cur.fetchall()
            if len(records)!=1:
                raise ValueError(f"Evidence missing or duplicate for batch {number}")
            inputs,result,labels,evaluation,operational = map(json.loads,records[0])
            with (DOCS/"simulacion/csv_web"/f"lote_{number:02}.csv").open() as f:
                expected = list(csv.DictReader(f))
            keys=("ligand_chains","receptor_chains")
            identities=[(r["pdb_id"].upper(),*(r[k] for k in keys)) for r in inputs["rows"]]
            if identities != [(r["pdb_id"],*(r[k].split(";") for k in keys)) for r in expected]:
                raise ValueError(f"CSV does not match batch {number}")
            ranked=result["ranking"]+result["review"]
            ids=[row["prediction_id"] for row in ranked]
            cur.execute("""SELECT PREDICTION_ID,CREATED_AT,INPUTS,OUTPUTS,MODEL_VERSION,RUN_ID,
                LATENCY_MS,FALLBACK_USED FROM ANALYTICS.PREDICCIONES WHERE PREDICTION_ID IN
                (SELECT VALUE::VARCHAR FROM TABLE(FLATTEN(INPUT=>PARSE_JSON(%s))))""",(json.dumps(ids),))
            receipts={r[0]:r for r in cur.fetchall()}
            if len(receipts)!=len(ids) or len(labels)!=len(expected):
                raise ValueError(f"Incomplete receipts or labels for batch {number}")
            vectors=[]
            for row in ranked:
                pid,when,inp,out,version,run,latency,fallback=receipts[row["prediction_id"]]
                vector=json.loads(inp)["features"]
                vectors.append(vector)
                predictions.append(dict(lote=number,batch_id=bid,fila=row["row"],prediction_id=pid,
                    timestamp=when.isoformat(),pdb_id=row["pdb_id"],ligand_chains=";".join(row["input"]["ligand_chains"]),
                    receptor_chains=";".join(row["input"]["receptor_chains"]),pkd_predicho=row["pkd"],
                    pkd_experimental=labels[str(row["row"])],prioritario=row.get("prioritario",False),
                    version=version,run_id=run,latency_ms=latency,fallback=fallback,
                    inputs_json=inp,outputs_json=out))
            observed=pd.DataFrame(vectors,columns=names,dtype=float)
            diagnostics={}
            for name in names:
                ref, actual=train[name],observed[name]
                valid=ref.dropna()
                sample=actual.dropna()
                pvalue=float(ks_2samp(valid,sample,method="asymp").pvalue) if len(valid) and len(sample) else None
                diagnostics[name]=dict(pct_faltantes=100*float(actual.isna().mean()),
                    fuera_rango=int(((actual<valid.min()) | (actual>valid.max())).sum()) if len(valid) else None,
                    psi=psi(ref,actual) if len(valid) else None,ks_pvalue=pvalue)
            report = evaluation.get("reentrenamiento")
            monitoring.append(dict(lote=number,batch_id=bid,filas_csv=len(expected),
                predicciones=len(ids),errores=len(result["errors"]),respaldo=len(result["review"]),
                rmse=evaluation["rmse"],evaluadas=evaluation["assessed"],aciertos=evaluation["hits"],
                priorizados=evaluation["selected"],azar_esperado=evaluation["random_expected_hits"],
                tasa_priorizados=evaluation["selected"]/len(ids),pkd_media=float(observed.shape[0] and pd.Series([r["pkd"] for r in ranked]).mean()),
                pkd_p10=float(pd.Series([r["pkd"] for r in ranked]).quantile(.1)),
                pkd_p90=float(pd.Series([r["pkd"] for r in ranked]).quantile(.9)),
                latency_p50_ms=operational["latency_p50_ms"],latency_p95_ms=operational["latency_p95_ms"],
                psi_distancia=operational["psi"],alerta_entrada=operational["alert"],alerta_desempeno=evaluation["alert"],
                reentrenado=bool(report),drift_demo=inputs.get("drift_demo",False),
                diagnostico_features_json=json.dumps(diagnostics,allow_nan=False)))
            if operational["alert"]:
                alerts.append(dict(lote=number,batch_id=bid,tipo="entrada",metrica="PSI distancia mínima",
                                   valor=operational["psi"],umbral=.25,ventana="1 lote",severidad="revisión",
                                   responsable="equipo de datos",accion="revisar entradas y cálculo de predictores"))
            if evaluation["alert"]:
                alerts.append(dict(lote=number,batch_id=bid,tipo="desempeño",metrica="RMSE",
                                   valor=evaluation["rmse"],umbral=evaluation["rmse_limit"],ventana="1 lote etiquetado",
                                   severidad="alta",responsable="equipo de modelado",accion="evaluar reentrenamiento"))
            print(f"Lote {number}: {len(receipts)} recibos",flush=True)
    runs=mlflow.search_runs(experiment_names=["protein-affinity"])
    training=runs.loc[runs["tags.phase"].eq("reentrenamiento")].copy()
    decision=json.loads((DOCS/"simulacion/comparacion_lote_08.json").read_text())
    training["approval_recommendation"]=training.run_id.map({decision["challenger_run_id"]:decision["recommend"]})
    training["lote_web"]=training.run_id.map({decision["challenger_run_id"]:8})
    if len(predictions)!=777 or len(monitoring)!=8 or not training.run_id.eq(decision["challenger_run_id"]).any():
        raise ValueError("Incomplete submission evidence")
    for name, frame in {
        "predicciones":pd.DataFrame(predictions),"monitoreo":pd.DataFrame(monitoring),
        "alertas":pd.DataFrame(alerts),"corridas":runs,"reentrenamientos":training,
    }.items():
        frame.to_csv(DOCS/f"{name}.csv",index=False)


if __name__ == "__main__":
    main()
