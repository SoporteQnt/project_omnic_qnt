"""
intensidad_venta.py — Performance · Intensidad a la venta (/contacto/intensidad).

Pregunta del equipo: ¿con cuántos barridos (Num_Barridos_mes) un cliente
CONTACTADO llega al acuerdo? Se aprende de un mes de referencia y se aplica al
mes en curso para llevar a los contactados sin acuerdo a esa intensidad.

  1. Mes de referencia (cerrado: Tablas_Mensuales.Campanas_intradia_AAAA_MM):
     clientes con contacto en el mes (DATE(Fecha_Ultimo_contacto) dentro del mes;
     hora Colombia marcada UTC, por eso DATE(col) sin zona).
     - Con acuerdo: los barridos con que llegó al acuerdo (última foto de
       Temporal.Contacto_Foto_Diaria hasta el día del acuerdo; desde 01/10/2026;
       96 % de los acuerdos de noviembre tienen foto ese día).
     - Sin acuerdo: los barridos de fin de mes.
     No se usan los barridos de fin de mes de los que cerraron: quien cierra rápido
     deja de ser barrido y daría "a más barridos, menos acuerdos" (nov-2026:
     Q1 22 % → Q4 3 %), que es al revés.
  2. Cuartiles = cuartiles de los barridos AL ACUERDO (cada uno ≈ 25 % de las
     ventas), con cortes propios de la operación / operador filtrado.
     Tasa del cuartil [d, h] = acuerdos en el tramo / contactados que llegaron a d
     barridos sin acuerdo (los "en juego" al entrar al tramo).
  3. Meta = inicio del Q3: la mitad de los acuerdos se hizo con esa intensidad o
     más. Mes en curso (intradía viva): contactados SIN acuerdo, su cuartil, los
     barridos que les faltan para la meta y los acuerdos esperados si se llevan a
     la meta (por cada nivel b: Σ acuerdos de b a meta−1 / en juego en b).

Acuerdo: Temporal.Omnic_Acuerdos_Ultima (última versión de cada acuerdo), sin
estados ANULADO*, Fecha_Acuerdo_de_Pago en el mes. Barridos topados a 60. Sin
operadores prohibidos (contacto.sql_permitido), sin rebancarización y, en el
detalle descargable, sin fallecidos. Es lo que pasó, no una garantía: se compara
dentro de cada operación.

Sin Flask: el cliente de BigQuery llega como parámetro. Cada lectura ~25 MB.
"""
from datetime import date, timedelta

import contacto as ct
import filtro_cartera
from estrategias import rangos_cuartiles

P = ct.P
TABLA_ACUERDOS = f"`{P}.Temporal.Omnic_Acuerdos_Ultima`"
TOPE_BARRIDOS = 60
MIN_CLIENTES_CUARTIL = 30  # con menos acuerdos en la referencia no se fija meta
COLUMNAS_DETALLE = ["Contacto__c", "Name", "Operado_Por__c", "Grupo", "Barridos_mes", "Cuartil",
                    "Barridos_meta", "Barridos_faltan", "Ultimo_contacto", "Nivel_t", "Nivel_p",
                    "localizado_historico"]


# ─────────────────────────────────────────────────────────────────────────────
# SQL
# ─────────────────────────────────────────────────────────────────────────────

