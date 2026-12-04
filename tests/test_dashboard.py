"""El filtro de período debe mover todo el dashboard de forma coherente."""

import pytest

from conftest import dia_de_ciclo, etiqueta_de_ciclo, textos

# Un gasto en cada ciclo: el actual, el anterior, uno del mismo año y uno viejo.
TRANSACCIONES = [
    {"Fecha": dia_de_ciclo(1),       "Tipo": "Egreso",  "Categoria": "Hogar",        "Monto": 1000.0},
    {"Fecha": dia_de_ciclo(1),       "Tipo": "Ingreso", "Categoria": "Salario",      "Monto": 50000.0},
    {"Fecha": dia_de_ciclo(1, -1),   "Tipo": "Egreso",  "Categoria": "Transporte",   "Monto": 200.0},
    {"Fecha": dia_de_ciclo(1, -5),   "Tipo": "Egreso",  "Categoria": "Alimentación", "Monto": 30.0},
    {"Fecha": dia_de_ciclo(1, -14),  "Tipo": "Egreso",  "Categoria": "Salud",        "Monto": 4.0},
]
PRESUPUESTO = [
    {"Mes_Anio": etiqueta_de_ciclo(0),  "Categoria": "Hogar",
     "Presupuesto_Asignado": 5000, "Porcentaje_Tope": 0},
    {"Mes_Anio": etiqueta_de_ciclo(-1), "Categoria": "Transporte",
     "Presupuesto_Asignado": 3000, "Porcentaje_Tope": 0},
]
BALANCES = {"balances": {}, "deuda_tc": 7777.0, "total_ahorro": 8888.0,
            "disponible": 9999.0, "gasto_mes": 1000.0}

# Disponible · deuda TC · ahorrado · presupuesto consumido · presupuesto vs ingresos
TARJETAS_KPI = 5


PERIODOS = ["mes_actual", "trimestre_actual", "anio_actual", "todo"]


def dentro(app_mod, periodo):
    """
    Las transacciones que caen en el período, según sus fechas reales.

    El trimestre y el año son naturales: en el primer ciclo de un trimestre el
    ciclo anterior ya no entra, y de enero a mayo el de hace cinco ciclos es
    del año pasado. Fijar a mano qué entra hacía que estas pruebas fallaran
    según el mes en que corriera la CI.
    """
    inicio, fin = app_mod.obtener_fechas_filtro(periodo)
    return [t for t in TRANSACCIONES if inicio <= t["Fecha"] <= fin]


@pytest.mark.parametrize("periodo", PERIODOS)
def test_el_kpi_de_gasto_sigue_al_periodo(app_mod, periodo):
    gasto = sum(t["Monto"] for t in dentro(app_mod, periodo) if t["Tipo"] == "Egreso")
    rango = app_mod.filtrar_fechas_locales(periodo)
    tarjetas = app_mod.actualizar_kpis(BALANCES, PRESUPUESTO, TRANSACCIONES, rango)
    assert f"{gasto:,.2f}" in textos(tarjetas[3])


def test_el_presupuesto_se_compara_con_los_ingresos_del_periodo(app_mod):
    """
    Sirve para ver, antes de gastarlo, si lo presupuestado cabe en lo que entra.
    En el ciclo en curso entran 50.000 y hay 5.000 presupuestados: un 10%.
    """
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    tarjetas = app_mod.actualizar_kpis(BALANCES, PRESUPUESTO, TRANSACCIONES, rango)
    texto = textos(tarjetas[4])

    assert "10.0%" in texto
    assert "sobran" in texto, "con margen, se dice cuánto sobra"


def test_si_el_presupuesto_supera_los_ingresos_se_avisa(app_mod):
    # 60.000 presupuestados contra 50.000 de sueldo: el plan no cabe.
    presupuesto = [{"Mes_Anio": etiqueta_de_ciclo(0), "Categoria": "Hogar",
                    "Presupuesto_Asignado": 60000, "Porcentaje_Tope": 0}]
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    texto = textos(app_mod.actualizar_kpis(BALANCES, presupuesto,
                                           TRANSACCIONES, rango)[4])

    assert "120.0%" in texto
    assert "faltan" in texto


def test_sin_ingresos_el_porcentaje_no_revienta(app_mod):
    # Dividir entre cero: un ciclo sin sueldo registrado no puede tumbar el KPI.
    solo_gastos = [t for t in TRANSACCIONES if t["Tipo"] != "Ingreso"]
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    texto = textos(app_mod.actualizar_kpis(BALANCES, PRESUPUESTO,
                                           solo_gastos, rango)[4])

    assert "0%" in texto
    assert "sin ingresos" in texto


def test_los_saldos_no_dependen_del_filtro(app_mod):
    # Son magnitudes de stock: el saldo del banco no cambia por mirar otro mes.
    def saldos(periodo):
        rango = app_mod.filtrar_fechas_locales(periodo)
        tarjetas = app_mod.actualizar_kpis(BALANCES, PRESUPUESTO, TRANSACCIONES, rango)
        return [textos(t) for t in tarjetas[:3]]

    assert saldos("mes_actual") == saldos("todo")


