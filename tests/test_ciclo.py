"""El «mes» financiero va del día 14 al 13 del mes siguiente."""

from datetime import date, timedelta

import pytest

import database as D
from conftest import dia_de_ciclo, etiqueta_de_ciclo


def test_el_dia_de_inicio_siempre_existe_en_cualquier_mes():
    # Limitado a 28 para que la fecha exista también en febrero.
    assert 1 <= D.DIA_INICIO_CICLO <= 28


# Ejemplos concretos del contrato por defecto (día 14). Si alguien configura
# otro día de inicio, estos números dejan de aplicar y la prueba se salta.
@pytest.mark.skipif(D.DIA_INICIO_CICLO != 14,
                    reason="ejemplos fijados al día de inicio por defecto (14)")
@pytest.mark.parametrize("fecha, inicio, fin, etiqueta", [
    ("2026-09-13", "2026-08-14", "2026-09-13", "08-2026"),   # víspera
    ("2026-09-14", "2026-09-14", "2026-10-13", "09-2026"),   # primer día
    ("2026-10-13", "2026-09-14", "2026-10-13", "09-2026"),   # último día
    ("2026-01-13", "2025-12-14", "2026-01-13", "12-2025"),   # cruza el año atrás
    ("2026-12-14", "2026-12-14", "2027-01-13", "12-2026"),   # cruza el año adelante
    ("2026-03-13", "2026-02-14", "2026-03-13", "02-2026"),   # febrero
])
def test_cada_fecha_cae_en_su_ciclo(fecha, inicio, fin, etiqueta):
    assert D.limites_ciclo(fecha) == (inicio, fin)
    assert D.etiqueta_ciclo(fecha) == etiqueta


def test_los_ciclos_son_contiguos_sin_huecos_ni_solapes():
    inicio = date(2025, 1, D.DIA_INICIO_CICLO)
    for _ in range(36):
        siguiente = D.desplazar_ciclos(inicio, 1)
        # El fin de un ciclo es justo la víspera del inicio del siguiente.
        assert D.fin_ciclo(inicio) == siguiente - timedelta(days=1)
        inicio = siguiente


def test_una_fecha_ilegible_no_revienta():
    assert D.inicio_ciclo("no es una fecha") == D.inicio_ciclo()


@pytest.mark.parametrize("periodo, ciclos", [
    ("mes_actual", 1), ("trimestre_actual", 3), ("anio_actual", 12),
])
def test_el_filtro_cubre_el_numero_de_ciclos_esperado(app_mod, periodo, ciclos):
    inicio, fin = app_mod.obtener_fechas_filtro(periodo)
    etiquetas = app_mod.etiquetas_ciclos_rango(inicio, fin)

    assert len(etiquetas) == ciclos
    assert int(inicio[-2:]) == D.DIA_INICIO_CICLO
    # El período termina la víspera del arranque del ciclo siguiente. Se
    # comprueba así y no con "día - 1": con DIA_INICIO_CICLO=1 el ciclo es el
    # mes natural y termina el 28, 30 o 31, no el día 0.
    fin_fecha = date.fromisoformat(fin)
    assert D.inicio_ciclo(fin_fecha + timedelta(days=1)) == fin_fecha + timedelta(days=1)


def test_todo_el_historial_no_filtra_por_etiqueta(app_mod):
    inicio, fin = app_mod.obtener_fechas_filtro("todo")
    assert app_mod.etiquetas_ciclos_rango(inicio, fin) is None


def test_el_presupuesto_del_mes_vecino_no_se_cuela(app_mod):
    # Un ciclo toca DOS meses naturales (14 sep - 13 oct), así que filtrar por
    # rango de meses arrastraría también el presupuesto del mes siguiente.
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    presupuesto = [
        {"Mes_Anio": etiqueta_de_ciclo(0),  "Categoria": "Hogar",
         "Presupuesto_Asignado": 5000, "Porcentaje_Tope": 0},
        {"Mes_Anio": etiqueta_de_ciclo(1),  "Categoria": "Hogar",
         "Presupuesto_Asignado": 9999, "Porcentaje_Tope": 0},
        {"Mes_Anio": etiqueta_de_ciclo(-1), "Categoria": "Hogar",
         "Presupuesto_Asignado": 1111, "Porcentaje_Tope": 0},
    ]
    seleccion = app_mod.df_presup_periodo(presupuesto, rango)

    assert list(seleccion["Mes_Anio"]) == [etiqueta_de_ciclo(0)]
    assert float(seleccion["Presupuesto_Asignado"].iloc[0]) == 5000


def test_un_gasto_del_mes_siguiente_cuenta_en_el_ciclo_que_lo_financia(app_mod):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    transacciones = [
        # Ambos dentro del ciclo, aunque caigan en meses naturales distintos.
        {"Fecha": dia_de_ciclo(1),  "Tipo": "Egreso", "Categoria": "Hogar", "Monto": 100.0},
        {"Fecha": dia_de_ciclo(25), "Tipo": "Egreso", "Categoria": "Hogar", "Monto": 250.0},
        # Ya pertenece al ciclo siguiente.
        {"Fecha": dia_de_ciclo(0, 1), "Tipo": "Egreso", "Categoria": "Hogar", "Monto": 999.0},
    ]
    seleccion = app_mod.df_tx_periodo(transacciones, rango)
    assert float(seleccion["Monto"].sum()) == 350.0


def test_el_presupuesto_se_guarda_con_la_etiqueta_del_ciclo_en_curso(db_doble, app_mod):
    app_mod.guardar_presupuesto(1, "Hogar", 1000, 0, 0)
    assert db_doble.presupuestos_guardados[0][0] == D.etiqueta_ciclo()


def test_la_app_muestra_las_fechas_reales_del_periodo(app_mod):
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    texto = app_mod.mostrar_rango_activo(rango)
    # Las fechas del ciclo no son obvias de memoria: deben estar a la vista.
    assert app_mod.fecha_es(rango["inicio"]) in texto
    assert app_mod.fecha_es(rango["fin"]) in texto


def test_los_meses_se_rotulan_en_espanol(app_mod):
    # strftime("%b") depende del idioma del sistema; en Render salía en inglés.
    texto = app_mod.mostrar_rango_activo(app_mod.filtrar_fechas_locales("mes_actual"))
    assert any(mes in texto for mes in app_mod.MESES_ABREV)
