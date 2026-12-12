"""
conftest.py - Utilidades compartidas por las pruebas.

Vive en la raíz para que pytest añada el proyecto al sys.path y `import app`
funcione desde tests/.

Tres reglas que siguen todas las pruebas:

1. **Nada toca Google Sheets.** Se inyecta un doble de `db`; si una prueba
   intentara salir a la red, fallaría por falta de credenciales.
2. **Ninguna fecha se escribe a mano.** Las fechas se construyen relativas al
   ciclo financiero en curso con `dia_de_ciclo()`. Un literal como "2026-09-05"
   cae dentro o fuera del ciclo según el día en que corra la CI, y la prueba
   pasaría hoy y fallaría el día 14.
3. **La app va cerrada con llave.** Desde que existe `seguridad.py` no se sirve
   ni un callback sin sesión iniciada, así que aquí se da de alta un juego de
   credenciales de mentira y el cliente de prueba entra con ellas, igual que
   haría el navegador.
"""

import os
import sys
import logging
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

logging.disable(logging.CRITICAL)   # las pruebas no necesitan el log de la app

# ── Credenciales de mentira, antes de importar nada de la app ────────────────
# `seguridad` lee el entorno al importarse, así que esto tiene que ir antes.
# Son de usar y tirar y solo viven en este proceso: no hay nada que filtrar.
CLAVE_DE_PRUEBA = "contrasena-de-prueba-larga"
USUARIO_DE_PRUEBA = "Jose"

os.environ.setdefault("USUARIOS_APP", "Jose,Jeanny")
os.environ.setdefault("SECRETO_SESION", "secreto-de-pruebas-no-vale-en-produccion")

import database as D                                    # noqa: E402
import marca as MK                                      # noqa: E402
import seguridad as S                                   # noqa: E402

_HASH_DE_PRUEBA = S.hash_clave(CLAVE_DE_PRUEBA)
for _nombre in ("JOSE", "JEANNY"):
    os.environ.setdefault(f"CLAVE_{_nombre}", _HASH_DE_PRUEBA)
S.USUARIOS = S.cargar_usuarios()


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         FECHAS RELATIVAS AL CICLO                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def dia_de_ciclo(dia: int = 0, ciclo: int = 0) -> str:
    """
    Fecha ISO dentro de un ciclo, contada desde su primer día.

        dia_de_ciclo()          -> primer día del ciclo en curso
        dia_de_ciclo(3)         -> cuatro días después de empezar el ciclo
        dia_de_ciclo(0, -1)     -> primer día del ciclo anterior
        dia_de_ciclo(-1)        -> último día del ciclo anterior

    Así las pruebas dan igual el día en que se ejecuten.
    """
    inicio = D.desplazar_ciclos(D.inicio_ciclo(), ciclo)
    return (inicio + timedelta(days=dia)).isoformat()


def etiqueta_de_ciclo(ciclo: int = 0) -> str:
    """Etiqueta 'MM-YYYY' del ciclo en curso desplazado `ciclo` posiciones."""
    inicio = D.desplazar_ciclos(D.inicio_ciclo(), ciclo)
    return f"{inicio.month:02d}-{inicio.year}"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            DOBLE DE BASE DE DATOS                         ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

