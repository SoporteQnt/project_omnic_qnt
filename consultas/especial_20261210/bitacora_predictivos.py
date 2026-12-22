"""
Bitácora de campañas predictivas (jcdelgadillo 10/12/2026). Fases 1-3 por operación (skill).

Una fila por campaña Predictivo de la skill en el periodo:
  - inventario: ID, nombre, fecha(s), día, hora primera/última llamada, agentes, cómo se cargó
    (Omnic con usuario, o directo en EstaQ), creador EstaQ (si está en la caché de la bitácora);
  - perfil de la base (clientes marcados, intradía de hoy): estado al inicio del mes, etapa
    judicial, mora, saldo, entidad, acuerdo vigente, intención de pago;
  - resultados con las reglas de resultados_marcador (cliente por cliente, sin contar doble):
    contactos SOLO titular (CLIENTE CONTACTADO), acuerdos que generó la campaña y
    recaudo = lo pagado hasta hoy por esos acuerdos (pago → último acuerdo del cliente de los
    30 días antes, si ese acuerdo quedó en la campaña). Sin el camino «pago sin acuerdo».

Uso: python consultas/especial_20261210/bitacora_predictivos.py --skill 9029 --desde 2026-12-01
"""
import argparse
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from google.cloud import bigquery

import dashboard_marcador as dm
import resultados_marcador as rm
from conexion_bigquery import get_bigquery_client

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def sql_resultados(client, desde, hasta, hoy):
    base = rm.sql_marcador(client, desde, hasta, hoy)
    corte = base.index("\nSELECT ev.Fecha AS fecha")
    return base[:corte] + """,
camp_sk AS (
  SELECT DISTINCT CodCampanna AS id FROM `""" + dm.TABLA_MARCADOR + """`
  WHERE Fecha BETWEEN @desde AND @hasta AND Skill = @skill AND Tipo = 'Predictivo'
),
r_con AS (
  SELECT id, COUNT(DISTINCT c) AS contactados_titular,
         COUNT(DISTINCT IF(tipo != 'Recontacto_Mes', c, NULL)) AS primer_contacto_mes,
         COUNT(DISTINCT IF(tipo = 'Nuevo_Localizado', c, NULL)) AS nuevos_localizados
  FROM con_m WHERE dia BETWEEN @desde AND @hasta AND id IN (SELECT id FROM camp_sk) GROUP BY 1
),
r_acu AS (
  SELECT id, COUNT(*) AS acuerdos, COUNT(DISTINCT c) AS clientes_acuerdo, ROUND(SUM(valor)) AS valor_cuota1
  FROM acu_m WHERE en_periodo AND id IN (SELECT id FROM camp_sk) GROUP BY 1
),
r_pag AS (
  SELECT id_a AS id, COUNT(DISTINCT c) AS clientes_pagaron, ROUND(SUM(v)) AS recaudo
  FROM pag_a WHERE k = 'v' AND con_acuerdo AND id_a IN (SELECT id FROM camp_sk) AND fecha >= @desde GROUP BY 1
),
cli_sk AS (
  SELECT CodCampanna AS id, TRIM(Info1) AS c, MIN(Fecha) AS f FROM `""" + dm.TABLA_MARCADOR + """`
  WHERE Fecha BETWEEN @desde AND @hasta AND CodCampanna IN (SELECT id FROM camp_sk) GROUP BY 1, 2
),
r_otro AS (
  SELECT k.id, COUNT(DISTINCT a.c) AS clientes_acuerdo_otro_canal
  FROM cli_sk k JOIN acu_m a ON a.c = k.c AND a.en_periodo AND a.fecha >= k.f AND IFNULL(a.id, '') != k.id
  GROUP BY 1
)
SELECT s.id AS campana_id, r_con.* EXCEPT(id), r_acu.* EXCEPT(id), r_pag.* EXCEPT(id), r_otro.* EXCEPT(id)
FROM camp_sk s LEFT JOIN r_con USING (id) LEFT JOIN r_acu USING (id) LEFT JOIN r_pag USING (id) LEFT JOIN r_otro USING (id)"""


