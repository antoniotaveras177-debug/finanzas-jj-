"""La cara de cada tarjeta: los colores de su banco, su logo y su red."""

import json

import pytest

import bancos
from conftest import textos


@pytest.fixture(autouse=True)
def sin_logos_guardados(monkeypatch):
    monkeypatch.setattr(bancos, "_logos", {})
    monkeypatch.delenv("LOGO_DEV_TOKEN", raising=False)


class Respuesta:
    def __init__(self, status=200, tipo="image/png", contenido=b"PNG"):
        self.status_code, self.content = status, contenido
        self.headers = {"Content-Type": tipo}


def test_sin_clave_de_logo_dev_salen_las_iniciales(monkeypatch):
    monkeypatch.setattr(bancos.requests, "get",
                        lambda *a, **k: pytest.fail("sin clave no se sale a la red"))
    contenido, tipo = bancos.logo("banreservas")
    assert tipo == "image/svg+xml" and b">B<" in contenido


def test_las_iniciales_saltan_la_palabra_banco():
    assert b">SC<" in bancos.iniciales_svg("Banco Santa Cruz")


def test_el_logo_se_descarga_una_sola_vez(monkeypatch):
    monkeypatch.setenv("LOGO_DEV_TOKEN", "pk_prueba")
    llamadas = []

    def get(url, params, timeout):
        llamadas.append((url, params["token"]))
        return Respuesta()

    monkeypatch.setattr(bancos.requests, "get", get)
    assert bancos.logo("qik") == (b"PNG", "image/png")
    assert bancos.logo("QIK") == (b"PNG", "image/png")
    assert llamadas == [("https://img.logo.dev/qik.do", "pk_prueba")]


def test_si_logo_dev_falla_salen_las_iniciales_y_no_insiste(monkeypatch):
    monkeypatch.setenv("LOGO_DEV_TOKEN", "pk_prueba")
    llamadas = []

    def get(url, params, timeout):
        llamadas.append(url)
        return Respuesta(status=404, tipo="application/json", contenido=b"{}")

    monkeypatch.setattr(bancos.requests, "get", get)
    assert bancos.logo("bhd")[1] == "image/svg+xml"
    assert bancos.logo("bhd")[1] == "image/svg+xml"
    assert len(llamadas) == 1, "reintenta pasada una hora, no en cada carga"


def test_un_banco_que_no_existe_no_tiene_logo():
    assert bancos.logo("banco-inventado") is None
    assert bancos.logo("") is None
    assert bancos.fondo("") is None


def test_la_ruta_del_logo_va_detras_del_acceso(cliente):
    assert cliente.get("/logo-banco/popular").status_code in (302, 401, 403)


def test_la_ruta_sirve_el_logo_desde_la_propia_app(app_mod):
    from conftest import nuevo_cliente, abrir_sesion_en
    c = nuevo_cliente(app_mod)
    abrir_sesion_en(c)
    r = c.get("/logo-banco/popular")
    assert r.status_code == 200 and r.mimetype == "image/svg+xml"
    assert c.get("/logo-banco/no-existe").status_code == 404


ESTADO = {"nombre": "TC Qik", "estado": "al_dia", "uso": 0.2, "deuda": 1000,
          "disponible": 4000, "limite": 5000, "dia_corte": 5, "dia_limite": 25,
          "proximo_corte": None, "fecha_limite": None}


def test_la_cara_lleva_los_colores_y_el_logo_del_banco(app_mod):
    cara = app_mod.cara_tarjeta(ESTADO, {"Banco": "qik", "Red_Tarjeta": "Mastercard"})
    plano = json.dumps(cara.to_plotly_json(), default=lambda c: c.to_plotly_json())
    assert bancos.fondo("qik") in plano
    assert "/logo-banco/qik" in plano
    assert "tc-red-mc" in plano


def test_sin_banco_la_cara_sigue_el_tema(app_mod):
    cara = app_mod.cara_tarjeta(ESTADO, {})
    plano = json.dumps(cara.to_plotly_json(), default=lambda c: c.to_plotly_json())
    assert "linear-gradient" not in plano and "/logo-banco/" not in plano
    assert "VISA" in textos(app_mod.marca_red("Visa"))


def test_precargar_trae_el_banco_y_la_red(app_mod):
    cuentas = [{"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": "Tarjeta de Crédito",
                "Banco": "qik", "Red_Tarjeta": "Visa"}]
    assert app_mod.precargar_tarjeta("TC Qik", cuentas)[-2:] == ("qik", "Visa")


def test_guardar_el_banco_y_la_red(llamar, db_doble):
    cuentas = [{"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": "Tarjeta de Crédito",
                "Dia_Corte": 5, "Dia_Limite_Pago": 25}]
    llamar(
        [("alerta-tc", "children"), ("alerta-tc", "color"),
         ("alerta-tc", "is_open"), ("intervalo-refresh", "n_intervals")],
        [("btn-tc-guardar", "n_clicks", 1), ("btn-tc-pagada", "n_clicks", 0)],
        [("inp-tc-sel", "value", "TC Qik"), ("inp-tc-limite", "value", None),
         ("inp-tc-disponible", "value", None), ("inp-tc-corte", "value", 5),
         ("inp-tc-limite-pago", "value", 25), ("store-cuentas", "data", cuentas),
         ("intervalo-refresh", "n_intervals", 0),
         ("inp-tc-banco", "value", "qik"), ("inp-tc-red", "value", "Mastercard")],
        ["btn-tc-guardar.n_clicks"],
    )
    cambios = db_doble.cuentas_actualizadas[0][1]
    assert cambios["Banco"] == "qik" and cambios["Red_Tarjeta"] == "Mastercard"


def test_cada_banco_tiene_lo_que_hace_falta():
    for clave, b in bancos.BANCOS.items():
        assert b["nombre"] and "." in b["dominio"] and len(b["colores"]) == 2, clave
