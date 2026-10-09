"""
Cliente para EstaQ (estaqueue.udpsa.com).

EstaQ no tiene API: se imitan los formularios web.
  - Login.php            -> LoginAction.php
  - Campanna_Nueva.php   -> crea la campaña (multipart, con audios)
  - Campanna_Listado.php -> listado, de donde se saca el ID de la campaña creada
  - Campanna_SubirCSV.php-> carga de registros (CSV + mapeo de columnas)

Credenciales en config.json, sección "estaq":
  {"base_url": "...", "usuario": "...", "clave": "...", "codigo_2fa": ""}
"""
import html
import io
import json
import logging
import os
import re
from datetime import datetime

import requests

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "config.json")

# Valores por defecto del formulario "Nueva campaña" para una campaña IVR de audio.
CAMPOS_CAMPANA_DEFAULT = {
    "Nombre": "",
    "Tipo": "Audio",
    "DiaInicio": "",
    "DiaFinal": "",
    "HoraInicio": "",
    "HoraFinal": "",
    "Factor": "1",
    "NroPasadas": "1",
    # Checkboxes "Estados a remarcar": solo se envían los marcados (valor "on").
    **{f"EstadoRemarcar{i}": "" for i in range(1, 7)},
    "TiempoRemarcar": "1",
    "TiempoDial": "25",
    "URL_Adminfo": "https://bpm.qnt.com.co/Web/Management/GetInfoContact.aspx?id=",
    "VersionAdminfo": "",
    "AsignadaXAgente": "",
    "TipoMarcador": "Automatico",
    "SubTipo": "AMBAS",
    "RespConsecutivo": "",
    "ModoAvanceRegistro": "CALIFICAR_ANTES",
    "DetectaBuzon": "SI",
    "Siguiente": "",
    "Guion": "",
    "CodGuion": "0",
    "MensajeSaludo": "",
    "Prompt": "",
    "TipoBot": "cobranza",
    "TipoVoz": "Masculino",
    "Area": "0",
    "ExtensionDestino": "",
    "ColaDestino": "",
    "WPDesde": "",
    "WPDestino": "",
    **{f"NameResp{c}": "" for c in "0123456789A"},
    "Envio": "Guardar",
}

CHECKBOXES_CAMPANA = {f"EstadoRemarcar{i}" for i in range(1, 7)}

# EstaQ guarda solo los primeros 45 caracteres del nombre de la campaña.
MAX_NOMBRE_CAMPANA = 45

CAMPOS_AUDIO = ["AudioInicial", "AudioInicial2", "AudioInicial3", "AudioIVR",
                "AudioPregunta", "AudioInvalido", "AudioFinal"]

# Destinos válidos de cada columna del CSV (valores del <select> de Campanna_SubirCSV.php).
# La columna 1 del CSV siempre es el ID (código único numérico).
DESTINOS_CSV = ["Telefono 1", "Nombre del Cliente", "Telefono 2", "Telefono 3", "Telefono 4",
                "Agente", "Direccion", "Ciudad", "Adminfo",
                *[f"Info {i}" for i in range(1, 11)]]
MAX_COLUMNAS_CSV = 19  # campo0..campo18

# El Contacto__c siempre viaja en "Info 1": los positivos del IVR se sacan de
# SalesForce.Campanas_Marcador cruzando cm.Info1 = Contacto__c.
DESTINO_CONTACTO = "Info 1"
COLUMNA_CONTACTO = "Contacto__c"

# Valores fijos para todas las campañas IVR (no se editan en la pantalla).
CAMPOS_FIJOS_IVR = {
    "URL_Adminfo": "https://bpm.qnt.com.co/Web/Management/GetInfoContact.aspx?id=",
    "TipoMarcador": "Automatico",
    "SubTipo": "AMBAS",
    "DetectaBuzon": "SI",
    "ModoAvanceRegistro": "CALIFICAR_ANTES",
    "HoraFinal": "19:00",
    "Area": "0",
}

# Nombre de la campaña: el campo arranca con el prefijo del tipo y la app agrega
# " - DD MES" (día de inicio). Sugerencias solo para el tipo Audio.
PREFIJO_NOMBRE = {"audio": "IVR", "doble_via": "IVR DOBLE VIA", "triple_via": "IVR TRIPLE VIA",
                  "predictivo": "PREDICTIVO"}
