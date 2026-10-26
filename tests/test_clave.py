"""
Cambiar la propia contraseña desde la app.

El hash de salida vivía en una variable de entorno, y un proceso no puede
cambiar su entorno de forma permanente, así que ahora lo guardado va a la hoja
de la pareja. Pero las dos personas son editoras de esa hoja: lo que estas
pruebas vigilan, antes que nada, es que **editarla a mano no sirva para entrar
como el otro**. Lo guardado va firmado con SECRETO_SESION, que ellas no ven.
"""

import pytest

import database as D
import seguridad as S
from conftest import CLAVE_DE_PRUEBA

CLAVE_NUEVA = "la-nueva-de-ana-2026"


class HojaFalsa:
    """Lo justo de una hoja de gspread para la hoja de Acceso."""

    def __init__(self, filas=None):
        self.cabecera = list(D.COLS_ACCESO)
        self.filas = [list(f) for f in (filas or [])]

    def get_all_values(self):
        return [self.cabecera] + self.filas

    def get_all_records(self, expected_headers=None):
        return [dict(zip(self.cabecera, f)) for f in self.filas]

    def append_row(self, valores, value_input_option=None):
        self.filas.append(list(valores))

    def update(self, range_name=None, values=None):
        i = int("".join(c for c in range_name.split(":")[0] if c.isdigit()))
        self.filas[i - 2] = list(values[0])


@pytest.fixture
def almacen():
    """Instala un almacén de claves en memoria y lo deja limpio al salir."""
    guardadas = {}
    S.registrar_almacen_de_claves(lambda: guardadas)
    yield guardadas
    S.registrar_almacen_de_claves(None)


def firmado(nombre, clave):
    """Lo que escribiría la app: hash de `clave` con su firma buena."""
    h = S.hash_clave(clave)
    return {"hash": h, "firma": S.firmar_clave(nombre, h)}


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║            LO QUE IMPIDE QUE UNO ENTRE COMO EL OTRO                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_una_fila_editada_a_mano_no_sirve_para_entrar(almacen):
    """La prueba que sostiene el diseño entero.

    Jeanny puede abrir la hoja y escribir en la fila de Jose el hash de una
    contraseña que ella conoce. Sin la firma, eso la dejaría entrar como él y
    reventaría la atribución de cada gasto y la validación diaria.
    """
    almacen["Jose"] = {"hash": S.hash_clave("la-que-yo-elijo-1234"),
                       "firma": "una firma inventada"}

    # Se ignora lo de la hoja y vale la del entorno.
    assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]
    assert not S.clave_correcta("la-que-yo-elijo-1234", S.clave_vigente("Jose"))
    assert S.clave_correcta(CLAVE_DE_PRUEBA, S.clave_vigente("Jose"))


def test_una_firma_de_otra_persona_no_vale(almacen):
    """Ni copiando una fila buena de la otra fila."""
    buena = firmado("Jeanny", CLAVE_NUEVA)
    almacen["Jose"] = buena          # el hash y la firma son de Jeanny
    assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]


def test_la_firma_buena_si_vale(almacen):
    almacen["Jose"] = firmado("Jose", CLAVE_NUEVA)
    vigente = S.clave_vigente("Jose")
    assert S.clave_correcta(CLAVE_NUEVA, vigente)
    assert not S.clave_correcta(CLAVE_DE_PRUEBA, vigente)


def test_la_firma_depende_del_secreto_del_servidor(monkeypatch):
    """Si no, cualquiera que supiera el formato podría firmar."""
    h = S.hash_clave(CLAVE_NUEVA)
    una = S.firmar_clave("Jose", h)
    monkeypatch.setattr(S, "_SECRETO", "otro-secreto-del-servidor-distinto")
    assert S.firmar_clave("Jose", h) != una


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                   RESPALDO: NADIE SE QUEDA FUERA                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_almacen_vale_la_del_entorno():
    S.registrar_almacen_de_claves(None)
    assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]


def test_un_almacen_vacio_vale_la_del_entorno(almacen):
    assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]


def test_si_la_hoja_falla_se_entra_con_la_del_entorno():
    """Google caído no puede dejar a la pareja sin poder entrar."""
    def explota():
        raise RuntimeError("Google dijo que no")
    S.registrar_almacen_de_claves(explota)
    try:
        assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]
    finally:
        S.registrar_almacen_de_claves(None)


def test_una_fila_sin_hash_no_estorba(almacen):
    almacen["Jose"] = {"hash": "", "firma": ""}
    assert S.clave_vigente("Jose") == S.USUARIOS["Jose"]["clave"]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                      CUÁNDO NO SE PUEDE OFRECER                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_secreto_de_sesion_no_se_ofrece(almacen, monkeypatch):
    """Sin SECRETO_SESION fijo se genera uno por arranque: la firma dejaría de
    cuadrar al reiniciar y la contraseña volvería sola a la del entorno."""
    monkeypatch.delenv("SECRETO_SESION", raising=False)
    motivo = S.se_puede_cambiar_clave()
    assert motivo and "SECRETO_SESION" in motivo


