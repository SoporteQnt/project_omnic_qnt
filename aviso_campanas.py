"""
aviso_campanas.py — Un correo por cada campaña de Analítica cargada en el marcador (EstaQ),
con el Excel de los clientes que se subieron.

Una campaña es de Analítica cuando cumple LAS DOS condiciones (jtortiz, 22/10/2026):
  1. su NOMBRE lo dice: ANALÍTICA o una abreviatura (ANALITICA, ANALITIC, ANALYTIC, ANAL, ANA);
  2. la subió alguien de Analítica: creador en EstaQ dentro de bitacora.avisos.usuarios
     (Alison.Gomez, Brayan.rodriguez, Juliana.Tique). Las cargas desde Omnic entran a EstaQ
     con la cuenta Brayan.rodriguez, así que cuentan como de Analítica.
Una campaña de RBK sin ANALÍTICA en el nombre, o con el nombre pero de otro usuario, no cuenta.

De dónde salen los clientes del Excel:
  - Cargada desde Omnic: los registros exactos que se subieron a EstaQ (lo que generó la
    consulta, ya filtrado). El correo sale apenas termina la carga (aviso_omnic).
  - Creada directo en EstaQ: EstaQ no deja descargar su base, así que se toman de
    SalesForce.Campanas_Marcador (BigQuery, ~30 min de atraso). Ahí la base llega a medida
    que el marcador la reporta, por eso el correo espera a tener al menos COBERTURA_MINIMA
    de la base, a que la campaña termine o a la hora de corte (revisar, cada 15 min).

Cada campaña se avisa una sola vez (logs/avisos_campanas/enviados_<día>.json). La primera
revisión del día solo anota las campañas que ya existían: activar el aviso a media jornada
no manda de golpe todas las del día. La consulta SQL nunca va en el correo ni en el Excel.

Sin Flask: el cliente de BigQuery, el listado de EstaQ y la configuración llegan como
parámetros. Prueba desde la consola (solo a bitacora.avisos.para):
    python aviso_campanas.py --campana 174734      # avisa esa campaña ahora
    python aviso_campanas.py --revisar             # una revisión como la del job
"""

import io
import json
import re
from datetime import date, datetime
from html import escape
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "logs" / "avisos_campanas"
COBERTURA_MINIMA = 0.9   # parte de la base que debe estar en BigQuery para avisar una campaña de EstaQ
PATRON_ANALITICA = re.compile(r"ANAL[IÍ]TIC|ANALYTIC|\bANAL\b|\bANA\b", re.IGNORECASE)
USUARIOS_DEFECTO = ["Alison.Gomez", "Brayan.rodriguez", "Juliana.Tique"]
TABLA_MARCADOR = "`capable-arbor-209819.SalesForce.Campanas_Marcador`"
# Nombre de Campanas_Marcador es el de la CAMPAÑA: el del cliente sale del intradía.
COLUMNAS_MARCADOR = [("m.Info1", "Contacto (Info1)"), ("i.nombre", "Nombre del cliente"),
                     ("i.operador", "Operador"), ("m.Telefono1", "Teléfono 1"), ("m.Telefono2", "Teléfono 2")] \
    + [(f"m.Info{i}", f"Info{i}") for i in range(2, 11)]


# ─── Reglas ───────────────────────────────────────────────────────────────────

# Código en el nombre de la campaña → operación (al cargar todavía no hay datos del marcador).
CODIGOS_OPERACION = [
    (r"\bDIG(ITAL)?\b", "DIGITAL"), (r"\bRBK\b", "RBK"), (r"\bREC(AUDO)?\b", "RECAUDO"),
    (r"\bJUD(ICIAL|IRICO)?\b|\bJURIDICO\b", "JURIDICO"), (r"\bMAN(TO|TENIMIENTO)?\b", "MANTENIMIENTO"),
    (r"\bSAT[EÉ]LITES?\b|\bMORACERO\b|\bAVALOGIC\b|\bVICBRA\b|\bALVIA ?TECH\b", "SATELITES"),
]


def operacion_por_nombre(nombre: str) -> str:
    n = (nombre or "").upper()
    for patron, op in CODIGOS_OPERACION:
        if re.search(patron, n):
            return op
    return "OTROS"


def leer_config(config: dict) -> dict:
    """Sección bitacora.avisos de config.json: activo, para, usuarios, hora_corte."""
    a = dict(((config or {}).get("bitacora") or {}).get("avisos") or {})
    a["activo"] = bool(a.get("activo"))
    a["para"] = [c.strip() for c in a.get("para") or [] if str(c).strip()]
    a["usuarios"] = [u.strip() for u in a.get("usuarios") or USUARIOS_DEFECTO if str(u).strip()]
    a["hora_corte"] = int(a.get("hora_corte", 18))
    return a


