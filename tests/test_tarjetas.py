"""
Deuda de las tarjetas de crédito: del tope menos el disponible.

Antes la deuda salía de sumar los movimientos, y por tanto solo era exacta si
nadie se olvidaba de apuntar una compra. Ahora, si la hoja trae el tope y el
disponible que dice el banco, la deuda se deduce de restarlos, que es la cifra
real con sus intereses y sus cargos. Sin tope, se sigue como siempre.
"""

import json
from pathlib import Path

import pytest

import database as D
from conftest import DobleDB, dia_de_ciclo


def cuenta(nombre, tipo="Tarjeta de Crédito", balance=0.0, tope=0, libre=0):
    return {"Nombre_Cuenta": nombre, "Tipo_Cuenta": tipo,
            "Balance_Inicial": balance, "Limite_Credito": tope,
            "Disponible_Credito": libre}


def balances_de(cuentas, transacciones=()):
    return DobleDB(transacciones=list(transacciones),
                   cuentas=cuentas).calcular_balances()


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                    CON TOPE: LA DEUDA SE DEDUCE                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_la_deuda_es_el_tope_menos_el_disponible():
    b = balances_de([cuenta("TC Qik", tope=100_000, libre=68_500)])

    assert b["deuda_tc"] == 31_500
    assert b["tope_tc"] == 100_000
    assert b["credito_disponible"] == 68_500
    assert b["tarjetas_deducidas"] == 1


def test_se_suman_todas_las_tarjetas():
    b = balances_de([
        cuenta("TC Qik", tope=100_000, libre=68_500),          # debe 31.500
        cuenta("TC Banreservas", tope=50_000, libre=47_200),   # debe  2.800
    ])

    assert b["deuda_tc"] == 34_300
    assert b["tope_tc"] == 150_000
    assert b["tarjetas_deducidas"] == 2


def test_la_deuda_deducida_no_depende_de_apuntar_los_gastos():
    """
    La razón de ser del cambio: aunque en la app no esté registrada ni una
    compra de la tarjeta, la deuda sigue siendo la que dice el banco.
    """
    tarjeta = [cuenta("TC Qik", tope=100_000, libre=68_500)]
    gastos = [
        {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
         "Cuenta_Origen": "TC Qik", "Monto": 9_999.0},
    ]

    assert balances_de(tarjeta)["deuda_tc"] == balances_de(tarjeta, gastos)["deuda_tc"]


def test_un_disponible_mayor_que_el_tope_no_da_deuda_negativa():
    # Solo puede ser una errata al teclear; una deuda negativa confundiría más.
    b = balances_de([cuenta("TC Qik", tope=50_000, libre=60_000)])

    assert b["deuda_tc"] == 0
    assert b["credito_disponible"] == 50_000, "el disponible no supera al tope"


def test_el_tope_a_cero_no_cuenta_como_configurado():
    # Una tarjeta con la casilla en blanco cae en el cálculo de siempre.
    b = balances_de([cuenta("TC Qik", balance=7_000, tope=0, libre=0)])

    assert b["deuda_tc"] == 7_000
    assert b["tarjetas_deducidas"] == 0


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                  SIN TOPE: COMO SE HA HECHO SIEMPRE                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_tope_la_deuda_sale_de_los_movimientos():
    gastos = [
        {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
         "Cuenta_Origen": "TC Qik", "Monto": 4_250.0},
        {"Fecha": dia_de_ciclo(2), "Tipo": "Egreso", "Categoria": "Transporte",
         "Cuenta_Origen": "TC Qik", "Monto": 2_100.0},
    ]
    b = balances_de([cuenta("TC Qik")], gastos)

    assert b["deuda_tc"] == 6_350
    assert b["tope_tc"] == 0
    assert b["tarjetas_deducidas"] == 0


