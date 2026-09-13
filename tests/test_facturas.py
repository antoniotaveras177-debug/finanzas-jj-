"""Lectura de facturas: validación, respaldo entre motores y normalización."""

import json
import types
import base64

import pytest

import facturas as F

CATEGORIAS = ["Hogar", "Alimentación", "Transporte", "Salud", "Diezmo",
              "Entretenimiento", "Deudas", "Ahorros", "Extras", "Higiene Personal"]
IMAGEN = b"\xff\xd8\xff" + b"x" * 500          # los motores van simulados

FACTURA_LEIDA = {"comercio": "Supermercado Nacional", "fecha": "2026-09-12",
                 "total": "2,450.75", "moneda": "DOP", "categoria": "Alimentación",
                 "subcategoria": "Supermercado", "confianza": "alta"}


@pytest.fixture
def sin_motores(monkeypatch):
    monkeypatch.setattr(F, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(F, "GEMINI_API_KEY", "")


@pytest.fixture
def ambos_motores(monkeypatch):
    monkeypatch.setattr(F, "ANTHROPIC_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(F, "GEMINI_API_KEY", "clave-de-prueba")


# Los datos se construyen DENTRO de la prueba, no como parámetro: pytest mete
# cada parámetro en el nombre del test, y un archivo de 5 MB generaba un
# identificador de 5 millones de caracteres que con -v inundaba el log de CI.
@pytest.mark.parametrize("caso, fragmento", [
    ("tipo_no_admitido",  "Formato no admitido"),
    ("archivo_vacio",     "vacío"),
    ("demasiado_grande",  "MB"),
])
def test_se_valida_antes_de_gastar_una_llamada(ambos_motores, caso, fragmento):
    datos, tipo = {
        "tipo_no_admitido": (IMAGEN, "text/plain"),
        "archivo_vacio":    (b"", "image/jpeg"),
        "demasiado_grande": (b"x" * (F.MAX_BYTES + 1), "image/jpeg"),
    }[caso]

    resultado = F.extraer_factura(datos, tipo, CATEGORIAS)
    assert not resultado["ok"] and fragmento in resultado["error"]


def test_sin_configuracion_se_dice_que_falta(sin_motores):
    resultado = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)
    assert not resultado["ok"] and "ANTHROPIC_API_KEY" in resultado["error"]


def test_si_claude_falla_entra_gemini(ambos_motores, monkeypatch):
    intentos = []

    def falla(datos, tipo, cats):
        intentos.append("Claude")
        raise RuntimeError("429 rate limit")

    def responde(datos, tipo, cats):
        intentos.append("Gemini")
        return dict(FACTURA_LEIDA)

    monkeypatch.setattr(F, "_extraer_con_claude", falla)
    monkeypatch.setattr(F, "_extraer_con_gemini", responde)

    resultado = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)
    assert intentos == ["Claude", "Gemini"]
    assert resultado["ok"] and resultado["motor"] == "Gemini"
    assert resultado["datos"]["total"] == 2450.75


def test_si_fallan_los_dos_se_devuelve_un_error(ambos_motores, monkeypatch):
    # La app debe seguir permitiendo digitar a mano.
    def falla(datos, tipo, cats):
        raise RuntimeError("sin crédito")

    monkeypatch.setattr(F, "_extraer_con_claude", falla)
    monkeypatch.setattr(F, "_extraer_con_gemini", falla)

    resultado = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)
    assert not resultado["ok"] and "Ningún motor" in resultado["error"]


@pytest.mark.parametrize("crudo, campo, esperado", [
    ({"total": "RD$ 1,234.56"},    "total",     1234.56),   # separadores dominicanos
    ({"total": "1.234,56"},        "total",     1234.56),   # formato europeo
    ({"total": 0},                 "total",     None),      # un total 0 no sirve
    ({"total": None},              "total",     None),
    ({"fecha": "12/09/2026"},      "fecha",     None),      # formato ilegible
    ({"fecha": "2026-09-12"},      "fecha",     "2026-09-12"),
    ({"categoria": "alimentación"}, "categoria", "Alimentación"),  # coincidencia laxa
    ({"categoria": "Gasolina"},    "categoria", None),      # fuera de la lista
    ({"confianza": "altísima"},    "confianza", "media"),   # valor inválido
])
def test_se_normaliza_lo_que_devuelve_el_modelo(crudo, campo, esperado):
    # Ninguno de los dos motores es infalible.
    assert F._normalizar(crudo, CATEGORIAS)[campo] == esperado


@pytest.fixture
def claude_capturado(monkeypatch, ambos_motores):
    """Intercepta la llamada al SDK para inspeccionar la petición."""
    capturado = {}

    class Mensajes:
        def create(self, **kwargs):
            capturado.update(kwargs)
            return types.SimpleNamespace(
                stop_reason="end_turn",
                content=[types.SimpleNamespace(
                    type="text", text=json.dumps(dict(FACTURA_LEIDA)))])

    monkeypatch.setitem(
        __import__("sys").modules, "anthropic",
        types.SimpleNamespace(Anthropic=lambda **kw: types.SimpleNamespace(
            messages=Mensajes())))
    return capturado


