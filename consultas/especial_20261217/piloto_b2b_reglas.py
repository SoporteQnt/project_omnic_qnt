"""Piloto B2B redes sociales (Fredy Moreno, 16/12/2026): no localizados < 45 años sin pensionados; se completa con perdidos,
del contacto más antiguo al más reciente (jcdelgadillo 17/12/2026). Un motivo de salida por cliente: el primero que aplica."""
import sys; sys.path.insert(0, '.')
from collections import Counter
import numpy as np, pandas as pd
import filtro_cartera as fc, contacto
from informe_marcador import operacion
HOY = pd.Timestamp('2026-12-17')


def cargar(ruta_nl, ruta_pe):
    d = pd.concat([pd.read_parquet(ruta_nl).assign(estado='NO LOCALIZADO'), pd.read_parquet(ruta_pe).assign(estado='PERDIDO')], ignore_index=True)
    for c in ('pys', 'vig', 'pensionado', 'fallecido', 'rec', 'nuip'): d[c] = d[c].astype('boolean').fillna(False).astype(bool)
    for c in ('ncel', 'nmail', 'ncel_fuera', 'nmail_fuera'): d[c] = d[c].fillna(0).astype(int)
    for c in ('nac_real', 'ult_contacto'): d[c] = pd.to_datetime(d[c])
    # celulares que quedarían en dos o más clientes de la base: no se sabe de quién son
    veces = Counter(x for s in d.cels.dropna() for x in s.split('|'))
    d['cels'] = [[x for x in s.split('|') if veces[x] == 1] if isinstance(s, str) else [] for s in d.cels]
    vm = Counter(x for s in d.mails.dropna() for x in set(s.split('|')))
    d['mails'] = [[x for x in dict.fromkeys(s.split('|')) if vm[x] == 1] if isinstance(s, str) else [] for s in d.mails]
    d['ncel'] = d.cels.str.len(); d['nmail'] = d.mails.str.len()
    op = d.operador.fillna('').str.strip().str.upper()
    d['operacion'] = op.map(operacion).replace({'SATELITES': 'EXTERNOS'})
    d['doc'] = d.doc.fillna('').astype(str).str.replace(r'\D', '', regex=True).str.lstrip('0')
    etapa = d.etapa.fillna('').str.strip().str.upper(); sub = d.subetapa.fillna('').str.strip().str.upper()
    real = (HOY - d.nac_real).dt.days / 365.25
    d['edad_conf'] = np.select([real.notna() & (real < 45) & (real >= 18), real.notna() & (real >= 45), d.nuip], ['CONFIRMADA', 'MAYOR', 'CONFIRMADA'], 'ESTIMADA')
    prohib = {x.upper() for x in contacto.OPERADORES_PROHIBIDOS}
    R = [('Persona jurídica', op.eq('QNT_PERSONA_JURIDICA') | d.tdoc.eq(3)),
         ('Fallecido', op.str.contains('FALLECID') | d.fallecido),
         ('Paz y salvo', op.eq('PAZ_SALVO') | d.pys | d.CANAL_LEY.fillna('').eq('PAZ SALVO') | d.est_ac.fillna('').str.upper().str.contains('PYS')),
         ('Operador no habilitado (Moracero, Gennials, vendidos, especial, graduados)', op.isin(prohib) | op.str.startswith('VENTA')),
         ('Pensionado', d.pensionado),
         ('Acuerdo vigente o pago este mes', d.vig | d.rec),
         ('Etapa judicial cerrada', etapa.isin(fc.ETAPAS_FUERA) | sub.isin(fc.SUBETAPAS_FUERA)),
         ('Mora -99, saldo 0 o sin nombre/documento', d.mora.eq(-99).fillna(False) | ~(d.saldo_total > 0) | d.nombre.fillna('').str.strip().eq('') | ~d.doc.str.len().between(5, 10)),
         ('45 años o más con fecha real', d.edad_conf.eq('MAYOR')),
         ('Edad de relleno (menos de 18) sin confirmar', d.edad_conf.eq('ESTIMADA') & ~(d.edad >= 18)),
         ('Sin correo ni celular utilizable', (d.ncel == 0) & (d.nmail == 0))]
    d['motivo'] = np.select([m.astype(bool) for _, m in R], [n for n, _ in R], default='')
    d['orden_motivo'] = [n for n, _ in R].index if False else d.motivo.map({n: i for i, (n, _) in enumerate(R)}).fillna(99)
    d['medio'] = np.select([(d.ncel > 0) & (d.nmail > 0), d.ncel > 0], ['1 Correo y celular', '2 Solo celular'], '3 Solo correo')
    d['saldo_r'] = pd.cut(d.saldo_total, [0, 3e6, 10e6, np.inf], labels=['Hasta $3 M', '$3 a $10 M', 'Más de $10 M']).astype(str)
    return d