def es_analitica(nombre: str) -> bool:
    return bool(PATRON_ANALITICA.search(nombre or ""))


def es_de_analitica(creador: str, usuarios: list) -> bool:
    return (creador or "").strip().lower() in {u.lower() for u in usuarios}


def motivo_analitica(nombre: str, creador: str, usuarios: list, omnic: bool = False) -> str:
    """Por qué la campaña es de Analítica ('' = no lo es): nombre de Analítica Y subida por
    alguien del equipo (o desde Omnic, que entra a EstaQ con una cuenta del equipo)."""
    if not es_analitica(nombre):
        return ""
    if omnic:
        return "Nombre de Analítica, cargada desde Omnic"
    return f"Nombre de Analítica, subida por {creador}" if es_de_analitica(creador, usuarios) else ""


def lista_para_avisar(campana: dict, filas_bq: int, ahora: datetime, hora_corte: int) -> bool:
    """Campaña de EstaQ: ¿ya hay suficientes clientes en BigQuery para avisarla?"""
    total = (campana.get("progreso") or [0, 0])[1] or 0
    if not total:
        return False   # campaña creada sin base: no hay clientes que enviar
    return (filas_bq >= COBERTURA_MINIMA * total or campana.get("estado") == "Terminada"
            or ahora.hour >= hora_corte)


# ─── Registro de lo avisado ──────────────────────────────────────────────────

def _archivo(dia: date) -> Path:
    return CARPETA / f"enviados_{dia:%Y-%m-%d}.json"


