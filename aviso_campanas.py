"""
aviso_campanas.py — Un correo por cada campaña de Analítica cargada en el marcador (EstaQ),
con el Excel de los clientes que se subieron.

Una campaña es de Analítica cuando cumple LAS DOS condiciones (jtortiz, 22/10/2026):
  1. su NOMBRE lo dice: una palabra que empieza por ANAL (ANAL, ANALI, ANALÍTICA, ANALITIA,
     ANALOTICA…) o la palabra ANA;
  2. la subió alguien de Analítica: creador en EstaQ dentro de bitacora.avisos.usuarios
     (Alison.Gomez, Brayan.rodriguez, Juliana.Tique). Las cargas desde Omnic entran a EstaQ
     con la cuenta Brayan.rodriguez, así que cuentan como de Analítica.
Una campaña de RBK sin ANALÍTICA en el nombre, o con el nombre pero de otro usuario, no cuenta.

De dónde salen los clientes del Excel:
  - Cargada desde Omnic: los registros exactos que se subieron a EstaQ (lo que generó la
    consulta, ya filtrado). El correo sale apenas termina la carga (aviso_omnic).
  - Creada directo en EstaQ: la base completa sale de la ventana "Ver Teléfonos" de EstaQ
    (EstaqClient.registros_campana: Info 1 = Contacto__c y el teléfono principal; también los
    registros aún no marcados; EstaQ no guarda el archivo subido). La revisión corre cada
    minuto y envía cuando el total de registros es el mismo en dos revisiones seguidas (la
    base terminó de subir): llega 1-2 min después de subirla. EstaQ no avisa cuando se sube
    una campaña, por eso no puede ser al mismo segundo. El Teléfono 2 sale de BigQuery (Campanas_Marcador) cuando ya
    lo tiene; si ningún cliente lo tiene, la columna no va. Nunca sale vacío.

A quién va (destinatarios): los correos marcados en Marcador › Enviar al cargarla; si no se
marcó ninguno (o la campaña se creó directo en EstaQ), el líder de su operación
(bitacora.avisos.lideres, p. ej. MANTENIMIENTO → egrivera@qnt.com.co); si la operación no
tiene líder, bitacora.avisos.para. Si le llega al líder de una operación, va con copia oculta
(Cco) a bitacora.avisos.cco de esa operación (p. ej. RBK → crsicua@qnt.com.co). El correo no
dice cuándo se cargó.

Cada campaña se avisa una sola vez (logs/avisos_campanas/enviados_<día>.json), sin importar la
hora en que se suba: la revisión corre cada minuto todos los días y mira las campañas de ayer
y de hoy. La consulta SQL nunca va en el correo ni en el Excel.

Sin Flask: el cliente de BigQuery, el listado de EstaQ y la configuración llegan como
parámetros. Prueba desde la consola (va a los destinatarios de cada campaña):
    python aviso_campanas.py --campana 174734      # avisa esa campaña ahora
    python aviso_campanas.py --revisar             # una revisión como la del job
Vista del correo con la descripción de una tarea del Ciclo (no envía; --enviar-prueba-a lo manda solo a ese correo):
    python aviso_campanas.py --vista-tarea ID --salida vista.html [--enviar-prueba-a correo]
"""

import io
import json
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

CARPETA = Path(__file__).resolve().parent / "logs" / "avisos_campanas"
# Cualquier palabra que empiece por ANAL (ANAL, ANALI, ANALÍTICA, y errores como ANALITIA o
# ANALOTICA, que sí aparecen en EstaQ) o la palabra ANA. El creador del equipo evita falsos positivos.
PATRON_ANALITICA = re.compile(r"\bANAL|\bANA\b", re.IGNORECASE)
USUARIOS_DEFECTO = ["Alison.Gomez", "Brayan.rodriguez", "Juliana.Tique"]
TABLA_MARCADOR = "`capable-arbor-209819.SalesForce.Campanas_Marcador`"
# El Excel lleva solo el contacto y sus teléfonos (jtortiz, 22/10/2026). Info1 = Contacto__c.
COLUMNAS_MARCADOR = [("Info1", "Contacto__c"), ("Telefono1", "Teléfono 1"), ("Telefono2", "Teléfono 2")]


# ─── Reglas ───────────────────────────────────────────────────────────────────

