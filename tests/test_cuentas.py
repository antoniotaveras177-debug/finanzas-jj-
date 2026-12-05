"""
Gestión de cuentas desde la app y las dos rutas nuevas que no exigen sesión
(el webhook de Telegram y el cron de avisos de tarjetas).
"""

import json

import pytest

import bot_telegram
import notificaciones
import tarjetas
from conftest import textos

TC = "Tarjeta de Crédito"
CUENTAS = [
    {"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": TC, "Balance_Inicial": 0,
     "Limite_Credito": 50_000, "Disponible_Credito": 40_000,
     "Disponible_Actualizado": "2026-09-01", "Dia_Corte": 5, "Dia_Limite_Pago": 25},
    {"Nombre_Cuenta": "Banco", "Tipo_Cuenta": "Cuenta de Ahorro", "Balance_Inicial": 1_000},
]


# ── Rutas abiertas: cada una se defiende sola ────────────────────────────────

def test_el_webhook_sin_secreto_configurado_queda_deshabilitado(cliente, monkeypatch):
    monkeypatch.setattr(bot_telegram, "SECRETO_WEBHOOK", "")
    assert cliente.post("/telegram/webhook", json={}).status_code == 503


def test_el_webhook_rechaza_un_secreto_equivocado(cliente, monkeypatch, db_doble):
    monkeypatch.setattr(bot_telegram, "SECRETO_WEBHOOK", "s3creto")
    r = cliente.post("/telegram/webhook", json={"message": {"text": "/gasto 5"}},
                     headers={"X-Telegram-Bot-Api-Secret-Token": "otro"})
    assert r.status_code == 403
    assert db_doble.insertadas == []


def test_el_webhook_con_el_secreto_contesta_en_el_cuerpo(cliente, monkeypatch, db_doble):
    monkeypatch.setattr(bot_telegram, "SECRETO_WEBHOOK", "s3creto")
    monkeypatch.setattr(bot_telegram, "USUARIOS", {"111": "Jose"})
    r = cliente.post("/telegram/webhook",
                     json={"message": {"text": "/ayuda", "chat": {"id": 111},
                                       "from": {"id": 111}}},
                     headers={"X-Telegram-Bot-Api-Secret-Token": "s3creto"})
    assert r.status_code == 200
    assert r.get_json()["method"] == "sendMessage"


def test_un_error_en_el_webhook_no_devuelve_500(cliente, monkeypatch):
    # Un 500 haría que Telegram reintentara el mismo mensaje sin parar.
    monkeypatch.setattr(bot_telegram, "SECRETO_WEBHOOK", "s3creto")
    def revienta(*a, **k): raise RuntimeError("boom")
    monkeypatch.setattr(bot_telegram, "procesar_update", revienta)
    r = cliente.post("/telegram/webhook", json={},
                     headers={"X-Telegram-Bot-Api-Secret-Token": "s3creto"})
    assert r.status_code == 200


def test_el_cron_de_tarjetas_exige_el_token(cliente, monkeypatch):
    monkeypatch.setattr(notificaciones, "TOKEN_TAREAS", "")
    assert cliente.get("/tareas/alertas-tarjetas").status_code == 503
    monkeypatch.setattr(notificaciones, "TOKEN_TAREAS", "tok")
    assert cliente.get("/tareas/alertas-tarjetas?token=mal").status_code == 403


def test_el_cron_de_tarjetas_avisa(cliente, monkeypatch, db_doble):
    monkeypatch.setattr(notificaciones, "TOKEN_TAREAS", "tok")
    monkeypatch.setattr(tarjetas, "_avisado", set())
    enviados = []
    monkeypatch.setattr("avisos.enviar_telegram", lambda t: enviados.append(t) or True)
    db_doble.cuentas = CUENTAS

    r = cliente.get("/tareas/alertas-tarjetas?token=tok&fecha=2026-10-10")
    assert r.status_code == 200 and r.get_json()["enviado"] is True
    assert "TC Qik" in enviados[0]


# ── Actualizar tarjeta ────────────────────────────────────────────────────────

SALIDAS_TC = [("alerta-tc", "children"), ("alerta-tc", "color"),
              ("alerta-tc", "is_open"), ("intervalo-refresh", "n_intervals")]


