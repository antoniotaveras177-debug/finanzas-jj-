"""
La hora de la app es la de la pareja, no la del servidor.

Render corre en UTC: a las 9 de la noche en Santo Domingo ya es el día
siguiente allí, y el formulario proponía como fecha de un gasto la de mañana.
Cada caso corre en un proceso aparte porque la zona horaria es de todo el
proceso: cambiarla aquí afectaría a las demás pruebas.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent


def desfase_tras_importar_marca(**variables) -> subprocess.CompletedProcess:
    entorno = {k: v for k, v in os.environ.items() if k != "ZONA_HORARIA"}
    entorno.update(TZ="UTC", **variables)
    return subprocess.run(
        [sys.executable, "-c",
         "import time, marca; print(time.strftime('%z'))"],
        cwd=RAIZ, env=entorno, capture_output=True, text=True)


@pytest.mark.skipif(not hasattr(__import__("time"), "tzset"),
                    reason="time.tzset no existe en Windows")
@pytest.mark.parametrize("variables, desfase", [
    ({}, "-0400"),                                  # por defecto, Santo Domingo
    ({"ZONA_HORARIA": "Asia/Tokyo"}, "+0900"),      # otro cliente, otra zona
    ({"ZONA_HORARIA": "Marte/Olympus"}, "+0000"),   # errata: se queda como estaba
])
def test_la_hora_es_la_de_la_zona_configurada(variables, desfase):
    resultado = desfase_tras_importar_marca(**variables)

    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.strip() == desfase
