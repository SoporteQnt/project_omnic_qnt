"""
Reglas puras de la mensajería (SMS y MAIL) que usa la Parrilla (parrilla_web.py): la bitácora, la plantilla y el archivo para COCOM o Raptor
(jcdelgadillo 12/12/2026, al quedar a cargo de la mensajería).

El proceso del equipo no cambia:
  1. Sesión creativa → la PARRILLA del mes (Excel «Parrilla Mejorada»): una fila por campaña
     con ID Campaña, Query, Campaña, Operadores, los días Lun–Sáb marcados con X y hasta 6
     mensajes (ID_SMS1/SMS1 … ID_SMS6/SMS6). En correo: ID_ASUNTO n / ASUNTO n e ID_MAIL n /
     MAILn (link del HTML) + el texto en la columna siguiente.
  2. Cada envío del día (de la parrilla o un APOYO) va en la BITÁCORA del mes (Google Sheet,
     una pestaña por día): Fecha, Hora, Canal, Envio, ID Campaña, ID Mensaje, Operador,
     Texto, Cantidad de envíos. «Envio» es el nombre con que sale en Infobip
     (Communication_Name): «<Campaña> DD-MM-AAAA SMS» o «<Campaña> DD-MM-AAAA MAIL <n>».
  3. La base depurada (sin quien ya recibió hoy) se carga en COCOM o Raptor con la plantilla
     de 22 columnas (COLUMNAS_COCOM; en correo «Correo» en vez de «Celular», hoja «Base Mail»).

Omnic arma el paso 3 y escribe el paso 2. Aquí solo reglas puras (sin Flask, base de datos ni
red): el cliente de BigQuery y la sesión de Google llegan como parámetro.
"""

import io
import re
import unicodedata
from datetime import date, datetime

from services.sms_variables import clave, variable_de_columna

MESES = ("ENERO", "FEBRERO", "MARZO", "ABRIL", "MAYO", "JUNIO", "JULIO",
         "AGOSTO", "SEPTIEMBRE", "OCTUBRE", "NOVIEMBRE", "DICIEMBRE")
DIAS_PARRILLA = ("lun", "mar", "mie", "jue", "vie", "sab")   # columna de la parrilla por weekday()
NOMBRES_DIA = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")

CANALES = ("SMS", "MAIL")

# Plantilla de carga de COCOM (Infobip), en su orden: la del archivo real del equipo
# («APOYO EMPLEADOS AZUL 12-12-2026 SMS.xlsx»). En correo «Celular» pasa a ser «Correo».
COLUMNAS_COCOM = (
    "Celular", "Nombre Cliente", "Id Cliente", "Fecha de Pago", "Fecha de Pago 2",
    "Valor a pagar", "Valor a pagar 2", "Valor Oferta Esp", "Valor Oferta Esp 2",
    "Cuotas", "Porcentaje", "Porcentaje 2", "Segmento", "Link", "Id Campaña", "Id Mensaje",
    "Descripcion Campaña", "Objetivo", "Nombre Banco", "Nombre Campaña", "Canal Ley", "Ley Contacto",
)
# Las «2» son el texto con formato de la original: Omnic las calcula (1250000 → 1.250.000).
CALCULADAS = {"Fecha de Pago 2": "Fecha de Pago", "Valor a pagar 2": "Valor a pagar",
              "Valor Oferta Esp 2": "Valor Oferta Esp", "Porcentaje 2": "Porcentaje"}
# Las pone Omnic en cada fila (no salen de la base).
DEL_ENVIO = ("Id Campaña", "Id Mensaje", "Nombre Campaña")

# Columnas de la bitácora, en su orden.
COLUMNAS_BITACORA = ("Fecha", "Hora", "Canal", "Envio", "ID Campaña", "ID Mensaje",
                     "Operador", "Texto / Contenido", "Cantidad de envíos")

# Ley de contacto (LEY_CONTACTO del intradía) que no deja mandar ese canal. SMS = la regla de la
# skill /infobip (comun.NO_SMS); correo = todo lo que no autoriza correo.
NO_SMS = {"BLOQUEO TOTAL", "SOLO EMAIL", "SOLO WHATSAPP"}
NO_MAIL = {"BLOQUEO TOTAL", "SOLO TELEFONO", "SOLO WHATSAPP", "WHATSAPP Y TELEFONO", "SOLO SMS"}

