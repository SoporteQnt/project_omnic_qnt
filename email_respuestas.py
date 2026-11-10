"""
email_respuestas.py — respuestas de los deudores a los correos de cobranza, leídas del buzón de Gmail
(bcrodriguez 03/11/2026). Reemplaza el Excel consolidado que se armaba a mano con el Apps Script
"sincronizarCorreosOptimizado" (hoja Respuestas_Extraidas): mismas reglas, ahora en Omnic y todos los días.

Buzón: la cuenta de config.json → email_respuestas.usuario con su clave de aplicación (clave_app, como
gmail.clave_app del informe del marcador), leída por IMAP en SOLO LECTURA: no marca nada como leído ni
toca etiquetas. Se buscan los correos a email_respuestas.correo_destino (notificacionesjudiciales@qnt.com.co),
se toman todos los mensajes de sus hilos y se quitan los que vienen de qnt.com.co o de esmkt (la
plataforma de email), como el Apps Script.

Clasificación (igual que evaluarEstrategiaMultietiqueta): primero las etiquetas de Gmail del hilo, que pone
el equipo (ACUERDO HECHO, PENDIENTE PROPUESTA, RENUENTE, PQR…); si ninguna aplica, palabras clave del texto;
si tampoco, "Consulta Comercial General". Diferencia con el Apps Script: él guardaba la clase del momento en
que leía el correo y no la volvía a mirar; aquí las etiquetas de los hilos de los últimos DIAS_REETIQUETAR
días se releen en cada corrida, así una etiqueta puesta después cambia la clase.

  Temporal.Omnic_Email_Respuestas        una fila por mensaje (Msg_Id = el mismo id hexadecimal que daba el
                                         Apps Script): fecha (hora Colombia), remitente, asunto, etiquetas,
                                         estado, titular, subcategoría, acción y monto ofrecido. El texto del
                                         correo NO se guarda: solo se usa en memoria para clasificar.
  Temporal.Omnic_Email_Respuestas_Excel  copia, tomada una sola vez, de los deudores del Excel manual que
                                         estaban en Mensajeria.Email_Envios_Temporal (respuestas del 10/08 al
                                         13/10/2026): para comparar y para no perder a los que el buzón no tenga.

consolidado() arma una fila por deudor con las columnas del Excel (las que lee
email_tabla_bigquery.filas_consolidado): manda el buzón; del Excel solo entran los correos que el buzón
no tiene. diario() es la tarea de las 7:30 (app.py): respuestas nuevas + Mensajeria.Email_Envios_Temporal
de email_respuestas.desde_mes al mes actual. La copia de prueba lee pero no escribe en BigQuery.

CLI:
  python email_respuestas.py --desde 2026-08-01          # lee el buzón desde esa fecha y guarda en BigQuery
  python email_respuestas.py --desde 2026-08-01 --seco   # lee sin guardar
  python email_respuestas.py --comparar                  # buzón vs Excel manual, solo conteos
  python email_respuestas.py --diario                    # lo mismo que la tarea de las 7:30
"""

import argparse
import base64
import email
import email.policy
import html
import imaplib
import json
import math
import os
import re
import sys
import time
from datetime import date, datetime, timedelta

import pandas as pd
import pytz

RAIZ = os.path.dirname(os.path.abspath(__file__))
P = "capable-arbor-209819"
TABLA = f"{P}.Temporal.Omnic_Email_Respuestas"
TABLA_EXCEL = f"{P}.Temporal.Omnic_Email_Respuestas_Excel"
TABLA_ENVIOS = f"{P}.Mensajeria.Email_Envios_Temporal"
COLOMBIA = pytz.timezone("America/Bogota")
CORREO_DESTINO = "notificacionesjudiciales@qnt.com.co"
DESDE_MES = "2026-08"
EXCLUIR_REMITENTES = ["qnt.com.co", "esmkt"]
DIAS_REETIQUETAR = 60
LOTE_METADATOS = 500
LOTE_CUERPOS = 20
LOTE_HILOS = 50
BYTES_CUERPO = 262144   # el texto va antes de los adjuntos: no se bajan comprobantes ni PDF completos
MARCA_GMAIL = "Respuestas: buzón de Gmail (email_respuestas.py)"
TEXTO_NO_ENCONTRADO = "NO ENCONTRADO EN BASE CAMPAÑAS"
SIN_ETIQUETA = "SIN ETIQUETA"
SIN_MONTO = "Sin valor explícito"
COLUMNAS = ["Msg_Id", "Hilo_Id", "Fecha", "Nombre_Remitente", "Correo", "Asunto", "Etiquetas", "Estado",
            "Es_Titular", "Subcategoria", "Accion_Recomendada", "Monto_Oferta", "Regla", "Clase_Texto",
            "Leido", "Etiquetas_Leidas"]
COLUMNAS_CONSOLIDADO = ["Correo", "Contacto_Excel", "Nombre_Remitente", "Operador", "Campana_Origen_Respuesta",
                        "Total_Respuestas_Email", "Meses_Activo", "Primer_Fecha_Respuesta",
                        "Ultima_Fecha_Respuesta", "Primer_Estado", "Ultimo_Estado", "Primer_Subcategoria",
                        "Ultima_Subcategoria", "Evoluciono_Estatus"]


