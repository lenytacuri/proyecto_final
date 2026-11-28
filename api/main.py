"""HTTP entry points for the protein affinity demo."""
import json
import math
import os
from pathlib import Path
from time import perf_counter
from typing import Annotated
from uuid import uuid4

import mlflow
import pandas as pd
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator

from api.prediction_store import save_prediction
from inference_features import build_features, protein_chain_pairs, resolve_pdb

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((ROOT / "docs/contrato_modelo.json").read_text())
MODEL_NAME = "protein-affinity-modelo"
ALIAS = "champion"
# Mean PKD on the 3,670 training rows of snapshot 20261118T044158953530Z.
DUMMY_MEAN_PKD = 7.344591575202435
CACHE = Path(os.getenv("RCSB_CACHE_DIR", str(ROOT / "data/rcsb")))
PdbId = Annotated[str, StringConstraints(pattern=r"^[0-9][A-Za-z0-9]{3}$")]
ChainId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
app = FastAPI(title="Afinidad entre proteínas")


class PredictionRequest(BaseModel):
    pdb_id: PdbId
    ligand_chains: list[ChainId] = Field(min_length=1, max_length=12)
    receptor_chains: list[ChainId] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def check_chains(self):
        chains = self.ligand_chains + self.receptor_chains
        if len(chains) != len(set(chains)):
            raise ValueError("Las cadenas deben ser únicas y los grupos no pueden solaparse.")
        return self


class PredictionResponse(BaseModel):
    prediction_id: str
    pdb_id: str
    pkd: float
    decision: str
    model_version: str | None
    run_id: str | None
    fallback_used: bool
    fallback_reason: str | None
    latency_ms: float


def structure_for(pdb_id):
    try:
        return resolve_pdb(pdb_id, CACHE)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, "No se pudo recuperar la estructura de RCSB.") from exc


def load_champion():
    try:
        version = mlflow.MlflowClient().get_model_version_by_alias(MODEL_NAME, ALIAS)
        # Resolve once, then pin inference and response to the very same version.
        model = mlflow.pyfunc.load_model(f"models:/{MODEL_NAME}/{version.version}")
        expected = [item["name"] for item in CONTRACT["firma"]["inputs"]]
        if model.metadata.signature.inputs.input_names() != expected:
            raise ValueError("Incompatible feature contract")
        return version, model
    except Exception as exc:
        raise HTTPException(503, "El modelo de afinidad no está disponible.") from exc


@app.get("/salud")
def health():
    if forced_fallback():
        return {"estado": "respaldo", "modelo_cargado": False, "motivo": "manual"}
    try:
        version, _ = load_champion()
    except HTTPException:
        return {"estado": "respaldo", "modelo_cargado": False, "motivo": "modelo_no_disponible"}
    return {"estado": "ok", "modelo_cargado": True, "version": version.version}


@app.get("/modelo")
def model_info():
    version, _ = load_champion()
    return {"nombre": MODEL_NAME, "alias": ALIAS, "version": version.version,
            "run_id": version.run_id}


@app.get("/pdb/{pdb_id}/cadenas")
def chains(pdb_id: PdbId):
    try:
        pairs = protein_chain_pairs(structure_for(pdb_id))
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, "No se pudieron identificar cadenas del primer modelo.") from exc
    return {"pdb_id": pdb_id.upper(), "chains": sorted({chain for pair in pairs for chain in pair}),
            "pairs": pairs, "assembly_validated": False}


def forced_fallback():
    return os.getenv("PPA_FORCE_FALLBACK", "false").strip().lower() in {"1", "true"}


@app.post("/predecir", response_model=PredictionResponse)
def predict(request: PredictionRequest):
    return predict_structure(request)


def model_for_batch():
    model = None
    version = None
    fallback_reason = "manual" if forced_fallback() else None
    if fallback_reason is None:
        try:
            version, model = load_champion()
        except HTTPException:
            fallback_reason = "modelo_no_disponible"
    return version, model, fallback_reason


