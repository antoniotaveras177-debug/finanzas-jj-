"""
temas.py - Los temas de color de la app, en un solo sitio.

Cada tema tiene dos mitades que tienen que ir de la mano:

  • Las variables CSS (--jj-*), en un bloque `html[data-tema="clave"]` de
    assets/styles.css. Son las que pintan la página.
  • Lo de aquí: nombre, si es claro u oscuro, el color de la barra del
    navegador, las cinco muestras del selector y los colores de los gráficos
    (Plotly no lee variables CSS).

tests/test_temas.py comprueba que las dos mitades cuadran (cada tema de aquí
tiene su bloque con todas las variables) y que los textos se leen: contraste
mínimo entre cada texto y su fondo.

Añadir un tema = una entrada en TEMAS + un bloque en styles.css. El selector,
el <head> que lo aplica antes de pintar y el callback que lo cambia se
construyen solos a partir de este diccionario.
"""

import json

import marca

# El orden es el del selector.
TEMAS = {
    "rosa": {
        "nombre": "Rosa", "oscuro": False, "barra": "#F1E4F3",
        "muestras": ["#D6D2D2", "#F1E4F3", "#F4BBD3", "#F686BD", "#FE5D9F"],
        "texto": "#34182b", "tenue": "#74606f", "rejilla": "#ecdcea",
        "ingreso": "#1f8566", "egreso": "#cf3a32",
        "serie": ["#FE5D9F", "#7d4e6b", "#F4BBD3", "#aa7cb1", "#9c9496",
                  "#b45f8a", "#D6D2D2", "#F686BD"],
    },
    # La clave sigue siendo «verde» aunque se llame Bosque: es lo que ya
    # tienen guardado los navegadores que lo eligieron.
    "verde": {
        "nombre": "Bosque", "oscuro": True, "barra": "#132A13",
        "muestras": ["#132A13", "#31572C", "#4F772D", "#90A955", "#ECF39E"],
        "texto": "#eef3d6", "tenue": "#a3b583", "rejilla": "#2a4a27",
        "ingreso": "#7cd6b0", "egreso": "#ff8a7a",
        "serie": ["#90A955", "#ECF39E", "#4F772D", "#90e28a", "#838155",
                  "#c3c091", "#d6fad1", "#489a48"],
    },
    "cielo": {
        "nombre": "Cielo", "oscuro": False, "barra": "#E6F0FA",
        "muestras": ["#545E75", "#63ADF2", "#A7CCED", "#304D6D", "#82A0BC"],
        "texto": "#1d324a", "tenue": "#545E75", "rejilla": "#e1eaf4",
        "ingreso": "#198764", "egreso": "#c9405a",
        "serie": ["#63ADF2", "#16273a", "#1e6bb8", "#b3b9c9", "#545E75",
                  "#A7CCED", "#82A0BC", "#304D6D"],
    },
    "carmesi": {
        "nombre": "Carmesí", "oscuro": True, "barra": "#090809",
        "muestras": ["#090809", "#F40000", "#F44E3F", "#F4796B", "#F4998D"],
        "texto": "#f8ebe9", "tenue": "#b5958f", "rejilla": "#2d1c1e",
        "ingreso": "#4fd1a6", "egreso": "#ff3b3b",
        "serie": ["#F40000", "#ffd4cd", "#6f5f61", "#F4796B", "#a3000b",
                  "#b3a3a4", "#F44E3F", "#F4998D"],
    },
    "oliva": {
        "nombre": "Oliva", "oscuro": False, "barra": "#F2F4DD",
        "muestras": ["#ECFEAA", "#E2DE84", "#A6A670", "#86836D", "#626267"],
        "texto": "#2E2E33", "tenue": "#66634F", "rejilla": "#EBECD8",
        "ingreso": "#2F7F62", "egreso": "#B04A36",
        "serie": ["#737440", "#E2DE84", "#626267", "#9E952E", "#C9C6B5",
                  "#86836D", "#B9CF6A", "#A6A670"],
    },
    "frambuesa": {
        "nombre": "Frambuesa", "oscuro": False, "barra": "#FFF8E8",
        "muestras": ["#FFFFFF", "#FFF8E8", "#FCD581", "#D52941", "#990D35"],
        "texto": "#3b1421", "tenue": "#84606a", "rejilla": "#f2e6cf",
        "ingreso": "#13896b", "egreso": "#d9531f",
        "serie": ["#D52941", "#e0a42a", "#6e0a28", "#f28a98", "#8f6410",
                  "#FCD581", "#a27983", "#f6c3c9"],
    },
    # Coral: blanco con acento coral, ingresos en azul y gastos en rojo, como
    # las apps de gastos de bolsillo.
    "coral": {
        "nombre": "Coral", "oscuro": False, "barra": "#F4F4F6",
        "muestras": ["#FFFFFF", "#F4F4F6", "#E8443E", "#2563D9", "#1F1F24"],
        "texto": "#1f1f24", "tenue": "#66666f", "rejilla": "#ececf0",
        "ingreso": "#2563d9", "egreso": "#e23b3e",
        "serie": ["#E8443E", "#F59E3B", "#F2C94C", "#6FBF73", "#3BAFC4",
                  "#5B8DEF", "#9B7BE0", "#E27BB1"],
    },
    "electrico": {
        "nombre": "Eléctrico", "oscuro": True, "barra": "#1b2022",
        "muestras": ["#31393C", "#2176FF", "#33A1FD", "#FDCA40", "#F79824"],
        "texto": "#eef2f5", "tenue": "#a2adb2", "rejilla": "#343d41",
        "ingreso": "#3ddc97", "egreso": "#ff5c6c",
        "serie": ["#33A1FD", "#F79824", "#b9c3c7", "#FDCA40", "#2176FF",
                  "#c0650f", "#a6d5fe", "#6c7a80"],
    },
}

