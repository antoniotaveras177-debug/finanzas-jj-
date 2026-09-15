"""Alerta diaria: resumen, correo, enlaces firmados y endpoints."""

import pytest

import app as APP
import notificaciones as N

_enviar_real = N._enviar
from conftest import (DobleDB, abrir_sesion_en, dia_de_ciclo, nuevo_cliente,
                      textos)

AYER = dia_de_ciclo(5)          # un día cualquiera dentro del ciclo en curso
OTRO_DIA = dia_de_ciclo(2)

MOVIMIENTOS = [
    {"ID_Tx": "TX-1", "Fecha": AYER, "Responsable": "Jose", "Tipo": "Egreso",
     "Categoria": "Alimentación", "Subcategoria": "Supermercado",
     "Cuenta_Origen": "TC Qik", "Detalle": "Compra semanal", "Monto": 2450.75},
    {"ID_Tx": "TX-2", "Fecha": AYER, "Responsable": "Jeanny", "Tipo": "Egreso",
     "Categoria": "Transporte", "Subcategoria": "Gasolina",
     "Cuenta_Origen": "TC Qik", "Detalle": "", "Monto": 1200.0},
    {"ID_Tx": "TX-3", "Fecha": OTRO_DIA, "Responsable": "Jose", "Tipo": "Egreso",
     "Categoria": "Hogar", "Subcategoria": "", "Cuenta_Origen": "Compartida",
     "Detalle": "De otro día", "Monto": 999.0},
]


@pytest.fixture
def db():
    return DobleDB(transacciones=MOVIMIENTOS)


@pytest.fixture
def correo_configurado(monkeypatch):
    """Configura el envío y sustituye el SMTP por un buzón en memoria."""
    monkeypatch.setattr(N, "SMTP_USER", "remitente@gmail.com")
    monkeypatch.setattr(N, "SMTP_PASSWORD", "clave-de-aplicacion")
    monkeypatch.setattr(N, "CORREOS_RAW", "Jose:jose@x.com,Jeanny:jeanny@y.com")
    monkeypatch.setattr(N, "APP_URL", "https://finanzas-jj-tt.onrender.com")
    monkeypatch.setattr(N, "SECRETO_VALIDACION", "secreto-de-prueba")
    buzon = []
    monkeypatch.setattr(N, "_enviar",
                        lambda destino, asunto, texto, html: buzon.append(destino))
    return buzon


# ── Resumen del día ──────────────────────────────────────────────────────────

def test_el_resumen_solo_incluye_el_dia_pedido(db):
    resumen = N.resumen_del_dia(db, AYER)
    assert len(resumen["movimientos"]) == 2
    assert resumen["egresos"] == 3650.75
    assert list(resumen["por_categoria"]) == ["Alimentación", "Transporte"]


# ── Firmas de los enlaces ────────────────────────────────────────────────────

@pytest.mark.parametrize("fecha, quien, valida", [
    (AYER, "Jose", True),
    (AYER, "Jeanny", False),       # firma de otra persona
    (OTRO_DIA, "Jose", False),     # firma de otro día
])
def test_la_firma_solo_vale_para_su_par(monkeypatch, fecha, quien, valida):
    monkeypatch.setattr(N, "SECRETO_VALIDACION", "secreto-de-prueba")
    firma = N.firmar(AYER, "Jose")
    assert N.firma_valida(fecha, quien, firma) is valida


@pytest.mark.parametrize("firma", ["", None, "inventada", "0" * 32])
def test_una_firma_falsa_se_rechaza(monkeypatch, firma):
    monkeypatch.setattr(N, "SECRETO_VALIDACION", "secreto-de-prueba")
    assert not N.firma_valida(AYER, "Jose", firma)


# ── Contenido del correo ─────────────────────────────────────────────────────

def test_el_correo_lista_lo_del_dia_y_nada_mas(db, correo_configurado):
    html = N.cuerpo_html(N.resumen_del_dia(db, AYER), "Jose")
    assert "Compra semanal" in html and "Gasolina" in html
    assert "De otro día" not in html
    assert "3,650.75" in html
    assert N.enlace_validacion(AYER, "Jose") in html


def test_hay_version_en_texto_plano(db, correo_configurado):
    texto = N.cuerpo_texto(N.resumen_del_dia(db, AYER), "Jose")
    assert "Compra semanal" in texto and "Sí, está completo" in texto


def test_un_dia_sin_movimientos_lo_dice(correo_configurado):
    resumen = N.resumen_del_dia(DobleDB(), AYER)
    assert "No se registró ningún movimiento" in N.cuerpo_html(resumen, "Jose")


# ── Envío ────────────────────────────────────────────────────────────────────

