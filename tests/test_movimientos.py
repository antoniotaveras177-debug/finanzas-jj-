"""Movimientos día a día, calendario, Estadísticas y Cuentas (al estilo de las
apps de gastos de bolsillo)."""

import json
import re
from datetime import date
from pathlib import Path

from conftest import (dia_de_ciclo, textos, nuevo_cliente, abrir_sesion_en)

CUENTAS = [{"Nombre_Cuenta": "Banco", "Tipo_Cuenta": "Cuenta de Ahorro"},
           {"Nombre_Cuenta": "Fondo", "Tipo_Cuenta": "Fondo Inversión"},
           {"Nombre_Cuenta": "Visa", "Tipo_Cuenta": "Tarjeta de Crédito"}]


def tx(id_, dia, tipo, categoria, monto, cuenta="Banco", destino="", ciclo=0,
       detalle=""):
    return {"ID_Tx": id_, "Fecha": dia_de_ciclo(dia, ciclo), "Responsable": "Jose",
            "Tipo": tipo, "Categoria": categoria, "Subcategoria": destino,
            "Cuenta_Origen": cuenta, "Detalle": detalle, "Monto": monto}


TXS = [
    tx("T1", 0, "Ingreso", "Salario", 50000),
    tx("T2", 1, "Egreso", "Hogar", 3000, detalle="Luz"),
    tx("T3", 1, "Egreso", "Alimentación", 2000, cuenta="Visa", detalle="Súper"),
    # Pago de la tarjeta: transferencia, pero sale del ciclo como un gasto.
    tx("T4", 2, "Transferencia", "Pago TC", 1500, destino="Visa"),
    # Al ahorro: se mueve de sitio, no se gasta.
    tx("T5", 2, "Transferencia", "Ahorro", 4000, destino="Fondo"),
    # Del ciclo anterior: no sale en la lista del actual.
    tx("T0", 3, "Egreso", "Hogar", 999, ciclo=-1, detalle="Antiguo"),
]


def pintar(app_mod, busqueda="", tipo="", quien="", rango=None):
    rango = rango or app_mod.rango_de_ciclo(0)
    return app_mod.pintar_movimientos(TXS, rango, CUENTAS, tipo, quien, busqueda)


def ids_de(componente) -> list:
    """Los ID_Tx de las filas de movimientos, en el orden en que se ven."""
    plano = json.dumps(componente, default=lambda c: c.to_plotly_json(),
                       ensure_ascii=False)
    return re.findall(r'"lista": "\w+", "id": "(T\d)"', plano)


# ── La lista del ciclo ───────────────────────────────────────────────────────

def test_la_lista_va_por_dias_del_mas_reciente_al_mas_antiguo(app_mod):
    lista, _ = pintar(app_mod)
    fechas = [d.id for d in lista]
    assert fechas == [f"dia-dia-{dia_de_ciclo(n)}" for n in (2, 1, 0)]


def test_el_ciclo_anterior_no_se_cuela(app_mod):
    lista, _ = pintar(app_mod)
    assert "T0" not in ids_de(lista)
    anterior, _ = pintar(app_mod, rango=app_mod.rango_de_ciclo(-1))
    assert ids_de(anterior) == ["T0"]


def test_el_resumen_cuenta_el_pago_de_la_tarjeta_como_gasto(app_mod):
    # Igual que el semáforo y el pastel: 3000 + 2000 + 1500. El ahorro no.
    _, resumen = pintar(app_mod)
    texto = textos(resumen)
    assert "RD$ 50,000.00" in texto
    assert "RD$ 6,500.00" in texto
    assert "RD$ 43,500.00" in texto


def test_cada_dia_dice_lo_que_entro_y_salio(app_mod):
    lista, _ = pintar(app_mod)
    dia_1 = next(d for d in lista if d.id.endswith(dia_de_ciclo(1)))
    assert "RD$ 5,000.00" in textos(dia_1.children[0])


def test_el_buscador_mira_en_todos_los_ciclos(app_mod):
    lista, _ = pintar(app_mod, busqueda="antiguo")
    assert ids_de(lista) == ["T0"]
    assert "1 resultado(s)" in textos(lista)


def test_los_filtros_recortan_la_lista(app_mod):
    lista, _ = pintar(app_mod, tipo="Transferencia")
    assert sorted(ids_de(lista)) == ["T4", "T5"]


def test_un_ciclo_vacio_lo_dice(app_mod):
    lista, resumen = app_mod.pintar_movimientos([], app_mod.rango_de_ciclo(0),
                                                CUENTAS, "", "", "")
    assert "Toca + para registrar" in textos(lista)
    assert "RD$ 0.00" in textos(resumen)


def test_una_fecha_ilegible_no_rompe_la_lista(app_mod):
    malas = [dict(TXS[1], Fecha="ayer")]
    lista, _ = app_mod.pintar_movimientos(malas, {"inicio": "2000-01-01",
                                                  "fin": "2099-12-31"},
                                          CUENTAS, "", "", "")
    assert lista is not None


# ── Calendario ───────────────────────────────────────────────────────────────

