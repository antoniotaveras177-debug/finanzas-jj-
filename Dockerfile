# ═══════════════════════════════════════════════════════════
# Dockerfile — Finanzas JJ
# Python 3.11 slim | Gunicorn + Dash | Multi-stage build
# ═══════════════════════════════════════════════════════════

FROM python:3.11-slim AS base

# Metadatos
LABEL maintainer="Jose & Jeanny" \
      description="App de Finanzas en Pareja con Google Sheets" \
      version="1.0.0"

# Variables de entorno de Python
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Directorio de trabajo
WORKDIR /app

# ── Instalar dependencias del sistema ──────────────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# ── Instalar dependencias Python ───────────────────────────
COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install -r requirements.txt

# ── Copiar código fuente ────────────────────────────────────
COPY . .

# ── Crear directorio de credenciales (se monta en runtime) ─
RUN mkdir -p /app/credentials

# ── Usuario no-root por seguridad ───────────────────────────
RUN useradd -m -u 1001 appuser && chown -R appuser:appuser /app
USER appuser

# ── Puerto expuesto ─────────────────────────────────────────
EXPOSE 8050

# ── Health check ────────────────────────────────────────────
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8050/ || exit 1

# ── Comando de arranque con Gunicorn ────────────────────────
CMD ["gunicorn", \
     "--bind", "0.0.0.0:8050", \
     "--workers", "2", \
     "--threads", "2", \
     "--timeout", "120", \
     "--worker-class", "gthread", \
     "--log-level", "info", \
     "app:server"]
