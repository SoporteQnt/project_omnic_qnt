"""EXTERNOS y JURÍDICO, predictivo 05/12/2026 AM (jcdelgadillo 05/12/2026). Teléfono: estrategia de Esteban.

Universo: Terminator, campaña Contacto (todas sus exclusiones: paz y salvo, mora -99, pagó este mes, acuerdo al día,
etapa judicial cerrada en Jurídico, contactados hoy...).
  EXT P1   (solo Excel): EXTERNOS, LOCALIZADO sin contacto en diciembre, Nivel_p = P1; los 200 con el contacto más
           reciente. Excel con Consecutivo, Telefono, Contacto__c, Operador.
  EXT resto (Ciclo, una sola tarea de todos los operadores externos): el resto de los LOCALIZADOS sin contacto en
           diciembre. Orden: contacto más reciente primero.
  JUR loc  (Ciclo): JURÍDICO, LOCALIZADO sin contacto en diciembre; los 2.000 con menos barridos en noviembre
           (Num_Barridos_mes del cierre Tablas_Mensuales.Campanas_intradia_2026_11; empate: contacto más reciente),
           ordenados por último contacto, el más reciente primero.
  JUR perd (Ciclo): JURÍDICO, LOCALIZADO al cierre de noviembre y PERDIDO hoy (quedaron perdidos este mes).
           Orden: contacto más reciente primero.
Uso: python consultas/especial_20261205/externos_juridico_0512.py armar | subir
"""
import os
import sys
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo"))
os.chdir(RAIZ)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pandas as pd
import pytz
from conexion_bigquery import get_bigquery_client
import terminator as tm
import ciclo as ci
import bases as bs

P = "capable-arbor-209819"
ENVIO, FRANJA = date(2026, 12, 5), "AM"
USUARIO = "jcdelgadillo@qnt.com.co"
N_P1, N_JUR = 200, 2000
tm.TOPE["Predictivo"] = 20000   # una sola tarea con todo el resto de EXTERNOS (pedido del 05/12)

SQL_EXTRA = f"""
WITH hoy AS (
  SELECT Contacto__c AS cli, ANY_VALUE(Nivel_p) AS nivel_p FROM `{P}.Campanas.Campanas_intradia` GROUP BY 1
),
nov AS (
  SELECT Contacto__c AS cli, MAX(SAFE_CAST(Num_Barridos_mes AS FLOAT64)) AS barridos_nov,
         LOGICAL_OR(localizado_historico = 'LOCALIZADO') AS loc_nov
  FROM `{P}.Tablas_Mensuales.Campanas_intradia_2026_11` GROUP BY 1
)
SELECT hoy.cli, hoy.nivel_p, IFNULL(nov.barridos_nov, 0) AS barridos_nov, IFNULL(nov.loc_nov, FALSE) AS loc_nov
FROM hoy LEFT JOIN nov USING (cli)"""


def con_esteban(client, b: pd.DataFrame) -> pd.DataFrame:
    t, _ = bs.telefonos(client, b["cli"].tolist())
    t = t.rename(columns={"Contacto__c": "cli", "Telefono": "TelE"})[["cli", "TelE", "Tipo_telefono"]]
    attrs = dict(b.attrs)
    b = b.merge(t, on="cli", how="left")
    usa = b["TelE"].notna()
    b.loc[usa, "Origen"] = "Estrategia Esteban: " + b.loc[usa, "Tipo_telefono"].astype(str)
    b.loc[usa, "Telefono"] = b.loc[usa, "TelE"]
    b = b.drop(columns=["TelE", "Tipo_telefono"])
    b.attrs = attrs
    return b


TAREA_EXT = "5297a49825cc405fab88591ae0ec2a6c"   # la de 7.989 subida a las 6:40, reemplazada por 6 partes
PARTES = 6


