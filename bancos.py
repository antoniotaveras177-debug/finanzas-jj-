"""
bancos.py - Cómo se ve cada tarjeta de crédito: los colores de su banco, su
logo y su red (Visa, Mastercard…).

Ningún banco publica el diseño de sus tarjetas: eso solo lo reciben Visa y
Mastercard para los monederos del móvil. Así que la cara de cada tarjeta se
pinta con los colores de su banco, y el logo se pide a logo.dev a partir de la
web del banco.

El logo se descarga UNA vez por banco y la app lo sirve desde su propia ruta
(/logo-banco/<clave>). Así la política de seguridad sigue sin dejar cargar
imágenes de otros dominios, y si logo.dev falla o no hay clave
(LOGO_DEV_TOKEN), la tarjeta enseña las iniciales del banco en su lugar.

Los colores son aproximados a los de cada marca: se cambian aquí, en BANCOS.
"""

import logging
import os
import threading
import time
from html import escape

import requests

logger = logging.getLogger(__name__)

# clave: nombre que se ve, web del banco (para el logo) y los dos tonos del
# degradado de la cara de la tarjeta. El texto va siempre en blanco, así que
# los dos tonos tienen que ser oscuros o saturados.
BANCOS = {
    "banreservas": {"nombre": "Banreservas", "dominio": "banreservas.com",
                    "colores": ("#0b3a75", "#1460b4")},
    "popular":     {"nombre": "Banco Popular", "dominio": "popularenlinea.com",
                    "colores": ("#002f6c", "#0057a8")},
    "bhd":         {"nombre": "BHD", "dominio": "bhd.com.do",
                    "colores": ("#00653a", "#00954f")},
    "qik":         {"nombre": "Qik", "dominio": "qik.do",
                    "colores": ("#4a1d96", "#8b3fd9")},
    "scotiabank":  {"nombre": "Scotiabank", "dominio": "scotiabank.com.do",
                    "colores": ("#a50d14", "#e1121b")},
    "apap":        {"nombre": "APAP", "dominio": "apap.com.do",
                    "colores": ("#00305f", "#e0661a")},
    "santacruz":   {"nombre": "Banco Santa Cruz", "dominio": "bsc.com.do",
                    "colores": ("#003b71", "#0075bf")},
    "promerica":   {"nombre": "Promerica", "dominio": "promerica.com.do",
                    "colores": ("#2f6b16", "#5a9e1e")},
    "caribe":      {"nombre": "Banco Caribe", "dominio": "bancocaribe.com.do",
                    "colores": ("#00457c", "#0071bc")},
    "vimenca":     {"nombre": "Banco Vimenca", "dominio": "vimenca.com",
                    "colores": ("#8c1018", "#c8102e")},
    "lafise":      {"nombre": "Banco Lafise", "dominio": "lafise.com",
                    "colores": ("#005b36", "#00874f")},
    "citi":        {"nombre": "Citibank", "dominio": "citi.com",
                    "colores": ("#002d72", "#0066b2")},
}

REDES = ["Visa", "Mastercard", "American Express"]

# Cuánto se espera antes de volver a pedir un logo que no se pudo bajar.
REINTENTO_SEGUNDOS = 3600

_logos = {}                 # clave -> (bytes, tipo) o (None, momento del fallo)
_cerrojo = threading.Lock()


def banco_de(clave) -> dict:
    """El banco `clave`, o None si no hay ninguno elegido (o ya no existe)."""
    return BANCOS.get(str(clave or "").strip().lower())


def opciones_bancos() -> list:
    return [{"label": b["nombre"], "value": k}
            for k, b in sorted(BANCOS.items(), key=lambda x: x[1]["nombre"])]


def fondo(clave):
    """El degradado de la cara de la tarjeta, o None para usar el del tema."""
    banco = banco_de(clave)
    if not banco:
        return None
    c1, c2 = banco["colores"]
    return f"linear-gradient(135deg, {c1} 0%, {c2} 100%)"


def iniciales_svg(nombre: str) -> bytes:
    """Un logo de repuesto: las iniciales del banco en un círculo blanco."""
    palabras = [p for p in str(nombre or "?").split() if p.lower() != "banco"] or ["?"]
    letras = "".join(p[0] for p in palabras[:2]).upper()
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        '<circle cx="32" cy="32" r="32" fill="#ffffff"/>'
        '<text x="32" y="41" font-family="sans-serif" font-size="24" '
        f'font-weight="700" text-anchor="middle" fill="#1f1f24">{escape(letras)}</text>'
        "</svg>"
    ).encode()


def _descargar(dominio: str, token: str):
    """(bytes, tipo) del logo en logo.dev, o None si no se pudo."""
    try:
        r = requests.get(f"https://img.logo.dev/{dominio}",
                         params={"token": token, "size": 128, "format": "png"},
                         timeout=6)
        tipo = r.headers.get("Content-Type", "").split(";")[0].strip()
        if r.status_code == 200 and tipo.startswith("image/") and r.content:
            return r.content, tipo
        logger.warning(f"logo.dev no dio el logo de {dominio}: HTTP {r.status_code}")
    except requests.RequestException as e:
        logger.warning(f"No se pudo descargar el logo de {dominio}: {e}")
    return None


def logo(clave):
    """(bytes, tipo) del logo del banco `clave`, o None si el banco no existe.

    La primera vez lo descarga; después sale de memoria. Si no hay clave de
    logo.dev o la descarga falla, devuelve las iniciales (y reintenta pasado
    REINTENTO_SEGUNDOS, por si era un fallo pasajero).
    """
    banco = banco_de(clave)
    if not banco:
        return None
    clave = str(clave).strip().lower()
    repuesto = (iniciales_svg(banco["nombre"]), "image/svg+xml")

    token = os.getenv("LOGO_DEV_TOKEN", "").strip()
    if not token:
        return repuesto

    with _cerrojo:
        guardado = _logos.get(clave)
        if guardado and guardado[0] is not None:
            return guardado
        if guardado and time.time() - guardado[1] < REINTENTO_SEGUNDOS:
            return repuesto
        descargado = _descargar(banco["dominio"], token)
        _logos[clave] = descargado or (None, time.time())
        return descargado or repuesto
