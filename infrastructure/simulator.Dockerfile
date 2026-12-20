FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace

COPY requirements.txt /tmp/simulator-requirements.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check -r /tmp/simulator-requirements.txt \
    && python -m pip check

ENTRYPOINT ["python", "-m"]
