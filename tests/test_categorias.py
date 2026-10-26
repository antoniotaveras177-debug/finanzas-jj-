"""
Categorías editables desde la app.

Antes eran una constante en app.py: cambiarlas exigía editar el código y
volver a desplegar. Ahora viven en la hoja de la pareja, así que estas pruebas
se centran en lo que puede salir mal al tocarlas desde la interfaz: quitar una
que está en uso, dejar un tipo sin ninguna, duplicarla con otras mayúsculas, y
—la más importante— que un reinicio no le devuelva las que quitó.
"""

import pytest

import database as D
import marca as MK
from conftest import DobleDB


class HojaFalsa:
    """Lo justo de una hoja de gspread para la hoja de Categorias."""

    def __init__(self, filas=None):
        self.cabecera = list(D.COLS_CATEGORIAS)
        self.filas = [list(f) for f in (filas or [])]

    def get_all_values(self):
        return [self.cabecera] + self.filas

    def get_all_records(self, expected_headers=None):
        return [dict(zip(self.cabecera, f)) for f in self.filas]

    def append_row(self, valores, value_input_option=None):
        self.filas.append(list(valores))

    def append_rows(self, filas, value_input_option=None):
        self.filas.extend([list(f) for f in filas])

    def delete_rows(self, i):
        # gspread cuenta desde 1 y la fila 1 es la cabecera.
        del self.filas[i - 2]


@pytest.fixture
def bd(monkeypatch):
    """Una GoogleSheetsDB de verdad, con una hoja falsa y sin caché.

    Se prueba la clase real y no un doble: la validación de `add_categoria` y
    `delete_categoria` es justo lo que hay que comprobar, y un doble que la
    repitiera podría quedarse desfasado sin que ninguna prueba se enterara.
    """
    monkeypatch.setattr(D, "CACHE_TTL", 0)       # cada lectura va a la hoja
    base = D.GoogleSheetsDB()
    hoja = HojaFalsa([[tipo, cat] for tipo, lista in MK.CATEGORIAS.items()
                      for cat in lista])
    monkeypatch.setattr(base, "_get_worksheet", lambda clave: hoja)
    monkeypatch.setattr(base, "get_transacciones", lambda limit=500: None)
    base.hoja = hoja
    return base


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               LECTURA                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_las_categorias_se_leen_agrupadas_por_tipo(bd):
    cats = bd.get_categorias()
    assert cats == {t: list(v) for t, v in MK.CATEGORIAS.items()}


def test_una_hoja_vacia_cae_en_las_de_marca(bd):
    """Un desplegable sin opciones deja la app inservible: nunca pasa."""
    bd.hoja.filas = []
    assert bd.get_categorias() == {t: list(v) for t, v in MK.CATEGORIAS.items()}


def test_si_la_hoja_no_se_puede_leer_la_app_sigue_funcionando(bd, monkeypatch):
    monkeypatch.setattr(bd, "_get_worksheet", lambda clave: None)
    cats = bd.get_categorias()
    for tipo in MK.CATEGORIAS:
        assert cats[tipo], f"'{tipo}' se quedó sin categorías"


def test_un_tipo_vacio_en_la_hoja_cae_solo_el(bd):
    """Si borran a mano todas las de un tipo, los otros no se tocan."""
    bd.hoja.filas = [f for f in bd.hoja.filas if f[0] != "Ingreso"]
    cats = bd.get_categorias()
    assert cats["Ingreso"] == list(MK.CATEGORIAS["Ingreso"])
    assert cats["Egreso"] == list(MK.CATEGORIAS["Egreso"])


def test_se_ignoran_las_filas_con_basura(bd):
    bd.hoja.filas += [["", "Suelta"], ["Inventado", "Otra"], ["Egreso", ""]]
    cats = bd.get_categorias()
    assert "Suelta" not in cats["Egreso"]
    assert "Otra" not in cats["Egreso"]
    assert "" not in cats["Egreso"]


def test_no_se_repite_una_categoria_duplicada_en_la_hoja(bd):
    bd.hoja.filas.append(["Egreso", "Hogar"])
    assert bd.get_categorias()["Egreso"].count("Hogar") == 1


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                                AÑADIR                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_anadir_una_categoria_la_deja_en_la_hoja(bd):
    ok, motivo = bd.add_categoria("Egreso", "Colegio")
    assert ok, motivo
    assert "Colegio" in bd.get_categorias()["Egreso"]
    assert ["Egreso", "Colegio"] in bd.hoja.filas


