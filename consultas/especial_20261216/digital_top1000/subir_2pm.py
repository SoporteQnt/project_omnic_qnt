# Base mejorada de las 2 p. m. (16/12/2026): LOCALIZADOS de DIGITAL no marcados hoy, saldo 1-5 M, contacto <= 6 meses,
# orden por puntaje (contacto reciente x acuerdo previo 2,8 x voluntad de pago 2 x ESPECIAL 0,4 x saldo 3-5M 0,8).
# Lee base2pm.pkl (armada con 06_localizados_2pm.sql + resultado de la hora de las 12), filtro de cartera, teléfono, Excel y Ciclo.
import sys, os, json, uuid; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-'); sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-\consultas\catalogo')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd
from datetime import date
from conexion_bigquery import get_bigquery_client
import bases, filtro_cartera, ciclo as ci, ciclo_bq as cb
OUT = r'C:\Users\jcdelgadillo\AppData\Local\Temp\claude\s\795045464683\scratchpad'
c = get_bigquery_client(); hoy = date.today()
import numpy as np
p = pd.read_pickle(os.path.join(OUT, '06.pkl')); x = pd.read_pickle(os.path.join(OUT, 'hora_x.pkl'))
p['en_base'] = p.Contacto__c.isin(x.Contacto__c); marc = set(x[x.marcado].Contacto__c)
# contactados hoy después de leer 06 (la hora de las 12): fuera
hoy_c = set(bases.traer(c, """SELECT DISTINCT ID_ContactoSalesforce AS c FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) = CURRENT_DATE('America/Bogota') AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO')""", [])[0].c)
q = p[~p.Contacto__c.isin(marc | hoy_c) & (p.Saldo_capital >= 1e6) & (p.Saldo_capital < 5e6) & p.rec.isin(['0-1', '2-3', '4-6'])].copy()
q['acu_prev'] = q.Acuerdos_previos >= 1
q['Puntaje'] = (q.rec.map({'0-1': 1.0, '2-3': 0.55, '4-6': 0.25}) * np.where(q.acu_prev, 2.8, 1) * np.where(q.Voluntad_pago, 2, 1)
                * np.where(q.Operador == 'DIGITAL_ESPECIAL', 0.4, 1) * np.where(q.Saldo_capital >= 3e6, 0.8, 1)).round(3)
q = q.sort_values(['Puntaje', 'Fecha_ultimo_contacto'], ascending=[False, False])
exc = filtro_cartera.cargar_excluidos(c, hoy); n0 = len(q); q = q[~q.Contacto__c.isin(exc)]
print('posibles', n0, '· filtro de cartera saca', n0 - len(q), '· contactados hoy fuera', len(hoy_c & set(p.Contacto__c)))
q = q.head(1300)
t, _ = bases.telefonos(c, q.Contacto__c.tolist())
q = q.merge(t[['Contacto__c', 'Telefono', 'Tipo_telefono']], on='Contacto__c', how='left')
q = q[q.Telefono.notna()].head(1000).reset_index(drop=True)
q['Grupo'] = np.select([q.en_base, q.acu_prev & (q.rec != '4-6'), q.rec == '0-1', q.rec == '2-3'],
    ['A sin marcar de la base de las 12', 'B acuerdo previo, contacto <= 3 meses', 'C contacto nov-dic', 'D contacto sep-oct'], 'E contacto 4-6 meses')
q.insert(0, 'Consecutivo', range(1, len(q) + 1)); q['Operacion'] = 'DIGITAL'
ruta = os.path.join(os.path.expanduser('~'), 'Downloads', 'DIGITAL_top1000_2pm_mejorada_16-12-2026.xlsx')
det = q[['Consecutivo', 'Contacto__c', 'Operador', 'Grupo', 'Puntaje', 'Celda', 'Pct_venta_celda', 'Acuerdos_previos', 'Ultimo_acuerdo',
         'Voluntad_pago', 'Nuevo_localizado', 'Edad', 'Saldo_capital', 'Banco', 'Fecha_primer_contacto', 'Fecha_ultimo_contacto',
         'Canal_ultimo_contacto', 'Mejor_gestion_mes', 'Telefono', 'Tipo_telefono']]
with pd.ExcelWriter(ruta) as w:
    q[['Consecutivo', 'Telefono', 'Contacto__c', 'Operador', 'Operacion']].to_excel(w, sheet_name='Base', index=False)
    det.to_excel(w, sheet_name='Detalle', index=False)
print(ruta, len(q)); print(q.Grupo.value_counts().sort_index().to_string()); print(q.Operador.value_counts().to_dict())
base = pd.DataFrame({'Contacto__c': q.Contacto__c, 'Telefono': q.Telefono.astype(str), 'Operado_Por__c': q.Operador,
                     'Etapa': ci.ETAPAS['venta'], 'Bloque': q.Grupo, 'Origen': q.Tipo_telefono, 'Alterno_1': '', 'Alterno_2': '',
                     'Telefonos': '', 'Estrategia': 'digital_top1000_2pm'}, columns=ci.COLUMNAS)
assert len(base) == 1000 and base.Contacto__c.is_unique
g = q.Grupo.value_counts().sort_index()
desc = [{'n': int(v), 'nombre': k, 'quienes': 'LOCALIZADO de DIGITAL, saldo 1-5 M, sin acuerdo activo, paz y salvo ni pago del mes, no marcado ni contactado hoy',
         'orden': 'puntaje: contacto reciente x acuerdo previo x voluntad de pago (ESPECIAL y saldo 3-5 M abajo)'} for k, v in g.items()]
pid = f"terminator-{uuid.uuid4().hex[:6]}|DIGITAL|{hoy.isoformat()}|PM|tardet_venta"
nueva = {'propuesta_id': pid, 'fecha_envio': hoy, 'franja': 'PM', 'usuario': 'jcdelgadillo@qnt.com.co',
         'nombre': 'DIGITAL top 1000 · 2 p. m. mejorada · Predictivo', 'archivo': 'DIGITAL', 'grupo': 'DIGITAL', 'etapas': ['venta'],
         'estrategia': '\n'.join(f"- {x['n']} {x['nombre']}: {x['quienes']}. Orden: {x['orden']}" for x in desc),
         'pedido': json.dumps({'terminator': 'venta', 'condiciones': 'top 1000 2 p. m. mejorada (aprendizajes de la hora de las 12)', 'descripcion': desc}, ensure_ascii=False),
         'canal': 'Predictivo', 'telefono': 'recomendado', 'origen': 'terminator',
         'motivo': 'Segunda hora del top 1000 DIGITAL con lo aprendido a las 12: acuerdo previo, voluntad de pago, contacto reciente, saldo 1-5 M (pedido de Juan Camilo 16/12)'}
t = cb.guardar(c, [nueva], {pid: base})[0]
print('Tarea subida al Ciclo:', t['id'], '·', t['nombre'], '·', t['registros'], 'registros ·', t['estado'])
