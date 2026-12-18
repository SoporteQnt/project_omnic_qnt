"""
parrilla_omnic.py — la parrilla de mensajería en Omnic (jcdelgadillo 18/12/2026).

Proceso (decidido con jcdelgadillo 18/12/2026, al quedar a cargo de la mensajería):
  1. Sesión de estrategia del mes con Claude (skill /parrilla-mes) → presentación (PDF) y las
     LÍNEAS de la parrilla del mes en BigQuery (`Mensajeria.Omnic_Parrilla`). Cada día la skill
     /mensajeria escribe las líneas del día y sube su BASE (`Mensajeria.Omnic_Parrilla_Base`,
     clientes a enviar + grupo de control).
  2. SMS › Parrilla (Omnic): las líneas del día; «Cargar» manda la línea por la API de COCOM
     (Infobip) o de Raptor, con las mismas depuraciones de siempre (tutelas, filtro de cartera,
     ley de contacto, quien ya recibió hoy, repetidos). Solo Admin y los cargadores de
     `config.json` `mensajeria.cargadores`.
  3. SMS › Apoyos: Comercial sube un Excel + texto + ID y lo carga él mismo (otra línea del día,
     tipo «apoyo»).
  4. SMS › En vivo (el día) y SMS › Resultados (el mes, por línea y CTA, contra el control).

Una LÍNEA = un envío de un día: campaña («APOYO AZUL TODAVIA PESA 18-12-2026 SMS»), familia,
hilo, ID de campaña, ID de mensaje, texto, CTA, proveedor y % de control. La tabla nunca se
borra: cambiar una línea es escribir una versión nueva (vale la última por linea_id).

CTA = el final del ID de mensaje (APODIG-PBX40 → PBX): PBX llamada al inbound, WS WhatsApp,
PAG pago, LAND la página (clic). Es la misma regla de SMS › Positivos (positivos_sms.py).

Aquí solo reglas puras (sin Flask, base de datos ni red).
"""

import re
import unicodedata
from datetime import date, datetime

import mensajeria as mj

TIPOS = ("estrategia", "fija", "apoyo")
PROVEEDORES = ("COCOM", "RAPTOR")
GRUPOS = ("envio", "control")
ESTADOS_LINEA = ("activa", "anulada", "por_aprobar", "rechazada")
# por_aprobar: apoyo que pidió Comercial y espera a un Admin o cargador (18/12/2026); rechazada: no se aprobó.
ESTADOS_FUERA = ("anulada", "rechazada")   # no salen en la parrilla ni se miden

# CTA por el sufijo del ID de mensaje. OPBX cuenta como PBX y LAN/DIAG como LAND (positivos_sms).
CTAS = {"PBX": "Llamada (inbound)", "WS": "WhatsApp", "PAG": "Pago", "LAND": "Página (clic)"}
_SUFIJO_CTA = {"PBX": "PBX", "OPBX": "PBX", "WS": "WS", "PAG": "PAG", "LAND": "LAND", "LAN": "LAND", "DIAG": "LAND"}
# Respuesta que mide cada CTA (la que pide el SMS).
RESPUESTA_CTA = {"PBX": "inbound", "WS": "whatsapp", "PAG": "pago", "LAND": "clic"}

# Link de cada CTA. WS no tiene fijo: cada línea trae el WhatsApp de quien lo pidió.
LINK_CTA = {
    "PBX": "https://qnt.com.co/wp-content/llamar.html",
    "PAG": "https://qnt.com.co/pagos-qnt/",
    "LAND": "https://portalclientes.qnt.com.co/inicio",
}
PRESENTACION_DEFECTO = "COBRO DIRECTO"
# Apoyos armados en Omnic: [Operador] sale de cada cliente (columna «Presentacion» de su base: QNT en AZUL, COBRO
# DIRECTO en BLACK; apoyos_comercial.presentacion_de, 18/12/2026).
PRESENTACION_AUTO = "SEGUN OPERADOR"

# Largo con que se mide un texto antes de tener la base (los de la skill /mensajeria).
LARGO_VARIABLE = {"nombre": 10, "nombrecliente": 10, "banco": 18, "nombrebanco": 18, "link": 23,
                  "operador": 13, "saldototal": 12, "anos": 2, "porcentaje": 3, "cuota": 10}

# Caracteres GSM 7 bits (un SMS = 160). Cualquier otro (tildes, emojis) = Unicode, 70 por SMS.
_GSM = set("@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZ"
           "ÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà")
