"""
avisos.py - Avisos inmediatos de lo que pasa en la app.

Dos momentos generan aviso:

  • Transacción nueva  → mensaje de Telegram al grupo de Jose y Jeanny.
  • Validación diaria  → mensaje al grupo y correo a la OTRA persona
                         (quien acaba de validar no necesita que se lo cuenten).

Dos reglas que cumplen todas las funciones de este módulo:

1. **Nunca lanzan excepción.** Un aviso que falla no puede impedir que se
   guarde una transacción: el dato financiero importa, el aviso no.
2. **No bloquean.** Se envían en un hilo aparte, para que guardar un gasto
   siga siendo instantáneo aunque el SMTP tarde unos segundos.

Se usa Telegram y no WhatsApp porque la API oficial de WhatsApp (Meta Cloud
API) no permite enviar mensajes a grupos, solo conversaciones 1 a 1.
"""

import os
import html
import logging
import threading

import requests

logger = logging.getLogger(__name__)

# ─── Configuración ───────────────────────────────────────────────────────────
# Token que da @BotFather al crear el bot.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
# ID del grupo. Los grupos tienen ID negativo (p. ej. -1001234567890).
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

TIEMPO_LIMITE = 20  # segundos

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

ICONOS = {"Ingreso": "💰", "Egreso": "💸", "Transferencia": "🔄"}


def telegram_configurado() -> tuple:
    """(True, '') si se puede enviar por Telegram; (False, motivo) si no."""
    faltan = [n for n, v in (("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN),
                             ("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID)) if not v]
    if faltan:
        return False, "Falta configurar: " + ", ".join(faltan)
    return True, ""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            ENVÍO POR TELEGRAM                             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def enviar_telegram(texto: str) -> bool:
    """
    Manda un mensaje al grupo. Devuelve True si se envió.

    No lanza excepción nunca: si Telegram está caído o mal configurado, se
    registra en el log y la app sigue como si nada.
    """
    ok, motivo = telegram_configurado()
    if not ok:
        logger.info(f"Aviso de Telegram omitido. {motivo}")
        return False

    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": texto,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            },
            timeout=TIEMPO_LIMITE,
        )
        if r.status_code >= 400:
            # Telegram explica el motivo en 'description'; sin eso, un 400 no
            # distingue un chat_id mal puesto de un bot expulsado del grupo.
            detalle = ""
            try:
                detalle = r.json().get("description", "")
            except Exception:
                detalle = (r.text or "")[:200]
            logger.error(f"Telegram respondió {r.status_code}: {detalle}")
            return False
        return True
    except Exception:
        logger.exception("No se pudo enviar el aviso por Telegram")
        return False


def _en_segundo_plano(funcion, *args) -> None:
    """Lanza `funcion` en un hilo demonio para no bloquear la interfaz."""
    hilo = threading.Thread(target=funcion, args=args, daemon=True)
    hilo.start()


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         REDACCIÓN DE LOS MENSAJES                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _esc(valor) -> str:
    """Escapa el texto: va con parse_mode HTML y un '&' rompería el mensaje."""
    return html.escape(str(valor or "").strip())


def _fecha_larga(iso: str) -> str:
    try:
        anio, mes, dia = str(iso)[:10].split("-")
        return f"{int(dia)} de {MESES[int(mes) - 1]}"
    except (ValueError, IndexError):
        return str(iso)


def mensaje_transaccion(datos: dict) -> str:
    """Mensaje de una transacción recién registrada."""
    tipo = str(datos.get("Tipo", ""))
    monto = float(datos.get("Monto", 0) or 0)

    lineas = [
        f"{ICONOS.get(tipo, '•')} <b>{_esc(tipo)}</b> · {_esc(datos.get('Categoria'))}",
        f"<b>RD$ {monto:,.2f}</b>",
        f"👤 {_esc(datos.get('Responsable'))}   🏦 {_esc(datos.get('Cuenta_Origen'))}",
    ]
    if datos.get("Detalle"):
        lineas.append(f"📝 {_esc(datos.get('Detalle'))}")
    if datos.get("Subcategoria"):
        lineas.append(f"🔖 {_esc(datos.get('Subcategoria'))}")
    lineas.append(f"📅 {_esc(datos.get('Fecha'))}")
    return "\n".join(lineas)


def mensaje_validacion(fecha: str, responsable: str, estado: str,
                       pendientes=()) -> str:
    """Mensaje de una validación diaria."""
    dia = _fecha_larga(fecha)
    if estado == "completo":
        cabecera = f"✅ <b>{_esc(responsable)}</b> validó los gastos del {dia}"
    else:
        cabecera = (f"✎ <b>{_esc(responsable)}</b> marcó que faltan gastos "
                    f"del {dia}")

    lineas = [cabecera]
    pendientes = [p for p in pendientes if p != responsable]
    if estado == "completo" and not pendientes:
        lineas.append("🎉 Día cerrado: ya validaron los dos.")
    elif pendientes:
        lineas.append(f"⏳ Falta que valide: {_esc(', '.join(pendientes))}")
    return "\n".join(lineas)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          PUNTOS DE ENTRADA                                ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def notificar_transaccion(datos: dict) -> None:
    """Avisa al grupo de una transacción nueva. No bloquea ni lanza."""
    try:
        _en_segundo_plano(enviar_telegram, mensaje_transaccion(datos))
    except Exception:
        logger.exception("No se pudo preparar el aviso de la transacción")


def notificar_validacion(db, fecha: str, responsable: str, estado: str,
                         responsables=()) -> None:
    """
    Avisa de una validación: mensaje al grupo y correo a la OTRA persona.

    Quien acaba de validar no recibe correo, porque ya lo sabe.
    """
    try:
        pendientes = _pendientes(db, fecha, responsables)
        _en_segundo_plano(
            enviar_telegram,
            mensaje_validacion(fecha, responsable, estado, pendientes),
        )
        _en_segundo_plano(_correo_a_los_demas, fecha, responsable, estado,
                          tuple(responsables))
    except Exception:
        logger.exception("No se pudo preparar el aviso de la validación")


def _pendientes(db, fecha: str, responsables) -> list:
    """Quién no ha validado todavía ese día."""
    try:
        df = db.get_validaciones(fecha)
        validados = {str(v.get("Responsable", "")) for _, v in df.iterrows()
                     if str(v.get("Estado", "")) == "completo"}
    except Exception:
        logger.exception("No se pudieron leer las validaciones")
        validados = set()
    return [r for r in responsables if r not in validados]


def _correo_a_los_demas(fecha: str, responsable: str, estado: str,
                        responsables) -> None:
    """Escribe a los responsables distintos de quien acaba de validar."""
    import notificaciones

    try:
        notificaciones.avisar_validacion(fecha, responsable, estado,
                                         excluir=responsable)
    except Exception:
        logger.exception("No se pudo enviar el correo de la validación")