def test_se_pueden_mezclar_tarjetas_con_tope_y_sin_el():
    gastos = [
        {"Fecha": dia_de_ciclo(1), "Tipo": "Egreso", "Categoria": "Hogar",
         "Cuenta_Origen": "TC Vieja", "Monto": 5_000.0},
    ]
    b = balances_de([
        cuenta("TC Qik", tope=100_000, libre=68_500),   # deducida: 31.500
        cuenta("TC Vieja"),                             # movimientos:  5.000
    ], gastos)

    assert b["deuda_tc"] == 36_500
    assert b["tope_tc"] == 100_000, "solo cuenta el tope de la que lo tiene"
    assert b["tarjetas_deducidas"] == 1


def test_las_cuentas_de_ahorro_no_se_cuelan_en_la_deuda():
    b = balances_de([
        cuenta("Banco Popular", tipo="Cuenta de Ahorro", balance=45_000),
        cuenta("TC Qik", tope=100_000, libre=68_500),
    ])

    assert b["deuda_tc"] == 31_500
    assert b["disponible"] == 45_000


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                        LA HOJA SE PONE AL DÍA SOLA                        ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_las_columnas_de_tarjeta_son_opcionales_al_leer():
    """
    Una hoja que todavía no tiene las columnas nuevas tiene que seguir
    leyéndose. Si se exigieran, la app fallaría hasta que alguien editara la
    hoja a mano, que es justo lo que se quería evitar.
    """
    assert "Limite_Credito" not in D.COLS_CUENTAS_BASE
    assert "Disponible_Credito" not in D.COLS_CUENTAS_BASE
    assert set(D.COLS_CUENTAS_TC) <= set(D.COLS_CUENTAS)


def test_sin_las_columnas_nuevas_los_balances_se_calculan_igual():
    # Cuentas tal y como venían antes del cambio, sin tope ni disponible.
    antiguas = [{"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": "Tarjeta de Crédito",
                 "Balance_Inicial": 3_000}]
    b = DobleDB(cuentas=antiguas).calcular_balances()

    assert b["deuda_tc"] == 3_000
    assert b["tarjetas_deducidas"] == 0


@pytest.mark.parametrize("vacio", ["", " ", None])
def test_una_casilla_vacia_se_lee_como_sin_tope(vacio):
    b = balances_de([cuenta("TC Qik", balance=1_500, tope=vacio, libre=vacio)])

    assert b["deuda_tc"] == 1_500
    assert b["tarjetas_deducidas"] == 0


def test_es_el_tope_lo_que_enciende_el_calculo_nuevo():
    """
    Rellenar solo el disponible no cambia nada, y es un tropiezo fácil: se
    actualiza el disponible mirando el banco y se deja el tope en blanco.
    """
    solo_disponible = balances_de([cuenta("TC Qik", balance=1_500,
                                          tope=0, libre=68_500)])
    assert solo_disponible["deuda_tc"] == 1_500, "sin tope, manda el movimiento"
    assert solo_disponible["tarjetas_deducidas"] == 0

    # Con el tope puesto sí se enciende, aunque el disponible siga a cero.
    solo_tope = balances_de([cuenta("TC Qik", balance=1_500,
                                    tope=100_000, libre=0)])
    assert solo_tope["deuda_tc"] == 100_000, "disponible 0 = tarjeta agotada"
    assert solo_tope["tarjetas_deducidas"] == 1


def test_las_hojas_se_preparan_al_importar_y_no_solo_con_python_app_py():
    """
    En producción manda Gunicorn, que IMPORTA `app:server` en vez de ejecutar
    el fichero, así que un `db.initialize_sheets()` metido solo dentro de
    `if __name__ == "__main__"` no se ejecuta nunca en Render: las columnas
    nuevas no se crean y hay que editar la hoja a mano.

    Se mira el árbol de sintaxis, no el texto, para que un cambio de formato no
    dé un falso positivo.
    """
    import ast

    fuente = (Path(__file__).resolve().parent.parent / "app.py").read_text(
        encoding="utf-8")

    def es_la_llamada(nodo):
        return (isinstance(nodo, ast.Expr)
                and isinstance(nodo.value, ast.Call)
                and isinstance(nodo.value.func, ast.Attribute)
                and nodo.value.func.attr == "initialize_sheets")

    # Solo el primer nivel del módulo: dentro de un `if` no cuenta.
    assert any(es_la_llamada(n) for n in ast.parse(fuente).body), (
        "app.py debe llamar a db.initialize_sheets() al importarse, no solo "
        "dentro del bloque __main__")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║          LA DEUDA REACCIONA A LO REGISTRADO DESPUÉS DEL BANCO             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# Con la fecha del disponible puesta, un pago a la tarjeta se ve al momento en
