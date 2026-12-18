"""
puente_ivr.py — Puente en vivo: positivos del IVR → campaña predeterminada de EstaQ (bcrodriguez 22/11/2026).

Los positivos del IVR llegan a BigQuery (SalesForce.Campanas_Marcador) unos 26–30 minutos después
de la llamada. El puente no espera: cada N minutos (3 por defecto) lee los registros de las
campañas IVR de origen directo de EstaQ («Ver Teléfonos»; desde el 04/12/2026 con la API
Solati_MarcadorEstadoTelefonos, sin la sesión web: estaq_api.telefonos), toma los que quedaron en
un estado positivo y los agrega con la API Solati_MarcadorAdd a una campaña destino ya creada
(normalmente un Predictivo con asesores), sin crear campañas nuevas.

Reglas:
  - Positivo = la columna «Estado» del registro está en la lista del puente (por defecto
    "Efectiva Audio 1" y "Cola Opcion (Marco 1)": escuchó el audio o marcó 1 y no lo tomó un
    asesor). Se compara sin tildes, sin mayúsculas y sin espacios dobles. La API trae el estado
    como código (93, 92…): estaq_api.ESTADOS_TELEFONO lo pasa al mismo texto, y sin destino por
    operación la API trae solo los registros de esos códigos.
  - No contestados (RESULTADOS_AL_TERMINAR: buzón, no contestó, ocupado…, bcrodriguez 04/12/2026):
    solo pasan cuando la campaña de origen terminó (campana_terminada, con estaq_api.estado_campana);
    mientras siga marcando, EstaQ los vuelve a llamar en sus vueltas.
  - Un cliente (Info 1 = Contacto__c; sin él, el teléfono) va UNA vez por día y por puente.
  - Los señuelos (Info 1 = SENUELO) nunca pasan.
  - Campañas de origen: IDs fijos y/o las campañas de hoy cuyo nombre contiene un texto (para las
    programaciones que crean su campaña cada día con otro ID).
  - La campaña destino amanece pausada: después de enviarle registros, si el listado de la API
    dice «Pausada» (situacion_destino) se reanuda con el enlace de la página de EstaQ
    (estado_destino; bcrodriguez 23/11/2026): la API no reanuda campañas.
  - Destino por operación (bcrodriguez 25/11/2026: «un IVR con clientes de diferentes
    operaciones; si es de Avalogic va para la campaña de Avalogic»): el puente puede tener rutas
    [{clave, campana}] donde clave es un operador (AVALOGIC, QNT_RBK_2…) o una operación de
    En vivo (MANTENIMIENTO, SATELITES…). Cada positivo va a la campaña de su operador; si no hay,
    a la de su operación; si tampoco, a la campaña destino general («los demás»); sin ninguna,
    no se envía (se cuenta como «sin campaña»). El operador sale del intradía (puente_ivr_web).

Fuente «consulta generadora» (jtortiz 30/11/2026: «que desde la misma consulta me traiga a las
personas que no se han marcado y se agreguen a la campaña… que vaya agregando los nuevos datos de
los terceros»): en vez de campañas IVR de origen, cada vuelta corre una consulta de BigQuery
(normalmente la misma con la que se cargó la campaña destino) con los filtros de Enviar (tutelas,
lista negra, teléfonos inválidos, duplicados) y agrega solo a quien todavía no está en la campaña
destino: ni en su «Ver Teléfonos» de EstaQ, ni en el cargue de Omnic, ni enviado antes por el puente.
BigQuery cobra por corrida, por eso esta fuente va cada 5 minutos o más.

Sin Flask, base de datos ni red: el job (puente_ivr_web.py) le pasa los registros ya leídos.
"""
import hashlib
import json
import re
import unicodedata
from datetime import date, datetime, time

# Escuchó el audio o marcó 1 sin que lo tomara un asesor: son los que el predictivo debe llamar.
# "Predictivo - Contesto Agente" / "Ingreso Cola" ya hablaron (o están hablando) con un asesor.
RESULTADOS_DEFECTO = ["Efectiva Audio 1", "Cola Opcion (Marco 1)"]
# Lo que se puede marcar en la pantalla (positivos IVR de dashboard_marcador).
RESULTADOS_OPCIONES = ["Efectiva Audio 1", "Cola Opcion (Marco 1)", "Envia WhatsApp", "Ingreso Cola",
                       "Predictivo - Contesto Agente", "Contestada sin Procesar"]
# "Contestada sin Procesar" contestó pero no marcó nada: solo es positivo en audio mudo (el audio
# no pide marcar), por eso no va por defecto.
# Los que NO contestaron (bcrodriguez 04/12/2026, Flujos: «lo negativo pasa a un mudo»): EstaQ los
# vuelve a marcar mientras la campaña tenga vueltas, así que solo pasan cuando la campaña de origen
# TERMINÓ (estado «Terminada» o «Terminada por fecha» en la API): pasarlos antes los marcaría en dos
# campañas a la vez. El 04/12/2026 la 181127 (audio mudo, 2.266 registros, 4 vueltas) terminó a las
# 11:15 con 1.286 en buzón y 369 sin contestar. «Desconectado» no está: ese número ya no se marca.
RESULTADOS_AL_TERMINAR = ["Maquina Contestadora", "Marcado, no contestado", "Ocupado", "Remarcar", "No Marcado",
                          "Pendiente Marcar Telefono 2", "Pendiente Marcar Telefono 3"]
