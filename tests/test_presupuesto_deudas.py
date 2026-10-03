"""Los pagos de deuda consumen presupuesto en la categoría «Deudas».

Un pago de tarjeta o de préstamo se registra como Transferencia, que es lo
que hace bajar la deuda de la cuenta destino. Pero ese dinero sale igual que
un gasto: mientras el presupuesto solo contaba Egresos, se podía pagar la
deuda entera y la fila «Deudas» del semáforo seguía en cero.
"""

import pandas as pd

from conftest import DobleDB, dia_de_ciclo, etiqueta_de_ciclo, textos

CUENTAS = [
    {"Nombre_Cuenta": "Banco Popular", "Tipo_Cuenta": "Cuenta de Ahorro",
     "Balance_Inicial": 50000},
    {"Nombre_Cuenta": "Visa Gold", "Tipo_Cuenta": "Tarjeta de Crédito",
     "Balance_Inicial": 12000},
    {"Nombre_Cuenta": "Préstamo Vehículo", "Tipo_Cuenta": "Préstamo",
     "Balance_Inicial": 100000},
    {"Nombre_Cuenta": "Fondo Retiro", "Tipo_Cuenta": "Fondo Inversión",
     "Balance_Inicial": 0},
]

BALANCES_NEUTROS = {"balances": {}, "deuda_tc": 0, "total_ahorro": 0,
                    "disponible": 0, "gasto_mes": 0}


def transferencia(destino, monto, categoria="Pago TC",
                  origen="Banco Popular", dia=2):
    """El destino viaja en Subcategoria, como lo guarda el formulario."""
    return {"Fecha": dia_de_ciclo(dia), "Tipo": "Transferencia",
            "Categoria": categoria, "Subcategoria": destino,
            "Cuenta_Origen": origen, "Monto": monto}


def presupuesto_deudas(monto=20000):
    return [{"Mes_Anio": etiqueta_de_ciclo(0), "Categoria": "Deudas",
             "Presupuesto_Asignado": monto, "Porcentaje_Tope": 0}]


def fila_deudas(resultado):
    filas = resultado[resultado["Categoria"] == "Deudas"]
    assert not filas.empty, "el semáforo debe tener la fila de Deudas"
    return filas.iloc[0]


# ── El cruce presupuesto vs. real ────────────────────────────────────────────

def test_el_pago_de_tarjeta_gasta_del_presupuesto_de_deudas():
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Visa Gold", 4000)]),
        pd.DataFrame(presupuesto_deudas()),
    )
    fila = fila_deudas(resultado)
    assert fila["Gasto_Real"] == 4000.0
    assert fila["Pct_Consumido"] == 20.0


def test_el_pago_del_prestamo_tambien_cuenta():
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Préstamo Vehículo", 8000,
                                    "Transferencia entre Cuentas")]),
        pd.DataFrame(presupuesto_deudas()),
    )
    assert fila_deudas(resultado)["Gasto_Real"] == 8000.0


def test_el_pago_se_suma_a_los_egresos_de_la_categoria():
    # Un egreso suelto en «Deudas» (intereses, mora) y el pago van juntos.
    db = DobleDB(cuentas=CUENTAS)
    txs = [transferencia("Visa Gold", 4000),
           {"Fecha": dia_de_ciclo(2), "Tipo": "Egreso", "Categoria": "Deudas",
            "Cuenta_Origen": "Banco Popular", "Monto": 1500}]
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame(txs), pd.DataFrame(presupuesto_deudas()))
    assert fila_deudas(resultado)["Gasto_Real"] == 5500.0


def test_una_transferencia_al_ahorro_no_es_un_pago_de_deuda():
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Fondo Retiro", 4000, "Ahorro")]),
        pd.DataFrame(presupuesto_deudas()),
    )
    assert fila_deudas(resultado)["Gasto_Real"] == 0.0


def test_pagar_una_deuda_con_otra_no_consume_presupuesto():
    # Mover la deuda de la tarjeta al préstamo no saca dinero del ciclo.
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Préstamo Vehículo", 4000,
                                    "Transferencia entre Cuentas",
                                    origen="Visa Gold")]),
        pd.DataFrame(presupuesto_deudas()),
    )
    assert fila_deudas(resultado)["Gasto_Real"] == 0.0


def test_un_origen_sin_registrar_no_consume_presupuesto():
    # calcular_balances descarta entera una transferencia cuyo origen no es
    # una cuenta registrada (nunca abona el destino): si el pago no baja
    # ninguna deuda, tampoco gasta.
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Visa Gold", 4000, origen="Cuenta Fantasma"),
                      transferencia("Visa Gold", 2000, origen="")]),
        pd.DataFrame(presupuesto_deudas()),
    )
    assert fila_deudas(resultado)["Gasto_Real"] == 0.0


