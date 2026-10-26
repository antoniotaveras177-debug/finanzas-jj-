#!/usr/bin/env python3
"""
aprovisionar.py — Dar de alta una pareja nueva, de principio a fin.

Hace en un comando lo que antes era media hora de trabajo manual: crea la hoja
de cálculo del cliente, la comparte con ellos, genera sus contraseñas y su
segundo factor, escribe el .env y el docker-compose de su instancia, y deja una
hoja de entrega con lo que hay que decirles.

    # ensayo en seco: no toca Google, no pide credenciales
    python aprovisionar.py --ficha-ejemplo > clientes/perez.json
    python aprovisionar.py --ficha clientes/perez.json --simular

    # de verdad
    python aprovisionar.py --ficha clientes/perez.json

Lo que NO hace, porque no puede: pedirle a la pareja sus datos, crear el grupo
de Telegram (hay que añadir el bot a mano) y levantar el contenedor. Al final
imprime exactamente lo que queda por hacer.

Las contraseñas en claro solo existen en la hoja de entrega y en la pantalla.
El .env lleva únicamente el hash scrypt: ni siquiera tú puedes recuperarlas
después, y eso es lo correcto.
"""

import argparse
import json
import os
import re
import secrets
import stat
import sys
from datetime import datetime

import marca
import seguridad
import temas

# Tipos que el desplegable de cuentas de la app admite. Sembrar una cuenta con
# un tipo distinto la deja fuera del formulario de edición.
TIPOS_CUENTA = ["Cuenta de Ahorro", "Tarjeta de Crédito", "Préstamo",
                "Fondo Inversión"]

RAIZ_CLIENTES = "clientes"


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                              LA FICHA                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

FICHA_EJEMPLO = {
    "cliente": "Familia Pérez",
    "slug": "perez",
    "nombre_app": "Finanzas Pérez",
    "titulares": "Ana & Luis",
    "usuarios": ["Ana", "Luis"],
    "correos": {"Ana": "ana@ejemplo.com", "Luis": "luis@ejemplo.com"},
    "moneda": "RD$",
    "tema": "rosa",
    "dia_inicio_ciclo": 14,
    "url_app": "https://perez.tudominio.com",
    "puerto": 8051,
    "hoja": None,
    "categorias": None,
    "telegram": {"bot_token": "", "chat_id": ""},
    "cuentas": [
        {"nombre": "Ahorros Popular", "tipo": "Cuenta de Ahorro",
         "balance_inicial": 25000},
        {"nombre": "Visa Popular", "tipo": "Tarjeta de Crédito",
         "balance_inicial": 0, "limite_credito": 50000,
         "disponible_credito": 50000},
    ],
}


def _aviso(texto: str) -> None:
    print(texto, file=sys.stderr)