SQL_OPERACION = """
WITH m AS (
  SELECT DISTINCT * FROM `""" + dm.TABLA_MARCADOR + """`
  WHERE Fecha BETWEEN @desde AND @hasta AND CodCampanna IN (SELECT DISTINCT CodCampanna FROM `""" + dm.TABLA_MARCADOR + """`
                        WHERE Fecha BETWEEN @desde AND @hasta AND Skill = @skill AND Tipo = 'Predictivo')
)
SELECT CodCampanna AS campana_id,
  TRIM(REGEXP_REPLACE(ANY_VALUE(Nombre), r'\\s+', ' ')) AS nombre,
  MIN(Fecha) AS fecha, MAX(Fecha) AS fecha_fin, COUNT(DISTINCT Fecha) AS dias_marcando,
  FORMAT_DATETIME('%H:%M', MIN(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', COALESCE(NULLIF(Fecha_Llamada, ''), FechaMod)))) AS primera_llamada,
  FORMAT_DATETIME('%H:%M', MAX(SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', COALESCE(NULLIF(Fecha_Llamada, ''), FechaMod)))) AS ultima_llamada,
  SAFE_CAST(MAX(TotalBase) AS INT64) AS total_base_estaq,
  COUNT(DISTINCT Info1) AS clientes_marcados,
  COUNT(DISTINCT IF(resultado NOT IN ('No Marcado', 'Pendiente Marcar'), Info1, NULL)) AS clientes_tomados,
  SUM(SAFE_CAST(conteo_llamadas AS INT64)) AS llamadas,
  COUNT(DISTINCT IF(resultado = 'Predictivo - Contesto Agente', Info1, NULL)) AS clientes_con_asesor,
  COUNT(DISTINCT IF(resultado = 'Maquina Contestadora', Info1, NULL)) AS maquina,
  COUNT(DISTINCT IF(resultado = 'Marcado, no contestado', Info1, NULL)) AS no_contesto,
  COUNT(DISTINCT NULLIF(Agente, '')) AS agentes
FROM m GROUP BY 1"""

SQL_PERFIL = """
WITH m AS (
  SELECT DISTINCT CodCampanna AS id, TRIM(Info1) AS c FROM `""" + dm.TABLA_MARCADOR + """`
  WHERE Fecha BETWEEN @desde AND @hasta AND IFNULL(TRIM(Info1), '') != ''
    AND CodCampanna IN (SELECT DISTINCT CodCampanna FROM `""" + dm.TABLA_MARCADOR + """`
                        WHERE Fecha BETWEEN @desde AND @hasta AND Skill = @skill AND Tipo = 'Predictivo')
),
i AS (
  SELECT Contacto__c, ANY_VALUE(Estado_Contacto_Inicio_Mes) AS est, ANY_VALUE(Etapa_Judicial__c) AS etapa,
         ANY_VALUE(SAFE_CAST(Altura_mora AS FLOAT64)) AS mora, ANY_VALUE(SAFE_CAST(Saldo_Capital_cliente AS FLOAT64)) AS saldo,
         ANY_VALUE(Entidad_principal) AS entidad, ANY_VALUE(SAFE_CAST(Acuerdos_vigentes AS FLOAT64)) AS acu_vig,
         ANY_VALUE(nivel_intencion_pago) AS intencion, ANY_VALUE(Operado_Por__c) AS operador,
         ANY_VALUE(Resultado_Principal__c_ultima_gestion) AS ult_res
  FROM `""" + dm.TABLA_INTRADIA + """` GROUP BY 1
),
x AS (SELECT m.id, i.* FROM m LEFT JOIN i ON i.Contacto__c = m.c),
top AS (
  SELECT id, campo, STRING_AGG(FORMAT('%s %d%%', v, CAST(ROUND(100 * n / tot) AS INT64)), ' · ' ORDER BY n DESC LIMIT 3) AS txt
  FROM (
    SELECT id, campo, v, COUNT(*) n, SUM(COUNT(*)) OVER (PARTITION BY id, campo) tot FROM (
      SELECT id, 'est' campo, IFNULL(est, 'SIN DATO') v FROM x UNION ALL
      SELECT id, 'etapa', IFNULL(NULLIF(etapa, ''), 'Sin etapa') FROM x UNION ALL
      SELECT id, 'entidad', IFNULL(entidad, 'SIN DATO') FROM x UNION ALL
      SELECT id, 'operador', IFNULL(operador, 'SIN DATO') FROM x UNION ALL
      SELECT id, 'intencion', IFNULL(CAST(intencion AS STRING), 'SIN DATO') FROM x)
    GROUP BY 1, 2, 3)
  GROUP BY 1, 2
)
SELECT x.id AS campana_id,
  ANY_VALUE((SELECT txt FROM top t WHERE t.id = x.id AND campo = 'est')) AS estado_inicio_mes,
  ANY_VALUE((SELECT txt FROM top t WHERE t.id = x.id AND campo = 'etapa')) AS etapa_judicial,
  ANY_VALUE((SELECT txt FROM top t WHERE t.id = x.id AND campo = 'entidad')) AS entidad,
  ANY_VALUE((SELECT txt FROM top t WHERE t.id = x.id AND campo = 'operador')) AS operador,
  ANY_VALUE((SELECT txt FROM top t WHERE t.id = x.id AND campo = 'intencion')) AS intencion_pago,
  ROUND(APPROX_QUANTILES(mora, 2)[OFFSET(1)]) AS mora_mediana,
  ROUND(APPROX_QUANTILES(saldo, 2)[OFFSET(1)]) AS saldo_mediano,
  ROUND(100 * COUNTIF(acu_vig > 0) / COUNT(*), 1) AS pct_con_acuerdo_vigente
FROM x GROUP BY 1"""


