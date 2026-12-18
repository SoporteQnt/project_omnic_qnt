"""EXTERNOS: 3 estrategias × 4 operadores, predictivo 11/12/2026 AM (jcdelgadillo 11/12/2026). Teléfono: estrategia de Esteban.

Operadores externos con clientes hoy: QNT_COBRO, AVALOGIC, CYC, AYS (QNT_COBRO_2 no tiene clientes en el intradía).
Universo: Terminator (todas sus exclusiones: paz y salvo, mora -99, pagó este mes, acuerdo al día, contactados hoy...).
  loc     Contacto · LOCALIZADO sin contacto este mes, último contacto efectivo 01/06–31/07/2026 (a punto de perderse:
          los de junio pasan a PERDIDO el 1/01). Orden de Terminator.
  perd    Contacto · PERDIDO con último contacto 01/03–31/05/2026 (se perdieron el 1/10, 1/11 y 1/12).
  caidos  Caídos de Terminator (lógica oficial, primera cuota sin cubrir en los últimos 6 meses).
Un cliente nunca va en dos tareas de llamada el mismo día (ocupados).
Uso: python consultas/especial_20261211/externos_3_estrategias.py armar | subir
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

ENVIO, FRANJA = date(2026, 12, 11), "AM"
USUARIO = "jcdelgadillo@qnt.com.co"
OPERADORES = ["QNT_COBRO", "AVALOGIC", "CYC", "AYS"]
TEL = "teléfono de la estrategia de Esteban (último contacto efectivo, llamada primero, sin bloqueados; si no hay, el del modelo)"

ESTRATEGIAS = [
    # etiqueta, campaña, sub, contacto desde, contacto hasta, condición, motivo
    ("loc", "contacto", "localizado", date(2026, 6, 1), date(2026, 7, 31),
     "localizados a punto de perderse: LOCALIZADO sin contacto este mes con último contacto efectivo del 01/06 al 31/07/2026",
     "localizados a punto de perderse (último contacto jun–jul)"),
    ("perd", "contacto", "perdido", date(2026, 3, 1), date(2026, 5, 31),
     "perdidos de los últimos 3 meses: PERDIDO con último contacto efectivo del 01/03 al 31/05/2026 (se perdieron el 1/10, 1/11 y 1/12)",
     "perdidos de los últimos 3 meses (último contacto mar–may)"),
    ("caidos", "caidos", "", None, None,
     "caídos (lógica oficial de Terminator: primera cuota sin cubrir en los últimos 6 meses)",
     "caídos de los últimos 6 meses"),
]


def con_esteban(client, b: pd.DataFrame) -> pd.DataFrame:
    if b.empty:
        return b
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


def main():
    accion = sys.argv[1]
    if accion not in ("armar", "subir"):
        sys.exit("Uso: armar | subir")
    client = get_bigquery_client()
    hoy = datetime.now(pytz.timezone(ci.TZ)).date()
    df0 = tm.leer_con_cache(client, hoy, ENVIO, fresco=accion == "subir")
    ocupados = tm.en_tareas(client, ENVIO)
    print("ya en llamadas del Ciclo hoy:", len(ocupados))
    resumen = []
    for etq, camp, sub, desde, hasta, cond, motivo in ESTRATEGIAS:
        df, txt = tm.filtrar(df0, contacto_desde=desde, contacto_hasta=hasta)
        condiciones = f"{cond}; {TEL}"
        for op in OPERADORES:
            b = tm.base(df, camp, op, "Predictivo", tm.TOPE["Predictivo"], ocupados, hoy, ENVIO, sub)
            b.attrs.update(tm.antes_de_condiciones(df0, df, camp, op, sub))
            b = con_esteban(client, b)
            if b.empty:
                print(f"{op} {etq}: 0 clientes")
                resumen.append((op, etq, 0, ""))
                continue
            ocupados |= set(b["cli"])
            desc = tm.describir(b, camp, "Predictivo", FRANJA, ENVIO, condiciones, tm.estados_telefono(client, b))
            tel = b["Origen"].str.split(":").str[0].value_counts().to_dict()
            if accion == "armar":
                ruta = tm.guardar_excel(b, f"{camp}_{etq}", op, "Predictivo", ENVIO, FRANJA, desc)
                print(f"{op} {etq}: {len(b)} · teléfono {tel} · fuera {b.attrs.get('fuera')} · {ruta}", flush=True)
                resumen.append((op, etq, len(b), ruta))
            else:
                r = tm.subir(client, b, camp, op, "Predictivo", ENVIO, FRANJA, USUARIO, f"EXTERNOS 11/12 AM: {motivo}", condiciones, desc)
                print(f"SUBIDA {op} {etq}: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)
                resumen.append((op, etq, r["registros"], r["id"]))
    print("\nResumen:")
    print(pd.DataFrame(resumen, columns=["operador", "estrategia", "clientes", "excel_o_id"]).to_string(index=False))


if __name__ == "__main__":
    main()
