# Seguimiento de la campaña 183290 (DIGITAL top 1000) cada pocos minutos: marcación, paso a asesor, tipificación de
# cada llamada con asesor (regla de tipificacion_marcador) y acuerdos de los clientes de la tarea hoy.
# Fuentes: Campanas_Marcador (~5-10 min de atraso), qnt_GestionOportunidad (~10-15 min), Acuerdo_Pago__c.
# Una llamada es «SIN TIPIFICAR» solo cuando las gestiones ya llegaron más allá de colgar + 3 min; antes es «en espera».
import sys, os, json; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-')
import warnings; warnings.filterwarnings('ignore')
from datetime import date, datetime, timedelta
import pandas as pd
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import tipificacion_marcador as tm, dashboard_marcador as dm
CAMP, TAREA, P = sys.argv[1] if len(sys.argv) > 1 else '183290', 'cdd0d9672d60433789e0cf1ee9f8c015', 'capable-arbor-209819'
OUT = r'C:\Users\jcdelgadillo\AppData\Local\Temp\claude\s\795045464683\scratchpad'
ESTADO = os.path.join(OUT, f'seg_{CAMP}.json')
c = get_bigquery_client(); hoy = date.today()
al = tm.Alcance(campanas=(CAMP,)); prm = al.parametros(hoy, hoy)
q = lambda s, p=prm: c.query(s, job_config=bigquery.QueryJobConfig(query_parameters=p)).to_dataframe()
res = q(tm.SQL_RESULTADOS)
det = q(tm.SQL_DETALLE)
reloj = q(f"""SELECT (SELECT MAX(ges_fechaGestion) FROM `{P}.MySql.qnt_GestionOportunidad` WHERE DATE(ges_fechaGestion) = CURRENT_DATE('America/Bogota')) AS gest,
  (SELECT MAX(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) FROM `{P}.SalesForce.Campanas_Marcador` WHERE Fecha = CURRENT_DATE('America/Bogota') AND CodCampanna = '{CAMP}') AS marc,
  CURRENT_DATETIME('America/Bogota') AS ahora""", []).iloc[0]
por_min = q(f"""SELECT FORMAT_DATETIME('%H:%M', SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS minuto, COUNT(*) AS marcados,
  COUNTIF(resultado = 'Predictivo - Contesto Agente') AS asesor FROM {dm.MARCADOR_SIN_REPETIDOS} WHERE {tm.FILTRO_ALCANCE} GROUP BY 1 ORDER BY 1 DESC LIMIT 10""")
acu = q(f"""SELECT Contacto__c, Estado__c, Canal_Acuerdo__c, Vr_Cuota_1__c,
  FORMAT_DATETIME('%H:%M', DATETIME(TIMESTAMP(SUBSTR(CreatedDate, 1, 19)), 'America/Bogota')) AS hora
FROM `{P}.SalesForce.Acuerdo_Pago__c`
WHERE Fecha_Acuerdo_de_Pago = CURRENT_DATE('America/Bogota')
  AND Contacto__c IN (SELECT Contacto__c FROM `{P}.Temporal.Omnic_Ciclo_Clientes` WHERE tarea_id = '{TAREA}')
QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1""", [])
ahora, gest = reloj.ahora, reloj.gest
MARCA = os.path.join(OUT, f'seg_{CAMP}_marca.txt'); marca = f"{reloj.marc}|{gest}"
if len(sys.argv) < 3 and os.path.exists(MARCA) and open(MARCA).read() == marca:
    print(f"{ahora:%H:%M} sin datos nuevos (marcador hasta {reloj.marc:%H:%M}, gestiones hasta {gest:%H:%M})"); sys.exit()
open(MARCA, 'w').write(marca)
tot = res[res.es_total].iloc[0] if res.es_total.any() else None
print(f"=== Campaña {CAMP} · {ahora:%H:%M} · marcador hasta {reloj.marc:%H:%M} · gestiones hasta {gest:%H:%M}")
if tot is not None:
    print(f"Marcados: {tot.registros} registros · {tot.clientes} clientes de 999")
    print(res[~res.es_total][['resultado', 'registros', 'clientes']].head(8).to_string(index=False))
print("Últimos minutos (marcados / a asesor):", " · ".join(f"{r.minuto} {r.marcados}/{r.asesor}" for r in por_min.itertuples()))
# tipificación de cada llamada con asesor
if len(det):
    t0 = pd.to_datetime(hoy.isoformat() + ' ' + det.hora_llamada)
    fin = t0 + pd.to_timedelta(det.tiempo_hablado_seg.fillna(0).astype(float), unit='s') + timedelta(minutes=3)
    det['estado_tip'] = ['tipificada' if t else ('SIN TIPIFICAR' if f <= pd.Timestamp(gest) else 'en espera')
                         for t, f in zip(det.tipificada, fin)]
    print(f"\nLlamadas con asesor: {len(det)} · " + " · ".join(f"{k} {v}" for k, v in det.estado_tip.value_counts().items()))
    tip = det[det.tipificada].groupby(['resultado']).size().sort_values(ascending=False)
    print("Tipificación:", " · ".join(f"{k} {v}" for k, v in tip.items()))
    sin = det[det.estado_tip == 'SIN TIPIFICAR']
    vistos = set(json.load(open(ESTADO)) if os.path.exists(ESTADO) else [])
    nuevos = sin[~(sin.Contacto__c + sin.hora_llamada).isin(vistos)]
    if len(sin):
        print(f"\n⚠ SIN TIPIFICAR: {len(sin)} ({len(nuevos)} nuevas desde la revisión anterior)")
        if len(nuevos):
            print("Nuevas:\n" + nuevos[['hora_llamada', 'agente', 'Contacto__c', 'tiempo_hablado_seg']].to_string(index=False))
        print("Por asesor:", " · ".join(f"{k} {v}" for k, v in sin.agente.fillna('(sin agente)').value_counts().items()))
    json.dump(sorted(vistos | set(sin.Contacto__c + sin.hora_llamada)), open(ESTADO, 'w'))
    det.to_csv(os.path.join(OUT, f'seg_{CAMP}_llamadas.csv'), index=False, sep=';', encoding='utf-8-sig')
ok = acu[~acu.Estado__c.str.upper().str.startswith('ANULADO')]
print(f"\nAcuerdos hoy de clientes de la tarea: {len(ok)} · cuota 1 ${ok.Vr_Cuota_1__c.fillna(0).sum():,.0f}"
      + ("  [" + ", ".join(f"{r.hora} {r.Estado__c} ${r.Vr_Cuota_1__c or 0:,.0f}" for r in ok.itertuples()) + "]" if len(ok) else ""))
