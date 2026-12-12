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
├── seguridad.py              # Control de acceso (login, 2FA, sesiones)
├── facturas.py               # Lectura de facturas (Claude · Gemini de respaldo)
├── notificaciones.py         # Alerta diaria por correo
├── avisos.py                 # Avisos inmediatos por Telegram
├── tarjetas.py               # Calendario de las tarjetas (corte, fecha límite, avisos)
├── bot_telegram.py           # Registrar gastos y consultar tarjetas desde Telegram
├── temas.py                  # Registro de los temas de color (selector, gráficos)
├── conftest.py               # Utilidades de prueba (doble de BD, fechas)
├── marca.py                  # Lo que cambia de un cliente a otro
├── bancos.py                 # Colores, logo y red de cada tarjeta según su banco
├── aprovisionar.py           # Alta automática de un cliente nuevo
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
│   ├── styles.css            # Interfaz móvil y los temas de color
│   ├── sesion.js             # Lleva al acceso si la sesión caduca con la página abierta
│   └── app.js                # Cambia de vista (pestañas) sin ir al servidor
│
└── credentials/              # ← NUNCA subir a Git
    └── service_account.json  # Credenciales de Google Cloud Service Account
```

---

## 👥 Entregar la app a otra pareja

La app se personaliza por variables de entorno: el nombre, la moneda, el tema
y quién registra gastos salen de `marca.py`, no del código. Un despliegue es
un cliente.

Las **categorías** van un paso más allá: viven en la hoja de datos de cada
pareja, que las añade y las quita desde la app misma (Más → Categorías), sin
que nadie tenga que redesplegar. `CATEGORIAS_JSON` solo decide con cuáles
arranca una instancia nueva.

La **contraseña** igual: cada persona cambia la suya en Más → Tu contraseña,
y el hash queda en la hoja `Acceso`. Como las dos son editoras de ese
documento, lo guardado va firmado con `SECRETO_SESION`, que vive en el
servidor y ellas no ven: una fila editada a mano no cuadra con su firma y se
ignora, así que ninguna puede ponerle a la otra una contraseña que conozca.
Los `CLAVE_<NOMBRE>` del entorno siguen siendo el respaldo.

Para dar de alta uno nuevo, con su hoja de datos, sus contraseñas y su segundo
factor:

```bash
python aprovisionar.py --ficha-ejemplo > clientes/perez.json
# rellenar la ficha
python aprovisionar.py --ficha clientes/perez.json --simular   # ensayo en seco
python aprovisionar.py --ficha clientes/perez.json             # de verdad
```

El recorrido completo —qué pedirle a la pareja, qué preparar una sola vez y
qué hacer en la entrega— está en
**[docs/ENTREGAR-A-UN-CLIENTE.md](docs/ENTREGAR-A-UN-CLIENTE.md)**.

Para generar solo credenciales, sin dar de alta nada:

```bash
python seguridad.py --usuarios "Ana,Luis"          # listo para pegar en el entorno
python seguridad.py --usuarios "Ana,Luis" --json   # para consumirlo desde otro script
python seguridad.py                                # el asistente que pregunta
```

---

## 🚀 Configuración Inicial (Paso a Paso)

### 1. Configurar Google Sheets y Google Cloud

1. **Crear el documento Google Sheets** con exactamente estas 3 hojas:

   | Hoja | Columnas |
   |------|----------|
   | `Transacciones` | ID_Tx, Fecha, Responsable, Tipo, Categoria, Subcategoria, Cuenta_Origen, Detalle, Monto |
   | `Cuentas_y_Tarjetas` | Nombre_Cuenta, Tipo_Cuenta, Balance_Inicial, Limite_Credito, Disponible_Credito, Disponible_Actualizado |
   | `Presupuesto_Mensual` | Mes_Anio, Categoria, Presupuesto_Asignado, Porcentaje_Tope |
   | `Validaciones_Diarias` | Fecha, Responsable, Estado, Comentario, Timestamp |
   | `Categorias` | Tipo, Categoria |
   | `Acceso` | Usuario, Hash, Firma, Cambiada |

   `Validaciones_Diarias` y `Categorias` se crean solas: la primera cuando se
   usa, y la segunda al arrancar, sembrada con las categorías de la instancia.
   Desde entonces manda la hoja, que es lo que permite editarlas en la app.
   Las columnas de tarjeta (`Limite_Credito` y compañía) también se añaden
   solas al arrancar si todavía no están. Ver **Deuda de las tarjetas** más
   abajo.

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

python seguridad.py   # genera las credenciales de acceso (ver 🔒 Seguridad)
```

