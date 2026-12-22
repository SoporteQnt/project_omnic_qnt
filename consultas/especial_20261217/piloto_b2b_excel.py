"""Uso: python piloto_b2b_excel.py nl.parquet pe.parquet carpeta_salida entrega|interno"""
import sys; sys.path.insert(0, 'consultas/especial_20261217')
from piloto_b2b_reglas import *
NC, NM = 10, 6
SEG = {('NO LOCALIZADO', 'Hasta $3 M'): 'N1', ('NO LOCALIZADO', '$3 a $10 M'): 'N2', ('NO LOCALIZADO', 'Más de $10 M'): 'N3',
       ('PERDIDO', 'Hasta $3 M'): 'P1', ('PERDIDO', '$3 a $10 M'): 'P2', ('PERDIDO', 'Más de $10 M'): 'P3'}


def base(d):
    """No localizados primero (mejor medio, mayor saldo); después perdidos del contacto más antiguo al más reciente."""
    n = d[d.estado == 'NO LOCALIZADO'].sort_values(['medio', 'saldo_total', 'Contacto__c'], ascending=[True, False, True])
    p = d[d.estado == 'PERDIDO'].sort_values(['ult_contacto', 'medio', 'Contacto__c'])
    x = pd.concat([n, p], ignore_index=True)
    x['Grupo'] = np.arange(len(x)) // 50000 + 1
    x['Segmento'] = [SEG[k] for k in zip(x.estado, x.saldo_r)]
    return x


def entrega(x):
    o = pd.DataFrame({'Consecutivo': np.arange(1, len(x) + 1), 'Grupo_entrega': x.Grupo, 'Segmento': x.Segmento,
                      'Nombre_completo': x.nombre.str.upper().str.split().str.join(' '), 'Numero_documento': x.doc})
    for i in range(NM): o[f'Correo_{i+1}'] = x.mails.map(lambda l: l[i] if len(l) > i else None)
    o['Otros_correos'] = x.mails.map(lambda l: '; '.join(l[NM:]) or None)
    for i in range(NC): o[f'Celular_{i+1}'] = x.cels.map(lambda l: l[i] if len(l) > i else None)
    o['Otros_celulares'] = x.cels.map(lambda l: '; '.join(l[NC:]) or None)
    o['Saldo_total'] = x.saldo_total.round().astype('int64')
    return o


def hoja(w, df, nombre):
    df.to_excel(w, sheet_name=nombre, index=False)
    h = w.sheets[nombre]; f = w.book.add_format({'bold': True, 'bg_color': '#D9E8F5', 'font_color': '#000000', 'border': 1})
    for i, c in enumerate(df.columns): h.write(0, i, c, f); h.set_column(i, i, max(12, min(34, len(str(c)) + 4)))
    h.freeze_panes(1, 0); h.autofilter(0, 0, len(df), len(df.columns) - 1)


if __name__ == '__main__':
    nl, pe, sal, modo = sys.argv[1:5]
    d = cargar(nl, pe); v = d[d.motivo == '']
    x = base(v[v.edad_conf == 'CONFIRMADA'])
    if modo == 'entrega':
        with pd.ExcelWriter(sal + '/Piloto_B2B_Redes_base_20261217.xlsx', engine='xlsxwriter') as w: hoja(w, entrega(x), 'Base')
    else:
        emb = d.assign(m=d.motivo.where(d.motivo != '', 'QUEDAN: ' + d.edad_conf.str.lower())).groupby(['orden_motivo', 'm', 'estado']).size().unstack(fill_value=0).reset_index()
        emb = emb.drop(columns='orden_motivo').rename(columns={'m': 'Motivo de salida'}); emb['TOTAL'] = emb['NO LOCALIZADO'] + emb['PERDIDO']
        seg = x.groupby(['Segmento', 'estado', 'saldo_r']).agg(Clientes=('doc', 'size'), Con_correo_y_celular=('medio', lambda s: (s == '1 Correo y celular').sum()), Con_celular=('ncel', lambda s: (s > 0).sum()), Con_correo=('nmail', lambda s: (s > 0).sum()), Saldo_total=('saldo_total', 'sum'), Saldo_mediano=('saldo_total', 'median')).reset_index().rename(columns={'estado': 'Estado', 'saldo_r': 'Saldo'})
        gr = x.groupby(['Grupo', 'estado', 'Segmento']).size().reset_index(name='Clientes')
        det = x[['Contacto__c', 'doc', 'Grupo', 'Segmento', 'estado', 'medio', 'operacion', 'operador', 'entidad', 'genero', 'saldo_total', 'saldo_cap', 'nac_real', 'ult_contacto', 'ncel', 'nmail']].copy()
        for c in ('nac_real', 'ult_contacto'): det[c] = det[c].dt.strftime('%Y-%m-%d')
        res = base(v[v.edad_conf == 'ESTIMADA']); res = entrega(res).drop(columns='Grupo_entrega')
        with pd.ExcelWriter(sal + '/Piloto_B2B_Redes_interno_20261217.xlsx', engine='xlsxwriter') as w:
            hoja(w, emb, 'Embudo'); hoja(w, seg, 'Segmentos'); hoja(w, gr, 'Grupos'); hoja(w, det, 'Detalle'); hoja(w, res, 'Reserva edad estimada')
        print(seg.to_string()); print(gr.to_string())
        print('repetidos doc', x.doc.duplicated().sum(), 'cli', x.Contacto__c.duplicated().sum(), 'cel compartidos', pd.Series([c for l in x.cels for c in l]).duplicated().sum(), 'mail compartidos', pd.Series([c for l in x.mails for c in l]).duplicated().sum(), 'sin medio', ((x.ncel == 0) & (x.nmail == 0)).sum())
        p = x[x.estado == 'PERDIDO']; print('orden perdidos ok', p.ult_contacto.is_monotonic_increasing, p.ult_contacto.min(), p.ult_contacto.max(), 'saldo total MM', round(x.saldo_total.sum() / 1e6))
        print('cels', x.ncel.sum(), 'mails', x.nmail.sum())
