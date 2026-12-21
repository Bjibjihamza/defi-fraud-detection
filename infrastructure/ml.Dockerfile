FROM python:3.12.16-slim-bookworm AS dependencies

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MPLBACKEND=Agg \
    MPLCONFIGDIR=/tmp/defi-matplotlib OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /workspace
COPY machine_learning/requirements.txt /tmp/ml-requirements.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r /tmp/ml-requirements.txt \
    && python -m pip check

FROM dependencies
COPY machine_learning/ machine_learning/
COPY ingestion/schemas.py ingestion/schemas.py
COPY processing/feature_engineering.py processing/feature_engineering.py
COPY tests/test_phase4.py tests/test_phase4.py
ENTRYPOINT ["python", "-m"]
