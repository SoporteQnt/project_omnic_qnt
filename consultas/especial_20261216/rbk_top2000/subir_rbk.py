# RBK top 2000 (16/12/2026, prende 2 p. m.): LOCALIZADOS de RBK sin QNT_RBK_1.1, ordenados por puntaje
# (tasa oct+nov de su celda Estado x meses sin contacto x saldo, por voluntad de pago 2, nuevo localizado 1,5, acuerdo previo 1,5,
# castigo <48 1,5 / >=96 0,6, edad <40 1,5, oferta >=40% 1,3 / <20% 0,6, barridos del mes <=5 1,5). Filtro de cartera, teléfono, Excel y Ciclo.
import sys, os, json, uuid; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-'); sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-\consultas\catalogo')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd, numpy as np
from datetime import date
from conexion_bigquery import get_bigquery_client
import bases, filtro_cartera, ciclo as ci, ciclo_bq as cb
OUT = r'C:\Users\jcdelgadillo\AppData\Local\Temp\claude\s\795045464683\scratchpad'
c = get_bigquery_client(); hoy = date.today()
p = pd.read_pickle(os.path.join(OUT, 'rbk_rank.pkl'))
hoy_c = set(bases.traer(c, """SELECT DISTINCT ID_ContactoSalesforce AS c FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) = CURRENT_DATE('America/Bogota') AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO')""", [])[0].c)
n0 = len(p); p = p[p.Operador != 'QNT_RBK_1.1']; n1 = len(p)
p = p[~p.Contacto__c.isin(hoy_c)]; n2 = len(p)
exc = filtro_cartera.cargar_excluidos(c, hoy); p = p[~p.Contacto__c.isin(exc)]
print(f'localizados {n0} · sin RBK_1.1 {n1} · sin contactados hoy {n2} · filtro de cartera {len(p)}')
p = p.head(2400)
t, _ = bases.telefonos(c, p.Contacto__c.tolist())
p = p.merge(t[['Contacto__c', 'Telefono', 'Tipo_telefono']], on='Contacto__c', how='left')
print('sin teléfono', p.Telefono.isna().sum())
p = p[p.Telefono.notna()].head(2000).reset_index(drop=True)
p['Bloque'] = pd.cut(p.index, [-1, 499, 999, 1499, 1999], labels=['1-500', '501-1000', '1001-1500', '1501-2000']).astype(str)
p.insert(0, 'Consecutivo', range(1, len(p) + 1)); p['Operacion'] = 'RBK'
ruta = os.path.join(os.path.expanduser('~'), 'Downloads', 'RBK_top2000_16-12-2026.xlsx')
det = p[['Consecutivo', 'Contacto__c', 'Operador', 'Bloque', 'Puntaje', 'Celda', 'Pct_venta_celda', 'Voluntad_pago', 'Nuevo_localizado', 'Acuerdos_previos',
         'Ultimo_acuerdo', 'Meses_castigo', 'Edad', 'Pct_mejor_oferta', 'Barridos_mes', 'Saldo_capital', 'Banco', 'Fecha_primer_contacto',
         'Fecha_ultimo_contacto', 'Canal_ultimo_contacto', 'Mejor_gestion_mes', 'Telefono', 'Tipo_telefono']]
with pd.ExcelWriter(ruta) as w:
    p[['Consecutivo', 'Telefono', 'Contacto__c', 'Operador', 'Operacion']].to_excel(w, sheet_name='Base', index=False)
    det.to_excel(w, sheet_name='Detalle', index=False)
print(ruta, len(p)); print(p.Operador.value_counts().to_dict(), p.rec.value_counts().to_dict(), p.Tipo_telefono.value_counts().to_dict())
base = pd.DataFrame({'Contacto__c': p.Contacto__c, 'Telefono': p.Telefono.astype(str), 'Operado_Por__c': p.Operador,
                     'Etapa': ci.ETAPAS['venta'], 'Bloque': 'Puntaje ' + p.Bloque, 'Origen': p.Tipo_telefono, 'Alterno_1': '', 'Alterno_2': '',
                     'Telefonos': '', 'Estrategia': 'rbk_top2000'}, columns=ci.COLUMNAS)
assert len(base) == 2000 and base.Contacto__c.is_unique
desc = [{'n': 2000, 'nombre': 'RBK top 2000',
         'quienes': 'LOCALIZADO de RBK (RBK_2 y RBK_1.2; sin RBK_1.1) sin acuerdo activo, paz y salvo ni pago del mes, sin contacto hoy, contacto hace <= 3 meses',
         'orden': 'puntaje: base de mejor % de venta oct-nov (contacto el mes anterior, saldo alto) x voluntad de pago, nuevo localizado, acuerdo previo, castigo bajo, edad <40, oferta alta, pocos barridos. Oferta de noviembre'}]
pid = f"terminator-{uuid.uuid4().hex[:6]}|RBK|{hoy.isoformat()}|PM|tardet_venta"
nueva = {'propuesta_id': pid, 'fecha_envio': hoy, 'franja': 'PM', 'usuario': 'jcdelgadillo@qnt.com.co',
         'nombre': 'RBK top 2000 · Predictivo · prende 2 p. m.', 'archivo': 'RBK', 'grupo': 'RBK', 'etapas': ['venta'],
         'estrategia': '\n'.join(f"- {x['n']} {x['nombre']}: {x['quienes']}. Orden: {x['orden']}" for x in desc),
         'pedido': json.dumps({'terminator': 'venta', 'condiciones': 'RBK top 2000 en orden de puntaje, sin RBK_1.1', 'descripcion': desc}, ensure_ascii=False),
         'canal': 'Predictivo', 'telefono': 'recomendado', 'origen': 'terminator',
         'motivo': 'Top 2000 RBK en orden de mejor a peor para probar 2-3 p. m. y evaluar (pedido de Juan Camilo 16/12)'}
r = cb.guardar(c, [nueva], {pid: base})[0]
print('Tarea subida al Ciclo:', r['id'], '·', r['nombre'], '·', r['registros'], 'registros ·', r['estado'])