def test_sin_almacen_tampoco_se_ofrece(monkeypatch):
    monkeypatch.setenv("SECRETO_SESION", "x" * 40)
    S.registrar_almacen_de_claves(None)
    assert S.se_puede_cambiar_clave()


def test_con_todo_en_su_sitio_si_se_ofrece(almacen, monkeypatch):
    monkeypatch.setenv("SECRETO_SESION", "x" * 40)
    assert S.se_puede_cambiar_clave() == ""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                      LA CONTRASEÑA NUEVA                                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("nueva,repetida,trozo", [
    ("", "", "Escribe"),
    ("corta", "corta", f"{S.MINIMO_CLAVE} caracteres"),
    ("x" * 11, "x" * 11, f"{S.MINIMO_CLAVE} caracteres"),
    ("una-larga-y-buena", "otra-larga-y-buena", "no coinciden"),
    (CLAVE_DE_PRUEBA, CLAVE_DE_PRUEBA, "igual que la de ahora"),
])
def test_una_contrasena_nueva_que_no_vale_se_explica(nueva, repetida, trozo):
    assert trozo in S.problemas_de_clave_nueva(CLAVE_DE_PRUEBA, nueva, repetida)


def test_una_contrasena_nueva_buena_pasa():
    assert S.problemas_de_clave_nueva(CLAVE_DE_PRUEBA, CLAVE_NUEVA,
                                      CLAVE_NUEVA) == ""


def test_el_minimo_es_el_mismo_que_pide_el_asistente():
    """Si el asistente exige 12 y la app 8, la app sería el eslabón flojo."""
    assert S.MINIMO_CLAVE == 12


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                   LA HOJA DE ACCESO (base de datos)                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.fixture
def bd(monkeypatch):
    monkeypatch.setattr(D, "CACHE_TTL", 0)
    base = D.GoogleSheetsDB()
    hoja = HojaFalsa()
    monkeypatch.setattr(base, "_get_worksheet", lambda clave: hoja)
    base.hoja = hoja
    return base


def test_la_hoja_de_acceso_esta_registrada():
    assert D.SHEET_NAMES["acceso"] == "Acceso"
    assert D.COLS_ACCESO == ["Usuario", "Hash", "Firma", "Cambiada"]


def test_una_hoja_vacia_no_devuelve_claves(bd):
    """Vacía significa «nadie la ha cambiado»: valen las del entorno."""
    assert bd.get_claves() == {}


def test_guardar_y_releer_la_clave(bd):
    assert bd.guardar_clave("Jose", "un-hash", "una-firma")
    assert bd.get_claves() == {"Jose": {"hash": "un-hash", "firma": "una-firma"}}


def test_cambiarla_dos_veces_no_duplica_la_fila(bd):
    """Dos filas del mismo usuario dejarían cuál vale a suerte del orden."""
    bd.guardar_clave("Jose", "hash-1", "firma-1")
    bd.guardar_clave("Jose", "hash-2", "firma-2")
    assert len(bd.hoja.filas) == 1
    assert bd.get_claves()["Jose"]["hash"] == "hash-2"


def test_cada_persona_tiene_su_fila(bd):
    bd.guardar_clave("Jose", "h-jose", "f-jose")
    bd.guardar_clave("Jeanny", "h-jeanny", "f-jeanny")
    assert len(bd.hoja.filas) == 2
    assert set(bd.get_claves()) == {"Jose", "Jeanny"}


def test_se_anota_cuando_se_cambio(bd):
    bd.guardar_clave("Jose", "h", "f")
    assert bd.hoja.filas[0][3], "la columna Cambiada no debería ir vacía"


def test_si_no_hay_hoja_no_se_puede_guardar(bd, monkeypatch):
    monkeypatch.setattr(bd, "_get_worksheet", lambda clave: None)
    assert bd.guardar_clave("Jose", "h", "f") is False
    assert bd.get_claves() == {}


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     EL CAMBIO, DESDE LA APP                               ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.fixture
def cambiar(app_mod, db_doble, monkeypatch):
    """Llama al callback como si Jose tuviera la sesión abierta."""
    monkeypatch.setenv("SECRETO_SESION", "x" * 40)
    monkeypatch.setattr(app_mod, "usuario_actual", lambda: "Jose")
    S.registrar_almacen_de_claves(lambda: db_doble.get_claves())
    S._fallos.clear()
    yield lambda actual, nueva, repetida: app_mod.cambiar_clave(
        1, actual, nueva, repetida)
    S.registrar_almacen_de_claves(None)
    S._fallos.clear()


def test_cambiarla_funciona_y_la_nueva_vale(cambiar, db_doble):
    texto, color, abierta, *campos = cambiar(CLAVE_DE_PRUEBA, CLAVE_NUEVA,
                                             CLAVE_NUEVA)
    assert color == "success", texto
    assert abierta is True
    assert len(db_doble.claves_guardadas) == 1

    # Y a partir de ahora entra con la nueva, no con la vieja.
    vigente = S.clave_vigente("Jose")
    assert S.clave_correcta(CLAVE_NUEVA, vigente)
    assert not S.clave_correcta(CLAVE_DE_PRUEBA, vigente)