# vez de esperar a volver a mirar el banco. Sin fecha no se ajusta nada: no se
# sabría qué movimientos ya venían incluidos y se contarían dos veces.

def tarjeta_con_fecha(tope=100_000, libre=68_500, desde=None):
    c = cuenta("TC Qik", tope=tope, libre=libre)
    c["Disponible_Actualizado"] = desde if desde is not None else dia_de_ciclo(1)
    return c


def pago_tc(cuando, monto=10_000):
    """Una transferencia del banco a la tarjeta: abona la deuda."""
    return {"Fecha": cuando, "Tipo": "Transferencia", "Categoria": "Pago TC",
            "Cuenta_Origen": "Banco Popular", "Subcategoria": "TC Qik",
            "Monto": monto}


def compra_tc(cuando, monto=4_000):
    return {"Fecha": cuando, "Tipo": "Egreso", "Categoria": "Hogar",
            "Cuenta_Origen": "TC Qik", "Subcategoria": "", "Monto": monto}


BANCO = cuenta("Banco Popular", tipo="Cuenta de Ahorro", balance=200_000)


def test_un_pago_posterior_baja_la_deuda_al_momento():
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(1)), BANCO],
                    [pago_tc(dia_de_ciclo(5), 10_000)])

    assert b["deuda_tc"] == 21_500, "31.500 del banco menos los 10.000 pagados"
    assert b["credito_disponible"] == 78_500
    assert b["tarjetas_ajustadas"] == 1


def test_una_compra_posterior_sube_la_deuda():
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(1)), BANCO],
                    [compra_tc(dia_de_ciclo(5), 4_000)])

    assert b["deuda_tc"] == 35_500
    assert b["tarjetas_ajustadas"] == 1


def test_lo_anterior_a_la_fecha_no_se_cuenta_dos_veces():
    """
    Lo de antes de la fecha ya está dentro de la cifra del banco. Sumarlo otra
    vez sería el error más fácil de cometer aquí, y el más difícil de ver.
    """
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(10)), BANCO],
                    [pago_tc(dia_de_ciclo(3), 10_000),      # antes: ya incluido
                     compra_tc(dia_de_ciclo(5), 4_000)])    # antes: ya incluido

    assert b["deuda_tc"] == 31_500, "debe quedarse en la cifra del banco"
    assert b["tarjetas_ajustadas"] == 0


def test_el_mismo_dia_de_la_consulta_no_se_ajusta():
    # La cifra del banco es la del cierre de ese día: lo de ese día ya está.
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(5)), BANCO],
                    [pago_tc(dia_de_ciclo(5), 10_000)])

    assert b["deuda_tc"] == 31_500
    assert b["tarjetas_ajustadas"] == 0


@pytest.mark.parametrize("dia", [5, 25, 30])
def test_la_fecha_con_formato_de_la_hoja_tambien_vale(dia):
    """
    La app escribe 2026-11-25, pero Sheets lo guarda como fecha y lo devuelve
    con su formato regional: 25/11/2026. Comparado como texto con 2026-12-05,
    «25/…» queda DESPUÉS de «2026-…» y ninguna compra posterior contaba.
    """
    b = balances_de([tarjeta_con_fecha(desde=f"{dia:02d}/11/2026"), BANCO],
                    [compra_tc("2026-12-05", 4_000),
                     compra_tc("2026-11-01", 9_999)])   # antes: ya incluida

    assert b["deuda_tc"] == 35_500
    assert b["tarjetas_ajustadas"] == 1


