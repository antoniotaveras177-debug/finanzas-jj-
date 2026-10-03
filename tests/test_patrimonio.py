"""El estado patrimonial suma, resta las deudas, y avisa de lo que no pudo aplicar.

Antes enseñaba las cuentas una a una, sin ninguna cifra de patrimonio que
pudiera bajar, y una transacción con la cuenta mal escrita se saltaba en
silencio: el saldo no se movía y nadie sabía por qué.
"""

import json

from conftest import DobleDB, dia_de_ciclo

CUENTAS = [
    {"Nombre_Cuenta": "Banco Popular", "Tipo_Cuenta": "Cuenta de Ahorro",
     "Balance_Inicial": 50000},
    {"Nombre_Cuenta": "Efectivo", "Tipo_Cuenta": "Cuenta de Ahorro",
     "Balance_Inicial": 3000},
    {"Nombre_Cuenta": "Visa Gold", "Tipo_Cuenta": "Tarjeta de Crédito",
     "Balance_Inicial": 12000},
]


def tx(tipo, cuenta, monto, destino="", categoria="Hogar", id_tx="T1"):
    return {"ID_Tx": id_tx, "Fecha": dia_de_ciclo(2), "Tipo": tipo,
            "Categoria": categoria, "Subcategoria": destino,
            "Cuenta_Origen": cuenta, "Monto": monto}


def ignoradas(transacciones):
    db = DobleDB(transacciones=transacciones, cuentas=CUENTAS)
    return db.calcular_balances()["tx_ignoradas"]


def textos_de(componente):
    return json.dumps(componente, default=lambda o: o.to_plotly_json(),
                      ensure_ascii=False)


# ── Qué se ignora, y por qué ─────────────────────────────────────────────────

def test_una_cuenta_mal_escrita_queda_anotada_con_su_motivo():
    # Antes se saltaba sin decir nada: el saldo no se movía y no había pista.
    resultado = ignoradas([tx("Egreso", "banco popular", 1000, id_tx="X9")])
    assert len(resultado) == 1
    assert resultado[0]["id"] == "X9"
    assert "banco popular" in resultado[0]["motivo"]


def test_un_tipo_desconocido_queda_anotado():
    resultado = ignoradas([tx("egreso", "Banco Popular", 1000)])
    assert len(resultado) == 1
    assert "egreso" in resultado[0]["motivo"]


def test_una_transferencia_sin_destino_queda_anotada():
    # Sale del origen y no entra en ninguna parte.
    resultado = ignoradas([tx("Transferencia", "Banco Popular", 1000,
                              categoria="Ahorro")])
    assert len(resultado) == 1
    assert "destino" in resultado[0]["motivo"]


def test_lo_que_se_aplica_bien_no_se_anota():
    resultado = ignoradas([
        tx("Egreso", "Banco Popular", 1000, id_tx="A"),
        tx("Transferencia", "Banco Popular", 500, "Efectivo", id_tx="B"),
        tx("Transferencia", "Banco Popular", 700, "Visa Gold", id_tx="C"),
    ])
    assert resultado == []


def test_una_fila_en_blanco_de_la_hoja_no_es_un_error():
    vacia = {"ID_Tx": "", "Fecha": "", "Tipo": "", "Categoria": "",
             "Subcategoria": "", "Cuenta_Origen": "", "Monto": ""}
    assert ignoradas([vacia]) == []


def test_ignorar_una_transaccion_no_cambia_los_saldos():
    # Se sigue saltando, como siempre: lo nuevo es que se avisa.
    db = DobleDB(transacciones=[tx("Egreso", "banco popular", 1000)],
                 cuentas=CUENTAS)
    assert db.calcular_balances()["balances"]["Banco Popular"]["balance"] == 50000


# ── La tarjeta «Estado Patrimonial» ──────────────────────────────────────────

def pintar(app_mod, transacciones):
    balances = DobleDB(transacciones=transacciones,
                       cuentas=CUENTAS).calcular_balances()
    activos, pasivos = app_mod.actualizar_patrimonio(balances)
    return textos_de(activos), textos_de(pasivos)


def test_el_patrimonio_neto_es_activos_menos_deudas(app_mod):
    # 50.000 + 3.000 de activos, 12.000 de deuda en la Visa.
    activos, pasivos = pintar(app_mod, [])
    assert "Total activos" in activos and "RD$ 53,000.00" in activos
    assert "Patrimonio neto" in activos and "RD$ 41,000.00" in activos
    assert "Total deudas" in pasivos and "RD$ 12,000.00" in pasivos


def test_un_gasto_baja_el_patrimonio_neto(app_mod):
    activos, _ = pintar(app_mod, [tx("Egreso", "Banco Popular", 1000)])
    assert "RD$ 40,000.00" in activos


def test_una_transferencia_entre_cuentas_no_cambia_el_neto(app_mod):
    # Mueve el dinero de sitio: el origen baja, el destino sube, el total igual.
    activos, _ = pintar(app_mod, [tx("Transferencia", "Banco Popular", 2000,
                                     "Efectivo", "Transferencia entre Cuentas")])
    assert "RD$ 41,000.00" in activos


def test_pagar_la_tarjeta_baja_el_activo_y_la_deuda_a_la_vez(app_mod):
    # El neto no cambia: sale dinero del banco, pero se debe lo mismo menos.
    activos, pasivos = pintar(app_mod, [tx("Transferencia", "Banco Popular", 2000,
                                           "Visa Gold", "Pago TC")])
    assert "RD$ 41,000.00" in activos
    assert "RD$ 10,000.00" in pasivos


def test_un_gasto_con_tarjeta_sube_la_deuda_y_baja_el_neto(app_mod):
    activos, pasivos = pintar(app_mod, [tx("Egreso", "Visa Gold", 1000)])
    assert "RD$ 13,000.00" in pasivos
    assert "RD$ 40,000.00" in activos


def test_el_aviso_aparece_solo_cuando_hay_algo_que_avisar(app_mod):
    sin_nada, _ = pintar(app_mod, [tx("Egreso", "Banco Popular", 1000)])
    assert "no se aplicaron" not in sin_nada

    con_error, _ = pintar(app_mod, [tx("Egreso", "banco popular", 1000, id_tx="X9")])
    assert "1 transacción(es) no se aplicaron" in con_error
    assert "banco popular" in con_error and "X9" in con_error


def test_el_aviso_resume_cuando_son_muchas(app_mod):
    muchas = [tx("Egreso", "Fantasma", 10, id_tx=f"F{i}") for i in range(8)]
    activos, _ = pintar(app_mod, muchas)
    assert "8 transacción(es)" in activos
    assert "y 3 más" in activos


def test_sin_cuentas_o_sin_datos_no_revienta(app_mod):
    assert app_mod.actualizar_patrimonio(None) is not None
    assert app_mod.actualizar_patrimonio({"balances": {}}) is not None
    # Un store viejo, de antes de que existiera la clave nueva.
    viejo = {"balances": {"Banco": {"tipo": "Cuenta de Ahorro", "balance": 10}}}
    assert "RD$ 10.00" in textos_de(app_mod.actualizar_patrimonio(viejo)[0])