_GSM_DOBLE = set("^{}\\[~]|€")

# Esquemas de las tablas de BigQuery: (nombre, tipo, descripción).
ESQUEMA_LINEAS = (
    ("linea_id", "STRING", "AAAAMMDD-<campaña sin fecha>: una línea por día"),
    ("fecha", "DATE", "Día del envío (Colombia)"),
    ("tipo", "STRING", "estrategia | fija | apoyo"),
    ("familia", "STRING", "AZUL, BLACK, JUD, TDR, MANTENIMIENTO, LOCALIZACION…"),
    ("hilo", "STRING", "Hilo o etapa de la estrategia (Todavía pesa, Voluntad…)"),
    ("operacion", "STRING", "Operación u operadores de la base"),
    ("campana", "STRING", "Nombre del envío: «APOYO … DD-MM-AAAA SMS» (Communication_Name)"),
    ("canal", "STRING", "SMS | MAIL"),
    ("proveedor", "STRING", "COCOM | RAPTOR"),
    ("id_campana", "STRING", "ID Campaña de la parrilla"),
    ("id_mensaje", "STRING", "ID del mensaje (su final es el CTA)"),
    ("cta", "STRING", "PBX | WS | PAG | LAND"),
    ("texto", "STRING", "Texto con variables [Nombre] [Banco] [link] [Operador]…"),
    ("presentacion", "STRING", "Lo que va en [Operador] (COBRO DIRECTO…)"),
    ("link", "STRING", "Link del CTA ([link]); en WS el WhatsApp de la línea"),
    ("pct_control", "FLOAT", "Parte de la base que se deja de control (0.1 = 10 %)"),
    ("clientes", "INTEGER", "Clientes a enviar en la base subida"),
    ("control", "INTEGER", "Clientes de control en la base subida"),
    ("solicitado_por", "STRING", "Quién pidió el apoyo"),
    ("notas", "STRING", "Notas (cambios, pendientes)"),
    ("origen", "STRING", "skill | omnic | apoyo-excel | sheet"),
    ("estado", "STRING", "activa | anulada | por_aprobar | rechazada"),
    ("fila_sheet", "INTEGER", "Fila en el Google Sheet de la parrilla (si se copió)"),
    # Columnas de la parrilla del Sheet que no tienen otro campo (18/12/2026): A, C, F, G, I, M, N, O.
    ("seccion", "STRING", "Columna A del Sheet: APOYOS, FIJAS, ESTRATEGIA…"),
    ("query", "STRING", "Columna C: «Manual» o la consulta SQL de la base"),
    ("caracteristicas", "STRING", "Columna F: características de la base"),
    ("objetivo", "STRING", "Columna G: Generar acuerdo, Retomar acuerdo…"),
    ("semana", "STRING", "Columna I: semana del mes"),
    ("dia", "STRING", "Columna J: día de la semana"),
    ("pt", "INTEGER", "Columna M: caracteres del SMS"),
    ("enviado", "BOOLEAN", "Columna N: casilla de enviado"),
    ("dias_enviados", "STRING", "Columna O: días enviados"),
    ("estrategia", "STRING", "Apoyo armado en Omnic: estrategia de /bases, operación, segmento, operador (JSON)"),
    ("aprobado_por", "STRING", "Quién aprobó o rechazó el apoyo"),
    ("aprobado_en", "DATETIME", "Cuándo se aprobó o rechazó (Colombia)"),
    ("motivo_rechazo", "STRING", "Por qué no se aprobó"),
    ("creado_por", "STRING", "Usuario o «skill»"),
    ("creado_en", "TIMESTAMP", "Cuándo se escribió esta versión"),
)
ESQUEMA_BITACORA = (
    ("registro_id", "STRING", "Id del registro (una versión nueva lo corrige o lo anula)"),
    ("fecha", "DATE", "Día del envío (Colombia)"),
    ("linea_id", "STRING", "Línea de la parrilla"),
    ("cargado_en", "DATETIME", "Hora en que salió (Colombia)"),
    ("canal", "STRING", "SMS | MAIL"),
    ("envio", "STRING", "Nombre del envío (Communication_Name)"),
    ("id_campana", "STRING", "ID Campaña"),
    ("id_mensaje", "STRING", "ID del mensaje"),
    ("operador", "STRING", "Operadores / familia"),
    ("texto", "STRING", "Texto con variables"),
    ("cantidad", "INTEGER", "SMS que salieron"),
    ("proveedor", "STRING", "COCOM | RAPTOR"),
    ("origen", "STRING", "omnic (botón Cargar) | manual (cargada a mano en COCOM/Raptor) | detectada (vista en Infobip)"),
    ("cargue_id", "INTEGER", "CargueParrilla de la copia que la cargó"),
    ("usuario", "STRING", "Quién la cargó o la marcó"),
    ("notas", "STRING", "Notas del cargue"),
    ("estado", "STRING", "activa | anulada"),
    ("creado_en", "TIMESTAMP", "Cuándo se escribió esta versión"),
)
ORIGENES_BITACORA = ("omnic", "manual", "detectada")


