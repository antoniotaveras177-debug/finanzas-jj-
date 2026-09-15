"""
Control de acceso: que la app sea de Jose y Jeanny, y de nadie más.

Estas pruebas se escriben desde fuera, como lo intentaría alguien que conoce
la URL: sin cookie, con la cookie de otro, con la contraseña equivocada, con
un código caducado. Lo que se comprueba no es que el login funcione (eso lo
da por hecho el resto de la suite), sino que **lo que debe fallar, falla**.
"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

import seguridad as S
from conftest import CLAVE_DE_PRUEBA, abrir_sesion_en, nuevo_cliente


@pytest.fixture(autouse=True)
def sin_memoria_de_intentos():
    """Cada prueba empieza sin bloqueos ni códigos gastados de la anterior."""
    S._fallos.clear()
    S._contadores_gastados.clear()
    yield
    S._fallos.clear()
    S._contadores_gastados.clear()


def csrf_de(cliente) -> str:
    """El token que lleva el formulario de acceso en ese momento."""
    pagina = cliente.get("/entrar").get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]*)"', pagina).group(1)


def entrar(cliente, usuario="Jose", clave=CLAVE_DE_PRUEBA, **extra):
    datos = {"csrf": csrf_de(cliente), "usuario": usuario, "clave": clave}
    datos.update(extra)
    return cliente.post("/entrar", data=datos)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       LA PUERTA ESTÁ CERRADA                              ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_sesion_la_portada_lleva_al_acceso(cliente):
    respuesta = cliente.get("/")
    assert respuesta.status_code == 302
    assert respuesta.headers["Location"].startswith("/entrar")


def test_sin_sesion_los_callbacks_no_sueltan_datos(cliente, db_doble):
    """
    La prueba que justifica el módulo entero.

    `/_dash-update-component` es quien devuelve las transacciones y los saldos.
    Con el login solo en la portada, esta ruta habría seguido contestando a
    cualquiera que la llamara a mano.
    """
    db_doble.transacciones = [{"ID_Tx": "TX-1", "Monto": 123456.0,
                               "Detalle": "sueldo"}]
    respuesta = cliente.post("/_dash-update-component", json={
        "output": "store-transacciones.data",
        "outputs": {"id": "store-transacciones", "property": "data"},
        "inputs": [{"id": "intervalo-refresh", "property": "n_intervals",
                    "value": 1}],
        "changedPropIds": ["intervalo-refresh.n_intervals"],
    })

    assert respuesta.status_code == 401
    assert "123456" not in respuesta.get_data(as_text=True)
    assert db_doble.lecturas == [], "ni siquiera debió consultarse la base"


@pytest.mark.parametrize("ruta", ["/_dash-layout", "/_dash-dependencies",
                                  "/_reload-hash", "/assets/styles.css"])
def test_las_rutas_internas_de_dash_tambien_estan_cerradas(cliente, ruta):
    assert cliente.get(ruta).status_code in (302, 401)


def test_ninguna_ruta_queda_abierta_por_descuido(cliente, app_mod):
    """
    Recorre el mapa de rutas de Flask en vez de nombrarlas a mano: si mañana se
    añade un endpoint nuevo y se olvida protegerlo, esta prueba lo caza.
    """
    abiertas = []
    for regla in app_mod.app.server.url_map.iter_rules():
        ruta = str(regla.rule)
        if ruta in S.RUTAS_LIBRES or "<" in ruta:
            continue
        if cliente.get(ruta).status_code not in (302, 401):
            abiertas.append(ruta)
    assert abiertas == [], f"estas rutas responden sin sesión: {abiertas}"


def test_las_rutas_libres_siguen_siendo_alcanzables(cliente):
    # El latido del alojamiento y el enlace del correo no pueden exigir cookie;
    # cada uno se defiende por su cuenta (token y firma HMAC).
    assert cliente.get("/salud").status_code == 200
    assert cliente.get("/entrar").status_code == 200


def test_con_sesion_la_portada_se_sirve(cliente_dentro):
    respuesta = cliente_dentro.get("/")
    assert respuesta.status_code == 200
    assert "Finanzas JJ" in respuesta.get_data(as_text=True)


def test_la_pagina_se_construye_para_quien_entro(cliente):
    """
    El layout se pide aparte (`/_dash-layout`) y se arma por petición, así que
    puede saludar por su nombre y dejar el desplegable de responsable puesto en
    quien está registrando: un gasto no se apunta al otro por despiste.
    """
    abrir_sesion_en(cliente, "Jeanny")
    # Se pasa por json.dumps porque Dash escapa las barras ("/") al servir.
    layout = json.dumps(cliente.get("/_dash-layout").get_json())

    assert "/salir" in layout, "falta el botón de cerrar sesión"
    assert '"value": "Jeanny"' in layout, "los desplegables deberían venir con su nombre"


def test_salir_cierra_la_sesion(cliente_dentro):
    assert cliente_dentro.get("/salir").status_code == 302
    assert cliente_dentro.get("/").status_code == 302


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            CONTRASEÑAS                                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_el_hash_no_contiene_la_contrasena():
    hash_1 = S.hash_clave("mi contraseña secreta")
    assert "mi contraseña secreta" not in hash_1
    assert S.clave_correcta("mi contraseña secreta", hash_1)
    assert not S.clave_correcta("mi contraseña secret", hash_1)


def test_dos_hashes_de_la_misma_clave_son_distintos():
    # Cada uno lleva su sal: con la misma sal, ver un hash delataría que las dos
    # personas usan la misma contraseña.
    assert S.hash_clave("igual") != S.hash_clave("igual")


@pytest.mark.parametrize("guardado", [
    "",                              # variable sin definir
    "mi-contraseña-en-claro",        # el error clásico: pegarla sin cifrar
    "scrypt$no-es-un-numero$8$1$aa$bb",
    "pbkdf2$100$zz$zz",
])
def test_un_hash_mal_puesto_no_deja_entrar(guardado):
    assert not S.clave_correcta("mi-contraseña-en-claro", guardado)


def test_pbkdf2_sirve_de_alternativa():
    # Respaldo por si el OpenSSL del alojamiento no trae scrypt.
    import hashlib
    sal = bytes.fromhex("00112233445566778899aabbccddeeff")
    resumen = hashlib.pbkdf2_hmac("sha256", b"secreta", sal, 1000, dklen=32)
    guardado = f"pbkdf2$1000${sal.hex()}${resumen.hex()}"
    assert S.clave_correcta("secreta", guardado)
    assert not S.clave_correcta("otra", guardado)


def test_el_usuario_no_distingue_mayusculas(cliente):
    assert entrar(cliente, usuario="jOsE").status_code == 302


def test_no_se_puede_averiguar_quien_esta_dado_de_alta(cliente, app_mod):
    """
    Mismo texto y mismo código para un usuario que no existe y para una
    contraseña mala: si no, probar nombres diría cuáles están dados de alta.
    """
    inexistente = entrar(cliente, usuario="Fulano", clave="loquesea")
    mala = entrar(nuevo_cliente(app_mod), usuario="Jose", clave="mala")

    assert inexistente.status_code == mala.status_code == 401
    assert (_mensaje(inexistente) == _mensaje(mala)
            == "Usuario o contraseña incorrectos.")


def _mensaje(respuesta) -> str:
    encontrado = re.search(r'<p class="aviso">([^<]*)</p>',
                           respuesta.get_data(as_text=True))
    return encontrado.group(1).strip() if encontrado else ""


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     SEGUNDO FACTOR (CÓDIGO DEL MÓVIL)                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_los_codigos_coinciden_con_el_rfc_4226():
    """
    Vectores oficiales del RFC 4226 con el secreto '12345678901234567890'.

    Si esta prueba pasa, cualquier app de códigos (Google Authenticator, Authy,
    1Password) genera exactamente los mismos números que espera la app.
    """
    secreto = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    esperados = ["755224", "287082", "359152", "969429", "338314",
                 "254676", "287922", "162583", "399871", "520489"]
    assert [S.codigo_totp(secreto, c) for c in range(10)] == esperados


def test_el_codigo_cambia_con_el_tiempo():
    secreto = S.generar_secreto_totp()
    ahora = time.time()
    assert (S.codigo_totp_ahora(secreto, ahora)
            != S.codigo_totp_ahora(secreto, ahora + 10 * S.PASO_TOTP))


def test_un_codigo_solo_vale_una_vez():
    # Quien vea la pantalla del móvil por encima del hombro no puede usarlo:
    # dentro de esos 30 segundos el código ya está gastado.
    secreto = S.generar_secreto_totp()
    codigo = S.codigo_totp_ahora(secreto)
    assert S.totp_valido("Jose", secreto, codigo)
    assert not S.totp_valido("Jose", secreto, codigo)


def test_un_codigo_viejo_no_vale():
    secreto = S.generar_secreto_totp()
    viejo = S.codigo_totp_ahora(secreto, time.time() - 5 * S.PASO_TOTP)
    assert not S.totp_valido("Jose", secreto, viejo)


def test_se_admite_un_paso_de_margen():
    # Los relojes de los móviles se desajustan unos segundos; no puede costar
    # la entrada.
    secreto = S.generar_secreto_totp()
    anterior = S.codigo_totp_ahora(secreto, time.time() - S.PASO_TOTP)
    assert S.totp_valido("Jose", secreto, anterior)


@pytest.mark.parametrize("codigo", ["", None, "12345", "1234567", "abcdef",
                                    "12 34 56"])
def test_un_codigo_con_mala_pinta_se_rechaza_sin_calcular(codigo):
    assert not S.totp_valido("Jose", S.generar_secreto_totp(), codigo)


@pytest.fixture
def jeanny_con_codigos(monkeypatch):
    """Da de alta a Jeanny con segundo factor y devuelve su secreto."""
    secreto = S.generar_secreto_totp()
    usuarios = {n: dict(d) for n, d in S.USUARIOS.items()}
    usuarios["Jeanny"]["totp"] = secreto
    monkeypatch.setattr(S, "USUARIOS", usuarios)
    return secreto


def test_con_segundo_factor_la_contrasena_sola_no_basta(cliente,
                                                        jeanny_con_codigos):
    respuesta = entrar(cliente, usuario="Jeanny")

    assert respuesta.status_code == 200          # se queda en el formulario
    assert "Código de tu app" in respuesta.get_data(as_text=True)
    assert cliente.get("/").status_code == 302, "todavía no debería estar dentro"


def test_con_el_codigo_correcto_se_entra(cliente, jeanny_con_codigos):
    entrar(cliente, usuario="Jeanny")
    codigo = S.codigo_totp_ahora(jeanny_con_codigos)

    respuesta = cliente.post("/entrar", data={"csrf": csrf_de(cliente),
                                              "codigo": codigo})
    assert respuesta.status_code == 302
    assert cliente.get("/").status_code == 200


def test_un_codigo_inventado_no_abre(cliente, jeanny_con_codigos):
    entrar(cliente, usuario="Jeanny")

    respuesta = cliente.post("/entrar", data={"csrf": csrf_de(cliente),
                                              "codigo": "000000"})
    assert respuesta.status_code == 401
    assert cliente.get("/").status_code == 302


def test_el_paso_del_codigo_caduca(cliente, jeanny_con_codigos):
    entrar(cliente, usuario="Jeanny")
    with cliente.session_transaction() as sesion:
        sesion[S._PENDIENTE_HASTA] = time.time() - 1

    # Caducado el plazo, vuelve a pedir usuario y contraseña desde el principio.
    pagina = cliente.get("/entrar").get_data(as_text=True)
    assert "Código de tu app" not in pagina
    assert 'name="clave"' in pagina


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                   PROBAR CONTRASEÑAS SALE CARO                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_tras_varios_fallos_la_cuenta_se_bloquea(cliente):
    codigos = [entrar(cliente, clave=f"intento-{i}").status_code
               for i in range(S.INTENTOS_LIBRES + 2)]

    assert codigos[0] == 401, "los primeros intentos solo fallan"
    assert codigos[-1] == 429, "pasado el cupo, se bloquea"


def test_estando_bloqueado_ni_la_contrasena_buena_entra(cliente):
    for i in range(S.INTENTOS_LIBRES + 2):
        entrar(cliente, clave=f"intento-{i}")

    respuesta = entrar(cliente)                  # esta vez la correcta
    assert respuesta.status_code == 429
    assert cliente.get("/").status_code == 302


def test_el_bloqueo_crece_con_cada_tanda():
    for _ in range(S.INTENTOS_LIBRES + 1):
        S.anotar_fallo("usuario:Prueba")
    primera = S.segundos_de_bloqueo("usuario:Prueba")

    S.anotar_fallo("usuario:Prueba")
    assert S.segundos_de_bloqueo("usuario:Prueba") > primera


def test_el_bloqueo_tiene_tope():
    for _ in range(100):
        S.anotar_fallo("usuario:Prueba")
    assert S.segundos_de_bloqueo("usuario:Prueba") <= S.BLOQUEO_MAXIMO


def test_entrar_bien_borra_los_fallos_anteriores(cliente):
    for i in range(S.INTENTOS_LIBRES - 1):       # sin llegar al bloqueo
        entrar(cliente, clave=f"intento-{i}")

    assert entrar(cliente).status_code == 302
    assert S.segundos_de_bloqueo("usuario:Jose") == 0


def test_un_intento_fallido_avisa_al_grupo(cliente, monkeypatch):
    # El bloqueo frena; el aviso es el que hace que se enteren.
    avisos_enviados = []
    monkeypatch.setattr(S, "_avisar", avisos_enviados.append)

    for i in range(S.INTENTOS_LIBRES + 1):
        entrar(cliente, clave=f"intento-{i}")

    assert len(avisos_enviados) == 1, "un aviso por tanda, no uno por intento"
    assert "Intentos fallidos" in avisos_enviados[0]


def test_entrar_avisa_al_grupo(cliente, monkeypatch):
    avisos_enviados = []
    monkeypatch.setattr(S, "_avisar", avisos_enviados.append)

    entrar(cliente)
    assert len(avisos_enviados) == 1 and "Jose" in avisos_enviados[0]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                          LA SESIÓN Y SU COOKIE                            ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_la_sesion_caduca_por_inactividad(cliente_dentro):
    with cliente_dentro.session_transaction() as sesion:
        sesion[S._VISTO] = time.time() - (S.MINUTOS_INACTIVIDAD * 60 + 10)

    assert cliente_dentro.get("/").status_code == 302


def test_la_sesion_caduca_aunque_se_este_usando(cliente_dentro):
    # Tope absoluto: una pestaña abierta todo el día no vale de llave eterna.
    with cliente_dentro.session_transaction() as sesion:
        sesion[S._INICIO] = time.time() - (S.HORAS_SESION * 3600 + 10)
        sesion[S._VISTO] = time.time()

    assert cliente_dentro.get("/").status_code == 302


def test_la_actividad_renueva_la_sesion(cliente_dentro):
    with cliente_dentro.session_transaction() as sesion:
        sesion[S._VISTO] = time.time() - 120      # dos minutos parado

    assert cliente_dentro.get("/").status_code == 200
    with cliente_dentro.session_transaction() as sesion:
        assert time.time() - sesion[S._VISTO] < 5, "debió renovarse la marca"


def test_una_cookie_copiada_a_otro_navegador_no_sirve(cliente_dentro):
    galleta = cliente_dentro.get_cookie("sesion_jj").value

    otro = cliente_dentro.application.test_client()
    otro.environ_base["HTTP_USER_AGENT"] = "otro-navegador-distinto"
    otro.set_cookie("sesion_jj", galleta, domain="localhost")

    assert otro.get("/").status_code == 302


def test_la_cookie_no_la_puede_leer_el_javascript(cliente, app_mod):
    configuracion = app_mod.app.server.config
    assert configuracion["SESSION_COOKIE_HTTPONLY"] is True
    assert configuracion["SESSION_COOKIE_SAMESITE"] == "Lax"


def test_desde_un_dominio_real_la_cookie_va_marcada_solo_https(cliente):
    en_produccion = {"Host": "finanzas-jj.onrender.com",
                     "X-Forwarded-Proto": "https"}
    formulario = cliente.get("/entrar", headers=en_produccion)
    token = re.search(r'name="csrf" value="([^"]*)"',
                      formulario.get_data(as_text=True)).group(1)

    respuesta = cliente.post("/entrar", headers=en_produccion,
                             data={"csrf": token, "usuario": "Jose",
                                   "clave": CLAVE_DE_PRUEBA})

    assert respuesta.status_code == 302
    galleta = respuesta.headers["Set-Cookie"]
    assert "Secure" in galleta and "HttpOnly" in galleta


def test_en_localhost_la_cookie_no_exige_https(cliente):
    # Si se marcara igual, el navegador la tiraría en http://localhost y
    # parecería que la contraseña no funciona.
    respuesta = entrar(cliente)
    assert "Secure" not in respuesta.headers["Set-Cookie"]
    assert cliente.get("/").status_code == 200


def test_un_usuario_borrado_del_entorno_pierde_la_sesion(cliente_dentro,
                                                         monkeypatch):
    # Quitar a alguien de USUARIOS_APP debe echarlo, no solo impedirle entrar.
    monkeypatch.setattr(S, "USUARIOS", {"Jeanny": S.USUARIOS["Jeanny"]})
    assert cliente_dentro.get("/").status_code == 302


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       FORMULARIO Y REDIRECCIONES                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_token_csrf_no_se_entra(cliente):
    cliente.get("/entrar")                        # se crea la sesión del form
    respuesta = cliente.post("/entrar", data={"csrf": "robado",
                                              "usuario": "Jose",
                                              "clave": CLAVE_DE_PRUEBA})
    assert respuesta.status_code == 400
    assert cliente.get("/").status_code == 302


@pytest.mark.parametrize("destino, esperado", [
    ("/historial", "/historial"),
    ("https://sitio-falso.com", "/"),
    ("//sitio-falso.com", "/"),
    ("/\\sitio-falso.com", "/"),
    ("/algo\r\nSet-Cookie: x=y", "/"),
    (None, "/"),
])
def test_no_se_puede_usar_el_acceso_de_trampolin(destino, esperado):
    # Sin esto, un enlace a /entrar?siguiente=<sitio falso> llevaría a una copia
    # de la app justo después de teclear la contraseña.
    assert S.destino_seguro(destino) == esperado


def test_tras_entrar_se_vuelve_a_donde_se_iba(cliente):
    respuesta = cliente.post("/entrar", data={"csrf": csrf_de(cliente),
                                              "usuario": "Jose",
                                              "clave": CLAVE_DE_PRUEBA,
                                              "siguiente": "/?vista=historial"})
    assert respuesta.headers["Location"] == "/?vista=historial"


def test_la_pagina_de_acceso_no_carga_nada_de_la_app(cliente):
    """Es Flask puro: ni un recurso de Dash antes de saber quién llama."""
    pagina = cliente.get("/entrar").get_data(as_text=True)
    assert "_dash" not in pagina and "dash_renderer" not in pagina


def test_la_pagina_de_acceso_no_se_indexa(cliente):
    assert "noindex" in cliente.get("/entrar").get_data(as_text=True)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                     SI FALTA LA CONFIGURACIÓN, CERRADO                    ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_sin_contrasenas_configuradas_la_app_no_se_abre(cliente, monkeypatch):
    """
    Un despliegue a medio configurar se queda cerrado, nunca abierto: es la
    diferencia entre olvidarse de una variable y publicar los sueldos.
    """
    monkeypatch.setattr(S, "USUARIOS", {"Jose": {"clave": "", "totp": ""}})

    acceso = cliente.get("/entrar")
    assert acceso.status_code == 503
    assert "CLAVE_JOSE" in acceso.get_data(as_text=True)
    assert cliente.get("/").status_code == 302


def test_se_dice_exactamente_que_variable_falta(monkeypatch):
    monkeypatch.setattr(S, "USUARIOS", {"Jose": {"clave": "x", "totp": ""},
                                        "Jeanny": {"clave": "", "totp": ""}})
    assert S.problemas_de_configuracion() == [
        "Falta CLAVE_JEANNY (contraseña de Jeanny)."]


@pytest.mark.parametrize("nombre, esperado", [
    ("Jeanny", "JEANNY"), ("Jose", "JOSE"), ("José", "JOSE"),
    ("Ana María", "ANA_MARIA"),
])
def test_el_nombre_se_convierte_en_variable_de_entorno(nombre, esperado):
    assert S.sufijo_entorno(nombre) == esperado


def test_el_generador_de_credenciales_funciona_sin_flask(tmp_path):
    """
    `python seguridad.py` es el primer paso para poder abrir la app, así que no
    puede exigir instalar nada antes: tiene que correr con el Python de serie.

    La prueba bloquea Flask de verdad (no lo desinstala: se lo esconde al
    importador) y comprueba que el generador sigue haciendo su trabajo.
    """
    raiz = Path(__file__).resolve().parent.parent
    guion = tmp_path / "sin_flask.py"
    guion.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(raiz)!r})\n"
        "class Bloqueador:\n"
        "    def find_spec(self, nombre, ruta=None, destino=None):\n"
        "        if nombre == 'flask' or nombre.startswith('flask.'):\n"
        "            raise ImportError('flask escondido a propósito')\n"
        "sys.meta_path.insert(0, Bloqueador())\n"
        "import seguridad as S\n"
        "assert not S.HAY_FLASK\n"
        "clave = S.hash_clave('una contraseña larga')\n"
        "assert S.clave_correcta('una contraseña larga', clave)\n"
        "secreto = S.generar_secreto_totp()\n"
        "assert len(S.codigo_totp_ahora(secreto)) == 6\n"
        "assert S.uri_otpauth('Jose', secreto).startswith('otpauth://')\n"
        "print('bien')\n",
        encoding="utf-8")

    resultado = subprocess.run([sys.executable, str(guion)],
                               capture_output=True, text=True)

    assert resultado.returncode == 0, resultado.stderr
    assert "bien" in resultado.stdout


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                        CABECERAS DE SEGURIDAD                             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("cabecera, valor", [
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
])
def test_las_cabeceras_de_siempre_estan_puestas(cliente_dentro, cabecera, valor):
    assert cliente_dentro.get("/").headers[cabecera] == valor


def test_la_csp_prohibe_meter_la_app_en_un_iframe(cliente_dentro):
    csp = cliente_dentro.get("/").headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp


def test_los_datos_no_se_quedan_en_la_cache(cliente_dentro):
    # Un móvil prestado no puede enseñar los saldos con el botón «atrás».
    assert "no-store" in cliente_dentro.get("/").headers["Cache-Control"]


def test_los_ficheros_estaticos_si_se_cachean(cliente_dentro):
    respuesta = cliente_dentro.get("/assets/styles.css")
    assert respuesta.status_code == 200
    assert "no-store" not in respuesta.headers.get("Cache-Control", "")


def test_por_https_se_pide_no_volver_a_http(cliente_dentro):
    respuesta = cliente_dentro.get("/", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=31536000" in respuesta.headers["Strict-Transport-Security"]


def test_detras_del_proxy_el_http_se_convierte_en_https(cliente):
    respuesta = cliente.get("/salud", headers={"X-Forwarded-Proto": "http",
                                               "Host": "finanzas-jj.onrender.com"})
    assert respuesta.status_code == 308
    assert respuesta.headers["Location"].startswith("https://")


def test_en_local_no_se_redirige(cliente):
    # Sin proxy delante, http://localhost tiene que seguir funcionando.
    assert cliente.get("/salud").status_code == 200
