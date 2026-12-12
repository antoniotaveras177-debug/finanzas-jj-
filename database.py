"""
database.py - Módulo de conexión y operaciones CRUD con Google Sheets via gspread
Finanzas en Pareja: Jose & Jeanny
"""

import os
import logging
import json
import secrets
import threading
import time
from datetime import datetime
from typing import Optional

from datetime import date, timedelta

import pandas as pd
import gspread
from google.oauth2.service_account import Credentials
from dotenv import load_dotenv
load_dotenv() # Esta es la llave que abre el archivo .env

# Después de load_dotenv() y no antes: marca lee el entorno al importarse,
# y si entrara primero no vería nada de lo que hay en el .env.
import marca  # noqa: E402
# ─── Configuración de logging ───────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)

# ─── Constantes ─────────────────────────────────────────────────────────────
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

SHEET_NAMES = {
    "transacciones":  "Transacciones",
    "cuentas":        "Cuentas_y_Tarjetas",
    "presupuesto":    "Presupuesto_Mensual",
    "validaciones":   "Validaciones_Diarias",
    "categorias":     "Categorias",
    "acceso":         "Acceso",
}

# ID del documento de Google Sheets (se configura en .env o variable de entorno)
SPREADSHEET_ID = os.environ.get("SPREADSHEET_ID", "TU_SPREADSHEET_ID_AQUI")

# Ruta del JSON de la Service Account para entorno local. En producción se usa
# la variable de entorno GOOGLE_CREDENTIALS_JSON con el contenido del archivo.
CREDENTIALS_PATH = os.environ.get(
    "GOOGLE_CREDENTIALS_PATH", "credentials/service_account.json"
)

# Tipos de cuenta: los pasivos acumulan deuda (saldo positivo = se debe dinero).
TIPOS_PASIVO = ("Tarjeta de Crédito", "Préstamo")
TIPOS_AHORRO = ("Cuenta de Ahorro", "Fondo Inversión")

# Categoría del presupuesto en la que cuentan los pagos de deuda. Un pago de
# tarjeta o préstamo se registra como Transferencia (es lo que abona la cuenta
# destino), pero ese dinero sale igual que cualquier gasto: el semáforo, el KPI
# de presupuesto y el donut lo enseñan bajo esta categoría.
CATEGORIA_DEUDAS = "Deudas"

# Los únicos Tipo que entiende el cálculo de saldos.
TIPOS_TRANSACCION = ("Ingreso", "Egreso", "Transferencia")

# ─── Ciclo financiero ───────────────────────────────────────────────────────
# El mes financiero de la pareja NO es el mes natural: los sueldos entran entre
# el 14 y el 29, así que el ciclo va del día 14 de un mes al 13 del siguiente.
# Se limita a 1..28 para que el día exista en todos los meses (febrero incluido).
try:
    DIA_INICIO_CICLO = min(28, max(1, int(os.environ.get("DIA_INICIO_CICLO", "14"))))
except ValueError:
    DIA_INICIO_CICLO = 14

# Segundos que se reutiliza una lectura antes de volver a pedirla a la API.
# Google Sheets permite 60 lecturas por minuto y usuario: sin caché, recargar
# el dashboard varias veces seguidas agota la cuota y devuelve HTTP 429.
# Cada escritura invalida la caché, así que un cambio se ve al instante.
# CACHE_TTL_SEGUNDOS=0 la desactiva (útil para depurar).
try:
    CACHE_TTL = max(0.0, float(os.environ.get("CACHE_TTL_SEGUNDOS", "30")))
except ValueError:
    logger.warning("CACHE_TTL_SEGUNDOS no es un número; se usan 30 segundos.")
    CACHE_TTL = 30.0

# ─── Columnas esperadas por hoja ─────────────────────────────────────────────
COLS_TRANSACCIONES = [
    "ID_Tx", "Fecha", "Responsable", "Tipo",
    "Categoria", "Subcategoria", "Cuenta_Origen", "Detalle", "Monto"
]

COLS_CUENTAS_BASE = [
    "Nombre_Cuenta", "Tipo_Cuenta", "Balance_Inicial"
]

# Columnas de las tarjetas de crédito. Son opcionales: la app las añade sola a
# la hoja y, mientras estén vacías, la deuda se sigue calculando sumando los
# movimientos. En cuanto se escribe el tope, la deuda pasa a ser
# `tope - disponible`, que es lo que dice el banco.
COLS_CUENTAS_TC = [
    "Limite_Credito", "Disponible_Credito"
]

# Fecha (AAAA-MM-DD) en que se miró ese disponible en el banco. Es lo que
# permite ajustar la deuda con lo registrado DESPUÉS: sin ella no hay forma de
# saber qué movimientos ya venían incluidos en la cifra del banco, y sumarlos
# todos los contaría dos veces. Vacía, no se ajusta nada.
COL_TC_FECHA = "Disponible_Actualizado"

# Calendario de la tarjeta: día del mes en que corta el estado de cuenta y día
# en que vence el pago. Con los dos puestos, la app avisa por Telegram antes
# del corte y, después, cada día hasta que se pague o llegue la fecha límite.
# `Pago_Confirmado` (AAAA-MM-DD) es la marca manual de «ya lo pagué», para
# cuando el pago no se registró como transferencia en la app.
COLS_CUENTAS_FECHAS_TC = ["Dia_Corte", "Dia_Limite_Pago"]
COL_TC_PAGO_CONFIRMADO = "Pago_Confirmado"

# Cómo se ve la tarjeta: la clave del banco (ver bancos.py) y su red.
COLS_CUENTAS_ASPECTO_TC = ["Banco", "Red_Tarjeta"]

COLS_CUENTAS = (COLS_CUENTAS_BASE + COLS_CUENTAS_TC + [COL_TC_FECHA]
                + COLS_CUENTAS_FECHAS_TC + [COL_TC_PAGO_CONFIRMADO]
                + COLS_CUENTAS_ASPECTO_TC)

# Columnas de texto; el resto se leen como importe.
COLS_CUENTAS_TEXTO = ("Nombre_Cuenta", "Tipo_Cuenta", COL_TC_FECHA,
                      COL_TC_PAGO_CONFIRMADO, *COLS_CUENTAS_ASPECTO_TC)

COLS_PRESUPUESTO = [
    "Mes_Anio", "Categoria", "Presupuesto_Asignado", "Porcentaje_Tope"
]

# Quién confirmó, y qué día, que sus gastos están completos.
COLS_VALIDACIONES = [
    "Fecha", "Responsable", "Estado", "Comentario", "Timestamp"
]

# Las categorías de cada tipo. Viven en la hoja y no en una constante para
# que la pareja pueda añadir y quitar las suyas desde la app, sin que nadie
# tenga que redesplegar. La primera vez se siembran con las de marca.py.
COLS_CATEGORIAS = [
    "Tipo", "Categoria"
]

# Las contraseñas que la pareja se ha cambiado desde la app. Solo el hash,
# nunca la contraseña, y firmado con SECRETO_SESION para que una fila
# editada a mano en la hoja no sirva para entrar (ver seguridad.py).
# Esta hoja NO se siembra: vacía significa «nadie la ha cambiado todavía»,
# y entonces vale la del entorno.
COLS_ACCESO = [
    "Usuario", "Hash", "Firma", "Cambiada"
]


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         CLASE PRINCIPAL                                   ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