def registro_bitacora(linea: dict, cantidad, cargado_en: datetime, proveedor="", origen="manual", usuario="",
                      notas="", cargue_id=None, registro_id="") -> dict:
    """Fila de la bitácora de Omnic para una línea cargada."""
    import uuid
    return {
        "registro_id": registro_id or uuid.uuid4().hex[:16],
        "fecha": _txt(linea.get("fecha")) or cargado_en.date().isoformat(),
        "linea_id": linea.get("linea_id"),
        "cargado_en": cargado_en.strftime("%Y-%m-%dT%H:%M:%S"),
        "canal": linea.get("canal") or "SMS",
        "envio": linea.get("campana"),
        "id_campana": linea.get("id_campana") or "",
        "id_mensaje": linea.get("id_mensaje") or "",
        "operador": linea.get("familia") or linea.get("operacion") or "",
        "texto": linea.get("texto") or "",
        "cantidad": max(0, _entero(cantidad) or 0),
        "proveedor": (_txt(proveedor) or linea.get("proveedor") or "COCOM").upper(),
        "origen": origen if origen in ORIGENES_BITACORA else "manual",
        "cargue_id": cargue_id,
        "usuario": usuario or "",
        "notas": _txt(notas)[:500],
        "estado": "activa",
    }


ESQUEMA_BASE = (
    ("fecha", "DATE", "Día de la línea"),
    ("linea_id", "STRING", "Línea de la parrilla"),
    ("version", "STRING", "Subida de la base (vale la última de la línea)"),
    ("grupo", "STRING", "envio | control (el control NO se envía)"),
    ("contacto", "STRING", "Contacto__c"),
    ("celular", "STRING", "Celular de 10 dígitos"),
    ("correo", "STRING", "Correo (MAIL)"),
    ("datos", "STRING", "JSON con las columnas de la base (formato Infobip/COCOM)"),
    ("subido_por", "STRING", "Usuario o «skill»"),
    ("subido_en", "TIMESTAMP", "Cuándo se subió"),
)


# ══════════════════════════════════════════════════════════════════════
# LÍNEAS
# ══════════════════════════════════════════════════════════════════════

def _txt(valor) -> str:
    return mj._txt(valor)


def _sin_tildes(texto) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(texto or "")) if unicodedata.category(c) != "Mn")


def cta_de_id(id_mensaje) -> str:
    """APODIG-PBX40 → PBX; APOJUD-WS18 → WS; LAN/DIAG → LAND; OPBX → PBX. '' si no se reconoce."""
    m = re.search(r"-([A-Z]+)\d*$", _txt(id_mensaje).upper())
    return _SUFIJO_CTA.get(m.group(1), "") if m else ""


def campana_sin_fecha(campana) -> str:
    """«APOYO AZUL TODAVIA PESA 18-12-2026 SMS» → «APOYO AZUL TODAVIA PESA»."""
    texto = " ".join(_txt(campana).upper().split())
    texto = re.sub(r"\s+(SMS|MAIL(\s+\d+)?)$", "", texto)
    return re.sub(r"\s*\d{1,2}-\d{1,2}-\d{4}$", "", texto).strip()


def nombre_campana(campana, fecha: date, canal: str = "SMS") -> str:
    """El nombre del envío con la fecha al final: «APOYO JUD PERDIDO 14-12-2026 SMS»."""
    return f"{campana_sin_fecha(campana)} {fecha:%d-%m-%Y} {canal}"


def linea_id(fecha: date, campana) -> str:
    base = re.sub(r"[^A-Z0-9]+", "-", _sin_tildes(campana_sin_fecha(campana)).upper()).strip("-")
    return f"{fecha:%Y%m%d}-{base}"


