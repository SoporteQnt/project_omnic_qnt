/* SMS › Parrilla, Apoyos, En vivo y Resultados (parrilla_web.py, 18/12/2026): lo común.
   window.PM = { $, fmt, escapar, aviso, api, chipCta, chipCargue, revisarYCargar, editarLinea } */
(function () {
  const $ = id => document.getElementById(id);
  const fmt = n => Number(n || 0).toLocaleString('es-CO');
  const pct = n => `${Number(n || 0).toLocaleString('es-CO', { maximumFractionDigits: 2 })} %`;
  const escapar = t => String(t ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const CTA = { PBX: 'Llamada', WS: 'WhatsApp', PAG: 'Pago', LAND: 'Página' };
  const ESTADO = { en_cola: ['va', 'En cola'], enviando: ['va', 'Enviando'], terminado: ['ok', 'Cargada'],
                   parcial: ['ojo', 'Parcial'], fallido: ['mal', 'Falló'], detenido: ['ojo', 'Detenida'] };

  function aviso(mensaje, tipo) {
    tipo = tipo || 'info';
    if (tipo !== 'success' && window.registrarAvisoPantalla) window.registrarAvisoPantalla(mensaje, tipo);
    let caja = $('pmToast');
    if (!caja) { caja = document.createElement('div'); caja.id = 'pmToast'; document.body.appendChild(caja); }
    const d = document.createElement('div');
    d.className = tipo;
    d.textContent = mensaje;
    caja.appendChild(d);
    setTimeout(() => d.remove(), tipo === 'error' ? 9000 : 5000);
  }

  async function api(url, opciones) {
    opciones = opciones || {};
    const init = { method: opciones.method || 'GET', headers: {} };
    if (opciones.form) init.body = opciones.form;
    else if (opciones.body !== undefined) { init.body = JSON.stringify(opciones.body); init.headers['Content-Type'] = 'application/json'; }
    if (init.method === 'GET') delete init.headers['Content-Type'];
    const r = await fetch(url, init);
    let datos = {};
    try { datos = await r.json(); } catch (e) { datos = { success: false, message: `El servidor respondió ${r.status}.` }; }
    datos._status = r.status;
    return datos;
  }

  const chipCta = cta => cta ? `<span class="pm-chip ${escapar(cta)}" title="${escapar(CTA[cta] || '')}">${escapar(cta)}</span>` : '<span class="pm-chip mal">sin CTA</span>';

  function chipCargue(c) {
    const [cls, txt] = ESTADO[c.estado] || ['va', c.estado];
    const detalle = c.estado === 'enviando' || c.estado === 'en_cola'
      ? `${fmt(c.enviados)} de ${fmt(c.a_enviar)}` : `${fmt(c.enviados)} SMS`;
    return `<span class="pm-chip ${cls}" title="${escapar((c.usuario || '') + ' ' + (c.inicio || '') + (c.error ? ' · ' + c.error : ''))}">`
      + `${txt} · ${detalle} · ${escapar(c.proveedor)}</span>`;
  }

  // ── Ventana ────────────────────────────────────────────────────────
  function ventana(html) {
    let velo = $('pmVelo');
    if (!velo) {
      velo = document.createElement('div');
      velo.id = 'pmVelo';
      velo.className = 'pm-velo';
      velo.innerHTML = '<div class="pm-ventana" id="pmVentana"></div>';
      velo.addEventListener('click', e => { if (e.target === velo && !velo.dataset.ocupado) cerrar(); });
      document.body.appendChild(velo);
    }
    $('pmVentana').innerHTML = '<button class="pm-cerrar" aria-label="Cerrar" id="pmCerrar">×</button>' + html;
    $('pmCerrar').onclick = () => { if (!velo.dataset.ocupado) cerrar(); };
    velo.classList.add('abierto');
  }
  function cerrar() { const v = $('pmVelo'); if (v) v.classList.remove('abierto'); if (PM.alCerrar) PM.alCerrar(); }

  // ── Revisar y cargar ───────────────────────────────────────────────
  async function revisarYCargar(linea, puedeCargar) {
    ventana(`<h3>${escapar(linea.campana)}</h3><div class="pm-sub">${chipCta(linea.cta)} ${escapar(linea.id_mensaje)} · Revisando la base…</div>
             <div class="pm-barra-progreso"><div style="width:35%"></div></div>`);
    const r = await api(`/api/sms/parrilla/${encodeURIComponent(linea.linea_id)}/revisar`, { method: 'POST', body: {} });
    if (!r.success) {
      ventana(`<h3>${escapar(linea.campana)}</h3><div class="pm-aviso err">${escapar(r.message)}</div>`);
      aviso(r.message, 'error');
      return;
    }
    const quitados = Object.entries(r.quitados || {}).sort((a, b) => b[1] - a[1]);
    const proveedor = r.proveedor || linea.proveedor || 'COCOM';
    ventana(`
      <h3>${escapar(linea.campana)}</h3>
      <div class="pm-sub">${chipCta(linea.cta)} ${escapar(linea.id_mensaje)} · ${escapar(linea.familia || '')} ${escapar(linea.hilo || '')}</div>
      <div class="pm-kpis" style="margin-top:12px">
        <div class="pm-kpi"><div class="l">En la base</div><div class="v">${fmt(r.total)}</div></div>
        <div class="pm-kpi"><div class="l">Se envían</div><div class="v">${fmt(r.cantidad)}</div>
          <div class="s">${fmt(r.partes)} SMS cobrados${r.dos_o_mas ? ` · ${fmt(r.dos_o_mas)} de 2 partes o más` : ''}</div></div>
        <div class="pm-kpi"><div class="l">Salen</div><div class="v">${fmt(r.total - r.cantidad)}</div></div>
      </div>
      ${r.dos_o_mas ? `<div class="pm-aviso warn">El texto más largo mide ${r.largo_max} caracteres: ${fmt(r.dos_o_mas)} clientes reciben 2 SMS o más (cuesta el doble).</div>` : ''}
      ${quitados.length ? `<table>${quitados.map(([m, n]) => `<tr><td>${escapar(m)}</td><td class="num">${fmt(n)}</td></tr>`).join('')}</table>` : ''}
      <div class="pm-sub" style="margin-top:10px">Así le llega a los primeros:</div>
      ${(r.ejemplos || []).map(e => `<div class="pm-ejemplo"><b>${escapar(e.celular)}</b> · ${escapar(e.texto)}</div>`).join('')}
      <div class="pm-form" style="margin-top:12px">
        <div><label for="pmProv">Cargar por</label>
          <select id="pmProv" class="form-control form-control-sm">
            <option value="COCOM" ${proveedor === 'COCOM' ? 'selected' : ''}>COCOM (Infobip)</option>
            <option value="RAPTOR" ${proveedor === 'RAPTOR' ? 'selected' : ''}>Raptor</option></select></div>
      </div>
      <div class="pm-sub" style="margin-top:6px">La revisión vale ${r.minutos} minutos. Los números de control reciben una copia.</div>
      <div class="pm-pie">
        <a class="btn btn-outline-secondary btn-sm" href="/api/sms/parrilla/${encodeURIComponent(linea.linea_id)}/archivo">Descargar archivo (carga a mano)</a>
        <button class="btn btn-primary btn-sm" id="pmCargar" ${puedeCargar && r.cantidad ? '' : 'disabled'}>Cargar ${fmt(r.cantidad)} SMS</button>
      </div>
      ${puedeCargar ? '' : '<div class="pm-sub" style="text-align:right">Tu usuario no puede cargar esta línea.</div>'}`);
    const boton = $('pmCargar');
    if (boton) boton.onclick = () => cargar(linea, r, false);
  }

  async function cargar(linea, rev, repetir) {
    const proveedor = $('pmProv') ? $('pmProv').value : 'COCOM';
    if (!repetir && !confirm(`¿Enviar ${fmt(rev.cantidad)} SMS de «${linea.campana}» por ${proveedor}? Esto manda mensajes reales a los clientes.`)) return;
    $('pmCargar').disabled = true;
    const r = await api(`/api/sms/parrilla/${encodeURIComponent(linea.linea_id)}/cargar`,
      { method: 'POST', body: { token: rev.token, proveedor, repetir: !!repetir } });
    if (!r.success && r.ya_cargada) {
      if (confirm(r.message)) return cargar(linea, rev, true);
      $('pmCargar').disabled = false;
      return;
    }
    if (!r.success) { aviso(r.message, 'error'); $('pmCargar').disabled = false; return; }
    seguir(linea, r.cargue);
  }

  function seguir(linea, cargue) {
    const velo = $('pmVelo');
    velo.dataset.ocupado = '1';
    ventana(`<h3>${escapar(linea.campana)}</h3><div id="pmEstado" class="pm-sub"></div>
      <div class="pm-barra-progreso"><div id="pmProg"></div></div>
      <div class="pm-pie"><button class="btn btn-outline-danger btn-sm" id="pmDetener">Detener</button></div>`);
    $('pmDetener').onclick = async () => {
      if (!confirm('¿Detener el envío? Lo que ya salió no se puede devolver.')) return;
      await api(`/api/sms/parrilla/cargue/${cargue.id}/detener`, { method: 'POST', body: {} });
    };
    const pintar = c => {
      $('pmEstado').innerHTML = `${chipCargue(c)} ${c.error ? '<br>' + escapar(c.error) : ''}`;
      $('pmProg').style.width = `${c.a_enviar ? Math.min(100, (c.enviados + c.fallidos) / c.a_enviar * 100) : 0}%`;
    };
    pintar(cargue);
    const t = setInterval(async () => {
      const r = await api(`/api/sms/parrilla/cargue/${cargue.id}`);
      if (!r.success) return;
      pintar(r.cargue);
      if (!['en_cola', 'enviando'].includes(r.cargue.estado)) {
        clearInterval(t);
        delete velo.dataset.ocupado;
        $('pmDetener').outerHTML = '<button class="btn btn-primary btn-sm" id="pmListo">Listo</button>';
        $('pmListo').onclick = cerrar;
        aviso(r.cargue.estado === 'terminado' ? `Cargada: ${fmt(r.cargue.enviados)} SMS.` : `Terminó: ${r.cargue.estado}. ${r.cargue.error || ''}`,
              r.cargue.estado === 'terminado' ? 'success' : 'warning');
      }
    }, 3000);
  }

  // ── Editar línea ───────────────────────────────────────────────────
  function editarLinea(linea, alGuardar) {
    ventana(`<h3>Editar línea</h3><div class="pm-sub">${escapar(linea.campana)}</div>
      <div class="pm-form" style="margin-top:12px">
        <div class="ancho"><label>Texto</label><textarea id="peTexto" class="form-control" rows="3">${escapar(linea.texto)}</textarea>
          <div class="pm-largo" id="peLargo"></div></div>
        <div><label>ID del mensaje</label><input id="peId" class="form-control" value="${escapar(linea.id_mensaje)}"></div>
        <div><label>Lo que va en [Operador]</label><input id="pePres" class="form-control" value="${escapar(linea.presentacion)}"></div>
        <div><label>Link o WhatsApp ([link])</label><input id="peLink" class="form-control" value="${escapar(linea.link)}" placeholder="Vacío = el del CTA"></div>
        <div><label>Cargar por</label><select id="peProv" class="form-control">
          <option value="COCOM" ${linea.proveedor === 'COCOM' ? 'selected' : ''}>COCOM</option>
          <option value="RAPTOR" ${linea.proveedor === 'RAPTOR' ? 'selected' : ''}>Raptor</option></select></div>
        <div><label>Sección (A)</label><input id="peSec" class="form-control" value="${escapar(linea.seccion)}"></div>
        <div><label>ID Campaña (B)</label><input id="peIdc" class="form-control" value="${escapar(linea.id_campana)}"></div>
        <div><label>Operadores (E)</label><input id="peFam" class="form-control" value="${escapar(linea.familia)}"></div>
        <div><label>Objetivo (G)</label><input id="peObj" class="form-control" value="${escapar(linea.objetivo)}"></div>
        <div><label>Semana (I)</label><input id="peSem" class="form-control" value="${escapar(linea.semana)}"></div>
        <div><label>Día (J)</label><input id="peDia" class="form-control" value="${escapar(linea.dia)}"></div>
        <div><label>Días enviados (O)</label><input id="peDen" class="form-control" value="${escapar(linea.dias_enviados)}"></div>
        <div><label><input type="checkbox" id="peEnv" ${linea.enviado ? 'checked' : ''}> Enviado (N)</label></div>
        <div class="ancho"><label>Características (F)</label><textarea id="peCar" class="form-control" rows="2">${escapar(linea.caracteristicas)}</textarea></div>
        <div class="ancho"><label>¿Qué se le debería decir? / notas (H)</label><textarea id="peNotas" class="form-control" rows="3">${escapar(linea.notas)}</textarea></div>
        <div class="ancho"><label>Query (C)</label><textarea id="peQuery" class="form-control" rows="2">${escapar(linea.query)}</textarea></div>
      </div>
      <div class="pm-pie"><button class="btn btn-outline-danger btn-sm" id="peAnular">Anular línea</button>
        <button class="btn btn-primary btn-sm" id="peGuardar">Guardar</button></div>`);
    const medir = () => { $('peLargo').textContent = `${largo($('peTexto').value)} caracteres aprox. con datos reales`; };
    $('peTexto').oninput = medir; medir();
    const guardar = async extra => {
      const r = await api('/api/sms/parrilla/linea', { method: 'POST', body: Object.assign({
        linea_id: linea.linea_id, texto: $('peTexto').value, id_mensaje: $('peId').value, cta: '',
        presentacion: $('pePres').value, link: $('peLink').value, proveedor: $('peProv').value, notas: $('peNotas').value,
        seccion: $('peSec').value, id_campana: $('peIdc').value, familia: $('peFam').value, objetivo: $('peObj').value,
        semana: $('peSem').value, dia: $('peDia').value, dias_enviados: $('peDen').value, enviado: $('peEnv').checked ? 'TRUE' : 'FALSE',
        caracteristicas: $('peCar').value, query: $('peQuery').value, pt: '',
      }, extra || {}) });
      if (!r.success) { aviso(r.message, 'error'); return; }
      aviso('Línea guardada.', 'success');
      cerrar();
      if (alGuardar) alGuardar();
    };
    $('peGuardar').onclick = () => guardar();
    $('peAnular').onclick = () => { if (confirm('¿Anular esta línea? No se podrá cargar.')) guardar({ estado: 'anulada' }); };
  }

  // «Ya se cargó»: la línea salió por fuera de Omnic (COCOM o Raptor a mano) → pasa a la Bitácora.
  function marcarCargada(linea, previo, alGuardar) {
    const ahora = new Date(Date.now() - 5 * 3600e3).toISOString().slice(11, 16);
    ventana(`<h3>Pasar a la Bitácora</h3><div class="pm-sub">${escapar(linea.campana)} · ${escapar(linea.id_mensaje)}</div>
      <div class="pm-form" style="margin-top:12px">
        <div><label>SMS que salieron</label><input id="mcCant" type="number" min="1" class="form-control" value="${previo.cantidad || linea.clientes || ''}"></div>
        <div><label>Hora del envío</label><input id="mcHora" type="time" class="form-control" value="${previo.hora || ahora}"></div>
        <div><label>Por</label><select id="mcProv" class="form-control">
          <option value="COCOM" ${(previo.proveedor || linea.proveedor) !== 'RAPTOR' ? 'selected' : ''}>COCOM</option>
          <option value="RAPTOR" ${(previo.proveedor || linea.proveedor) === 'RAPTOR' ? 'selected' : ''}>Raptor</option></select></div>
        <div class="ancho"><label>Notas</label><input id="mcNotas" class="form-control" value="${escapar(previo.notas || '')}" placeholder="Opcional"></div>
      </div>
      <div class="pm-sub">${previo.origen === 'detectada' ? 'Omnic la vio en Infobip: la cantidad y la hora vienen de ahí.' : 'Cantidad = lo que COCOM o Raptor dijo que salió (por defecto, la base de la línea).'}</div>
      <div class="pm-pie"><button class="btn btn-primary btn-sm" id="mcGuardar">Pasar a la Bitácora</button></div>`);
    $('mcGuardar').onclick = async () => {
      const r = await api(`/api/sms/parrilla/${encodeURIComponent(linea.linea_id)}/marcar-cargada`, { method: 'POST', body: {
        cantidad: $('mcCant').value, hora: $('mcHora').value, proveedor: $('mcProv').value, notas: $('mcNotas').value,
        origen: previo.origen || 'manual', registro_id: previo.registro_id || '' } });
      if (!r.success) { aviso(r.message, 'error'); return; }
      aviso('La línea pasó a la Bitácora.', 'success');
      cerrar();
      if (alGuardar) alGuardar();
    };
  }

  // Largo con datos típicos (como parrilla_omnic.largo_estimado).
  const LARGO = { nombre: 10, nombrecliente: 10, banco: 18, nombrebanco: 18, link: 23, operador: 13, saldototal: 12, anos: 2, porcentaje: 3, cuota: 10 };
  function largo(texto) {
    const clave = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]/g, '');
    return String(texto || '').replace(/\[\s*([^\[\]]{1,40}?)\s*\]|\{\{\s*([^{}]+?)\s*\}\}/g,
      (m, a, b) => 'x'.repeat(LARGO[clave(a || b || '')] || 10)).length;
  }

  window.PM = { $, fmt, pct, escapar, aviso, api, chipCta, chipCargue, revisarYCargar, editarLinea, marcarCargada, largo, cerrar, CTA };
})();
