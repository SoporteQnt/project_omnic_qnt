"""RBK 05/12/2026 AM (jcdelgadillo, debía prender a las 8): Contacto localizados sin contacto en diciembre (Terminator),
los 3.000 con el contacto más reciente; teléfono de la estrategia de Esteban. Uso: python ... subir"""
import os, sys
from datetime import date, datetime
RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ); sys.path.insert(0, os.path.join(RAIZ, "consultas", "especial_20261205")); sys.path.insert(0, os.path.join(RAIZ, "consultas", "catalogo"))
os.chdir(RAIZ); sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import pytz
SUB = sys.argv[2] if len(sys.argv) > 2 else "localizado"
from conexion_bigquery import get_bigquery_client
import terminator as tm, ciclo as ci
from externos_juridico_0512 import con_esteban, ENVIO, FRANJA, USUARIO

client = get_bigquery_client()
hoy = datetime.now(pytz.timezone(ci.TZ)).date()
df = tm.leer_con_cache(client, hoy, ENVIO, fresco=True)
ocupados = tm.en_tareas(client, ENVIO)
d = df[(df["campana"] == "contacto") & (df["sub"] == SUB) & (df["archivo"] == "RBK")]
print(f"RBK {SUB}:", len(d), "· ocupados hoy en el Ciclo:", len(ocupados))
b = tm.base_mixta(d, ["contacto"], "RBK", "Predictivo", 3000, ocupados, hoy, ENVIO, "reciente")
b = con_esteban(client, b)
b.attrs["intensidad"] = ""
cond = ("RBK: LOCALIZADO sin contacto en diciembre" if SUB == "localizado" else "RBK: PERDIDO") + ", los 3.000 con el contacto más reciente; teléfono de la estrategia de Esteban"
desc = tm.describir_mixta(b, "Predictivo", FRANJA, ENVIO, cond, tm.estados_telefono(client, b))
desc[0]["orden"] = "el contacto más reciente primero"
print("entran", len(b), "· fuera", b.attrs.get("fuera"), "· último contacto de", b["f_ult_contacto"].min(), "a", b["f_ult_contacto"].max())
if sys.argv[1] == "subir":
    r = tm.subir(client, b, "mixta", "RBK", "Predictivo", ENVIO, FRANJA, USUARIO, f"RBK 05/12 AM: 3.000 {SUB}s con el contacto más reciente", cond, desc)
    print(f"SUBIDA: {r['id']} · {r['nombre']} · {r['registros']} registros")
