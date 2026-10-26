"""
seguridad.py - Control de acceso: la app es de Jose y Jeanny, y de nadie más.

Antes de este módulo la app estaba abierta: quien conociera la URL de Render
veía los sueldos, los saldos y las deudas. Aquí se cierra con llave.

Seis reglas que definen el módulo:

1. **Cierra por defecto.** Si no hay ninguna contraseña configurada, la app no
   se sirve «por si acaso»: responde 503 y explica qué falta. Un despliegue a
   medio configurar se queda cerrado, nunca abierto.

2. **Se protege todo, y se abre lo justo.** La guardia corre antes de cada
   petición, incluidos los endpoints internos de Dash (`/_dash-update-component`
   devuelve las transacciones: dejarlo suelto sería dejar la puerta abierta).
   Solo escapan las rutas de `RUTAS_LIBRES`, y cada una tiene su propia
   defensa: `/tareas/alerta-diaria` un token, `/validar` una firma HMAC y
   `/salud` no dice nada que no sepa ya quien mira la URL.

3. **La contraseña nunca se guarda en claro.** En el entorno va un hash scrypt
   con sal: quien vea las variables de Render no puede entrar con ellas.

4. **Segundo factor opcional por persona.** Con `TOTP_JOSE` configurado, a Jose
   le piden además el código de seis dígitos de Google Authenticator. Así una
   contraseña filtrada no basta para entrar.

5. **Probar contraseñas sale caro.** Tras unos fallos el usuario y la IP se
   bloquean un rato que se duplica con cada tanda, y cada fallo se avisa por
   Telegram: un ataque por fuerza bruta se nota y no avanza.

6. **La sesión caduca sola.** Por inactividad y en absoluto, atada al navegador
   que la abrió. Un móvil olvidado en una mesa no es una sesión eterna.

Nada de esto añade dependencias: hash, TOTP y firma salen de la biblioteca
estándar y de Flask, que ya venía con Dash.

Para generar las credenciales:  python seguridad.py
"""

import base64
import binascii
import hashlib
import hmac
import logging
import os
import re
import secrets
import struct
import threading
import time
import unicodedata
from datetime import timedelta
from urllib.parse import quote

import marca

try:
    from flask import (jsonify, make_response, redirect, render_template_string,
                       request, session)
    from flask.sessions import SecureCookieSessionInterface
    HAY_FLASK = True
except ImportError:
    # Flask solo hace falta para SERVIR la app. El generador de credenciales
    # (python seguridad.py) es biblioteca estándar pura a propósito: es el
    # primer paso para abrir la app y no puede exigir instalar nada antes.
    HAY_FLASK = False

logger = logging.getLogger(__name__)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                             CONFIGURACIÓN                                 ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _texto(nombre: str, defecto: str = "") -> str:
    return os.environ.get(nombre, defecto).strip()


def _entero(nombre: str, defecto: int, minimo: int, maximo: int) -> int:
    """Entero del entorno, acotado. Un valor absurdo no debe tumbar el arranque."""
    try:
        valor = int(_texto(nombre) or defecto)
    except ValueError:
        logger.warning(f"{nombre} no es un número; se usa {defecto}.")
        return defecto
    return max(minimo, min(maximo, valor))


def _booleano(nombre: str, defecto: bool) -> bool:
    valor = _texto(nombre).lower()
    if valor in ("true", "1", "si", "sí", "yes", "on"):
        return True
    if valor in ("false", "0", "no", "off"):
        return False
    return defecto


# Quién puede entrar. Cada nombre necesita su CLAVE_<NOMBRE> en el entorno.
USUARIOS_APP = _texto("USUARIOS_APP", "Jose,Jeanny")

# La sesión se cierra tras este rato sin tocar nada...
MINUTOS_INACTIVIDAD = _entero("MINUTOS_INACTIVIDAD", 120, 5, 1440)
# ...y en todo caso al cumplirse estas horas desde que se abrió.
HORAS_SESION = _entero("HORAS_SESION", 12, 1, 720)

# Fallos consecutivos que se perdonan antes de empezar a bloquear.
INTENTOS_LIBRES = _entero("INTENTOS_LIBRES", 5, 1, 50)
# Primer bloqueo, en segundos. Se duplica con cada tanda de fallos.
BLOQUEO_BASE = _entero("BLOQUEO_BASE_SEGUNDOS", 30, 5, 3600)
BLOQUEO_MAXIMO = 900          # 15 minutos: castigar más no aporta nada
OLVIDO_FALLOS = 3600          # una hora sin intentos y borrón y cuenta nueva

# Tamaño máximo de una petición. La factura más grande (5 MB) viaja en base64
# dentro del JSON del callback, así que ~7 MB; 16 deja margen de sobra y a la
# vez impide que alguien intente agotar la memoria con un POST gigante.
MAX_PETICION_MB = _entero("MAX_PETICION_MB", 16, 8, 100)

# El segundo factor sigue el RFC 6238: mismos parámetros que Google Authenticator.
PASO_TOTP = 30
DIGITOS_TOTP = 6
VENTANA_TOTP = 1              # ±30 s de margen por relojes desajustados
MINUTOS_SEGUNDO_PASO = 5      # cuánto dura el paso intermedio del login

# El nombre que la app de códigos del cliente muestra junto al segundo factor.
EMISOR_TOTP = marca.NOMBRE_APP

# Rutas que no exigen sesión. Cada una se defiende por su cuenta (ver regla 2).
RUTAS_LIBRES = frozenset({
    "/entrar",                # el propio formulario de acceso
    "/salir",                 # cerrar sesión no puede exigir sesión
    "/salud",                 # latido del alojamiento; no expone datos
    "/validar",               # enlace del correo, firmado con HMAC
    "/tareas/alerta-diaria",  # cron externo, protegido con TOKEN_TAREAS
    "/tareas/alertas-tarjetas",  # cron externo, protegido con TOKEN_TAREAS
    "/telegram/webhook",      # lo llama Telegram; TELEGRAM_WEBHOOK_SECRET
    "/_favicon.ico",          # el icono de la pestaña en la página de acceso
})

# Rutas estáticas y versionadas: se pueden cachear en el navegador.
PREFIJOS_ESTATICOS = ("/_dash-component-suites/", "/assets/")

