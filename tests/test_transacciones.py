"""Guardar, editar y eliminar transacciones desde el formulario."""

import pytest

from conftest import dia_de_ciclo

SALIDAS_GUARDAR = [
    ("alerta-formulario", "children"), ("alerta-formulario", "color"),
    ("alerta-formulario", "is_open"), ("intervalo-refresh", "n_intervals"),
    ("store-id-edicion", "data"), ("btn-guardar", "children"),
    ("inp-subcategoria", "value"), ("inp-detalle", "value"),
    ("inp-monto", "value"), ("inp-destino", "value"),
]


# Las cuentas que ve el formulario. Con ellas comprueba que el destino de una
# transferencia existe de verdad y, si es un pago de tarjeta, que es una tarjeta.
CUENTAS = [{"Nombre_Cuenta": "Banco Popular", "Tipo_Cuenta": "Cuenta de Ahorro"},
           {"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": "Tarjeta de Crédito"},
           {"Nombre_Cuenta": "TC Banreservas", "Tipo_Cuenta": "Tarjeta de Crédito"},
           {"Nombre_Cuenta": "Fondo Emergencia", "Tipo_Cuenta": "Fondo Inversión"}]


def estado_guardar(monto=1500, id_edicion=None, cuentas=None, **extra):
    # El orden importa: es el de los State del callback.
    campos = {
        "inp-fecha": dia_de_ciclo(1), "inp-responsable": "Jose",
        "inp-tipo": "Egreso", "inp-categoria": "Hogar", "inp-subcategoria": "",
        "inp-destino": None, "inp-cuenta": "TC Qik", "inp-detalle": "prueba",
        "inp-monto": monto,
    }
    campos.update(extra)
    return ([(k, "value", v) for k, v in campos.items()]
            + [("store-id-edicion", "data", id_edicion),
               ("intervalo-refresh", "n_intervals", 3),
               ("store-cuentas", "data",
                CUENTAS if cuentas is None else cuentas)])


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
         ("store-categoria-edicion", "data", {"categoria": "Transporte", "n": 1}),
         ("store-categorias-version", "data", 0)],
        estado=[("inp-categoria", "value", None)],
        disparado=["store-categoria-edicion.data"],
    )
    assert respuesta["inp-categoria"]["value"] == "Transporte"


