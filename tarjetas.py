"""
tarjetas.py - Calendario de las tarjetas de crédito y sus avisos por Telegram.

Cada tarjeta puede llevar en la hoja de cuentas dos días del mes:

  • `Dia_Corte`        — cuando el banco cierra el estado de cuenta.
  • `Dia_Limite_Pago`  — cuando vence el pago de ese estado.

Con ellos la app sabe en qué punto del mes está cada tarjeta y avisa al grupo:

  1. **Dos días antes del corte**, para frenar compras o adelantar un pago.
  2. **Cada día después del corte** mientras el estado siga sin pagar, hasta la
     fecha límite incluida.
  3. **El día siguiente a la fecha límite**, una sola vez, si no se pagó.

¿Cuándo está pagado? Cuando lo transferido a la tarjeta después del corte
cubre lo que se debía al cortar, o cuando alguien lo marca a mano
(`Pago_Confirmado`, desde la app o con /pagada en Telegram). Lo que se debía
al cortar no se guarda en ningún sitio: se reconstruye desde la deuda de hoy
deshaciendo lo movido después del corte.

Todo lo de este módulo es cálculo puro sobre fechas y saldos, salvo
`enviar_alertas`, que es quien lee la base y manda el mensaje.
"""

import calendar
import logging
import threading
from datetime import date, timedelta

import pandas as pd

from database import deuda_de, _parse_monto, _resolver_cuenta_destino
import marca

logger = logging.getLogger(__name__)

TIPO_TARJETA = "Tarjeta de Crédito"

# Cuántos días antes del corte se avisa.
DIAS_AVISO_CORTE = 2

# Margen para dar un pago por completo: los céntimos de redondeo no pueden
# dejar una tarjeta «pendiente» para siempre.
TOLERANCIA = 0.5

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

# Estados, de más a menos urgente. La app y el bot los enseñan con estas
# etiquetas para que se hable de lo mismo en los dos sitios.
ETIQUETAS = {
    "vencida":     "Vencida",
    "pendiente":   "Pago pendiente",
    "corta_pronto": "Corta pronto",
    "pagada":      "Pagada",
    "al_dia":      "Al día",
    "sin_fechas":  "Sin fechas",
}


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               FECHAS                                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _en_mes(anio: int, mes: int, dia: int) -> date:
    """El día `dia` de ese mes, o el último si el mes es más corto (31 → 30)."""
    return date(anio, mes, min(dia, calendar.monthrange(anio, mes)[1]))


def _mes_siguiente(anio: int, mes: int, n: int = 1) -> tuple:
    total = anio * 12 + (mes - 1) + n
    return total // 12, total % 12 + 1


def proxima_fecha(dia: int, desde: date) -> date:
    """Primera fecha >= `desde` que cae en el día `dia` del mes."""
    candidata = _en_mes(desde.year, desde.month, dia)
    if candidata >= desde:
        return candidata
    anio, mes = _mes_siguiente(desde.year, desde.month)
    return _en_mes(anio, mes, dia)


def ultima_fecha(dia: int, hasta: date) -> date:
    """Última fecha <= `hasta` que cae en el día `dia` del mes."""
    candidata = _en_mes(hasta.year, hasta.month, dia)
    if candidata <= hasta:
        return candidata
    anio, mes = _mes_siguiente(hasta.year, hasta.month, -1)
    return _en_mes(anio, mes, dia)