# ============================================================
# CLASIFICACIÓN (igual que el Apps Script; funciones puras)
# ============================================================

# clase → (estado, es titular, subcategoría, acción recomendada)
CLASES = {
    "pago": ("Es la Persona - Quiere Acuerdo / Propuesta de Pago", "SÍ",
             "Soporte de Pago Remitido / Paz y Salvo en Trámite", "Validar Recaudo en Tesorería y Expedir Paz y Salvo"),
    "pendiente_propuesta": ("Es la Persona - Quiere Acuerdo / Propuesta de Pago", "SÍ",
                            "Pendiente Aprobación de Propuesta por el Área Comercial",
                            "Remitir a Coordinación Comercial - Enviar Liquidación"),
    "pendiente_cliente": ("Es la Persona - Quiere Acuerdo / Propuesta de Pago", "SÍ",
                          "Pendiente Confirmación / Respuesta del Cliente", "Hacer Seguimiento Telefónico / WhatsApp"),
    "acuerdo": ("Es la Persona - Quiere Acuerdo / Propuesta de Pago", "SÍ",
                "Ofrece Pago Contado / Solicita Acuerdo Cuotas", "Asignar Ejecutivo Comercial - Cierre Prioritario"),
    "tercero": ("No es la Persona / Correo de Tercero / Ilocalizado", "NO / TERCERO",
                "Homónimo / Error de Contacto / Correo Tercero", "Depurar Contacto - Actualizar Base de Datos"),
    "renuente": ("Es la Persona - Se Niega a Pagar (Renuente)", "SÍ",
                 "Negativa Tajante de Pago / Reto a Embargo", "Remitir a Proceso Judicial / Embargo Formal"),
    "pqr": ("Es la Persona - Enviado a Servicio al Cliente (SAC / PQR)", "SÍ",
            "Derecho de Petición / Prescripción / Habeas Data", "Escalar a Servicio al Cliente (SAC) - Respuesta Formal"),
    "vulnerable": ("Es la Persona - Sit. Vulnerabilidad (Desempleo/Incapacidad)", "SÍ",
                   "Incapacidad Médica / Desempleo / Dificultad Económica",
                   "Evaluar Condonación Especial / Período de Gracia"),
    "consulta": ("Es la Persona - Consulta Comercial General", "SÍ",
                 "Solicita Extracto, Saldo o Información General", "Enviar Extracto y Propuesta de Normalización"),
}

# En el orden del Apps Script: la primera que coincide manda.
POR_ETIQUETA = [  # sobre las etiquetas del hilo en mayúsculas
    (r"ACUERDO-HECHO|ACUERDO HECHO|PAGADO|PAGO-CONFIRMADO", "pago"),
    (r"PENDIENTE PROPUESTA", "pendiente_propuesta"),
    (r"PENDIENTE CLIENTE", "pendiente_cliente"),
    (r"PROPUESTA|ACUERDO", "acuerdo"),
    (r"ILOCALIZADO|TERCERO|NO ES LA PERSONA|HOMONIMO", "tercero"),
    (r"RENUENTE", "renuente"),
    (r"PQR|SAC|RECLAMO|HABEAS DATA", "pqr"),
    (r"DESEMPLEO|INCAPACIDAD|DESPEDIDO|SIN TRABAJO", "vulnerable"),
]
POR_TEXTO = [  # respaldo: palabras clave del cuerpo en minúsculas
    (r"comprobante de pago|soporte de pago|ya realice el pago|paz y salvo|comprobante", "pago"),
    (r"no soy|no conozco|no pertenece a|no es el correo|se equivocaron", "tercero"),
    (r"hahahaha|jajaja|ridiculos|babosos|no les voy a pagar|robar", "renuente"),
    (r"cuotas|acuerdo|ofrezco|pago unico", "acuerdo"),
    (r"sin trabajo|desempleado|me despediron|enfermo|incapacitado|sin empleo", "vulnerable"),
]


def clase_por_etiquetas(etiquetas):
    """Clase que dan las etiquetas del hilo ("A, B" o SIN ETIQUETA), o None si ninguna aplica."""
    et = (etiquetas or "").upper()
    return next((clase for patron, clase in POR_ETIQUETA if re.search(patron, et)), None)


def clase_por_texto(texto):
    t = (texto or "").lower()
    return next((clase for patron, clase in POR_TEXTO if re.search(patron, t, re.I)), "consulta")


def con_clase(fila, clase_texto=None):
    """Pone Estado, Es_Titular, Subcategoria, Accion_Recomendada y Regla según las etiquetas y, si no
    aplican, la clase del texto (la guardada en Clase_Texto si no se pasa otra)."""
    clase_texto = clase_texto or fila.get("Clase_Texto") or "consulta"
    clase = clase_por_etiquetas(fila.get("Etiquetas"))
    fila["Regla"] = "Etiqueta" if clase else "Texto"
    fila["Clase_Texto"] = clase_texto
    fila["Estado"], fila["Es_Titular"], fila["Subcategoria"], fila["Accion_Recomendada"] = CLASES[clase or clase_texto]
    return fila