# Código en el nombre de la campaña → operación (al cargar todavía no hay datos del marcador).
CODIGOS_OPERACION = [
    # JUD va antes que REC: "SIN CONTACT REC JUD ..." es de JURIDICO, no de RECAUDO (jtortiz 19/11/2026).
    (r"\bDIG(ITAL)?\b", "DIGITAL"), (r"\bRBK\b", "RBK"),
    (r"\bJUD(ICIAL|IRICO)?\b|\bJURIDICO\b", "JURIDICO"), (r"\bREC(AUDO)?\b", "RECAUDO"),
    (r"\bMAN(TO|TENIMIENTO)?\b", "MANTENIMIENTO"),
    (r"\bSAT[EÉ]LITES?\b|\bAVALOGIC\b|\bVICBRA\b|\bALVIA ?TECH\b|\bCYC\b|\bAYS\b|\bQNT[ _]?COBRO[ _]?2\b",
     "SATELITES"),
]


def operacion_por_nombre(nombre: str) -> str:
    n = (nombre or "").upper()
    for patron, op in CODIGOS_OPERACION:
        if re.search(patron, n):
            return op
    return "OTROS"


CORREO_VALIDO = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[a-z]{2,}$", re.IGNORECASE)


def leer_config(config: dict) -> dict:
    """Sección bitacora.avisos de config.json: activo, para (si la operación no tiene líder),
    usuarios (equipo de Analítica en EstaQ) y lideres {OPERACION: [correos]}."""
    a = dict(((config or {}).get("bitacora") or {}).get("avisos") or {})
    a["activo"] = bool(a.get("activo"))
    a["para"] = [c.strip() for c in a.get("para") or [] if str(c).strip()]
    a["usuarios"] = [u.strip() for u in a.get("usuarios") or USUARIOS_DEFECTO if str(u).strip()]
    a["lideres"] = {str(op).upper(): [c.strip() for c in v if str(c).strip()]
                    for op, v in (a.get("lideres") or {}).items()}
    # cco {OPERACION: [correos]}: copia oculta cuando el correo le llega al líder de esa operación.
    a["cco"] = {str(op).upper(): [c.strip() for c in v if str(c).strip()]
                for op, v in (a.get("cco") or {}).items()}
    # false = todo va a "para" (prueba): el correo solo dice quién sería el encargado.
    a["enviar_a_lideres"] = bool(a.get("enviar_a_lideres", True))
    return a


def correos_validos(texto) -> list:
    """Correos de una lista o de un texto separado por comas / punto y coma (sin repetir)."""
    partes = texto if isinstance(texto, (list, tuple)) else re.split(r"[,;\s]+", str(texto or ""))
    vistos = []
    for c in (str(x).strip().lower() for x in partes):
        if c and CORREO_VALIDO.match(c) and c not in vistos:
            vistos.append(c)
    return vistos


def destinatarios(cfg: dict, operacion: str, elegidos: list = None) -> tuple:
    """(a quién se envía, encargado).
    - Correos marcados o escritos en Marcador › Enviar (elegidos): les llega SIEMPRE; en
      prueba (enviar_a_lideres = false) con copia a avisos.para.
    - Sin elegidos: el encargado es el líder de la operación (bitacora.avisos.lideres). Con
      enviar_a_lideres = true se le envía a él (si la operación no tiene, a avisos.para); en
      prueba va solo a avisos.para y el correo dice quién sería el encargado."""
    elegidos = list(elegidos or [])
    encargado = elegidos or cfg["lideres"].get((operacion or "").upper()) or []
    if elegidos:
        copia = [] if cfg["enviar_a_lideres"] else [c for c in cfg["para"] if c.lower() not in {e.lower() for e in elegidos}]
        return elegidos + copia, encargado
    return ((encargado or cfg["para"]) if cfg["enviar_a_lideres"] else cfg["para"]), encargado


def cco(cfg: dict, para: list, operacion: str) -> list:
    """Copia oculta: bitacora.avisos.cco de la operación de la campaña, si su líder está en para
    (un líder de varias operaciones, p. ej. RBK y RECAUDO, solo lleva el Cco de la de la campaña)."""
    op = (operacion or "").upper()
    en_para = {c.lower() for c in para or []}
    if not any(l.lower() in en_para for l in cfg["lideres"].get(op, [])):
        return []
    return [c for c in cfg["cco"].get(op, []) if c.lower() not in en_para]


