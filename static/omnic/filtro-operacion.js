/* Filtro de operación de varias opciones (grupos y operadores), mismo comportamiento que Marcador › Tablero.
   Uso:
     const filtro = FiltroOperacion(document.getElementById('miDiv'), () => consultar());
     filtro.pintar(catalogo, 'G:DIGITAL,O:QNT_COBRO');   // catalogo: [{grupo, llamadas, operadores: [{operador, llamadas}]}]
     filtro.valor();                                    // 'G:DIGITAL,O:QNT_COBRO' ('' = todas)
   Valores: G:<grupo>, O:<operador>, SIN (sin operación). Marcar un grupo incluye a sus operadores.
   Tercer parámetro opcional con otros textos (Performance › Agentes lo usa para los skills):
     { buscar: 'Buscar skill…', todas: 'Todos', titulo: 'Todos los skills', vacio: 'Ningún skill coincide.' } */
(function () {
  const SIN = 'SIN';
  const escapar = t => String(t ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const nf = new Intl.NumberFormat('es-CO');
  const nombreGrupo = g => g === SIN ? 'Sin operación' : String(g).replace(/_/g, ' ');

  window.FiltroOperacion = function (raiz, alAplicar, textos) {
    const T = Object.assign({ buscar: 'Buscar operador…', todas: 'Todas', vacio: 'Ningún operador coincide.',
      titulo: 'Todas las operaciones (operador del cliente al llamar)' }, textos || {});
    let catalogo = [], aplicada = new Set(), edicion = new Set();
    raiz.classList.add('fo');
    raiz.innerHTML = `
      <button type="button" class="form-control fo-btn" aria-haspopup="true" aria-expanded="false"><span>${escapar(T.todas)}</span><i class="fas fa-chevron-down"></i></button>
      <div class="fo-panel" hidden>
        <input type="search" class="form-control form-control-sm" placeholder="${escapar(T.buscar)}" autocomplete="off" aria-label="${escapar(T.buscar)}">
        <div class="fo-lista"></div>
        <div class="fo-pie"><span></span>
          <button type="button" class="btn btn-outline-secondary btn-sm" data-accion="limpiar">Limpiar</button>
          <button type="button" class="btn btn-primary btn-sm" data-accion="aplicar">Aplicar</button></div>
      </div>`;
    const boton = raiz.querySelector('.fo-btn'), panel = raiz.querySelector('.fo-panel');
    const buscar = raiz.querySelector('input'), lista = raiz.querySelector('.fo-lista'), cuenta = raiz.querySelector('.fo-pie span');

    const texto = v => v === SIN ? 'Sin operación' : v.startsWith('G:') ? `Todo ${nombreGrupo(v.slice(2))}` : v.slice(2);
    function pintarBoton() {
      const v = [...aplicada];
      boton.querySelector('span').textContent = !v.length ? T.todas : v.length === 1 ? texto(v[0]) : `${v.length} seleccionadas`;
      boton.title = v.length ? v.map(texto).join(', ') : T.titulo;
    }
    function casilla(valor, etiqueta, cantidad, clase, marcada, inactiva) {
      return `<label class="${clase}${inactiva ? ' inactivo' : ''}"><input type="checkbox" value="${escapar(valor)}"${marcada ? ' checked' : ''}${inactiva ? ' disabled' : ''}>
        ${escapar(etiqueta)}<span class="n">${nf.format(cantidad || 0)}</span></label>`;
    }
    function pintarLista() {
      const q = (buscar.value || '').trim().toUpperCase();
      lista.innerHTML = catalogo.map(g => {
        const valorGrupo = g.grupo === SIN ? SIN : `G:${g.grupo}`;
        const etiqueta = g.grupo === SIN ? 'Sin operación' : `Todo ${nombreGrupo(g.grupo)}`;
        const ops = (g.operadores || []).filter(o => !q || o.operador.toUpperCase().includes(q));
        if (q && !etiqueta.toUpperCase().includes(q) && !ops.length) return '';
        const marcado = edicion.has(valorGrupo);
        return `<div class="fo-grupo">${casilla(valorGrupo, etiqueta, g.llamadas, 'grupo', marcado, false)}
          ${ops.map(o => casilla(`O:${o.operador}`, o.operador, o.llamadas, 'operador', marcado || edicion.has(`O:${o.operador}`), marcado)).join('')}</div>`;
      }).join('') || `<div class="small text-muted p-2">${escapar(T.vacio)}</div>`;
      cuenta.textContent = edicion.size ? `${edicion.size} elegida(s)` : T.todas;
    }
    function abrir() {
      edicion = new Set(aplicada);
      buscar.value = '';
      pintarLista();
      panel.hidden = false;
      boton.setAttribute('aria-expanded', 'true');
      buscar.focus();
    }
    function cerrar() {
      panel.hidden = true;
      boton.setAttribute('aria-expanded', 'false');
    }

    boton.addEventListener('click', () => (panel.hidden ? abrir() : cerrar()));
    buscar.addEventListener('input', pintarLista);
    lista.addEventListener('change', ev => {
      const cb = ev.target;
      if (cb.checked) edicion.add(cb.value); else edicion.delete(cb.value);
      if (cb.checked && cb.value.startsWith('G:')) {  // al marcar un grupo, sus operadores sueltos sobran
        const g = catalogo.find(x => `G:${x.grupo}` === cb.value);
        (g ? g.operadores : []).forEach(o => edicion.delete(`O:${o.operador}`));
      }
      pintarLista();
    });
    raiz.querySelector('[data-accion="limpiar"]').addEventListener('click', () => { edicion.clear(); pintarLista(); });
    raiz.querySelector('[data-accion="aplicar"]').addEventListener('click', () => {
      const cambio = [...edicion].sort().join(',') !== [...aplicada].sort().join(',');
      aplicada = new Set(edicion);
      cerrar();
      pintarBoton();
      if (cambio && alAplicar) alAplicar();
    });
    document.addEventListener('click', ev => { if (!panel.hidden && !raiz.contains(ev.target)) cerrar(); });
    document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && !panel.hidden) cerrar(); });

    return {
      pintar(nuevo, valor) {
        catalogo = nuevo || [];
        aplicada = new Set(String(valor || '').split(',').filter(Boolean));
        pintarBoton();
        if (!panel.hidden) pintarLista();
      },
      valor: () => [...aplicada].join(','),
    };
  };
})();