class GoogleSheetsDB:
    """
    Clase que encapsula toda la lógica de acceso a Google Sheets.
    Usa un patrón de conexión perezosa (lazy connection) con reconexión automática.
    """

    def __init__(self, credentials_path: str = None):
        self.credentials_path = credentials_path or CREDENTIALS_PATH
        self._client: Optional[gspread.Client] = None
        self._spreadsheet: Optional[gspread.Spreadsheet] = None
        # La app corre con varios hilos (gunicorn gthread): evitamos que dos
        # peticiones simultáneas abran la conexión al mismo tiempo.
        self._lock = threading.Lock()
        # Caché de lecturas: {clave: (instante, DataFrame)}
        self._cache = {}
        self._cache_lock = threading.Lock()
        # Un cerrojo por hoja, para que un fallo de caché no dispare tantas
        # lecturas como hilos haya esperando. Ver `_leer_cacheado`.
        self._cargas = {}
        self._cargas_lock = threading.Lock()
        logger.info("GoogleSheetsDB inicializado (conexión pendiente).")

    # ── Conexión ─────────────────────────────────────────────────────────────

    def _connect(self) -> bool:
        """Establece la conexión con Google Sheets. Retorna True si exitoso."""
        with self._lock:
            return self._connect_unlocked()

    def _connect_unlocked(self) -> bool:
        if not SPREADSHEET_ID or SPREADSHEET_ID == "TU_SPREADSHEET_ID_AQUI":
            logger.error(
                "SPREADSHEET_ID no está configurado. Defínelo en el archivo .env "
                "o como variable de entorno."
            )
            return False
        try:
            # 1. Intentamos usar primero la variable segura de Render si existe
            creds_json_string = os.environ.get("GOOGLE_CREDENTIALS_JSON")
            
            if creds_json_string:
                # Entorno de Producción (Render)
                creds_dict = json.loads(creds_json_string)
                creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
            else:
                # Entorno Local (Tu computadora)
                creds = Credentials.from_service_account_file(self.credentials_path, scopes=SCOPES)

            self._client = gspread.authorize(creds)
            self._spreadsheet = self._client.open_by_key(SPREADSHEET_ID)
            logger.info(f"Conectado a Google Sheets: '{self._spreadsheet.title}'")
            return True
        except FileNotFoundError:
            logger.error(f"Archivo de credenciales no encontrado: {self.credentials_path}")
            return False
        except gspread.exceptions.SpreadsheetNotFound:
            logger.error(
                f"Spreadsheet con ID '{SPREADSHEET_ID}' no encontrado. Verifica el ID "
                f"y que el documento esté compartido con la Service Account."
            )
            return False
        except json.JSONDecodeError as e:
            logger.error(f"GOOGLE_CREDENTIALS_JSON no contiene un JSON válido: {e}")
            return False
        except Exception as e:
            logger.error(f"Error inesperado al conectar con Google Sheets: {e}")
            return False

    # ── Caché de lecturas ────────────────────────────────────────────────────

    def _cache_get(self, clave: str) -> Optional[pd.DataFrame]:
        """Devuelve una copia del DataFrame cacheado, o None si no vale."""
        if CACHE_TTL <= 0:
            return None
        with self._cache_lock:
            entrada = self._cache.get(clave)
            if entrada is None:
                return None
            guardado, df = entrada
            # monotonic() no se ve afectado por cambios de hora del sistema.
            if time.monotonic() - guardado > CACHE_TTL:
                self._cache.pop(clave, None)
                return None
        # Copia: si el llamador modifica el DataFrame, no corrompe la caché.
        return df.copy()

    def _cache_set(self, clave: str, df: pd.DataFrame) -> None:
        if CACHE_TTL <= 0:
            return
        with self._cache_lock:
            self._cache[clave] = (time.monotonic(), df.copy())

    def _cerrojo_de(self, clave: str) -> threading.Lock:
        """El cerrojo de carga de una hoja, creándolo la primera vez."""
        with self._cargas_lock:
            cerrojo = self._cargas.get(clave)
            if cerrojo is None:
                cerrojo = self._cargas[clave] = threading.Lock()
            return cerrojo

    def _leer_cacheado(self, clave: str, cargar) -> Optional[pd.DataFrame]:
        """
        Devuelve la hoja desde la caché, y si no está, la lee **una sola vez**.

        Sin esto, entre el fallo de caché y el guardado no había nada que
        frenara a nadie: con la caché fría y varias peticiones a la vez (en
        Render la app corre con cuatro hilos), todos los hilos fallaban la
        caché y todos salían a pedir la misma hoja. Es justo lo que la caché
        existe para evitar, y Google Sheets solo admite 60 lecturas por minuto.

        Ahora el primero lee y los demás esperan su resultado. Devuelve None si
        la lectura falló, y entonces no se cachea: así el siguiente que pase lo
        vuelve a intentar en vez de quedarse con un vacío durante todo el TTL.
        """
        df = self._cache_get(clave)
        if df is not None:
            return df

        with self._cerrojo_de(clave):
            # Segunda consulta, ya con el cerrojo: mientras esperábamos, quien
            # lo tenía pudo dejarla lista. Sin esto, esperar solo serviría para
            # leer en fila de uno en uno en vez de en tropel.
            df = self._cache_get(clave)
            if df is not None:
                return df

            df = cargar()
            if df is not None:
                self._cache_set(clave, df)
            return df

    def invalidar_cache(self) -> None:
        """
        Descarta la caché. Se llama tras cada escritura para que el cambio se
        vea de inmediato en vez de esperar a que venza el TTL.
        """
        with self._cache_lock:
            self._cache.clear()

    # ── Hojas ────────────────────────────────────────────────────────────────

    def _get_worksheet(self, sheet_key: str) -> Optional[gspread.Worksheet]:
        """Obtiene una hoja de cálculo, reconectando si es necesario."""
        if not self._client or not self._spreadsheet:
            if not self._connect():
                return None
        try:
            return self._spreadsheet.worksheet(SHEET_NAMES[sheet_key])
        except gspread.exceptions.WorksheetNotFound:
            logger.error(f"Hoja '{SHEET_NAMES[sheet_key]}' no encontrada. Creando...")
            return self._create_worksheet(sheet_key)
        except Exception as e:
            logger.error(f"Error al obtener hoja '{sheet_key}': {e}")
            # Intentar reconectar una vez
            if self._connect():
                try:
                    return self._spreadsheet.worksheet(SHEET_NAMES[sheet_key])
                except Exception:
                    return None
            return None

    def _create_worksheet(self, sheet_key: str) -> Optional[gspread.Worksheet]:
        """Crea una hoja con los encabezados correctos si no existe."""
        cols_map = {
            "transacciones": COLS_TRANSACCIONES,
            "cuentas":       COLS_CUENTAS,
            "presupuesto":   COLS_PRESUPUESTO,
            "validaciones":  COLS_VALIDACIONES,
            "categorias":    COLS_CATEGORIAS,
            "acceso":        COLS_ACCESO,
        }
        try:
            ws = self._spreadsheet.add_worksheet(
                title=SHEET_NAMES[sheet_key], rows=1000, cols=len(cols_map[sheet_key])
            )
            ws.append_row(cols_map[sheet_key])
            logger.info(f"Hoja '{SHEET_NAMES[sheet_key]}' creada con encabezados.")
            return ws
        except Exception as e:
            logger.error(f"Error al crear hoja '{sheet_key}': {e}")
            return None

    # ── Inicialización del Spreadsheet ───────────────────────────────────────

    def initialize_sheets(self) -> bool:
        """
        Verifica y crea las hojas necesarias con sus encabezados si no existen.
        Llamar una vez al iniciar la app.
        """
        if not self._connect():
            return False
        for key in SHEET_NAMES:
            self._get_worksheet(key)
        self._asegurar_columnas("cuentas", COLS_CUENTAS)
        self._sembrar_categorias()
        logger.info("Hojas verificadas/inicializadas correctamente.")
        return True

    def _sembrar_categorias(self) -> None:
        """Deja en la hoja las categorías de marca.py si está recién creada.

        Solo siembra cuando está vacía. Si la pareja ya ha borrado alguna, la
        hoja manda: volver a sembrar aquí le devolvería las que quitó en cada
        reinicio, y es justo lo que el editor de categorías viene a evitar.
        """
        ws = self._get_worksheet("categorias")
        if ws is None:
            return
        try:
            if len(ws.get_all_values()) > 1:
                return
            filas = [[tipo, cat] for tipo, lista in marca.CATEGORIAS.items()
                     for cat in lista]
            if filas:
                ws.append_rows(filas, value_input_option="USER_ENTERED")
                logger.info(f"Sembradas {len(filas)} categorías iniciales.")
                self.invalidar_cache()
        except Exception as e:
            # Que no se puedan sembrar no puede impedir arrancar: sin hoja,
            # get_categorias cae en las de marca.py y la app funciona igual.
            logger.error(f"No se pudieron sembrar las categorías: {e}")

    def _asegurar_columnas(self, sheet_key: str, columnas: list) -> None:
        """
        Añade a la derecha las columnas que falten en una hoja que ya existe.

        Sin esto, una columna nueva obligaría a editar la hoja a mano antes de
        desplegar, y hasta entonces la lectura fallaría. Así la hoja se pone al
        día sola y las columnas nuevas quedan vacías hasta que alguien las
        rellene. Nunca borra ni reordena lo que ya hay.
        """
        ws = self._get_worksheet(sheet_key)
        if ws is None:
            return
        try:
            actuales = [c.strip() for c in (ws.row_values(1) or [])]
            faltan = [c for c in columnas if c not in actuales]
            if not faltan:
                return
            inicio = len(actuales) + 1
            ws.update(
                range_name=gspread.utils.rowcol_to_a1(1, inicio),
                values=[faltan],
            )
            logger.info(f"Columnas añadidas a '{SHEET_NAMES[sheet_key]}': "
                        f"{', '.join(faltan)}")
            self.invalidar_cache()
        except Exception as e:
            # Que no se pueda ampliar la hoja no puede impedir que la app
            # arranque: se sigue leyendo lo que haya.
            logger.error(f"No se pudieron añadir columnas a '{sheet_key}': {e}")

    # ══════════════════════════════════════════════════════════════════════════
    #  TRANSACCIONES — CRUD
    # ══════════════════════════════════════════════════════════════════════════

    def get_transacciones(self, limit: Optional[int] = 500) -> pd.DataFrame:
        """
        Lee las transacciones desde Google Sheets.
        limit=None devuelve el historial completo (necesario para balances).
        Se cachea la hoja entera y el recorte se aplica en memoria, así que
        pedir las últimas 500 o todas cuesta la misma cuota de API.
        """
        df = self._leer_cacheado("transacciones", self._cargar_transacciones)
        if df is None:
            return _empty_df(COLS_TRANSACCIONES)
        return df.head(limit) if limit else df

    def _cargar_transacciones(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("transacciones")
        if ws is None:
            return None
        try:
            data = ws.get_all_records(expected_headers=COLS_TRANSACCIONES)
            df = pd.DataFrame(data) if data else _empty_df(COLS_TRANSACCIONES)
            if not df.empty:
                df = _sanitize_transacciones(df)
                df = df.sort_values("Fecha", ascending=False, na_position="last")
            logger.info(f"Leídas {len(df)} transacciones.")
            return df
        except Exception as e:
            logger.error(f"Error al leer transacciones: {e}")
            return None

    def insertar_transaccion(self, datos: dict) -> bool:
        """
        Inserta una nueva transacción. Genera ID_Tx automáticamente.
        datos: dict con claves de COLS_TRANSACCIONES (excepto ID_Tx).
        """
        ws = self._get_worksheet("transacciones")
        if ws is None:
            return False
        try:
            id_tx = _generar_id_tx()
            monto = _parse_monto(datos.get("Monto", 0))
            fila = [
                id_tx,
                datos.get("Fecha", datetime.now().strftime("%Y-%m-%d")),
                datos.get("Responsable", ""),
                datos.get("Tipo", ""),
                datos.get("Categoria", ""),
                datos.get("Subcategoria", ""),
                datos.get("Cuenta_Origen", ""),
                datos.get("Detalle", ""),
                monto,
            ]
            ws.append_row(fila, value_input_option="USER_ENTERED")
            logger.info(f"Transacción {id_tx} insertada exitosamente.")
            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al insertar transacción: {e}")
            return False

    def actualizar_transaccion(self, id_tx: str, datos: dict) -> bool:
        """
        Actualiza una transacción existente buscando por ID_Tx.
        """
        ws = self._get_worksheet("transacciones")
        if ws is None:
            return False
        try:
            cell = ws.find(id_tx, in_column=1)
            if not cell:
                logger.warning(f"ID_Tx '{id_tx}' no encontrado para actualizar.")
                return False

            row = cell.row
            monto = _parse_monto(datos.get("Monto", 0))
            nuevos_valores = [
                id_tx,
                datos.get("Fecha", ""),
                datos.get("Responsable", ""),
                datos.get("Tipo", ""),
                datos.get("Categoria", ""),
                datos.get("Subcategoria", ""),
                datos.get("Cuenta_Origen", ""),
                datos.get("Detalle", ""),
                monto,
            ]
            ws.update(f"A{row}:I{row}", [nuevos_valores], value_input_option="USER_ENTERED")
            logger.info(f"Transacción {id_tx} actualizada en fila {row}.")
            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al actualizar transacción '{id_tx}': {e}")
            return False

    def eliminar_transaccion(self, id_tx: str) -> bool:
        """
        Elimina una transacción buscando por ID_Tx.
        """
        ws = self._get_worksheet("transacciones")
        if ws is None:
            return False
        try:
            cell = ws.find(id_tx, in_column=1)
            if not cell:
                logger.warning(f"ID_Tx '{id_tx}' no encontrado para eliminar.")
                return False
            ws.delete_rows(cell.row)
            logger.info(f"Transacción {id_tx} eliminada (fila {cell.row}).")
            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al eliminar transacción '{id_tx}': {e}")
            return False

    # ══════════════════════════════════════════════════════════════════════════
    #  CUENTAS Y TARJETAS
    # ══════════════════════════════════════════════════════════════════════════

    def get_cuentas(self) -> pd.DataFrame:
        """Lee todas las cuentas y tarjetas."""
        df = self._leer_cacheado("cuentas", self._cargar_cuentas)
        return _empty_df(COLS_CUENTAS) if df is None else df

    def _cargar_cuentas(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("cuentas")
        if ws is None:
            return None
        try:
            # Solo se exigen las columnas de siempre: las de tarjeta son
            # opcionales y puede que la hoja todavía no las tenga. Exigirlas
            # haría fallar la lectura entera en vez de degradar con elegancia.
            data = ws.get_all_records(expected_headers=COLS_CUENTAS_BASE)
            df = pd.DataFrame(data) if data else _empty_df(COLS_CUENTAS)
            for col in COLS_CUENTAS:
                if col not in df.columns:
                    df[col] = "" if col in COLS_CUENTAS_TEXTO else 0
            for col in ["Balance_Inicial"] + COLS_CUENTAS_TC:
                df[col] = df[col].map(_parse_monto)
            for col in COLS_CUENTAS_FECHAS_TC:
                df[col] = df[col].map(_parse_dia)
            logger.info(f"Leídas {len(df)} cuentas.")
            return df
        except Exception as e:
            logger.error(f"Error al leer cuentas: {e}")
            return None

    def _cabecera_cuentas(self, ws) -> list:
        """
        Encabezados reales de la hoja de cuentas, añadiendo los que falten.

        Las columnas se escriben por NOMBRE y no por posición: las de tarjeta
        se fueron añadiendo a la derecha con el tiempo y cada hoja puede
        tenerlas en un orden distinto.
        """
        cabecera = [c.strip() for c in (ws.row_values(1) or [])]
        if any(c not in cabecera for c in COLS_CUENTAS):
            self._asegurar_columnas("cuentas", COLS_CUENTAS)
            cabecera = [c.strip() for c in (ws.row_values(1) or [])]
        return cabecera

    def _fila_de_cuenta(self, ws, cabecera: list, nombre: str) -> Optional[int]:
        """Número de fila (base 1) de la cuenta `nombre`, o None si no está."""
        if "Nombre_Cuenta" not in cabecera:
            return None
        columna = cabecera.index("Nombre_Cuenta") + 1
        for indice, valor in enumerate(ws.col_values(columna)):
            if indice > 0 and str(valor).strip() == str(nombre).strip():
                return indice + 1
        return None

    def insertar_cuenta(self, datos: dict) -> bool:
        """
        Da de alta una cuenta o tarjeta. `datos` va por nombre de columna
        (Nombre_Cuenta, Tipo_Cuenta, Balance_Inicial, Limite_Credito…); lo que
        no venga se deja en blanco.
        """
        ws = self._get_worksheet("cuentas")
        if ws is None:
            return False
        try:
            cabecera = self._cabecera_cuentas(ws)
            fila = [_celda_cuenta(col, datos.get(col, "")) for col in cabecera]
            ws.append_row(fila, value_input_option="USER_ENTERED")
            logger.info(f"Cuenta '{datos.get('Nombre_Cuenta')}' insertada.")
            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al insertar cuenta: {e}")
            return False

    def actualizar_cuenta(self, nombre: str, cambios: dict) -> bool:
        """
        Cambia solo las columnas de `cambios` en la fila de la cuenta `nombre`.
        El resto de la fila se reescribe tal cual estaba.
        """
        ws = self._get_worksheet("cuentas")
        if ws is None:
            return False
        try:
            cabecera = self._cabecera_cuentas(ws)
            fila = self._fila_de_cuenta(ws, cabecera, nombre)
            if fila is None:
                logger.warning(f"Cuenta '{nombre}' no encontrada para actualizar.")
                return False
            valores = list(ws.row_values(fila)) + [""] * len(cabecera)
            valores = valores[:len(cabecera)]
            for col, valor in cambios.items():
                if col in cabecera:
                    valores[cabecera.index(col)] = _celda_cuenta(col, valor)
            ultima = gspread.utils.rowcol_to_a1(fila, len(cabecera))
            ws.update(range_name=f"A{fila}:{ultima}", values=[valores],
                      value_input_option="USER_ENTERED")
            logger.info(f"Cuenta '{nombre}' actualizada: {', '.join(cambios)}.")
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al actualizar la cuenta '{nombre}': {e}")
            return False

    def eliminar_cuenta(self, nombre: str) -> bool:
        """Borra la fila de la cuenta. Sus transacciones se quedan donde están."""
        ws = self._get_worksheet("cuentas")
        if ws is None:
            return False
        try:
            cabecera = self._cabecera_cuentas(ws)
            fila = self._fila_de_cuenta(ws, cabecera, nombre)
            if fila is None:
                logger.warning(f"Cuenta '{nombre}' no encontrada para eliminar.")
                return False
            ws.delete_rows(fila)
            logger.info(f"Cuenta '{nombre}' eliminada (fila {fila}).")
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al eliminar la cuenta '{nombre}': {e}")
            return False

    # ══════════════════════════════════════════════════════════════════════════
    #  PRESUPUESTO MENSUAL
    # ══════════════════════════════════════════════════════════════════════════

    def get_presupuesto(self, mes_anio: str = None) -> pd.DataFrame:
        """
        Lee el presupuesto mensual. Si mes_anio está especificado (ej. '06-2026'),
        filtra por ese mes.
        """
        df = self._leer_cacheado("presupuesto", self._cargar_presupuesto)
        if df is None:
            return _empty_df(COLS_PRESUPUESTO)

        # El filtro por mes se aplica en memoria: no cuesta una llamada extra.
        if mes_anio:
            df = df[df["Mes_Anio"].astype(str) == str(mes_anio)]
        return df

    def _cargar_presupuesto(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("presupuesto")
        if ws is None:
            return None
        try:
            # Sin 'expected_headers' para no bloquear si falta una columna
            data = ws.get_all_records()
            df = pd.DataFrame(data) if data else _empty_df(COLS_PRESUPUESTO)

            # Aseguramos que existan todas las columnas esperadas aunque
            # falten en la hoja (p. ej. Porcentaje_Tope, añadida después).
            for col in COLS_PRESUPUESTO:
                if col not in df.columns:
                    df[col] = 0.0 if col in ("Presupuesto_Asignado", "Porcentaje_Tope") else ""

            df["Presupuesto_Asignado"] = df["Presupuesto_Asignado"].map(_parse_monto)
            df["Porcentaje_Tope"] = df["Porcentaje_Tope"].map(_parse_monto)

            logger.info(f"Leídas {len(df)} filas de presupuesto.")
            return df
        except Exception as e:
            logger.error(f"Error al leer presupuesto: {e}")
            return None

    def insertar_presupuesto(self, datos: dict) -> bool:
        """Inserta o actualiza una línea de presupuesto mensual."""
        ws = self._get_worksheet("presupuesto")
        if ws is None:
            return False
        try:
            fila = [
                datos.get("Mes_Anio", ""),
                datos.get("Categoria", ""),
                _parse_monto(datos.get("Presupuesto_Asignado", 0)),
                _parse_monto(datos.get("Porcentaje_Tope", 0)),
            ]
            ws.append_row(fila, value_input_option="USER_ENTERED")
            logger.info(f"Presupuesto insertado para {datos.get('Mes_Anio')} - {datos.get('Categoria')}.")
            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al insertar presupuesto: {e}")
            return False

    # ══════════════════════════════════════════════════════════════════════════
    #  VALIDACIONES DIARIAS
    # ══════════════════════════════════════════════════════════════════════════

    def get_validaciones(self, fecha: str = None) -> pd.DataFrame:
        """
        Lee el registro de validaciones diarias. Con `fecha` (YYYY-MM-DD),
        filtra ese día. El filtro se aplica en memoria sobre la caché.
        """
        df = self._leer_cacheado("validaciones", self._cargar_validaciones)
        if df is None:
            return _empty_df(COLS_VALIDACIONES)

        if fecha:
            df = df[df["Fecha"].astype(str) == str(fecha)]
        return df

    def _cargar_validaciones(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("validaciones")
        if ws is None:
            return None
        try:
            data = ws.get_all_records(expected_headers=COLS_VALIDACIONES)
            df = pd.DataFrame(data) if data else _empty_df(COLS_VALIDACIONES)
            for col in COLS_VALIDACIONES:
                if col not in df.columns:
                    df[col] = ""
            logger.info(f"Leídas {len(df)} validaciones.")
            return df
        except Exception as e:
            logger.error(f"Error al leer validaciones: {e}")
            return None

    def registrar_validacion(self, fecha: str, responsable: str,
                             estado: str, comentario: str = "") -> bool:
        """
        Deja constancia de que `responsable` revisó los gastos de `fecha`.

        Si esa persona ya había validado ese día, se sobrescribe su fila en vez
        de duplicarla: puede cambiar de opinión (marcar que faltaban gastos y
        confirmar después de añadirlos).
        """
        ws = self._get_worksheet("validaciones")
        if ws is None:
            return False
        try:
            fila = [str(fecha), str(responsable), str(estado), str(comentario or ""),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")]

            existente = None
            for indice, registro in enumerate(ws.get_all_records(
                    expected_headers=COLS_VALIDACIONES)):
                if (str(registro.get("Fecha")) == str(fecha) and
                        str(registro.get("Responsable")) == str(responsable)):
                    existente = indice + 2      # +2: encabezado y base 1
                    break

            if existente:
                ws.update(f"A{existente}:E{existente}", [fila])
                logger.info(f"Validación de {responsable} para {fecha} actualizada.")
            else:
                ws.append_row(fila)
                logger.info(f"Validación de {responsable} para {fecha} registrada.")

            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
        except Exception as e:
            logger.error(f"Error al registrar validación: {e}")
            return False

    # ══════════════════════════════════════════════════════════════════════════
    #  LÓGICA FINANCIERA CALCULADA
    # ══════════════════════════════════════════════════════════════════════════

    def calcular_balances(self, df_tx: pd.DataFrame = None,
                          df_ctas: pd.DataFrame = None) -> dict:
        """
        Calcula el estado financiero consolidado:
        - Saldo disponible por cuenta (balance inicial +/- movimientos)
        - Deuda total de tarjetas de crédito
        - Total en ahorros / inversiones
        - Gasto del mes en curso

        Acepta los DataFrames ya descargados para no repetir llamadas a la API
        de Google Sheets (que tiene cuota por minuto).
        """
        try:
            # limit=None: el balance debe considerar TODO el historial, no solo
            # las últimas N transacciones.
            if df_tx is None:
                df_tx = self.get_transacciones(limit=None)
            if df_ctas is None:
                df_ctas = self.get_cuentas()

            # ── Saldos de cuentas ──────────────────────────────────────────
            balances = {}
            for _, row in df_ctas.iterrows():
                nombre = str(row["Nombre_Cuenta"]).strip()
                if not nombre:
                    continue
                balances[nombre] = {
                    # El mismo saneado que mapa_tipos_cuenta: con un espacio
                    # final en la celda («Tarjeta de Crédito ») la cuenta
                    # pasaría por activo y un pago le SUBIRÍA el saldo en vez
                    # de abonar la deuda.
                    "tipo":    str(row.get("Tipo_Cuenta", "") or "").strip(),
                    "balance": _parse_monto(row["Balance_Inicial"]),
                    "limite":  _parse_monto(row.get("Limite_Credito", 0)),
                    "disponible_tc": _parse_monto(row.get("Disponible_Credito", 0)),
                    # Desde cuándo vale el disponible, y qué se ha movido después.
                    "desde": _fecha_iso(row.get(COL_TC_FECHA, "")),
                    "movido_despues": 0.0,
                    # Calendario de la tarjeta (0 = sin configurar).
                    "dia_corte":  _parse_dia(row.get("Dia_Corte", 0)),
                    "dia_limite": _parse_dia(row.get("Dia_Limite_Pago", 0)),
                    "pago_confirmado": str(row.get(COL_TC_PAGO_CONFIRMADO, "")
                                           or "").strip()[:10],
                }

            def aplicar(nombre_cuenta: str, delta: float, fecha_tx: str) -> None:
                """
                Suma `delta` al saldo, y aparte a lo movido tras la fecha del
                disponible. Ese segundo total es lo que deja que la deuda de una
                tarjeta reaccione a un pago sin esperar a mirar el banco.
                """
                datos = balances[nombre_cuenta]
                datos["balance"] += delta
                desde = datos.get("desde", "")
                if desde and str(fecha_tx)[:10] > desde:
                    datos["movido_despues"] += delta

            ignoradas = []

            def ignorar(tx, motivo: str) -> None:
                ignoradas.append({
                    "id": str(tx.get("ID_Tx", "") or ""),
                    "fecha": str(tx.get("Fecha", "") or "")[:10],
                    "cuenta": str(tx.get("Cuenta_Origen", "") or "").strip(),
                    "monto": _parse_monto(tx.get("Monto", 0)),
                    "motivo": motivo,
                })

            if not df_tx.empty:
                for _, tx in df_tx.iterrows():
                    cuenta = str(tx.get("Cuenta_Origen", "") or "").strip()
                    tipo   = tx.get("Tipo", "")
                    monto  = _parse_monto(tx.get("Monto", 0))
                    fecha  = str(tx.get("Fecha", "") or "")

                    # Una fila en blanco de la hoja no es un error de nadie.
                    if not (cuenta or str(tipo or "").strip() or monto):
                        continue
                    # Lo que sigue se saltaba sin decir nada, y el saldo no se
                    # movía sin que nadie supiera por qué. Se sigue saltando,
                    # pero ahora queda anotado para avisar.
                    if tipo not in TIPOS_TRANSACCION:
                        ignorar(tx, f"Tipo «{tipo}» no reconocido")
                        continue
                    if cuenta not in balances:
                        ignorar(tx, f"La cuenta «{cuenta}» no existe en la hoja Cuentas")
                        continue

                    tipo_cuenta = balances[cuenta]["tipo"]

                    if tipo == "Ingreso":
                        aplicar(cuenta, monto, fecha)
                    elif tipo == "Egreso":
                        if tipo_cuenta in TIPOS_PASIVO:
                            aplicar(cuenta, monto, fecha)     # Aumenta la deuda
                        else:
                            aplicar(cuenta, -monto, fecha)
                    elif tipo == "Transferencia":
                        # Sale dinero de la cuenta de origen...
                        aplicar(cuenta, -monto, fecha)
                        # ...y entra en la de destino, si se pudo identificar.
                        destino = _resolver_cuenta_destino(tx, balances, cuenta)
                        if destino:
                            if balances[destino]["tipo"] in TIPOS_PASIVO:
                                aplicar(destino, -monto, fecha)  # Abona la deuda
                            else:
                                aplicar(destino, monto, fecha)
                        else:
                            # El dinero salió del origen y no entró en ninguna
                            # parte: el patrimonio parecería bajar de verdad.
                            ignorar(tx, "Transferencia sin cuenta destino reconocible")

            # ── Métricas agregadas ─────────────────────────────────────────
            tc = _deuda_tarjetas(balances)
            # Los préstamos no tienen tope del que deducir: van por
            # movimientos, como una tarjeta sin configurar. Por eso su
            # Balance_Inicial tiene que traer lo que se debe.
            deuda_prestamos = sum(deuda_de(v) for v in balances.values()
                                  if v["tipo"] == "Préstamo")
            total_ahorro = sum(v["balance"] for v in balances.values() if v["tipo"] in TIPOS_AHORRO)
            disponible   = sum(v["balance"] for v in balances.values() if v["tipo"] == "Cuenta de Ahorro")

            # ── Gasto del ciclo financiero en curso (del 14 al 13) ─────────
            gasto_mes = 0.0
            if not df_tx.empty and {"Fecha", "Tipo", "Monto"}.issubset(df_tx.columns):
                ini_ciclo, fin_ciclo_str = limites_ciclo()
                fechas = df_tx["Fecha"].astype(str)
                mask = (
                    (fechas >= ini_ciclo) & (fechas <= fin_ciclo_str) &
                    (df_tx["Tipo"] == "Egreso")
                )
                gasto_mes = float(df_tx.loc[mask, "Monto"].sum())

            # float() explícito: los tipos de numpy no son serializables a JSON.
            return {
                "balances":     balances,
                "deuda_tc":     abs(float(tc["deuda"])),
                "tope_tc":      float(tc["tope"]),
                "credito_disponible": float(tc["disponible"]),
                "tarjetas_deducidas": tc["deducidas"],
                "tarjetas_ajustadas": tc["ajustadas"],
                "deuda_prestamos": float(deuda_prestamos),
                "deuda_total":  abs(float(tc["deuda"])) + float(deuda_prestamos),
                "total_ahorro": float(total_ahorro),
                "disponible":   float(disponible),
                "gasto_mes":    gasto_mes,
                "tx_ignoradas": ignoradas,
            }
        except Exception as e:
            logger.error(f"Error al calcular balances: {e}")
            return {
                "balances": {}, "deuda_tc": 0, "tope_tc": 0,
                "credito_disponible": 0, "tarjetas_deducidas": 0,
                "tarjetas_ajustadas": 0,
                "total_ahorro": 0, "disponible": 0, "gasto_mes": 0,
                "tx_ignoradas": [],
            }

    def calcular_presupuesto_vs_real(self, df_tx_filtrado: pd.DataFrame, df_presup_filtrado: pd.DataFrame, df_cuentas=None) -> pd.DataFrame:
        """
        Compara presupuesto vs real usando datos pasados por el controlador en memoria.

        `df_cuentas` sirve para reconocer los pagos de deuda (transferencias a
        tarjetas o préstamos), que cuentan como gasto de la categoría «Deudas».
        Acepta el DataFrame de la hoja o los dicts del store; con None se lee
        de la caché de cuentas.
        """
        if df_presup_filtrado.empty or "Categoria" not in df_presup_filtrado.columns:
            return pd.DataFrame()

        df_presup = df_presup_filtrado.copy()
        # La hoja puede no tener todavía la columna Porcentaje_Tope.
        if "Porcentaje_Tope" not in df_presup.columns:
            df_presup["Porcentaje_Tope"] = 0.0
        if "Presupuesto_Asignado" not in df_presup.columns:
            df_presup["Presupuesto_Asignado"] = 0.0
        df_presup["Presupuesto_Asignado"] = pd.to_numeric(
            df_presup["Presupuesto_Asignado"], errors="coerce").fillna(0.0)
        df_presup["Porcentaje_Tope"] = pd.to_numeric(
            df_presup["Porcentaje_Tope"], errors="coerce").fillna(0.0)

        # 1. Agrupar los presupuestos si vienen de múltiples meses
        df_presup_agrupado = df_presup.groupby("Categoria").agg({
            "Presupuesto_Asignado": "sum",
            "Porcentaje_Tope": "mean"
        }).reset_index()

        # 2/3. Ingresos y egresos reales del periodo
        tiene_tx = (
            not df_tx_filtrado.empty
            and {"Tipo", "Monto", "Categoria"}.issubset(df_tx_filtrado.columns)
        )
        ingreso_total = 0.0
        if tiene_tx:
            df_tx = df_tx_filtrado.copy()
            df_tx["Monto"] = pd.to_numeric(df_tx["Monto"], errors="coerce").fillna(0.0)
            ingreso_total = float(df_tx[df_tx["Tipo"] == "Ingreso"]["Monto"].sum())
            df_egresos = df_tx[df_tx["Tipo"] == "Egreso"]
            gasto_real = df_egresos.groupby("Categoria")["Monto"].sum().reset_index()
            gasto_real.columns = ["Categoria", "Gasto_Real"]
        else:
            gasto_real = pd.DataFrame(columns=["Categoria", "Gasto_Real"])

        # Los pagos de deuda van como Transferencia (así abonan la cuenta
        # destino), pero consumen presupuesto igual que un Egreso: se suman al
        # gasto real de la categoría «Deudas».
        if df_cuentas is None:
            df_cuentas = self.get_cuentas()
        pagos = pagos_a_deudas(df_tx_filtrado, df_cuentas)
        if pagos > 0:
            fila = pd.DataFrame([{"Categoria": CATEGORIA_DEUDAS, "Gasto_Real": pagos}])
            gasto_real = (pd.concat([gasto_real, fila], ignore_index=True)
                          .groupby("Categoria", as_index=False)["Gasto_Real"].sum())

        # 4. Unir y calcular diferencias
        df_merged = df_presup_agrupado.merge(gasto_real, on="Categoria", how="left")
        df_merged["Gasto_Real"] = df_merged["Gasto_Real"].fillna(0)
        df_merged["Diferencia"] = df_merged["Presupuesto_Asignado"] - df_merged["Gasto_Real"]

        # Sin presupuesto asignado el % consumido es 0, no un número inflado
        # (antes se dividía entre 1, devolviendo el gasto entero como porcentaje).
        presup = df_merged["Presupuesto_Asignado"]
        df_merged["Pct_Consumido"] = (
            (df_merged["Gasto_Real"] / presup.where(presup > 0)).fillna(0) * 100
        ).round(1)

        df_merged["Pct_Ingreso_Real"] = (
            (df_merged["Gasto_Real"] / ingreso_total * 100).round(1)
            if ingreso_total > 0 else 0.0
        )

        def semaforo(row):
            tope, pct_ing, pct_presup = row["Porcentaje_Tope"], row["Pct_Ingreso_Real"], row["Pct_Consumido"]
            if tope > 0:
                if pct_ing > tope: return "rojo"
                elif pct_ing >= (tope * 0.8): return "amarillo"
                return "verde"
            if pct_presup >= 100: return "rojo"
            if pct_presup >= 80: return "amarillo"
            return "verde"

        df_merged["Semaforo"] = df_merged.apply(semaforo, axis=1)
        return df_merged

    def get_gastos_por_categoria_mes(self, mes_anio: str = None) -> pd.DataFrame:
        """
        Agrupa egresos por categoría en el mes actual para el donut chart.
        """
        df_tx = self.get_transacciones()
        if df_tx.empty:
            return pd.DataFrame()
        try:
            mes_str = _mes_anio_to_str(mes_anio) if mes_anio else datetime.now().strftime("%Y-%m")
            mask = (
                df_tx["Fecha"].astype(str).str.startswith(mes_str) &
                (df_tx["Tipo"] == "Egreso")
            )
            df_filtrado = df_tx.loc[mask].copy()
            if df_filtrado.empty:
                return pd.DataFrame()
            return df_filtrado.groupby("Categoria")["Monto"].sum().reset_index()
        except Exception as e:
            logger.error(f"Error al obtener gastos por categoría: {e}")
            return pd.DataFrame()
    def upsert_presupuesto(self, mes_anio: str, categoria: str, monto: float, porcentaje_tope: float) -> bool:
        """
        Busca si ya existe un presupuesto para el mes (MM-yyyy) y categoría indicados.
        Si existe, actualiza la fila. Si no existe, inserta una nueva.
        """
        ws = self._get_worksheet("presupuesto")
        if ws is None:
            return False
        
        try:
            records = ws.get_all_records()
            fila_existente = None
            
            for index, record in enumerate(records):
                # Validamos coincidencia exacta de texto: '06-2026' == '06-2026' y Categoría
                if str(record.get("Mes_Anio")) == str(mes_anio) and str(record.get("Categoria")) == str(categoria):
                    fila_existente = index + 2 
                    break
            
            valores = [mes_anio, categoria, monto, porcentaje_tope]
            
            if fila_existente:
                # Si existe, actualizamos exactamente esa fila
                ws.update(f"A{fila_existente}:D{fila_existente}", [valores])
                logger.info(f"Fila {fila_existente} actualizada para {categoria} en el mes {mes_anio}.")
            else:
                # Si no existe, la añadimos como nueva línea
                ws.append_row(valores)
                logger.info(f"Nueva línea insertada para {categoria} en el mes {mes_anio}.")

            # La caché queda obsoleta: la descartamos para que el cambio se vea ya.
            self.invalidar_cache()
            return True
            
        except Exception as e:
            logger.error(f"Error al hacer upsert en presupuesto: {e}")
            return False

    def copiar_presupuesto(self, origen: str, destino: str) -> int:
        """
        Copia al ciclo `destino` (MM-yyyy) las líneas del ciclo `origen`, para
        no tener que teclear categoría por categoría el presupuesto que viene.

        Solo añade las categorías que `destino` aún no tiene: lo que ya se haya
        puesto a mano para ese ciclo no se pisa. Una lectura y una escritura,
        no una por categoría (la cuota de Google Sheets es por minuto).

        Devuelve cuántas líneas copió (0 si no había nada que copiar), o -1 si
        falló.
        """
        ws = self._get_worksheet("presupuesto")
        if ws is None:
            return -1
        try:
            registros = ws.get_all_records()
            ya_puestas = {str(r.get("Categoria")) for r in registros
                          if str(r.get("Mes_Anio")) == str(destino)}
            nuevas = [[destino, str(r.get("Categoria")),
                       _parse_monto(r.get("Presupuesto_Asignado")),
                       _parse_monto(r.get("Porcentaje_Tope"))]
                      for r in registros
                      if str(r.get("Mes_Anio")) == str(origen)
                      and str(r.get("Categoria")) not in ya_puestas]
            if nuevas:
                ws.append_rows(nuevas)
                logger.info(f"Presupuesto copiado de {origen} a {destino}: "
                            f"{len(nuevas)} línea(s).")
                self.invalidar_cache()
            return len(nuevas)
        except Exception as e:
            logger.error(f"Error al copiar el presupuesto de {origen} a {destino}: {e}")
            return -1

    # ══════════════════════════════════════════════════════════════════════════
    #  CATEGORÍAS — CRUD
    # ══════════════════════════════════════════════════════════════════════════

    def get_categorias(self) -> dict:
        """{'Ingreso': [...], 'Egreso': [...], 'Transferencia': [...]}.

        Si la hoja no se puede leer o está vacía, devuelve las de marca.py: un
        desplegable de categorías vacío deja la app inservible, así que aquí
        nunca se devuelve un tipo sin opciones.
        """
        df = self._leer_cacheado("categorias", self._cargar_categorias)
        salida = {tipo: [] for tipo in marca.CATEGORIAS}

        if df is not None:
            for _, fila in df.iterrows():
                tipo = str(fila.get("Tipo", "")).strip()
                cat = str(fila.get("Categoria", "")).strip()
                if tipo in salida and cat and cat not in salida[tipo]:
                    salida[tipo].append(cat)

        for tipo, lista in salida.items():
            if not lista:
                salida[tipo] = list(marca.CATEGORIAS[tipo])
        return salida

    def _cargar_categorias(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("categorias")
        if ws is None:
            return None
        try:
            data = ws.get_all_records(expected_headers=COLS_CATEGORIAS)
            df = pd.DataFrame(data) if data else _empty_df(COLS_CATEGORIAS)
            for col in COLS_CATEGORIAS:
                if col not in df.columns:
                    df[col] = ""
            logger.info(f"Leídas {len(df)} categorías.")
            return df
        except Exception as e:
            logger.error(f"Error al leer categorías: {e}")
            return None

    def add_categoria(self, tipo: str, nombre: str) -> tuple:
        """Añade una categoría. Devuelve (ok, motivo) para poder explicar el no."""
        tipo = str(tipo or "").strip()
        nombre = " ".join(str(nombre or "").split())   # sin dobles espacios

        if tipo not in marca.CATEGORIAS:
            return False, f"'{tipo}' no es un tipo de movimiento."
        if not nombre:
            return False, "Escribe un nombre para la categoría."
        if len(nombre) > 40:
            return False, "El nombre no puede pasar de 40 caracteres."

        actuales = self.get_categorias().get(tipo, [])
        # Sin distinguir mayúsculas: 'Casa' y 'casa' serían dos entradas en el
        # desplegable y una sola en la cabeza de quien las usa.
        if any(c.lower() == nombre.lower() for c in actuales):
            return False, f"'{nombre}' ya está en {tipo}."

        ws = self._get_worksheet("categorias")
        if ws is None:
            return False, "No se pudo abrir la hoja de categorías."
        try:
            ws.append_row([tipo, nombre], value_input_option="USER_ENTERED")
            self.invalidar_cache()
            logger.info(f"Categoría añadida: {tipo} / {nombre}.")
            return True, f"'{nombre}' añadida a {tipo}."
        except Exception as e:
            logger.error(f"Error al añadir la categoría {nombre}: {e}")
            return False, "No se pudo guardar la categoría."

    def categoria_en_uso(self, nombre: str) -> int:
        """Cuántas transacciones usan esa categoría."""
        df = self.get_transacciones(limit=None)
        if df is None or df.empty or "Categoria" not in df.columns:
            return 0
        return int((df["Categoria"].astype(str).str.strip().str.lower()
                    == str(nombre).strip().lower()).sum())

    def delete_categoria(self, tipo: str, nombre: str) -> tuple:
        """Quita una categoría. Devuelve (ok, motivo).

        Se niega si hay movimientos que la usan: el histórico seguiría
        enseñándola pero ya no se podría elegir, y el presupuesto del ciclo
        apuntaría a una categoría que no existe en ningún desplegable. Antes de
        quitarla hay que reclasificar esos movimientos.
        """
        tipo = str(tipo or "").strip()
        nombre = str(nombre or "").strip()

        actuales = self.get_categorias().get(tipo, [])
        if not any(c.lower() == nombre.lower() for c in actuales):
            return False, f"'{nombre}' no está en {tipo}."
        if len(actuales) <= 1:
            return False, (f"{tipo} se quedaría sin categorías. "
                           f"Añade otra antes de quitar esta.")

        usos = self.categoria_en_uso(nombre)
        if usos:
            return False, (f"'{nombre}' la usan {usos} movimiento(s). "
                           f"Cámbiales la categoría antes de quitarla.")

        ws = self._get_worksheet("categorias")
        if ws is None:
            return False, "No se pudo abrir la hoja de categorías."
        try:
            # De abajo arriba: borrar una fila mueve las de debajo, y de arriba
            # abajo los índices que quedan por borrar dejarían de ser válidos.
            filas = ws.get_all_values()
            objetivo = [i for i, f in enumerate(filas[1:], start=2)
                        if len(f) >= 2 and f[0].strip() == tipo
                        and f[1].strip().lower() == nombre.lower()]
            if not objetivo:
                return False, f"No encontré '{nombre}' en la hoja."
            for i in reversed(objetivo):
                ws.delete_rows(i)
            self.invalidar_cache()
            logger.info(f"Categoría quitada: {tipo} / {nombre}.")
            return True, f"'{nombre}' quitada de {tipo}."
        except Exception as e:
            logger.error(f"Error al quitar la categoría {nombre}: {e}")
            return False, "No se pudo quitar la categoría."


    # ══════════════════════════════════════════════════════════════════════════
    #  ACCESO — la contraseña que la pareja se cambia desde la app
    # ══════════════════════════════════════════════════════════════════════════

    def get_claves(self) -> dict:
        """{nombre: {'hash': ..., 'firma': ...}} de quien se la haya cambiado.

        Quien no aparezca entra con la contraseña del entorno. Devolver un dict
        vacío ante cualquier problema es lo correcto aquí: se cae en la del
        entorno, que siempre existe, en lugar de dejar a nadie fuera.
        """
        df = self._leer_cacheado("acceso", self._cargar_acceso)
        if df is None:
            return {}

        claves = {}
        for _, fila in df.iterrows():
            nombre = str(fila.get("Usuario", "")).strip()
            guardado = str(fila.get("Hash", "")).strip()
            if nombre and guardado:
                claves[nombre] = {"hash": guardado,
                                  "firma": str(fila.get("Firma", "")).strip()}
        return claves

    def _cargar_acceso(self) -> Optional[pd.DataFrame]:
        ws = self._get_worksheet("acceso")
        if ws is None:
            return None
        try:
            data = ws.get_all_records(expected_headers=COLS_ACCESO)
            df = pd.DataFrame(data) if data else _empty_df(COLS_ACCESO)
            for col in COLS_ACCESO:
                if col not in df.columns:
                    df[col] = ""
            # A propósito no se registra cuántas son: el número de contraseñas
            # cambiadas no tiene por qué quedar en el log.
            return df
        except Exception as e:
            logger.error(f"Error al leer la hoja de acceso: {e}")
            return None

    def guardar_clave(self, nombre: str, hash_clave: str, firma: str) -> bool:
        """Guarda (o reemplaza) el hash firmado de esa persona."""
        ws = self._get_worksheet("acceso")
        if ws is None:
            return False
        try:
            fila = [nombre, hash_clave, firma,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")]
            filas = ws.get_all_values()
            for i, actual in enumerate(filas[1:], start=2):
                if actual and str(actual[0]).strip() == nombre:
                    ws.update(range_name=f"A{i}:D{i}", values=[fila])
                    break
            else:
                ws.append_row(fila, value_input_option="USER_ENTERED")
            self.invalidar_cache()
            # Sin el hash ni la firma en el log: no aportan y es material
            # sensible que acabaría en los registros del alojamiento.
            logger.info(f"Contraseña de {nombre} actualizada.")
            return True
        except Exception as e:
            logger.error(f"Error al guardar la contraseña de {nombre}: {e}")
            return False


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                       FUNCIONES AUXILIARES                                ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

# ── Ciclo financiero ─────────────────────────────────────────────────────────

def inicio_ciclo(fecha=None) -> date:
    """
    Primer día del ciclo financiero que contiene `fecha`.

    Con DIA_INICIO_CICLO=14, el 2026-09-20 cae en el ciclo que empieza el
    2026-09-14, y el 2026-09-05 en el que empieza el 2026-08-14.
    """
    if fecha is None:
        fecha = date.today()
    elif isinstance(fecha, datetime):
        fecha = fecha.date()
    elif isinstance(fecha, str):
        try:
            fecha = datetime.strptime(fecha[:10], "%Y-%m-%d").date()
        except ValueError:
            fecha = date.today()

    if fecha.day >= DIA_INICIO_CICLO:
        return date(fecha.year, fecha.month, DIA_INICIO_CICLO)
    # Mes anterior
    anio, mes = (fecha.year - 1, 12) if fecha.month == 1 else (fecha.year, fecha.month - 1)
    return date(anio, mes, DIA_INICIO_CICLO)


def fin_ciclo(inicio: date) -> date:
    """Último día del ciclo que empieza en `inicio` (el 13 del mes siguiente)."""
    anio, mes = (inicio.year + 1, 1) if inicio.month == 12 else (inicio.year, inicio.month + 1)
    return date(anio, mes, DIA_INICIO_CICLO) - timedelta(days=1)


def limites_ciclo(fecha=None):
    """(inicio, fin) del ciclo que contiene `fecha`, como cadenas ISO."""
    ini = inicio_ciclo(fecha)
    return ini.isoformat(), fin_ciclo(ini).isoformat()


def etiqueta_ciclo(fecha=None) -> str:
    """
    Etiqueta 'MM-YYYY' del ciclo, tomada de su mes de INICIO.

    El ciclo 14-sep → 13-oct se etiqueta '09-2026' porque lo financian los
    sueldos de septiembre, que es como la pareja lo piensa.
    """
    ini = inicio_ciclo(fecha)
    return f"{ini.month:02d}-{ini.year}"


def desplazar_ciclos(inicio: date, n: int) -> date:
    """Devuelve el inicio del ciclo n posiciones después (o antes, si n<0)."""
    total = inicio.year * 12 + (inicio.month - 1) + n
    return date(total // 12, total % 12 + 1, DIA_INICIO_CICLO)


def _empty_df(columns: list) -> pd.DataFrame:
    """Retorna un DataFrame vacío con las columnas especificadas."""
    return pd.DataFrame(columns=columns)


def _generar_id_tx() -> str:
    """
    Genera un ID único para cada transacción: TX-YYYYMMDD-HHMMSS-xxxxxx

    El sufijo aleatorio es imprescindible: con solo precisión de segundos, dos
    registros hechos en el mismo segundo (o desde los dos workers de gunicorn)
    compartían ID, y editar o eliminar afectaba a la transacción equivocada.
    """
    return f"TX-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"


def _parse_monto(valor) -> float:
    """
    Convierte a float un monto que puede venir como número o como texto con
    separadores ('1,234.56', '1.234,56', 'RD$ 1 234'). Devuelve 0.0 si no es
    interpretable, en lugar de reventar o producir un valor incorrecto.
    """
    if valor is None:
        return 0.0
    if isinstance(valor, bool):
        return 0.0
    if isinstance(valor, (int, float)):
        return 0.0 if pd.isna(valor) else float(valor)

    txt = str(valor).strip()
    # El símbolo del cliente va primero: con MONEDA='€', un '€ 1,234'
    # escrito a mano en la hoja se leería como 0 si no se quita aquí.
    for basura in (marca.MONEDA, "RD$", "US$", "$", " ", "\u00a0"):
        txt = txt.replace(basura, "")
    if not txt:
        return 0.0

    negativo = txt.startswith("-") or (txt.startswith("(") and txt.endswith(")"))
    txt = txt.strip("()").lstrip("+-")

    if "," in txt and "." in txt:
        # El separador que aparece más a la derecha es el decimal.
        if txt.rfind(",") > txt.rfind("."):
            txt = txt.replace(".", "").replace(",", ".")
        else:
            txt = txt.replace(",", "")
    elif "," in txt:
        entero, _, decimales = txt.rpartition(",")
        # 1 o 2 dígitos tras la coma => coma decimal; si no, separador de miles.
        txt = (f"{entero.replace(',', '')}.{decimales}"
               if len(decimales) in (1, 2) else txt.replace(",", ""))

    try:
        numero = float(txt)
    except ValueError:
        return 0.0
    return -numero if negativo else numero


def _parse_dia(valor) -> int:
    """Día del mes (1–31) de una celda; 0 si está vacía o no tiene sentido."""
    dia = int(_parse_monto(valor))
    return dia if 1 <= dia <= 31 else 0


def _fecha_iso(valor) -> str:
    """
    'AAAA-MM-DD' de una fecha de la hoja, o '' si no se entiende.

    La app escribe 2026-12-05, pero Sheets lo guarda como fecha y lo devuelve
    con su formato regional, día primero: 05/12/2026. Comparar eso como texto
    con las fechas de los movimientos daba resultados al azar.
    """
    txt = str(valor or "").strip()
    try:
        if "/" in txt:
            dia, mes, anio = (int(p) for p in txt.split()[0].split("/"))
            return date(anio, mes, dia).isoformat()
        return date.fromisoformat(txt[:10]).isoformat()
    except ValueError:
        return ""


def _celda_cuenta(columna: str, valor):
    """Valor tal y como se escribe en la hoja de cuentas."""
    if columna in COLS_CUENTAS_TEXTO:
        return str(valor or "").strip()
    if columna in COLS_CUENTAS_FECHAS_TC:
        return _parse_dia(valor) or ""
    if valor in (None, ""):
        return ""
    return _parse_monto(valor)


def deuda_de(datos: dict) -> float:
    """
    Lo que se debe en una cuenta de pasivo, tal y como se enseña.

    Una sola definición para todo el que necesite la cifra —el KPI de Deuda
    Total y la tabla de Deudas y Pasivos—, porque en cuanto hubo dos, las dos
    vistas se contradijeron.

    Si `_deuda_tarjetas` dedujo la deuda del tope, esa manda. Si no (una
    tarjeta sin tope, o un préstamo, que no tiene del que deducir), es el saldo
    de los movimientos, que en un pasivo va en positivo.
    """
    deducida = datos.get("deuda")
    if deducida is not None:
        return float(deducida)
    return abs(float(datos.get("balance") or 0))


def _deuda_tarjetas(balances: dict) -> tuple:
    """
    Deuda, tope y crédito disponible del conjunto de tarjetas de crédito.

    Dos formas de saber cuánto se debe, y se prefiere la primera:

    1. **Tope menos disponible.** Si la tarjeta tiene `Limite_Credito` escrito
       en la hoja, la deuda sale de restarle el `Disponible_Credito` que dice
       el banco. Es la cifra real, con sus intereses y sus cargos, y no se
       desvía porque a alguien se le olvidara apuntar una compra.
    2. **Sumando los movimientos.** Si no hay tope, se usa el saldo que la app
       ha ido calculando, como hasta ahora. Así una tarjeta sin configurar
       sigue contando.

    Con la fecha del disponible puesta (`Disponible_Actualizado`), a la cifra
    del banco se le suma lo registrado DESPUÉS de esa fecha: así un pago a la
    tarjeta se ve al momento, sin esperar a volver a mirar el banco. Sin fecha
    no se ajusta nada, porque no se sabría qué movimientos ya estaban
    incluidos y se contarían dos veces.

    Además de sumar el total, **escribe en cada tarjeta deducida su propia
    deuda** (`datos["deuda"]`). Es lo que deja que la tabla de "Deudas y
    Pasivos" enseñe exactamente las cifras que suma el KPI: mientras la tabla
    sacaba su número por su cuenta, sumando movimientos, las dos vistas de la
    misma página se contradecían. La tarjeta sin tope no lleva esa clave, y
    quien la muestre sabe así que ahí solo hay saldo de movimientos.

    Devuelve un dict con deuda, tope, disponible y cuántas tarjetas usaron cada
    forma.
    """
    deducida = tope = disponible = 0.0
    por_movimientos = 0.0
    deducidas = ajustadas = 0

    for nombre, datos in balances.items():
        if datos.get("tipo") != "Tarjeta de Crédito":
            continue

        limite = float(datos.get("limite") or 0)
        if limite <= 0:
            por_movimientos += float(datos.get("balance") or 0)
            continue

        libre = float(datos.get("disponible_tc") or 0)
        # Un disponible mayor que el tope solo puede ser una errata al
        # teclear: se muestra deuda cero, que canta lo bastante.
        if libre > limite:
            logger.warning(f"'{nombre}': el disponible ({libre}) supera al "
                           f"tope ({limite}). Revisa la hoja de cuentas.")

        usada = max(0.0, limite - libre)
        # Lo movido después va en el mismo signo que el saldo de un pasivo:
        # positivo si se gastó más, negativo si se pagó.
        movido = float(datos.get("movido_despues") or 0)
        if movido:
            usada = max(0.0, min(limite, usada + movido))
            ajustadas += 1

        # La cifra de esta tarjeta, para que quien la enseñe suelta no tenga
        # que volver a deducirla (y se desvíe del total).
        datos["deuda"] = usada

        deducida += usada
        tope += limite
        disponible += limite - usada
        deducidas += 1

    # El abs() va sobre la suma, no sobre cada tarjeta: es como se ha calculado
    # siempre, y así una tarjeta pagada de más compensa a otra con deuda.
    return {
        "deuda": deducida + abs(por_movimientos),
        "tope": tope,
        "disponible": disponible,
        "deducidas": deducidas,
        "ajustadas": ajustadas,
    }


def _resolver_cuenta_destino(tx, balances: dict, origen: str) -> Optional[str]:
    """
    Identifica la cuenta que recibe el dinero en una transferencia.

    Se busca en la columna opcional 'Cuenta_Destino' y, si no existe, en
    'Subcategoria' (donde la guía de registro pide anotar la cuenta destino).
    Solo se acepta si coincide con una cuenta registrada, así que si no se
    indica nada el comportamiento es el de antes: solo se descuenta del origen.
    """
    for campo in ("Cuenta_Destino", "Subcategoria"):
        destino = str(tx.get(campo, "") or "").strip()
        if destino and destino != origen and destino in balances:
            return destino
    return None


def mapa_tipos_cuenta(cuentas) -> dict:
    """
    Mapa Nombre_Cuenta → Tipo_Cuenta, saneado (sin espacios de más).

    Acepta el DataFrame de la hoja o la lista de dicts del store; solo mira
    Nombre_Cuenta y Tipo_Cuenta. El strip no es cosmético: el tipo llega de
    una celda tecleada a mano, y con «Tarjeta de Crédito » (espacio final) el
    presupuesto y los saldos clasificarían la misma cuenta al revés.
    """
    if cuentas is None:
        filas = []
    elif isinstance(cuentas, pd.DataFrame):
        filas = cuentas.to_dict("records")
    else:
        filas = list(cuentas)

    tipos = {}
    for c in filas:
        nombre = str(c.get("Nombre_Cuenta", "") or "").strip()
        if nombre:
            tipos[nombre] = str(c.get("Tipo_Cuenta", "") or "").strip()
    return tipos


def es_pago_de_deuda(tx, tipos: dict) -> bool:
    """
    True si la transacción abona una deuda declarada: una Transferencia que
    sale de una cuenta registrada que no es pasivo y entra en un pasivo.

    El mismo criterio que usa `calcular_balances` para abonar la deuda: si el
    pago no abona —origen sin registrar, que calcular_balances descarta
    entero, o destino irreconocible—, tampoco debe consumir presupuesto. Y
    pagar una deuda con otra no cuenta: mueve la deuda de sitio, pero del
    ciclo no sale dinero.
    """
    if tx.get("Tipo") != "Transferencia":
        return False
    origen = str(tx.get("Cuenta_Origen", "") or "").strip()
    if origen not in tipos or tipos[origen] in TIPOS_PASIVO:
        return False
    destino = _resolver_cuenta_destino(tx, tipos, origen)
    return destino is not None and tipos[destino] in TIPOS_PASIVO


def pagos_a_deudas(df_tx: pd.DataFrame, cuentas) -> float:
    """
    Total transferido a cuentas de pasivo en `df_tx`: los pagos de deuda.

    Un pago de tarjeta o de préstamo se registra como Transferencia, que es lo
    que hace bajar la deuda de la cuenta destino. Pero para el presupuesto ES
    un gasto: ese dinero salió del ciclo y no vuelve. Mientras solo contaban
    los Egresos, pagar la deuda dejaba la categoría «Deudas» del presupuesto
    intacta, como si no se hubiera pagado nada.

    Qué cuenta y qué no, lo decide `es_pago_de_deuda`; `cuentas` acepta lo
    mismo que `mapa_tipos_cuenta`.
    """
    if df_tx is None or len(df_tx) == 0:
        return 0.0
    if not {"Tipo", "Monto"}.issubset(df_tx.columns):
        return 0.0

    tipos = mapa_tipos_cuenta(cuentas)
    if not tipos:
        return 0.0

    total = 0.0
    for _, tx in df_tx.iterrows():
        if es_pago_de_deuda(tx, tipos):
            total += _parse_monto(tx.get("Monto", 0))
    return float(total)


def _sanitize_transacciones(df: pd.DataFrame) -> pd.DataFrame:
    """Limpia y tipifica el DataFrame de transacciones."""
    if "Fecha" in df.columns:
        df["Fecha"] = pd.to_datetime(df["Fecha"], errors="coerce").dt.strftime("%Y-%m-%d")
    if "Monto" in df.columns:
        # _parse_monto entiende tanto '1.234,56' como '1,234.56'. El reemplazo
        # anterior (',' -> '.') convertía '1,234.56' en '1.234.56' => NaN => 0.
        df["Monto"] = df["Monto"].map(_parse_monto)
    return df


def _mes_anio_to_str(mes_anio: str) -> str:
    """Convierte '06-2026' a '2026-06' para comparar con fechas ISO."""
    try:
        partes = mes_anio.split("-")
        return f"{partes[1]}-{partes[0]}"
    except Exception:
        return datetime.now().strftime("%Y-%m")


# ── Instancia global (singleton) ─────────────────────────────────────────────
db = GoogleSheetsDB()