def subir_partes(client, resto: pd.DataFrame, n_p1: int):
    """Las 6 tareas de EXTERNOS: bloques seguidos en el orden de la base, cada una con su nombre en EstaQ."""
    import json
    import uuid
    import numpy as np
    import ciclo_bq as cb
    trozos = np.array_split(np.arange(len(resto)), PARTES)
    for k, idx in enumerate(trozos, 1):
        b = resto.iloc[idx].copy()
        b.attrs = {**resto.attrs, "intensidad": "", "universo": len(resto),
                   "fuera": {**resto.attrs.get("fuera", {}), f"van en las otras {PARTES - 1} partes": len(resto) - len(b)}}
        cond = (f"EXTERNOS parte {k} de {PARTES} (todos los operadores externos): LOCALIZADO sin contacto en diciembre, "
                f"sin los {n_p1} P1 que van aparte; el contacto más reciente primero (la parte 1 la más reciente); "
                "teléfono de la estrategia de Esteban")
        desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, cond, tm.estados_telefono(client, b))
        desc[0]["orden"] = "el contacto más reciente primero"
        etapas = tm.etapas_de(b)
        pid = f"terminator-{uuid.uuid4().hex[:6]}|EXTERNOS|{ENVIO.isoformat()}|{FRANJA}|{tm.tipo_tarea('mixta', 'Predictivo', FRANJA, etapas)}"
        nueva = {"propuesta_id": pid, "fecha_envio": ENVIO, "franja": FRANJA, "usuario": USUARIO,
                 "nombre": f"EXTERNOS · Mañana · Contacto localizados · Parte {k} de {PARTES} · Predictivo (Terminator)",
                 "archivo": "EXTERNOS", "grupo": b["grupo"].iloc[0], "etapas": etapas,
                 "estrategia": tm.texto_descripcion(desc),
                 "pedido": json.dumps({"terminator": "mixta", "condiciones": cond, "descripcion": desc,
                                       "nombre_estaq": f"SATELITE GENERAL ANALITICA AM SINC P{k}"}, ensure_ascii=False),
                 "canal": "Predictivo", "telefono": "recomendado", "origen": "terminator",
                 "motivo": f"EXTERNOS 05/12 AM: localizados sin contacto en diciembre, parte {k} de {PARTES}"}
        r = cb.guardar(client, [nueva], {pid: tm.a_ciclo(b)})[0]
        print(f"SUBIDA parte {k}: {r['id']} · {r['registros']} registros · operadores {b['operador'].value_counts().to_dict()}", flush=True)