def link_whatsapp(numero) -> str:
    """3224317940 → https://wa.me/573224317940 (un link ya armado se deja igual)."""
    texto = _txt(numero)
    if texto.lower().startswith("http"):
        return texto
    digitos = re.sub(r"\D", "", texto)
    if len(digitos) == 10:
        digitos = "57" + digitos
    return f"https://wa.me/{digitos}" if len(digitos) == 12 else ""


def link_de(cta: str, link_linea="") -> str:
    """El link que va en [link]: el de la línea si lo trae (WhatsApp), si no el fijo del CTA."""
    if _txt(link_linea):
        return link_whatsapp(link_linea) if cta == "WS" else _txt(link_linea)
    return LINK_CTA.get(cta, "")


NOMBRES_DIA = ("Lunes", "Martes", "Miercoles", "Jueves", "Viernes", "Sabado", "Domingo")


def _entero(valor):
    try:
        return int(float(str(valor).strip()))
    except (TypeError, ValueError):
        return None


def normalizar_linea(datos: dict, fecha: date, origen: str, usuario: str) -> dict:
    """Una línea completa a partir de lo que llega (pantalla, skill o Excel)."""
    canal = "MAIL" if _txt(datos.get("canal")).upper() == "MAIL" else "SMS"
    id_mensaje = _txt(datos.get("id_mensaje")).upper()
    cta = _txt(datos.get("cta")).upper() or cta_de_id(id_mensaje)
    campana = nombre_campana(datos.get("campana"), fecha, canal)
    try:
        pct = float(datos.get("pct_control") or 0)
    except (TypeError, ValueError):
        pct = 0.0
    if pct > 1:
        pct = pct / 100
    tipo = _txt(datos.get("tipo")).lower()
    proveedor = _txt(datos.get("proveedor")).upper()
    return {
        "linea_id": _txt(datos.get("linea_id")) or linea_id(fecha, campana),
        "fecha": fecha.isoformat(),
        "tipo": tipo if tipo in TIPOS else "apoyo",
        "familia": _txt(datos.get("familia")).upper(),
        "hilo": _txt(datos.get("hilo")),
        "operacion": _txt(datos.get("operacion")),
        "campana": campana,
        "canal": canal,
        "proveedor": proveedor if proveedor in PROVEEDORES else "COCOM",
        "id_campana": _txt(datos.get("id_campana")).upper(),
        "id_mensaje": id_mensaje,
        "cta": cta,
        "texto": _txt(datos.get("texto")),
        "presentacion": _txt(datos.get("presentacion")) or PRESENTACION_DEFECTO,
        "link": _txt(datos.get("link")),
        "pct_control": round(max(0.0, min(pct, 0.5)), 4),
        "clientes": int(datos.get("clientes") or 0),
        "control": int(datos.get("control") or 0),
        "solicitado_por": _txt(datos.get("solicitado_por")),
        "notas": _txt(datos.get("notas")),
        "origen": origen,
        "estado": _txt(datos.get("estado")).lower() if _txt(datos.get("estado")).lower() in ESTADOS_LINEA else "activa",
        "fila_sheet": int(datos["fila_sheet"]) if str(datos.get("fila_sheet") or "").isdigit() else None,
        "seccion": _txt(datos.get("seccion")),
        "query": _txt(datos.get("query")),
        "caracteristicas": _txt(datos.get("caracteristicas")),
        "objetivo": _txt(datos.get("objetivo")),
        "semana": _txt(datos.get("semana")),
        "dia": _txt(datos.get("dia")) or NOMBRES_DIA[fecha.weekday()],
        "pt": _entero(datos.get("pt")) if _entero(datos.get("pt")) is not None else len(_txt(datos.get("texto"))),
        "enviado": _txt(datos.get("enviado")).upper() in ("TRUE", "1", "SI", "SÍ", "VERDADERO"),
        "dias_enviados": _txt(datos.get("dias_enviados")),
        "estrategia": _txt(datos.get("estrategia")),
        "aprobado_por": _txt(datos.get("aprobado_por")),
        "aprobado_en": _txt(datos.get("aprobado_en")) or None,
        "motivo_rechazo": _txt(datos.get("motivo_rechazo")),
        "creado_por": usuario or "",
    }


