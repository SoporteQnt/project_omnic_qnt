/* Omnic · pausa de las actualizaciones automáticas (jcdelgadillo 30/10/2026).
   Una página olvidada abierta seguía pidiendo datos a BigQuery toda la noche (~28 GB/h).
   Se carga en el <head> del layout, antes que cualquier página, y envuelve setInterval /
   setTimeout de 1 minuto o más (los refrescos de datos; avisos y animaciones van más rápido
   y no se tocan). El refresco se guarda sin correr cuando:
     · es de noche (20:00 a 6:00),
     · la pestaña no está a la vista,
     · nadie mueve el mouse ni el teclado en Omnic hace 15 minutos.
   Al volver a usar la página (de día) cada refresco guardado corre UNA vez al instante, así que
   quien mira siempre ve el dato fresco. Los botones de Actualizar no pasan por aquí. */
(function () {
  const MIN_REFRESCO = 60 * 1000;
  const INACTIVO = 15 * 60 * 1000;
  const NOCHE_DESDE = 20, NOCHE_HASTA = 6;

  const _setInterval = window.setInterval.bind(window), _setTimeout = window.setTimeout.bind(window);
  const _clearInterval = window.clearInterval.bind(window), _clearTimeout = window.clearTimeout.bind(window);
  const pendientes = new Map();   // clave → función guardada (una por temporizador)
  const claves = new Map();       // id del temporizador → clave
  let ultimaActividad = Date.now(), sec = 0, aviso = null;

  function noche() { const h = new Date().getHours(); return h >= NOCHE_DESDE || h < NOCHE_HASTA; }

  function motivo() {
    if (noche()) return 'noche';
    if (document.hidden) return 'oculta';
    if (Date.now() - ultimaActividad > INACTIVO) return 'inactiva';
    return '';
  }

  function envolver(fn, clave, args) {
    return function () {
      if (motivo()) { pendientes.set(clave, () => fn.apply(window, args)); pintar(); return; }
      return fn.apply(window, args);
    };
  }

  function correrPendientes() {
    const fns = [...pendientes.values()];
    pendientes.clear(); pintar();
    fns.forEach(f => { try { f(); } catch (e) { console.error(e); } });
  }

  function despertar() { if (pendientes.size && !motivo()) correrPendientes(); }

  window.setInterval = function (fn, ms, ...args) {
    if (typeof fn !== 'function' || !(ms >= MIN_REFRESCO)) return _setInterval(fn, ms, ...args);
    const clave = 'i' + (++sec), id = _setInterval(envolver(fn, clave, args), ms);
    claves.set(id, clave);
    return id;
  };
  window.setTimeout = function (fn, ms, ...args) {
    if (typeof fn !== 'function' || !(ms >= MIN_REFRESCO)) return _setTimeout(fn, ms, ...args);
    const clave = 't' + (++sec), id = _setTimeout(envolver(fn, clave, args), ms);
    claves.set(id, clave);
    return id;
  };
  function soltar(id) {
    const clave = claves.get(id);
    if (clave) { claves.delete(id); if (pendientes.delete(clave)) pintar(); }
  }
  window.clearInterval = function (id) { soltar(id); return _clearInterval(id); };
  window.clearTimeout = function (id) { soltar(id); return _clearTimeout(id); };

  let ultimoAviso = 0;
  function actividad() {
    const ahora = Date.now();
    if (ahora - ultimoAviso < 1000) return;   // basta una vez por segundo
    ultimoAviso = ahora; ultimaActividad = ahora;
    despertar();
  }
  ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart', 'scroll']
    .forEach(ev => window.addEventListener(ev, actividad, { passive: true, capture: true }));
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) { ultimaActividad = Date.now(); despertar(); }
  });
  _setInterval(() => { despertar(); pintar(); }, 60 * 1000);

  // Aviso pequeño abajo a la derecha mientras hay refrescos guardados.
  const TEXTOS = {
    noche: 'Actualización automática en pausa de 8 p. m. a 6 a. m.',
    inactiva: 'Actualización automática en pausa: sin actividad en 15 min',
    oculta: 'Actualización automática en pausa',
  };
  function pintar() {
    if (!document.body) return;
    const m = motivo();
    if (!pendientes.size || !m) { if (aviso) aviso.hidden = true; return; }
    if (!aviso) {
      aviso = document.createElement('div');
      aviso.className = 'pausa-refresco';
      aviso.innerHTML = '<span></span><button type="button">Actualizar ahora</button>';
      aviso.querySelector('button').addEventListener('click', () => { ultimaActividad = Date.now(); correrPendientes(); });
      document.body.appendChild(aviso);
    }
    aviso.querySelector('span').textContent = '⏸ ' + TEXTOS[m];
    aviso.hidden = false;
  }
  window.pausaRefresco = { motivo, pendientes: () => pendientes.size };
})();
