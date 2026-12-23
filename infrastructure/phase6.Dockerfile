FROM python:3.12.16-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace

FROM base AS api
COPY simulator/requirements.txt /tmp/web3.txt
COPY ingestion/requirements.txt /tmp/stream.txt
COPY backend/requirements.txt /tmp/api.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check \
      -r /tmp/web3.txt -r /tmp/stream.txt -r /tmp/api.txt && python -m pip check
COPY simulator/ simulator/
COPY ingestion/ ingestion/
COPY database/ database/
COPY audit/ audit/
COPY processing/feature_engineering.py processing/feature_engineering.py
COPY backend/ backend/

FROM base AS dashboard
COPY dashboard/requirements.txt /tmp/dashboard.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check \
      -r /tmp/dashboard.txt && python -m pip check
COPY dashboard/ dashboard/
COPY dashboard/config.toml .streamlit/config.toml