SUGERENCIAS_NOMBRE_AUDIO = [
    "LOCALIZACION RBK", "LOCALIZACION JUD", "LOCALIZACION RECAUDO", "LOCALIZACION DIGITAL",
    "LOCALIZACION SATELITES 1", "LOCALIZACION SATELITES 2", "LOCALIZACION SATELITES 3",
    "RBK - ANALITICA AM", "RBK2 - ANALITICA AM", "JUD - ANALITICA AM", "COBRO - ANALITICA AM",
    "RECAUDO - ANALITICA AM", "DIGITAL - ANALITICA AM", "DIGITAL 2 - ANALITICA AM",
    "MANTO - ANALITICA AM", "AVALOGIC - ANALITICA AM", "MORACERO", "VICBRA BARRIDO 0",
    "VICBRA ILOCALIZADOS BANCOLOMBIA",
]
MESES_ABREV = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]

# Tipos de marcado de la pantalla IVR.
#   tipo_estaq: valor del <select name="Tipo"> de EstaQ.
#   audios / campos: obligatorios para ese tipo.
#   remarcar: EstadoRemarcar marcados por defecto ("Marcado no contestado" siempre se remarca);
#             vacío = el tipo no remarca estados y no se envía ninguno.
#   nombres: cómo se llama un campo en los mensajes de ese tipo (si no, NOMBRES_CAMPOS).
# En EstaQ "Cola con Opcion" (ColaOpcion) muestra la cola destino y el WhatsApp:
# doble vía usa solo la cola; triple vía, cola + celular y plantilla de WhatsApp.
# Predictivo no lleva audio: quien contesta pasa directo a un asesor de la skill
# (la cola destino de la campaña). La skill queda en la campaña de EstaQ, así que
# todo lo que se cargue después a esa campaña va a la misma skill.
TIPOS_MARCADO = {
    "audio": {
        "etiqueta": "Audio",
        "tipo_estaq": "Audio",
        "audios": ["AudioInicial"],
        "campos": [],
        "remarcar": [],
    },
    "doble_via": {
        "etiqueta": "Doble vía (marca 1 para un asesor)",
        "tipo_estaq": "ColaOpcion",
        "audios": ["AudioInicial", "AudioIVR"],
        "campos": ["ColaDestino"],
        "remarcar": [1, 2, 4, 5],
    },
    "triple_via": {
        "etiqueta": "Triple vía (asesor o WhatsApp)",
        "tipo_estaq": "ColaOpcion",
        "audios": ["AudioInicial", "AudioIVR"],
        "campos": ["ColaDestino", "WPDesde", "WPDestino"],
        "remarcar": [1, 2, 4, 5],
    },
    "predictivo": {
        "etiqueta": "Predictivo (directo a la skill, sin audio)",
        "tipo_estaq": "Predictivo",
        "audios": [],
        "campos": ["ColaDestino"],
        "remarcar": [1, 2, 4, 5],
        "nombres": {"ColaDestino": "la skill"},
    },
}

# Obligatorios para cualquier tipo de marcado.
CAMPOS_OBLIGATORIOS_IVR = ["Nombre", "DiaInicio", "DiaFinal", "HoraInicio"]

NOMBRES_CAMPOS = {
    "Nombre": "el nombre",
    "DiaInicio": "el día de inicio",
    "DiaFinal": "el día final",
    "HoraInicio": "la hora de inicio",
    "AudioInicial": "el audio a reproducir",
    "AudioIVR": "el audio IVR (marca 1...)",
    "ColaDestino": "la cola destino",
    "WPDesde": "el celular de WhatsApp",
    "WPDestino": "la plantilla de WhatsApp",
}


class EstaqError(Exception):
    pass


