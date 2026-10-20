"""
notificaciones.py - Alerta diaria por correo para validar los gastos del día anterior.

Cada mañana se envía a Jose y a Jeanny un resumen de lo registrado ayer y se
les pide confirmar que está completo. Cada uno valida por su cuenta.

El correo trae dos botones:
  • "Sí, está completo"  → enlace firmado que registra la validación en un clic
  • "Faltan gastos"      → lleva a la app para añadir lo que falte

Los enlaces van firmados con HMAC para que nadie pueda validar en nombre de
otro conociendo solo la URL.
"""

import os
import ssl
import hmac
import smtplib
import hashlib
import logging

import requests
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formataddr

import marca

logger = logging.getLogger(__name__)

# ─── Configuración (todo por entorno) ────────────────────────────────────────
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
SMTP_USER = os.environ.get("SMTP_USER", "").strip()
# Google muestra las contraseñas de aplicación en grupos de cuatro
# ("abcd efgh ijkl mnop"); pegadas tal cual, el login falla. Se quitan los
# espacios: ninguna clave SMTP legítima los lleva dentro.
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "").strip().replace(" ", "")
REMITENTE_NOMBRE = os.environ.get("REMITENTE_NOMBRE", marca.NOMBRE_APP)

# Muchos alojamientos (Render entre ellos) bloquean los puertos SMTP salientes
# y la conexión falla con "Network is unreachable". Con BREVO_API_KEY el envío
# pasa por HTTPS (puerto 443), que nunca se bloquea.
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
# Remitente para la API HTTP. Debe ser un correo verificado en Brevo.
REMITENTE_CORREO = os.environ.get("REMITENTE_CORREO", "").strip() or SMTP_USER

# "Jose:jose@x.com,Jeanny:jeanny@y.com"
CORREOS_RAW = os.environ.get("CORREOS_RESPONSABLES", "")

APP_URL = os.environ.get("APP_URL", "").rstrip("/")
TOKEN_TAREAS = os.environ.get("TOKEN_TAREAS", "").strip()
SECRETO_VALIDACION = os.environ.get(
    "SECRETO_VALIDACION", SMTP_PASSWORD or "finanzas-jj-sin-secreto"
)

COLORES = {"verde": "#2ecc71", "rojo": "#e74c3c", "azul": "#2c3e50",
           "gris": "#7f8c8d", "amarillo": "#f39c12"}


def correos_responsables() -> dict:
    """{'Jose': 'jose@x.com', ...} a partir de CORREOS_RESPONSABLES."""
    salida = {}
    for parte in CORREOS_RAW.split(","):
        if ":" in parte:
            nombre, _, correo = parte.partition(":")
            nombre, correo = nombre.strip(), correo.strip()
            if nombre and correo:
                salida[nombre] = correo
    return salida


def via_http() -> bool:
    """True si el envío va por la API HTTPS de Brevo en vez de por SMTP."""
    return bool(BREVO_API_KEY)


def configurado() -> tuple:
    """(True, '') si se puede enviar correo; (False, motivo) si falta algo."""
    faltan = []
    if via_http():
        if not REMITENTE_CORREO:
            faltan.append("REMITENTE_CORREO (o SMTP_USER)")
    else:
        if not SMTP_USER:
            faltan.append("SMTP_USER")
        if not SMTP_PASSWORD:
            faltan.append("SMTP_PASSWORD")
    if not correos_responsables():
        faltan.append("CORREOS_RESPONSABLES")
    if faltan:
        return False, "Falta configurar: " + ", ".join(faltan)
    return True, ""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                        ENLACES DE VALIDACIÓN FIRMADOS                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def firmar(fecha: str, responsable: str) -> str:
    """Firma HMAC del par (fecha, responsable)."""
    mensaje = f"{fecha}|{responsable}".encode("utf-8")
    return hmac.new(SECRETO_VALIDACION.encode("utf-8"),
                    mensaje, hashlib.sha256).hexdigest()[:32]


