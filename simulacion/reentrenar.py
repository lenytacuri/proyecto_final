"""Replay the champion configuration on the fixed historical partition."""
import hashlib
import json
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from sklearn.base import clone
from sklearn.model_selection import GroupKFold
from sklearn.metrics import root_mean_squared_error

from check_snowflake import connect

ROOT = Path(__file__).resolve().parents[1]
NAME = "protein-affinity-modelo"


def metrics(y, predictions):
    n = len(y)//5
    selected = np.argsort(-predictions, kind="stable")[:n]
    hits = int(np.sum(y.to_numpy()[selected] >= 7))
    return dict(rmse=float(root_mean_squared_error(y, predictions)),
                selected=n, hits=hits, precision=hits/n)


def retrain(snapshot, batch_id=None):
    spec_path = ROOT/"docs/simulacion/particion_reentrenamiento.json"
    spec = json.loads(spec_path.read_text())
    data = pd.read_parquet(snapshot/"datos_modelado.parquet")
    metadata = pd.read_parquet(snapshot/"metadatos_modelado.parquet")
    split = pd.read_parquet(snapshot/"split/asignacion.parquet")
    manifest = json.loads((snapshot/"manifest.json").read_text())
    if not data.index.equals(metadata.index) or not data.index.equals(split.index):
        raise ValueError("Snapshot desalineado")
    roles = {r["observation_id"]:r["role"] for r in spec["assignments"]}
    indices = metadata.OBSERVATION_ID.map(roles)
    mask = split.PARTICION.eq("train") | indices.eq("add_to_train")
    held = indices.eq("comparison")
    groups = data[manifest["group"]]
    if (mask.sum(),held.sum()) != (4213,234) or set(groups[mask]) & set(groups[held]):
        raise ValueError("Partición inesperada o cruce de grupos")
    train = data.loc[mask].sort_values(by=manifest["group"], kind="stable")
    hold = data.loc[held].sort_index()
    features = manifest["predictors"]
    target = manifest["target"]
    client = mlflow.MlflowClient()
    champion = client.get_model_version_by_alias(NAME,"champion")
    reference_run = champion.tags.get("reference_run_id", champion.run_id)
    if reference_run != "72fe83523ad74823a97ba08087442c50":
        raise ValueError("La referencia de alerta corresponde a SVR v1")
    model = mlflow.sklearn.load_model(f"models:/{NAME}/{champion.version}")
    x, y = train[features].astype(float), train[target]
    mandatory = split.loc[train.index,"ENTRENAMIENTO_OBLIGATORIO"].astype(bool)
    eligible = np.flatnonzero(~mandatory)
    fixed = np.flatnonzero(mandatory)
    folds=[]
    for tr, va in GroupKFold(n_splits=5).split(eligible, groups=train.iloc[eligible][manifest["group"]]):
        tr, va = np.r_[eligible[tr],fixed], eligible[va]
        if set(train.iloc[tr][manifest["group"]]) & set(train.iloc[va][manifest["group"]]):
            raise ValueError("Grupos cruzados en CV")
        candidate = clone(model).fit(x.iloc[tr],y.iloc[tr])
        folds.append(metrics(y.iloc[va],candidate.predict(x.iloc[va])))
    margin = float(np.std([r["precision"] for r in folds],ddof=1))
    candidate = clone(model).fit(x,y)
    xh, yh = hold[features].astype(float), hold[target]
    old, new = metrics(yh,model.predict(xh)), metrics(yh,candidate.predict(xh))
    gain = new["precision"]-old["precision"]
    report = dict(champion_version=champion.version, champion_run_id=champion.run_id,
                  champion=old, challenger=new, cv=folds, margin=margin, gain=gain,
                  recommend=gain>margin and new["rmse"]<=old["rmse"],
                  train_rows=len(train), comparison_rows=len(hold),
                  comparison="retrospectiva", approval="pending")
    if batch_id is None:
        print(json.dumps(report),flush=True)
        return report
    mlflow.set_experiment("protein-affinity")
    with mlflow.start_run(run_name=f"reentrenamiento_{batch_id}") as run:
        mlflow.set_tags({"phase":"reentrenamiento","reason":"rmse_alert","batch_id":str(batch_id)})
        mlflow.log_params({**model.named_steps["modelo"].get_params(),
                           "snapshot":spec["snapshot"], "split_sha256":hashlib.sha256(spec_path.read_bytes()).hexdigest()})
        mlflow.log_metrics({"champion_rmse":old["rmse"],"challenger_rmse":new["rmse"],
                            "precision_gain":gain,"promotion_margin":margin})
        mlflow.sklearn.log_model(candidate,"pipeline",signature=infer_signature(x.head(),candidate.predict(x.head())))
        version = mlflow.register_model(f"runs:/{run.info.run_id}/pipeline",NAME)
        client.set_registered_model_alias(NAME,"challenger",version.version)
        report.update(challenger_version=version.version,challenger_run_id=run.info.run_id)
        mlflow.log_dict(report,"comparison.json")
    return report


def conditional(batch_id, snapshot, evaluation):
    # Only the intentionally shifted full-size web demo starts this replay.
    if not evaluation["alert"] or evaluation["labels_received"] != 97:
        return
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT INPUTS:drift_demo::BOOLEAN FROM ANALYTICS.LOTES_INFERENCIA WHERE BATCH_ID=%s",(str(batch_id),))
        row=cur.fetchone()
        if not row or not row[0]:
            return
        out = ROOT/"data/simulacion/reentrenamientos"/str(batch_id)
        out.parent.mkdir(parents=True,exist_ok=True)
        try:
            out.mkdir()
        except FileExistsError:
            print(f"Ya existe una ejecución de reentrenamiento para {batch_id}",flush=True)
            return
    try:
        report=retrain(snapshot,batch_id)
        (out/"comparison.json").write_text(json.dumps(report,indent=2)+"\n")
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE ANALYTICS.ETIQUETAS_LOTES_WEB
                SET EVALUATION=OBJECT_INSERT(
                    OBJECT_INSERT(EVALUATION,'reentrenamiento',PARSE_JSON(%s),TRUE),
                    'reentrenamiento_estado','completed'::VARIANT,TRUE)
                WHERE BATCH_ID=%s""",(json.dumps(report),str(batch_id)))
        print(json.dumps(report),flush=True)
    except Exception:
        (out/"failed").touch()
        with connect() as conn, conn.cursor() as cur:
            cur.execute("""UPDATE ANALYTICS.ETIQUETAS_LOTES_WEB
                SET EVALUATION=OBJECT_INSERT(EVALUATION,'reentrenamiento_estado','failed'::VARIANT,TRUE)
                WHERE BATCH_ID=%s""",(str(batch_id),))
        raise