_TELEFONOS = re.compile(r"(601\d{7}|3\d{9}|\b\d{7,10}\b)", re.A)
_MILLONES = re.compile(r"\b(\d+([.,]\d+)?)\s?(mm|millones|millon)\b", re.A | re.I)
_MILES = re.compile(r"\b(\d+([.,]\d+)?)\s?(k|mil)\b", re.A | re.I)
_DIRECTO = re.compile(r"(\$\s?[\d.,]{4,}|\b\d+([.,]\d+)?\s?(pesos|cop)\b)", re.A | re.I)


def extraer_monto(texto):
    """Monto que ofrece el deudor en el texto (extraerMontoDineroRobusto): "1.5 millones", "500 mil",
    "$1.500.000". Antes quita lo que parece un teléfono."""
    if not texto:
        return SIN_MONTO
    limpio = _TELEFONOS.sub("", texto)
    for patron, factor in ((_MILLONES, 1_000_000), (_MILES, 1_000)):
        m = patron.search(limpio)
        if m:
            try:
                valor = math.floor(float(m.group(1).replace(",", ".", 1)) * factor + 0.5)
            except ValueError:
                continue
            return "$" + f"{valor:,}".replace(",", ".")
    m = _DIRECTO.search(limpio)
    return m.group(0).strip() if m else SIN_MONTO


def remitente(de):
    """("Nombre", "correo") del encabezado From, como el Apps Script: lo que va entre <> es el correo."""
    de = (de or "").strip()
    m = re.search(r"<([^>]+)>", de)
    if not m:
        return de, de.lower()
    return re.sub(r"<([^>]+)>", "", de, count=1).replace('"', "").strip(), m.group(1).strip().lower()


def excluido(de):
    """Mensajes del equipo (qnt.com.co) o de la plataforma de email (esmkt): no son respuestas."""
    de = (de or "").lower()
    return any(d in de for d in EXCLUIR_REMITENTES)


# ============================================================
# CONSOLIDADO POR DEUDOR (función pura)
# ============================================================

def consolidar(mensajes):
    """Una fila por correo con las columnas del Excel consolidado: total de mensajes, meses con
    respuesta ("2026-09, 2026-10"), primera y última fecha, estado y subcategoría del primer y del
    último mensaje; Evoluciono_Estatus = SI si cambió el estado o la subcategoría (así venía el Excel)."""
    m = mensajes.dropna(subset=["Correo", "Fecha"]) if mensajes is not None else None
    if m is None or m.empty:
        return pd.DataFrame(columns=COLUMNAS_CONSOLIDADO)
    m = m.assign(Fecha=pd.to_datetime(m["Fecha"])).sort_values(["Correo", "Fecha", "Msg_Id"])
    grupos = m.groupby("Correo", sort=True)
    total = grupos.size()
    primero = grupos.head(1).set_index("Correo").reindex(total.index)
    ultimo = grupos.tail(1).set_index("Correo").reindex(total.index)
    meses = grupos["Fecha"].agg(lambda s: ", ".join(sorted(set(s.dt.strftime("%Y-%m"))))).reindex(total.index)
    df = pd.DataFrame({
        "Correo": total.index,
        "Contacto_Excel": pd.NA,
        "Nombre_Remitente": ultimo["Nombre_Remitente"].values,
        "Operador": pd.NA,
        "Campana_Origen_Respuesta": pd.NA,
        "Total_Respuestas_Email": total.values,
        "Meses_Activo": meses.values,
        "Primer_Fecha_Respuesta": primero["Fecha"].values,
        "Ultima_Fecha_Respuesta": ultimo["Fecha"].values,
        "Primer_Estado": primero["Estado"].values,
        "Ultimo_Estado": ultimo["Estado"].values,
        "Primer_Subcategoria": primero["Subcategoria"].values,
        "Ultima_Subcategoria": ultimo["Subcategoria"].values,
    })
    cambio = (df["Primer_Estado"] != df["Ultimo_Estado"]) | (df["Primer_Subcategoria"] != df["Ultima_Subcategoria"])
    df["Evoluciono_Estatus"] = cambio.map({True: "SI", False: "NO"})
    texto = [c for c in COLUMNAS_CONSOLIDADO if c not in ("Total_Respuestas_Email", "Primer_Fecha_Respuesta",
                                                           "Ultima_Fecha_Respuesta")]
    df[texto] = df[texto].astype("string")
    return df[COLUMNAS_CONSOLIDADO]


# ============================================================
# BUZÓN (IMAP de Gmail, solo lectura)
# ============================================================

def config():
    """Sección "email_respuestas" de config.json: activo, usuario, clave_app, correo_destino, desde_mes."""
    with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as archivo:
        cfg = dict(json.load(archivo).get("email_respuestas") or {})
    cfg["usuario"] = (cfg.get("usuario") or "").strip()
    cfg["clave_app"] = (cfg.get("clave_app") or "").replace(" ", "")
    cfg["correo_destino"] = (cfg.get("correo_destino") or CORREO_DESTINO).strip()
    cfg["desde_mes"] = cfg.get("desde_mes") or DESDE_MES
    return cfg


