"""
Planear el presupuesto del próximo ciclo sin tocar el que está en curso.

Cada línea de la hoja Presupuesto_Mensual lleva la etiqueta de su ciclo
('MM-YYYY', ver test_ciclo.py), así que basta con guardar con la etiqueta del
ciclo siguiente: el semáforo del ciclo actual no la ve hasta que empiece.
"""

import database as D
from conftest import etiqueta_de_ciclo, textos

AHORA, PROXIMO = etiqueta_de_ciclo(0), etiqueta_de_ciclo(1)


def linea(ciclo, categoria, monto, tope=0):
    return {"Mes_Anio": ciclo, "Categoria": categoria,
            "Presupuesto_Asignado": monto, "Porcentaje_Tope": tope}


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


# ── Ver lo que ya hay ─────────────────────────────────────────────────────────

DATOS = [linea(AHORA, "Hogar", 25000), linea(AHORA, "Transporte", 8000, 10),
         linea(PROXIMO, "Hogar", 27000)]


def test_el_formulario_enseña_lo_puesto_para_ese_ciclo(app_mod):
    monto, tope, _, _ = app_mod.mostrar_presupuesto_ciclo("proximo", "Hogar", DATOS)
    assert (monto, tope) == (27000.0, None)
    monto, tope, _, _ = app_mod.mostrar_presupuesto_ciclo("actual", "Transporte", DATOS)
    assert (monto, tope) == (8000.0, 10.0)


def test_una_categoria_sin_presupuesto_deja_el_monto_vacio(app_mod):
    # Si quedara el número de la categoría anterior, se guardaría sin querer.
    monto, tope, _, _ = app_mod.mostrar_presupuesto_ciclo("proximo", "Transporte", DATOS)
    assert monto is None and tope is None


def test_el_resumen_es_solo_del_ciclo_elegido(app_mod):
    _, _, resumen, _ = app_mod.mostrar_presupuesto_ciclo("proximo", "Hogar", DATOS)
    texto = textos(resumen)
    assert "Hogar" in texto and "Transporte" not in texto
    assert "27,000" in texto and "25,000" not in texto


def test_el_proximo_vacio_lo_dice(app_mod):
    _, _, resumen, _ = app_mod.mostrar_presupuesto_ciclo(
        "proximo", "Hogar", [linea(AHORA, "Hogar", 25000)])
    assert "Aún no hay presupuesto para el próximo ciclo" in textos(resumen)


def test_copiar_solo_se_ofrece_hacia_el_proximo_y_si_falta_algo(app_mod):
    oculto = {"display": "none"}
    assert app_mod.mostrar_presupuesto_ciclo("actual", "Hogar", DATOS)[3] == oculto
    assert app_mod.mostrar_presupuesto_ciclo("proximo", "Hogar", DATOS)[3] == {}
    completo = DATOS + [linea(PROXIMO, "Transporte", 9000)]
    assert app_mod.mostrar_presupuesto_ciclo("proximo", "Hogar", completo)[3] == oculto


# ── Copiar el de este ciclo al próximo ────────────────────────────────────────

def test_copiar_no_pisa_lo_ya_puesto_en_el_proximo(db_doble, app_mod):
    db_doble.presupuesto = [dict(f) for f in DATOS]
    _, aviso, color, _ = app_mod.copiar_presupuesto_al_proximo(1, 0)

    proximo = {f["Categoria"]: f["Presupuesto_Asignado"]
               for f in db_doble.presupuesto if f["Mes_Anio"] == PROXIMO}
    assert proximo == {"Hogar": 27000, "Transporte": 8000}
    assert color == "success" and "1 categoría" in aviso


def test_copiar_no_toca_el_ciclo_actual(db_doble, app_mod):
    db_doble.presupuesto = [dict(f) for f in DATOS]
    app_mod.copiar_presupuesto_al_proximo(1, 0)
    assert [f for f in db_doble.presupuesto if f["Mes_Anio"] == AHORA] == DATOS[:2]


def test_si_no_falta_nada_no_escribe(db_doble, app_mod):
    db_doble.presupuesto = [linea(AHORA, "Hogar", 1), linea(PROXIMO, "Hogar", 2)]
    _, _, color, _ = app_mod.copiar_presupuesto_al_proximo(1, 0)
    assert color == "info" and db_doble.presupuestos_guardados == []


class HojaPresupuesto:
    """Hoja falsa: cuenta lecturas y escrituras de verdad."""

    def __init__(self, filas):
        self.filas, self.lecturas, self.escrituras = filas, 0, []

    def get_all_records(self, expected_headers=None):
        self.lecturas += 1
        return [dict(f) for f in self.filas]

    def append_rows(self, filas):
        self.escrituras.append(filas)


def test_la_base_copia_con_una_lectura_y_una_escritura():
    # Una llamada por categoría agotaría la cuota de Sheets (60 por minuto).
    db = D.GoogleSheetsDB()
    hoja = HojaPresupuesto([linea("10-2026", "Hogar", "25,000.00"),
                            linea("10-2026", "Transporte", 8000, 10),
                            linea("10-2026", "Salud", 3000),
                            linea("11-2026", "Hogar", 27000)])
    db._get_worksheet = lambda clave: hoja

    assert db.copiar_presupuesto("10-2026", "11-2026") == 2
    assert hoja.lecturas == 1 and len(hoja.escrituras) == 1
    assert hoja.escrituras[0] == [["11-2026", "Transporte", 8000.0, 10.0],
                                  ["11-2026", "Salud", 3000.0, 0.0]]


def test_la_base_sin_nada_que_copiar_no_escribe():
    db = D.GoogleSheetsDB()
    hoja = HojaPresupuesto([linea("10-2026", "Hogar", 1), linea("11-2026", "Hogar", 2)])
    db._get_worksheet = lambda clave: hoja
    assert db.copiar_presupuesto("10-2026", "11-2026") == 0
    assert hoja.escrituras == []