ESTADOS_CAMPANA_TERMINADA = ("Terminada", "Terminada por fecha")
# Con más códigos que estos, una sola lectura de toda la campaña (la API hace una consulta por código).
MAX_CODIGOS_POR_LECTURA = 3
CADA_MINUTOS_OPCIONES = (2, 3, 4, 5, 10, 15)
CADA_MINUTOS_DEFECTO = 3
MAX_POR_VUELTA_DEFECTO = 500
LOTE_API = 50          # registros por llamada a Solati_MarcadorAdd
SENUELO = "SENUELO"
# Operaciones de En vivo (= ivr_validacion.ORDEN_OPERACION, informe_marcador.operacion).
OPERACIONES = ["DIGITAL", "RBK", "JURIDICO", "RECAUDO", "MANTENIMIENTO", "SATELITES", "OTROS"]
LOS_DEMAS = "los demás"
MAX_RUTAS = 40

FUENTE_IVR = "ivr"            # positivos de campañas IVR de origen (EstaQ)
FUENTE_CONSULTA = "consulta"  # lo que trae una consulta de BigQuery y no está en la destino
FUENTES = (FUENTE_IVR, FUENTE_CONSULTA)
# Cada corrida de la consulta se cobra en BigQuery (la de terceros lee ~1 GB): no cada 2-3 min.
CADA_MINUTOS_CONSULTA_OPCIONES = (5, 10, 15, 20, 30, 60)
CADA_MINUTOS_CONSULTA_DEFECTO = 10
ESTADO_CONSULTA = "consulta"   # «estado» que queda en PuenteIvrEnviado para esta fuente
COLUMNAS_NOMBRE = ("Nombre del Cliente", "NombreCliente", "Nombre_Cliente", "Nombre", "Name")
COLUMNAS_OPERADOR = ("Operado_Por__c", "Operado_Por", "OperadoPor")


def fuente_de(valor) -> str:
    return FUENTE_CONSULTA if str(valor or "").strip().lower() == FUENTE_CONSULTA else FUENTE_IVR


def cada_opciones(fuente) -> tuple:
    return CADA_MINUTOS_CONSULTA_OPCIONES if fuente_de(fuente) == FUENTE_CONSULTA else CADA_MINUTOS_OPCIONES