class DobleDB:
    """
    Sustituto de GoogleSheetsDB que no sale a la red y registra las escrituras,
    para poder comprobar qué habría guardado la app.
    """

    def __init__(self, transacciones=None, cuentas=None,
                 presupuesto=None, validaciones=None, categorias=None):
        import pandas as pd
        self._pd = pd
        self.transacciones = transacciones or []
        self.cuentas = cuentas or []
        self.presupuesto = presupuesto or []
        self.validaciones = validaciones or []
        # Las categorías son mutables aquí igual que en la hoja: la app
        # las edita, así que el doble tiene que recordar el cambio.
        self.categorias = ({k: list(v) for k, v in categorias.items()}
                           if categorias else
                           {k: list(v) for k, v in MK.CATEGORIAS.items()})
        # Registro de lo que la app intentó escribir
        self.insertadas, self.actualizadas, self.eliminadas = [], [], []
        self.presupuestos_guardados, self.validaciones_guardadas = [], []
        self.cuentas_insertadas, self.cuentas_actualizadas = [], []
        self.cuentas_eliminadas = []
        self.categorias_anadidas, self.categorias_quitadas = [], []
        # Contraseñas que la pareja se ha cambiado. Vacío = todas las del
        # entorno, que es el estado de una instancia recién entregada.
        self.claves, self.claves_guardadas = {}, []
        self.lecturas = []
        self.fallar_escrituras = False

    def _df(self, filas, columnas):
        df = self._pd.DataFrame(filas or [], columns=columnas if not filas else None)
        for c in columnas:
            if c not in df.columns:
                df[c] = ""
        return df

    # ── Lecturas ──────────────────────────────────────────────────────────
    def get_transacciones(self, limit=500):
        self.lecturas.append("transacciones")
        df = self._df(self.transacciones, D.COLS_TRANSACCIONES)
        return df.head(limit) if limit else df

    def get_cuentas(self):
        self.lecturas.append("cuentas")
        return self._df(self.cuentas, D.COLS_CUENTAS)

    def get_claves(self):
        self.lecturas.append("acceso")
        return {n: dict(v) for n, v in self.claves.items()}

    def guardar_clave(self, nombre, hash_clave, firma):
        self.claves_guardadas.append((nombre, hash_clave, firma))
        if self.fallar_escrituras:
            return False
        self.claves[nombre] = {"hash": hash_clave, "firma": firma}
        return True

    def get_categorias(self):
        self.lecturas.append("categorias")
        return {tipo: list(lista) for tipo, lista in self.categorias.items()}

    def categoria_en_uso(self, nombre):
        objetivo = str(nombre).strip().lower()
        return sum(1 for t in self.transacciones
                   if str(t.get("Categoria", "")).strip().lower() == objetivo)

    # ── Escrituras de categorías ──────────────────────────────────────────
    # El doble no repite las validaciones del original (que ya se prueban
    # contra GoogleSheetsDB en tests/test_categorias.py): aquí solo guarda el
    # cambio, para poder comprobar qué pidió la app.
    def add_categoria(self, tipo, nombre):
        self.categorias_anadidas.append((tipo, nombre))
        if self.fallar_escrituras:
            return False, "No se pudo guardar la categoría."
        self.categorias.setdefault(tipo, []).append(nombre)
        return True, f"'{nombre}' añadida a {tipo}."

    def delete_categoria(self, tipo, nombre):
        self.categorias_quitadas.append((tipo, nombre))
        if self.fallar_escrituras:
            return False, "No se pudo quitar la categoría."
        self.categorias[tipo] = [c for c in self.categorias.get(tipo, [])
                                 if c.lower() != str(nombre).lower()]
        return True, f"'{nombre}' quitada de {tipo}."

    def get_presupuesto(self, mes_anio=None):
        self.lecturas.append("presupuesto")
        df = self._df(self.presupuesto, D.COLS_PRESUPUESTO)
        if mes_anio and not df.empty:
            df = df[df["Mes_Anio"].astype(str) == str(mes_anio)]
        return df

    def get_validaciones(self, fecha=None):
        self.lecturas.append("validaciones")
        df = self._df(self.validaciones, D.COLS_VALIDACIONES)
        if fecha and not df.empty:
            df = df[df["Fecha"].astype(str) == str(fecha)]
        return df

    # ── Escrituras ────────────────────────────────────────────────────────
    def insertar_transaccion(self, datos):
        self.insertadas.append(datos)
        return not self.fallar_escrituras

    def actualizar_transaccion(self, id_tx, datos):
        self.actualizadas.append((id_tx, datos))
        return not self.fallar_escrituras

    def eliminar_transaccion(self, id_tx):
        self.eliminadas.append(id_tx)
        return not self.fallar_escrituras

    def upsert_presupuesto(self, mes, categoria, monto, tope):
        self.presupuestos_guardados.append((mes, categoria, monto, tope))
        return not self.fallar_escrituras

    def copiar_presupuesto(self, origen, destino):
        if self.fallar_escrituras:
            return -1
        ya = {str(f.get("Categoria")) for f in self.presupuesto
              if str(f.get("Mes_Anio")) == str(destino)}
        nuevas = [dict(f, Mes_Anio=destino) for f in self.presupuesto
                  if str(f.get("Mes_Anio")) == str(origen)
                  and str(f.get("Categoria")) not in ya]
        self.presupuesto += nuevas
        self.presupuestos_guardados += [(destino, f["Categoria"],
                                         f.get("Presupuesto_Asignado"),
                                         f.get("Porcentaje_Tope")) for f in nuevas]
        return len(nuevas)

    def registrar_validacion(self, fecha, responsable, estado, comentario=""):
        self.validaciones_guardadas.append((fecha, responsable, estado))
        return not self.fallar_escrituras

    def insertar_cuenta(self, datos):
        self.cuentas_insertadas.append(datos)
        return not self.fallar_escrituras

    def actualizar_cuenta(self, nombre, cambios):
        self.cuentas_actualizadas.append((nombre, cambios))
        return not self.fallar_escrituras

    def eliminar_cuenta(self, nombre):
        self.cuentas_eliminadas.append(nombre)
        return not self.fallar_escrituras

    # ── Cálculo real, sobre los datos del doble ───────────────────────────
    def calcular_balances(self, df_tx=None, df_ctas=None):
        return D.GoogleSheetsDB.calcular_balances(
            self,
            df_tx if df_tx is not None else self.get_transacciones(limit=None),
            df_ctas if df_ctas is not None else self.get_cuentas(),
        )

    def calcular_presupuesto_vs_real(self, df_tx, df_presup, df_cuentas=None):
        return D.GoogleSheetsDB.calcular_presupuesto_vs_real(
            self, df_tx, df_presup, df_cuentas)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                                 FIXTURES                                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

