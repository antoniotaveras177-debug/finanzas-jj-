# Comercializar Finanzas JJ

Plan para convertir la app de Jose y Jeanny en un producto que se despliega
solo, cobra por uso y se personaliza para cada cliente sin tocar código.

Este documento no es una lista de deseos: parte de lo que el repositorio ya
hace hoy, señala exactamente qué falta, y ordena el trabajo por lo que
primero produce dinero.

---

## 1. Qué tienes realmente

Vale la pena ser honesto sobre el punto de partida, porque determina la
estrategia entera.

### Lo que juega a favor

**La app ya es multi-cliente por accidente.** Todo lo que distingue a un
cliente de otro está en variables de entorno: `SPREADSHEET_ID`,
`USUARIOS_APP` con su `CLAVE_<NOMBRE>` y `TOTP_<NOMBRE>`,
`CORREOS_RESPONSABLES`, `TELEGRAM_CHAT_ID`, `DIA_INICIO_CICLO`. Un
despliegue es un cliente. Eso no es una limitación que haya que arreglar
antes de vender: es el modelo de negocio más rápido que tienes disponible,
y funciona hoy.

**La lectura de facturas con IA es el gancho.** Es la única parte del
producto que produce un momento de asombro medible en segundos: foto del
recibo del colmado, y la transacción aparece categorizada. Todo el
marketing debería girar alrededor de esos cuatro segundos.

**Está diseñada para dos personas, no adaptada a dos personas.** La
validación diaria por separado, el correo con botón de «sí, está
completo», el aviso a la otra persona cuando una valida: eso no es una
función, es un ritual de pareja. Las apps de presupuesto grandes tratan lo
compartido como un añadido.

**El ciclo empieza el día 14, no el día 1.** `DIA_INICIO_CICLO` es una
lectura correcta del mercado: la gente vive por quincena, no por mes
calendario. Ninguna app internacional hace eso bien.

**La seguridad es de verdad.** Hash scrypt, segundo factor TOTP por RFC
6238, bloqueo exponencial por intentos fallidos, huella de sesión, CSRF.
Para vender algo que toca dinero ajeno, esto ya está resuelto, y es raro
que lo esté.

**Los datos viven en el Google Sheet del cliente.** Esto parece una
debilidad técnica y es tu mejor argumento comercial. Lo desarrollo en la
sección 5.

### Lo que bloquea la venta

| Bloqueo | Dónde está | Gravedad |
|---|---|---|
| La marca «Finanzas JJ» está escrita a mano en 16 sitios | `app.py`, `seguridad.py`, `notificaciones.py`, `styles.css` | Alta |
| La moneda `RD$` está escrita a mano en ~12 sitios | `app.py` | Alta |
| Las categorías son un diccionario fijo | `app.py:35` | Alta |
| El cliente no puede dar de alta usuarios sin redesplegar | `seguridad.py`, las claves son variables de entorno | Media |
| No hay registro de clientes, ni cobro, ni alta automática | — | Media |
| Una sola Service Account abre todos los Sheets de todos los clientes | `database.py:144` | **Crítica** |
| El modelo por defecto para leer facturas es el más caro | `facturas.py:31` | Alta (margen) |

El diccionario de categorías incluye `Diezmo`. Eso dice algo sobre para
quién se construyó, y más adelante resulta ser una pista de marketing
valiosa, pero un colmado no tiene esa categoría y una familia sin iglesia
tampoco.

### El techo técnico que hay que conocer antes de prometer nada

`database.py` lee `SPREADSHEET_ID` al importar el módulo, y la instancia de
`GoogleSheetsDB` es un singleton con su caché global. `seguridad.py` hace
`USUARIOS = cargar_usuarios()` también al importar. Traducido: **un proceso
sirve a un cliente y solo a uno**. No es un defecto —para dos personas es
la decisión correcta— pero significa que «un servidor, muchos clientes en
el mismo proceso» exige un refactor real de las 7.500 líneas, no un ajuste.

La buena noticia es que no lo necesitas para los primeros 20 clientes.

---

## 2. Qué modelo de negocio elegir

Tres caminos. No son igual de caros ni de rápidos.

### A. Instancia gestionada — empieza aquí

Cada cliente recibe su propio contenedor y su propio Google Sheet. Tú
aprovisionas, tú cobras mensualidad más una cuota de instalación.