def correr(client, sql, params):
    return client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).to_dataframe()


def omnic_cargues():
    con = sqlite3.connect(RAIZ / "app.db")
    df = pd.read_sql("SELECT campana_id, usuario, enviados, consulta_sql, programacion_id FROM ivr_cargues "
                     "WHERE estado = 'cargado' AND campana_id IS NOT NULL", con)
    return df.drop_duplicates("campana_id", keep="last").set_index("campana_id")


def creadores_cache():
    try:
        return json.loads((RAIZ / "logs/bitacora/creadores_estaq.json").read_text(encoding="utf-8"))["campanas"]
    except Exception:
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default="9029")
    ap.add_argument("--desde", default="2026-12-01")
    ap.add_argument("--hasta", default=date.today().isoformat())
    ap.add_argument("--salida", default="")
    a = ap.parse_args()
    desde, hasta, hoy = date.fromisoformat(a.desde), date.fromisoformat(a.hasta), date.today()
    client = get_bigquery_client()
    p = [bigquery.ScalarQueryParameter("desde", "DATE", desde), bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
         bigquery.ScalarQueryParameter("skill", "STRING", a.skill)]
    p_res = dm._parametros_filtro(desde, hasta, "", "", "", [], [], False) + [
        bigquery.ScalarQueryParameter("ini", "DATE", desde - timedelta(days=rm.VENTANA_PAGO)),
        bigquery.ScalarQueryParameter("skill", "STRING", a.skill)]
    op = correr(client, SQL_OPERACION, p)
    perfil = correr(client, SQL_PERFIL, p)
    res = correr(client, sql_resultados(client, desde, hasta, hoy), p_res)
    df = op.merge(perfil, on="campana_id", how="left").merge(res, on="campana_id", how="left")
    df["dia_semana"] = pd.to_datetime(df["fecha"]).dt.dayofweek.map(lambda d: DIAS[d])
    om, cre = omnic_cargues(), creadores_cache()
    df["cargada_desde"] = df["campana_id"].map(lambda i: "Omnic" if i in om.index else "EstaQ directo")
    df["quien_cargo"] = df["campana_id"].map(lambda i: om.loc[i, "usuario"] if i in om.index else (cre.get(i) or "pendiente EstaQ"))
    df["consulta_omnic"] = df["campana_id"].map(lambda i: om.loc[i, "consulta_sql"] if i in om.index else "")
    for c in ["contactados_titular", "primer_contacto_mes", "nuevos_localizados", "acuerdos", "clientes_acuerdo",
              "valor_cuota1", "clientes_pagaron", "recaudo", "clientes_acuerdo_otro_canal"]:
        df[c] = df[c].fillna(0)
    df["pct_contacto"] = (100 * df["contactados_titular"] / df["clientes_tomados"].where(df["clientes_tomados"] > 0)).round(1)
    df["pct_acuerdo_contacto"] = (100 * df["acuerdos"] / df["contactados_titular"].where(df["contactados_titular"] > 0)).round(1)
    df = df.sort_values(["fecha", "primera_llamada"])
    df["tipo_base"] = df.apply(tipo_base, axis=1)
    df["perfil_base"] = df.apply(descripcion, axis=1)
    import inferir_filtros
    reglas = inferir_filtros.describir(client, df["campana_id"].tolist())
    reglas["pct_cargado_explicado"] = reglas[["pct_cargado_de_los_que_cumplen", "pct_cargado_entre_las_partes",
                                              "pct_cargado_sin_los_excluidos"]].max(axis=1)
    df = df.merge(reglas[["campana_id", "regla_deducida", "cobertura_base", "quien_quedo_fuera",
                          "pct_cargado_de_los_que_cumplen", "pct_cargado_entre_las_partes",
                          "pct_cargado_sin_los_excluidos", "pct_cargado_explicado", "pct_en_otro_predictivo_7d"]],
                  on="campana_id", how="left")
    import tareas_analitica
    tar = tareas_analitica.de_tareas(client, df["campana_id"].tolist(), desde)
    df = df.merge(tar, on="campana_id", how="left")
    df["es_de_analitica"] = df["es_de_analitica"].fillna(False).astype(bool)
    rec = tareas_analitica.recicladas(client, df.loc[~df["es_de_analitica"], "campana_id"].tolist(), desde)
    df = df.merge(rec, on="campana_id", how="left") if len(rec) else df.assign(pct_reciclado=None, descripcion_reciclada="")
    reciclada = ~df["es_de_analitica"] & (df["pct_reciclado"].fillna(0) >= tareas_analitica.MINIMO)
    # La descripción principal es siempre la deducida; la tarea de Analítica queda como comparación
    df["descripcion_base"] = df["regla_deducida"]
    df["tarea_comparacion"] = ""
    df.loc[reciclada, "tarea_comparacion"] = "Reutiliza: " + df["descripcion_reciclada"].astype(str)
    df.loc[df["es_de_analitica"], "tarea_comparacion"] = df["descripcion_tarea"]
    df["pct_en_tarea"] = df["pct_campana_en_tarea"].where(df["es_de_analitica"], df["pct_reciclado"].where(reciclada))
    df["tarea_txt"] = df.apply(lambda f: f"{f.tarea} ({f.tarea_usuario}, {f.tarea_fecha})" if f.es_de_analitica else "", axis=1)
    salida = a.salida or str(Path.home() / "Downloads" / f"bitacora_predictivos_{a.skill}_{desde:%Y%m%d}_{hasta:%Y%m%d}.xlsx")
    escribir_excel(df, salida, a.skill, desde, hasta)
    print("Excel:", salida)
    print(df[list(TITULOS)[:3] + ["contactados_titular", "acuerdos", "recaudo"]].to_string())