def botones_de(calendario):
    return [c for c in calendario.children if getattr(c, "id", None)]


def test_el_calendario_tiene_todos_los_dias_del_ciclo(app_mod):
    rango = app_mod.rango_de_ciclo(0)
    dias = (date.fromisoformat(rango["fin"]) - date.fromisoformat(rango["inicio"])).days + 1
    celdas = botones_de(app_mod.pintar_calendario(TXS, rango, CUENTAS, None))
    assert len(celdas) == dias
    assert celdas[0].id["fecha"] == rango["inicio"]


def test_el_calendario_empieza_en_su_dia_de_la_semana(app_mod):
    rango = app_mod.rango_de_ciclo(0)
    rejilla = app_mod.pintar_calendario(TXS, rango, CUENTAS, None).children
    huecos = [c for c in rejilla if getattr(c, "className", "") == "cal-vacia"]
    assert len(huecos) == date.fromisoformat(rango["inicio"]).weekday()


def test_cada_dia_del_calendario_suma_lo_suyo(app_mod):
    celdas = botones_de(app_mod.pintar_calendario(TXS, app_mod.rango_de_ciclo(0),
                                                  CUENTAS, dia_de_ciclo(1)))
    dia_1 = next(c for c in celdas if c.id["fecha"] == dia_de_ciclo(1))
    assert "5,000" in textos(dia_1)
    assert "elegido" in dia_1.className


def test_el_detalle_del_dia_enseña_sus_movimientos(app_mod):
    detalle = app_mod.detalle_dia(dia_de_ciclo(1), TXS, CUENTAS)
    assert sorted(ids_de(detalle)) == ["T2", "T3"]
    assert "Toca un día" in textos(app_mod.detalle_dia(None, TXS, CUENTAS))


# ── Tocar un movimiento lo abre para editar ──────────────────────────────────

def tocar(app_mod, id_tx, clics=1):
    """Simula el toque en una fila: un callback con id de patrón (ALL)."""
    cliente = nuevo_cliente(app_mod)
    abrir_sesion_en(cliente)
    salidas = ["inp-fecha.value", "inp-responsable.value", "inp-tipo.value",
               "inp-cuenta.value", "inp-subcategoria.value", "inp-destino.value",
               "inp-detalle.value", "inp-monto.value", "store-id-edicion.data",
               "btn-guardar.children", "store-categoria-edicion.data",
               "hoja-cuenta.is_open"]
    clave = next(k for k in app_mod.app.callback_map
                 if [x.split("@")[0] for x in k.strip(".").split("...")] == salidas)
    fila = {"type": "mov", "lista": "dia", "id": id_tx}
    cuerpo = {
        "output": clave,
        "outputs": [{"id": s.split(".")[0], "property": s.split(".")[1]} for s in salidas],
        "inputs": [[{"id": fila, "property": "n_clicks", "value": clics}]],
        "state": [{"id": "store-transacciones", "property": "data", "value": TXS}],
        "changedPropIds": [json.dumps(fila, sort_keys=True, separators=(",", ":"))
                           + ".n_clicks"],
    }
    r = cliente.post("/_dash-update-component", json=cuerpo)
    assert r.status_code in (200, 204), r.data[:300]
    return r.get_json()["response"] if r.status_code == 200 else {}


def test_tocar_un_movimiento_lo_carga_en_el_formulario(app_mod):
    r = tocar(app_mod, "T3")
    assert r["store-id-edicion"]["data"] == "T3"
    assert r["inp-monto"]["value"] == 2000
    assert r["inp-cuenta"]["value"] == "Visa"
    assert r["store-categoria-edicion"]["data"]["categoria"] == "Alimentación"


def test_repintar_la_lista_no_abre_nada(app_mod):
    # Una lista recién pintada trae n_clicks=0 en cada fila.
    assert "store-id-edicion" not in tocar(app_mod, "T3", clics=0)


def test_un_movimiento_que_ya_no_existe_no_se_carga(app_mod):
    assert "store-id-edicion" not in tocar(app_mod, "T999")


def test_el_mas_abre_el_formulario_en_blanco(app_mod):
    nuevo = app_mod.formulario_nuevo(1, "T3")
    assert nuevo[0] is None                       # fuera del modo edición
    assert nuevo[5] is None                       # monto vacío
    # Sin edición en curso, lo escrito a medias se respeta.
    assert app_mod.formulario_nuevo(1, None)[0] is app_mod.no_update


def test_el_formulario_dice_si_edita_y_solo_entonces_deja_eliminar(app_mod):
    titulo, estilo = app_mod.modo_formulario("T3")
    assert "T3" in titulo and estilo == {}
    titulo, estilo = app_mod.modo_formulario(None)
    assert titulo == "Nueva transacción" and estilo == {"display": "none"}


# ── Estadísticas ─────────────────────────────────────────────────────────────

def test_las_categorias_van_de_mayor_a_menor_con_el_pago_de_deuda(app_mod):
    por_cat = app_mod.montos_por_categoria(TXS, app_mod.rango_de_ciclo(0), CUENTAS)
    assert list(por_cat["Categoria"]) == ["Hogar", "Alimentación", "Deudas"]


