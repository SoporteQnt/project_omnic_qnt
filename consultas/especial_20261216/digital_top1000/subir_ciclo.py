# Sube el top 1000 de DIGITAL (Excel de excel.py) al Ciclo como tarea aprobada, Predictivo, tarde de hoy (prende 12:00).
import sys, os, json, uuid; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd
from datetime import date
from conexion_bigquery import get_bigquery_client
import ciclo as ci, ciclo_bq as cb
ruta = os.path.join(os.path.expanduser('~'), 'Downloads', 'DIGITAL_top1000_hora_pico_16-12-2026.xlsx')
d = pd.read_excel(ruta, sheet_name='Detalle', dtype={'Telefono': str})
hoy = date.today()
base = pd.DataFrame({'Contacto__c': d.Contacto__c, 'Telefono': d.Telefono, 'Operado_Por__c': d.Operador,
                     'Etapa': ci.ETAPAS['venta'], 'Bloque': 'Top 1000 venta (localizado, contacto reciente, saldo < 3 M)',
                     'Origen': d.Tipo_telefono, 'Alterno_1': '', 'Alterno_2': '', 'Telefonos': '', 'Estrategia': 'digital_top1000'},
                    columns=ci.COLUMNAS)
desc = [{'n': len(base), 'nombre': 'DIGITAL top 1000',
         'quienes': 'DIGITAL sin acuerdo activo, sin paz y salvo, sin acuerdo ni pago en diciembre, sin contacto hoy; '
                    'todos LOCALIZADO con último contacto en nov-dic y saldo capital < 3 M (la base de mejor % de venta en oct-nov: 2,18 %)',
         'orden': 'nuevo localizado, voluntad de pago, más acuerdos previos, menor edad, menor saldo'}]
pid = f"terminator-{uuid.uuid4().hex[:6]}|DIGITAL|{hoy.isoformat()}|PM|tardet_venta"
nueva = {'propuesta_id': pid, 'fecha_envio': hoy, 'franja': 'PM', 'usuario': 'jcdelgadillo@qnt.com.co',
         'nombre': 'DIGITAL top 1000 · Predictivo · prende 12:00', 'archivo': 'DIGITAL', 'grupo': 'DIGITAL', 'etapas': ['venta'],
         'estrategia': '\n'.join(f"- {x['n']} {x['nombre']}: {x['quienes']}. Orden: {x['orden']}" for x in desc),
         'pedido': json.dumps({'terminator': 'venta', 'condiciones': 'top 1000 hora pico', 'descripcion': desc}, ensure_ascii=False),
         'canal': 'Predictivo', 'telefono': 'recomendado', 'origen': 'terminator',
         'motivo': 'Top 1000 DIGITAL para la hora de más venta: localizados con contacto reciente y saldo < 3 M (pedido de Juan Camilo 16/12)'}
assert len(base) == 1000 and base.Telefono.notna().all() and base.Contacto__c.is_unique
t = cb.guardar(get_bigquery_client(), [nueva], {pid: base})[0]
print('Tarea subida al Ciclo:', t['id'], '·', t['nombre'], '·', t['registros'], 'registros ·', t['estado'])