def validar_ficha(f: dict) -> dict:
    """Comprueba la ficha y rellena lo que se puede deducir.

    Falla antes de tocar nada: un alta a medias deja una hoja huérfana en
    Google y un cliente esperando.
    """
    fallos = []

    cliente = str(f.get("cliente", "")).strip()
    if not cliente:
        fallos.append("falta 'cliente' (el nombre de la pareja o el negocio)")

    usuarios = [str(u).strip() for u in (f.get("usuarios") or []) if str(u).strip()]
    if not usuarios:
        fallos.append("falta 'usuarios' (al menos un nombre)")

    correos = {str(k).strip(): str(v).strip()
               for k, v in (f.get("correos") or {}).items() if str(v).strip()}
    for u in usuarios:
        if u not in correos:
            fallos.append(f"falta el correo de '{u}' en 'correos'")
    for destinatario, correo in correos.items():
        if "@" not in correo or correo.startswith("@") or correo.endswith("@"):
            fallos.append(f"el correo de '{destinatario}' no parece válido: {correo}")

    dia = f.get("dia_inicio_ciclo", 14)
    try:
        dia = int(dia)
    except (TypeError, ValueError):
        fallos.append("'dia_inicio_ciclo' tiene que ser un número")
        dia = 14
    if not 1 <= dia <= 28:
        fallos.append("'dia_inicio_ciclo' debe estar entre 1 y 28 "
                      "(para que el día exista también en febrero)")

    for cuenta in (f.get("cuentas") or []):
        nombre = str(cuenta.get("nombre", "")).strip()
        if not nombre:
            fallos.append("hay una cuenta sin 'nombre'")
        tipo = str(cuenta.get("tipo", "")).strip()
        if tipo not in TIPOS_CUENTA:
            fallos.append(f"la cuenta '{nombre}' tiene el tipo '{tipo}', que la app "
                          f"no ofrece. Usa uno de: {', '.join(TIPOS_CUENTA)}")

    tema = str(f.get("tema", "")).strip()
    if tema and tema not in temas.TEMAS:
        fallos.append(f"el tema '{tema}' no existe. Usa uno de: "
                      f"{', '.join(temas.TEMAS)}")

    categorias = f.get("categorias")
    if categorias is not None:
        if not isinstance(categorias, dict):
            fallos.append("'categorias' debe ser un objeto con Ingreso/Egreso/Transferencia")
        else:
            for clave in ("Ingreso", "Egreso", "Transferencia"):
                lista = categorias.get(clave)
                if not isinstance(lista, list) or not lista:
                    fallos.append(f"'categorias' no trae una lista para '{clave}'")

    if fallos:
        raise ValueError("La ficha tiene problemas:\n  · " + "\n  · ".join(fallos))

    slug = str(f.get("slug", "")).strip().lower()
    if not slug:
        slug = seguridad.sufijo_entorno(cliente).lower().replace("_", "-")

    return {
        "cliente": cliente,
        "slug": slug,
        "nombre_app": str(f.get("nombre_app") or cliente).strip(),
        "titulares": str(f.get("titulares") or " & ".join(usuarios)).strip(),
        "usuarios": usuarios,
        "correos": correos,
        "moneda": str(f.get("moneda") or "RD$").strip(),
        "tema": tema,
        "dia_inicio_ciclo": dia,
        "url_app": str(f.get("url_app") or "").rstrip("/"),
        "puerto": int(f.get("puerto") or 8050),
        "hoja": (str(f.get("hoja")).strip() or None) if f.get("hoja") else None,
        "categorias": categorias,
        "telegram": f.get("telegram") or {},
        "cuentas": f.get("cuentas") or [],
    }


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                            GOOGLE SHEETS                                  ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _cliente_google():
    """Abre sesión con Google usando las credenciales de la plataforma.

    gspread y google-auth se importan aquí y no arriba a propósito: en modo
    --simular el script tiene que funcionar sin tener nada instalado.
    """
    import gspread
    from google.oauth2.service_account import Credentials

    # Las claves compartidas viven en clientes/plataforma.env (así lo dice
    # docs/ENTREGAR-A-UN-CLIENTE.md), y nadie las carga por nosotros: este
    # script no importa `database`, que es quien llama a load_dotenv en la app.
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        for fichero in (os.path.join(RAIZ_CLIENTES, "plataforma.env"), ".env"):
            if os.path.exists(fichero):
                load_dotenv(fichero, override=False)

    alcances = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]

    crudo = os.environ.get("GOOGLE_CREDENTIALS_JSON")
    if crudo:
        creds = Credentials.from_service_account_info(json.loads(crudo), scopes=alcances)
    else:
        ruta = os.environ.get("GOOGLE_CREDENTIALS_PATH",
                              "credentials/service_account.json")
        if not os.path.exists(ruta):
            raise SystemExit(
                f"No encuentro las credenciales de Google en '{ruta}'.\n"
                f"Define GOOGLE_CREDENTIALS_JSON con el contenido del JSON, o "
                f"GOOGLE_CREDENTIALS_PATH con su ruta.\n"
                f"Para ensayar sin credenciales: añade --simular."
            )
        creds = Credentials.from_service_account_file(ruta, scopes=alcances)

    return gspread.authorize(creds), creds.service_account_email


