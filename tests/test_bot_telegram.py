"""Registrar gastos y consultar tarjetas desde Telegram."""

from datetime import date

import pytest

import bot_telegram as B
from conftest import DobleDB

GRUPO = "-100123"
HOY = date(2026, 10, 10)
RESPONSABLES = ["Jose", "Jeanny"]
CATEGORIAS = {
    "Egreso": ["Hogar", "Alimentación", "Transporte", "Salud", "Extras"],
    "Ingreso": ["Salario", "Otros Ingresos"],
}
CUENTAS = [
    {"Nombre_Cuenta": "TC Qik", "Tipo_Cuenta": "Tarjeta de Crédito", "Balance_Inicial": 0,
     "Limite_Credito": 50_000, "Disponible_Credito": 40_000,
     "Dia_Corte": 5, "Dia_Limite_Pago": 25},
    {"Nombre_Cuenta": "Ahorros Banreservas", "Tipo_Cuenta": "Cuenta de Ahorro",
     "Balance_Inicial": 1000},
]


@pytest.fixture(autouse=True)
def sin_red(monkeypatch):
    """Nada sale a Telegram; lo que se mandaría al grupo queda aquí."""
    enviados = []
    monkeypatch.setattr("avisos.enviar_telegram", lambda t: enviados.append(t) or True)
    monkeypatch.setattr("avisos._en_segundo_plano", lambda f, *a: f(*a))
    monkeypatch.setattr(B, "USUARIOS", {"111": "Jose", "222": "Jeanny"})
    monkeypatch.setattr(B, "CUENTA_DEFECTO", "")
    return enviados


def mensaje(texto, de="111", nombre="Jose", chat=GRUPO):
    return {"message": {"text": texto, "chat": {"id": int(chat)},
                        "from": {"id": int(de), "first_name": nombre}}}


def atender(db, texto, **kwargs):
    return B.procesar_update(mensaje(texto, **kwargs), db, RESPONSABLES, CATEGORIAS,
                             chat_grupo=GRUPO, hoy=HOY)


# ── Interpretar el texto ──────────────────────────────────────────────────────

@pytest.mark.parametrize("texto, monto, categoria, cuenta, detalle", [
    ("450 super con TC Qik", 450, "Alimentación", "TC Qik", "super"),
    ("1,250.50 gasolina tc qik shell", 1250.5, "Transporte", "TC Qik", "gasolina shell"),
    ("RD$300 Hogar Ahorros Banreservas", 300, "Hogar", "Ahorros Banreservas", ""),
    ("80 algo raro en TC Qik", 80, "Extras", "TC Qik", "algo raro"),
    ("200 Salud farmacia TC Qik", 200, "Salud", "TC Qik", "farmacia"),
])
def test_entiende_monto_categoria_cuenta_y_detalle(texto, monto, categoria, cuenta, detalle):
    datos, error = B.interpretar_movimiento(
        texto, CATEGORIAS["Egreso"], ["TC Qik", "Ahorros Banreservas"],
        categoria_defecto="Extras")
    assert error is None
    assert datos == {"Monto": monto, "Categoria": categoria,
                     "Cuenta_Origen": cuenta, "Detalle": detalle}


def test_sin_monto_lo_dice():
    datos, error = B.interpretar_movimiento("super TC Qik", CATEGORIAS["Egreso"], ["TC Qik"])
    assert datos is None and "monto" in error


def test_sin_cuenta_ni_cuenta_por_defecto_pide_cual():
    datos, error = B.interpretar_movimiento("450 super", CATEGORIAS["Egreso"], ["TC Qik"])
    assert datos is None and "TC Qik" in error


def test_la_cuenta_por_defecto_se_usa_si_no_se_nombra_ninguna():
    datos, _ = B.interpretar_movimiento("450 super", CATEGORIAS["Egreso"], ["TC Qik"],
                                        cuenta_defecto="TC Qik")
    assert datos["Cuenta_Origen"] == "TC Qik"


# ── Registrar ─────────────────────────────────────────────────────────────────

def test_gasto_desde_el_grupo_se_guarda_a_nombre_de_quien_escribe():
    db = DobleDB(cuentas=CUENTAS)
    r = atender(db, "/gasto 450 super con TC Qik", de="222", nombre="Jeanny")

    assert db.insertadas == [{"Monto": 450.0, "Categoria": "Alimentación",
                              "Cuenta_Origen": "TC Qik", "Detalle": "super",
                              "Fecha": "2026-10-10", "Responsable": "Jeanny",
                              "Tipo": "Egreso", "Subcategoria": ""}]
    assert r["method"] == "sendMessage" and r["chat_id"] == int(GRUPO)
    assert "✅" in r["text"] and "450.00" in r["text"]


