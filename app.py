"""
app.py - Aplicación principal Dash para Finanzas en Pareja.
Lo que cambia de un cliente a otro (nombre, moneda, categorías,
quiénes registran gastos) se lee de marca.py.
Backend: Flask + Dash | UI: Dash Bootstrap Components (tema FLATLY)
Gráficos: Plotly | Base de datos: Google Sheets via gspread
"""

import os
import logging
from datetime import date, datetime, timedelta

import base64

import dash
from dash import dcc, html, Input, Output, State, ALL, callback_context, no_update
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
import pandas as pd

from database import (db, TIPOS_PASIVO, CATEGORIA_DEUDAS,
                      deuda_de, pagos_a_deudas, mapa_tipos_cuenta,
                      es_pago_de_deuda,
                      inicio_ciclo, fin_ciclo, etiqueta_ciclo, desplazar_ciclos)
import facturas
import notificaciones
import avisos
import seguridad
import tarjetas
import bancos
import bot_telegram
from temas import TEMAS, TEMA_POR_DEFECTO, tema_de
import temas
import marca

# ─── Logging ─────────────────────────────────────────────────────────────────
logger = logging.getLogger(__name__)

# ─── Constantes de UI ────────────────────────────────────────────────────────
# Quiénes registran gastos. Sale de USUARIOS_APP, no de una lista fija: si
# ofreciera nombres distintos a los de quienes entran, cada transacción
# quedaría atribuida a alguien que no existe.
RESPONSABLES   = marca.responsables()
TIPOS          = ["Ingreso", "Egreso", "Transferencia"]
TIPOS_CUENTA   = ["Cuenta de Ahorro", "Tarjeta de Crédito", "Préstamo", "Fondo Inversión"]

def categorias() -> dict:
    """Las categorías del cliente, de su hoja de datos.

    Se consultan en cada uso en lugar de guardarse en una constante: la pareja
    las edita desde la app, y con una constante el cambio no se vería hasta
    reiniciar. La lectura va por la caché de `database`, así que preguntar a
    menudo no cuesta una llamada a Google cada vez.
    """
    return db.get_categorias()

# Colores semánticos. Son variables CSS y no hex fijos: cada tema les da su
# propio tono en assets/styles.css, y la página entera cambia con un solo
# atributo en <html>. Los temas en sí están en temas.py.
COLORES = {
    "verde":    "var(--jj-ok)",
    "amarillo": "var(--jj-warn)",
    "rojo":     "var(--jj-bad)",
    "azul":     "var(--jj-primario-texto)",
    "gris":     "var(--jj-tenue)",
    "acento":   "var(--jj-acento)",
}

# Textos del botón principal del formulario (alta vs. edición)
BTN_GUARDAR_TXT    = [html.I(className="fas fa-check me-2"), "Guardar transacción"]
BTN_ACTUALIZAR_TXT = [html.I(className="fas fa-rotate me-2"), "Actualizar transacción"]

# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       INICIALIZACIÓN DE LA APP                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

app = dash.Dash(
    __name__,
    external_stylesheets=[
        dbc.themes.FLATLY,
        dbc.icons.FONT_AWESOME,
        "https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap",
    ],
    suppress_callback_exceptions=True,
    title=marca.NOMBRE_APP,
    meta_tags=[
        # viewport-fit=cover: en un iPhone la barra de pestañas respeta la
        # franja del gesto de inicio (ver env(safe-area-inset-bottom)).
        {"name": "viewport",
         "content": "width=device-width, initial-scale=1.0, viewport-fit=cover"},
        {"name": "description",
         "content": f"Gestión de finanzas en pareja — {marca.NOMBRE_APP}"},
        {"name": "theme-color", "content": TEMAS[TEMA_POR_DEFECTO]["barra"]},
        {"name": "apple-mobile-web-app-capable", "content": "yes"},
        {"name": "mobile-web-app-capable", "content": "yes"},
        {"name": "apple-mobile-web-app-status-bar-style", "content": "default"},
    ],
)

# El tema guardado se aplica en <head>, antes de pintar nada: ver
# temas.script_cabecera().
app.index_string = (
    '<!DOCTYPE html>\n'
    f'<html lang="es" data-tema="{TEMA_POR_DEFECTO}">\n'
    "<head>\n{%metas%}\n<title>{%title%}</title>\n{%favicon%}\n"
    + temas.script_cabecera() +
    "\n{%css%}\n</head>\n"
    "<body>\n{%app_entry%}\n"
    "<footer>\n{%config%}\n{%scripts%}\n{%renderer%}\n</footer>\n"
    "</body>\n</html>"
)

server = app.server  # Flask server para despliegue

# Bajo llave: a partir de aquí ninguna ruta se sirve sin sesión iniciada, salvo
# las de seguridad.RUTAS_LIBRES, que llevan su propia defensa. Va justo después
# de crear el servidor para que ningún endpoint quede fuera de la guardia.
seguridad.proteger(server)

# Momento de arranque, para que /salud diga desde cuándo lleva vivo el proceso.
_ARRANQUE = datetime.now()

# Preparar las hojas (crear las que falten, añadir las columnas nuevas) tiene
# que ocurrir AQUÍ, al importar el módulo, y no solo en el bloque __main__ de
# abajo. En producción manda Gunicorn, que importa `app:server` en vez de
# ejecutar el fichero: con la llamada solo en __main__, una columna nueva no se
# creaba nunca en Render y había que editar la hoja a mano.
# No lanza excepción ni bloquea: si Google Sheets no responde, lo deja dicho en
# el log y la app arranca igual.
db.initialize_sheets()

# `seguridad` no importa `database` (su generador de credenciales corre sin
# instalar nada), así que la lectura de las contraseñas guardadas se le pasa
# desde aquí. En lambda y no `db.get_claves` a secas: las pruebas sustituyen
# `app.db`, y así se resuelve en cada llamada.
seguridad.registrar_almacen_de_claves(lambda: db.get_claves())


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                    ENDPOINTS HTTP (cron externo y correo)                 ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@server.route("/tareas/alerta-diaria", methods=["GET", "POST"])
def _tarea_alerta_diaria():
    """
    Dispara el envío de la alerta diaria. Lo llama un cron externo cada mañana.

    Va protegido por TOKEN_TAREAS para que no lo pueda disparar cualquiera:
    sin token configurado, el endpoint queda deshabilitado en vez de abierto.
    """
    from flask import request, jsonify

    esperado = notificaciones.TOKEN_TAREAS
    if not esperado:
        return jsonify({"ok": False,
                        "error": "TOKEN_TAREAS no está configurado; endpoint deshabilitado."}), 503

    recibido = request.args.get("token") or request.headers.get("X-Token", "")
    # compare_digest evita filtrar el token por el tiempo de comparación.
    import hmac as _hmac
    if not _hmac.compare_digest(str(recibido), str(esperado)):
        return jsonify({"ok": False, "error": "Token inválido."}), 403

    resultado = notificaciones.enviar_alertas_diarias(db, request.args.get("fecha"))
    return jsonify(resultado), (200 if resultado.get("ok") else 500)


@server.route("/tareas/alertas-tarjetas", methods=["GET", "POST"])
def _tarea_alertas_tarjetas():
    """
    Avisos de las tarjetas por Telegram: corte en 2 días, pago pendiente
    hasta la fecha límite y fecha límite vencida. Lo llama un cron cada día.

    Mismo token que la alerta diaria. `&fecha=AAAA-MM-DD` simula otro día
    (para probar) y `&forzar=1` reenvía aunque ya se avisara hoy.
    """
    from flask import request, jsonify
    import hmac as _hmac

    esperado = notificaciones.TOKEN_TAREAS
    if not esperado:
        return jsonify({"ok": False,
                        "error": "TOKEN_TAREAS no está configurado; endpoint deshabilitado."}), 503
    recibido = request.args.get("token") or request.headers.get("X-Token", "")
    if not _hmac.compare_digest(str(recibido), str(esperado)):
        return jsonify({"ok": False, "error": "Token inválido."}), 403

    hoy = None
    if request.args.get("fecha"):
        try:
            hoy = date.fromisoformat(request.args["fecha"][:10])
        except ValueError:
            return jsonify({"ok": False, "error": "fecha debe ser AAAA-MM-DD."}), 400
    resultado = tarjetas.enviar_alertas(db, hoy, forzar=request.args.get("forzar") == "1")
    return jsonify(resultado), (200 if resultado.get("ok") else 500)


@server.route("/telegram/webhook", methods=["POST"])
def _webhook_telegram():
    """
    Mensajes que recibe el bot (gastos, /tarjetas, /pagada…).

    Telegram manda en cada llamada la cabecera X-Telegram-Bot-Api-Secret-Token
    con el secreto que se le dio en setWebhook; sin él no se atiende nada. La
    respuesta al usuario viaja en el cuerpo de la contestación.
    """
    from flask import request, jsonify
    import hmac as _hmac

    secreto = bot_telegram.SECRETO_WEBHOOK
    if not secreto:
        return jsonify({"ok": False, "error": "TELEGRAM_WEBHOOK_SECRET no está "
                                              "configurado; webhook deshabilitado."}), 503
    recibido = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not _hmac.compare_digest(str(recibido), str(secreto)):
        return jsonify({"ok": False, "error": "Secreto inválido."}), 403

    try:
        respuesta = bot_telegram.procesar_update(
            request.get_json(silent=True) or {}, db, RESPONSABLES, categorias())
    except Exception:
        # Un 500 haría que Telegram reintentara el mismo mensaje sin parar.
        logger.exception("Error atendiendo el webhook de Telegram")
        respuesta = None
    return jsonify(respuesta or {}), 200


@server.route("/salud")
def _salud():
    """
    Latido para mantener el servicio despierto y comprobar que responde.

    Existe aparte de "/" porque esa ruta devuelve la página entera de Dash
    (unos 5 KB más los recursos). Esta responde unos pocos bytes, que es lo
    que conviene cuando la llamas cada diez minutos.

    No expone nada sensible: solo si el servicio está vivo y desde cuándo.
    """
    from flask import jsonify

    return jsonify({
        "ok": True,
        "servicio": "finanzas-jj",
        "hora": datetime.now().isoformat(timespec="seconds"),
        "activo_desde": _ARRANQUE.isoformat(timespec="seconds"),
    })


@server.route("/logo-banco/<clave>")
def _logo_banco(clave):
    """El logo de un banco, servido por la propia app (ver bancos.py).

    Va detrás del inicio de sesión como todo lo demás, y desde el mismo
    dominio: la política de seguridad no deja cargar imágenes de fuera.
    """
    from flask import Response, abort

    imagen = bancos.logo(clave)
    if imagen is None:
        abort(404)
    contenido, tipo = imagen
    return Response(contenido, mimetype=tipo,
                    headers={"Cache-Control": "private, max-age=86400"})


@server.route("/validar")
def _validar_desde_correo():
    """Valida en un clic desde el botón del correo (enlace firmado con HMAC)."""
    from flask import request

    fecha = request.args.get("f", "")
    responsable = request.args.get("r", "")
    firma = request.args.get("t", "")

    if not notificaciones.firma_valida(fecha, responsable, firma):
        return _pagina_validacion(
            "Enlace no válido",
            "Este enlace no es válido o fue modificado. Entra a la app y valida desde allí.",
            "#e74c3c"), 403

    if db.registrar_validacion(fecha, responsable, "completo",
                               "Validado desde el correo"):
        avisos.notificar_validacion(db, fecha, responsable, "completo",
                                    RESPONSABLES)
        return _pagina_validacion(
            "¡Listo, gracias!",
            f"{responsable} confirmó que los gastos del {fecha} están completos.",
            "#2ecc71")
    return _pagina_validacion(
        "No se pudo guardar",
        "Hubo un problema al registrar la validación. Inténtalo desde la app.",
        "#e74c3c"), 500


