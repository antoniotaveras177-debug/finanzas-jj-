"""
app.py - Aplicación principal Dash para Finanzas en Pareja: Jose & Jeanny
Backend: Flask + Dash | UI: Dash Bootstrap Components (tema FLATLY)
Gráficos: Plotly | Base de datos: Google Sheets via gspread
"""

import os
import logging
from datetime import date, datetime, timedelta

import base64

import dash
from dash import dcc, html, Input, Output, State, callback_context, no_update, dash_table
from dash.dash_table.Format import Format, Group, Scheme
import dash_bootstrap_components as dbc
import plotly.graph_objects as go
import pandas as pd

from database import (db, DIA_INICIO_CICLO, TIPOS_PASIVO, CATEGORIA_DEUDAS,
                      deuda_de, pagos_a_deudas, mapa_tipos_cuenta,
                      es_pago_de_deuda,
                      inicio_ciclo, fin_ciclo, etiqueta_ciclo, desplazar_ciclos)
import facturas
import notificaciones
import avisos
import seguridad

# ─── Logging ─────────────────────────────────────────────────────────────────
logger = logging.getLogger(__name__)

# ─── Constantes de UI ────────────────────────────────────────────────────────
RESPONSABLES   = ["Jose", "Jeanny"]
TIPOS          = ["Ingreso", "Egreso", "Transferencia"]
TIPOS_CUENTA   = ["Cuenta de Ahorro", "Tarjeta de Crédito", "Préstamo", "Fondo Inversión"]

CATEGORIAS = {
    "Ingreso":        ["Salario", "Freelance", "Inversiones", "Otros Ingresos"],
    "Egreso":         ["Hogar", "Alimentación", "Transporte", "Salud","Diezmo",
                       "Entretenimiento", "Deudas", "Ahorros", "Extras","Higiene Personal"],
    "Transferencia":  ["Pago TC", "Transferencia entre Cuentas", "Ahorro", "Inversión"],
}

COLORES = {
    "verde":    "#2ecc71",
    "amarillo": "#f39c12",
    "rojo":     "#e74c3c",
    "azul":     "#2c3e50",
    "gris":     "#95a5a6",
}

# Textos del botón principal del formulario (alta vs. edición)
BTN_GUARDAR_TXT    = [html.I(className="fas fa-save me-2"), "Guardar Transacción"]
BTN_ACTUALIZAR_TXT = [html.I(className="fas fa-sync-alt me-2"), "Actualizar Transacción"]

# Paleta Plotly personalizada
PLOTLY_COLORS = [
    "#2c3e50", "#3498db", "#2ecc71", "#e74c3c",
    "#f39c12", "#9b59b6", "#1abc9c", "#e67e22",
]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       INICIALIZACIÓN DE LA APP                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