def test_estadisticas_tambien_enseña_los_ingresos(app_mod):
    rango = app_mod.rango_de_ciclo(0)
    figura = app_mod.actualizar_donut(TXS, rango, CUENTAS, None, "Ingreso")
    assert list(figura.data[0].labels) == ["Salario"]
    filas, titulo = app_mod.actualizar_lista_stats(TXS, rango, CUENTAS, None, "Ingreso")
    assert titulo == "Ingresos por categoría"
    assert "100%" in textos(filas)


def test_la_lista_de_estadisticas_usa_los_colores_del_pastel(app_mod):
    rango = app_mod.rango_de_ciclo(0)
    figura = app_mod.actualizar_donut(TXS, rango, CUENTAS, "rosa", "Egreso")
    filas, _ = app_mod.actualizar_lista_stats(TXS, rango, CUENTAS, "rosa", "Egreso")
    colores = [f.children[0].style["--stats-color"] for f in filas]
    assert colores == list(figura.data[0].marker.colors)
    assert [f.children[1].children for f in filas] == list(figura.data[0].labels)


# ── Cuentas ──────────────────────────────────────────────────────────────────

def test_la_cabecera_de_cuentas_dice_activos_pasivos_y_neto(app_mod, db_doble):
    db_doble.cuentas = [dict(c, Balance_Inicial=b) for c, b in
                        zip(CUENTAS, (10000, 5000, 2000))]
    texto = textos(app_mod.actualizar_hero(db_doble.calcular_balances()))
    assert "Activos" in texto and "Pasivos" in texto
    assert "RD$ 13,000.00" in texto


def test_tocar_una_cuenta_enseña_lo_que_sale_y_lo_que_entra(app_mod):
    cliente = nuevo_cliente(app_mod)
    abrir_sesion_en(cliente)
    salidas = ["hoja-cuenta.is_open", "hoja-cuenta.title", "movs-cuenta.children"]
    clave = next(k for k in app_mod.app.callback_map
                 if [x.split("@")[0] for x in k.strip(".").split("...")] == salidas)
    fila = {"type": "cuenta-ver", "nombre": "Visa"}
    r = cliente.post("/_dash-update-component", json={
        "output": clave,
        "outputs": [{"id": s.split(".")[0], "property": s.split(".")[1]} for s in salidas],
        "inputs": [[{"id": fila, "property": "n_clicks", "value": 1}]],
        "state": [{"id": "store-transacciones", "property": "data", "value": TXS},
                  {"id": "store-cuentas", "property": "data", "value": CUENTAS},
                  {"id": "store-balances", "property": "data", "value": {}}],
        "changedPropIds": [json.dumps(fila, sort_keys=True, separators=(",", ":"))
                           + ".n_clicks"],
    }).get_json()["response"]
    assert r["hoja-cuenta"]["title"] == "Visa"
    # La compra con la tarjeta (sale) y el pago que le llega (entra).
    assert sorted(ids_de(r["movs-cuenta"]["children"])) == ["T3", "T4"]
    # Y el pago se pinta como entrada (la compra es un Egreso: no puede serlo).
    assert "cifra-ingreso" in json.dumps(r["movs-cuenta"]["children"])



def test_en_la_hoja_de_la_tarjeta_el_pago_entra_y_no_suma_como_gasto(app_mod):
    # Para la tarjeta, el pago que le llega baja la deuda: es una entrada,
    # no otra compra. Antes salía en rojo y se sumaba a lo gastado del día.
    tipos = app_mod.mapa_tipos_cuenta(CUENTAS)
    pago = TXS[3]
    assert app_mod.clase_movimiento(pago, tipos, cuenta="Visa") == "ingreso"
    assert app_mod.totales_movimientos([pago], tipos, cuenta="Visa") == (1500, 0)


def test_en_la_hoja_del_banco_el_pago_de_la_tarjeta_sigue_saliendo(app_mod):
    tipos = app_mod.mapa_tipos_cuenta(CUENTAS)
    assert app_mod.clase_movimiento(TXS[3], tipos, cuenta="Banco") == "gasto"
    # Y en la lista general, igual que antes: cuenta como gasto del ciclo.
    assert app_mod.clase_movimiento(TXS[3], tipos) == "gasto"

# ── Pestañas ─────────────────────────────────────────────────────────────────

def test_cada_pestaña_tiene_su_vista_y_appjs_las_conoce(app_mod):
    with app_mod.server.test_request_context():
        pagina = json.dumps(app_mod.servir_layout().to_plotly_json(),
                            default=lambda c: c.to_plotly_json())
    js = (Path(app_mod.__file__).parent / "assets" / "app.js").read_text()
    vistas_js = re.search(r"var VISTAS = \[([^\]]*)\]", js).group(1)
    for vista, _, _ in app_mod.VISTAS + [("registrar", None, None)]:
        assert f'"vista-{vista}"' in pagina, vista
        assert f'"{vista}"' in vistas_js, vista
