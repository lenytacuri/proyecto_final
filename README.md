# Proyecto final — Afinidad entre proteínas

Integración de los PSets 1 a 4 de Ciencia de Datos.

- [Registro de observaciones y correcciones](docs/cambios.md)
- [PSet 2](https://github.com/lenytacuri/protein-affinity-pipeline)
- [PSet 3](https://github.com/lenytacuri/protein-affinity-pset3)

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