| Variable | Uso |
|----------|-----|
| `SPREADSHEET_ID` | **Obligatoria.** ID del documento de Google Sheets |
| `CLAVE_JOSE` / `CLAVE_JEANNY` | **Obligatorias.** Hash de cada contraseña. Sin ellas la app no se abre para nadie. Se generan con `python seguridad.py` |
| `SECRETO_SESION` | Firma la cookie de sesión. Sin él, cada reinicio obliga a volver a entrar |
| `TOTP_JOSE` / `TOTP_JEANNY` | Segundo factor (código del móvil). Opcional pero muy recomendable |
| `USUARIOS_APP` | Quién puede entrar (por defecto `Jose,Jeanny`) |
| `GOOGLE_CREDENTIALS_PATH` | Ruta del JSON local (por defecto `credentials/service_account.json`) |
| `GOOGLE_CREDENTIALS_JSON` | Contenido completo del JSON, para producción (Render). Tiene prioridad sobre el archivo |
| `PORT` / `DEBUG` | Puerto del servidor y modo depuración |
| `CACHE_TTL_SEGUNDOS` | Segundos de caché de lecturas (por defecto 30; `0` la desactiva) |
| `DIA_INICIO_CICLO` | Día en que arranca el ciclo financiero (por defecto 14; rango 1–28) |
| `ZONA_HORARIA` | Zona horaria de la pareja (por defecto `America/Santo_Domingo`). Decide qué es «hoy»: el servidor va en UTC y sin esto, de noche, el formulario proponía la fecha de mañana |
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
| `TELEGRAM_WEBHOOK_SECRET` | Protege `/telegram/webhook`. Sin él, registrar gastos por Telegram queda deshabilitado |
| `TELEGRAM_USUARIOS` | `123456:Jose,789012:Jeanny`: a nombre de quién se registra cada mensaje |
| `TELEGRAM_CUENTA_DEFECTO` | *(opcional)* Cuenta que se usa si el mensaje no nombra ninguna |
| `LOGO_DEV_TOKEN` | *(opcional)* Clave pública de [logo.dev](https://www.logo.dev) para poner el logo del banco en cada tarjeta. Sin ella salen las iniciales del banco |

### Mantener el servicio despierto

En el plan gratuito, Render **duerme el servicio tras unos 15 minutos sin
tráfico**. La siguiente visita lo despierta, pero tarda entre 30 y 60 segundos.

La app expone `GET /salud`, un latido de ~100 bytes (la portada son ~5.500)
pensado para que un cron externo lo llame cada pocos minutos:

```
https://TU-APP.onrender.com/salud
```

No lleva token ni exige sesión: no expone nada sensible, solo si el servicio
está vivo y desde cuándo.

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

### La interfaz: una app de móvil

La página se maneja como las apps de gastos de bolsillo: barra arriba con el
saludo, el tema, «Actualizar todo» y salir; **cuatro pestañas abajo**, al
alcance del pulgar (en el ordenador pasan a un riel a la izquierda), y un
**botón «+» flotante** para registrar.

| Pestaña | Qué hay |
|---------|---------|
| **Movimientos** (la que se abre) | Avisos de las tarjetas y validación diaria arriba. Debajo, `‹ nov 2026 ›` para pasar de ciclo, lo que entró, lo que salió y el saldo del ciclo, y la lista **agrupada por día** con el total de cada día. **Calendario** enseña el ciclo en semanas con lo de cada día; al tocar un día salen sus movimientos. «Buscar y filtrar» busca en todos los ciclos |
| **Estadísticas** | Pastel de gastos o de ingresos del ciclo, con la lista de categorías de mayor a menor, su % y su monto; barras de ingresos y gastos de los últimos 6 ciclos; y el resumen (disponible, deudas, ahorro, presupuesto) |
| **Cuentas** | Patrimonio neto con activos y pasivos; las cuentas agrupadas (cuentas, inversión, tarjetas, préstamos) con su saldo; al tocar una se abren sus movimientos. «Gestionar cuentas» abre una hoja con las operaciones de siempre. Debajo, las tarjetas de crédito dibujadas |
| **Más** | Semáforo del presupuesto, ajustar presupuesto, categorías, contraseña y apariencia |
| **+** (flotante) | El formulario en blanco: monto grande primero, tipo, categoría, cuenta, factura escaneada |

**Tocar un movimiento lo abre para editarlo**, con un botón «Eliminar» debajo.
Al guardar o eliminar se vuelve a la lista. El «+» siempre abre el formulario
en blanco, aunque antes se estuviera editando otro movimiento.

Las flechas del ciclo de Movimientos y de Estadísticas mueven el mismo ciclo:
si pasas a octubre en una, la otra también lo enseña. Al volver a entrar se
abre el ciclo en curso.

Cambiar de pestaña no va al servidor (lo hace `assets/app.js`), y la última
pestaña abierta se recuerda.

#### Ocho temas, recordados en cada aparato

| Tema | Paleta | Estilo |
|------|--------|--------|
| **Rosa** | `D6D2D2` · `F1E4F3` · `F4BBD3` · `F686BD` · `FE5D9F` | Claro |
| **Bosque** | `132A13` · `31572C` · `4F772D` · `90A955` · `ECF39E` | Oscuro |
| **Cielo** | `545E75` · `63ADF2` · `A7CCED` · `304D6D` · `82A0BC` | Claro |
| **Carmesí** | `090809` · `F40000` · `F44E3F` · `F4796B` · `F4998D` | Oscuro |
| **Oliva** | `ECFEAA` · `E2DE84` · `A6A670` · `86836D` · `626267` | Claro |
| **Frambuesa** | `FFFFFF` · `FFF8E8` · `FCD581` · `D52941` · `990D35` | Claro |
| **Eléctrico** | `31393C` · `2176FF` · `33A1FD` · `FDCA40` · `F79824` | Oscuro |
| **Coral** | `FFFFFF` · `F4F4F6` · `E8443E` · `2563D9` · `1F1F24` | Claro, al estilo de las apps de gastos: ingresos en azul y gastos en rojo |

Se elige con el botón de la paleta (arriba) o en **Más → Apariencia**: sube
una hoja con una muestra de cada tema, y tocar una lo aplica al momento, así
que se pueden ir probando. La elección se guarda en el navegador
(`localStorage`), así que al volver a entrar sale el mismo tema, sin
parpadeo: se aplica en el `<head>` antes de pintar. Es por aparato: Jose
puede tener el bosque en su móvil y Jeanny el rosa en el suyo.

#### Cómo está hecho (y cómo añadir otro)

Un tema son dos mitades que van juntas:

1. Un bloque `html[data-tema="clave"]` en `assets/styles.css` con todas las
   variables `--jj-*` (qué es cada una está documentado al principio de la
   hoja).
2. Su entrada en `temas.py`: nombre, si es oscuro, las cinco muestras del
   selector y los colores de los gráficos (Plotly no lee variables CSS).

El selector, el `<head>` y el callback que lo cambia se construyen solos a
partir de `temas.py`.

**Todo el texto se tiene que leer.** `tests/test_temas.py` comprueba que las
dos mitades cuadran y el contraste de cada texto con su fondo, con los
mínimos de WCAG AA: 4.5 para texto normal y 3.0 para texto en negrita sobre
un relleno (botones, la cifra del patrimonio, las tarjetas). Para revisar un
borrador antes de añadirlo:

```bash
python tests/contraste.py borrador.css
```

Por eso algunos colores no son el hex exacto de la paleta: cuando el blanco
no se leía sobre un rosa claro, por ejemplo, se usa un tono algo más intenso
de la misma familia.

### Cuentas y tarjetas desde la app

En **Cuentas → Gestionar cuentas**, sin abrir la hoja de cálculo:

| Acción | Qué hace en la hoja `Cuentas_y_Tarjetas` |
|--------|------------------------------------------|
| **Actualizar tarjeta** | Límite, disponible de hoy, día de corte y día límite de pago. El disponible se guarda con la fecha de hoy (`Disponible_Actualizado`) solo si cambió |
| **Ya la pagué** | Marca el estado de cuenta como pagado (`Pago_Confirmado`) y para los recordatorios hasta el próximo corte |
| **Actualizar patrimonio** | Escribes el saldo real de una cuenta (o lo que debes de un préstamo) y se ajusta el `Balance_Inicial` lo justo para cuadrar. Los movimientos no se tocan |
| **Agregar cuenta o tarjeta** | Fila nueva. En una tarjeta con límite, la deuda sale del banco (`límite − disponible`) |
| **Quitar** | Borra la fila, avisando antes de cuántos movimientos dejarán de sumar |

Las columnas nuevas (`Dia_Corte`, `Dia_Limite_Pago`, `Pago_Confirmado`) se
añaden solas a la hoja al arrancar, como las demás.

### Cada tarjeta con la cara de su banco

En **Cuentas → Gestionar cuentas → Actualizar tarjeta** se elige el **banco**
y la **red** (Visa, Mastercard, American Express) de cada tarjeta. La tarjeta
dibujada pasa a llevar los colores de ese banco, su logo junto al nombre y la
marca de la red en la esquina. Sin banco elegido, sigue con los colores del
tema. Se guardan en las columnas `Banco` y `Red_Tarjeta` de
`Cuentas_y_Tarjetas`, que se añaden solas al arrancar.

Ningún banco publica el diseño de sus tarjetas (solo se lo dan a Visa y
Mastercard para los monederos del móvil), así que no es una copia del
plástico: son sus colores y su logo.

- **Los colores** están en `bancos.py`, uno por banco. Son aproximados a los
  de cada marca: si alguno no se parece, se cambia ahí. Para un banco que no
  esté, se añade su línea con su web y sus dos tonos.
- **El logo** sale de [logo.dev](https://www.logo.dev) a partir de la web del
  banco. Crea una cuenta gratuita, copia la clave pública (`pk_…`) y ponla en
  `LOGO_DEV_TOKEN`. La app lo descarga **una vez por banco** y lo sirve desde
  su propia ruta (`/logo-banco/<banco>`), detrás del inicio de sesión: la
  política de seguridad sigue sin dejar cargar imágenes de otros dominios. Sin
  la clave, o si logo.dev falla, salen las iniciales del banco (y lo vuelve a
  intentar pasada una hora).

### Avisos de las tarjetas por Telegram

Con el **día de corte** y el **día límite de pago** puestos, la app avisa al
grupo:

| Cuándo | Aviso |
|--------|-------|
| 2 días antes del corte | ✂️ «TC Qik corta en 2 días. Deuda actual…» |
| Cada día después del corte, mientras no esté pagada | ⏰ «Pago pendiente, faltan N días. Al corte… Falta…» |
| El día de la fecha límite | ⏰ «¡vence hoy!» |
| El día siguiente, si no se pagó | 🚨 una sola vez |

**¿Cuándo está pagada?** Cuando lo transferido a la tarjeta después del corte
cubre lo que se debía al cortar (un pago parcial sigue recordando lo que
falta), o cuando alguien la marca: «Ya la pagué» en la app o `/pagada TC Qik`
en Telegram. Lo que se debía al cortar se reconstruye desde la deuda de hoy
deshaciendo lo movido después del corte.

Lo dispara un cron diario, con el mismo `TOKEN_TAREAS` que la alerta diaria:

```
https://TU-APP.onrender.com/tareas/alertas-tarjetas?token=TU_TOKEN
```

Un solo mensaje por día con todas las tarjetas; si el cron llama dos veces el
mismo día, la segunda no repite (`&forzar=1` lo fuerza, `&fecha=2026-10-10`
simula otro día para probar). Si ese día no toca nada, no se escribe.

### Registrar gastos desde Telegram

```
/gasto 450 super con TC Qik        → Egreso 450 · Alimentación · TC Qik
450 gasolina                       → igual, sin el comando
/ingreso 25000 salario Banreservas
/tarjetas                          → deuda, corte y fecha límite de cada una
/pagada TC Qik                     → estado de cuenta pagado
/cuentas                           → nombres de tus cuentas
```

El monto va primero; la categoría se reconoce por su nombre o por palabras de
siempre («super», «gasolina», «farmacia», «luz»…; si no, «Extras»); la cuenta,
por su nombre en cualquier parte del mensaje (o `TELEGRAM_CUENTA_DEFECTO`). Lo
que sobra es el detalle. El bot contesta con lo que guardó.

#### Cómo activarlo

1. Define `TELEGRAM_WEBHOOK_SECRET` (cadena larga: letras, números, `_` y `-`)
   y `TELEGRAM_USUARIOS` con el ID de Telegram de cada uno (te lo dice
   [@userinfobot](https://t.me/userinfobot)).
2. Registra el webhook una vez, abriendo en el navegador:
   ```
   https://api.telegram.org/bot<TOKEN>/setWebhook?url=https://TU-APP.onrender.com/telegram/webhook&secret_token=<SECRETO>
   ```
3. Para escribir **sin** `/gasto` dentro del grupo, desactiva el *privacy mode*
   del bot en @BotFather (`/setprivacy` → Disable). Con él activado, en el
   grupo solo llegan los comandos; por privado llega todo.

**Quién puede usarlo:** el grupo de `TELEGRAM_CHAT_ID` y, por privado, solo
las personas de `TELEGRAM_USUARIOS`. A un desconocido por privado ni se le
contesta. Un gasto registrado por privado se avisa también al grupo.

### Alerta diaria para validar los gastos

Cada mañana la app envía a Jose y a Jeanny un correo con **lo que quedó
registrado el día anterior** y les pide confirmar que está completo. **Ambos
validan por separado**; a quien ya validó ese día no se le vuelve a escribir.

El correo trae dos botones:

| Botón | Qué hace |
|-------|----------|
| ✓ Sí, está completo | Registra la validación en un clic, sin entrar a la app |
| ✎ Faltan gastos | Lleva a la app para añadir lo que falte |

También se puede validar desde la tarjeta **Validación diaria**, arriba en Movimientos.
En cuanto **validan los dos**, los botones desaparecen y la tarjeta pasa a decir
«Día cerrado: validado por los dos», con quién confirmó y a qué hora. Dejar los
botones ahí solo invitaría a validar dos veces lo mismo.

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

Esto afecta a las flechas `‹ ›` de Movimientos y Estadísticas, al calendario,
al gráfico de barras, al semáforo, al gasto del período y a la etiqueta con la
que se guarda el presupuesto. El día de inicio se cambia con `DIA_INICIO_CICLO`.

### Caché de lecturas y cuota de Google Sheets

Google Sheets permite **60 lecturas por minuto y usuario**. Cada carga del
dashboard necesita 3 lecturas (transacciones, cuentas y presupuesto), así que
recargar varias veces seguidas agotaba la cuota y devolvía `HTTP 429`.

`GoogleSheetsDB` cachea cada hoja durante `CACHE_TTL_SEGUNDOS` (30 por
defecto). **Cada escritura invalida la caché**, de modo que al guardar, editar
o eliminar el cambio se ve de inmediato sin esperar al TTL.

**Un fallo de caché dispara una sola lectura.** Con la caché fría y varias
peticiones a la vez, cada hilo fallaba la caché y cada hilo salía a pedir la
misma hoja: la estampida que la caché existe justo para evitar. Ahora el primer
hilo lee y los demás esperan su resultado (un cerrojo por hoja, así que una
hoja lenta no atasca a las otras). Si la lectura falla no se guarda nada, para
que el siguiente lo reintente en vez de quedarse con un vacío durante todo el
TTL.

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

# 5. Agregar credenciales de Google
# Pegar service_account.json en credentials/

# 6. Crear el acceso a la app (obligatorio)
python seguridad.py
# Pegar las líneas que imprime en .env

# 7. Ejecutar
python app.py
```

Abrir en el navegador: **http://localhost:8050** y entrar con la contraseña
recién creada. En `localhost` no se fuerza HTTPS y la cookie no se marca como
«solo HTTPS», así que el desarrollo funciona igual que siempre; en cuanto la
app se sirve desde un dominio real, ambas cosas se activan solas.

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

> **Cuenta destino.** Al elegir **Tipo: Transferencia**, la Subcategoría se
> convierte en un desplegable **«Cuenta destino»** con tus cuentas (menos la de
> origen). Se elige, no se teclea: el nombre tiene que coincidir letra por letra
> o el saldo destino no se actualiza, y un pago a la tarjeta no bajaría la
> deuda.
>
> Con la categoría **«Pago TC»**, la lista se queda **solo con las tarjetas**:
> un pago de tarjeta no puede acabar en la cuenta de ahorro. (Si no tienes
> ninguna tarjeta registrada, se ofrecen todas las cuentas: mejor eso que un
> desplegable vacío.)
>
> Al guardar se vuelve a comprobar, y no por gusto: si eliges el destino y
> **después** cambias la categoría, el navegador se queda con el valor viejo
> aunque ya no esté en la lista. Una transferencia sin destino, con un destino
> que no es una de tus cuentas, o un «Pago TC» que no va a una tarjeta, **la
> app lo dice y no la guarda** en vez de dejarla a medias en silencio.
>
> Si prefieres una columna dedicada, añade `Cuenta_Destino` a la hoja
> `Transacciones`: tiene prioridad sobre `Subcategoría`.

> **Los pagos de deuda consumen presupuesto.** Una transferencia cuyo destino
> es una tarjeta o un préstamo hace dos cosas: **baja la deuda** de esa cuenta
> y **cuenta como gasto en la categoría «Deudas»** del presupuesto (semáforo,
> KPI «Presupuesto Consumido», donut de gastos y barra de Egresos del gráfico
> por ciclo). Para que aparezca en el semáforo, la categoría «Deudas» tiene que
> tener su línea de presupuesto en el ciclo, como cualquier otra categoría. No
> cuentan los pagos de una deuda con otra (mueven la deuda de sitio, pero del
> ciclo no sale dinero) ni las transferencias al ahorro o a la inversión, ni
> las que `calcular_balances` deja sin abonar (origen sin registrar o destino
> irreconocible): si el pago no baja ninguna deuda, tampoco gasta.

#### Deuda de las tarjetas: del tope, no de los movimientos

Sumar los movimientos solo da la deuda exacta si **nadie se olvida de apuntar
una compra** — y encima ignora intereses, cargos y el consumo que el banco ya
aplicó. Por eso, en la hoja `Cuentas_y_Tarjetas` hay dos columnas por tarjeta:

| Columna | Qué se pone |
|---------|-------------|
| `Limite_Credito` | El tope de la tarjeta. **Es el interruptor**: vacío o en cero, la tarjeta se calcula como siempre |
| `Disponible_Credito` | Lo que el banco dice que te queda disponible |
| `Disponible_Actualizado` | *(opcional)* La fecha en que miraste ese disponible, `AAAA-MM-DD` |

Con el tope y el disponible rellenos, el dashboard muestra **`tope −
disponible`**, que es la deuda real, y debajo de la cifra lo dice: «Tope
RD$ 150,000 − disponible RD$ 115,700».

#### Para que un pago se vea sin esperar al banco

La cifra del banco es una foto de un momento: si pagas la tarjeta hoy, no
cambia hasta que vuelvas a mirar. Para eso está `Disponible_Actualizado`. Con
la fecha puesta, a la cifra del banco se le suma **lo registrado después de esa
fecha**, y un pago se ve al momento. El subtítulo lo avisa: «… · ya con lo
movido después».

Sin fecha no se ajusta nada, y es lo correcto: no se sabría qué movimientos ya
venían incluidos en la cifra del banco y se contarían dos veces. Cuando vuelvas
a mirar el banco, actualiza **el disponible y la fecha juntos**.

Las columnas **se añaden solas** al arrancar si no existen, y mientras el tope
esté vacío la tarjeta sigue calculándose sumando los movimientos, como siempre.
Se puede configurar una tarjeta y dejar otra sin configurar: cada una va por su
cuenta.

#### Préstamos y ahorros: solo movimientos

El ancla del tope es cosa de las tarjetas. Un **préstamo** o una **cuenta de
ahorro** salen de sumar los movimientos sobre el `Balance_Inicial`, sin nada
con qué contrastarlos, así que:

- El `Balance_Inicial` del préstamo tiene que traer **lo que se debe**. En
  blanco, la app cree que no debes nada y solo enseña lo que has pagado.
- Si se olvida apuntar un gasto, el saldo se desvía y **no se corrige solo**:
  conviene cuadrarlo con el banco de vez en cuando.

Un préstamo sube con un Egreso que salga de él (un desembolso nuevo) y baja con
una transferencia que le llegue. El KPI **Deuda Total TC** cuenta solo tarjetas;
si hay algún préstamo aparece además **Deuda Total**, que suma las dos cosas y
dice de dónde sale cada parte. Sin préstamos esa tarjeta no se muestra, porque
repetiría la cifra de al lado.

#### Una sola cifra por tarjeta en toda la página

La tabla **Deudas y Pasivos** enseña, tarjeta por tarjeta, exactamente los
números que suma el KPI «Deuda Total TC»: si la tarjeta tiene el tope puesto,
su parte deducida; si no, el saldo de los movimientos. Sus filas siempre
cuadran con el total de arriba.

Antes cada vista sacaba su propia cifra —el KPI deducía del tope y la tabla
sumaba movimientos— y con el `Balance_Inicial` en blanco la tabla llegaba a
enseñar como deuda **solo el último pago**, y cero para una tarjeta sin
movimientos apuntados. La columna se llama `Deuda`, no `Balance`, porque en un
pasivo el verde es no deber nada.

### Planear el presupuesto del próximo ciclo

En **Más → Ajustar presupuesto**, el selector **«¿Para qué ciclo?»** deja
elegir entre el ciclo en curso y el siguiente (con sus fechas reales, p. ej.
«14 dic 2026 – 13 ene 2027»). Lo que se guarda para el próximo va con la
etiqueta de ese ciclo en `Presupuesto_Mensual`, así que **el ciclo actual no
cambia**: el semáforo de ahora no lo ve, y empieza a contar el día en que
arranca el ciclo nuevo.

- Al elegir ciclo y categoría, el formulario se rellena con lo que ya está
  puesto, y debajo aparece el presupuesto entero de ese ciclo con su total.
- **«Copiar el presupuesto de este ciclo»** siembra el próximo con las
  categorías de este que todavía no tiene. Lo que ya se haya puesto a mano
  para el próximo no se pisa. Es una lectura y una escritura en la hoja, no
  una por categoría.

### Presupuesto frente a los ingresos

La tarjeta **Presupuesto vs Ingresos** dice qué parte de lo que entra en el
período está ya comprometida en el presupuesto:

| Lo que ves | Qué significa |
|------------|---------------|
| 🟢 ≤ 90% | El plan cabe en los ingresos y sobra margen |
| 🟡 91–100% | Cabe justo: cualquier imprevisto se sale |
| 🔴 > 100% | El presupuesto pide más de lo que entra |

Debajo se dice cuánto **sobra** o cuánto **falta** en pesos. La gracia es verlo
al planificar, no al cerrar el ciclo, que es cuando ya no tiene arreglo.

### Estado Patrimonial
La tarjeta lista tus cuentas (activos) y cierra con **Total activos**, **Menos
deudas** y **Patrimonio neto**. Qué mueve cada operación:

| Operación | Activos | Deudas | Patrimonio neto |
|-----------|---------|--------|-----------------|
| Gasto desde una cuenta | baja | — | baja |
| Gasto con tarjeta | — | sube | baja |
| Transferencia entre tus cuentas | origen baja, destino sube | — | igual |
| Pago a tarjeta o préstamo | baja | baja | igual |

Si una transacción no se puede aplicar a los saldos, la tarjeta lo **avisa** con
su ID y el motivo, en vez de saltársela en silencio: la cuenta no existe en la
hoja Cuentas (el nombre se compara letra por letra, mayúsculas incluidas), el
`Tipo` no es exactamente `Ingreso`, `Egreso` o `Transferencia`, o una
transferencia no trae una cuenta destino reconocible. Se corrige en la hoja
Transacciones y se refresca.

### Semáforo de Presupuesto
| Color | Condición |
|-------|-----------|
| 🟢 Verde | < 80% del presupuesto consumido |
| 🟡 Amarillo | 80% - 99% consumido |
| 🔴 Rojo | ≥ 100% — Presupuesto superado |

El «Gastado» de cada categoría suma sus Egresos; en **«Deudas»** suma además
los pagos de deuda (transferencias a tarjetas o préstamos), para que pagar la
tarjeta se note en el presupuesto igual que cualquier otro gasto del ciclo.

---

## 📊 Módulos de la App

| Módulo | Descripción |
|--------|-------------|
| Acceso | Pantalla de entrada con contraseña y, opcionalmente, código del móvil. Todo lo demás queda detrás |
| Ciclo `‹ nov 2026 ›` | El ciclo que se mira en Movimientos y Estadísticas. Afecta a la lista, el calendario, el pastel, el semáforo y el gasto del período |
| KPI Cards | Balance disponible, deuda TC, total ahorrado, % presupuesto |
| Formulario | Registro rápido de transacciones (optimizado móvil), con el «+» |
| Movimientos | Lista por día o calendario; tocar un movimiento lo edita |
| Barras Ingresos/Gastos | Los 6 ciclos que acaban en el elegido |
| Pastel | Gastos o ingresos por categoría del ciclo, con su lista |
| Semáforo Presupuesto | Progreso vs. límite por categoría |
| Patrimonio | Activos y pasivos con saldos actualizados |

### Qué sigue al ciclo elegido

| Sigue al ciclo | Siempre estado actual |
|----------------|-----------------------|
| Lista y calendario de Movimientos, pastel, barras, semáforo de presupuesto, KPI "Presupuesto Consumido" | KPIs de saldo (disponible, deuda TC, total ahorrado) y la pestaña Cuentas |

Los saldos son una foto del estado actual de las cuentas: no cambian porque
mires el ciclo pasado. El gasto y el presupuesto sí son magnitudes
de flujo y se recortan al período elegido.

---

## 🔒 Seguridad

### Quién puede entrar

La app está cerrada con llave: **solo Jose y Jeanny**, cada uno con su
contraseña. Sin sesión iniciada no se sirve nada, ni la página ni los
endpoints internos que devuelven los datos.

> ⚠️ **Al desplegar esta versión por primera vez hay que configurar el acceso.**
> Si no, la app responde «Falta configurar el acceso» y no deja entrar a nadie.
> Es a propósito: un despliegue a medio configurar se queda cerrado, nunca
> abierto.

#### Paso 1 — Generar las credenciales

```bash
python seguridad.py
```

**No hace falta instalar nada.** El asistente usa solo la biblioteca estándar
de Python, así que corre en cualquier ordenador con Python, sin `pip install`
ni el resto del proyecto: basta con ese fichero. (Flask solo hace falta para
*servir* la app, no para generar las contraseñas.)

El asistente pide las contraseñas (no se ven al teclearlas), las convierte en
hash y escribe las variables listas para copiar:

```
SECRETO_SESION=kQ8v...
CLAVE_JOSE=scrypt$16384$8$1$a3f...
CLAVE_JEANNY=scrypt$16384$8$1$77c...
TOTP_JOSE=JBSWY3DPEHPK3PXP
TOTP_JEANNY=KRSXG5CTMVRXEZLU
```

No guarda nada en disco: lo que no se copie, se pierde.

#### Paso 2 — Pegarlas en el alojamiento

En Render: **Dashboard → el servicio → Environment → Add Environment
Variable**, una por línea. En local, en el archivo `.env`.

Después, **reiniciar el servicio** para que las lea.

#### Paso 3 — Dar de alta el segundo factor en el móvil

Si aceptaste el segundo factor, el asistente muestra una clave de 32 letras.
En Google Authenticator (o Authy, o 1Password):

> **Añadir cuenta → Introducir clave de configuración**
> Cuenta: `Finanzas JJ:Jose` · Clave: la que muestre · Tipo: *basada en tiempo*

El asistente imprime el código que la app debería estar mostrando en ese
momento: si coincide, está bien dado de alta. Guarda la clave en un gestor de
contraseñas, porque con el móvil perdido y sin ella hay que generar otra.

### Qué protege cada cosa

| Defensa | Qué ataque para |
|---------|-----------------|
| **Contraseña en hash scrypt** | Quien vea las variables de entorno de Render no puede entrar con ellas. scrypt gasta memoria a propósito: probar contraseñas con una tarjeta gráfica deja de ser práctico |
| **Segundo factor (TOTP)** | Una contraseña filtrada o adivinada ya no basta: hace falta el móvil |
| **Guardia en todas las rutas** | `/_dash-update-component` es quien devuelve las transacciones y los saldos. Con el login solo en la portada, seguiría contestando a cualquiera que la llamara a mano |
| **Bloqueo progresivo** | Tras 5 fallos la cuenta y la IP se bloquean un rato que se duplica con cada tanda. Probar contraseñas a lo bruto deja de avanzar |
| **Aviso por Telegram** | Cada entrada y cada tanda de fallos llega al grupo: si alguien lo intenta, se enteran los dos |
| **Sesión con caducidad** | Se cierra a las 2 h de inactividad y a las 12 h en todo caso. Un móvil olvidado encima de una mesa no es una llave eterna |
| **Cookie atada al navegador** | Una cookie copiada a otro aparato no sirve |
| **Cookie `HttpOnly` + `SameSite=Lax`** | Ni la lee el JavaScript de la página ni viaja en peticiones que dispare otra web |
| **Token CSRF en el formulario** | Nadie puede hacer que inicies sesión desde otra página |
| **HTTPS forzado + HSTS** | La contraseña no viaja nunca en claro; el navegador deja de intentar `http://` |
| **Cabeceras y CSP** | Sin iframes, sin scripts de dominios ajenos, sin caché de los datos en el navegador |
| **Comprobación de tiempo constante** | Ni el mensaje ni lo que tarda el login delatan si un usuario existe |

Y lo de siempre:

- ✅ Credenciales de Google fuera del código (archivo JSON externo)
- ✅ `.gitignore` protege el JSON de credenciales y `.env`
- ✅ Docker corre como usuario no-root
- ✅ Manejo de excepciones en todas las operaciones de BD
- ✅ Reconexión automática a Google Sheets si la sesión expira

### Las rutas que siguen abiertas

No pueden exigir cookie, así que cada una se defiende por su cuenta:

| Ruta | Para qué | Cómo se protege |
|------|----------|-----------------|
| `/salud` | El latido que mantiene despierto el servicio | No dice nada que no sepa ya quien conozca la URL |
| `/validar` | El botón «Sí, está completo» del correo | Firma HMAC en el enlace (`SECRETO_VALIDACION`) |
| `/tareas/alerta-diaria` | El cron que manda el correo cada mañana | `TOKEN_TAREAS`; sin token configurado queda deshabilitada |
| `/tareas/alertas-tarjetas` | El cron de los avisos de las tarjetas | `TOKEN_TAREAS`; sin token configurado queda deshabilitada |
| `/telegram/webhook` | Los mensajes que recibe el bot | Cabecera `X-Telegram-Bot-Api-Secret-Token` (`TELEGRAM_WEBHOOK_SECRET`); sin secreto queda deshabilitada |

Hay una prueba que recorre el mapa de rutas de Flask y falla si aparece una
ruta nueva sin protección, para que esta lista no se quede desactualizada.

### Un detalle del despliegue

El bloqueo por intentos fallidos y el «un código vale una sola vez» se guardan
en la memoria del proceso. Con **varios workers**, cada uno lleva su propia
cuenta, así que 5 intentos se convierten en 5 × número de workers. Por eso el
`Dockerfile` arranca Gunicorn con **un worker y cuatro hilos**: para dos
personas sobra, y así los límites son exactos. Si cambias esa configuración (o
si en Render pusiste tu propio *start command*), tenlo en cuenta.

### Si os quedáis fuera

- **Contraseña olvidada:** vuelve a ejecutar `python seguridad.py`, genera una
  nueva y reemplaza la variable `CLAVE_*` en Render.
- **Móvil perdido con el segundo factor:** borra la variable `TOTP_*` de esa
  persona y reinicia; volverá a entrar solo con contraseña. Luego genera un
  secreto nuevo.
- **«Demasiados intentos fallidos»:** se pasa solo (como mucho 15 minutos), o
  antes reiniciando el servicio.

### Ajustes opcionales

Todos tienen un valor por defecto razonable; se cambian por variable de entorno
(están documentados en `.env.example`): `MINUTOS_INACTIVIDAD`, `HORAS_SESION`,
`INTENTOS_LIBRES`, `BLOQUEO_BASE_SEGUNDOS`, `FORZAR_HTTPS`, `COOKIE_SEGURA`,
`MAX_PETICION_MB`.

---

## 🧪 Pruebas

```bash
pip install pytest
python -m pytest tests/ -v
```

**648 pruebas**, sin salir a la red: usan un doble de Google Sheets y motores
de facturas simulados, así que no hacen falta credenciales ni gastan cuota.

Entre ellas, 76 son de control de acceso (`tests/test_seguridad.py`) y están
escritas desde fuera, como lo intentaría alguien que conoce la URL: sin cookie,
con la cookie de otro, con la contraseña equivocada, con un código caducado. No
comprueban que el login funcione, sino que **lo que debe fallar, falla**.

Se ejecutan solas en cada push y cada pull request
(`.github/workflows/pruebas.yml`), en dos trabajos:

| Trabajo | Qué comprueba |
|---------|---------------|
| `pruebas` | `pyflakes` + las 648 pruebas en Python 3.11 |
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