def test_el_nombre_se_limpia_de_espacios_de_sobra(bd):
    ok, _ = bd.add_categoria("Egreso", "  Cuota   del  Colegio  ")
    assert ok
    assert "Cuota del Colegio" in bd.get_categorias()["Egreso"]


@pytest.mark.parametrize("tipo,nombre,trozo", [
    ("Egreso", "Hogar", "ya está"),
    ("Egreso", "hogar", "ya está"),          # mismo nombre con otras mayúsculas
    ("Egreso", "HOGAR", "ya está"),
    ("Egreso", "", "Escribe un nombre"),
    ("Egreso", "   ", "Escribe un nombre"),
    ("Inventado", "Casa", "no es un tipo"),
    ("", "Casa", "no es un tipo"),
    ("Egreso", "x" * 41, "40 caracteres"),
])
def test_un_anadido_invalido_se_explica(bd, tipo, nombre, trozo):
    """El «no» siempre lleva motivo: la pareja tiene que poder corregirlo."""
    antes = len(bd.hoja.filas)
    ok, motivo = bd.add_categoria(tipo, nombre)
    assert not ok
    assert trozo in motivo
    assert len(bd.hoja.filas) == antes, "no debería haber escrito nada"


def test_se_puede_anadir_a_cualquiera_de_los_tres_tipos(bd):
    for tipo in ("Ingreso", "Egreso", "Transferencia"):
        ok, motivo = bd.add_categoria(tipo, f"Nueva de {tipo}")
        assert ok, motivo
        assert f"Nueva de {tipo}" in bd.get_categorias()[tipo]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                                QUITAR                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_quitar_una_categoria_sin_usar_la_borra(bd):
    ok, motivo = bd.delete_categoria("Egreso", "Diezmo")
    assert ok, motivo
    assert "Diezmo" not in bd.get_categorias()["Egreso"]
    assert ["Egreso", "Diezmo"] not in bd.hoja.filas


def test_quitar_no_distingue_mayusculas(bd):
    ok, _ = bd.delete_categoria("Egreso", "diezmo")
    assert ok
    assert "Diezmo" not in bd.get_categorias()["Egreso"]


def test_no_se_quita_una_categoria_que_usan_movimientos(bd, monkeypatch):
    """Quitarla dejaría el histórico enseñando algo que ya no se puede elegir,
    y el presupuesto del ciclo apuntando a una categoría inexistente."""
    monkeypatch.setattr(bd, "categoria_en_uso", lambda nombre: 12)
    antes = len(bd.hoja.filas)
    ok, motivo = bd.delete_categoria("Egreso", "Hogar")
    assert not ok
    assert "12 movimiento" in motivo
    assert len(bd.hoja.filas) == antes


def test_no_se_deja_un_tipo_sin_ninguna_categoria(bd):
    bd.hoja.filas = [["Egreso", "Hogar"], ["Ingreso", "Salario"],
                     ["Transferencia", "Pago TC"]]
    ok, motivo = bd.delete_categoria("Egreso", "Hogar")
    assert not ok
    assert "sin categorías" in motivo


@pytest.mark.parametrize("tipo,nombre", [
    ("Egreso", "No Existe"),
    ("Inventado", "Hogar"),
])
def test_quitar_algo_que_no_esta_se_explica(bd, tipo, nombre):
    ok, motivo = bd.delete_categoria(tipo, nombre)
    assert not ok
    assert "no está" in motivo


def test_cuenta_bien_los_movimientos_que_usan_una_categoria():
    bd = DobleDB(transacciones=[
        {"Categoria": "Hogar"}, {"Categoria": "hogar"},
        {"Categoria": " Hogar "}, {"Categoria": "Transporte"},
    ])
    assert bd.categoria_en_uso("Hogar") == 3
    assert bd.categoria_en_uso("Salud") == 0


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                 LA SIEMBRA: QUE EL REINICIO NO LAS RESUCITE               ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_la_siembra_llena_una_hoja_recien_creada(bd):
    bd.hoja.filas = []
    bd._sembrar_categorias()
    esperadas = sum(len(v) for v in MK.CATEGORIAS.values())
    assert len(bd.hoja.filas) == esperadas


