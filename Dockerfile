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
# Contra /salud y no contra /: desde que la app exige sesión, "/" responde una
# redirección al acceso y `curl -f` la tomaría por un fallo.
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8050/salud || exit 1

# ── Comando de arranque con Gunicorn ────────────────────────
# Un solo worker con cuatro hilos, no dos workers: el bloqueo por intentos
# fallidos y el «un código TOTP vale una vez» viven en memoria del proceso, así
# que con dos workers un atacante tendría dos cupos en lugar de uno. Para dos
# personas, cuatro hilos sobran de largo.
CMD ["gunicorn", \
     "--bind", "0.0.0.0:8050", \
     "--workers", "1", \
     "--threads", "4", \
     "--timeout", "120", \
     "--worker-class", "gthread", \
     "--log-level", "info", \
     "app:server"]
