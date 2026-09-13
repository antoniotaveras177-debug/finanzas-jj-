"""Avisos inmediatos: Telegram al grupo y correo a la otra persona."""

import pytest

import avisos as A
import notificaciones as N
from conftest import dia_de_ciclo, DobleDB

FECHA = dia_de_ciclo(3)
RESPONSABLES = ["Jose", "Jeanny"]

TRANSACCION = {
    "Fecha": FECHA, "Responsable": "Jose", "Tipo": "Egreso",
    "Categoria": "Alimentación", "Subcategoria": "Supermercado",
    "Cuenta_Origen": "TC Qik", "Detalle": "Compra semanal", "Monto": 2450.75,
}


@pytest.fixture
def telegram(monkeypatch):
    """Configura Telegram y captura lo enviado, sin salir a la red."""
    monkeypatch.setattr(A, "TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(A, "TELEGRAM_CHAT_ID", "-1001234567890")
    enviados = []

    class RespuestaOK:
        status_code = 200
        def json(self): return {"ok": True}

    def post_falso(url, json=None, timeout=None):
        enviados.append({"url": url, "cuerpo": json})
        return RespuestaOK()

    monkeypatch.setattr(A.requests, "post", post_falso)
    # Los hilos complican las aserciones: aquí ejecutamos en el acto.
    monkeypatch.setattr(A, "_en_segundo_plano", lambda f, *a: f(*a))
    return enviados


# ── Redacción ────────────────────────────────────────────────────────────────

def test_el_mensaje_de_transaccion_lleva_lo_esencial():
    texto = A.mensaje_transaccion(TRANSACCION)
    for esperado in ["Egreso", "Alimentación", "2,450.75", "Jose",
                     "TC Qik", "Compra semanal"]:
        assert esperado in texto


def test_el_texto_del_usuario_se_escapa():
    # Va con parse_mode HTML: un '&' o un '<' sin escapar rompen el mensaje.
    texto = A.mensaje_transaccion({**TRANSACCION, "Detalle": "Pan & <b>queso</b>"})
    assert "Pan &amp; &lt;b&gt;queso&lt;/b&gt;" in texto


@pytest.mark.parametrize("estado, pendientes, esperado", [
    ("completo", [],          "Día cerrado"),
    ("completo", ["Jeanny"],  "Falta que valide"),
    ("faltan",   ["Jeanny"],  "faltan gastos"),
])
def test_el_mensaje_de_validacion_se_adapta(estado, pendientes, esperado):
    texto = A.mensaje_validacion(FECHA, "Jose", estado, pendientes)
    assert esperado in texto
    assert "Jose" in texto


# ── Envío ────────────────────────────────────────────────────────────────────

def test_la_transaccion_llega_al_grupo(telegram):
    A.notificar_transaccion(TRANSACCION)

    assert len(telegram) == 1
    cuerpo = telegram[0]["cuerpo"]
    assert cuerpo["chat_id"] == "-1001234567890"
    assert "2,450.75" in cuerpo["text"]


def test_sin_configurar_no_se_envia_nada(monkeypatch):
    monkeypatch.setattr(A, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(A, "TELEGRAM_CHAT_ID", "")
    monkeypatch.setattr(A, "_en_segundo_plano", lambda f, *a: f(*a))
    llamadas = []
    monkeypatch.setattr(A.requests, "post", lambda *a, **k: llamadas.append(1))

    A.notificar_transaccion(TRANSACCION)     # no debe reventar
    assert llamadas == []


@pytest.mark.parametrize("fallo", [
    Exception("red caída"),
    "http_400",
])
def test_un_fallo_de_telegram_no_propaga(monkeypatch, fallo):
    monkeypatch.setattr(A, "TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setattr(A, "TELEGRAM_CHAT_ID", "-100")
    monkeypatch.setattr(A, "_en_segundo_plano", lambda f, *a: f(*a))

    if fallo == "http_400":
        class Mala:
            status_code = 400
            text = ""
            def json(self): return {"description": "chat not found"}
        monkeypatch.setattr(A.requests, "post", lambda *a, **k: Mala())
    else:
        def revienta(*a, **k): raise fallo
        monkeypatch.setattr(A.requests, "post", revienta)

    # Lo importante: no lanza. La transacción ya está guardada.
    A.notificar_transaccion(TRANSACCION)
    assert A.enviar_telegram("hola") is False


# ── Validación: Telegram al grupo + correo solo al otro ──────────────────────

def test_la_validacion_avisa_al_grupo_y_escribe_solo_al_otro(
        telegram, monkeypatch):
    monkeypatch.setattr(N, "SMTP_USER", "a@b.com")
    monkeypatch.setattr(N, "SMTP_PASSWORD", "x")
    monkeypatch.setattr(N, "CORREOS_RAW", "Jose:jose@x.com,Jeanny:jeanny@y.com")
    correos = []
    monkeypatch.setattr(N, "_enviar",
                        lambda destino, *a: correos.append(destino))

    A.notificar_validacion(DobleDB(), FECHA, "Jose", "completo", RESPONSABLES)

    assert len(telegram) == 1                      # al grupo
    assert correos == ["jeanny@y.com"]             # solo al otro
    assert "jose@x.com" not in correos             # a él no: ya lo sabe


def test_un_fallo_de_correo_no_impide_el_aviso_al_grupo(telegram, monkeypatch):
    monkeypatch.setattr(N, "SMTP_USER", "a@b.com")
    monkeypatch.setattr(N, "SMTP_PASSWORD", "x")
    monkeypatch.setattr(N, "CORREOS_RAW", "Jose:jose@x.com,Jeanny:jeanny@y.com")

    def revienta(*a, **k): raise OSError("SMTP caído")
    monkeypatch.setattr(N, "_enviar", revienta)

    A.notificar_validacion(DobleDB(), FECHA, "Jose", "completo", RESPONSABLES)
    assert len(telegram) == 1


# ── Integración con la app ───────────────────────────────────────────────────

def test_guardar_una_transaccion_avisa_al_grupo(app_mod, db_doble, monkeypatch):
    enviados = []
    monkeypatch.setattr(app_mod.avisos, "notificar_transaccion", enviados.append)

    from tests.test_transacciones import SALIDAS_GUARDAR, estado_guardar
    cliente = app_mod.app.server.test_client()

    # Se ejercita por HTTP igual que el resto de callbacks.
    def clave(salidas):
        objetivo = [f"{i}.{p}" for i, p in salidas]
        for k in app_mod.app.callback_map:
            if [x.split("@")[0] for x in k.strip(".").split("...")] == objetivo:
                return k
        raise AssertionError(objetivo)

    cliente.post("/_dash-update-component", json={
        "output": clave(SALIDAS_GUARDAR),
        "outputs": [{"id": i, "property": p} for i, p in SALIDAS_GUARDAR],
        "inputs": [{"id": "btn-guardar", "property": "n_clicks", "value": 1}],
        "state": [{"id": i, "property": p, "value": v}
                  for i, p, v in estado_guardar()],
        "changedPropIds": ["btn-guardar.n_clicks"],
    })

    assert len(db_doble.insertadas) == 1
    assert len(enviados) == 1
    assert enviados[0]["Monto"] == 1500


def test_editar_no_avisa(app_mod, db_doble, monkeypatch):
    # Solo las altas son "transacción nueva"; una edición no lo es.
    enviados = []
    monkeypatch.setattr(app_mod.avisos, "notificar_transaccion", enviados.append)

    from tests.test_transacciones import SALIDAS_GUARDAR, estado_guardar
    cliente = app_mod.app.server.test_client()

    def clave(salidas):
        objetivo = [f"{i}.{p}" for i, p in salidas]
        for k in app_mod.app.callback_map:
            if [x.split("@")[0] for x in k.strip(".").split("...")] == objetivo:
                return k
        raise AssertionError(objetivo)

    cliente.post("/_dash-update-component", json={
        "output": clave(SALIDAS_GUARDAR),
        "outputs": [{"id": i, "property": p} for i, p in SALIDAS_GUARDAR],
        "inputs": [{"id": "btn-guardar", "property": "n_clicks", "value": 1}],
        "state": [{"id": i, "property": p, "value": v}
                  for i, p, v in estado_guardar(id_edicion="TX-1")],
        "changedPropIds": ["btn-guardar.n_clicks"],
    })

    assert len(db_doble.actualizadas) == 1
    assert enviados == []


def test_si_el_aviso_revienta_la_transaccion_igual_se_guarda(
        app_mod, db_doble, monkeypatch):
    """Lo más importante de todo el módulo: el dato manda, el aviso no."""
    def revienta(datos): raise RuntimeError("Telegram inalcanzable")
    monkeypatch.setattr(app_mod.avisos, "notificar_transaccion", revienta)

    from tests.test_transacciones import SALIDAS_GUARDAR, estado_guardar
    cliente = app_mod.app.server.test_client()

    def clave(salidas):
        objetivo = [f"{i}.{p}" for i, p in salidas]
        for k in app_mod.app.callback_map:
            if [x.split("@")[0] for x in k.strip(".").split("...")] == objetivo:
                return k
        raise AssertionError(objetivo)

    r = cliente.post("/_dash-update-component", json={
        "output": clave(SALIDAS_GUARDAR),
        "outputs": [{"id": i, "property": p} for i, p in SALIDAS_GUARDAR],
        "inputs": [{"id": "btn-guardar", "property": "n_clicks", "value": 1}],
        "state": [{"id": i, "property": p, "value": v}
                  for i, p, v in estado_guardar()],
        "changedPropIds": ["btn-guardar.n_clicks"],
    })

    assert len(db_doble.insertadas) == 1, "la transacción debe guardarse igual"
    assert r.status_code == 200