# Consultas de la parrilla que no son consulta: la base se sube en Excel.
SIN_CONSULTA = ("manual", "ademanda", "smseventualidad", "")

_VACIOS = ("", "nan", "none", "null", "nat", "<na>")


def _vacio(valor) -> bool:
    return valor is None or str(valor).strip().lower() in _VACIOS


def _txt(valor) -> str:
    if _vacio(valor):
        return ""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def _sin_tildes(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in texto if not unicodedata.combining(c))


# ══════════════════════════════════════════════════════════════════════
# NOMBRES
# ══════════════════════════════════════════════════════════════════════

def nombre_envio(campana, fecha: date, canal: str = "SMS", numero_mail="") -> str:
    """
    Nombre del envío, el mismo en la bitácora y en Infobip (Communication_Name):
    «APOYO EMPLEADOS AZUL 12-12-2026 SMS» / «APOYO MTO 09-12-2026 MAIL 111».
    Si la campaña ya trae una fecha o el canal al final (se copió de otro día), se quitan.
    """
    base = " ".join(str(campana or "").split())
    base = re.sub(r"\s+\d{1,2}-\d{1,2}-\d{2,5}(\s+(SMS|MAIL)(\s+\d+)?)?\s*$", "", base, flags=re.I)
    base = re.sub(r"\s+(SMS|MAIL)(\s+\d+)?\s*$", "", base, flags=re.I).strip()
    nombre = f"{base} {fecha:%d-%m-%Y} {'MAIL' if canal == 'MAIL' else 'SMS'}"
    numero = _txt(numero_mail)
    if canal == "MAIL" and numero:
        nombre += f" {numero}"
    return nombre


def campana_de_envio(nombre: str) -> str:
    """«APOYO 1 AZUL 11-12-2026 SMS» → «APOYO 1 AZUL» (para repetir un envío de otro día)."""
    return re.sub(r"\s+\d{1,2}-\d{1,2}-\d{2,5}.*$", "", " ".join(str(nombre or "").split())).strip()


def nombre_archivo(nombre: str) -> str:
    """Nombre del Excel = nombre del envío (como lo guarda hoy el equipo), sin caracteres raros."""
    limpio = re.sub(r'[\\/:*?"<>|]+', " ", str(nombre or "envio")).strip()
    return f"{' '.join(limpio.split())}.xlsx"


# ══════════════════════════════════════════════════════════════════════
# PARRILLA
# ══════════════════════════════════════════════════════════════════════

def _clave_hoja(nombre) -> str:
    return " ".join(_sin_tildes(nombre).upper().split())


def hojas_del_mes(nombres_hojas, fecha: date, canal: str) -> list:
    """
    Hojas de la parrilla para ese mes y canal, en el orden del libro (el equipo pone las
    nuevas adelante): «PARRILLA SMS DICIEMBRE», «PARRILLA SMS DICIEMBRE 2026»,
    «EMAIL DICIEMBRE», «PARRILLA EMAIL DICIEMBRE 2026». Nunca los borradores.
    """
    mes, anio = MESES[fecha.month - 1], str(fecha.year)
    if canal == "MAIL":
        prefijos = ("PARRILLA EMAIL", "EMAIL", "PARRILLA MAIL", "MAIL")
    else:
        prefijos = ("PARRILLA SMS",)
    validos = {f"{p} {mes}" for p in prefijos} | {f"{p} {mes} {anio}" for p in prefijos}
    return [h for h in nombres_hojas if _clave_hoja(h) in validos]


_ENCABEZADOS = {
    "idcampana": "id_campana", "query": "query", "consulta": "query", "campana": "campana",
    "operadores": "operadores", "caracteristicas": "caracteristicas", "objetivo": "objetivo",
    "quesedeberiadecir": "que_decir",
    "lun": "lun", "mar": "mar", "mier": "mie", "mie": "mie", "jue": "jue", "vie": "vie", "sab": "sab",
}