_ABRE, _CIERRA = object(), object()
_TOKEN = re.compile(rb'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def _tokens(texto):
    for m in _TOKEN.finditer(texto):
        abre, cierra, citado, atomo = m.groups()
        if abre:
            yield _ABRE
        elif cierra:
            yield _CIERRA
        elif citado is not None:
            yield re.sub(rb"\\(.)", rb"\1", citado)
        elif atomo:
            yield atomo.decode("ascii", "replace")


def _arbol(tokens):
    pila = [[]]
    for t in tokens:
        if t is _ABRE:
            pila.append([])
        elif t is _CIERRA and len(pila) > 1:
            hecho = pila.pop()
            pila[-1].append(hecho)
        elif t is not _CIERRA:
            pila[-1].append(t)
    return pila[0]


def _respuestas_fetch(data):
    """Respuesta de UID FETCH (sin [secciones]) → un dict {ATRIBUTO: valor} por mensaje. imaplib entrega
    los literales {n} aparte, como tuplas (texto, literal)."""
    mensajes = []
    for parte in data or []:
        texto, literal = parte if isinstance(parte, tuple) else (parte, None)
        if not isinstance(texto, bytes):
            continue
        if re.match(rb"\d+ \(", texto):
            mensajes.append([])
        if not mensajes:
            continue
        if literal is not None:
            texto = re.sub(rb"\{\d+\}$", b"", texto)
        mensajes[-1].extend(_tokens(texto))
        if literal is not None:
            mensajes[-1].append(literal)
    resultado = []
    for tokens in mensajes:
        arbol = _arbol(tokens)
        pares = next((x for x in arbol if isinstance(x, list)), [])
        resultado.append({str(pares[i]).upper(): pares[i + 1] for i in range(0, len(pares) - 1, 2)})
    return resultado


def _literales(data):
    """Respuesta de UID FETCH de UNA sección (BODY.PEEK[...]) → {uid: bytes}."""
    resultado = {}
    for i, parte in enumerate(data or []):
        if not isinstance(parte, tuple):
            continue
        cola = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
        m = re.search(rb"UID (\d+)", parte[0]) or re.search(rb"UID (\d+)", cola)
        if m:
            resultado[m.group(1).decode()] = parte[1]
    return resultado


def _utf7_imap(texto):
    """Nombres de etiqueta en UTF-7 modificado de IMAP ("Acuerdo&AOk-" → "Acuerdoé")."""
    def decodificar(m):
        b = m.group(1)
        if not b:
            return "&"
        b = b.replace(",", "/")
        return base64.b64decode(b + "=" * (-len(b) % 4)).decode("utf-16-be", errors="replace")
    return re.sub(r"&([A-Za-z0-9+,]*)-", decodificar, texto)


def _etiqueta(valor):
    texto = valor.decode("utf-8", "replace") if isinstance(valor, bytes) else str(valor)
    return _utf7_imap(texto)


_MESES = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
                                      "Nov", "Dec"], 1)}


def _fecha_interna(valor):
    """INTERNALDATE ("03-Nov-2026 12:34:56 +0000") → hora Colombia sin zona."""
    texto = valor.decode() if isinstance(valor, bytes) else str(valor)
    m = re.match(r"\s*(\d{1,2})-(\w{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2}) ([+-])(\d{2})(\d{2})", texto)
    if not m:
        return None
    dia, mes, anio, h, mi, s, signo, zh, zm = m.groups()
    desfase = timedelta(hours=int(zh), minutes=int(zm)) * (1 if signo == "+" else -1)
    utc = datetime(int(anio), _MESES[mes], int(dia), int(h), int(mi), int(s)) - desfase
    return pytz.utc.localize(utc).astimezone(COLOMBIA).replace(tzinfo=None)


def _html_a_texto(contenido):
    contenido = re.sub(r"(?is)<(style|script)[^>]*>.*?</\1>", " ", contenido)
    contenido = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li)>", "\n", contenido)
    return re.sub(r"[ \t]+", " ", html.unescape(re.sub(r"<[^>]+>", " ", contenido))).strip()


def texto_plano(crudo):
    """Texto del correo como getPlainBody: la parte text/plain, o el HTML pasado a texto."""
    try:
        msg = email.message_from_bytes(crudo or b"", policy=email.policy.default)
    except Exception:
        return ""
    texto_html = None
    for parte in msg.walk():
        if parte.is_multipart() or parte.get_content_disposition() == "attachment":
            continue
        tipo = parte.get_content_type()
        if tipo not in ("text/plain", "text/html"):
            continue
        try:
            contenido = parte.get_content()
        except Exception:
            carga = parte.get_payload(decode=True) or b""
            contenido = carga.decode(parte.get_content_charset() or "utf-8", errors="replace")
        if tipo == "text/plain":
            return str(contenido).strip()
        if texto_html is None:
            texto_html = _html_a_texto(str(contenido))
    return texto_html or ""


def _lotes(lista, tamano):
    for i in range(0, len(lista), tamano):
        yield lista[i:i + tamano]


