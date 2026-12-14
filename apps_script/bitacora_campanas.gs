/**
 * Bitácora de campañas EstaQ — Apps Script de la hoja «Bitácora campañas EstaQ» (bcrodriguez 14/12/2026).
 *
 * Omnic (bitacora_sheets.py) deja cada 2 horas las campañas del día en BigQuery
 * (Temporal.Omnic_Bitacora_Campanas). Este script corre con el usuario de QNT dueño de la hoja,
 * lee los últimos 3 días y actualiza la pestaña «Bitácora» por Fecha + ID EstaQ:
 *   - fila que ya existe: solo cambian las columnas automáticas;
 *   - campaña nueva: se agrega abajo.
 * Nunca toca Audio, Hipótesis, Resultado vs su tipo, Nota, Decisión ni Quién.
 *
 * Instalar (una vez): Extensiones › Apps Script › pegar este archivo › Servicios (+) › BigQuery API ›
 * Agregar › correr instalar() y aceptar los permisos. Queda corriendo cada 2 horas.
 */
const PROYECTO = 'capable-arbor-209819';
const TABLA = '`capable-arbor-209819.Temporal.Omnic_Bitacora_Campanas`';
const PESTANA = 'Bitácora';
const DIAS_ATRAS = 3;
const ENCABEZADOS = ['Fecha', 'Día', 'ID EstaQ', 'Campaña', 'Operación', 'Objetivo', 'Tipo IVR', 'Audio',
  'Base / segmento', 'Hora inicio', 'Hora fin', 'Cargados', 'Contestó', '% contestó',
  'Positivos', '% positivos', 'Acuerdos',
  'Hipótesis (antes de lanzar)', 'Resultado vs su tipo', 'Nota: qué aprendí', 'Decisión', 'Quién'];
// columna de BigQuery → encabezado de la hoja (solo las automáticas)
const CAMPOS = {fecha: 'Fecha', dia: 'Día', id_estaq: 'ID EstaQ', campana: 'Campaña', operacion: 'Operación',
  objetivo: 'Objetivo', tipo: 'Tipo IVR', base: 'Base / segmento', hora_inicio: 'Hora inicio',
  hora_fin: 'Hora fin', cargados: 'Cargados', contesto: 'Contestó',
  pct_contesto: '% contestó', positivos: 'Positivos', pct_positivos: '% positivos', acuerdos: 'Acuerdos'};
const NUMEROS = ['cargados', 'contesto', 'pct_contesto', 'positivos', 'pct_positivos', 'acuerdos'];

function instalar() {
  ScriptApp.getProjectTriggers()
    .filter(t => t.getHandlerFunction() === 'actualizar')
    .forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('actualizar').timeBased().everyHours(2).create();
  actualizar();
}

