"""
bot_telegram.py - Registrar gastos y consultar las tarjetas desde Telegram.

Telegram llama a `/telegram/webhook` con cada mensaje que recibe el bot. Aquí
se entiende el mensaje, se guarda lo que haga falta y se devuelve la respuesta,
que viaja en la propia contestación HTTP (Telegram la envía por nosotros: sin
una segunda llamada a su API).

Comandos:

    /gasto 450 super con TC Qik      → Egreso de 450 en Alimentación, con la TC
    450 gasolina                     → lo mismo sin el comando (chat privado o
                                       bot sin «privacy mode»)
    /ingreso 25000 salario Banreservas
    /tarjetas                        → deuda, corte y fecha límite de cada una
    /pagada TC Qik                   → marca pagado el estado de cuenta actual
    /cuentas                         → nombres de las cuentas, para escribirlos
    /ayuda

Quién puede escribir: el grupo de TELEGRAM_CHAT_ID y, por privado, las
personas de TELEGRAM_USUARIOS (`123456:Jose,789012:Jeanny`). Ese mismo mapa
dice a nombre de quién se registra el gasto; dentro del grupo, si alguien no
está en el mapa, se usa su nombre de pila cuando coincide con un responsable.

Igual que avisos.py, nada de aquí lanza excepción hacia fuera: un mensaje que
no se entiende recibe una explicación, no un error 500.
"""

import os
import re
import html
import logging
import unicodedata
from datetime import date

from database import _parse_monto
import marca
import tarjetas

logger = logging.getLogger(__name__)

# Lo comprueba la ruta del webhook contra la cabecera
# X-Telegram-Bot-Api-Secret-Token. Sin él, el webhook queda deshabilitado.
SECRETO_WEBHOOK = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()

# Cuenta que se usa cuando el mensaje no nombra ninguna.
CUENTA_DEFECTO = os.environ.get("TELEGRAM_CUENTA_DEFECTO", "").strip()


def _usuarios_desde_entorno() -> dict:
    """'123:Jose,456:Jeanny' -> {'123': 'Jose', '456': 'Jeanny'}."""
    usuarios = {}
    for parte in os.environ.get("TELEGRAM_USUARIOS", "").split(","):
        if ":" in parte:
            ident, nombre = parte.split(":", 1)
            if ident.strip() and nombre.strip():
                usuarios[ident.strip()] = nombre.strip()
    return usuarios


USUARIOS = _usuarios_desde_entorno()

# Palabras del día a día que apuntan a una categoría. Se buscan sin tildes ni
# mayúsculas, así que «Súper» y «super» valen igual.
SINONIMOS = {
    "Alimentación": ["super", "supermercado", "colmado", "comida", "almuerzo",
                     "cena", "desayuno", "restaurante", "mercado", "pizza"],
    "Supermercado": ["super", "colmado", "mercado", "compra", "compras"],
    "Diezmo & ofrendas": ["diezmo", "ofrenda", "ofrendas", "iglesia"],
    "Transporte": ["gasolina", "combustible", "uber", "taxi", "peaje",
                   "parqueo", "carro", "pasaje"],
    "Salud": ["farmacia", "medico", "doctor", "medicina", "clinica", "seguro"],
    "Hogar": ["luz", "agua", "internet", "alquiler", "renta", "gas", "cable",
              "telefono", "edenorte", "edesur", "edeeste"],
    "Entretenimiento": ["cine", "netflix", "spotify", "salida", "fiesta"],
    "Higiene Personal": ["peluqueria", "barberia", "salon", "unas"],
}

CONECTORES = {"con", "en", "de", "desde", "por", "la", "el", "mi", "tarjeta"}

