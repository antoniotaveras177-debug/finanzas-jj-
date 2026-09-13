"""Guardar, editar y eliminar transacciones desde el formulario."""

import pytest

from conftest import dia_de_ciclo

SALIDAS_GUARDAR = [
    ("alerta-formulario", "children"), ("alerta-formulario", "color"),
    ("alerta-formulario", "is_open"), ("intervalo-refresh", "n_intervals"),
    ("store-id-edicion", "data"), ("btn-guardar", "children"),
    ("inp-subcategoria", "value"), ("inp-detalle", "value"), ("inp-monto", "value"),
]


def estado_guardar(monto=1500, id_edicion=None, **extra):
    campos = {
        "inp-fecha": dia_de_ciclo(1), "inp-responsable": "Jose",
        "inp-tipo": "Egreso", "inp-categoria": "Hogar", "inp-subcategoria": "",
        "inp-cuenta": "TC Qik", "inp-detalle": "prueba", "inp-monto": monto,
    }
    campos.update(extra)
    return ([(k, "value", v) for k, v in campos.items()]
            + [("store-id-edicion", "data", id_edicion),
               ("intervalo-refresh", "n_intervals", 3)])


def guardar(llamar, **kwargs):
    return llamar(SALIDAS_GUARDAR, [("btn-guardar", "n_clicks", 1)],
                  estado_guardar(**kwargs), ["btn-guardar.n_clicks"])


@pytest.mark.parametrize("campo, valor, esperado", [
    ("inp-monto", None, "Monto debe ser mayor a 0"),
    ("inp-monto", 0, "Monto debe ser mayor a 0"),
    ("inp-fecha", "", "Fecha requerida"),
    ("inp-cuenta", "", "Cuenta/Tarjeta requerida"),
    ("inp-categoria", "", "Categoría requerida"),
])
def test_un_campo_vacio_avisa_en_vez_de_romper(llamar, db_doble, campo, valor, esperado):
    # Regresión: el callback declaraba 4 salidas y devolvía 9, así que
    # cualquier error de validación tumbaba el guardado con un HTTP 500.
    respuesta = guardar(llamar, **{campo: valor})

    assert esperado in respuesta["alerta-formulario"]["children"]
    assert respuesta["alerta-formulario"]["color"] == "danger"
    assert db_doble.insertadas == []


def test_guardar_inserta_y_limpia_el_formulario(llamar, db_doble):
    respuesta = guardar(llamar)

    assert len(db_doble.insertadas) == 1
    assert db_doble.insertadas[0]["Monto"] == 1500
    assert respuesta["intervalo-refresh"]["n_intervals"] == 4   # refresca los datos
    assert respuesta["inp-monto"]["value"] is None              # limpia el monto


def test_tras_editar_el_siguiente_guardado_crea_una_transaccion_nueva(llamar, db_doble):
    # Regresión: el ID de edición no se limpiaba, así que el siguiente
    # "Guardar" sobrescribía la transacción recién editada.
    respuesta = guardar(llamar, id_edicion="TX-ANTIGUA")

    assert db_doble.actualizadas[0][0] == "TX-ANTIGUA"
    assert respuesta["store-id-edicion"]["data"] is None

    guardar(llamar, id_edicion=None)
    assert len(db_doble.insertadas) == 1
    assert len(db_doble.actualizadas) == 1


def test_si_la_escritura_falla_no_se_limpia_el_formulario(llamar, db_doble):
    db_doble.fallar_escrituras = True
    respuesta = guardar(llamar)

    assert respuesta["alerta-formulario"]["color"] == "danger"
    assert "intervalo-refresh" not in respuesta       # no refresca en falso


def test_editar_conserva_la_categoria_original(llamar):
    # Regresión: cambiar el Tipo reseteaba la categoría a la primera de la
    # lista, y al guardar se reclasificaba el movimiento sin avisar.
    respuesta = llamar(
        [("inp-categoria", "options"), ("inp-categoria", "value")],
        [("inp-tipo", "value", "Egreso"),
         ("store-categoria-edicion", "data", {"categoria": "Transporte", "n": 1})],
        disparado=["store-categoria-edicion.data"],
    )
    assert respuesta["inp-categoria"]["value"] == "Transporte"


def test_una_categoria_antigua_fuera_de_lista_se_conserva(llamar):
    respuesta = llamar(
        [("inp-categoria", "options"), ("inp-categoria", "value")],
        [("inp-tipo", "value", "Egreso"),
         ("store-categoria-edicion", "data", {"categoria": "Categoría Vieja", "n": 1})],
        disparado=["store-categoria-edicion.data"],
    )
    assert respuesta["inp-categoria"]["value"] == "Categoría Vieja"


SALIDAS_BORRAR = [
    ("modal-eliminar", "is_open"), ("store-id-a-eliminar", "data"),
    ("alerta-tabla", "children"), ("alerta-tabla", "is_open"),
    ("alerta-tabla", "color"), ("tabla-transacciones", "selected_rows"),
    ("intervalo-refresh", "n_intervals"),
]


def borrar(llamar, id_tx):
    return llamar(
        SALIDAS_BORRAR,
        [("btn-eliminar", "n_clicks", 0), ("btn-cancelar-eliminar", "n_clicks", 0),
         ("btn-confirmar-eliminar", "n_clicks", 1)],
        [("tabla-transacciones", "selected_rows", [0]),
         ("tabla-transacciones", "data", [{"ID_Tx": id_tx}]),
         ("store-id-a-eliminar", "data", id_tx),
         ("intervalo-refresh", "n_intervals", 7)],
        ["btn-confirmar-eliminar.n_clicks"],
    )


def test_eliminar_refresca_la_tabla_y_avisa(llamar, db_doble):
    respuesta = borrar(llamar, "TX-1")

    assert db_doble.eliminadas == ["TX-1"]
    assert respuesta["alerta-tabla"]["color"] == "success"
    assert respuesta["intervalo-refresh"]["n_intervals"] == 8   # antes quedaba obsoleta
    assert respuesta["tabla-transacciones"]["selected_rows"] == []


def test_si_el_borrado_falla_lo_dice(llamar, db_doble):
    # Regresión: antes anunciaba "eliminada" por el hecho de pulsar Confirmar.
    db_doble.fallar_escrituras = True
    respuesta = borrar(llamar, "TX-1")

    assert respuesta["alerta-tabla"]["color"] == "danger"
    assert "intervalo-refresh" not in respuesta


def test_los_montos_de_la_tabla_son_numericos(llamar):
    # Como texto, la columna se ordenaba alfabéticamente ("9.00" > "1,000.00").
    respuesta = llamar(
        [("tabla-transacciones", "data")],
        [("store-transacciones", "data", [
            {"ID_Tx": "a", "Tipo": "Egreso", "Responsable": "Jose", "Monto": 1000.0},
            {"ID_Tx": "b", "Tipo": "Egreso", "Responsable": "Jose", "Monto": 9.0}]),
         ("filtro-tipo", "value", ""), ("filtro-responsable", "value", ""),
         ("filtro-busqueda", "value", "")],
        disparado=["store-transacciones.data"],
    )
    montos = [f["Monto"] for f in respuesta["tabla-transacciones"]["data"]]
    assert all(isinstance(m, (int, float)) for m in montos)