def normalizar(texto) -> str:
    """Sin tildes, minúsculas, sin espacios dobles: 'Cola Opción  (Marco 1)' = 'cola opcion (marco 1)'."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def tel10(valor) -> str:
    """Últimos 10 dígitos si es un celular (3…) o fijo (60…); si no, ''."""
    d = re.sub(r"\D", "", str(valor or ""))[-10:]
    return d if re.fullmatch(r"3\d{9}|60\d{8}", d) else ""


def _campo(registro: dict, *nombres) -> str:
    """Primer campo con valor entre varios nombres posibles (EstaQ cambia tildes y espacios)."""
    por_norma = {normalizar(k): v for k, v in (registro or {}).items()}
    for n in nombres:
        v = por_norma.get(normalizar(n))
        if v not in (None, ""):
            return str(v).strip()
    return ""


def clave_cliente(contacto: str, telefono: str) -> str:
    """Clave para no repetir en el día: hash del Contacto__c (o del teléfono), nunca el dato."""
    base = f"c:{contacto}" if contacto else f"t:{telefono}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def es_positivo(estado, resultados) -> bool:
    lista = {normalizar(r) for r in (resultados or RESULTADOS_DEFECTO) if normalizar(r)}
    return normalizar(estado) in lista


def es_al_terminar(resultado) -> bool:
    """¿Es un resultado de no contestados (solo pasa cuando la campaña de origen terminó)?"""
    return normalizar(resultado) in {normalizar(r) for r in RESULTADOS_AL_TERMINAR}


def campana_terminada(estado_texto) -> bool:
    """Estado de la campaña (estaq_api.estado_campana / listado: «Terminada», «Pausada»…) → ¿ya terminó?"""
    return normalizar(estado_texto) in {normalizar(e) for e in ESTADOS_CAMPANA_TERMINADA}


def resultados_de_campana(resultados, terminada: bool) -> list:
    """Los resultados que se leen de una campaña de origen: los de no contestados solo si ya terminó."""
    return [r for r in (resultados or []) if terminada or not es_al_terminar(r)]


def positivos_de_registros(registros, resultados, campana_id="") -> list:
    """
    [{contacto, telefono, nombre, estado, campana, clave}] de los registros de una campaña
    (EstaqClient.registros_campana) que están en un estado positivo. Sin teléfono marcable o
    señuelo = fuera. Un cliente repetido en la misma lista sale una vez.
    """
    salida, vistos = [], set()
    for r in registros or []:
        estado = _campo(r, "Estado")
        if not es_positivo(estado, resultados):
            continue
        contacto = _campo(r, "Info 1", "Info1")
        if contacto.upper() == SENUELO:
            continue
        telefono = tel10(_campo(r, "Teléfono", "Telefono", "Teléfono 1", "Telefono1"))
        if not telefono:
            continue
        clave = clave_cliente(contacto, telefono)
        if clave in vistos:
            continue
        vistos.add(clave)
        salida.append({"contacto": contacto, "telefono": telefono,
                       "nombre": _campo(r, "NombreCliente", "Nombre Cliente", "Nombre"),
                       "estado": estado, "campana": str(campana_id), "clave": clave})
    return salida


def en_destino(registros_estaq, cargados=()) -> dict:
    """
    Quiénes ya están en la campaña destino: {"contactos": set, "telefonos": set} con los registros de
    su «Ver Teléfonos» (estaq_api.telefonos: también sus teléfonos 2 a 4) más lo que Omnic le cargó
    (cargados = [(contacto_id, telefono)] de IvrCargueRegistro).
    """
    contactos, telefonos = set(), set()
    for r in registros_estaq or []:
        c = _campo(r, "Info 1", "Info1")
        if c and c.upper() != SENUELO:
            contactos.add(c)
        for t in (_campo(r, "Teléfono", "Telefono", "Teléfono 1", "Telefono1"),
                  _campo(r, "Telefono 2", "Telefono2"), _campo(r, "Telefono 3", "Telefono3"),
                  _campo(r, "Telefono 4", "Telefono4")):
            if tel10(t):
                telefonos.add(tel10(t))
    for c, t in cargados or []:
        if str(c or "").strip():
            contactos.add(str(c).strip())
        if tel10(t):
            telefonos.add(tel10(t))
    return {"contactos": contactos, "telefonos": telefonos}


def nuevos_de_consulta(registros, telefono_col, destino) -> tuple:
    """
    Filas de la consulta (ya filtradas por ivr_validacion.filtrar_registros_ivr: tutelas, lista negra,
    inválidos, duplicados) que todavía no están en la campaña destino (en_destino), por Contacto__c
    o por teléfono. Devuelve ([{contacto, telefono, nombre, estado, campana, clave}], cuántos ya estaban).
    """
    contactos = (destino or {}).get("contactos") or set()
    telefonos = (destino or {}).get("telefonos") or set()
    salida, vistos, ya = [], set(), 0
    for r in registros or []:
        telefono = tel10(r.get(telefono_col))
        if not telefono:
            continue
        contacto = _campo(r, "Contacto__c")
        if contacto.upper() == SENUELO:
            continue
        if (contacto and contacto in contactos) or telefono in telefonos:
            ya += 1
            continue
        clave = clave_cliente(contacto, telefono)
        if clave in vistos:
            continue
        vistos.add(clave)
        x = {"contacto": contacto, "telefono": telefono, "nombre": _campo(r, *COLUMNAS_NOMBRE),
             "estado": ESTADO_CONSULTA, "campana": ESTADO_CONSULTA, "clave": clave}
        # Destino por operación: si la consulta ya trae el operador, no hay que buscarlo en el intradía.
        operador = clave_ruta(_campo(r, *COLUMNAS_OPERADOR))
        if operador:
            x["operador"] = operador
        tel2 = tel10(_campo(r, "tel2", "Telefono 2", "telefono2"))   # ya revisado por filtrar_registros_ivr
        if tel2 and tel2 != telefono:
            x["telefono2"] = tel2
        salida.append(x)
    return salida, ya


def quitar_enviados(positivos, enviados) -> tuple:
    """(nuevos, cuántos ya se habían enviado hoy). enviados: set de claves de hoy."""
    nuevos = [p for p in positivos if p["clave"] not in enviados]
    return nuevos, len(positivos) - len(nuevos)


def ids_de_texto(texto) -> list:
    """'181234, 181235 #181236' → ['181234', '181235', '181236'] (sin repetir, en orden)."""
    salida = []
    for x in re.findall(r"\d{3,}", str(texto or "")):
        if x not in salida:
            salida.append(x)
    return salida


def campanas_origen(ids_texto, nombre_contiene, listado_hoy, destino="") -> list:
    """
    IDs de las campañas de origen: los fijos más las campañas del listado de hoy
    ([(id, nombre)], EstaqClient.listado_campanas) cuyo nombre contiene el texto. Nunca una
    campaña destino (destino: un ID o la lista de todos los destinos del puente).
    """
    ids = ids_de_texto(ids_texto)
    texto = normalizar(nombre_contiene)
    if texto:
        for cid, nombre in listado_hoy or []:
            if texto in normalizar(nombre) and str(cid) not in ids:
                ids.append(str(cid))
    excluir = {str(d or "").strip() for d in ([destino] if isinstance(destino, str) else (destino or []))}
    return [i for i in ids if i not in excluir]


# ─── destino por operación ───────────────────────────────────────────────────

def clave_ruta(texto) -> str:
    """'  avalogic ' → 'AVALOGIC'; 'Mantenimiento' → 'MANTENIMIENTO' (como Operado_Por__c)."""
    return re.sub(r"\s+", " ", str(texto or "")).strip().upper()


def leer_rutas(valor) -> list:
    """
    [{"clave", "campana"}] desde lo guardado (JSON) o lo que manda el formulario (lista).
    Filas sin clave ni campaña se descartan; la campaña es el primer ID del texto.
    """
    if isinstance(valor, str):
        try:
            valor = json.loads(valor or "[]")
        except ValueError:
            valor = []
    rutas = []
    for r in valor if isinstance(valor, list) else []:
        if not isinstance(r, dict):
            continue
        clave = clave_ruta(r.get("clave"))
        campana = (ids_de_texto(r.get("campana")) or [""])[0]
        if clave or campana:
            rutas.append({"clave": clave, "campana": campana})
    return rutas


def destinos_del_puente(rutas, defecto) -> list:
    """Todas las campañas destino del puente (rutas + la general), sin repetir, en orden."""
    salida = []
    for c in [r.get("campana") for r in rutas or []] + [str(defecto or "").strip()]:
        if c and c not in salida:
            salida.append(c)
    return salida


def destino_de(operador, rutas, defecto, operacion_de) -> tuple:
    """
    (campaña, por qué) de un cliente según su operador (Operado_Por__c del intradía):
    la ruta de su operador; si no hay, la de su operación (operacion_de = informe_marcador.operacion);
    si tampoco, la campaña general (LOS_DEMAS). ("", "") = no tiene a dónde ir.
    Un cliente sin operador conocido solo va a la general.
    """
    por_clave = {r["clave"]: r["campana"] for r in rutas or [] if r.get("clave") and r.get("campana")}
    op = clave_ruta(operador)
    if op:
        if op in por_clave:
            return por_clave[op], op
        operacion = clave_ruta(operacion_de(op))
        if operacion in por_clave:
            return por_clave[operacion], operacion
    defecto = str(defecto or "").strip()
    return (defecto, LOS_DEMAS) if defecto else ("", "")


def repartir(positivos, operadores, rutas, defecto, operacion_de) -> tuple:
    """
    ([(positivo, campaña)] en el mismo orden, cuántos no tienen campaña). operadores =
    {Contacto__c: Operado_Por__c}. Sin rutas todos van a la general (como antes).
    """
    asignados, sin = [], 0
    for p in positivos:
        if rutas:
            campana, _ = destino_de(operadores.get(p.get("contacto")) or "", rutas, defecto, operacion_de)
        else:
            campana = str(defecto or "").strip()
        if campana:
            asignados.append((p, campana))
        else:
            sin += 1
    return asignados, sin


def contactos_de_registros(registros) -> list:
    """Contacto__c (Info 1) de los registros de una campaña, sin señuelos ni vacíos."""
    salida = set()
    for r in registros or []:
        c = _campo(r, "Info 1", "Info1")
        if c and c.upper() != SENUELO:
            salida.add(c)
    return sorted(salida)


def texto_rutas(rutas, defecto) -> str:
    """'AVALOGIC → 181240 · MANTENIMIENTO → 181234 · los demás → 181200'."""
    partes = [f"{r['clave']} → {r['campana']}" for r in rutas or [] if r.get("clave") and r.get("campana")]
    if str(defecto or "").strip():
        partes.append(f"{LOS_DEMAS} → {str(defecto).strip()}" if partes else f"campaña {str(defecto).strip()}")
    return " · ".join(partes)


def armar_data(positivos, consecutivo_inicial: int = 1, oblig: str = "OMNIC_PUENTE") -> list:
    """
    Registros para el campo "data" de Solati_MarcadorAdd (mismo formato que el nodo [66] de los
    flujos Wolkvox 61171/61174): id consecutivo, telefono1 de 10 dígitos, nombre = Contacto__c
    (el flujo pone ahí el id del cliente), consdirec = nombre del cliente.
    """
    data = []
    for i, p in enumerate(positivos):
        fila = {"id": str(consecutivo_inicial + i), "telefono1": p["telefono"],
                "nombre": p["contacto"] or p["telefono"], "consdirec": p.get("nombre") or "",
                "token_url_adminfo": p["contacto"] or "123", "oblig": oblig}
        if p.get("telefono2"):
            fila["telefono2"] = p["telefono2"]   # flujos: el teléfono 3 del cliente
        data.append(fila)
    return data


def lotes(lista, tamano: int = LOTE_API):
    for i in range(0, len(lista), tamano):
        yield lista[i:i + tamano]


def leer_hora(valor):
    """'07:00' → time(7, 0); vacío o inválido → None."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(valor or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return time(int(m.group(1)), int(m.group(2)))