def _top(txt):
    return str(txt or "").split(" · ")[0]


def tipo_base(f):
    """Tipo de base por el estado de sus clientes al inicio del mes (no por el nombre)."""
    est, n = _top(f.get("estado_inicio_mes")), str(f.get("nombre") or "").upper()
    if "CAID" in n:
        return "Caídos"
    if "RECUP" in n or "ACUPAGO" in n:
        return "Recuperación / acuerdos"
    return {"NO_LOCALIZADO": "No localizados (localización)", "PERDIDO": "Perdidos (re contacto)",
            "LOCALIZADO": "Localizados (contacto / venta)"}.get(est.rsplit(" ", 1)[0], "Mixta")


def _millones(v):
    return "" if pd.isna(v) else f"${v / 1e6:,.1f} M".replace(",", "X").replace(".", ",").replace("X", ".")


def descripcion(f):
    partes = [f"Estado: {f.get('estado_inicio_mes') or 's/d'}", f"Etapa judicial: {f.get('etapa_judicial') or 's/d'}",
              f"Saldo mediano {_millones(f.get('saldo_mediano'))}"]
    if not pd.isna(f.get("mora_mediana")):
        partes.append(f"Mora mediana {int(f['mora_mediana'])} días")
    partes += [f"Intención: {f.get('intencion_pago') or 's/d'}", f"{f.get('pct_con_acuerdo_vigente') or 0}% con acuerdo vigente"]
    return " | ".join(partes)