def preparar_hoja(ficha: dict, simular: bool) -> dict:
    """Crea (o verifica) la hoja del cliente, la comparte y la deja con formato."""
    if simular:
        return {
            "id": "SIMULADO_" + secrets.token_hex(8),
            "url": "https://docs.google.com/spreadsheets/d/SIMULADO/edit",
            "creada": ficha["hoja"] is None,
            "service_account": "simulado@ejemplo.iam.gserviceaccount.com",
            "compartida_con": list(ficha["correos"].values()),
            "cuentas_sembradas": len(ficha["cuentas"]),
            "categorias_sembradas": sum(
                len(v) for v in (ficha["categorias"] or marca.CATEGORIAS).values()),
        }

    import gspread
    from database import SHEET_NAMES, COLS_TRANSACCIONES, COLS_CUENTAS, \
        COLS_PRESUPUESTO, COLS_VALIDACIONES, COLS_CATEGORIAS, COLS_ACCESO

    cliente_g, correo_sa = _cliente_google()

    if ficha["hoja"]:
        # La pareja creó la hoja en su propio Drive y la compartió con la
        # Service Account: así los datos son literalmente suyos.
        try:
            hoja = cliente_g.open_by_key(ficha["hoja"])
        except gspread.exceptions.SpreadsheetNotFound:
            raise SystemExit(
                f"No puedo abrir la hoja '{ficha['hoja']}'.\n"
                f"Pídele a la pareja que la comparta como Editor con:\n"
                f"  {correo_sa}"
            )
        creada = False
    else:
        hoja = cliente_g.create(f"{ficha['nombre_app']} — datos")
        creada = True

    # Las cuatro hojas con sus cabeceras. Mismo contrato que
    # database.initialize_sheets(), pero aquí no podemos usar el singleton:
    # apunta al SPREADSHEET_ID del entorno, no al del cliente nuevo.
    columnas = {
        "transacciones": COLS_TRANSACCIONES,
        "cuentas":       COLS_CUENTAS,
        "presupuesto":   COLS_PRESUPUESTO,
        "validaciones":  COLS_VALIDACIONES,
        "categorias":    COLS_CATEGORIAS,
        # No se siembra: vacía significa «nadie se ha cambiado la
        # contraseña todavía», y entonces valen las del .env.
        "acceso":        COLS_ACCESO,
    }
    existentes = {w.title for w in hoja.worksheets()}
    for clave, cols in columnas.items():
        titulo = SHEET_NAMES[clave]
        if titulo in existentes:
            continue
        w = hoja.add_worksheet(title=titulo, rows=1000, cols=len(cols))
        w.append_row(cols)

    # La hoja que Google crea por defecto ('Hoja 1') estorba: si queda, la app
    # la ignora, pero el cliente la ve y se pregunta qué es.
    if creada:
        for w in hoja.worksheets():
            if w.title not in set(SHEET_NAMES.values()):
                try:
                    hoja.del_worksheet(w)
                except Exception:
                    pass

    sembradas = _sembrar_cuentas(hoja, ficha, SHEET_NAMES["cuentas"], COLS_CUENTAS)
    cats = _sembrar_categorias(hoja, ficha, SHEET_NAMES["categorias"])

    compartida = []
    for correo in ficha["correos"].values():
        try:
            hoja.share(correo, perm_type="user", role="writer",
                       notify=False, email_message=None)
            compartida.append(correo)
        except Exception as e:
            _aviso(f"  ⚠ No pude compartir la hoja con {correo}: {e}")

    return {
        "id": hoja.id,
        "url": f"https://docs.google.com/spreadsheets/d/{hoja.id}/edit",
        "creada": creada,
        "categorias_sembradas": cats,
        "service_account": correo_sa,
        "compartida_con": compartida,
        "cuentas_sembradas": sembradas,
    }


def _sembrar_categorias(hoja, ficha: dict, titulo: str) -> int:
    """Deja en la hoja las categorías con las que arranca el cliente.

    A partir de aquí manda la hoja: la pareja las añade y las quita desde la
    app, y `CATEGORIAS_JSON` ya solo decide con cuáles empezaron.
    """
    cats = ficha["categorias"] or marca.CATEGORIAS
    w = hoja.worksheet(titulo)
    if len(w.get_all_values()) > 1:
        return 0
    filas = [[tipo, c] for tipo, lista in cats.items() for c in lista]
    if filas:
        w.append_rows(filas, value_input_option="USER_ENTERED")
    return len(filas)