def test_una_categoria_antigua_fuera_de_lista_se_conserva(llamar):
    respuesta = llamar(
        [("inp-categoria", "options"), ("inp-categoria", "value")],
        [("inp-tipo", "value", "Egreso"),
         ("store-categoria-edicion", "data", {"categoria": "Categoría Vieja", "n": 1}),
         ("store-categorias-version", "data", 0)],
        estado=[("inp-categoria", "value", None)],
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


# ── Cuenta destino de las transferencias ─────────────────────────────────────
# El destino tiene que coincidir letra por letra con una cuenta registrada o el
# saldo que recibe el dinero no se actualiza. Antes se tecleaba a mano en
# Subcategoría, sin ayuda y sin aviso al fallar: un pago a la tarjeta salía del
# banco y la deuda se quedaba igual.

def destinos(app_mod, categoria="Transferencia entre Cuentas",
             origen="Banco Popular", cuentas=None):
    """Los nombres que ofrece el desplegable de destino, y su texto de ayuda."""
    _, _, opciones, pista = app_mod.alternar_campo_destino(
        "Transferencia", categoria, origen,
        CUENTAS if cuentas is None else cuentas)
    return [o["value"] for o in opciones], pista


def test_el_destino_solo_se_pide_en_las_transferencias(app_mod):
    subcat, destino, _, _ = app_mod.alternar_campo_destino(
        "Egreso", "Hogar", "TC Qik", CUENTAS)
    assert subcat == {} and destino == {"display": "none"}

    subcat, destino, _, _ = app_mod.alternar_campo_destino(
        "Transferencia", "Pago TC", "Banco Popular", CUENTAS)
    assert subcat == {"display": "none"} and destino == {}


def test_la_lista_de_destinos_excluye_la_cuenta_de_origen(app_mod):
    # Transferirse dinero a uno mismo no es una transferencia; ofrecerlo solo
    # invita a equivocarse.
    nombres, _ = destinos(app_mod)

    assert nombres == ["TC Qik", "TC Banreservas", "Fondo Emergencia"]


def test_un_pago_de_tarjeta_solo_ofrece_tarjetas(app_mod):
    nombres, pista = destinos(app_mod, categoria="Pago TC")

    assert nombres == ["TC Qik", "TC Banreservas"]
    assert "tarjeta" in pista.lower()


def test_pagando_una_tarjeta_no_se_ofrece_ella_misma(app_mod):
    # Pagar la Qik desde la Qik no es nada; sale la otra.
    nombres, _ = destinos(app_mod, categoria="Pago TC", origen="TC Qik")

    assert nombres == ["TC Banreservas"]


def test_sin_tarjetas_registradas_se_ofrecen_todas_las_cuentas(app_mod):
    # Hoja a medio configurar: mejor ofrecer de más que un desplegable vacío
    # con el que no se puede guardar nada.
    solo_banco = [{"Nombre_Cuenta": "Banco Popular", "Tipo_Cuenta": "Cuenta de Ahorro"},
                  {"Nombre_Cuenta": "Fondo Emergencia", "Tipo_Cuenta": "Fondo Inversión"}]
    nombres, _ = destinos(app_mod, categoria="Pago TC", origen="Banco Popular",
                          cuentas=solo_banco)

    assert nombres == ["Fondo Emergencia"]


def transferir(llamar, **campos):
    """Guarda una transferencia. Las claves llevan guion, como los id de Dash."""
    base = {"inp-tipo": "Transferencia", "inp-categoria": "Pago TC",
            "inp-cuenta": "Banco Popular"}
    base.update(campos)
    return guardar(llamar, **base)


def test_una_transferencia_sin_destino_no_se_guarda(llamar, db_doble):
    respuesta = transferir(llamar)

    assert db_doble.insertadas == [], "no puede guardarse a medias"
    assert "Cuenta destino requerida" in respuesta["alerta-formulario"]["children"]
    assert respuesta["alerta-formulario"]["color"] == "danger"


def test_el_destino_elegido_se_guarda_donde_lo_busca_el_calculo(llamar, db_doble):
    # El cálculo de saldos lee el destino de Subcategoria, así que ahí va.
    transferir(llamar, **{"inp-destino": "TC Qik"})

    assert len(db_doble.insertadas) == 1
    assert db_doble.insertadas[0]["Subcategoria"] == "TC Qik"


def test_el_destino_manda_sobre_lo_que_quedara_escrito_a_mano(llamar, db_doble):
    # Si alguien tecleó algo antes de cambiar el Tipo, gana el desplegable: es
    # el único que garantiza un nombre válido.
    transferir(llamar, **{"inp-subcategoria": "Qik a secas",
                          "inp-destino": "TC Qik"})

    assert db_doble.insertadas[0]["Subcategoria"] == "TC Qik"


def test_en_un_egreso_la_subcategoria_sigue_siendo_libre(llamar, db_doble):
    guardar(llamar, **{"inp-subcategoria": "Supermercado"})

    assert db_doble.insertadas[0]["Subcategoria"] == "Supermercado"


def test_un_pago_de_tarjeta_a_una_cuenta_de_ahorro_se_rechaza(llamar, db_doble):
    """
    La trampa que el desplegable solo no cierra: si se elige el destino y
    DESPUÉS se cambia la categoría a «Pago TC», el valor elegido se queda
    puesto aunque ya no esté en la lista. Por eso también se comprueba aquí.
    """
    respuesta = transferir(llamar, **{"inp-categoria": "Pago TC",
                                      "inp-cuenta": "TC Qik",
                                      "inp-destino": "Fondo Emergencia"})

    assert db_doble.insertadas == []
    assert "no es una tarjeta de crédito" in respuesta["alerta-formulario"]["children"]


def test_un_destino_que_no_es_una_cuenta_se_rechaza(llamar, db_doble):
    # Puede colarse al editar una fila vieja escrita a mano.
    respuesta = transferir(llamar, **{"inp-destino": "Qik a secas"})

    assert db_doble.insertadas == []
    assert "no es ninguna de tus cuentas" in respuesta["alerta-formulario"]["children"]


def test_un_pago_de_tarjeta_a_una_tarjeta_pasa(llamar, db_doble):
    transferir(llamar, **{"inp-categoria": "Pago TC", "inp-destino": "TC Qik"})

    assert len(db_doble.insertadas) == 1
    assert db_doble.insertadas[0]["Subcategoria"] == "TC Qik"


def test_otras_transferencias_siguen_pudiendo_ir_a_cualquier_cuenta(llamar, db_doble):
    # Solo «Pago TC» exige tarjeta; un depósito al fondo no.
    transferir(llamar, **{"inp-categoria": "Ahorro",
                          "inp-destino": "Fondo Emergencia"})

    assert db_doble.insertadas[0]["Subcategoria"] == "Fondo Emergencia"


def test_sin_la_lista_de_cuentas_no_se_bloquea_el_guardado(llamar, db_doble):
    # Si los datos aún no han cargado, mejor guardar que impedirlo: el destino
    # lo eligió el desplegable, que ya filtraba.
    transferir(llamar, cuentas=[], **{"inp-destino": "TC Qik"})

    assert len(db_doble.insertadas) == 1