def leer_enviados(dia: date) -> dict:
    """{"sembrado": bool, "ids": {campana_id: "HH:MM motivo"}}."""
    try:
        return json.loads(_archivo(dia).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sembrado": False, "ids": {}}


def marcar(dia: date, ids: dict, sembrado: bool = None) -> None:
    datos = leer_enviados(dia)
    datos["ids"].update(ids)
    if sembrado is not None:
        datos["sembrado"] = sembrado
    CARPETA.mkdir(parents=True, exist_ok=True)
    _archivo(dia).write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")


# ─── Correo ──────────────────────────────────────────────────────────────────

def excel_clientes(encabezados: list, filas: list, nombre: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Clientes"
    ws.append(encabezados)
    for f in filas:
        ws.append(["" if v is None else v for v in f])
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="007FBC")
    for i, t in enumerate(encabezados, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(14, min(40, len(str(t)) + 4))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.properties.title = nombre
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _n(v) -> str:
    return "—" if v in (None, "") else f"{int(v):,}".replace(",", ".")


def asunto(c: dict) -> str:
    return f"Analítica · Campaña cargada en el marcador: {c['nombre']} ({_n(c['registros'])} registros)"


CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7;padding:16px}
.box{background:#fff;border:1px solid #eaecf0;border-radius:10px;width:100%;max-width:640px}
.box>tbody>tr>td{padding:18px 20px}
h1{font-size:18px;margin:0 0 4px}
.s{color:#667085;font-size:12px}
.t{border-collapse:collapse;width:100%;margin-top:12px}
.t td{padding:7px 0;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top}
.t td.l{color:#667085;width:42%}
.nota{background:#f9fafb;border:1px solid #eaecf0;border-radius:8px;padding:10px 12px;font-size:12px;color:#344054;margin-top:14px}
"""


def html_aviso(c: dict) -> str:
    filas = [("Campaña", c["nombre"]), ("ID en EstaQ", c["campana_id"]), ("Operación", c["operacion"]),
             ("Tipo de marcado", c["tipo"]), ("Horario", c.get("horario")), ("Cola / destino", c.get("destino")),
             ("Cargada por", c.get("cargado_por")), ("Cómo se cargó", c["disparador"]),
             ("Registros cargados", _n(c["registros"])), ("Clientes en el Excel", _n(c["clientes_excel"])),
             ("Por qué es de Analítica", c["motivo"])]
    trs = "".join(f"<tr><td class='l'>{escape(a)}</td><td><b>{escape(str(b))}</b></td></tr>" for a, b in filas if b)
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>"
            f"<table class='box'><tr><td><div class='s'>Omnic · Bitácora de campañas de Analítica</div>"
            f"<h1>{escape(c['nombre'])}</h1><div class='s'>Cargada el {escape(c['cuando'])}</div>"
            f"<table class='t'>{trs}</table><div class='nota'>{escape(c['nota'])}</div>"
            "</td></tr></table></div></body></html>")


def texto_aviso(c: dict) -> str:
    return (f"Campaña de Analítica cargada en el marcador\n\n{c['nombre']} (EstaQ {c['campana_id']})\n"
            f"Operación: {c['operacion']} · Tipo: {c['tipo']}\nCargada por: {c.get('cargado_por') or '—'} "
            f"({c['disparador']})\nRegistros cargados: {_n(c['registros'])}\n\n{c['nota']}")


def enviar_aviso(gmail: dict, para: list, c: dict, encabezados: list, filas: list) -> None:
    import informe_marcador as im
    c["clientes_excel"] = len(filas)
    archivo = re.sub(r"[^\w-]+", "_", c["nombre"]).strip("_")[:60] or c["campana_id"]
    im._enviar(gmail, para, asunto(c), "", texto_aviso(c), html_aviso(c),
               excel_clientes(encabezados, filas, c["nombre"]), f"clientes_{archivo}_{c['campana_id']}.xlsx")


# ─── 1. Cargas desde Omnic: aviso inmediato ──────────────────────────────────

def aviso_omnic(config: dict, campana_id, nombre: str, tipo: str, usuario: str, destinos: list, filas: list,
                ahora: datetime, programacion_id=None) -> str:
    """
    Se llama al terminar una carga buena desde Omnic. filas = lo que se subió a EstaQ
    ([consecutivo, valor por destino...]). Devuelve qué hizo (para el log).
    """
    cfg = leer_config(config)
    if not cfg["activo"] or not cfg["para"] or not campana_id:
        return ""
    cid, dia = str(campana_id), ahora.date()
    motivo = motivo_analitica(nombre, "", cfg["usuarios"], omnic=True)
    if not motivo or cid in leer_enviados(dia)["ids"]:
        return ""
    c = {"campana_id": cid, "nombre": nombre or cid, "operacion": operacion_por_nombre(nombre), "tipo": tipo or "",
         "cargado_por": usuario or "", "registros": len(filas or []),
         "disparador": f"Programación Omnic #{programacion_id}" if programacion_id else "Pantalla Omnic",
         "motivo": motivo, "cuando": ahora.strftime("%d/%m/%Y %H:%M"),
         "nota": "El Excel trae los registros exactos que se subieron a EstaQ (los que dejó la consulta "
                 "después de quitar duplicados, inválidos y la lista negra de tutelas)."}
    enviar_aviso(config.get("gmail") or {}, cfg["para"], c, ["Consecutivo"] + list(destinos), filas or [])
    marcar(dia, {cid: f"{ahora:%H:%M} Omnic"})
    return f"aviso de {c['nombre']} ({cid}) a {', '.join(cfg['para'])}"


# ─── 2. Campañas creadas directo en EstaQ: revisión periódica ────────────────

def conteo_marcador(client, ids: list, dia: date) -> dict:
    """{campana_id: filas en Campanas_Marcador} (partición del día y los 3 anteriores, ~0,04 GB)."""
    from google.cloud import bigquery
    if not ids:
        return {}
    # La tabla a veces trae cada registro repetido (idéntico): se cuenta sin repetir.
    sql = (f"SELECT CodCampanna AS cid, COUNT(DISTINCT CONCAT(IFNULL(Info1, ''), '|', IFNULL(Telefono1, ''))) AS n "
           f"FROM {TABLA_MARCADOR} "
           "WHERE Fecha BETWEEN DATE_SUB(@dia, INTERVAL 3 DAY) AND @dia AND CodCampanna IN UNNEST(@ids) GROUP BY 1")
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia),
                                                    bigquery.ArrayQueryParameter("ids", "STRING", ids)])
    return {r["cid"]: r["n"] for r in client.query(sql, job_config=cfg).result()}


def clientes_marcador(client, campana_id: str, dia: date) -> tuple:
    """(encabezados, filas) de la campaña en Campanas_Marcador, sin registros repetidos;
    quita las columnas Info vacías."""
    from google.cloud import bigquery
    sql = (f"SELECT DISTINCT {', '.join(c for c, _ in COLUMNAS_MARCADOR)} FROM {TABLA_MARCADOR} m "
           "LEFT JOIN (SELECT Contacto__c, ANY_VALUE(NombreCompleto) AS nombre, ANY_VALUE(Operado_Por__c) AS operador "
           "           FROM `capable-arbor-209819.Campanas.Campanas_intradia` GROUP BY 1) i ON i.Contacto__c = m.Info1 "
           "WHERE m.Fecha BETWEEN DATE_SUB(@dia, INTERVAL 3 DAY) AND @dia AND m.CodCampanna = @cid ORDER BY 1")
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia),
                                                    bigquery.ScalarQueryParameter("cid", "STRING", campana_id)])
    filas = [list(r.values()) for r in client.query(sql, job_config=cfg).result()]
    usadas = [i for i, (c, _) in enumerate(COLUMNAS_MARCADOR)
              if not c.startswith("m.Info") or c == "m.Info1" or any(f[i] not in (None, "") for f in filas)]
    return [COLUMNAS_MARCADOR[i][1] for i in usadas], [[f[i] for i in usadas] for f in filas]


def _campana_estaq(e: dict, motivo: str, ahora: datetime, filas_bq: int) -> dict:
    total = (e.get("progreso") or [0, 0])[1] or 0
    completo = filas_bq >= total
    return {"campana_id": str(e["id"]), "nombre": e.get("nombre") or str(e["id"]),
            "operacion": operacion_por_nombre(e.get("nombre")), "tipo": e.get("tipo") or "",
            "horario": e.get("horario"), "destino": e.get("destino"), "cargado_por": e.get("creador") or "",
            "disparador": "Directo en EstaQ", "motivo": motivo, "registros": total,
            "cuando": f"{ahora:%d/%m/%Y}",
            "nota": ("Esta campaña se creó directo en EstaQ, que no deja descargar su base: los clientes salen del "
                     "marcador en BigQuery (SalesForce.Campanas_Marcador)"
                     + (", con la base completa." if completo else
                        f", que a esta hora tiene {_n(filas_bq)} de los {_n(total)} registros cargados."))}


def revisar(client, config: dict, ahora: datetime, listado: list, solo: str = None) -> dict:
    """
    Una revisión: del listado de EstaQ del día (campanas_detalle), avisa las campañas de
    Analítica que todavía no se avisaron y ya tienen sus clientes en BigQuery.
    solo = un ID para avisarlo ya (prueba desde la consola), aunque se haya avisado.
    """
    cfg = leer_config(config)
    dia = ahora.date()
    hecho = {"avisadas": [], "esperando": [], "errores": [], "sembradas": 0}
    if not cfg["para"]:
        hecho["errores"].append("Falta bitacora.avisos.para (a quién enviar)")
        return hecho
    registro = leer_enviados(dia)
    candidatas = {}
    for e in listado or []:
        if e.get("inicio") != dia.isoformat() or e.get("tipo") == "Agente":
            continue
        cid = str(e.get("id") or "")
        motivo = motivo_analitica(e.get("nombre"), e.get("creador"), cfg["usuarios"])
        if cid and motivo and (cid == solo if solo else cid not in registro["ids"]):
            candidatas[cid] = (e, motivo)
    if not solo and not registro["sembrado"]:
        # Primera revisión del día: las que ya estaban no se avisan de golpe.
        marcar(dia, {cid: f"{ahora:%H:%M} ya existía al activar" for cid in candidatas}, sembrado=True)
        hecho["sembradas"] = len(candidatas)
        return hecho
    conteos = conteo_marcador(client, list(candidatas), dia)
    for cid, (e, motivo) in candidatas.items():
        n = conteos.get(cid, 0)
        if not solo and not lista_para_avisar(e, n, ahora, cfg["hora_corte"]):
            hecho["esperando"].append(f"{e.get('nombre')} ({_n(n)} de {_n((e.get('progreso') or [0, 0])[1])})")
            continue
        try:
            encabezados, filas = clientes_marcador(client, cid, dia)
            enviar_aviso(config.get("gmail") or {}, cfg["para"], _campana_estaq(e, motivo, ahora, n), encabezados, filas)
            marcar(dia, {cid: f"{ahora:%H:%M} EstaQ ({len(filas)} clientes)"})
            hecho["avisadas"].append(f"{e.get('nombre')} ({cid}, {len(filas)} clientes)")
        except Exception as exc:
            hecho["errores"].append(f"{e.get('nombre')} ({cid}): {exc}")
    return hecho


if __name__ == "__main__":
    import argparse
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    p = argparse.ArgumentParser(description="Avisos por correo de las campañas de Analítica")
    p.add_argument("--campana", help="ID de EstaQ: lo avisa ya (prueba), aunque ya se haya avisado")
    p.add_argument("--revisar", action="store_true", help="una revisión como la del job (cada 15 min)")
    a = p.parse_args()
    import pytz
    from conexion_bigquery import get_bigquery_client
    from services.estaq_service import EstaqClient
    ahora = datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)
    config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
    listado = EstaqClient().campanas_detalle(ahora.date().isoformat(), ahora.date().isoformat())
    if not (a.campana or a.revisar):
        cfg = leer_config(config)
        for e in listado:
            m = motivo_analitica(e.get("nombre"), e.get("creador"), cfg["usuarios"])
            if m and e.get("inicio") == ahora.date().isoformat() and e.get("tipo") != "Agente":
                print(f"{e['id']}  {e.get('estado', ''):<13} {e.get('creador', ''):<18} {m:<22} {e.get('nombre')}")
        sys.exit(0)
    print(json.dumps(revisar(get_bigquery_client(), config, ahora, listado, solo=a.campana), ensure_ascii=False, indent=1))
