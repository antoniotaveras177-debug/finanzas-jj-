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
 */
(function () {
  "use strict";

  var VISTAS = ["inicio", "movimientos", "registrar", "cuentas", "plan"];

  // Botones que, además de lo suyo, llevan a otra vista.
  var SALTOS = {
    "btn-editar": "registrar",          // editar carga la fila en el formulario
    "btn-validar-faltan": "registrar"   // «faltan gastos»: a apuntarlos
  };

  function ir(vista) {
    if (VISTAS.indexOf(vista) < 0) vista = "inicio";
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

    for (var id in SALTOS) {
      var boton = evento.target.closest("#" + id);
      if (boton && !boton.disabled) {
        // Un instante después, para que el callback del botón ya esté en marcha.
        window.setTimeout(ir, 60, SALTOS[id]);
        return;
      }
    }
  });
})();