def _citar(texto):
    return '"' + texto.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Buzon:
    """Conexión IMAP a Gmail en solo lectura sobre "Todos los mensajes" (sin spam ni papelera, como
    GmailApp.search)."""

    def __init__(self, usuario, clave_app):
        self.imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=120)
        try:
            self.imap.login(usuario, clave_app)
        except imaplib.IMAP4.error as e:
            raise ValueError(f"Gmail no aceptó la clave de aplicación de {usuario}: {e}") from None
        tipo, datos = self.imap.select(self._todos(), readonly=True)
        if tipo != "OK":
            raise RuntimeError(f"No se pudo abrir Todos los mensajes: {datos}")

    def _todos(self):
        """La carpeta con el atributo \\All: su nombre cambia con el idioma ("[Gmail]/Todos")."""
        _, lineas = self.imap.list()
        for linea in lineas or []:
            if not isinstance(linea, bytes):
                continue
            m = re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)$', linea)
            if m and b"\\All" in m.group(1):
                nombre = m.group(2).strip()
                return nombre.decode() if nombre.startswith(b'"') else _citar(nombre.decode())
        raise RuntimeError('Gmail no muestra "Todos los mensajes" por IMAP: actívalo en Configuración › Etiquetas.')

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            self.imap.logout()
        except Exception:
            pass

    def buscar(self, consulta_gmail):
        """UIDs de los mensajes que coinciden con una búsqueda de Gmail (la misma sintaxis de la web)."""
        tipo, datos = self.imap.uid("SEARCH", "X-GM-RAW", _citar(consulta_gmail))
        if tipo != "OK":
            raise RuntimeError(f"Búsqueda rechazada por Gmail: {datos}")
        return [u.decode() for u in (datos[0] or b"").split()]

    def de_hilos(self, hilos):
        """UIDs de todos los mensajes de esos hilos (GmailApp toma el hilo completo)."""
        uids = []
        for lote in _lotes(list(hilos), LOTE_HILOS):
            criterio = "OR " * (len(lote) - 1) + " ".join(f"X-GM-THRID {h}" for h in lote)
            tipo, datos = self.imap.uid("SEARCH", criterio)
            if tipo != "OK":
                raise RuntimeError(f"Búsqueda de hilos rechazada por Gmail: {datos}")
            uids += [u.decode() for u in (datos[0] or b"").split()]
        return sorted(set(uids), key=int)

    def metadatos(self, uids):
        """{uid: {msg_id, hilo, etiquetas (set), fecha}}. msg_id en hexadecimal, como GmailMessage.getId()."""
        resultado = {}
        for lote in _lotes(list(uids), LOTE_METADATOS):
            _, datos = self.imap.uid("FETCH", ",".join(lote), "(UID X-GM-MSGID X-GM-THRID X-GM-LABELS INTERNALDATE)")
            for m in _respuestas_fetch(datos):
                if "UID" not in m or "X-GM-MSGID" not in m:
                    continue
                etiquetas = m.get("X-GM-LABELS") or []
                etiquetas = etiquetas if isinstance(etiquetas, list) else [etiquetas]
                resultado[str(m["UID"])] = {
                    "msg_id": format(int(m["X-GM-MSGID"]), "x"),
                    "hilo": str(m.get("X-GM-THRID") or ""),
                    # Las de sistema (\Inbox, \Important…) empiezan con \: GmailThread.getLabels no las da.
                    "etiquetas": {e for e in map(_etiqueta, etiquetas) if e and not e.startswith("\\")},
                    "fecha": _fecha_interna(m.get("INTERNALDATE") or b""),
                }
        return resultado

    def cabeceras(self, uids):
        """{uid: {de, asunto}} sin bajar el correo."""
        resultado = {}
        for lote in _lotes(list(uids), LOTE_METADATOS):
            _, datos = self.imap.uid("FETCH", ",".join(lote), "(UID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])")
            for uid, crudo in _literales(datos).items():
                msg = email.message_from_bytes(crudo, policy=email.policy.default)
                try:
                    de, asunto = str(msg.get("From") or ""), str(msg.get("Subject") or "")
                except Exception:   # encabezado mal codificado
                    de, asunto = crudo.decode("utf-8", "replace"), ""
                resultado[uid] = {"de": de.strip(), "asunto": asunto.strip()}
        return resultado

    def textos(self, uids):
        """{uid: texto plano}: solo el comienzo del correo (BYTES_CUERPO), no los adjuntos completos."""
        resultado = {}
        for lote in _lotes(list(uids), LOTE_CUERPOS):
            _, datos = self.imap.uid("FETCH", ",".join(lote), f"(UID BODY.PEEK[]<0.{BYTES_CUERPO}>)")
            resultado.update({uid: texto_plano(crudo) for uid, crudo in _literales(datos).items()})
        return resultado


# ============================================================
# BIGQUERY
# ============================================================

def _vacia():
    return pd.DataFrame({c: pd.Series(dtype="datetime64[ns]" if c in ("Fecha", "Leido", "Etiquetas_Leidas")
                                      else "string") for c in COLUMNAS})


def leer_guardadas(client):
    """Mensajes ya guardados (list_rows: no cuesta consulta)."""
    from google.api_core.exceptions import NotFound
    try:
        df = client.list_rows(TABLA).to_dataframe()
    except NotFound:
        return _vacia()
    return df.reindex(columns=COLUMNAS)