def guardar_tc(llamar, boton="btn-tc-guardar", **campos):
    valores = {"inp-tc-sel": "TC Qik", "inp-tc-limite": 50_000,
               "inp-tc-disponible": 40_000, "inp-tc-corte": 5,
               "inp-tc-limite-pago": 25, **campos}
    return llamar(
        SALIDAS_TC,
        [("btn-tc-guardar", "n_clicks", 1), ("btn-tc-pagada", "n_clicks", 1)],
        [(k, "value", v) for k, v in valores.items()]
        + [("store-cuentas", "data", CUENTAS), ("intervalo-refresh", "n_intervals", 0),
           ("inp-tc-banco", "value", None), ("inp-tc-red", "value", None)],
        [f"{boton}.n_clicks"],
    )


def test_cambiar_solo_los_dias_no_toca_el_disponible(llamar, db_doble):
    guardar_tc(llamar, **{"inp-tc-corte": 7, "inp-tc-limite-pago": 27})
    nombre, cambios = db_doble.cuentas_actualizadas[0]
    assert nombre == "TC Qik"
    assert cambios == {"Dia_Corte": 7, "Dia_Limite_Pago": 27}


def test_un_disponible_nuevo_se_guarda_con_la_fecha_de_hoy(llamar, db_doble):
    from datetime import date
    guardar_tc(llamar, **{"inp-tc-disponible": 30_000})
    cambios = db_doble.cuentas_actualizadas[0][1]
    assert cambios["Disponible_Credito"] == 30_000
    assert cambios["Disponible_Actualizado"] == date.today().isoformat()


@pytest.mark.parametrize("campos", [
    {"inp-tc-disponible": 60_000},      # más disponible que límite
    {"inp-tc-corte": 32},                # día imposible
    {"inp-tc-limite-pago": 2.5},
])
def test_datos_imposibles_no_se_guardan(llamar, db_doble, campos):
    r = guardar_tc(llamar, **campos)
    assert r["alerta-tc"]["color"] == "danger"
    assert db_doble.cuentas_actualizadas == []


def test_ya_la_pague_marca_el_pago(llamar, db_doble):
    guardar_tc(llamar, boton="btn-tc-pagada")
    assert list(db_doble.cuentas_actualizadas[0][1]) == ["Pago_Confirmado"]


# ── Cuadrar patrimonio ────────────────────────────────────────────────────────

def test_cuadrar_saldo_mueve_el_inicial_lo_justo(app_mod, llamar, db_doble):
    # Saldo de la app: 1.000 inicial + 500 de ingreso = 1.500. El banco dice 1.800.
    db_doble.cuentas = CUENTAS
    db_doble.transacciones = [{"ID_Tx": "TX-1", "Fecha": "2026-10-01", "Tipo": "Ingreso",
                               "Cuenta_Origen": "Banco", "Monto": 500}]
    balances = db_doble.calcular_balances()
    r = llamar(
        [("alerta-pat", "children"), ("alerta-pat", "color"),
         ("alerta-pat", "is_open"), ("intervalo-refresh", "n_intervals")],
        [("btn-pat-guardar", "n_clicks", 1)],
        [("inp-pat-cuenta", "value", "Banco"), ("inp-pat-saldo", "value", 1_800),
         ("store-cuentas", "data", CUENTAS), ("store-balances", "data", balances),
         ("intervalo-refresh", "n_intervals", 0)],
        ["btn-pat-guardar.n_clicks"],
    )
    assert db_doble.cuentas_actualizadas == [("Banco", {"Balance_Inicial": 1_300.0})]
    assert r["alerta-pat"]["color"] == "success"


# ── Agregar y quitar ──────────────────────────────────────────────────────────

SALIDAS_NC = [("alerta-nc", "children"), ("alerta-nc", "color"), ("alerta-nc", "is_open"),
              ("intervalo-refresh", "n_intervals"), ("inp-nc-nombre", "value")]


def nueva(llamar, **campos):
    valores = {"inp-nc-nombre": "TC Popular", "inp-nc-tipo": TC, "inp-nc-saldo": None,
               "inp-nc-limite": 80_000, "inp-nc-disponible": 70_000,
               "inp-nc-corte": 20, "inp-nc-limite-pago": 12, **campos}
    return llamar(SALIDAS_NC, [("btn-nc-guardar", "n_clicks", 1)],
                  [(k, "value", v) for k, v in valores.items()]
                  + [("store-cuentas", "data", CUENTAS),
                     ("intervalo-refresh", "n_intervals", 0)],
                  ["btn-nc-guardar.n_clicks"])