def motivo_fuera_de_franja(ahora: datetime, hora_inicio, hora_fin):
    """Motivo para no correr por la franja propia del puente (además del horario de contacto)."""
    ini, fin = leer_hora(hora_inicio), leer_hora(hora_fin)
    h = ahora.time().replace(tzinfo=None, second=0, microsecond=0)
    if ini and h < ini:
        return f"El puente empieza a las {ini:%H:%M}."
    if fin and h >= fin:
        return f"El puente termina a las {fin:%H:%M}."
    return None


def situacion_destino(campanas, destino) -> tuple:
    """
    Cómo está la campaña destino en el listado de la API de EstaQ (estaq_api.listado, sin sesión):
      ("pausada", campaña)   hay que reanudarla (eso sí necesita la página: la API no reanuda);
      ("marcando", campaña)  en ejecución;
      ("otro", campaña)      Programada, Terminada, Terminada por fecha…: el puente no la toca;
      ("no_esta", None)      no aparece en el listado de hoy.
    """
    destino = str(destino or "").strip()
    campana = next((c for c in campanas or [] if str(c.get("id")) == destino), None)
    if campana is None:
        return "no_esta", None
    estado = normalizar(campana.get("estado"))
    if "pausad" in estado:
        return "pausada", campana
    if "ejecucion" in estado:
        return "marcando", campana
    return "otro", campana


