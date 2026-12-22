/* Omnic · alarma de campañas por terminar (jtortiz 11/12/2026: «necesito las alertas de las campañas
   a finalizar, más visibles, como una alarma: donde sea que yo esté, en Ciclo de cliente, En vivo o
   Enviar, que me salga una alerta a los 20 o 30 min de que se van a terminar»).

   Sale del mismo pronóstico de Marcador › En vivo («Termina ~HH:MM»: primera pasada por la base al
   ritmo de hoy), que da /api/ivr/estaq/fin-alertas (app.py, ivr_estaq_fin_alertas).
     · Se activa en cada navegador con la campana de la barra de arriba (apagada por defecto: así
       también se pide permiso para los avisos de Windows y se habilita el sonido).
     · Solo en la ÚLTIMA vuelta de la campaña (1/1, 2/2, 4/4…): en las anteriores vuelve a empezar la base
       y no termina (jtortiz 16/12/2026). El servidor ya manda solo esas.
     · Avisa cuando a una campaña le faltan 20 min y otra vez a los 10 min (fijo: jtortiz 16/12/2026): aviso
       grande arriba de la página, sonido y aviso de Windows (sale aunque Omnic esté minimizado).
     · El aviso queda en todas las páginas y pestañas hasta «Entendido» (localStorage, por día).
     · Pregunta cada 45 s: menos de 1 minuto, para que pausa-refresco.js no la detenga con la
       pestaña oculta. Solo de 6:00 a 20:00. */
