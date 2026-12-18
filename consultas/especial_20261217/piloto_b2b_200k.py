"""Base de 200.000 (jcdelgadillo 17/12/2026: es para localizar, SIN localizados). Uso: A.parquet B.parquet salida entrega|interno
A = no localizados, B = perdidos + localizados (estos solo sirven para detectar celulares/correos compartidos)."""
import sys; sys.path.insert(0, 'consultas/especial_20261217')
from piloto_b2b_reglas import *
import piloto_b2b_excel as px
TOPE = 200000
PASOS = ['1 Menor de 45, edad confirmada', '2 Menor de 45, edad estimada', '3 De 45 a 49', '4 De 50 a 54', '5 De 55 a 59 (sin mujeres desde 57)']


def armar(a, b):
    d = cargar(a, b)
    d = d[~d.E.eq('LOCALIZADO')].copy()
    real = (HOY - d.nac_real).dt.days / 365.25
    d['conf'] = d.nuip | d.nac_real.notna()
    d['ed'] = np.where(d.nuip & ~(real >= 45), np.where(real.notna(), real, 30), real.fillna(d.edad))
    sin_medio = (d.ncel == 0) & (d.nmail == 0)
    d.loc[d.motivo.eq('45 años o más con fecha real'), 'motivo'] = ''
    d.loc[d.motivo.eq('') & sin_medio, 'motivo'] = 'Sin correo ni celular utilizable'
    d.loc[d.motivo.eq('') & ~(d.ed >= 18), 'motivo'] = 'Edad de relleno (menos de 18) sin confirmar'
    d.loc[d.motivo.eq('') & (d.ed >= 60), 'motivo'] = '60 años o más'
    d.loc[d.motivo.eq('') & (d.ed >= 57) & ~d.genero.eq('M'), 'motivo'] = 'Mujer de 57 a 59 (edad de pensión)'
    v = d[d.motivo.eq('')].copy()
    v['paso'] = np.select([(v.ed < 45) & v.conf, v.ed < 45, v.ed < 50, v.ed < 55], PASOS[:4], PASOS[4])
    v['nl'] = v.estado.ne('NO LOCALIZADO').astype(int)
    v['t'] = v.ult_contacto.where(v.nl.eq(1), pd.Timestamp('1900-01-01'))
    v['s'] = np.where(v.nl.eq(0), -v.saldo_total, 0.0)
    v['c5'] = np.where(v.paso.eq(PASOS[4]), (~v.conf).astype(int), 0)   # en el último paso, primero los de fecha real
    v = v.sort_values(['paso', 'c5', 'nl', 't', 'medio', 's', 'Contacto__c']).reset_index(drop=True)
    disponibles = v.groupby(['paso', 'estado']).size().unstack(fill_value=0)
    x = v.head(TOPE).copy()
    x['Grupo'] = np.arange(len(x)) // 50000 + 1
    x['Segmento'] = [px.SEG[k] for k in zip(x.estado, x.saldo_r)]
    return d, disponibles, x


if __name__ == '__main__':
    a, b, sal, modo = sys.argv[1:5]
    d, disp, x = armar(a, b)
    if modo == 'entrega':
        with pd.ExcelWriter(sal + '/Piloto_B2B_Redes_base_200mil_20261217.xlsx', engine='xlsxwriter') as w: px.hoja(w, px.entrega(x), 'Base')
    else:
        emb = d.assign(m=d.motivo.replace('', 'CUMPLEN')).groupby(['m', 'estado']).size().unstack(fill_value=0).reset_index().rename(columns={'m': 'Motivo de salida (sin contar operador PAZ_SALVO de 45+)'})
        ent = x.groupby(['paso', 'estado']).size().unstack(fill_value=0)
        pas = disp.add_prefix('Disponibles ').join(ent.add_prefix('Entran ')).reset_index()
        seg = x.groupby(['Segmento', 'estado', 'saldo_r']).agg(Clientes=('doc', 'size'), Con_celular=('ncel', lambda s: (s > 0).sum()), Con_correo=('nmail', lambda s: (s > 0).sum()), Con_ambos=('medio', lambda s: (s == '1 Correo y celular').sum()), Saldo_mediano=('saldo_total', 'median')).reset_index()
        gr = x.groupby(['Grupo', 'paso', 'estado']).size().reset_index(name='Clientes')
        det = x[['Contacto__c', 'doc', 'Grupo', 'Segmento', 'paso', 'estado', 'medio', 'operacion', 'operador', 'entidad', 'genero', 'saldo_total', 'ult_contacto', 'ncel', 'nmail']].copy()
        det['ult_contacto'] = det.ult_contacto.dt.strftime('%Y-%m-%d')
        with pd.ExcelWriter(sal + '/Piloto_B2B_Redes_interno_200mil_20261217.xlsx', engine='xlsxwriter') as w:
            for n, h in (('Embudo', emb), ('Pasos de edad', pas), ('Segmentos', seg), ('Grupos', gr), ('Detalle', det)): px.hoja(w, h, n)
        for h in (emb, pas, seg, gr): print(h.to_string())
        print('total', len(x), 'dup', x.doc.duplicated().sum(), x.Contacto__c.duplicated().sum(), 'estados', x.estado.value_counts().to_dict(), 'mujeres57+', ((x.ed >= 57) & (x.genero != 'M')).sum(), 'pensionados', x.pensionado.sum())
        p = x[x.estado == 'PERDIDO']; print('orden perdidos por paso', p[p.paso != PASOS[4]].groupby('paso').ult_contacto.apply(lambda s: s.is_monotonic_increasing).to_dict())
        print(x.operacion.value_counts().to_dict()); print('paso5 conf', x[x.paso == PASOS[4]].conf.value_counts().to_dict())
