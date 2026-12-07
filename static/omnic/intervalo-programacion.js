/* Recurrente "cada N minutos" (programaciones_intervalo.py), igual en SMS, Email, Robot y Marcador.
   Uso:
     const intervalo = IntervaloProgramacion(document.getElementById('miDiv'), document.getElementById('horaInicio'));
     intervalo.valores();   // {} = una vez al día; si no {cada_minutos, hora_fin, descanso_inicio, descanso_fin}
     intervalo.error();     // '' o el problema (mismas reglas que el servidor)
     intervalo.poner(prog); // para editar (campos de la API de Programaciones)
     intervalo.limpiar();
   Opciones: {accion: 'envía' | 'carga'} para los textos (Robot y Marcador cargan);
     {horasFijas: true} agrega «A horas fijas…» (solo Marcador): las vueltas son las horas que se
     escriben (09:30, 13:30…) y valores() da {cada_minutos: 'horas', horas_vueltas: '09:30,13:30'}.
     La hora de inicio de la pantalla se pone sola en la primera de esas horas.
   Vueltas: de la hora de inicio a "Hasta las" cada N minutos, sin el descanso (extremos incluidos:
   descanso 12:00–14:00 cada 30 min → 11:30 y después 14:30). Horario de contacto: lunes a viernes
   07:00–19:00, sábado 08:00–15:00, domingos y festivos no corre. Cada vuelta va solo a los clientes
   que hoy no han recibido por esa programación (siempre; "Confirmo el reenvío" decide aparte si
   entran los que recibieron otros envíos del día). */