def estado_destino(campanas, destino) -> tuple:
    """
    Cómo está la campaña destino en el listado de EstaQ (EstaqClient.campanas_detalle):
      ("reanudar", campaña)  pausada (así amanece) y EstaQ ofrece su enlace para reanudarla;
      ("marcando", campaña)  en ejecución;
      ("otro", campaña)      Programada, Terminada, Terminada por fecha…: el puente no la toca;
      ("no_esta", None)      no aparece en el listado de hoy.
    """
    destino = str(destino or "").strip()
    campana = next((c for c in campanas or [] if str(c.get("id")) == destino), None)
    if campana is None:
        return "no_esta", None
    estado = normalizar(campana.get("estado"))
    acciones = campana.get("acciones") or {}
    if "pausad" in estado:
        # El enlace lleva el estado final (Pausa=N): con título «Pausar» no reanudaría.
        if acciones.get("pausa") and normalizar(acciones.get("pausa_titulo")) != "pausar":
            return "reanudar", campana
        return "otro", campana
    if "ejecucion" in estado:
        return "marcando", campana
    return "otro", campana


def respuesta_ok(status: int, texto: str) -> bool:
    """Error = HTTP distinto de 2xx, un JSON con "status" 0 (así responde EstaQ sus errores, a veces
    con HTTP 200: {"status":1,"id_campa",…,"registros_creados"} es el éxito) o un texto que diga
    error / token / denegado / demasiados intentos. El texto queda guardado para revisarlo."""
    if not 200 <= int(status or 0) < 300:
        return False
    try:
        cuerpo = json.loads(texto or "")
    except ValueError:
        cuerpo = None
    if isinstance(cuerpo, dict) and "status" in cuerpo and str(cuerpo.get("status")).strip() in ("0", "False", "false"):
        return False
    t = normalizar(texto)
    return not any(p in t for p in ("error", "invalid", "token incorrecto", "denegado", "no autorizado", "unauthorized",
                                    "demasiados intentos"))


def validar_puente(datos: dict) -> list:
    """Lista de problemas del formulario (vacía = bien)."""
    faltan = []
    fuente = fuente_de(datos.get("fuente"))
    if not str(datos.get("nombre") or "").strip():
        faltan.append("el nombre del puente")
    # Destino por operación: en las dos fuentes (10/12/2026: los flujos reparten también lo que sale de BigQuery).
    rutas = leer_rutas(datos.get("rutas") or [])
    if not ids_de_texto(datos.get("campana_destino")) and not rutas:
        faltan.append("la campaña destino (ID de EstaQ) o al menos un destino por operación")
    vistas = set()
    for r in rutas:
        if not r["clave"] or not r["campana"]:
            faltan.append("la operación y la campaña (ID) en cada fila de «destino por operación»")
            break
        if r["clave"] in vistas:
            faltan.append(f"una sola campaña para {r['clave']} (está repetido)")
            break
        vistas.add(r["clave"])
    if len(rutas) > MAX_RUTAS:
        faltan.append(f"máximo {MAX_RUTAS} destinos por operación")
    if fuente == FUENTE_CONSULTA:
        if not str(datos.get("consulta_sql") or "").strip():
            faltan.append("la consulta generadora")
    else:
        if not ids_de_texto(datos.get("origen_ids")) and not str(datos.get("origen_nombre") or "").strip():
            faltan.append("las campañas de origen (IDs o texto del nombre)")
    try:
        cada = int(datos.get("cada_minutos") or 0)
    except (TypeError, ValueError):
        cada = 0
    if cada not in cada_opciones(fuente):
        faltan.append(f"cada cuántos minutos ({', '.join(map(str, cada_opciones(fuente)))})")
    if fuente == FUENTE_IVR and not [r for r in (datos.get("resultados") or []) if str(r).strip()]:
        faltan.append("al menos un resultado que cuente como positivo")
    destino = (ids_de_texto(datos.get("campana_destino")) or [""])[0]
    origen = set(ids_de_texto(datos.get("origen_ids")))
    if fuente == FUENTE_IVR and any(d in origen for d in destinos_del_puente(rutas, destino)):
        faltan.append("campañas destino distintas de las de origen")
    for campo, etiqueta in (("hora_inicio", "hora de inicio"), ("hora_fin", "hora de fin")):
        if str(datos.get(campo) or "").strip() and not leer_hora(datos.get(campo)):
            faltan.append(f"la {etiqueta} en formato HH:MM")
    return faltan


