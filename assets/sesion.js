/*
 * sesion.js — llevar al acceso cuando la sesión caduca con la página abierta.
 *
 * La guardia de seguridad.py responde 401 a los callbacks de Dash sin sesión,
 * en vez de redirigir: una redirección a HTML dejaría al navegador intentando
 * meter la página de acceso dentro de una respuesta JSON, y lo que vería la
 * persona sería un error raro en pantalla.
 *
 * Aquí se completa la otra mitad: al primer 401, a la página de acceso, y al
 * volver a entrar se cae justo donde estaba.
 *
 * Dash carga solo lo que haya en assets/, así que este fichero no se declara
 * en ningún sitio. Y como assets/ también está detrás de la guardia, esto no
 * llega al navegador hasta que hay sesión.
 */
(function () {
  "use strict";

  if (typeof window.fetch !== "function") {
    return; // navegador antiguo: se queda sin el detalle, no sin la app
  }

  var peticionOriginal = window.fetch;
  var yendoAlAcceso = false;

  window.fetch = function () {
    return peticionOriginal.apply(this, arguments).then(function (respuesta) {
      if (respuesta && respuesta.status === 401 && !yendoAlAcceso) {
        yendoAlAcceso = true; // varios callbacks a la vez, una sola redirección
        window.location.assign(
          "/entrar?siguiente=" + encodeURIComponent(window.location.pathname)
        );
      }
      return respuesta;
    });
  };
})();
