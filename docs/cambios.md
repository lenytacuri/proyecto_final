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
| 3 | Búsqueda RF estrecha y brechas train–CV mayores a 1 | Amplié Random Forest con 36 variantes y una referencia mediante `experimentos/grid_random_forest.py`. | [Comparación](tuning_random_forest/comparacion_tuning.csv). RMSE CV de 1,6325 a 1,6291 y brecha de 1,1463 a 1,0582. Mejora pequeña frente a la variación entre folds. XGBoost: 36 configuraciones con los mismos cinco folds. RMSE CV de 1,6270 a 1,6119 y brecha de 1,0875 a 1,0933. [Comparación y run IDs](tuning_xgboost/comparacion_tuning.csv). |
| 3 | Trazabilidad incompleta de finalistas | Vincular configuración, código, snapshot, split, artefacto, run y versión. | Manifiestos y `docs/corridas.csv` actualizado. |
| 3 | Selección de SVR frente a XGBoost insuficientemente justificada | Fijar una regla previa y aplicarla en CV en `05_seleccion.ipynb`, con aciertos al mismo cupo y latencia comparable. | Regla, comparación por fold y decisión registrada. El test ya observado queda como evidencia histórica. |
| 3 | Falta memo técnico en el repositorio | Añadir el PDF en `docs/historial/`. | PDF enlazado desde el README. |

## Punto de partida verificado

PSet 2 (`64ac73d`). El script de OBT lee los Parquet de las tablas Gold y usa modo local por defecto. La prioridad es cambiar la fuente y comprobar equivalencia antes de publicar una OBT nueva.

PSet 3 (`ce42786`). SVR es el champion histórico. Su ventaja de CV fue de 0,002 RMSE frente a desviaciones cercanas a 0,09. En el test histórico, XGBoost logró 137 aciertos frente a 131 y tardó 0,011 s frente a 1,006 s para el mismo lote de features. Estas cifras describen la ejecución registrada.

## Selección de predictores por correlación

Evalué XGBoost con los hiperparámetros ganadores de la búsqueda del PSet 4.
En cada fold calculé Spearman en entrenamiento y prioricé los predictores
con menos faltantes, con el orden original como desempate. Apliqué la misma
selección a validación. La referencia de 173 columnas reprodujo el RMSE
de 1,6119. Los umbrales 0,90 y 0,95 conservaron 140–141 y 150–151
columnas, con RMSE de 1,6174 y 1,6163, respectivamente. Las brechas
permanecieron cerca de 1,09. Se conserva el conjunto completo para el
modelo actual. [Resumen](xgb_redundancia/resumen.csv) y
[detalle por fold y corridas de MLflow](xgb_redundancia/folds.csv).

## Punto de partida para despliegue

Se mantienen los 173 predictores. Verifiqué la carga de SVR v1 mediante
el alias champion de MLflow. XGBoost v2 conserva el alias challenger.
[Contrato interno verificado](contrato_modelo.json).

La API recibirá un código PDB con cadenas cuando sea necesario desambiguar
participantes. Antes de exponer esa entrada se comprobará que el cálculo
desde la estructura reproduce la fila de entrenamiento. La priorización
del 20 % se calcula sobre el lote.

## Auditoría de predicciones y respaldo

Validé tres solicitudes HTTP para 1A22, con cadenas A y B, y leí cada
registro en Snowflake. Cada fila guardó los 173 predictores y el pKd de
la respuesta. Estos IDs corresponden a pruebas operativas.

| Escenario | ID de predicción | pKd | Modelo |
| --- | --- | ---: | --- |
| Champion disponible | 5c08682b-0428-4ad4-9c6d-ec26a098ed9e | 8,74555 | SVR v1 |
| Respaldo manual | f1375e2e-76f8-4533-9645-723a3f85ed65 | 7,34459 | DummyMean |
| MLflow no disponible | 92972fc2-7815-49e4-87b1-2e206f827079 | 7,34459 | DummyMean |

## Simulación retrospectiva del PSet 4

Ejecuté en Docker las tres fases para 777 casos del test histórico,
repartidos en ocho lotes. Guardé los rankings en Snowflake antes de
leer las etiquetas. El lote 8 recibió +10 Å en MIN_DISTANCE_ANGSTROM
y fue el único que disparó la regla PSI > 0,25 para esa variable.
[Resultados por lote](simulacion/summary.csv).
El flujo de Kestra queda preparado para importar y probar en el servidor.