def _columnas_parrilla(encabezado) -> dict:
    """{campo: índice} y los pares de mensajes del encabezado."""
    cols, mensajes, asuntos = {}, {}, {}
    for i, valor in enumerate(encabezado):
        k = clave(valor)
        if not k:
            continue
        if k in _ENCABEZADOS and _ENCABEZADOS[k] not in cols:
            cols[_ENCABEZADOS[k]] = i
            continue
        m = re.fullmatch(r"id(sms|mail)(\d+)", k)
        if m:
            mensajes.setdefault(int(m.group(2)), {})["id"] = i
            continue
        m = re.fullmatch(r"(sms|mail)(\d+)", k)
        if m:
            mensajes.setdefault(int(m.group(2)), {})["texto"] = i
            continue
        m = re.fullmatch(r"(id)?asunto(\d+)", k)
        if m:
            asuntos.setdefault(int(m.group(2)), {})["id" if m.group(1) else "texto"] = i
    return {"campos": cols, "mensajes": mensajes, "asuntos": asuntos}


def _es_link(texto) -> bool:
    return bool(re.match(r"https?://", _txt(texto)))


def campanas_de_hoja(filas, canal: str) -> tuple:
    """
    (campañas, avisos) de una hoja de la parrilla (filas = listas de valores). El
    encabezado es la fila que nombra «ID Campaña» (entre las 10 primeras). La columna A
    (grupo) está combinada: se hereda hacia abajo.
    """
    filas = [list(f) for f in filas]
    fila_enc = next((i for i, f in enumerate(filas[:10]) if any(clave(v) == "idcampana" for v in f)), None)
    if fila_enc is None:
        return [], ["La hoja no tiene la columna «ID Campaña» en sus primeras filas."]
    estructura = _columnas_parrilla(filas[fila_enc])
    campos, pares, asuntos = estructura["campos"], estructura["mensajes"], estructura["asuntos"]
    avisos = []
    if not pares:
        avisos.append("La hoja no tiene columnas de mensajes (ID_SMS1/SMS1 o ID_MAIL 1/MAIL1).")
    campanas, grupo = [], ""

    def valor(fila, campo):
        i = campos.get(campo)
        return fila[i] if i is not None and i < len(fila) else None

    for n, fila in enumerate(filas[fila_enc + 1:], start=fila_enc + 2):
        if fila and not _vacio(fila[0]) and 0 not in campos.values():
            grupo = " ".join(_txt(fila[0]).split())
        id_campana = _txt(valor(fila, "id_campana"))
        if not id_campana:
            continue
        dias, notas_dia = [], []
        for d, col in enumerate(DIAS_PARRILLA):
            marca = _txt(valor(fila, col))
            if marca.upper() == "X":
                dias.append(d)
            elif marca:
                notas_dia.append(f"{NOMBRES_DIA[d]}: {marca}")
        mensajes = []
        for numero in sorted(pares):
            par = pares[numero]
            id_msj = _txt(fila[par["id"]]) if "id" in par and par["id"] < len(fila) else ""
            texto = _txt(fila[par["texto"]]) if "texto" in par and par["texto"] < len(fila) else ""
            link_html = ""
            if canal == "MAIL" and _es_link(texto):
                # MAILn = link del HTML; el texto va en la columna siguiente (sin encabezado).
                link_html = texto
                siguiente = par["texto"] + 1
                texto = _txt(fila[siguiente]) if siguiente < len(fila) else ""
            if id_msj or texto:
                mensajes.append({"n": numero, "id": id_msj, "texto": texto, "link_html": link_html})
        lista_asuntos = []
        for numero in sorted(asuntos):
            par = asuntos[numero]
            texto = _txt(fila[par["texto"]]) if "texto" in par and par["texto"] < len(fila) else ""
            if texto:
                id_asunto = _txt(fila[par["id"]]) if "id" in par and par["id"] < len(fila) else ""
                lista_asuntos.append({"n": numero, "id": id_asunto, "texto": texto})
        query = _txt(valor(fila, "query"))
        campanas.append({
            "fila": n, "canal": canal, "grupo": grupo, "id_campana": id_campana,
            "campana": " ".join(_txt(valor(fila, "campana")).split()),
            "operadores": _txt(valor(fila, "operadores")),
            "caracteristicas": _txt(valor(fila, "caracteristicas")),
            "objetivo": _txt(valor(fila, "objetivo")),
            "que_decir": _txt(valor(fila, "que_decir")),
            "query": "" if clave(query) in SIN_CONSULTA else query,
            "query_nota": query if clave(query) in SIN_CONSULTA else "",
            "dias": dias, "notas_dia": notas_dia,
            "mensajes": mensajes, "asuntos": lista_asuntos,
        })
    return campanas, avisos


