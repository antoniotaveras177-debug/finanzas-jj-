# 💰 Finanzas JJ — Sistema de Gestión Financiera en Pareja

> Aplicación web responsiva para Jose & Jeanny  
> **Stack:** Python · Dash · Plotly · Flask · Google Sheets (gspread) · Docker

---

## 📁 Estructura del Proyecto

```
finanzas_pareja/
│
├── app.py                    # Aplicación Dash principal (layout + callbacks)
├── database.py               # Módulo CRUD con Google Sheets (gspread + Pandas)
├── requirements.txt          # Dependencias Python
├── Dockerfile                # Imagen Docker lista para producción
├── docker-compose.yml        # Orquestación de servicios
├── .env.example              # Plantilla de variables de entorno
├── .gitignore                # Archivos excluidos de Git
│
├── assets/
│   └── styles.css            # Estilos personalizados (Nunito, KPIs, responsive)
│
└── credentials/              # ← NUNCA subir a Git
    └── service_account.json  # Credenciales de Google Cloud Service Account
```

---

## 🚀 Configuración Inicial (Paso a Paso)

### 1. Configurar Google Sheets y Google Cloud

1. **Crear el documento Google Sheets** con exactamente estas 3 hojas:

   | Hoja | Columnas |
   |------|----------|
   | `Transacciones` | ID_Tx, Fecha, Responsable, Tipo, Categoria, Subcategoria, Cuenta_Origen, Detalle, Monto |
   | `Cuentas_y_Tarjetas` | Nombre_Cuenta, Tipo_Cuenta, Balance_Inicial |
   | `Presupuesto_Mensual` | Mes_Anio, Categoria, Presupuesto_Asignado |

2. **Crear un proyecto en Google Cloud Console** → https://console.cloud.google.com

3. **Habilitar APIs:**
   - Google Sheets API
   - Google Drive API

4. **Crear una Service Account:**
   - IAM & Admin → Service Accounts → Create
   - Descargar el JSON de credenciales
   - Guardar como `credentials/service_account.json`

5. **Compartir el Google Sheets** con el email de la Service Account (con permisos de Editor).

6. **Copiar el ID del Spreadsheet** de la URL:
   ```
   https://docs.google.com/spreadsheets/d/[ESTE_ES_EL_ID]/edit
   ```

### 2. Configurar Variables de Entorno

```bash
cp .env.example .env
# Editar .env con tu SPREADSHEET_ID real
```

### 3. Datos Iniciales Recomendados (Hoja: Cuentas_y_Tarjetas)

| Nombre_Cuenta | Tipo_Cuenta | Balance_Inicial |
|---------------|-------------|-----------------|
| TC Qik | Tarjeta de Crédito | 0 |
| Ahorros Banreservas | Cuenta de Ahorro | 50000 |
| Compartida | Cuenta de Ahorro | 20000 |
| Fondo Emergencia | Fondo Inversión | 30000 |
| Préstamo Carro | Préstamo | 150000 |

### 4. Presupuesto Inicial (Hoja: Presupuesto_Mensual)

| Mes_Anio | Categoria | Presupuesto_Asignado |
|----------|-----------|----------------------|
| 06-2026 | Hogar | 25000 |
| 06-2026 | Alimentación | 15000 |
| 06-2026 | Transporte | 8000 |
| 06-2026 | Entretenimiento | 5000 |
| 06-2026 | Extras | 5000 |

---

## 🖥️ Ejecución Local (Desarrollo)

```bash
# 1. Clonar y entrar al proyecto
git clone <tu-repo>
cd finanzas_pareja

# 2. Crear entorno virtual
python -m venv venv
source venv/bin/activate        # Linux/Mac
# venv\Scripts\activate         # Windows

# 3. Instalar dependencias
pip install -r requirements.txt

# 4. Configurar .env
cp .env.example .env
# Editar SPREADSHEET_ID en .env

# 5. Agregar credenciales
# Pegar service_account.json en credentials/

# 6. Ejecutar
python app.py
```

Abrir en el navegador: **http://localhost:8050**

---

## 🐳 Ejecución con Docker

```bash
# Construir y ejecutar
docker-compose up -d

# Ver logs
docker-compose logs -f

# Detener
docker-compose down
```

---

## 💡 Lógica Financiera

### Tarjetas de Crédito (TC)
| Operación | Tipo | Cuenta_Origen | Efecto |
|-----------|------|---------------|--------|
| Compra con TC | Egreso | TC Qik | Aumenta deuda TC |
| Pago a TC desde banco | Transferencia | Ahorros Banreservas | Reduce banco, reduce deuda TC |

### Semáforo de Presupuesto
| Color | Condición |
|-------|-----------|
| 🟢 Verde | < 80% del presupuesto consumido |
| 🟡 Amarillo | 80% - 99% consumido |
| 🔴 Rojo | ≥ 100% — Presupuesto superado |

---

## 📊 Módulos de la App

| Módulo | Descripción |
|--------|-------------|
| KPI Cards | Balance disponible, deuda TC, total ahorrado, % presupuesto |
| Formulario | Registro rápido de transacciones (optimizado móvil) |
| Historial | Tabla con filtros, edición y eliminación en línea |
| Barras Ingresos/Egresos | Comparación mes a mes |
| Donut de Gastos | Desglose por categoría del mes actual |
| Semáforo Presupuesto | Progreso vs. límite por categoría |
| Patrimonio | Activos y pasivos con saldos actualizados |

---

## 🔒 Seguridad

- ✅ Credenciales fuera del código (archivo JSON externo)
- ✅ `.gitignore` protege el JSON de credenciales y `.env`
- ✅ Docker corre como usuario no-root
- ✅ Manejo de excepciones en todas las operaciones de BD
- ✅ Reconexión automática a Google Sheets si la sesión expira

---

## 📞 Soporte

Sistema desarrollado para uso personal de **Jose & Jeanny** 💙  
Para modificaciones, revisar `database.py` (lógica de datos) y `app.py` (UI y callbacks).
