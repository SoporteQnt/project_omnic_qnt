"""MANTENIMIENTO Contacto, predictivo 14/12/2026 (jcdelgadillo 14/12/2026). Teléfono: estrategia de Esteban.

Dos tareas: 1.500 LOCALIZADOS sin contacto del mes y 1.000 PERDIDOS de MANTENIMIENTO (Terminator, todas sus
exclusiones + etapa judicial cerrada y asesor de confirmación), sin contactados hoy, sin clientes ya en otra
llamada del Ciclo hoy y sin clientes ya cargados hoy en el marcador (Campanas_Marcador de hoy, Info1).
Uso: python consultas/especial_20261214/mant_contacto_1412.py armar | subir
"""
import os
import sys
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ)
sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo"))
sys.path.insert(0, os.path.join(RAIZ, "consultas", "especial_20261211"))
os.chdir(RAIZ)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pandas as pd
import pytz
from google.cloud import bigquery
from conexion_bigquery import get_bigquery_client
import terminator as tm
import ciclo as ci
from juridico_perdidos_1112 import con_esteban, TEL

ENVIO, FRANJA = date(2026, 12, 14), "PM"
USUARIO = "jcdelgadillo@qnt.com.co"
TAREAS = [("localizado", 1500, "localizados (LOCALIZADO en localizado_historico) sin contacto efectivo este mes"),
          ("perdido", 1000, "perdidos (PERDIDO en localizado_historico)")]


def cargados_hoy(client) -> set:
    sql = """SELECT DISTINCT TRIM(Info1) FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
WHERE Fecha = @d AND Info1 IS NOT NULL"""
    r = client.query(sql, job_config=bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter("d", "DATE", ENVIO)])).result()
    return {x[0] for x in r}


def main():
    accion = sys.argv[1]
    if accion not in ("armar", "subir"):
        sys.exit("Uso: armar | subir")
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(ci.TZ)).date()
    df0 = tm.leer_con_cache(client, hoy, ENVIO, fresco=accion == "subir")
    ocupados = tm.en_tareas(client, ENVIO)
    cargados = cargados_hoy(client)
    print("ya en llamadas del Ciclo hoy:", len(ocupados), "· cargados hoy en el marcador:", len(cargados))
    for sub, n, quienes in TAREAS:
        u = df0[(df0["campana"] == "contacto") & (df0["archivo"] == "MANTENIMIENTO") & (df0["sub"] == sub)]
        # localizados: jcdelgadillo 14/12 «sube los localizados que no han tenido contacto hoy» = aunque ya estén
        # cargados hoy en el marcador o en otra llamada del Ciclo (solo salen los contactados hoy)
        todos = sub == "localizado"
        ya = u["cli"].isin(cargados) & (not todos)
        print(f"\n=== MANTENIMIENTO {sub}: universo {len(u)} · ya cargados hoy en el marcador {int(ya.sum())}")
        b = tm.base_mixta(u[~ya], ["contacto"], "MANTENIMIENTO", "Predictivo", n, set() if todos else ocupados, hoy, ENVIO, "reciente")
        if b.empty:
            print("sin clientes libres: no se arma esta tarea")
            continue
        b = con_esteban(client, b)
        b.attrs["intensidad"] = ""
        fp = dict(b.attrs.get("fuera_previo") or {})
        if ya.sum():
            fp["ya cargados hoy en el marcador"] = int(ya.sum())
        b.attrs["fuera_previo"] = fp
        b.attrs["universo"] = b.attrs.get("universo", 0) + int(ya.sum())
        cond = (f"MANTENIMIENTO {quienes}, los {n} con el último contacto efectivo más reciente; sin contactados hoy, "
                + ("aunque ya estén cargados hoy en el marcador o en otra llamada del Ciclo (pedido de jcdelgadillo para la tarde); " if todos
                   else "sin clientes ya cargados hoy en el marcador ni en otra llamada del Ciclo hoy; ") + TEL)
        f = pd.to_datetime(b["f_ult_contacto"])
        print(f"base: {len(b)} · fuera {b.attrs.get('fuera')} · último contacto de {f.max():%d/%m/%Y} a {f.min():%d/%m/%Y}")
        print("teléfono:", b["Origen"].str.split(":").str[0].value_counts().to_dict())
        print("positivos:", int(b["positivo"].sum()), "· operadores:", b["operador"].value_counts().to_dict())
        desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, cond, tm.estados_telefono(client, b))
        desc[0]["orden"] = "el contacto más reciente primero"
        if accion == "armar":
            print("Excel:", tm.guardar_excel(b, f"mant_{sub}", "MANTENIMIENTO", "Predictivo", ENVIO, FRANJA, desc))
        else:
            r = tm.subir(client, b, "mixta", "MANTENIMIENTO", "Predictivo", ENVIO, FRANJA, USUARIO,
                         f"MANTENIMIENTO 14/12: {n:,} {sub}s con teléfono de Esteban, {'contactados hoy fuera' if todos else 'sin cargados hoy'}".replace(",", "."), cond, desc)
            print(f"SUBIDA: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)
        ocupados |= set(b["cli"])


if __name__ == "__main__":
    main()
