"""
El alta de un cliente nuevo: personalización y aprovisionamiento.

Lo que se comprueba aquí no es que la app funcione, sino que **se puede
entregar a otra pareja sin tocar el código**: que la marca, la moneda, las
categorías y quién registra gastos salen del entorno, y que el script de alta
no deja escapar una contraseña ni da por hecho nada de Jose y Jeanny.
"""

import importlib
import json
import stat

import pytest

import aprovisionar as A
import marca as M
import seguridad as S


def recargar_marca(monkeypatch, **variables):
    """`marca` lee el entorno al importarse; para probarlo hay que recargarlo."""
    for clave, valor in variables.items():
        if valor is None:
            monkeypatch.delenv(clave, raising=False)
        else:
            monkeypatch.setenv(clave, valor)
    return importlib.reload(M)


@pytest.fixture(autouse=True)
def marca_limpia():
    """Devuelve `marca` a su estado de siempre al acabar cada prueba."""
    yield
    importlib.reload(M)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                  LO QUE CAMBIA DE UN CLIENTE A OTRO                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_la_marca_sale_del_entorno(monkeypatch):
    m = recargar_marca(monkeypatch, NOMBRE_APP="Finanzas Pérez",
                       TITULARES_APP="Ana & Luis")
    assert m.NOMBRE_APP == "Finanzas Pérez"
    assert m.ETIQUETA_PIE == "Finanzas Pérez — Ana & Luis"


def test_sin_titulares_el_pie_es_solo_el_nombre(monkeypatch):
    m = recargar_marca(monkeypatch, NOMBRE_APP="Finanzas Pérez",
                       TITULARES_APP="")
    assert m.ETIQUETA_PIE == "Finanzas Pérez"


def test_la_marca_por_defecto_sigue_siendo_la_de_siempre(monkeypatch):
    """Una instancia que no configure nada no debe notar el cambio."""
    m = recargar_marca(monkeypatch, NOMBRE_APP=None, TITULARES_APP=None,
                       MONEDA=None, CATEGORIAS_JSON=None)
    assert m.NOMBRE_APP == "Finanzas JJ"
    assert m.moneda(1234.5) == "RD$ 1,234.50"
    assert "Diezmo" in m.CATEGORIAS["Egreso"]


def test_la_moneda_se_puede_cambiar(monkeypatch):
    m = recargar_marca(monkeypatch, MONEDA="US$")
    assert m.moneda(1234.5) == "US$ 1,234.50"
    assert m.moneda(0) == "US$ 0.00"


@pytest.mark.parametrize("basura", [None, "", "texto", [], {}])
def test_la_moneda_no_se_rompe_con_un_valor_raro(basura):
    """Una celda vacía en la hoja no puede tumbar el dashboard."""
    assert M.moneda(basura).endswith("0.00")


def test_quien_registra_gastos_sale_de_usuarios_app(monkeypatch):
    """El desplegable y la lista de quien entra tienen que ser la misma."""
    m = recargar_marca(monkeypatch, USUARIOS_APP="Ana,Luis")
    assert m.responsables() == ["Ana", "Luis"]


def test_usuarios_app_vacio_no_deja_la_lista_vacia(monkeypatch):
    """Sin nadie en la lista, el formulario se quedaría sin opciones."""
    m = recargar_marca(monkeypatch, USUARIOS_APP="  ,  ")
    assert m.responsables() == ["Jose", "Jeanny"]


def test_las_categorias_se_pueden_personalizar(monkeypatch):
    propias = {"Ingreso": ["Sueldo"], "Egreso": ["Casa", "Colegio"],
               "Transferencia": ["Pago TC"]}
    m = recargar_marca(monkeypatch, CATEGORIAS_JSON=json.dumps(propias))
    assert m.CATEGORIAS == propias
    assert "Diezmo" not in m.CATEGORIAS["Egreso"]


@pytest.mark.parametrize("malo", [
    "{roto",                                   # no es JSON
    '["Ingreso", "Egreso"]',                   # es lista, no objeto
    '{"Ingreso": []}',                         # listas vacías
    '{"Ingreso": ["Sueldo"]}',                 # le faltan tipos
])
def test_unas_categorias_mal_puestas_no_impiden_arrancar(monkeypatch, malo):
    """Equivocarse en una variable no puede dejar al cliente sin app."""
    m = recargar_marca(monkeypatch, CATEGORIAS_JSON=malo)
    for tipo in ("Ingreso", "Egreso", "Transferencia"):
        assert m.CATEGORIAS[tipo], f"'{tipo}' quedó sin categorías"