def test_sin_fecha_no_se_ajusta_aunque_haya_movimientos():
    # Es el comportamiento de quien todavía no ha rellenado la columna nueva.
    b = balances_de([tarjeta_con_fecha(desde=""), BANCO],
                    [pago_tc(dia_de_ciclo(5), 10_000)])

    assert b["deuda_tc"] == 31_500
    assert b["tarjetas_ajustadas"] == 0
    assert b["tarjetas_deducidas"] == 1


def test_los_pagos_y_las_compras_se_compensan():
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(1)), BANCO],
                    [pago_tc(dia_de_ciclo(4), 10_000),
                     compra_tc(dia_de_ciclo(6), 4_000)])

    assert b["deuda_tc"] == 25_500   # 31.500 − 10.000 + 4.000


def test_pagar_mas_de_lo_que_se_debe_no_da_deuda_negativa():
    b = balances_de([tarjeta_con_fecha(desde=dia_de_ciclo(1)), BANCO],
                    [pago_tc(dia_de_ciclo(5), 999_000)])

    assert b["deuda_tc"] == 0
    assert b["credito_disponible"] == 100_000, "como mucho, el tope entero"


def test_el_ajuste_no_toca_a_las_tarjetas_sin_tope():
    # Una tarjeta sin configurar sigue con el cálculo de siempre.
    sin_tope = cuenta("TC Vieja")
    b = balances_de([sin_tope, BANCO],
                    [{"Fecha": dia_de_ciclo(5), "Tipo": "Egreso",
                      "Categoria": "Hogar", "Cuenta_Origen": "TC Vieja",
                      "Subcategoria": "", "Monto": 3_000}])

    assert b["deuda_tc"] == 3_000
    assert b["tarjetas_ajustadas"] == 0


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║        "DEUDAS Y PASIVOS" ENSEÑA LO MISMO QUE EL KPI DEL DASHBOARD        ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# Durante un tiempo la misma pantalla dio dos cifras distintas para lo mismo: el
# KPI deducía la deuda del tope y la tabla la sacaba de sumar movimientos. Con
# el `Balance_Inicial` en blanco, la tabla enseñaba como deuda lo único que
# había registrado —el pago— y cero para la tarjeta sin movimientos.


def cartera_real():
    """
    Las cuentas y el pago que destaparon el desacuerdo, con sus cifras.

    Según el banco: la Qik debe 1.500 (5.000 − 3.500) y la Banreservas
    11.823,48 (15.000 − 3.176,52). Después de esa lectura se pagan 1.000 a la
    Qik, así que la deuda buena es 500 + 11.823,48 = 12.323,48.
    """
    qik = cuenta("TC Qik", tope=5_000, libre=3_500)
    qik["Disponible_Actualizado"] = dia_de_ciclo(1)

    banreservas = cuenta("TC Banreservas", tope=15_000, libre=3_176.52)
    banreservas["Disponible_Actualizado"] = dia_de_ciclo(1)

    ahorros = cuenta("Ahorros qik", tipo="Cuenta de Ahorro", balance=50_000)

    pago = {"Fecha": dia_de_ciclo(3), "Tipo": "Transferencia",
            "Categoria": "Pago TC", "Cuenta_Origen": "Ahorros qik",
            "Subcategoria": "TC Qik", "Monto": 1_000.0}

    return [qik, banreservas, ahorros], [pago]


def test_cada_tarjeta_lleva_su_propia_deuda_deducida():
    b = balances_de(*cartera_real())

    assert b["balances"]["TC Qik"]["deuda"] == 500
    assert b["balances"]["TC Banreservas"]["deuda"] == pytest.approx(11_823.48)
    assert b["deuda_tc"] == pytest.approx(12_323.48)


def test_las_deudas_por_tarjeta_suman_exactamente_el_kpi():
    """Lo que hace que las dos vistas no puedan volver a contradecirse."""
    b = balances_de(*cartera_real())

    por_tarjeta = [c["deuda"] for c in b["balances"].values() if "deuda" in c]
    assert sum(por_tarjeta) == pytest.approx(b["deuda_tc"])


