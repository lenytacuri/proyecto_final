import math
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import mlflow
import pandas as pd
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import batches, main

FIXTURES = Path(__file__).parent / "fixtures"
REQUEST = {"pdb_id": "1A22", "ligand_chains": ["A"], "receptor_chains": ["B"]}
RUN_ID = "72fe83523ad74823a97ba08087442c50"
EXPECTED_RMSE = 1.5846640384508475


@pytest.fixture(scope="module")
def reference():
    columns = [item["name"] for item in main.CONTRACT["firma"]["inputs"]]
    sample = pd.read_parquet(FIXTURES / "historical_test.parquet")
    model = mlflow.pyfunc.load_model(str(FIXTURES / "svr"))
    assert list(sample.columns) == [*columns, "PKD"]
    return model, sample[columns], sample["PKD"]


@pytest.fixture
def client(monkeypatch, reference):
    model, predictors, _ = reference
    monkeypatch.setenv("PPA_FORCE_FALLBACK", "false")
    monkeypatch.setattr(main, "structure_for", lambda pdb_id: Path(pdb_id))
    monkeypatch.setattr(main, "save_prediction", lambda *args: None)
    monkeypatch.setattr(
        main, "load_champion", lambda: (SimpleNamespace(version="1", run_id=RUN_ID), model)
    )

    def features(path, ligand, receptor):
        if ligand != ["A"] or receptor != ["B"]:
            raise ValueError("Cadena desconocida")
        return predictors.iloc[0].to_dict()

    monkeypatch.setattr(main, "build_features", features)
    return TestClient(main.app)


def test_reference_rmse(reference):
    model, predictors, target = reference
    assert len(target) == 777
    rmse = math.sqrt(((model.predict(predictors) - target.to_numpy()) ** 2).mean())
    assert rmse == pytest.approx(EXPECTED_RMSE, abs=1e-6, rel=0)


def test_prediction_contract(client, reference):
    result = client.post("/predecir", json=REQUEST)
    assert result.status_code == 200
    payload = main.PredictionResponse.model_validate(result.json())
    model, predictors, _ = reference
    assert payload.pdb_id == REQUEST["pdb_id"]
    assert payload.pkd == pytest.approx(model.predict(predictors.iloc[:1])[0])
    assert payload.model_version == "1"
    assert payload.run_id == RUN_ID
    assert payload.fallback_used is False


@pytest.mark.parametrize("body", [
    {"pdb_id": "1A22", "ligand_chains": ["A"]},
    {**REQUEST, "ligand_chains": "A"},
    {**REQUEST, "ligand_chains": ["Z"]},
    {**REQUEST, "receptor_chains": ["A"]},
])
def test_invalid_input_returns_422(client, body):
    assert client.post("/predecir", json=body).status_code == 422


def test_automatic_fallback(client, monkeypatch):
    def unavailable():
        raise HTTPException(503)

    monkeypatch.setattr(main, "load_champion", unavailable)
    result = client.post("/predecir", json=REQUEST)
    assert result.status_code == 200
    payload = result.json()
    assert payload["pkd"] == main.DUMMY_MEAN_PKD
    assert payload["fallback_used"] is True
    assert payload["fallback_reason"] == "modelo_no_disponible"
    assert payload["decision"] == "revision_manual"
    assert payload["model_version"] is None


@pytest.mark.parametrize("mixed", [False, True])
def test_batch_ranking(monkeypatch, mixed):
    recorded = {}
    monkeypatch.setattr(batches, "connect", nullcontext)
    monkeypatch.setattr(batches, "set_state", lambda _, state, result, conn=None:
                        recorded.update(state=state, result=result))
    rows = [main.PredictionRequest(**REQUEST) for _ in range(6)]
    outcomes = iter([(8, "1"), (9, "1"), (9, "2" if mixed else "1"),
                     (4, "1"), (5, "1"), (10, None)])

    def infer(request, loaded, conn):
        pkd, version = next(outcomes)
        return main.PredictionResponse(
            prediction_id=str(uuid4()), pdb_id=request.pdb_id, pkd=pkd,
            decision="revision_manual" if version is None else "evaluar_en_ranking_del_lote",
            model_version=version, run_id=version, fallback_used=version is None,
            fallback_reason="manual" if version is None else None, latency_ms=1,
        )

    batches.process(uuid4(), rows, lambda: None, infer)
    assert recorded["state"] == "completed"
    result = recorded["result"]
    assert result["mixed_model_versions"] is mixed
    assert result["selected"] == (0 if mixed else 1)
    assert [row["row"] for row in result["ranking"]] == [3, 4, 2, 6, 5]
    assert [row["row"] for row in result["ranking"] if row["prioritario"]] == ([] if mixed else [3])
    assert [row["row"] for row in result["review"]] == [7]
