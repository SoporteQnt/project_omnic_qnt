// Lista de saludos del robot (issue #30) para Terminator: Enviar, Programar y Excel.
// Llena cada <select data-saludos> con los saludos activos y muestra el texto
// elegido en el [data-saludo-texto] que esté junto al select.
(function () {
  function textoJunto(select) {
    return select.parentElement.querySelector('[data-saludo-texto]');
  }

  function mostrarTexto(select) {
    const destino = textoJunto(select);
    if (!destino) return;
    const opcion = select.selectedOptions[0];
    const texto = opcion && opcion.dataset.texto;
    destino.textContent = texto
      ? `El robot dirá: "Nombre, ${texto}". Todos los clientes del cargue llevan este texto.`
      : '';
  }

  async function llenar() {
    const selects = document.querySelectorAll('select[data-saludos]');
    if (!selects.length) return;
    let saludos = [];
    try {
      const resp = await fetch('/api/saludos-robot?activos=1');
      const data = await resp.json();
      if (data.success) saludos = data.saludos;
    } catch (e) {
      console.log('⚠️ No se pudieron cargar los saludos:', e);
    }
    selects.forEach(select => {
      saludos.forEach(s => {
        const opcion = document.createElement('option');
        opcion.value = s.id;
        opcion.textContent = s.nombre;
        opcion.dataset.texto = s.texto;
        select.appendChild(opcion);
      });
      select.addEventListener('change', () => mostrarTexto(select));
      mostrarTexto(select);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', llenar);
  } else {
    llenar();
  }
})();
