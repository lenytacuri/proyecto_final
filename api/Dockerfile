FROM python:3.11.14-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /workspace
COPY api/requirements.txt /tmp/api-requirements.txt
RUN pip install --no-cache-dir -r /tmp/api-requirements.txt && pip check
COPY api api
COPY scripts scripts
COPY dbt/macros/amino_acid_properties.sql dbt/macros/
COPY docs/contrato_modelo.json docs/
ENV PYTHONPATH=/workspace/scripts RCSB_CACHE_DIR=/cache
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