def _n(x) -> str:
    return f"{int(x or 0):,}".replace(",", ".")


def nota_sin_terminar(sin_terminar) -> str:
    """Cola del resumen cuando el puente pasa no contestados y alguna campaña de origen sigue marcando."""
    ids = [str(c) for c in sin_terminar or []]
    if not ids:
        return ""
    return (f"; los no contestados pasan cuando termine la campaña {ids[0]}" if len(ids) == 1 else
            f"; los no contestados pasan cuando terminen las campañas {', '.join(ids[:5])}{'…' if len(ids) > 5 else ''}")


def resumen_vuelta(origenes: int, leidos: int, positivos: int, ya: int, enviados: int, errores: int,
                   por_destino: dict = None, sin_campana: int = 0, antes: int = 0) -> str:
    """por_destino = {campaña: enviados} cuando el puente reparte por operación. leidos=None: la API
    trajo solo los registros en estado positivo (no hay un «registros leídos» que mostrar)."""
    texto = (f"{origenes} campaña(s), " + (f"{_n(leidos)} registros leídos, " if leidos is not None else "") +
             f"{_n(positivos)} positivos, "
             f"{_n(ya)} ya enviados hoy, " + (f"{_n(antes)} ya enviados otro día, " if antes else "") +
             f"{_n(enviados)} enviados")
    if por_destino and (len(por_destino) > 1 or sin_campana):
        texto += " (" + ", ".join(f"{_n(n)} a {c}" for c, n in por_destino.items()) + ")"
    texto += f", {_n(errores)} con error" if errores else ""
    return texto + (f", {_n(sin_campana)} sin campaña para su operación (no se envían)" if sin_campana else "")


# Registros que el IVR de origen todavía va a marcar: No Marcado, Pendiente Marcar Teléfono 2 a 4 y
# Remarcar (estaq_api.ESTADOS_TELEFONO). De ahí pueden salir más positivos.
CODIGOS_POR_MARCAR = (0, 96, 97, 98, 126)


def por_marcar(registros) -> int:
    """Cuántos registros de una campaña de origen están por marcar (CODIGOS_POR_MARCAR)."""
    return sum(1 for r in registros or [] if r.get("Estado código") in CODIGOS_POR_MARCAR)


def conteo_vuelta(positivos: int, asignables, enviados_hoy, sin_campana_por: dict, antes: int,
                  registros, por_marcar_n, hora: str, dia: str) -> dict:
    """
    Cuentas de la última vuelta para la tarjeta del puente (jtortiz 11/12/2026: «que me diga cuántos
    envió y cuántos faltan por enviar»):
      positivos   positivos únicos que tiene hoy el origen (enviados o no);
      por_enviar  de los que sí tienen campaña destino, los que aún no se han enviado (salen en la
                  próxima vuelta: los dejó el máximo por vuelta o un error de la API);
      sin_campana los que no tienen campaña para su operación (no se envían) y sin_campana_por
                  {operador: cuántos};
      antes       ya enviados otro día; registros/por_marcar: del origen (None si no se leyó todo).
    asignables = [(positivo, campaña)] antes del máximo por vuelta; enviados_hoy = claves enviadas hoy.
    """
    enviados = set(enviados_hoy or ())
    sin = {str(k or "sin operador"): int(n) for k, n in (sin_campana_por or {}).items() if n}
    return {"dia": dia, "hora": hora, "positivos": int(positivos or 0),
            "por_enviar": sum(1 for x, _ in asignables or [] if x["clave"] not in enviados),
            "sin_campana": sum(sin.values()), "sin_campana_por": dict(sorted(sin.items(), key=lambda kv: -kv[1])[:8]),
            "antes": int(antes or 0), "registros": registros, "por_marcar": por_marcar_n}


