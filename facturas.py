"""
facturas.py - Lectura automática de facturas y recibos.

Toma la foto (o el PDF) de un ticket de súper o de un recibo de servicios y
devuelve los campos listos para el formulario de transacciones.

Usa dos motores, en este orden:
  1. Claude (Anthropic)  — ANTHROPIC_API_KEY
  2. Gemini (Google)     — GEMINI_API_KEY  (respaldo; tiene capa gratuita)

Si el primero no está configurado o falla, se intenta con el segundo. Si
ninguno está disponible, se devuelve un error explicativo en vez de reventar:
la app debe seguir funcionando y permitir la digitación manual.
"""

import os
import re
import json
import base64
import logging
from datetime import datetime

import requests

logger = logging.getLogger(__name__)

# ─── Configuración ───────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

MODELO_ANTHROPIC = os.environ.get("MODELO_ANTHROPIC", "claude-opus-5")
# Google retira identificadores de modelo cada cierto tiempo y responde 404
# indicando el sustituto. Si eso pasa, basta con definir MODELO_GEMINI en el
# entorno con el que indique el mensaje de error, sin tocar el código.
MODELO_GEMINI = os.environ.get("MODELO_GEMINI", "gemini-3.6-flash")

# Tipos aceptados y tamaño máximo del archivo subido.
TIPOS_ACEPTADOS = {
    "image/jpeg", "image/jpg", "image/png", "image/webp", "image/gif",
    "application/pdf",
}
MAX_BYTES = int(os.environ.get("MAX_BYTES_FACTURA", str(5 * 1024 * 1024)))

TIEMPO_LIMITE = 60  # segundos por llamada

INSTRUCCIONES = """Eres un asistente que digitaliza facturas y recibos de República Dominicana.

Extrae ÚNICAMENTE los datos que aparezcan realmente en la imagen. Si un dato no
se ve o no estás seguro, déjalo en null: es preferible dejarlo vacío a inventarlo.

Reglas:
- "total" es el importe FINAL pagado (incluye impuestos como el ITBIS y
  descuentos). No es el subtotal.
- Los montos dominicanos usan la coma como separador de miles y el punto como
  decimal: "1,234.56" son mil doscientos treinta y cuatro con 56.
- "fecha" en formato YYYY-MM-DD. Si el ticket solo trae día y mes, usa el año en
  curso. Si no hay fecha legible, devuelve null.
- "comercio" es el nombre del establecimiento (ej. "Supermercado Nacional",
  "EDESUR", "Claro").
- "categoria" debe ser EXACTAMENTE una de las permitidas.
- "subcategoria" es una pista corta del tipo de gasto (ej. "Supermercado",
  "Electricidad", "Internet", "Combustible").
- "confianza" es "alta" si la imagen es nítida y el total es inequívoco, "media"
  si tuviste que interpretar algo, y "baja" si la imagen es difícil de leer."""


def _esquema(categorias):
    """Esquema JSON de la respuesta. `categorias` restringe el campo categoría."""
    return {
        "type": "object",
        "properties": {
            "comercio":     {"type": ["string", "null"]},
            "fecha":        {"type": ["string", "null"]},
            "total":        {"type": ["number", "null"]},
            "moneda":       {"type": ["string", "null"]},
            "categoria":    {"type": ["string", "null"], "enum": list(categorias) + [None]},
            "subcategoria": {"type": ["string", "null"]},
            "confianza":    {"type": "string", "enum": ["alta", "media", "baja"]},
        },
        "required": ["comercio", "fecha", "total", "moneda",
                     "categoria", "subcategoria", "confianza"],
        "additionalProperties": False,
    }


