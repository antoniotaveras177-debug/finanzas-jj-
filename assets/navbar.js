/*
 * navbar.js — encoger la cinta superior al bajar en el móvil.
 *
 * La cinta va fija arriba (sticky) para tener siempre a mano «Actualizar
 * todo» y el botón de salir. El precio es que en una pantalla de móvil se
 * come una franja bien gorda justo cuando estás leyendo la tabla.
 *
 * Al bajar se queda en una barra fina con solo el icono; al subir del todo,
 * o al pulsar el botón de la flecha, vuelve entera. En pantallas grandes no
 * se toca nada: ahí sobra sitio.
 *
 * Va en JavaScript y no en un callback de Dash porque el scroll dispara
 * decenas de eventos por segundo, y cada uno sería un viaje al servidor.
 */
(function () {
  "use strict";

  var ANCHO_MOVIL = 768;   // por debajo de esto, se encoge
  var BAJAR = 70;          // píxeles de scroll para encogerla
  var SUBIR = 20;          // y para devolverla (histéresis: no parpadea)

  var navbar = null;
  var expandidaAMano = false;
  var pendiente = false;

  function buscarNavbar() {
    if (navbar && document.body.contains(navbar)) return navbar;
    navbar = document.querySelector(".navbar");
    return navbar;
  }

  function esMovil() {
    return window.innerWidth < ANCHO_MOVIL;
  }

  function repintar() {
    pendiente = false;
    var barra = buscarNavbar();
    if (!barra) return;

    if (!esMovil()) {
      barra.classList.remove("navbar-compacta");
      return;
    }

    var y = window.scrollY || document.documentElement.scrollTop || 0;

    // Volver arriba del todo cancela el «expandir» manual: a partir de ahí
    // la cinta vuelve a encogerse sola al bajar.
    if (y <= SUBIR) {
      expandidaAMano = false;
      barra.classList.remove("navbar-compacta");
      return;
    }
    if (!expandidaAMano && y > BAJAR) {
      barra.classList.add("navbar-compacta");
    }
  }

  function alHacerScroll() {
    // requestAnimationFrame: un repintado por fotograma como mucho, en vez de
    // uno por cada evento de scroll.
    if (pendiente) return;
    pendiente = true;
    window.requestAnimationFrame(repintar);
  }

  document.addEventListener("click", function (evento) {
    var boton = evento.target.closest && evento.target.closest("#btn-expandir-navbar");
    if (!boton) return;
    var barra = buscarNavbar();
    if (!barra) return;
    expandidaAMano = true;
    barra.classList.remove("navbar-compacta");
  });

  window.addEventListener("scroll", alHacerScroll, { passive: true });
  window.addEventListener("resize", alHacerScroll);

  // Dash dibuja la página después de cargar el script, así que el primer
  // repintado va en cuanto exista el DOM y otra vez al terminar la carga.
  document.addEventListener("DOMContentLoaded", repintar);
  window.addEventListener("load", repintar);
})();
