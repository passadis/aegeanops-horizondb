# AegeanOps API. Python 3.12 (wheels for every dependency), non-root, no secrets in the image: identity and settings come from
# the Container App's managed identity and environment.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY aegeanops_api ./aegeanops_api
RUN useradd --uid 10001 --no-create-home api
USER 10001
EXPOSE 8000
CMD ["uvicorn", "aegeanops_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--no-server-header"]