def preparar_campos_tipo(tipo_marcado: str, campos: dict, audios: dict) -> dict:
    """
    Aplica el tipo de marcado: pone el Tipo de EstaQ y los campos fijos, y
    revisa que estén los audios y campos obligatorios de ese tipo.
    Los campos de cola/WhatsApp que el tipo no usa se envían vacíos.
    """
    tipo = TIPOS_MARCADO.get(tipo_marcado)
    if not tipo:
        raise EstaqError(f"Tipo de marcado no válido: {tipo_marcado!r}.")
    datos = {**campos, **CAMPOS_FIJOS_IVR, "Tipo": tipo["tipo_estaq"]}
    for campo in ("ColaDestino", "WPDesde", "WPDestino"):
        if campo not in tipo["campos"]:
            datos[campo] = ""
    if not tipo["remarcar"]:
        # Audio no remarca estados: los EstadoRemarcar no se envían.
        for campo in CHECKBOXES_CAMPANA:
            datos[campo] = ""
    faltan = [c for c in CAMPOS_OBLIGATORIOS_IVR if not str(datos.get(c) or "").strip()]
    faltan += [c for c in tipo["audios"] if not audios.get(c)]
    faltan += [c for c in tipo["campos"] if not str(datos.get(c) or "").strip()]
    if faltan:
        nombres = {**NOMBRES_CAMPOS, **tipo.get("nombres", {})}
        raise EstaqError(f"{tipo['etiqueta']}: falta {', '.join(nombres.get(c, c) for c in faltan)}.")
    return datos


def get_estaq_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            cfg = json.load(fh).get("estaq", {}) or {}
    except Exception:
        cfg = {}
    return {
        "base_url": (cfg.get("base_url") or "https://estaqueue.udpsa.com").rstrip("/"),
        "usuario": os.environ.get("ESTAQ_USER") or cfg.get("usuario", ""),
        "clave": os.environ.get("ESTAQ_PASS") or cfg.get("clave", ""),
        "codigo_2fa": os.environ.get("ESTAQ_2FA") or cfg.get("codigo_2fa", ""),
    }


def armar_nombre_campana(nombre_usuario: str, fecha, existentes=()) -> str:
    """
    Nombre final de la campaña: mayúsculas, sin espacios dobles y con " - DD MES"
    al final (fecha = día de inicio, date o "AAAA-MM-DD"). Si el usuario ya puso
    esa fecha no se repite. Si el nombre ya está en `existentes` (nombres de
    EstaQ), agrega " 2", " 3"... antes de la fecha.
    """
    if isinstance(fecha, str):
        fecha = datetime.strptime(fecha[:10], "%Y-%m-%d").date()
    sufijo = f" - {fecha.day:02d} {MESES_ABREV[fecha.month - 1]}"
    base = normalizar_nombre(nombre_usuario)
    if not base:
        raise EstaqError("El nombre de la campaña es obligatorio.")
    # Quitar la fecha si el usuario ya la escribió (con o sin espacios alrededor del guion).
    base = re.sub(r"\s*-\s*%02d\s+%s$" % (fecha.day, MESES_ABREV[fecha.month - 1]), "", base).strip()
    usados = {normalizar_nombre(n) for n in existentes}
    nombre, n = f"{base}{sufijo}", 2
    while nombre in usados:
        nombre, n = f"{base} {n}{sufijo}", n + 1
    if len(nombre) > MAX_NOMBRE_CAMPANA:
        raise EstaqError(f"El nombre '{nombre}' tiene {len(nombre)} caracteres: "
                         f"EstaQ guarda máximo {MAX_NOMBRE_CAMPANA}. Acórtalo.")
    return nombre


def normalizar_nombre(nombre: str) -> str:
    """Nombre de campaña para comparar: sin espacios repetidos ni a los lados, en mayúsculas."""
    return re.sub(r"\s+", " ", nombre or "").strip().upper()


def _texto_plano(fragmento: str) -> str:
    sin_tags = re.sub(r"<[^>]+>", " ", fragmento)
    return re.sub(r"\s+", " ", html.unescape(sin_tags)).strip()


def _opciones_select(pagina: str, nombre: str) -> list:
    """[(valor, etiqueta)] de un <select name=nombre>, sin la opción vacía."""
    m = re.search(r"<select[^>]*name=['\"]?%s['\"]?[^>]*>(.*?)</select>" % re.escape(nombre), pagina, re.S | re.I)
    if not m:
        return []
    opciones = re.findall(r"<option[^>]*value=['\"]?([^'\">]*)['\"]?[^>]*>(.*?)</option>", m.group(1), re.S | re.I)
    return [(v.strip(), _texto_plano(t)) for v, t in opciones if v.strip()]