def _sembrar_cuentas(hoja, ficha: dict, titulo: str, columnas: list) -> int:
    """Escribe las cuentas iniciales, saltando las que ya estén por nombre."""
    if not ficha["cuentas"]:
        return 0
    w = hoja.worksheet(titulo)
    ya = {str(v).strip().lower() for v in w.col_values(1)[1:]}

    filas = []
    for c in ficha["cuentas"]:
        nombre = str(c["nombre"]).strip()
        if nombre.lower() in ya:
            continue
        fila = {
            "Nombre_Cuenta": nombre,
            "Tipo_Cuenta": str(c["tipo"]).strip(),
            "Balance_Inicial": c.get("balance_inicial", 0) or 0,
            "Limite_Credito": c.get("limite_credito", "") or "",
            "Disponible_Credito": c.get("disponible_credito", "") or "",
        }
        filas.append([fila.get(col, "") for col in columnas])

    if filas:
        w.append_rows(filas, value_input_option="USER_ENTERED")
    return len(filas)


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                         FICHEROS DE LA INSTANCIA                          ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def _escribir_privado(ruta: str, contenido: str) -> None:
    """Escribe un fichero que solo puede leer su dueño.

    El .env lleva los hashes y los secretos de sesión; la hoja de entrega, las
    contraseñas. Ninguno de los dos debe quedar legible para todo el sistema.
    """
    with open(ruta, "w", encoding="utf-8") as fh:
        fh.write(contenido)
    os.chmod(ruta, stat.S_IRUSR | stat.S_IWUSR)


def _valor_env(valor) -> str:
    """Comilla el valor si lo necesita.

    El fichero lo leen python-dotenv (en local) y `env_file:` de Docker
    Compose (en producción), y los dos entienden las comillas. Sin ellas, un
    nombre con espacios como 'Finanzas Pérez' o unos titulares con '&' rompen
    a quien intente hacer `source` del fichero. Para JSON se usan comillas
    simples, que no interpretan las barras invertidas de dentro.
    """
    s = str(valor)
    if s and not re.search(r"""[\s"'$`\\&|;<>()#]""", s):
        return s
    if '"' in s and "'" not in s:
        return f"'{s}'"
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def construir_env(ficha: dict, cred: dict, hoja: dict) -> str:
    bloques = []

    bloques.append([
        "# ── Identidad ───────────────────────────────────────────────",
        f"NOMBRE_APP={_valor_env(ficha['nombre_app'])}",
        f"TITULARES_APP={_valor_env(ficha['titulares'])}",
        f"MONEDA={_valor_env(ficha['moneda'])}",
    ])
    if ficha["tema"]:
        bloques[-1].append(f"TEMA_INICIAL={ficha['tema']}")
    if ficha["categorias"]:
        bloques[-1].append(
            "CATEGORIAS_JSON=" + _valor_env(json.dumps(ficha["categorias"], ensure_ascii=False))
        )

    bloques.append([
        "# ── Datos ───────────────────────────────────────────────────",
        f"SPREADSHEET_ID={hoja['id']}",
        f"DIA_INICIO_CICLO={ficha['dia_inicio_ciclo']}",
        "CACHE_TTL_SEGUNDOS=30",
    ])

    acceso = ["# ── Acceso (los hashes; las contraseñas no se guardan) ──────"]
    acceso += seguridad.lineas_env(cred["entorno"])
    bloques.append(acceso)

    correos = ",".join(f"{n}:{c}" for n, c in ficha["correos"].items())
    avisos = [
        "# ── Correo y enlaces ────────────────────────────────────────",
        f"CORREOS_RESPONSABLES={_valor_env(correos)}",
        f"APP_URL={_valor_env(ficha['url_app'])}",
        f"TOKEN_TAREAS={secrets.token_urlsafe(32)}",
        f"SECRETO_VALIDACION={secrets.token_urlsafe(32)}",
    ]
    bloques.append(avisos)

    tg = ficha["telegram"] or {}
    if tg.get("bot_token") or tg.get("chat_id"):
        bloques.append([
            "# ── Telegram ────────────────────────────────────────────────",
            f"TELEGRAM_BOT_TOKEN={_valor_env(tg.get('bot_token', ''))}",
            f"TELEGRAM_CHAT_ID={_valor_env(tg.get('chat_id', ''))}",
        ])

    bloques.append([
        "# ── Servidor ────────────────────────────────────────────────",
        f"PORT={ficha['puerto']}",
        "DEBUG=False",
    ])

    cabecera = [
        f"# {ficha['nombre_app']} — generado por aprovisionar.py",
        f"# {datetime.now().strftime('%Y-%m-%d %H:%M')}  ·  cliente: {ficha['cliente']}",
        "#",
        "# Las claves compartidas de la plataforma (Google, IA, correo) NO están",
        "# aquí: van en clientes/plataforma.env, que se monta junto a este.",
        "#",
        "# Lo leen python-dotenv y `env_file:` de Compose. No hagas `source`:",
        "# el shell no entiende las comillas igual.",
        "",
    ]
    return "\n".join(cabecera + ["\n".join(b) + "\n" for b in bloques])