function leerBigQuery_() {
  const sql = `SELECT * EXCEPT(actualizado), FORMAT_DATETIME('%d/%m %H:%M', actualizado) AS actualizado
               FROM ${TABLA}
               WHERE fecha >= DATE_SUB(CURRENT_DATE('America/Bogota'), INTERVAL ${DIAS_ATRAS} DAY)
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

// La hoja trae su plantilla: Día, % contestó y % positivos son fórmulas suyas (no se tocan)
// y las listas usan códigos cortos (pestaña Listas). Aquí se traduce a esos códigos.
const CALCULADAS = ['Día', '% contestó', '% positivos'];
const OPERACION = {JURIDICO: 'JUD', RBK: 'RBK', MANTENIMIENTO: 'MANT', DIGITAL: 'DIG', SATELITES: 'SAT'};
const TIPO = {'Audio': 'IVR audio', 'Doble vía': 'Doble vía', 'Triple vía': 'Triple vía', 'Predictivo': 'Predictivo'};

function objetivo_(t) {
  t = String(t || '').toLowerCase();
  if (/venta|caido|caído|recuper/.test(t)) return 'VENTA';
  if (/loc/.test(t) && !/localizado\b/.test(t)) return 'LOC';
  if (/contact|perdid|sin_contacto|recaudo|cont/.test(t)) return 'CONT';
  return '';
}

function valor_(k, o) {
  const v = o[k];
  if (v === null || v === undefined) return '';
  if (k === 'fecha') { const p = String(v).split('-'); return new Date(+p[0], +p[1] - 1, +p[2]); }
  if (k === 'operacion') return OPERACION[v] || (v ? 'OTRA' : '');
  if (k === 'tipo') return TIPO[v] || v;
  if (k === 'objetivo') return objetivo_(v);
  if (k === 'base') return [o.objetivo, v].filter(String).join(' · ');
  if (NUMEROS.indexOf(k) >= 0) return Number(v);
  return v;
}

function actualizar() {
  const ss = SpreadsheetApp.getActive();
  const hoja = ss.getSheetByName(PESTANA) || ss.insertSheet(PESTANA);
  if (hoja.getLastRow() === 0) {
    hoja.getRange(1, 1, 1, ENCABEZADOS.length).setValues([ENCABEZADOS]).setFontWeight('bold');
    hoja.setFrozenRows(1);
  }
  const ancho = hoja.getLastColumn();
  const enc = hoja.getRange(1, 1, 1, ancho).getValues()[0].map(String);
  const col = {};
  enc.forEach((h, i) => { col[h] = i; });
  const cF = col['Fecha'], cId = col['ID EstaQ'];
  const alto = Math.max(hoja.getMaxRows() - 1, 1);
  const llaves = hoja.getRange(2, 1, alto, ancho).getValues().map(f => [f[cF], f[cId]]);
  const fechaTxt = v => v instanceof Date ? Utilities.formatDate(v, 'America/Bogota', 'yyyy-MM-dd') : String(v);
  const donde = {};
  let libre = 0;   // primera fila de datos sin Fecha ni ID (la plantilla trae filas vacías con fórmulas)
  llaves.forEach((k, i) => {
    if (k[0] === '' && k[1] === '') return;
    donde[fechaTxt(k[0]) + '|' + String(k[1])] = i;
    libre = i + 1;
  });

  const filas = leerBigQuery_();
  let nuevas = 0, cambiadas = 0;
  const fila = {};   // clave → índice de fila de datos
  filas.forEach(o => {
    const clave = o.fecha + '|' + o.id_estaq;
    if (donde[clave] === undefined) { donde[clave] = libre++; nuevas++; } else cambiadas++;
    fila[clave] = donde[clave];
  });
  const usadas = Math.max(libre, 1);
  if (usadas + 1 > hoja.getMaxRows()) hoja.insertRowsAfter(hoja.getMaxRows(), usadas + 50 - hoja.getMaxRows());
  // una escritura por columna automática (no toca calculadas ni manuales)
  Object.keys(CAMPOS).forEach(k => {
    const h = CAMPOS[k];
    if (!(h in col) || CALCULADAS.indexOf(h) >= 0) return;
    const rango = hoja.getRange(2, col[h] + 1, usadas, 1);
    const vals = rango.getValues();
    filas.forEach(o => { vals[fila[o.fecha + '|' + o.id_estaq]][0] = valor_(k, o); });
    rango.setValues(vals);
  });
  reponerFormulas_(ss, hoja, col, Math.max(usadas, hoja.getLastRow() - 1));
  Logger.log('BigQuery: ' + filas.length + ' campañas · nuevas ' + nuevas + ' · actualizadas ' + cambiadas);
}

// Las columnas calculadas llevan la fórmula de la pestaña Ejemplo (misma plantilla, fila 3 = 1.ª fila de datos).
// Así queda con el idioma y los separadores de la hoja. Solo se repone donde falta o quedó en error.
function reponerFormulas_(ss, hoja, col, usadas) {
  const ej = ss.getSheetByName('Ejemplo');
  if (!ej) return;
  const encEj = ej.getRange(2, 1, 1, ej.getLastColumn()).getValues()[0].map(String);
  CALCULADAS.forEach(h => {
    const j = encEj.indexOf(h);
    if (j < 0 || !(h in col)) return;
    const origen = ej.getRange(3, j + 1);
    if (!origen.getFormula()) return;
    const rango = hoja.getRange(2, col[h] + 1, usadas, 1);
    const f = rango.getFormulas(), v = rango.getDisplayValues();
    for (let i = 0; i < usadas; i++) {
      if (!f[i][0] || /^#/.test(v[i][0])) origen.copyTo(hoja.getRange(i + 2, col[h] + 1));
    }
  });
}