def firma_valida(fecha: str, responsable: str, firma: str) -> bool:
    """compare_digest evita filtrar información por el tiempo de comparación."""
    return hmac.compare_digest(firmar(fecha, responsable), str(firma or ""))


def enlace_validacion(fecha: str, responsable: str) -> str:
    return (f"{APP_URL}/validar?f={fecha}&r={responsable}"
            f"&t={firmar(fecha, responsable)}")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          RESUMEN DEL DÍA ANTERIOR                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def resumen_del_dia(db, fecha: str) -> dict:
    """
    Reúne lo registrado en `fecha`: movimientos, totales y quién ya validó.
    """
    df = db.get_transacciones(limit=None)
    if not df.empty and "Fecha" in df.columns:
        df = df[df["Fecha"].astype(str) == str(fecha)]

    movimientos, egresos, ingresos = [], 0.0, 0.0
    por_categoria = {}
    if not df.empty:
        for _, t in df.iterrows():
            monto = float(t.get("Monto", 0) or 0)
            tipo = str(t.get("Tipo", ""))
            movimientos.append({
                "responsable":  str(t.get("Responsable", "")),
                "tipo":         tipo,
                "categoria":    str(t.get("Categoria", "")),
                "subcategoria": str(t.get("Subcategoria", "")),
                "cuenta":       str(t.get("Cuenta_Origen", "")),
                "detalle":      str(t.get("Detalle", "")),
                "monto":        monto,
            })
            if tipo == "Egreso":
                egresos += monto
                cat = str(t.get("Categoria", "Sin categoría"))
                por_categoria[cat] = por_categoria.get(cat, 0.0) + monto
            elif tipo == "Ingreso":
                ingresos += monto

    validadas = {}
    try:
        dfv = db.get_validaciones(fecha)
        for _, v in dfv.iterrows():
            validadas[str(v.get("Responsable", ""))] = str(v.get("Estado", ""))
    except Exception:
        logger.exception("No se pudieron leer las validaciones")

    return {
        "fecha": fecha,
        "movimientos": movimientos,
        "egresos": egresos,
        "ingresos": ingresos,
        "por_categoria": dict(sorted(por_categoria.items(),
                                     key=lambda x: x[1], reverse=True)),
        "validadas": validadas,
    }


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            REDACCIÓN DEL CORREO                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _fecha_larga(iso: str) -> str:
    try:
        d = date.fromisoformat(iso)
        return f"{d.day} de {MESES[d.month - 1]} de {d.year}"
    except ValueError:
        return iso


def _dinero(v) -> str:
    return marca.moneda(v)


def cuerpo_texto(resumen: dict, responsable: str) -> str:
    """Versión en texto plano, para clientes que no muestran HTML."""
    lineas = [f"Hola {responsable},", "",
              f"Resumen de tus finanzas del {_fecha_larga(resumen['fecha'])}:", ""]
    if not resumen["movimientos"]:
        lineas += ["  ⚠ No se registró ningún movimiento ese día.", ""]
    else:
        for m in resumen["movimientos"]:
            lineas.append(f"  • [{m['responsable']}] {m['tipo']} · {m['categoria']}"
                          f" — {_dinero(m['monto'])}"
                          + (f" ({m['detalle']})" if m["detalle"] else ""))
        lineas += ["", f"  Egresos: {_dinero(resumen['egresos'])}"
                       f"   Ingresos: {_dinero(resumen['ingresos'])}", ""]

    lineas += ["¿Están todos los gastos de ese día?", "",
               f"  Sí, está completo:  {enlace_validacion(resumen['fecha'], responsable)}",
               f"  Faltan gastos:      {APP_URL or '(configura APP_URL)'}", ""]

    otros = [f"{r} ({e})" for r, e in resumen["validadas"].items() if r != responsable]
    if otros:
        lineas += ["Ya validaron: " + ", ".join(otros), ""]
    return "\n".join(lineas)