def test_lo_guardado_queda_firmado(cambiar, db_doble):
    cambiar(CLAVE_DE_PRUEBA, CLAVE_NUEVA, CLAVE_NUEVA)
    nombre, h, firma = db_doble.claves_guardadas[0]
    assert firma == S.firmar_clave(nombre, h)


def test_nunca_se_guarda_la_contrasena_en_claro(cambiar, db_doble):
    cambiar(CLAVE_DE_PRUEBA, CLAVE_NUEVA, CLAVE_NUEVA)
    _, h, firma = db_doble.claves_guardadas[0]
    assert CLAVE_NUEVA not in h
    assert CLAVE_NUEVA not in firma
    assert h.startswith("scrypt$")


def test_con_la_actual_mal_no_se_cambia(cambiar, db_doble):
    texto, color, _, *_ = cambiar("esta-no-es-la-mia", CLAVE_NUEVA, CLAVE_NUEVA)
    assert color == "warning"
    assert "no es correcta" in texto
    assert db_doble.claves_guardadas == []


def test_insistir_con_la_actual_mal_bloquea(cambiar):
    """Con una sesión robada, probar contraseñas aquí sería igual de útil que
    probarlas en la puerta: se bloquea como en el login."""
    for _ in range(S.INTENTOS_LIBRES + 1):
        cambiar("esta-no-es-la-mia", CLAVE_NUEVA, CLAVE_NUEVA)
    texto, color, _, *_ = cambiar(CLAVE_DE_PRUEBA, CLAVE_NUEVA, CLAVE_NUEVA)
    assert "Demasiados intentos" in texto


@pytest.mark.parametrize("nueva,repetida", [
    ("corta", "corta"),
    ("una-larga-y-buena", "otra-larga-y-buena"),
    (CLAVE_DE_PRUEBA, CLAVE_DE_PRUEBA),
])
def test_una_nueva_que_no_vale_no_se_guarda(cambiar, db_doble, nueva, repetida):
    _, color, _, *_ = cambiar(CLAVE_DE_PRUEBA, nueva, repetida)
    assert color == "warning"
    assert db_doble.claves_guardadas == []


def test_sin_sesion_no_se_cambia(app_mod, db_doble, monkeypatch):
    monkeypatch.setattr(app_mod, "usuario_actual", lambda: "")
    texto, color, _, *_ = app_mod.cambiar_clave(1, CLAVE_DE_PRUEBA,
                                                CLAVE_NUEVA, CLAVE_NUEVA)
    assert "sesión" in texto
    assert db_doble.claves_guardadas == []


def test_sin_secreto_de_sesion_se_explica_y_no_se_guarda(app_mod, db_doble,
                                                         monkeypatch):
    monkeypatch.setattr(app_mod, "usuario_actual", lambda: "Jose")
    monkeypatch.delenv("SECRETO_SESION", raising=False)
    texto, _, _, *_ = app_mod.cambiar_clave(1, CLAVE_DE_PRUEBA, CLAVE_NUEVA,
                                            CLAVE_NUEVA)
    assert "SECRETO_SESION" in texto
    assert db_doble.claves_guardadas == []


def test_si_la_hoja_falla_se_avisa(cambiar, db_doble):
    db_doble.fallar_escrituras = True
    texto, color, _, *_ = cambiar(CLAVE_DE_PRUEBA, CLAVE_NUEVA, CLAVE_NUEVA)
    assert color == "danger"
    assert "No se pudo guardar" in texto


@pytest.mark.parametrize("actual,nueva,repetida", [
    (CLAVE_DE_PRUEBA, CLAVE_NUEVA, CLAVE_NUEVA),       # bien
    ("esta-no-es-la-mia", CLAVE_NUEVA, CLAVE_NUEVA),   # mal
    (CLAVE_DE_PRUEBA, "corta", "corta"),               # mal
])
def test_los_campos_se_vacian_siempre(cambiar, actual, nueva, repetida):
    """Una contraseña no se queda esperando en un formulario."""
    *_, c1, c2, c3 = cambiar(actual, nueva, repetida)
    assert (c1, c2, c3) == ("", "", "")


def test_el_login_consulta_la_hoja_tambien_con_un_usuario_que_no_existe():
    """Si solo la consultara para los usuarios de verdad, un login tardaría
    distinto según el nombre y se podría averiguar quién está dado de alta.
    Es lo mismo que evita el hash de descarte, y se rompe sin hacer ruido."""
    lecturas = []
    S.registrar_almacen_de_claves(lambda: lecturas.append(1) or {})
    try:
        S.clave_vigente("Jose")
        S.clave_vigente("")
    finally:
        S.registrar_almacen_de_claves(None)
    assert len(lecturas) == 2
