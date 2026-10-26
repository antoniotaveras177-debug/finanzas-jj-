"""
ajustes.py - Lo que cambia de una pareja a otra y no es un secreto.

Un mismo código sirve a varias parejas: cada despliegue pone sus valores en
el entorno. Sin ellos, la app sigue siendo la de Jose y Jeanny.
"""

import os

# Cómo se llama la app: título, pantalla de acceso, correos y avisos.
NOMBRE_APP = os.environ.get("NOMBRE_APP", "").strip() or "Finanzas JJ"