def test_sin_configuracion_no_se_intenta_enviar(db, monkeypatch):
    monkeypatch.setattr(N, "SMTP_USER", "")
    monkeypatch.setattr(N, "SMTP_PASSWORD", "")
    monkeypatch.setattr(N, "CORREOS_RAW", "")

    resultado = N.enviar_alertas_diarias(db, AYER)
    assert not resultado["ok"] and "SMTP_USER" in resultado["error"]


def test_se_escribe_a_ambos(db, correo_configurado):
    resultado = N.enviar_alertas_diarias(db, AYER)
    assert sorted(resultado["enviados"]) == ["Jeanny", "Jose"]


def test_a_quien_ya_valido_no_se_le_insiste(correo_configurado):
    db = DobleDB(transacciones=MOVIMIENTOS, validaciones=[
        {"Fecha": AYER, "Responsable": "Jose", "Estado": "completo",
         "Comentario": "", "Timestamp": ""}])
    resultado = N.enviar_alertas_diarias(db, AYER)
    assert resultado["enviados"] == ["Jeanny"]


def test_si_falla_un_correo_se_sigue_con_el_otro(db, correo_configurado, monkeypatch):
    def falla_solo_jose(destino, asunto, texto, html):
        if "jose" in destino:
            raise OSError("conexión rechazada")

    monkeypatch.setattr(N, "_enviar", falla_solo_jose)
    resultado = N.enviar_alertas_diarias(db, AYER)

    assert resultado["enviados"] == ["Jeanny"]
    assert len(resultado["fallidos"]) == 1
    assert not resultado["ok"]


# ── Endpoints HTTP ───────────────────────────────────────────────────────────

@pytest.fixture
def cliente(app_mod, db_doble):
    db_doble.transacciones = MOVIMIENTOS
    return nuevo_cliente(app_mod)


def test_el_endpoint_del_cron_queda_deshabilitado_sin_token(cliente, monkeypatch):
    # Mejor 503 que quedar abierto por descuido.
    monkeypatch.setattr(N, "TOKEN_TAREAS", "")
    assert cliente.get("/tareas/alerta-diaria").status_code == 503


@pytest.mark.parametrize("url, codigo", [
    ("/tareas/alerta-diaria", 403),
    ("/tareas/alerta-diaria?token=incorrecto", 403),
])
def test_el_endpoint_del_cron_exige_el_token(cliente, monkeypatch, url, codigo):
    monkeypatch.setattr(N, "TOKEN_TAREAS", "supersecreto")
    assert cliente.get(url).status_code == codigo


def test_con_el_token_correcto_se_envia(cliente, correo_configurado, monkeypatch):
    monkeypatch.setattr(N, "TOKEN_TAREAS", "supersecreto")
    respuesta = cliente.get(f"/tareas/alerta-diaria?token=supersecreto&fecha={AYER}")

    assert respuesta.status_code == 200
    assert respuesta.get_json()["ok"] is True


def test_el_enlace_del_correo_valida_en_un_clic(cliente, db_doble, correo_configurado):
    firma = N.firmar(AYER, "Jeanny")
    respuesta = cliente.get(f"/validar?f={AYER}&r=Jeanny&t={firma}")

    assert respuesta.status_code == 200
    assert db_doble.validaciones_guardadas == [(AYER, "Jeanny", "completo")]


def test_no_se_puede_validar_en_nombre_de_otro(cliente, db_doble, correo_configurado):
    firma_de_jeanny = N.firmar(AYER, "Jeanny")
    respuesta = cliente.get(f"/validar?f={AYER}&r=Jose&t={firma_de_jeanny}")

    assert respuesta.status_code == 403
    assert db_doble.validaciones_guardadas == []


# ── Tarjeta del dashboard ────────────────────────────────────────────────────

def test_la_tarjeta_muestra_lo_de_ayer_y_quien_valido(app_mod, db_doble):
    etiqueta, resumen, controles = app_mod.mostrar_resumen_validacion(MOVIMIENTOS, [])
    texto = textos(resumen)
    assert "Ambos deben validar" in texto
    assert app_mod.fecha_es(app_mod.fecha_a_validar()) in etiqueta
    assert controles == {}, "sin validar, los botones siguen a la vista"


def _validacion(responsable, estado="completo", hora="21:35:02"):
    """Una fila de Validaciones_Diarias del día que toca validar hoy."""
    dia = APP.fecha_a_validar()
    return {"Fecha": dia, "Responsable": responsable, "Estado": estado,
            "Comentario": "", "Timestamp": f"{dia} {hora}"}