- **Cuándo puedes vender el primero:** esta semana. La arquitectura ya lo
  permite; solo falta automatizar lo que hoy haces a mano.
- **Cuánto aguanta:** cómodamente 30–50 clientes en un VPS de 40 US$/mes.
- **Por qué es el correcto ahora:** cobras precio de servicio, no precio de
  app. Con 25 clientes a 15 US$ estás en ~375 US$/mes con costes de ~50.

### B. SaaS multi-inquilino con autoservicio

Registro público, el cliente se da de alta solo, cobro automático.

- **Qué exige:** refactor del contexto de inquilino en `database.py` y
  `seguridad.py`, tabla de clientes, pasarela de pago, panel de
  administración, soporte. Meses, no semanas.
- **Cuándo:** solo después de que A demuestre que hay demanda real y
  repetida. Construirlo antes es la forma más común de morir.

### C. Licencia de marca blanca

Vendes la instancia con la marca del cliente a contadores, asesores
financieros o consultoras que la revenden a sus propios clientes.

- **Ticket:** alto y de una vez, más mantenimiento anual.
- **Por qué importa:** el mismo trabajo de la sección 3 (sacar marca,
  moneda y categorías a configuración) habilita A y C a la vez. Un contador
  con 15 clientes pequeños es 15 instancias vendidas en una sola
  conversación.

**Recomendación: A ahora, C cuando aparezca el primer contador interesado,
B solo pasando los 20 clientes de pago.**

---

## 3. Cobrar por uso: qué medir y a qué precio

### Qué se puede medir de verdad

La única variable que te cuesta dinero real por cada uso es **la lectura de
facturas con IA**. Todo lo demás (transacciones, gráficas, correos) es
prácticamente gratis. Por eso el medidor debe ser ese, y no uno inventado.

| Métrica | ¿Sirve? | Por qué |
|---|---|---|
| Facturas leídas con IA al mes | **Sí, la principal** | Es tu coste variable real |
| Número de usuarios | Sí, para separar planes | Fácil de entender, fácil de aplicar |
| Transacciones al mes | Como límite de plan, no como contador | No te cuesta nada; medirlo molesta sin motivo |
| Cuentas y tarjetas | Como límite de plan | Igual |
| Horas de instancia | **No** | El cliente no sabe qué es y no le importa |

### Arreglo urgente de margen

`facturas.py:31` usa `claude-opus-5` por defecto con `max_tokens=8000`.
Opus es el modelo más capaz de la familia y para leer un recibo es
matarlo con un cañón: estás pagando precio premium por una tarea de
extracción estructurada que un modelo pequeño resuelve igual de bien.

- Plan base y familiar: modelo pequeño (Haiku) o Gemini, que además tiene
  capa gratuita. `MODELO_ANTHROPIC` ya es configurable, así que es cambiar
  una variable de entorno por plan.
- Plan negocio: puedes ofrecer el modelo grande como diferencial para
  facturas complejas de varias páginas.

Mide el coste real por factura antes de fijar precios. Es el número que
decide si el negocio tiene margen o no.

### Planes propuestos

Precios en pesos dominicanos, porque cobrar en dólares en este mercado
levanta una barrera psicológica innecesaria. Los rangos son puntos de
partida para validar con clientes reales, no verdades.

| | **Pareja** | **Familia** | **Negocio** |
|---|---|---|---|
| Usuarios | 2 | 5 | Ilimitados |
| Facturas IA / mes | 30 | 100 | 400 |
| Presupuestos | Sí | Sí | Sí |
| Telegram + correo diario | Sí | Sí | Sí |
| Exportación contable | — | — | Sí |
| Soporte | Correo | Correo | WhatsApp directo |
| **Al mes** | ~RD$ 350 | ~RD$ 850 | ~RD$ 2.200 |

**Instalación: RD$ 1.500–3.000, una sola vez.** Cubre configurar su Sheet,
sus categorías, sus usuarios con segundo factor, su logo y su grupo de
Telegram. Esta cuota es la que hace viable el modelo A con pocos clientes,
y además filtra a quien no va a usar el producto.

**Excedente:** pasada la cuota de facturas, cóbralas sueltas (p. ej. RD$ 5
cada una) o invita a subir de plan. Nunca cortes el servicio: una app de
finanzas que deja de funcionar a mitad de mes pierde al cliente para
siempre.