(function () {
  const INTERVALOS = [[30, 'Cada 30 minutos'], [60, 'Cada hora'], [120, 'Cada 2 horas']];
  const HORAS = 'horas', HORAS_FIJAS = 1, MAX_HORAS = 12;   // = programaciones_intervalo.HORAS_FIJAS / MAX_HORAS_FIJAS
  const VENTANAS = { semana: [7 * 60, 19 * 60], sabado: [8 * 60, 15 * 60] };
  const aMin = t => { const m = /^(\d{1,2}):(\d{2})/.exec(t || ''); return m ? +m[1] * 60 + +m[2] : null; };
  const aHora = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`;

  window.IntervaloProgramacion = function (raiz, horaInicioEl, opciones) {
    const accion = (opciones && opciones.accion) || 'envía';
    const conHorasFijas = !!(opciones && opciones.horasFijas);
    raiz.classList.add('pi');
    raiz.innerHTML = `
      <label class="pi-l">Frecuencia</label>
      <select class="form-control form-control-sm pi-cada">
        <option value="">Una vez al día</option>
        ${INTERVALOS.map(([v, t]) => `<option value="${v}">${t}</option>`).join('')}
        ${conHorasFijas ? `<option value="${HORAS}">A horas fijas…</option>` : ''}
      </select>
      <div class="pi-opc" hidden>
        <div class="pi-fila pi-solo-intervalo">
          <div><label class="pi-l">Hasta las</label><input type="time" class="form-control form-control-sm pi-fin" value="18:00"></div>
          <div><label class="pi-l">Descanso desde</label><input type="time" class="form-control form-control-sm pi-dini"></div>
          <div><label class="pi-l">Descanso hasta</label><input type="time" class="form-control form-control-sm pi-dfin"></div>
        </div>
        <div class="pi-horas" hidden>
          <label class="pi-l">Horas de las vueltas</label>
          <div class="pi-horas-lista"></div>
          <button type="button" class="btn btn-outline-secondary btn-sm pi-agregar"><i class="fas fa-plus"></i> Agregar hora</button>
        </div>
        <div class="pi-nota pi-solo-intervalo">El descanso es opcional y sus extremos no tienen vuelta (12:00 a 14:00 → sigue a las 14:30).
          Cada vuelta vuelve a correr la consulta y ${accion} solo a los <b>clientes nuevos</b>: a quien ya le llegó hoy por esta programación no se le repite.</div>
        <div class="pi-nota pi-solo-horas" hidden>Una sola programación: la primera hora del día crea la campaña y las siguientes
          vuelven a correr la consulta y le ${accion === 'carga' ? 'cargan' : 'envían'} solo a los <b>clientes nuevos</b> (a quien ya le llegó hoy por esta programación no se le repite).
          La hora de inicio de arriba queda en la primera.</div>
        <div class="pi-vueltas"></div>
      </div>`;
    const cada = raiz.querySelector('.pi-cada'), opc = raiz.querySelector('.pi-opc');
    const fin = raiz.querySelector('.pi-fin'), dIni = raiz.querySelector('.pi-dini'), dFin = raiz.querySelector('.pi-dfin');
    const lista = raiz.querySelector('.pi-vueltas');
    const cajaHoras = raiz.querySelector('.pi-horas'), listaHoras = raiz.querySelector('.pi-horas-lista');
    const esHoras = () => cada.value === HORAS;

    // ── A horas fijas ──
    function inputsHoras() { return [...listaHoras.querySelectorAll('input[type="time"]')]; }
    function horasElegidas() {
      const ms = inputsHoras().map(i => aMin(i.value)).filter(m => m != null);
      return [...new Set(ms)].sort((a, b) => a - b);
    }
    function agregarHora(valor) {
      if (inputsHoras().length >= MAX_HORAS) return;
      const fila = document.createElement('div');
      fila.className = 'pi-hora';
      fila.innerHTML = `<input type="time" class="form-control form-control-sm" aria-label="Hora de la vuelta">
        <button type="button" class="btn btn-link btn-sm pi-quitar" aria-label="Quitar esta hora" title="Quitar"><i class="fas fa-times"></i></button>`;
      fila.querySelector('input').value = valor || '';
      fila.querySelector('.pi-quitar').addEventListener('click', () => { fila.remove(); cambioHoras(); });
      fila.querySelector('input').addEventListener('input', cambioHoras);
      fila.querySelector('input').addEventListener('change', cambioHoras);
      listaHoras.appendChild(fila);
    }
    function ponerHoras(texto) {
      listaHoras.innerHTML = '';
      const horas = String(texto || '').split(/[,;\s]+/).filter(h => aMin(h) != null);
      (horas.length ? horas : [(horaInicioEl && horaInicioEl.value) || '09:30', '']).forEach(agregarHora);
    }
    // La hora de inicio de la pantalla sigue a la primera hora fija (la valida el formulario y el servidor).
    function cambioHoras() {
      const ms = horasElegidas();
      if (horaInicioEl && ms.length && horaInicioEl.value !== aHora(ms[0])) {
        horaInicioEl.value = aHora(ms[0]);
        horaInicioEl.dispatchEvent(new Event('input', { bubbles: true }));
      }
      pintar();
    }
    raiz.querySelector('.pi-agregar').addEventListener('click', () => { agregarHora(''); pintar(); });

    function vueltas([abre, cierra]) {
      if (esHoras()) return horasElegidas().filter(m => m >= abre && m < cierra);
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
      cajaHoras.hidden = !esHoras();
      raiz.querySelectorAll('.pi-solo-intervalo').forEach(el => { el.hidden = esHoras(); });
      raiz.querySelectorAll('.pi-solo-horas').forEach(el => { el.hidden = !esHoras(); });
      raiz.querySelector('.pi-agregar').disabled = inputsHoras().length >= MAX_HORAS;
      if (!cada.value) return;
      const problema = error();
      if (problema) { lista.innerHTML = `<span class="pi-error">${problema}</span>`; return; }
      const semana = vueltas(VENTANAS.semana), sabado = vueltas(VENTANAS.sabado);
      const fuera = esHoras() ? horasElegidas().filter(m => m < VENTANAS.semana[0] || m >= VENTANAS.semana[1]) : [];
      lista.innerHTML = `<b>${semana.length} vuelta${semana.length === 1 ? '' : 's'}</b> de lunes a viernes: ${resumir(semana)}.<br>
        Sábado: ${sabado.length ? `${sabado.length} vuelta${sabado.length === 1 ? '' : 's'} (${resumir(sabado)})` : 'ninguna'}, hasta las 15:00. Domingos y festivos no ${accion}.`
        + (fuera.length ? `<br><span class="pi-error">${resumir(fuera)} queda fuera del horario de contacto (07:00–19:00): no corre.</span>` : '');
    }
    function error() {
      if (!cada.value) return '';
      if (esHoras()) {
        if (!horasElegidas().length) return 'Agrega al menos una hora.';
        if (!vueltas(VENTANAS.semana).length && !vueltas(VENTANAS.sabado).length) return 'Ninguna de esas horas está en el horario de contacto (07:00–19:00).';
        return '';
      }
      const ini = aMin(horaInicioEl && horaInicioEl.value), hasta = aMin(fin.value);
      if (ini == null) return 'Elige la hora de inicio.';
      if (hasta == null) return 'Elige "Hasta las".';
      if (hasta <= ini) return '"Hasta las" debe ser después de la hora de inicio.';
      if (!!dIni.value !== !!dFin.value) return 'El descanso necesita las dos horas, o ninguna.';
      if (dIni.value && aMin(dFin.value) <= aMin(dIni.value)) return 'El descanso debe terminar después de empezar.';
      if (!vueltas([0, 24 * 60]).length) return 'Con ese horario y ese descanso no queda ninguna vuelta.';
      return '';
    }
    [fin, dIni, dFin].forEach(el => el.addEventListener('input', pintar));
    cada.addEventListener('input', pintar);
    cada.addEventListener('change', () => {
      if (esHoras() && !inputsHoras().length) { ponerHoras(''); cambioHoras(); return; }
      pintar();
    });
    if (horaInicioEl) horaInicioEl.addEventListener('input', () => { if (!esHoras()) pintar(); });

    function valores() {
      if (!cada.value) return {};
      if (esHoras()) return { cada_minutos: HORAS, horas_vueltas: horasElegidas().map(aHora).join(',') };
      return { cada_minutos: +cada.value, hora_fin: fin.value, descanso_inicio: dIni.value || null,
               descanso_fin: dFin.value || null };
    }
    function poner(p) {
      p = p || {};
      const fijas = conHorasFijas && Number(p.cada_minutos) === HORAS_FIJAS;
      cada.value = fijas ? HORAS : (p.cada_minutos ? String(p.cada_minutos) : '');
      fin.value = (!fijas && p.hora_fin) || '18:00';
      dIni.value = (!fijas && p.descanso_inicio) || '';
      dFin.value = (!fijas && p.descanso_fin) || '';
      listaHoras.innerHTML = '';
      if (fijas) ponerHoras(p.horas_vueltas);
      pintar();
    }
    pintar();
    return { valores, error, poner, limpiar: () => poner({}), pintar };
  };
})();