def test_con_los_dos_validados_desaparecen_los_botones(app_mod, db_doble):
    """
    Validado el día por ambos, los botones sobran: dejarlos solo invita a
    validar dos veces lo mismo. En su lugar se dice quién cerró el día y cuándo.
    """
    validaciones = [_validacion("Jose", hora="20:10:00"),
                    _validacion("Jeanny", hora="21:35:02")]

    _, resumen, controles = app_mod.mostrar_resumen_validacion(MOVIMIENTOS,
                                                               validaciones)
    texto = textos(resumen)

    assert controles == {"display": "none"}
    assert "Día cerrado" in texto
    assert "Jose confirmó a las 20:10" in texto
    assert "Jeanny confirmó a las 21:35" in texto
    assert "Ambos deben validar" not in texto


@pytest.mark.parametrize("validaciones, por_que", [
    ([], "sin validar nadie"),
    ([_validacion("Jose")], "falta Jeanny"),
    ([_validacion("Jose"), _validacion("Jeanny", estado="faltan")],
     "Jeanny dijo que faltaban gastos"),
])
def test_los_botones_siguen_mientras_falte_alguien(app_mod, db_doble,
                                                   validaciones, por_que):
    _, _, controles = app_mod.mostrar_resumen_validacion(MOVIMIENTOS, validaciones)
    assert controles == {}, f"deberían verse: {por_que}"


def test_el_dia_se_cierra_aunque_no_hubiera_movimientos(app_mod, db_doble):
    # Un día sin gastos también se valida, y también se cierra.
    validaciones = [_validacion("Jose"), _validacion("Jeanny")]
    _, resumen, controles = app_mod.mostrar_resumen_validacion([], validaciones)

    assert controles == {"display": "none"}
    assert "Día cerrado" in textos(resumen)


@pytest.mark.parametrize("boton, estado, color", [
    ("btn-validar-ok", "completo", "success"),
    ("btn-validar-faltan", "faltan", "warning"),
])
def test_se_puede_validar_desde_la_app(llamar, db_doble, boton, estado, color):
    salidas = [("alerta-validacion", "children"), ("alerta-validacion", "color"),
               ("alerta-validacion", "is_open"), ("intervalo-refresh", "n_intervals")]
    respuesta = llamar(
        salidas,
        [("btn-validar-ok", "n_clicks", 1 if boton == "btn-validar-ok" else 0),
         ("btn-validar-faltan", "n_clicks", 1 if boton == "btn-validar-faltan" else 0)],
        [("inp-validador", "value", "Jose"), ("intervalo-refresh", "n_intervals", 3)],
        [f"{boton}.n_clicks"],
    )
    assert respuesta["alerta-validacion"]["color"] == color
    assert db_doble.validaciones_guardadas[0][2] == estado


# ── Compatibilidad de puertos SMTP ───────────────────────────────────────────

@pytest.mark.parametrize("puerto, clase_esperada, usa_starttls", [
    (587, "SMTP", True),       # TLS explícito: Gmail, SendGrid, Resend
    (2525, "SMTP", True),      # alternativo cuando el 587 está bloqueado
    (465, "SMTP_SSL", False),  # TLS implícito: Brevo, Mailjet
])
def test_se_usa_el_modo_TLS_que_toca_segun_el_puerto(
        monkeypatch, correo_configurado, puerto, clase_esperada, usa_starttls):
    # El 465 no admite starttls: hay que abrir la conexión ya cifrada.
    registro = {"clase": None, "starttls": False}

    class ServidorFalso:
        def __init__(self, host, port, timeout=None, context=None):
            registro["clase"] = type(self).__name__
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): registro["starttls"] = True
        def login(self, u, p): pass
        def send_message(self, msg): pass

    class SMTP(ServidorFalso): pass
    class SMTP_SSL(ServidorFalso): pass

    monkeypatch.setattr(N, "SMTP_PORT", puerto)
    monkeypatch.setattr(N.smtplib, "SMTP", SMTP)
    monkeypatch.setattr(N.smtplib, "SMTP_SSL", SMTP_SSL)
    # correo_configurado sustituye _enviar; aquí probamos el real.
    _enviar_real("destino@x.com", "asunto", "texto", "<p>html</p>")

    assert registro["clase"] == clase_esperada
    assert registro["starttls"] is usa_starttls


def test_la_contrasena_de_aplicacion_admite_espacios(monkeypatch):
    # Google las muestra como "abcd efgh ijkl mnop"; pegadas con espacios el
    # login de Gmail falla, y el error que devuelve no lo explica.
    monkeypatch.setenv("SMTP_PASSWORD", "abcd efgh ijkl mnop")
    import importlib
    recargado = importlib.reload(N)
    try:
        assert recargado.SMTP_PASSWORD == "abcdefghijklmnop"
    finally:
        monkeypatch.delenv("SMTP_PASSWORD", raising=False)
        importlib.reload(N)


# ── Diagnóstico de errores SMTP ──────────────────────────────────────────────

