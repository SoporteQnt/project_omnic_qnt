import sys, os; sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-'); sys.path.insert(0, r'C:\Users\jcdelgadillo\descarga\Python_Qnt-\consultas\catalogo')
import warnings; warnings.filterwarnings('ignore')
from conexion_bigquery import get_bigquery_client
import bases
c = get_bigquery_client(); AQ = os.path.dirname(os.path.abspath(__file__)); OUT = r'C:\Users\jcdelgadillo\AppData\Local\Temp\claude\s\795045464683\scratchpad'
L = lambda n: open(os.path.join(AQ, n), encoding='utf-8').read()
Q = {'01': L('01_hora_venta.sql'), '03': 'WITH base AS (\n' + L('02_base_venta.sql') + '\n)\n' + L('03_agregado.sql'), '04': 'WITH base AS (\n' + L('02_base_venta.sql') + '\n)\n' + L('04_top1000.sql'), '05': L('05_resultado_hora.sql'), '06': 'WITH base AS (\n' + L('02_base_venta.sql') + '\n)\n' + L('06_localizados_2pm.sql')}
for n in sys.argv[1:]:
    df, j = bases.traer(c, Q[n], [])
    print(n, len(df), bases._gb(j), 'GB'); df.to_pickle(os.path.join(OUT, n + '.pkl'))