def errores_linea(linea: dict) -> list:
    """Lo que impide cargar una línea (lista vacía = se puede)."""
    errores = []
    if not campana_sin_fecha(linea.get("campana")):
        errores.append("Falta el nombre de la campaña.")
    if not _txt(linea.get("texto")):
        errores.append("Falta el texto del mensaje.")
    if not _txt(linea.get("id_mensaje")):
        errores.append("Falta el ID del mensaje.")
    elif not linea.get("cta"):
        errores.append(f"El ID «{linea.get('id_mensaje')}» no termina en PBX, WS, PAG o LAND (más el número).")
    elif linea.get("cta") != cta_de_id(linea.get("id_mensaje")):
        errores.append(f"El CTA {linea.get('cta')} no coincide con el ID {linea.get('id_mensaje')}.")
    if "link" in [v.lower() for v in variables_corchete(linea.get("texto"))] and not link_de(linea.get("cta"), linea.get("link")):
        errores.append("El texto lleva [link] y la línea no tiene link: en WhatsApp escribe el número.")
    return errores


# ══════════════════════════════════════════════════════════════════════
# TEXTO
# ══════════════════════════════════════════════════════════════════════

def variables_corchete(texto) -> list:
    """Variables escritas [Nombre] o {{Nombre}} en el orden en que aparecen, sin repetir."""
    vistas = []
    for v in re.findall(r"\[\s*([^\[\]]{1,40}?)\s*\]|\{\{\s*([^{}]+?)\s*\}\}", _txt(texto)):
        nombre = v[0] or v[1]
        if nombre and nombre not in vistas:
            vistas.append(nombre)
    return vistas


def plantilla_linea(linea: dict) -> str:
    """
    El texto listo para cada cliente: [Operador] → la presentación de la línea, [link] → su link
    (por CTA o el WhatsApp), y el resto de variables con el nombre exacto de su columna de COCOM
    ({{Nombre Cliente}}, {{Nombre Banco}}, {{Porcentaje 2}}…) o como están ({{años}}).
    """
    texto = _txt(linea.get("texto"))
    presentacion = _txt(linea.get("presentacion")) or PRESENTACION_DEFECTO
    if presentacion.upper() == PRESENTACION_AUTO:
        presentacion = "{{Presentacion}}"   # el valor de cada cliente (mensajeria.texto_mensaje lo toma de su base)
    link = link_de(linea.get("cta"), linea.get("link"))
    texto = re.sub(r"\[\s*operador\s*\]|\{\{\s*operador\s*\}\}", presentacion, texto, flags=re.I)
    if link:
        texto = re.sub(r"\[\s*link\s*\]|\{\{\s*link[xk\d]*\s*\}\}", link, texto, flags=re.I)
    return mj.normalizar_plantilla(texto)


