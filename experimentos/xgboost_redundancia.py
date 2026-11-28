"""Run from the PSet 3 training container with its prepared snapshot."""
from pathlib import Path
import sys, json, hashlib, os
import pandas as pd
ROOT = Path.cwd() if (Path.cwd() / "src").exists() else Path.cwd().parent
sys.path.insert(0, str(ROOT))
from src.pipeline import construir_pipeline
from src.splitting import folds_por_grupos
config = json.loads((ROOT / "configs/pipelines.json").read_text())
snapshot = Path(json.loads((ROOT / "configs/dataset.local.json").read_text())["snapshot"]).name
carpeta = ROOT / "data/modelado" / snapshot
manifest = json.loads((carpeta / "manifest.json").read_text())
split_manifest = json.loads((carpeta / "split/manifest.json").read_text())
for archivo, esperado in [(carpeta / "datos_modelado.parquet", split_manifest["source_sha256"]),
                          (carpeta / "split/asignacion.parquet", split_manifest["assignment_sha256"])]:
    assert hashlib.sha256(archivo.read_bytes()).hexdigest() == esperado, f"Archivo modificado: {archivo.name}"
datos = pd.read_parquet(carpeta / "datos_modelado.parquet")
asignacion = pd.read_parquet(carpeta / "split/asignacion.parquet")
assert datos.index.equals(asignacion.index)
features = manifest["predictors"]
train = datos.loc[asignacion["PARTICION"].eq("train")].copy()
X_train = train[features]
y_train = train[manifest["target"]]
grupos_train = train[manifest["group"]]
solo_train = asignacion.loc[train.index, "ENTRENAMIENTO_OBLIGATORIO"]
print("Entrenamiento:", X_train.shape, "| Test reservado, sin analizar")

folds = folds_por_grupos(grupos_train, solo_train, n_splits=config["cv_folds"])
base = ROOT / "reports/baseline" / snapshot
contexto_baseline = json.loads((base / "contexto.json").read_text())
assert contexto_baseline["protocol"] == "defaults_v2"
assert contexto_baseline["source_sha256"] == split_manifest["source_sha256"]
assert contexto_baseline["split_assignment_sha256"] == split_manifest["assignment_sha256"]
assert hashlib.sha256((base / "folds.csv").read_bytes()).hexdigest() == contexto_baseline["folds_sha256"]
regenerados = pd.concat([pd.DataFrame({"fila_modelo":X_train.index[va],"fold_validacion":i+1}) for i,(_,va) in enumerate(folds)],ignore_index=True)
pd.testing.assert_frame_equal(regenerados,pd.read_csv(base / "folds.csv"))
for tr, va in folds:
    assert not set(grupos_train.iloc[tr]) & set(grupos_train.iloc[va])
    assert not solo_train.iloc[va].any()

import time

import mlflow
from sklearn.metrics import root_mean_squared_error
from threadpoolctl import threadpool_limits
from src.tracking import configurar_tracking

def seleccionar(X, umbral):
    if umbral is None:
        return list(X.columns)
    prioridad = X.isna().sum().sort_values(kind="stable").index
    correlacion = X.corr(method="spearman").abs()
    elegidas = []
    for columna in prioridad:
        if not correlacion.loc[columna, elegidas].ge(umbral).any():
            elegidas.append(columna)
    return [columna for columna in X.columns if columna in elegidas]

referencia = pd.read_csv(
    ROOT / "reports/tuning_xgb_pset4" / snapshot / "comparacion_tuning.csv"
).iloc[0]
parametros = json.loads(referencia.best_params)
configurar_tracking()
filas = []
for umbral in (None, 0.90, 0.95):
    nombre = "completo" if umbral is None else str(umbral)
    with mlflow.start_run(run_name=f"xgb_redundancia_{nombre}") as padre:
        mlflow.set_tags({"phase": "feature_selection", "test_used": "false"})
        mlflow.log_params({**parametros, "umbral": nombre, "seed": config["seed"],
                           "reference_run_id": referencia.best_run_id,
                           "snapshot": snapshot})
        mlflow.log_dict(contexto_baseline, "contexto.json")
        for i, (tr, va) in enumerate(folds, 1):
            columnas = seleccionar(X_train.iloc[tr], umbral)
            modelo = construir_pipeline("XGBRegressor", columnas, seed=config["seed"], n_jobs=1)
            modelo.set_params(**parametros)
            with mlflow.start_run(run_name=f"fold_{i}", nested=True) as hijo:
                inicio = time.monotonic()
                with threadpool_limits(limits=1):
                    modelo.fit(X_train.iloc[tr][columnas], y_train.iloc[tr])
                ajuste = time.monotonic() - inicio
                rmse_train = root_mean_squared_error(y_train.iloc[tr], modelo.predict(X_train.iloc[tr][columnas]))
                rmse_cv = root_mean_squared_error(y_train.iloc[va], modelo.predict(X_train.iloc[va][columnas]))
                metricas = {"n_features": len(columnas), "rmse_train": rmse_train,
                            "rmse_cv": rmse_cv, "brecha": rmse_cv-rmse_train,
                            "fit_seconds": ajuste}
                mlflow.log_params({**parametros, "fold": i, "umbral": nombre})
                mlflow.log_metrics(metricas)
                mlflow.log_dict({"seleccionadas": columnas,
                                 "excluidas": [c for c in features if c not in columnas]}, "columnas.json")
                filas.append({"umbral": nombre, "fold": i, **metricas,
                              "run_id": hijo.info.run_id, "parent_run_id": padre.info.run_id})
        bloque = pd.DataFrame(filas[-len(folds):])
        mlflow.log_metrics({"rmse_cv_mean": bloque.rmse_cv.mean(),
                            "rmse_cv_std": bloque.rmse_cv.std(ddof=1),
                            "rmse_train_mean": bloque.rmse_train.mean(),
                            "brecha_media": bloque.brecha.mean(),
                            "n_features_mean": bloque.n_features.mean()})
salida = ROOT / "reports/xgb_redundancia" / snapshot
salida.mkdir(parents=True, exist_ok=True)
resultados = pd.DataFrame(filas)
resultados.to_csv(salida / "folds.csv", index=False)
resumen = resultados.groupby("umbral", sort=False).agg(
    features_min=("n_features", "min"), features_max=("n_features", "max"),
    train=("rmse_train", "mean"), cv=("rmse_cv", "mean"),
    cv_std=("rmse_cv", "std"), brecha=("brecha", "mean"))
assert abs(resumen.loc["completo", "cv"] - referencia.rmse_cv) < 1e-9
resumen.to_csv(salida / "resumen.csv")
print(resumen)