def _sql_base(intradia: str, rebanca, mes: str, hasta_excl: date) -> str:
    """CTE `base`: contactados del mes con barridos, grupo y si hicieron acuerdo."""
    desde = ct.inicio_mes(mes)
    return f"""
acuerdos0 AS (
  SELECT TRIM(Contacto__c) Contacto__c, MIN(Fecha_Acuerdo_de_Pago) fa FROM {TABLA_ACUERDOS}
  WHERE Fecha_Acuerdo_de_Pago >= DATE '{desde.isoformat()}' AND Fecha_Acuerdo_de_Pago < DATE '{hasta_excl.isoformat()}'
    AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c, '')), 'ANULADO')
  GROUP BY 1
),
-- Barridos con que llegó al acuerdo: la última foto diaria del contacto hasta ese día.
acuerdos AS (
  SELECT a.Contacto__c, a.fa,
         ARRAY_AGG(f.Num_Barridos_mes IGNORE NULLS ORDER BY f.Fecha_Gestion DESC LIMIT 1)[SAFE_OFFSET(0)] b_acuerdo
  FROM acuerdos0 a
  LEFT JOIN `{ct.TABLA_FOTO}` f ON f.Contacto__c = a.Contacto__c
   AND f.Fecha_Gestion >= DATE '{desde.isoformat()}' AND f.Fecha_Gestion <= a.fa
  GROUP BY 1, 2
),
excluir AS ({ct._excluir(rebanca)}),
base AS (
  SELECT c.Contacto__c, c.Name, IFNULL(c.Operado_Por__c, '') operador, {ct.sql_grupo('c.Operado_Por__c')} grupo,
         LEAST(IFNULL(SAFE_CAST(IF(a.Contacto__c IS NOT NULL, IFNULL(a.b_acuerdo, c.Num_Barridos_mes), c.Num_Barridos_mes)
                                AS INT64), 0), {TOPE_BARRIDOS}) barridos,
         DATETIME(c.Fecha_Ultimo_contacto) ultimo_contacto,
         SAFE_CAST(c.Nivel_t AS STRING) nivel_t, SAFE_CAST(c.Nivel_p AS STRING) nivel_p, c.localizado_historico,
         a.Contacto__c IS NOT NULL acuerdo
  FROM ({ct.sql_campanas_unicas(intradia)}) c
  LEFT JOIN acuerdos a ON a.Contacto__c = TRIM(c.Contacto__c)
  LEFT JOIN excluir e ON e.Contacto__c = c.Contacto__c
  WHERE e.Contacto__c IS NULL AND {ct.sql_permitido('c.Operado_Por__c')}
    AND {ct._rango_intradia('c.Fecha_Ultimo_contacto', desde, hasta_excl)}
)"""


def sql_agregado(intradia: str, rebanca, mes: str, hasta_excl: date) -> str:
    """Contactados y acuerdos por grupo × operador × barridos."""
    return f"""WITH {_sql_base(intradia, rebanca, mes, hasta_excl).strip()}
SELECT grupo g, operador o, barridos b, COUNT(*) clientes, COUNTIF(acuerdo) acuerdos
FROM base GROUP BY 1, 2, 3"""


def _txt(v: str) -> str:
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


def sql_detalle(intradia: str, rebanca, mes: str, hasta_excl: date, grupo="", operador="",
                desde_b=None, hasta_b=None) -> str:
    """Contactados SIN acuerdo del mes (sin fallecidos), opcionalmente en un rango de barridos."""
    filtros = ["NOT acuerdo", filtro_cartera.sql_no_fallecido("Contacto__c")]
    if grupo:
        filtros.append(f"grupo = {_txt(grupo)}")
    ops = operadores_de(operador)
    if len(ops) == 1:
        filtros.append(f"operador = {_txt(ops[0])}")
    elif ops:
        filtros.append(f"operador IN ({', '.join(_txt(o) for o in ops)})")
    if desde_b is not None:
        filtros.append(f"barridos >= {int(desde_b)}")
    if hasta_b is not None:
        filtros.append(f"barridos <= {int(hasta_b)}")
    return f"""WITH {_sql_base(intradia, rebanca, mes, hasta_excl).strip()}
SELECT Contacto__c, Name, operador, grupo, barridos, ultimo_contacto, nivel_t, nivel_p, localizado_historico
FROM base WHERE {' AND '.join(filtros)}
ORDER BY barridos DESC, Contacto__c"""


def tablas_y_corte(client, mes: str, hoy: date):
    """(intradía, rebancarización, fin exclusivo) del mes."""
    intradia, rebanca = ct.tablas_del_mes(client, mes, hoy)
    hasta = hoy + timedelta(days=1) if mes >= ct.mes_de(hoy) else ct.fin_mes(mes) + timedelta(days=1)
    return intradia, rebanca, hasta


def agregado(client, mes: str, hoy: date, refrescar=False) -> list:
    """Filas {g, o, b, clientes, acuerdos} del mes (en caché como el resto de Contacto)."""
    ttl = ct.TTL_VIVO if mes >= ct.mes_de(hoy) else ct.TTL_CERRADO

    def calcular():
        intradia, rebanca, hasta = tablas_y_corte(client, mes, hoy)
        return ct._filas(client, sql_agregado(intradia, rebanca, mes, hasta))
    return ct._guardado(("intensidad", mes, hoy if mes >= ct.mes_de(hoy) else None), ttl, calcular, refrescar)


# ─────────────────────────────────────────────────────────────────────────────
# Cálculo (puro)
# ─────────────────────────────────────────────────────────────────────────────

def operadores_de(operador) -> list:
    """Operador(es) pedidos: texto 'A,B' o lista → lista sin vacíos (vacía = todos)."""
    if not operador:
        return []
    vals = operador.split(",") if isinstance(operador, str) else operador
    return [v.strip() for v in vals if v and v.strip()]


