/**
 * Bitácora de campañas EstaQ — Apps Script de la hoja «Bitácora campañas EstaQ» (bcrodriguez 14/12/2026;
 * jtortiz 14/12/2026: más fácil de usar, que abra en el día de hoy, Contactos, Descripción, Hipótesis y Quién).
 *
 * Omnic (bitacora_sheets.py) deja cada 2 horas las campañas del día en BigQuery
 * (Temporal.Omnic_Bitacora_Campanas). Este script corre con el usuario de QNT dueño de la hoja,
 * lee los últimos 3 días y actualiza la pestaña «Bitácora» por Fecha + ID EstaQ:
 *   - fila que ya existe: cambian las columnas automáticas (grises);
 *   - Descripción e Hipótesis solo se llenan si están vacías (lo escrito a mano manda);
 *   - campaña nueva: se agrega abajo.
 * Nunca toca Audio, Resultado vs su tipo, Nota ni Decisión (amarillas: se llenan a mano).
 *
 * Al abrir la hoja se ven solo las campañas de HOY (lunes → las del lunes; martes → las del martes).
 * Menú «Bitácora»: ver hoy, ayer, otra fecha o todo; actualizar ahora; preparar la hoja.
 *
 * Instalar o actualizar (una vez): Extensiones › Apps Script › reemplazar todo por este archivo ›
 * Servicios (+) › BigQuery API › Agregar › Guardar › correr instalar() y aceptar los permisos.
 * instalar() solo deja la actualización cada 2 horas: no cambia colores, columnas ni formato de la hoja
 * (jtortiz 15/12/2026: «déjala como antes, sin los colores ni las columnas»). prepararHoja() sigue
 * disponible para correrla a mano desde el editor si algún día se quiere ese formato.
 */
const PROYECTO = 'capable-arbor-209819';
const TABLA = '`capable-arbor-209819.Temporal.Omnic_Bitacora_Campanas`';
const PESTANA = 'Bitácora';
const DIAS_ATRAS = 3;
const ZONA = 'America/Bogota';
const AVISO_PROTECCION = 'Automática: la llena Omnic cada 2 horas';

// [encabezado, otros nombres que puede tener (sin tildes, minúsculas), columna de BigQuery, clase]
// clase: auto = la llena Omnic siempre · vacia = Omnic solo si está vacía · mano = nunca la toca.
const COLUMNAS = [
  ['Fecha', [], 'fecha', 'auto'],
  ['Día', ['dia'], 'dia', 'auto'],
  ['ID EstaQ', ['id', 'id estaq'], 'id_estaq', 'auto'],
  ['Campaña', ['campana'], 'campana', 'auto'],
  ['Operación', ['operacion'], 'operacion', 'auto'],
  ['Objetivo', [], 'objetivo', 'auto'],
  ['Tipo IVR', ['tipo'], 'tipo', 'auto'],
  ['Audio', [], '', 'mano'],
  ['Base / segmento', ['base', 'base/segmento'], 'base', 'auto'],
  ['Hora inicio', [], 'hora_inicio', 'auto'],
  ['Hora fin', [], 'hora_fin', 'auto'],
  ['Cargados', [], 'cargados', 'auto'],
  ['Contestó', [], 'contesto', 'auto'],
  ['% contestó', [], 'pct_contesto', 'auto'],
  ['Positivos', [], 'positivos', 'auto'],
  ['% positivos', [], 'pct_positivos', 'auto'],
  ['Acuerdos', [], 'acuerdos', 'auto'],
  ['Contactos', [], 'contactos', 'auto'],
  ['Quién', [], 'quien', 'auto'],
  ['Descripción', ['carasteristicas', 'caracteristicas'], 'descripcion', 'vacia'],
  ['Hipótesis', ['hipotesis (antes de lanzar)'], 'hipotesis', 'vacia'],
  ['Resultado vs su tipo', ['resultado'], '', 'mano'],
  ['Nota: qué aprendí', ['nota'], '', 'mano'],
  ['Decisión', [], '', 'mano'],
];
const NUMEROS = ['cargados', 'contesto', 'pct_contesto', 'positivos', 'pct_positivos', 'acuerdos', 'contactos'];
const OPERACION = {JURIDICO: 'JUD', RBK: 'RBK', MANTENIMIENTO: 'MANT', DIGITAL: 'DIG', SATELITES: 'SAT'};
const TIPO = {'Audio': 'IVR audio', 'Doble vía': 'Doble vía', 'Triple vía': 'Triple vía', 'Predictivo': 'Predictivo'};
const ANCHOS = {'Campaña': 260, 'Base / segmento': 260, 'Descripción': 280, 'Hipótesis': 380, 'Nota: qué aprendí': 240};

