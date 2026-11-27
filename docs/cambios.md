# Correcciones de los PSets anteriores

Observaciones del profesor. Salvo donde se indica una validación completada, las correcciones están pendientes. Las rutas son destinos previstos. Cada corrección se cierra con un enlace al cambio y otro a su evidencia.

| PSet | Observación | Corrección y destino | Evidencia esperada |
| --- | --- | --- | --- |
| 2 | Falta frecuencia automática y bloque de errores | Programar en `kestra/ingesta.yml` la revisión de lotes curados y manejar fallos explícitamente. | Ejecución programada, registro cuando no hay lote y prueba de fallo. |
| 2 | Spark lee una exportación Parquet | Leer Gold directamente de Snowflake en `spark/build_obt.py` y reutilizar `spark/obt_transform.py`. | Validado: 12 062 claves únicas, 280 columnas y mismo contenido. [Evidencia](validacion_obt_gold.json). |
| 2 | Spark trabaja en modo local | Decisión del proyecto: mantener Spark local. Se omite la ejecución con varios workers por el tamaño de la OBT. | La ejecución distribuida solicitada por el profesor queda sin demostrar. |
| 3 | Ablación solo con Ridge | Repetir las cuatro variantes con XGBoost en `02_features.ipynb`. | Validado con XGBoost en los cinco folds originales, usando entrenamiento. RMSE CV: 1,7067 sin derivadas o con log1p y 1,7264 con balance de tamaños, solo o combinado. [Resultados por fold y run IDs](ablacion_xgboost.json). |
| 3 | Similitud desconocida de 293 casos de entrenamiento | Auditar similitud frente a test con un descriptor alternativo en `01_eda.ipynb`. | Cobertura, coincidencias y sensibilidad de CV al excluir casos sin verificar. |
| 3 | Falta modelo fundacional | Evaluar un modelo fundacional tabular en `03_baseline_candidatos.ipynb`. | Modelo, versión, particiones y métricas comparables. |
| 3 | Falta prueba con prompting | Probar un prompt fijo con una muestra de validación y sin revelar etiquetas ni identificadores. | Prompt, respuestas, cobertura y error. |
| 3 | Falta la regla de negocio entre las líneas base | Añadir selección aleatoria reproducible al mismo cupo en `03_baseline_candidatos.ipynb`. | Aciertos al mismo cupo por fold. |
| 3 | Advertencias de convergencia de MLP | Evaluar mayor presupuesto de iteraciones manteniendo la corrida original. | Advertencias, iteraciones, tiempo y RMSE antes y después. |
| 3 | Búsqueda RF estrecha y brechas train–CV mayores a 1 | Ampliar búsqueda de RF y evaluar regularización en `04_tuning.ipynb`. | Parrilla, métricas de train y CV y brechas por fold. |
| 3 | Trazabilidad incompleta de finalistas | Vincular configuración, código, snapshot, split, artefacto, run y versión. | Manifiestos y `docs/corridas.csv` actualizado. |
| 3 | Selección de SVR frente a XGBoost insuficientemente justificada | Fijar una regla previa y aplicarla en CV en `05_seleccion.ipynb`, con aciertos al mismo cupo y latencia comparable. | Regla, comparación por fold y decisión registrada. El test ya observado queda como evidencia histórica. |
| 3 | Falta memo técnico en el repositorio | Añadir el PDF en `docs/historial/`. | PDF enlazado desde el README. |

## Punto de partida verificado

PSet 2 (`64ac73d`). El script de OBT lee los Parquet de las tablas Gold y usa modo local por defecto. La prioridad es cambiar la fuente y comprobar equivalencia antes de publicar una OBT nueva.

PSet 3 (`ce42786`). SVR es el champion histórico. Su ventaja de CV fue de 0,002 RMSE frente a desviaciones cercanas a 0,09. En el test histórico, XGBoost logró 137 aciertos frente a 131 y tardó 0,011 s frente a 1,006 s para el mismo lote de features. Estas cifras describen la ejecución registrada.