@pytest.mark.parametrize("excepcion, fragmento", [
    (__import__("smtplib").SMTPAuthenticationError(535, b"bad"), "credenciales"),
    (TimeoutError("timed out"),          "puertos SMTP salientes"),
    (ConnectionRefusedError("refused"),  "conexión rechazada"),
    (OSError("Network unreachable"),     "puerto SMTP bloqueado"),
])
def test_el_error_smtp_explica_la_causa(db, correo_configurado, monkeypatch,
                                        excepcion, fragmento):
    """"OSError" a secas no distingue un puerto bloqueado de una contraseña
    incorrecta, y cada uno se arregla de forma distinta."""
    def revienta(*a, **k):
        raise excepcion

    monkeypatch.setattr(N, "_enviar", revienta)
    resultado = N.enviar_alertas_diarias(db, AYER)

    assert not resultado["ok"]
    assert any(fragmento in f for f in resultado["fallidos"]), resultado["fallidos"]


# ── Envío por HTTPS (alojamientos que bloquean SMTP) ─────────────────────────

@pytest.fixture
def brevo(monkeypatch):
    """Configura el envío por HTTPS y captura las peticiones."""
    monkeypatch.setattr(N, "BREVO_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(N, "REMITENTE_CORREO", "finanzas@jj.com")
    monkeypatch.setattr(N, "CORREOS_RAW", "Jose:jose@x.com,Jeanny:jeanny@y.com")
    peticiones = []

    class RespuestaOK:
        status_code = 201
        def json(self): return {"messageId": "<abc>"}

    def post_falso(url, headers=None, json=None, timeout=None):
        peticiones.append({"url": url, "headers": headers, "cuerpo": json})
        return RespuestaOK()

    monkeypatch.setattr(N.requests, "post", post_falso)
    return peticiones


def test_con_clave_de_brevo_se_envia_por_https(db, brevo):
    # Render bloquea los puertos SMTP salientes; el 443 nunca se bloquea.
    resultado = N.enviar_alertas_diarias(db, AYER)

    assert resultado["ok"]
    assert sorted(resultado["enviados"]) == ["Jeanny", "Jose"]
    assert len(brevo) == 2
    assert brevo[0]["url"].startswith("https://api.brevo.com")
    assert brevo[0]["headers"]["api-key"] == "clave-de-prueba"
    assert brevo[0]["cuerpo"]["sender"]["email"] == "finanzas@jj.com"
    assert "htmlContent" in brevo[0]["cuerpo"]
    assert "textContent" in brevo[0]["cuerpo"]


def test_sin_clave_de_brevo_se_sigue_usando_smtp(monkeypatch):
    monkeypatch.setattr(N, "BREVO_API_KEY", "")
    assert N.via_http() is False


def test_un_error_de_brevo_explica_la_causa(db, brevo, monkeypatch):
    class Mala:
        status_code = 401
        text = ""
        def json(self): return {"message": "Key not found"}

    monkeypatch.setattr(N.requests, "post", lambda *a, **k: Mala())
    resultado = N.enviar_alertas_diarias(db, AYER)

    assert not resultado["ok"]
    assert any("401" in f and "Key not found" in f for f in resultado["fallidos"])


def test_por_https_no_hace_falta_contrasena_smtp(monkeypatch):
    monkeypatch.setattr(N, "BREVO_API_KEY", "clave")
    monkeypatch.setattr(N, "REMITENTE_CORREO", "a@b.com")
    monkeypatch.setattr(N, "SMTP_USER", "")
    monkeypatch.setattr(N, "SMTP_PASSWORD", "")
    monkeypatch.setattr(N, "CORREOS_RAW", "Jose:jose@x.com")

    ok, motivo = N.configurado()
    assert ok, motivo


# ── Latido para mantener el servicio despierto ───────────────────────────────

def test_el_latido_responde_sin_token(cliente):
    # Lo llama un cron externo cada pocos minutos: no debe exigir credenciales.
    r = cliente.get("/salud")

    assert r.status_code == 200
    assert r.get_json()["ok"] is True


def test_el_latido_es_ligero_y_no_filtra_configuracion(cliente):
    r = cliente.get("/salud")
    cuerpo = r.get_data(as_text=True)

    # Se llama cada diez minutos: debe ser diminuto comparado con la página.
    assert len(cuerpo) < 300, f"demasiado grande: {len(cuerpo)} bytes"
    for secreto in ("token", "smtp", "password", "api", "key", "chat_id"):
        assert secreto not in cuerpo.lower()


def test_el_latido_es_mucho_mas_barato_que_la_portada(cliente):
    # La portada solo existe con sesión: sin ella, "/" es una redirección al
    # acceso, que ya es diminuta y no valdría para comparar.
    abrir_sesion_en(cliente)
    latido = len(cliente.get("/salud").get_data())
    portada = len(cliente.get("/").get_data())
    assert latido * 10 < portada, f"latido {latido} B vs portada {portada} B"
