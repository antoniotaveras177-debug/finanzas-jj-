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
├── facturas.py               # Lectura de facturas (Claude · Gemini de respaldo)
├── notificaciones.py         # Alerta diaria por correo
├── conftest.py               # Utilidades de prueba (doble de BD, fechas)
│
├── tests/                    # Pruebas automáticas (pytest)
├── .github/workflows/        # CI: se ejecutan en cada push y pull request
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
   | `Presupuesto_Mensual` | Mes_Anio, Categoria, Presupuesto_Asignado, Porcentaje_Tope |
   | `Validaciones_Diarias` | Fecha, Responsable, Estado, Comentario, Timestamp |

   La hoja `Validaciones_Diarias` se crea sola la primera vez que se usa.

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

| Variable | Uso |
|----------|-----|
| `SPREADSHEET_ID` | **Obligatoria.** ID del documento de Google Sheets |
| `GOOGLE_CREDENTIALS_PATH` | Ruta del JSON local (por defecto `credentials/service_account.json`) |
| `GOOGLE_CREDENTIALS_JSON` | Contenido completo del JSON, para producción (Render). Tiene prioridad sobre el archivo |
| `PORT` / `DEBUG` | Puerto del servidor y modo depuración |
| `CACHE_TTL_SEGUNDOS` | Segundos de caché de lecturas (por defecto 30; `0` la desactiva) |
| `DIA_INICIO_CICLO` | Día en que arranca el ciclo financiero (por defecto 14; rango 1–28) |
| `ANTHROPIC_API_KEY` | Motor principal de lectura de facturas ([consola](https://console.anthropic.com)) |
| `GEMINI_API_KEY` | Motor de respaldo, con capa gratuita ([AI Studio](https://aistudio.google.com/apikey)) |
| `MODELO_ANTHROPIC` / `MODELO_GEMINI` | Modelos a usar (por defecto `claude-opus-5` y `gemini-3.6-flash`) |
| `MAX_BYTES_FACTURA` | Tamaño máximo del archivo subido (por defecto 5 MB) |
| `BREVO_API_KEY` | Envío por HTTPS. **Necesario si el alojamiento bloquea SMTP** |
| `REMITENTE_CORREO` | Remitente verificado en Brevo (por defecto, `SMTP_USER`) |
| `SMTP_HOST` / `SMTP_PORT` | Servidor de correo saliente (por defecto `smtp.gmail.com` y `587`) |
| `SMTP_USER` / `SMTP_PASSWORD` | Usuario y contraseña del servidor de correo |
| `CORREOS_RESPONSABLES` | `Jose:jose@x.com,Jeanny:jeanny@y.com` |
| `APP_URL` | URL pública de la app, para los enlaces del correo |
| `TOKEN_TAREAS` | Protege `/tareas/alerta-diaria`. Sin él el endpoint queda deshabilitado |
| `SECRETO_VALIDACION` | Firma los enlaces de validación (por defecto, `SMTP_PASSWORD`) |
| `TELEGRAM_BOT_TOKEN` | Token del bot, de [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_CHAT_ID` | ID del grupo (negativo, p. ej. `-1001234567890`) |

### Mantener el servicio despierto

En el plan gratuito, Render **duerme el servicio tras unos 15 minutos sin
tráfico**. La siguiente visita lo despierta, pero tarda entre 30 y 60 segundos.

La app expone `GET /salud`, un latido de ~100 bytes (la portada son ~5.500)
pensado para que un cron externo lo llame cada pocos minutos:

```
https://TU-APP.onrender.com/salud
```

No lleva token: no expone nada sensible, solo si el servicio está vivo.

> ⚠️ **Esto no es gratis del todo.** El plan gratuito incluye un número
> limitado de horas de instancia al mes (unas 750). Dormida no consume; si la
> mantienes despierta las 24 horas gastarás unas 730, casi todo el cupo, y otro
> servicio en la misma cuenta se quedaría sin horas. Revisa tu panel de Render.
>
> Por eso conviene **limitar el horario del cron** a cuando de verdad la usáis,
> por ejemplo de 6:00 a 23:00. Son ~17 h/día ≈ 510 h/mes, queda margen y en la
> práctica nunca la encontraréis dormida.

**La app no puede mantenerse despierta a sí misma.** Un temporizador interno
deja de ejecutarse justo cuando el servicio se duerme, así que no serviría de
nada: el latido tiene que venir de fuera.

### Avisos inmediatos por Telegram

Cada **transacción nueva** y cada **validación** se avisan al instante en un
grupo de Telegram con Jose y Jeanny.

| Qué pasa | Telegram al grupo | Correo |
|----------|-------------------|--------|
| Se registra una transacción nueva | Sí | No |
| Se edita una transacción | No | No |
| Alguien valida el día | Sí | Solo a la **otra** persona |

> **¿Por qué Telegram y no WhatsApp?** La API oficial de WhatsApp (Meta Cloud
> API) no permite enviar mensajes a grupos: está pensada para conversaciones
> 1 a 1 entre un negocio y un cliente. No es una limitación del plan, los
> grupos no existen en esa API.

#### Cómo montarlo

1. Habla con [@BotFather](https://t.me/BotFather) en Telegram, manda `/newbot`
   y copia el token que te dé.
2. Crea el grupo con Jeanny y **añade el bot al grupo**.
3. Escribe cualquier cosa en el grupo y abre en el navegador:
   `https://api.telegram.org/bot<TU_TOKEN>/getUpdates`
   Busca `"chat":{"id":-100...}` — ese número negativo es el `TELEGRAM_CHAT_ID`.
4. Define `TELEGRAM_BOT_TOKEN` y `TELEGRAM_CHAT_ID` en el entorno.

Los avisos se envían **en segundo plano y nunca lanzan excepción**: si Telegram
está caído o mal configurado, la transacción se guarda igual. El dato
financiero importa, el aviso no.

### Alerta diaria para validar los gastos

Cada mañana la app envía a Jose y a Jeanny un correo con **lo que quedó
registrado el día anterior** y les pide confirmar que está completo. **Ambos
validan por separado**; a quien ya validó ese día no se le vuelve a escribir.

El correo trae dos botones:

| Botón | Qué hace |
|-------|----------|
| ✓ Sí, está completo | Registra la validación en un clic, sin entrar a la app |
| ✎ Faltan gastos | Lleva a la app para añadir lo que falte |

También se puede validar desde la tarjeta **Validación diaria** del dashboard.

Los enlaces del correo van **firmados con HMAC**, así que nadie puede validar
en nombre de otro conociendo la URL.

#### ⚠️ Si el alojamiento bloquea SMTP

**Render bloquea los puertos SMTP salientes**, y probablemente otros PaaS
también. El síntoma es inconfundible:

```
error de red hacia smtp.gmail.com:587 [OSError: [Errno 101] Network is unreachable]
```

No hay ajuste de SMTP que lo resuelva: el puerto está cerrado desde fuera. La
solución es enviar por **HTTPS (puerto 443)**, que nunca se bloquea.

1. Crea una cuenta gratuita en [Brevo](https://www.brevo.com) — 300 correos/día.
2. Verifica tu correo como remitente en *Senders & IPs*.
3. Genera una API key en *SMTP & API → API Keys*.
4. Define `BREVO_API_KEY` y `REMITENTE_CORREO`.

Con `BREVO_API_KEY` definida, el envío pasa por HTTPS y `SMTP_HOST`,
`SMTP_PORT` y `SMTP_PASSWORD` dejan de usarse. Sin ella, se sigue usando SMTP.

#### Con qué cuenta se envía

Vale **cualquier proveedor con SMTP**, no solo Gmail. Se admiten tanto el
puerto 587 (TLS explícito) como el 465 (TLS implícito).

| Proveedor | `SMTP_HOST` | `SMTP_PORT` |
|-----------|-------------|-------------|
| Gmail | `smtp.gmail.com` | 587 |
| Brevo | `smtp-relay.brevo.com` | 587 o 465 |
| Resend | `smtp.resend.com` | 587 |
| SendGrid | `smtp.sendgrid.net` | 587 |

Con Gmail hace falta una **contraseña de aplicación**, que solo aparece si la
cuenta tiene activada la verificación en dos pasos. Si la opción no está
disponible (cuentas de Google Workspace con la función restringida por el
administrador, o cuentas en el Programa de Protección Avanzada), usa cualquier
otro proveedor de la tabla: no hay que tocar el código.

#### Programar el envío

El envío lo dispara una llamada HTTP, no un temporizador interno (en el plan
gratuito de Render el servicio se duerme y un temporizador no llegaría a
ejecutarse; la llamada externa además lo despierta).

1. Define `TOKEN_TAREAS` con una cadena larga y aleatoria.
2. En un cron gratuito como [cron-job.org](https://cron-job.org), programa una
   llamada diaria a:

   ```
   https://TU-APP.onrender.com/tareas/alerta-diaria?token=TU_TOKEN
   ```

Añade `&fecha=2026-09-12` para reenviar el resumen de un día concreto.

**Sin `TOKEN_TAREAS` el endpoint responde 503 y queda deshabilitado**, para que
no quede abierto por descuido.

### Lectura automática de facturas

Sube la foto de un ticket de súper o un recibo de servicios (JPG, PNG, WEBP o
PDF) y la app extrae comercio, fecha, total, categoría y subcategoría, y
**deja el formulario relleno para que lo revises**. No guarda nada por su
cuenta: tú confirmas con «Guardar Transacción».

**Solo se rellena lo que la factura contiene.** Si no se lee la fecha o el
total, esos campos se dejan intactos y el aviso te indica qué completar a mano.

Dos motores, con respaldo automático:

| Orden | Motor | Variable | Notas |
|-------|-------|----------|-------|
| 1º | Claude | `ANTHROPIC_API_KEY` | Mejor con tickets térmicos arrugados; se paga por uso |
| 2º | Gemini | `GEMINI_API_KEY` | Respaldo con capa gratuita; entra si el primero falla o no está configurado |

Basta con configurar uno. Si no hay ninguno, la app lo dice y sigues digitando
a mano con normalidad.

### Ciclo financiero: del día 14 al 13

El «mes» de esta app **no es el mes natural**. Los sueldos entran entre el 14 y
el 29, así que los gastos que financian se extienden al mes natural siguiente.
Por eso un ciclo va **del día 14 al día 13 del mes siguiente**.

| Ciclo | Va de | A | Etiqueta (`Mes_Anio`) |
|-------|-------|---|----------------------|
| Septiembre | 14 sep 2026 | 13 oct 2026 | `09-2026` |
| Octubre | 14 oct 2026 | 13 nov 2026 | `10-2026` |

Cada ciclo se etiqueta con **su mes de inicio**, que es el mes cuyos sueldos lo
financian. Un gasto del 5 de octubre pertenece al ciclo `09-2026`.

Esto afecta al filtro del dashboard (ciclo / 3 ciclos / 12 ciclos), al gráfico
de barras, al semáforo, al gasto del período y a la etiqueta con la que se
guarda el presupuesto. El día de inicio se cambia con `DIA_INICIO_CICLO`.

### Caché de lecturas y cuota de Google Sheets

Google Sheets permite **60 lecturas por minuto y usuario**. Cada carga del
dashboard necesita 3 lecturas (transacciones, cuentas y presupuesto), así que
recargar varias veces seguidas agotaba la cuota y devolvía `HTTP 429`.

`GoogleSheetsDB` cachea cada hoja durante `CACHE_TTL_SEGUNDOS` (30 por
defecto). **Cada escritura invalida la caché**, de modo que al guardar, editar
o eliminar el cambio se ve de inmediato sin esperar al TTL.

> ⚠️ **Usa un solo worker.** La caché vive en memoria de cada proceso. Con
> `--workers 2`, una escritura solo invalida la caché del worker que la
> atendió y el otro puede servir datos viejos hasta que venza el TTL. Para una
> app de uso personal, un worker con varios hilos sobra:
>
> ```bash
> gunicorn app:server --bind 0.0.0.0:$PORT --workers 1 --threads 4 \
>     --worker-class gthread --timeout 120
> ```

### 3. Datos Iniciales Recomendados (Hoja: Cuentas_y_Tarjetas)

| Nombre_Cuenta | Tipo_Cuenta | Balance_Inicial |
|---------------|-------------|-----------------|
| TC Qik | Tarjeta de Crédito | 0 |
| Ahorros Banreservas | Cuenta de Ahorro | 50000 |
| Compartida | Cuenta de Ahorro | 20000 |
| Fondo Emergencia | Fondo Inversión | 30000 |
| Préstamo Carro | Préstamo | 150000 |

### 4. Presupuesto Inicial (Hoja: Presupuesto_Mensual)

| Mes_Anio | Categoria | Presupuesto_Asignado | Porcentaje_Tope |
|----------|-----------|----------------------|-----------------|
| 06-2026 | Hogar | 25000 | 0 |
| 06-2026 | Alimentación | 15000 | 20 |
| 06-2026 | Transporte | 8000 | 0 |
| 06-2026 | Entretenimiento | 5000 | 0 |
| 06-2026 | Extras | 5000 | 0 |

`Porcentaje_Tope` es opcional (0 = sin tope). Si es mayor que 0, el semáforo se
calcula sobre el **% de los ingresos** del período en vez de sobre el importe
presupuestado.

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
| Operación | Tipo | Cuenta_Origen | Subcategoría | Efecto |
|-----------|------|---------------|--------------|--------|
| Compra con TC | Egreso | TC Qik | — | Aumenta deuda TC |
| Pago a TC desde banco | Transferencia | Ahorros Banreservas | `TC Qik` | Reduce banco, reduce deuda TC |
| Depósito a ahorro | Transferencia | Ahorros Banreservas | `Fondo Emergencia` | Reduce banco, aumenta el fondo |

> **Importante — cuenta destino.** En las transferencias, escribe en
> **Subcategoría** el nombre *exacto* de la cuenta que recibe el dinero. Sin ese
> dato solo se descuenta de la cuenta de origen y el saldo destino no se
> actualiza (un pago a la tarjeta no bajaría la deuda).
>
> Si prefieres una columna dedicada, añade `Cuenta_Destino` a la hoja
> `Transacciones`: tiene prioridad sobre `Subcategoría`.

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
| Filtro de Período | Mes / trimestre / año / histórico. Afecta a gráficos, semáforo y gasto del período |
| KPI Cards | Balance disponible, deuda TC, total ahorrado, % presupuesto |
| Formulario | Registro rápido de transacciones (optimizado móvil) |
| Historial | Tabla con filtros, edición y eliminación en línea |
| Barras Ingresos/Egresos | Comparación mes a mes dentro del período |
| Donut de Gastos | Desglose por categoría del período seleccionado |
| Semáforo Presupuesto | Progreso vs. límite por categoría |
| Patrimonio | Activos y pasivos con saldos actualizados |

### Alcance del filtro de período

| Sigue al filtro | Siempre estado actual |
|-----------------|-----------------------|
| Gráfico Ingresos/Egresos, donut de gastos, semáforo de presupuesto, KPI "Presupuesto Consumido" | KPIs de saldo (disponible, deuda TC, total ahorrado) y tablas de Patrimonio y Pasivos |

Los saldos son una foto del estado actual de las cuentas: no cambian porque
mires el trimestre en vez del mes. El gasto y el presupuesto sí son magnitudes
de flujo y se recortan al período elegido.

---

## 🔒 Seguridad

- ✅ Credenciales fuera del código (archivo JSON externo)
- ✅ `.gitignore` protege el JSON de credenciales y `.env`
- ✅ Docker corre como usuario no-root
- ✅ Manejo de excepciones en todas las operaciones de BD
- ✅ Reconexión automática a Google Sheets si la sesión expira

---

## 🧪 Pruebas

```bash
pip install pytest
python -m pytest tests/ -v
```

**114 pruebas**, sin salir a la red: usan un doble de Google Sheets y motores
de facturas simulados, así que no hacen falta credenciales ni gastan cuota.

Se ejecutan solas en cada push y cada pull request
(`.github/workflows/pruebas.yml`), en dos trabajos:

| Trabajo | Qué comprueba |
|---------|---------------|
| `pruebas` | `pyflakes` + las 114 pruebas en Python 3.11 |
| `robustez-de-fechas` | Las mismas pruebas moviendo `DIA_INICIO_CICLO` (1, 5, 13, 14, 15, 28) |

El segundo trabajo existe por una razón concreta. Como el mes va del día 14 al
13, una prueba escrita con fechas fijas puede pasar hoy y **fallar dentro de
dos semanas**, cuando «hoy» cruce la frontera del ciclo. Moviendo esa frontera
se detectan esas pruebas antes de que se vuelvan un misterio.

Por eso las pruebas **nunca escriben una fecha a mano**: usan
`dia_de_ciclo()` de `conftest.py`, que las sitúa relativas al ciclo en curso.

## 📞 Soporte

Sistema desarrollado para uso personal de **Jose & Jeanny** 💙  
Para modificaciones, revisar `database.py` (lógica de datos) y `app.py` (UI y callbacks).