# Claves de la cookie de sesión.
_USUARIO = "u"
_INICIO = "i"
_VISTO = "v"
_HUELLA = "h"
_CSRF = "c"
_PENDIENTE = "p"       # usuario que ya puso la contraseña y le falta el código
_PENDIENTE_HASTA = "pt"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         USUARIOS Y CONTRASEÑAS                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def sufijo_entorno(nombre: str) -> str:
    """'Jeanny' -> 'JEANNY'. Sin acentos, que en una variable de entorno estorban."""
    plano = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", plano).upper().strip("_")


def cargar_usuarios() -> dict:
    """Lee del entorno quién puede entrar y con qué. {nombre: {clave, totp}}."""
    usuarios = {}
    for nombre in [n.strip() for n in USUARIOS_APP.split(",") if n.strip()]:
        sufijo = sufijo_entorno(nombre)
        usuarios[nombre] = {
            "clave": _texto(f"CLAVE_{sufijo}"),
            # Las apps de autenticación muestran el secreto en grupos de cuatro.
            "totp": re.sub(r"\s+", "", _texto(f"TOTP_{sufijo}")),
        }
    return usuarios


USUARIOS = cargar_usuarios()

# Hash de descarte para gastar el mismo tiempo cuando el usuario no existe: sin
# esto, un login que falla rápido delata que ese nombre no está dado de alta.
_HASH_SEÑUELO = ("scrypt$16384$8$1$" + "00" * 16 + "$" + "00" * 32)


def usuario_canonico(nombre: str) -> str:
    """Devuelve el nombre tal y como está dado de alta, o '' si no existe."""
    buscado = str(nombre or "").strip().lower()
    for real in USUARIOS:
        if real.lower() == buscado:
            return real
    return ""


def hash_clave(clave: str) -> str:
    """
    Hash scrypt con sal aleatoria, en el formato que espera `clave_correcta`.

    scrypt y no SHA por sí solo: está pensado para ser lento y para gastar
    memoria, así que probar millones de contraseñas por segundo con una tarjeta
    gráfica deja de ser práctico.
    """
    sal = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    resumen = hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=n, r=r, p=p,
                             dklen=32, maxmem=64 * 1024 * 1024)
    return f"scrypt${n}${r}${p}${sal.hex()}${resumen.hex()}"


def clave_correcta(clave: str, guardado: str) -> bool:
    """¿La contraseña corresponde al hash guardado? Nunca lanza excepción."""
    partes = str(guardado or "").split("$")
    try:
        if partes[0] == "scrypt" and len(partes) == 6:
            n, r, p = int(partes[1]), int(partes[2]), int(partes[3])
            sal, esperado = bytes.fromhex(partes[4]), bytes.fromhex(partes[5])
            calculado = hashlib.scrypt(clave.encode("utf-8"), salt=sal, n=n, r=r,
                                       p=p, dklen=len(esperado),
                                       maxmem=64 * 1024 * 1024)
        elif partes[0] == "pbkdf2" and len(partes) == 4:
            # Alternativa por si el OpenSSL del alojamiento no trae scrypt.
            vueltas = int(partes[1])
            sal, esperado = bytes.fromhex(partes[2]), bytes.fromhex(partes[3])
            calculado = hashlib.pbkdf2_hmac("sha256", clave.encode("utf-8"),
                                            sal, vueltas, dklen=len(esperado))
        else:
            logger.error("La contraseña guardada no tiene formato de hash. "
                         "Genérala con: python seguridad.py")
            return False
    except (ValueError, TypeError, MemoryError):
        logger.exception("No se pudo comprobar la contraseña")
        return False
    return hmac.compare_digest(calculado, esperado)


# ── Contraseñas que la pareja puede cambiar ─────────────────────────────────
# El hash de salida vive en una variable de entorno, y un proceso no puede
# cambiar su propio entorno de forma permanente. Para que se pueda cambiar
# desde la app hace falta guardarlo donde la app escriba: su hoja de Google.
#
# El problema es que las dos personas son editoras de esa hoja, así que sin
# más podrían ponerse la contraseña del otro. Por eso lo guardado va FIRMADO
# con SECRETO_SESION, que vive en el servidor y ellas nunca ven: una fila
# editada a mano no cuadra con su firma y se ignora. Lo peor que consigue
# quien manipule la hoja es borrar la fila y devolver al otro a la contraseña
# con la que se le dio de alta.

# La lectura de la hoja la instala app.py. No se importa `database` desde aquí
# porque el generador de credenciales (python seguridad.py) es biblioteca
# estándar pura a propósito, y `database` arrastra gspread y pandas.
_almacen_de_claves = None


def registrar_almacen_de_claves(leer) -> None:
    """`leer()` devuelve {nombre: {'hash': ..., 'firma': ...}}."""
    global _almacen_de_claves
    _almacen_de_claves = leer


def firmar_clave(nombre: str, hash_clave_: str) -> str:
    """HMAC que demuestra que ese hash lo escribió esta app y no una mano."""
    mensaje = f"{nombre}|{hash_clave_}".encode("utf-8")
    return hmac.new(_secreto_sesion().encode("utf-8"), mensaje,
                    hashlib.sha256).hexdigest()


def se_puede_cambiar_clave() -> str:
    """'' si se puede; si no, el motivo para enseñárselo a quien lo intente.

    Sin SECRETO_SESION fijo se genera uno nuevo en cada arranque, con lo que la
    firma dejaría de cuadrar al reiniciar y la contraseña volvería en silencio
    a la del entorno. Mejor no ofrecerlo que ofrecerlo y que se deshaga solo.
    """
    if not _texto("SECRETO_SESION"):
        return ("Falta SECRETO_SESION en el servidor. Sin él, la contraseña "
                "nueva se perdería en el siguiente reinicio.")
    if _almacen_de_claves is None:
        return "La hoja de acceso no está disponible ahora mismo."
    return ""


def clave_vigente(nombre: str) -> str:
    """El hash con el que comparar: el guardado si su firma cuadra, o el del
    entorno. Nunca lanza: un fallo al leer la hoja deja entrar con la de
    siempre en lugar de cerrarle la puerta a todo el mundo."""
    del_entorno = USUARIOS.get(nombre, {}).get("clave", "")
    if _almacen_de_claves is None:
        return del_entorno
    try:
        guardadas = _almacen_de_claves() or {}
    except Exception:
        logger.exception("No se pudo leer la hoja de acceso")
        return del_entorno

    fila = guardadas.get(nombre) or {}
    guardado, firma = str(fila.get("hash", "")), str(fila.get("firma", ""))
    if not guardado:
        return del_entorno
    if not hmac.compare_digest(firma, firmar_clave(nombre, guardado)):
        logger.warning(f"La contraseña guardada de {nombre} no está firmada por "
                       f"esta app: se ignora y vale la del entorno.")
        return del_entorno
    return guardado


