"""La caché evita agotar la cuota de Google Sheets (60 lecturas/minuto)."""

import time
import threading

import pytest

import database as D


class HojaFalsa:
    """Cuenta cuántas veces se pide de verdad la hoja."""

    def __init__(self, filas, contador, nombre):
        self.filas, self.contador, self.nombre = filas, contador, nombre

    def get_all_records(self, expected_headers=None):
        self.contador[self.nombre] = self.contador.get(self.nombre, 0) + 1
        return [dict(f) for f in self.filas]

    def append_row(self, fila, value_input_option=None): pass
    def delete_rows(self, fila): pass
    def update(self, rango=None, valores=None, value_input_option=None,
               range_name=None, values=None): pass

    def find(self, valor, in_column=None):
        return type("Celda", (), {"row": 2})()

    def row_values(self, n):
        cabecera = list(self.filas[0].keys()) if self.filas else []
        if n == 1:
            return cabecera
        return [self.filas[n - 2].get(c, "") for c in cabecera]

    def col_values(self, n):
        cabecera = self.row_values(1)
        return [cabecera[n - 1]] + [f.get(cabecera[n - 1], "") for f in self.filas]


@pytest.fixture
def db_con_hojas():
    """Una GoogleSheetsDB real, pero con hojas falsas que cuentan lecturas."""
    db = D.GoogleSheetsDB()
    contador = {}
    hojas = {
        "transacciones": HojaFalsa([{"ID_Tx": "TX-1", "Fecha": "2026-09-01",
                                     "Responsable": "Jose", "Tipo": "Egreso",
                                     "Categoria": "Hogar", "Subcategoria": "",
                                     "Cuenta_Origen": "TC Qik", "Detalle": "x",
                                     "Monto": 100}], contador, "transacciones"),
        "cuentas": HojaFalsa([{"Nombre_Cuenta": "TC Qik",
                               "Tipo_Cuenta": "Tarjeta de Crédito",
                               "Balance_Inicial": 0}], contador, "cuentas"),
        "presupuesto": HojaFalsa([
            {"Mes_Anio": "09-2026", "Categoria": "Hogar",
             "Presupuesto_Asignado": 5000, "Porcentaje_Tope": 0},
            {"Mes_Anio": "08-2026", "Categoria": "Hogar",
             "Presupuesto_Asignado": 4000, "Porcentaje_Tope": 0}], contador, "presupuesto"),
        "validaciones": HojaFalsa([], contador, "validaciones"),
    }
    db._get_worksheet = lambda clave: hojas[clave]
    return db, contador


def test_las_lecturas_repetidas_no_vuelven_a_la_api(db_con_hojas):
    db, contador = db_con_hojas
    for _ in range(5):
        db.get_transacciones(); db.get_cuentas(); db.get_presupuesto()

    assert contador == {"transacciones": 1, "cuentas": 1, "presupuesto": 1}


def test_pedir_500_o_todas_cuesta_una_sola_lectura(db_con_hojas):
    db, contador = db_con_hojas
    db.get_transacciones(limit=500)
    db.get_transacciones(limit=None)
    db.get_transacciones(limit=1)

    assert contador["transacciones"] == 1


def test_filtrar_el_presupuesto_por_mes_no_cuesta_una_llamada(db_con_hojas):
    db, contador = db_con_hojas
    todo = db.get_presupuesto()
    septiembre = db.get_presupuesto("09-2026")

    assert contador["presupuesto"] == 1
    assert len(todo) == 2 and len(septiembre) == 1


@pytest.mark.parametrize("metodo, args", [
    ("insertar_transaccion", ({"Monto": 1},)),
    ("actualizar_transaccion", ("TX-1", {"Monto": 1})),
    ("eliminar_transaccion", ("TX-1",)),
    ("insertar_cuenta", ({"Nombre_Cuenta": "X"},)),
    ("actualizar_cuenta", ("TC Qik", {"Dia_Corte": 5})),
    ("eliminar_cuenta", ("TC Qik",)),
    ("insertar_presupuesto", ({"Mes_Anio": "09-2026"},)),
    ("registrar_validacion", ("2026-09-12", "Jose", "completo")),
])
def test_cada_escritura_invalida_la_cache(db_con_hojas, metodo, args):
    # Si no, un gasto recién guardado no se vería hasta que venciera el TTL.
    db, contador = db_con_hojas
    db.get_transacciones(); db.get_cuentas(); db.get_presupuesto()
    antes = dict(contador)

    getattr(db, metodo)(*args)
    db.get_transacciones(); db.get_cuentas(); db.get_presupuesto()

    assert any(contador.get(k, 0) > antes.get(k, 0) for k in antes)


def test_el_ttl_expira(db_con_hojas, monkeypatch):
    db, contador = db_con_hojas
    monkeypatch.setattr(D, "CACHE_TTL", 0.3)

    db.get_cuentas(); db.get_cuentas()
    assert contador["cuentas"] == 1

    time.sleep(0.45)
    db.get_cuentas()
    assert contador["cuentas"] == 2


