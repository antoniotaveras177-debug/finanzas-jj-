"""Otra pareja, mismo código: nombre de la app, personas y categorías por entorno."""

import os
import subprocess
import sys
from pathlib import Path

import bot_telegram as B

RAIZ = Path(__file__).resolve().parent.parent

GRANITO = {
    "NOMBRE_APP": "Granito de Mostaza",
    "USUARIOS_APP": "Cristian,Daris",
    "CATEGORIAS_EGRESO": "Hogar,Diezmo & ofrendas,Supermercado,Transporte,Salud,"
                         "Entretenimiento,Deudas,Ahorros,Extras,Higiene Personal",
}


def _arrancar_con(entorno: dict, codigo: str) -> str:
    """Importa la app en un proceso aparte con `entorno` y ejecuta `codigo`."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("NOMBRE_APP", "USUARIOS_APP", "CATEGORIAS_EGRESO")}
    env.update(entorno, SECRETO_SESION="secreto-de-pruebas")
    resultado = subprocess.run([sys.executable, "-c", "import app\n" + codigo],
                               cwd=RAIZ, env=env, capture_output=True, text=True)
    assert resultado.returncode == 0, resultado.stderr
    return resultado.stdout


def test_sin_ajustes_sigue_siendo_la_app_de_jose_y_jeanny():
    salida = _arrancar_con({}, "print(app.app.title, app.RESPONSABLES, "
                               "app.CATEGORIAS['Egreso'][1])")
    assert salida.strip() == "Finanzas JJ ['Jose', 'Jeanny'] Alimentación"


def test_otra_pareja_ve_su_nombre_sus_personas_y_sus_categorias():
    salida = _arrancar_con(GRANITO, (
        "import seguridad, notificaciones\n"
        "print(app.app.title)\n"
        "print(app.RESPONSABLES)\n"
        "print(app.CATEGORIAS['Egreso'])\n"
        "print(seguridad.EMISOR_TOTP, '|', notificaciones.REMITENTE_NOMBRE)\n"
        "with app.server.test_client() as c:\n"
        "    print(c.get('/entrar').get_data(as_text=True))\n"))
    assert "Granito de Mostaza\n['Cristian', 'Daris']\n" in salida
    assert ("['Hogar', 'Diezmo & ofrendas', 'Supermercado', 'Transporte', 'Salud', "
            "'Entretenimiento', 'Deudas', 'Ahorros', 'Extras', 'Higiene Personal']") in salida
    assert "Granito de Mostaza | Granito de Mostaza" in salida
    assert "<h1>Granito de Mostaza</h1>" in salida
    assert "Solo Cristian y Daris tienen acceso" in salida
    assert "Jose" not in salida and "Finanzas JJ" not in salida


def test_telegram_entiende_sus_categorias():
    categorias = GRANITO["CATEGORIAS_EGRESO"].split(",")
    for texto, categoria in [("900 colmado TC", "Supermercado"),
                             ("2000 ofrenda TC", "Diezmo & ofrendas"),
                             ("5000 diezmo TC", "Diezmo & ofrendas")]:
        datos, error = B.interpretar_movimiento(texto, categorias, ["TC"])
        assert error is None
        assert datos["Categoria"] == categoria
