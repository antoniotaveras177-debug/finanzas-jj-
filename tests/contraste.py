"""
contraste.py - Reglas de legibilidad de los temas (WCAG 2.x).

No es una prueba: lo usan tests/test_temas.py y, a mano, quien diseñe un tema
nuevo para comprobarlo antes de añadirlo:

    python tests/contraste.py            # revisa todos los temas de styles.css
    python tests/contraste.py otro.css   # o los de otro fichero (un borrador)

Dos umbrales, los de WCAG nivel AA:
  • 4.5 : texto normal (el cuerpo, el texto tenue, enlaces, la opción elegida
          de un selector).
  • 3.0 : texto grande o en negrita sobre un relleno (botones, la cifra del
          patrimonio, las caras de las tarjetas, importes en color).
"""

import re
import sys
from pathlib import Path

HOJA = Path(__file__).resolve().parent.parent / "assets" / "styles.css"

NORMAL, GRANDE = 4.5, 3.0

# (texto, fondo, mínimo, dónde se ve)
PARES = [
    ("--jj-texto", "--jj-fondo", NORMAL, "texto sobre el fondo de la página"),
    ("--jj-texto", "--jj-superficie", NORMAL, "texto en las tarjetas"),
    ("--jj-texto", "--jj-superficie-2", NORMAL, "texto en los campos"),
    ("--jj-texto", "--jj-seleccion", NORMAL, "fila seleccionada"),
    ("--jj-tenue", "--jj-fondo", NORMAL, "notas sobre el fondo"),
    ("--jj-tenue", "--jj-superficie", NORMAL, "texto secundario en tarjetas"),
    ("--jj-tenue", "--jj-superficie-2", NORMAL, "etiquetas en campos y selectores"),
    ("--jj-primario-texto", "--jj-superficie", NORMAL, "enlaces e iconos en tarjetas"),
    ("--jj-primario-texto", "--jj-fondo", NORMAL, "fechas del período, marca"),
    ("--jj-primario-texto", "--jj-superficie-2", NORMAL, "código de la guía, enlaces en campos"),
    ("--jj-seg-activo-texto", "--jj-seg-activo", NORMAL, "opción elegida del selector"),
    ("--jj-sobre-primario", "--jj-primario", GRANDE, "texto de los botones"),
    ("--jj-sobre-primario", "--jj-primario-hover", GRANDE, "botón al pasar por encima"),
    ("--jj-sobre-ok", "--jj-ok", GRANDE, "botón «Sí, está completo», Ingreso elegido"),
    ("--jj-sobre-bad", "--jj-bad", GRANDE, "botón Eliminar, Egreso elegido"),
    ("--jj-sobre-warn", "--jj-warn", GRANDE, "botón «Faltan gastos»"),
    ("--jj-ok", "--jj-superficie", GRANDE, "importes que entran, pastillas OK"),
    ("--jj-bad", "--jj-superficie", GRANDE, "importes que salen, pastillas Excedido"),
    ("--jj-warn", "--jj-superficie", GRANDE, "pastillas de alerta"),
    ("--jj-ingreso", "--jj-superficie", GRANDE, "importes que entran en la lista"),
    ("--jj-gasto", "--jj-superficie", GRANDE, "importes que salen en la lista"),
]

# (texto, degradado, mínimo, dónde): el texto contra CADA color del degradado,
# porque las cifras y etiquetas recorren la tarjeta de lado a lado.
DEGRADADOS = [
    ("--jj-hero-texto", "--jj-hero", GRANDE, "cifra del patrimonio neto"),
    ("--jj-tc-texto", "--jj-tc-1", GRANDE, "cara de tarjeta de crédito 1"),
    ("--jj-tc-texto", "--jj-tc-2", GRANDE, "cara de tarjeta de crédito 2"),
    ("--jj-tc-texto", "--jj-tc-3", GRANDE, "cara de tarjeta de crédito 3"),
]

# Variables que tienen que ser un color liso en hex (las demás pueden ser
# degradados, rgba o sombras).
LISAS = sorted({v for par in PARES for v in par[:2]}
               | {t for t, *_ in DEGRADADOS})

_HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


def rgb(hexa: str) -> tuple:
    h = hexa.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def luminancia(hexa: str) -> float:
    def canal(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (canal(c) for c in rgb(hexa))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    la, lb = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def colores(valor: str) -> list:
    """Los colores hex que aparecen en un valor (un degradado, por ejemplo)."""
    return _HEX.findall(valor or "")


def leer_temas(css: str = None) -> dict:
    """{clave: {variable: valor}} de cada bloque html[data-tema="clave"]."""
    css = HOJA.read_text(encoding="utf-8") if css is None else css
    sin_comentarios = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    temas = {}
    for clave, cuerpo in re.findall(r'html\[data-tema="([a-z0-9_-]+)"\]\s*\{([^}]*)\}',
                                    sin_comentarios):
        variables = dict(re.findall(r"(--[\w-]+|color-scheme)\s*:\s*([^;]+);", cuerpo))
        if variables:
            temas.setdefault(clave, {}).update(
                {k: " ".join(v.split()) for k, v in variables.items()})
    return temas


def problemas(variables: dict) -> list:
    """Lo que no se lee en un tema. Lista vacía = todo en orden."""
    fallos = []
    for nombre in LISAS:
        valor = variables.get(nombre, "")
        if not re.fullmatch(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})", valor.strip()):
            fallos.append(f"{nombre} tiene que ser un color hex liso (es «{valor}»)")
    if fallos:
        return fallos

    for texto, fondo, minimo, donde in PARES:
        c = contraste(variables[texto], variables[fondo])
        if c < minimo:
            fallos.append(f"{texto} sobre {fondo}: {c:.2f} < {minimo} ({donde})")

    for texto, degradado, minimo, donde in DEGRADADOS:
        tonos = colores(variables.get(degradado, ""))
        if not tonos:
            fallos.append(f"{degradado} no tiene colores hex")
        for tono in tonos:
            c = contraste(variables[texto], tono)
            if c < minimo:
                fallos.append(f"{texto} sobre {tono} de {degradado}: "
                              f"{c:.2f} < {minimo} ({donde})")

    enlace = variables.get("--bs-link-color-rgb", "")
    esperado = ", ".join(str(c) for c in rgb(variables["--jj-primario-texto"]))
    if " ".join(enlace.replace(",", ", ").split()) != esperado:
        fallos.append(f"--bs-link-color-rgb tiene que ser {esperado} "
                      f"(el --jj-primario-texto), es «{enlace}»")
    return fallos


if __name__ == "__main__":
    hay_fallos = False
    css = Path(sys.argv[1]).read_text(encoding="utf-8") if len(sys.argv) > 1 else None
    for clave, variables in leer_temas(css).items():
        fallos = problemas(variables)
        hay_fallos |= bool(fallos)
        print(f"{clave}: {'OK' if not fallos else f'{len(fallos)} problema(s)'}")
        for f in fallos:
            print(f"   · {f}")
    sys.exit(1 if hay_fallos else 0)