def test_la_siembra_respeta_lo_que_ya_hay(bd):
    """La prueba que protege el editor entero.

    Si la siembra volviera a escribir en cada arranque, una categoría quitada
    reaparecería al reiniciar el contenedor y quitarla no serviría de nada.
    """
    bd.hoja.filas = []
    bd._sembrar_categorias()
    bd.delete_categoria("Egreso", "Diezmo")
    assert "Diezmo" not in bd.get_categorias()["Egreso"]

    bd._sembrar_categorias()          # como un reinicio
    assert "Diezmo" not in bd.get_categorias()["Egreso"]


def test_la_siembra_honra_las_categorias_del_alta(bd, monkeypatch):
    """`aprovisionar.py` escribe CATEGORIAS_JSON y de ahí sale la siembra."""
    propias = {"Ingreso": ["Sueldo"], "Egreso": ["Casa", "Colegio"],
               "Transferencia": ["Pago TC"]}
    monkeypatch.setattr(MK, "CATEGORIAS", propias)
    monkeypatch.setattr(D.marca, "CATEGORIAS", propias)
    bd.hoja.filas = []
    bd._sembrar_categorias()
    assert bd.get_categorias() == propias


def test_que_falle_la_siembra_no_impide_arrancar(bd, monkeypatch):
    def explota(*a, **k):
        raise RuntimeError("Google dijo que no")
    bd.hoja.filas = []
    monkeypatch.setattr(bd.hoja, "append_rows", explota)
    bd._sembrar_categorias()          # no debe propagar
    for tipo in MK.CATEGORIAS:
        assert bd.get_categorias()[tipo]


def test_la_hoja_de_categorias_esta_registrada():
    """Sin esto, initialize_sheets no la crearía en una instancia nueva."""
    assert D.SHEET_NAMES["categorias"] == "Categorias"
    assert D.COLS_CATEGORIAS == ["Tipo", "Categoria"]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                        EL EDITOR, DESDE LA APP                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

class ContextoFalso:
    """Imita `callback_context` para poder llamar al callback directamente.

    Por HTTP no sale a cuenta: las entradas con id de patrón (los botones de
    quitar) viajan anidadas en el cuerpo y el ayudante `llamar` las aplana.
    """

    def __init__(self, triggered_id, valor=1):
        self.triggered_id = triggered_id
        prop = triggered_id if isinstance(triggered_id, str) else "patron.n_clicks"
        self.triggered = [{"prop_id": prop, "value": valor}]


@pytest.fixture
def editar(app_mod, db_doble, monkeypatch):
    """Llama al editor con un contexto fingido y devuelve (respuesta, doble)."""
    def _editar(triggered_id, tipo="Egreso", nombre="", version=0, valor=1):
        monkeypatch.setattr(app_mod, "callback_context",
                            ContextoFalso(triggered_id, valor))
        return app_mod.editar_categorias(1, [], tipo, nombre, version)
    return _editar


def test_anadir_desde_la_app_llega_a_la_base(editar, db_doble):
    motivo, color, abierta, version, campo = editar(
        "btn-cat-anadir", tipo="Egreso", nombre="Colegio")

    assert db_doble.categorias_anadidas == [("Egreso", "Colegio")]
    assert color == "success"
    assert abierta is True
    assert version == 1, "la versión tiene que subir para refrescar los desplegables"
    assert campo == "", "el campo se vacía tras añadir"
    assert "Colegio" in motivo


def test_un_anadido_rechazado_no_borra_lo_escrito(editar, db_doble, app_mod):
    """Si el nombre no vale, no se le hace reescribirlo desde cero."""
    db_doble.fallar_escrituras = True
    motivo, color, abierta, version, campo = editar(
        "btn-cat-anadir", nombre="Colegio")

    assert color == "warning"
    assert version == 0, "sin cambio real no hay que refrescar nada"
    assert campo is app_mod.no_update
    assert motivo


def test_quitar_desde_la_app_llega_a_la_base(editar, db_doble):
    motivo, color, _, version, _ = editar(
        {"type": "cat-quitar", "tipo": "Egreso", "nombre": "Diezmo"})

    assert db_doble.categorias_quitadas == [("Egreso", "Diezmo")]
    assert color == "success"
    assert version == 1
    assert "Diezmo" in motivo