def test_el_tema_inicial_sale_del_entorno(monkeypatch):
    """El cliente estrena su app en su color, no en el rosa de serie."""
    recargar_marca(monkeypatch, TEMA_INICIAL="verde")
    import temas
    assert importlib.reload(temas).TEMA_POR_DEFECTO == "verde"
    monkeypatch.delenv("TEMA_INICIAL", raising=False)
    importlib.reload(M)
    importlib.reload(temas)


def test_un_tema_inventado_no_deja_la_app_sin_colores(monkeypatch):
    """Un tema que no existe no tiene variables CSS: la app saldría en blanco."""
    recargar_marca(monkeypatch, TEMA_INICIAL="no-existe")
    import temas
    recargado = importlib.reload(temas)
    assert recargado.TEMA_POR_DEFECTO in recargado.TEMAS
    monkeypatch.delenv("TEMA_INICIAL", raising=False)
    importlib.reload(M)
    importlib.reload(temas)


@pytest.mark.parametrize("nombres,esperado", [
    (["Ana"], "Ana"),
    (["Ana", "Luis"], "Ana y Luis"),
    (["Ana", "Luis", "Eva"], "Ana, Luis y Eva"),
    ([], ""),
])
def test_los_nombres_se_unen_como_en_castellano(nombres, esperado):
    assert M.lista_natural(nombres) == esperado


def test_la_pista_del_acceso_nombra_a_quien_entra(monkeypatch):
    monkeypatch.setattr(S, "USUARIOS_APP", "Ana,Luis")
    assert S._pista_acceso() == "Solo Ana y Luis tienen acceso a esta página."


def test_con_mucha_gente_la_pista_se_vuelve_genérica(monkeypatch):
    monkeypatch.setattr(S, "USUARIOS_APP", "Ana,Luis,Eva,Pedro,Marta")
    assert S._pista_acceso() == "Esta página es privada."


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                        GENERACIÓN DE CREDENCIALES                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def test_las_credenciales_generadas_sirven_para_entrar():
    """La prueba que de verdad importa: el hash valida la contraseña dada."""
    cred = S.credenciales(["Ana", "Luis"])
    for u in cred["usuarios"]:
        guardado = cred["entorno"][f"CLAVE_{u['sufijo']}"]
        assert S.clave_correcta(u["clave"], guardado)
        assert not S.clave_correcta(u["clave"] + "x", guardado)


def test_el_segundo_factor_generado_es_valido():
    cred = S.credenciales(["Ana"])
    u = cred["usuarios"][0]
    assert S.codigo_totp_ahora(u["totp"]) == u["codigo_ahora"]


def test_cada_alta_genera_secretos_distintos():
    """Dos clientes no pueden compartir el secreto de sesión ni las claves."""
    a, b = S.credenciales(["Ana"]), S.credenciales(["Ana"])
    assert a["entorno"]["SECRETO_SESION"] != b["entorno"]["SECRETO_SESION"]
    assert a["usuarios"][0]["clave"] != b["usuarios"][0]["clave"]
    assert a["usuarios"][0]["totp"] != b["usuarios"][0]["totp"]


def test_las_contrasenas_generadas_cumplen_el_minimo_de_la_app():
    """La app exige 12 caracteres; generar una más corta la dejaría fuera."""
    for u in S.credenciales(["Ana", "Luis"])["usuarios"]:
        assert len(u["clave"]) >= 12


def test_la_contrasena_generada_se_puede_dictar():
    """Sin caracteres que se confundan al leerlos en voz alta."""
    clave = S.generar_clave_legible()
    assert not (set(clave) & set("lO01I"))


def test_el_emisor_del_segundo_factor_se_puede_forzar():
    """El alta corre con la marca de la plataforma, no con la del cliente."""
    cred = S.credenciales(["Ana"], emisor="Finanzas Pérez")
    assert "Finanzas%20P%C3%A9rez" in cred["usuarios"][0]["otpauth"]


def test_sin_segundo_factor_no_se_genera_totp():
    cred = S.credenciales(["Ana"], con_totp=False)
    assert "TOTP_ANA" not in cred["entorno"]
    assert "totp" not in cred["usuarios"][0]


def test_se_puede_fijar_una_contrasena_concreta():
    cred = S.credenciales(["Ana"], claves={"Ana": "contrasena-elegida-larga"})
    u = cred["usuarios"][0]
    assert u["clave"] == "contrasena-elegida-larga"
    assert u["generada"] is False