AYUDA = (
    "💸 <b>Registrar un gasto</b>\n"
    "<code>/gasto 450 super con TC Qik</code>\n"
    "Monto, una palabra de la categoría (o la categoría tal cual) y, si "
    "quieres, la cuenta. Lo demás se guarda como detalle.\n\n"
    "💰 <code>/ingreso 25000 salario Banreservas</code>\n"
    "💳 <code>/tarjetas</code> — deuda, corte y fecha límite\n"
    "✅ <code>/pagada TC Qik</code> — marca pagado el estado de cuenta\n"
    "🏦 <code>/cuentas</code> — nombres de tus cuentas"
)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               UTILIDADES                                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _norm(texto) -> str:
    """Minúsculas y sin tildes: 'Alimentación' -> 'alimentacion'."""
    sin_tildes = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in sin_tildes
                   if not unicodedata.combining(c)).lower().strip()


def _esc(valor) -> str:
    return html.escape(str(valor or ""))


def _rd(v) -> str:
    return marca.moneda(v)


_NUMERO = re.compile(r"^(?:rd\$|us\$|\$)?\d[\d.,]*$", re.IGNORECASE)


def _respuesta(chat_id, texto: str) -> dict:
    """La respuesta va en el cuerpo del webhook: Telegram la envía."""
    return {"method": "sendMessage", "chat_id": chat_id, "text": texto,
            "parse_mode": "HTML", "disable_web_page_preview": True}


def _buscar_cuenta(texto: str, nombres: list):
    """
    La cuenta nombrada en el texto (la de nombre más largo, para que
    «TC Qik Oro» gane a «TC Qik») y el texto sin ella. (None, texto) si no hay.
    """
    normal = f" {_norm(texto)} "
    for nombre in sorted(nombres, key=len, reverse=True):
        clave = f" {_norm(nombre)} "
        if clave.strip() and clave in normal:
            inicio = normal.index(clave)
            # Se quita del texto original por posición: _norm conserva la
            # longitud salvo con letras compuestas, que en un nombre de cuenta
            # no aparecen.
            resto = (" " + texto + " ")[:inicio] + " " + (" " + texto + " ")[inicio + len(clave):]
            return nombre, " ".join(resto.split())
    return None, texto


def _buscar_categoria(palabras: list, categorias: list):
    """(categoría, palabra que la dio) o (None, None)."""
    por_nombre = {_norm(c): c for c in categorias}
    for palabra in palabras:
        if _norm(palabra) in por_nombre:
            return por_nombre[_norm(palabra)], palabra
    for palabra in palabras:
        clave = _norm(palabra)
        for categoria, sinonimos in SINONIMOS.items():
            if categoria in categorias and clave in sinonimos:
                return categoria, palabra
    for palabra in palabras:
        clave = _norm(palabra)
        if len(clave) >= 4:
            for normal, categoria in por_nombre.items():
                if normal.startswith(clave):
                    return categoria, palabra
    return None, None


