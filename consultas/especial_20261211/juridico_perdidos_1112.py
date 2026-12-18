"""JURÍDICO perdidos, predictivo 11/12/2026 AM (jcdelgadillo 11/12/2026). Teléfono: estrategia de Esteban.

Contacto · PERDIDO de JURÍDICO (Terminator, todas sus exclusiones y las de etapa judicial cerrada), sin
contactados hoy ni clientes ya en otra llamada del Ciclo hoy; del contacto más reciente hacia atrás; 1.200.
Uso: python consultas/especial_20261211/juridico_perdidos_1112.py armar | subir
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

ENVIO, FRANJA, N = date(2026, 12, 11), "AM", 1200
USUARIO = "jcdelgadillo@qnt.com.co"
TEL = "teléfono de la estrategia de Esteban (último contacto efectivo, llamada primero, sin bloqueados; si no hay, el del modelo)"
COND = f"JURÍDICO perdidos (PERDIDO en localizado_historico), los {N} con el último contacto efectivo más reciente; {TEL}"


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
    jp = df0[(df0["campana"] == "contacto") & (df0["archivo"] == "JURIDICO") & (df0["sub"] == "perdido")]
    print("JURÍDICO perdidos (universo Terminator):", len(jp))
    b = tm.base_mixta(jp, ["contacto"], "JURIDICO", "Predictivo", N, ocupados, hoy, ENVIO, "reciente")
    b = con_esteban(client, b)
    b.attrs["intensidad"] = ""
    f = pd.to_datetime(b["f_ult_contacto"])
    print(f"base: {len(b)} · fuera {b.attrs.get('fuera')} · último contacto de {f.max():%d/%m/%Y} a {f.min():%d/%m/%Y}")
    print("teléfono:", b["Origen"].str.split(":").str[0].value_counts().to_dict())
    print("por mes del último contacto:", f.dt.strftime("%Y-%m").value_counts().sort_index().to_dict())
    print("positivos:", int(b["positivo"].sum()), "· operadores:", b["operador"].value_counts().to_dict())
    desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, COND, tm.estados_telefono(client, b))
    desc[0]["orden"] = "el contacto más reciente primero"
    if accion == "armar":
        print("Excel:", tm.guardar_excel(b, "jur_perd", "JURIDICO", "Predictivo", ENVIO, FRANJA, desc))
    else:
        r = tm.subir(client, b, "mixta", "JURIDICO", "Predictivo", ENVIO, FRANJA, USUARIO,
                     "JURÍDICO 11/12 AM: 1.200 perdidos con el contacto más reciente", COND, desc)
        print(f"SUBIDA: {r['id']} · {r['nombre']} · {r['registros']} registros", flush=True)


if __name__ == "__main__":
    main()
