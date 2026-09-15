"""
Deuda de las tarjetas de crédito: del tope menos el disponible.

Antes la deuda salía de sumar los movimientos, y por tanto solo era exacta si
nadie se olvidaba de apuntar una compra. Ahora, si la hoja trae el tope y el
disponible que dice el banco, la deuda se deduce de restarlos, que es la cifra
real con sus intereses y sus cargos. Sin tope, se sigue como siempre.
"""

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