def resumen_vuelta_consulta(filas: int, validos: int, en_campana: int, ya: int, enviados: int,
                            errores: int, por_destino: dict = None, sin_campana: int = 0) -> str:
    """por_destino = {campaña: enviados} cuando el puente reparte por operación (como resumen_vuelta)."""
    texto = (f"consulta: {_n(filas)} filas, {_n(validos)} marcables, {_n(en_campana)} ya en la campaña, "
             f"{_n(ya)} ya enviados hoy, {_n(enviados)} nuevos enviados")
    if por_destino and (len(por_destino) > 1 or sin_campana):
        texto += " (" + ", ".join(f"{_n(n)} a {c}" for c, n in por_destino.items()) + ")"
    texto += f", {_n(errores)} con error" if errores else ""
    return texto + (f", {_n(sin_campana)} sin campaña para su operación (no se envían)" if sin_campana else "")


# ─── validador de la consulta generadora (jtortiz 16/12/2026) ────────────────
# «Revisar consulta» (dry run: gratis) y «Probar con datos» (la corre una vez, sin enviar nada) en la
# pantalla del puente. Aquí solo las reglas: qué columnas sirven, avisos del texto y cómo explicar en
# palabras un error de BigQuery.
GB_AVISO_POR_VUELTA = 2.0       # más que esto por vuelta: se avisa (se cobra cada vuelta)
HORAS_CONTACTO = 11             # ~11 h de horario de contacto (las mismas cuentas de Guardar)
TIPOS_NUMERO_DECIMAL = ("FLOAT", "FLOAT64", "NUMERIC", "BIGNUMERIC", "DECIMAL", "BIGDECIMAL")


