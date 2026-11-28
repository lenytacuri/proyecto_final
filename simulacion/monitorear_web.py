"""Monitor a web batch after the API has persisted its ranking."""
import json
import sys
import time
from pathlib import Path
from uuid import UUID

import mlflow
import pandas as pd

from api.batches import read_batch
from check_snowflake import connect
from ocho_lotes import FEATURE, NAME, psi

REFERENCE_RUN = "72fe83523ad74823a97ba08087442c50"


def monitor(batch_id, snapshot):
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        batch = read_batch(batch_id)
        if batch and batch["status"] in {"completed", "failed"}:
            break
        time.sleep(5)
    else:
        raise TimeoutError("El lote aún no terminó")
    result = batch["result"] or {}
    ranked = result.get("ranking", [])
    review = result.get("review", [])
    errors = result.get("errors", [])
    ids = [item["prediction_id"] for item in ranked + review]
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS ANALYTICS.MONITOREO_WEB
            (BATCH_ID VARCHAR NOT NULL, RECORDED_AT TIMESTAMP_LTZ NOT NULL, METRICS VARIANT NOT NULL)""")
        cur.execute("""SELECT INPUTS:features:MIN_DISTANCE_ANGSTROM::FLOAT, LATENCY_MS
            FROM ANALYTICS.PREDICCIONES WHERE PREDICTION_ID IN
            (SELECT VALUE::VARCHAR FROM TABLE(FLATTEN(INPUT => PARSE_JSON(%s))))""", (json.dumps(ids),))
        rows = cur.fetchall()
        if len(rows) != len(ids):
            raise ValueError("No coinciden los recibos de predicción del lote")
        report = dict(status=batch["status"], predictions=len(ids), errors=len(errors),
                      fallback=len(review), labels="pendientes", psi=None, alert=None)
        if rows:
            values = pd.DataFrame(rows, columns=[FEATURE, "latency"], dtype=float)
            partition = pd.read_parquet(snapshot/"split/asignacion.parquet", columns=["PARTICION"])
            train = pd.read_parquet(snapshot/"datos_modelado.parquet", columns=[FEATURE])
            reference = train.loc[partition.PARTICION.eq("train"), FEATURE]
            report.update(latency_p50_ms=float(values.latency.quantile(0.5)),
                          latency_p95_ms=float(values.latency.quantile(0.95)))
            if len(values) >= 20:
                report["psi"] = psi(reference, values[FEATURE])
                report["alert"] = report["psi"] > 0.25
        cur.execute("""MERGE INTO ANALYTICS.MONITOREO_WEB t
            USING (SELECT %s AS ID,PARSE_JSON(%s) AS METRICS) s ON t.BATCH_ID=s.ID
            WHEN NOT MATCHED THEN INSERT VALUES (s.ID,CURRENT_TIMESTAMP(),s.METRICS)""",
            (str(batch_id), json.dumps(report, allow_nan=False)))
    print(json.dumps(report), flush=True)
    if report["alert"]:
        print(f"ALERTA de entradas: {FEATURE}, PSI={report['psi']:.3f}", flush=True)




def evaluate(batch_id):
    import math

    batch = read_batch(batch_id)
    result = batch["result"]
    ranked = result["ranking"]
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT l.LABELS,l.EVALUATION,b.INPUTS:drift_demo::BOOLEAN
                     FROM ANALYTICS.ETIQUETAS_LOTES_WEB l
                     JOIN ANALYTICS.LOTES_INFERENCIA b USING(BATCH_ID)
                     WHERE l.BATCH_ID=%s""",
                    (str(batch_id),))
        payload, previous, drift_demo = cur.fetchone()
        labels = json.loads(payload)
        selected = [row for row in ranked if row["prioritario"]]
        positives = sum(labels[str(row["row"])] >= 7 for row in ranked)
        hits = sum(labels[str(row["row"])] >= 7 for row in selected)
        rmse = math.sqrt(sum((row["pkd"]-labels[str(row["row"])])**2 for row in ranked)/len(ranked)) if ranked else None
        identities = {(row["model_version"], row["run_id"]) for row in ranked}
        comparable = False
        if len(identities) == 1:
            version, run_id = identities.pop()
            if run_id == REFERENCE_RUN:
                comparable = True
            elif version and run_id:
                record = mlflow.MlflowClient().get_model_version(NAME, version)
                comparable = (record.run_id == run_id and
                              record.tags.get("reference_run_id") == REFERENCE_RUN)
        limit = 1.6249 + 2 * 0.0880
        report = dict(rmse=rmse, assessed=len(ranked), labels_received=len(labels),
                      selected=len(selected), hits=hits, positives=positives,
                      precision=hits/len(selected) if selected else None,
                      random_expected_hits=positives*len(selected)/len(ranked) if ranked else None,
                      alert=rmse>limit if comparable else None,
                      rmse_limit=limit if comparable else None)
        report["reentrenamiento_estado"] = ("pending" if
            report["alert"] and drift_demo and len(labels)==97 else None)
        if previous:
            saved = json.loads(previous)
            for key in ("reentrenamiento", "reentrenamiento_estado"):
                if saved.get("reentrenamiento") or saved.get("reentrenamiento_estado")=="failed":
                    report[key] = saved.get(key)
        cur.execute("""UPDATE ANALYTICS.ETIQUETAS_LOTES_WEB
            SET EVALUATION=PARSE_JSON(%s) WHERE BATCH_ID=%s""",
            (json.dumps(report, allow_nan=False), str(batch_id)))
    print(json.dumps(report), flush=True)
    if report["alert"]:
        print(f"ALERTA de desempeño: RMSE {rmse:.3f} supera {limit:.3f}", flush=True)
    return report


if __name__ == "__main__":
    batch_id = UUID(sys.argv[1])
    if sys.argv[2] == "evaluate":
        report = evaluate(batch_id)
        from reentrenar import conditional
        conditional(batch_id, Path("/snapshot"), report)
    else:
        monitor(batch_id, Path("/snapshot"))