def guardar(client, df, destino):
    """Reemplaza la tabla completa (es chica: una fila por mensaje)."""
    from google.cloud import bigquery
    esquema = [bigquery.SchemaField(c, "DATETIME" if c in ("Fecha", "Leido", "Etiquetas_Leidas") else "STRING")
               for c in COLUMNAS]
    carga = bigquery.LoadJobConfig(write_disposition="WRITE_TRUNCATE", schema=esquema)
    client.load_table_from_dataframe(df[COLUMNAS], TABLA, job_config=carga).result()
    tabla = client.get_table(TABLA)
    tabla.description = (f"Respuestas a {destino} leídas de Gmail por email_respuestas.py "
                         "(una fila por mensaje, sin el texto del correo).")
    client.update_table(tabla, ["description"])


def _sql_excel():
    """Los deudores del Excel manual tal como quedaron en Email_Envios_Temporal, uno por correo de respuesta.
    Meses_Activo de la tabla es una fecha dentro del mes del Excel: de ahí salen sus meses."""
    return f"""
SELECT Correo_Respuesta AS Correo,
       ANY_VALUE(NULLIF(Contacto__c, '{TEXTO_NO_ENCONTRADO}')) AS Contacto_Excel,
       ANY_VALUE(Nombre_Remitente) AS Nombre_Remitente, ANY_VALUE(Operador) AS Operador,
       ANY_VALUE(Campana_Origen_Respuesta) AS Campana_Origen_Respuesta,
       ANY_VALUE(Total_Respuestas_Email) AS Total_Respuestas_Email,
       STRING_AGG(DISTINCT FORMAT_DATE('%Y-%m', Meses_Activo), ', ' ORDER BY FORMAT_DATE('%Y-%m', Meses_Activo)) AS Meses_Activo,
       MIN(Primer_Fecha_Respuesta) AS Primer_Fecha_Respuesta, MAX(Ultima_Fecha_Respuesta) AS Ultima_Fecha_Respuesta,
       ANY_VALUE(Primer_Estado) AS Primer_Estado, ANY_VALUE(Ultimo_Estado) AS Ultimo_Estado,
       ANY_VALUE(Primer_Subcategoria) AS Primer_Subcategoria, ANY_VALUE(Ultima_Subcategoria) AS Ultima_Subcategoria,
       ANY_VALUE(Evoluciono_Estatus) AS Evoluciono_Estatus
FROM `{TABLA_ENVIOS}`
WHERE En_Consolidado = 'SI' AND Correo_Respuesta IS NOT NULL
GROUP BY Correo_Respuesta"""


def leer_excel_guardado(client, crear=True):
    """Deudores del Excel manual. La primera vez se copian de Email_Envios_Temporal a TABLA_EXCEL (antes de
    que este flujo la reemplace); si la tabla ya se armó con el buzón y no hay copia, no hay de dónde sacarlos."""
    from google.api_core.exceptions import NotFound
    try:
        df = client.list_rows(TABLA_EXCEL).to_dataframe()
    except NotFound:
        if MARCA_GMAIL in (client.get_table(TABLA_ENVIOS).description or ""):
            raise RuntimeError(f"Falta {TABLA_EXCEL} y {TABLA_ENVIOS} ya se armó con el buzón: "
                               "el Excel manual ya no está en BigQuery.") from None
        from modo_prueba import es_copia_prueba
        if crear and not es_copia_prueba():
            client.query(f"CREATE TABLE `{TABLA_EXCEL}` OPTIONS (description = 'Deudores del Excel consolidado "
                         f"manual (respuestas del 10/08 al 13/10/2026), copiados de Email_Envios_Temporal el "
                         f"{date.today().isoformat()}') AS {_sql_excel()}").result()
            df = client.list_rows(TABLA_EXCEL).to_dataframe()
        else:
            df = client.query(_sql_excel()).to_dataframe()
    return df.reindex(columns=COLUMNAS_CONSOLIDADO)


def consolidado(client):
    """Una fila por deudor para email_tabla_bigquery: manda el buzón; del Excel manual solo los correos
    que el buzón no tiene."""
    buzon = consolidar(leer_guardadas(client))
    excel = leer_excel_guardado(client)
    excel = excel[~excel["Correo"].isin(buzon["Correo"])]
    partes = [d for d in (buzon, excel) if not d.empty]
    return pd.concat(partes, ignore_index=True) if partes else buzon


# ============================================================
# SINCRONIZACIÓN
# ============================================================

def _epoch(dia):
    """Medianoche de Colombia de ese día en segundos (Gmail acepta after:/before: con segundos)."""
    return int(COLOMBIA.localize(datetime.combine(dia, datetime.min.time())).timestamp())


def _ahora():
    return datetime.now(COLOMBIA).replace(tzinfo=None, microsecond=0)


