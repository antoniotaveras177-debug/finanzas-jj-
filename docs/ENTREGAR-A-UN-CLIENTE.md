# Entregar la app a una pareja

Qué pedir, qué preparar y qué comandos ejecutar para que una pareja que no
eres tú esté usando la app hoy mismo.

El alta en sí son tres comandos. Casi todo lo demás de esta guía se hace **una
sola vez**, antes del primer cliente.

---

## 1. Antes del primer cliente (una sola vez)

Cinco cuentas. Ninguna cuesta dinero para empezar.

### Google Cloud — para las hojas de datos

1. Crea un proyecto en <https://console.cloud.google.com>.
2. Habilita **Google Sheets API** y **Google Drive API**. Las dos: Drive es la
   que permite crear y compartir la hoja de cada cliente.
3. **IAM y administración → Cuentas de servicio → Crear**. Descarga su JSON.
4. Guárdalo como `credentials/service_account.json`.

> ⚠ Ese JSON abre los datos de **todos** tus clientes. Cuando pases de unos
> pocos, usa una cuenta de servicio por cliente. Está explicado en
> [COMERCIALIZACION.md](COMERCIALIZACION.md#paso-6--el-riesgo-que-no-puedes-ignorar).

### Lectura de facturas

Una clave de <https://console.anthropic.com> y/o una de
<https://aistudio.google.com/apikey>. Gemini tiene capa gratuita, así que para
empezar vale con esa.

Es tu único coste que crece con el uso. Deja un modelo pequeño por defecto: el
grande cuesta mucho más y para leer un recibo no lee mejor.

### Correo — para la alerta diaria

Una cuenta en <https://www.brevo.com> y un remitente verificado. Brevo manda
por HTTPS, que es lo que funciona cuando el alojamiento bloquea los puertos
SMTP (Render los bloquea).

### Dónde desplegar

Un VPS con Docker es lo que sale a cuenta: uno mediano aguanta treinta
instancias. Con [Traefik](https://doc.traefik.io/traefik/) delante, cada
cliente queda en `sucliente.tudominio.com` con su certificado.

Render también vale y es más cómodo, pero son unos 7 US$ por cliente al mes.

### Telegram (opcional)

Habla con [@BotFather](https://t.me/BotFather), manda `/newbot` y guarda el
token. Un solo bot sirve para todos los clientes: cada pareja lo añade a su
propio grupo.

### Y deja escritas las claves compartidas

```bash
cp plataforma.env.example clientes/plataforma.env
# rellena GOOGLE_CREDENTIALS_JSON, la clave de IA y la de Brevo
```

Esto no se repite por cliente. El alta de cada uno monta este fichero junto al
suyo.

---

## 2. Lo que le pides a la pareja

Mándales esto tal cual por WhatsApp. Son siete preguntas.

> 1. ¿Cómo se llaman los dos? Tal como quieren verlo en la app.
> 2. Un correo de cada uno. Ahí llega el aviso diario para confirmar los gastos.
> 3. ¿Qué día del mes les entra el sueldo? El mes de la app empieza ese día,
>    no el 1.
> 4. ¿Qué cuentas y tarjetas quieren llevar? De cada una: nombre, si es cuenta
>    de ahorro, tarjeta de crédito, préstamo o fondo de inversión, y cuánto
>    tiene ahora. De las tarjetas, además, el límite y el disponible que dice
>    el banco.
> 5. ¿Cómo quieren que se llame su app? Por ejemplo «Finanzas Pérez».
>    ¿Y de qué color la prefieren: rosa, verde, cielo, carmesí, oliva,
>    frambuesa o eléctrico? Luego cada uno puede cambiarlo en su móvil.
> 6. ¿Quieren avisos al instante en un grupo de Telegram? Si sí, que creen el
>    grupo con los dos y te digan cuándo, para añadir el bot.
> 7. ¿Les sirven estas categorías de gasto, o quieren cambiar alguna? (Esto
>    lo pueden cambiar ellos después desde la app, pero arrancar con las
>    suyas les ahorra el primer rato.)
>    Hogar, Alimentación, Transporte, Salud, Diezmo, Entretenimiento, Deudas,
>    Ahorros, Extras, Higiene Personal.

La séptima importa menos que antes, porque **las categorías se editan desde la
app** (Plan → Categorías): la ficha solo decide con cuáles arrancan. Aun así
conviene preguntar, porque las de defecto incluyen `Diezmo`, que no todo el
mundo usa, y a un negocio le hacen falta otras.

---

## 3. El alta

### Rellena la ficha

```bash
python aprovisionar.py --ficha-ejemplo > clientes/perez.json
```

Abre ese fichero y pon lo que te dijeron:

```json
{
  "cliente": "Familia Pérez",
  "slug": "perez",
  "nombre_app": "Finanzas Pérez",
  "titulares": "Ana & Luis",
  "usuarios": ["Ana", "Luis"],
  "correos": { "Ana": "ana@ejemplo.com", "Luis": "luis@ejemplo.com" },
  "moneda": "RD$",
  "tema": "rosa",
  "dia_inicio_ciclo": 14,
  "url_app": "https://perez.tudominio.com",
  "puerto": 8051,
  "hoja": null,
  "categorias": null,
  "telegram": { "bot_token": "", "chat_id": "" },
  "cuentas": [
    { "nombre": "Ahorros Popular", "tipo": "Cuenta de Ahorro",
      "balance_inicial": 25000 },
    { "nombre": "Visa Popular", "tipo": "Tarjeta de Crédito",
      "balance_inicial": 0, "limite_credito": 50000,
      "disponible_credito": 50000 }
  ]
}
```

Lo que conviene saber de algunos campos:

| Campo | Qué hace |
|---|---|
| `slug` | El nombre de la carpeta y del contenedor. Si lo dejas vacío se deduce. |
| `puerto` | **Uno distinto por cliente** si van en el mismo servidor sin Traefik. |
| `hoja` | `null` crea la hoja. Con un ID, usa una que ya exista (ver abajo). |
| `categorias` | Con cuáles **arranca**. `null` deja las de siempre. Después se editan en la app. |
| `dia_inicio_ciclo` | Entre 1 y 28, para que el día exista también en febrero. |
| `tema` | Con qué color abre la app. Vacío deja el de serie. |
| `tipo` de cuenta | Solo `Cuenta de Ahorro`, `Tarjeta de Crédito`, `Préstamo` o `Fondo Inversión`. |

### Ensáyalo en seco

```bash
python aprovisionar.py --ficha clientes/perez.json --simular
```

No toca Google ni necesita credenciales: valida la ficha y escribe los
ficheros para que los mires. Si algo falta, te lo dice todo de una vez en
lugar de reventar a medio alta.

### Hazlo de verdad

```bash
python aprovisionar.py --ficha clientes/perez.json
```

Esto crea la hoja de cálculo, la comparte con los dos correos, deja las cuatro
pestañas con sus cabeceras, escribe las cuentas iniciales, genera las
contraseñas y el segundo factor, y deja en `clientes/perez/`:

| Fichero | Qué es |
|---|---|
| `.env` | Las variables de su instancia. Solo lleva **hashes**, nunca contraseñas. |
| `docker-compose.yml` | Cómo levantarla. |
| `ENTREGA.md` | Lo que hay que decirles, con las contraseñas. **Bórralo después.** |
| `qr-*.svg` | El QR del segundo factor de cada uno (si tienes `qrcode` instalado). |

Con Traefik delante, añade `--traefik`: en lugar de publicar el puerto pone
las etiquetas de enrutado.

### Levántala

```bash
docker compose -f clientes/perez/docker-compose.yml up -d
curl https://perez.tudominio.com/salud
```

---

## 4. La entrega

El `ENTREGA.md` ya trae el texto. Lo esencial:

- A cada persona, **solo sus credenciales**, y por un canal que luego se pueda
  borrar.
- El segundo factor se da de alta escaneando su QR, o escribiendo a mano la
  clave que está en el fichero.
- Comprueba delante de ellos que entran al primer intento. El `ENTREGA.md`
  trae el código que era válido al generarse para que puedas cotejar.
- **Diles que la cambien al entrar.** En Plan → Tu contraseña. La de la
  entrega la conoces tú; la que elijan ellos, no. Eso es lo que convierte
  la contraseña de instalación en una contraseña de verdad.
- **Borra `ENTREGA.md`.** Es el único sitio donde las contraseñas existen en
  claro; el `.env` solo tiene el hash, así que después ni tú puedes
  recuperarlas.

```bash
shred -u clientes/perez/ENTREGA.md   # o rm, si tu sistema no trae shred
```

---

## 5. Lo que queda por programar

### La alerta diaria

Un cron externo, una vez al día por la mañana:

```
https://perez.tudominio.com/tareas/alerta-diaria?token=<TOKEN_TAREAS del .env>
```

Sin el token el endpoint está deshabilitado, así que el token es lo que lo
protege. Cada cliente tiene el suyo.

### Mantenerla despierta (solo en Render)

El plan gratuito duerme el servicio a los 15 minutos. `GET /salud` lo
despierta. Limita el cron a las horas en que la usan: 24 horas al día se come
casi todo el cupo mensual de horas de la cuenta.

En un VPS propio esto no aplica.

### El grupo de Telegram

Si lo quieren: que creen el grupo, añade el bot, escribe algo en el grupo y
abre `https://api.telegram.org/bot<TOKEN>/getUpdates`. El número negativo de
`"chat":{"id":-100...}` es el `chat_id`. Ponlo en la ficha y rehaz el alta con
`--rehacer`, o añádelo a mano al `.env` y reinicia el contenedor.

---

## 6. Si quieren que la hoja sea suya de verdad

Por defecto la hoja la crea la cuenta de servicio, así que la propietaria es
ella y la pareja son editores. Lo ven todo, lo editan todo y lo pueden
exportar, pero no es su documento.

Para que lo sea:

1. Que creen ellos una hoja de cálculo vacía en su Drive.
2. Que la compartan como **Editor** con el correo de tu cuenta de servicio
   (acaba en `.iam.gserviceaccount.com`).
3. Pon el ID de la hoja en el campo `hoja` de la ficha.

El script detecta que ya existe, no crea nada y solo añade las pestañas que
falten. Es un paso manual para ellos a cambio de poder decirles, literalmente,
que sus datos están en su Drive.

---

## 7. Lo que todavía no se puede

Dilo antes de que lo descubran:

- **No pueden añadir usuarios** ellos mismos: las claves son variables de
  entorno. La suya propia sí la pueden cambiar (Plan → Tu contraseña), y
  las categorías también.
- **Si olvidan la contraseña, no hay «recuperarla».** No hay correo de
  recuperación: tienes que regenerársela tú y redesplegar. Díselo, y diles
  que la guarden en un gestor.
- **Las facturas se envían a un proveedor de IA** para leerlas. Esto se dice
  siempre, en la conversación y por escrito.
- **Un proceso sirve a un cliente.** Es la razón de que cada uno tenga su
  contenedor, y por ahora es una ventaja: nadie puede ver los datos de otro.

---

## 8. Cuando algo falla

| Síntoma | Causa casi siempre |
|---|---|
| `No puedo abrir la hoja '...'` | No está compartida con la cuenta de servicio. |
| `No encuentro las credenciales de Google` | Falta `GOOGLE_CREDENTIALS_JSON` o el JSON no está en su ruta. Para ensayar, `--simular`. |
| `'clientes/x' ya existe` | Alta previa. `--rehacer` la sobrescribe, con contraseñas nuevas. |
| La app abre pero no deja entrar a nadie | Faltan `CLAVE_<NOMBRE>` o están a nombre de otra persona. |
| El desplegable muestra nombres ajenos | `USUARIOS_APP` no coincide con las variables `CLAVE_*`. |
| No llega el correo diario | Remitente sin verificar en Brevo, o falta el cron. |

Para ver qué opina la propia app de su configuración:

```bash
python -c "import seguridad; print(seguridad.problemas_de_configuracion() or 'todo bien')"
```