def cuerpo_html(resumen: dict, responsable: str) -> str:
    """Correo en HTML con tabla de movimientos y los dos botones."""
    c = COLORES
    if resumen["movimientos"]:
        filas = "".join(
            f'<tr>'
            f'<td style="padding:8px;border-bottom:1px solid #eee;">{m["responsable"]}</td>'
            f'<td style="padding:8px;border-bottom:1px solid #eee;">{m["categoria"]}'
            + (f'<br><span style="color:{c["gris"]};font-size:12px;">{m["subcategoria"]}</span>'
               if m["subcategoria"] else "")
            + f'</td>'
            f'<td style="padding:8px;border-bottom:1px solid #eee;color:{c["gris"]};">'
            f'{m["detalle"] or "—"}</td>'
            f'<td style="padding:8px;border-bottom:1px solid #eee;text-align:right;'
            f'font-weight:700;color:{c["rojo"] if m["tipo"] == "Egreso" else c["verde"]};">'
            f'{_dinero(m["monto"])}</td>'
            f'</tr>'
            for m in resumen["movimientos"])
        tabla = (
            f'<table style="width:100%;border-collapse:collapse;font-size:14px;">'
            f'<thead><tr style="background:{c["azul"]};color:#fff;">'
            f'<th style="padding:8px;text-align:left;">Quién</th>'
            f'<th style="padding:8px;text-align:left;">Categoría</th>'
            f'<th style="padding:8px;text-align:left;">Detalle</th>'
            f'<th style="padding:8px;text-align:right;">Monto</th>'
            f'</tr></thead><tbody>{filas}</tbody></table>'
            f'<p style="font-size:15px;"><strong>Egresos:</strong> '
            f'<span style="color:{c["rojo"]};">{_dinero(resumen["egresos"])}</span>'
            f' &nbsp;&nbsp; <strong>Ingresos:</strong> '
            f'<span style="color:{c["verde"]};">{_dinero(resumen["ingresos"])}</span></p>')
        if resumen["por_categoria"]:
            desglose = " · ".join(f"{k}: {_dinero(v)}"
                                  for k, v in resumen["por_categoria"].items())
            tabla += (f'<p style="font-size:13px;color:{c["gris"]};">'
                      f'Por categoría — {desglose}</p>')
    else:
        tabla = (f'<div style="padding:16px;background:#fff3cd;border-radius:8px;'
                 f'border-left:4px solid {c["amarillo"]};">'
                 f'<strong>No se registró ningún movimiento ese día.</strong><br>'
                 f'Si gastaron algo, hay que añadirlo.</div>')

    otros = [f"{r}" for r, e in resumen["validadas"].items()
             if r != responsable and e == "completo"]
    aviso_otros = (f'<p style="font-size:13px;color:{c["gris"]};">'
                   f'Ya validó: {", ".join(otros)}.</p>') if otros else ""

    boton = ("display:inline-block;padding:12px 22px;border-radius:8px;"
             "text-decoration:none;font-weight:700;font-size:15px;margin:4px 6px 4px 0;")

    return f"""<!doctype html>
<html lang="es"><body style="margin:0;padding:0;background:#f4f6f8;">
<div style="max-width:640px;margin:0 auto;padding:24px;font-family:'Nunito',
     'Segoe UI',system-ui,sans-serif;color:{c['azul']};">
  <h2 style="margin:0 0 4px;">💰 {marca.NOMBRE_APP}</h2>
  <p style="margin:0 0 20px;color:{c['gris']};font-size:14px;">
    Hola {responsable}, esto es lo que quedó registrado el
    <strong>{_fecha_larga(resumen['fecha'])}</strong>.</p>

  {tabla}

  <div style="margin:24px 0 8px;padding:18px;background:#fff;border-radius:12px;">
    <p style="margin:0 0 14px;font-size:16px;font-weight:700;">
      ¿Están todos los gastos de ese día?</p>
    <a href="{enlace_validacion(resumen['fecha'], responsable)}"
       style="{boton}background:{c['verde']};color:#fff;">✓ Sí, está completo</a>
    <a href="{APP_URL}" style="{boton}background:{c['rojo']};color:#fff;">
      ✎ Faltan gastos — añadirlos</a>
  </div>
  {aviso_otros}
  <p style="font-size:12px;color:{c['gris']};margin-top:24px;">
    Ambos deben validar cada día. Este correo se envía automáticamente.</p>
</div></body></html>"""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                                  ENVÍO                                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _motivo(e: Exception) -> str:
    """
    Explica el fallo SMTP en términos accionables.

    "OSError" a secas no distingue un puerto bloqueado por el proveedor de una
    contraseña incorrecta, y son problemas con soluciones muy distintas.
    """
    import socket

    detalle = str(e).strip()
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return (f"credenciales rechazadas por el servidor ({detalle[:120]}). "
                f"Revisa SMTP_USER y la contraseña de aplicación.")
    if isinstance(e, (socket.timeout, TimeoutError)):
        return (f"tiempo de espera agotado conectando a {SMTP_HOST}:{SMTP_PORT}. "
                f"Muchos alojamientos bloquean los puertos SMTP salientes; "
                f"si es el caso, hay que usar una API de correo por HTTPS.")
    if isinstance(e, ConnectionRefusedError):
        return (f"conexión rechazada por {SMTP_HOST}:{SMTP_PORT} "
                f"(puerto bloqueado o servidor incorrecto).")
    if isinstance(e, socket.gaierror):
        return f"no se pudo resolver el servidor {SMTP_HOST}."
    if isinstance(e, OSError):
        return (f"error de red hacia {SMTP_HOST}:{SMTP_PORT} "
                f"[{type(e).__name__}: {detalle[:120]}]. "
                f"Suele ser el puerto SMTP bloqueado por el alojamiento.")
    return f"{type(e).__name__}: {detalle[:150]}"


