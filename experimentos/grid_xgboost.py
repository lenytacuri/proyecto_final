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

from sklearn.model_selection import ParameterGrid
from joblib import cpu_count
from src.experimentos import ajustar_candidatos

nombre = "XGBRegressor"
grids = {nombre: [
    {"modelo__max_depth": [2, 4, 6],
     "modelo__min_child_weight": [1, 5, 10],
     "modelo__subsample": [0.7, 1.0],
     "modelo__reg_lambda": [1, 10],
     "modelo__learning_rate": [0.03],
     "modelo__n_estimators": [300]},
]}
# The previously selected configuration is already part of this grid.
assert len(ParameterGrid(grids[nombre])) == 36
N_JOBS = min(8, cpu_count())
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
baseline = pd.read_csv(base / "comparacion.csv", index_col="modelo")

previo = pd.read_csv(ROOT / "reports/tuning" / snapshot / "comparacion_tuning.csv", index_col="modelo").loc[nombre]
baseline.loc[nombre, "rmse_mean"] = previo["rmse_cv"]
baseline.loc[nombre, "rmse_std"] = previo["rmse_cv_std"]
contexto = {
    "reference_run_id": previo["best_run_id"],
    **contexto_baseline,
    "protocol": "pset4_xgb_regularizacion_v1",
    "git_commit": os.getenv("TRAINING_SOURCE_COMMIT", "unknown"),
    "experiments_code_sha256": hashlib.sha256((ROOT / "src/experimentos.py").read_bytes()).hexdigest(),
    "grid": grids,
    "n_jobs": N_JOBS,
}
salida = ROOT / "reports/tuning_xgb_pset4" / snapshot
ajustar_candidatos(X_train, y_train, folds, grids, salida, contexto, baseline,
                   seed=config["seed"], n_jobs=N_JOBS)