// ─── Instalación y menú ─────────────────────────────────────────────────────

function instalar() {
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'actualizar')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('actualizar').timeBased().everyHours(2).create();
  actualizar();
}

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Bitácora')
    .addItem('Ver hoy', 'verHoy')
    .addItem('Ver ayer', 'verAyer')
    .addItem('Ver otra fecha…', 'verFecha')
    .addItem('Ver todo', 'verTodo')
    .addSeparator()
    .addItem('Actualizar ahora', 'actualizar')
    .addToUi();
  try { verHoy(); } catch (e) { /* solo lectura: se ve sin filtro */ }
}

function verHoy() { verDia_(hoyTxt_(0)); }
function verAyer() { verDia_(hoyTxt_(-1)); }
function verTodo() {
  const hoja = hoja_();
  SpreadsheetApp.getActive().setActiveSheet(hoja);
  const f = filtro_(hoja), c = columnas_(hoja);
  if (f && c['Fecha'] !== undefined) f.removeColumnFilterCriteria(c['Fecha'] + 1);
}
function verFecha() {
  const ui = SpreadsheetApp.getUi();
  const r = ui.prompt('Ver otra fecha', 'Escribe la fecha (DD/MM/AAAA):', ui.ButtonSet.OK_CANCEL);
  if (r.getSelectedButton() !== ui.Button.OK) return;
  const m = String(r.getResponseText()).trim().match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  if (!m) { ui.alert('Escribe la fecha como 14/12/2026.'); return; }
  verDia_(`${m[3]}-${('0' + m[2]).slice(-2)}-${('0' + m[1]).slice(-2)}`);
}

// Deja visibles solo las campañas del día (AAAA-MM-DD, hora Colombia).
function verDia_(dia) {
  const ss = SpreadsheetApp.getActive(), hoja = hoja_();
  ss.setActiveSheet(hoja);
  const c = columnas_(hoja);
  if (c['Fecha'] === undefined) return;
  const f = filtro_(hoja);
  const fecha = Utilities.parseDate(dia, ss.getSpreadsheetTimeZone(), 'yyyy-MM-dd');
  f.setColumnFilterCriteria(c['Fecha'] + 1, SpreadsheetApp.newFilterCriteria().whenDateEqualTo(fecha).build());
  hoja.setActiveSelection('A1');
  const hay = hoja.getRange(2, c['Fecha'] + 1, Math.max(hoja.getLastRow() - 1, 1), 1).getValues()
    .some(v => claveFecha_(v[0], ss.getSpreadsheetTimeZone()) === dia);
  const dm = dia.slice(8, 10) + '/' + dia.slice(5, 7);
  ss.toast(hay ? `Campañas del ${dm}. Menú Bitácora › Ver todo para quitar el filtro.`
               : `Todavía no hay campañas del ${dm} (llegan cada 2 horas). Menú Bitácora › Ver ayer o Ver todo.`, 'Bitácora', 8);
}

// ─── Actualización desde BigQuery ───────────────────────────────────────────

function leerBigQuery_() {
  const sql = `SELECT * EXCEPT(actualizado), FORMAT_DATETIME('%d/%m %H:%M', actualizado) AS actualizado
               FROM ${TABLA}
               WHERE fecha >= DATE_SUB(CURRENT_DATE('${ZONA}'), INTERVAL ${DIAS_ATRAS} DAY)
               ORDER BY fecha, id_estaq`;
  let r = BigQuery.Jobs.query({query: sql, useLegacySql: false, timeoutMs: 60000}, PROYECTO);
  const job = r.jobReference.jobId;
  while (!r.jobComplete) {
    Utilities.sleep(1000);
    r = BigQuery.Jobs.getQueryResults(PROYECTO, job);
  }
  const campos = r.schema.fields.map(f => f.name);
  let filas = r.rows || [];
  let token = r.pageToken;
  while (token) {
    const p = BigQuery.Jobs.getQueryResults(PROYECTO, job, {pageToken: token});
    filas = filas.concat(p.rows || []);
    token = p.pageToken;
  }
  return filas.map(row => {
    const o = {};
    row.f.forEach((c, i) => { o[campos[i]] = c.v; });
    return o;
  });
}

function objetivo_(t) {
  t = String(t || '').toLowerCase();
  if (/venta|caido|caído|recuper/.test(t)) return 'VENTA';
  if (/loc/.test(t) && !/localizado\b/.test(t)) return 'LOC';
  if (/contact|perdid|sin_contacto|recaudo|cont/.test(t)) return 'CONT';
  return '';
}