def vueltas_al_dia(cada_minutos) -> int:
    try:
        cada = int(cada_minutos or 0)
    except (TypeError, ValueError):
        cada = 0
    cada = cada if cada > 0 else CADA_MINUTOS_CONSULTA_DEFECTO
    return max(1, HORAS_CONTACTO * 60 // cada)


def revisar_columnas(columnas, con_rutas=False) -> list:
    """
    Lo que trae la consulta (columnas = [(nombre, tipo)] del esquema del dry run) contra lo que necesita
    el puente. [{"nivel": ok|aviso|error|info, "texto"}]; con algún «error» el puente no sirve.
    """
    from ivr_validacion import COLUMNAS_TELEFONO, detectar_columna_telefono
    columnas = [(str(n), str(t or "").upper()) for n, t in columnas or []]
    nombres = [n for n, _ in columnas]
    tipo = {normalizar(n): t for n, t in columnas}
    items = []

    def item(nivel, texto):
        items.append({"nivel": nivel, "texto": texto})

    vistos, repetidas = set(), []
    for n in nombres:
        if normalizar(n) in vistos and n not in repetidas:
            repetidas.append(n)
        vistos.add(normalizar(n))
    if repetidas:
        item("error", f"Columnas repetidas en el resultado: {', '.join(repetidas)}. Ponle un alias distinto a cada una.")

    usadas = set()
    contacto = next((n for n in nombres if normalizar(n) == "contacto__c"), None)
    if contacto:
        usadas.add(contacto)
        item("ok", f"Trae {contacto}: con él se sabe si el cliente ya está en la campaña destino.")
    else:
        item("error", "Falta la columna Contacto__c (escríbela así o con «AS Contacto__c»): sin ella no se puede "
                      "saber si el cliente ya está en la campaña ni a qué operación pertenece.")

    try:
        tel = detectar_columna_telefono(nombres)
    except ValueError:
        tel = None
    if tel:
        usadas.add(tel)
        if tipo.get(normalizar(tel)) in TIPOS_NUMERO_DECIMAL:
            item("error", f"La columna de teléfono {tel} es {tipo[normalizar(tel)]}: llega como 3001234567.0 y "
                          f"el teléfono queda inválido. Conviértela: CAST(CAST({tel} AS INT64) AS STRING) AS {tel}.")
        else:
            item("ok", f"Teléfono: {tel}.")
    else:
        item("error", "Falta una columna de teléfono. Llámala con uno de estos nombres: "
                      f"{', '.join(COLUMNAS_TELEFONO)} (sin importar mayúsculas).")

    nombre = next((n for n in nombres if normalizar(n) in {normalizar(c) for c in COLUMNAS_NOMBRE}), None)
    if nombre:
        usadas.add(nombre)
        item("ok", f"Nombre del cliente: {nombre}.")
    else:
        item("info", "Sin columna de nombre (opcional): en EstaQ el cliente queda sin nombre.")

    tel2 = next((n for n in nombres if normalizar(n).replace(" ", "").replace("_", "") in ("tel2", "telefono2")), None)
    if tel2:
        usadas.add(tel2)
        item("ok", f"Segundo teléfono: {tel2} (también pasa por tutelas y lista negra).")

    operador = next((n for n in nombres if normalizar(n) in {normalizar(c) for c in COLUMNAS_OPERADOR}), None)
    if operador:
        usadas.add(operador)
    if con_rutas:
        if operador:
            item("ok", f"Destino por operación: el operador sale de {operador} (no hace falta leer el intradía).")
        else:
            item("aviso", "Destino por operación sin columna Operado_Por__c: el operador se busca en el intradía "
                          "(una consulta pequeña más). Si la consulta ya lo tiene, agrégalo al SELECT.")

    otras = [n for n in nombres if n not in usadas]
    if otras:
        item("info", f"No se usan (no llegan a EstaQ): {', '.join(otras[:8])}{'…' if len(otras) > 8 else ''}.")
    return items


def revisar_texto_consulta(sql) -> list:
    """Avisos del texto de la consulta que el dry run no ve (fechas fijas, día en UTC)."""
    texto = str(sql or "")
    sin_comentarios = re.sub(r"--[^\n]*|/\*.*?\*/", " ", texto, flags=re.S)
    items = []
    fechas = sorted(set(re.findall(r"""["'](\d{4}-\d{2}-\d{2})(?:[ T][\d:.]+)?["']""", sin_comentarios)))
    if fechas:
        items.append({"nivel": "info", "texto": f"Fechas fijas: {', '.join(fechas)}. Al cambiar de mes (después "
                                                f"del cierre) hay que actualizarlas a mano."})
    if re.search(r"\bCURRENT_(DATE|DATETIME)\s*\(\s*\)", sin_comentarios, re.I):
        items.append({"nivel": "aviso", "texto": "CURRENT_DATE() / CURRENT_DATETIME() sin zona horaria usan la hora "
                                                 "UTC: desde las 7:00 p. m. ya es «mañana». Usa "
                                                 "CURRENT_DATE('America/Bogota')."})
    if re.search(r"\bSELECT\s+\*", sin_comentarios, re.I):
        items.append({"nivel": "aviso", "texto": "SELECT * lee todas las columnas y cada vuelta cuesta más: "
                                                 "pide solo las que usa el puente."})
    if re.search(r"\bLIMIT\s+\d+", sin_comentarios, re.I):
        items.append({"nivel": "aviso", "texto": "La consulta tiene LIMIT: si quedó de una prueba, quítalo o el "
                                                 "puente solo verá esas filas."})
    return items


_TRADUCCIONES_BQ = (
    (r"Column name ([\w.`:-]+) is ambiguous",
     "La columna {0} está en varias de las tablas: ponle el alias de la tabla (por ejemplo ci.{0})."),
    (r"Unrecognized name: ([\w.`:-]+)",
     "No existe la columna {0} en esas tablas (¿mal escrita o le falta el alias de la tabla?)."),
    (r"Not found: Table ([\w.`:-]+)", "No existe la tabla {0} (o la cuenta de Omnic no tiene acceso)."),
    (r"Not found: Dataset ([\w.`:-]+)", "No existe el conjunto de datos {0}."),
    (r"No matching signature for (?:function|operator) ([\w.`:-]+)",
     "Los tipos no cuadran en {0} (por ejemplo comparar una fecha con un texto o un número)."),
    (r"Could not cast literal \"?([^\"]+?)\"? to type ([\w.`:-]+)", "El valor «{0}» no se puede leer como {1}."),
    (r"Syntax error: (.+?)(?: at \[|$)", "Error de sintaxis: {0}."),
    (r"Duplicate column names in the result are not supported. Found duplicate\(s\): ([\w.`:-]+)",
     "La columna {0} sale dos veces en el resultado: ponle otro alias a una."),
    (r"QUALIFY clause must be used in conjunction with WHERE or GROUP BY or HAVING",
     "QUALIFY necesita un WHERE, GROUP BY o HAVING antes."),
)


def explicar_error_bigquery(mensaje, sql) -> dict:
    """
    Error de BigQuery (o de consulta_segura) en palabras: {"texto", "original", "linea", "columna",
    "fragmento"}. La línea y columna salen de «at [L:C]» y se cuentan sobre la consulta sin espacios
    al inicio (lo mismo que recibe BigQuery). fragmento = la línea con una marca debajo.
    """
    original = re.sub(r"\s+", " ", str(mensaje or "")).strip()
    original = re.sub(r"^\d{3}\s+", "", original)
    original = re.sub(r"^(GET|POST)\s+https?://\S+:\s*", "", original)
    original = original.split("; reason:")[0].strip()
    texto = original
    for patron, plantilla in _TRADUCCIONES_BQ:
        m = re.search(patron, original)
        if m:
            texto = plantilla.format(*[g.strip("`.") for g in m.groups()])
            break
    sugerencia = re.search(r"Did you mean ([\w.`:-]+)\?", original)
    if sugerencia and texto != original:
        texto += f" ¿Quisiste decir {sugerencia.group(1).strip('`')}?"
    salida = {"texto": texto, "original": original, "linea": None, "columna": None, "fragmento": ""}
    m = re.search(r"at \[(\d+):(\d+)\]", original)
    if m:
        linea, columna = int(m.group(1)), int(m.group(2))
        lineas = str(sql or "").strip().splitlines()
        if 1 <= linea <= len(lineas):
            fila = lineas[linea - 1].replace("\t", " ")
            salida.update(linea=linea, columna=columna,
                          fragmento=f"{fila}\n{' ' * max(0, columna - 1)}^")
            salida["texto"] += f" (línea {linea}, columna {columna})"
    return salida