TITULOS = {
    "fecha": "Fecha", "dia_semana": "Día", "campana_id": "ID campaña", "nombre": "Campaña",
    "quien_cargo": "Quién la cargó", "cargada_desde": "Cargada desde", "tipo_base": "Tipo de base",
    "descripcion_base": "Descripción de la base",
    "cobertura_base": "% de la base que cumple la descripción",
    "quien_quedo_fuera": "Quién quedó por fuera (de los que cumplen la descripción)",
    "pct_cargado_explicado": "% cargado explicado",
    "pct_cargado_de_los_que_cumplen": "% cargado de los que cumplen (sin explicar)",
    "pct_cargado_entre_las_partes": "% cargado contando todas las partes de la lista",
    "pct_cargado_sin_los_excluidos": "% cargado sin los que quedaron por fuera",
    "tarea_txt": "Tarea de Analítica (comparación)",
    "tarea_comparacion": "Descripción de la tarea de Analítica (comparación)",
    "pct_en_tarea": "% de la campaña en la tarea",
    "pct_en_otro_predictivo_7d": "% que venía de otro predictivo (7 días)",
    "perfil_base": "Perfil de la base (apoyo)",
    "primera_llamada": "Primera llamada", "ultima_llamada": "Última llamada", "dias_marcando": "Días marcando",
    "total_base_estaq": "Registros cargados", "clientes_marcados": "Clientes marcados", "llamadas": "Llamadas",
    "clientes_con_asesor": "Pasaron a asesor", "maquina": "Máquina", "no_contesto": "No contestó",
    "agentes": "Agentes", "contactados_titular": "Contactos titular", "nuevos_localizados": "Nuevos localizados",
    "pct_contacto": "% contacto (sobre marcados)", "acuerdos": "Acuerdos", "valor_cuota1": "Valor acuerdos (cuota 1)",
    "pct_acuerdo_contacto": "% acuerdo / contacto", "clientes_pagaron": "Clientes que pagaron",
    "recaudo": "Recaudo a hoy", "clientes_acuerdo_otro_canal": "Sus clientes con acuerdo por otro canal",
    "operador": "Operador", "estado_inicio_mes": "Estado inicio de mes", "etapa_judicial": "Etapa judicial",
    "entidad": "Entidad", "intencion_pago": "Intención de pago", "mora_mediana": "Mora mediana",
    "saldo_mediano": "Saldo mediano", "pct_con_acuerdo_vigente": "% con acuerdo vigente",
    "consulta_omnic": "Consulta (si se cargó desde Omnic)",
}
SUMAS = ["total_base_estaq", "clientes_marcados", "llamadas", "clientes_con_asesor", "contactados_titular",
         "nuevos_localizados", "acuerdos", "valor_cuota1", "recaudo", "clientes_acuerdo_otro_canal"]

REGLAS = [
    ("Campañas", "Tipo Predictivo de SalesForce.Campanas_Marcador con alguna llamada de la skill indicada. La skill solo viene en "
                 "las llamadas que atendió un asesor; las cifras se toman de todos los registros de la campaña."),
    ("Quién la cargó", "Usuario de Omnic si se cargó desde Omnic (ivr_cargues); si no, el creador en EstaQ (pendiente: "
                       "se lee de EstaQ fuera de horario para no cortar cargas)."),
    ("Descripción de la base", "Filtros con que se armó la base, deducidos comparando sus clientes con todos los clientes de "
     "Jurídico el día de la campaña: operador, estado, último contacto/gestión/acuerdo por meses, saldo en millones, barridos "
     "del mes anterior, caído (regla oficial), IVR que respondió, explicación del último contacto, intención. Incluye «parte k "
     "de n de la misma lista» (campañas del mismo día con el mismo nombre salvo el número y sin clientes en común; la regla "
     "se deduce con la lista completa) y «misma base que la campaña X» (recarga: al menos 90 % de la base ya estaba en una "
     "campaña de los 7 días anteriores). No es la consulta original: es lo que tienen en común los clientes cargados."),
    ("% de la base que cumple la descripción", "Si la descripción es cierta para la base. Meta: 90 % o más."),
    ("Quién quedó por fuera", "Entre los clientes que cumplen la descripción, los que la operación no cargó y por qué: «sin los "
     "que ya estaban en otra campaña JUD que salió antes ese día» (no repite clientes en el día), «sin acuerdo pendiente o "
     "vigente», «sin caídos», «sin etapa judicial cerrada», «sin los que respondieron el IVR X», «solo los marcados en los 3 días "
     "anteriores», «solo intención I1», y el orden con que tomó los primeros cuando cortó por tamaño. Se revisan también "
     "pagos del mes y teléfonos sin marcar (desconectado, equivocado, tutela, lista negra: foto de hoy ajustada a la fecha)."),
    ("% cargado explicado", "El mayor entre: % cargado de los que cumplen la descripción, el mismo % contando todas las partes "
     "de la lista, y el % cargado tras quitar a los que quedaron por fuera. Alto (90 % o más) = sabemos qué se cargó y qué no."),
    ("Tarea de Analítica (comparación)", "Si al menos el 90 % de los clientes está en una tarea guardada de Analítica (Ciclo, "
     "Terminator, Excel) de hasta 7 días antes, o en hasta 3 tareas de los últimos 45 días (reutiliza). Solo para comparar."),
    ("% que venía de otro predictivo (7 días)", "Clientes de la base que ya estuvieron en otra campaña predictiva en los 7 "
     "días anteriores (reciclaje de bases)."),
    ("Perfil de la base (apoyo)", "Perfil de los clientes marcados con el intradía de hoy: estado al inicio del mes, etapa "
                               "judicial, saldo y mora medianos, intención de pago, % con acuerdo vigente (3 valores más frecuentes)."),
    ("Contactos titular", "Clientes con gestión CLIENTE CONTACTADO atribuida a la campaña (regla de resultados_marcador: la "
                          "última llamada del día con asesor o interacción amarrada a esa gestión). No incluye terceros."),
    ("Acuerdos", "Acuerdos del comité que generó la campaña: la gestión contactada de hasta 90 min antes del acuerdo, y esa "
                 "gestión la generó una llamada de la campaña. Cada acuerdo cuenta en una sola campaña."),
    ("Recaudo a hoy", "Pagos hasta hoy cuyo último acuerdo del cliente (30 días antes) quedó en la campaña. Solo pagos de "
                      "acuerdos que generó la campaña."),
    ("Sus clientes con acuerdo por otro canal", "Contexto: clientes de la campaña que hicieron un acuerdo desde el día de la "
                                                "campaña, generado por otro canal u otra campaña (inbound, WhatsApp...)."),
]