function valor_(k, o, zona) {
  const v = o[k];
  if (v === null || v === undefined) return '';
  // La fecha va a la medianoche en la zona de la HOJA (antes se escribía la de Bogotá y una hoja en
  // otra zona la mostraba el día anterior: el lunes 14 salía 2026-12-13).
  if (k === 'fecha') return Utilities.parseDate(String(v), zona, 'yyyy-MM-dd');
  if (k === 'operacion') return OPERACION[v] || (v ? 'OTRA' : '');
  if (k === 'tipo') return TIPO[v] || v;
  if (k === 'objetivo') return objetivo_(v);
  if (k === 'base') return [o.objetivo, v].filter(String).join(' · ');
  if (NUMEROS.indexOf(k) >= 0) return Number(v);
  return v;
}

function actualizar() {
  const lock = LockService.getDocumentLock();
  if (!lock.tryLock(60000)) return;
  try {
    const ss = SpreadsheetApp.getActive(), zona = ss.getSpreadsheetTimeZone();
    const hoja = hoja_();
    if (hoja.getLastRow() === 0) prepararHoja();
    const col = columnas_(hoja);
    const ancho = hoja.getLastColumn();
    const cF = col['Fecha'], cId = col['ID EstaQ'];
    const alto = Math.max(hoja.getMaxRows() - 1, 1);
    const llaves = hoja.getRange(2, 1, alto, ancho).getValues().map(f => [f[cF], f[cId]]);
    const donde = {};
    let libre = 0;   // primera fila de datos sin Fecha ni ID
    llaves.forEach((k, i) => {
      if (k[0] === '' && k[1] === '') return;
      donde[claveFecha_(k[0], zona) + '|' + String(k[1]).trim()] = i;
      libre = i + 1;
    });

    const filas = leerBigQuery_();
    let nuevas = 0, cambiadas = 0;
    const fila = {};
    filas.forEach(o => {
      const clave = o.fecha + '|' + o.id_estaq;
      if (donde[clave] === undefined) { donde[clave] = libre++; nuevas++; } else cambiadas++;
      fila[clave] = donde[clave];
    });
    const usadas = Math.max(libre, 1);
    if (usadas + 1 > hoja.getMaxRows()) hoja.insertRowsAfter(hoja.getMaxRows(), usadas + 50 - hoja.getMaxRows());
    // Una escritura por columna (las de mano no se tocan; Descripción e Hipótesis solo si están vacías).
    COLUMNAS.forEach(([h, , k, clase]) => {
      if (!k || clase === 'mano' || col[h] === undefined) return;
      const rango = hoja.getRange(2, col[h] + 1, usadas, 1);
      const vals = rango.getValues();
      let cambio = false;
      filas.forEach(o => {
        const i = fila[o.fecha + '|' + o.id_estaq], nuevo = valor_(k, o, zona);
        if (clase === 'vacia' && (String(vals[i][0]).trim() || nuevo === '')) return;
        vals[i][0] = nuevo;
        cambio = true;
      });
      if (cambio) rango.setValues(vals);
    });
    renovarFiltro_(hoja);
    Logger.log('BigQuery: ' + filas.length + ' campañas · nuevas ' + nuevas + ' · actualizadas ' + cambiadas);
  } finally {
    lock.releaseLock();
  }
}

// ─── Preparar la hoja (se puede repetir sin daño) ────────────────────────────

