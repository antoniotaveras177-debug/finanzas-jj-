"""
Los temas: que cada uno esté completo en sus dos mitades (temas.py y
styles.css) y que todo su texto se lea. Las reglas de contraste están en
tests/contraste.py.
"""

import re

import pytest

import marca
import temas
from contraste import leer_temas, problemas, rgb

CSS = leer_temas()
HEX = re.compile(r"#[0-9a-fA-F]{6}")


def test_cada_tema_tiene_su_bloque_en_la_hoja_y_viceversa():
    assert set(temas.TEMAS) == set(CSS)


def test_el_tema_por_defecto_existe():
    assert temas.TEMA_POR_DEFECTO in temas.TEMAS


@pytest.mark.parametrize("clave", list(temas.TEMAS))
def test_el_bloque_define_todas_las_variables(clave):
    faltan = [v for v in temas.VARIABLES if v not in CSS.get(clave, {})]
    assert faltan == [], f"al tema «{clave}» le faltan {faltan}"


@pytest.mark.parametrize("clave", list(temas.TEMAS))
def test_todo_el_texto_se_lee(clave):
    fallos = problemas(CSS[clave])
    assert fallos == [], f"«{clave}»:\n  " + "\n  ".join(fallos)


@pytest.mark.parametrize("clave", list(temas.TEMAS))
def test_la_entrada_de_temas_py_esta_completa(clave):
    t = temas.TEMAS[clave]
    assert t["nombre"] and isinstance(t["oscuro"], bool)
    assert len(t["muestras"]) == 5 and all(HEX.fullmatch(c) for c in t["muestras"])
    assert len(t["serie"]) >= 6 and all(HEX.fullmatch(c) for c in t["serie"])
    for campo in ("barra", "texto", "tenue", "rejilla", "ingreso", "egreso"):
        assert HEX.fullmatch(t[campo]), f"{clave}.{campo}"


@pytest.mark.parametrize("clave", list(temas.TEMAS))
def test_los_graficos_usan_los_mismos_colores_que_la_pagina(clave):
    # Plotly no lee variables CSS: temas.py lleva una copia, y una copia
    # que se desvía es un gráfico de otro color que el resto de la página.
    t, css = temas.TEMAS[clave], CSS[clave]
    pares = {"texto": "--jj-texto", "tenue": "--jj-tenue",
             "ingreso": "--jj-ingreso", "egreso": "--jj-gasto"}
    for campo, variable in pares.items():
        assert rgb(t[campo]) == rgb(css[variable]), f"{clave}.{campo} ≠ {variable}"


@pytest.mark.parametrize("clave", list(temas.TEMAS))
def test_claro_u_oscuro_coincide_con_la_hoja(clave):
    esperado = "dark" if temas.TEMAS[clave]["oscuro"] else "light"
    assert CSS[clave].get("color-scheme") == esperado


def test_los_nombres_no_se_repiten():
    nombres = [t["nombre"] for t in temas.TEMAS.values()]
    assert len(nombres) == len(set(nombres))


def test_un_tema_desconocido_cae_en_el_de_por_defecto():
    # Un navegador con un tema guardado que ya no existe no se queda sin colores.
    assert temas.tema_de("no-existe") is temas.TEMAS[temas.TEMA_POR_DEFECTO]
    assert temas.tema_de(None) is temas.TEMAS[temas.TEMA_POR_DEFECTO]


def test_el_head_conoce_todos_los_temas():
    script = temas.script_cabecera()
    for clave in temas.TEMAS:
        assert f'"{clave}"' in script


def test_el_selector_ofrece_todos_los_temas(app_mod):
    from conftest import textos
    hoja = app_mod.crear_hoja_temas()
    opciones = hoja.children.children
    assert [o.id["index"] for o in opciones] == list(temas.TEMAS)
    assert all(temas.TEMAS[o.id["index"]]["nombre"] in textos(o) for o in opciones)


def test_el_donut_no_se_queda_sin_colores_del_tema(app_mod):
    # Hay más categorías de gasto que colores en la serie: las que sobran
    # repiten la serie en vez de caer en la paleta por defecto de Plotly.
    categorias = marca.CATEGORIAS["Egreso"]
    txs = [{"Fecha": app_mod.obtener_fechas_filtro("mes_actual")[0], "Tipo": "Egreso",
            "Categoria": c, "Monto": 100 + i} for i, c in enumerate(categorias)]
    rango = app_mod.filtrar_fechas_locales("mes_actual")
    for clave, tema in temas.TEMAS.items():
        colores = app_mod.actualizar_donut(txs, rango, None, clave).data[0].marker.colors
        assert len(colores) == len(categorias) > len(tema["serie"])
        assert set(colores) <= set(tema["serie"])