def leer_parrilla(contenido: bytes, fecha: date, hojas_elegidas=None) -> dict:
    """
    Lee el Excel de la parrilla para el mes de `fecha`: SMS y MAIL. hojas_elegidas =
    {"SMS": nombre, "MAIL": nombre} para escoger otra hoja del mes (si hay varias).
    Devuelve {"hojas": {canal: hoja}, "alternativas": {canal: [hojas]}, "campanas": [...],
    "avisos": [...]}.
    """
    import openpyxl

    try:
        libro = openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except Exception as exc:
        raise ValueError(f"No se pudo abrir el Excel de la parrilla: {exc}")
    nombres = list(libro.sheetnames)
    salida = {"hojas": {}, "alternativas": {}, "campanas": [], "avisos": []}
    for canal in CANALES:
        candidatas = hojas_del_mes(nombres, fecha, canal)
        salida["alternativas"][canal] = candidatas
        elegida = (hojas_elegidas or {}).get(canal)
        hoja = elegida if elegida in nombres else (candidatas[0] if candidatas else None)
        if not hoja:
            salida["avisos"].append(
                f"No hay hoja de {canal} para {MESES[fecha.month - 1].lower()} "
                f"(se buscó «{'EMAIL' if canal == 'MAIL' else 'PARRILLA SMS'} {MESES[fecha.month - 1]}»).")
            continue
        filas = list(libro[hoja].iter_rows(values_only=True))
        campanas, avisos = campanas_de_hoja(filas, canal)
        salida["hojas"][canal] = hoja
        salida["campanas"] += campanas
        salida["avisos"] += [f"{hoja}: {a}" for a in avisos]
    libro.close()
    if not salida["campanas"]:
        raise ValueError("No se encontró ninguna campaña en la parrilla para este mes. "
                         + " ".join(salida["avisos"]))
    return salida


def toca_hoy(campana: dict, fecha: date) -> bool:
    """La campaña tiene X en el día de la semana de `fecha` (domingo: ninguna)."""
    return fecha.weekday() < 6 and fecha.weekday() in (campana.get("dias") or [])


def es_apoyo(campana: dict) -> bool:
    """Filas de APOYOS de la parrilla: banco de mensajes sin días (APOC-001, APOTDR-003…)."""
    return not campana.get("dias") and (clave(campana.get("grupo")).startswith("apoyo")
                                         or clave(campana.get("id_campana")).startswith("apo"))


def campanas_del_dia(parrilla: dict, fecha: date) -> dict:
    """
    {"hoy": campañas con X hoy, "revisar": con una nota en algún día (cada 2 semanas,
    1 día del mes…) y sin X hoy, "apoyos": banco de mensajes de apoyo}.
    """
    hoy, revisar, apoyos = [], [], []
    for c in parrilla.get("campanas") or []:
        if toca_hoy(c, fecha):
            hoy.append(c)
        elif c.get("notas_dia"):
            revisar.append(c)
        elif es_apoyo(c):
            apoyos.append(c)
    return {"hoy": hoy, "revisar": revisar, "apoyos": apoyos}


# ══════════════════════════════════════════════════════════════════════
# CONSULTA
# ══════════════════════════════════════════════════════════════════════

def sin_declare(sql: str) -> str:
    """
    Las consultas de la parrilla empiezan con «DECLARE CANTIDAD INT64; SET CANTIDAD = 100000;»:
    BigQuery las trata como script y Omnic solo corre SELECT. Se quitan las DECLARE/SET de un
    valor simple y se reemplaza la variable por su valor. Lo demás queda igual.
    """
    texto = str(sql or "")
    valores = {}
    patron_declare = re.compile(
        r"^\s*DECLARE\s+(\w+)\s+\w+(?:\s+DEFAULT\s+([^;]+))?\s*;", re.I | re.M)
    patron_set = re.compile(r"^\s*SET\s+(\w+)\s*=\s*([^;]+?)\s*;", re.I | re.M)
    for m in patron_declare.finditer(texto):
        if m.group(2):
            valores[m.group(1)] = m.group(2).strip()
    for m in patron_set.finditer(texto):
        valores[m.group(1)] = m.group(2).strip()
    texto = patron_set.sub("", patron_declare.sub("", texto))
    for nombre, val in valores.items():
        texto = re.sub(rf"(?<![\w.@`]){re.escape(nombre)}(?![\w`])", val, texto, flags=re.I)
    return texto.strip()