def _enviar(destino: str, asunto: str, texto: str, html: str) -> None:
    """Envía por HTTPS si hay BREVO_API_KEY; si no, por SMTP."""
    if via_http():
        _enviar_por_http(destino, asunto, texto, html)
    else:
        _enviar_por_smtp(destino, asunto, texto, html)


def _enviar_por_http(destino: str, asunto: str, texto: str, html: str) -> None:
    """
    Envío por la API de Brevo. Va por el puerto 443, así que funciona en
    alojamientos que bloquean SMTP.
    """
    r = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        headers={"api-key": BREVO_API_KEY, "accept": "application/json",
                 "content-type": "application/json"},
        json={
            "sender": {"name": REMITENTE_NOMBRE, "email": REMITENTE_CORREO},
            "to": [{"email": destino}],
            "subject": asunto,
            "textContent": texto,
            "htmlContent": html,
        },
        timeout=30,
    )
    if r.status_code >= 400:
        # Brevo explica el motivo en 'message'; sin eso no se distingue una
        # clave inválida de un remitente sin verificar.
        detalle = ""
        try:
            detalle = r.json().get("message", "")
        except Exception:
            detalle = (r.text or "")[:200]
        raise RuntimeError(f"Brevo respondió {r.status_code}: {detalle[:200]}")


def _enviar_por_smtp(destino: str, asunto: str, texto: str, html: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = asunto
    msg["From"] = formataddr((REMITENTE_NOMBRE, SMTP_USER))
    msg["To"] = destino
    msg.set_content(texto)
    msg.add_alternative(html, subtype="html")

    contexto = ssl.create_default_context()

    if SMTP_PORT == 465:
        # Puerto 465: TLS implícito desde el primer byte, no admite starttls.
        # Lo usan varios proveedores (Brevo, Mailjet) como alternativa al 587.
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30,
                              context=contexto) as servidor:
            servidor.login(SMTP_USER, SMTP_PASSWORD)
            servidor.send_message(msg)
    else:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as servidor:
            servidor.starttls(context=contexto)
            servidor.login(SMTP_USER, SMTP_PASSWORD)
            servidor.send_message(msg)


