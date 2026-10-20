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

# El orden es el del selector.
TEMAS = {
    "rosa": {
        "nombre": "Rosa", "oscuro": False, "barra": "#F1E4F3",
        "muestras": ["#D6D2D2", "#F1E4F3", "#F4BBD3", "#F686BD", "#FE5D9F"],
        "texto": "#3b2133", "tenue": "#8a7584", "rejilla": "#ecdcea",
        "ingreso": "#2e9d7a", "egreso": "#e0457b",
        "serie": ["#FE5D9F", "#F686BD", "#F4BBD3", "#b45f8a", "#D6D2D2",
                  "#7d4e6b", "#ff9fc5", "#c9a9bd"],
    },
    # La clave sigue siendo «verde» aunque se llame Bosque: es lo que ya
    # tienen guardado los navegadores que lo eligieron.
    "verde": {
        "nombre": "Bosque", "oscuro": True, "barra": "#132A13",
        "muestras": ["#132A13", "#31572C", "#4F772D", "#90A955", "#ECF39E"],
        "texto": "#eef3d6", "tenue": "#a9bb86", "rejilla": "#2a4a27",
        "ingreso": "#b5d36b", "egreso": "#ff8a7a",
        "serie": ["#90A955", "#ECF39E", "#4F772D", "#c5d97a", "#6f8f3f",
                  "#dfe8b0", "#a7bf6b", "#31572C"],
    },
}

TEMA_POR_DEFECTO = "rosa"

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
    "--jj-hero", "--jj-hero-texto", "--jj-hero-dato",
    "--jj-tc-1", "--jj-tc-2", "--jj-tc-3", "--jj-tc-texto",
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
