"""
Voluntad de pago 2026 sin contacto este mes (catálogo voluntad_pago_2026) → piscina en el Ciclo (jcdelgadillo 11/12/2026).

Relee la base fresca (contactos, acuerdos y pagos al minuto) con bases.py y teléfono de la estrategia de Esteban, toma los
--tamano de último contacto más antiguo y la sube partida en --partes tareas aprobadas «Piscina N/M» (Predictivo, franja
según la hora: antes de las 12 AM, después PM). Sin --si solo arma y muestra lo que subiría.

  python consultas/especial_20261211/voluntad_pago_piscina.py                    # ensayo: arma y muestra
  python consultas/especial_20261211/voluntad_pago_piscina.py --si               # sube 2 tareas de 2.500
  opciones: --operacion RBK --tamano 5000 --partes 2 --franja AM|PM
"""
import argparse, json, os, subprocess, sys, uuid
from datetime import date, datetime

RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ)
sys.stdout.reconfigure(encoding="utf-8")
import pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("--operacion", default="RBK")
ap.add_argument("--tamano", type=int, default=5000)
ap.add_argument("--partes", type=int, default=2)
ap.add_argument("--franja", choices=("AM", "PM"), default="AM" if datetime.now().hour < 12 else "PM")
ap.add_argument("--desde", default="2026-01-01")
ap.add_argument("--hasta", default="2026-11-30")
ap.add_argument("--si", action="store_true", help="confirmo subir las tareas al Ciclo")
a = ap.parse_args()
hoy = date.today()

# 1) base fresca con bases.py (exclusiones estándar, contactados hoy, teléfono de Esteban, Excel en Descargas)
r = subprocess.run([sys.executable, os.path.join(RAIZ, "consultas", "catalogo", "bases.py"), "voluntad_pago_2026",
                    "--operaciones", a.operacion, "--desde", a.desde, "--hasta", a.hasta, "--limite", str(a.tamano)],
                   capture_output=True, text=True, encoding="utf-8")
print("\n".join(l for l in r.stdout.splitlines() if "Warning" not in l))
if r.returncode:
    sys.exit(r.stderr)
ruta = [l.split("Excel: ", 1)[1].strip() for l in r.stdout.splitlines() if l.startswith("Excel: ")][0]
d = pd.read_excel(ruta, sheet_name="Detalle", dtype={"Telefono": str})
d = d.sort_values(["Fecha_ultimo_contacto", "Contacto__c"]).reset_index(drop=True)

import ciclo as ci, ciclo_bq as cb
from conexion_bigquery import get_bigquery_client
client = get_bigquery_client()

# 2) cuántos ya están en tareas del Ciclo de hoy (solo aviso)
ya = cb._consulta(client, f"SELECT COUNT(DISTINCT c.Contacto__c) n FROM `{cb.tabla('Clientes')}` c JOIN `{cb.tabla('Tareas')}` t "
                          "ON t.id = c.tarea_id WHERE t.fecha_envio = @hoy AND t.cancelada IS NULL AND c.Contacto__c IN UNNEST(@clis)",
                  [cb.bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
                   cb.bigquery.ArrayQueryParameter("clis", "STRING", d["Contacto__c"].astype(str).tolist())])
print(f"Ya están en tareas del Ciclo de hoy (no canceladas): {int(list(ya)[0]['n'])} de {len(d)}")

# 3) partes iguales, en orden
tam = -(-len(d) // a.partes)
for k in range(a.partes):
    p = d.iloc[k * tam:(k + 1) * tam]
    if p.empty:
        break
    et = ["perdidos" if x == "PERDIDO" else "sin_contacto" for x in p["localizado_historico"]]
    etapas = sorted(set(et), key=lambda e: list(ci.ETAPAS).index(e))
    f0, f1 = p["Fecha_ultimo_contacto"].min().date(), p["Fecha_ultimo_contacto"].max().date()
    nloc, nper = et.count("sin_contacto"), et.count("perdidos")
    nombre = f"{a.operacion} · {'Mañana' if a.franja == 'AM' else 'Tarde'} · Voluntad de pago 2026 · Predictivo · Piscina {k+1}/{a.partes} (Terminator)"
    print(f"{nombre}: {len(p)} (localizados {nloc} · perdidos {nper}) · último contacto {f0:%d/%m} a {f1:%d/%m}")
    if not a.si:
        continue
    desc = [{"n": len(p), "nombre": "Voluntad de pago 2026 sin contacto este mes",
             "quienes": "en algún mes de ene–nov 2026 el último contacto efectivo del mes quedó «En negociación con voluntad de pago»; "
                        "sin contacto, Otras prioridades, acuerdo ni pago este mes y sin acuerdo abierto hoy",
             "orden": f"último contacto más antiguo primero (parte {k+1}/{a.partes}: {f0:%d/%m/%Y} a {f1:%d/%m/%Y})"},
            {"n": nloc, "nombre": "Localizados", "quienes": "localizado_historico LOCALIZADO", "orden": ""},
            {"n": nper, "nombre": "Perdidos", "quienes": "localizado_historico PERDIDO", "orden": ""},
            {"n": None, "nombre": "Teléfono", "quienes": "estrategia de Esteban (último contacto efectivo, llamada primero, sin bloqueados)", "orden": ""},
            {"n": None, "nombre": "Fuera", "quienes": "paz y salvo/PYS, mora −99, saldo 0, contactados hoy, sin teléfono", "orden": ""}]
    estr = " · ".join(f"{('{:,}'.format(x['n']).replace(',', '.') + ' ') if x['n'] is not None else ''}{x['nombre']}: {x['quienes']}"
                      + (f". Orden: {x['orden']}" if x["orden"] else "") for x in desc)
    pid = f"terminator-{uuid.uuid4().hex[:6]}|{a.operacion}|{hoy.isoformat()}|{a.franja}|{'pred' if a.franja == 'AM' else 'tarde'}t_{etapas[0]}"
    base = pd.DataFrame({"Contacto__c": p["Contacto__c"], "Telefono": p["Telefono"], "Operado_Por__c": p["Operador"].fillna(""),
        "Etapa": [ci.ETAPAS[e] for e in et], "Bloque": "Voluntad de pago 2026", "Origen": p["Tipo_telefono"].fillna(""),
        "Alterno_1": "", "Alterno_2": "", "Telefonos": "", "Estrategia": "terminator_voluntad_pago"}, columns=ci.COLUMNAS)
    nueva = {"propuesta_id": pid, "fecha_envio": hoy, "franja": a.franja, "usuario": "jcdelgadillo@qnt.com.co", "nombre": nombre,
             "archivo": a.operacion, "grupo": a.operacion, "etapas": etapas, "estrategia": estr,
             "pedido": json.dumps({"terminator": "voluntad_pago", "condiciones": f"catálogo voluntad_pago_2026, {a.tamano}, piscina de {a.partes}",
                                   "descripcion": desc}, ensure_ascii=False),
             "canal": "Predictivo", "telefono": "recomendado", "origen": "terminator",
             "motivo": f"Pedido de Juan Camilo: {a.operacion} voluntad de pago 2026 sin contacto este mes, piscina de {a.partes}"}
    t = cb.guardar(client, [nueva], {pid: base})[0]
    print(f"   SUBIDA · id {t['id']}", flush=True)
print(f"Excel: {ruta}")