app = dash.Dash(
    __name__,
    external_stylesheets=[
        dbc.themes.FLATLY,
        dbc.icons.FONT_AWESOME,
        "https://fonts.googleapis.com/css2?family=Nunito:wght@400;600;700;800&display=swap",
    ],
    suppress_callback_exceptions=True,
    title="💰 Finanzas JJ",
    meta_tags=[
        {"name": "viewport", "content": "width=device-width, initial-scale=1.0"},
        {"name": "description", "content": "Gestión de finanzas en pareja - Jose & Jeanny"},
    ],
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
<title>{titulo} — Finanzas JJ</title></head>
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
       font-weight:700;">Ir a Finanzas JJ</a>
  </div></body></html>"""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       COMPONENTES REUTILIZABLES                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
def crear_filtro_tiempo() -> dbc.Card:
    return dbc.Card([
        dbc.CardBody([
            dbc.Row([
                dbc.Col([
                    html.I(className="fas fa-calendar-alt me-2 text-primary"),
                    html.Strong("Filtrar Dashboard por Período:")
                ], width="auto", className="d-flex align-items-center mb-2 mb-md-0"),
                dbc.Col([
                    dbc.Select(
                        id="filtro-periodo",
                        options=[
                            {"label": "📅 Ciclo Actual", "value": "mes_actual"},
                            {"label": "🗓️ Trimestre (3 ciclos)", "value": "trimestre_actual"},
                            {"label": "📆 Año (12 ciclos)", "value": "anio_actual"},
                            {"label": "⏳ Todo el Historial", "value": "todo"},
                        ],
                        value="mes_actual",
                    )
                ], xs=12, md=4),
            ], align="center"),
            html.Div(id="rango-activo", className="fw-bold text-primary small mt-2"),
            html.Small(
                [
                    f"Un «mes» va del día {DIA_INICIO_CICLO} al "
                    f"{DIA_INICIO_CICLO - 1} del mes siguiente, porque los "
                    "sueldos entran a mitad de mes. ",
                    "Afecta a los gráficos, al semáforo y al gasto del período; "
                    "los saldos de cuentas y el patrimonio siempre muestran el "
                    "estado actual.",
                ],
                className="text-muted d-block",
            ),
        ])
    ], className="shadow-sm mb-4")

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

def kpi_card(titulo: str, valor: str, subtitulo: str, icono: str, color: str) -> dbc.Card:
    """Genera una tarjeta KPI con ícono y valor principal."""
    return dbc.Card(
        dbc.CardBody([
            html.Div([
                html.Div([
                    html.I(className=f"fas {icono} fa-2x", style={"color": color}),
                ], className="kpi-icon"),
                html.Div([
                    html.P(titulo, className="kpi-titulo text-muted mb-0"),
                    html.H4(valor, className="kpi-valor fw-bold mb-0"),
                    html.Small(subtitulo, className="text-muted"),
                ]),
            ], className="d-flex align-items-center gap-3"),
        ]),
        className="shadow-sm h-100 kpi-card",
        # Propiedad CSS personalizada: styles.css la usa para el borde lateral
        # y el tinte del círculo del icono, sin duplicar la paleta.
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

def usuario_actual() -> str:
    """
    Quién tiene la sesión abierta, o "" si se pide el layout fuera de una
    petición (al importar el módulo en las pruebas, por ejemplo).
    """
    try:
        return seguridad.usuario_en_sesion() or ""
    except RuntimeError:          # fuera del contexto de petición de Flask
        return ""


def crear_navbar(usuario: str = "") -> dbc.Navbar:
    return dbc.Navbar(
        dbc.Container([
            dbc.NavbarBrand([
                html.I(className="fas fa-wallet me-2"),
                # En un <span> y no suelto: encogida, la hoja de estilos
                # esconde el nombre y deja solo el icono.
                html.Span("Finanzas JJ", className="marca-texto"),
            ], className="fw-bold fs-4"),
            # Solo se ve en móvil y con la cinta encogida (lo gobierna
            # assets/navbar.js); devuelve la cinta a su tamaño normal.
            html.Button(
                html.I(className="fas fa-chevron-down"),
                id="btn-expandir-navbar", type="button",
                className="btn-expandir-navbar",
                title="Mostrar el menú", **{"aria-label": "Mostrar el menú"},
            ),
            dbc.Nav([
                dbc.NavItem(dbc.NavLink(
                    [html.I(className="fas fa-chart-pie me-1"), "Dashboard"],
                    href="#dashboard", external_link=True
                )),
                dbc.NavItem(dbc.NavLink(
                    [html.I(className="fas fa-plus-circle me-1"), "Registrar"],
                    href="#formulario", external_link=True
                )),
                dbc.NavItem(dbc.NavLink(
                    [html.I(className="fas fa-list me-1"), "Historial"],
                    href="#historial", external_link=True
                )),
                # NUEVO: Botón general de actualizar
                dbc.NavItem(
                    dbc.Button(
                        [html.I(className="fas fa-sync-alt me-2"), "Actualizar Todo"],
                        id="btn-refresh-global",
                        color="success",
                        className="ms-md-3 mt-2 mt-md-0 fw-bold",
                        size="sm",
                        n_clicks=0,
                    ),
                    className="d-flex align-items-center"
                ),
                # Quién está dentro y por dónde se sale. Un enlace normal, no un
                # callback: cerrar sesión lo resuelve Flask borrando la cookie.
                dbc.NavItem(
                    dbc.NavLink(
                        [html.I(className="fas fa-user-shield me-1"),
                         html.Span(usuario or "Sesión", className="me-2"),
                         html.I(className="fas fa-sign-out-alt me-1"),
                         "Salir"],
                        href="/salir", external_link=True, className="fw-bold",
                    ),
                    className="d-flex align-items-center",
                ),
            ], className="ms-auto", navbar=True),
        ], fluid=True),
        color="primary",
        dark=True,
        className="mb-4 shadow",
        sticky="top",
    )


def crear_tarjeta_validacion(usuario: str = "") -> dbc.Card:
    """Permite validar los gastos de ayer sin salir de la app."""
    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-clipboard-check me-2 text-success"),
            html.Strong("Validación diaria "),
            html.Span(id="fecha-validacion", className="text-muted fw-normal"),
        ]),
        dbc.CardBody([
            dbc.Alert(id="alerta-validacion", is_open=False, dismissable=True,
                      className="mb-3"),
            html.Div(id="resumen-validacion"),
            dbc.Row([
                dbc.Col([
                    dbc.Label("¿Quién valida?", html_for="inp-validador"),
                    dbc.Select(
                        id="inp-validador",
                        options=[{"label": r, "value": r} for r in RESPONSABLES],
                        # Quien ha iniciado sesión valida en su nombre: así una
                        # validación no se le atribuye al otro por despiste.
                        value=usuario if usuario in RESPONSABLES else RESPONSABLES[0],
                    ),
                ], xs=12, md=4),
                dbc.Col([
                    dbc.Label("\u00a0", className="d-none d-md-block"),
                    html.Div([
                        dbc.Button([html.I(className="fas fa-check me-2"),
                                    "Sí, está completo"],
                                   id="btn-validar-ok", color="success",
                                   className="me-2 mb-2", n_clicks=0),
                        dbc.Button([html.I(className="fas fa-pen me-2"),
                                    "Faltan gastos"],
                                   id="btn-validar-faltan", color="warning",
                                   className="mb-2", n_clicks=0),
                    ]),
                ], xs=12, md=8),
            ], align="end", id="controles-validacion"),
        ]),
    ], className="shadow-sm mb-4", id="validacion")


def crear_seccion_kpis() -> html.Div:
    return html.Div([
        html.H5([html.I(className="fas fa-tachometer-alt me-2"), "DASHBOARD"],
                className="text-primary fw-bold mb-3", id="dashboard"),
        dbc.Row(id="kpi-row", className="g-3 mb-4"),
    ])


def crear_formulario(usuario: str = "") -> dbc.Card:
    """Formulario de registro de transacciones — optimizado para móvil."""
    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-plus-circle me-2 text-success"),
            html.Strong("Registrar Nueva Transacción"),
        ]),
        dbc.CardBody([
            # Alerta de feedback
            dbc.Alert(id="alerta-formulario", is_open=False, dismissable=True, className="mb-3"),

            # ── Lectura automática de facturas ────────────────────────────
            dcc.Upload(
                id="subir-factura",
                children=html.Div([
                    html.I(className="fas fa-camera fa-lg me-2 text-primary"),
                    html.Span("Sube la foto del ticket o recibo ", className="fw-bold"),
                    html.Span("(o arrástralo aquí)", className="text-muted"),
                ]),
                className="zona-factura mb-2",
                multiple=False,
                accept="image/*,application/pdf",
            ),
            dcc.Loading(
                html.Div(id="alerta-factura"),
                type="dot", color="#2ecc71",
            ),

            dbc.Row([
                # Fila 1: Fecha y Responsable
                dbc.Col([
                    dbc.Label("📅 Fecha", html_for="inp-fecha"),
                    dbc.Input(
                        id="inp-fecha", type="date",
                        value=datetime.now().strftime("%Y-%m-%d"),
                        className="mb-3",
                    ),
                ], xs=12, sm=6),
                dbc.Col([
                    dbc.Label("👤 Responsable", html_for="inp-responsable"),
                    dbc.Select(
                        id="inp-responsable",
                        options=[{"label": r, "value": r} for r in RESPONSABLES],
                        # Por defecto, quien está dentro (se puede cambiar).
                        value=usuario if usuario in RESPONSABLES else RESPONSABLES[0],
                        className="mb-3",
                    ),
                ], xs=12, sm=6),

                # Fila 2: Tipo y Cuenta Origen
                dbc.Col([
                    dbc.Label("🔄 Tipo", html_for="inp-tipo"),
                    dbc.Select(
                        id="inp-tipo",
                        options=[{"label": t, "value": t} for t in TIPOS],
                        value="Egreso",
                        className="mb-3",
                    ),
                ], xs=12, sm=6),
                dbc.Col([
                    dbc.Label("🏦 Cuenta / Tarjeta", html_for="inp-cuenta"),
                    dbc.Select(
                        id="inp-cuenta",
                        # Las opciones las rellena el callback `actualizar_cuentas`
                        # desde el store. Antes se llamaba dos veces a la API de
                        # Google Sheets al importar el módulo.
                        options=[],
                        className="mb-3",
                    ),
                ], xs=12, sm=6),

                # Fila 3: Categoría y Subcategoría
                dbc.Col([
                    dbc.Label("📁 Categoría", html_for="inp-categoria"),
                    dbc.Select(
                        id="inp-categoria",
                        options=[{"label": c, "value": c} for c in CATEGORIAS["Egreso"]],
                        className="mb-3",
                    ),
                ], xs=12, sm=6),
                # Dos campos que se turnan según el Tipo (los alterna
                # `alternar_campo_destino`). En una transferencia el destino no
                # puede ser texto libre: tiene que coincidir letra por letra con
                # una cuenta registrada o el saldo destino no se actualiza, y
                # escribirlo a mano es pedir una errata.
                dbc.Col([
                    html.Div([
                        dbc.Label("🔖 Subcategoría (opcional)",
                                  html_for="inp-subcategoria"),
                        dbc.Input(
                            id="inp-subcategoria", type="text",
                            placeholder="Ej: Supermercado, Gasolina...",
                            className="mb-3",
                        ),
                    ], id="campo-subcategoria"),
                    html.Div([
                        dbc.Label("🏦 Cuenta destino", html_for="inp-destino"),
                        dbc.Select(
                            id="inp-destino", options=[],
                            placeholder="¿A qué cuenta entra el dinero?",
                            className="mb-3",
                        ),
                    ], id="campo-destino", style={"display": "none"}),
                ], xs=12, sm=6),

                # Fila 4: Monto y Detalle
                dbc.Col([
                    dbc.Label("💵 Monto (RD$)", html_for="inp-monto"),
                    dbc.InputGroup([
                        dbc.InputGroupText("$"),
                        dbc.Input(
                            id="inp-monto", type="number",
                            placeholder="0.00", min=0, step=0.01,
                            className="",
                        ),
                    ], className="mb-3"),
                ], xs=12, sm=6),
                dbc.Col([
                    dbc.Label("📝 Detalle / Descripción", html_for="inp-detalle"),
                    dbc.Input(
                        id="inp-detalle", type="text",
                        placeholder="Descripción breve...",
                        className="mb-3",
                    ),
                ], xs=12, sm=6),
            ]),

            # Campo oculto para ID de edición
            dcc.Store(id="store-id-edicion"),

            dbc.Row([
                dbc.Col([
                    dbc.Button(
                        BTN_GUARDAR_TXT,
                        id="btn-guardar",
                        color="success",
                        size="lg",
                        className="w-100",
                        n_clicks=0,
                    ),
                ], xs=12, sm=8, className="mx-auto"),
            ]),
        ]),
    ], className="shadow-sm mb-4", id="formulario")


def crear_tabla_historial() -> dbc.Card:
    return dbc.Card([
        dbc.CardHeader([
            dbc.Row([
                dbc.Col([
                    html.I(className="fas fa-history me-2"),
                    html.Strong("Historial de Transacciones"),
                ], xs=12, md=6),
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-sync-alt me-1"), "Actualizar"],
                        id="btn-refresh",
                        color="outline-primary",
                        size="sm",
                        n_clicks=0,
                        className="float-end",
                    ),
                ], xs=12, md=6),
            ], align="center"),
        ]),
        dbc.CardBody([
            dbc.Alert(id="alerta-tabla", is_open=False, dismissable=True, className="mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Select(
                        id="filtro-tipo",
                        options=[
                            {"label": "Todos los tipos", "value": ""},
                            *[{"label": t, "value": t} for t in TIPOS],
                        ],
                        value="",
                        className="mb-3",
                    ),
                ], xs=12, sm=4),
                dbc.Col([
                    dbc.Select(
                        id="filtro-responsable",
                        options=[
                            {"label": "Todos", "value": ""},
                            *[{"label": r, "value": r} for r in RESPONSABLES],
                        ],
                        value="",
                        className="mb-3",
                    ),
                ], xs=12, sm=4),
                dbc.Col([
                    dbc.Input(
                        id="filtro-busqueda",
                        type="text",
                        placeholder="🔍 Buscar...",
                        className="mb-3",
                    ),
                ], xs=12, sm=4),
            ]),
            dash_table.DataTable(
                id="tabla-transacciones",
                columns=[
                    {"name": "ID",           "id": "ID_Tx",        "deletable": False},
                    {"name": "Fecha",        "id": "Fecha",        "deletable": False},
                    {"name": "Responsable",  "id": "Responsable",  "deletable": False},
                    {"name": "Tipo",         "id": "Tipo",         "deletable": False},
                    {"name": "Categoría",    "id": "Categoria",    "deletable": False},
                    {"name": "Subcategoría", "id": "Subcategoria", "deletable": False},
                    {"name": "Cuenta",       "id": "Cuenta_Origen","deletable": False},
                    {"name": "Detalle",      "id": "Detalle",      "deletable": False},
                    # numeric + format: si el monto se guarda como texto con
                    # separador de miles, la columna se ordena alfabéticamente
                    # ("9.00" quedaría por encima de "1,000.00").
                    {"name": "Monto (RD$)",  "id": "Monto",        "deletable": False,
                     "type": "numeric",
                     "format": Format(group=Group.yes, precision=2, scheme=Scheme.fixed)},
                ],
                data=[],
                page_size=15,
                page_action="native",
                sort_action="native",
                filter_action="none",
                row_selectable="single",
                selected_rows=[],
                style_table={"overflowX": "auto"},
                style_header={
                    "backgroundColor": "#2c3e50",
                    "color": "white",
                    "fontWeight": "bold",
                    "fontSize": "13px",
                },
                style_cell={
                    "fontSize": "13px",
                    "padding": "8px",
                    "textAlign": "left",
                    "fontFamily": "Nunito, sans-serif",
                },
                style_data_conditional=[
                    {"if": {"row_index": "odd"},
                     "backgroundColor": "#f8f9fa"},
                    {"if": {"filter_query": '{Tipo} = "Ingreso"'},
                     "color": "#27ae60", "fontWeight": "600"},
                    {"if": {"filter_query": '{Tipo} = "Egreso"'},
                     "color": "#e74c3c"},
                    {"if": {"filter_query": '{Tipo} = "Transferencia"'},
                     "color": "#2980b9"},
                ],
                style_as_list_view=True,
            ),
            # Botones de acción (Editar / Eliminar)
            dbc.Row([
                dbc.Col([
                    dbc.Button(
                        [html.I(className="fas fa-edit me-1"), "Editar Seleccionada"],
                        id="btn-editar",
                        color="warning",
                        size="sm",
                        className="me-2",
                        n_clicks=0,
                        disabled=True,
                    ),
                    dbc.Button(
                        [html.I(className="fas fa-trash me-1"), "Eliminar Seleccionada"],
                        id="btn-eliminar",
                        color="danger",
                        size="sm",
                        n_clicks=0,
                        disabled=True,
                    ),
                ], className="mt-3"),
            ]),
        ]),
    ], className="shadow-sm mb-4", id="historial")


def crear_seccion_graficos() -> html.Div:
    return html.Div([
        html.H5([html.I(className="fas fa-chart-area me-2"), "ANÁLISIS Y PRESUPUESTO"],
                className="text-primary fw-bold mb-3"),
        dbc.Row([
            # Gráfico barras apiladas
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="fas fa-chart-bar me-2"),
                        "Ingresos vs. Egresos por Ciclo ",
                        html.Span(id="periodo-barras", className="text-muted fw-normal"),
                    ]),
                    dbc.CardBody([
                        dcc.Graph(id="grafico-ing-vs-egr", config={"displayModeBar": False}),
                    ]),
                ], className="shadow-sm h-100"),
            ], xs=12, lg=7, className="mb-4"),

            # Gráfico donut
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="fas fa-chart-pie me-2"),
                        "Gastos por Categoría ",
                        html.Span(id="periodo-donut", className="text-muted fw-normal"),
                    ]),
                    dbc.CardBody([
                        dcc.Graph(id="grafico-donut", config={"displayModeBar": False}),
                    ]),
                ], className="shadow-sm h-100"),
            ], xs=12, lg=5, className="mb-4"),
        ]),

        # Presupuesto vs. Realidad (Semáforo)
        dbc.Card([
            dbc.CardHeader([
                html.I(className="fas fa-traffic-light me-2"),
                "Presupuesto vs. Realidad — Semáforo ",
                html.Span(id="periodo-semaforo", className="text-muted fw-normal"),
            ]),
            dbc.CardBody([
                html.Div(id="tabla-presupuesto-semaforo"),
            ]),
        ], className="shadow-sm mb-4"),

        # Patrimonio y deudas
        dbc.Row([
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="fas fa-piggy-bank me-2"), "Estado Patrimonial"
                    ]),
                    dbc.CardBody([html.Div(id="tabla-patrimonio")]),
                ], className="shadow-sm"),
            ], xs=12, md=6, className="mb-4"),
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="fas fa-credit-card me-2"), "Deudas y Pasivos"
                    ]),
                    dbc.CardBody([html.Div(id="tabla-pasivos")]),
                ], className="shadow-sm"),
            ], xs=12, md=6, className="mb-4"),
        ]),
    ])
#15 modificar presupuesto mensual
def crear_formulario_presupuesto() -> dbc.Card:
    return dbc.Card([
        dbc.CardHeader([
            html.I(className="fas fa-sliders-h me-2 text-primary"),
            html.Strong("Modificar Presupuesto y Topes")
        ]),
        dbc.CardBody([
            dbc.Alert(id="alerta-presupuesto", is_open=False, dismissable=True, className="mb-3"),
            dbc.Row([
                dbc.Col([
                    dbc.Label("Categoría", html_for="inp-pres-cat"),
                    dbc.Select(
                        id="inp-pres-cat",
                        options=[{"label": c, "value": c} for c in CATEGORIAS["Egreso"]],
                        className="mb-3",
                    ),
                ], xs=12, md=4),
                dbc.Col([
                    dbc.Label("Presupuesto Asignado (RD$)", html_for="inp-pres-monto"),
                    dbc.Input(id="inp-pres-monto", type="number", min=0, step=0.01, placeholder="0.00", className="mb-3"),
                ], xs=12, md=4),
                dbc.Col([
                    dbc.Label("Tope de Ingresos (%)", html_for="inp-pres-porc"),
                    dbc.InputGroup([
                        dbc.Input(id="inp-pres-porc", type="number", min=0, max=100, step=0.1, placeholder="Ej: 15"),
                        dbc.InputGroupText("%")
                    ], className="mb-3")
                ], xs=12, md=4),
            ]),
            dbc.Button(
                [html.I(className="fas fa-save me-2"), "Actualizar Presupuesto"], 
                id="btn-guardar-presupuesto", color="primary", className="w-100"
            )
        ])
    ], className="shadow-sm mb-4", id="config-presupuesto")
#16 generar filas presupuesto mensual

def generar_filas_presupuesto(df_presupuesto: pd.DataFrame) -> list:
    if df_presupuesto.empty:
        return [html.Tr([html.Td("No hay datos de presupuesto", colSpan=7, className="text-center")])]
    
    filas = []
    for _, row in df_presupuesto.iterrows():
        cat = row.get("Categoria", "")
        presup = f"RD$ {row.get('Presupuesto_Asignado', 0):,.2f}"
        gasto = f"RD$ {row.get('Gasto_Real', 0):,.2f}"
        diff = f"RD$ {row.get('Diferencia', 0):,.2f}"
        
        # Nuevos campos de porcentaje
        tope = f"{row.get('Porcentaje_Tope', 0):.1f}%"
        pct_ingreso = f"{row.get('Pct_Ingreso_Real', 0):.1f}%"
        
        semaforo = row.get("Semaforo", "verde")
        
        # Colores Bootstrap
        if semaforo == "rojo":
            color_class = "danger"
        elif semaforo == "amarillo":
            color_class = "warning"
        else:
            color_class = "success"
            
        badge = dbc.Badge(semaforo.upper(), color=color_class, className="p-2 w-100")
        
        filas.append(html.Tr([
            html.Td(cat, className="fw-bold"),
            html.Td(presup),
            html.Td(gasto),
            html.Td(diff, className=f"text-{color_class} fw-bold"),
            html.Td(tope, className="text-primary text-center"), # Nueva columna (El tope que definiste)
            html.Td(pct_ingreso, className="fw-bold text-center"), # Nueva columna (Lo que llevas consumido)
            html.Td(badge, className="text-center align-middle")
        ]))
    return filas

# ── Layout completo ───────────────────────────────────────────────────────────

def servir_layout() -> dbc.Container:
    """
    Construye la página. Es una función, y no un valor fijo, porque necesita
    saber quién ha iniciado sesión: Dash la llama en cada carga, ya dentro de
    la petición, y así la navbar y los desplegables salen con su nombre.
    """
    usuario = usuario_actual()
    return dbc.Container([
        dcc.Interval(id="intervalo-refresh", interval=5 * 60 * 1000, n_intervals=0),
        dcc.Store(id="store-transacciones"),
        dcc.Store(id="store-balances"),
        dcc.Store(id="store-cuentas"),
        dcc.Store(id="store-rango-fechas"),
        dcc.Store(id="store-presupuesto-crudo"),
        dcc.Store(id="store-categoria-edicion"),
        dcc.Store(id="store-validaciones"),
        crear_navbar(usuario),

        crear_filtro_tiempo(), # NUEVO

        # Validación diaria (gastos del día anterior)
        crear_tarjeta_validacion(usuario),

        # Sección KPIs
        crear_seccion_kpis(),

        # Gráficos
        crear_seccion_graficos(),

        # NUEVO: Formulario para modificar el presupuesto y los topes
        dbc.Row([
            dbc.Col(crear_formulario_presupuesto(), xs=12)
        ]),
   
   

        # Formulario de registro
        dbc.Row([
            dbc.Col(crear_formulario(usuario), xs=12, lg=7),
            dbc.Col([
                dbc.Card([
                    dbc.CardHeader([
                        html.I(className="fas fa-lightbulb me-2 text-warning"),
                        html.Strong("Guía de Registro"),
                    ]),
                    dbc.CardBody([
                        html.P("💳 Tarjetas de Crédito:", className="fw-bold mb-1"),
                        html.Ul([
                            html.Li("Gastos TC → Tipo: Egreso, Cuenta: Nombre TC"),
                            html.Li("Pago TC → Tipo: Transferencia, Cuenta: Banco origen"),
                        ], className="small"),
                        html.Hr(),
                        html.P("🏦 Ahorros e Inversiones:", className="fw-bold mb-1"),
                        html.Ul([
                            html.Li("Depósito ahorro → Tipo: Transferencia"),
                            html.Li("Retiro → Tipo: Egreso desde cuenta de ahorro"),
                        ], className="small"),
                        html.Hr(),
                        html.P("↔️ Transferencias:", className="fw-bold mb-1"),
                        html.P(
                            "Al elegir Tipo: Transferencia aparece «Cuenta destino» "
                            "con tus cuentas. Elige a cuál entra el dinero y el saldo "
                            "se actualiza solo (un pago a la TC baja la deuda). Los "
                            "pagos a tarjetas y préstamos cuentan además como gasto "
                            "en la categoría «Deudas» del presupuesto.",
                            className="small text-muted",
                        ),
                        html.Hr(),
                        html.P("📅 Tip:", className="fw-bold mb-1"),
                        html.P(
                            "El ID de transacción se genera automáticamente con la fecha y hora actual.",
                            className="small text-muted"
                        ),
                    ]),
                ], className="shadow-sm"),
            ], xs=12, lg=5),
        ], className="mb-4"),
    



        # Tabla historial
        crear_tabla_historial(),

        # Modal de confirmación de eliminación
        dbc.Modal([
            dbc.ModalHeader("⚠️ Confirmar Eliminación"),
            dbc.ModalBody("¿Estás seguro de que deseas eliminar esta transacción? Esta acción no se puede deshacer."),
            dbc.ModalFooter([
                dbc.Button("Cancelar", id="btn-cancelar-eliminar", color="secondary", n_clicks=0),
                dbc.Button("Sí, Eliminar", id="btn-confirmar-eliminar", color="danger", n_clicks=0),
            ]),
        ], id="modal-eliminar", is_open=False),

        dcc.Store(id="store-id-a-eliminar"),

        html.Footer([
            html.Hr(),
            html.P(
                [
                    html.I(className="fas fa-heart text-danger me-1"),
                    f" Finanzas JJ — Jose & Jeanny © {datetime.now().year}"
                ],
                className="text-center text-muted small",
            ),
        ]),

    ], fluid=True, className="px-3 px-md-4")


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
    Input("btn-refresh", "n_clicks"),
    Input("btn-refresh-global", "n_clicks"),
)
def cargar_datos(n_intervals, n_hist, n_glob):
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

    def fmt(v): return f"RD$ {v:,.2f}"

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
            "Saldo actual en cuentas de ahorro", "fa-wallet", "#2ecc71"
        ), xs=12, sm=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Deuda Total TC", fmt(deuda_tc),
            sub_deuda, "fa-credit-card", "#e74c3c"
        ), xs=12, sm=6, lg=4, xxl=True),
    ]

    if hay_prestamos:
        cards.append(dbc.Col(kpi_card(
            "Deuda Total", fmt(deuda_total),
            f"Tarjetas {fmt(deuda_tc)} + préstamos {fmt(deuda_prest)}",
            "fa-file-invoice-dollar", "#c0392b"
        ), xs=12, sm=6, lg=4, xxl=True))

    cards += [
        dbc.Col(kpi_card(
            "Total Ahorrado", fmt(total_ahorro),
            "Saldo actual: ahorros + inversión", "fa-piggy-bank", "#3498db"
        ), xs=12, sm=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Presupuesto Consumido", f"{pct_presup}%",
            f"{etiqueta} · Gasto: {fmt(gasto_periodo)}", "fa-chart-line",
            "#f39c12" if pct_presup < 80 else "#e74c3c"
        ), xs=12, sm=6, lg=4, xxl=True),
        dbc.Col(kpi_card(
            "Presupuesto vs Ingresos", f"{pct_ingresos}%",
            sub_ingresos, "fa-scale-balanced", color_ingresos
        ), xs=12, sm=6, lg=4, xxl=True),
    ]
    return cards

    
# ── 3. Categorías dinámicas según Tipo ───────────────────────────────────────

@app.callback(
    Output("inp-categoria", "options"),
    Output("inp-categoria", "value"),
    Input("inp-tipo", "value"),
    Input("store-categoria-edicion", "data"),
)
def actualizar_categorias(tipo, cat_edicion):
    # Si la app arranca sin tipo seleccionado, usamos Egreso por defecto
    if not tipo:
        tipo = "Egreso"

    cats = list(CATEGORIAS.get(tipo, []))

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
# ── Callback Filtro de Tiempo en Memoria ──────────────────────────────────────

@app.callback(
    Output("store-rango-fechas", "data"),
    Input("filtro-periodo", "value"),
    prevent_initial_call=False
)
def filtrar_fechas_locales(periodo):
    if not periodo: periodo = "mes_actual"
    inicio, fin = obtener_fechas_filtro(periodo)
    return {"inicio": inicio, "fin": fin, "periodo": periodo,
            "etiquetas": etiquetas_ciclos_rango(inicio, fin)}

@app.callback(
    Output("rango-activo", "children"),
    Input("store-rango-fechas", "data"),
)
def mostrar_rango_activo(rango):
    """Muestra las fechas reales del período: el ciclo no es obvio de memoria."""
    if not rango or not rango.get("inicio"):
        return ""
    if rango.get("periodo") == "todo":
        return "Todas las transacciones registradas"
    n = len(rango.get("etiquetas") or [])
    sufijo = f"  ·  {n} ciclos" if n > 1 else ""
    return f"Del {fecha_es(rango['inicio'])} al {fecha_es(rango['fin'])}{sufijo}"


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

    categorias = CATEGORIAS.get(tipo or "Egreso", CATEGORIAS["Egreso"])
    resultado = facturas.extraer_factura(datos, media_type, categorias)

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
    if d["total"]:        resumen.append(("Total", f"RD$ {d['total']:,.2f}"))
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


# ── 6. Tabla de transacciones ─────────────────────────────────────────────────

@app.callback(
    Output("tabla-transacciones", "data"),
    Input("store-transacciones", "data"),
    Input("filtro-tipo", "value"),
    Input("filtro-responsable", "value"),
    Input("filtro-busqueda", "value"),
)
def actualizar_tabla(txs, filtro_tipo, filtro_resp, busqueda):
    if not txs:
        return []
    df = pd.DataFrame(txs)
    if df.empty:
        return []

    if filtro_tipo and "Tipo" in df.columns:
        df = df[df["Tipo"] == filtro_tipo]
    if filtro_resp and "Responsable" in df.columns:
        df = df[df["Responsable"] == filtro_resp]
    if busqueda and busqueda.strip() and not df.empty:
        texto = busqueda.strip().lower()
        mask = df.astype(str).apply(
            lambda col: col.str.lower().str.contains(texto, regex=False)
        ).any(axis=1)
        df = df[mask]

    # El monto se deja numérico y la DataTable aplica el formato. Antes se
    # convertía a texto aquí, lo que rompía el orden de la columna y obligaba
    # a volver a parsearlo al editar.
    if "Monto" in df.columns:
        df["Monto"] = pd.to_numeric(df["Monto"], errors="coerce").fillna(0)

    return df.to_dict("records")


# ── 7. Habilitar botones cuando hay fila seleccionada ────────────────────────

@app.callback(
    Output("btn-editar", "disabled"),
    Output("btn-eliminar", "disabled"),
    Input("tabla-transacciones", "selected_rows"),
)
def habilitar_botones(selected_rows):
    habilitado = not (selected_rows and len(selected_rows) > 0)
    return habilitado, habilitado


# ── 8. Editar fila seleccionada ───────────────────────────────────────────────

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
    Input("btn-editar", "n_clicks"),
    State("tabla-transacciones", "selected_rows"),
    State("tabla-transacciones", "data"),
    prevent_initial_call=True,
)
def cargar_edicion(n_clicks, selected_rows, data):
    sin_cambios = (no_update,) * 11
    if not n_clicks or not selected_rows or not data:
        return sin_cambios

    idx = selected_rows[0]
    if idx >= len(data):   # la tabla pudo refrescarse tras seleccionar la fila
        return sin_cambios
    fila = data[idx]

    try:
        monto_val = float(str(fila.get("Monto", 0)).replace(",", ""))
    except (TypeError, ValueError):
        monto_val = 0

    return (
        fila.get("Fecha", ""),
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
        {"categoria": fila.get("Categoria", ""), "n": n_clicks},
    )


# ── 9. Modal de eliminación ───────────────────────────────────────────────────

# El aviso de resultado se emite aquí mismo. Antes lo hacía un callback
# aparte que anunciaba "eliminada" por el simple hecho de pulsar Confirmar,
# aunque el borrado en Google Sheets hubiese fallado. Además se refrescan los
# datos: la fila borrada seguía a la vista hasta el refresco automático.
@app.callback(
    Output("modal-eliminar", "is_open"),
    Output("store-id-a-eliminar", "data"),
    Output("alerta-tabla", "children"),
    Output("alerta-tabla", "is_open"),
    Output("alerta-tabla", "color"),
    Output("tabla-transacciones", "selected_rows"),
    Output("intervalo-refresh", "n_intervals", allow_duplicate=True),
    Input("btn-eliminar", "n_clicks"),
    Input("btn-cancelar-eliminar", "n_clicks"),
    Input("btn-confirmar-eliminar", "n_clicks"),
    State("tabla-transacciones", "selected_rows"),
    State("tabla-transacciones", "data"),
    State("store-id-a-eliminar", "data"),
    State("intervalo-refresh", "n_intervals"),
    prevent_initial_call=True,
)
def manejar_modal_eliminar(n_elim, n_cancel, n_confirm, selected_rows, data,
                           id_a_eliminar, n_intervals):
    cerrar = (False, None) + (no_update,) * 5
    ctx = callback_context
    if not ctx.triggered:
        return cerrar

    triggered = ctx.triggered[0]["prop_id"]

    if "btn-eliminar" in triggered:
        if selected_rows and data and selected_rows[0] < len(data):
            fila = data[selected_rows[0]]
            return (True, fila.get("ID_Tx")) + (no_update,) * 5
        return cerrar

    if "btn-cancelar-eliminar" in triggered:
        return (False, None, no_update, False, no_update, no_update, no_update)

    if "btn-confirmar-eliminar" in triggered:
        if not id_a_eliminar:
            return cerrar
        try:
            exito = db.eliminar_transaccion(id_a_eliminar)
        except Exception:
            logger.exception("Error al eliminar la transacción")
            exito = False

        if exito:
            return (False, None, f"✅ Transacción {id_a_eliminar} eliminada.",
                    True, "success", [], (n_intervals or 0) + 1)
        return (False, None,
                f"❌ No se pudo eliminar la transacción {id_a_eliminar}.",
                True, "danger", no_update, no_update)

    return cerrar


# ── 11. Gráfico Ingresos vs. Egresos ─────────────────────────────────────────

@app.callback(
    Output("grafico-ing-vs-egr", "figure"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
)
def actualizar_grafico_mensual(txs, rango, cuentas_data=None):
    fig = go.Figure()
    fig.update_layout(_layout_base("Sin datos en el período seleccionado"))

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
        colores_bar = {"Ingreso": "#2ecc71", "Egreso": "#e74c3c"}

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

        layout = _layout_base()
        layout["xaxis"] = dict(layout["xaxis"], title="Ciclo",
                               categoryorder="array", categoryarray=orden_meses)
        layout["yaxis"] = dict(layout["yaxis"], title="Monto (RD$)")
        fig.update_layout(
            **layout,
            barmode="group",
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        )
        return fig
    except Exception as e:
        logger.error(f"Error en gráfico mensual: {e}")
        return fig


# ── 12. Gráfico Donut ─────────────────────────────────────────────────────────

@app.callback(
    Output("grafico-donut", "figure"),
    Input("store-transacciones", "data"),
    Input("store-rango-fechas", "data"),
    Input("store-cuentas", "data"),
)
def actualizar_donut(txs, rango, cuentas_data=None):
    fig = go.Figure()
    fig.update_layout(_layout_base("Sin egresos en el período seleccionado"))

    if not txs:
        return fig

    try:
        # Antes estaba fijo al mes en curso e ignoraba el filtro del dashboard.
        df = df_tx_periodo(txs, rango)
        if df.empty or not {"Tipo", "Monto", "Categoria"}.issubset(df.columns):
            return fig

        df_mes = (df[df["Tipo"] == "Egreso"]
                  .groupby("Categoria")["Monto"].sum().reset_index())

        # Los pagos de deuda (transferencias a tarjetas o préstamos) son gasto
        # del período: van en la misma categoría que usa el semáforo.
        pagos = pagos_a_deudas(df, cuentas_data)
        if pagos > 0:
            fila = pd.DataFrame([{"Categoria": CATEGORIA_DEUDAS, "Monto": pagos}])
            df_mes = (pd.concat([df_mes, fila], ignore_index=True)
                      .groupby("Categoria", as_index=False)["Monto"].sum())

        if df_mes.empty:
            return fig

        fig = go.Figure(go.Pie(
            labels=df_mes["Categoria"],
            values=df_mes["Monto"],
            hole=0.55,
            marker=dict(colors=PLOTLY_COLORS),
            textinfo="label+percent",
            hovertemplate="<b>%{label}</b><br>RD$ %{value:,.2f}<br>%{percent}<extra></extra>",
        ))
        fig.update_layout(
            **_layout_base(),
            annotations=[dict(
                text=f"<b>{etiqueta_periodo_corta(rango)}</b>",
                x=0.5, y=0.5, font_size=14,
                showarrow=False, font_color="#2c3e50"
            )],
            showlegend=True,
            legend=dict(orientation="h", yanchor="bottom", y=-0.3),
        )
        return fig
    except Exception as e:
        logger.error(f"Error en donut: {e}")
        return fig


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
        
        return dbc.Table(
            [
                html.Thead(html.Tr([
                    html.Th("Categoría"), html.Th("Presupuesto"), html.Th("Gastado"), 
                    html.Th("Diferencia"), html.Th("Tope (%)"), html.Th("Gasto vs Ingreso (%)"), html.Th("Semáforo"),
                ]), className="table-dark text-center align-middle"),
                html.Tbody(filas),
            ], responsive=True, striped=True, hover=True, size="sm"
        )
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
            html.Td(f"RD$ {float(r.get('Monto', 0)):,.2f}",
                    className="text-end fw-bold",
                    style={"color": "#e74c3c" if r.get("Tipo") == "Egreso" else "#27ae60"}),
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
            html.Strong(f"Egresos: RD$ {egresos:,.2f}", className="text-danger me-3"),
            html.Strong(f"Ingresos: RD$ {ingresos:,.2f}", className="text-success"),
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
    return texto, texto, texto


# ── 14. Tabla patrimonial ─────────────────────────────────────────────────────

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
        html.Li(f"{t.get('fecha') or 's/f'} · RD$ {float(t.get('monto') or 0):,.2f}"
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


@app.callback(
    Output("tabla-patrimonio", "children"),
    Output("tabla-pasivos", "children"),
    Input("store-balances", "data"),
)
def actualizar_patrimonio(balances):
    if not balances or "balances" not in balances:
        return dbc.Alert("Sin datos", color="secondary"), dbc.Alert("Sin datos", color="secondary")

    activos  = []
    pasivos  = []
    total_activos = total_deudas = 0.0

    for nombre, info in balances["balances"].items():
        tipo    = info.get("tipo", "")
        balance = info.get("balance", 0)

        if tipo in TIPOS_PASIVO:
            # La misma definición que usan los KPIs de deuda, no una copia:
            # calcularla aquí por segunda vez es justo lo que hacía que esta
            # tabla y el KPI enseñaran números distintos.
            monto = deuda_de(info)
            # En un pasivo el verde es deber cero, no un saldo positivo.
            color = "#27ae60" if monto < 0.005 else "#e74c3c"
            destino = pasivos
            total_deudas += monto
        else:
            monto   = abs(balance)
            color   = "#27ae60" if balance >= 0 else "#e74c3c"
            destino = activos
            # Con signo: una cuenta en rojo resta, no suma.
            total_activos += balance

        destino.append(html.Tr([
            html.Td(nombre, className="fw-semibold"),
            html.Td(tipo, className="text-muted small"),
            html.Td(f"RD$ {monto:,.2f}", style={"color": color}),
        ]))

    def make_table(rows, empty_msg, titulo_monto="Balance"):
        if not rows:
            return dbc.Alert(empty_msg, color="info")
        return dbc.Table(
            [
                html.Thead(html.Tr([html.Th("Cuenta"), html.Th("Tipo"), html.Th(titulo_monto)])),
                html.Tbody(rows),
            ],
            responsive=True, striped=True, size="sm",
        )

    def fila_total(texto, valor, fuerte=False):
        color = "#27ae60" if valor >= 0 else "#e74c3c"
        return html.Tr([
            html.Td(texto, colSpan=2, className="fw-bold"),
            html.Td(f"{'-' if valor < 0 else ''}RD$ {abs(valor):,.2f}",
                    className="fw-bold", style={"color": color}),
        ], className="table-light" if fuerte else "")

    neto = total_activos - total_deudas
    if activos:
        activos.append(fila_total("Total activos", total_activos))
        activos.append(fila_total("Menos deudas", -total_deudas))
        activos.append(fila_total("Patrimonio neto", neto, fuerte=True))
    if pasivos:
        # Una deuda es lo que se debe: siempre se enseña en rojo, aunque sea
        # un total, salvo que sea cero.
        pasivos.append(html.Tr([
            html.Td("Total deudas", colSpan=2, className="fw-bold"),
            html.Td(f"RD$ {total_deudas:,.2f}", className="fw-bold",
                    style={"color": "#27ae60" if total_deudas < 0.005 else "#e74c3c"}),
        ]))

    return (
        html.Div([avisar_ignoradas(balances.get("tx_ignoradas")),
                  make_table(activos, "No hay activos registrados.")]),
        make_table(pasivos, "No hay pasivos registrados. ¡Excelente! 🎉", "Deuda"),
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
    prevent_initial_call=True
)
def guardar_presupuesto(n_clicks, cat, monto, porc, n_intervals):
    if not cat or monto is None:
        return True, "Debes seleccionar una categoría e ingresar un monto.", "warning", no_update
    
    porc = float(porc) if porc else 0.0
    mes_actual = etiqueta_ciclo()   # etiqueta del ciclo en curso, no del mes natural
    
    exito = db.upsert_presupuesto(mes_actual, cat, float(monto), porc)
    if exito:
        # Aquí sumamos 1 a n_intervals para forzar la recarga global de tablas y gráficos
        return True, f"Presupuesto de {cat} actualizado a RD${monto} (Tope: {porc}%).", "success", n_intervals + 1
    
    return True, "Error al guardar el presupuesto en la base de datos.", "danger", no_update
# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          HELPERS PLOTLY                                   ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _layout_base(title: str = "") -> dict:
    """Layout base para todos los gráficos Plotly."""
    return dict(
        title=title,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Nunito, sans-serif", size=12, color="#2c3e50"),
        margin=dict(l=10, r=10, t=30, b=10),
        height=320,
        xaxis=dict(showgrid=False),
        yaxis=dict(showgrid=True, gridcolor="#ecf0f1"),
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