def filtrar(filas, grupo="", operador="") -> list:
    ops = set(operadores_de(operador))
    return [f for f in filas if (not grupo or f["g"] == grupo) and (not ops or f["o"] in ops)]


def _por_barridos(filas) -> dict:
    out = {}
    for f in filas:
        b = int(f["b"])
        c, a = out.get(b, (0, 0))
        out[b] = (c + int(f["clientes"]), a + int(f["acuerdos"]))
    return out


def cuartil_de(rangos, b: int):
    """Cuartil del valor b con los rangos de la referencia (fuera de rango: el más cercano)."""
    if not rangos:
        return None
    for q, d, h in rangos:
        if d <= b <= h:
            return q
    return rangos[0][0] if b < rangos[0][1] else rangos[-1][0]


def _en_juego(por_b: dict, d: int) -> int:
    """Contactados que llegaron a d barridos sin acuerdo antes de d."""
    return sum(c for b, (c, _) in por_b.items() if b >= d)


def curva(por_b: dict, tramos=(0, 1, 3, 6, 9, 12, 15, 18, 21, 25, 30)) -> list:
    """Por tramo de barridos: acuerdos hechos en el tramo / en juego al entrar."""
    out = []
    for i, d in enumerate(tramos):
        h = tramos[i + 1] - 1 if i + 1 < len(tramos) else TOPE_BARRIDOS
        a = sum(v[1] for b, v in por_b.items() if d <= b <= h)
        j = _en_juego(por_b, d)
        if j:
            out.append({"tramo": f"{d}" if d == h else (f"{d}+" if h == TOPE_BARRIDOS else f"{d}-{h}"),
                        "desde": d, "en_juego": j, "acuerdos": a, "tasa": a / j})
    return out


def prob_hasta(por_b: dict, b: int, meta: int) -> float:
    """Probabilidad histórica de cerrar entre b y meta−1 barridos estando en b sin acuerdo."""
    j = _en_juego(por_b, b)
    if not j or b >= meta:
        return 0.0
    return sum(v[1] for k, v in por_b.items() if b <= k < meta) / j


def techo(curva_: list):
    """Barridos desde los que insistir rinde menos de la mitad del mejor tramo (rendimiento decreciente)."""
    utiles = [t for t in curva_ if t["desde"] >= 1 and t["en_juego"] >= MIN_CLIENTES_CUARTIL]
    if not utiles:
        return None
    pico = max(range(len(utiles)), key=lambda i: utiles[i]["tasa"])
    mitad = utiles[pico]["tasa"] / 2
    for i in range(pico + 1, len(utiles)):
        if all(t["tasa"] < mitad for t in utiles[i:]):
            return utiles[i]["desde"]
    return None


def analizar(ref_filas, act_filas, grupo="", operador="") -> dict:
    """Cuartiles de barridos al acuerdo (referencia), meta y el mes en curso con esos cortes."""
    ref = _por_barridos(filtrar(ref_filas, grupo, operador))
    act = _por_barridos(filtrar(act_filas, grupo, operador))
    rangos = rangos_cuartiles({b: v[1] for b, v in ref.items()})
    tot_ref_a = sum(v[1] for v in ref.values())
    cuartiles = []
    for q, d, h in rangos:
        a = sum(v[1] for b, v in ref.items() if d <= b <= h)
        j = _en_juego(ref, d)
        cuartiles.append({"q": q, "desde": d, "hasta": h, "acuerdos": a, "en_juego": j,
                          "tasa": a / j if j else None, "parte": a / tot_ref_a if tot_ref_a else None})
    meta = cuartiles[2]["desde"] if len(cuartiles) >= 3 else (cuartiles[-1]["desde"] if cuartiles else None)
    if tot_ref_a < MIN_CLIENTES_CUARTIL:
        meta = None

    actual = {x["q"]: {"q": x["q"], "desde": x["desde"], "hasta": x["hasta"], "sin_acuerdo": 0, "con_acuerdo": 0,
                       "faltan": 0, "esperados": 0.0, "por_debajo": meta is not None and x["desde"] < meta}
              for x in cuartiles}
    for b, (c, a) in act.items():
        q = cuartil_de(rangos, b)
        if q is None:
            continue
        r = actual[q]
        r["con_acuerdo"] += a
        r["sin_acuerdo"] += c - a
        if meta is not None and b < meta:
            r["faltan"] += (meta - b) * (c - a)
            r["esperados"] += (c - a) * prob_hasta(ref, b, meta)
    for r in actual.values():
        r["faltan_prom"] = r["faltan"] / r["sin_acuerdo"] if r["sin_acuerdo"] else 0

    tot_ref_c = sum(v[0] for v in ref.values())
    tot_act_c = sum(v[0] for v in act.values())
    tot_act_a = sum(v[1] for v in act.values())
    return {
        "referencia": {"clientes": tot_ref_c, "acuerdos": tot_ref_a, "tasa": tot_ref_a / tot_ref_c if tot_ref_c else None},
        "actual": {"clientes": tot_act_c, "acuerdos": tot_act_a, "sin_acuerdo": tot_act_c - tot_act_a,
                   "tasa": tot_act_a / tot_act_c if tot_act_c else None},
        "cuartiles": cuartiles, "meta": meta, "rangos": [list(r) for r in rangos],
        "actual_cuartiles": [actual[q] for q in sorted(actual)],
        "debajo_meta": sum(r["sin_acuerdo"] for r in actual.values() if r["por_debajo"]),
        "esperados": sum(r["esperados"] for r in actual.values()),
        "curva_ref": curva(ref), "curva_act": curva(act), "techo": techo(curva(ref)),
    }