def _prompt(categorias):
    return (
        f"{INSTRUCCIONES}\n\n"
        f"Categorías permitidas: {', '.join(categorias)}.\n\n"
        "Responde solo con el JSON de la factura."
    )


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         MOTOR 1 — CLAUDE (ANTHROPIC)                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _extraer_con_claude(datos: bytes, media_type: str, categorias) -> dict:
    import anthropic

    cliente = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY, timeout=TIEMPO_LIMITE)
    b64 = base64.standard_b64encode(datos).decode("utf-8")

    if media_type == "application/pdf":
        adjunto = {"type": "document",
                   "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
    else:
        tipo = "image/jpeg" if media_type == "image/jpg" else media_type
        adjunto = {"type": "image",
                   "source": {"type": "base64", "media_type": tipo, "data": b64}}

    respuesta = cliente.messages.create(
        model=MODELO_ANTHROPIC,
        max_tokens=8000,
        messages=[{"role": "user",
                   "content": [adjunto, {"type": "text", "text": _prompt(categorias)}]}],
        # effort bajo: extraer cuatro campos de un ticket es una tarea sencilla.
        # format garantiza que el primer bloque de texto sea JSON válido.
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": _esquema(categorias)},
        },
    )

    if respuesta.stop_reason == "refusal":
        raise RuntimeError("el modelo rechazó la solicitud")

    texto = next((b.text for b in respuesta.content if b.type == "text"), "")
    return json.loads(texto)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     MOTOR 2 — GEMINI (RESPALDO GRATUITO)                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _extraer_con_gemini(datos: bytes, media_type: str, categorias) -> dict:
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{MODELO_GEMINI}:generateContent")
    tipo = "image/jpeg" if media_type == "image/jpg" else media_type

    cuerpo = {
        "contents": [{
            "parts": [
                {"inline_data": {"mime_type": tipo,
                                 "data": base64.standard_b64encode(datos).decode("utf-8")}},
                {"text": _prompt(categorias)},
            ]
        }],
        # responseMimeType obliga a JSON; el esquema va también en el prompt,
        # y _normalizar() valida el resultado pase lo que pase.
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0},
    }

    r = requests.post(url, json=cuerpo, timeout=TIEMPO_LIMITE,
                      headers={"x-goog-api-key": GEMINI_API_KEY})

    if r.status_code >= 400:
        # Google devuelve el motivo en el cuerpo; sin él, "HTTPError" a secas
        # no permite distinguir una clave inválida de un modelo inexistente.
        detalle = ""
        try:
            detalle = r.json().get("error", {}).get("message", "")
        except Exception:
            detalle = (r.text or "")[:300]
        raise RuntimeError(
            f"la API respondió {r.status_code}"
            + (f": {detalle[:300]}" if detalle else "")
        )

    datos_resp = r.json()

    try:
        texto = datos_resp["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"Respuesta inesperada de Gemini: {datos_resp}") from e

    return json.loads(_limpiar_json(texto))


def _limpiar_json(texto: str) -> str:
    """Quita vallas ```json ... ``` si el modelo las añade."""
    t = texto.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       NORMALIZACIÓN Y PUNTO DE ENTRADA                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _normalizar(crudo: dict, categorias) -> dict:
    """
    Deja los campos en el formato que espera el formulario y descarta lo que no
    sea utilizable. Se aplica a los dos motores: ninguno es infalible.
    """
    from database import _parse_monto        # mismo parseo que el resto de la app

    def texto(v, limite=120):
        if v is None:
            return None
        v = str(v).strip()
        return v[:limite] or None

    total = crudo.get("total")
    total = _parse_monto(total) if total is not None else 0.0
    if total <= 0:
        total = None                          # un total de 0 no sirve de nada

    fecha = texto(crudo.get("fecha"), 10)
    if fecha:
        try:
            datetime.strptime(fecha, "%Y-%m-%d")
        except ValueError:
            fecha = None                      # formato ilegible: mejor vacío

    categoria = texto(crudo.get("categoria"))
    if categoria and categoria not in categorias:
        # El modelo devolvió algo fuera de la lista: buscamos coincidencia laxa.
        laxa = {c.lower(): c for c in categorias}
        categoria = laxa.get(categoria.lower())

    confianza = str(crudo.get("confianza", "media")).lower()
    if confianza not in ("alta", "media", "baja"):
        confianza = "media"

    return {
        "comercio":     texto(crudo.get("comercio")),
        "fecha":        fecha,
        "total":        total,
        "moneda":       texto(crudo.get("moneda"), 10),
        "categoria":    categoria,
        "subcategoria": texto(crudo.get("subcategoria"), 60),
        "confianza":    confianza,
    }


def motores_disponibles() -> list:
    """Nombres de los motores configurados, en orden de preferencia."""
    disponibles = []
    if ANTHROPIC_API_KEY:
        disponibles.append("Claude")
    if GEMINI_API_KEY:
        disponibles.append("Gemini")
    return disponibles


def extraer_factura(datos: bytes, media_type: str, categorias) -> dict:
    """
    Lee una factura y devuelve:
        {"ok": True,  "motor": "Claude", "datos": {...}, "avisos": [...]}
        {"ok": False, "error": "mensaje para el usuario"}

    Nunca lanza excepción: la app debe seguir permitiendo la carga manual.
    """
    categorias = list(categorias)

    if media_type not in TIPOS_ACEPTADOS:
        return {"ok": False,
                "error": f"Formato no admitido ({media_type}). Sube una foto "
                         f"JPG/PNG/WEBP o un PDF."}
    if not datos:
        return {"ok": False, "error": "El archivo llegó vacío."}
    if len(datos) > MAX_BYTES:
        return {"ok": False,
                "error": f"El archivo pesa {len(datos) / 1048576:.1f} MB y el "
                         f"máximo son {MAX_BYTES / 1048576:.0f} MB."}

    motores = []
    if ANTHROPIC_API_KEY:
        motores.append(("Claude", _extraer_con_claude))
    if GEMINI_API_KEY:
        motores.append(("Gemini", _extraer_con_gemini))

    if not motores:
        return {"ok": False,
                "error": "No hay ningún motor de lectura configurado. Define "
                         "ANTHROPIC_API_KEY o GEMINI_API_KEY en el entorno."}

    avisos = []
    for nombre, funcion in motores:
        try:
            crudo = funcion(datos, media_type, categorias)
            logger.info(f"Factura leída con {nombre}.")
            return {"ok": True, "motor": nombre,
                    "datos": _normalizar(crudo, categorias), "avisos": avisos}
        except Exception as e:
            logger.exception(f"{nombre} no pudo leer la factura")
            motivo = str(e).strip() or type(e).__name__
            avisos.append(f"{nombre}: {motivo[:300]}")

    return {"ok": False,
            "error": "Ningún motor pudo leer la factura. " + " · ".join(avisos)}