class EstaqClient:
    def __init__(self, config: dict = None):
        self.config = config or get_estaq_config()
        self.base = self.config["base_url"]
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Mozilla/5.0"
        self.logged_in = False

    def _url(self, pagina: str) -> str:
        return f"{self.base}/{pagina}"

    # ------------------------------------------------------------------ login
    def login(self):
        if not self.config["usuario"] or not self.config["clave"]:
            raise EstaqError("Faltan usuario/clave de EstaQ en config.json (sección 'estaq').")
        self.session.get(self._url("Login.php"), timeout=30)  # PHPSESSID inicial
        datos = {
            "username": self.config["usuario"],
            "psPassword": self.config["clave"],
            "2FA": self.config["codigo_2fa"],
            "psRefer": "",
        }
        r = self.session.post(self._url("LoginAction.php"), data=datos,
                              headers={"Referer": self._url("Login.php")}, timeout=30)
        if r.url.endswith("/Login.php") or 'type="password"' in r.text:
            raise EstaqError("Login en EstaQ fallido. Revisa usuario, clave o código 2FA.")
        self.logged_in = True
        logger.info("EstaQ: login OK como %s", self.config["usuario"])

    def _asegurar_login(self):
        if not self.logged_in:
            self.login()

    # ------------------------------------------------- listas del formulario
    def opciones_formulario(self) -> dict:
        """
        Opciones actuales de los <select> de Campanna_Nueva.php que usa el IVR:
        {"ColaDestino": [(valor, etiqueta), ...], "WPDesde": [...]}. Sin la opción vacía.
        ColaDestino es la cola de doble/triple vía y la skill del Predictivo.
        """
        self._asegurar_login()
        r = self.session.get(self._url("Campanna_Nueva.php"), timeout=60)
        return {nombre: _opciones_select(r.text, nombre) for nombre in ("ColaDestino", "WPDesde")}

    def plantillas_whatsapp(self, celular: str) -> list:
        """Plantillas de WhatsApp de un celular (lo mismo que pide la página al elegir el celular)."""
        self._asegurar_login()
        r = self.session.post(self._url("Campanna_Nueva.php"), data={"celularWP": str(celular)},
                              headers={"X-Requested-With": "XMLHttpRequest",
                                       "Referer": self._url("Campanna_Nueva.php")}, timeout=60)
        opciones = re.findall(r"<option[^>]*value=['\"]?([^'\">]*)['\"]?[^>]*>(.*?)</option>", r.text, re.S | re.I)
        return [(v.strip(), _texto_plano(t)) for v, t in opciones if v.strip()]

    # -------------------------------------------------------------- campañas
    def listado_campanas(self, desde: str = None, hasta: str = None) -> list:
        """
        [(id, nombre)] del listado de EstaQ. Por defecto EstaQ solo muestra las
        campañas de hoy: con desde/hasta (AAAA-MM-DD) se filtra por esas fechas.
        """
        self._asegurar_login()
        r = self.session.get(self._url("Campanna_Listado.php"), timeout=90)
        if desde:
            csrf = re.search(r"name=['\"]csrf_token['\"][^>]*value=['\"]([^'\"]+)", r.text)
            r = self.session.post(self._url("Campanna_Listado.php"), timeout=120,
                                  headers={"Referer": self._url("Campanna_Listado.php")},
                                  data={"csrf_token": csrf.group(1) if csrf else "", "Todos": "1",
                                        "FechaInicial": desde, "FechaFinal": hasta or desde,
                                        "EstadoFiltro": ""})
        campanas = []
        for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S | re.I):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S | re.I)
            # Del texto visible: el HTML trae colores como "#333".
            id_campana = re.search(r"#(\d+)", _texto_plano(tds[0])) if tds else None
            if id_campana and len(tds) > 1:
                campanas.append((id_campana.group(1), _texto_plano(tds[1])))
        return campanas

    def buscar_campanas(self, nombre: str, desde: str = None, hasta: str = None) -> list:
        """IDs de las campañas llamadas `nombre` (sin importar mayúsculas ni espacios repetidos)."""
        buscado = normalizar_nombre(nombre)
        return [i for i, n in self.listado_campanas(desde, hasta) if normalizar_nombre(n) == buscado]

    def nombres_campanas(self, desde: str, hasta: str = None) -> set:
        """Nombres de las campañas de hoy y de las fechas dadas (para no repetir nombre)."""
        return ({n for _, n in self.listado_campanas()} |
                {n for _, n in self.listado_campanas(desde, hasta)})

    def crear_campana(self, campos: dict, audios: dict = None) -> str:
        """
        Crea la campaña y devuelve su ID.
        campos: valores del formulario (se completan con CAMPOS_CAMPANA_DEFAULT).
        audios: {"AudioInicial": (nombre_archivo, bytes), ...}
        """
        self._asegurar_login()
        datos = {**CAMPOS_CAMPANA_DEFAULT, **{k: v for k, v in campos.items() if v is not None}}
        nombre = re.sub(r"\s+", " ", datos.get("Nombre") or "").strip()
        datos["Nombre"] = nombre
        if not nombre:
            raise EstaqError("El nombre de la campaña es obligatorio.")
        if len(nombre) > MAX_NOMBRE_CAMPANA:
            raise EstaqError(f"El nombre tiene {len(nombre)} caracteres: EstaQ lo corta en {MAX_NOMBRE_CAMPANA}.")
        desde = datos.get("DiaInicio") or None
        hasta = datos.get("DiaFinal") or desde
        if self.buscar_campanas(nombre) or (desde and self.buscar_campanas(nombre, desde, hasta)):
            raise EstaqError(f"Ya existe una campaña llamada '{nombre}' en EstaQ.")

        audios = audios or {}
        # Como en el formulario web, un checkbox sin marcar no se envía.
        partes = [(k, (None, "on" if k in CHECKBOXES_CAMPANA else str(v)))
                  for k, v in datos.items()
                  if k not in CHECKBOXES_CAMPANA or v]
        for campo in CAMPOS_AUDIO:
            if campo in audios and audios[campo]:
                nombre_archivo, contenido = audios[campo]
                partes.append((campo, (nombre_archivo, contenido, "audio/wav")))
            else:
                partes.append((campo, ("", b"", "application/octet-stream")))

        r = self.session.post(self._url("Campanna_Nueva.php"), files=partes,
                              headers={"Referer": self._url("Campanna_Nueva.php")}, timeout=180)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al crear la campaña.")

        ids = self.buscar_campanas(nombre, desde, hasta) if desde else self.buscar_campanas(nombre)
        if not ids:
            mensaje = self._mensaje_respuesta(r.text)
            raise EstaqError("EstaQ no devolvió error, pero la campaña no aparece en el listado"
                             + (f". Respuesta de EstaQ: {mensaje}" if mensaje else
                                ". Revisa en EstaQ antes de volver a intentar, puede haberse creado."))
        campana_id = max(ids, key=int)
        logger.info("EstaQ: campaña '%s' creada con ID %s", nombre, campana_id)
        return campana_id

    # --------------------------------------------------------------- cargue
    def subir_registros(self, campana_id: str, filas: list, destinos: list, separador: str = ";") -> dict:
        """
        Sube registros a una campaña.
        filas: lista de listas; la posición 0 es el ID numérico y las demás se
               asignan en orden a `destinos` (valores de DESTINOS_CSV).
        """
        self._asegurar_login()
        if not filas:
            raise EstaqError("No hay registros para cargar.")
        if len(destinos) + 1 > MAX_COLUMNAS_CSV:
            raise EstaqError(f"EstaQ admite máximo {MAX_COLUMNAS_CSV} columnas.")
        invalidos = [d for d in destinos if d not in DESTINOS_CSV]
        if invalidos:
            raise EstaqError(f"Destinos de columna no válidos: {invalidos}")

        def limpiar(valor):
            s = "" if valor is None else str(valor)
            return re.sub(r"[\r\n]+", " ", s).replace(separador, " ").strip()

        buffer = io.StringIO()
        for fila in filas:
            buffer.write(separador.join(limpiar(v) for v in fila) + "\n")
        contenido = buffer.getvalue().encode("utf-8")

        datos = {"MAX_FILE_SIZE": "20000000", "campanna": str(campana_id),
                 "separador": separador, "Envio": "SUBIR ARCHIVO"}
        # campo0 es la columna 2 del CSV (la columna 1 es el ID).
        for i in range(MAX_COLUMNAS_CSV):
            datos[f"campo{i}"] = destinos[i] if i < len(destinos) else "Seleccione"

        pagina = f"Campanna_SubirCSV.php?Campanna={campana_id}"
        r = self.session.post(self._url("Campanna_SubirCSV.php"), data=datos,
                              files={"userfile": (f"campana_{campana_id}.csv", contenido, "text/csv")},
                              headers={"Referer": self._url(pagina)}, timeout=300)
        if r.status_code != 200:
            raise EstaqError(f"EstaQ respondió {r.status_code} al subir el archivo.")
        mensaje = self._mensaje_respuesta(r.text)
        logger.info("EstaQ: cargue campaña %s, %s filas. Respuesta: %s", campana_id, len(filas), mensaje)
        return {"enviados": len(filas), "mensaje": mensaje}

    def total_registros(self, campana_id: str):
        """Total de registros que muestra el resumen de la campaña, o None si no se puede leer."""
        self._asegurar_login()
        r = self.session.get(self._url(f"Campanna_Telefonos_Modal.php?Modal=1&Campanna={campana_id}&Registro=1"),
                             timeout=60)
        m = re.search(r"Total registros\s*(\d[\d.,]*)", _texto_plano(r.text))
        return int(re.sub(r"\D", "", m.group(1))) if m else None

    @staticmethod
    def _mensaje_respuesta(texto: str) -> str:
        """Extrae alertas o mensajes visibles de la página devuelta por EstaQ."""
        alertas = re.findall(r"<div[^>]*class=['\"][^'\"]*alert[^'\"]*['\"][^>]*>(.*?)</div>", texto, re.S | re.I)
        alertas += re.findall(r"alert\(['\"](.*?)['\"]\)", texto)
        mensajes = [_texto_plano(a) for a in alertas if _texto_plano(a)]
        return " | ".join(mensajes)[:500]