def test_el_comando_con_el_nombre_del_bot_tambien_vale():
    db = DobleDB(cuentas=CUENTAS)
    atender(db, "/gasto@FinanzasJJBot 100 colmado TC Qik")
    assert db.insertadas[0]["Monto"] == 100


def test_un_mensaje_que_empieza_por_cifra_es_un_gasto():
    db = DobleDB(cuentas=CUENTAS)
    atender(db, "120 uber TC Qik")
    assert db.insertadas[0]["Categoria"] == "Transporte"


def test_ingreso():
    db = DobleDB(cuentas=CUENTAS)
    atender(db, "/ingreso 25000 salario Ahorros Banreservas")
    assert db.insertadas[0]["Tipo"] == "Ingreso"
    assert db.insertadas[0]["Categoria"] == "Salario"


def test_la_charla_del_grupo_se_ignora():
    db = DobleDB(cuentas=CUENTAS)
    assert atender(db, "¿quién compra el pan?") is None
    assert db.insertadas == []


def test_si_la_hoja_falla_se_avisa_en_vez_de_fingir():
    db = DobleDB(cuentas=CUENTAS)
    db.fallar_escrituras = True
    assert "No pude guardarlo" in atender(db, "/gasto 50 super TC Qik")["text"]


def test_registrado_por_privado_se_avisa_al_grupo(sin_red):
    db = DobleDB(cuentas=CUENTAS)
    atender(db, "/gasto 50 super TC Qik", chat="111")
    assert len(sin_red) == 1 and "desde Telegram" in sin_red[0]


def test_registrado_en_el_grupo_no_se_repite(sin_red):
    atender(DobleDB(cuentas=CUENTAS), "/gasto 50 super TC Qik")
    assert sin_red == []


# ── Quién puede escribir ──────────────────────────────────────────────────────

def test_un_desconocido_por_privado_ni_recibe_respuesta():
    db = DobleDB(cuentas=CUENTAS)
    assert atender(db, "/gasto 50 super TC Qik", de="999", nombre="Pedro", chat="999") is None
    assert db.insertadas == []


def test_en_el_grupo_vale_el_nombre_de_pila_si_es_un_responsable():
    db = DobleDB(cuentas=CUENTAS)
    atender(db, "/gasto 50 super TC Qik", de="333", nombre="jeanny")
    assert db.insertadas[0]["Responsable"] == "Jeanny"


def test_en_el_grupo_un_desconocido_recibe_como_darse_de_alta():
    db = DobleDB(cuentas=CUENTAS)
    r = atender(db, "/gasto 50 super TC Qik", de="444", nombre="Pedro")
    assert "TELEGRAM_USUARIOS" in r["text"] and "444" in r["text"]
    assert db.insertadas == []


# ── Tarjetas ──────────────────────────────────────────────────────────────────

def test_tarjetas_resume_deuda_y_pago_pendiente():
    texto = atender(DobleDB(cuentas=CUENTAS), "/tarjetas")["text"]
    assert "TC Qik" in texto and "10,000.00" in texto
    assert "Pago pendiente" in texto and "25 de octubre" in texto


def test_pagada_marca_la_tarjeta():
    db = DobleDB(cuentas=CUENTAS)
    texto = atender(db, "/pagada tc qik")["text"]
    assert db.cuentas_actualizadas == [("TC Qik", {"Pago_Confirmado": "2026-10-10"})]
    assert "pagado" in texto


def test_pagada_sin_tarjeta_conocida_pregunta_cual():
    cuentas = CUENTAS + [dict(CUENTAS[0], Nombre_Cuenta="TC Popular")]
    db = DobleDB(cuentas=cuentas)
    assert "¿Qué tarjeta?" in atender(db, "/pagada")["text"]
    assert db.cuentas_actualizadas == []


def test_ayuda():
    assert "/gasto" in atender(DobleDB(), "/ayuda")["text"]


@pytest.mark.parametrize("texto, categoria", [
    ("900 colmado TC Qik", "Supermercado"),
    ("2000 ofrenda TC Qik", "Diezmo & ofrendas"),
    ("5000 diezmo TC Qik", "Diezmo & ofrendas"),
])
def test_entiende_supermercado_y_diezmo_y_ofrendas(texto, categoria):
    datos, error = B.interpretar_movimiento(
        texto, ["Hogar", "Diezmo & ofrendas", "Supermercado", "Extras"], ["TC Qik"])
    assert error is None
    assert datos["Categoria"] == categoria
