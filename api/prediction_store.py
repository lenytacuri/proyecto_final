"""Persist an inference receipt before returning it to the client."""

from contextlib import nullcontext
import json

from check_snowflake import connect


def save_prediction(request, features, response, connection=None):
    inputs = json.dumps({**request.model_dump(), "features": features}, allow_nan=False)
    outputs = response.model_dump_json()
    context = nullcontext(connection) if connection is not None else connect()
    with context as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO ANALYTICS.PREDICCIONES
               (PREDICTION_ID, CREATED_AT, INPUTS, OUTPUTS, MODEL_VERSION,
                RUN_ID, LATENCY_MS, FALLBACK_USED)
               SELECT %s, CURRENT_TIMESTAMP(), PARSE_JSON(%s), PARSE_JSON(%s),
                      %s, %s, %s, %s""",
            (response.prediction_id, inputs, outputs, response.model_version,
             response.run_id, response.latency_ms, response.fallback_used),
        )
