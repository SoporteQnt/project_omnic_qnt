"""
bitacora.py — Bitácora de las campañas cargadas en el día, para los líderes.

Una fila por campaña con las 5 etapas del flujo:

  1. Carga          qué se subió: canal, operación, campaña/ID, tipo, hora y estado.
  2. Disparador     quién la lanzó: desde la pantalla, una programación de Omnic o
                    fuera de Omnic (EstaQ directo, de cualquier usuario).
  3. Validación     registros consultados → filtrados (duplicados, lista negra de
                    tutelas, inválidos) → cargados.
  4. Registro en la bitácora   la fila queda en la Google Sheet (pestaña "Bitácora")
                    y en el Excel del día.
  5. Registro del envío        el correo con el resumen HTML + Excel a los encargados
                    de cada operación (sección "bitacora" de config.json).

Al día siguiente se vuelve a armar el día anterior: las filas de ese día se
reemplazan en la hoja con los resultados completos (contactos efectivos,
positivos del IVR y acuerdos, de informe_marcador.obtener_informe).

Fuentes: las cargas hechas desde Omnic salen de logs/envios/envios_<día>.txt
(registro_logs; quién cargó, validación, error y la consulta) y todas las
campañas que marcaron ese día, de SalesForce.Campanas_Marcador (vía
informe_marcador). La consulta SQL solo se muestra en el aplicativo (/bitacora):
nunca va en el correo, el Excel ni la hoja.

Sin Flask: el cliente de BigQuery y la sesión de Google llegan como parámetros.
Prueba desde la consola (no escribe en BigQuery):
    python bitacora.py                       # muestra la bitácora de hoy
    python bitacora.py --dia 2026-10-20 --excel bitacora.xlsx
    python bitacora.py --enviar-prueba       # correo solo a bitacora.correo_prueba
    python bitacora.py --hoja                # escribe las filas del día en la hoja
"""

import io
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

CARPETA_ENVIOS = Path(__file__).resolve().parent / "logs" / "envios"
SCOPE_HOJA = "https://www.googleapis.com/auth/spreadsheets"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets/{id}"
PESTANA = "Bitácora"
SEPARADOR = "═" * 78
DIAS_PREVIOS = 3  # una campaña se puede cargar hasta 3 días antes de que empiece

ESTADOS = {"ENVIADO": "Cargada", "PARCIAL": "Parcial", "ERROR": "Error", "BLOQUEADO": "Bloqueada"}

# Código en el nombre de la campaña → operación (cuando no hay datos del marcador).
CODIGOS_OPERACION = [
    (r"\bDIG(ITAL)?\b", "DIGITAL"), (r"\bRBK\b", "RBK"), (r"\bREC(AUDO)?\b", "RECAUDO"),
    (r"\bJUD(ICIAL|IRICO)?\b|\bJURIDICO\b", "JURIDICO"), (r"\bMAN(TO|TENIMIENTO)?\b", "MANTENIMIENTO"),
    (r"\bSAT[EÉ]LITES?\b|\bMORACERO\b|\bAVALOGIC\b|\bVICBRA\b|\bALVIA ?TECH\b", "SATELITES"),
]

# Columnas de la hoja y del Excel (la consulta no está: solo va en el aplicativo).
COLUMNAS = [
    ("fecha", "Fecha"), ("hora", "Hora carga"), ("canal", "Canal"), ("operacion", "Operación"),
    ("campana_id", "Campaña ID"), ("nombre", "Campaña"), ("tipo", "Tipo"), ("horario", "Horario"),
    ("estado", "Carga"), ("estado_estaq", "Estado en EstaQ"),
    ("disparador", "Disparador"), ("cargado_por", "Cargado por"),
    ("consultados", "Consultados"), ("filtrados", "Filtrados"), ("cargados", "Cargados"),
    ("detalle_filtro", "Validación"), ("error", "Error"),
    ("contactos", "Contactos efectivos"), ("positivos", "Positivos IVR"), ("acuerdos", "Acuerdos"),
    ("resultados_al", "Resultados al"), ("registrado", "Registro en la bitácora"),
    ("correo", "Registro del envío"),
]


