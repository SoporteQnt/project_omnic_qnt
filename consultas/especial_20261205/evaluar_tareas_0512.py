"""Evaluación de las tareas del Ciclo de hoy 05/12/2026 (jcdelgadillo pidió verla cada media hora).
Usa ciclo_bq.evaluacion (la misma de Performance › Ciclo): marcados, contactados y acuerdos de los clientes de cada tarea hoy.
Marcador ~15-30 min de atraso, gestiones ~5 min, acuerdos ~30 min."""
import os, sys
from datetime import datetime
RAIZ = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RAIZ); os.chdir(RAIZ); sys.stdout.reconfigure(encoding="utf-8", errors="replace")
import warnings; warnings.filterwarnings("ignore")
import pytz
from conexion_bigquery import get_bigquery_client
import ciclo as ci, ciclo_bq as cb

TAREAS = {   # id → nombre corto (EstaQ)
    # Solo JUD y RBK (jcdelgadillo 05/12 08:45); EXTERNOS no se mira
    "701fd2f69c6e45a3a9de281d405f9628": "JUD LOC #181340", "07aaad1e92554ca0a412cd9a767753bb": "JUD PERD #181341",
    "6984b605d030449987598a970c90dcdb": "RBK LOC (SINC)", "6500e75c9fe9423aa98cb462d983c4b5": "RBK PERD",
}
client = get_bigquery_client()
ahora = datetime.now(pytz.timezone(ci.TZ))
ev = cb.evaluacion(client, ahora.date())
print(f"Corte {ahora:%H:%M}")
print(f"{'Tarea':<17}{'Clientes':>9}{'Marcados':>10}{'%marc':>7}{'Contact.':>9}{'%cont/marc':>11}{'Acuerdos':>9}  campañas")
tot = [0, 0, 0, 0]
for tid, n in TAREAS.items():
    t = ev.get(tid) or {}
    c, m, k, a = (t.get(x) or 0 for x in ("clientes", "marcados", "contactados_d1", "acuerdos_d1"))
    tot = [tot[0] + c, tot[1] + m, tot[2] + k, tot[3] + a]
    print(f"{n:<17}{c:>9,}{m:>10,}{(m / c * 100 if c else 0):>6.0f}%{k:>9,}{(k / m * 100 if m else 0):>10.1f}%{a:>9,}  {t.get('campanas') or '-'}")
c, m, k, a = tot
print(f"{'TOTAL':<17}{c:>9,}{m:>10,}{(m / c * 100 if c else 0):>6.0f}%{k:>9,}{(k / m * 100 if m else 0):>10.1f}%{a:>9,}")