def escribir_excel(df, salida, skill, desde, hasta):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    det = df[[c for c in TITULOS if c in df.columns]].rename(columns=TITULOS)
    det["Fecha"] = pd.to_datetime(det["Fecha"]).dt.date

    def resumen(por, titulo):
        g = df.groupby(por).agg(campanas=("campana_id", "count"), **{c: (c, "sum") for c in SUMAS}).reset_index()
        g["pct_contacto"] = (100 * g["contactados_titular"] / g["clientes_marcados"]).round(2)
        return g.rename(columns={**TITULOS, por: titulo, "campanas": "Campañas"})
    orden = {d: i for i, d in enumerate(DIAS)}
    por_dia = resumen("dia_semana", "Día").sort_values("Día", key=lambda s: s.map(orden))
    por_tipo = resumen("tipo_base", "Tipo de base").sort_values("% contacto (sobre marcados)", ascending=False)
    por_quien = resumen("quien_cargo", "Quién la cargó")
    with pd.ExcelWriter(salida, engine="openpyxl") as w:
        det.to_excel(w, sheet_name="Bitácora", index=False, startrow=2)
        por_tipo.to_excel(w, sheet_name="Por tipo de base", index=False)
        por_dia.to_excel(w, sheet_name="Por día", index=False)
        por_quien.to_excel(w, sheet_name="Por quién cargó", index=False)
        pd.DataFrame(REGLAS, columns=["Columna", "Regla"]).to_excel(w, sheet_name="Reglas", index=False)
        ws = w.sheets["Bitácora"]
        ws["A1"] = f"Bitácora de campañas predictivas · skill {skill} · {desde:%d/%m/%Y} a {hasta:%d/%m/%Y}"
        ws["A1"].font = Font(bold=True, size=13)
        for nombre, hoja in w.sheets.items():
            fila = 3 if nombre == "Bitácora" else 1
            for celda in hoja[fila]:
                celda.font = Font(bold=True)
                celda.fill = PatternFill("solid", fgColor="DDEBF7")
                celda.alignment = Alignment(wrap_text=True, vertical="top")
            for i, col in enumerate(hoja.iter_cols(min_row=fila), 1):
                largo = max(len(str(c.value or "")) for c in col[:60])
                hoja.column_dimensions[get_column_letter(i)].width = min(max(10, largo + 2), 60)
                for c in col[1:]:
                    if isinstance(c.value, (int, float)) and abs(c.value) >= 1000:
                        c.number_format = "#,##0"
            hoja.freeze_panes = hoja.cell(row=fila + 1, column=5 if nombre == "Bitácora" else 2)
        for letra, ancho in (("H", 90), ("J", 70), ("O", 70)):
            ws.column_dimensions[letra].width = ancho
            for c in ws[letra]:
                c.alignment = Alignment(wrap_text=True, vertical="top")


if __name__ == "__main__":
    main()