# ─── 1-3. Cargas desde Omnic (logs/envios) ───────────────────────────────────

def _numero(texto):
    try:
        return int(str(texto).replace(".", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def leer_envios(texto: str) -> list:
    """Bloques de logs/envios/envios_<día>.txt (registro_logs.registrar_envio) → dicts."""
    cargas = []
    for bloque in texto.split(SEPARADOR):
        lineas = [l for l in bloque.strip("\n").splitlines()]
        if not lineas or " · " not in lineas[0]:
            continue
        partes = [p.strip() for p in lineas[0].split(" · ")]
        if len(partes) < 3:
            continue
        c = {"momento": partes[0], "canal": partes[1], "estado": partes[2], "datos": {}, "clientes": {},
             "consulta": ""}
        consulta = None
        for l in lineas[1:]:
            if consulta is not None:
                consulta.append(l[4:] if l.startswith("    ") else l)
                continue
            if l.startswith("Consulta:"):
                consulta = []
                continue
            clave, _, valor = l.partition(":")
            valor = valor.strip()
            if clave == "Usuario":
                m = re.match(r"(.*?)\s*\((.*)\)\s*$", valor)
                c["usuario"], c["origen"] = (m.group(1), m.group(2)) if m else (valor, "")
            elif clave == "Campaña":
                c["campana"] = valor
            elif clave == "Clientes":
                for p in valor.split(" · "):
                    etiqueta, _, n = p.strip().rpartition(" ")
                    if etiqueta:
                        c["clientes"][etiqueta] = _numero(n)
            elif clave == "Error":
                c["error"] = valor
            elif clave:
                c["datos"][clave.strip()] = valor
        c["consulta"] = "\n".join(consulta or []).strip()
        cargas.append(c)
    return cargas


def cargas_del_dia(dia: date, carpeta: Path = CARPETA_ENVIOS) -> list:
    ruta = carpeta / f"envios_{dia:%Y-%m-%d}.txt"
    if not ruta.exists():
        return []
    return leer_envios(ruta.read_text(encoding="utf-8", errors="replace"))


def _disparador(origen: str) -> str:
    o = (origen or "").lower()
    if "programación" in o:
        return "Programación Omnic" + (f" #{o.split('#')[-1]}" if "#" in o else "")
    if "pantalla" in o:
        return "Pantalla Omnic"
    return "Proceso automático Omnic"


def operacion_por_nombre(nombre: str) -> str:
    n = (nombre or "").upper()
    for patron, op in CODIGOS_OPERACION:
        if re.search(patron, n):
            return op
    return "OTROS"


def fila_de_carga(c: dict) -> dict:
    """Una carga de Omnic → fila de la bitácora (etapas 1 a 3)."""
    campana = c.get("campana") or ""
    campana_id, nombre = "", campana
    m = re.search(r"\s*\(EstaQ ([^)]*)\)\s*$", campana)
    if m:
        nombre = campana[:m.start()].strip()
        campana_id = "" if "sin crear" in m.group(1) else m.group(1).strip()
    elif c.get("canal") == "WOLKVOX":
        m = re.search(r"campaña (\S+)", c["datos"].get("Wolkvox", ""))
        campana_id = m.group(1) if m else ""
    cl = c.get("clientes") or {}
    consultados = cl.get("consultados") or cl.get("registros") or cl.get("filas")
    cargados = cl.get("enviados") if "enviados" in cl else (cl.get("registros") if c["estado"] == "ENVIADO" else 0)
    filtros = {k: v for k, v in cl.items() if k in ("lista negra", "duplicados", "inválidos", "sin dato del saludo")
               and v}
    if filtros:
        filtrados = sum(filtros.values())
    elif c["estado"] in ("ENVIADO", "PARCIAL") and consultados is not None and cargados is not None:
        filtrados = max(consultados - cargados, 0)
    else:
        filtrados = None  # con error no se sabe cuántos habrían quedado
    return {
        "fecha": c["momento"][:10], "hora": c["momento"][11:16], "canal": c["canal"].title() if c["canal"] != "IVR"
        else "Marcador", "operacion": operacion_por_nombre(nombre), "campana_id": campana_id, "nombre": nombre,
        "tipo": c["datos"].get("Tipo") or "", "estado": ESTADOS.get(c["estado"], c["estado"].title()),
        "disparador": _disparador(c.get("origen")), "cargado_por": c.get("usuario") or "",
        "consultados": consultados, "filtrados": filtrados, "cargados": cargados,
        "detalle_filtro": " · ".join(f"{k} {v}" for k, v in filtros.items()), "error": c.get("error") or "",
        "consulta": c.get("consulta") or "", "omnic": True,
    }


# ─── Campañas del marcador del día (BigQuery) y resultados ───────────────────

def fila_de_estaq(e: dict) -> dict:
    """Campaña del listado de EstaQ (services.estaq_service.leer_listado_campanas) → fila."""
    total = (e.get("progreso") or [None, None])[1]
    return {
        "fecha": "", "hora": "", "canal": "Marcador", "operacion": operacion_por_nombre(e.get("nombre")),
        "campana_id": str(e.get("id") or ""), "nombre": e.get("nombre") or "", "tipo": e.get("tipo") or "",
        "estado": "Cargada", "disparador": "EstaQ directo", "cargado_por": e.get("creador") or "",
        "consultados": None, "filtrados": None, "cargados": total,
        "detalle_filtro": "", "error": "", "consulta": "", "omnic": False,
    }


def fila_de_marcador(f: dict) -> dict:
    """Fila de informe_marcador (campaña que marcó ese día, sin listado de EstaQ) → fila."""
    return {
        "fecha": "", "hora": "", "canal": "Marcador", "operacion": f.get("operacion") or "OTROS",
        "campana_id": str(f.get("campana") or ""), "nombre": f.get("nombre") or "", "tipo": f.get("tipo") or "",
        "estado": "Cargada", "disparador": "EstaQ directo", "cargado_por": "",
        "consultados": None, "filtrados": None, "cargados": f.get("base") or f.get("registros"),
        "detalle_filtro": "", "error": "", "consulta": "", "omnic": False,
    }


def _resultados(f: dict) -> dict:
    return {"contactos": f.get("efectivos") or 0, "positivos": f.get("positivos_ivr") or 0,
            "acuerdos": f.get("acuerdos") or 0}


def subidas_estaq(listado: list, dia: date) -> list:
    """Del listado de EstaQ, las campañas que empiezan ese día (sin los logueos de agentes)."""
    return [e for e in listado or [] if e.get("inicio") == dia.isoformat() and e.get("tipo") != "Agente"]


def armar_bitacora(dia: date, cargas: list, informe_filas: list, ahora: datetime, estaq: list = None,
                   cargas_previas: list = None) -> list:
    """
    Una fila por campaña subida ese día:
      - estaq: listado de EstaQ del día; manda qué se subió (inicio = ese día), su
        creador, horario, estado y total de registros. Sin listado (None) se toman
        las campañas que marcaron ese día en BigQuery (informe_filas).
      - cargas: cargas de Omnic de ese día (logs/envios); cargas_previas: las de los
        días anteriores, solo para reconocer campañas cargadas antes para este día.
        Una carga de Omnic pone quién cargó, el disparador, la validación y el error;
        las que no son de EstaQ (Robot, SMS, Email) o fallaron van como su propia fila.
      - informe_filas: informe_marcador del día; pone operación, tipo y resultados.
    """
    marcador = {str(f.get("campana")): f for f in informe_filas or []}
    if estaq is not None:
        base = {str(e["id"]): fila_de_estaq(e) for e in subidas_estaq(estaq, dia)}
        horarios = {str(e["id"]): e for e in estaq}
    else:
        base = {cid: fila_de_marcador(m) for cid, m in marcador.items()}
        horarios = {}
    sueltas = []
    for c, del_dia in [(c, False) for c in cargas_previas or []] + [(c, True) for c in cargas or []]:
        fila = fila_de_carga(c)
        cid = fila["campana_id"]
        if cid and cid in base:
            anterior = base[cid]
            # Gana la última carga buena (p. ej. "Cambiar registros" la vuelve a cargar).
            if anterior["omnic"] and anterior["estado"] == "Cargada" and fila["estado"] != "Cargada":
                continue
            if not del_dia:
                fila["hora"] = f"{c['momento'][8:10]}/{c['momento'][5:7]} {fila['hora']}"
            base[cid] = fila
        elif del_dia and not (cid and fila["estado"] == "Cargada" and fila["canal"] == "Marcador"
                              and estaq is not None):
            sueltas.append(fila)
    filas = list(base.values()) + sueltas
    hoy = ahora.date() == dia
    for f in filas:
        f["fecha"] = dia.isoformat()
        m = marcador.get(f["campana_id"]) if f["campana_id"] else None
        if m:
            f["operacion"] = m.get("operacion") or f["operacion"]
            f["tipo"] = m.get("tipo") or f["tipo"]
            f.update(_resultados(m))
        else:
            f.update(contactos=None, positivos=None, acuerdos=None)
        e = horarios.get(f["campana_id"]) or {}
        f["horario"] = e.get("horario") or ""
        f["estado_estaq"] = e.get("estado") or ""
        if not f["hora"] and f["horario"]:
            f["hora"] = f["horario"][:5]
        f["resultados_al"] = (f"parcial {ahora:%H:%M}" if hoy else "cierre del día") \
            if f["estado"] == "Cargada" and f["canal"] == "Marcador" else ""
    filas.sort(key=lambda f: (f["operacion"], f["hora"][-5:], f["nombre"]))
    return filas


def bitacora_del_dia(client, dia: date, ahora: datetime, refrescar: bool = False, estaq=True) -> list:
    """
    Lee logs/envios, el listado de EstaQ (estaq=True lo lee, una lista lo usa tal
    cual, None no lo usa) y BigQuery (informe_marcador, con su caché).
    """
    import informe_marcador as im
    if estaq is True:
        from services.estaq_service import EstaqClient
        d = dia.isoformat()
        estaq = EstaqClient().campanas_detalle(d, d)
    informe = im.obtener_informe(client, dia, ahora, refrescar)
    previas = [c for n in range(1, DIAS_PREVIOS + 1) for c in cargas_del_dia(dia - timedelta(days=n))]
    return armar_bitacora(dia, cargas_del_dia(dia), informe["filas"], ahora.replace(tzinfo=None), estaq, previas)


def resumen(filas: list) -> dict:
    """Totales de las 5 etapas, para la franja del correo y la página."""
    cargadas = [f for f in filas if f["estado"] == "Cargada"]
    return {
        "campanas": len(filas), "cargadas": len(cargadas), "con_error": sum(f["estado"] != "Cargada" for f in filas),
        "omnic": sum(f["omnic"] for f in filas), "fuera": sum(not f["omnic"] for f in filas),
        "programadas": sum(f["disparador"].startswith("Programación") for f in filas),
        "registros": sum(f["cargados"] or 0 for f in cargadas), "filtrados": sum(f["filtrados"] or 0 for f in filas),
        "contactos": sum(f["contactos"] or 0 for f in filas), "positivos": sum(f["positivos"] or 0 for f in filas),
        "acuerdos": sum(f["acuerdos"] or 0 for f in filas),
        "operaciones": sorted({f["operacion"] for f in filas}),
    }


# ─── 4. Registro en la bitácora: Excel y Google Sheet ────────────────────────

def _valor(v):
    return "" if v is None else v


def tabla(filas: list) -> list:
    """Encabezados + filas en el orden de COLUMNAS (sin la consulta)."""
    return [[t for _, t in COLUMNAS]] + [[_valor(f.get(k)) for k, _ in COLUMNAS] for f in filas]


def excel_bitacora(filas: list) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = PESTANA
    for fila in tabla(filas):
        ws.append(fila)
    for celda in ws[1]:
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="007FBC")
    anchos = {"Campaña": 46, "Validación": 34, "Error": 40, "Cargado por": 26, "Disparador": 24}
    for i, (_, t) in enumerate(COLUMNAS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = anchos.get(t, max(12, len(t) + 2))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class ErrorHoja(Exception):
    """La hoja no se pudo leer o escribir."""


def id_hoja(valor: str) -> str:
    m = re.search(r"/spreadsheets/d/([\w-]+)", valor or "")
    return m.group(1) if m else (valor or "").strip()


def _respuesta(r, que):
    if r.status_code == 403:
        raise ErrorHoja(f"{que}: la hoja no está compartida como Editor con la cuenta de servicio")
    if r.status_code == 404:
        raise ErrorHoja(f"{que}: no existe una hoja con ese enlace")
    if r.status_code >= 300:
        raise ErrorHoja(f"{que}: Google Sheets respondió HTTP {r.status_code} {r.text[:200]}")
    return r.json() if r.content else {}


def escribir_hoja(sesion, hoja: str, filas: list, dia: date, pestana: str = PESTANA) -> int:
    """
    Reemplaza en la pestaña las filas de ese día por las nuevas y deja las de los
    otros días como estaban (así el día siguiente completa los resultados).
    Si la pestaña no existe la crea. sesion: google.auth AuthorizedSession.
    Devuelve el total de filas de la pestaña.
    """
    base = SHEETS_API.format(id=id_hoja(hoja))
    meta = _respuesta(sesion.get(base, params={"fields": "sheets.properties.title"}, timeout=60), "Leer la hoja")
    if pestana not in [s["properties"]["title"] for s in meta.get("sheets", [])]:
        _respuesta(sesion.post(f"{base}:batchUpdate", json={"requests": [{"addSheet": {"properties": {
            "title": pestana, "gridProperties": {"frozenRowCount": 1}}}}]}, timeout=60), "Crear la pestaña")
    rango = f"'{pestana}'"
    actuales = _respuesta(sesion.get(f"{base}/values/{rango}", timeout=60), "Leer la pestaña").get("values", [])
    nuevas = tabla(filas)
    otras = [f for f in actuales[1:] if f and str(f[0]) != dia.isoformat()]
    valores = [nuevas[0]] + sorted(otras + nuevas[1:], key=lambda f: (str(f[0]), str(f[1])))
    _respuesta(sesion.post(f"{base}/values/{rango}:clear", timeout=60), "Limpiar la pestaña")
    _respuesta(sesion.put(f"{base}/values/{rango}!A1", params={"valueInputOption": "RAW"},
                          json={"values": valores}, timeout=60), "Escribir la pestaña")
    return len(valores) - 1


def sesion_google(clave: str):
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    return AuthorizedSession(service_account.Credentials.from_service_account_file(clave, scopes=[SCOPE_HOJA]))


# ─── 5. Registro del envío: correo por operación ─────────────────────────────

def leer_config(config: dict) -> dict:
    """Sección "bitacora" de config.json: activo, hoja, pestana, hora_envio,
    hora_resultados, correo_prueba y encargados {OPERACION: [correos]}."""
    b = dict((config or {}).get("bitacora") or {})
    b["activo"] = bool(b.get("activo"))
    b["hoja"] = (b.get("hoja") or "").strip()
    b["pestana"] = (b.get("pestana") or PESTANA).strip()
    b["hora_envio"] = b.get("hora_envio", 18)
    b["hora_resultados"] = b.get("hora_resultados", 7)
    b["correo_prueba"] = (b.get("correo_prueba") or "").strip()
    b["encargados"] = {str(k).upper(): [c.strip() for c in v if str(c).strip()]
                       for k, v in (b.get("encargados") or {}).items()}
    return b


def destinos(filas: list, cfg: dict, prueba: bool) -> list:
    """[(destinatarios, operaciones)]: un correo por operación con sus encargados;
    en prueba, un solo correo con todas las operaciones a correo_prueba."""
    ops = sorted({f["operacion"] for f in filas})
    if prueba:
        return [([cfg["correo_prueba"]], ops)] if cfg["correo_prueba"] else []
    return [(cfg["encargados"][op], [op]) for op in ops if cfg["encargados"].get(op)]


CSS = """
.w{font-family:'Segoe UI',Roboto,Arial,sans-serif;color:#101828;background:#f2f4f7;padding:16px}
.box{background:#fff;border:1px solid #eaecf0;border-radius:10px;width:100%;margin-bottom:14px}
.box>tbody>tr>td{padding:14px 16px}
h1{font-size:20px;margin:0 0 2px}
h2{font-size:15px;margin:0 0 8px}
.s{color:#667085;font-size:12px}
.et{border-collapse:separate;border-spacing:6px 0;width:100%}
.et td{background:#f9fafb;border:1px solid #eaecf0;border-radius:8px;padding:8px 10px;vertical-align:top;width:20%}
.en{font-size:11px;color:#007FBC;font-weight:700;text-transform:uppercase;letter-spacing:.3px}
.ev{font-size:20px;font-weight:700;margin:2px 0}
.t{border-collapse:collapse;width:100%}
.t th{padding:6px 8px;font-size:11px;color:#667085;text-align:left;text-transform:uppercase;background:#f9fafb;border-bottom:1px solid #eaecf0;white-space:nowrap}
.t td{padding:7px 8px;border-bottom:1px solid #eaecf0;font-size:12px;vertical-align:top}
.r{text-align:right;white-space:nowrap}
.p{display:inline-block;padding:2px 8px;border-radius:10px;font-size:11px;font-weight:700;white-space:nowrap}
.ok{background:#d1fadf;color:#067647}
.er{background:#fee4e2;color:#b42318}
.fu{background:#eaecf0;color:#344054}
"""


def _n(v) -> str:
    return "—" if v in (None, "") else f"{int(v):,}".replace(",", ".")


def _fecha_larga(dia: str) -> str:
    d = datetime.strptime(dia, "%Y-%m-%d")
    dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
             "noviembre", "diciembre"]
    return f"{dias[d.weekday()]} {d.day} de {meses[d.month - 1]}"


def _etapas(r: dict) -> str:
    errores = f" · {r['con_error']} con error" if r["con_error"] else ""
    celdas = [
        ("1 · Carga", _n(r["cargadas"]), f"campañas cargadas{errores}"),
        ("2 · Disparador", _n(r["omnic"]), f"desde Omnic ({r['programadas']} programadas) · {r['fuera']} fuera de Omnic"),
        ("3 · Validación", _n(r["registros"]), f"registros cargados · {_n(r['filtrados'])} filtrados"),
        ("4 · Bitácora", _n(r["campanas"]), "filas en la hoja y en el Excel adjunto"),
        ("5 · Resultados", _n(r["contactos"]), f"contactos · {_n(r['positivos'])} positivos · {_n(r['acuerdos'])} acuerdos"),
    ]
    return "<table class='et'><tr>" + "".join(
        f"<td><div class='en'>{escape(a)}</div><div class='ev'>{escape(b)}</div><div class='s'>{escape(c)}</div></td>"
        for a, b, c in celdas) + "</tr></table>"


def _pastilla(f: dict) -> str:
    if f["estado"] != "Cargada":
        return f"<span class='p er'>{escape(f['estado'])}</span>"
    return "<span class='p ok'>Cargada</span>" if f["omnic"] else "<span class='p fu'>Cargada</span>"


def html_bitacora(filas: list, dia: str, generado: str) -> str:
    """Correo: franja de las 5 etapas y una tabla por operación (sin consultas)."""
    r = resumen(filas)
    cuerpo = []
    for op in r["operaciones"]:
        de_op = [f for f in filas if f["operacion"] == op]
        trs = "".join(
            f"<tr><td class='r'>{escape(f['hora'])}</td><td>{escape(f['nombre'])}"
            f"<div class='s'>{escape(f['canal'])} {escape(f['campana_id'])} · {escape(f['tipo'])}"
            + (f" · {escape(f['horario'])}" if f.get("horario") else "")
            + (f" · {escape(f['estado_estaq'])}" if f.get("estado_estaq") else "") + "</div>"
            + (f"<div class='s' style='color:#b42318'>{escape(f['error'][:200])}</div>" if f["error"] else "")
            + f"</td><td>{_pastilla(f)}</td><td>{escape(f['disparador'])}"
            f"<div class='s'>{escape(f['cargado_por'])}</div></td>"
            f"<td class='r'>{_n(f['consultados'])}</td><td class='r'>{_n(f['filtrados'])}</td>"
            f"<td class='r'><b>{_n(f['cargados'])}</b></td><td class='r'>{_n(f['contactos'])}</td>"
            f"<td class='r'>{_n(f['positivos'])}</td><td class='r'>{_n(f['acuerdos'])}</td></tr>"
            for f in de_op)
        cuerpo.append(
            f"<table class='box'><tr><td><h2>{escape(op)} · {len(de_op)} campaña(s)</h2>"
            "<table class='t'><tr><th>Hora</th><th>Campaña</th><th>Carga</th><th>Disparador</th>"
            "<th class='r'>Consultados</th><th class='r'>Filtrados</th><th class='r'>Cargados</th>"
            "<th class='r'>Contactos</th><th class='r'>Positivos</th><th class='r'>Acuerdos</th></tr>"
            f"{trs}</table></td></tr></table>")
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body><div class='w'>"
            f"<table class='box'><tr><td><h1>Bitácora de campañas · {escape(_fecha_larga(dia))}</h1>"
            f"<div class='s'>Generada {escape(generado)} · resultados {escape(filas[0]['resultados_al'] if filas else '')}"
            " · el Excel adjunto tiene todas las columnas</div><br>"
            f"{_etapas(r)}</td></tr></table>{''.join(cuerpo)}"
            "<div class='s'>Omnic · Las consultas de cada campaña están en el aplicativo (Bitácora).</div>"
            "</div></body></html>")