def telefono_estaq(valor) -> str:
    """Solo dígitos y sin el indicativo 57 (EstaQ marca el número de 10 dígitos)."""
    t = re.sub(r"\D", "", "" if valor is None else str(valor))
    if t.startswith("57") and len(t) == 12:
        t = t[2:]
    return t


def construir_filas_estaq(registros: list, mapeo: dict, exigir_contacto: bool = True) -> tuple:
    """
    Convierte filas de BigQuery (o de un Excel) al formato de cargue de EstaQ.
    mapeo: {"Telefono 1": "tel1", "Nombre del Cliente": "Name", ...} (destino -> columna de la base)
           "Info 1" siempre se llena con Contacto__c, aunque el mapeo diga otra cosa.
    exigir_contacto=False (bases de Excel): si no viene Contacto__c, "Info 1"
           queda como diga el mapeo y ese cargue no tendrá positivos.
    El código del cliente (columna 1) siempre es un consecutivo 1..N y los
    teléfonos van sin el indicativo 57.
    Devuelve (filas, destinos).
    """
    if not registros:
        raise EstaqError("No hay registros para cargar.")
    if COLUMNA_CONTACTO in registros[0]:
        mapeo = {**mapeo, DESTINO_CONTACTO: COLUMNA_CONTACTO}
    elif exigir_contacto:
        raise EstaqError(f"La consulta debe traer la columna {COLUMNA_CONTACTO}: "
                         f"sin ella no se pueden sacar los positivos del IVR.")
    destinos = [d for d in DESTINOS_CSV if mapeo.get(d)]
    if "Telefono 1" not in destinos:
        raise EstaqError("Debes asignar la columna de 'Telefono 1'.")

    filas = []
    for i, row in enumerate(registros, start=1):
        fila = [str(i)]
        for destino in destinos:
            valor = row.get(mapeo[destino])
            if destino.startswith("Telefono"):
                valor = telefono_estaq(valor)
            fila.append("" if valor is None or str(valor) in ("nan", "None", "NaT") else valor)
        filas.append(fila)
    return filas, destinos