def construir_compose(ficha: dict, traefik: bool) -> str:
    servicio = f"finanzas-{ficha['slug']}"
    dominio = ficha["url_app"].replace("https://", "").replace("http://", "")

    lineas = [
        f"# {ficha['nombre_app']} — instancia de {ficha['cliente']}",
        "#",
        f"#   docker compose -f clientes/{ficha['slug']}/docker-compose.yml up -d",
        "",
        "services:",
        f"  {servicio}:",
        "    build: ../..",
        f"    container_name: {servicio}",
        "    restart: unless-stopped",
        "    env_file:",
        "      - ../plataforma.env",
        "      - ./.env",
        "    volumes:",
        "      - ../../credentials:/app/credentials:ro",
        "    healthcheck:",
        f'      test: ["CMD", "curl", "-f", "http://localhost:{ficha["puerto"]}/salud"]',
        "      interval: 30s",
        "      timeout: 10s",
        "      retries: 3",
        "      start_period: 20s",
        "    logging:",
        '      driver: "json-file"',
        "      options:",
        '        max-size: "10m"',
        '        max-file: "3"',
    ]

    if traefik and dominio:
        lineas += [
            "    labels:",
            '      - "traefik.enable=true"',
            f'      - "traefik.http.routers.{ficha["slug"]}.rule=Host(`{dominio}`)"',
            f'      - "traefik.http.routers.{ficha["slug"]}.entrypoints=websecure"',
            f'      - "traefik.http.routers.{ficha["slug"]}.tls.certresolver=le"',
            f'      - "traefik.http.services.{ficha["slug"]}.loadbalancer.server.port={ficha["puerto"]}"',
            "    networks:",
            "      - web",
            "",
            "networks:",
            "  web:",
            "    external: true",
        ]
    else:
        lineas.insert(lineas.index("    volumes:"), "    ports:")
        lineas.insert(lineas.index("    volumes:"),
                      f'      - "{ficha["puerto"]}:{ficha["puerto"]}"')

    return "\n".join(lineas) + "\n"


