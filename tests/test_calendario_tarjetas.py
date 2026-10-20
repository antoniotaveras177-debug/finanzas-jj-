"""
Calendario de las tarjetas: corte, fecha límite y los avisos por Telegram.

Aquí las fechas sí van escritas a mano: todo lo de tarjetas.py recibe `hoy`
como argumento, así que el resultado no depende del día en que corra la CI
(ni del ciclo financiero, que estas cuentas no usan).
"""

from datetime import date

import pytest

import tarjetas as T
from conftest import DobleDB

TC = "Tarjeta de Crédito"


def tarjeta(nombre="TC Qik", corte=5, limite=25, deuda=10_000, tope=50_000,
            confirmado=""):
    """
    Una tarjeta con tope: la deuda es tope − disponible, como en el banco.

    El disponible se miró el 1 de septiembre, antes de todo lo que registran
    las pruebas, así que cada pago o compra de abajo mueve la deuda.
    """
    return {"Nombre_Cuenta": nombre, "Tipo_Cuenta": TC, "Balance_Inicial": 0,
            "Limite_Credito": tope, "Disponible_Credito": tope - deuda,
            "Disponible_Actualizado": "2026-09-01",
            "Dia_Corte": corte, "Dia_Limite_Pago": limite,
            "Pago_Confirmado": confirmado}


BANCO = {"Nombre_Cuenta": "Banco", "Tipo_Cuenta": "Cuenta de Ahorro",
         "Balance_Inicial": 100_000}


def estado(hoy, cuentas, transacciones=(), nombre="TC Qik"):
    db = DobleDB(cuentas=list(cuentas), transacciones=list(transacciones))
    balances = db.calcular_balances()
    estados = {e["nombre"]: e for e in T.estados_tarjetas(balances, db.get_transacciones(None), hoy)}
    return estados[nombre]


def pago(fecha, monto, tarjeta_="TC Qik"):
    return {"ID_Tx": f"TX-{fecha}", "Fecha": fecha, "Tipo": "Transferencia",
            "Categoria": "Pago TC", "Subcategoria": tarjeta_,
            "Cuenta_Origen": "Banco", "Monto": monto}


def compra(fecha, monto, tarjeta_="TC Qik"):
    return {"ID_Tx": f"TX-c{fecha}", "Fecha": fecha, "Tipo": "Egreso",
            "Categoria": "Hogar", "Cuenta_Origen": tarjeta_, "Monto": monto}


# ── Fechas ────────────────────────────────────────────────────────────────────

def test_el_dia_31_cae_en_el_ultimo_dia_de_los_meses_cortos():
    assert T.proxima_fecha(31, date(2026, 2, 10)) == date(2026, 2, 28)
    assert T.ultima_fecha(31, date(2026, 4, 15)) == date(2026, 3, 31)


def test_la_fecha_limite_puede_caer_el_mes_siguiente_al_corte():
    e = estado(date(2026, 10, 25), [tarjeta(corte=20, limite=12), BANCO])
    assert e["ultimo_corte"] == date(2026, 10, 20)
    assert e["fecha_limite"] == date(2026, 11, 12)


# ── Estados ───────────────────────────────────────────────────────────────────

def test_dos_dias_antes_del_corte_corta_pronto():
    e = estado(date(2026, 11, 3), [tarjeta(corte=5, limite=25), BANCO],
               [pago("2026-10-20", 10_000)])
    assert e["estado"] == "corta_pronto"
    assert e["dias_para_corte"] == 2


def test_despues_del_corte_sin_pagar_queda_pendiente():
    e = estado(date(2026, 10, 10), [tarjeta(corte=5, limite=25), BANCO])
    assert e["estado"] == "pendiente"
    assert e["dias_para_limite"] == 15
    assert e["falta"] == pytest.approx(10_000)


def test_un_pago_que_cubre_lo_del_corte_la_da_por_pagada():
    # Con el disponible mirado antes del corte, el pago posterior baja la deuda.
    cuentas = [tarjeta(), BANCO]
    e = estado(date(2026, 10, 10), cuentas, [pago("2026-10-08", 10_000)])
    assert e["estado"] == "pagada"


def test_un_pago_parcial_no_basta():
    cuentas = [tarjeta(), BANCO]
    e = estado(date(2026, 10, 10), cuentas, [pago("2026-10-08", 4_000)])
    assert e["estado"] == "pendiente"
    assert e["pagado"] == pytest.approx(4_000)
    assert e["falta"] == pytest.approx(6_000)


def test_las_compras_despues_del_corte_no_son_del_estado_de_cuenta():
    # Se paga lo que había al cortar; lo comprado después va al mes que viene.
    cuentas = [tarjeta(), BANCO]
    e = estado(date(2026, 10, 10), cuentas,
               [pago("2026-10-08", 10_000), compra("2026-10-09", 3_000)])
    assert e["deuda"] == pytest.approx(3_000)
    assert e["deuda_al_corte"] == pytest.approx(10_000)
    assert e["estado"] == "pagada"