def avisar_validacion(fecha: str, responsable: str, estado: str,
                      excluir: str = None) -> dict:
    """
    Avisa por correo de que `responsable` validó (o marcó que faltaban gastos).

    Se escribe a todos menos a `excluir`, que normalmente es quien acaba de
    validar: ya lo sabe y no necesita el correo.
    """
    ok, motivo = configurado()
    if not ok:
        logger.info(f"Aviso de validación omitido. {motivo}")
        return {"ok": False, "error": motivo}

    completo = estado == "completo"
    titulo = ("validó los gastos" if completo
              else "marcó que faltan gastos")
    color = COLORES["verde"] if completo else COLORES["amarillo"]
    dia = _fecha_larga(fecha)

    texto = (f"{responsable} {titulo} del {dia}.\n\n"
             + ("" if completo else
                f"Hay que añadir lo que falte en la app:\n{APP_URL}\n\n"))

    html = f"""<!doctype html><html lang="es"><body style="margin:0;background:#f4f6f8;">
<div style="max-width:560px;margin:0 auto;padding:24px;font-family:'Nunito',
     'Segoe UI',system-ui,sans-serif;color:{COLORES['azul']};">
  <div style="background:#fff;border-radius:12px;padding:24px;
              border-left:5px solid {color};">
    <p style="margin:0 0 8px;font-size:18px;font-weight:700;">
      {'✅' if completo else '✎'} {responsable} {titulo} del {dia}</p>
    {'' if completo else
     f'<p style="margin:0 0 16px;">Faltan movimientos por registrar.</p>'}
    <a href="{APP_URL}" style="display:inline-block;margin-top:8px;
       padding:11px 20px;background:{COLORES['azul']};color:#fff;
       text-decoration:none;border-radius:8px;font-weight:700;">
      Abrir {marca.NOMBRE_APP}</a>
  </div>
</div></body></html>"""

    enviados, fallidos = [], []
    for destinatario, correo in correos_responsables().items():
        if destinatario == excluir:
            continue
        try:
            _enviar(correo, f"{marca.NOMBRE_APP} — {responsable} {titulo} del {dia}",
                    texto, html)
            enviados.append(destinatario)
        except Exception as e:
            logger.exception(f"No se pudo avisar a {destinatario}")
            fallidos.append(f"{destinatario}: {_motivo(e)}")

    return {"ok": not fallidos, "enviados": enviados, "fallidos": fallidos}


def enviar_alertas_diarias(db, fecha: str = None) -> dict:
    """
    Envía la alerta a cada responsable. `fecha` por defecto es AYER.

    Devuelve un resumen del envío. Nunca lanza excepción: si un correo falla,
    se intentan los demás y se informa de cuáles fallaron.
    """
    ok, motivo = configurado()
    if not ok:
        logger.error(f"No se puede enviar la alerta diaria. {motivo}")
        return {"ok": False, "error": motivo}

    fecha = fecha or (date.today() - timedelta(days=1)).isoformat()
    if not APP_URL:
        logger.warning("APP_URL no está configurada: los enlaces del correo no funcionarán.")

    try:
        resumen = resumen_del_dia(db, fecha)
    except Exception as e:
        logger.exception("No se pudo construir el resumen diario")
        return {"ok": False, "error": f"No se pudo leer la información: {e}"}

    enviados, fallidos = [], []
    for responsable, correo in correos_responsables().items():
        if resumen["validadas"].get(responsable) == "completo":
            continue          # ya validó ese día: no le insistimos
        try:
            _enviar(correo,
                    f"💰 {marca.NOMBRE_APP} — valida tus gastos del {_fecha_larga(fecha)}",
                    cuerpo_texto(resumen, responsable),
                    cuerpo_html(resumen, responsable))
            enviados.append(responsable)
            logger.info(f"Alerta diaria enviada a {responsable}.")
        except Exception as e:
            logger.exception(f"No se pudo enviar la alerta a {responsable}")
            fallidos.append(f"{responsable}: {_motivo(e)}")

    return {"ok": not fallidos, "fecha": fecha, "enviados": enviados,
            "fallidos": fallidos, "movimientos": len(resumen["movimientos"]),
            "ya_validaron": [r for r, e in resumen["validadas"].items()
                             if e == "completo"]}
