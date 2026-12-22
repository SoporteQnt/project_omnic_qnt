/* Tipificación de una campaña del marcador, de varias o de todas (bcrodriguez 20/11/2026).
   La usan En vivo (botón «Tipificación» de cada campaña y «Tipificación de estas campañas»,
   abrirVentana) y el Tablero (ventana de la campaña y botón «Tipificación», cargar dentro de su
   propio modal). Datos: GET /api/ivr/tipificacion (tipificacion_marcador.py). Estilos en
   tipificacion-campana.css.

   Alcance (opc): campana (una) · campanas: [IDs] (las que se ven) · todas: true con tipo, buscar
   y operacion (el filtro del Tablero).
   TipificacionCampana.cargar(caja, { campana | campanas | todas, desde, hasta, plegarResultados, puedeCargar })
   TipificacionCampana.abrirVentana({ titulo, sub, …lo mismo }) */
(function () {
  'use strict';

  const nf = (n, d = 0) => (n == null || !isFinite(n)) ? '–'
    : Number(n).toLocaleString('es-CO', { minimumFractionDigits: d, maximumFractionDigits: d });
  const pct = v => v == null ? '–' : nf(v, 1) + ' %';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const MESES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  const fechaCorta = f => f && f.length >= 10 ? `${+f.slice(8, 10)} ${MESES[+f.slice(5, 7) - 1]}` : '–';
  const periodo = d => d.desde === d.hasta ? `el ${fechaCorta(d.desde)}` : `del ${fechaCorta(d.desde)} al ${fechaCorta(d.hasta)}`;

  // Qué campañas pide (los mismos parámetros para la tipificación, el Excel, la consulta y Enviar).
  function alcanceQuery(opc) {
    const q = new URLSearchParams();
    if (opc.campana) q.set('campana', opc.campana);
    else if (opc.campanas && opc.campanas.length) q.set('campanas', opc.campanas.join(','));
    else {
      q.set('todas', '1');
      ['tipo', 'buscar', 'operacion'].forEach(k => { if (opc[k]) q.set(k, opc[k]); });
    }
    return q;
  }
  const claveDe = opc => `${alcanceQuery(opc)}|${opc.desde || ''}|${opc.hasta || ''}`;
  const varias = d => !d.campana;   // más de una campaña: se ven las columnas de campañas

  // 25 s · 3 min 20 s · 1 h 05 min
  function duracion(seg) {
    if (seg == null) return '–';
    seg = Math.round(seg);
    if (seg < 60) return `${seg} s`;
    if (seg < 3600) { const m = Math.floor(seg / 60), s = seg % 60; return s ? `${m} min ${s} s` : `${m} min`; }
    const h = Math.floor(seg / 3600), m = Math.round((seg % 3600) / 60);
    return `${h} h ${String(m).padStart(2, '0')} min`;
  }

  const CATEGORIA = {
    contestado: ['Contestado', '--tc-contestado'], maquina: ['Máquina', '--tc-maquina'],
    no_contesta: ['No contesta', '--tc-no-contesta'], desconectado: ['Desconectado', '--tc-desconectado'],
    pendiente: ['Sin marcar todavía', '--tc-pendiente'], otro: ['Otro', '--tc-pendiente'],
  };

  function tarjeta(etiqueta, valor, pie, clase) {
    return `<div class="tipc-t ${clase || ''}"><span class="l">${etiqueta}</span><span class="v num">${valor}</span><span class="p">${pie}</span></div>`;
  }

  function barra(p, max) {
    const ancho = p == null || !max ? 0 : Math.max(2, Math.round(70 * p / max));
    return `<span class="barra"><i style="width:${ancho}px"></i><span class="num">${pct(p)}</span></span>`;
  }

  function bloqueAsesor(d) {
    const a = d.asesor;
    const multi = varias(d);
    if (!a.llamadas) {
      const sinCli = a.sin_cliente ? ` (${nf(a.sin_cliente)} llamadas a asesor sin cliente en Info 1)` : '';
      return `<div class="tipc-vacio">${multi ? 'Ninguna de estas campañas pasó' : 'La campaña no pasó'} llamadas a asesor con cliente ${periodo(d)}${sinCli}.</div>`;
    }
    const conLlamadas = a.llamadas !== a.clientes;   // un cliente con dos llamadas: se ve también la columna
    // Campanas_Marcador llena Tiempo_Hablado con retraso (02/12/2026: las llamadas de la última
    // ~1 h llegan sin él) y en algunas colas nunca (9065 C Y C): sin ninguna con tiempo no es «0 s».
    const sinTiempo = a.llamadas - a.con_tiempo;
    const pieTiempo = !a.con_tiempo
      ? `el marcador aún no trae el tiempo de ${a.llamadas === 1 ? 'la llamada' : `las ${nf(a.llamadas)} llamadas`} (suele llegar en menos de 1 h; en algunas colas no llega)`
      : `promedio ${duracion(a.promedio_seg)} en ${nf(a.con_tiempo)} llamadas${sinTiempo ? ` · ${nf(sinTiempo)} aún sin tiempo en el marcador` : ''}`;
    let html = `<div class="tipc-tarjetas">
      ${multi ? tarjeta('Campañas', nf(a.campanas) + ' <small>con asesor</small>', `de ${nf(d.campanas_marcaron)} que marcaron ${periodo(d)}`) : ''}
      ${tarjeta('Pasaron a asesor', nf(conLlamadas ? a.llamadas : a.clientes) + (conLlamadas ? ' <small>llamadas</small>' : ' <small>clientes</small>'),
                conLlamadas ? `${nf(a.clientes)} clientes` : 'una llamada cada uno')}
      ${tarjeta('Tipificadas', nf(a.tipificadas), `${pct(a.llamadas ? 100 * a.tipificadas / a.llamadas : null)} con gestión después de la llamada`)}
      ${tarjeta('Sin tipificar', nf(a.sin_tipificar), `${pct(a.pct_sin_tipificar)} sin gestión del cliente después de la llamada ese día`, a.sin_tipificar ? 'alerta' : '')}
      ${tarjeta('Tiempo hablado', a.con_tiempo ? duracion(a.segundos) : 'Sin dato', pieTiempo)}
    </div>`;
    const max = Math.max(...d.tipificaciones.map(f => f.pct || 0));
    html += `<div class="tbl-wrap"><table><thead><tr><th>Tipificación</th><th>Estado del contacto</th>
      ${conLlamadas ? '<th class="n">Llamadas</th>' : ''}<th class="n">Clientes</th>${multi ? '<th class="n" title="En cuántas campañas salió esta tipificación">Campañas</th>' : ''}<th class="n">% de las llamadas</th>
      <th class="n" title="Suma del tiempo hablado de las llamadas que lo traen">Tiempo hablado</th><th class="n" title="Por llamada con tiempo hablado">Promedio</th>
      <th class="n" title="Sacar a estos clientes para cargarlos en otra campaña">Sacar clientes</th></tr></thead><tbody>`;
    html += d.tipificaciones.map((f, i) => `<tr class="${f.tipificada ? '' : 'sin'}">
      <td>${esc(f.resultado)}</td><td class="est">${f.tipificada ? esc(f.estado) : 'Sin gestión después de la llamada'}</td>
      ${conLlamadas ? `<td class="n num">${nf(f.llamadas)}</td>` : ''}<td class="n num">${nf(f.clientes)}</td>
      ${multi ? `<td class="n num">${nf(f.campanas)}</td>` : ''}<td class="n">${barra(f.pct, max)}</td>
      <td class="n num">${f.con_tiempo ? duracion(f.segundos) : '–'}</td><td class="n num">${duracion(f.promedio_seg)}</td>
      <td class="n"><span class="tipc-acc">
        <button type="button" data-x="excel" data-i="${i}" title="Descargar en Excel a los clientes que quedaron con esta tipificación (Contacto__c, tel1 = el número al que se le marcó, tel2), listo para Marcador › Enviar"><i class="fas fa-file-excel"></i> Excel</button>
        <button type="button" data-x="consulta" data-i="${i}" title="La consulta de BigQuery con estos clientes: para copiarla o cargarlos en un Predictivo"><i class="fas fa-code"></i> Consulta</button>
      </span></td></tr>`).join('');
    html += `</tbody><tfoot><tr><td>Total</td><td></td>${conLlamadas ? `<td class="n num">${nf(a.llamadas)}</td>` : ''}
      <td class="n num">${nf(a.clientes)}</td>${multi ? `<td class="n num">${nf(a.campanas)}</td>` : ''}<td class="n num">100 %</td><td class="n num">${a.con_tiempo ? duracion(a.segundos) : '–'}</td>
      <td class="n num">${duracion(a.promedio_seg)}</td><td></td></tr></tfoot></table></div>
      <div class="tipc-consulta" hidden></div>`;
    if (a.sin_cliente) html += `<p class="tipc-ayuda">Además, ${nf(a.sin_cliente)} llamadas a asesor sin cliente en Info 1 (no se pueden tipificar).</p>`;
    return html;
  }

  /* ---------- sacar los clientes de una tipificación: Excel o consulta ---------- */
  function paramsTipificacion(d, f, opc) {
    const q = alcanceQuery(opc);
    q.set('desde', d.desde); q.set('hasta', d.hasta);
    if (f.tipificada) { q.set('resultado', f.resultado); q.set('estado', f.estado); } else q.set('sin', '1');
    return q;
  }
  const nombreTip = f => f.tipificada ? `${f.resultado} / ${f.estado}` : 'Sin tipificar';

  function descargarExcel(boton, d, f, opc) {
    return descargar(boton, '/api/ivr/tipificacion/clientes.xlsx?' + paramsTipificacion(d, f, opc), '<i class="fas fa-spinner fa-spin"></i> Excel');
  }

  // Excel con TODAS las tipificaciones (cada llamada a asesor con su tipificación, resúmenes y
  // resultados del marcador), del mismo alcance y periodo de la ventana. Con el número al que se le
  // marcó en cada llamada y, en las de tercero, la observación del asesor (los bloqueados, tapados).
  function descargarCompleto(boton, opc) {
    const q = alcanceQuery(opc);
    q.set('desde', opc.desde || ''); q.set('hasta', opc.hasta || opc.desde || '');
    return descargar(boton, '/api/ivr/tipificacion/completo.xlsx?' + q, '<i class="fas fa-spinner fa-spin"></i> Armando el Excel…');
  }

  async function descargar(boton, url, cargando) {
    if (boton.disabled) return;
    const antes = boton.innerHTML;
    boton.disabled = true;
    boton.innerHTML = cargando;
    try {
      const resp = await fetch(url);
      if (!resp.ok || !(resp.headers.get('content-type') || '').includes('spreadsheet')) {
        let msg = `Error del servidor (HTTP ${resp.status}).`;
        try { msg = (await resp.json()).message || msg; } catch (e) { /* respuesta no JSON */ }
        throw new Error(msg);
      }
      const nombre = ((resp.headers.get('content-disposition') || '').match(/filename="?([^";]+)"?/) || [])[1] || 'tipificacion.xlsx';
      // No llamarlo «url»: dentro de este bloque taparía el parámetro url que usa fetch (TDZ:
      // «Cannot access 'url' before initialization» y el Excel nunca se pedía).
      const archivo = URL.createObjectURL(await resp.blob());
      const a = document.createElement('a');
      a.href = archivo; a.download = nombre;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(archivo), 10000);
    } catch (err) {
      if (window.registrarAvisoPantalla) window.registrarAvisoPantalla('Tipificación (Excel): ' + err.message, 'danger');
      alert('No se pudo armar el Excel: ' + err.message);
    } finally {
      boton.disabled = false;
      boton.innerHTML = antes;
    }
  }

  async function copiar(texto) {
    try { await navigator.clipboard.writeText(texto); return true; } catch (e) { /* sin permiso: se copia a mano */ }
    const t = document.createElement('textarea');
    t.value = texto; t.style.position = 'fixed'; t.style.opacity = '0';
    document.body.appendChild(t); t.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    t.remove();
    return ok;
  }

  async function mostrarConsulta(panel, d, f, opc) {
    panel.hidden = false;
    panel.innerHTML = '<div class="tipc-vacio"><i class="fas fa-spinner fa-spin"></i> Armando la consulta…</div>';
    let r;
    try {
      const resp = await fetch('/api/ivr/tipificacion/consulta?' + paramsTipificacion(d, f, opc));
      r = await resp.json();
      if (!r.success) throw new Error(r.message || `HTTP ${resp.status}`);
    } catch (err) {
      panel.innerHTML = `<div class="tipc-error"><i class="fas fa-circle-exclamation"></i> ${esc(err.message)}</div>`;
      return;
    }
    const enviar = '/ivr/campanas?' + new URLSearchParams({ tipificacion: '1', ...Object.fromEntries(paramsTipificacion(d, f, opc)) });
    const fijo = varias(d) ? (d.desde === d.hasta ? 'Las campañas y el día van fijos' : 'Las campañas y las fechas van fijas')
      : (d.desde === d.hasta ? 'La campaña y el día van fijos' : 'La campaña y las fechas van fijas');
    panel.innerHTML = `<div class="tipc-cab"><b>Consulta de «${esc(nombreTip(f))}»${varias(d) ? ` · ${esc(d.alcance || '')}` : ''}</b>
        <button type="button" class="tipc-cerrar" aria-label="Cerrar la consulta">&times;</button></div>
      <textarea readonly rows="9" spellcheck="false">${esc(r.sql)}</textarea>
      <div class="tipc-acc">
        <button type="button" data-copiar><i class="fas fa-copy"></i> Copiar consulta</button>
        ${opc.puedeCargar === false ? '' : `<a class="principal" href="${esc(enviar)}" target="_blank" rel="noopener"
          title="Abre Marcador › Enviar con esta consulta, tipo Predictivo y un nombre; falta elegir la skill, revisar y cargar">
          <i class="fas fa-phone-volume"></i> Cargar en un Predictivo</a>`}
      </div>
      <p class="tipc-ayuda">Una fila por cliente que quedó con esta tipificación (su última del periodo: si después tuvo otra, no
      sale). Trae Contacto__c, tel1 = el número al que se le marcó en esa llamada, tel2 = otro del registro y telefono_marcado (nunca con
      tutela ni lista negra; quien no tiene ninguno permitido no sale)${varias(d) ? ' y la campaña de donde viene' : ''}. ${fijo}: sirve para cargarlos ahora; programada
      todos los días volvería a traer a estos mismos clientes. Marcador › Enviar quita también los ya cargados hoy si lo dejas marcado.</p>`;
    panel.querySelector('.tipc-cerrar').addEventListener('click', () => { panel.hidden = true; panel.innerHTML = ''; });
    const b = panel.querySelector('[data-copiar]');
    b.addEventListener('click', async () => {
      const ok = await copiar(r.sql);
      b.innerHTML = ok ? '<i class="fas fa-check"></i> Copiada' : '<i class="fas fa-triangle-exclamation"></i> Selecciónala y cópiala';
      setTimeout(() => { b.innerHTML = '<i class="fas fa-copy"></i> Copiar consulta'; }, 2500);
    });
    panel.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function bloqueResultados(d) {
    const multi = varias(d);
    if (!d.resultados.length) return `<div class="tipc-vacio">${multi ? 'Estas campañas no tienen' : 'La campaña no tiene'} registros en BigQuery ${periodo(d)}.</div>`;
    const max = Math.max(...d.resultados.map(r => r.pct || 0));
    const filas = d.resultados.map(r => {
      const [nombre, color] = CATEGORIA[r.categoria] || CATEGORIA.otro;
      return `<tr><td><span class="punto" style="background:var(${color})" title="${esc(nombre)}"></span>${esc(r.resultado)}</td>
        <td class="est">${esc(nombre)}</td><td class="n num">${nf(r.registros)}</td><td class="n">${barra(r.pct, max)}</td>
        <td class="n num">${nf(r.clientes)}</td>${multi ? `<td class="n num">${nf(r.campanas)}</td>` : ''}</tr>`;
    }).join('');
    return `<div class="tbl-wrap"><table><thead><tr><th>Resultado del marcador</th><th>Grupo</th><th class="n">Registros</th>
      <th class="n">% de los registros</th><th class="n">Clientes</th>${multi ? '<th class="n">Campañas</th>' : ''}</tr></thead><tbody>${filas}</tbody>
      <tfoot><tr><td>Total</td><td></td><td class="n num">${nf(d.total_registros)}</td><td class="n num">100 %</td><td></td>${multi ? `<td class="n num">${nf(d.campanas_marcaron)}</td>` : ''}</tr></tfoot></table></div>`;
  }

  function pintar(caja, d, opc) {
    const plegar = !!(opc && opc.plegarResultados);
    caja.innerHTML = `<div class="tipc">
      <div>
        <div class="tipc-cab"><h4>Tipificación de los que pasaron a asesor</h4>
          <span class="tipc-acc"><span class="tipc-ayuda">${esc(periodo(d))} · leído a las ${esc(d.leido || '–')}</span>
            <button type="button" data-completo title="Un Excel con todas las tipificaciones: cada llamada que pasó a asesor con su tipificación, detalle, estado, asesor, hora y el número al que se le marcó (las de tercero, con la observación del asesor: el mensaje o el número que dejó; los números con tutela o lista negra, tapados); los resúmenes y todos los resultados del marcador"><i class="fas fa-file-excel"></i> Excel con todas las tipificaciones</button></span></div>
        <p class="tipc-ayuda">«Predictivo - Contesto Agente»: la gestión que el asesor guardó en cada llamada (si guardó dos, la de mayor contacto).${varias(d) ? ` De ${esc(d.alcance || 'varias campañas')}.` : ''}</p>
      </div>
      ${bloqueAsesor(d)}
      <details ${plegar ? '' : 'open'}><summary><h4>Todos los resultados del marcador</h4>
        <span class="tipc-ayuda">${nf(d.resultados.length)} resultados · ${nf(d.total_registros)} registros</span></summary>
        ${bloqueResultados(d)}</details>
      <details class="tipc-nota"><summary>Cómo se cuenta</summary>
        <p><b>Tipificación</b>: a cada llamada que pasó a asesor le toca la gestión que el asesor guardó en ella (MySql.qnt_GestionOportunidad):
        de las del cliente desde 2 min antes de empezar hasta 3 min después de colgar, la del asesor que atendió y la de mayor contacto
        (titular &gt; tercero &gt; no contactado); a igual contacto, la última (si guardó NO CONTESTA y un minuto después LOCALIZADO SIN
        ACUERDO, cuenta LOCALIZADO SIN ACUERDO). Si no hay ninguna ahí, la primera hasta su siguiente llamada con asesor ese día o el
        fin del día. No es la última gestión de la vida del cliente: esa puede ser de otro día. <b>Sin tipificar</b>: el cliente no tiene gestión en esa ventana.
        <b>Tiempo hablado</b>: de Campanas_Marcador, que lo llena después de la llamada (las de la última hora suelen salir sin él:
        vuelva a abrir la ventana en unos minutos) y en algunas colas no lo trae nunca (p. ej. 9065, C Y C); se dice cuántas
        llamadas no lo traen y el promedio es solo de las que sí.</p>
        <p><b>Resultados del marcador</b>: filas de Campanas_Marcador de la campaña sin las repetidas (la tabla repite algunas filas
        enteras). «Sin marcar todavía» son registros que el marcador aún no llamó. Las llamadas llegan a BigQuery con ~30 min de
        retraso y la gestión casi en vivo; lo leído se guarda 5 minutos (1 hora para días cerrados).</p>
        <p><b>Sacar clientes</b>: Excel y Consulta traen a los clientes cuya última tipificación del periodo es esa (una fila por
        cliente; si después quedó con otra, no sale: por eso pueden ser menos que la columna Clientes) con Contacto__c, tel1 (el número al
        que se le marcó en esa llamada) y tel2, sin tutela ni lista negra, listos para Marcador › Enviar. Cada uno lee BigQuery de nuevo (~1 GB, unos segundos).</p>
        ${varias(d) ? `<p><b>Varias campañas</b>: la siguiente llamada con asesor del cliente ese día puede ser de otra de estas campañas,
        y ahí termina la ventana de la anterior. Con «Clientes» un cliente cuenta una vez por tipificación aunque haya pasado por varias
        campañas. El filtro de operación es el del Tablero: cuenta las llamadas a clientes de esa operación.</p>` : ''}</details>
    </div>`;
    const panel = caja.querySelector('.tipc-consulta');
    const completo = caja.querySelector('[data-completo]');
    if (completo) completo.addEventListener('click', () => descargarCompleto(completo, { ...opc, desde: d.desde, hasta: d.hasta }));
    caja.querySelectorAll('[data-x]').forEach(b => b.addEventListener('click', () => {
      const f = d.tipificaciones[Number(b.dataset.i)];
      if (b.dataset.x === 'excel') descargarExcel(b, d, f, opc);
      else if (panel) mostrarConsulta(panel, d, f, opc);
    }));
  }

  async function cargar(caja, opc) {
    const clave = claveDe(opc);
    const quien = opc.campana ? 'de la campaña' : 'de las campañas';
    // silencioso (Marcador › Censo, que la relee sola): lo que ya se ve se queda mientras llega lo
    // nuevo y, si la lectura falla, no se borra (el error va al registro de pantalla).
    const conservar = !!(opc.silencioso && caja.querySelector('.tipc-tarjetas, .tipc table, .tipc-vacio:not(.leyendo)'));
    if (!conservar) caja.innerHTML = `<div class="tipc"><div class="tipc-vacio leyendo"><i class="fas fa-spinner fa-spin"></i> Leyendo la tipificación ${quien} (unos segundos)…</div></div>`;
    const q = alcanceQuery(opc);
    q.set('desde', opc.desde || ''); q.set('hasta', opc.hasta || opc.desde || '');
    let d;
    try {
      const resp = await fetch('/api/ivr/tipificacion?' + q);
      const texto = await resp.text();
      try { d = JSON.parse(texto); } catch (e) { throw new Error(`Error del servidor (HTTP ${resp.status}). Revisa la consola de la app.`); }
      if (!d.success) throw new Error(d.message || 'No se pudo leer la tipificación.');
    } catch (err) {
      if (caja.isConnected) {
        if (window.registrarAvisoPantalla) window.registrarAvisoPantalla('Tipificación: ' + err.message, 'danger');
        if (conservar) throw err;   // quien la relee dice que falló sin borrar la tabla
        caja.innerHTML = `<div class="tipc"><div class="tipc-error"><i class="fas fa-circle-exclamation"></i> ${esc(err.message)}</div></div>`;
      }
      return null;
    }
    // La ventana pudo cerrarse o abrir otra campaña mientras se leía.
    if (caja.isConnected && caja.dataset.tipcClave === clave) pintar(caja, d, opc);
    return d;
  }

  // Ventana propia (En vivo): se crea una vez en el <body>.
  let modal = null;
  function crearVentana() {
    modal = document.createElement('div');
    modal.className = 'modal-overlay tipc-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('aria-labelledby', 'tipcTitulo');
    modal.innerHTML = `<div class="modal-box"><div class="modal-header"><div><h3 id="tipcTitulo"></h3><div class="tipc-sub" id="tipcSub"></div></div>
      <button type="button" class="modal-close" aria-label="Cerrar">&times;</button></div><div class="modal-body" id="tipcCuerpo"></div></div>`;
    document.body.appendChild(modal);
    const cerrar = () => { modal.classList.remove('active'); document.body.style.overflow = ''; modal.querySelector('#tipcCuerpo').dataset.tipcClave = ''; };
    modal.querySelector('.modal-close').addEventListener('click', cerrar);
    modal.addEventListener('click', e => { if (e.target === modal) cerrar(); });
    document.addEventListener('keydown', e => { if (e.key === 'Escape' && modal.classList.contains('active')) cerrar(); });
  }
  function abrirVentana(opc) {
    if (!modal) crearVentana();
    modal.querySelector('#tipcTitulo').textContent = opc.titulo || (opc.campana ? `Campaña ${opc.campana}` : 'Tipificación de las campañas');
    modal.querySelector('#tipcSub').textContent = opc.sub || '';
    const cuerpo = modal.querySelector('#tipcCuerpo');
    cuerpo.dataset.tipcClave = claveDe(opc);
    modal.classList.add('active');
    modal.querySelector('.modal-box').scrollTop = 0;
    document.body.style.overflow = 'hidden';
    return cargar(cuerpo, opc);
  }

  // cargar() solo pinta si la caja sigue siendo de ese alcance: quien la llama marca la caja.
  window.TipificacionCampana = {
    cargar(caja, opc) { caja.dataset.tipcClave = claveDe(opc); return cargar(caja, opc); },
    abrirVentana,
    descargarCompleto,
    duracion,
  };
})();
