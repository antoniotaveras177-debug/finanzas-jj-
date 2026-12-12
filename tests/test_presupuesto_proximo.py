"""
Planear el presupuesto del próximo ciclo sin tocar el que está en curso.

Cada línea de la hoja Presupuesto_Mensual lleva la etiqueta de su ciclo
('MM-YYYY', ver test_ciclo.py), así que basta con guardar con la etiqueta del
ciclo siguiente: el semáforo del ciclo actual no la ve hasta que empiece.
"""

import database as D
from conftest import etiqueta_de_ciclo

AHORA, PROXIMO = etiqueta_de_ciclo(0), etiqueta_de_ciclo(1)


# ── Guardar ───────────────────────────────────────────────────────────────────

def test_el_proximo_se_guarda_con_la_etiqueta_del_ciclo_siguiente(db_doble, app_mod):
    app_mod.guardar_presupuesto(1, "Hogar", 30000, 0, 0, "proximo")
    assert db_doble.presupuestos_guardados == [(PROXIMO, "Hogar", 30000.0, 0.0)]


def test_guardar_el_proximo_no_toca_el_actual(db_doble, app_mod):
    app_mod.guardar_presupuesto(1, "Hogar", 30000, 0, 0, "proximo")
    assert all(mes != AHORA for mes, *_ in db_doble.presupuestos_guardados)


def test_sin_elegir_ciclo_sigue_siendo_el_actual(db_doble, app_mod):
    # Lo de siempre: quien no toque el selector guarda en el ciclo en curso.
    app_mod.guardar_presupuesto(1, "Hogar", 1000, 0, 0)
    app_mod.guardar_presupuesto(1, "Hogar", 1000, 0, 0, "actual")
    assert [g[0] for g in db_doble.presupuestos_guardados] == [AHORA, AHORA]


def test_el_aviso_dice_para_que_ciclo_y_que_el_actual_no_cambia(db_doble, app_mod):
    _, aviso, color, _ = app_mod.guardar_presupuesto(1, "Hogar", 30000, 0, 0, "proximo")
    ini = app_mod.ciclo_de_presupuesto("proximo")
    assert color == "success"
    assert "próximo ciclo" in aviso and "no cambia" in aviso
    assert app_mod.rango_ciclo_es(ini) in aviso


def test_el_ciclo_elegido_llega_al_callback_desde_el_navegador(llamar, db_doble):
    # El selector es un State más: comprueba que llega al parámetro correcto.
    llamar(
        [("alerta-presupuesto", "is_open"), ("alerta-presupuesto", "children"),
         ("alerta-presupuesto", "color"), ("intervalo-refresh", "n_intervals")],
        [("btn-guardar-presupuesto", "n_clicks", 1)],
        [("inp-pres-cat", "value", "Hogar"), ("inp-pres-monto", "value", 500),
         ("inp-pres-porc", "value", None), ("intervalo-refresh", "n_intervals", 0),
         ("inp-pres-ciclo", "value", "proximo")],
        ["btn-guardar-presupuesto.n_clicks"],
    )
    assert db_doble.presupuestos_guardados == [(PROXIMO, "Hogar", 500.0, 0.0)]


def test_los_ciclos_son_consecutivos(app_mod):
    actual = app_mod.ciclo_de_presupuesto("actual")
    proximo = app_mod.ciclo_de_presupuesto("proximo")
    assert proximo == D.fin_ciclo(actual) + D.timedelta(days=1)