**Anual con dos meses gratis.** El cobro por adelantado es lo que paga el
VPS del año.

### Cobrar en República Dominicana

Confirma antes de construir nada: Stripe no ha operado históricamente con
comercios dominicanos, así que lo más probable es que necesites Azul (Banco
Popular), CardNet, tPago o PayPal — o una LLC en Estados Unidos si quieres
Stripe. Verifica la disponibilidad actual antes de decidir.

Para los primeros 10 o 15 clientes: **transferencia bancaria y una hoja de
cálculo**. No construyas facturación automática antes de tener a quién
facturar.

---

## 4. Personalización automática por cliente

Aquí está el trabajo de ingeniería, y es menos del que parece.

### Paso 1 — Sacar a configuración lo que está escrito a mano

Un módulo `marca.py` que lea del entorno con los valores actuales como
defecto, de modo que la instancia de Jose y Jeanny siga funcionando igual:

```python
NOMBRE_APP   = os.environ.get("NOMBRE_APP", "Finanzas JJ")
MONEDA       = os.environ.get("MONEDA", "RD$")
LOGO         = os.environ.get("LOGO_URL", "")
COLOR_PRIMARIO = os.environ.get("COLOR_PRIMARIO", "#2c3e50")
CATEGORIAS   = json.loads(os.environ.get("CATEGORIAS_JSON", "")) or CATEGORIAS_DEFECTO
```

Y sustituir:

- Las 16 apariciones de `Finanzas JJ` (incluido `EMISOR_TOTP` en
  `seguridad.py`, que es lo que el cliente ve en su app de códigos, y el
  remitente del correo en `notificaciones.py`).
- Las ~12 de `RD$` en `app.py`, con una función `moneda(valor)` única.
- El diccionario `CATEGORIAS` de `app.py:35`.

Detalle que ya está bien resuelto: `facturas.py` recibe `categorias` como
parámetro en `extraer_factura`, así que la IA ya lee con las categorías que
le pases. No hay que tocarlo.

Esto es un día o dos de trabajo y es el que desbloquea todo lo demás.

### Paso 2 — Plantilla de Google Sheet que se copia sola

Ten un Sheet maestro con las cuatro hojas y sus cabeceras. El alta de un
cliente lo copia con la API de Drive (`files.copy`), lo comparte con la
Service Account y devuelve el nuevo ID. Son unas veinte líneas y elimina el
paso manual más lento del proceso actual.

### Paso 3 — Generar credenciales sin preguntar nada

`seguridad.py` ya trae el generador (`_asistente()`), pero es interactivo:
pide contraseñas por teclado. Para automatizar hace falta un modo no
interactivo:

```
python seguridad.py --usuarios "Ana,Luis" --json
```

que devuelva `SECRETO_SESION`, los `CLAVE_<NOMBRE>` con contraseñas
provisionales generadas y los `TOTP_<NOMBRE>`, más los códigos QR para
enviar en el correo de bienvenida. La lógica de hash y de TOTP ya existe;
solo falta la envoltura.

### Paso 4 — Un solo script de alta

`aprovisionar.py` que tome una ficha de cliente y haga todo el recorrido:

```yaml
cliente: "Familia Pérez"
subdominio: perez
usuarios: [Ana, Luis]
correos:
  Ana: ana@ejemplo.com
  Luis: luis@ejemplo.com
moneda: "RD$"
dia_inicio_ciclo: 14
categorias_extra: [Colegio, Mascota]
plan: familia
telegram: true
```

y ejecute: copiar el Sheet → generar credenciales → escribir el `.env` →
levantar el contenedor → apuntar el subdominio → enviar el correo de
bienvenida con los QR. De media hora de trabajo manual a dos minutos
desatendidos.

### Paso 5 — Dónde alojarlo

| Opción | Coste a 20 clientes | Veredicto |
|---|---|---|
| Render, un servicio por cliente | ~140 US$/mes | Cómodo, pero se come el margen |
| VPS propio + Docker Compose + Traefik | ~40 US$/mes | **La opción correcta** |

Un VPS mediano aguanta 30 contenedores de esta app sin sudar: cada uno es
un Gunicorn con un worker y cuatro hilos. Traefik enruta
`cliente.tudominio.com` al contenedor que toque y gestiona los
certificados. El alta es generar un fragmento de Compose y levantarlo.