def texto_bitacora(filas: list, dia: str) -> str:
    r = resumen(filas)
    lineas = [f"Bitácora de campañas · {_fecha_larga(dia)}",
              f"{r['cargadas']} cargadas · {r['con_error']} con error · {_n(r['registros'])} registros · "
              f"{_n(r['contactos'])} contactos · {_n(r['acuerdos'])} acuerdos", ""]
    for f in filas:
        lineas.append(f"{f['operacion']} · {f['hora']} · {f['nombre']} · {f['estado']} · {_n(f['cargados'])} registros")
    return "\n".join(lineas)


def enviar(filas: list, dia: str, gmail: dict, destinatarios: list, prueba: bool, generado: str) -> None:
    """Envía el correo (HTML + texto + Excel) con informe_marcador._enviar (Gmail SMTP)."""
    import informe_marcador as im
    r = resumen(filas)
    ops = sorted({f["operacion"] for f in filas})
    asunto = (f"Bitácora de campañas {_fecha_larga(dia)}" + (f" · {ops[0]}" if len(ops) == 1 else "")
              + f" · {r['cargadas']} cargadas" + (f" · {r['con_error']} con error" if r["con_error"] else ""))
    im._enviar(gmail, destinatarios, asunto, "(PRUEBA)" if prueba else "", texto_bitacora(filas, dia),
               html_bitacora(filas, dia, generado), excel_bitacora(filas), f"bitacora_campanas_{dia}.xlsx")