def test_las_fechas_de_prueba_cubren_todos_los_casos(app_mod):
    # Que calcular lo esperado no esconda un filtro roto: el ciclo actual
    # entra siempre, y el histórico entero solo en «todo».
    assert len(dentro(app_mod, "mes_actual")) == 2
    assert len(dentro(app_mod, "todo")) == len(TRANSACCIONES)
    assert len(dentro(app_mod, "anio_actual")) < len(TRANSACCIONES)


@pytest.mark.parametrize("periodo", PERIODOS)
def test_el_donut_sigue_al_periodo(app_mod, periodo):
    categorias = {t["Categoria"] for t in dentro(app_mod, periodo) if t["Tipo"] == "Egreso"}
    # Antes estaba fijo al mes en curso e ignoraba el filtro.
    rango = app_mod.filtrar_fechas_locales(periodo)
    figura = app_mod.actualizar_donut(TRANSACCIONES, rango)
    assert set(figura.data[0].labels) == categorias


@pytest.mark.parametrize("periodo", PERIODOS)
def test_el_grafico_de_barras_agrupa_por_ciclo(app_mod, periodo):
    ciclos = len({app_mod.inicio_ciclo(t["Fecha"]) for t in dentro(app_mod, periodo)})
    rango = app_mod.filtrar_fechas_locales(periodo)
    figura = app_mod.actualizar_grafico_mensual(TRANSACCIONES, rango)

    etiquetas = set()
    for traza in figura.data:
        if traza.x is not None:
            etiquetas.update(traza.x)
    assert len(etiquetas) == ciclos
    # Rotuladas en español, no en el idioma del sistema.
    assert all(e.split()[0] in app_mod.MESES_ABREV for e in etiquetas)


def test_el_semaforo_usa_el_mismo_recorte(app_mod, db_doble):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    tabla = app_mod.actualizar_semaforo_local(TRANSACCIONES, PRESUPUESTO, rango)
    texto = textos(tabla)
    assert "Hogar" in texto and "Transporte" not in texto


def test_sin_presupuesto_asignado_el_consumo_es_cero(db_doble):
    import pandas as pd
    # Antes se dividía entre 1 y salían porcentajes disparatados (900000%).
    resultado = db_doble.calcular_presupuesto_vs_real(
        pd.DataFrame(TRANSACCIONES),
        pd.DataFrame([{"Mes_Anio": etiqueta_de_ciclo(0), "Categoria": "Hogar",
                       "Presupuesto_Asignado": 0, "Porcentaje_Tope": 0}]),
    )
    assert resultado["Pct_Consumido"].iloc[0] == 0.0


def test_un_presupuesto_sin_columna_de_tope_no_revienta(app_mod):
    antiguo = [{"Mes_Anio": etiqueta_de_ciclo(0), "Categoria": "Hogar",
                "Presupuesto_Asignado": 10000}]
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    assert app_mod.actualizar_semaforo_local(TRANSACCIONES, antiguo, rango) is not None


@pytest.mark.parametrize("periodo, etiqueta", [
    ("mes_actual", "Ciclo Actual"), ("trimestre_actual", "Trimestre (3 ciclos)"),
    ("anio_actual", "Año (12 ciclos)"), ("todo", "Todo el Historial"),
])
def test_los_titulos_reflejan_el_periodo(app_mod, periodo, etiqueta):
    rango = app_mod.filtrar_fechas_locales(periodo)
    _, donut, semaforo = app_mod.actualizar_titulos_periodo(rango)
    assert etiqueta in donut and etiqueta in semaforo


def test_un_ciclo_pasado_se_nombra_por_su_mes(app_mod):
    rango = app_mod.rango_de_ciclo(-1)
    mes = app_mod.ciclo_es(app_mod.inicio_ciclo(rango["inicio"]))
    barras, donut, _ = app_mod.actualizar_titulos_periodo(rango)
    assert donut == f"· Ciclo {mes}"
    assert barras == f"· {app_mod.CICLOS_TENDENCIA} ciclos hasta {mes}"


@pytest.mark.parametrize("datos", [
    None, [], [{"Fecha": None, "Tipo": "Egreso", "Categoria": "X", "Monto": 1}],
])
def test_datos_incompletos_no_rompen_el_dashboard(app_mod, datos):
    rango = app_mod.filtrar_fechas_locales("todo")
    assert app_mod.actualizar_donut(datos, rango) is not None
    assert app_mod.actualizar_grafico_mensual(datos, rango) is not None
    assert len(app_mod.actualizar_kpis(BALANCES, PRESUPUESTO, datos, rango)) == TARJETAS_KPI


def test_sin_rango_seleccionado_se_asume_el_ciclo_en_curso(app_mod):
    assert len(app_mod.actualizar_kpis(BALANCES, PRESUPUESTO, TRANSACCIONES, None)) == TARJETAS_KPI
    assert app_mod.actualizar_donut(TRANSACCIONES, None) is not None