def fecha_corta(d: date) -> str:
    """date(2026, 10, 5) -> '5 de octubre'."""
    return f"{d.day} de {MESES[d.month - 1]}"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          ESTADO DE UNA TARJETA                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _movido_desde(df_tx, nombre: str, balances: dict, desde: date) -> tuple:
    """
    (delta, pagos) de la tarjeta en lo registrado DESPUÉS de `desde`.

    `delta` es cuánto cambió la deuda por esos movimientos, con el mismo
    criterio que `calcular_balances`; `pagos`, lo que se le transfirió.
    """
    if df_tx is None or len(df_tx) == 0:
        return 0.0, 0.0
    if not isinstance(df_tx, pd.DataFrame):
        df_tx = pd.DataFrame(df_tx)
    if "Fecha" not in df_tx.columns:
        return 0.0, 0.0

    corte = desde.isoformat()
    delta = pagos = 0.0
    for _, tx in df_tx[df_tx["Fecha"].astype(str) > corte].iterrows():
        tipo = tx.get("Tipo", "")
        origen = str(tx.get("Cuenta_Origen", "") or "").strip()
        monto = _parse_monto(tx.get("Monto", 0))
        if origen not in balances:
            continue      # calcular_balances la descarta entera: aquí también
        if origen == nombre and tipo in ("Ingreso", "Egreso"):
            delta += monto
        elif tipo == "Transferencia":
            if origen == nombre:
                delta -= monto
            elif _resolver_cuenta_destino(tx, balances, origen) == nombre:
                delta -= monto
                pagos += monto
    return delta, pagos


def estado_tarjeta(nombre: str, info: dict, df_tx=None, balances=None,
                   hoy: date = None) -> dict:
    """
    En qué punto del mes está la tarjeta y qué se debe.

    `info` es la entrada de la tarjeta en `calcular_balances()["balances"]`;
    `balances`, el diccionario completo (para reconocer los pagos).
    """
    hoy = hoy or date.today()
    balances = balances if balances is not None else {nombre: info}
    deuda = deuda_de(info)
    limite = float(info.get("limite") or 0)
    dia_corte = int(info.get("dia_corte") or 0)
    dia_limite = int(info.get("dia_limite") or 0)

    estado = {
        "nombre": nombre, "deuda": deuda, "limite": limite,
        "disponible": max(0.0, limite - deuda) if limite > 0 else None,
        "uso": (min(1.0, deuda / limite) if limite > 0 else None),
        "dia_corte": dia_corte, "dia_limite": dia_limite,
        "proximo_corte": None, "dias_para_corte": None,
        "ultimo_corte": None, "fecha_limite": None, "dias_para_limite": None,
        "deuda_al_corte": None, "pagado": 0.0, "falta": None,
        "estado": "sin_fechas",
    }
    if not dia_corte:
        return estado

    proximo = proxima_fecha(dia_corte, hoy)
    ultimo = ultima_fecha(dia_corte, hoy)
    estado.update(proximo_corte=proximo, dias_para_corte=(proximo - hoy).days,
                  ultimo_corte=ultimo)

    if dia_limite:
        limite_pago = proxima_fecha(dia_limite, ultimo + timedelta(days=1))
        delta, pagos = _movido_desde(df_tx, nombre, balances, ultimo)
        al_corte = max(0.0, deuda - delta)
        confirmado = str(info.get("pago_confirmado") or "") > ultimo.isoformat()
        pagada = (al_corte <= TOLERANCIA or pagos >= al_corte - TOLERANCIA
                  or confirmado)
        estado.update(
            fecha_limite=limite_pago, dias_para_limite=(limite_pago - hoy).days,
            deuda_al_corte=al_corte, pagado=pagos,
            falta=0.0 if pagada else max(0.0, al_corte - pagos),
        )
        if ultimo < hoy:
            if pagada:
                if hoy <= limite_pago:
                    estado["estado"] = "pagada"
            elif hoy <= limite_pago:
                estado["estado"] = "pendiente"
            else:
                estado["estado"] = "vencida"
        if estado["estado"] != "sin_fechas":
            return estado

    estado["estado"] = ("corta_pronto"
                        if estado["dias_para_corte"] <= DIAS_AVISO_CORTE
                        else "al_dia")
    return estado


def estados_tarjetas(balances: dict, df_tx=None, hoy: date = None) -> list:
    """Estado de cada tarjeta de crédito de `calcular_balances()`."""
    cuentas = (balances or {}).get("balances", {}) or {}
    return [estado_tarjeta(nombre, info, df_tx, cuentas, hoy)
            for nombre, info in cuentas.items()
            if info.get("tipo") == TIPO_TARJETA]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               AVISOS                                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _rd(v) -> str:
    return marca.moneda(v)


def _esc(texto) -> str:
    import html
    return html.escape(str(texto or ""))