# Mismo mínimo que pide el asistente de credenciales.
MINIMO_CLAVE = 12


def problemas_de_clave_nueva(actual: str, nueva: str, repetida: str) -> str:
    """'' si la contraseña nueva vale; si no, qué le pasa, para decírselo."""
    if not nueva:
        return "Escribe la contraseña nueva."
    if len(nueva) < MINIMO_CLAVE:
        return f"Usa {MINIMO_CLAVE} caracteres o más."
    if nueva != repetida:
        return "Las dos contraseñas nuevas no coinciden."
    if nueva == actual:
        return "La nueva es igual que la de ahora."
    return ""


def problemas_de_configuracion() -> list:
    """Qué falta para que alguien pueda entrar. Lista vacía = todo listo."""
    if not USUARIOS:
        return ["No hay ningún usuario en USUARIOS_APP."]
    return [f"Falta CLAVE_{sufijo_entorno(n)} (contraseña de {n})."
            for n, datos in USUARIOS.items() if not datos["clave"]]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                    SEGUNDO FACTOR (TOTP, RFC 6238)                        ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# El código de seis dígitos de Google Authenticator, Authy o 1Password. Son
# treinta líneas de biblioteca estándar; no compensa añadir una dependencia.

def generar_secreto_totp() -> str:
    """Secreto nuevo en base32, el formato que leen las apps de códigos."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def uri_otpauth(usuario: str, secreto: str, emisor: str = "") -> str:
    """URI otpauth:// para dar de alta la cuenta en la app de códigos.

    `emisor` se puede forzar porque el alta de un cliente genera credenciales
    para OTRA instancia: ahí EMISOR_TOTP es el nombre de esta, no el suyo, y la
    app de códigos del cliente acabaría mostrando la marca equivocada.
    """
    nombre = emisor or EMISOR_TOTP
    etiqueta = quote(f"{nombre}:{usuario}")
    return (f"otpauth://totp/{etiqueta}?secret={secreto}"
            f"&issuer={quote(nombre)}&digits={DIGITOS_TOTP}&period={PASO_TOTP}")


def _bytes_base32(secreto: str) -> bytes:
    limpio = re.sub(r"\s+", "", str(secreto)).upper()
    relleno = "=" * (-len(limpio) % 8)
    return base64.b32decode(limpio + relleno, casefold=True)


def codigo_totp(secreto: str, contador: int) -> str:
    """Código de `contador` (RFC 4226). El tiempo se convierte en contador aparte."""
    resumen = hmac.new(_bytes_base32(secreto), struct.pack(">Q", contador),
                       hashlib.sha1).digest()
    inicio = resumen[-1] & 0x0F
    trozo = struct.unpack(">I", resumen[inicio:inicio + 4])[0] & 0x7FFFFFFF
    return str(trozo % (10 ** DIGITOS_TOTP)).zfill(DIGITOS_TOTP)


def codigo_totp_ahora(secreto: str, momento: float = None) -> str:
    """El código que la app del móvil muestra en este instante."""
    return codigo_totp(secreto, int((momento or time.time()) // PASO_TOTP))


# Último contador gastado por cada usuario: un código vale una sola vez, así que
# quien espíe la pantalla del móvil no puede reutilizarlo durante esos 30 s.
_contadores_gastados = {}
_candado = threading.Lock()


def totp_valido(usuario: str, secreto: str, codigo: str,
                momento: float = None) -> bool:
    """¿El código es el correcto, está en ventana y no se ha usado ya?"""
    codigo = re.sub(r"\s+", "", str(codigo or ""))
    if not codigo.isdigit() or len(codigo) != DIGITOS_TOTP:
        return False

    try:
        actual = int((momento or time.time()) // PASO_TOTP)
        for salto in range(-VENTANA_TOTP, VENTANA_TOTP + 1):
            contador = actual + salto
            if not hmac.compare_digest(codigo_totp(secreto, contador), codigo):
                continue
            with _candado:
                if _contadores_gastados.get(usuario, -1) >= contador:
                    logger.warning(f"Código repetido de {usuario}: se rechaza.")
                    return False
                _contadores_gastados[usuario] = contador
            return True
    except (ValueError, TypeError, binascii.Error):
        logger.exception(f"El secreto TOTP de {usuario} no es un base32 válido")
    return False


def tiene_segundo_factor(usuario: str) -> bool:
    return bool(USUARIOS.get(usuario, {}).get("totp"))


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                   BLOQUEO TRAS INTENTOS FALLIDOS                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# En memoria y por proceso. Con dos workers de Gunicorn un atacante tendría dos
# cupos en vez de uno: sigue siendo un freno de sobra para una app de dos
# personas, y evita montar un Redis para guardar tres contadores.

_fallos = {}   # clave -> (número de fallos, momento del último)


def segundos_de_bloqueo(clave: str) -> int:
    """Segundos que faltan para poder volver a intentarlo. 0 = vía libre."""
    with _candado:
        cuantos, ultimo = _fallos.get(clave, (0, 0.0))
    if cuantos <= INTENTOS_LIBRES:
        return 0
    # Cada fallo pasado el cupo duplica la espera, con tope.
    espera = min(BLOQUEO_BASE * 2 ** (cuantos - INTENTOS_LIBRES - 1), BLOQUEO_MAXIMO)
    return max(0, int(ultimo + espera - time.time()))


def anotar_fallo(clave: str) -> int:
    """Suma un intento fallido y devuelve el total acumulado."""
    ahora = time.time()
    with _candado:
        cuantos, ultimo = _fallos.get(clave, (0, 0.0))
        if ahora - ultimo > OLVIDO_FALLOS:
            cuantos = 0          # tanto tiempo callado no era un ataque
        cuantos += 1
        _fallos[clave] = (cuantos, ahora)
    return cuantos


def limpiar_fallos(clave: str) -> None:
    """Un acierto borra el historial de fallos de esa clave."""
    with _candado:
        _fallos.pop(clave, None)


def ip_cliente() -> str:
    """IP de quien llama, mirando la cabecera que pone el proxy del alojamiento."""
    reenviada = request.headers.get("X-Forwarded-For", "")
    return (reenviada.split(",")[0].strip() or request.remote_addr or "?")[:45]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               SESIÓN                                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _huella() -> str:
    """
    Huella del navegador, para atar la cookie al aparato que la abrió.

    No es infalible (un User-Agent se copia), pero una cookie robada y usada
    desde otro navegador deja de servir, que es el caso corriente.
    """
    materia = request.headers.get("User-Agent", "") + "|" + _secreto_sesion()
    return hashlib.sha256(materia.encode("utf-8")).hexdigest()[:32]


def abrir_sesion(usuario: str) -> None:
    """Deja la sesión iniciada. Limpia antes: la cookie previa no se reaprovecha."""
    session.clear()                      # corta la fijación de sesión
    ahora = time.time()
    session[_USUARIO] = usuario
    session[_INICIO] = ahora
    session[_VISTO] = ahora
    session[_HUELLA] = _huella()
    session.permanent = True


def cerrar_sesion() -> None:
    session.clear()


def usuario_en_sesion():
    """
    Quién está dentro, o None. Aquí se aplican las tres caducidades.

    Se llama en cada petición, así que también refresca la marca de actividad.
    """
    nombre = session.get(_USUARIO)
    if not nombre or nombre not in USUARIOS:
        return None

    ahora = time.time()
    inicio = float(session.get(_INICIO) or 0)
    visto = float(session.get(_VISTO) or 0)

    if ahora - inicio > HORAS_SESION * 3600:
        cerrar_sesion()
        return None
    if ahora - visto > MINUTOS_INACTIVIDAD * 60:
        cerrar_sesion()
        return None
    if not hmac.compare_digest(str(session.get(_HUELLA) or ""), _huella()):
        logger.warning(f"Cookie de {nombre} usada desde otro navegador: se anula.")
        cerrar_sesion()
        return None

    # Renovar la marca cada petición reescribiría la cookie constantemente.
    if ahora - visto > 60:
        session[_VISTO] = ahora
    return nombre


def token_csrf() -> str:
    """Token del formulario de acceso: sin él, un POST de otra web no cuela."""
    token = session.get(_CSRF)
    if not token:
        token = secrets.token_urlsafe(32)
        session[_CSRF] = token
    return token


def csrf_valido(recibido: str) -> bool:
    return hmac.compare_digest(str(session.get(_CSRF) or ""), str(recibido or ""))


def _sesion_segun_el_origen():
    """
    Interfaz de sesión que marca la cookie como «solo HTTPS» en cualquier sitio
    menos en localhost.

    Flask decide eso con un valor fijo de configuración, y aquí no sirve: si se
    marca siempre, en local (que va por http) el navegador tira la cookie y
    parece que la contraseña no funciona; si no se marca nunca, en producción
    viajaría por http. Decidirlo por petición da lo mejor de los dos, y quien
    quiera imponerlo tiene COOKIE_SEGURA.

    La clase se define aquí dentro, y no arriba, porque hereda de Flask: así el
    generador de credenciales sigue funcionando sin Flask instalado.
    """

    class SesionSegunElOrigen(SecureCookieSessionInterface):

        def get_cookie_secure(self, app) -> bool:
            forzado = _texto("COOKIE_SEGURA").lower()
            if forzado:
                return _booleano("COOKIE_SEGURA", True)
            try:
                return not _es_local()
            except RuntimeError:      # fuera de una petición: lo seguro
                return True

    return SesionSegunElOrigen()


def _secreto_sesion() -> str:
    """
    Secreto con el que Flask firma la cookie. Sin él no hay sesión de fiar.

    Si no está configurado se genera uno al azar en cada arranque: la app sigue
    siendo segura, pero cada reinicio del servidor obliga a volver a entrar.
    """
    global _SECRETO
    if _SECRETO is None:
        _SECRETO = _texto("SECRETO_SESION")
        if not _SECRETO:
            _SECRETO = secrets.token_urlsafe(48)
            logger.warning("SECRETO_SESION no está configurado: se usa uno "
                           "aleatorio y las sesiones se cerrarán en cada "
                           "reinicio. Genéralo con: python seguridad.py")
        elif len(_SECRETO) < 32:
            logger.warning("SECRETO_SESION es corto; usa 32 caracteres o más.")
    return _SECRETO


_SECRETO = None


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               AVISOS                                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _avisar(texto: str) -> None:
    """
    Cuenta por Telegram lo que pasa en la puerta. Nunca estorba al login.

    Que un acceso desde un sitio raro llegue al móvil de los dos es la mitad de
    la defensa: la otra mitad, el bloqueo, solo frena; este avisa.
    """
    try:
        import avisos
        avisos._en_segundo_plano(avisos.enviar_telegram, texto)
    except Exception:
        logger.exception("No se pudo enviar el aviso de seguridad")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                      PÁGINA DE ACCESO (HTML)                              ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# Es Flask puro, no Dash: así la pantalla de acceso no carga ni un byte de la
# app ni de sus datos, y admite una CSP mucho más estricta que el resto.

_PLANTILLA_ACCESO = """<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Acceso — {{ marca_app }}</title>
<style nonce="{{ nonce }}">
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;display:flex;align-items:center;
       justify-content:center;padding:16px;
       font-family:'Nunito','Segoe UI',system-ui,-apple-system,sans-serif;
       background:linear-gradient(160deg,#2c3e50 0%,#1a252f 100%);color:#2c3e50}
  .tarjeta{background:#fff;border-radius:16px;padding:32px 28px;width:100%;
           max-width:380px;box-shadow:0 12px 32px rgba(0,0,0,.28)}
  .marca{text-align:center;margin-bottom:24px}
  .marca h1{margin:8px 0 4px;font-size:22px;font-weight:800}
  .marca p{margin:0;color:#7f8c8d;font-size:14px}
  .icono{font-size:34px}
  label{display:block;font-weight:700;font-size:14px;margin:14px 0 6px}
  input{width:100%;padding:12px 14px;border:1.5px solid #dfe4e8;border-radius:10px;
        font-size:16px;font-family:inherit;background:#fbfcfd}
  input:focus{outline:none;border-color:#2c3e50;background:#fff}
  .codigo{letter-spacing:.4em;text-align:center;font-size:20px;font-weight:700}
  button{width:100%;margin-top:22px;padding:13px;border:0;border-radius:10px;
         background:#2c3e50;color:#fff;font-size:16px;font-weight:800;
         font-family:inherit;cursor:pointer}
  button:hover{background:#1a252f}
  .aviso{margin:0 0 16px;padding:12px 14px;border-radius:10px;font-size:14px;
         line-height:1.45;background:#fdecea;color:#a93226;
         border-left:4px solid #e74c3c}
  .pista{margin:18px 0 0;text-align:center;color:#95a5a6;font-size:12px;
         line-height:1.5}
  .pasos{margin:8px 0 0;padding-left:20px;font-size:13px;line-height:1.6}
  code{background:#eef2f5;padding:1px 5px;border-radius:4px;font-size:12px}
</style></head>
<body>
  <main class="tarjeta">
    <div class="marca">
      <div class="icono">🔐</div>
      <h1>{{ marca_app }}</h1>
      <p>{{ "Confirma que eres tú" if segundo_paso else "Acceso privado" }}</p>
    </div>

    {% if error %}<p class="aviso">{{ error }}</p>{% endif %}

    {% if problemas %}
      <p class="aviso">Falta configurar el acceso. Hasta entonces la app queda
        cerrada.</p>
      <ul class="pasos">{% for p in problemas %}<li>{{ p }}</li>{% endfor %}</ul>
      <p class="pista">Genera las credenciales con
        <code>python seguridad.py</code> y ponlas en las variables de entorno.</p>
    {% else %}
      <form method="post" action="/entrar" autocomplete="on">
        <input type="hidden" name="csrf" value="{{ csrf }}">
        <input type="hidden" name="siguiente" value="{{ siguiente }}">
        {% if segundo_paso %}
          <label for="codigo">Código de tu app ({{ usuario }})</label>
          <input class="codigo" id="codigo" name="codigo" inputmode="numeric"
                 pattern="[0-9]*" maxlength="6" autocomplete="one-time-code"
                 required autofocus>
          <button type="submit">Entrar</button>
        {% else %}
          <label for="usuario">Usuario</label>
          <input id="usuario" name="usuario" autocomplete="username"
                 autocapitalize="none" spellcheck="false" required autofocus>
          <label for="clave">Contraseña</label>
          <input id="clave" name="clave" type="password"
                 autocomplete="current-password" required>
          <button type="submit">Entrar</button>
        {% endif %}
      </form>
    {% endif %}

    <p class="pista">{{ pista_acceso }}</p>
  </main>
</body></html>"""


def _pista_acceso() -> str:
    """'Solo Ana y Luis tienen acceso a esta página.', con los nombres reales.

    Con más de tres personas la frase deja de caber y de aportar, así que se
    cambia por una genérica.
    """
    nombres = [n.strip() for n in USUARIOS_APP.split(",") if n.strip()]
    if not nombres or len(nombres) > 3:
        return "Esta página es privada."
    verbo = "tiene" if len(nombres) == 1 else "tienen"
    return f"Solo {marca.lista_natural(nombres)} {verbo} acceso a esta página."


def _pagina_acceso(error: str = "", segundo_paso: bool = False,
                   usuario: str = "", siguiente: str = "",
                   problemas=(), codigo: int = 200):
    """Dibuja la pantalla de acceso con una CSP propia, más estricta que la app."""
    nonce = secrets.token_urlsafe(16)
    html = render_template_string(
        _PLANTILLA_ACCESO,
        nonce=nonce,
        error=error,
        segundo_paso=segundo_paso,
        usuario=usuario,
        siguiente=siguiente,
        problemas=list(problemas),
        csrf=token_csrf() if not problemas else "",
        marca_app=marca.NOMBRE_APP,
        pista_acceso=_pista_acceso(),
    )
    respuesta = make_response(html, codigo)
    respuesta.headers["Content-Security-Policy"] = (
        f"default-src 'none'; style-src 'nonce-{nonce}'; img-src 'self' data:; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    return respuesta


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     CABECERAS Y REDIRECCIÓN A HTTPS                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

# 'unsafe-inline' en script-src no es un descuido: Dash arranca su renderer con
# un <script> en línea y no admite nonce. Lo que sí se consigue es que ningún
# script venga de un dominio ajeno, que es por donde llegaría una inyección.
_CSP_APP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net "
    "https://use.fontawesome.com https://fonts.googleapis.com; "
    "font-src 'self' data: https://use.fontawesome.com https://fonts.gstatic.com; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'self'; form-action 'self'; "
    "frame-ancestors 'none'"
)

_CABECERAS = {
    "X-Content-Type-Options": "nosniff",      # no adivinar tipos: corta el XSS por MIME
    "X-Frame-Options": "DENY",                # nadie mete la app en un iframe
    "Referrer-Policy": "same-origin",         # la URL no viaja a sitios de fuera
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": ("geolocation=(), microphone=(), camera=(), "
                           "payment=(), usb=(), interest-cohort=()"),
}


def peticion_segura() -> bool:
    """¿Llegó por HTTPS? Detrás del proxy de Render hay que mirar la cabecera."""
    return (request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0]
            .strip().lower() == "https")


def _es_local() -> bool:
    anfitrion = (request.host or "").split(":")[0].lower()
    return anfitrion in ("localhost", "127.0.0.1", "::1", "[::1]", "")


def _redirigir_a_https():
    """
    En producción, http:// se convierte en https:// antes de nada.

    Por defecto solo actúa cuando la petición viene de un proxy (o sea, en el
    alojamiento) y el anfitrión no es local, para no romper el desarrollo en
    localhost. FORZAR_HTTPS=true/false salta esa decisión automática.
    """
    forzar = _texto("FORZAR_HTTPS").lower()
    if forzar in ("false", "0", "no", "off"):
        return None
    if peticion_segura():
        return None
    automatico = "X-Forwarded-Proto" in request.headers and not _es_local()
    if forzar in ("true", "1", "si", "sí", "yes", "on") or automatico:
        return redirect(request.url.replace("http://", "https://", 1), code=308)
    return None


def _aplicar_cabeceras(respuesta):
    for nombre, valor in _CABECERAS.items():
        respuesta.headers.setdefault(nombre, valor)
    respuesta.headers.setdefault("Content-Security-Policy", _CSP_APP)

    if peticion_segura():
        # Un año, y que el navegador no vuelva a intentar http nunca.
        respuesta.headers.setdefault("Strict-Transport-Security",
                                     "max-age=31536000; includeSubDomains")

    # Los datos financieros no se quedan en la caché del navegador ni del proxy;
    # los ficheros estáticos de Dash sí, que van versionados en la URL.
    if not request.path.startswith(PREFIJOS_ESTATICOS):
        respuesta.headers.setdefault("Cache-Control",
                                     "no-store, no-cache, must-revalidate")
    return respuesta


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                      DESTINO TRAS INICIAR SESIÓN                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def destino_seguro(ruta: str) -> str:
    """
    Solo se vuelve a una ruta de esta misma app.

    Sin esta comprobación, `/entrar?siguiente=https://otrositio` convertiría la
    pantalla de acceso en un trampolín para llevar a alguien a una copia falsa.
    """
    ruta = str(ruta or "")
    if (ruta.startswith("/") and not ruta.startswith("//")
            and "\\" not in ruta and "\n" not in ruta and "\r" not in ruta):
        return ruta
    return "/"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     INSTALACIÓN EN EL SERVIDOR FLASK                      ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def proteger(servidor, rutas_libres=()) -> None:
    """
    Pone la guardia, las rutas de acceso y las cabeceras en el servidor Flask.

    Se llama una vez, justo después de crear la app de Dash.
    """
    if not HAY_FLASK:               # no puede pasar sirviendo la app, pero si
        raise RuntimeError(         # pasara, mejor decirlo que arrancar abierto
            "Falta Flask y sin él no se puede proteger la app. "
            "Instala las dependencias: pip install -r requirements.txt")
    if getattr(servidor, "_seguridad_puesta", False):
        return
    servidor._seguridad_puesta = True

    libres = frozenset(RUTAS_LIBRES) | frozenset(rutas_libres)

    servidor.secret_key = _secreto_sesion()
    servidor.config.update(
        SESSION_COOKIE_NAME="sesion_jj",
        SESSION_COOKIE_HTTPONLY=True,     # el JavaScript de la página no la lee
        SESSION_COOKIE_SAMESITE="Lax",    # no viaja en peticiones de otras webs
        PERMANENT_SESSION_LIFETIME=timedelta(hours=HORAS_SESION),
        MAX_CONTENT_LENGTH=MAX_PETICION_MB * 1024 * 1024,
    )
    # El «solo HTTPS» de la cookie se decide por petición (ver la función).
    servidor.session_interface = _sesion_segun_el_origen()

    @servidor.before_request
    def _guardia():
        salto = _redirigir_a_https()
        if salto is not None:
            return salto

        if request.path in libres:
            return None
        if usuario_en_sesion():
            return None

        # Los callbacks de Dash son XHR: una redirección a HTML los rompería sin
        # decir por qué. Con un 401 limpio, assets/sesion.js manda al login.
        if request.path.startswith("/_dash-") or request.path == "/_reload-hash":
            return jsonify({"error": "sesion_caducada"}), 401
        return redirect("/entrar?siguiente=" + quote(request.full_path.rstrip("?")))

    @servidor.after_request
    def _cabeceras(respuesta):
        return _aplicar_cabeceras(respuesta)

    @servidor.route("/entrar", methods=["GET", "POST"])
    def _entrar():
        return _manejar_acceso()

    @servidor.route("/salir", methods=["GET", "POST"])
    def _salir():
        nombre = session.get(_USUARIO)
        cerrar_sesion()
        if nombre:
            logger.info(f"{nombre} cerró la sesión.")
        return redirect("/entrar")

    faltan = problemas_de_configuracion()
    if faltan:
        logger.error("ACCESO SIN CONFIGURAR: la app responderá 503. " +
                     " ".join(faltan))
    else:
        con_totp = [n for n in USUARIOS if tiene_segundo_factor(n)]
        logger.info(f"Acceso restringido a: {', '.join(USUARIOS)}. "
                    f"Segundo factor en: {', '.join(con_totp) or 'nadie'}.")


def _manejar_acceso():
    """GET dibuja el formulario; POST comprueba contraseña y, si toca, código."""
    problemas = problemas_de_configuracion()
    if problemas:
        return _pagina_acceso(problemas=problemas, codigo=503)

    siguiente = destino_seguro(request.values.get("siguiente"))

    if request.method == "GET":
        if usuario_en_sesion():
            return redirect(siguiente)
        pendiente = _usuario_pendiente()
        return _pagina_acceso(segundo_paso=bool(pendiente), usuario=pendiente,
                              siguiente=siguiente)

    ip = ip_cliente()
    espera = segundos_de_bloqueo(f"ip:{ip}")
    if espera:
        return _pagina_acceso(
            error=f"Demasiados intentos fallidos. Prueba en {_en_minutos(espera)}.",
            siguiente=siguiente, codigo=429)

    if not csrf_valido(request.form.get("csrf")):
        # Pasa si la pestaña llevaba horas abierta; también si el POST viene de fuera.
        return _pagina_acceso(error="El formulario caducó. Inténtalo otra vez.",
                              siguiente=siguiente, codigo=400)

    pendiente = _usuario_pendiente()
    if pendiente:
        return _comprobar_codigo(pendiente, siguiente, ip)
    return _comprobar_clave(siguiente, ip)


def _comprobar_clave(siguiente: str, ip: str):
    """Primer paso: usuario y contraseña."""
    nombre = usuario_canonico(request.form.get("usuario"))
    clave = request.form.get("clave") or ""

    espera = segundos_de_bloqueo(f"usuario:{nombre}") if nombre else 0
    if espera:
        return _pagina_acceso(
            error=f"Esa cuenta está bloqueada un momento. Prueba en "
                  f"{_en_minutos(espera)}.", siguiente=siguiente, codigo=429)

    # Con un nombre que no existe se comprueba igualmente un hash de descarte:
    # así tarda lo mismo y no se puede averiguar quién está dado de alta.
    #
    # Se consulta el almacén antes de decidir, y también con un nombre que no
    # existe: si solo se leyera para los usuarios de verdad, un login tardaría
    # distinto según el nombre y el descarte dejaría de servir para nada.
    vigente = clave_vigente(nombre)
    guardado = vigente if nombre else _HASH_SEÑUELO
    if not nombre or not clave_correcta(clave, guardado):
        return _fallo_de_acceso(nombre or str(request.form.get("usuario") or "")[:40],
                                ip, siguiente, "contraseña")

    limpiar_fallos(f"ip:{ip}")
    limpiar_fallos(f"usuario:{nombre}")

    if tiene_segundo_factor(nombre):
        session.clear()
        session[_PENDIENTE] = nombre
        session[_PENDIENTE_HASTA] = time.time() + MINUTOS_SEGUNDO_PASO * 60
        return _pagina_acceso(segundo_paso=True, usuario=nombre, siguiente=siguiente)

    return _dejar_entrar(nombre, siguiente, ip)


def _comprobar_codigo(nombre: str, siguiente: str, ip: str):
    """Segundo paso: el código de seis dígitos."""
    secreto = USUARIOS.get(nombre, {}).get("totp", "")
    if not totp_valido(nombre, secreto, request.form.get("codigo")):
        respuesta = _fallo_de_acceso(nombre, ip, siguiente, "código")
        # El paso intermedio se conserva para no obligar a repetir la contraseña.
        if not segundos_de_bloqueo(f"usuario:{nombre}"):
            session[_PENDIENTE] = nombre
            session[_PENDIENTE_HASTA] = time.time() + MINUTOS_SEGUNDO_PASO * 60
            return _pagina_acceso(error="Código incorrecto o caducado.",
                                  segundo_paso=True, usuario=nombre,
                                  siguiente=siguiente, codigo=401)
        return respuesta

    limpiar_fallos(f"ip:{ip}")
    limpiar_fallos(f"usuario:{nombre}")
    return _dejar_entrar(nombre, siguiente, ip)


def _dejar_entrar(nombre: str, siguiente: str, ip: str):
    abrir_sesion(nombre)
    logger.info(f"{nombre} entró desde {ip}.")
    _avisar(f"🔓 <b>{nombre}</b> entró en {marca.NOMBRE_APP}\n📍 {ip}")
    return redirect(siguiente)


def _fallo_de_acceso(quien: str, ip: str, siguiente: str, que: str):
    """Anota el fallo, avisa si empieza a parecer un ataque y vuelve al formulario."""
    anotar_fallo(f"ip:{ip}")
    cuantos = anotar_fallo(f"usuario:{quien}") if quien else 0
    logger.warning(f"Acceso fallido ({que}) para '{quien}' desde {ip}.")

    if cuantos == INTENTOS_LIBRES + 1:
        # Justo al empezar a bloquear: un aviso, no uno por cada intento.
        _avisar(f"⚠️ <b>Intentos fallidos</b> de entrar como «{quien}»\n"
                f"📍 {ip}\nLa cuenta queda bloqueada un rato.")

    espera = max(segundos_de_bloqueo(f"ip:{ip}"),
                 segundos_de_bloqueo(f"usuario:{quien}") if quien else 0)
    if espera:
        session.pop(_PENDIENTE, None)
        session.pop(_PENDIENTE_HASTA, None)
        return _pagina_acceso(
            error=f"Demasiados intentos fallidos. Prueba en {_en_minutos(espera)}.",
            siguiente=siguiente, codigo=429)

    # Mismo mensaje si falla el usuario o la contraseña: distinguirlos
    # confirmaría a quien prueba nombres cuál de los dos existe.
    return _pagina_acceso(error="Usuario o contraseña incorrectos.",
                          siguiente=siguiente, codigo=401)


def _usuario_pendiente() -> str:
    """Quién pasó el primer paso y sigue dentro del plazo para poner el código."""
    nombre = session.get(_PENDIENTE)
    if not nombre or nombre not in USUARIOS:
        return ""
    if time.time() > float(session.get(_PENDIENTE_HASTA) or 0):
        session.pop(_PENDIENTE, None)
        session.pop(_PENDIENTE_HASTA, None)
        return ""
    return nombre


def _en_minutos(segundos: int) -> str:
    if segundos < 60:
        return f"{segundos} segundos"
    return f"{round(segundos / 60)} minutos"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║              GENERADOR DE CREDENCIALES  (python seguridad.py)             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _asistente() -> None:
    """Imprime las variables de entorno listas para pegar en Render o en .env."""
    import getpass

    print("\n" + "═" * 68)
    print(f"  {marca.NOMBRE_APP} — credenciales de acceso")
    print("═" * 68)
    print("\nEsto NO se guarda en ningún fichero: copia la salida y pégala en")
    print("las variables de entorno de tu alojamiento (o en tu .env local).\n")

    nombres = input("¿Quiénes entran? [Jose,Jeanny]: ").strip() or "Jose,Jeanny"
    nombres = [n.strip() for n in nombres.split(",") if n.strip()]

    lineas = [f"SECRETO_SESION={secrets.token_urlsafe(48)}"]
    if len(nombres) != 2 or [n.lower() for n in nombres] != ["jose", "jeanny"]:
        lineas.insert(0, "USUARIOS_APP=" + ",".join(nombres))

    segundos_factores = []
    for nombre in nombres:
        print(f"\n── {nombre} " + "─" * (62 - len(nombre)))
        while True:
            clave = getpass.getpass(f"   Contraseña de {nombre}: ")
            if len(clave) < 12:
                print("   Muy corta: usa 12 caracteres o más.")
                continue
            if clave != getpass.getpass("   Repítela: "):
                print("   No coinciden.")
                continue
            break
        lineas.append(f"CLAVE_{sufijo_entorno(nombre)}={hash_clave(clave)}")

        quiere = input("   ¿Segundo factor con app de códigos? [S/n]: ").strip().lower()
        if quiere not in ("n", "no"):
            secreto = generar_secreto_totp()
            lineas.append(f"TOTP_{sufijo_entorno(nombre)}={secreto}")
            segundos_factores.append((nombre, secreto))

    print("\n" + "═" * 68)
    print("  Pega esto en las variables de entorno")
    print("═" * 68 + "\n")
    for linea in lineas:
        print(linea)

    for nombre, secreto in segundos_factores:
        print("\n" + "─" * 68)
        print(f"  Segundo factor de {nombre}")
        print("─" * 68)
        print("  En Google Authenticator (o Authy, o 1Password):")
        print("  «Añadir cuenta» → «Introducir clave de configuración»")
        print(f"     Cuenta:  {EMISOR_TOTP}:{nombre}")
        print(f"     Clave:   {' '.join(secreto[i:i + 4] for i in range(0, len(secreto), 4))}")
        print("     Tipo:    Basada en tiempo")
        print(f"\n  O abre este enlace en el móvil:\n     {uri_otpauth(nombre, secreto)}")
        print(f"\n  Comprueba que la app muestra ahora: {codigo_totp_ahora(secreto)}")

    print("\n" + "═" * 68)
    print("  Guarda las contraseñas en un gestor y no las envíes por chat.")
    print("═" * 68 + "\n")


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     GENERADOR DESATENDIDO (para el alta)                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

# Alfabeto sin caracteres que se confunden al dictar una contraseña por
# teléfono o al copiarla de una hoja impresa: ni O ni 0, ni l ni 1 ni I.
_ALFABETO_CLAVE = "abcdefghijkmnpqrstuvwxyz23456789"


def generar_clave_legible(grupos: int = 4, por_grupo: int = 4) -> str:
    """Contraseña del tipo 'k7mp-x3rq-w9td-h2nf': fuerte y dictable.

    Cuatro grupos de cuatro sobre 32 caracteres son 80 bits de entropía, muy
    por encima de lo que protege el bloqueo por intentos fallidos, y a la vez
    se puede leer en voz alta sin preguntar «¿era o cero?».
    """
    partes = ["".join(secrets.choice(_ALFABETO_CLAVE) for _ in range(por_grupo))
              for _ in range(grupos)]
    return "-".join(partes)


def credenciales(nombres, con_totp: bool = True, claves: dict = None,
                 emisor: str = "") -> dict:
    """Credenciales completas para un alta, sin preguntar nada por teclado.

    Es la pieza que usa `aprovisionar.py`: devuelve a la vez las contraseñas en
    claro (para entregárselas a la pareja una sola vez) y las variables de
    entorno ya listas (que solo llevan el hash). Quien llame se encarga de que
    las contraseñas en claro no acaben en un fichero ni en un chat.
    """
    nombres = [n.strip() for n in nombres if n and n.strip()]
    if not nombres:
        raise ValueError("Hace falta al menos un usuario.")
    repetidos = {n.lower() for n in nombres}
    if len(repetidos) != len(nombres):
        raise ValueError("Hay nombres de usuario repetidos.")

    sufijos = {}
    for nombre in nombres:
        sufijo = sufijo_entorno(nombre)
        if not sufijo:
            raise ValueError(f"'{nombre}' no deja un nombre de variable usable.")
        if sufijo in sufijos:
            raise ValueError(
                f"'{nombre}' y '{sufijos[sufijo]}' comparten la variable "
                f"CLAVE_{sufijo}: cámbiale el nombre a uno de los dos."
            )
        sufijos[sufijo] = nombre

    claves = {k.lower(): v for k, v in (claves or {}).items()}
    entorno = {
        "USUARIOS_APP": ",".join(nombres),
        "SECRETO_SESION": secrets.token_urlsafe(48),
    }
    detalle = []

    for nombre in nombres:
        sufijo = sufijo_entorno(nombre)
        clave = claves.get(nombre.lower()) or generar_clave_legible()
        if len(clave) < 12:
            raise ValueError(
                f"La contraseña de {nombre} tiene {len(clave)} caracteres; "
                f"la app exige 12 o más."
            )
        entorno[f"CLAVE_{sufijo}"] = hash_clave(clave)

        ficha = {
            "nombre": nombre,
            "sufijo": sufijo,
            "clave": clave,
            "generada": nombre.lower() not in claves,
        }
        if con_totp:
            secreto = generar_secreto_totp()
            entorno[f"TOTP_{sufijo}"] = secreto
            ficha["totp"] = secreto
            ficha["otpauth"] = uri_otpauth(nombre, secreto, emisor)
            # Para que quien entrega pueda comprobar en el momento que la app
            # de códigos del cliente quedó bien sincronizada.
            ficha["codigo_ahora"] = codigo_totp_ahora(secreto)
        detalle.append(ficha)

    return {"entorno": entorno, "usuarios": detalle}


def lineas_env(entorno: dict) -> list:
    """Las variables en el orden en que se leen mejor al pegarlas."""
    primero = ["USUARIOS_APP", "SECRETO_SESION"]
    resto = sorted(k for k in entorno if k not in primero)
    return [f"{k}={entorno[k]}" for k in primero + resto if k in entorno]


def _desatendido(nombres, con_totp: bool, como_json: bool) -> None:
    import json as _json

    datos = credenciales(nombres, con_totp=con_totp)

    if como_json:
        print(_json.dumps(datos, ensure_ascii=False, indent=2))
        return

    for linea in lineas_env(datos["entorno"]):
        print(linea)

    print("\n# ── Entregar a cada persona (esto NO va en el entorno) ──")
    for u in datos["usuarios"]:
        print(f"#   {u['nombre']}: contraseña {u['clave']}")
        if u.get("otpauth"):
            print(f"#   {' ' * len(u['nombre'])}  {u['otpauth']}")


def _cli() -> None:
    import argparse

    analizador = argparse.ArgumentParser(
        prog="seguridad.py",
        description="Genera las credenciales de acceso de una instancia.",
        epilog="Sin --usuarios arranca el asistente que pregunta por teclado.",
    )
    analizador.add_argument(
        "--usuarios",
        help="Nombres separados por comas, p. ej. \"Ana,Luis\". "
             "Activa el modo desatendido con contraseñas generadas.",
    )
    analizador.add_argument(
        "--sin-totp", action="store_true",
        help="No generar segundo factor (no recomendado).",
    )
    analizador.add_argument(
        "--json", action="store_true",
        help="Salida en JSON, para consumirla desde otro script.",
    )
    args = analizador.parse_args()

    if not args.usuarios:
        if args.json or args.sin_totp:
            analizador.error("--json y --sin-totp requieren --usuarios.")
        _asistente()
        return

    try:
        _desatendido(args.usuarios.split(","),
                     con_totp=not args.sin_totp,
                     como_json=args.json)
    except ValueError as e:
        analizador.error(str(e))


if __name__ == "__main__":
    _cli()
