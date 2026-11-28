"""Apply an explicit Kestra decision against a verified comparison."""
import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import mlflow
from check_snowflake import connect

NAME = "protein-affinity-modelo"
ROOT = Path(__file__).resolve().parents[1]


def decide(batch_id, execution, operation, approved):
    if not re.fullmatch(r"[A-Za-z0-9]+", execution):
        raise ValueError("Invalid execution ID")
    comparison = json.loads(
        (ROOT/"data/simulacion/reentrenamientos"/str(batch_id)/"comparison.json").read_text()
    )
    client = mlflow.MlflowClient()
    expected, target = (("champion", "challenger") if operation == "promote"
                        else ("challenger", "champion"))
    current = client.get_model_version_by_alias(NAME, "champion")
    wanted = client.get_model_version(NAME, comparison[f"{target}_version"])
    if wanted.run_id != comparison[f"{target}_run_id"]:
        raise ValueError("The target model does not match the comparison")
    report = {"batch_id":str(batch_id), "execution_id":execution, "operation":operation,
              "approved":approved, "previous":current.version, "target":wanted.version}
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS ANALYTICS.DECISIONES_MODELO
            (EXECUTION_ID VARCHAR NOT NULL, RECORDED_AT TIMESTAMP_LTZ, DECISION VARIANT)""")
        cur.execute("SELECT COUNT(*) FROM ANALYTICS.DECISIONES_MODELO WHERE EXECUTION_ID=%s",(execution,))
        if cur.fetchone()[0]:
            raise ValueError("Decision already recorded")
        if approved:
            if operation == "promote" and not comparison["recommend"]:
                raise ValueError("Candidate did not pass the promotion rule")
            if (current.version != comparison[f"{expected}_version"]
                or current.run_id != comparison[f"{expected}_run_id"]):
                raise ValueError("Champion changed since the comparison")
            client.set_registered_model_alias(NAME,"champion",wanted.version)
        after = client.get_model_version_by_alias(NAME,"champion")
        if after.version != (wanted.version if approved else current.version):
            raise RuntimeError("Unexpected champion after decision")
        report.update(champion=after.version, run_id=after.run_id,
                      decided_at=datetime.now(timezone.utc).isoformat())
        cur.execute("""INSERT INTO ANALYTICS.DECISIONES_MODELO
            SELECT %s,CURRENT_TIMESTAMP(),PARSE_JSON(%s)""",(execution,json.dumps(report)))
    print(json.dumps(report),flush=True)


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("batch_id",type=UUID)
    parser.add_argument("execution")
    parser.add_argument("operation",choices=["promote","rollback"])
    parser.add_argument("approved",choices=["true","false","missing"])
    args=parser.parse_args()
    if args.approved == "missing":
        parser.error("Kestra reanudó sin decisión. Usa Resume en la tarea de aprobación y elige true o false.")
    decide(args.batch_id,args.execution,args.operation,args.approved=="true")
