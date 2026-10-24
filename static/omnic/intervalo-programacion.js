/* Recurrente "cada N minutos" (programaciones_intervalo.py), igual en SMS, Email, Robot y Marcador.
   Uso:
     const intervalo = IntervaloProgramacion(document.getElementById('miDiv'), document.getElementById('horaInicio'));
     intervalo.valores();   // {} = una vez al día; si no {cada_minutos, hora_fin, descanso_inicio, descanso_fin}
     intervalo.error();     // '' o el problema (mismas reglas que el servidor)
     intervalo.poner(prog); // para editar (campos de la API de Programaciones)
     intervalo.limpiar();
   Opciones: {accion: 'envía' | 'carga'} para los textos (Robot y Marcador cargan).
   Vueltas: de la hora de inicio a "Hasta las" cada N minutos, sin el descanso (extremos incluidos:
   descanso 12:00–14:00 cada 30 min → 11:30 y después 14:30). Horario de contacto: lunes a viernes
   07:00–19:00, sábado 08:00–15:00, domingos y festivos no corre. Cada vuelta va solo a los clientes
   que hoy no han recibido por esa programación (siempre; "Confirmo el reenvío" decide aparte si
   entran los que recibieron otros envíos del día). */
(function () {
  const INTERVALOS = [[30, 'Cada 30 minutos'], [60, 'Cada hora'], [120, 'Cada 2 horas']];
  const VENTANAS = { semana: [7 * 60, 19 * 60], sabado: [8 * 60, 15 * 60] };
  const aMin = t => { const m = /^(\d{1,2}):(\d{2})/.exec(t || ''); return m ? +m[1] * 60 + +m[2] : null; };
  const aHora = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;

  window.IntervaloProgramacion = function (raiz, horaInicioEl, opciones) {
    const accion = (opciones && opciones.accion) || 'envía';
    raiz.classList.add('pi');
    raiz.innerHTML = `
      <label class="pi-l">Frecuencia</label>
      <select class="form-control form-control-sm pi-cada">
        <option value="">Una vez al día</option>
        ${INTERVALOS.map(([v, t]) => `<option value="${v}">${t}</option>`).join('')}
      </select>
      <div class="pi-opc" hidden>
        <div class="pi-fila">
          <div><label class="pi-l">Hasta las</label><input type="time" class="form-control form-control-sm pi-fin" value="18:00"></div>
          <div><label class="pi-l">Descanso desde</label><input type="time" class="form-control form-control-sm pi-dini"></div>
          <div><label class="pi-l">Descanso hasta</label><input type="time" class="form-control form-control-sm pi-dfin"></div>
        </div>
        <div class="pi-nota">El descanso es opcional y sus extremos no tienen vuelta (12:00 a 14:00 → sigue a las 14:30).
          Cada vuelta vuelve a correr la consulta y ${accion} solo a los <b>clientes nuevos</b>: a quien ya le llegó hoy por esta programación no se le repite.</div>
        <div class="pi-vueltas"></div>
      </div>`;
    const cada = raiz.querySelector('.pi-cada'), opc = raiz.querySelector('.pi-opc');
    const fin = raiz.querySelector('.pi-fin'), dIni = raiz.querySelector('.pi-dini'), dFin = raiz.querySelector('.pi-dfin');
    const lista = raiz.querySelector('.pi-vueltas');

    function vueltas([abre, cierra]) {
      const n = +cada.value, ini = aMin(horaInicioEl && horaInicioEl.value), hasta = aMin(fin.value);
      const di = aMin(dIni.value), df = aMin(dFin.value), salida = [];
      if (!n || ini == null || hasta == null) return salida;
      for (let m = ini; m <= hasta; m += n) {
        if (di != null && df != null && m >= di && m <= df) continue;
        if (m >= abre && m < cierra) salida.push(m);
      }
      return salida;
    }
    function resumir(ms) {
      if (!ms.length) return 'ninguna';
      if (ms.length <= 8) return ms.map(aHora).join(', ');
      return `${ms.slice(0, 3).map(aHora).join(', ')} … ${ms.slice(-3).map(aHora).join(', ')}`;
    }
    function pintar() {
      opc.hidden = !cada.value;
      if (!cada.value) return;
      const problema = error();
      if (problema) { lista.innerHTML = `<span class="pi-error">${problema}</span>`; return; }
      const semana = vueltas(VENTANAS.semana), sabado = vueltas(VENTANAS.sabado);
      lista.innerHTML = `<b>${semana.length} vueltas</b> de lunes a viernes: ${resumir(semana)}.<br>
        Sábado: ${sabado.length ? `${sabado.length} vueltas (${resumir(sabado)})` : 'ninguna'}, hasta las 15:00. Domingos y festivos no ${accion}.`;
    }
    function error() {
      if (!cada.value) return '';
      const ini = aMin(horaInicioEl && horaInicioEl.value), hasta = aMin(fin.value);
      if (ini == null) return 'Elige la hora de inicio.';
      if (hasta == null) return 'Elige "Hasta las".';
      if (hasta <= ini) return '"Hasta las" debe ser después de la hora de inicio.';
      if (!!dIni.value !== !!dFin.value) return 'El descanso necesita las dos horas, o ninguna.';
      if (dIni.value && aMin(dFin.value) <= aMin(dIni.value)) return 'El descanso debe terminar después de empezar.';
      if (!vueltas([0, 24 * 60]).length) return 'Con ese horario y ese descanso no queda ninguna vuelta.';
      return '';
    }
    [cada, fin, dIni, dFin].forEach(el => el.addEventListener('input', pintar));
    cada.addEventListener('change', pintar);
    if (horaInicioEl) horaInicioEl.addEventListener('input', pintar);

    function valores() {
      if (!cada.value) return {};
      return { cada_minutos: +cada.value, hora_fin: fin.value, descanso_inicio: dIni.value || null,
               descanso_fin: dFin.value || null };
    }
    function poner(p) {
      p = p || {};
      cada.value = p.cada_minutos ? String(p.cada_minutos) : '';
      fin.value = p.hora_fin || '18:00';
      dIni.value = p.descanso_inicio || '';
      dFin.value = p.descanso_fin || '';
      pintar();
    }
    pintar();
    return { valores, error, poner, limpiar: () => poner({}), pintar };
  };
})();