def test_marcarla_pagada_a_mano_silencia_los_recordatorios():
    e = estado(date(2026, 10, 10), [tarjeta(confirmado="2026-10-07"), BANCO])
    assert e["estado"] == "pagada"


def test_la_marca_manual_de_un_mes_anterior_no_cuenta():
    e = estado(date(2026, 10, 10), [tarjeta(confirmado="2026-09-20"), BANCO])
    assert e["estado"] == "pendiente"


def test_sin_deuda_al_corte_no_hay_nada_que_pagar():
    e = estado(date(2026, 10, 10), [tarjeta(deuda=0), BANCO])
    assert e["estado"] == "pagada"


def test_pasada_la_fecha_limite_sin_pagar_esta_vencida():
    e = estado(date(2026, 10, 27), [tarjeta(corte=5, limite=25), BANCO])
    assert e["estado"] == "vencida"


def test_sin_dia_de_corte_no_se_inventa_nada():
    e = estado(date(2026, 10, 10), [tarjeta(corte="", limite=""), BANCO])
    assert e["estado"] == "sin_fechas"
    assert T.avisos_del_dia([e], date(2026, 10, 10)) == []


# ── Avisos ────────────────────────────────────────────────────────────────────

def test_avisa_dos_dias_antes_del_corte_y_no_tres():
    cuentas = [tarjeta(corte=5, limite=25), BANCO]
    pagos = [pago("2026-10-20", 10_000)]
    assert T.avisos_del_dia([estado(date(2026, 11, 2), cuentas, pagos)],
                            date(2026, 11, 2)) == []
    avisos = T.avisos_del_dia([estado(date(2026, 11, 3), cuentas, pagos)],
                              date(2026, 11, 3))
    assert len(avisos) == 1 and "corta en 2 días" in avisos[0]


@pytest.mark.parametrize("dia", [6, 15, 24, 25])
def test_recuerda_cada_dia_entre_el_corte_y_la_fecha_limite(dia):
    hoy = date(2026, 10, dia)
    avisos = T.avisos_del_dia([estado(hoy, [tarjeta(), BANCO])], hoy)
    assert len(avisos) == 1 and "pago pendiente" in avisos[0]


def test_el_dia_limite_dice_que_vence_hoy():
    hoy = date(2026, 10, 25)
    assert "vence hoy" in T.avisos_del_dia([estado(hoy, [tarjeta(), BANCO])], hoy)[0]


def test_pagada_deja_de_recordar():
    hoy = date(2026, 10, 15)
    e = estado(hoy, [tarjeta(confirmado="2026-10-14"), BANCO])
    assert T.avisos_del_dia([e], hoy) == []


def test_el_vencimiento_se_avisa_una_sola_vez():
    assert len(T.avisos_del_dia([estado(date(2026, 10, 26), [tarjeta(), BANCO])],
                                date(2026, 10, 26))) == 1
    assert T.avisos_del_dia([estado(date(2026, 10, 28), [tarjeta(), BANCO])],
                            date(2026, 10, 28)) == []


def test_el_nombre_de_la_tarjeta_se_escapa_en_el_html():
    hoy = date(2026, 10, 10)
    e = estado(hoy, [tarjeta(nombre="TC <A&B>"), BANCO], nombre="TC <A&B>")
    assert "TC &lt;A&amp;B&gt;" in T.mensaje_del_dia([e], hoy)


# ── Envío ─────────────────────────────────────────────────────────────────────

def test_enviar_alertas_manda_un_mensaje_y_no_lo_repite(monkeypatch):
    enviados = []
    monkeypatch.setattr("avisos.enviar_telegram", lambda t: enviados.append(t) or True)
    monkeypatch.setattr(T, "_avisado", set())
    db = DobleDB(cuentas=[tarjeta(), BANCO])
    hoy = date(2026, 10, 10)

    assert T.enviar_alertas(db, hoy)["enviado"] is True
    assert T.enviar_alertas(db, hoy)["enviado"] is False
    assert T.enviar_alertas(db, hoy, forzar=True)["enviado"] is True
    assert len(enviados) == 2 and "TC Qik" in enviados[0]


def test_sin_nada_que_avisar_no_se_escribe_al_grupo(monkeypatch):
    enviados = []
    monkeypatch.setattr("avisos.enviar_telegram", lambda t: enviados.append(t) or True)
    monkeypatch.setattr(T, "_avisado", set())
    db = DobleDB(cuentas=[tarjeta(corte=5, limite=25), BANCO],
                 transacciones=[pago("2026-10-20", 10_000)])

    resultado = T.enviar_alertas(db, date(2026, 10, 28))
    assert resultado["ok"] and not resultado["enviado"]
    assert enviados == []