def leer_ventana(buzon, destino, desde, hasta, conocidos):
    """Lee del buzón los hilos con un correo a `destino` entre desde y hasta (sin incluir hasta).
    → (filas nuevas, {msg_id: etiquetas del hilo} de todos los mensajes vistos)."""
    uids = buzon.buscar(f"to:{destino} after:{_epoch(desde)} before:{_epoch(hasta)}")
    meta = buzon.metadatos(uids)
    hilos = sorted({m["hilo"] for m in meta.values() if m["hilo"]}, key=int)
    meta.update(buzon.metadatos([u for u in buzon.de_hilos(hilos) if u not in meta]))
    por_hilo = {}
    for m in meta.values():
        por_hilo.setdefault(m["hilo"], set()).update(m["etiquetas"])
    etiquetas = {m["msg_id"]: ", ".join(sorted(por_hilo[m["hilo"]])) or SIN_ETIQUETA for m in meta.values()}

    nuevos = [u for u, m in meta.items() if m["msg_id"] not in conocidos]
    cabeceras = buzon.cabeceras(nuevos)
    de_clientes = [u for u in nuevos if u in cabeceras and not excluido(cabeceras[u]["de"])]
    textos = buzon.textos(de_clientes)
    ahora, filas = _ahora(), []
    for uid in de_clientes:
        m, texto = meta[uid], textos.get(uid, "")
        nombre, correo = remitente(cabeceras[uid]["de"])
        filas.append(con_clase({
            "Msg_Id": m["msg_id"], "Hilo_Id": m["hilo"], "Fecha": m["fecha"], "Nombre_Remitente": nombre,
            "Correo": correo, "Asunto": cabeceras[uid]["asunto"], "Etiquetas": etiquetas[m["msg_id"]],
            "Monto_Oferta": extraer_monto(texto), "Leido": ahora, "Etiquetas_Leidas": ahora,
        }, clase_por_texto(texto)))
    return filas, etiquetas


def _ventanas(desde, hasta, dias=31):
    while desde < hasta:
        fin = min(desde + timedelta(days=dias), hasta)
        yield desde, fin
        desde = fin


def sincronizar(client, desde, hasta=None, guardar_bq=True, cfg=None):
    """Lee el buzón de desde a hasta (por defecto mañana, o sea hasta ahora) por ventanas de un mes y
    guarda después de cada una (si se corta, lo leído queda). Relee las etiquetas de los hilos vistos.
    → {nuevas, reclasificadas, total, segundos}."""
    from modo_prueba import es_copia_prueba
    cfg = cfg or config()
    if not cfg["usuario"] or not cfg["clave_app"]:
        raise ValueError('Falta la sección "email_respuestas" (usuario y clave_app) en config.json')
    guardar_bq = guardar_bq and not es_copia_prueba()
    hasta = hasta or (_ahora().date() + timedelta(days=1))
    inicio = time.time()
    tabla = leer_guardadas(client)
    nuevas = reclasificadas = 0
    with Buzon(cfg["usuario"], cfg["clave_app"]) as buzon:
        for d, h in _ventanas(desde, hasta):
            filas, etiquetas = leer_ventana(buzon, cfg["correo_destino"], d, h, set(tabla["Msg_Id"].dropna()))
            # Etiquetas releídas de los mensajes ya guardados: si cambian, cambia la clase.
            vistos = tabla["Msg_Id"].isin(list(etiquetas))
            antes = tabla.loc[vistos, "Estado"] + "|" + tabla.loc[vistos, "Subcategoria"]
            for i in tabla.index[vistos]:
                fila = con_clase(tabla.loc[i].to_dict() | {"Etiquetas": etiquetas[tabla.at[i, "Msg_Id"]],
                                                           "Etiquetas_Leidas": _ahora()})
                for c in ("Etiquetas", "Etiquetas_Leidas", "Estado", "Es_Titular", "Subcategoria",
                          "Accion_Recomendada", "Regla"):
                    tabla.at[i, c] = fila[c]
            despues = tabla.loc[vistos, "Estado"] + "|" + tabla.loc[vistos, "Subcategoria"]
            reclasificadas += int((antes != despues).sum())
            if filas:
                tabla = pd.concat([tabla, pd.DataFrame(filas).reindex(columns=COLUMNAS)], ignore_index=True)
                nuevas += len(filas)
            print(f"  {d} a {h - timedelta(days=1)}: {len(etiquetas):,} mensajes vistos, {len(filas):,} respuestas nuevas",
                  flush=True)
            if guardar_bq and (filas or vistos.any()):
                guardar(client, tabla, cfg["correo_destino"])
    return {"nuevas": nuevas, "reclasificadas": reclasificadas, "total": len(tabla),
            "segundos": round(time.time() - inicio)}


def meses_entre(desde_mes, hasta):
    mes, meses = pd.Period(desde_mes, "M"), []
    while mes <= pd.Period(hasta, "M"):
        meses.append(str(mes))
        mes += 1
    return meses


def diario(client=None):
    """Tarea de las 7:30: respuestas del buzón (las etiquetas de los últimos DIAS_REETIQUETAR días se releen;
    la primera vez, todo desde desde_mes) y Mensajeria.Email_Envios_Temporal de desde_mes al mes actual.
    Sin clave del buzón en config.json igual rehace la tabla: envíos, aperturas y clics al día, respuestas
    solo las que ya estaban (Excel manual)."""
    import email_tabla_bigquery
    from conexion_bigquery import get_bigquery_client
    client = client or get_bigquery_client()
    cfg, inicio, hoy = config(), time.time(), _ahora().date()
    primero = date.fromisoformat(f"{cfg['desde_mes']}-01")
    respuestas = {"nuevas": 0, "reclasificadas": 0, "total": 0, "desde": None}
    if cfg["usuario"] and cfg["clave_app"]:
        guardadas = leer_guardadas(client)
        desde = primero
        ultimo = pd.to_datetime(guardadas["Fecha"]).max()
        if pd.notna(ultimo):
            # Si la tarea no corrió unos días, se retoma desde el último mensaje guardado.
            desde = max(primero, min(hoy - timedelta(days=DIAS_REETIQUETAR), ultimo.date() - timedelta(days=2)))
        respuestas = {**sincronizar(client, desde, cfg=cfg), "desde": desde.isoformat()}
    else:
        print("email_respuestas: sin usuario/clave_app del buzón en config.json; solo se rehace la tabla de envíos.")
    tabla = email_tabla_bigquery.actualizar(meses_entre(cfg["desde_mes"], hoy), fuente="gmail")
    return {**respuestas, "filas_tabla": tabla["filas"], "segundos": round(time.time() - inicio)}