def construir_entrega(ficha: dict, cred: dict, hoja: dict) -> str:
    url = ficha["url_app"] or "(pendiente de desplegar)"
    lineas = [
        f"# Entrega — {ficha['cliente']}",
        "",
        "> **Borra este fichero en cuanto les hayas dado las contraseñas.**",
        "> Es el único sitio donde existen en claro: el `.env` solo guarda el",
        "> hash, así que después de borrarlo ni tú puedes recuperarlas.",
        "",
        f"Generado el {datetime.now().strftime('%d/%m/%Y a las %H:%M')}.",
        "",
        "## Qué decirles",
        "",
        f"- **Dirección de la app:** {url}",
        f"- **Su hoja de datos:** {hoja['url']}",
        f"- El ciclo financiero empieza el día **{ficha['dia_inicio_ciclo']}** de cada mes.",
        "- Cada mañana recibirán un correo para confirmar los gastos del día anterior.",
        "",
        "## Credenciales",
        "",
        "Dale a cada persona **solo las suyas**, y por un canal que se pueda",
        "borrar después. Que la cambien no es posible desde la app todavía: si",
        "quieren otra, se regenera y se redespliega.",
        "",
    ]

    for u in cred["usuarios"]:
        lineas += [
            f"### {u['nombre']}",
            "",
            f"- Usuario: `{u['nombre']}`",
            f"- Contraseña: `{u['clave']}`",
        ]
        if u.get("totp"):
            agrupado = " ".join(u["totp"][i:i + 4] for i in range(0, len(u["totp"]), 4))
            lineas += [
                "",
                "**Segundo factor** (Google Authenticator, Authy o 1Password):",
                "",
                "1. «Añadir cuenta» → «Introducir clave de configuración»",
                f"2. Cuenta: `{ficha['nombre_app']}:{u['nombre']}`",
                f"3. Clave: `{agrupado}`",
                "4. Tipo: basada en tiempo",
                "",
                f"O abre este enlace en su móvil: `{u['otpauth']}`",
                "",
                f"Al generarse, el código era **{u['codigo_ahora']}**. Si su app",
                "muestra otro ahora mismo es normal (cambia cada 30 segundos);",
                "lo que importa es que entre al primer intento.",
            ]
        lineas.append("")

    if hoja["creada"]:
        lineas += [
            "## Sobre la hoja de datos",
            "",
            "La hoja la creó la Service Account, así que técnicamente la",
            f"propietaria es `{hoja['service_account']}` y ellos son editores.",
            "Si quieren tenerla en su propio Drive: **Archivo → Hacer una copia**,",
            "y luego avísame para apuntar la instancia a la copia. Díselo tú",
            "antes de que lo pregunten.",
            "",
        ]

    return "\n".join(lineas)