@pytest.mark.parametrize("nombres,claves,trozo", [
    ([], None, "al menos un usuario"),
    (["Ana", "ana"], None, "repetidos"),
    # 'Ana-Luz' y 'Ana Luz' dan los dos CLAVE_ANA_LUZ: una pisaría a la otra.
    (["Ana-Luz", "Ana Luz"], None, "comparten la variable"),
    (["Ana"], {"Ana": "corta"}, "12 o más"),
])
def test_un_alta_imposible_falla_antes_de_generar_nada(nombres, claves, trozo):
    with pytest.raises(ValueError, match=trozo):
        S.credenciales(nombres, claves=claves)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            LA FICHA DEL CLIENTE                           ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def ficha_valida(**cambios) -> dict:
    base = json.loads(json.dumps(A.FICHA_EJEMPLO))
    base.update(cambios)
    return base


def test_la_ficha_de_ejemplo_es_valida():
    """Lo que imprime --ficha-ejemplo tiene que pasar la validación."""
    assert A.validar_ficha(A.FICHA_EJEMPLO)["slug"] == "perez"


def test_el_slug_se_deduce_del_nombre_si_no_se_pone():
    f = A.validar_ficha(ficha_valida(slug="", cliente="Familia Pérez"))
    assert f["slug"] == "familia-perez"


def test_los_titulares_se_deducen_de_los_usuarios():
    f = A.validar_ficha(ficha_valida(titulares=""))
    assert f["titulares"] == "Ana & Luis"


@pytest.mark.parametrize("cambios,trozo", [
    ({"cliente": ""}, "falta 'cliente'"),
    ({"usuarios": []}, "falta 'usuarios'"),
    ({"correos": {"Ana": "ana@ejemplo.com"}}, "falta el correo de 'Luis'"),
    ({"correos": {"Ana": "no-es-correo", "Luis": "l@e.com"}}, "no parece válido"),
    ({"dia_inicio_ciclo": 31}, "entre 1 y 28"),
    ({"dia_inicio_ciclo": 0}, "entre 1 y 28"),
    ({"dia_inicio_ciclo": "catorce"}, "tiene que ser un número"),
    ({"cuentas": [{"nombre": "Caja", "tipo": "Efectivo"}]}, "la app\nno ofrece"),
    ({"cuentas": [{"nombre": "", "tipo": "Cuenta de Ahorro"}]}, "sin 'nombre'"),
    ({"categorias": {"Ingreso": ["Sueldo"]}}, "no trae una lista para 'Egreso'"),
    ({"categorias": ["Ingreso"]}, "debe ser un objeto"),
])
def test_una_ficha_incompleta_se_rechaza(cambios, trozo):
    """Mejor fallar aquí que a medio alta, con una hoja huérfana en Google."""
    with pytest.raises(ValueError) as e:
        A.validar_ficha(ficha_valida(**cambios))
    assert trozo.replace("\n", " ") in str(e.value).replace("\n", " ")


def test_un_tema_que_no_existe_se_rechaza_en_la_ficha():
    with pytest.raises(ValueError, match="no existe"):
        A.validar_ficha(ficha_valida(tema="morado"))


def test_el_tema_elegido_acaba_en_el_env():
    ficha = A.validar_ficha(ficha_valida(tema="cielo"))
    cred = S.credenciales(ficha["usuarios"])
    hoja = A.preparar_hoja(ficha, simular=True)
    assert "TEMA_INICIAL=cielo" in A.construir_env(ficha, cred, hoja)


def test_sin_tema_el_env_no_lo_menciona():
    """Así la instancia usa el de serie en lugar de uno escrito a medias."""
    ficha = A.validar_ficha(ficha_valida(tema=""))
    cred = S.credenciales(ficha["usuarios"])
    hoja = A.preparar_hoja(ficha, simular=True)
    assert "TEMA_INICIAL" not in A.construir_env(ficha, cred, hoja)


def test_el_dia_del_ciclo_por_defecto_es_el_14():
    f = ficha_valida()
    del f["dia_inicio_ciclo"]
    assert A.validar_ficha(f)["dia_inicio_ciclo"] == 14


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         EL .ENV QUE SE GENERA                             ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.mark.parametrize("valor,esperado", [
    ("simple", "simple"),
    ("Finanzas Pérez", '"Finanzas Pérez"'),      # espacios
    ("Ana & Luis", '"Ana & Luis"'),              # metacaracteres del shell
    ("RD$", '"RD$"'),                            # el $ interpolaría
    ('{"a": 1}', "'{\"a\": 1}'"),                # JSON: comilla simple
    ("", '""'),
])
def test_los_valores_se_comillan_cuando_hace_falta(valor, esperado):
    assert A._valor_env(valor) == esperado


def _env_de_prueba():
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    cred = S.credenciales(ficha["usuarios"], emisor=ficha["nombre_app"])
    hoja = A.preparar_hoja(ficha, simular=True)
    return ficha, cred, A.construir_env(ficha, cred, hoja)