# ══════════════════════════════════════════════════════════════════════
# PLANTILLA (texto del mensaje)
# ══════════════════════════════════════════════════════════════════════

# Variantes que usa el equipo → columna de COCOM.
_VARIABLE_COCOM = {
    "nombre": "Nombre Cliente", "nombrecliente": "Nombre Cliente", "cliente": "Nombre Cliente",
    "nombredeudor": "Nombre Cliente",
    "banco": "Nombre Banco", "nombrebanco": "Nombre Banco", "entidad": "Nombre Banco",
    "valorapagar": "Valor a pagar 2", "valorapagar2": "Valor a pagar 2", "saldototal": "Valor a pagar 2",
    "valorcuota": "Valor a pagar 2", "cuota": "Valor a pagar 2",
    "valorofertaesp": "Valor Oferta Esp 2", "valorofertaesp2": "Valor Oferta Esp 2", "oferta": "Valor Oferta Esp 2",
    "porcentaje": "Porcentaje 2", "porcentaje2": "Porcentaje 2",
    "fecha": "Fecha de Pago 2", "fechadepago": "Fecha de Pago 2", "fechadepago2": "Fecha de Pago 2",
    "segmento": "Segmento", "operador": "Segmento", "operadopor": "Segmento", "operadorpor": "Segmento",
    "cuotas": "Cuotas", "idcliente": "Id Cliente",
}


def _variable_cocom(nombre: str) -> str:
    """Columna de COCOM para una variable escrita como sea ({{Linkxxxx}} → Link). '' si no es de COCOM."""
    k = clave(nombre)
    if re.fullmatch(r"link+[x]*k*\d*|linea|url", k) or (k.startswith("link") and set(k[4:]) <= set("xk")):
        return "Link"
    if k in _VARIABLE_COCOM:
        return _VARIABLE_COCOM[k]
    for col in COLUMNAS_COCOM:
        if clave(col) == k:
            return col
    return ""


def normalizar_plantilla(texto: str) -> str:
    """
    Las variables se escriben de muchas formas en la parrilla y la bitácora ([Nombre],
    {Nombre Cliente}, {{valorapagar2}}, {{Linkxxxxxxxx}}, [link]). Todas quedan {{…}};
    las que son columnas de COCOM con su nombre exacto ({{Nombre Cliente}}, {{Link}}).
    Las demás ({{empresa}}, {{cc}}) quedan como están, entre llaves dobles.
    """
    def cambiar(m):
        nombre = m.group(1).strip()
        return "{{" + (_variable_cocom(nombre) or nombre) + "}}"

    salida = re.sub(r"\{\{\s*([^{}]+?)\s*\}\}", cambiar, str(texto or ""))
    salida = re.sub(r"(?<!\{)\{\s*([^{}]+?)\s*\}(?!\})", cambiar, salida)
    salida = re.sub(r"\[\s*([A-Za-zÁÉÍÓÚáéíóúÑñ_ ]{2,40}?)\s*\]", cambiar, salida)
    return salida


def variables_de(texto: str) -> list:
    """Variables {{…}} de un texto ya normalizado, sin repetir, en orden."""
    vistas = []
    for v in re.findall(r"\{\{\s*([^{}]+?)\s*\}\}", str(texto or "")):
        if v not in vistas:
            vistas.append(v)
    return vistas


def variables_prestadas(texto: str) -> list:
    """Variables del texto que no son columnas de COCOM ({{empresa}}): van en una columna prestada."""
    return [v for v in variables_de(texto) if v not in COLUMNAS_COCOM]


# ══════════════════════════════════════════════════════════════════════
# MAPEO base → columnas de COCOM
# ══════════════════════════════════════════════════════════════════════