def predict_structure(request: PredictionRequest, drift_demo=False, loaded=None, connection=None):
    start = perf_counter()
    path = structure_for(request.pdb_id)
    try:
        values = build_features(path, request.ligand_chains, request.receptor_chains)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, detail=[{
            "loc": ["body", "ligand_chains", "receptor_chains"], "msg": str(exc),
            "type": "invalid_structure_or_chains",
        }]) from exc
    if drift_demo:
        values["MIN_DISTANCE_ANGSTROM"] += 10
    version, model, fallback_reason = loaded if loaded is not None else model_for_batch()
    pkd = (DUMMY_MEAN_PKD if fallback_reason else
           float(model.predict(pd.DataFrame([values], dtype=float))[0]))
    if not math.isfinite(pkd):
        raise HTTPException(503, "El modelo no produjo una predicción finita.")
    response = PredictionResponse(
        prediction_id=str(uuid4()), pdb_id=request.pdb_id.upper(), pkd=pkd,
        decision="revision_manual" if fallback_reason else "evaluar_en_ranking_del_lote",
        model_version=version.version if version else None,
        run_id=version.run_id if version else None,
        fallback_used=fallback_reason is not None, fallback_reason=fallback_reason,
        latency_ms=round((perf_counter()-start)*1000, 3),
    )
    try:
        save_prediction(request, values, response, connection)
    except Exception as exc:
        raise HTTPException(503, "No se pudo registrar la predicción.") from exc
    return response


from fastapi import BackgroundTasks, Request
from api.batches import enqueue, parse_csv, process, read_batch, save_labels
from uuid import UUID


@app.post("/lotes", status_code=202)
async def upload_batch(request: Request, background: BackgroundTasks, drift_demo: bool = False):
    from starlette.concurrency import run_in_threadpool
    import csv

    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > 64 * 1024:
            raise HTTPException(413, "El CSV supera 64 KiB.")
        content.extend(chunk)
    try:
        rows = parse_csv(content.decode("utf-8"), PredictionRequest)
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from exc
    batch_id = uuid4()
    try:
        await run_in_threadpool(enqueue, batch_id, "lote.csv", rows, drift_demo)
    except Exception as exc:
        raise HTTPException(503, "No se pudo registrar el lote.") from exc
    execution_id = await run_in_threadpool(start_monitor, batch_id)
    background.add_task(process, batch_id, rows, lambda: model_for_batch(),
                        lambda row, loaded, conn: predict_structure(row, drift_demo, loaded, conn))
    return {"batch_id": str(batch_id), "status": "queued",
            "kestra_execution_id": execution_id}


def start_monitor(batch_id, phase="monitor"):
    import logging
    import requests

    url = os.getenv("KESTRA_URL")
    if not url:
        return None
    try:
        auth = (os.environ["KESTRA_USER"], os.environ["KESTRA_PASSWORD"])
        response = requests.post(
            url.rstrip("/") + "/api/v1/main/executions/protein.affinity/monitoreo_web",
            files={"batch_id": (None, str(batch_id)), "phase": (None, phase)}, auth=auth, timeout=10,
        )
        response.raise_for_status()
        return response.json()["id"]
    except (requests.RequestException, ValueError, KeyError):
        logging.getLogger(__name__).warning("Kestra no aceptó el monitoreo para %s", batch_id)
        return None


@app.get("/lotes/{batch_id}")
def batch_status(batch_id: UUID):
    try:
        batch = read_batch(batch_id)
    except Exception as exc:
        raise HTTPException(503, "No se pudo consultar el lote.") from exc
    if batch is None:
        raise HTTPException(404, "Lote no encontrado.")
    return batch


@app.post("/lotes/{batch_id}/etiquetas", status_code=202)
async def upload_labels(batch_id: UUID, request: Request):
    import csv
    from starlette.concurrency import run_in_threadpool

    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > 64 * 1024:
            raise HTTPException(413, "El CSV supera 64 KiB.")
        content.extend(chunk)
    try:
        await run_in_threadpool(save_labels, batch_id, content.decode("utf-8"))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from exc
    execution_id = await run_in_threadpool(start_monitor, batch_id, "evaluate")
    if not execution_id:
        raise HTTPException(503, "Las etiquetas se guardaron. Reenvía el mismo CSV para reintentar Kestra.")
    return {"batch_id": str(batch_id), "kestra_execution_id": execution_id}


@app.get("/lotes/{batch_id}/evaluacion")
def evaluation(batch_id: UUID):
    from check_snowflake import connect

    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT EVALUATION FROM ANALYTICS.ETIQUETAS_LOTES_WEB WHERE BATCH_ID=%s",
                    (str(batch_id),))
        row = cur.fetchone()
    if row is None:
        raise HTTPException(404, "El lote todavía no tiene etiquetas.")
    return {"batch_id": str(batch_id), "metrics": json.loads(row[0]) if row[0] else None}