def main():
    accion = sys.argv[1]
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(ci.TZ)).date()
    if accion == "partir6":   # jcdelgadillo 05/12 08:00: la de EXTERNOS se cambia por 6 tareas
        import ciclo_bq as cb
        print("cancelada la tarea de EXTERNOS de 7.989:", cb.cancelar(client, TAREA_EXT, USUARIO))
    j = client.query(SQL_EXTRA)
    extra = j.to_dataframe()
    print(f"Nivel P / barridos nov: {len(extra)} clientes ({bs._gb(j)} GB)")

    df = tm.leer_con_cache(client, hoy, ENVIO, fresco=accion == "subir").merge(extra, on="cli", how="left")
    ocupados = tm.en_tareas(client, ENVIO)
    print("ya en llamadas del Ciclo el 05/12:", len(ocupados))
    cont = df[df["campana"] == "contacto"]
    reciente = lambda d: d.assign(_f=pd.to_datetime(d["f_ult_contacto"])).sort_values(
        ["_f", "cli"], ascending=[False, True], na_position="last").drop(columns="_f")

    # --- EXTERNOS: una sola tarea para todos los operadores externos
    ext = cont[(cont["grupo"] == "SATELITES") & (cont["sub"] == "localizado")].assign(archivo="EXTERNOS")
    print(f"\nEXTERNOS localizados sin contacto en dic (Terminator): {len(ext)} · P1: {(ext['nivel_p'] == 'P1').sum()}")
    b_ext = tm.base_mixta(ext, ["contacto"], "EXTERNOS", "Predictivo", 20000, ocupados, hoy, ENVIO, "reciente")
    b_ext = con_esteban(client, b_ext)
    p1 = reciente(b_ext[b_ext["nivel_p"] == "P1"]).head(N_P1)
    resto = reciente(b_ext[~b_ext["cli"].isin(p1["cli"])])
    resto.attrs = dict(b_ext.attrs)
    print(f"  P1 (Excel): {len(p1)} · resto (Ciclo): {len(resto)} · fuera {b_ext.attrs.get('fuera')}")
    print("  resto por operador:", resto["operador"].value_counts().to_dict())
    ocupados |= set(p1["cli"]) | set(resto["cli"])
    if accion == "partir6":
        subir_partes(client, resto, len(p1))
        return

    # --- JURÍDICO localizados con menos barridos en noviembre
    jl = cont[(cont["archivo"] == "JURIDICO") & (cont["sub"] == "localizado")]
    b_jl = tm.base_mixta(jl, ["contacto"], "JURIDICO", "Predictivo", 20000, ocupados, hoy, ENVIO, "reciente")
    b_jl = b_jl.assign(_f=pd.to_datetime(b_jl["f_ult_contacto"])).sort_values(
        ["barridos_nov", "_f", "cli"], ascending=[True, False, True], na_position="last")
    attrs = dict(b_jl.attrs)
    corte = b_jl["barridos_nov"].iloc[min(N_JUR, len(b_jl)) - 1] if len(b_jl) else None
    sobran = max(0, len(b_jl) - N_JUR)
    b_jl = reciente(b_jl.head(N_JUR).drop(columns="_f"))
    attrs["fuera"] = {**attrs.get("fuera", {}), **({"más barridos en noviembre (no entran en los 2.000)": sobran} if sobran else {})}
    b_jl.attrs = attrs
    b_jl = con_esteban(client, b_jl)
    print(f"\nJURÍDICO localizados sin contacto en dic: {len(jl)} → {len(b_jl)} (hasta {corte:g} barridos en nov) · fuera {b_jl.attrs.get('fuera')}")
    print("  barridos nov en la base:", b_jl["barridos_nov"].value_counts().sort_index().to_dict())
    ocupados |= set(b_jl["cli"])

    # --- JURÍDICO perdidos este mes
    jp = cont[(cont["archivo"] == "JURIDICO") & (cont["sub"] == "perdido") & cont["loc_nov"].fillna(False)]
    b_jp = con_esteban(client, tm.base_mixta(jp, ["contacto"], "JURIDICO", "Predictivo", 20000, ocupados, hoy, ENVIO, "reciente"))
    print(f"\nJURÍDICO perdidos este mes (localizado al cierre de nov): {len(jp)} → {len(b_jp)} · fuera {b_jp.attrs.get('fuera')}")

    for b in (resto, b_jl, b_jp):
        print("  teléfono:", b["Origen"].str.split(":").str[0].value_counts().to_dict())

    # Excel de los 200 P1
    carpeta = os.path.join(os.path.expanduser("~"), "Downloads", "Terminator_05-12-2026")
    os.makedirs(carpeta, exist_ok=True)
    x = p1.reset_index(drop=True)
    x = pd.DataFrame({"Consecutivo": range(1, len(x) + 1), "Telefono": x["Telefono"], "Contacto__c": x["cli"], "Operador": x["operador"]})
    ruta = os.path.join(carpeta, "EXTERNOS_P1_200_Predictivo_AM_05-12.xlsx")
    x.to_excel(ruta, index=False, sheet_name="Base")
    print("\nExcel P1:", ruta)

    tareas = [
        ("EXTERNOS", resto, "ext", "EXTERNOS (todos los operadores externos en una tarea): LOCALIZADO sin contacto en diciembre, "
         f"sin los {len(p1)} P1 que van aparte; el contacto más reciente primero; teléfono de la estrategia de Esteban",
         "EXTERNOS 05/12 AM: resto de localizados sin contacto en diciembre", "el contacto más reciente primero"),
        ("JURIDICO", b_jl, "jur_loc", f"JURÍDICO: LOCALIZADO sin contacto en diciembre, los {N_JUR} con menos barridos en noviembre "
         f"(cierre del intradía de nov, hasta {corte:g}); ordenados por último contacto, el más reciente primero; teléfono de la estrategia de Esteban",
         "JURÍDICO 05/12 AM: localizados con menor intensidad en noviembre", "último contacto más reciente primero"),
        ("JURIDICO", b_jp, "jur_perd", "JURÍDICO: quedaron perdidos este mes (LOCALIZADO al cierre de noviembre y PERDIDO hoy; "
         "último contacto en mayo 2026); el contacto más reciente primero; teléfono de la estrategia de Esteban",
         "JURÍDICO 05/12 AM: perdidos de este mes", "el contacto más reciente primero"),
    ]
    for archivo, b, etq, cond, motivo, orden in tareas:
        b.attrs["intensidad"] = ""
        desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, cond, tm.estados_telefono(client, b))
        desc[0]["orden"] = orden
        if accion == "armar":
            print(f"{etq}:", tm.guardar_excel(b, etq, archivo, "Predictivo", ENVIO, FRANJA, desc))
        else:
            r = tm.subir(client, b, "mixta", archivo, "Predictivo", ENVIO, FRANJA, USUARIO, motivo, cond, desc)
            print(f"SUBIDA {etq}: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)


if __name__ == "__main__":
    main()