# Columnas típicas de las consultas de la parrilla → columna de COCOM (además de los
# alias de services/sms_variables.py).
_SUGERIDAS = {
    "Celular": ("celular", "telefono1", "telefono", "ubicacion", "tel1", "telefonodepurado"),
    "Correo": ("correo", "email1", "email", "e-mail", "mail", "correoelectronico"),
    "Nombre Cliente": ("nombrecliente", "name", "nombre", "primernombre"),
    "Id Cliente": ("idcliente", "contactoc"),
    "Fecha de Pago": ("fechadepago", "fechacuotainicialc1", "fechapago", "fechaproximacuota", "fechalimite"),
    "Valor a pagar": ("valorapagar", "cuotainicial", "valorcuota", "saldototalcliente", "saldototal"),
    "Valor Oferta Esp": ("valorofertaesp", "valoroferta", "oferta"),
    "Cuotas": ("cuotas", "numerocuotas"),
    "Porcentaje": ("porcentaje",),
    "Segmento": ("segmento", "operadoporc", "operador"),
    "Link": ("link",),
    "Descripcion Campaña": ("descripcioncampana",),
    "Objetivo": ("objetivo",),
    "Nombre Banco": ("nombrebanco", "entidadprincipal", "banco"),
    "Canal Ley": ("canalley",),
    "Ley Contacto": ("leycontacto",),
}


def columnas_destino(canal: str) -> tuple:
    """Columnas del archivo de COCOM para el canal."""
    if canal == "MAIL":
        return ("Correo",) + COLUMNAS_COCOM[1:]
    return COLUMNAS_COCOM


def mapeo_sugerido(columnas_base, canal: str, guardado=None) -> dict:
    """
    {columna de COCOM: columna de la base} para las que se reconocen. `guardado` = el mapeo
    que se usó la última vez para esta campaña (gana si esas columnas siguen en la base).
    En correo, Nombre Cliente prefiere el nombre completo.
    """
    por_clave = {}
    for col in columnas_base:
        por_clave.setdefault(clave(col), col)
    mapeo = {}
    for destino in columnas_destino(canal):
        if destino in CALCULADAS or destino in DEL_ENVIO:
            continue
        previa = (guardado or {}).get(destino)
        if previa and previa in columnas_base:
            mapeo[destino] = previa
            continue
        opciones = _SUGERIDAS.get(destino, ())
        if canal == "MAIL" and destino == "Nombre Cliente":
            opciones = ("nombrecompleto",) + opciones
        elegida = next((por_clave[k] for k in (clave(destino),) + tuple(clave(o) for o in opciones)
                        if k in por_clave), None)
        if not elegida and destino != "Correo":
            elegida = next((c for c in columnas_base if variable_de_columna(c) == destino), None)
        if elegida:
            mapeo[destino] = elegida
    # Valores de la base que ya traen la «2» con formato (Excel del equipo): se respetan.
    for calc in CALCULADAS:
        if calc in columnas_base and (guardado or {}).get(calc, calc) == calc:
            mapeo.setdefault(calc, calc)
    return mapeo


# ══════════════════════════════════════════════════════════════════════
# FILAS DEL ARCHIVO
# ══════════════════════════════════════════════════════════════════════

def celular_10(valor) -> str:
    """Celular colombiano de 10 dígitos (3xxxxxxxxx) o ''."""
    digitos = re.sub(r"\D", "", _txt(valor))
    if digitos.startswith("57") and len(digitos) == 12:
        digitos = digitos[2:]
    return digitos if re.fullmatch(r"3\d{9}", digitos) else ""


def correo_valido(valor) -> str:
    texto = _txt(valor).lower().replace(" ", "")
    return texto if re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[a-z]{2,}", texto) else ""


def primer_nombre(valor) -> str:
    partes = _txt(valor).split()
    return partes[0].capitalize() if partes else ""


def nombre_banco(entidad) -> str:
    """Entidad_principal sin P1/P2 ni el número del final («BANCOLOMBIA3P2» → «BANCOLOMBIA»)."""
    texto = re.sub(r"P[12]", "", _txt(entidad))
    return re.split(r"\d", texto)[0].strip()