def correr(client, config: dict, dia: date, ahora: datetime, *, prueba: bool, hoja: bool = True,
           correo: bool = True, refrescar: bool = True, sesion=None) -> dict:
    """
    El flujo completo de un día: arma la bitácora (1-3), la escribe en la hoja (4)
    y envía el correo a los encargados (5). Devuelve qué hizo; un paso que falla
    no frena los demás y queda en "errores".
    """
    import informe_marcador as im
    from modo_prueba import es_copia_prueba
    cfg = leer_config(config)
    # En la copia de prueba no se entra a EstaQ: solo BigQuery y logs/envios.
    filas = bitacora_del_dia(client, dia, ahora, refrescar, estaq=None if es_copia_prueba() else True)
    generado = ahora.strftime("%d/%m/%Y %H:%M")
    hecho = {"dia": dia.isoformat(), "filas": len(filas), "hoja": None, "correos": [], "errores": []}
    if correo:
        gmail = im.leer_config_gmail(config)
        for para, ops in destinos(filas, cfg, prueba):
            de_ops = [f for f in filas if f["operacion"] in ops]
            try:
                enviar(de_ops, dia.isoformat(), gmail, para, prueba, generado)
                hecho["correos"].append({"para": para, "operaciones": ops, "campanas": len(de_ops)})
                for f in de_ops:
                    f["correo"] = f"{generado} → {', '.join(para)}" + (" (prueba)" if prueba else "")
            except Exception as e:
                hecho["errores"].append(f"Correo a {', '.join(para)}: {e}")
        if not destinos(filas, cfg, prueba):
            hecho["errores"].append("No hay destinatarios: falta bitacora.correo_prueba o bitacora.encargados")
    if hoja and cfg["hoja"]:
        try:
            for f in filas:
                f["registrado"] = generado
            sesion = sesion or sesion_google(str(Path(__file__).resolve().parent / "config" / "google_key.json"))
            hecho["hoja"] = escribir_hoja(sesion, cfg["hoja"], filas, dia, cfg["pestana"])
        except Exception as e:
            hecho["errores"].append(f"Hoja: {e}")
    elif hoja:
        hecho["errores"].append("Falta bitacora.hoja (enlace de la Google Sheet) en config.json")
    hecho["bitacora"] = filas
    return hecho