# ============================================================
# COMPARACIÓN CON EL EXCEL MANUAL
# ============================================================

def comparar(client):
    """Buzón vs Excel manual sobre las mismas fechas (las del Excel). Imprime solo conteos y deja el
    detalle por correo en cache/email_respuestas/comparacion.xlsx (local, no va a git)."""
    excel = leer_excel_guardado(client, crear=False)
    excel["Primer_Fecha_Respuesta"] = pd.to_datetime(excel["Primer_Fecha_Respuesta"])
    excel["Ultima_Fecha_Respuesta"] = pd.to_datetime(excel["Ultima_Fecha_Respuesta"])
    desde, hasta = excel["Primer_Fecha_Respuesta"].min().normalize(), excel["Ultima_Fecha_Respuesta"].max()
    mensajes = leer_guardadas(client)
    mensajes["Fecha"] = pd.to_datetime(mensajes["Fecha"])
    buzon = consolidar(mensajes[mensajes["Fecha"].between(desde, hasta.normalize() + pd.Timedelta(days=1))])
    enviados = set(client.query(f"SELECT DISTINCT Correo FROM `{TABLA_ENVIOS}`").to_dataframe()["Correo"])

    ambos = excel.merge(buzon, on="Correo", suffixes=("_excel", "_buzon"))
    solo_excel = excel[~excel["Correo"].isin(buzon["Correo"])]
    solo_buzon = buzon[~buzon["Correo"].isin(excel["Correo"])]
    diferencia = (ambos["Primer_Fecha_Respuesta_buzon"] - ambos["Primer_Fecha_Respuesta_excel"]).dt.total_seconds() / 60
    print(f"Excel: {len(excel)} deudores ({desde.date()} a {hasta.date()}). Buzón en esas fechas: {len(buzon)} remitentes.")
    print(f"  En los dos: {len(ambos)} | solo en el Excel: {len(solo_excel)} | solo en el buzón: {len(solo_buzon)} "
          f"({solo_buzon['Correo'].isin(enviados).sum()} recibieron un correo de campaña)")
    if len(ambos):
        print(f"  De los {len(ambos)} en los dos: mismo Ultimo_Estado {(ambos.Ultimo_Estado_excel == ambos.Ultimo_Estado_buzon).sum()}, "
              f"misma Ultima_Subcategoria {(ambos.Ultima_Subcategoria_excel == ambos.Ultima_Subcategoria_buzon).sum()}, "
              f"misma primera respuesta (±1 min) {(diferencia.abs() <= 1).sum()}; diferencia mediana {diferencia.median():.0f} min")
    os.makedirs(os.path.join(RAIZ, "cache", "email_respuestas"), exist_ok=True)
    ruta = os.path.join(RAIZ, "cache", "email_respuestas", "comparacion.xlsx")
    with pd.ExcelWriter(ruta) as writer:
        ambos.to_excel(writer, sheet_name="En los dos", index=False)
        solo_excel.to_excel(writer, sheet_name="Solo Excel", index=False)
        solo_buzon.assign(Recibio_Campana=solo_buzon["Correo"].isin(enviados)).to_excel(
            writer, sheet_name="Solo buzón", index=False)
    print(f"  Detalle por correo: {ruta}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desde", help="AAAA-MM-DD: lee el buzón desde ese día hasta hoy")
    parser.add_argument("--hasta", help="AAAA-MM-DD (sin incluir); por defecto hasta ahora")
    parser.add_argument("--seco", action="store_true", help="Lee el buzón pero no guarda en BigQuery")
    parser.add_argument("--comparar", action="store_true", help="Compara lo guardado con el Excel manual")
    parser.add_argument("--diario", action="store_true", help="La tarea de las 7:30: respuestas + Email_Envios_Temporal")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if args.diario:
        print(diario(client))
    elif args.desde:
        hasta = date.fromisoformat(args.hasta) if args.hasta else None
        r = sincronizar(client, date.fromisoformat(args.desde), hasta, guardar_bq=not args.seco)
        print(f"{r['nuevas']:,} respuestas nuevas, {r['reclasificadas']:,} cambiaron de clase por sus etiquetas; "
              f"{r['total']:,} mensajes en total ({r['segundos']} s)." + (" --seco: no se guardó." if args.seco else ""))
    if args.comparar:
        comparar(client)
    if not (args.diario or args.desde or args.comparar):
        parser.print_help()


if __name__ == "__main__":
    main()