def armar_filas(base, mapeo: dict, canal: str, envio: dict, formatos: dict) -> list:
    """
    Filas del archivo de COCOM a partir de la base: cada columna de COCOM toma la columna de la
    base que dice `mapeo`; las «2» se calculan con `formatos` (las funciones de
    services/sms_excel: miles, porcentaje, fecha); Id Campaña, Id Mensaje y Nombre Campaña son
    los del envío; Link según el Id Mensaje (si la base no lo trae). Cada fila guarda la fila de
    la base en «_base» (para las variables prestadas de la vista previa; no va al archivo).
    """
    destino = columnas_destino(canal)
    filas = []
    for original in base:
        fila = {}
        for col in destino:
            fuente = mapeo.get(col)
            fila[col] = _txt(original.get(fuente)) if fuente else ""
        if canal == "SMS":
            fila["Celular"] = celular_10(fila["Celular"])
            fila["Nombre Cliente"] = primer_nombre(fila["Nombre Cliente"])
        else:
            fila["Correo"] = correo_valido(fila["Correo"])
            fila["Nombre Cliente"] = " ".join(w.capitalize() for w in fila["Nombre Cliente"].split())
        if fila.get("Nombre Banco"):
            fila["Nombre Banco"] = nombre_banco(fila["Nombre Banco"])
        if fila.get("Fecha de Pago") and formatos.get("Fecha de Pago 2"):
            fila["Fecha de Pago"] = formatos["Fecha de Pago 2"](fila["Fecha de Pago"])
        for calc, origen in CALCULADAS.items():
            if mapeo.get(calc) and fila.get(calc):
                fila[calc] = (formatos.get(calc) or (lambda v: v))(fila[calc]) or fila[calc]
            else:
                fila[calc] = (formatos.get(calc) or (lambda v: v))(fila.get(origen, "")) if fila.get(origen) else ""
        fila["Id Campaña"] = envio.get("id_campana", "")
        fila["Id Mensaje"] = envio.get("id_mensaje", "")
        fila["Nombre Campaña"] = envio.get("nombre", "")
        if not fila["Link"]:
            fila["Link"] = envio.get("link", "")
        fila["_base"] = original
        filas.append(fila)
    return filas


def motivo_fuera(fila: dict, canal: str, variables_texto, prestadas: dict) -> str:
    """Por qué una fila no va en el archivo ('' si va). Reglas de la fila, sin BigQuery."""
    if canal == "SMS" and not fila.get("Celular"):
        return "Sin celular válido"
    if canal == "MAIL" and not fila.get("Correo"):
        return "Sin correo válido"
    ley = " ".join(_sin_tildes(fila.get("Ley Contacto")).upper().split())
    if ley in (NO_SMS if canal == "SMS" else NO_MAIL):
        return "Ley de contacto"
    for v in variables_texto:
        columna = v if v in COLUMNAS_COCOM else prestadas.get(v)
        valor = fila.get(columna) if columna else (fila.get("_base") or {}).get(v)
        if columna == "Nombre Campaña":
            continue
        if _vacio(valor):
            return f"Sin dato para {{{{{v}}}}}"
    return ""


def texto_mensaje(fila: dict, plantilla: str, prestadas: dict) -> str:
    """El mensaje de ese cliente (para la vista previa y el largo)."""
    def valor(m):
        v = m.group(1).strip()
        columna = v if v in COLUMNAS_COCOM else prestadas.get(v)
        if columna:
            return _txt(fila.get(columna))
        base = fila.get("_base") or {}
        k = clave(v)
        return next((_txt(x) for c, x in base.items() if clave(c) == k), "")
    return re.sub(r"\{\{\s*([^{}]+?)\s*\}\}", valor, plantilla or "")


def clave_cliente(fila: dict, canal: str) -> str:
    return fila.get("Correo" if canal == "MAIL" else "Celular") or ""


def separar(filas, canal: str, plantilla: str, prestadas: dict, bloqueados=(), ya_hoy=(),
            quitar_ya_hoy: bool = True):
    """
    (quedan, quitados {motivo: n}) aplicando, en orden: reglas de la fila, tutelas
    (`bloqueados`), quien ya recibió hoy (`ya_hoy`, si quitar_ya_hoy) y repetidos dentro del
    mismo envío. Nunca se quita a nadie en silencio: todo motivo queda contado.
    """
    variables = variables_de(plantilla)
    bloqueados, ya_hoy = set(bloqueados or ()), set(ya_hoy or ())
    quedan, quitados, vistos = [], {}, set()

    def quitar(motivo):
        quitados[motivo] = quitados.get(motivo, 0) + 1

    for fila in filas:
        motivo = motivo_fuera(fila, canal, variables, prestadas)
        k = clave_cliente(fila, canal)
        if not motivo and canal == "SMS" and k in bloqueados:
            motivo = "Tutela / lista negra"
        if not motivo and quitar_ya_hoy and k in ya_hoy:
            motivo = "Ya recibió hoy"
        if not motivo and k in vistos:
            motivo = "Repetido en esta base"
        if motivo:
            quitar(motivo)
            continue
        vistos.add(k)
        quedan.append(fila)
    return quedan, quitados