def test_la_tarjeta_sin_tope_no_finge_una_deuda_deducida():
    # Sin tope no hay nada que deducir: quien la enseñe usa el saldo, y sabe
    # que lo está usando.
    b = balances_de([cuenta("TC Vieja", balance=7_000)])

    assert "deuda" not in b["balances"]["TC Vieja"]
    assert b["deuda_tc"] == 7_000


def test_la_tabla_de_pasivos_enseña_la_deuda_deducida(llamar):
    b = balances_de(*cartera_real())

    r = llamar(
        [("tabla-patrimonio", "children"), ("tabla-pasivos", "children")],
        [("store-balances", "data", b)],
    )
    pasivos = json.dumps(r["tabla-pasivos"]["children"], ensure_ascii=False)

    assert "RD$ 500.00" in pasivos
    assert "RD$ 11,823.48" in pasivos
    assert "RD$ 1,000.00" not in pasivos, "eso era el saldo de movimientos"
    assert "RD$ 0.00" not in pasivos, "la Banreservas no debe cero"


def test_la_lista_de_pasivos_habla_de_deuda(llamar):
    # "Balance" invitaba a leer el número como un saldo a favor.
    b = balances_de(*cartera_real())

    r = llamar(
        [("tabla-patrimonio", "children"), ("tabla-pasivos", "children")],
        [("store-balances", "data", b)],
    )

    pasivos = json.dumps(r["tabla-pasivos"]["children"], ensure_ascii=False)
    assert '"Total deudas"' in pasivos and '"Tarjetas de crédito"' in pasivos
    assert "Balance" not in pasivos


def test_una_tarjeta_sin_tope_sigue_saliendo_en_la_tabla(llamar):
    b = balances_de([cuenta("TC Vieja", balance=7_000)])

    r = llamar(
        [("tabla-patrimonio", "children"), ("tabla-pasivos", "children")],
        [("store-balances", "data", b)],
    )

    assert "RD$ 7,000.00" in json.dumps(r["tabla-pasivos"]["children"])


def test_deber_cero_no_se_pinta_de_rojo(llamar):
    # El verde de un pasivo es no deber nada, no un saldo positivo.
    b = balances_de([cuenta("TC Qik", tope=5_000, libre=5_000)])

    r = llamar(
        [("tabla-patrimonio", "children"), ("tabla-pasivos", "children")],
        [("store-balances", "data", b)],
    )
    pasivos = json.dumps(r["tabla-pasivos"]["children"])

    assert "RD$ 0.00" in pasivos
    assert "--jj-bad" not in pasivos, "no debe nada: no hay nada en rojo"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║              DEUDA TOTAL: TARJETAS MÁS PRÉSTAMOS                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# El KPI "Deuda Total TC" cuenta solo tarjetas, así que un préstamo no se veía
# en ningún número de arriba: salía únicamente en la tabla de pasivos.


def prestamo(nombre="Préstamo Carro", debe=300_000):
    # Sin tope del que deducir, el Balance_Inicial ES lo que se debe.
    return cuenta(nombre, tipo="Préstamo", balance=debe)


def test_la_deuda_total_suma_tarjetas_y_prestamos():
    b = balances_de([cuenta("TC Qik", tope=100_000, libre=68_500),   # debe 31.500
                     prestamo(debe=300_000)])

    assert b["deuda_tc"] == 31_500, "el de tarjetas no cambia"
    assert b["deuda_prestamos"] == 300_000
    assert b["deuda_total"] == 331_500


def test_sin_prestamos_la_deuda_total_es_la_de_las_tarjetas():
    b = balances_de([cuenta("TC Qik", tope=100_000, libre=68_500)])

    assert b["deuda_prestamos"] == 0
    assert b["deuda_total"] == b["deuda_tc"]