def dia_resultados(hoy: date) -> date:
    """Día que se completa con resultados: el anterior (el lunes, el sábado)."""
    return hoy - timedelta(days=2 if hoy.weekday() == 0 else 1)


if __name__ == "__main__":
    import argparse
    import json
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    p = argparse.ArgumentParser(description="Bitácora de campañas del día")
    p.add_argument("--dia", help="AAAA-MM-DD (por defecto hoy)")
    p.add_argument("--excel", help="guarda el Excel en esta ruta")
    p.add_argument("--html", help="guarda el correo HTML en esta ruta")
    p.add_argument("--enviar-prueba", action="store_true", help="envía el correo solo a bitacora.correo_prueba")
    p.add_argument("--hoja", action="store_true", help="escribe las filas del día en la Google Sheet")
    a = p.parse_args()
    import pytz
    from conexion_bigquery import get_bigquery_client
    ahora = datetime.now(pytz.timezone("America/Bogota")).replace(tzinfo=None)
    dia = datetime.strptime(a.dia, "%Y-%m-%d").date() if a.dia else ahora.date()
    config = json.loads((Path(__file__).resolve().parent / "config.json").read_text(encoding="utf-8"))
    cliente = get_bigquery_client()
    if a.enviar_prueba or a.hoja:
        res = correr(cliente, config, dia, ahora, prueba=True, hoja=a.hoja, correo=a.enviar_prueba)
        filas = res.pop("bitacora")
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        filas = bitacora_del_dia(cliente, dia, ahora)
    for f in filas:
        print(f"{f['operacion']:<13} {f['hora']:>5} {f['canal']:<8} {f['campana_id']:>7} {f['estado']:<8} "
              f"{_n(f['cargados']):>7}  {f['disparador']:<24} {f['nombre'][:45]}")
    print(json.dumps(resumen(filas), ensure_ascii=False))
    if a.excel:
        Path(a.excel).write_bytes(excel_bitacora(filas))
    if a.html:
        Path(a.html).write_text(html_bitacora(filas, dia.isoformat(), ahora.strftime("%d/%m/%Y %H:%M")),
                                encoding="utf-8")