def _pagina_validacion(titulo: str, mensaje: str, color: str) -> str:
    """Página simple de confirmación; se abre desde el correo, sin sesión."""
    destino = notificaciones.APP_URL or "/"
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{titulo} — {marca.NOMBRE_APP}</title></head>
<body style="margin:0;font-family:'Nunito','Segoe UI',system-ui,sans-serif;
             background:#f4f6f8;display:flex;align-items:center;
             justify-content:center;min-height:100vh;padding:16px;">
  <div style="background:#fff;border-radius:16px;padding:32px;max-width:440px;
              text-align:center;box-shadow:0 8px 24px rgba(44,62,80,.12);
              border-top:5px solid {color};">
    <h1 style="margin:0 0 12px;color:{color};font-size:24px;">{titulo}</h1>
    <p style="color:#2c3e50;font-size:16px;line-height:1.5;">{mensaje}</p>
    <a href="{destino}" style="display:inline-block;margin-top:16px;padding:12px 24px;
       background:#2c3e50;color:#fff;text-decoration:none;border-radius:8px;
       font-weight:700;">Ir a {marca.NOMBRE_APP}</a>
  </div></body></html>"""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       COMPONENTES REUTILIZABLES                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# Nombres de mes en español: strftime("%b") depende del idioma del sistema y
# en Render saldría en inglés.
MESES_ABREV = ["ene", "feb", "mar", "abr", "may", "jun",
               "jul", "ago", "sep", "oct", "nov", "dic"]


def fecha_es(f) -> str:
    """'2026-09-14' -> '14 sep 2026'."""
    d = date.fromisoformat(str(f)[:10]) if isinstance(f, str) else f
    return f"{d.day} {MESES_ABREV[d.month - 1]} {d.year}"


def ciclo_es(ini) -> str:
    """Nombre corto del ciclo a partir de su fecha de inicio: 'sep 2026'."""
    return f"{MESES_ABREV[ini.month - 1]} {ini.year}"


def obtener_fechas_filtro(periodo: str):
    """
    Convierte la selección del dropdown en fechas de inicio y fin.

    Todo se cuenta por CICLOS FINANCIEROS (del día 14 al 13 del mes siguiente),
    no por meses naturales: los sueldos entran entre el 14 y el 29, así que los
    gastos que financian se extienden al mes natural siguiente.
    """
    ini_actual = inicio_ciclo()
    if periodo == "trimestre_actual":
        # Trimestre natural del mes que etiqueta al ciclo en curso: 3 ciclos.
        primer_mes = 3 * ((ini_actual.month - 1) // 3)      # 0, 3, 6 o 9
        primero = desplazar_ciclos(ini_actual, primer_mes - (ini_actual.month - 1))
        ultimo = desplazar_ciclos(primero, 2)
    elif periodo == "anio_actual":
        # Los 12 ciclos etiquetados con el año en curso.
        primero = desplazar_ciclos(ini_actual, 1 - ini_actual.month)
        ultimo = desplazar_ciclos(primero, 11)
    elif periodo == "todo":
        return "2000-01-01", "2099-12-31"
    else:  # mes_actual = ciclo en curso
        primero = ultimo = ini_actual
    return primero.isoformat(), fin_ciclo(ultimo).isoformat()


def etiquetas_ciclos_rango(inicio: str, fin: str):
    """
    Etiquetas 'MM-YYYY' de los ciclos que caen dentro del rango.

    El presupuesto se casa por etiqueta exacta, no por rango de meses: un ciclo
    (14 sep → 13 oct) toca dos meses naturales, así que filtrar por mes
    arrastraría también el presupuesto de octubre.
    None = no filtrar (opción "Todo el Historial").
    """
    if inicio <= "2000-01-01" and fin >= "2099-12-31":
        return None
    actual, ultimo = inicio_ciclo(inicio), inicio_ciclo(fin)
    etiquetas = []
    while actual <= ultimo and len(etiquetas) < 600:
        etiquetas.append(f"{actual.month:02d}-{actual.year}")
        actual = desplazar_ciclos(actual, 1)
    return etiquetas


# ── Filtro de período: helpers compartidos ───────────────────────────────────
# Los usan los KPIs, los dos gráficos y el semáforo, para que todo el dashboard
# recorte los datos exactamente igual.

ETIQUETAS_PERIODO = {
    "mes_actual":       "Ciclo Actual",
    "trimestre_actual": "Trimestre (3 ciclos)",
    "anio_actual":      "Año (12 ciclos)",
    "todo":             "Todo el Historial",
}


def rango_o_defecto(rango: dict):
    """(inicio, fin) del período elegido; si aún no hay selección, el mes actual."""
    if rango and rango.get("inicio") and rango.get("fin"):
        return rango["inicio"], rango["fin"]
    return obtener_fechas_filtro("mes_actual")


def etiqueta_periodo(rango: dict) -> str:
    """Nombre legible del período, para los títulos de las tarjetas."""
    periodo = (rango or {}).get("periodo") or "mes_actual"
    if periodo == "ciclo":
        etiquetas = (rango or {}).get("etiquetas") or []
        if len(etiquetas) > 1:
            return f"{len(etiquetas)} ciclos"
        return f"Ciclo {ciclo_es(inicio_ciclo(rango.get('inicio')))}"
    return ETIQUETAS_PERIODO.get(periodo, ETIQUETAS_PERIODO["mes_actual"])


def etiqueta_periodo_corta(rango: dict) -> str:
    """Versión compacta del período, para el centro del donut."""
    periodo = (rango or {}).get("periodo") or "mes_actual"
    # Se deriva del ciclo, no del día de hoy: el 13 de septiembre seguimos
    # dentro del ciclo de agosto.
    ini = inicio_ciclo((rango or {}).get("inicio"))
    if periodo == "trimestre_actual":
        return f"T{(ini.month - 1) // 3 + 1} {ini.year}"
    if periodo == "anio_actual":
        return str(ini.year)
    if periodo == "todo":
        return "Histórico"
    return ciclo_es(ini)


def df_tx_periodo(txs_data, rango) -> pd.DataFrame:
    """Transacciones del store acotadas al período seleccionado."""
    df = pd.DataFrame(txs_data or [])
    if df.empty or "Fecha" not in df.columns:
        return df
    inicio, fin = rango_o_defecto(rango)
    # astype(str) evita el TypeError al comparar un NaN (fecha ilegible) con texto.
    fechas = df["Fecha"].astype(str)
    df = df[(fechas >= inicio) & (fechas <= fin)].copy()
    if "Monto" in df.columns:
        df["Monto"] = pd.to_numeric(df["Monto"], errors="coerce").fillna(0.0)
    return df


def df_presup_periodo(presup_data, rango) -> pd.DataFrame:
    """
    Líneas de presupuesto de los ciclos incluidos en el período.

    Se casa por etiqueta exacta ('09-2026'). Filtrar por rango de meses sería
    incorrecto: el ciclo 14 sep → 13 oct toca septiembre Y octubre, así que
    arrastraría también el presupuesto de octubre.
    """
    df = pd.DataFrame(presup_data or [])
    if df.empty or "Mes_Anio" not in df.columns:
        return df
    inicio, fin = rango_o_defecto(rango)
    etiquetas = (rango or {}).get("etiquetas")
    if etiquetas is None and not (rango or {}).get("periodo") == "todo":
        etiquetas = etiquetas_ciclos_rango(inicio, fin)
    if etiquetas is None:          # "Todo el Historial": no se filtra
        return df.copy()
    return df[df["Mes_Anio"].astype(str).isin(etiquetas)].copy()

def kpi_card(titulo: str, valor: str, subtitulo: str, icono: str, color: str) -> html.Div:
    """Tarjeta KPI compacta: icono, cifra y una línea de contexto."""
    return html.Div([
        html.Div([
            html.Span(html.I(className=f"fas {icono}"), className="kpi-icon"),
            html.P(titulo, className="kpi-titulo"),
        ], className="kpi-cabecera"),
        html.H4(valor, className="kpi-valor"),
        html.Small(subtitulo, className="kpi-sub"),
    ],
        className="kpi-card",
        # Propiedad CSS personalizada: styles.css la usa para el acento y el
        # tinte del icono, sin duplicar la paleta.
        style={"--kpi-color": color},
    )


def semaforo_badge(semaforo: str) -> html.Span:
    """Genera un badge de semáforo."""
    config = {
        "verde":    ("success", "● OK"),
        "amarillo": ("warning", "● Alerta"),
        "rojo":     ("danger",  "● Excedido"),
    }
    color, texto = config.get(semaforo, ("secondary", "N/A"))
    return dbc.Badge(texto, color=color, className="ms-2")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            LAYOUT PRINCIPAL                               ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
#
# La app se maneja como una app de móvil: una barra arriba con lo justo, una
# barra de pestañas abajo al alcance del pulgar y cuatro vistas que se turnan,
# como en las apps de gastos de bolsillo: Movimientos (la que se abre),
# Estadísticas, Cuentas y Más. Registrar no es una pestaña sino el botón «+»
# que flota encima. Todas las vistas están SIEMPRE en la página (los callbacks
# necesitan sus componentes); assets/app.js solo decide cuál se ve, sin ir al
# servidor. En pantallas grandes la barra pasa a ser un riel a la izquierda.

VISTAS = [
    # (id, icono, etiqueta)
    ("movimientos",  "fa-receipt",     "Movimientos"),
    ("estadisticas", "fa-chart-pie",   "Estadísticas"),
    ("cuentas",      "fa-wallet",      "Cuentas"),
    ("mas",          "fa-ellipsis",    "Más"),
]

DIAS_SEMANA = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]


def usuario_actual() -> str:
    """
    Quién tiene la sesión abierta, o "" si se pide el layout fuera de una
    petición (al importar el módulo en las pruebas, por ejemplo).
    """
    try:
        return seguridad.usuario_en_sesion() or ""
    except RuntimeError:          # fuera del contexto de petición de Flask
        return ""


def segmentado(id_, opciones, valor, clase="") -> dbc.RadioItems:
    """Grupo de botones excluyentes, al estilo de un selector de iOS."""
    return dbc.RadioItems(
        id=id_,
        options=[{"label": o, "value": o} if isinstance(o, str) else o
                 for o in opciones],
        value=valor,
        inline=True,
        className=f"segmentado {clase}".strip(),
        inputClassName="btn-check",
        labelClassName="segmento",
        labelCheckedClassName="activo",
    )


def boton_icono(id_, icono, titulo, **kwargs) -> html.Button:
    return html.Button(html.I(className=f"fas {icono}"), id=id_, type="button",
                       className="btn-icono", title=titulo, n_clicks=0,
                       **{"aria-label": titulo}, **kwargs)


def crear_barra_superior(usuario: str = "") -> html.Header:
    """Saludo a la izquierda; tema, refrescar y salir a la derecha."""
    inicial = (usuario or "?")[:1].upper()
    return html.Header([
        html.Div([
            html.Div(inicial, className="avatar", **{"aria-hidden": "true"}),
            html.Div([
                html.Small(marca.NOMBRE_APP, className="marca"),
                html.Strong(f"Hola, {usuario}" if usuario else "Hola"),
            ], className="saludo"),
        ], className="barra-izq"),
        html.Div([
            boton_icono("btn-tema", "fa-palette", "Elegir tema"),
            boton_icono("btn-refresh-global", "fa-rotate", "Actualizar todo"),
            # Un enlace normal, no un callback: cerrar sesión lo resuelve
            # Flask borrando la cookie.
            html.A(html.I(className="fas fa-arrow-right-from-bracket"),
                   href="/salir", className="btn-icono", title="Salir",
                   **{"aria-label": "Salir"}),
        ], className="barra-der"),
    ], className="barra-superior")


def crear_barra_pestanas() -> html.Nav:
    """Las cuatro vistas, abajo."""
    return html.Nav([
        html.Button([
            html.Span(html.I(className=f"fas {icono}"), className="tab-icono"),
            html.Span(etiqueta, className="tab-texto"),
        ], type="button", className=f"tab tab-{vista}", **{"data-tab": vista})
        for vista, icono, etiqueta in VISTAS
    ], className="barra-pestanas", **{"aria-label": "Secciones"})


def crear_boton_nuevo() -> html.Button:
    """El «+» flotante: abre el formulario en blanco, salga de donde salga."""
    return html.Button(html.I(className="fas fa-plus"), id="btn-nuevo",
                       type="button", className="fab", n_clicks=0,
                       title="Registrar", **{"data-tab": "registrar",
                                             "aria-label": "Registrar"})


def navegador_ciclo(sufijo: str) -> html.Div:
    """‹ nov 2026 › — pasa de un ciclo al anterior o al siguiente.

    Hay uno en Movimientos y otro en Estadísticas (cada componente necesita
    su propio id), pero mueven el mismo `store-ciclo`: cambiar de ciclo en una
    vista lo cambia en la otra.
    """
    return html.Div([
        html.Button(html.I(className="fas fa-chevron-left"), id=f"nav-ant-{sufijo}",
                    type="button", className="nav-flecha", n_clicks=0,
                    title="Ciclo anterior", **{"aria-label": "Ciclo anterior"}),
        html.Div(id=f"nav-etq-{sufijo}", className="nav-etiqueta"),
        html.Button(html.I(className="fas fa-chevron-right"), id=f"nav-sig-{sufijo}",
                    type="button", className="nav-flecha", n_clicks=0,
                    title="Ciclo siguiente", **{"aria-label": "Ciclo siguiente"}),
    ], className="nav-ciclo")


def tarjeta(titulo, cuerpo, icono=None, id_=None, extra=None, clase="") -> html.Section:
    """Bloque base de la interfaz: cabecera corta y contenido."""
    cabecera = html.Div([
        html.Div([
            html.I(className=f"fas {icono}") if icono else None,
            html.Span(titulo, className="bloque-titulo-texto"),
        ], className="bloque-titulo"),
        html.Div(extra, className="bloque-extra") if extra is not None else None,
    ], className="bloque-cabecera")
    props = {"id": id_} if id_ else {}
    return html.Section([cabecera, html.Div(cuerpo, className="bloque-cuerpo")],
                        className=f"bloque {clase}".strip(), **props)


def campo(etiqueta, control, html_for=None, clase="") -> html.Div:
    return html.Div([dbc.Label(etiqueta, html_for=html_for, className="campo-etiqueta"),
                     control], className=f"campo {clase}".strip())


# ── Validación diaria (va arriba en Movimientos) ─────────────────────────────

def crear_tarjeta_validacion(usuario: str = "") -> html.Section:
    """Permite validar los gastos de ayer sin salir de la app."""
    return tarjeta(
        [html.Span("Validación diaria "),
         html.Span(id="fecha-validacion", className="tenue")],
        [
            dbc.Alert(id="alerta-validacion", is_open=False, dismissable=True,
                      className="mb-3"),
            html.Div(id="resumen-validacion"),
            html.Div([
                campo("¿Quién valida?",
                      # Quien ha iniciado sesión valida en su nombre: así una
                      # validación no se le atribuye al otro por despiste.
                      segmentado("inp-validador", RESPONSABLES,
                                 usuario if usuario in RESPONSABLES else RESPONSABLES[0])),
                html.Div([
                    dbc.Button([html.I(className="fas fa-check me-2"), "Sí, está completo"],
                               id="btn-validar-ok", color="success", n_clicks=0,
                               className="flex-fill"),
                    dbc.Button([html.I(className="fas fa-pen me-2"), "Faltan gastos"],
                               id="btn-validar-faltan", color="warning", n_clicks=0,
                               className="flex-fill"),
                ], className="fila-botones"),
            ], id="controles-validacion", className="mt-3"),
        ],
        icono="fa-clipboard-check", id_="validacion",
    )


def crear_vista_estadisticas() -> html.Div:
    """El pastel del ciclo con sus categorías, la tendencia y el resumen."""
    return html.Div([
        navegador_ciclo("est"),
        segmentado("stats-tipo", [{"label": "Gastos", "value": "Egreso"},
                                  {"label": "Ingresos", "value": "Ingreso"}],
                   "Egreso", "segmentado-stats"),
        dbc.Row([
            dbc.Col(tarjeta(
                [html.Span(id="titulo-donut"), " ",
                 html.Span(id="periodo-donut", className="tenue")],
                [dcc.Graph(id="grafico-donut", className="grafico-donut",
                           config={"displayModeBar": False, "responsive": True}),
                 html.Div(id="lista-stats", className="lista-stats")],
                icono="fa-chart-pie"), xs=12, lg=6),
            dbc.Col([
                tarjeta(
                    [html.Span("Ingresos vs. gastos "),
                     html.Span(id="periodo-barras", className="tenue")],
                    dcc.Graph(id="grafico-ing-vs-egr",
                              config={"displayModeBar": False, "responsive": True}),
                    icono="fa-chart-column"),
                tarjeta("Resumen", html.Div(dbc.Row(id="kpi-row", className="g-2"),
                                            className="kpis"),
                        icono="fa-gauge"),
            ], xs=12, lg=6),
        ], className="g-3"),
    ], id="vista-estadisticas", className="vista")


# ── Registrar ────────────────────────────────────────────────────────────────

def crear_formulario(usuario: str = "") -> html.Section:
    """Registro de transacciones, pensado para hacerlo con una mano."""
    return tarjeta(html.Span("Nueva transacción", id="titulo-formulario"), [
        dbc.Alert(id="alerta-formulario", is_open=False, dismissable=True, className="mb-3"),

        segmentado("inp-tipo", TIPOS, "Egreso", "segmentado-tipo"),

        # El monto, grande y primero: es lo único que siempre cambia.
        html.Div([
            html.Span(marca.MONEDA, className="monto-prefijo"),
            dbc.Input(id="inp-monto", type="number", inputmode="decimal",
                      placeholder="0.00", min=0, step=0.01,
                      className="monto-input", autoComplete="off"),
        ], className="monto-grande"),

        # ── Lectura automática de facturas ────────────────────────────────
        dcc.Upload(
            id="subir-factura",
            children=html.Div([
                html.I(className="fas fa-camera me-2"),
                html.Span("Escanear factura", className="fw-bold"),
                html.Span(" · foto o PDF", className="tenue"),
            ]),
            className="zona-factura",
            multiple=False,
            accept="image/*,application/pdf",
        ),
        dcc.Loading(html.Div(id="alerta-factura"), type="dot",
                    color="var(--jj-primario)"),

        dbc.Row([
            dbc.Col(campo("Categoría", dbc.Select(
                id="inp-categoria",
                options=[{"label": c, "value": c} for c in categorias()["Egreso"]],
            ), "inp-categoria"), xs=12, sm=6),
            dbc.Col(campo("Cuenta / tarjeta", dbc.Select(
                id="inp-cuenta",
                # Las opciones las rellena `actualizar_cuentas` desde el store.
                options=[], placeholder="¿Con qué cuenta?",
            ), "inp-cuenta"), xs=12, sm=6),
            # Dos campos que se turnan según el Tipo (los alterna
            # `alternar_campo_destino`). En una transferencia el destino no
            # puede ser texto libre: tiene que coincidir letra por letra con
            # una cuenta registrada o el saldo destino no se actualiza.
            dbc.Col([
                html.Div(campo("Subcategoría (opcional)", dbc.Input(
                    id="inp-subcategoria", type="text",
                    placeholder="Supermercado, gasolina…",
                ), "inp-subcategoria"), id="campo-subcategoria"),
                html.Div(campo("Cuenta destino", dbc.Select(
                    id="inp-destino", options=[],
                    placeholder="¿A qué cuenta entra el dinero?",
                ), "inp-destino"), id="campo-destino", style={"display": "none"}),
            ], xs=12, sm=6),
            dbc.Col(campo("Detalle", dbc.Input(
                id="inp-detalle", type="text", placeholder="Descripción breve…",
            ), "inp-detalle"), xs=12, sm=6),
            dbc.Col(campo("Fecha", dbc.Input(
                id="inp-fecha", type="date",
                value=datetime.now().strftime("%Y-%m-%d"),
            ), "inp-fecha"), xs=12, sm=6),
            dbc.Col(campo("Responsable", segmentado(
                "inp-responsable", RESPONSABLES,
                # Por defecto, quien está dentro (se puede cambiar).
                usuario if usuario in RESPONSABLES else RESPONSABLES[0],
            )), xs=12, sm=6),
        ], className="g-0 gx-sm-3"),

        # Campo oculto para ID de edición
        dcc.Store(id="store-id-edicion"),

        dbc.Button(BTN_GUARDAR_TXT, id="btn-guardar", color="primary", size="lg",
                   className="w-100 btn-principal", n_clicks=0),
        # Solo al editar: se borra desde el propio movimiento, como en las
        # apps de gastos, en vez de seleccionar una fila y buscar el botón.
        dbc.Button([html.I(className="fas fa-trash me-2"), "Eliminar"],
                   id="btn-eliminar", color="danger", outline=True, n_clicks=0,
                   className="w-100 mt-2", style={"display": "none"}),
    ], icono="fa-pen-to-square", id_="formulario")


def crear_guia_registro() -> html.Details:
    return html.Details([
        html.Summary([html.I(className="fas fa-lightbulb me-2"), "¿Cómo registro cada cosa?"]),
        html.Ul([
            html.Li([html.B("Compra con tarjeta: "), "Egreso, cuenta = la tarjeta."]),
            html.Li([html.B("Pago de tarjeta: "), "Transferencia, categoría «Pago TC», "
                     "cuenta = el banco y destino = la tarjeta. Baja la deuda y "
                     "cuenta como gasto en «Deudas»."]),
            html.Li([html.B("Ahorro: "), "Transferencia del banco al fondo."]),
            html.Li([html.B("Desde Telegram: "), html.Code("/gasto 450 super con TC Qik")]),
        ]),
    ], className="guia")


def crear_vista_registrar(usuario: str = "") -> html.Div:
    return html.Div([
        crear_formulario(usuario),
        crear_guia_registro(),
    ], id="vista-registrar", className="vista vista-estrecha")


# ── Movimientos ──────────────────────────────────────────────────────────────

def crear_vista_movimientos(usuario: str = "") -> html.Div:
    """El ciclo día a día, o en calendario. Tocar un movimiento lo edita."""
    return html.Div([
        html.Div(id="resumen-tarjetas-inicio"),
        crear_tarjeta_validacion(usuario),

        navegador_ciclo("mov"),
        html.Div(id="resumen-ciclo", className="resumen-ciclo"),
        segmentado("mov-modo", [{"label": "Diario", "value": "diario"},
                                {"label": "Calendario", "value": "calendario"}],
                   "diario", "segmentado-modo"),

        dbc.Alert(id="alerta-tabla", is_open=False, dismissable=True, className="mb-3"),

        html.Div([
            html.Details([
                html.Summary([html.I(className="fas fa-magnifying-glass me-2"),
                              "Buscar y filtrar"]),
                dbc.Input(id="filtro-busqueda", type="search",
                          placeholder="Comercio, categoría, monto… (en todos los ciclos)",
                          className="buscador"),
                html.Div([
                    segmentado("filtro-tipo", [{"label": "Todo", "value": ""}] + TIPOS, ""),
                    segmentado("filtro-responsable",
                               [{"label": "Ambos", "value": ""}] + RESPONSABLES, ""),
                ], className="filtros"),
            ], className="buscar"),
            html.Div(id="lista-movimientos"),
        ], id="modo-diario"),

        html.Div([
            html.Div(id="calendario", className="calendario"),
            html.Div(id="detalle-dia"),
        ], id="modo-calendario", style={"display": "none"}),
    ], id="vista-movimientos", className="vista")


# ── Cuentas y tarjetas ───────────────────────────────────────────────────────

def _numero(id_, placeholder="0.00", **kwargs) -> dbc.Input:
    return dbc.Input(id=id_, type="number", inputmode="decimal", min=0, step=0.01,
                     placeholder=placeholder, **kwargs)


def _dia(id_, placeholder) -> dbc.Input:
    return dbc.Input(id=id_, type="number", inputmode="numeric", min=1, max=31,
                     step=1, placeholder=placeholder)


def crear_gestion_cuentas() -> dbc.Offcanvas:
    """Las cuatro operaciones sobre cuentas, en una hoja que sube desde abajo.

    Van aparte para que la pestaña Cuentas sea solo la lista, como en las
    apps de gastos: lo que se hace una vez al mes no estorba lo de cada día.
    """
    return dbc.Offcanvas(dbc.Accordion([
        dbc.AccordionItem([
            dbc.Alert(id="alerta-tc", is_open=False, dismissable=True, className="mb-3"),
            campo("Tarjeta", dbc.Select(id="inp-tc-sel", options=[],
                                        placeholder="Elige una tarjeta"), "inp-tc-sel"),
            dbc.Row([
                dbc.Col(campo("Límite de crédito", _numero("inp-tc-limite"),
                              "inp-tc-limite"), xs=6),
                dbc.Col(campo("Disponible hoy", _numero("inp-tc-disponible"),
                              "inp-tc-disponible"), xs=6),
                dbc.Col(campo("Día de corte", _dia("inp-tc-corte", "Ej: 5"),
                              "inp-tc-corte"), xs=6),
                dbc.Col(campo("Día límite de pago", _dia("inp-tc-limite-pago", "Ej: 28"),
                              "inp-tc-limite-pago"), xs=6),
                dbc.Col(campo("Banco", dbc.Select(
                    id="inp-tc-banco", options=bancos.opciones_bancos(),
                    placeholder="Para sus colores y su logo"), "inp-tc-banco"), xs=6),
                dbc.Col(campo("Red", dbc.Select(
                    id="inp-tc-red", options=[{"label": r, "value": r} for r in bancos.REDES],
                    placeholder="Visa, Mastercard…"), "inp-tc-red"), xs=6),
            ], className="g-2"),
            html.Small("Con límite y disponible, la deuda es límite − disponible "
                       "(lo que dice el banco). Con los dos días, Telegram avisa "
                       "2 días antes del corte y cada día hasta que la pagues.",
                       className="tenue d-block mb-3"),
            html.Div([
                dbc.Button([html.I(className="fas fa-floppy-disk me-2"), "Guardar"],
                           id="btn-tc-guardar", color="primary", n_clicks=0,
                           className="flex-fill"),
                dbc.Button([html.I(className="fas fa-circle-check me-2"), "Ya la pagué"],
                           id="btn-tc-pagada", color="success", outline=True,
                           n_clicks=0, className="flex-fill"),
            ], className="fila-botones"),
        ], title="Actualizar tarjeta de crédito", item_id="acc-tc"),

        dbc.AccordionItem([
            dbc.Alert(id="alerta-pat", is_open=False, dismissable=True, className="mb-3"),
            campo("Cuenta", dbc.Select(id="inp-pat-cuenta", options=[],
                                       placeholder="Elige una cuenta"), "inp-pat-cuenta"),
            html.Div(id="pat-saldo-actual", className="tenue mb-2"),
            campo("Saldo real hoy (lo que dice el banco)",
                  _numero("inp-pat-saldo"), "inp-pat-saldo"),
            html.Small("La app ajusta el saldo inicial para que cuadre con el "
                       "real; el historial de movimientos no se toca.",
                       className="tenue d-block mb-3"),
            dbc.Button([html.I(className="fas fa-scale-balanced me-2"), "Cuadrar saldo"],
                       id="btn-pat-guardar", color="primary", n_clicks=0,
                       className="w-100"),
        ], title="Actualizar patrimonio", item_id="acc-pat"),

        dbc.AccordionItem([
            dbc.Alert(id="alerta-nc", is_open=False, dismissable=True, className="mb-3"),
            campo("Nombre", dbc.Input(id="inp-nc-nombre", type="text",
                                      placeholder="Ej: TC Popular Visa"), "inp-nc-nombre"),
            campo("Tipo", dbc.Select(
                id="inp-nc-tipo", value="Tarjeta de Crédito",
                options=[{"label": t, "value": t} for t in TIPOS_CUENTA]), "inp-nc-tipo"),
            html.Div(campo("Saldo actual", _numero("inp-nc-saldo"), "inp-nc-saldo",
                           ), id="nc-campo-saldo"),
            html.Div(dbc.Row([
                dbc.Col(campo("Límite de crédito", _numero("inp-nc-limite"),
                              "inp-nc-limite"), xs=6),
                dbc.Col(campo("Disponible hoy", _numero("inp-nc-disponible"),
                              "inp-nc-disponible"), xs=6),
                dbc.Col(campo("Día de corte", _dia("inp-nc-corte", "Ej: 5"),
                              "inp-nc-corte"), xs=6),
                dbc.Col(campo("Día límite de pago", _dia("inp-nc-limite-pago", "Ej: 28"),
                              "inp-nc-limite-pago"), xs=6),
            ], className="g-2"), id="nc-campos-tc"),
            dbc.Button([html.I(className="fas fa-plus me-2"), "Agregar"],
                       id="btn-nc-guardar", color="primary", n_clicks=0,
                       className="w-100 mt-2"),
        ], title="Agregar cuenta o tarjeta", item_id="acc-nueva"),

        dbc.AccordionItem([
            dbc.Alert(id="alerta-del", is_open=False, dismissable=True, className="mb-3"),
            campo("Cuenta o tarjeta", dbc.Select(id="inp-del-cuenta", options=[],
                                                 placeholder="Elige cuál quitar"),
                  "inp-del-cuenta"),
            dbc.Button([html.I(className="fas fa-trash me-2"), "Quitar"],
                       id="btn-del-cuenta", color="danger", outline=True,
                       n_clicks=0, className="w-100"),
        ], title="Quitar cuenta o tarjeta", item_id="acc-quitar"),
    ], start_collapsed=True, flush=True, className="acordeon"),
        id="hoja-gestion", title="Gestionar cuentas", placement="bottom",
        is_open=False, className="hoja-gestion")


def crear_vista_cuentas() -> html.Div:
    """Activos, pasivos y total arriba; las cuentas agrupadas debajo."""
    return html.Div([
        html.Div(id="hero-patrimonio", className="hero hero-cuentas"),
        html.Div([
            dbc.Button([html.I(className="fas fa-sliders me-2"), "Gestionar cuentas"],
                       id="btn-abrir-gestion", color="primary", outline=True,
                       n_clicks=0, className="w-100"),
        ], className="mb-3"),
        dbc.Row([
            dbc.Col(html.Div(id="tabla-patrimonio"), xs=12, lg=6),
            dbc.Col(html.Div(id="tabla-pasivos"), xs=12, lg=6),
        ], className="g-3"),
        tarjeta("Tarjetas de crédito", html.Div(id="lista-tarjetas"),
                icono="fa-credit-card"),
    ], id="vista-cuentas", className="vista")


def crear_hoja_cuenta() -> dbc.Offcanvas:
    """Los movimientos de una cuenta: se abre al tocarla en la lista."""
    return dbc.Offcanvas(html.Div(id="movs-cuenta"), id="hoja-cuenta",
                         title="", placement="end", is_open=False,
                         className="hoja-cuenta")


# ── Más: presupuesto y ajustes ───────────────────────────────────────────────────────

def ciclo_de_presupuesto(cual) -> date:
    """
    Inicio del ciclo al que va el presupuesto: el que está en curso o, con
    «proximo», el siguiente. Planear el que viene no toca el de ahora: cada
    línea de la hoja va con la etiqueta de su ciclo.
    """
    ini = inicio_ciclo()
    return desplazar_ciclos(ini, 1) if cual == "proximo" else ini


def rango_ciclo_es(ini: date) -> str:
    """'14 nov – 13 dic 2026': las fechas reales, que de memoria no son obvias."""
    fin = fin_ciclo(ini)
    desde = fecha_es(ini) if ini.year != fin.year else f"{ini.day} {MESES_ABREV[ini.month - 1]}"
    return f"{desde} – {fecha_es(fin)}"


def crear_formulario_presupuesto() -> html.Section:
    actual, proximo = ciclo_de_presupuesto("actual"), ciclo_de_presupuesto("proximo")
    return tarjeta("Ajustar presupuesto", [
        dbc.Alert(id="alerta-presupuesto", is_open=False, dismissable=True, className="mb-3"),
        campo("¿Para qué ciclo?", segmentado("inp-pres-ciclo", [
            {"label": f"Este · {ciclo_es(actual)}", "value": "actual"},
            {"label": f"Próximo · {ciclo_es(proximo)}", "value": "proximo"},
        ], "actual")),
        campo("Categoría", dbc.Select(
            id="inp-pres-cat",
            options=[{"label": c, "value": c} for c in categorias()["Egreso"]],
        ), "inp-pres-cat"),
        dbc.Row([
            dbc.Col(campo(f"Presupuesto ({marca.MONEDA})", _numero("inp-pres-monto"),
                          "inp-pres-monto"), xs=6),
            dbc.Col(campo("Tope de ingresos (%)", dbc.Input(
                id="inp-pres-porc", type="number", inputmode="decimal",
                min=0, max=100, step=0.1, placeholder="Ej: 15"), "inp-pres-porc"), xs=6),
        ], className="g-2"),
        dbc.Button([html.I(className="fas fa-floppy-disk me-2"), "Guardar presupuesto"],
                   id="btn-guardar-presupuesto", color="primary", className="w-100"),
        # Lo que ya hay puesto para el ciclo elegido (lo rellena
        # `mostrar_presupuesto_ciclo`).
        html.Div(id="resumen-pres-ciclo", className="mt-3"),
        dbc.Button([html.I(className="fas fa-copy me-2"),
                    "Copiar el presupuesto de este ciclo"],
                   id="btn-copiar-presupuesto", color="primary", outline=True,
                   n_clicks=0, className="w-100 mt-2", style={"display": "none"}),
    ], icono="fa-sliders", id_="config-presupuesto")


def crear_hoja_temas() -> dbc.Offcanvas:
    """
    El selector de tema: una hoja que sube desde abajo, con una muestra de
    cada paleta. Tocar una la aplica al momento (se puede ir probando) y se
    recuerda en este aparato. Las opciones salen de temas.TEMAS.
    """
    def opcion(clave, tema):
        return html.Button([
            html.Div([html.Span(style={"background": c}) for c in tema["muestras"]],
                     className="tema-muestras"),
            html.Div([
                html.Span(tema["nombre"], className="tema-nombre"),
                html.Span("Oscuro" if tema["oscuro"] else "Claro", className="tema-modo"),
            ], className="tema-pie"),
        ], id={"type": "tema-opcion", "index": clave}, type="button",
            n_clicks=0, className="tema-opcion", title=f"Tema {tema['nombre']}")

    return dbc.Offcanvas(
        html.Div([opcion(clave, tema) for clave, tema in TEMAS.items()],
                 className="tema-selector"),
        id="hoja-temas", title="Elige el tema", placement="bottom",
        is_open=False, className="hoja-temas",
    )


def crear_apariencia() -> html.Section:
    return tarjeta("Apariencia", [
        html.P("El tema se guarda en este aparato: cada uno puede tener el suyo.",
               className="tenue mb-3"),
        dbc.Button([html.I(className="fas fa-palette me-2"), "Elegir tema"],
                   id="btn-abrir-temas", color="primary", outline=True,
                   n_clicks=0, className="w-100"),
    ], icono="fa-palette")


def _lista_categorias(cats: dict) -> list:
    """Las categorías agrupadas por tipo, cada una con su botón de quitar."""
    bloques = []
    for tipo in TIPOS:
        bloques.append(html.Div([
            html.Div(tipo, className="campo-etiqueta"),
            dbc.ListGroup([
                dbc.ListGroupItem([
                    html.Span(c),
                    dbc.Button(
                        html.I(className="fas fa-xmark"),
                        # Tipo y nombre van en el propio id: así el callback
                        # sabe qué quitar sin tener que adivinar separadores
                        # dentro de un nombre que la pareja escribe libremente.
                        id={"type": "cat-quitar", "tipo": tipo, "nombre": c},
                        color="danger", outline=True, size="sm", n_clicks=0,
                        title=f"Quitar {c}",
                    ),
                ], className="d-flex justify-content-between align-items-center")
                for c in cats.get(tipo, [])
            ], flush=True, className="mb-3"),
        ]))
    return bloques


def crear_hoja_categorias() -> dbc.Offcanvas:
    """El editor de categorías: una hoja que sube desde abajo.

    Las categorías viven en la hoja de datos de la pareja, así que lo que se
    toque aquí vale para los desplegables, para la lectura de facturas y para
    los gastos que entran por Telegram.
    """
    return dbc.Offcanvas([
        dbc.Alert(id="alerta-categorias", is_open=False, dismissable=True,
                  className="mb-3"),
        html.Div(id="lista-categorias"),
        html.Hr(),
        dbc.Row([
            dbc.Col(campo("Tipo", dbc.Select(
                id="inp-cat-tipo",
                options=[{"label": x, "value": x} for x in TIPOS],
                value="Egreso",
            ), "inp-cat-tipo"), xs=12, sm=5),
            dbc.Col(campo("Nueva categoría", dbc.Input(
                id="inp-cat-nombre", placeholder="Colegio", maxLength=40,
            ), "inp-cat-nombre"), xs=12, sm=7),
        ]),
        dbc.Button([html.I(className="fas fa-plus me-2"), "Añadir"],
                   id="btn-cat-anadir", color="primary", n_clicks=0,
                   className="w-100 mt-2"),
    ], id="hoja-categorias", title="Categorías", placement="bottom",
        is_open=False, className="hoja-categorias")


def crear_gestor_categorias() -> html.Section:
    return tarjeta("Categorías", [
        html.P("Las de gasto, ingreso y transferencia que salen en los "
               "desplegables. Son de esta pareja: lo que cambies aquí no "
               "afecta a nadie más.", className="tenue mb-3"),
        dbc.Button([html.I(className="fas fa-tags me-2"), "Editar categorías"],
                   id="btn-abrir-categorias", color="primary", outline=True,
                   n_clicks=0, className="w-100"),
    ], icono="fa-tags")


def crear_hoja_clave() -> dbc.Offcanvas:
    """Cambiar la propia contraseña, sin pasar por quien montó la instancia."""
    def secreto(id_, etiqueta, pista=""):
        return campo(etiqueta, dbc.Input(id=id_, type="password",
                                         autoComplete="new-password",
                                         placeholder=pista), id_)

    return dbc.Offcanvas([
        dbc.Alert(id="alerta-clave", is_open=False, dismissable=True,
                  className="mb-3"),
        html.P("Cambia solo la tuya. La de tu pareja es suya y no se ve "
               "desde aquí.", className="tenue mb-3"),
        secreto("inp-clave-actual", "Tu contraseña de ahora"),
        secreto("inp-clave-nueva", "La nueva",
                f"{seguridad.MINIMO_CLAVE} caracteres o más"),
        secreto("inp-clave-repetida", "Repite la nueva"),
        dbc.Button([html.I(className="fas fa-key me-2"), "Guardar"],
                   id="btn-clave-guardar", color="primary", n_clicks=0,
                   className="w-100 mt-2"),
    ], id="hoja-clave", title="Tu contraseña", placement="bottom",
        is_open=False, className="hoja-clave")


def crear_cambio_de_clave() -> html.Section:
    return tarjeta("Tu contraseña", [
        html.P("Cámbiala cuando quieras. La de la entrega la conoce quien te "
               "dio de alta; esta solo tú.", className="tenue mb-3"),
        dbc.Button([html.I(className="fas fa-key me-2"), "Cambiar contraseña"],
                   id="btn-abrir-clave", color="primary", outline=True,
                   n_clicks=0, className="w-100"),
    ], icono="fa-key")


def crear_vista_mas() -> html.Div:
    return html.Div([
        tarjeta([html.Span("Presupuesto vs. realidad "),
                 html.Span(id="periodo-semaforo", className="tenue")],
                html.Div(id="tabla-presupuesto-semaforo"), icono="fa-traffic-light"),
        crear_formulario_presupuesto(),
        crear_gestor_categorias(),
        crear_cambio_de_clave(),
        crear_apariencia(),
    ], id="vista-mas", className="vista vista-estrecha")


def generar_filas_presupuesto(df_presupuesto: pd.DataFrame) -> list:
    """
    Una fila por categoría con su barra de progreso. En el móvil una tabla de
    siete columnas no se lee; una barra que se llena, sí.
    """
    if df_presupuesto.empty:
        return [html.P("No hay datos de presupuesto", className="tenue text-center")]

    estilos = {"rojo": ("bad", "Excedido"), "amarillo": ("warn", "Alerta"),
               "verde": ("ok", "OK")}
    filas = []
    for _, row in df_presupuesto.iterrows():
        presup = float(row.get("Presupuesto_Asignado", 0) or 0)
        gasto = float(row.get("Gasto_Real", 0) or 0)
        diff = float(row.get("Diferencia", 0) or 0)
        tope = float(row.get("Porcentaje_Tope", 0) or 0)
        pct_ingreso = float(row.get("Pct_Ingreso_Real", 0) or 0)
        tono, texto = estilos.get(row.get("Semaforo", "verde"), estilos["verde"])
        avance = min(100.0, gasto / presup * 100) if presup > 0 else (100.0 if gasto else 0.0)

        detalle = [f"{marca.moneda(gasto)} de {marca.moneda(presup)}"]
        if tope > 0:
            detalle.append(f"{pct_ingreso:.1f}% de ingresos · tope {tope:.1f}%")
        filas.append(html.Div([
            html.Div([
                html.Span(row.get("Categoria", ""), className="semaforo-cat"),
                html.Span(texto, className=f"pastilla pastilla-{tono}"),
            ], className="semaforo-cabecera"),
            html.Div(html.Div(className=f"progreso-relleno tono-{tono}",
                              style={"width": f"{avance:.0f}%"}),
                     className="progreso"),
            html.Div([
                html.Span(" · ".join(detalle)),
                html.Span(f"{'Quedan' if diff >= 0 else 'Pasado por'} "
                          f"{marca.moneda(abs(diff))}",
                          className=f"txt-{tono} fw-bold"),
            ], className="semaforo-pie"),
        ], className="semaforo-fila"))
    return filas


# ── Layout completo ───────────────────────────────────────────────────────────

def servir_layout() -> html.Div:
    """
    Construye la página. Es una función, y no un valor fijo, porque necesita
    saber quién ha iniciado sesión: Dash la llama en cada carga, ya dentro de
    la petición, y así la barra y los selectores salen con su nombre.
    """
    usuario = usuario_actual()
    return html.Div([
        dcc.Interval(id="intervalo-refresh", interval=5 * 60 * 1000, n_intervals=0),
        dcc.Store(id="store-transacciones"),
        dcc.Store(id="store-balances"),
        dcc.Store(id="store-cuentas"),
        dcc.Store(id="store-rango-fechas"),
        dcc.Store(id="store-presupuesto-crudo"),
        dcc.Store(id="store-categoria-edicion"),
        # Sube cada vez que se añade o quita una categoría: es lo que
        # hace que los desplegables se refresquen sin recargar.
        dcc.Store(id="store-categorias-version", data=0),
        dcc.Store(id="store-validaciones"),
        dcc.Store(id="store-cuenta-a-eliminar"),
        # El ciclo que se mira en Movimientos y Estadísticas: 0 es el que está
        # en curso, -1 el anterior. En memoria: al volver a entrar se abre el
        # de hoy, que es el que casi siempre se quiere ver.
        dcc.Store(id="store-ciclo", data=0),
        # Las barras de Estadísticas: los seis ciclos que acaban en el elegido.
        dcc.Store(id="store-rango-tendencia"),
        dcc.Store(id="store-dia-calendario"),
        # A qué vista saltar cuando un guardado o un borrado sale bien (lo
        # recoge un callback de navegador que llama a assets/app.js).
        html.Div(id="salto-vista", hidden=True),
        # El tema vive en el navegador (localStorage): se recuerda en la
        # próxima entrada sin guardar nada en la hoja.
        dcc.Store(id="store-tema", storage_type="local"),

        crear_barra_superior(usuario),

        html.Main([
            crear_vista_movimientos(usuario),
            crear_vista_estadisticas(),
            crear_vista_registrar(usuario),
            crear_vista_cuentas(),
            crear_vista_mas(),
            html.Footer(f"{marca.ETIQUETA_PIE} · {datetime.now().year}",
                        className="pie"),
        ], className="contenido"),

        crear_boton_nuevo(),
        crear_barra_pestanas(),
        crear_hoja_temas(),
        crear_gestion_cuentas(),
        crear_hoja_cuenta(),
        crear_hoja_categorias(),
        crear_hoja_clave(),

        # Modal de confirmación de eliminación
        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("¿Eliminar la transacción?")),
            dbc.ModalBody("Esta acción no se puede deshacer."),
            dbc.ModalFooter([
                dbc.Button("Cancelar", id="btn-cancelar-eliminar", color="secondary", n_clicks=0),
                dbc.Button("Sí, eliminar", id="btn-confirmar-eliminar", color="danger", n_clicks=0),
            ]),
        ], id="modal-eliminar", is_open=False, centered=True),
        dcc.Store(id="store-id-a-eliminar"),

        dbc.Modal([
            dbc.ModalHeader(dbc.ModalTitle("¿Quitar la cuenta?")),
            dbc.ModalBody(id="texto-eliminar-cuenta"),
            dbc.ModalFooter([
                dbc.Button("Cancelar", id="btn-del-cancelar", color="secondary", n_clicks=0),
                dbc.Button("Sí, quitar", id="btn-del-confirmar", color="danger", n_clicks=0),
            ]),
        ], id="modal-eliminar-cuenta", is_open=False, centered=True),
    ], className="app")


app.layout = servir_layout


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                              CALLBACKS                                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

# ── 1. Carga inicial de datos ────────────────────────────────────────────────

@app.callback(
    Output("store-transacciones", "data"),
    Output("store-balances", "data"),
    Output("store-cuentas", "data"),
    Output("store-presupuesto-crudo", "data"), # Enviamos la data cruda aquí
    Output("store-validaciones", "data"),
    Input("intervalo-refresh", "n_intervals"),
    Input("btn-refresh-global", "n_clicks"),
)
def cargar_datos(n_intervals, n_glob):
    """Hace una ÚNICA llamada a la API y distribuye los datos en memoria."""
    try:
        logger.info("Solicitando datos maestros a Google Sheets...")
        # Una sola lectura de cada hoja. Antes `calcular_balances()` volvía a
        # pedir transacciones y cuentas por su cuenta (y las transacciones dos
        # veces), gastando el cuádruple de cuota de la API en cada refresco.
        df_tx_completo = db.get_transacciones(limit=None)
        df_ctas        = db.get_cuentas()
        df_presup      = db.get_presupuesto()
        df_valid       = db.get_validaciones()
        balances       = db.calcular_balances(df_tx=df_tx_completo, df_ctas=df_ctas)

        return (
            df_tx_completo.to_dict("records"),
            balances,
            df_ctas.to_dict("records"),
            df_presup.to_dict("records"),
            df_valid.to_dict("records"),
        )
    except Exception as e:
        logger.error(f"Error crítico en carga masiva: {e}")
        return [], {}, [], [], []


# ── 2. KPI Cards ─────────────────────────────────────────────────────────────

@app.callback(
    Output("kpi-row", "children"),
    Input("store-balances", "data"),
    Input("store-presupuesto-crudo", "data"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
)
def actualizar_kpis(balances, presup_data, txs_data, rango, cuentas_data=None):
    balances = balances or {}

    # Saldos: son una foto del estado ACTUAL de las cuentas, así que no
    # dependen del filtro (el saldo del banco no cambia porque mires el
    # trimestre en vez del mes).
    disponible    = balances.get("disponible", 0)
    deuda_tc      = balances.get("deuda_tc", 0)
    total_ahorro  = balances.get("total_ahorro", 0)
    tope_tc       = balances.get("tope_tc", 0)
    credito_libre = balances.get("credito_disponible", 0)
    deuda_prest   = balances.get("deuda_prestamos", 0)
    deuda_total   = balances.get("deuda_total", 0)

    # La tarjeta de Deuda Total solo aparece si hay algún préstamo: sin ellos
    # repetiría la cifra de al lado y ocuparía sitio para nada.
    hay_prestamos = any(c.get("tipo") == "Préstamo"
                        for c in balances.get("balances", {}).values())

    # Gasto y presupuesto sí son magnitudes de flujo: se acotan al período.
    # Ambos salen de los stores ya descargados, así que el filtro no provoca
    # ninguna llamada extra a Google Sheets.
    etiqueta = etiqueta_periodo(rango)
    gasto_periodo, ingreso_periodo, total_presup = 0.0, 0.0, 0.0
    try:
        df_tx = df_tx_periodo(txs_data, rango)
        if not df_tx.empty and {"Tipo", "Monto"}.issubset(df_tx.columns):
            gasto_periodo = float(df_tx.loc[df_tx["Tipo"] == "Egreso", "Monto"].sum())
            # Los pagos de deuda son transferencias, pero consumen presupuesto
            # igual que un gasto: sin ellos este KPI y el semáforo no cuadran.
            # El mismo umbral > 0 que el semáforo y el donut: un neto negativo
            # (una reversa tecleada en la hoja) no se descuenta en una vista
            # sí y en las otras no.
            pagos = pagos_a_deudas(df_tx, cuentas_data)
            if pagos > 0:
                gasto_periodo += pagos
            ingreso_periodo = float(df_tx.loc[df_tx["Tipo"] == "Ingreso", "Monto"].sum())

        df_pres = df_presup_periodo(presup_data, rango)
        if not df_pres.empty and "Presupuesto_Asignado" in df_pres.columns:
            total_presup = float(pd.to_numeric(
                df_pres["Presupuesto_Asignado"], errors="coerce").fillna(0).sum())
    except Exception:
        logger.exception("No se pudieron calcular los KPIs del período")

    pct_presup = round(gasto_periodo / total_presup * 100, 1) if total_presup > 0 else 0

    # Qué parte de lo que entra se ha comprometido en el presupuesto. Por
    # encima del 100% el plan gasta más de lo que se ingresa, y eso se ve antes
    # de gastarlo, no al final del ciclo.
    pct_ingresos = (round(total_presup / ingreso_periodo * 100, 1)
                    if ingreso_periodo > 0 else 0)
    margen = ingreso_periodo - total_presup

    fmt = marca.moneda

    if ingreso_periodo <= 0:
        sub_ingresos = f"{etiqueta} · sin ingresos registrados"
        color_ingresos = COLORES["gris"]
    elif margen >= 0:
        sub_ingresos = (f"Presupuesto {fmt(total_presup)} de {fmt(ingreso_periodo)}"
                        f" · sobran {fmt(margen)}")
        color_ingresos = COLORES["verde"] if pct_ingresos <= 90 else COLORES["amarillo"]
    else:
        sub_ingresos = (f"Presupuesto {fmt(total_presup)} de {fmt(ingreso_periodo)}"
                        f" · faltan {fmt(abs(margen))}")
        color_ingresos = COLORES["rojo"]

    # Cuando la hoja trae el tope de las tarjetas, la deuda no se deduce de los
    # movimientos sino de restarle el disponible: se dice de dónde sale.
    if balances.get("tarjetas_deducidas"):
        sub_deuda = f"Tope {fmt(tope_tc)} − disponible {fmt(credito_libre)}"
        if balances.get("tarjetas_ajustadas"):
            sub_deuda += " · ya con lo movido después"
    else:
        sub_deuda = "Saldo actual en tarjetas de crédito"

    cards = [
        dbc.Col(kpi_card(
            "Disponible en Cuentas", fmt(disponible),
            "Saldo actual en cuentas de ahorro", "fa-wallet", COLORES["verde"]
        ), xs=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Deuda Total TC", fmt(deuda_tc),
            sub_deuda, "fa-credit-card", COLORES["rojo"]
        ), xs=6, lg=4, xxl=True),
    ]

    if hay_prestamos:
        cards.append(dbc.Col(kpi_card(
            "Deuda Total", fmt(deuda_total),
            f"Tarjetas {fmt(deuda_tc)} + préstamos {fmt(deuda_prest)}",
            "fa-file-invoice-dollar", COLORES["rojo"]
        ), xs=6, lg=4, xxl=True))

    cards += [
        dbc.Col(kpi_card(
            "Total Ahorrado", fmt(total_ahorro),
            "Saldo actual: ahorros + inversión", "fa-piggy-bank", COLORES["acento"]
        ), xs=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Presupuesto Consumido", f"{pct_presup}%",
            f"{etiqueta} · Gasto: {fmt(gasto_periodo)}", "fa-chart-line",
            COLORES["amarillo"] if pct_presup < 80 else COLORES["rojo"]
        ), xs=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Presupuesto vs Ingresos", f"{pct_ingresos}%",
            sub_ingresos, "fa-scale-balanced", color_ingresos
        ), xs=6, lg=4, xxl=True),
    ]
    return cards

    
# ── 3. Categorías dinámicas según Tipo ───────────────────────────────────────

@app.callback(
    Output("inp-categoria", "options"),
    Output("inp-categoria", "value"),
    Input("inp-tipo", "value"),
    Input("store-categoria-edicion", "data"),
    Input("store-categorias-version", "data"),
    State("inp-categoria", "value"),
)
def actualizar_categorias(tipo, cat_edicion, _version, cat_actual):
    # Si la app arranca sin tipo seleccionado, usamos Egreso por defecto
    if not tipo:
        tipo = "Egreso"

    cats = list(categorias().get(tipo, []))

    # Al cargar una transacción para editar hay que respetar su categoría
    # original: antes el cambio de "Tipo" la reseteaba siempre a la primera de
    # la lista, de modo que al guardar se reclasificaba el movimiento sin avisar.
    disparadores = [t["prop_id"] for t in (callback_context.triggered or [])]
    if cat_edicion and any("store-categoria-edicion" in d for d in disparadores):
        cat = cat_edicion.get("categoria")
        if cat:
            if cat not in cats:
                cats.append(cat)  # categoría antigua que ya no está en la lista
            return [{"label": c, "value": c} for c in cats], cat

    opts = [{"label": c, "value": c} for c in cats]

    # Si lo que disparó esto fue editar las categorías, no se pierde lo que
    # hubiera elegido a medias: solo se refresca la lista.
    if (any("store-categorias-version" in d for d in disparadores)
            and cat_actual in cats):
        return opts, cat_actual

    return opts, (cats[0] if cats else None)


# ── 4. Cuentas disponibles ────────────────────────────────────────────────────

@app.callback(
    Output("inp-cuenta", "options"),
    Input("store-cuentas", "data"),
)
def actualizar_cuentas(cuentas_data):
    if not cuentas_data:
        return []
    return [{"label": c["Nombre_Cuenta"], "value": c["Nombre_Cuenta"]} for c in cuentas_data]


TIPO_TARJETA = "Tarjeta de Crédito"
CATEGORIA_PAGO_TC = "Pago TC"


def _opciones_de(cuentas: list) -> list:
    return [{"label": c["Nombre_Cuenta"], "value": c["Nombre_Cuenta"]}
            for c in cuentas]


@app.callback(
    Output("campo-subcategoria", "style"),
    Output("campo-destino", "style"),
    Output("inp-destino", "options"),
    Output("inp-destino", "placeholder"),
    Input("inp-tipo", "value"),
    Input("inp-categoria", "value"),
    Input("inp-cuenta", "value"),
    Input("store-cuentas", "data"),
)
def alternar_campo_destino(tipo, categoria, origen, cuentas_data):
    """
    En las transferencias, el destino se elige de una lista; en lo demás, la
    subcategoría sigue siendo texto libre.

    De la lista se quita la cuenta de origen: transferirse dinero a uno mismo
    no es una transferencia, y ofrecerlo solo invita a equivocarse. Y si la
    categoría es «Pago TC», se quedan solo las tarjetas: un pago de tarjeta no
    puede acabar en la cuenta de ahorro.
    """
    oculto, visible = {"display": "none"}, {}
    generico = "¿A qué cuenta entra el dinero?"

    if tipo != "Transferencia":
        return visible, oculto, [], generico

    cuentas = [c for c in (cuentas_data or [])
               if c.get("Nombre_Cuenta") and c.get("Nombre_Cuenta") != origen]

    if categoria == CATEGORIA_PAGO_TC:
        tarjetas = [c for c in cuentas if c.get("Tipo_Cuenta") == TIPO_TARJETA]
        # Si no hay ninguna (hoja a medio configurar), se ofrecen todas: mejor
        # eso que un desplegable vacío con el que no se puede guardar nada.
        if tarjetas:
            return oculto, visible, _opciones_de(tarjetas), "¿Qué tarjeta estás pagando?"

    return oculto, visible, _opciones_de(cuentas), generico
def filtrar_fechas_locales(periodo):
    """Rango de un período con nombre (ciclo, trimestre, año, todo), con la
    misma forma que el del navegador de ciclos."""
    if not periodo: periodo = "mes_actual"
    inicio, fin = obtener_fechas_filtro(periodo)
    return {"inicio": inicio, "fin": fin, "periodo": periodo,
            "etiquetas": etiquetas_ciclos_rango(inicio, fin)}


# ── Ciclo que se mira: ‹ nov 2026 › ──────────────────────────────────────────

CICLOS_TENDENCIA = 6   # cuántos ciclos enseñan las barras de Estadísticas


def rango_de_ciclo(desplazamiento) -> dict:
    """El rango del ciclo `desplazamiento` posiciones antes o después del
    actual, con la misma forma que usan los KPIs, los gráficos y el semáforo.
    """
    n = int(desplazamiento or 0)
    ini = desplazar_ciclos(inicio_ciclo(), n)
    return {"inicio": ini.isoformat(), "fin": fin_ciclo(ini).isoformat(),
            "periodo": "mes_actual" if n == 0 else "ciclo",
            "etiquetas": [f"{ini.month:02d}-{ini.year}"]}


def rango_tendencia(desplazamiento) -> dict:
    """Los CICLOS_TENDENCIA ciclos que terminan en el elegido."""
    fin = date.fromisoformat(rango_de_ciclo(desplazamiento)["fin"])
    ini = desplazar_ciclos(inicio_ciclo(fin), 1 - CICLOS_TENDENCIA)
    return {"inicio": ini.isoformat(), "fin": fin.isoformat(), "periodo": "ciclo",
            "etiquetas": etiquetas_ciclos_rango(ini.isoformat(), fin.isoformat())}


def etiqueta_navegador(rango: dict) -> list:
    ini = date.fromisoformat(rango["inicio"])
    fin = date.fromisoformat(rango["fin"])
    return [html.Strong(ciclo_es(ini).capitalize()),
            html.Small(f"{ini.day} {MESES_ABREV[ini.month - 1]} – "
                       f"{fin.day} {MESES_ABREV[fin.month - 1]}", className="tenue")]


@app.callback(
    Output("store-ciclo", "data"),
    Input("nav-ant-mov", "n_clicks"),
    Input("nav-sig-mov", "n_clicks"),
    Input("nav-ant-est", "n_clicks"),
    Input("nav-sig-est", "n_clicks"),
    State("store-ciclo", "data"),
    prevent_initial_call=True,
)
def mover_ciclo(_a, _b, _c, _d, actual):
    disparo = callback_context.triggered_id or ""
    paso = -1 if disparo.startswith("nav-ant") else 1
    return int(actual or 0) + paso


@app.callback(
    Output("store-rango-fechas", "data"),
    Output("store-rango-tendencia", "data"),
    Output("nav-etq-mov", "children"),
    Output("nav-etq-est", "children"),
    Input("store-ciclo", "data"),
)
def fijar_ciclo(desplazamiento):
    rango = rango_de_ciclo(desplazamiento)
    etiqueta = etiqueta_navegador(rango)
    return rango, rango_tendencia(desplazamiento), etiqueta, etiqueta


# ── 5. Guardar transacción (Insertar o Actualizar) ────────────────────────────

@app.callback(
    # Este callback declaraba 4 salidas pero varias ramas devolvían 9 valores,
    # de modo que cualquier error de validación rompía el guardado con un 500.
    Output("alerta-formulario", "children"),
    Output("alerta-formulario", "color"),
    Output("alerta-formulario", "is_open"),
    Output("intervalo-refresh", "n_intervals"),
    Output("store-id-edicion", "data"),
    Output("btn-guardar", "children"),
    Output("inp-subcategoria", "value"),
    Output("inp-detalle", "value"),
    Output("inp-monto", "value"),
    Output("inp-destino", "value"),
    Input("btn-guardar", "n_clicks"),
    State("inp-fecha", "value"),
    State("inp-responsable", "value"),
    State("inp-tipo", "value"),
    State("inp-categoria", "value"),
    State("inp-subcategoria", "value"),
    State("inp-destino", "value"),
    State("inp-cuenta", "value"),
    State("inp-detalle", "value"),
    State("inp-monto", "value"),
    State("store-id-edicion", "data"),
    State("intervalo-refresh", "n_intervals"),
    State("store-cuentas", "data"),
    prevent_initial_call=True,
)
def guardar_transaccion(n_clicks, fecha, responsable, tipo, categoria,
                        subcategoria, destino, cuenta, detalle, monto,
                        id_edicion, n_intervals, cuentas_data):
    sin_cambios = (no_update,) * 10

    if not n_clicks:
        return sin_cambios

    # En una transferencia el destino viaja en Subcategoria, que es donde lo
    # busca el cálculo de saldos. Lo elige el desplegable, no se teclea.
    es_transferencia = tipo == "Transferencia"
    if es_transferencia:
        subcategoria = destino or ""

    # Validaciones
    errores = []
    if not fecha:        errores.append("Fecha requerida.")
    if not responsable:  errores.append("Responsable requerido.")
    if not tipo:         errores.append("Tipo requerido.")
    if not categoria:    errores.append("Categoría requerida.")
    if not cuenta:       errores.append("Cuenta/Tarjeta requerida.")
    try:
        monto_val = float(monto)
    except (TypeError, ValueError):
        monto_val = 0.0
    if monto_val <= 0:
        errores.append("Monto debe ser mayor a 0.")

    # Sin destino, una transferencia solo descuenta del origen y deja la cuenta
    # que recibe el dinero intacta. Antes se guardaba así, en silencio, y un
    # pago a la tarjeta no bajaba la deuda sin que nadie se enterara.
    if es_transferencia and not subcategoria:
        errores.append("Cuenta destino requerida: sin ella el pago sale de la "
                       "cuenta de origen pero no entra en ninguna parte.")

    # El desplegable ya filtra, pero no basta: si se elige el destino y después
    # se cambia la categoría, el valor elegido se queda puesto aunque ya no
    # esté en la lista. Se comprueba aquí, que es donde no hay escapatoria.
    tipos_de_cuenta = {c.get("Nombre_Cuenta"): c.get("Tipo_Cuenta")
                       for c in (cuentas_data or [])}
    if es_transferencia and subcategoria and tipos_de_cuenta:
        tipo_destino = tipos_de_cuenta.get(subcategoria)
        if tipo_destino is None:
            errores.append(f"«{subcategoria}» no es ninguna de tus cuentas, así "
                           "que el saldo destino no se actualizaría.")
        elif categoria == CATEGORIA_PAGO_TC and tipo_destino != TIPO_TARJETA:
            errores.append(f"«{subcategoria}» no es una tarjeta de crédito: un "
                           "pago de tarjeta tiene que ir a una tarjeta.")

    def error(msg):
        return (msg, "danger", True) + (no_update,) * 7

    if errores:
        return error(" | ".join(errores))

    datos = {
        "Fecha":        fecha,
        "Responsable":  responsable,
        "Tipo":         tipo,
        "Categoria":    categoria,
        "Subcategoria": subcategoria or "",
        "Cuenta_Origen": cuenta,
        "Detalle":      detalle or "",
        "Monto":        monto_val,
    }

    try:
        if id_edicion:
            exito = db.actualizar_transaccion(id_edicion, datos)
            msg = (f"✅ Transacción {id_edicion} actualizada." if exito
                   else "❌ Error al actualizar.")
        else:
            exito = db.insertar_transaccion(datos)
            msg = ("✅ Transacción guardada exitosamente." if exito
                   else "❌ Error al guardar.")

        if not exito:
            return error(msg)

        if not id_edicion:
            # Solo las altas avisan al grupo; una edición no es un gasto nuevo.
            # El aviso va en segundo plano y nunca lanza: si Telegram falla, la
            # transacción ya está guardada y eso es lo que importa.
            avisos.notificar_transaccion(datos)

        # Al guardar con éxito se limpia el formulario y se sale del modo
        # edición. Antes el ID de edición quedaba fijo, así que el siguiente
        # "Guardar" sobrescribía la transacción recién editada en vez de crear
        # una nueva.
        return (msg, "success", True, (n_intervals or 0) + 1,
                None, BTN_GUARDAR_TXT, "", "", None, None)

    except Exception as e:
        logger.exception("Error inesperado al guardar la transacción")
        return error(f"❌ Error inesperado: {e}")


# ── 5b. Leer una factura y rellenar el formulario ────────────────────────────

@app.callback(
    Output("alerta-factura", "children"),
    Output("inp-fecha", "value", allow_duplicate=True),
    Output("inp-monto", "value", allow_duplicate=True),
    Output("inp-detalle", "value", allow_duplicate=True),
    Output("inp-subcategoria", "value", allow_duplicate=True),
    Output("store-categoria-edicion", "data", allow_duplicate=True),
    Input("subir-factura", "contents"),
    State("subir-factura", "filename"),
    State("inp-tipo", "value"),
    prevent_initial_call=True,
)
def leer_factura(contenido, nombre, tipo):
    """
    Extrae los datos de la factura y los deja en el formulario para revisarlos.

    NO guarda nada: el usuario revisa y pulsa «Guardar». Los campos que la
    factura no traiga se dejan como estaban (no_update), para no borrar lo que
    ya hubiera escrito a mano.
    """
    sin_cambios = (no_update,) * 5
    if not contenido:
        return (no_update,) + sin_cambios

    try:
        cabecera, payload = contenido.split(",", 1)
        media_type = cabecera.split(";")[0].removeprefix("data:") or ""
        datos = base64.b64decode(payload)
    except Exception:
        logger.exception("No se pudo decodificar el archivo subido")
        return (_aviso_factura("danger", "No se pudo leer el archivo subido."),) + sin_cambios

    cats = categorias()
    permitidas = cats.get(tipo or "Egreso") or cats["Egreso"]
    resultado = facturas.extraer_factura(datos, media_type, permitidas)

    if not resultado.get("ok"):
        return (_aviso_factura("danger", resultado.get("error", "Error desconocido."),
                               nombre),) + sin_cambios

    d = resultado["datos"]
    # Solo se rellena lo que la factura realmente contiene.
    detalle = d["comercio"] or no_update
    cat_store = ({"categoria": d["categoria"], "n": f"factura-{nombre}"}
                 if d["categoria"] else no_update)

    resumen = []
    if d["comercio"]:     resumen.append(("Comercio", d["comercio"]))
    if d["fecha"]:        resumen.append(("Fecha", d["fecha"]))
    if d["total"]:        resumen.append(("Total", marca.moneda(d["total"])))
    if d["categoria"]:    resumen.append(("Categoría", d["categoria"]))
    if d["subcategoria"]: resumen.append(("Subcategoría", d["subcategoria"]))

    faltantes = [n for n, v in [("fecha", d["fecha"]), ("monto", d["total"])] if not v]

    return (
        _aviso_factura("success" if not faltantes else "warning", None, nombre,
                       resumen, resultado["motor"], d["confianza"], faltantes),
        d["fecha"] or no_update,
        d["total"] or no_update,
        detalle,
        d["subcategoria"] or no_update,
        cat_store,
    )


def _aviso_factura(color, error=None, nombre=None, resumen=None,
                   motor=None, confianza=None, faltantes=None):
    """Tarjeta con lo que se extrajo de la factura (o con el error)."""
    if error:
        return dbc.Alert([html.I(className="fas fa-triangle-exclamation me-2"),
                          html.Strong(f"{nombre}: " if nombre else ""), error],
                         color=color, dismissable=True, className="mb-3")

    color_conf = {"alta": "success", "media": "warning", "baja": "danger"}[confianza]
    cuerpo = [
        html.Div([
            html.I(className="fas fa-receipt me-2"),
            html.Strong("Datos leídos de la factura"),
            dbc.Badge(f"{motor} · confianza {confianza}", color=color_conf,
                      className="ms-2"),
        ], className="mb-2"),
        html.Ul([html.Li([html.Strong(f"{k}: "), v]) for k, v in resumen],
                className="mb-2 small"),
    ]
    if faltantes:
        cuerpo.append(html.Div(
            [html.I(className="fas fa-pen me-2"),
             f"No se pudo leer: {', '.join(faltantes)}. Complétalo abajo."],
            className="small fw-bold"))
    cuerpo.append(html.Div("Revisa los datos y pulsa «Guardar Transacción».",
                           className="small text-muted"))
    return dbc.Alert(cuerpo, color=color, dismissable=True, className="mb-3")


# ── 6. Movimientos: el ciclo día a día ───────────────────────────────────────

def _df_movimientos(txs) -> pd.DataFrame:
    """Las transacciones del store, con el monto numérico y la fecha en ISO."""
    df = pd.DataFrame(txs or [])
    if df.empty or "Fecha" not in df.columns:
        return pd.DataFrame(columns=COLS_MOVIMIENTO)
    for c in COLS_MOVIMIENTO:
        if c not in df.columns:
            df[c] = ""
    df["Fecha"] = df["Fecha"].astype(str).str[:10]
    df["Monto"] = pd.to_numeric(df["Monto"], errors="coerce").fillna(0.0)
    return df


COLS_MOVIMIENTO = ["ID_Tx", "Fecha", "Responsable", "Tipo", "Categoria",
                   "Subcategoria", "Cuenta_Origen", "Detalle", "Monto"]


def clase_movimiento(tx: dict, tipos: dict) -> str:
    """'ingreso', 'gasto' o 'transferencia', según cuenta en el ciclo.

    Un pago de tarjeta o de préstamo es una transferencia, pero sale del
    ciclo igual que un gasto: el presupuesto, el pastel y los KPIs ya lo
    cuentan así, y la lista no puede sumar otra cosa.
    """
    if tx.get("Tipo") == "Ingreso":
        return "ingreso"
    if tx.get("Tipo") == "Egreso" or (tipos and es_pago_de_deuda(tx, tipos)):
        return "gasto"
    return "transferencia"


def totales_movimientos(filas: list, tipos: dict) -> tuple:
    """(ingresos, gastos) de una lista de transacciones."""
    ingresos = gastos = 0.0
    for tx in filas:
        clase = clase_movimiento(tx, tipos)
        if clase == "ingreso":
            ingresos += tx["Monto"]
        elif clase == "gasto":
            gastos += tx["Monto"]
    return ingresos, gastos


def _cifra(valor, clase) -> html.Span:
    return html.Span(_rd(valor), className=f"cifra cifra-{clase}")


def fila_movimiento(tx: dict, tipos: dict, lista: str) -> html.Button:
    """Un movimiento: categoría, detalle y cuenta, y el monto a la derecha."""
    clase = clase_movimiento(tx, tipos)
    cuenta = str(tx.get("Cuenta_Origen") or "")
    if tx.get("Tipo") == "Transferencia" and tx.get("Subcategoria"):
        cuenta = f"{cuenta} → {tx['Subcategoria']}"
    detalle = str(tx.get("Detalle") or "").strip()
    sub = str(tx.get("Subcategoria") or "").strip()
    if tx.get("Tipo") != "Transferencia" and sub:
        detalle = f"{detalle} · {sub}" if detalle else sub
    quien = str(tx.get("Responsable") or "")
    return html.Button([
        html.Span(tx.get("Categoria") or tx.get("Tipo") or "—", className="mov-categoria"),
        html.Span([
            html.Span(detalle or tx.get("Categoria") or "—", className="mov-detalle"),
            html.Span(" · ".join(x for x in (cuenta, quien) if x), className="mov-cuenta"),
        ], className="mov-centro"),
        _cifra(tx["Monto"], clase),
    ], id={"type": "mov", "lista": lista, "id": str(tx.get("ID_Tx", ""))},
        type="button", n_clicks=0, className="mov", title="Toca para editar")


def lista_por_dia(df: pd.DataFrame, tipos: dict, lista: str, vacio: str):
    """Los movimientos agrupados por día, del más reciente al más antiguo."""
    if df.empty:
        return html.P(vacio, className="tenue vacio")
    # Dentro de un día, lo último registrado arriba (orden inverso de la hoja).
    df = df.iloc[::-1].sort_values("Fecha", ascending=False, kind="stable")
    grupos = []
    for fecha, grupo in df.groupby("Fecha", sort=False):
        filas = grupo.to_dict("records")
        ingresos, gastos = totales_movimientos(filas, tipos)
        try:
            d = date.fromisoformat(fecha)
            dia, semana = str(d.day), DIAS_SEMANA[d.weekday()]
            mes = f"{MESES_ABREV[d.month - 1]} {d.year}"
        except ValueError:          # fecha ilegible tecleada en la hoja
            dia, semana, mes = "?", "", fecha
        grupos.append(html.Section([
            html.Div([
                html.Span(dia, className="dia-numero"),
                html.Span(semana, className="dia-semana"),
                html.Span(mes, className="dia-mes tenue"),
                html.Span([_cifra(ingresos, "ingreso") if ingresos else None,
                           _cifra(gastos, "gasto") if gastos else None],
                          className="dia-totales"),
            ], className="dia-cabecera"),
            html.Div([fila_movimiento(tx, tipos, lista) for tx in filas],
                     className="dia-filas"),
        ], className="dia", id=f"dia-{lista}-{fecha}"))
    return grupos


def _filtrar(df, filtro_tipo, filtro_resp, busqueda):
    if filtro_tipo:
        df = df[df["Tipo"] == filtro_tipo]
    if filtro_resp:
        df = df[df["Responsable"] == filtro_resp]
    if busqueda and busqueda.strip() and not df.empty:
        texto = busqueda.strip().lower()
        mask = df.astype(str).apply(
            lambda col: col.str.lower().str.contains(texto, regex=False)
        ).any(axis=1)
        df = df[mask]
    return df


def _del_ciclo(df, rango):
    inicio, fin = rango_o_defecto(rango)
    return df[(df["Fecha"] >= inicio) & (df["Fecha"] <= fin)]


@app.callback(
    Output("lista-movimientos", "children"),
    Output("resumen-ciclo", "children"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
    Input("filtro-tipo", "value"),
    Input("filtro-responsable", "value"),
    Input("filtro-busqueda", "value"),
)
def pintar_movimientos(txs, rango, cuentas_data, filtro_tipo, filtro_resp, busqueda):
    """La lista del ciclo y, encima, lo que entró, lo que salió y el saldo.

    Con algo escrito en el buscador se busca en todos los ciclos: lo que se
    busca casi nunca es del ciclo que se está mirando.
    """
    df = _df_movimientos(txs)
    tipos = mapa_tipos_cuenta(cuentas_data)
    del_ciclo = _del_ciclo(df, rango)

    ingresos, gastos = totales_movimientos(del_ciclo.to_dict("records"), tipos)
    resumen = [
        html.Div([html.Small("Ingresos"), _cifra(ingresos, "ingreso")], className="resumen-dato"),
        html.Div([html.Small("Gastos"), _cifra(gastos, "gasto")], className="resumen-dato"),
        html.Div([html.Small("Saldo"), html.Span(_rd_signo(ingresos - gastos), className="cifra")],
                 className="resumen-dato"),
    ]

    buscando = bool(busqueda and busqueda.strip())
    base = df if buscando else del_ciclo
    filtrado = _filtrar(base, filtro_tipo, filtro_resp, busqueda)
    vacio = ("Nada coincide con la búsqueda." if buscando or filtro_tipo or filtro_resp
             else "No hay movimientos en este ciclo. Toca + para registrar uno.")
    lista = lista_por_dia(filtrado, tipos, "dia", vacio)
    if buscando:
        lista = [html.P(f"{len(filtrado)} resultado(s) en todos los ciclos",
                        className="tenue mb-2")] + (lista if isinstance(lista, list) else [lista])
    return lista, resumen


@app.callback(
    Output("modo-diario", "style"),
    Output("modo-calendario", "style"),
    Input("mov-modo", "value"),
)
def alternar_modo(modo):
    oculto, visible = {"display": "none"}, {}
    return (oculto, visible) if modo == "calendario" else (visible, oculto)


@app.callback(
    Output("calendario", "children"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
    Input("store-dia-calendario", "data"),
)
def pintar_calendario(txs, rango, cuentas_data, dia_elegido):
    """Los días del ciclo en semanas de lunes a domingo, con lo de cada día."""
    inicio, fin = (date.fromisoformat(f) for f in rango_o_defecto(rango))
    df = _del_ciclo(_df_movimientos(txs), rango)
    tipos = mapa_tipos_cuenta(cuentas_data)
    por_dia = {f: totales_movimientos(g.to_dict("records"), tipos)
               for f, g in df.groupby("Fecha")} if not df.empty else {}
    hoy = date.today()

    celdas = [html.Div(d, className="cal-semana") for d in DIAS_SEMANA]
    celdas += [html.Div(className="cal-vacia")] * inicio.weekday()
    d = inicio
    while d <= fin:
        iso = d.isoformat()
        ingresos, gastos = por_dia.get(iso, (0.0, 0.0))
        clases = ["cal-dia"]
        if d == hoy:
            clases.append("hoy")
        if iso == dia_elegido:
            clases.append("elegido")
        if d.weekday() >= 5:
            clases.append("finde")
        celdas.append(html.Button([
            html.Span(str(d.day), className="cal-numero"),
            html.Span(_rd_corto_sin(ingresos), className="cifra-ingreso") if ingresos else None,
            html.Span(_rd_corto_sin(gastos), className="cifra-gasto") if gastos else None,
        ], id={"type": "cal-dia", "fecha": iso}, type="button", n_clicks=0,
            className=" ".join(clases)))
        d += timedelta(days=1)
    return html.Div(celdas, className="cal-rejilla")


def _rd_corto_sin(v) -> str:
    """La cifra del calendario, sin moneda: en una celda no cabe."""
    return _rd_corto(v).replace(f"{marca.MONEDA} ", "")


@app.callback(
    Output("store-dia-calendario", "data"),
    Input({"type": "cal-dia", "fecha": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def elegir_dia(_clics):
    # Al repintar el calendario cada celda vuelve con n_clicks=0: eso no es
    # un toque y no puede cambiar el día elegido.
    if not (callback_context.triggered and callback_context.triggered[0].get("value")):
        return no_update
    return callback_context.triggered_id["fecha"]


@app.callback(
    Output("detalle-dia", "children"),
    Input("store-dia-calendario", "data"),
    Input("store-transacciones", "data"),
    Input("store-cuentas", "data"),
)
def detalle_dia(fecha, txs, cuentas_data):
    if not fecha:
        return html.P("Toca un día para ver sus movimientos.", className="tenue vacio")
    df = _df_movimientos(txs)
    return lista_por_dia(df[df["Fecha"] == fecha], mapa_tipos_cuenta(cuentas_data),
                         "cal", f"El {fecha_es(fecha)} no hay movimientos.")


# ── 7. Editar: tocar un movimiento lo abre en el formulario ──────────────────

@app.callback(
    Output("inp-fecha", "value"),
    Output("inp-responsable", "value"),
    Output("inp-tipo", "value"),
    Output("inp-cuenta", "value"),
    # allow_duplicate: estas salidas también las escribe `guardar_transaccion`.
    Output("inp-subcategoria", "value", allow_duplicate=True),
    # El mismo valor va a los dos campos: solo uno está a la vista según el
    # Tipo, y el desplegable ignora un valor que no esté entre sus opciones.
    Output("inp-destino", "value", allow_duplicate=True),
    Output("inp-detalle", "value", allow_duplicate=True),
    Output("inp-monto", "value", allow_duplicate=True),
    Output("store-id-edicion", "data", allow_duplicate=True),
    Output("btn-guardar", "children", allow_duplicate=True),
    # La categoría viaja por un store para que `actualizar_categorias` la
    # respete después de recalcular la lista según el Tipo.
    Output("store-categoria-edicion", "data"),
    Output("hoja-cuenta", "is_open", allow_duplicate=True),
    Input({"type": "mov", "lista": ALL, "id": ALL}, "n_clicks"),
    State("store-transacciones", "data"),
    prevent_initial_call=True,
)
def cargar_edicion(_clics, txs):
    sin_cambios = (no_update,) * 12
    disparo = callback_context.triggered_id
    # Una lista recién pintada trae n_clicks=0 en cada fila: no es un toque.
    clics = (callback_context.triggered or [{}])[0].get("value")
    if not disparo or not clics:
        return sin_cambios

    fila = next((t for t in txs or [] if str(t.get("ID_Tx", "")) == disparo["id"]), None)
    if fila is None:   # la lista pudo refrescarse entre medias
        return sin_cambios

    try:
        monto_val = float(str(fila.get("Monto", 0)).replace(",", ""))
    except (TypeError, ValueError):
        monto_val = 0

    return (
        str(fila.get("Fecha", ""))[:10],
        fila.get("Responsable", ""),
        fila.get("Tipo", ""),
        fila.get("Cuenta_Origen", ""),
        fila.get("Subcategoria", ""),
        fila.get("Subcategoria", ""),   # el desplegable de destino
        fila.get("Detalle", ""),
        monto_val,
        fila.get("ID_Tx", ""),
        BTN_ACTUALIZAR_TXT,
        # n_clicks hace que el dato cambie aunque se edite dos veces la misma fila.
        {"categoria": fila.get("Categoria", ""), "n": clics},
        False,
    )


@app.callback(
    Output("titulo-formulario", "children"),
    Output("btn-eliminar", "style"),
    Input("store-id-edicion", "data"),
)
def modo_formulario(id_edicion):
    if id_edicion:
        return f"Editar transacción {id_edicion}", {}
    return "Nueva transacción", {"display": "none"}


@app.callback(
    Output("store-id-edicion", "data", allow_duplicate=True),
    Output("btn-guardar", "children", allow_duplicate=True),
    Output("inp-subcategoria", "value", allow_duplicate=True),
    Output("inp-destino", "value", allow_duplicate=True),
    Output("inp-detalle", "value", allow_duplicate=True),
    Output("inp-monto", "value", allow_duplicate=True),
    Output("inp-fecha", "value", allow_duplicate=True),
    Output("alerta-formulario", "is_open", allow_duplicate=True),
    Input("btn-nuevo", "n_clicks"),
    State("store-id-edicion", "data"),
    prevent_initial_call=True,
)
def formulario_nuevo(_n, id_edicion):
    """El «+» siempre abre el formulario en blanco.

    Sin esto, tocar un movimiento, volver y pulsar «+» dejaba el formulario
    en modo edición, y el siguiente «Guardar» sobrescribía aquel movimiento.
    Si no se estaba editando, se respeta lo que hubiera a medio escribir.
    """
    if not id_edicion:
        return (no_update,) * 7 + (False,)
    return (None, BTN_GUARDAR_TXT, "", None, "", None,
            date.today().isoformat(), False)


# ── 8. Eliminar desde el formulario ───────────────────────────────────────────

# El aviso de resultado se emite aquí mismo, y solo si el borrado salió bien:
# antes un callback aparte anunciaba "eliminada" por el simple hecho de pulsar
# Confirmar. Además se refrescan los datos, para que la fila desaparezca ya.
@app.callback(
    Output("modal-eliminar", "is_open"),
    Output("store-id-a-eliminar", "data"),
    Output("alerta-tabla", "children"),
    Output("alerta-tabla", "is_open"),
    Output("alerta-tabla", "color"),
    Output("store-id-edicion", "data", allow_duplicate=True),
    Output("btn-guardar", "children", allow_duplicate=True),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-eliminar", "n_clicks"),
    Input("btn-cancelar-eliminar", "n_clicks"),
    Input("btn-confirmar-eliminar", "n_clicks"),
    State("store-id-edicion", "data"),
    State("store-id-a-eliminar", "data"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def manejar_modal_eliminar(n_elim, n_cancel, n_confirm, id_edicion,
                           id_a_eliminar, n_intervals):
    cerrar = (False, None) + (no_update,) * 6
    disparo = callback_context.triggered_id
    if not disparo:
        return cerrar

    if disparo == "btn-eliminar":
        if id_edicion:
            return (True, id_edicion) + (no_update,) * 6
        return cerrar

    if disparo == "btn-confirmar-eliminar" and id_a_eliminar:
        try:
            exito = db.eliminar_transaccion(id_a_eliminar)
        except Exception:
            logger.exception("Error al eliminar la transacción")
            exito = False

        if exito:
            return (False, None, f"✅ Transacción {id_a_eliminar} eliminada.",
                    True, "success", None, BTN_GUARDAR_TXT, (n_intervals or 0) + 1)
        return (False, None,
                f"❌ No se pudo eliminar la transacción {id_a_eliminar}.",
                True, "danger", no_update, no_update, no_update)

    return cerrar


# Tras guardar o eliminar con éxito se vuelve a la lista, como en las apps de
# gastos: el movimiento nuevo (o el hueco del borrado) ya se ve ahí. Si algo
# falla, se queda en el formulario con el aviso a la vista.
app.clientside_callback(
    """
    function (color_form, color_lista) {
        var ctx = dash_clientside.callback_context;
        var disparo = ((ctx.triggered || [])[0] || {}).prop_id || "";
        var ok = disparo.indexOf("alerta-formulario") === 0 ? color_form : color_lista;
        if (ok === "success" && window.jjIr) { window.jjIr("movimientos"); }
        return dash_clientside.no_update;
    }
    """,
    Output("salto-vista", "children"),
    Input("alerta-formulario", "color"),
    Input("alerta-tabla", "color"),
    prevent_initial_call=True,
)


# ── 11. Gráfico Ingresos vs. Egresos ─────────────────────────────────────────

@app.callback(
    Output("grafico-ing-vs-egr", "figure"),
    Input("store-transacciones", "data"),
    # Las barras comparan ciclos: miran los seis que acaban en el elegido.
    Input("store-rango-tendencia", "data"),
    Input("store-cuentas", "data"),
    Input("store-tema", "data"),
)
def actualizar_grafico_mensual(txs, rango, cuentas_data=None, tema=None):
    paleta = tema_de(tema)
    fig = go.Figure()
    fig.update_layout(_layout_base("Sin datos en el período seleccionado", tema))

    if not txs:
        return fig

    try:
        df = df_tx_periodo(txs, rango)
        if df.empty or not {"Fecha", "Tipo", "Monto"}.issubset(df.columns):
            return fig

        # Se agrupa por CICLO financiero (14 → 13), no por mes natural, para
        # que las barras cuadren con el resto del dashboard.
        df["CicloIni"] = df["Fecha"].astype(str).map(inicio_ciclo)
        df = df[df["CicloIni"].notna()]

        # Los pagos de deuda cuentan como Egreso de su ciclo: el donut y el
        # KPI ya los suman, y estas barras no pueden contar otra cosa.
        tipos = mapa_tipos_cuenta(cuentas_data)
        if tipos and not df.empty:
            es_pago = df.apply(lambda tx: es_pago_de_deuda(tx, tipos), axis=1)
            df.loc[es_pago, "Tipo"] = "Egreso"

        pivot = df[df["Tipo"].isin(["Ingreso", "Egreso"])].groupby(
            ["CicloIni", "Tipo"]
        )["Monto"].sum().reset_index()

        if pivot.empty:
            return fig

        pivot = pivot.sort_values("CicloIni")
        pivot["Mes"] = pivot["CicloIni"].map(ciclo_es)
        orden_meses = list(dict.fromkeys(pivot["Mes"]))

        fig = go.Figure()
        colores_bar = {"Ingreso": paleta["ingreso"], "Egreso": paleta["egreso"]}

        for tipo in ["Ingreso", "Egreso"]:
            df_tipo = pivot[pivot["Tipo"] == tipo]
            fig.add_trace(go.Bar(
                x=df_tipo["Mes"],
                y=df_tipo["Monto"],
                name=tipo,
                marker_color=colores_bar[tipo],
                text=df_tipo["Monto"].apply(lambda x: f"${x:,.0f}"),
                textposition="auto",
            ))

        layout = _layout_base(tema=tema)
        layout["xaxis"] = dict(layout["xaxis"], title="Ciclo",
                               categoryorder="array", categoryarray=orden_meses)
        layout["yaxis"] = dict(layout["yaxis"], title=f"Monto ({marca.MONEDA})")
        fig.update_layout(
            **layout,
            barmode="group",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        return fig
    except Exception as e:
        logger.error(f"Error en gráfico mensual: {e}")
        return fig


# ── 12. Estadísticas: el pastel y sus categorías ─────────────────────────────

def montos_por_categoria(txs, rango, cuentas_data=None, tipo="Egreso") -> pd.DataFrame:
    """Categoria → Monto del período, de mayor a menor.

    En los gastos van también los pagos de deuda (transferencias a tarjetas o
    préstamos), en la categoría que usa el semáforo: son gasto del ciclo.
    """
    df = df_tx_periodo(txs, rango)
    if df.empty or not {"Tipo", "Monto", "Categoria"}.issubset(df.columns):
        return pd.DataFrame(columns=["Categoria", "Monto"])
    por_cat = (df[df["Tipo"] == tipo]
               .groupby("Categoria")["Monto"].sum().reset_index())
    if tipo == "Egreso":
        pagos = pagos_a_deudas(df, cuentas_data)
        if pagos > 0:
            fila = pd.DataFrame([{"Categoria": CATEGORIA_DEUDAS, "Monto": pagos}])
            por_cat = (pd.concat([por_cat, fila], ignore_index=True)
                       .groupby("Categoria", as_index=False)["Monto"].sum())
    por_cat = por_cat[por_cat["Monto"] > 0]
    return por_cat.sort_values("Monto", ascending=False, kind="stable").reset_index(drop=True)


def _color_serie(paleta, i) -> str:
    # La serie se repite en ciclo: con más categorías que colores, Plotly
    # pintaría las sobrantes con su paleta por defecto, ajena al tema.
    return paleta["serie"][i % len(paleta["serie"])]


@app.callback(
    Output("grafico-donut", "figure"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
    Input("store-tema", "data"),
    Input("stats-tipo", "value"),
)
def actualizar_donut(txs, rango, cuentas_data=None, tema=None, tipo="Egreso"):
    tipo = tipo or "Egreso"
    paleta = tema_de(tema)
    nombre = "gastos" if tipo == "Egreso" else "ingresos"
    fig = go.Figure()
    fig.update_layout(_layout_base(f"Sin {nombre} en este ciclo", tema))

    try:
        por_cat = montos_por_categoria(txs, rango, cuentas_data, tipo)
        if por_cat.empty:
            return fig

        # Ya vienen ordenadas: sort=False para que el color i de la lista de
        # abajo sea el mismo que el de su porción.
        fig = go.Figure(go.Pie(
            labels=por_cat["Categoria"],
            values=por_cat["Monto"],
            hole=0.55,
            sort=False,
            direction="clockwise",
            marker=dict(colors=[_color_serie(paleta, i) for i in range(len(por_cat))]),
            textinfo="percent",
            hovertemplate=("<b>%{label}</b><br>" + marca.MONEDA +
                           " %{value:,.2f}<br>%{percent}<extra></extra>"),
        ))
        fig.update_layout(
            **_layout_base(tema=tema),
            annotations=[dict(
                text=(f"<b>{_rd_corto(por_cat['Monto'].sum())}</b><br>"
                      f"<span style='font-size:11px'>{etiqueta_periodo_corta(rango)}</span>"),
                x=0.5, y=0.5, font_size=14,
                showarrow=False, font_color=paleta["texto"]
            )],
            showlegend=False,
        )
        return fig
    except Exception as e:
        logger.error(f"Error en donut: {e}")
        return fig


@app.callback(
    Output("lista-stats", "children"),
    Output("titulo-donut", "children"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
    Input("store-tema", "data"),
    Input("stats-tipo", "value"),
)
def actualizar_lista_stats(txs, rango, cuentas_data, tema, tipo):
    """Las categorías del pastel, con su %, su monto y su color."""
    tipo = tipo or "Egreso"
    titulo = "Gastos por categoría" if tipo == "Egreso" else "Ingresos por categoría"
    paleta = tema_de(tema)
    por_cat = montos_por_categoria(txs, rango, cuentas_data, tipo)
    if por_cat.empty:
        return None, titulo
    total = por_cat["Monto"].sum()
    filas = []
    for i, fila in por_cat.iterrows():
        pct = fila["Monto"] / total * 100
        filas.append(html.Div([
            html.Span(f"{pct:.0f}%", className="stats-pct",
                      style={"--stats-color": _color_serie(paleta, i)}),
            html.Span(fila["Categoria"], className="stats-nombre"),
            html.Span(_rd(fila["Monto"]), className="stats-monto"),
        ], className="stats-fila"))
    return filas, titulo


# ── 13. Tabla de presupuesto (Semáforo) ───────────────────────────────────────

@app.callback(
    Output("tabla-presupuesto-semaforo", "children"),
    Input("store-transacciones", "data"),
    Input("store-presupuesto-crudo", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
)
def actualizar_semaforo_local(txs_data, presup_data, rango, cuentas_data=None):
    # AQUÍ ESTÁ LA CORRECCIÓN: Usar 'is None' en lugar de 'not'
    if txs_data is None or presup_data is None:
        return dbc.Alert("⏳ Descargando datos maestros desde Google Sheets...", color="info")
        
    try:
        # Mismos helpers que usan los KPIs y los gráficos, para que todo el
        # dashboard recorte los datos exactamente igual.
        df_tx = df_tx_periodo(txs_data, rango)
        df_presup = df_presup_periodo(presup_data, rango)

        # Calcular cruces. Las cuentas van del store, no de la API: con ellas
        # se reconocen los pagos de deuda, que gastan de la categoría «Deudas».
        df_resultado = db.calcular_presupuesto_vs_real(df_tx, df_presup,
                                                       cuentas_data or [])
        
        if df_resultado.empty:
            return dbc.Alert("📅 No hay configuración de presupuesto registrada para el período seleccionado.", color="warning")
            
        # Generar filas visuales
        filas = generar_filas_presupuesto(df_resultado)
        
        return html.Div(filas, className="semaforo")
    except Exception as e:
        logger.error(f"Error calculando semáforo en memoria: {e}")
        return dbc.Alert(f"❌ Error al procesar semáforo: {str(e)}", color="danger")

# ── 12b. Validación diaria de los gastos de ayer ─────────────────────────────

def fecha_a_validar() -> str:
    """Siempre se valida el día ANTERIOR: el de hoy aún no ha terminado."""
    return (date.today() - timedelta(days=1)).isoformat()


def _cerrado_por_ambos(validaciones, fecha: str) -> list:
    """
    Quién validó como «completo» ese día y a qué hora, en orden.

    Devuelve [] mientras falte alguien: solo con los dos se da el día por
    cerrado y desaparecen los botones.
    """
    hechas = {}
    for v in (validaciones or []):
        if str(v.get("Fecha")) != fecha or str(v.get("Estado")) != "completo":
            continue
        hechas[str(v.get("Responsable"))] = str(v.get("Timestamp") or "")
    if not all(r in hechas for r in RESPONSABLES):
        return []
    return [(r, hechas[r]) for r in RESPONSABLES]


def _hora_de(marca: str) -> str:
    """'2026-09-14 21:35:02' -> 'a las 21:35'. Vacío si no hay hora que sacar."""
    try:
        return " a las " + str(marca).split(" ")[1][:5]
    except (IndexError, AttributeError):
        return ""


@app.callback(
    Output("fecha-validacion", "children"),
    Output("resumen-validacion", "children"),
    Output("controles-validacion", "style"),
    Input("store-transacciones", "data"),
    Input("store-validaciones", "data"),
)
def mostrar_resumen_validacion(txs_data, validaciones):
    """Muestra lo registrado ayer y quién ha validado ya."""
    fecha = fecha_a_validar()
    etiqueta = f"· {fecha_es(fecha)}"

    df = pd.DataFrame(txs_data or [])
    if not df.empty and "Fecha" in df.columns:
        df = df[df["Fecha"].astype(str) == fecha]

    estados = {v.get("Responsable"): v.get("Estado")
               for v in (validaciones or [])
               if str(v.get("Fecha")) == fecha}

    # Con los dos validados el día está cerrado: sobran los botones, y dejarlos
    # solo invita a validar dos veces lo mismo.
    cerrado = _cerrado_por_ambos(validaciones, fecha)
    ocultar = {"display": "none"} if cerrado else {}

    if cerrado:
        pie = dbc.Alert(
            [
                html.Div([html.I(className="fas fa-circle-check me-2"),
                          html.Strong("Día cerrado: validado por los dos.")],
                         className="mb-1"),
                html.Div(
                    [html.Small(f"{quien} confirmó{_hora_de(cuando)}. ",
                                className="d-block")
                     for quien, cuando in cerrado],
                    className="text-muted"),
            ],
            color="success", className="mt-3 mb-0")
    else:
        insignias = [
            dbc.Badge(
                [html.I(className=("fas fa-check me-1" if estados.get(r) == "completo"
                                   else "fas fa-clock me-1")), r],
                color=("success" if estados.get(r) == "completo"
                       else "warning" if estados.get(r) else "secondary"),
                className="me-2",
            )
            for r in RESPONSABLES
        ]
        pie = html.Div(
            [html.Small("Ambos deben validar cada día.  ", className="text-muted")]
            + insignias,
            className="mt-3")

    if df.empty:
        return etiqueta, html.Div([
            dbc.Alert([html.I(className="fas fa-triangle-exclamation me-2"),
                       "No se registró ningún movimiento ese día. Si gastaron "
                       "algo, añádelo antes de validar."],
                      color="warning", className="mb-0"),
            pie,
        ]), ocultar

    df["Monto"] = pd.to_numeric(df["Monto"], errors="coerce").fillna(0)
    egresos = float(df.loc[df["Tipo"] == "Egreso", "Monto"].sum())
    ingresos = float(df.loc[df["Tipo"] == "Ingreso", "Monto"].sum())

    filas = [
        html.Tr([
            html.Td(r.get("Responsable", "")),
            html.Td(r.get("Categoria", "")),
            html.Td(r.get("Detalle", "") or "—", className="text-muted small"),
            html.Td(marca.moneda(r.get("Monto", 0)),
                    className="text-end fw-bold",
                    style={"color": COLORES["rojo"] if r.get("Tipo") == "Egreso"
                           else COLORES["verde"]}),
        ])
        for _, r in df.iterrows()
    ]

    return etiqueta, html.Div([
        dbc.Table([
            html.Thead(html.Tr([html.Th("Quién"), html.Th("Categoría"),
                                html.Th("Detalle"), html.Th("Monto", className="text-end")])),
            html.Tbody(filas),
        ], responsive=True, striped=True, size="sm", className="mb-2"),
        html.Div([
            html.Span(f"{len(df)} movimiento(s)  ·  ", className="text-muted small"),
            html.Strong(f"Egresos: {marca.moneda(egresos)}", className="text-danger me-3"),
            html.Strong(f"Ingresos: {marca.moneda(ingresos)}", className="text-success"),
        ]),
        pie,
    ]), ocultar


@app.callback(
    Output("alerta-validacion", "children"),
    Output("alerta-validacion", "color"),
    Output("alerta-validacion", "is_open"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-validar-ok", "n_clicks"),
    Input("btn-validar-faltan", "n_clicks"),
    State("inp-validador", "value"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def registrar_validacion(n_ok, n_faltan, responsable, n_intervals):
    ctx = callback_context
    if not ctx.triggered or not responsable:
        return no_update, no_update, False, no_update

    completo = "btn-validar-ok" in ctx.triggered[0]["prop_id"]
    fecha = fecha_a_validar()
    estado = "completo" if completo else "faltan"

    try:
        exito = db.registrar_validacion(
            fecha, responsable, estado,
            "Validado desde la app" if completo else "Marcó que faltaban gastos")
    except Exception:
        logger.exception("Error al registrar la validación")
        exito = False

    if not exito:
        return ("❌ No se pudo guardar la validación. Inténtalo de nuevo.",
                "danger", True, no_update)

    avisos.notificar_validacion(db, fecha, responsable, estado, RESPONSABLES)

    if completo:
        return (f"✅ {responsable} confirmó que los gastos del {fecha_es(fecha)} "
                f"están completos.", "success", True, (n_intervals or 0) + 1)
    return (f"✎ Anotado: faltan gastos del {fecha_es(fecha)}. Regístralos en el "
            f"formulario de abajo y vuelve a validar.", "warning", True,
            (n_intervals or 0) + 1)


# ── 13b. Período activo en los títulos de las tarjetas ───────────────────────

@app.callback(
    Output("periodo-barras", "children"),
    Output("periodo-donut", "children"),
    Output("periodo-semaforo", "children"),
    Input("store-rango-fechas", "data"),
)
def actualizar_titulos_periodo(rango):
    texto = f"· {etiqueta_periodo(rango)}"
    # Las barras no miran un ciclo sino los seis que acaban en él.
    hasta = ciclo_es(inicio_ciclo(rango_o_defecto(rango)[0]))
    return f"· {CICLOS_TENDENCIA} ciclos hasta {hasta}", texto, texto


# ── 14. Tabla patrimonial ─────────────────────────────────────────────────────

def totales_patrimonio(balances) -> tuple:
    """
    (total activos, total deudas). Una sola definición para la tabla de
    Estado patrimonial y para la cifra grande de Cuentas: si cada una sumara
    por su cuenta, acabarían enseñando patrimonios distintos.
    """
    activos = deudas = 0.0
    for info in ((balances or {}).get("balances") or {}).values():
        if info.get("tipo", "") in TIPOS_PASIVO:
            deudas += deuda_de(info)
        else:
            # Con signo: una cuenta en rojo resta, no suma.
            activos += float(info.get("balance", 0) or 0)
    return activos, deudas


def avisar_ignoradas(ignoradas):
    """
    Avisa de las transacciones que el cálculo de saldos no pudo aplicar.

    Antes se saltaban en silencio: se registraba un gasto y el saldo no se
    movía, sin ninguna pista de por qué. Sin ninguna, no se pinta nada.
    """
    if not ignoradas:
        return None
    muestra = ignoradas[:5]
    resto = len(ignoradas) - len(muestra)
    lineas = [
        html.Li(f"{t.get('fecha') or 's/f'} · {marca.moneda(t.get('monto'))}"
                f" · {t.get('motivo', '')}"
                + (f" (ID {t['id']})" if t.get("id") else ""))
        for t in muestra
    ]
    if resto > 0:
        lineas.append(html.Li(f"… y {resto} más."))
    n = len(ignoradas)
    return dbc.Alert([
        html.Strong(f"{n} transacción(es) no se aplicaron del todo a los saldos:"),
        html.Ul(lineas, className="mb-1 small"),
        html.Span("Corrige el nombre de la cuenta, el tipo o el destino en la hoja "
                  "Transacciones y refresca.", className="small"),
    ], color="warning", className="py-2")


# Cómo se agrupan las cuentas en la pestaña Cuentas, y en qué orden.
GRUPOS_CUENTA = {
    "Cuenta de Ahorro":   "Cuentas",
    "Fondo Inversión":    "Inversión",
    "Tarjeta de Crédito": "Tarjetas de crédito",
    "Préstamo":           "Préstamos",
}


def _lista_cuentas(filas, pie) -> html.Div:
    """Cuentas agrupadas por tipo: cabecera con el total del grupo y una fila
    por cuenta, que al tocarla abre sus movimientos."""
    grupos = {}
    for nombre, tipo, monto, color in filas:
        grupos.setdefault(GRUPOS_CUENTA.get(tipo, tipo or "Otras"), []).append(
            (nombre, monto, color))
    orden = list(dict.fromkeys(GRUPOS_CUENTA.values()))
    bloques = []
    for grupo in sorted(grupos, key=lambda g: (orden.index(g) if g in orden else 99, g)):
        cuentas = grupos[grupo]
        bloques.append(html.Div([
            html.Div([html.Span(grupo),
                      html.Span(_rd(sum(m for _, m, _ in cuentas)))],
                     className="grupo-cabecera"),
            html.Div([
                html.Button([html.Span(nombre, className="cuenta-nombre"),
                             html.Span(_rd(monto), className="cuenta-monto",
                                       style={"color": color}),
                             html.I(className="fas fa-chevron-right cuenta-flecha")],
                            id={"type": "cuenta-ver", "nombre": nombre},
                            type="button", n_clicks=0, className="cuenta-fila")
                for nombre, monto, color in cuentas
            ]),
        ], className="grupo-cuentas"))
    bloques.append(html.Div(pie, className="cuentas-pie"))
    return html.Div(bloques, className="lista-cuentas")


def _fila_pie(texto, valor_txt, color=None, fuerte=False) -> html.Div:
    return html.Div([html.Span(texto), html.Span(valor_txt, style={"color": color} if color else None)],
                    className="pie-fila" + (" fuerte" if fuerte else ""))


@app.callback(
    Output("tabla-patrimonio", "children"),
    Output("tabla-pasivos", "children"),
    Input("store-balances", "data"),
)
def actualizar_patrimonio(balances):
    if not balances or "balances" not in balances:
        return dbc.Alert("Sin datos", color="secondary"), dbc.Alert("Sin datos", color="secondary")

    activos, pasivos = [], []
    total_activos, total_deudas = totales_patrimonio(balances)

    for nombre, info in balances["balances"].items():
        tipo = info.get("tipo", "")
        if tipo in TIPOS_PASIVO:
            # La misma definición que usan los KPIs de deuda, no una copia:
            # calcularla aquí por segunda vez es justo lo que hacía que esta
            # lista y el KPI enseñaran números distintos.
            monto = deuda_de(info)
            # En un pasivo el verde es deber cero, no un saldo positivo.
            color = COLORES["verde"] if monto < 0.005 else COLORES["rojo"]
            pasivos.append((nombre, tipo, monto, color))
        else:
            balance = float(info.get("balance", 0) or 0)
            color = "var(--jj-ingreso)" if balance >= 0 else COLORES["rojo"]
            activos.append((nombre, tipo, balance, color))

    neto = total_activos - total_deudas
    if activos:
        lista_activos = _lista_cuentas(activos, [
            _fila_pie("Total activos", _rd_signo(total_activos)),
            _fila_pie("Menos deudas", _rd_signo(-total_deudas)),
            _fila_pie("Patrimonio neto", _rd_signo(neto),
                      COLORES["verde"] if neto >= 0 else COLORES["rojo"], fuerte=True),
        ])
    else:
        lista_activos = dbc.Alert("No hay activos registrados.", color="info")

    if pasivos:
        # Una deuda es lo que se debe: siempre en rojo, aunque sea un total,
        # salvo que sea cero.
        lista_pasivos = _lista_cuentas(pasivos, [
            _fila_pie("Total deudas", marca.moneda(total_deudas),
                      COLORES["verde"] if total_deudas < 0.005 else COLORES["rojo"],
                      fuerte=True),
        ])
    else:
        lista_pasivos = dbc.Alert("No hay pasivos registrados. ¡Excelente! 🎉", color="info")

    return (
        html.Div([avisar_ignoradas(balances.get("tx_ignoradas")), lista_activos]),
        lista_pasivos,
    )


@app.callback(
    Output("hoja-cuenta", "is_open"),
    Output("hoja-cuenta", "title"),
    Output("movs-cuenta", "children"),
    Input({"type": "cuenta-ver", "nombre": ALL}, "n_clicks"),
    State("store-transacciones", "data"),
    State("store-cuentas", "data"),
    State("store-balances", "data"),
    prevent_initial_call=True,
)
def ver_cuenta(_clics, txs, cuentas_data, balances):
    """Los movimientos de una cuenta: lo que sale de ella y lo que le entra."""
    disparo = callback_context.triggered_id
    if not disparo or not (callback_context.triggered or [{}])[0].get("value"):
        return no_update, no_update, no_update
    nombre = disparo["nombre"]
    info = ((balances or {}).get("balances") or {}).get(nombre, {})
    es_pasivo = info.get("tipo") in TIPOS_PASIVO
    saldo = deuda_de(info) if es_pasivo else float(info.get("balance", 0) or 0)

    df = _df_movimientos(txs)
    suyos = df[(df["Cuenta_Origen"].astype(str).str.strip() == nombre) |
               ((df["Tipo"] == "Transferencia") &
                (df["Subcategoria"].astype(str).str.strip() == nombre))]
    cabecera = html.Div([
        html.Small("Deuda" if es_pasivo else "Saldo", className="tenue"),
        html.Div(_rd_signo(saldo), className="hoja-cuenta-saldo"),
        html.Small(f"{len(suyos)} movimiento(s)", className="tenue"),
    ], className="hoja-cuenta-cabecera")
    lista = lista_por_dia(suyos, mapa_tipos_cuenta(cuentas_data), "cuenta",
                          "Esta cuenta aún no tiene movimientos.")
    return True, nombre, [cabecera, html.Div(lista)]


app.clientside_callback(
    """function (a) { return true; }""",
    Output("hoja-gestion", "is_open"),
    Input("btn-abrir-gestion", "n_clicks"),
    prevent_initial_call=True,
)


@app.callback(
    Output("alerta-presupuesto", "is_open"),
    Output("alerta-presupuesto", "children"),
    Output("alerta-presupuesto", "color"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True), # NUEVO: Disparador de refresh
    Input("btn-guardar-presupuesto", "n_clicks"),
    State("inp-pres-cat", "value"),
    State("inp-pres-monto", "value"),
    State("inp-pres-porc", "value"),
    State("intervalo-refresh", "n_intervals"), # NUEVO: Leer estado de intervalos
    State("inp-pres-ciclo", "value"),
    prevent_initial_call=True
)
def guardar_presupuesto(n_clicks, cat, monto, porc, n_intervals, ciclo="actual"):
    if not cat or monto is None:
        return True, "Debes seleccionar una categoría e ingresar un monto.", "warning", no_update
    
    porc = float(porc) if porc else 0.0
    # Etiqueta del ciclo elegido (el que corre o el siguiente), no del mes
    # natural. La del otro ciclo no se toca.
    ini = ciclo_de_presupuesto(ciclo)
    
    exito = db.upsert_presupuesto(etiqueta_ciclo(ini), cat, float(monto), porc)
    if exito:
        cuando = ("el próximo ciclo" if ciclo == "proximo" else "este ciclo")
        aviso = (f"Presupuesto de {cat} para {cuando} ({rango_ciclo_es(ini)}): "
                 f"{marca.moneda(monto)} (Tope: {porc}%).")
        if ciclo == "proximo":
            aviso += " El ciclo actual no cambia."
        # Aquí sumamos 1 a n_intervals para forzar la recarga global de tablas y gráficos
        return True, aviso, "success", (n_intervals or 0) + 1
    
    return True, "Error al guardar el presupuesto en la base de datos.", "danger", no_update


def _lineas_de(presup_data, etiqueta: str) -> list:
    """Las líneas de presupuesto guardadas para un ciclo, del store."""
    return [f for f in (presup_data or [])
            if str(f.get("Mes_Anio", "")) == etiqueta and f.get("Categoria")]


def _num_o_cero(valor) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


@app.callback(
    Output("inp-pres-monto", "value"),
    Output("inp-pres-porc", "value"),
    Output("resumen-pres-ciclo", "children"),
    Output("btn-copiar-presupuesto", "style"),
    Input("inp-pres-ciclo", "value"),
    Input("inp-pres-cat", "value"),
    Input("store-presupuesto-crudo", "data"),
)
def mostrar_presupuesto_ciclo(ciclo, cat, presup_data):
    """
    Al elegir ciclo y categoría, el formulario enseña lo que ya hay puesto
    (para corregirlo, no para teclearlo de memoria), y debajo, el presupuesto
    entero de ese ciclo.
    """
    ini = ciclo_de_presupuesto(ciclo)
    lineas = _lineas_de(presup_data, etiqueta_ciclo(ini))
    linea = next((f for f in lineas if str(f.get("Categoria")) == str(cat)), None)
    monto = _num_o_cero(linea.get("Presupuesto_Asignado")) if linea else None
    tope = (_num_o_cero(linea.get("Porcentaje_Tope")) or None) if linea else None

    # Copiar solo tiene sentido hacia el próximo, y solo si este tiene algo
    # que el próximo aún no.
    actuales = {str(f.get("Categoria")) for f in
                _lineas_de(presup_data, etiqueta_ciclo(ciclo_de_presupuesto("actual")))}
    por_copiar = actuales - {str(f.get("Categoria")) for f in lineas}
    estilo_copiar = ({} if ciclo == "proximo" and por_copiar else {"display": "none"})

    cabecera = html.Div([
        html.Strong(f"Ciclo {ciclo_es(ini)}"),
        html.Span(f" · {rango_ciclo_es(ini)}", className="tenue"),
    ], className="mb-2")
    if not lineas:
        vacio = ("Aún no hay presupuesto para el próximo ciclo. Ponlo categoría "
                 "por categoría o copia el de este." if ciclo == "proximo"
                 else "Este ciclo aún no tiene presupuesto.")
        return monto, tope, html.Div([cabecera, html.P(vacio, className="tenue mb-0")]), estilo_copiar

    filas = [html.Tr([
        html.Td(f.get("Categoria")),
        html.Td(marca.moneda(_num_o_cero(f.get("Presupuesto_Asignado"))),
                className="text-end fw-bold"),
    ]) for f in sorted(lineas, key=lambda f: str(f.get("Categoria")))]
    total = sum(_num_o_cero(f.get("Presupuesto_Asignado")) for f in lineas)
    filas.append(html.Tr([html.Td("Total", className="fw-bold"),
                          html.Td(marca.moneda(total), className="text-end fw-bold")]))
    tabla = dbc.Table(html.Tbody(filas), size="sm", className="mb-0")
    return monto, tope, html.Div([cabecera, tabla]), estilo_copiar


@app.callback(
    Output("alerta-presupuesto", "is_open", allow_duplicate=True),
    Output("alerta-presupuesto", "children", allow_duplicate=True),
    Output("alerta-presupuesto", "color", allow_duplicate=True),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-copiar-presupuesto", "n_clicks"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def copiar_presupuesto_al_proximo(n_clicks, n_intervals):
    """Siembra el próximo ciclo con las líneas de este que aún no tiene."""
    if not n_clicks:
        return no_update, no_update, no_update, no_update
    actual, proximo = ciclo_de_presupuesto("actual"), ciclo_de_presupuesto("proximo")
    copiadas = db.copiar_presupuesto(etiqueta_ciclo(actual), etiqueta_ciclo(proximo))
    if copiadas < 0:
        return True, "Error al copiar el presupuesto. Inténtalo de nuevo.", "danger", no_update
    if copiadas == 0:
        return (True, f"El ciclo {ciclo_es(proximo)} ya tiene todas las categorías "
                f"de este.", "info", no_update)
    return (True, f"Copiadas {copiadas} categoría(s) al ciclo {ciclo_es(proximo)} "
            f"({rango_ciclo_es(proximo)}). Las que ya habías puesto se quedan como "
            f"estaban, y este ciclo no cambia.", "success", (n_intervals or 0) + 1)
# ── 15. Cuentas: la cifra grande ──────────────────────────────────────────────

def _rd(v) -> str:
    return marca.moneda(v)


def _rd_corto(v) -> str:
    """Cifra compacta para los chips del inicio: RD$ 211.7K, RD$ 1.25M."""
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        v = 0.0
    signo, v = ("-" if v < 0 else ""), abs(v)
    if v >= 1_000_000:
        return f"{signo}{marca.MONEDA} {v / 1_000_000:,.2f}M"
    if v >= 10_000:
        return f"{signo}{marca.MONEDA} {v / 1_000:,.1f}K"
    return f"{signo}{marca.MONEDA} {v:,.0f}"


def _rd_signo(v) -> str:
    return f"{'-' if v < 0 else ''}{marca.moneda(abs(float(v or 0)))}"


@app.callback(
    Output("hero-patrimonio", "children"),
    Input("store-balances", "data"),
)
def actualizar_hero(balances):
    """Activos, pasivos y lo que queda: la cabecera de Cuentas."""
    activos, deudas = totales_patrimonio(balances or {})
    neto = activos - deudas

    def dato(etiqueta, valor, clase):
        return html.Div([
            html.Span(etiqueta, className="hero-dato-etiqueta"),
            html.Strong(_rd_corto(valor) if clase != "neto" else _rd_signo(valor),
                        className=f"hero-dato-valor hero-{clase}", title=_rd(valor)),
        ], className="hero-dato")

    return [
        html.Div("Patrimonio neto", className="hero-etiqueta"),
        html.Div(_rd_signo(neto), className="hero-valor"),
        html.Div([
            dato("Activos", activos, "activos"),
            dato("Pasivos", deudas, "pasivos"),
        ], className="hero-datos"),
    ]


# ── 16. Tarjetas de crédito: caras y avisos ──────────────────────────────────

ICONOS_ESTADO = {
    "vencida": "fa-triangle-exclamation", "pendiente": "fa-clock",
    "corta_pronto": "fa-scissors", "pagada": "fa-circle-check",
    "al_dia": "fa-check", "sin_fechas": "fa-calendar-xmark",
}
TONOS_ESTADO = {
    "vencida": "bad", "pendiente": "warn", "corta_pronto": "warn",
    "pagada": "ok", "al_dia": "ok", "sin_fechas": "tenue",
}


def _fecha_dm(d) -> str:
    return f"{d.day} {MESES_ABREV[d.month - 1]}" if d else "—"


def _texto_estado(e: dict) -> str:
    """Qué toca hacer con la tarjeta, en una frase."""
    if e["estado"] == "vencida":
        return f"Venció el {_fecha_dm(e['fecha_limite'])} · falta {_rd(e['falta'])}"
    if e["estado"] == "pendiente":
        dias = e["dias_para_limite"]
        cuando = "hoy" if dias == 0 else "mañana" if dias == 1 else f"en {dias} días"
        return f"Paga {_rd(e['falta'])} antes del {_fecha_dm(e['fecha_limite'])} ({cuando})"
    if e["estado"] == "corta_pronto":
        dias = e["dias_para_corte"]
        return "Corta hoy" if dias == 0 else f"Corta en {dias} día{'s' if dias != 1 else ''}"
    if e["estado"] == "pagada":
        return f"Estado de cuenta pagado · corta el {_fecha_dm(e['proximo_corte'])}"
    if e["estado"] == "al_dia":
        return f"Próximo corte: {_fecha_dm(e['proximo_corte'])}"
    return "Pon el día de corte y el de pago para recibir avisos"


def marca_red(red: str):
    """La red de la tarjeta en la esquina: Visa, Mastercard o Amex."""
    if red == "Mastercard":
        return html.Span([html.Span(className="mc-a"), html.Span(className="mc-b")],
                         className="tc-red tc-red-mc", title="Mastercard")
    if red == "Visa":
        return html.Span("VISA", className="tc-red tc-red-visa")
    if red == "American Express":
        return html.Span("AMEX", className="tc-red tc-red-amex")
    return html.I(className="fas fa-wifi tc-chip", style={"transform": "rotate(90deg)"})


def cara_tarjeta(e: dict, cuenta: dict = None) -> html.Div:
    """Una tarjeta de crédito dibujada: deuda, uso del límite y su estado.

    Si la cuenta dice de qué banco es, la cara lleva sus colores y su logo; si
    no, los del tema, como siempre.
    """
    cuenta = cuenta or {}
    clave_banco = str(cuenta.get("Banco") or "").strip().lower()
    banco = bancos.banco_de(clave_banco)
    tono = TONOS_ESTADO[e["estado"]]
    uso = e["uso"]
    cuerpo = [
        html.Div([
            html.Span([
                html.Img(src=f"/logo-banco/{clave_banco}", alt=banco["nombre"],
                         className="tc-logo") if banco else None,
                html.Span(e["nombre"], className="tc-nombre"),
            ], className="tc-titular"),
            marca_red(str(cuenta.get("Red_Tarjeta") or "").strip()),
        ], className="tc-fila"),
        html.Div([
            html.Small("Deuda", className="tc-etiqueta"),
            html.Div(_rd(e["deuda"]), className="tc-deuda"),
        ]),
    ]
    if uso is not None:
        cuerpo.append(html.Div([
            html.Div(html.Div(className="tc-uso-relleno",
                              style={"width": f"{uso * 100:.0f}%"}),
                     className="tc-uso"),
            html.Div([
                html.Span(f"Disponible {_rd(e['disponible'])}"),
                html.Span(f"{uso * 100:.0f}% de {_rd(e['limite'])}"),
            ], className="tc-fila tc-pequeno"),
        ]))
    cuerpo.append(html.Div([
        html.Span([html.I(className="fas fa-scissors me-1"),
                   f"Corte {e['dia_corte'] or '—'}"]),
        html.Span([html.I(className="fas fa-calendar-day me-1"),
                   f"Pago {e['dia_limite'] or '—'}"]),
    ], className="tc-fila tc-pequeno"))

    return html.Div([
        html.Div(cuerpo, className="tc-cara",
                 style={"background": bancos.fondo(clave_banco)} if banco else None),
        html.Div([html.I(className=f"fas {ICONOS_ESTADO[e['estado']]} me-2"),
                  html.Span(_texto_estado(e))],
                 className=f"tc-estado pastilla-{tono}"),
    ], className="tc")


@app.callback(
    Output("lista-tarjetas", "children"),
    Output("resumen-tarjetas-inicio", "children"),
    Input("store-balances", "data"),
    Input("store-transacciones", "data"),
    Input("store-cuentas", "data"),
)
def actualizar_tarjetas(balances, txs, cuentas_data=None):
    estados = tarjetas.estados_tarjetas(balances or {}, txs or [])
    if not estados:
        vacio = html.P(["Aún no hay tarjetas de crédito. Agrégalas en ",
                        html.B("Gestionar → Agregar cuenta o tarjeta"), "."],
                       className="tenue mb-0")
        return vacio, None

    # Movimientos solo enseña lo que pide acción, de lo más urgente a lo menos.
    orden = ["vencida", "pendiente", "corta_pronto"]
    urgentes = sorted((e for e in estados if e["estado"] in orden),
                      key=lambda e: orden.index(e["estado"]))
    avisos_inicio = None
    if urgentes:
        avisos_inicio = html.Div([
            html.Button([
                html.I(className=f"fas {ICONOS_ESTADO[e['estado']]}"),
                html.Div([html.Strong(e["nombre"]), html.Span(_texto_estado(e))],
                         className="aviso-texto"),
                html.I(className="fas fa-chevron-right aviso-flecha"),
            ], type="button", className=f"aviso aviso-{TONOS_ESTADO[e['estado']]}",
                **{"data-tab": "cuentas"})
            for e in urgentes
        ], className="avisos")

    return (html.Div([cara_tarjeta(e, _cuenta_en(cuentas_data, e["nombre"]))
                      for e in estados], className="carrusel"), avisos_inicio)


# ── 17. Gestionar cuentas y tarjetas ─────────────────────────────────────────

def _cuenta_en(cuentas_data, nombre) -> dict:
    for c in cuentas_data or []:
        if str(c.get("Nombre_Cuenta", "")).strip() == str(nombre or "").strip():
            return c
    return {}


def _num(valor):
    """float, o None si el campo está vacío o no es un número."""
    if valor in (None, ""):
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _dia_valido(valor):
    """Día del mes 1–31, None si vacío, o False si no tiene sentido."""
    n = _num(valor)
    if n is None:
        return None
    return int(n) if n == int(n) and 1 <= n <= 31 else False


def _aviso(msg, color="success"):
    return msg, color, True


@app.callback(
    Output("inp-tc-sel", "options"),
    Output("inp-pat-cuenta", "options"),
    Output("inp-del-cuenta", "options"),
    Input("store-cuentas", "data"),
)
def opciones_gestion(cuentas_data):
    cuentas = [c for c in (cuentas_data or []) if str(c.get("Nombre_Cuenta", "")).strip()]
    tarjetas_ = [c for c in cuentas if str(c.get("Tipo_Cuenta", "")).strip() == TIPO_TARJETA]
    resto = [c for c in cuentas if str(c.get("Tipo_Cuenta", "")).strip() != TIPO_TARJETA]
    return _opciones_de(tarjetas_), _opciones_de(resto), _opciones_de(cuentas)


@app.callback(
    Output("inp-tc-limite", "value"),
    Output("inp-tc-disponible", "value"),
    Output("inp-tc-corte", "value"),
    Output("inp-tc-limite-pago", "value"),
    Output("inp-tc-banco", "value"),
    Output("inp-tc-red", "value"),
    Input("inp-tc-sel", "value"),
    State("store-cuentas", "data"),
)
def precargar_tarjeta(nombre, cuentas_data):
    """Al elegir la tarjeta, el formulario se rellena con lo que hay en la hoja."""
    c = _cuenta_en(cuentas_data, nombre)
    if not c:
        return None, None, None, None, None, None
    return (_num(c.get("Limite_Credito")) or None,
            _num(c.get("Disponible_Credito")) if _num(c.get("Limite_Credito")) else None,
            int(_num(c.get("Dia_Corte")) or 0) or None,
            int(_num(c.get("Dia_Limite_Pago")) or 0) or None,
            str(c.get("Banco") or "").strip() or None,
            str(c.get("Red_Tarjeta") or "").strip() or None)


@app.callback(
    Output("alerta-tc", "children"),
    Output("alerta-tc", "color"),
    Output("alerta-tc", "is_open"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-tc-guardar", "n_clicks"),
    Input("btn-tc-pagada", "n_clicks"),
    State("inp-tc-sel", "value"),
    State("inp-tc-limite", "value"),
    State("inp-tc-disponible", "value"),
    State("inp-tc-corte", "value"),
    State("inp-tc-limite-pago", "value"),
    State("store-cuentas", "data"),
    State("intervalo-refresh", "n_intervals"),
    State("inp-tc-banco", "value"),
    State("inp-tc-red", "value"),
    prevent_initial_call=True,
)
def guardar_tarjeta(n_guardar, n_pagada, nombre, limite, disponible, corte,
                    limite_pago, cuentas_data, n_intervals, banco=None, red=None):
    disparo = (callback_context.triggered or [{}])[0].get("prop_id", "")
    if not nombre:
        return _aviso("Elige primero la tarjeta.", "warning") + (no_update,)
    hoy = date.today().isoformat()

    if "btn-tc-pagada" in disparo:
        if db.actualizar_cuenta(nombre, {"Pago_Confirmado": hoy}):
            return _aviso(f"✅ {nombre}: estado de cuenta marcado como pagado. "
                          "No habrá más recordatorios hasta el próximo corte.") + (
                (n_intervals or 0) + 1,)
        return _aviso("❌ No se pudo guardar. Inténtalo de nuevo.", "danger") + (no_update,)

    limite_v, disp_v = _num(limite), _num(disponible)
    corte_v, pago_v = _dia_valido(corte), _dia_valido(limite_pago)
    errores = []
    if limite_v is not None and limite_v < 0:
        errores.append("El límite no puede ser negativo.")
    if disp_v is not None and limite_v is None:
        errores.append("Para usar el disponible hace falta el límite.")
    if disp_v is not None and limite_v is not None and disp_v > limite_v:
        errores.append("El disponible no puede ser mayor que el límite.")
    if corte_v is False or pago_v is False:
        errores.append("Los días tienen que ir del 1 al 31.")
    if errores:
        return _aviso(" ".join(errores), "danger") + (no_update,)

    actual = _cuenta_en(cuentas_data, nombre)
    cambios = {"Dia_Corte": corte_v or "", "Dia_Limite_Pago": pago_v or ""}
    # El banco y la red solo pintan la tarjeta: se escriben si cambian.
    aspecto = {"Banco": banco if bancos.banco_de(banco) else "",
               "Red_Tarjeta": red if red in bancos.REDES else ""}
    for col, valor in aspecto.items():
        if valor != str(actual.get(col) or "").strip():
            cambios[col] = valor
    # El disponible y su fecha solo se tocan si cambian: reescribir la fecha
    # sin cambiar la cifra haría que lo registrado entre medias dejara de
    # ajustar la deuda.
    if (limite_v or 0) != (_num(actual.get("Limite_Credito")) or 0):
        cambios["Limite_Credito"] = limite_v or ""
    if (disp_v is not None
            and disp_v != (_num(actual.get("Disponible_Credito")) or 0)):
        cambios["Disponible_Credito"] = disp_v
        cambios["Disponible_Actualizado"] = hoy
    if not db.actualizar_cuenta(nombre, cambios):
        return _aviso("❌ No se pudo guardar. Inténtalo de nuevo.", "danger") + (no_update,)
    return _aviso(f"✅ {nombre} actualizada.") + ((n_intervals or 0) + 1,)


@app.callback(
    Output("pat-saldo-actual", "children"),
    Output("inp-pat-saldo", "value"),
    Input("inp-pat-cuenta", "value"),
    State("store-balances", "data"),
)
def mostrar_saldo_patrimonio(nombre, balances):
    info = ((balances or {}).get("balances") or {}).get(nombre or "")
    if not info:
        return "", None
    saldo = float(info.get("balance", 0) or 0)
    que = "Deuda" if info.get("tipo") in TIPOS_PASIVO else "Saldo"
    return f"{que} según la app: {_rd_signo(saldo)}", round(saldo, 2)


@app.callback(
    Output("alerta-pat", "children"),
    Output("alerta-pat", "color"),
    Output("alerta-pat", "is_open"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-pat-guardar", "n_clicks"),
    State("inp-pat-cuenta", "value"),
    State("inp-pat-saldo", "value"),
    State("store-cuentas", "data"),
    State("store-balances", "data"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def cuadrar_saldo(n, nombre, saldo_real, cuentas_data, balances, n_intervals):
    """
    Lleva el saldo de una cuenta a lo que dice el banco.

    El saldo es Balance_Inicial + movimientos, así que se mueve el inicial
    lo justo para que cuadre: los movimientos registrados siguen intactos.
    """
    real = _num(saldo_real)
    info = ((balances or {}).get("balances") or {}).get(nombre or "")
    if not nombre or info is None or real is None:
        return _aviso("Elige la cuenta y escribe su saldo real.", "warning") + (no_update,)

    calculado = float(info.get("balance", 0) or 0)
    inicial = _num(_cuenta_en(cuentas_data, nombre).get("Balance_Inicial")) or 0.0
    nuevo = round(inicial + (real - calculado), 2)
    if abs(real - calculado) < 0.005:
        return _aviso(f"{nombre} ya cuadra: {_rd_signo(real)}.", "info") + (no_update,)
    if not db.actualizar_cuenta(nombre, {"Balance_Inicial": nuevo}):
        return _aviso("❌ No se pudo guardar. Inténtalo de nuevo.", "danger") + (no_update,)
    return _aviso(f"✅ {nombre} cuadrada en {_rd_signo(real)} "
                  f"(ajuste de {_rd_signo(real - calculado)}).") + ((n_intervals or 0) + 1,)


@app.callback(
    Output("nc-campos-tc", "style"),
    Output("nc-campo-saldo", "children"),
    Input("inp-nc-tipo", "value"),
)
def alternar_campos_nueva(tipo):
    es_tarjeta = tipo == TIPO_TARJETA
    etiqueta = ("Deuda actual (solo si no pones límite)" if es_tarjeta
                else "Lo que se debe hoy" if tipo == "Préstamo" else "Saldo actual")
    return ({} if es_tarjeta else {"display": "none"},
            campo(etiqueta, _numero("inp-nc-saldo"), "inp-nc-saldo"))


@app.callback(
    Output("alerta-nc", "children"),
    Output("alerta-nc", "color"),
    Output("alerta-nc", "is_open"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Output("inp-nc-nombre", "value"),
    Input("btn-nc-guardar", "n_clicks"),
    State("inp-nc-nombre", "value"),
    State("inp-nc-tipo", "value"),
    State("inp-nc-saldo", "value"),
    State("inp-nc-limite", "value"),
    State("inp-nc-disponible", "value"),
    State("inp-nc-corte", "value"),
    State("inp-nc-limite-pago", "value"),
    State("store-cuentas", "data"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def crear_cuenta(n, nombre, tipo, saldo, limite, disponible, corte, limite_pago,
                 cuentas_data, n_intervals):
    nombre = " ".join(str(nombre or "").split())
    errores = []
    if not nombre:
        errores.append("Ponle un nombre.")
    elif any(str(c.get("Nombre_Cuenta", "")).strip().lower() == nombre.lower()
             for c in cuentas_data or []):
        errores.append(f"Ya existe una cuenta llamada «{nombre}».")
    if tipo not in TIPOS_CUENTA:
        errores.append("Elige el tipo.")

    datos = {"Nombre_Cuenta": nombre, "Tipo_Cuenta": tipo,
             "Balance_Inicial": _num(saldo) or 0.0}
    if tipo == TIPO_TARJETA:
        limite_v, disp_v = _num(limite), _num(disponible)
        corte_v, pago_v = _dia_valido(corte), _dia_valido(limite_pago)
        if limite_v is not None and disp_v is not None and disp_v > limite_v:
            errores.append("El disponible no puede ser mayor que el límite.")
        if disp_v is not None and limite_v is None:
            errores.append("Para usar el disponible hace falta el límite.")
        if corte_v is False or pago_v is False:
            errores.append("Los días tienen que ir del 1 al 31.")
        if limite_v:
            # Con límite, la deuda sale de límite − disponible; el saldo
            # inicial no pinta nada y se deja en cero para no contar doble.
            datos.update({"Balance_Inicial": 0.0, "Limite_Credito": limite_v,
                          "Disponible_Credito": limite_v if disp_v is None else disp_v,
                          "Disponible_Actualizado": date.today().isoformat()})
        datos.update({"Dia_Corte": corte_v or "", "Dia_Limite_Pago": pago_v or ""})

    if errores:
        return _aviso(" ".join(errores), "danger") + (no_update, no_update)
    if not db.insertar_cuenta(datos):
        return _aviso("❌ No se pudo guardar. Inténtalo de nuevo.", "danger") + (no_update, no_update)
    return _aviso(f"✅ {nombre} agregada.") + ((n_intervals or 0) + 1, "")


@app.callback(
    Output("modal-eliminar-cuenta", "is_open"),
    Output("texto-eliminar-cuenta", "children"),
    Output("store-cuenta-a-eliminar", "data"),
    Output("alerta-del", "children"),
    Output("alerta-del", "color"),
    Output("alerta-del", "is_open"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-del-cuenta", "n_clicks"),
    Input("btn-del-cancelar", "n_clicks"),
    Input("btn-del-confirmar", "n_clicks"),
    State("inp-del-cuenta", "value"),
    State("store-cuenta-a-eliminar", "data"),
    State("store-transacciones", "data"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def quitar_cuenta(n_quitar, n_cancelar, n_confirmar, nombre, pendiente, txs, n_intervals):
    disparo = (callback_context.triggered or [{}])[0].get("prop_id", "")
    nada = (no_update,) * 4

    if "btn-del-cuenta" in disparo:
        if not nombre:
            return (False, no_update, None) + _aviso("Elige qué cuenta quitar.",
                                                     "warning") + (no_update,)
        usos = sum(1 for t in txs or []
                   if nombre in (str(t.get("Cuenta_Origen", "")).strip(),
                                 str(t.get("Subcategoria", "")).strip()))
        texto = [html.P(["Se quitará ", html.B(nombre), " de la hoja de cuentas."])]
        if usos:
            texto.append(html.P(
                f"Tiene {usos} movimiento(s) registrados. Se quedan en el historial, "
                "pero dejarán de sumar a ningún saldo y la app los marcará como "
                "no aplicados.", className="txt-warn"))
        return (True, texto, nombre) + nada

    if "btn-del-confirmar" in disparo and pendiente:
        if db.eliminar_cuenta(pendiente):
            return (False, no_update, None) + _aviso(f"✅ {pendiente} quitada.") + (
                (n_intervals or 0) + 1,)
        return (False, no_update, None) + _aviso(
            "❌ No se pudo quitar. Inténtalo de nuevo.", "danger") + (no_update,)

    return (False, no_update, None) + nada


# ── 17b. Categorías: añadir y quitar desde la app ─────────────────────────────

app.clientside_callback(
    """function (a) { return true; }""",
    Output("hoja-categorias", "is_open"),
    Input("btn-abrir-categorias", "n_clicks"),
    prevent_initial_call=True,
)


@app.callback(
    Output("alerta-categorias", "children"),
    Output("alerta-categorias", "color"),
    Output("alerta-categorias", "is_open"),
    Output("store-categorias-version", "data"),
    Output("inp-cat-nombre", "value"),
    Input("btn-cat-anadir", "n_clicks"),
    Input({"type": "cat-quitar", "tipo": ALL, "nombre": ALL}, "n_clicks"),
    State("inp-cat-tipo", "value"),
    State("inp-cat-nombre", "value"),
    State("store-categorias-version", "data"),
    prevent_initial_call=True,
)
def editar_categorias(_anadir, _quitar, tipo, nombre, version):
    """Añade o quita una categoría y dice en voz alta qué ha pasado.

    `database` devuelve (ok, motivo) en lugar de un booleano porque un «no»
    aquí siempre tiene una razón que la pareja necesita leer: que ya existe,
    que la usan 12 movimientos, que el tipo se quedaría sin ninguna.
    """
    nada = (no_update,) * 5
    disparo = callback_context.triggered_id
    if not disparo:
        return nada

    # Una lista recién pintada trae n_clicks=0 en cada botón de quitar. Sin
    # esto, volver a dibujarla borraría una categoría por su cuenta.
    if not (callback_context.triggered[0].get("value") or 0):
        return nada

    if disparo == "btn-cat-anadir":
        ok, motivo = db.add_categoria(tipo, nombre)
        return (motivo, "success" if ok else "warning", True,
                (version or 0) + (1 if ok else 0),
                "" if ok else no_update)

    ok, motivo = db.delete_categoria(disparo.get("tipo"), disparo.get("nombre"))
    return (motivo, "success" if ok else "warning", True,
            (version or 0) + (1 if ok else 0), no_update)


@app.callback(
    Output("lista-categorias", "children"),
    Output("inp-pres-cat", "options"),
    Input("store-categorias-version", "data"),
)
def refrescar_categorias(_version):
    cats = categorias()
    return (_lista_categorias(cats),
            [{"label": c, "value": c} for c in cats["Egreso"]])


# ── 17c. Cambiar la propia contraseña ─────────────────────────────────────────

app.clientside_callback(
    """function (a) { return true; }""",
    Output("hoja-clave", "is_open"),
    Input("btn-abrir-clave", "n_clicks"),
    prevent_initial_call=True,
)


@app.callback(
    Output("alerta-clave", "children"),
    Output("alerta-clave", "color"),
    Output("alerta-clave", "is_open"),
    Output("inp-clave-actual", "value"),
    Output("inp-clave-nueva", "value"),
    Output("inp-clave-repetida", "value"),
    Input("btn-clave-guardar", "n_clicks"),
    State("inp-clave-actual", "value"),
    State("inp-clave-nueva", "value"),
    State("inp-clave-repetida", "value"),
    prevent_initial_call=True,
)
def cambiar_clave(_n, actual, nueva, repetida):
    """Cambia la contraseña de quien tiene la sesión abierta.

    Los tres campos se vacían pase lo que pase: una contraseña no se queda
    esperando en un formulario, y el aviso ya dice qué corregir.
    """
    def responder(texto, color="warning"):
        return texto, color, True, "", "", ""

    usuario = usuario_actual()
    if not usuario:
        return responder("Tu sesión ha caducado. Vuelve a entrar.")

    impedimento = seguridad.se_puede_cambiar_clave()
    if impedimento:
        return responder(impedimento)

    # Mismo bloqueo que el login: con una sesión robada, probar contraseñas
    # desde aquí sería tan útil como probarlas en la puerta.
    cerrojo = f"clave:{usuario}"
    espera = seguridad.segundos_de_bloqueo(cerrojo)
    if espera:
        return responder(f"Demasiados intentos. Prueba en {espera} segundos.")

    if not seguridad.clave_correcta(actual or "",
                                    seguridad.clave_vigente(usuario)):
        seguridad.anotar_fallo(cerrojo)
        return responder("Tu contraseña de ahora no es correcta.")

    problema = seguridad.problemas_de_clave_nueva(actual or "", nueva or "",
                                                  repetida or "")
    if problema:
        return responder(problema)

    hash_nuevo = seguridad.hash_clave(nueva)
    firma = seguridad.firmar_clave(usuario, hash_nuevo)
    if not db.guardar_clave(usuario, hash_nuevo, firma):
        return responder("No se pudo guardar. Inténtalo de nuevo.", "danger")

    seguridad.limpiar_fallos(cerrojo)
    return responder("Contraseña cambiada. Úsala la próxima vez que entres.",
                     "success")


# ── 18. Tema, recordado en el navegador ──────────────────────────────────────
# En el navegador y no en el servidor: cambiar de tema es instantáneo y la
# elección se guarda en localStorage (dcc.Store con storage_type="local").
# La función vive en temas.py, junto a los temas.

app.clientside_callback(
    """function (a, b) { return true; }""",
    Output("hoja-temas", "is_open"),
    Input("btn-tema", "n_clicks"),
    Input("btn-abrir-temas", "n_clicks"),
    prevent_initial_call=True,
)

app.clientside_callback(
    temas.CAMBIAR_TEMA_JS,
    Output("store-tema", "data"),
    Output({"type": "tema-opcion", "index": ALL}, "className"),
    Input({"type": "tema-opcion", "index": ALL}, "n_clicks"),
    State("store-tema", "data"),
)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          HELPERS PLOTLY                                   ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _layout_base(title: str = "", tema: str = None) -> dict:
    """Layout base para todos los gráficos Plotly, con los colores del tema."""
    paleta = tema_de(tema)
    return dict(
        title=dict(text=title, font=dict(size=13, color=paleta["tenue"])),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Plus Jakarta Sans, system-ui, sans-serif", size=12,
                  color=paleta["texto"]),
        margin=dict(l=8, r=8, t=30, b=8),
        height=300,
        xaxis=dict(showgrid=False, linecolor=paleta["rejilla"]),
        yaxis=dict(showgrid=True, gridcolor=paleta["rejilla"], zeroline=False),
        hoverlabel=dict(font_family="Plus Jakarta Sans, system-ui, sans-serif"),
    )


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            ENTRY POINT                                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

if __name__ == "__main__":
    # Las hojas ya se prepararon al importar el módulo, arriba.
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8050)),
        debug=os.environ.get("DEBUG", "False").lower() == "true",
    )
