/*
 * programacion-remota.js — Editar una programación que corre en OTRO PC con Omnic
 * (programaciones_remoto.py, bcrodriguez 18/11/2026).
 *
 * Programaciones › General abre la página del canal con ?editar=<id>&copia=<PC>. La ventana
 * de Editar de esa página se llena con lo que ese PC subió a BigQuery (registro) y, al
 * guardar, el cambio se le envía como orden: ese PC lo aplica en menos de un minuto con sus
 * propias validaciones. Sin ?copia= la página funciona como siempre (lo de este PC).
 */
window.ProgramacionRemota = (function () {
  let copia = new URLSearchParams(location.search).get('copia') || '';

  const estilo = document.createElement('style');
  estilo.textContent = `.prog-remota-aviso { background: var(--info-bg); color: var(--info-fg);
    border: 1px solid var(--info-border); border-radius: 8px; padding: 8px 12px; margin-bottom: 12px;
    font-size: var(--fs-sm); line-height: 1.4; }`;
  document.head.appendChild(estilo);

  async function leer(resp) {
    let d;
    try { d = await resp.json(); } catch (e) { throw new Error(`Error del servidor (HTTP ${resp.status}).`); }
    if (!resp.ok || d.success === false) throw new Error(d.message || d.error || `HTTP ${resp.status}`);
    return d;
  }

  return {
    get copia() { return copia; },
    // ¿La página se abrió para editar una de otro PC? (?editar=<id>&copia=<PC>)
    activa: () => !!copia,
    // Lo que lee la ventana de Editar del canal (el mismo formato que su propia ruta).
    async registro(canal, id) {
      const q = new URLSearchParams({ copia, canal, id: String(id) });
      return (await leer(await fetch('/api/programaciones/remoto/registro?' + q))).registro;
    },
    // Guardar: cuerpo = lo mismo que la página mandaría a su ruta de editar (objeto; en el
    // Marcador, los campos del formulario como texto). Devuelve el mensaje para el aviso.
    async guardar(canal, id, cuerpo) {
      const d = await leer(await fetch('/api/programaciones/remoto/editar', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ copia, canal, id: String(id), cuerpo })
      }));
      return d.message;
    },
    // Aviso arriba de la ventana de Editar (o se quita, con remota = false).
    aviso(contenedor, id, remota = true) {
      if (!contenedor) return;
      let caja = contenedor.querySelector('.prog-remota-aviso');
      if (!remota) { caja?.remove(); return; }
      if (!caja) {
        caja = document.createElement('div');
        caja.className = 'prog-remota-aviso';
        caja.setAttribute('role', 'note');
        contenedor.prepend(caja);
      }
      caja.innerHTML = '<i class="fas fa-desktop"></i> ';
      caja.appendChild(document.createTextNode(
        `Programación #${id} del PC ${copia}. Al guardar, el cambio se le envía y ese PC lo aplica en menos de ` +
        'un minuto con sus mismas reglas; cómo quedó se ve en Programaciones › General.'));
    },
    // Al cerrar esa ventana la página vuelve a ser la de este PC (se quitan ?editar y ?copia).
    soltar() {
      if (!copia) return;
      copia = '';
      const url = new URL(location.href);
      url.searchParams.delete('editar');
      url.searchParams.delete('copia');
      history.replaceState(null, '', url);
    }
  };
})();
