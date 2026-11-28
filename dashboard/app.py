"""Dashboard for the audited web simulation."""
import json
from pathlib import Path

import pandas as pd
import streamlit as st

DOCS = Path("/evidence")
st.set_page_config(page_title="Monitoreo de afinidad", layout="wide")
st.title("Monitoreo de afinidad entre proteínas")
st.caption("Ocho lotes web de la simulación retrospectiva. Los resultados experimentales se incorporaron después de guardar cada ranking.")
try:
    batches = pd.read_csv(DOCS/"monitoreo.csv", index_col="lote")
    alerts = pd.read_csv(DOCS/"alertas.csv")
except OSError:
    st.error("Exporta los CSV de evidencia a docs/ para cargar el tablero.")
    st.stop()

a, b, c, d = st.columns(4)
a.metric("Predicciones", int(batches.predicciones.sum()))
b.metric("Aciertos", f"{batches.aciertos.sum()}/{batches.priorizados.sum()}")
c.metric("Aciertos esperados al azar", f"{batches.azar_esperado.sum():.1f}")
d.metric("Lotes con reentrenamiento", int(batches.reentrenado.sum()))
left, right = st.columns(2)
with left:
    st.subheader("RMSE por lote")
    st.line_chart(batches[["rmse"]].assign(umbral=1.8009))
    st.subheader("Latencia de inferencia por lote (ms)")
    st.line_chart(batches[["latency_p50_ms","latency_p95_ms"]])
with right:
    st.subheader("Aciertos con el mismo cupo")
    st.bar_chart(batches[["aciertos","azar_esperado"]])
    st.subheader("Deriva de la distancia mínima")
    st.line_chart(batches[["psi_distancia"]].assign(umbral=.25))
st.subheader("Alertas y reentrenamiento")
st.dataframe(alerts, hide_index=True, use_container_width=True)
st.dataframe(batches[["predicciones","errores","respaldo","tasa_priorizados","rmse",
                      "aciertos","priorizados","azar_esperado","reentrenado"]],
             use_container_width=True)
st.subheader("Distribución de las predicciones")
st.line_chart(batches[["pkd_p10","pkd_media","pkd_p90"]])
number=st.selectbox("Diagnóstico de predictores por lote", batches.index)
diag=pd.DataFrame.from_dict(json.loads(batches.loc[number,"diagnostico_features_json"]),orient="index")
st.caption("PSI frente a entrenamiento y KS numérico como respaldo. Fuera de rango usa el mínimo y máximo observados en entrenamiento. Los p-values son exploratorios.")
st.dataframe(diag.sort_values("psi",ascending=False),use_container_width=True)