def test_agregar_tarjeta_con_su_limite_y_sus_dias(llamar, db_doble):
    nueva(llamar)
    datos = db_doble.cuentas_insertadas[0]
    assert datos["Nombre_Cuenta"] == "TC Popular" and datos["Tipo_Cuenta"] == TC
    assert datos["Limite_Credito"] == 80_000 and datos["Disponible_Credito"] == 70_000
    assert datos["Dia_Corte"] == 20 and datos["Dia_Limite_Pago"] == 12
    assert datos["Balance_Inicial"] == 0, "con límite, la deuda sale del banco"


def test_no_se_repite_un_nombre(llamar, db_doble):
    r = nueva(llamar, **{"inp-nc-nombre": " tc qik "})
    assert r["alerta-nc"]["color"] == "danger"
    assert db_doble.cuentas_insertadas == []


def test_agregar_cuenta_de_ahorro_ignora_los_campos_de_tarjeta(llamar, db_doble):
    nueva(llamar, **{"inp-nc-nombre": "Fondo", "inp-nc-tipo": "Fondo Inversión",
                     "inp-nc-saldo": 5_000})
    datos = db_doble.cuentas_insertadas[0]
    assert datos == {"Nombre_Cuenta": "Fondo", "Tipo_Cuenta": "Fondo Inversión",
                     "Balance_Inicial": 5_000}


SALIDAS_DEL = [("modal-eliminar-cuenta", "is_open"), ("texto-eliminar-cuenta", "children"),
               ("store-cuenta-a-eliminar", "data"), ("alerta-del", "children"),
               ("alerta-del", "color"), ("alerta-del", "is_open"),
               ("intervalo-refresh", "n_intervals")]


def quitar(llamar, boton, pendiente=None):
    return llamar(
        SALIDAS_DEL,
        [("btn-del-cuenta", "n_clicks", 1), ("btn-del-cancelar", "n_clicks", 0),
         ("btn-del-confirmar", "n_clicks", 1)],
        [("inp-del-cuenta", "value", "TC Qik"),
         ("store-cuenta-a-eliminar", "data", pendiente),
         ("store-transacciones", "data",
          [{"Cuenta_Origen": "TC Qik"}, {"Cuenta_Origen": "Banco"}]),
         ("intervalo-refresh", "n_intervals", 0)],
        [f"{boton}.n_clicks"])


def test_quitar_pregunta_antes_y_avisa_de_los_movimientos(llamar, db_doble):
    r = quitar(llamar, "btn-del-cuenta")
    assert r["modal-eliminar-cuenta"]["is_open"] is True
    assert "1 movimiento" in json.dumps(r["texto-eliminar-cuenta"]["children"],
                                        ensure_ascii=False)
    assert db_doble.cuentas_eliminadas == []


def test_confirmar_quita_la_cuenta(llamar, db_doble):
    quitar(llamar, "btn-del-confirmar", pendiente="TC Qik")
    assert db_doble.cuentas_eliminadas == ["TC Qik"]


# ── Vista ─────────────────────────────────────────────────────────────────────

def test_la_cifra_grande_es_el_mismo_patrimonio_que_la_tabla(app_mod, db_doble):
    db_doble.cuentas = CUENTAS
    balances = db_doble.calcular_balances()
    activos, deudas = app_mod.totales_patrimonio(balances)
    hero = textos(app_mod.actualizar_hero(balances))
    tabla = json.dumps(app_mod.actualizar_patrimonio(balances)[0].to_plotly_json(),
                       default=str)
    neto = f"RD$ {abs(activos - deudas):,.2f}"
    assert neto in hero and neto in tabla


def test_inicio_avisa_de_la_tarjeta_por_pagar(app_mod, db_doble):
    db_doble.cuentas = CUENTAS
    lista, avisos_inicio = app_mod.actualizar_tarjetas(db_doble.calcular_balances(), [])
    assert "TC Qik" in textos(lista)
    # Pendiente o no según el día en que corra: lo que no puede es inventarse
    # un aviso para una tarjeta al día.
    assert avisos_inicio is None or "TC Qik" in textos(avisos_inicio)