def test_la_peticion_a_claude_tiene_la_forma_documentada(claude_capturado):
    resultado = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)
    assert resultado["ok"] and resultado["motor"] == "Claude"

    config = claude_capturado["output_config"]
    assert config["format"]["type"] == "json_schema"
    assert config["format"]["schema"]["additionalProperties"] is False

    bloques = claude_capturado["messages"][0]["content"]
    assert [b["type"] for b in bloques] == ["image", "text"]
    fuente = bloques[0]["source"]
    assert fuente["type"] == "base64" and fuente["media_type"] == "image/jpeg"
    assert "\n" not in fuente["data"], "el base64 no debe llevar saltos de línea"


def test_la_categoria_va_restringida_por_esquema(claude_capturado):
    # Así el modelo no puede devolver una categoría que la app no acepta.
    F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)
    esquema = claude_capturado["output_config"]["format"]["schema"]
    permitidas = esquema["properties"]["categoria"]["enum"]
    assert all(c in permitidas for c in CATEGORIAS)


def test_un_pdf_va_como_documento_no_como_imagen(claude_capturado):
    F.extraer_factura(b"%PDF-1.4 xxx", "application/pdf", CATEGORIAS)
    assert claude_capturado["messages"][0]["content"][0]["type"] == "document"


def test_se_quitan_las_vallas_de_markdown():
    assert json.loads(F._limpiar_json('```json\n{"a": 1}\n```')) == {"a": 1}


# ── Integración con el formulario ────────────────────────────────────────────

def contenido_subido():
    return "data:image/jpeg;base64," + base64.b64encode(IMAGEN).decode()


def test_la_factura_rellena_el_formulario(app_mod, monkeypatch, ambos_motores):
    monkeypatch.setattr(F, "_extraer_con_claude", lambda d, t, c: dict(FACTURA_LEIDA))

    _, fecha, monto, detalle, subcat, store = app_mod.leer_factura(
        contenido_subido(), "ticket.jpg", "Egreso")

    assert fecha == "2026-09-12"
    assert monto == 2450.75
    assert detalle == "Supermercado Nacional"
    assert subcat == "Supermercado"
    assert store["categoria"] == "Alimentación"


def test_solo_se_rellena_lo_que_la_factura_contiene(app_mod, monkeypatch, ambos_motores):
    from dash import no_update
    parcial = {**FACTURA_LEIDA, "fecha": None, "total": None}
    monkeypatch.setattr(F, "_extraer_con_claude", lambda d, t, c: parcial)

    aviso, fecha, monto, detalle, *_ = app_mod.leer_factura(
        contenido_subido(), "recibo.jpg", "Egreso")

    # No debe pisar con vacíos lo que el usuario ya hubiera escrito.
    assert fecha is no_update and monto is no_update
    assert detalle == "Supermercado Nacional"
    from conftest import textos
    assert "No se pudo leer" in textos(aviso)


def test_un_archivo_corrupto_no_rompe_la_app(app_mod, ambos_motores):
    from dash import no_update
    aviso, fecha, *_ = app_mod.leer_factura("basura-sin-coma", "x.jpg", "Egreso")
    assert fecha is no_update and aviso is not no_update


# ── Diagnóstico de errores ───────────────────────────────────────────────────

def test_el_error_de_gemini_explica_la_causa(monkeypatch, ambos_motores):
    """Sin el motivo real, 'HTTPError' no distingue clave inválida de modelo
    inexistente, y el usuario no puede hacer nada con el aviso."""
    class RespuestaFalsa:
        status_code = 404
        text = ""
        def json(self):
            return {"error": {"message": "models/gemini-x is not found for API "
                                         "version v1beta"}}

    monkeypatch.setattr(F, "ANTHROPIC_API_KEY", "")      # solo Gemini
    monkeypatch.setattr(F.requests, "post", lambda *a, **k: RespuestaFalsa())

    resultado = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)

    assert not resultado["ok"]
    assert "404" in resultado["error"]
    assert "is not found" in resultado["error"]


def test_el_aviso_nombra_el_motor_que_fallo(monkeypatch, ambos_motores):
    monkeypatch.setattr(F, "_extraer_con_claude",
                        lambda d, t, c: (_ for _ in ()).throw(RuntimeError("sin saldo")))
    monkeypatch.setattr(F, "_extraer_con_gemini",
                        lambda d, t, c: (_ for _ in ()).throw(RuntimeError("cuota agotada")))

    error = F.extraer_factura(IMAGEN, "image/jpeg", CATEGORIAS)["error"]

    assert "Claude: sin saldo" in error
    assert "Gemini: cuota agotada" in error