def texto_encargado(cfg: dict, operacion: str, encargado: list) -> str:
    """Fila "Encargado" del correo en prueba (enviar_a_lideres = false): a quién le llegaría."""
    if cfg["enviar_a_lideres"]:
        return ""
    return ", ".join(encargado) if encargado else f"Sin encargado para {operacion} (falta en bitacora.avisos.lideres)"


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


# ─── Registro de lo avisado ──────────────────────────────────────────────────

def _archivo(dia: date) -> Path:
    return CARPETA / f"enviados_{dia:%Y-%m-%d}.json"


def leer_enviados(dia: date) -> dict:
    """{"sembrado": bool, "ids": {campana_id: "HH:MM motivo"}}."""
    try:
        return json.loads(_archivo(dia).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"sembrado": False, "ids": {}}


def anotar_total(dia: date, campana_id: str, total: int) -> int:
    """Guarda el total de registros visto en esta revisión y devuelve el de la anterior."""
    datos = leer_enviados(dia)
    vistos = datos.setdefault("vistos", {})
    antes = vistos.get(campana_id)
    vistos[campana_id] = total
    CARPETA.mkdir(parents=True, exist_ok=True)
    _archivo(dia).write_text(json.dumps(datos, ensure_ascii=False, indent=1), encoding="utf-8")
    return antes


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


def solo_con_datos(encabezados: list, filas: list) -> tuple:
    """Quita las columnas que no tienen ningún dato (p. ej. Teléfono 2 cuando nadie lo tiene)."""
    usadas = [i for i in range(len(encabezados)) if any(str(f[i] or "").strip() for f in filas)] or [0]
    return [encabezados[i] for i in usadas], [[f[i] for i in usadas] for f in filas]


def _n(v) -> str:
    return "—" if v in (None, "") else f"{int(v):,}".replace(",", ".")


def asunto(c: dict) -> str:
    return f"Analítica · Campaña cargada en el marcador: {c['nombre']}"


CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7;padding:16px}
.box{background:#fff;border:1px solid #eaecf0;border-radius:10px;width:100%;max-width:640px}
.box>tbody>tr>td{padding:18px 20px}
h1{font-size:18px;margin:0 0 4px}
.s{color:#667085;font-size:12px}
.t{border-collapse:collapse;width:100%;margin-top:12px}
.t td{padding:7px 0;border-bottom:1px solid #eaecf0;font-size:13px;vertical-align:top}
.t td.l{color:#667085;width:42%}
.d{background:#f0f7fb;border-left:3px solid #007FBC;border-radius:4px;padding:10px 12px;margin-top:12px;font-size:13px;line-height:1.45}
.d .e{color:#667085;font-size:11px;text-transform:uppercase;letter-spacing:.04em;margin-bottom:3px}
"""


def html_descripcion(d: dict) -> str:
    """Bloque con la descripción de la tarea del Ciclo de clientes ('' si la campaña no es de una)."""
    if not d:
        return ""
    return (f"<div class='d'><div class='e'>Descripción de la campaña</div><b>{escape(d.get('titulo') or '')}</b>"
            f"<div>{escape(d.get('detalle') or '')}</div></div>")


def html_aviso(c: dict) -> str:
    filas = [("Campaña", c["nombre"]), ("ID en EstaQ", c["campana_id"]), ("Operación", c["operacion"]),
             ("Tipo de marcado", c["tipo"]), ("Horario", c.get("horario")), ("Cola / destino", c.get("destino")),
             ("Cargada por", c.get("cargado_por")), ("Cómo se cargó", c["disparador"]),
             ("Registros cargados", _n(c["registros"])), ("Encargado", c.get("encargado"))]
    trs = "".join(f"<tr><td class='l'>{escape(a)}</td><td><b>{escape(str(b))}</b></td></tr>" for a, b in filas if b)
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>"
            f"<table class='box'><tr><td><div class='s'>Omnic · Bitácora de campañas de Analítica</div>"
            f"<h1>{escape(c['nombre'])}</h1>"
            f"{html_descripcion(c.get('descripcion'))}"
            f"<table class='t'>{trs}</table>"
            "</td></tr></table></div></body></html>")


def texto_aviso(c: dict) -> str:
    d = c.get("descripcion") or {}
    descripcion = f"\n{d.get('titulo')}\n{d.get('detalle')}\n\n" if d else ""
    return (f"Campaña de Analítica cargada en el marcador\n\n{c['nombre']} (EstaQ {c['campana_id']})\n{descripcion}"
            f"Operación: {c['operacion']} · Tipo: {c['tipo']}\nCargada por: {c.get('cargado_por') or '—'} "
            f"({c['disparador']})\nRegistros cargados: {_n(c['registros'])}\n")


def enviar_aviso(gmail: dict, para: list, c: dict, encabezados: list, filas: list, oculta: list = None,
                 sufijo: str = "") -> None:
    import informe_marcador as im
    encabezados, filas = solo_con_datos(encabezados, filas)
    archivo = re.sub(r"[^\w-]+", "_", c["nombre"]).strip("_")[:60] or c["campana_id"]
    im._enviar(gmail, para, asunto(c), sufijo, texto_aviso(c), html_aviso(c),
               excel_clientes(encabezados, filas, c["nombre"]), f"clientes_{archivo}_{c['campana_id']}.xlsx",
               cco=oculta)


def columnas_cargadas(destinos: list, filas: list) -> tuple:
    """(encabezados, filas) del Excel: de lo que se subió a EstaQ solo el contacto y los
    teléfonos (columna 0 = consecutivo). También lo usa resumen_lideres."""
    from services.estaq_service import DESTINO_CONTACTO
    cols = [(i + 1, "Contacto__c") for i, d in enumerate(destinos) if d == DESTINO_CONTACTO] \
        + [(i + 1, d.replace("Telefono", "Teléfono")) for i, d in enumerate(destinos) if d.startswith("Telefono")]
    return [t for _, t in cols], [[f[i] for i, _ in cols] for f in filas or []]


# ─── 1. Cargas desde Omnic: aviso inmediato ──────────────────────────────────

def aviso_omnic(config: dict, campana_id, nombre: str, tipo: str, usuario: str, destinos: list, filas: list,
                ahora: datetime, programacion_id=None, elegidos: list = None, descripcion: dict = None) -> str:
    """
    Se llama al terminar una carga buena desde Omnic. filas = lo que se subió a EstaQ
    ([consecutivo, valor por destino...]); elegidos = correos marcados en Marcador › Enviar
    (si no hay, el líder de la operación); descripcion = la de su tarea del Ciclo de clientes
    (ciclo.descripcion_tarea; sin tarea el correo no la lleva). Devuelve qué hizo (para el log).
    """
    cfg = leer_config(config)
    para, encargado = destinatarios(cfg, operacion_por_nombre(nombre), correos_validos(elegidos or []))
    if not cfg["activo"] or not para or not campana_id:
        return ""
    cid, dia = str(campana_id), ahora.date()
    motivo = motivo_analitica(nombre, "", cfg["usuarios"], omnic=True)
    if not motivo or cid in leer_enviados(dia)["ids"]:
        return ""
    c = {"campana_id": cid, "nombre": nombre or cid, "operacion": operacion_por_nombre(nombre), "tipo": tipo or "",
         "cargado_por": usuario or "", "registros": len(filas or []),
         "disparador": f"Programación Omnic #{programacion_id}" if programacion_id else "Pantalla Omnic",
         "motivo": motivo, "cuando": ahora.strftime("%d/%m/%Y %H:%M"),
         "encargado": texto_encargado(cfg, operacion_por_nombre(nombre), encargado), "descripcion": descripcion}
    encabezados, clientes = columnas_cargadas(destinos, filas)
    enviar_aviso(config.get("gmail") or {}, para, c, encabezados, clientes, cco(cfg, para, c["operacion"]))
    n = len(para) + len(cco(cfg, para, c["operacion"]))
    marcar(dia, {cid: f"{ahora:%H:%M} Omnic → {n} correo(s)"})
    return f"aviso de {c['nombre']} ({cid}) a {n} correo(s)"


# ─── 2. Campañas creadas directo en EstaQ: revisión cada minuto ───────────────

def clientes_marcador(client, campana_id: str, dia: date) -> tuple:
    """(encabezados, filas) de la campaña en Campanas_Marcador (contacto y teléfonos), sin
    registros repetidos. Solo se usa para el Teléfono 2: la lista de EstaQ trae el principal."""
    from google.cloud import bigquery
    sql = (f"SELECT DISTINCT {', '.join(c for c, _ in COLUMNAS_MARCADOR)} FROM {TABLA_MARCADOR} "
           "WHERE Fecha BETWEEN DATE_SUB(@dia, INTERVAL 3 DAY) AND @dia AND CodCampanna = @cid ORDER BY 1")
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("dia", "DATE", dia),
                                                    bigquery.ScalarQueryParameter("cid", "STRING", campana_id)])
    filas = [list(r.values()) for r in client.query(sql, job_config=cfg).result()]
    return [t for _, t in COLUMNAS_MARCADOR], filas


def clientes_estaq(registros: list, telefono2: dict = None) -> tuple:
    """Excel de una campaña con la base de EstaQ: Contacto__c (Info 1) y Teléfono 1, más el
    Teléfono 2 que BigQuery ya tenga de ese cliente (telefono2 {contacto: teléfono})."""
    telefono2 = telefono2 or {}
    filas, vistos = [], set()
    for r in registros:
        cli, tel = (r.get("Info 1") or "").strip(), (r.get("Teléfono") or "").strip()
        if not cli or (cli, tel) in vistos:
            continue
        vistos.add((cli, tel))
        tel2 = telefono2.get(cli, "")
        filas.append([cli, tel, tel2 if tel2 != tel else ""])
    return ["Contacto__c", "Teléfono 1", "Teléfono 2"], filas


def _campana_estaq(e: dict, motivo: str, total: int) -> dict:
    return {"campana_id": str(e["id"]), "nombre": e.get("nombre") or str(e["id"]),
            "operacion": operacion_por_nombre(e.get("nombre")), "tipo": e.get("tipo") or "",
            "horario": e.get("horario"), "destino": e.get("destino"), "cargado_por": e.get("creador") or "",
            "disparador": "Directo en EstaQ", "motivo": motivo, "registros": total}


def revisar(client, config: dict, ahora: datetime, listado: list, leer_registros, solo: str = None,
            al_leer=None, describir=None, enviar: bool = False) -> dict:
    """
    Una revisión (cada minuto, a toda hora y todos los días): del listado de EstaQ de ayer y hoy
    (campanas_detalle), avisa las campañas de Analítica que aún no se avisaron, con su base
    leída de EstaQ (leer_registros(id) = EstaqClient.registros_campana). Para no enviar una
    base a medio subir, espera a que el total de registros sea el mismo en dos revisiones
    seguidas (~1 min). solo = un ID para avisarlo ya (prueba), aunque ya se haya avisado.
    al_leer(campaña del listado, filas) = se llama con la base leída (el Ciclo de clientes la usa
    para saber qué tarea se cargó); si falla, el aviso sigue.
    describir(campaña del listado, filas) = descripción de su tarea del Ciclo para el correo, o None.
    enviar = False (por defecto, jtortiz 19/11/2026): el correo "Directo en EstaQ" ya NO sale;
    solo se llama al_leer (Ciclo) y se anota como revisada. Programación → resumen por líder;
    Ciclo / pantalla → aviso_omnic.
    """
    cfg = leer_config(config)
    dia = ahora.date()
    dias = {(dia - timedelta(days=1)).isoformat(), dia.isoformat()}
    hecho = {"avisadas": [], "esperando": [], "errores": []}
    if not cfg["para"] and not any(cfg["lideres"].values()):
        hecho["errores"].append("Falta bitacora.avisos.para (a quién enviar)")
        return hecho
    avisadas = set(leer_enviados(dia)["ids"]) | set(leer_enviados(dia - timedelta(days=1))["ids"])
    for e in listado or []:
        cid = str(e.get("id") or "")
        if not cid or e.get("inicio") not in dias or e.get("tipo") == "Agente":
            continue
        motivo = motivo_analitica(e.get("nombre"), e.get("creador"), cfg["usuarios"])
        if not motivo or (cid != solo if solo else cid in avisadas):
            continue
        total = (e.get("progreso") or [0, 0])[1] or 0
        antes = anotar_total(dia, cid, total)
        if not total or (not solo and antes != total):
            hecho["esperando"].append(f"{e.get('nombre')} ({'sin registros' if not total else f'base subiendo: {_n(total)}'})")
            continue
        try:
            encabezados, filas_bq = clientes_marcador(client, cid, dia)
            telefono2 = {f[0]: str(f[2] or "").strip() for f in filas_bq if f[0] and str(f[2] or "").strip()}
            encabezados, filas = clientes_estaq(leer_registros(cid), telefono2)
            if not filas:
                hecho["esperando"].append(f"{e.get('nombre')} (EstaQ no devolvió registros)")
                continue
            if al_leer:
                try:
                    al_leer(e, filas)
                except Exception as exc:
                    hecho["errores"].append(f"{e.get('nombre')} ({cid}): Ciclo: {exc}")
            if not enviar:
                marcar(dia, {cid: f"{ahora:%H:%M} EstaQ ({len(filas)} clientes) · sin correo"})
                continue
            c = _campana_estaq(e, motivo, total)
            if describir:
                try:
                    c["descripcion"] = describir(e, filas)
                except Exception as exc:
                    hecho["errores"].append(f"{e.get('nombre')} ({cid}): descripción: {exc}")
            para, encargado = destinatarios(cfg, c["operacion"])
            c["encargado"] = texto_encargado(cfg, c["operacion"], encargado)
            enviar_aviso(config.get("gmail") or {}, para, c, encabezados, filas, cco(cfg, para, c["operacion"]))
            n = len(para) + len(cco(cfg, para, c["operacion"]))
            marcar(dia, {cid: f"{ahora:%H:%M} EstaQ ({len(filas)} clientes) → {n} correo(s)"})
            hecho["avisadas"].append(f"{e.get('nombre')} ({cid}, {len(filas)} clientes → {n} correo(s))")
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
    p.add_argument("--vista-tarea", help="ID de una tarea del Ciclo: arma el correo de su campaña en un HTML, sin enviar")
    p.add_argument("--salida", default="vista_aviso.html", help="archivo del HTML de --vista-tarea")
    p.add_argument("--enviar-prueba-a", help="con --vista-tarea: lo envía SOLO a este correo, con (PRUEBA) en el asunto")
    a = p.parse_args()
    import pytz
    from conexion_bigquery import get_bigquery_client
    from services.estaq_service import EstaqClient
    ahora = datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)
    config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
    if a.vista_tarea:   # Prueba: no toca EstaQ ni le llega a nadie más.
        import ciclo as _ci
        import ciclo_bq as _cb
        bq = get_bigquery_client()
        t = _cb.tarea(bq, a.vista_tarea)
        if not t:
            sys.exit(f"No existe la tarea {a.vista_tarea}")
        plan = _ci.plan_carga(t)
        nombre = plan["partes"][0]["nombre"]
        c = {"campana_id": "(prueba)", "nombre": nombre, "operacion": operacion_por_nombre(nombre), "tipo": plan["tipo_marcado"] or "",
             "cargado_por": t.get("usuario") or "", "disparador": "Pantalla Omnic", "registros": plan["partes"][0]["registros"],
             "descripcion": _ci.descripcion_tarea(t)}
        Path(a.salida).write_text(html_aviso(c), encoding="utf-8")
        print(f"Vista en {a.salida}\n{asunto(c)}\n\n{texto_aviso(c)}")
        if a.enviar_prueba_a:
            base = _cb.filas(bq, t)[:plan["partes"][0]["registros"]]
            enviar_aviso(config.get("gmail") or {}, correos_validos(a.enviar_prueba_a)[:1], c,
                         ["Contacto__c", "Teléfono 1"], [f[:2] for f in base], sufijo="(PRUEBA)")
            print(f"Enviado solo a {a.enviar_prueba_a}")
        sys.exit(0)
    from datetime import timedelta as _td
    listado = EstaqClient().campanas_detalle((ahora.date() - _td(days=1)).isoformat(), ahora.date().isoformat())
    if not (a.campana or a.revisar):
        cfg = leer_config(config)
        for e in listado:
            m = motivo_analitica(e.get("nombre"), e.get("creador"), cfg["usuarios"])
            if m and e.get("inicio") == ahora.date().isoformat() and e.get("tipo") != "Agente":
                print(f"{e['id']}  {e.get('estado', ''):<13} {e.get('creador', ''):<18} {m:<22} {e.get('nombre')}")
        sys.exit(0)
    cliente_estaq = EstaqClient()
    print(json.dumps(revisar(get_bigquery_client(), config, ahora, listado, cliente_estaq.registros_campana,
                             solo=a.campana), ensure_ascii=False, indent=1))