function prepararHoja() {
  const ss = SpreadsheetApp.getActive();
  ss.setSpreadsheetTimeZone(ZONA);
  const hoja = ss.getSheetByName(PESTANA) || ss.insertSheet(PESTANA);
  if (hoja.getLastRow() === 0) hoja.getRange(1, 1, 1, COLUMNAS.length).setValues([COLUMNAS.map(c => c[0])]);

  // 1. Encabezados con su nombre correcto y las columnas que falten (Contactos va después de Acuerdos).
  let col = columnas_(hoja);
  Object.keys(col).forEach(h => hoja.getRange(1, col[h] + 1).setValue(h));
  COLUMNAS.forEach(([h], j) => {
    col = columnas_(hoja);
    if (col[h] !== undefined) return;
    // Después de la más a la derecha de las que van antes (Contactos tras Acuerdos; Decisión al final).
    const previas = COLUMNAS.slice(0, j).map(c => col[c[0]]).filter(x => x !== undefined);
    const despues = previas.length ? Math.max.apply(null, previas) + 1 : hoja.getLastColumn();
    hoja.insertColumnAfter(Math.max(despues, 1));
    hoja.getRange(1, despues + 1).setValue(h);
  });
  col = columnas_(hoja);
  const filas = Math.max(hoja.getMaxRows() - 1, 1);

  // 2. Colores: gris = automática (avisa si alguien la edita) · amarillo = se llena a mano.
  hoja.setFrozenRows(1);
  hoja.setFrozenColumns(Math.min(4, hoja.getLastColumn()));
  hoja.getRange(1, 1, 1, hoja.getLastColumn()).setFontWeight('bold').setFontColor('#ffffff')
    .setBackground('#1F2D4D').setVerticalAlignment('middle').setWrap(true);
  hoja.setRowHeight(1, 36);
  hoja.getProtections(SpreadsheetApp.ProtectionType.RANGE)
    .filter(p => p.getDescription() === AVISO_PROTECCION).forEach(p => p.remove());
  COLUMNAS.forEach(([h, , , clase]) => {
    if (col[h] === undefined) return;
    const c = col[h] + 1, datos = hoja.getRange(2, c, filas, 1);
    if (clase === 'auto') {
      hoja.getRange(1, c).setBackground('#475467');
      datos.setBackground(null).setFontColor('#344054');
      datos.protect().setDescription(AVISO_PROTECCION).setWarningOnly(true);
    } else {
      hoja.getRange(1, c).setBackground('#B54708');
      datos.setBackground('#FFFAEB').setFontColor('#101828');
    }
    if (ANCHOS[h]) { hoja.setColumnWidth(c, ANCHOS[h]); datos.setWrap(true).setVerticalAlignment('top'); }
  });

  // 3. Formatos.
  const formato = {'Fecha': 'dd/mm/yyyy', 'Hora inicio': 'h:mm', 'Hora fin': 'h:mm', 'Cargados': '#,##0', 'Contestó': '#,##0',
                   'Positivos': '#,##0', 'Acuerdos': '#,##0', 'Contactos': '#,##0', '% contestó': '0.0%', '% positivos': '0.0%'};
  Object.keys(formato).forEach(h => { if (col[h] !== undefined) hoja.getRange(2, col[h] + 1, filas, 1).setNumberFormat(formato[h]); });

  // 4. Cada día con su franja (un día gris, el siguiente blanco): se ve dónde empieza y termina.
  const letra = columnaLetra_(col['Fecha'] + 1);
  const todo = hoja.getRange(2, 1, filas, hoja.getLastColumn());
  const formula = `=ISODD(INT($${letra}2))`;
  const reglas = hoja.getConditionalFormatRules().filter(r => {
    const b = r.getBooleanCondition();
    return !(b && b.getCriteriaType() === SpreadsheetApp.BooleanCriteria.CUSTOM_FORMULA && String(b.getCriteriaValues()[0]).indexOf('ISODD(INT(') >= 0);
  });
  reglas.push(SpreadsheetApp.newConditionalFormatRule().whenFormulaSatisfied(formula).setBackground('#EEF2F6').setRanges([todo]).build());
  hoja.setConditionalFormatRules(reglas);

  // 5. Listas desplegables.
  const listas = ss.getSheetByName('Listas');
  const lista = (h, valores) => { if (col[h] !== undefined) hoja.getRange(2, col[h] + 1, filas, 1).setDataValidation(
    SpreadsheetApp.newDataValidation().requireValueInList(valores, true).setAllowInvalid(true).build()); };
  lista('Quién', ['Analítica', 'Comercial']);
  const deListas = titulo => {
    if (!listas) return [];
    const enc = listas.getRange(1, 1, 1, listas.getLastColumn()).getValues()[0].map(norm_);
    const j = enc.indexOf(norm_(titulo));
    return j < 0 ? [] : listas.getRange(2, j + 1, Math.max(listas.getLastRow() - 1, 1), 1).getValues().map(v => String(v[0]).trim()).filter(String);
  };
  const res = deListas('Resultado'), dec = deListas('Decisión');
  lista('Resultado vs su tipo', res.length ? res : ['Mejor que su tipo', 'Igual a su tipo', 'Peor que su tipo']);
  lista('Decisión', dec.length ? dec : ['Repetir igual', 'Repetir con cambio', 'Apagar', 'Pendiente']);

  renovarFiltro_(hoja);
  escribirInstrucciones_(ss);
}