def test_el_env_nunca_lleva_la_contrasena_en_claro():
    """Si se filtra el .env, las contraseñas no van dentro. Es la regla."""
    _, cred, texto = _env_de_prueba()
    for u in cred["usuarios"]:
        assert u["clave"] not in texto


def test_el_env_lleva_todo_lo_que_la_app_exige_para_abrirse():
    ficha, _, texto = _env_de_prueba()
    claves = {l.split("=", 1)[0] for l in texto.splitlines()
              if "=" in l and not l.startswith("#")}
    # Sin estas cuatro la app queda cerrada para todos (ver seguridad.py).
    assert {"USUARIOS_APP", "SECRETO_SESION", "CLAVE_ANA", "CLAVE_LUIS"} <= claves
    # Y sin estas no hay datos ni avisos.
    assert {"SPREADSHEET_ID", "CORREOS_RESPONSABLES", "TOKEN_TAREAS"} <= claves


def test_cada_cliente_tiene_sus_propios_secretos_de_enlaces():
    """TOKEN_TAREAS compartido dejaría a un cliente disparar el cron de otro."""
    def token(texto, cual):
        return next(l.split("=", 1)[1] for l in texto.splitlines()
                    if l.startswith(cual + "="))
    _, _, a = _env_de_prueba()
    _, _, b = _env_de_prueba()
    assert token(a, "TOKEN_TAREAS") != token(b, "TOKEN_TAREAS")
    assert token(a, "SECRETO_VALIDACION") != token(b, "SECRETO_VALIDACION")


def test_las_claves_de_la_plataforma_no_se_copian_a_cada_cliente():
    """Van en plataforma.env: duplicarlas multiplicaría por N el sitio donde
    se filtran, y rotarlas obligaría a reescribir todas las altas."""
    _, _, texto = _env_de_prueba()
    for compartida in ("GOOGLE_CREDENTIALS_JSON", "ANTHROPIC_API_KEY",
                       "GEMINI_API_KEY", "BREVO_API_KEY", "SMTP_PASSWORD"):
        assert compartida not in texto


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            EL ALTA COMPLETA                               ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.fixture
def raiz_temporal(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "RAIZ_CLIENTES", str(tmp_path / "clientes"))
    return tmp_path / "clientes"


def test_un_alta_simulada_deja_la_instancia_lista(raiz_temporal):
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    res = A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)

    destino = raiz_temporal / "perez"
    assert destino.is_dir()
    for fichero in (".env", "docker-compose.yml", "ENTREGA.md"):
        assert (destino / fichero).is_file(), f"falta {fichero}"

    entrega = (destino / "ENTREGA.md").read_text(encoding="utf-8")
    for u in res["cred"]["usuarios"]:
        assert u["clave"] in entrega, "la contraseña tiene que estar en la entrega"
    assert "Finanzas Pérez:Ana" in entrega


@pytest.mark.parametrize("fichero", [".env", "ENTREGA.md"])
def test_los_ficheros_con_secretos_solo_los_lee_su_dueno(raiz_temporal, fichero):
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)
    modo = (raiz_temporal / "perez" / fichero).stat().st_mode
    assert stat.S_IMODE(modo) == 0o600, f"{fichero} es legible por otros"


def test_no_se_pisa_un_alta_anterior_sin_pedirlo(raiz_temporal):
    """Rehacer un alta cambia las contraseñas: no puede pasar por descuido."""
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)
    with pytest.raises(SystemExit, match="--rehacer"):
        A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)


def test_con_rehacer_se_regenera(raiz_temporal):
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    primera = A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)
    segunda = A.aprovisionar(ficha, simular=True, traefik=False, rehacer=True)
    assert (primera["cred"]["usuarios"][0]["clave"]
            != segunda["cred"]["usuarios"][0]["clave"])


def test_el_compose_con_traefik_no_publica_el_puerto(raiz_temporal):
    """Detrás de Traefik, publicar el puerto expone la instancia sin TLS."""
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    A.aprovisionar(ficha, simular=True, traefik=True, rehacer=False)
    compose = (raiz_temporal / "perez" / "docker-compose.yml").read_text()
    assert "ports:" not in compose
    assert "perez.tudominio.com" in compose


def test_el_compose_sin_traefik_publica_el_puerto(raiz_temporal):
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)
    compose = (raiz_temporal / "perez" / "docker-compose.yml").read_text()
    assert '"8051:8051"' in compose


def test_el_compose_monta_las_dos_capas_de_entorno(raiz_temporal):
    ficha = A.validar_ficha(A.FICHA_EJEMPLO)
    A.aprovisionar(ficha, simular=True, traefik=False, rehacer=False)
    compose = (raiz_temporal / "perez" / "docker-compose.yml").read_text()
    assert "../plataforma.env" in compose    # lo compartido
    assert "./.env" in compose               # lo del cliente