def interpretar_movimiento(texto: str, categorias: list, cuentas: list,
                           cuenta_defecto: str = "", categoria_defecto=None):
    """
    Saca monto, categoría, cuenta y detalle de un mensaje libre.

    Devuelve (datos, None) o (None, motivo del error).
    """
    palabras = str(texto or "").split()
    monto, resto = 0.0, []
    for palabra in palabras:
        if not monto and _NUMERO.match(palabra):
            monto = _parse_monto(palabra)
        else:
            resto.append(palabra)
    if monto <= 0:
        return None, "No encuentro el monto. Empieza por la cifra: <code>/gasto 450 super</code>"

    cuenta, sin_cuenta = _buscar_cuenta(" ".join(resto), cuentas)
    if cuenta is None:
        if cuenta_defecto and cuenta_defecto in cuentas:
            cuenta = cuenta_defecto
        else:
            lista = ", ".join(f"<code>{_esc(c)}</code>" for c in cuentas) or "—"
            return None, ("¿Con qué cuenta? Añade su nombre al mensaje.\n"
                          f"Tus cuentas: {lista}")

    palabras = [p for p in sin_cuenta.split() if _norm(p) not in CONECTORES]
    categoria, palabra = _buscar_categoria(palabras, categorias)
    if categoria is None:
        categoria = categoria_defecto or (categorias[-1] if categorias else "")
    elif _norm(palabra) == _norm(categoria):
        palabras.remove(palabra)    # «Hogar» ya está en la categoría

    return {"Monto": monto, "Categoria": categoria, "Cuenta_Origen": cuenta,
            "Detalle": " ".join(palabras)}, None


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                           QUIÉN ESCRIBE                                   ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _quien(mensaje: dict, chat_grupo: str, responsables) -> tuple:
    """
    (responsable, None) si el remitente puede usar el bot, o (None, motivo).
    El motivo vacío significa «ignorar en silencio» (un chat ajeno).
    """
    chat = mensaje.get("chat") or {}
    remitente = mensaje.get("from") or {}
    ident = str(remitente.get("id", ""))
    en_grupo = bool(chat_grupo) and str(chat.get("id", "")) == str(chat_grupo)

    if ident in USUARIOS:
        return USUARIOS[ident], None
    if not en_grupo:
        return None, ""          # un desconocido por privado: ni se le contesta
    nombre = _norm(remitente.get("first_name", ""))
    for responsable in responsables:
        if _norm(responsable) == nombre:
            return responsable, None
    return None, (f"No sé a nombre de quién registrar esto. Añade "
                  f"<code>{_esc(ident)}:TuNombre</code> a TELEGRAM_USUARIOS.")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                              COMANDOS                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _registrar(db, tipo: str, texto: str, responsable: str, categorias: dict,
               hoy: date) -> str:
    df_ctas = db.get_cuentas()
    cuentas = [str(n).strip() for n in df_ctas.get("Nombre_Cuenta", [])
               if str(n).strip()]
    datos, error = interpretar_movimiento(
        texto, categorias.get(tipo, []), cuentas,
        CUENTA_DEFECTO, "Extras" if tipo == "Egreso" else None)
    if error:
        return error

    datos.update({"Fecha": hoy.isoformat(), "Responsable": responsable,
                  "Tipo": tipo, "Subcategoria": ""})
    if not db.insertar_transaccion(datos):
        return "❌ No pude guardarlo en la hoja. Inténtalo otra vez en un rato."

    icono = "💸" if tipo == "Egreso" else "💰"
    lineas = [f"✅ {icono} <b>{tipo}</b> · {_esc(datos['Categoria'])}",
              f"<b>{_rd(datos['Monto'])}</b> · 🏦 {_esc(datos['Cuenta_Origen'])}",
              f"👤 {_esc(responsable)}"]
    if datos["Detalle"]:
        lineas[-1] += f" · 📝 {_esc(datos['Detalle'])}"
    return "\n".join(lineas)


def _resumen_tarjetas(db, hoy: date) -> str:
    df_tx = db.get_transacciones(limit=None)
    balances = db.calcular_balances(df_tx=df_tx, df_ctas=db.get_cuentas())
    estados = tarjetas.estados_tarjetas(balances, df_tx, hoy)
    if not estados:
        return "No tienes tarjetas de crédito registradas."

    bloques = []
    for e in estados:
        lineas = [f"💳 <b>{_esc(e['nombre'])}</b> · "
                  f"{tarjetas.ETIQUETAS[e['estado']]}",
                  f"Deuda: <b>{_rd(e['deuda'])}</b>"]
        if e["disponible"] is not None:
            lineas[-1] += f" · disponible {_rd(e['disponible'])}"
        if e["proximo_corte"]:
            lineas.append(f"Corte: {tarjetas.fecha_corta(e['proximo_corte'])}")
        if e["estado"] in ("pendiente", "vencida"):
            lineas.append(f"Pagar antes del {tarjetas.fecha_corta(e['fecha_limite'])}"
                          f": falta {_rd(e['falta'])}")
        bloques.append("\n".join(lineas))
    return "\n\n".join(bloques)