@pytest.fixture
def app_mod():
    """El módulo `app`, con su `db` restaurado al terminar cada prueba."""
    import app
    original = app.db
    yield app
    app.db = original


@pytest.fixture
def db_doble(app_mod):
    """Instala un DobleDB en la app y lo devuelve para inspeccionarlo."""
    doble = DobleDB()
    app_mod.db = doble
    return doble


AGENTE_DE_PRUEBA = "navegador-de-pruebas"


def nuevo_cliente(app_mod):
    """Cliente HTTP con un User-Agent fijo (la sesión va atada a él)."""
    cliente = app_mod.app.server.test_client()
    cliente.environ_base["HTTP_USER_AGENT"] = AGENTE_DE_PRUEBA
    return cliente


def abrir_sesion_en(cliente, usuario: str = USUARIO_DE_PRUEBA) -> None:
    """
    Deja al cliente de prueba con la sesión iniciada, sin pasar por el
    formulario: escribe en la cookie lo mismo que escribiría `/entrar`.

    El camino completo (contraseña, código, bloqueos) se prueba aparte, en
    tests/test_seguridad.py. Aquí solo interesa llegar al callback.
    """
    from flask import session as sesion_flask

    servidor = cliente.application
    # `session_transaction` no deja contexto de petición activo y `abrir_sesion`
    # necesita uno para calcular la huella del navegador; de ahí el rodeo.
    with servidor.test_request_context(
            headers={"User-Agent": AGENTE_DE_PRUEBA}):
        S.abrir_sesion(usuario)
        copia = dict(sesion_flask)

    with cliente.session_transaction() as sesion:
        sesion.clear()
        sesion.update(copia)


@pytest.fixture
def cliente(app_mod):
    """Cliente HTTP sin sesión: para comprobar qué ve alguien de fuera."""
    return nuevo_cliente(app_mod)


@pytest.fixture
def cliente_dentro(cliente):
    """Cliente HTTP con la sesión de Jose ya iniciada."""
    abrir_sesion_en(cliente)
    return cliente


@pytest.fixture
def llamar(app_mod):
    """
    Ejecuta un callback de Dash por HTTP, como haría el navegador.

    Hace falta pasar por HTTP porque varios callbacks usan callback_context,
    que solo existe dentro de una petición real.

        respuesta = llamar(
            [("alerta-formulario", "children")],       # salidas
            [("btn-guardar", "n_clicks", 1)],          # entradas
            [("inp-monto", "value", 100)],             # estado
            ["btn-guardar.n_clicks"],                  # qué disparó
        )
    """
    cliente = nuevo_cliente(app_mod)
    abrir_sesion_en(cliente)

    def _clave(salidas):
        objetivo = [f"{i}.{p}" for i, p in salidas]
        for clave in app_mod.app.callback_map:
            if [x.split("@")[0] for x in clave.strip(".").split("...")] == objetivo:
                return clave
        raise AssertionError(f"No hay ningún callback con las salidas {objetivo}")

    def _llamar(salidas, entradas, estado=(), disparado=()):
        salidas_json = [{"id": i, "property": p} for i, p in salidas]
        cuerpo = {
            "output": _clave(salidas),
            # Dash espera un dict suelto cuando el callback tiene una sola salida
            "outputs": salidas_json[0] if len(salidas_json) == 1 else salidas_json,
            "inputs": [{"id": i, "property": p, "value": v} for i, p, v in entradas],
            "state": [{"id": i, "property": p, "value": v} for i, p, v in estado],
            "changedPropIds": list(disparado),
        }
        r = cliente.post("/_dash-update-component", json=cuerpo)
        assert r.status_code == 200, (
            f"El callback devolvió HTTP {r.status_code}: "
            f"{r.get_data(as_text=True)[:400]}"
        )
        return r.get_json()["response"]

    return _llamar


def textos(componente) -> str:
    """Concatena todas las cadenas de un árbol de componentes Dash."""
    salida = []

    def recorrer(nodo):
        if isinstance(nodo, str):
            salida.append(nodo)
        elif isinstance(nodo, (list, tuple)):
            for hijo in nodo:
                recorrer(hijo)
        elif hasattr(nodo, "children"):
            recorrer(nodo.children)

    recorrer(componente)
    return " ".join(salida)