function escribirInstrucciones_(ss) {
  const h = ss.getSheetByName('Cómo llenarla');
  if (!h) return;
  const lineas = [
    ['Cómo usar la bitácora de campañas EstaQ'], [''],
    ['1. Al abrirla ves solo las campañas de HOY. Menú «Bitácora»: Ver ayer, Ver otra fecha o Ver todo.'],
    ['2. Una fila por campaña por día. Las llena Omnic cada 2 horas (de 8 a 18 y al cierre, 19:10); «Actualizar ahora» en el menú.'],
    ['3. Columnas GRISES: las llena Omnic (Fecha, campaña, operación, tipo, base, horas, cargados, contestó, positivos, acuerdos, contactos, Quién). No las edites: avisa si lo intentas.'],
    ['4. Descripción: escríbela en Omnic › Marcador › Enviar, bloque «Para la Bitácora», al cargar o programar la campaña. Llega sola. Si viene del Ciclo de cliente sale la de la tarea.'],
    ['5. Hipótesis: la pone Omnic con el promedio de las veces anteriores con la misma consulta, tarea o nombre (o su misma operación, tipo y etapa) en los últimos 30 días. Puedes cambiarla: lo escrito a mano no se pisa.'],
    ['6. Quién: Analítica si la subió Juliana o Brayan (o se cargó desde Omnic); Comercial si no. Las de localización (LOCALIZACIÓN, LOC, ILOC, IVR MUDO) siempre son de Comercial.'],
    ['7. Columnas AMARILLAS (a mano, al cerrar el día o al siguiente): Audio, Resultado vs su tipo, Nota: qué aprendí y Decisión.'],
    ['8. Positivos: en IVR, los que marcaron una opción; en predictivo, los que pasaron a un asesor. Acuerdos: los creados ese día; Contactos: con las reglas de Omnic (En vivo y Tablero).'],
    ['9. Las listas (operación, resultado, decisión) salen de la pestaña Listas: si falta una opción, agrégala ahí.'],
  ];
  h.getRange(1, 1, Math.max(h.getLastRow(), lineas.length), 1).clearContent();
  h.getRange(1, 1, lineas.length, 1).setValues(lineas).setWrap(false);
  h.getRange(1, 1).setFontWeight('bold').setFontSize(14);
}

// ─── Ayudas ─────────────────────────────────────────────────────────────────

function hoja_() {
  const ss = SpreadsheetApp.getActive();
  return ss.getSheetByName(PESTANA) || ss.insertSheet(PESTANA);
}

function norm_(h) {
  return String(h || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/\s+/g, ' ').trim();
}

// {encabezado correcto: índice de columna (0 = A)}, también si en la hoja está escrito distinto.
function columnas_(hoja) {
  const ancho = Math.max(hoja.getLastColumn(), 1);
  const enc = hoja.getRange(1, 1, 1, ancho).getValues()[0].map(norm_);
  const col = {};
  COLUMNAS.forEach(([h, otros]) => {
    const nombres = [norm_(h)].concat(otros.map(norm_));
    const i = enc.findIndex(e => nombres.indexOf(e) >= 0);
    if (i >= 0) col[h] = i;
  });
  return col;
}

// AAAA-MM-DD de una celda de fecha. Las escritas antes a las 21:00 del día anterior (el error de zona)
// cuentan como del día siguiente: se suman 12 horas antes de leer el día.
function claveFecha_(v, zona) {
  if (v instanceof Date) return Utilities.formatDate(new Date(v.getTime() + 12 * 3600 * 1000), zona, 'yyyy-MM-dd');
  const s = String(v || '').trim(), m = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  return m ? `${m[3]}-${('0' + m[2]).slice(-2)}-${('0' + m[1]).slice(-2)}` : s;
}

function hoyTxt_(dias) {
  return Utilities.formatDate(new Date(Date.now() + dias * 86400000), ZONA, 'yyyy-MM-dd');
}

function columnaLetra_(n) {
  let s = '';
  while (n > 0) { const r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); }
  return s;
}

function filtro_(hoja) {
  return hoja.getFilter() || renovarFiltro_(hoja);
}

// El filtro cubre todas las filas con datos (las nuevas quedan dentro) y conserva el día elegido.
function renovarFiltro_(hoja) {
  const ultimaFila = Math.max(hoja.getLastRow(), 2), ancho = hoja.getLastColumn();
  const viejo = hoja.getFilter();
  const criterios = {};
  if (viejo) {
    const r = viejo.getRange();
    for (let c = r.getColumn(); c < r.getColumn() + r.getNumColumns(); c++) {
      const k = viejo.getColumnFilterCriteria(c);
      if (k) criterios[c] = k;
    }
    if (r.getLastRow() >= ultimaFila && r.getNumColumns() === ancho) return viejo;
    viejo.remove();
  }
  const f = hoja.getRange(1, 1, ultimaFila, ancho).createFilter();
  Object.keys(criterios).forEach(c => { if (+c <= ancho) f.setColumnFilterCriteria(+c, criterios[c]); });
  return f;
}