def _marcar_pagada(db, texto: str, hoy: date) -> str:
    df_ctas = db.get_cuentas()
    tarjetas_registradas = [
        str(f.get("Nombre_Cuenta", "")).strip()
        for f in df_ctas.to_dict("records")
        if str(f.get("Tipo_Cuenta", "")).strip() == tarjetas.TIPO_TARJETA]
    nombre, _ = _buscar_cuenta(texto, tarjetas_registradas)
    if nombre is None and len(tarjetas_registradas) == 1 and not texto.strip():
        nombre = tarjetas_registradas[0]
    if nombre is None:
        lista = ", ".join(f"<code>{_esc(t)}</code>" for t in tarjetas_registradas) or "—"
        return f"¿Qué tarjeta? Escribe <code>/pagada Nombre</code>. Tus tarjetas: {lista}"
    if not db.actualizar_cuenta(nombre, {"Pago_Confirmado": hoy.isoformat()}):
        return "❌ No pude guardarlo en la hoja. Inténtalo otra vez en un rato."
    return (f"✅ Anotado: el estado de cuenta de <b>{_esc(nombre)}</b> está "
            "pagado. No habrá más recordatorios hasta el próximo corte.")


def _cuentas(db) -> str:
    filas = db.get_cuentas().to_dict("records")
    if not filas:
        return "No hay cuentas registradas."
    return "🏦 <b>Tus cuentas</b>\n" + "\n".join(
        f"• <code>{_esc(f.get('Nombre_Cuenta'))}</code> — {_esc(f.get('Tipo_Cuenta'))}"
        for f in filas if str(f.get("Nombre_Cuenta", "")).strip())


def procesar_update(update: dict, db, responsables, categorias: dict,
                    chat_grupo: str = None, hoy: date = None):
    """
    Atiende un update de Telegram. Devuelve el dict de respuesta para el
    webhook, o None si no hay nada que contestar.
    """
    import avisos

    hoy = hoy or date.today()
    chat_grupo = avisos.TELEGRAM_CHAT_ID if chat_grupo is None else chat_grupo
    mensaje = (update or {}).get("message") or {}
    texto = str(mensaje.get("text") or "").strip()
    chat_id = (mensaje.get("chat") or {}).get("id")
    if not texto or chat_id is None:
        return None

    comando, _, argumentos = texto.partition(" ")
    if comando.startswith("/"):
        comando = comando.split("@", 1)[0].lower()
    elif _NUMERO.match(comando):
        comando, argumentos = "/gasto", texto      # «450 super»
    else:
        return None                                # charla del grupo

    if comando in ("/start", "/ayuda", "/help"):
        return _respuesta(chat_id, AYUDA)
    if comando not in ("/gasto", "/ingreso", "/tarjetas", "/pagada", "/cuentas"):
        return None

    responsable, motivo = _quien(mensaje, chat_grupo, responsables)
    if responsable is None:
        return _respuesta(chat_id, motivo) if motivo else None

    try:
        if comando == "/gasto":
            respuesta = _registrar(db, "Egreso", argumentos, responsable,
                                   categorias, hoy)
        elif comando == "/ingreso":
            respuesta = _registrar(db, "Ingreso", argumentos, responsable,
                                   categorias, hoy)
        elif comando == "/tarjetas":
            respuesta = _resumen_tarjetas(db, hoy)
        elif comando == "/pagada":
            respuesta = _marcar_pagada(db, argumentos, hoy)
        else:
            respuesta = _cuentas(db)
    except Exception:
        logger.exception("Error atendiendo el comando %s de Telegram", comando)
        respuesta = "❌ Algo falló al procesarlo. Inténtalo otra vez en un rato."

    # Registrado por privado, el grupo no lo ve: se le avisa como a cualquier
    # alta hecha desde la app.
    if (comando in ("/gasto", "/ingreso") and respuesta.startswith("✅")
            and str(chat_id) != str(chat_grupo)):
        avisos._en_segundo_plano(avisos.enviar_telegram,
                                 f"{respuesta}\n<i>(desde Telegram)</i>")

    return _respuesta(chat_id, respuesta)