# Lo fija el cliente con TEMA_INICIAL; un valor que no exista cae en rosa,
# porque un tema inventado dejaría la app sin variables de color.
TEMA_POR_DEFECTO = marca.TEMA_INICIAL if marca.TEMA_INICIAL in TEMAS else "rosa"

# Variables que todo bloque de tema tiene que definir en styles.css. Qué es
# cada una está documentado en la sección 1 de la hoja de estilos.
VARIABLES = [
    "--jj-fondo", "--jj-fondo-deco", "--jj-superficie", "--jj-superficie-2",
    "--jj-borde", "--jj-texto", "--jj-tenue",
    "--jj-primario", "--jj-primario-hover", "--jj-primario-texto",
    "--jj-secundario", "--jj-suave", "--jj-acento", "--jj-sobre-primario",
    "--jj-seleccion",
    "--jj-ok", "--jj-bad", "--jj-warn",
    "--jj-sobre-ok", "--jj-sobre-bad", "--jj-sobre-warn",
    "--jj-ingreso", "--jj-gasto",
    "--jj-hero", "--jj-hero-texto", "--jj-hero-dato",
    "--jj-tc-1", "--jj-tc-2", "--jj-tc-3", "--jj-tc-texto", "--jj-tc-brillo",
    "--jj-seg-activo", "--jj-seg-activo-texto", "--jj-barra",
    "--jj-sombra", "--bs-link-color-rgb",
]


def tema_de(nombre) -> dict:
    """El tema `nombre`, o el de por defecto si no existe (un valor viejo)."""
    return TEMAS.get(nombre or TEMA_POR_DEFECTO, TEMAS[TEMA_POR_DEFECTO])


def _config_navegador() -> str:
    """Lo mínimo que necesita el JavaScript: si es oscuro y el color de barra."""
    return json.dumps({clave: {"oscuro": t["oscuro"], "barra": t["barra"]}
                       for clave, t in TEMAS.items()})


# Aplicar un tema en el navegador: atributo data-tema (lo lee styles.css),
# data-bs-theme (modo oscuro de Bootstrap) y el color de la barra del móvil.
_APLICAR_JS = """
function jjAplicarTema(tema) {
    var temas = %(config)s;
    if (!temas[tema]) { tema = %(defecto)s; }
    var raiz = document.documentElement;
    raiz.setAttribute("data-tema", tema);
    raiz.setAttribute("data-bs-theme", temas[tema].oscuro ? "dark" : "light");
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) { meta.setAttribute("content", temas[tema].barra); }
    return tema;
}
"""


def script_cabecera() -> str:
    """
    El <script> del <head>: aplica el tema guardado ANTES de pintar (si
    esperara a los callbacks, cada carga parpadearía con el tema por defecto)
    y restaura la última vista. Lee lo mismo que guarda el dcc.Store local
    «store-tema».
    """
    aplicar = _APLICAR_JS % {"config": _config_navegador(),
                             "defecto": json.dumps(TEMA_POR_DEFECTO)}
    return ("<script>\n" + aplicar + """
(function () {
    var tema = null;
    try { tema = JSON.parse(localStorage.getItem("store-tema")); } catch (e) {}
    jjAplicarTema(tema);
    try {
        var vista = localStorage.getItem("jj-vista");
        if (vista) { document.documentElement.setAttribute("data-vista", vista); }
    } catch (e) {}
})();
</script>""")


# Callback de navegador: al tocar una opción del selector se aplica el tema,
# se guarda en «store-tema» (localStorage) y se marca la opción activa. En la
# carga inicial no hay toque: se reaplica lo guardado.
CAMBIAR_TEMA_JS = """
function (clics, guardado) {
    var ctx = dash_clientside.callback_context;
    var tema = guardado;
    var disparo = (ctx.triggered || [])[0] || {};
    if (disparo.value && disparo.prop_id && disparo.prop_id.indexOf("{") === 0) {
        try {
            var id = JSON.parse(disparo.prop_id.slice(0, disparo.prop_id.lastIndexOf(".")));
            tema = id.index;
        } catch (e) {}
    }
    tema = jjAplicarTema(tema);
    var clases = (ctx.inputs_list[0] || []).map(function (entrada) {
        return entrada.id.index === tema ? "tema-opcion activa" : "tema-opcion";
    });
    return [tema, clases];
}
"""
