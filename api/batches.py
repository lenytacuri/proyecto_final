"""Small CSV jobs for the local demonstration."""
import csv
import io
import json
import logging
from contextlib import nullcontext
from uuid import UUID

from check_snowflake import connect

FIELDS = {"pdb_id", "ligand_chains", "receptor_chains"}
logger = logging.getLogger(__name__)


def parse_csv(content, schema):
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
    if len(reader.fieldnames or ()) != 3 or set(reader.fieldnames or ()) != FIELDS:
        raise ValueError("Usa exactamente las columnas pdb_id, ligand_chains y receptor_chains.")
    rows = []
    for number, row in enumerate(reader, 2):
        if len(rows) == 100:
            raise ValueError("El lote admite hasta 100 interacciones.")
        if set(row) != FIELDS or any(value is None for value in row.values()):
            raise ValueError(f"Fila {number}: número de campos incorrecto.")
        try:
            rows.append(schema(pdb_id=row["pdb_id"].strip(),
                               ligand_chains=row["ligand_chains"].split(";"),
                               receptor_chains=row["receptor_chains"].split(";")))
        except ValueError as exc:
            raise ValueError(f"Fila {number}: PDB o cadenas inválidos.") from exc
    if not rows:
        raise ValueError("El CSV no contiene interacciones.")
    return rows


def enqueue(batch_id, filename, rows, drift_demo=False):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS ANALYTICS.LOTES_INFERENCIA
            (BATCH_ID VARCHAR NOT NULL PRIMARY KEY, CREATED_AT TIMESTAMP_LTZ NOT NULL,
             STATUS VARCHAR NOT NULL, INPUTS VARIANT NOT NULL, RESULT VARIANT)""")
        cur.execute("""INSERT INTO ANALYTICS.LOTES_INFERENCIA
            SELECT %s,CURRENT_TIMESTAMP(),'queued',PARSE_JSON(%s),NULL""",
            (str(batch_id), json.dumps({"filename": filename, "drift_demo": drift_demo, "rows": [r.model_dump() for r in rows]})))


def set_state(batch_id, state, result=None, connection=None):
    context = nullcontext(connection) if connection is not None else connect()
    with context as conn, conn.cursor() as cur:
        cur.execute("""UPDATE ANALYTICS.LOTES_INFERENCIA
            SET STATUS=%s, RESULT=PARSE_JSON(%s) WHERE BATCH_ID=%s""",
            (state, json.dumps(result, allow_nan=False), str(batch_id)))


def read_batch(batch_id: UUID):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT STATUS, RESULT FROM ANALYTICS.LOTES_INFERENCIA
            WHERE BATCH_ID=%s""", (str(batch_id),))
        row = cur.fetchone()
    if row is None:
        return None
    return {"batch_id": str(batch_id), "status": row[0],
            "result": json.loads(row[1]) if row[1] else None}


def process(batch_id, rows, load_model, infer):
    try:
        ranked, review, errors = [], [], []
        with connect() as conn:
            set_state(batch_id, "running", {"processed": 0, "total": len(rows)}, conn)
            loaded = load_model()
            for i, request in enumerate(rows, 2):
                try:
                    item = {"row": i, "input": request.model_dump(), **infer(request, loaded, conn).model_dump()}
                    (review if item["fallback_used"] else ranked).append(item)
                except Exception as exc:
                    detail = getattr(exc, "detail", None)
                    errors.append({"row": i, "pdb_id": request.pdb_id,
                                   "error": detail if isinstance(detail, str) else "No se pudo predecir esta fila."})
                if (i-1) % 5 == 0 or i-1 == len(rows):
                    set_state(batch_id, "running", {"processed": i-1, "total": len(rows)}, conn)
        versions = {(item["model_version"], item["run_id"]) for item in ranked}
        ranked.sort(key=lambda r: (-r["pkd"], r["row"]))
        selected = len(ranked) // 5 if len(versions) <= 1 else 0
        for i, item in enumerate(ranked):
            item["prioritario"] = i < selected
        set_state(batch_id, "completed" if ranked or review else "failed", {
            "ranking": ranked, "review": review, "errors": errors,
            "selected": selected, "mixed_model_versions": len(versions) > 1,
        })
    except Exception:
        logger.exception("Batch processing failed")
        set_state(batch_id, "failed", {"message": "El procesamiento del lote se interrumpió."})


def save_labels(batch_id, content):
    import math

    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT STATUS, INPUTS FROM ANALYTICS.LOTES_INFERENCIA WHERE BATCH_ID=%s",
                    (str(batch_id),))
        batch = cur.fetchone()
        if not batch:
            raise LookupError("Lote no encontrado.")
        if batch[0] != "completed":
            raise ValueError("Espera a que termine el lote.")
        inputs = json.loads(batch[1])["rows"]
        reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""), strict=True)
        expected = FIELDS | {"fila", "pkd_experimental"}
        if len(reader.fieldnames or ()) != len(expected) or set(reader.fieldnames or ()) != expected:
            raise ValueError("El CSV de etiquetas debe incluir fila, pdb_id, ligand_chains, receptor_chains y pkd_experimental.")
        labels = {}
        for record in reader:
            try:
                n = int(record["fila"])
                value = float(record["pkd_experimental"])
                if not 2 <= n < len(inputs)+2 or n in labels or not math.isfinite(value):
                    raise ValueError()
                source = inputs[n-2]
                if (source["pdb_id"].upper() != record["pdb_id"].strip().upper() or
                    any(source[key] != [c.strip() for c in record[key].split(";")]
                        for key in ("ligand_chains", "receptor_chains"))):
                    raise ValueError()
                labels[n] = value
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"Etiqueta inválida o interacción distinta en fila {record.get('fila')}.") from exc
        if len(labels) != len(inputs):
            raise ValueError("Incluye una etiqueta por cada fila del CSV original.")
        cur.execute("""CREATE TABLE IF NOT EXISTS ANALYTICS.ETIQUETAS_LOTES_WEB
            (BATCH_ID VARCHAR NOT NULL, RECEIVED_AT TIMESTAMP_LTZ, LABELS VARIANT, EVALUATION VARIANT)""")
        cur.execute("""MERGE INTO ANALYTICS.ETIQUETAS_LOTES_WEB t
            USING (SELECT %s AS ID, PARSE_JSON(%s) AS LABELS) s ON t.BATCH_ID=s.ID
            WHEN NOT MATCHED THEN INSERT (BATCH_ID,RECEIVED_AT,LABELS) VALUES(s.ID,CURRENT_TIMESTAMP(),s.LABELS)""",
            (str(batch_id), json.dumps(labels, allow_nan=False)))
        cur.execute("SELECT LABELS FROM ANALYTICS.ETIQUETAS_LOTES_WEB WHERE BATCH_ID=%s", (str(batch_id),))
        if json.loads(cur.fetchone()[0]) != {str(k): v for k, v in labels.items()}:
            raise ValueError("Este lote ya tiene un conjunto de etiquetas distinto.")
