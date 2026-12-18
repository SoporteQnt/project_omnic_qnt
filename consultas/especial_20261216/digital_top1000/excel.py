import sys, os; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-'); sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-\consultas\catalogo')
import warnings; warnings.filterwarnings('ignore')
import pandas as pd
from datetime import date
from conexion_bigquery import get_bigquery_client
import bases, filtro_cartera
OUT = r'C:\Users\jcdelgadillo\AppData\Local\Temp\claude\s\795045464683\scratchpad'
c = get_bigquery_client()
d = pd.read_pickle(os.path.join(OUT, '04.pkl'))
print('elegibles total', d.Elegibles_total.iloc[0]); print(d.groupby('Estado').Elegibles_estado.first())
exc = filtro_cartera.cargar_excluidos(c, date.today())
d['fuera_cartera'] = d.Contacto__c.map(exc)
print('filtro cartera saca', d.fuera_cartera.notna().sum()); d = d[d.fuera_cartera.isna()]
t, j = bases.telefonos(c, d.Contacto__c.tolist())
d = d.merge(t[['Contacto__c', 'Telefono', 'Tipo_telefono']], on='Contacto__c', how='left')
print('sin teléfono', d.Telefono.isna().sum()); d = d[d.Telefono.notna()].head(1000).reset_index(drop=True)
d.insert(0, 'Consecutivo', range(1, len(d) + 1)); d['Operacion'] = 'DIGITAL'
base = d[['Consecutivo', 'Telefono', 'Contacto__c', 'Operador', 'Operacion']]
det = d[['Consecutivo', 'Contacto__c', 'Operador', 'Estado', 'Celda', 'Pct_venta_celda', 'clientes_hist', 'ventas_hist', 'Nuevo_localizado',
         'Voluntad_pago', 'Acuerdos_previos', 'Ultimo_acuerdo', 'Fecha_ultimo_acuerdo', 'Edad', 'Saldo_capital', 'Banco', 'Fecha_primer_contacto',
         'Fecha_ultimo_contacto', 'Canal_ultimo_contacto', 'Mejor_gestion_mes', 'Pct_mejor_oferta', 'Hora_Recomendado', 'Telefono', 'Tipo_telefono']]
ruta = os.path.join(os.path.expanduser('~'), 'Downloads', 'DIGITAL_top1000_hora_pico_16-12-2026.xlsx')
with pd.ExcelWriter(ruta) as w:
    base.to_excel(w, sheet_name='Base', index=False); det.to_excel(w, sheet_name='Detalle', index=False)
print(ruta, len(d))
print(d.groupby(['Celda']).agg(n=('Contacto__c', 'size'), pct=('Pct_venta_celda', 'first')).sort_values('pct', ascending=False))
print(d.Operador.value_counts()); print('nuevo loc', d.Nuevo_localizado.sum(), 'voluntad', d.Voluntad_pago.sum(), 'acu previos>0', (d.Acuerdos_previos > 0).sum())
print('esperado ventas', (d.Pct_venta_celda / 100).sum().round(1)); print(d.Tipo_telefono.value_counts())
