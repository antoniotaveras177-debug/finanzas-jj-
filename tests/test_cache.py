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
    def update(self, rango, valores, value_input_option=None): pass

    def find(self, valor, in_column=None):
        return type("Celda", (), {"row": 2})()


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
