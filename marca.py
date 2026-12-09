"""
marca.py — Lo que cambia de un cliente a otro.

Todo lo que distingue la instancia de una pareja de la de otra —el nombre que
ven en pantalla, su moneda, sus categorías, quiénes registran gastos— se lee
aquí del entorno, con los valores de Jose y Jeanny como defecto. Así una
instancia nueva se personaliza con variables de entorno y sin tocar el código,
que es lo que permite dar de alta un cliente de forma automática.

No importa nada fuera de la biblioteca estándar: `aprovisionar.py` lo usa antes
de que exista ningún entorno con dependencias instaladas.
"""

import json
import logging
import os
import time

logger = logging.getLogger(__name__)


def _texto(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


# ── Zona horaria ────────────────────────────────────────────────────────────

# El servidor (Render) corre en UTC: a las 9 de la noche en Santo Domingo allí
# ya es el día siguiente, y el formulario proponía la fecha de mañana. Se fija
# para todo el proceso, así «hoy» es el de la pareja en toda la app: la fecha
# del formulario, el ID de cada movimiento, la del disponible de la tarjeta…
ZONA_HORARIA = _texto("ZONA_HORARIA", "America/Santo_Domingo")

if hasattr(time, "tzset"):   # no existe en Windows
    if os.path.exists(os.path.join("/usr/share/zoneinfo", ZONA_HORARIA)):
        os.environ["TZ"] = ZONA_HORARIA
        time.tzset()
    else:
        logger.warning(f"ZONA_HORARIA «{ZONA_HORARIA}» no existe; se sigue "
                       "con la hora del servidor.")


# ── Identidad ───────────────────────────────────────────────────────────────

# El nombre que se ve en la cinta superior, en la página de acceso, en el pie,
# en el remitente de los correos y en la app de códigos del segundo factor.
NOMBRE_APP = _texto("NOMBRE_APP", "Finanzas JJ")

# Para el pie y la descripción de la página. Vacío lo omite.
TITULARES = _texto("TITULARES_APP", "Jose & Jeanny")

LOGO_URL = _texto("LOGO_URL")

# Con qué tema se abre la app la primera vez. Vacío deja el de temas.py.
# Después, cada persona elige el suyo y se le recuerda en su aparato: esto
# solo decide el color con el que el cliente ve su app al estrenarla.
TEMA_INICIAL = _texto("TEMA_INICIAL")

# Lo que va en el pie de página: el nombre, y los titulares si se han puesto.
ETIQUETA_PIE = f"{NOMBRE_APP} — {TITULARES}" if TITULARES else NOMBRE_APP


# ── Moneda ──────────────────────────────────────────────────────────────────

# Prefijo que acompaña a cada importe: 'RD$', 'US$', '€'...
MONEDA = _texto("MONEDA", "RD$")

# El que va dentro de los campos de entrada, donde el espacio es escaso.
MONEDA_SIMBOLO = _texto("MONEDA_SIMBOLO", "$")


def moneda(valor, decimales: int = 2) -> str:
    """'RD$ 1,234.56'. Un solo sitio que decida cómo se escribe el dinero."""
    try:
        numero = float(valor or 0)
    except (TypeError, ValueError):
        numero = 0.0
    return f"{MONEDA} {numero:,.{decimales}f}"


# ── Quiénes usan la app ─────────────────────────────────────────────────────

def responsables() -> list:
    """Quiénes pueden registrar gastos, leído de USUARIOS_APP.

    Es la misma lista que `seguridad.USUARIOS_APP`, y tiene que serlo: si el
    desplegable del formulario ofreciera nombres que no son los de quienes
    entran, cada transacción quedaría atribuida a alguien que no existe.
    Se duplica la lectura en lugar de importar `seguridad` para no arrastrar
    Flask hasta el script de alta.
    """
    crudo = _texto("USUARIOS_APP", "Jose,Jeanny")
    nombres = [n.strip() for n in crudo.split(",") if n.strip()]
    return nombres or ["Jose", "Jeanny"]


def lista_natural(nombres) -> str:
    """['Ana','Luis'] -> 'Ana y Luis'. ['Ana','Luis','Eva'] -> 'Ana, Luis y Eva'."""
    nombres = [str(n).strip() for n in nombres if str(n).strip()]
    if not nombres:
        return ""
    if len(nombres) == 1:
        return nombres[0]
    return ", ".join(nombres[:-1]) + " y " + nombres[-1]


# ── Categorías ──────────────────────────────────────────────────────────────

CATEGORIAS_DEFECTO = {
    "Ingreso":        ["Salario", "Freelance", "Inversiones", "Otros Ingresos"],
    "Egreso":         ["Hogar", "Alimentación", "Transporte", "Salud", "Diezmo",
                       "Entretenimiento", "Deudas", "Ahorros", "Extras",
                       "Higiene Personal"],
    "Transferencia":  ["Pago TC", "Transferencia entre Cuentas", "Ahorro",
                       "Inversión"],
}


def _categorias() -> dict:
    """Las categorías del cliente, de CATEGORIAS_JSON, o las de siempre.

    Una configuración inválida no puede impedir que la app arranque: se avisa
    en el registro y se siguen usando las de defecto, que funcionan para
    cualquier hogar.
    """
    crudo = _texto("CATEGORIAS_JSON")
    if not crudo:
        return CATEGORIAS_DEFECTO

    try:
        leido = json.loads(crudo)
    except json.JSONDecodeError as e:
        logger.error(f"CATEGORIAS_JSON no es JSON válido ({e}); se usan las de defecto.")
        return CATEGORIAS_DEFECTO

    if not isinstance(leido, dict):
        logger.error("CATEGORIAS_JSON debe ser un objeto; se usan las de defecto.")
        return CATEGORIAS_DEFECTO

    salida = {}
    for tipo in CATEGORIAS_DEFECTO:
        lista = leido.get(tipo)
        if not isinstance(lista, list) or not lista:
            logger.warning(f"CATEGORIAS_JSON no trae '{tipo}'; se usan las de defecto.")
            salida[tipo] = CATEGORIAS_DEFECTO[tipo]
            continue
        limpias = [str(c).strip() for c in lista if str(c).strip()]
        salida[tipo] = limpias or CATEGORIAS_DEFECTO[tipo]
    return salida


CATEGORIAS = _categorias()