def escribir_qr(destino: str, cred: dict) -> list:
    """Un SVG por persona con su segundo factor, si hay librería para ello."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return []

    hechos = []
    for u in cred["usuarios"]:
        if not u.get("otpauth"):
            continue
        img = qrcode.make(u["otpauth"],
                          image_factory=qrcode.image.svg.SvgPathImage)
        ruta = os.path.join(destino, f"qr-{u['sufijo'].lower()}.svg")
        img.save(ruta)
        os.chmod(ruta, stat.S_IRUSR | stat.S_IWUSR)
        hechos.append(ruta)
    return hechos


# ╔═══════════════════════════════════════════════════════════════════════════╗
# ║                               EL ALTA                                     ║
# ╚═══════════════════════════════════════════════════════════════════════════╝

def aprovisionar(ficha: dict, simular: bool, traefik: bool, rehacer: bool) -> dict:
    destino = os.path.join(RAIZ_CLIENTES, ficha["slug"])
    if os.path.isdir(destino) and os.listdir(destino) and not rehacer:
        raise SystemExit(
            f"'{destino}' ya existe y no está vacío.\n"
            f"Si quieres rehacer el alta (contraseñas nuevas incluidas): --rehacer"
        )
    os.makedirs(destino, exist_ok=True)

    print(f"→ {ficha['cliente']}  ({ficha['slug']})")
    if simular:
        print("  · modo simulación: no se toca Google")

    print("  · generando credenciales…")
    # El emisor va explícito: este proceso corre con el NOMBRE_APP de la
    # plataforma, no con el del cliente que se está dando de alta.
    cred = seguridad.credenciales(ficha["usuarios"], con_totp=True,
                                  emisor=ficha["nombre_app"])

    print("  · preparando la hoja de datos…")
    hoja = preparar_hoja(ficha, simular)
    print(f"    hoja {'creada' if hoja['creada'] else 'reutilizada'}: {hoja['id']}")
    # En simulación nada de esto ocurrió: decirlo en pasado sería mentir.
    futuro = " (se haría)" if simular else ""
    if hoja["compartida_con"]:
        print(f"    compartida con {', '.join(hoja['compartida_con'])}{futuro}")
    if hoja["cuentas_sembradas"]:
        print(f"    {hoja['cuentas_sembradas']} cuenta(s) inicial(es) escritas{futuro}")
    if hoja["categorias_sembradas"]:
        print(f"    {hoja['categorias_sembradas']} categorías iniciales{futuro}")

    print("  · escribiendo la instancia…")
    _escribir_privado(os.path.join(destino, ".env"),
                      construir_env(ficha, cred, hoja))
    with open(os.path.join(destino, "docker-compose.yml"), "w",
              encoding="utf-8") as fh:
        fh.write(construir_compose(ficha, traefik))
    _escribir_privado(os.path.join(destino, "ENTREGA.md"),
                      construir_entrega(ficha, cred, hoja))

    qrs = escribir_qr(destino, cred)
    if qrs:
        print(f"    {len(qrs)} código(s) QR del segundo factor")
    else:
        print("    sin QR (pip install qrcode); la clave manual está en ENTREGA.md")

    return {"destino": destino, "cred": cred, "hoja": hoja}


def resumen_final(ficha: dict, res: dict, simular: bool) -> None:
    destino = res["destino"]
    print()
    print("═" * 70)
    print(f"  Alta preparada en {destino}/")
    print("═" * 70)
    print()
    print("  .env                 variables de la instancia (solo hashes)")
    print("  docker-compose.yml   cómo levantarla")
    print("  ENTREGA.md           lo que hay que decirle a la pareja  ← BÓRRALO después")
    print()
    print("  Lo que queda por hacer a mano:")
    print()
    n = 1
    if simular:
        print(f"   {n}. Repetir sin --simular: esto fue un ensayo y la hoja no existe.")
        n += 1
    if not os.path.exists(os.path.join(RAIZ_CLIENTES, "plataforma.env")):
        print(f"   {n}. Crear {RAIZ_CLIENTES}/plataforma.env con las claves compartidas")
        print("      (Google, Anthropic/Gemini, Brevo). Una sola vez, no por cliente.")
        n += 1
    print(f"   {n}. Levantar la instancia:")
    print(f"        docker compose -f {destino}/docker-compose.yml up -d")
    n += 1
    if ficha["url_app"]:
        print(f"   {n}. Apuntar {ficha['url_app']} al contenedor (puerto {ficha['puerto']}).")
        n += 1
    tg = ficha["telegram"] or {}
    if tg.get("bot_token") and not tg.get("chat_id"):
        print(f"   {n}. Crear el grupo de Telegram, añadir el bot y poner su chat_id.")
        n += 1
    print(f"   {n}. Programar el cron de la alerta diaria contra:")
    url = ficha["url_app"] or "https://TU-DOMINIO"
    print(f"        {url}/tareas/alerta-diaria?token=<TOKEN_TAREAS del .env>")
    n += 1
    print(f"   {n}. Entregar las credenciales de ENTREGA.md y borrar el fichero.")
    print()


def main() -> None:
    p = argparse.ArgumentParser(
        prog="aprovisionar.py",
        description="Da de alta la instancia de un cliente nuevo.",
    )
    p.add_argument("--ficha", help="Ruta del JSON con los datos del cliente.")
    p.add_argument("--ficha-ejemplo", action="store_true",
                   help="Imprime una ficha de ejemplo para rellenar y sale.")
    p.add_argument("--simular", action="store_true",
                   help="Ensayo en seco: escribe los ficheros pero no toca Google.")
    p.add_argument("--traefik", action="store_true",
                   help="Compose con etiquetas de Traefik en lugar de publicar el puerto.")
    p.add_argument("--rehacer", action="store_true",
                   help="Sobrescribir un alta anterior (genera contraseñas nuevas).")
    args = p.parse_args()

    if args.ficha_ejemplo:
        print(json.dumps(FICHA_EJEMPLO, ensure_ascii=False, indent=2))
        return

    if not args.ficha:
        p.error("hace falta --ficha (o --ficha-ejemplo para ver la plantilla)")

    try:
        with open(args.ficha, encoding="utf-8") as fh:
            crudo = json.load(fh)
    except FileNotFoundError:
        raise SystemExit(f"No encuentro la ficha '{args.ficha}'.")
    except json.JSONDecodeError as e:
        raise SystemExit(f"'{args.ficha}' no es JSON válido: {e}")

    try:
        ficha = validar_ficha(crudo)
    except ValueError as e:
        raise SystemExit(str(e))

    res = aprovisionar(ficha, args.simular, args.traefik, args.rehacer)
    resumen_final(ficha, res, args.simular)


if __name__ == "__main__":
    main()