def test_un_quitado_rechazado_se_cuenta_pero_no_refresca(editar, db_doble):
    db_doble.fallar_escrituras = True
    _, color, _, version, _ = editar(
        {"type": "cat-quitar", "tipo": "Egreso", "nombre": "Hogar"})
    assert color == "warning"
    assert version == 0


def app_mod_no_update():
    from dash import no_update
    return no_update


def test_repintar_la_lista_no_borra_nada(editar, db_doble):
    """La guardia que sostiene todo el editor.

    Cada botón de quitar nace con n_clicks=0, así que redibujar la lista
    dispara el callback sin que nadie haya tocado nada. Sin esta guardia,
    abrir la hoja de categorías borraría una categoría por su cuenta.
    """
    salida = editar({"type": "cat-quitar", "tipo": "Egreso", "nombre": "Hogar"},
                    valor=0)

    assert db_doble.categorias_quitadas == []
    assert db_doble.categorias_anadidas == []
    # Y no toca ninguna salida: ni abre el aviso ni sube la versión.
    assert all(x is app_mod_no_update() for x in salida)


def test_sin_disparador_no_se_escribe(editar, db_doble):
    editar(None)
    assert db_doble.categorias_quitadas == []
    assert db_doble.categorias_anadidas == []


# ── La lista y los desplegables ──────────────────────────────────────────────

def test_la_lista_ensena_todas_las_categorias(app_mod, db_doble):
    from conftest import textos
    lista, _ = app_mod.refrescar_categorias(0)
    pintado = textos(lista)
    for tipo, cats in db_doble.get_categorias().items():
        assert tipo in pintado
        for c in cats:
            assert c in pintado, f"falta '{c}' en la lista"


def test_cada_categoria_trae_su_boton_de_quitar(app_mod, db_doble):
    lista, _ = app_mod.refrescar_categorias(0)

    ids = []
    def recorrer(nodo):
        hijos = getattr(nodo, "children", None)
        if isinstance(hijos, (list, tuple)):
            for h in hijos:
                recorrer(h)
        elif hijos is not None:
            recorrer(hijos)
        id_ = getattr(nodo, "id", None)
        if isinstance(id_, dict) and id_.get("type") == "cat-quitar":
            ids.append((id_["tipo"], id_["nombre"]))

    recorrer(app_mod.html.Div(lista))

    esperados = [(t, c) for t, cats in db_doble.get_categorias().items()
                 for c in cats]
    assert sorted(ids) == sorted(esperados)


def test_el_desplegable_del_presupuesto_se_refresca(app_mod, db_doble):
    db_doble.categorias["Egreso"].append("Colegio")
    _, opciones = app_mod.refrescar_categorias(1)
    assert {"label": "Colegio", "value": "Colegio"} in opciones


def test_el_desplegable_del_formulario_sale_de_la_base(app_mod, db_doble, monkeypatch):
    db_doble.categorias["Egreso"] = ["Casa", "Colegio"]
    monkeypatch.setattr(app_mod, "callback_context",
                        ContextoFalso("store-categorias-version.data"))
    opciones, valor = app_mod.actualizar_categorias("Egreso", None, 1, None)

    assert [o["value"] for o in opciones] == ["Casa", "Colegio"]
    assert valor == "Casa"


def test_editar_categorias_no_pierde_lo_elegido_a_medias(app_mod, db_doble, monkeypatch):
    """Añadir una categoría a mitad de rellenar el formulario no lo resetea."""
    db_doble.categorias["Egreso"] = ["Casa", "Colegio", "Transporte"]
    monkeypatch.setattr(app_mod, "callback_context",
                        ContextoFalso("store-categorias-version.data"))
    _, valor = app_mod.actualizar_categorias("Egreso", None, 2, "Transporte")
    assert valor == "Transporte"


def test_si_la_elegida_ya_no_existe_se_cae_en_la_primera(app_mod, db_doble, monkeypatch):
    db_doble.categorias["Egreso"] = ["Casa", "Colegio"]
    monkeypatch.setattr(app_mod, "callback_context",
                        ContextoFalso("store-categorias-version.data"))
    _, valor = app_mod.actualizar_categorias("Egreso", None, 2, "Borrada")
    assert valor == "Casa"