def aplicar_prestadas(filas, prestadas: dict) -> int:
    """
    Pone el valor de cada variable prestada ({{empresa}} → columna «Descripcion Campaña») en
    su columna de COCOM, tomado de la base. Devuelve cuántas celdas llenó.
    """
    llenas = 0
    for fila in filas:
        base = fila.get("_base") or {}
        for variable, columna in (prestadas or {}).items():
            if not columna or columna not in fila:
                continue
            k = clave(variable)
            valor = next((_txt(x) for c, x in base.items() if clave(c) == k), "")
            if valor:
                fila[columna] = valor
                llenas += 1
    return llenas


def control_al_final(filas, control, canal: str, envio: dict) -> list:
    """
    Números (o correos) de control del equipo al final del archivo, con el nombre de la persona:
    reciben el mismo mensaje para verlo como el cliente. No cuentan en la cantidad del envío.
    """
    salida = list(filas)
    destino = columnas_destino(canal)
    for item in control or []:
        dato = correo_valido(item.get("correo")) if canal == "MAIL" else celular_10(item.get("telefono"))
        if not dato:
            continue
        fila = {c: "" for c in destino}
        if salida:
            fila.update({c: v for c, v in salida[0].items() if c in destino})
        fila[destino[0]] = dato
        fila["Nombre Cliente"] = _txt(item.get("nombre")) or "Control"
        fila["Id Cliente"] = "CONTROL"
        fila["Id Campaña"], fila["Id Mensaje"] = envio.get("id_campana", ""), envio.get("id_mensaje", "")
        fila["Nombre Campaña"] = envio.get("nombre", "")
        salida.append(fila)
    return salida


def excel_cocom(filas, canal: str) -> bytes:
    """El Excel para COCOM/Raptor: hoja «Base SMS» o «Base Mail», columnas en el orden de la plantilla, todo texto."""
    import openpyxl

    destino = columnas_destino(canal)
    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Base Mail" if canal == "MAIL" else "Base SMS"
    hoja.append(list(destino))
    for fila in filas:
        hoja.append([_txt(fila.get(c)) for c in destino])
    for celda in hoja[1]:
        celda.font = openpyxl.styles.Font(bold=True)
    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()


# ══════════════════════════════════════════════════════════════════════
# BITÁCORA (Google Sheet del mes, una pestaña por día)
# ══════════════════════════════════════════════════════════════════════

def id_hoja(valor: str) -> str:
    """ID del Google Sheet desde el link o el ID solo."""
    m = re.search(r"/spreadsheets/d/([\w-]+)", valor or "")
    return m.group(1) if m else (valor or "").strip()


def fila_bitacora(envio: dict, cuando: datetime) -> list:
    """Fila de la bitácora como la llena el equipo: «11-12-2026», «8:11 AM», «SMS», …"""
    hora = cuando.strftime("%I:%M %p").lstrip("0")
    return [f"{cuando.day}-{cuando.month}-{cuando.year}", hora, envio.get("canal", "SMS"),
            envio.get("nombre", ""), envio.get("id_campana", ""), envio.get("id_mensaje", ""),
            envio.get("operador", ""), envio.get("texto", ""), str(envio.get("cantidad", ""))]


def escribir_bitacora(sesion, sheet_id: str, dia: int, filas: list) -> dict:
    """
    Agrega filas al final de la pestaña del día («1» … «31») de la bitácora. `sesion` = una
    AuthorizedSession de Google con permiso de edición sobre la hoja. Devuelve la respuesta de
    la API (updates.updatedRange). Lanza ValueError con un mensaje claro si no se puede.
    """
    from urllib.parse import quote

    rango = quote(f"'{int(dia)}'!A:I")   # pestañas con nombre numérico van entre comillas
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rango}:append"
    r = sesion.post(url, params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                    json={"values": filas}, timeout=60)
    if r.status_code == 403:
        raise ValueError("Omnic no tiene permiso de edición sobre la bitácora: compártela (Editor) con "
                         "la cuenta de servicio de Omnic.")
    if r.status_code == 404:
        raise ValueError("No se encontró la bitácora (revisa el link) o no tiene la pestaña del día.")
    if r.status_code >= 400:
        try:
            detalle = r.json().get("error", {}).get("message", "")
        except ValueError:
            detalle = r.text[:200]
        raise ValueError(f"Google Sheets respondió {r.status_code}: {detalle}")
    return r.json()