(function () {
  const API = '/api/ivr/estaq/fin-alertas';
  const EN_VIVO = '/ivr/campanas-estaq';
  const CLAVE_CFG = 'omnicAlarmaFin';      // {activa, umbral, sonido}
  const CLAVE_DIA = 'omnicAlarmaFinDia';   // {dia, avisadas: {clave: nivel}, cerradas: {clave: nivel}}; clave = id-vVUELTA
  const CADA = 45 * 1000;
  const SEGUNDO_AVISO = 10;                // minutos
  const UMBRAL = 20;                       // minutos: primer aviso (fijo; antes se elegía 30 o 20)
  const DESDE_H = 6, HASTA_H = 20;

  const btn = document.getElementById('alarmaFinBtn');
  if (!btn) return;

  const leer = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) || d; } catch (e) { return d; } };
  const guardar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* sin almacenamiento */ } };
  const dos = n => String(n).padStart(2, '0');
  const hoyIso = () => { const d = new Date(); return `${d.getFullYear()}-${dos(d.getMonth() + 1)}-${dos(d.getDate())}`; };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const nf = n => (n == null || n === '' ? '–' : Number(n).toLocaleString('es-CO'));

  // El umbral es fijo: un «30» guardado de antes en este navegador no cuenta.
  function cfg() { return Object.assign({ activa: false, sonido: true }, leer(CLAVE_CFG, {}), { umbral: UMBRAL }); }
  function ponerCfg(cambios) { guardar(CLAVE_CFG, Object.assign(cfg(), cambios)); }
  function estadoDia() {
    const e = leer(CLAVE_DIA, {});
    return e.dia === hoyIso() ? { dia: e.dia, avisadas: e.avisadas || {}, cerradas: e.cerradas || {} }
      : { dia: hoyIso(), avisadas: {}, cerradas: {} };
  }
  // Minutos que faltan para ~HH:MM (con la hora de este PC, así baja solo entre una lectura y otra).
  function faltanMin(hora) {
    const m = /^(\d{2}):(\d{2})$/.exec(hora || '');
    if (!m) return null;
    const d = new Date();
    return (+m[1]) * 60 + (+m[2]) - (d.getHours() * 60 + d.getMinutes());
  }
  function nivelDe(min, umbral) {
    if (min == null) return 0;
    if (min <= SEGUNDO_AVISO && umbral > SEGUNDO_AVISO) return 2;
    return min <= umbral ? 1 : 0;
  }
  const claveDe = x => x.clave || x.id;   // por vuelta: lo avisado en una vuelta anterior no tapa la última
  const vueltaTxt = x => (x.vueltas ? ` · última vuelta (${x.vuelta}/${x.vueltas})` : '');
  function enCuanto(min) {
    if (min == null) return '';
    if (min <= 0) return 'ya debería estar terminando';
    if (min < 60) return `en ${min} min`;
    return `en ${Math.floor(min / 60)} h ${min % 60} min`;
  }

  /* ---------- estilos ---------- */
  const css = document.createElement('style');
  css.textContent = `
  .alarma-fin-btn { position: relative; display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px;
    border: 1px solid var(--border); border-radius: var(--r-pill); background: var(--surface); color: var(--text-3);
    font: inherit; font-size: var(--fs-sm); cursor: pointer; white-space: nowrap; }
  .alarma-fin-btn:hover { color: var(--primary-600); border-color: var(--primary-600); }
  .alarma-fin-btn.on { color: var(--primary-600); border-color: var(--primary-100); background: var(--primary-50); }
  .alarma-fin-btn.sonando { color: var(--danger-fg); border-color: var(--danger-border); background: var(--danger-bg); }
  .alarma-fin-btn.sonando i { animation: alarmaFinCampana 1s ease-in-out infinite; transform-origin: 50% 0; }
  .alarma-fin-btn .cnt { min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--danger-fg);
    color: #fff; font-size: 11px; font-weight: 700; line-height: 18px; text-align: center; }
  @media (max-width: 700px) { .alarma-fin-btn .txt { display: none; } }
  .alarma-fin-menu { position: fixed; z-index: 3001; width: min(320px, calc(100vw - 32px)); background: var(--surface);
    border: 1px solid var(--border); border-radius: var(--r-md); box-shadow: var(--shadow-lg); padding: var(--sp-4);
    display: grid; gap: var(--sp-3); font-size: var(--fs-sm); color: var(--text); }
  .alarma-fin-menu[hidden] { display: none; }
  .alarma-fin-menu b { font-weight: var(--fw-semibold); }
  .alarma-fin-menu .nota { font-size: var(--fs-xs); color: var(--text-3); line-height: 1.45; }
  .alarma-fin-menu label { display: flex; align-items: center; gap: 8px; cursor: pointer; margin: 0; }
  .alarma-fin-menu .fila { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .alarma-fin-menu select { height: 30px; border: 1px solid var(--border); border-radius: var(--r-sm); padding: 0 6px; background: var(--surface); color: var(--text); }
  .alarma-fin-menu button.sec { border: 1px solid var(--border); background: var(--surface); color: var(--text-2); border-radius: var(--r-sm);
    padding: 4px 10px; font: inherit; font-size: var(--fs-xs); cursor: pointer; }
  .alarma-fin-menu button.sec:hover { color: var(--primary-600); border-color: var(--primary-600); }
  .alarma-fin { position: fixed; z-index: 3000; top: 12px; left: 50%; transform: translateX(-50%);
    width: min(600px, calc(100vw - 32px)); max-height: calc(100vh - 24px); overflow: auto;
    background: var(--surface); border: 2px solid var(--danger-fg); border-radius: var(--r-lg);
    box-shadow: 0 12px 40px rgba(0,0,0,.28); color: var(--text); }
  .alarma-fin[hidden] { display: none; }
  .alarma-fin.nueva { animation: alarmaFinSacude .6s ease-in-out 2; }
  .alarma-fin .cab { display: flex; align-items: center; gap: 10px; padding: 10px 14px; background: var(--danger-bg);
    border-bottom: 1px solid var(--danger-border); color: var(--danger-fg); font-weight: 700; font-size: var(--fs-md); }
  .alarma-fin .cab i.fa-bell { animation: alarmaFinCampana 1s ease-in-out infinite; transform-origin: 50% 0; }
  .alarma-fin .cab .esp { flex: 1; }
  .alarma-fin .cab button { border: 1px solid var(--danger-border); background: var(--surface); color: var(--danger-fg);
    border-radius: var(--r-pill); padding: 3px 12px; font: inherit; font-size: var(--fs-xs); font-weight: 600; cursor: pointer; }
  .alarma-fin .it { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 4px 14px; align-items: center;
    padding: 10px 14px; border-bottom: 1px solid var(--border); }
  .alarma-fin .it:last-of-type { border-bottom: 0; }
  .alarma-fin .it .h { font-size: 24px; line-height: 28px; font-weight: 800; color: var(--danger-fg); text-align: center; min-width: 74px; }
  .alarma-fin .it .h small { display: block; font-size: var(--fs-xs); line-height: 14px; font-weight: 600; color: var(--text-2); }
  .alarma-fin .it.n1 .h { color: var(--warning-fg); }
  .alarma-fin .it .n { font-weight: 700; font-size: var(--fs-sm); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .alarma-fin .it .s { font-size: var(--fs-xs); color: var(--text-3); }
  .alarma-fin .it .acc { display: flex; flex-direction: column; gap: 4px; }
  .alarma-fin .it .acc a, .alarma-fin .it .acc button { border: 1px solid var(--border); background: var(--surface); color: var(--text-2);
    border-radius: var(--r-sm); padding: 3px 10px; font: inherit; font-size: var(--fs-xs); text-align: center; cursor: pointer; text-decoration: none; white-space: nowrap; }
  .alarma-fin .it .acc a:hover, .alarma-fin .it .acc button:hover { color: var(--primary-600); border-color: var(--primary-600); }
  .alarma-fin .pie { padding: 6px 14px 10px; font-size: var(--fs-xs); color: var(--text-3); }
  @media (max-width: 520px) { .alarma-fin .it { grid-template-columns: auto minmax(0, 1fr); } .alarma-fin .it .acc { grid-column: 1 / -1; flex-direction: row; } }
  @keyframes alarmaFinCampana { 0%, 100% { transform: rotate(0); } 15% { transform: rotate(14deg); } 30% { transform: rotate(-12deg); } 45% { transform: rotate(8deg); } 60% { transform: rotate(-4deg); } }
  @keyframes alarmaFinSacude { 0%, 100% { transform: translateX(-50%); } 20% { transform: translateX(calc(-50% - 10px)); } 40% { transform: translateX(calc(-50% + 10px)); } 60% { transform: translateX(calc(-50% - 6px)); } 80% { transform: translateX(calc(-50% + 6px)); } }
  @media (prefers-reduced-motion: reduce) { .alarma-fin.nueva, .alarma-fin .cab i.fa-bell, .alarma-fin-btn.sonando i { animation: none; } }`;
  document.head.appendChild(css);

  const panel = document.createElement('div');
  panel.className = 'alarma-fin';
  panel.setAttribute('role', 'alertdialog');
  panel.setAttribute('aria-label', 'Campañas por terminar');
  panel.hidden = true;
  const menu = document.createElement('div');
  menu.className = 'alarma-fin-menu';
  menu.hidden = true;
  document.body.append(panel, menu);

  /* ---------- sonido y avisos de Windows ---------- */
  let actx = null;
  function audio() {
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      if (actx.state === 'suspended') actx.resume();
    } catch (e) { actx = null; }
    return actx;
  }
  // El navegador solo deja sonar después de un clic o una tecla en la página.
  ['pointerdown', 'keydown'].forEach(ev => document.addEventListener(ev, () => { if (cfg().activa) audio(); }, { once: true, capture: true }));
  function sonar(forzar) {
    if (!forzar && !cfg().sonido) return;
    const a = audio();
    if (!a || a.state !== 'running') return;
    const t0 = a.currentTime + 0.05;
    for (let i = 0; i < 8; i++) {
      const o = a.createOscillator(), g = a.createGain(), t = t0 + i * 0.22;
      o.type = 'square';
      o.frequency.value = i % 2 ? 660 : 880;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.18, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.18);
      o.connect(g).connect(a.destination);
      o.start(t); o.stop(t + 0.2);
    }
  }
  const hayNotif = () => 'Notification' in window && window.isSecureContext;
  function notificar(xs) {
    if (!hayNotif() || Notification.permission !== 'granted') return;
    xs.forEach(x => {
      try {
        const min = faltanMin(x.hora);
        const n = new Notification(`⏰ ${x.nombre} termina ${enCuanto(min)}`, {
          body: `~${x.hora} · #${x.id} · ${x.operacion}${vueltaTxt(x)} · faltan ${nf(x.faltan)} registros · ${nf(x.lineas)} ${x.lineas === 1 ? 'línea' : 'líneas'}`,
          tag: `omnic-fin-${claveDe(x)}-${x.nivel}`, requireInteraction: true });
        n.onclick = () => { window.focus(); n.close(); };
      } catch (e) { /* sin avisos de Windows */ }
    });
  }

  /* ---------- lectura ---------- */
  let ultimas = [], horaListado = '', fuera = '', leida = false, recienSono = false;
  const tituloOriginal = document.title;

  async function revisar() {
    const c = cfg();
    const h = new Date().getHours();
    if (!c.activa || h < DESDE_H || h >= HASTA_H) { pintar(); return; }
    let data = null;
    try {
      const r = await fetch(API, { cache: 'no-store', headers: { Accept: 'application/json' } });
      if (r.ok) data = await r.json();
    } catch (e) { data = null; }
    if (!data || !data.success) return;
    leida = true;
    ultimas = data.campanas || [];
    horaListado = data.hora || '';
    fuera = data.fuera_de_horario || '';
    const e = estadoDia(), nuevas = [];
    ultimas.forEach(x => {
      const n = nivelDe(faltanMin(x.hora), c.umbral);
      const k = claveDe(x);
      if (n && (e.avisadas[k] || 0) < n) { e.avisadas[k] = n; nuevas.push(Object.assign({ nivel: n }, x)); }
    });
    if (nuevas.length) {
      guardar(CLAVE_DIA, e);
      sonar(); notificar(nuevas);
      recienSono = true;
    }
    pintar();
  }

  function visibles() {
    const e = estadoDia();
    return ultimas.filter(x => (e.avisadas[claveDe(x)] || 0) > (e.cerradas[claveDe(x)] || 0))
      .map(x => Object.assign({ nivel: e.avisadas[claveDe(x)], min: faltanMin(x.hora) }, x))
      .sort((a, b) => (a.min == null ? 1e9 : a.min) - (b.min == null ? 1e9 : b.min));
  }
  function cerrar(ids) {
    const e = estadoDia();
    ids.forEach(id => { e.cerradas[id] = e.avisadas[id] || 1; });
    guardar(CLAVE_DIA, e);
    pintar();
  }

  /* ---------- pintar ---------- */
  function pintar() {
    const c = cfg(), xs = c.activa ? visibles() : [];
    const proximas = c.activa ? ultimas.filter(x => { const m = faltanMin(x.hora); return m != null && m <= c.umbral; }).length : 0;
    btn.classList.toggle('on', c.activa);
    btn.classList.toggle('sonando', xs.length > 0);
    btn.innerHTML = `<i class="fas ${c.activa ? 'fa-bell' : 'fa-bell-slash'}"></i><span class="txt">${c.activa ? `Alarma ${c.umbral} min` : 'Alarma apagada'}</span>`
      + (proximas ? `<span class="cnt">${proximas}</span>` : '');
    btn.title = c.activa ? `Alarma de campañas por terminar: avisa a los ${c.umbral} y a los ${SEGUNDO_AVISO} min. Clic para cambiarla.`
      : 'Alarma de campañas por terminar (apagada). Clic para activarla.';
    document.title = xs.length && document.hidden ? `⏰ (${xs.length}) ${tituloOriginal}` : tituloOriginal;
    if (!xs.length) { panel.hidden = true; return; }
    panel.innerHTML = `<div class="cab"><i class="fas fa-bell"></i><span class="esp">${xs.length === 1 ? 'Una campaña está por terminar' : `${xs.length} campañas están por terminar`}</span>
        <button type="button" data-todas>Entendido${xs.length > 1 ? ' (todas)' : ''}</button></div>
      ${xs.map(x => `<div class="it n${x.nivel}">
        <div class="h num">~${esc(x.hora)}<small>${esc(enCuanto(x.min))}</small></div>
        <div style="min-width:0"><div class="n" title="${esc(x.nombre)}">${esc(x.nombre)}</div>
          <div class="s">#${esc(x.id)} · ${esc(x.operacion)}${x.creador ? ` · ${esc(x.creador)}` : ''}${esc(vueltaTxt(x))}</div>
          <div class="s">Faltan ${nf(x.faltan)} registros · ${nf(x.lineas)} ${x.lineas === 1 ? 'línea' : 'líneas'}</div></div>
        <div class="acc"><a href="${EN_VIVO}">Ver en En vivo</a><button type="button" data-cerrar="${esc(claveDe(x))}">Entendido</button></div></div>`).join('')}
      <div class="pie">Pronóstico de En vivo${horaListado ? ` de las ${esc(horaListado)}` : ''} (la vuelta en curso, al ritmo de hoy). Solo campañas en su última vuelta.
        Avisa a los ${c.umbral} y a los ${SEGUNDO_AVISO} min.</div>`;
    const estaba = !panel.hidden;
    panel.hidden = false;
    if (recienSono || !estaba) { panel.classList.remove('nueva'); void panel.offsetWidth; panel.classList.add('nueva'); }
    recienSono = false;
    panel.querySelector('[data-todas]').addEventListener('click', () => cerrar(xs.map(claveDe)));
    panel.querySelectorAll('[data-cerrar]').forEach(b => b.addEventListener('click', () => cerrar([b.dataset.cerrar])));
  }

  function pintarMenu() {
    const c = cfg();
    let notif;
    if (!hayNotif()) notif = '<span class="nota">Avisos de Windows: no disponibles en esta dirección de Omnic (ábrelo como localhost).</span>';
    else if (Notification.permission === 'granted') notif = '<span class="nota"><i class="fas fa-check"></i> Avisos de Windows activados.</span>';
    else if (Notification.permission === 'denied') notif = '<span class="nota">Avisos de Windows bloqueados: permítelos en el candado de la barra de direcciones.</span>';
    else notif = '<button type="button" class="sec" data-permiso>Activar avisos de Windows</button>';
    menu.innerHTML = `<b><i class="fas fa-bell"></i> Alarma de campañas por terminar</b>
      <label><input type="checkbox" data-activa ${c.activa ? 'checked' : ''}> Activada en este navegador</label>
      <div class="fila">Avisa cuando falten <b>${UMBRAL} min</b> y otra vez a los <b>${SEGUNDO_AVISO} min</b></div>
      <div class="fila"><label><input type="checkbox" data-sonido ${c.sonido ? 'checked' : ''}> Con sonido</label><button type="button" class="sec" data-probar>Probar</button></div>
      ${notif}
      <span class="nota">Sale en cualquier página de Omnic, con el pronóstico «Termina ~HH:MM» de En vivo (todas las operaciones), solo cuando la campaña va en su última vuelta.
        ${c.activa && leida ? (fuera ? `Ahora no revisa: ${esc(fuera)}.` : `${ultimas.length ? `${ultimas.length} ${ultimas.length === 1 ? 'campaña en su última vuelta' : 'campañas en su última vuelta'} con pronóstico de terminar hoy.` : 'Ninguna campaña en su última vuelta con pronóstico de terminar hoy todavía.'}${horaListado ? ` Listado de las ${esc(horaListado)}.` : ''}`) : ''}</span>`;
    menu.querySelector('[data-activa]').addEventListener('change', ev => {
      ponerCfg({ activa: ev.target.checked });
      if (ev.target.checked) {
        audio();
        if (hayNotif() && Notification.permission === 'default') Notification.requestPermission().then(pintarMenu);
        revisar();
      }
      pintar(); pintarMenu();
    });
    menu.querySelector('[data-sonido]').addEventListener('change', ev => ponerCfg({ sonido: ev.target.checked }));
    menu.querySelector('[data-probar]').addEventListener('click', () => { audio(); setTimeout(() => sonar(true), 60); });
    const p = menu.querySelector('[data-permiso]');
    if (p) p.addEventListener('click', () => Notification.requestPermission().then(pintarMenu));
  }

  function ubicarMenu() {
    const r = btn.getBoundingClientRect();
    menu.style.top = `${Math.round(r.bottom + 6)}px`;
    menu.style.right = `${Math.max(16, Math.round(window.innerWidth - r.right))}px`;
  }
  btn.addEventListener('click', ev => {
    ev.stopPropagation();
    audio();
    if (menu.hidden) { pintarMenu(); ubicarMenu(); menu.hidden = false; } else menu.hidden = true;
  });
  document.addEventListener('click', ev => { if (!menu.hidden && !menu.contains(ev.target) && ev.target !== btn) menu.hidden = true; });
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape') menu.hidden = true; });
  window.addEventListener('resize', () => { if (!menu.hidden) ubicarMenu(); });
  // Lo que se cierra o cambia en otra pestaña se ve en esta.
  window.addEventListener('storage', ev => { if (ev.key === CLAVE_DIA || ev.key === CLAVE_CFG) pintar(); });
  document.addEventListener('visibilitychange', pintar);

  function ciclo() { revisar().finally(() => setTimeout(ciclo, CADA)); }
  pintar();
  ciclo();
  setInterval(pintar, 30 * 1000);   // «en N min» baja solo entre lecturas
})();