def avisos_del_dia(estados: list, hoy: date = None) -> list:
    """
    Los avisos que tocan hoy, uno por tarjeta, en texto HTML de Telegram.
    Lista vacía si hoy no toca avisar de nada.
    """
    hoy = hoy or date.today()
    avisos = []
    for e in estados:
        nombre = f"<b>{_esc(e['nombre'])}</b>"
        if e["estado"] == "pendiente":
            dias = e["dias_para_limite"]
            cuando = ("<b>¡vence hoy!</b>" if dias == 0 else
                      "vence <b>mañana</b>" if dias == 1 else
                      f"faltan <b>{dias} días</b>")
            lineas = [f"⏰ {nombre}: pago pendiente, {cuando} "
                      f"({fecha_corta(e['fecha_limite'])}).",
                      f"   Al corte: {_rd(e['deuda_al_corte'])}"]
            if e["pagado"] > 0:
                lineas[-1] += f" · pagado {_rd(e['pagado'])}"
            lineas.append(f"   Falta: <b>{_rd(e['falta'])}</b>")
            avisos.append("\n".join(lineas))
        elif (e["estado"] == "vencida"
              and hoy == e["fecha_limite"] + timedelta(days=1)):
            avisos.append(f"🚨 {nombre}: se pasó la fecha límite "
                          f"({fecha_corta(e['fecha_limite'])}) y falta "
                          f"<b>{_rd(e['falta'])}</b>. Págala cuanto antes "
                          "para evitar recargos.")
        if e["dias_para_corte"] == DIAS_AVISO_CORTE:
            linea = (f"✂️ {nombre} corta en {DIAS_AVISO_CORTE} días "
                     f"({fecha_corta(e['proximo_corte'])}). "
                     f"Deuda actual: <b>{_rd(e['deuda'])}</b>")
            if e["disponible"] is not None:
                linea += f" · disponible {_rd(e['disponible'])}"
            avisos.append(linea + ".")
    return avisos


def mensaje_del_dia(estados: list, hoy: date = None) -> str:
    """Un único mensaje con todos los avisos del día, o '' si no hay."""
    hoy = hoy or date.today()
    avisos = avisos_del_dia(estados, hoy)
    if not avisos:
        return ""
    return "\n\n".join([f"💳 <b>Tarjetas · {fecha_corta(hoy)}</b>"] + avisos)


# El cron puede llamar dos veces el mismo día (un reintento, una prueba a
# mano): se recuerda qué día se avisó ya, para no repetir el mensaje.
_avisado = set()
_avisado_lock = threading.Lock()


def enviar_alertas(db, hoy: date = None, forzar: bool = False) -> dict:
    """
    Lee cuentas y transacciones, calcula los avisos de hoy y los manda al
    grupo de Telegram. Lo dispara `/tareas/alertas-tarjetas` una vez al día.
    """
    import avisos

    hoy = hoy or date.today()
    with _avisado_lock:
        if hoy in _avisado and not forzar:
            return {"ok": True, "enviado": False,
                    "motivo": "Ya se avisó hoy (añade &forzar=1 para repetir)."}

    try:
        df_tx = db.get_transacciones(limit=None)
        balances = db.calcular_balances(df_tx=df_tx, df_ctas=db.get_cuentas())
        estados = estados_tarjetas(balances, df_tx, hoy)
    except Exception as e:
        logger.exception("No se pudieron calcular los avisos de las tarjetas")
        return {"ok": False, "error": str(e)}

    texto = mensaje_del_dia(estados, hoy)
    resumen = {e["nombre"]: e["estado"] for e in estados}
    if not texto:
        return {"ok": True, "enviado": False, "tarjetas": resumen,
                "motivo": "Hoy no toca avisar de ninguna tarjeta."}

    enviado = avisos.enviar_telegram(texto)
    if enviado:
        with _avisado_lock:
            _avisado.add(hoy)
    return {"ok": enviado, "enviado": enviado, "tarjetas": resumen,
            **({} if enviado else {"error": "Telegram no aceptó el mensaje "
                                            "(revisa el log)."})}
