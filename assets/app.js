/*
 * app.js — navegación entre vistas, sin ir al servidor.
 *
 * Todas las vistas están siempre en la página (los callbacks de Dash
 * necesitan sus componentes); aquí solo se decide cuál se ve, poniendo
 * data-vista en <html>. styles.css enseña la vista y marca su pestaña.
 *
 * Va en JavaScript y no en un callback porque cambiar de pestaña tiene que
 * ser instantáneo, también con mala cobertura. La última vista se recuerda
 * (localStorage) y el <head> de app.py la restaura antes de pintar.
 *
 * Registrar no es una pestaña: se llega con el «+» flotante o tocando un
 * movimiento para editarlo.
 */
(function () {
  "use strict";

  var VISTAS = ["movimientos", "estadisticas", "cuentas", "mas", "registrar"];
  var PRIMERA = "movimientos";

  // Vistas de antes del cambio de pestañas, que algún navegador aún recuerda.
  var ANTIGUAS = { "inicio": "movimientos", "plan": "mas" };

  // Elementos que, además de lo suyo, llevan a otra vista. Son selectores:
  // las filas de movimientos se pintan después de cargar la página.
  var SALTOS = [
    [".mov", "registrar"],                  // tocar un movimiento lo edita
    ["#btn-validar-faltan", "registrar"]    // «faltan gastos»: a apuntarlos
  ];

  function ir(vista) {
    vista = ANTIGUAS[vista] || vista;
    if (VISTAS.indexOf(vista) < 0) vista = PRIMERA;
    var raiz = document.documentElement;
    if (raiz.getAttribute("data-vista") !== vista) {
      raiz.setAttribute("data-vista", vista);
      window.scrollTo(0, 0);
    }
    try { localStorage.setItem("jj-vista", vista); } catch (e) { /* modo privado */ }
    // Plotly mide su contenedor al dibujarse, y una vista oculta mide cero:
    // al enseñarla se le pide que se vuelva a medir.
    window.requestAnimationFrame(function () {
      window.dispatchEvent(new Event("resize"));
    });
  }

  document.addEventListener("click", function (evento) {
    if (!evento.target.closest) return;

    var pestana = evento.target.closest("[data-tab]");
    if (pestana) {
      ir(pestana.getAttribute("data-tab"));
      return;
    }

    for (var i = 0; i < SALTOS.length; i++) {
      var boton = evento.target.closest(SALTOS[i][0]);
      if (boton && !boton.disabled) {
        // Un instante después, para que el callback del botón ya esté en marcha.
        window.setTimeout(ir, 60, SALTOS[i][1]);
        return;
      }
    }
  });

  // Los callbacks de navegador de app.py la usan para volver a la lista tras
  // guardar o eliminar.
  window.jjIr = ir;

  // Una vista recordada que ya no existe (o ninguna) se corrige al cargar.
  var recordada = document.documentElement.getAttribute("data-vista");
  if (VISTAS.indexOf(recordada) < 0) {
    document.documentElement.setAttribute("data-vista", ANTIGUAS[recordada] || PRIMERA);
  }
})();