def por_operador(ref_filas, act_filas, grupo="") -> list:
    """Una fila por operador: su meta, contactados del mes y cuántos están por debajo."""
    ops = sorted({(f["g"], f["o"]) for f in ref_filas + act_filas if (not grupo or f["g"] == grupo)})
    out = []
    for g, o in ops:
        r = analizar(ref_filas, act_filas, g, o)
        if not r["referencia"]["clientes"] and not r["actual"]["clientes"]:
            continue
        out.append({"grupo": g, "operador": o, "ref_contactados": r["referencia"]["clientes"],
                    "ref_acuerdos": r["referencia"]["acuerdos"], "ref_tasa": r["referencia"]["tasa"],
                    "meta": r["meta"], "act_contactados": r["actual"]["clientes"],
                    "act_acuerdos": r["actual"]["acuerdos"], "act_tasa": r["actual"]["tasa"],
                    "debajo_meta": r["debajo_meta"], "esperados": r["esperados"]})
    return sorted(out, key=lambda x: -x["esperados"])


def filas_detalle(filas, rangos, meta) -> list:
    """Filas del Excel con cuartil y barridos que faltan."""
    out = []
    for f in filas:
        b = int(f["barridos"])
        out.append({
            "Contacto__c": f["Contacto__c"], "Name": f.get("Name"), "Operado_Por__c": f["operador"],
            "Grupo": f["grupo"], "Barridos_mes": b, "Cuartil": f"Q{cuartil_de(rangos, b)}" if rangos else "",
            "Barridos_meta": meta, "Barridos_faltan": max(0, meta - b) if meta is not None else None,
            "Ultimo_contacto": f.get("ultimo_contacto"), "Nivel_t": f.get("nivel_t"), "Nivel_p": f.get("nivel_p"),
            "localizado_historico": f.get("localizado_historico"),
        })
    return out


def excel(filas_det, resumen: dict, q="") -> bytes:
    """Excel: hoja Clientes (contactados sin acuerdo, del cuartil q o todos) y hoja Resumen."""
    import io
    import pandas as pd
    det = filas_detalle(filas_det, [tuple(r) for r in resumen["rangos"]], resumen["meta"])
    if q:
        det = [d for d in det if d["Cuartil"] == f"Q{q}"]
    cuart = [{"Cuartil": f"Q{x['q']}", "Barridos desde": x["desde"], "Barridos hasta": x["hasta"],
              "Acuerdos referencia": x["acuerdos"], "En juego al entrar": x["en_juego"],
              "% cierre en el tramo": round(100 * (x["tasa"] or 0), 2)} for x in resumen["cuartiles"]]
    hoy = [{"Cuartil": f"Q{x['q']}", "Contactados sin acuerdo": x["sin_acuerdo"], "Con acuerdo": x["con_acuerdo"],
            "Barridos que faltan (prom.)": round(x["faltan_prom"], 1), "Acuerdos esperados": round(x["esperados"], 1)}
           for x in resumen["actual_cuartiles"]]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame(det, columns=COLUMNAS_DETALLE).to_excel(w, sheet_name="Clientes", index=False)
        pd.DataFrame(cuart).to_excel(w, sheet_name="Resumen", index=False)
        pd.DataFrame(hoy).to_excel(w, sheet_name="Resumen", index=False, startrow=len(cuart) + 3)
        ws = w.sheets["Resumen"]
        ws.cell(row=len(cuart) + 3, column=1, value=f"Mes en curso · meta {resumen['meta']} barridos")
        for hoja in w.sheets.values():
            for col in hoja.columns:
                hoja.column_dimensions[col[0].column_letter].width = 20
    return buf.getvalue()