def partes_sms(texto) -> int:
    """Cuántos SMS cobra Infobip por ese texto (GSM 160/153, Unicode 70/67)."""
    texto = str(texto or "")
    if all(c in _GSM or c in _GSM_DOBLE for c in texto):
        largo = sum(2 if c in _GSM_DOBLE else 1 for c in texto)
        return 1 if largo <= 160 else -(-largo // 153)
    return 1 if len(texto) <= 70 else -(-len(texto) // 67)


def largo_estimado(texto) -> int:
    """Largo del SMS con datos típicos (antes de tener la base): [Nombre] cuenta 10, [Banco] 18…"""
    def medida(m):
        k = mj.clave(m.group(1) or m.group(2) or "")
        return "x" * LARGO_VARIABLE.get(k, 10)
    return len(re.sub(r"\[\s*([^\[\]]{1,40}?)\s*\]|\{\{\s*([^{}]+?)\s*\}\}", medida, _txt(texto)))


def fragmento(linea, minimo: int = 15) -> str:
    """
    Patrón LIKE (en mayúsculas, sin tildes) del texto de la línea: [Operador] → su presentación y
    cada variable → %. Sirve para reconocer en Infobip (Temporal.SmsInfobip, que no trae campaña)
    los SMS de una línea que se cargó por fuera de Omnic. '' si lo fijo no llega a `minimo` letras.
    Acepta la línea (dict) o solo el texto.
    """
    if isinstance(linea, dict):
        texto, presentacion = _txt(linea.get("texto")), _txt(linea.get("presentacion")) or PRESENTACION_DEFECTO
    else:
        texto, presentacion = _txt(linea), PRESENTACION_DEFECTO
    if presentacion.upper() == PRESENTACION_AUTO:
        presentacion = "%"
    texto = re.sub(r"\[\s*operador\s*\]|\{\{\s*operador\s*\}\}", presentacion, texto, flags=re.I)
    patron = re.sub(r"\[[^\[\]]{1,40}\]|\{\{[^{}]+\}\}", "%", texto)
    patron = _sin_tildes(" ".join(patron.split())).upper().replace("_", "%")
    patron = re.sub(r"%+", "%", patron)
    fijo = len(re.sub(r"[%\s]", "", patron))
    return patron if fijo >= minimo else ""


# ══════════════════════════════════════════════════════════════════════
# BASE Y CONTROL
# ══════════════════════════════════════════════════════════════════════

_COL_CELULAR = ("celular", "telefono", "telefono1", "tel1", "movil")
_COL_CONTACTO = ("idcliente", "contactoc", "contacto", "id")
_COL_CORREO = ("correo", "email", "email1", "mail")


def _columna(columnas, candidatas) -> str:
    claves = {mj.clave(c): c for c in columnas}
    for k in candidatas:
        if k in claves:
            return claves[k]
    return ""


def filas_base(filas, grupo: str = "envio") -> list:
    """
    Filas de una base (Excel de la skill o del apoyo) → filas de Omnic_Parrilla_Base sin
    fecha/linea/versión: {grupo, contacto, celular, correo, datos (dict)}. Los encabezados
    repetidos dentro de la base (filas con «Celular» en la celda) se saltan.
    """
    if not filas:
        return []
    columnas = list(filas[0].keys())
    c_cel, c_con, c_cor = (_columna(columnas, _COL_CELULAR), _columna(columnas, _COL_CONTACTO),
                           _columna(columnas, _COL_CORREO))
    salida = []
    for f in filas:
        if c_cel and mj.clave(f.get(c_cel)) == "celular":
            continue
        datos = {str(k): _txt(v) for k, v in f.items() if not mj._vacio(v)}
        salida.append({"grupo": grupo if grupo in GRUPOS else "envio",
                       "contacto": _txt(f.get(c_con)) if c_con else "",
                       "celular": mj.celular_10(f.get(c_cel)) if c_cel else "",
                       "correo": mj.correo_valido(f.get(c_cor)) if c_cor else "",
                       "datos": datos})
    return salida


def separar_control(filas: list, pct: float, semilla: str) -> tuple:
    """
    (envio, control): deja `pct` de los clientes como control, siempre los mismos para una misma
    semilla (la línea) — un hash del contacto o celular, no el azar del momento.
    """
    import hashlib
    if not pct or pct <= 0:
        return list(filas), []
    envio, control = [], []
    for f in filas:
        clave = f.get("contacto") or f.get("celular") or f.get("correo") or ""
        h = int(hashlib.sha1(f"{semilla}|{clave}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        (control if h < pct else envio).append({**f, "grupo": "control" if h < pct else "envio"})
    return envio, control


# ══════════════════════════════════════════════════════════════════════
# RESULTADOS
# ══════════════════════════════════════════════════════════════════════

def tasa(parte, total) -> float:
    return round(100.0 * parte / total, 2) if total else 0.0


def resumen_linea(fila: dict) -> dict:
    """
    Agrega a una fila de resultados (clientes y respuestas por grupo) las tasas, la respuesta del
    CTA de la línea y el «efecto» = tasa enviados − tasa control (lo que aportó el SMS).
    """
    salida = dict(fila)
    cta = fila.get("cta") or ""
    resp = RESPUESTA_CTA.get(cta, "")
    for g in ("env", "ctl"):
        total = fila.get(f"{g}_clientes") or 0
        for r in ("inbound", "whatsapp", "pago", "clic", "alguna"):
            salida[f"{g}_tasa_{r}"] = tasa(fila.get(f"{g}_{r}") or 0, total)
    salida["respuesta_cta"] = resp
    salida["tasa_cta"] = salida.get(f"env_tasa_{resp}", 0.0) if resp else 0.0
    salida["tasa_cta_control"] = salida.get(f"ctl_tasa_{resp}", 0.0) if resp and resp != "clic" else None
    if salida["tasa_cta_control"] is not None and (fila.get("ctl_clientes") or 0) > 0:
        salida["efecto"] = round(salida["tasa_cta"] - salida["tasa_cta_control"], 2)
    else:
        salida["efecto"] = None
    return salida


def fecha_de(valor) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
