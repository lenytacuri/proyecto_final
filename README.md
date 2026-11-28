# Proyecto final — Afinidad entre proteínas

Integración de los PSets 1 a 4 de Ciencia de Datos.

- [Registro de observaciones y correcciones](docs/cambios.md)
- [PSet 2](https://github.com/lenytacuri/protein-affinity-pipeline)
- [PSet 3](https://github.com/lenytacuri/protein-affinity-pset3)

## Reproducir desde este repositorio

### Revisar la evidencia

Desde un clon de este repositorio, abre los cinco CSV de `docs/` o levanta el
tablero con Docker. Esta ruta funciona con los resultados de la entrega.

```sh
docker build -t protein-affinity-dashboard ./dashboard
docker run --rm -p 127.0.0.1:8501:8501 -v "$PWD/docs:/evidence:ro" protein-affinity-dashboard
```

En `http://localhost:8501` deben aparecer los ocho lotes, las alertas y la
comparación de modelos. La sección de pruebas explica cómo reproducir el RMSE
histórico sin una cuenta de Snowflake.

### Repetir la demo desde un clon limpio

1. Instala Docker Compose, Python 3.10 o superior y OpenSSL. Ejecuta
   `python3 scripts/project.py setup --account ORGANIZACION-CUENTA`. Esto crea
   `.env`, una clave privada local y el SQL con la clave pública del servicio.
2. En tu cuenta de Snowflake aplica `sql/01_bootstrap.sql` y el archivo generado
   `sql/02_service_user.local.sql`. Después crea la tabla de predicciones con
   `sql/pset4_predicciones.sql`, usando el rol `PPA_PIPELINE`, la base
   `PROTEIN_AFFINITY` y el warehouse `PPA_WH`. Si tu administrador ejecuta
   este último SQL con otro rol, debe conceder al rol del pipeline permisos
   de lectura y escritura sobre la tabla.
3. Ejecuta `python3 scripts/project.py demo`. Compose levanta la interfaz,
   FastAPI, MLflow, Kestra, Postgres y el tablero. El script registra el SVR
   versionado como champion si el registro está vacío, y publica los tres
   flujos de la demo en Kestra.
4. Abre `http://localhost:8000/modelo` y comprueba que el alias `champion`
   resuelve a la versión inicial. En `http://localhost:8080`, sube cada
   `lote_NN.csv` de `docs/simulacion/csv_web/`. Cuando salga el ranking,
   sube su `etiquetas_NN.csv` de `docs/simulacion/etiquetas_web/`. En el
   lote 8 activa la simulación de deriva antes de procesarlo. Kestra queda en
   `http://localhost:8082` y MLflow en `http://localhost:5052`. Los IDs
   de ejecución y runs del nuevo entorno serán distintos a los de la entrega.
   En la comparación retrospectiva fija, la referencia obtuvo 34 de 46
   aciertos y el candidato reentrenado, 36 de 46.

El snapshot de `snapshot/` contiene la tabla de modelado y su partición histórica,
con los metadatos que necesita la simulación. Los flujos usan ese snapshot y el
MLflow local de Compose. Snowflake sigue siendo el almacén externo de la demo.

### Reconstruir Gold y la OBT

Con Snowflake configurado como arriba, ejecuta:

```sh
python3 scripts/project.py build
python3 scripts/project.py start
python3 scripts/project.py check
python3 scripts/project.py run --mode reference
```

El último comando publica y ejecuta el flujo de ingesta de referencia de Kestra.
Descarga el Excel de Zenodo y las estructuras que requiere el pipeline. Al
terminar, revisa la ejecución en Kestra y las tablas Gold y Analytics en
Snowflake. Con un Excel curado nuevo, usa `--mode curated --input` con la
ruta de ese archivo dentro del proyecto. Reconstruir la OBT y repetir una
corrida sobre el snapshot histórico son dos recorridos reproducibles del proyecto.

## Validar la lectura directa de Gold

Configura `.env` a partir de `.env.example`, con la cuenta, rol y warehouse
del proyecto y una clave fuera de Git. Ajusta `PPA_PROJECT_DIR` a esta carpeta.

```sh
docker compose build dbt
docker compose build geometry
docker compose build spark
docker compose run --rm spark python spark/build_obt.py --verify-only
```

La prueba requiere las tablas Gold y ANALYTICS.OBT_AFFINITY del mismo corte.
El conector carga cada tabla en Spark y las uniones se ejecutan allí.
El modo de verificación carga una tabla candidata en ANALYTICS, compara su
contenido con Gold y con la OBT existente, y guarda `verification.json` en
`reports/obt/<run>/`. La OBT publicada se conserva. El Parquet que queda en
la salida sirve para comprobar el resultado y cargarlo a Snowflake.

## Predictores para inferencia

`scripts/inference_features.py` calcula los predictores a partir de mmCIF.
`features_from_pdb` recibe el código PDB, los dos grupos de cadenas y una
ruta de caché RCSB. Requiere el entorno de geometría del proyecto.
La [prueba con 1A22](docs/inferencia_equivalencia.json) compara la salida con
una fila del snapshot de entrenamiento usando el mismo archivo estructural.

Para probar el menú interactivo en el contenedor de geometría, ejecuta
`python scripts/inference_features.py --pdb 9KVO`. El menú pide un par
de cadenas y cuál se usará como ligando. Ofrece combinaciones de cadenas
proteicas del primer modelo depositado. Comprueba la interacción y el
ensamblaje biológico en RCSB antes de interpretar el resultado.
Para participantes con varias cadenas, usa `--ligand A B --receptor C`.
La salida JSON contiene los predictores en el orden de la firma de MLflow.

En la prueba, `9KVB` ofreció A–C y `9KVO` ofreció seis pares. Ninguno
figuraba en la OBT del PSet 3. Seleccionar A–B en `9KVO`, con A como
ligando, produjo 173 predictores y el champion devolvió un pKd de 7,79385.
Este resultado comprueba el recorrido técnico. El par elegido para
probar el menú y su afinidad experimental quedan por verificar.

## API local de inferencia

Con la demo activa, la API usa el servicio local `http://mlflow:5000`.
La documentación interactiva está en `http://localhost:8000/docs`.

- `GET /salud` comprueba que carga el modelo y `GET /modelo` muestra su versión y run.
- `GET /pdb/9KVO/cadenas` devuelve los pares de cadenas detectados.
- `POST /predecir` recibe, por ejemplo, `{"pdb_id":"9KVO","ligand_chains":["A"],"receptor_chains":["B"]}`.
- La respuesta indica que la priorización se decide en el ranking del lote.

La prueba en Docker confirmó las cuatro rutas y tres rechazos HTTP 422.
Antes de arrancar, aplica `sql/pset4_predicciones.sql` en Snowflake con el
rol del pipeline. Cada respuesta exitosa de inferencia registra la solicitud,
los predictores, el resultado, la versión, el run, la latencia de inferencia
y el indicador de respaldo en `ANALYTICS.PREDICCIONES`. Si falla el registro,
la API devuelve HTTP 503.

Si falla la carga del champion, la API usa DummyMean, con pKd 7,3445915752
calculado sobre las 3 670 observaciones de entrenamiento. La respuesta
marca `fallback_used`, indica la causa y solicita revisión manual.
Para activar el interruptor, establece `PPA_FORCE_FALLBACK=true` en
`.env` y vuelve a ejecutar `docker compose --profile inference up -d api`.
Para volver al champion, cambia el valor a `false` y recrea el servicio.

## Interfaz web local

Con MLflow activo y la configuración de Snowflake lista, ejecuta
`docker compose --profile inference up -d --build frontend` y abre
`http://localhost:8080`. Compose levanta la interfaz y la API. El navegador usa las rutas `/api/` del mismo origen.
Para una demostración, ingresa `1A22`, elige A–B y selecciona A como ligando.

## Simulación piloto

`simulacion/lote.py` se puede ejecutar en la imagen de la API con el
repositorio montado y el snapshot local. Usa las fases `prepare`, `score` y `evaluate`. Pasa en cada llamada la ruta
al snapshot de modelado y la misma carpeta de salida nueva. El piloto usa
los primeros 20 casos del test histórico en el orden del snapshot. Conserva
sus cadenas originales y reutiliza sus predictores. Guarda el ranking del
champion antes de leer las etiquetas. [Evidencia](docs/simulacion_piloto/).

## Simulación retrospectiva de ocho lotes

Importa `kestra/produccion_lotes.yml` y ejecuta `prepare`, `score` y
`evaluate` en ese orden con el mismo identificador nuevo. El runner usa
la imagen local `protein-affinity-api:local`, la configuración `.env` y la
clave de Snowflake de esta carpeta, y el snapshot versionado en este repositorio.
El orden de los lotes es determinista por hash de la observación. Los lotes
son períodos simulados y no representan fechas reales de un laboratorio.

En el último lote se suman 10 Å a `MIN_DISTANCE_ANGSTROM` para simular
una alteración de un predictor. Se calcula PSI contra entrenamiento y se
marca alerta si el PSI de ese predictor supera 0,25. Snowflake guarda
rankings y evaluaciones en `ANALYTICS.SIMULACION_LOTES`.

### Carga y consulta de lotes en la web

En `http://localhost:8080`, abre **Priorizar un lote** y sube
[el CSV de demostración](docs/simulacion/lote_demo.csv). Las cadenas son
identificadores de autor y los grupos con varias cadenas se separan con punto y coma.
El ejemplo prueba roles y rutas de inferencia, no valida la interacción
biológica de todos sus pares.

`POST /lotes` acepta CSV UTF-8 en el cuerpo y devuelve HTTP 202 con el ID.
`GET /lotes/{id}` consulta el estado y ranking en
`ANALYTICS.LOTES_INFERENCIA`. La API procesa en segundo plano en esta demo
local. Si el contenedor se detiene durante el cálculo, vuelve a enviar el
CSV. El 20 % se calcula sobre predicciones válidas del mismo modelo. La
interfaz muestra aparte las filas con errores y las que usaron respaldo.
Kestra usa el puerto local 8082 para la simulación histórica.

### Monitoreo de lotes enviados desde la interfaz

Importa `kestra/monitoreo_web.yml` y configura el usuario, la contraseña
y la URL interna de Kestra para el servicio API. El puerto de la interfaz
es 8080 y el de Kestra es 8082. Cada envío intenta iniciar el flujo con el
ID del lote. Kestra espera el ranking que guarda la API y registra
latencias, errores y respaldo en `ANALYTICS.MONITOREO_WEB`. Con al menos
20 predicciones calcula PSI de la distancia mínima. El umbral de revisión
es 0,25. Esta fase registra las etiquetas como pendientes.

Los [ocho CSV de la demo](docs/simulacion/csv_web/) contienen las
interacciones históricas y sus cadenas. La interfaz vuelve a calcular
las características desde RCSB. La alteración de +10 Å corresponde a la
simulación histórica y se aplica allí sobre el predictor, después de
preparar el snapshot. Subir el octavo CSV a la web usa la geometría real.

### Llegada de etiquetas y deriva de demostración

Sube un archivo de `docs/simulacion/csv_web/` y conserva el ID que devuelve
la interfaz. Cuando termine, usa el mismo ID para adjuntar el archivo con
igual número en `docs/simulacion/etiquetas_web/`. La API verifica el número de
fila, el PDB y ambos grupos de cadenas antes de guardar los pKd experimentales.
Kestra evalúa el ranking ya guardado. Reporta el RMSE, los aciertos dentro del
cupo y los aciertos esperados al azar. Para SVR v1, la alerta de demostración
usa 1,8009 de RMSE (media de CV + dos desviaciones). Las demás versiones
requieren una referencia propia. Las filas con respaldo o error quedan fuera
del RMSE del modelo. La cobertura se informa con el conteo evaluado.

Antes de enviar un lote, puedes marcar **Simular deriva**. La API suma 10 Å
a la distancia mínima calculada y registra ese valor en los predictores. La
perturbación solo afecta ese lote y el PSI se calcula con 20 predicciones o
más. El ejemplo típico es activar la opción en el lote 8. Las etiquetas
experimentales se mantienen iguales.

### Reentrenamiento de demostración

Sube `lote_08.csv` con **Simular deriva** marcado y luego adjunta
`etiquetas_08.csv` al ID del ranking. La ruta automática de la demo requiere
97 etiquetas y una alerta por RMSE superior a 1,8009 de SVR v1. El PSI
por sí solo no dispara el reentrenamiento. Kestra reutiliza el pipeline
del champion y ajusta con las 4 213 filas limpias de la partición fijada.
El margen es una desviación estándar de la precisión top 20 % en cinco
folds por grupo. La regla recomienda la promoción si la ganancia de precisión
supera ese margen y el RMSE de comparación no empeora.

La evaluación se guarda bajo `reentrenamiento` en Snowflake y se muestra en
la interfaz. MLflow guarda el run, el modelo y un informe de comparación,
y asigna la versión nueva al alias `challenger`. El alias `champion` solo
se cambia tras una decisión humana en el registro de MLflow.

Prueba previa sin registrar modelo: sobre la reserva retrospectiva de 234
filas, el SVR actual obtuvo 34/46 aciertos y RMSE 1,4455. El SVR reentrenado
obtuvo 36/46 y RMSE 1,4441. El margen de los folds fue 3,35 puntos
porcentuales. Esta comparación procede del test histórico del PSet 3.

### Aprobación y rollback del modelo

En Kestra, ejecuta `protein.affinity.aprobacion_modelo` con el ID del lote
que produjo el candidato y la operación `promote`. La ejecución se pausa.
En **Resume**, marca la aprobación y escribe el motivo. Si dejas la casilla
desmarcada, se registra un rechazo. Kestra registra la decisión y sus
resultados quedan en `ANALYTICS.DECISIONES_MODELO`. Comprueba el alias en
`GET /modelo`.

Para volver al modelo anterior tras una promoción, ejecuta el mismo flujo
con el mismo ID y la operación `rollback`, y aprueba esa operación. El flujo
comprueba las versiones y sus run IDs antes de mover el alias.

## Tablero y exportaciones de la entrega

Con los CSV en `docs/`, inicia `docker compose --profile inference up -d --build dashboard`
y abre `http://localhost:8501`. El tablero de Streamlit lee los CSV de
los ocho lotes web y muestra volumen, errores, respaldo, latencias, RMSE,
priorización frente al azar, PSI, alertas y reentrenamiento.

`simulacion/exportar_evidencia.py` reúne los recibos de Snowflake, las etiquetas
y el registro de MLflow del experimento `protein-affinity`. Se ejecuta
con la imagen de la API, la configuración de Snowflake y el snapshot
de modelado en `/snapshot`. El diagnóstico de los 173 predictores numéricos
se calcula retrospectivamente en la exportación. Incluye faltantes, valores
fuera del rango observado en entrenamiento, PSI y Kolmogorov–Smirnov.
Kestra aplica las alertas operativas sobre la distancia mínima y el RMSE.
Los CSV conservan los errores del procesamiento por fila. La separación
entre respuestas HTTP 4xx y 5xx por lote queda pendiente.

## Pruebas y publicación de la API

GitHub Actions construye la imagen y ejecuta las pruebas en cada push y pull
request. Las pruebas cubren la respuesta HTTP, el rechazo de entradas inválidas,
el respaldo y la priorización por lotes. Para aislar el contrato HTTP se
simulan RCSB, la extracción estructural y la escritura en Snowflake.

Para repetir los experimentos con el snapshot versionado, monta el proyecto
en la imagen de la API. Por ejemplo, con la demo activa:

```sh
docker compose run --rm --no-deps -v "$PWD:/project" api python /project/experimentos/grid_xgboost.py
```

Las corridas se registran en el MLflow de Compose. El GridSearch de XGBoost
produce el resultado que usa la comparación de predictores redundantes.

La prueba de regresión carga el SVR v1 guardado en formato MLflow y reproduce
el RMSE histórico de 1,5846640384508475 sobre las 777 filas de prueba del PSet 3.
La muestra fija contiene los predictores y el pKd. La tolerancia absoluta de
0,000001 admite diferencias de redondeo entre entornos. La revisión de esta
prueba es independiente de los cambios del alias champion.

Desde la raíz del repositorio, se puede repetir el mismo chequeo local:

```sh
docker build -f api/Dockerfile -t protein-affinity-api:ci .
docker run --rm -e PYTHONDONTWRITEBYTECODE=1 \
  --mount "type=bind,source=$PWD/tests,target=/workspace/tests,readonly" \
  protein-affinity-api:ci sh -ec \
  'python -m pip install -r tests/requirements-ci.txt && python -m pytest -p no:cacheprovider -q tests/test_api.py'
```

Después de una ejecución exitosa de CI para un push a `main`, el flujo de
publicación sube la imagen de la API a GHCR con el SHA completo del commit.
Con el entorno de la API ya configurado para acceder a MLflow y Snowflake,
se puede descargar y arrancar esa versión con Compose:

```sh
export PPA_API_IMAGE=ghcr.io/propietario/repositorio/api:sha-del-commit
docker compose build mlflow
docker compose pull api
docker compose up -d --no-build api
```

Para descargas anónimas, el paquete de GHCR debe tener visibilidad pública.