def test_pagar_un_prestamo_baja_la_deuda_total():
    pago = {"Fecha": dia_de_ciclo(3), "Tipo": "Transferencia",
            "Categoria": "Transferencia entre Cuentas",
            "Cuenta_Origen": "Banco Popular", "Subcategoria": "Préstamo Carro",
            "Monto": 12_000.0}
    b = balances_de([prestamo(debe=300_000), BANCO], [pago])

    assert b["deuda_prestamos"] == 288_000
    assert b["deuda_total"] == 288_000


def test_un_egreso_contra_el_prestamo_sube_la_deuda_total():
    # Un desembolso nuevo: se debe más.
    mas = {"Fecha": dia_de_ciclo(3), "Tipo": "Egreso", "Categoria": "Deudas",
           "Cuenta_Origen": "Préstamo Carro", "Subcategoria": "", "Monto": 5_000.0}
    b = balances_de([prestamo(debe=300_000)], [mas])

    assert b["deuda_total"] == 305_000


def test_un_prestamo_sin_balance_inicial_no_inventa_deuda():
    # El fallo que tuvieron las tarjetas: con la casilla en blanco, la app solo
    # ve lo registrado. Aquí no hay tope del que deducir, así que se queda a
    # cero en vez de enseñar el pago como si fuera la deuda.
    pago = {"Fecha": dia_de_ciclo(3), "Tipo": "Transferencia",
            "Categoria": "Transferencia entre Cuentas",
            "Cuenta_Origen": "Banco Popular", "Subcategoria": "Préstamo Carro",
            "Monto": 12_000.0}
    b = balances_de([prestamo(debe=0), BANCO], [pago])

    assert b["deuda_total"] == 12_000, (
        "sin Balance_Inicial la cifra no puede ser buena; lo que no puede es "
        "salir con el signo cambiado")


def test_las_filas_de_pasivos_suman_la_deuda_total(llamar):
    """La propiedad que hace que el KPI y la tabla no puedan discrepar."""
    cuentas, txs = cartera_real()
    b = balances_de(cuentas + [prestamo(debe=300_000)], txs)

    r = llamar(
        [("tabla-patrimonio", "children"), ("tabla-pasivos", "children")],
        [("store-balances", "data", b)],
    )
    filas = json.dumps(r["tabla-pasivos"]["children"], ensure_ascii=False)

    assert "RD$ 500.00" in filas            # TC Qik
    assert "RD$ 11,823.48" in filas         # TC Banreservas
    assert "RD$ 300,000.00" in filas        # Préstamo
    assert b["deuda_total"] == pytest.approx(312_323.48)


def test_el_kpi_de_deuda_total_aparece_si_hay_prestamos(llamar):
    b = balances_de([cuenta("TC Qik", tope=100_000, libre=68_500),
                     prestamo(debe=300_000)])

    r = llamar([("kpi-row", "children")],
               [("store-balances", "data", b),
                ("store-presupuesto-crudo", "data", []),
                ("store-transacciones", "data", []),
                ("store-rango-fechas", "data", None),
                ("store-cuentas", "data", [])])
    kpis = json.dumps(r["kpi-row"]["children"], ensure_ascii=False)

    assert "Deuda Total" in kpis
    assert "RD$ 331,500.00" in kpis
    assert "Tarjetas RD$ 31,500.00 + préstamos RD$ 300,000.00" in kpis


def test_sin_prestamos_no_se_repite_la_tarjeta_de_deuda(llamar):
    # Sin préstamos diría lo mismo que "Deuda Total TC" y ocuparía sitio.
    b = balances_de([cuenta("TC Qik", tope=100_000, libre=68_500)])

    r = llamar([("kpi-row", "children")],
               [("store-balances", "data", b),
                ("store-presupuesto-crudo", "data", []),
                ("store-transacciones", "data", []),
                ("store-rango-fechas", "data", None),
                ("store-cuentas", "data", [])])
    kpis = json.dumps(r["kpi-row"]["children"], ensure_ascii=False)

    assert "Deuda Total TC" in kpis
    assert '"Deuda Total"' not in kpis