### Paso 6 — El riesgo que no puedes ignorar

**Una sola Service Account con acceso a todos los Sheets es una llave
maestra.** Si se filtra ese JSON, se filtran las finanzas de todos tus
clientes a la vez. Antes de pasar de unos pocos clientes:

- Una Service Account por cliente, o al menos un proyecto de Google Cloud
  por cada grupo de clientes.
- Rotación programada de claves.
- La clave nunca en el repositorio ni en la imagen Docker (el `Dockerfile`
  ya lo hace bien: monta el volumen en tiempo de ejecución).

Hay además un límite técnico real: **la cuota de la API de Sheets es por
proyecto de Google Cloud, no por contenedor.** Son del orden de 60 lecturas
por minuto y por usuario. Con muchos clientes en el mismo proyecto, se
comparte el cupo. El caché de 30 segundos (`CACHE_TTL_SEGUNDOS`) absorbe la
mayor parte, pero separar por proyecto resuelve el techo y el riesgo de
seguridad de una vez.

### Paso 7 — Si algún día quieres el modelo B

El refactor está acotado, aunque no es pequeño: convertir el
`SPREADSHEET_ID` de módulo y el singleton de `database.py` en una fábrica
por inquilino indexada por subdominio, y el `USUARIOS = cargar_usuarios()`
de `seguridad.py` en una consulta por inquilino contra una tabla de
clientes. Toca el modelo de seguridad, así que exige pruebas nuevas.
No lo hagas antes de tiempo.

---

## 5. Estrategias de marketing

### El posicionamiento

No compitas con apps de presupuesto. Ese mercado está saturado, lo dominan
marcas internacionales con presupuestos enormes, y «controla tus gastos» es
un mensaje que nadie escucha ya.

Compite con **la discusión de fin de mes**. El mecanismo único de tu
producto —los dos validan el día por separado— no es una función de
contabilidad, es un acuerdo de pareja hecho software. Eso es lo que vendes.

> **«Las cuentas claras conservan la pareja.»**

El refrán ya existe en español y todo el mundo lo reconoce. Cámbiale la
última palabra y tienes una marca.

Segunda línea, para el lado funcional:

> **«Tómale foto al recibo. Del resto nos encargamos.»**

### Los segmentos, por orden de facilidad de venta

1. **Parejas jóvenes profesionales (25–40)** que acaban de juntar las
   finanzas. Es donde más duele el problema. Pagan poco pero recomiendan
   mucho.
2. **Familias que viven por quincena.** El día 14 del ciclo es literalmente
   su calendario. Ninguna app internacional les habla.
3. **Micronegocios: colmados, salones, talleres, delivery.** Aquí está el
   dinero de verdad. Ya fotografían recibos, necesitan ver el flujo de
   caja, y pagan tres o cuatro veces más que una pareja. El producto casi
   no cambia: categorías distintas y quizá un campo de proveedor.
4. **Contadores y asesores.** El canal de mayor palanca de todos: una
   conversación puede convertirse en quince instancias. Trátalos como
   socios, no como clientes.

### Los canales, en orden de retorno

**1. Vídeo corto enseñando el truco del recibo.** TikTok, Reels, Shorts.
Quince segundos: mano sosteniendo un recibo arrugado del colmado, foto,
y la transacción aparece categorizada en el panel. Sin voz, con texto
sobreimpreso. Tres por semana. Es el canal de mayor retorno para este
producto porque su magia es visual e instantánea — y eso es exactamente lo
que premia el algoritmo.

**2. Contenido sobre finanzas en pareja, en español.** Hay demanda de
búsqueda y casi ningún producto que la atienda bien. «Cómo dividir los
gastos cuando uno gana más», «el método de la quincena», «qué hacer cuando
uno gasta y el otro ahorra». Cada pieza termina en la app, sin forzar.

**3. WhatsApp y referidos.** En República Dominicana la distribución es
WhatsApp, no el correo. Y tu producto es viral por construcción: cada
cliente son dos personas que ya hablan de él entre ellas. Mete el referido
dentro de la app — «invita a otra pareja, los dos reciben un mes gratis».