def test_se_puede_desactivar(db_con_hojas, monkeypatch):
    db, contador = db_con_hojas
    monkeypatch.setattr(D, "CACHE_TTL", 0)

    for _ in range(3):
        db.get_cuentas()
    assert contador["cuentas"] == 3


def test_mutar_el_resultado_no_corrompe_la_cache(db_con_hojas):
    db, _ = db_con_hojas
    primera = db.get_cuentas()
    primera.loc[0, "Nombre_Cuenta"] = "DESTROZADO"
    primera["ColumnaBasura"] = 1

    segunda = db.get_cuentas()
    assert segunda.loc[0, "Nombre_Cuenta"] == "TC Qik"
    assert "ColumnaBasura" not in segunda.columns


def test_es_segura_entre_hilos(db_con_hojas):
    # La app corre con varios hilos (gunicorn gthread).
    db, contador = db_con_hojas
    errores = []

    def trabajar():
        try:
            for _ in range(25):
                db.get_transacciones(); db.get_cuentas(); db.get_presupuesto("09-2026")
        except Exception as e:  # pragma: no cover
            errores.append(repr(e))

    hilos = [threading.Thread(target=trabajar) for _ in range(12)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()

    assert not errores
    assert all(v <= 1 for v in contador.values()), "hubo estampida de lecturas"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                 UN FALLO DE CACHÉ, UNA SOLA LECTURA                       ║
# ╚═══════════════════════════════════════════════════════════════════════════╝
# `test_es_segura_entre_hilos` ya apuntaba aquí, pero solo cazaba el fallo
# cuando la máquina iba cargada: en la CI saltaba una de cada quince veces y en
# local casi nunca. Estas lo provocan siempre.


class HojaLenta(HojaFalsa):
    """Como HojaFalsa, pero la lectura tarda: abre la ventana de la carrera."""

    def __init__(self, *args, tardanza=0.25, **kwargs):
        super().__init__(*args, **kwargs)
        self.tardanza = tardanza

    def get_all_records(self, expected_headers=None):
        # Se cuenta ANTES de dormir: así el contador refleja a cuántos hilos se
        # dejó entrar, que es lo que se quiere medir.
        filas = super().get_all_records(expected_headers)
        time.sleep(self.tardanza)
        return filas


@pytest.fixture
def db_lenta():
    db = D.GoogleSheetsDB()
    contador = {}
    hoja = HojaLenta([{"Nombre_Cuenta": "TC Qik",
                       "Tipo_Cuenta": "Tarjeta de Crédito",
                       "Balance_Inicial": 0}], contador, "cuentas")
    db._get_worksheet = lambda clave: hoja
    return db, contador


def test_con_la_cache_fria_solo_lee_un_hilo(db_lenta):
    """
    Ocho hilos piden la misma hoja a la vez y la lectura tarda un cuarto de
    segundo. Sin cerrojo de carga, los ocho fallan la caché y los ocho salen a
    leer: es la estampida que la caché existe para evitar, y con la cuota de
    Google Sheets en 60 lecturas por minuto se paga cara.
    """
    db, contador = db_lenta
    listos = threading.Barrier(8)

    def trabajar():
        listos.wait()          # que arranquen todos a la vez, no en fila
        db.get_cuentas()

    hilos = [threading.Thread(target=trabajar) for _ in range(8)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()

    assert contador["cuentas"] == 1, (
        f"leyeron {contador['cuentas']} hilos la misma hoja en vez de uno")


def test_los_que_esperan_reciben_los_datos_igual(db_lenta):
    # Esperar al que lee no puede salir gratis a cambio de devolver un vacío.
    db, _ = db_lenta
    listos = threading.Barrier(6)
    resultados = []

    def trabajar():
        listos.wait()
        resultados.append(db.get_cuentas())

    hilos = [threading.Thread(target=trabajar) for _ in range(6)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()

    assert len(resultados) == 6
    for df in resultados:
        assert list(df["Nombre_Cuenta"]) == ["TC Qik"]


def test_una_lectura_fallida_no_se_cachea(db_con_hojas):
    """
    Si la hoja no se pudo leer, el siguiente que pase tiene que reintentarlo.
    Cachear el vacío dejaría la app en blanco durante todo el TTL por un
    tropiezo de un segundo.
    """
    db, contador = db_con_hojas

    # Así es como avisa `_get_worksheet` de que no pudo abrir la hoja.
    original, db._get_worksheet = db._get_worksheet, lambda clave: None
    assert db.get_cuentas().empty

    db._get_worksheet = original
    assert list(db.get_cuentas()["Nombre_Cuenta"]) == ["TC Qik"]
    assert contador["cuentas"] == 1, "la segunda vez sí leyó"


def test_cada_hoja_tiene_su_propio_cerrojo(db_con_hojas):
    # Que una hoja lenta no atasque la lectura de otra.
    db, _ = db_con_hojas

    assert db._cerrojo_de("cuentas") is db._cerrojo_de("cuentas")
    assert db._cerrojo_de("cuentas") is not db._cerrojo_de("transacciones")
