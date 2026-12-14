# esnaf-asistani uygulama imajı (api + worker + cli). GPU gerektirmez; model vLLM konteynerinde.
FROM python:3.12-slim-bookworm

ARG EXTRAS=""
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.8 /uv /usr/local/bin/uv
WORKDIR /app

# Önce bağımlılıklar (katman önbelleği), sonra kaynak.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project $([ -n "$EXTRAS" ] && echo "--extra $EXTRAS")
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable $([ -n "$EXTRAS" ] && echo "--extra $EXTRAS")
COPY alembic.ini ./
COPY migrations ./migrations

RUN useradd --system --uid 10001 --home /app esnaf
USER esnaf
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz')" || exit 1
CMD ["uvicorn", "esnaf.entrypoints.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