**4. Iglesias y comunidades de fe.** La categoría `Diezmo` del código no es
casualidad, y señala un canal que casi nadie explota. Muchas iglesias dan
cursos de administración financiera para matrimonios: son audiencias ya
reunidas, ya convencidas de que hay que ordenar el dinero, y que confían en
la recomendación institucional. Ofrece licencia de grupo a la iglesia.
Es probablemente tu canal más infravalorado.

**5. Contadores como red de reventa.** Comisión recurrente del 30–40 %, o
véndeles la instancia de marca blanca con su propio logo (que el paso 1 de
la sección 4 hace posible). Ellos ya tienen la confianza del cliente y el
acceso a sus números.

**6. Demo pública con datos ficticios.** `demo.tudominio.com`, sin
registro, que se reinicia cada noche. Elimina de golpe la objeción de «¿y
esto qué es exactamente?». Con tu arquitectura cuesta un contenedor más y
un cron.

**7. Product Hunt y comunidades hispanas de creadores.** Para credibilidad
y enlaces, no para ingresos. Que no te distraiga.

### Las tres objeciones reales y cómo se responden

**«¿Mis datos financieros en manos de quién?»**
La hoja está en el Drive del cliente, a su nombre. Tú no almacenas sus
finanzas en ningún sitio. Es un argumento genuinamente fuerte y mucha gente
lo encuentra decisivo: ponlo en la portada, no en las preguntas
frecuentes.

**«¿Y si cierras el negocio?»**
Se quedan con el Sheet y con todo el histórico. Decirlo abiertamente
convierte, porque demuestra que no los estás secuestrando.

**«Ya llevo mis cuentas en Excel.»**
Perfecto: debajo de esto hay una hoja de cálculo. Esto *es* tu Excel, con
una cámara, un teléfono y tu pareja dentro.

Y una advertencia honesta que debes anticipar: **las facturas se envían a
un proveedor de IA para leerlas.** Dilo tú antes de que lo pregunten, en
los términos y en la conversación de venta.

### Antes de cobrarle a un desconocido

No es opcional y no es caro de resolver:

- Términos de servicio y política de privacidad.
- La Ley 172-13 de protección de datos personales dominicana aplica a lo
  que estás haciendo. Consulta con alguien que sepa; no improvises.
- Deja por escrito qué pasa con los datos si el cliente se va.

---

## 6. Los primeros 90 días

| Semanas | Qué hacer | Resultado |
|---|---|---|
| 1–2 | Sacar marca, moneda y categorías a configuración. Escribir `aprovisionar.py`. Montar VPS con Traefik. Crear el Sheet plantilla. | Alta de cliente en 2 minutos |
| 3 | Instancia demo con datos ficticios. Una página de venta con el vídeo del recibo y un botón de WhatsApp. | Algo que enseñar |
| 4–6 | 10 clientes manuales, gratis o casi, a cambio de opinión honesta y un testimonio en vídeo. Amigos, familia, la iglesia, un colmado. | Saber qué falla de verdad |
| 7–12 | Empezar a cobrar. Tres vídeos por semana. Hablar con tres contadores. | Primeros ingresos recurrentes |

**Meta realista al cierre del trimestre:** 25–40 clientes de pago, del
orden de 200–400 US$ al mes, con un coste de infraestructura cercano a 50.
Es modesto, y es exactamente lo que necesitas: la prueba de que alguien que
no te conoce paga por esto.

### Lo que NO debes hacer antes de 20 clientes de pago

- El SaaS multi-inquilino con registro público.
- La facturación automática.
- Una app móvil (la web ya es responsiva).
- Publicidad pagada.
- Más funciones. El producto ya hace más de lo que la mayoría usará.

---

## 7. Resumen en una página

**El producto ya es vendible hoy.** Un despliegue equivale a un cliente y
esa era la arquitectura correcta desde el principio.

**Falta poco para automatizarlo:** sacar marca, moneda y categorías a
configuración, copiar el Sheet plantilla por API, y envolver el generador
de credenciales que ya existe en un script de alta.

**Cobra por facturas leídas con IA**, que es tu único coste variable real,
y cambia el modelo por defecto: hoy usas el más caro para la tarea más
repetitiva.

**Separa las Service Accounts antes de crecer.** Hoy una sola llave abre
las finanzas de todos.

**Véndelo como producto de pareja, no de presupuesto.** El mercado de apps
de gastos está muerto; el de «dejen de pelear por la plata» está vacío en
español.

**El primer cliente de pago vale más que la siguiente función.**