def test_un_espacio_en_el_tipo_no_descoordina_deuda_y_presupuesto():
    # «Tarjeta de Crédito » con espacio final, el dato sucio típico de una
    # celda tecleada a mano: el pago tiene que abonar la deuda Y consumir
    # presupuesto, no una cosa sí y la otra no.
    sucias = [dict(c, Tipo_Cuenta=c["Tipo_Cuenta"] + "  ") for c in CUENTAS]
    pago = transferencia("Visa Gold", 4000)
    db = DobleDB(transacciones=[pago], cuentas=sucias)

    balances = db.calcular_balances()
    assert balances["balances"]["Visa Gold"]["balance"] == 8000.0
    assert balances["deuda_tc"] == 8000.0

    resultado = db.calcular_presupuesto_vs_real(
        db.get_transacciones(limit=None), pd.DataFrame(presupuesto_deudas()))
    assert fila_deudas(resultado)["Gasto_Real"] == 4000.0


def test_sin_destino_reconocible_no_se_cuenta():
    # El mismo criterio que calcular_balances: si el pago no abona ninguna
    # cuenta, tampoco consume presupuesto.
    db = DobleDB(cuentas=CUENTAS)
    resultado = db.calcular_presupuesto_vs_real(
        pd.DataFrame([transferencia("Cuenta Fantasma", 4000)]),
        pd.DataFrame(presupuesto_deudas()),
    )
    assert fila_deudas(resultado)["Gasto_Real"] == 0.0


def test_la_deuda_baja_y_el_presupuesto_lo_refleja():
    # Las dos mitades de la misma historia: el pago abona la deuda declarada
    # Y aparece como gasto en el presupuesto.
    pago = transferencia("Préstamo Vehículo", 10000,
                         "Transferencia entre Cuentas")
    db = DobleDB(transacciones=[pago], cuentas=CUENTAS)

    balances = db.calcular_balances()
    assert balances["deuda_prestamos"] == 90000.0

    resultado = db.calcular_presupuesto_vs_real(
        db.get_transacciones(limit=None), pd.DataFrame(presupuesto_deudas()))
    assert fila_deudas(resultado)["Gasto_Real"] == 10000.0


# ── El dashboard lo enseña igual en todas sus vistas ─────────────────────────

def test_el_kpi_de_gasto_incluye_el_pago_de_deuda(app_mod):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    txs = [transferencia("Visa Gold", 4000),
           {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
            "Monto": 1000}]
    tarjetas = app_mod.actualizar_kpis(
        BALANCES_NEUTROS, presupuesto_deudas(), txs, rango, CUENTAS)
    assert "5,000.00" in textos(tarjetas[3])


def test_una_reversa_no_descuadra_el_kpi(app_mod):
    # Un neto negativo (una reversa tecleada en la hoja) se ignora en el KPI,
    # el mismo umbral > 0 que aplican el semáforo y el donut.
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    txs = [transferencia("Visa Gold", -4000),
           {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
            "Monto": 1000}]
    tarjetas = app_mod.actualizar_kpis(
        BALANCES_NEUTROS, presupuesto_deudas(), txs, rango, CUENTAS)
    assert "1,000.00" in textos(tarjetas[3])


def test_las_barras_cuentan_el_pago_como_egreso(app_mod):
    # El donut y el KPI suman el pago; la barra de Egreso del mismo ciclo no
    # puede contar otra cosa.
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    txs = [transferencia("Visa Gold", 4000),
           {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
            "Monto": 1000},
           {"Fecha": dia_de_ciclo(1), "Tipo": "Ingreso", "Categoria": "Salario",
            "Monto": 50000}]
    figura = app_mod.actualizar_grafico_mensual(txs, rango, CUENTAS)
    por_tipo = {t.name: sum(t.y) for t in figura.data}
    assert por_tipo["Egreso"] == 5000.0
    assert por_tipo["Ingreso"] == 50000.0


def test_el_donut_pinta_los_pagos_de_deuda(app_mod):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    txs = [transferencia("Visa Gold", 4000),
           {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
            "Monto": 1000}]
    figura = app_mod.actualizar_donut(txs, rango, CUENTAS)
    porciones = dict(zip(figura.data[0].labels, figura.data[0].values))
    assert porciones.get("Deudas") == 4000.0


def test_el_semaforo_enseña_el_pago(app_mod, db_doble):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    tabla = app_mod.actualizar_semaforo_local(
        [transferencia("Visa Gold", 4000)], presupuesto_deudas(),
        rango, CUENTAS)
    texto = textos(tabla)
    assert "Deudas" in texto and "4,000.00" in texto


def test_sin_cuentas_el_dashboard_no_revienta(app_mod, db_doble):
    # Mientras el store de cuentas no haya cargado, todo sigue funcionando
    # como antes: solo los Egresos cuentan.
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    txs = [transferencia("Visa Gold", 4000)]
    tarjetas = app_mod.actualizar_kpis(
        BALANCES_NEUTROS, presupuesto_deudas(), txs, rango, None)
    assert "0.00" in textos(tarjetas[3])
    assert app_mod.actualizar_donut(txs, rango, None) is not None
    assert app_mod.actualizar_semaforo_local(
        txs, presupuesto_deudas(), rango, None) is not None
