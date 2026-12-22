"""
Filtros para el cargue a Wolkvox. No importan Flask ni abren conexiones:
el cliente de BigQuery se recibe como parámetro, para poder probarlos
con datos falsos y sin red.
"""

import json
import math
import re
import threading
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation

# Teléfonos adicionales del registro Wolkvox que se vacían si están en tutelas.
# (tel1 es el principal: si está bloqueado se excluye el registro completo.)
CAMPOS_TELEFONO_ADICIONALES = ("tel2", "tel3", "tel4", "recall_telephone")

# Prefijo de marcación que las consultas SQL de programaciones agregan al
# teléfono (CONCAT('9157', Telefono_1)). Se revisa siempre en tutelas, aunque
# el registro no traiga columna 'prefijo'.
PREFIJO_MARCACION_POR_DEFECTO = "9157"

# Prefijos de marcación que se pueden elegir al cargar desde Terminator.
# Se aplican a tel1, tel2 y tel3 (tel4 es WhatsApp y va con 57).
PREFIJOS_MARCACION = ("9157", "95")

QUERY_TUTELAS = """
    SELECT DISTINCT Telefono AS telefono
    FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
    WHERE Telefono IS NOT NULL
      AND Telefono != ''
"""


class ErrorTutelas(RuntimeError):
    """No se pudo obtener la lista de tutelas: la carga debe cancelarse."""


_VACIOS = ("nan", "None", "NaT", "NoneType", "")
_TEXTO_ENTERO_CON_CEROS = re.compile(r"^(-?\d+)\.0{1,2}$")


def monto_texto_para_wolkvox(valor) -> str:
    """
    Monto en cifras para opt4/opt7 de Wolkvox: sin '.0' cuando es entero.
      - int / float / Decimal (y numéricos de numpy): sin parte decimal →
        '100000'; con decimales reales → igual que antes (str del valor).
      - Texto: solo '100000.0' / '100000.00' → '100000'. Cualquier otro texto
        (incluido '100.000', que puede ser separador de miles) queda igual.
      - None, NaN, 'nan', 'None', 'NaT' o vacío → '' (como _clean).
    """
    if valor is None or isinstance(valor, bool):
        return "" if valor is None else str(valor)
    if isinstance(valor, float):
        if math.isnan(valor) or math.isinf(valor):
            return ""
        return str(int(valor)) if valor.is_integer() else str(valor)
    if isinstance(valor, Decimal):
        if not valor.is_finite():
            return ""
        return str(int(valor)) if valor == valor.to_integral_value() else str(valor)
    texto = str(valor).strip()
    if texto in _VACIOS:
        return ""
    coincide = _TEXTO_ENTERO_CON_CEROS.match(texto)
    return coincide.group(1) if coincide else texto


def monto_a_entero(valor):
    """
    Parte entera (truncada) de un monto, o None si no se puede interpretar.

    - int / float / Decimal (y los numéricos de pandas/numpy): se toma la parte
      entera; 100000.0 → 100000 (antes el punto se borraba y daba 1000000).
    - Texto: '100000.0' o '100000,50' → decimal; '100.000' o '1,500,000' →
      separador de miles (grupos de 3 y el primero de 1 a 3 dígitos); con '.'
      y ',' a la vez, el último es el decimal. Formato ambiguo o inválido → None.
    """
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        return None if (math.isnan(valor) or math.isinf(valor)) else int(valor)
    if isinstance(valor, Decimal):
        return int(valor) if valor.is_finite() else None

    texto = str(valor).strip().replace(" ", "").replace("$", "")
    signo = ""
    if texto[:1] in ("+", "-"):
        signo = "-" if texto[0] == "-" else ""
        texto = texto[1:]
    if not texto:
        return None

    if "," in texto and "." in texto:
        decimal_sep = "," if texto.rfind(",") > texto.rfind(".") else "."
        miles_sep = "." if decimal_sep == "," else ","
        entero, _, decimales = texto.rpartition(decimal_sep)
        grupos = entero.split(miles_sep)
        if not (1 <= len(grupos[0]) <= 3 and all(len(g) == 3 for g in grupos[1:])):
            return None
        texto = "".join(grupos) + "." + decimales
    elif "," in texto or "." in texto:
        sep = "," if "," in texto else "."
        partes = texto.split(sep)
        es_miles = 1 <= len(partes[0]) <= 3 and len(partes) >= 2 and all(len(p) == 3 for p in partes[1:])
        if len(partes) == 2 and (len(partes[1]) <= 2 or len(partes[0]) > 3):
            texto = partes[0] + "." + partes[1]  # decimal: 100000.0, 100000,50, 100000.000
        elif es_miles:
            texto = "".join(partes)  # miles: 100.000, 1,500,000
        else:
            return None

    try:
        numero = Decimal(signo + texto)
    except InvalidOperation:
        return None
    return int(numero) if numero.is_finite() else None


LARGO_MAX_RESPUESTA = 300

# Respuesta de Wolkvox a clear_campaign cuando la campaña ya está vacía
# (confirmada con la campaña de prueba 20213):
#   HTTP 404  {"code": "404", "error": "Not Found",
#              "msg": "The campaign records have not been deleted, please validate the data"}
FRASE_CAMPANA_YA_VACIA = "have not been deleted"

# Segundos de espera entre limpiar la campaña (clear_campaign) y cargar
# (add_record). Wolkvox responde 202 ("aceptado"): puede terminar de limpiar
# después, y sin esta pausa podría borrar parte de lo recién cargado. La usan
# las recurrentes (detener + limpiar + cargar) y AutoCampaign. 0 = sin espera.
ESPERA_TRAS_LIMPIAR_SEGUNDOS = 3


def respuesta_campana_ya_vacia(status_code, texto) -> bool:
    """
    True solo si clear_campaign respondió HTTP 404 con un JSON cuyo 'code' es
    "404" y cuyo 'msg' contiene 'have not been deleted': la campaña ya estaba
    vacía. Cualquier otro 404 (p. ej. una página 'Not Found' sin ese JSON) o
    cualquier otro código no cuenta.
    """
    if status_code != 404:
        return False
    try:
        cuerpo = json.loads(texto or "")
    except (TypeError, ValueError):
        return False
    if not isinstance(cuerpo, dict):
        return False
    if str(cuerpo.get("code", "")).strip() != "404":
        return False
    return FRASE_CAMPANA_YA_VACIA in str(cuerpo.get("msg", "")).lower()


def resumen_respuesta_segura(texto, token=None, largo_max=LARGO_MAX_RESPUESTA) -> str:
    """
    Texto de una respuesta de Wolkvox apto para el registro:
      - una sola línea (saltos y espacios repetidos se colapsan),
      - el token, si aparece, se reemplaza por ***,
      - toda secuencia de 7 o más dígitos se enmascara como [num]
        (teléfonos, documentos),
      - se recorta a largo_max caracteres.
    """
    limpio = " ".join(str(texto if texto is not None else "").split())
    token = str(token or "").strip()
    if token:
        limpio = limpio.replace(token, "***")
    limpio = re.sub(r"\d{7,}", "[num]", limpio)
    if len(limpio) > largo_max:
        limpio = limpio[: largo_max - 3] + "..."
    return limpio or "(vacía)"


_TEXTO_TELEFONO_CON_CEROS = re.compile(r"^(\+?\d+)\.0+$")


def digitos_telefono(valor) -> str:
    """
    Solo los dígitos de un teléfono. Un valor que llegó como número desde
    BigQuery/pandas (3001234567.0, o el texto '3001234567.0') se lee como
    '3001234567' y no como '30012345670'.
    """
    if valor is None or isinstance(valor, bool):
        return ""
    if isinstance(valor, float):
        if math.isnan(valor) or math.isinf(valor):
            return ""
        if valor.is_integer():
            return str(int(valor))
    if isinstance(valor, Decimal):
        if not valor.is_finite():
            return ""
        if valor == valor.to_integral_value():
            return str(int(valor))
    texto = str(valor).strip()
    coincide = _TEXTO_TELEFONO_CON_CEROS.match(texto)
    if coincide:
        texto = coincide.group(1)
    return re.sub(r'[^0-9]', '', texto)


def telefono_sin_decimal(valor) -> str:
    """
    Para tel2/tel3/tel4: igual que antes (texto limpio), pero sin el '.0' de un
    teléfono que llegó como número (3001234567.0 → '3001234567'). Cualquier
    otro formato de texto queda igual. Vacíos/NaN → ''.
    """
    if valor is None:
        return ""
    if isinstance(valor, (float, Decimal)):
        if isinstance(valor, float) and (math.isnan(valor) or math.isinf(valor)):
            return ""
        if isinstance(valor, Decimal) and not valor.is_finite():
            return ""
        entero = valor.is_integer() if isinstance(valor, float) else valor == valor.to_integral_value()
        return str(int(valor)) if entero else str(valor)
    texto = str(valor).strip()
    if texto in _VACIOS_TELEFONO:
        return ""
    coincide = _TEXTO_TELEFONO_CON_CEROS.match(texto)
    return coincide.group(1) if coincide else texto


_VACIOS_TELEFONO = ("nan", "None", "NaT", "NoneType", "")


def telefono_para_comparar(valor) -> str:
    """Deja solo dígitos y quita el prefijo 57 en números de 12 dígitos."""
    telefono = digitos_telefono(valor)
    if telefono.startswith('57') and len(telefono) == 12:
        telefono = telefono[2:]
    return telefono


def normalizar_prefijo(valor):
    """
    Devuelve (prefijo, error). El prefijo es obligatorio y solo se aceptan
    PREFIJOS_MARCACION.
    """
    prefijo = str(valor or "").strip()
    if prefijo not in PREFIJOS_MARCACION:
        return None, f"Elige el prefijo ({' o '.join(PREFIJOS_MARCACION)})."
    return prefijo, None


def aplicar_prefijo_marcacion(valor, prefijo=None) -> str:
    """
    Teléfono con prefijo de marcación, para tel1/tel2/tel3.

    Quita el prefijo que ya traiga (9157 o 95) y el 57 de un número de
    12 dígitos, y pone el prefijo elegido. Sin prefijo elegido
    (programaciones, Excel) deja el que ya traiga y, si no trae ninguno,
    pone el 9157: ningún número sale sin prefijo. Vacío, o solo el
    prefijo (CONCAT('9157', '')), → ''.
    """
    if prefijo is not None and prefijo not in PREFIJOS_MARCACION:
        raise ValueError(
            f"Prefijo no permitido: {prefijo}. Use {' o '.join(PREFIJOS_MARCACION)}."
        )
    digitos = digitos_telefono(valor)
    actual = next((p for p in PREFIJOS_MARCACION if digitos.startswith(p)), None)
    base = digitos[len(actual):] if actual else digitos
    if base.startswith('57') and len(base) == 12:
        base = base[2:]
    if not base:
        return ""
    if prefijo is None:
        return digitos if actual else PREFIJO_MARCACION_POR_DEFECTO + base
    return prefijo + base


# Prefijos que se quitan para comparar duplicados (el de marcación o el 57).
PREFIJOS_DUPLICADOS = PREFIJOS_MARCACION + ("57",)

# Lo mismo en BigQuery, para TELEPHONE de Embudos_Robot_Advanced:
# REGEXP_REPLACE(tel, REGEX_SIN_PREFIJO_BQ, r'\2').
REGEX_SIN_PREFIJO_BQ = r"^(9157|95|57)(\d{10})$"


def telefono_sin_prefijo(valor) -> str:
    """
    Teléfono para comparar duplicados del día: sin el prefijo de marcación
    (9157 o 95) ni el 57, solo si después quedan 10 dígitos.

    Embudos_Robot_Advanced guarda el número con el prefijo con que se marcó,
    y la consulta puede traer otro prefijo (el de la carga puede ser distinto)
    o ninguno.
    """
    digitos = digitos_telefono(valor)
    for pref in PREFIJOS_DUPLICADOS:
        if digitos.startswith(pref) and len(digitos) == len(pref) + 10:
            return digitos[len(pref):]
    return digitos


def filtrar_duplicados(registros, telefono_col, telefonos_dup):
    """Devuelve los registros cuyo teléfono NO está en telefonos_dup."""
    return [
        r for r in registros
        if telefono_sin_prefijo(r.get(telefono_col, '')) not in telefonos_dup
    ]


def normalizar_telefono(telefono):
    """
    Normaliza un teléfono para comparación en lista negra
    - Elimina caracteres no numéricos
    - Elimina prefijo 57 y +57
    - Maneja diferentes formatos (celulares, fijos, etc.)
    """
    if not telefono:
        return ""

    # 1. Eliminar caracteres no numéricos (sin el '.0' de un número leído como float)
    limpio = digitos_telefono(telefono)

    if not limpio:
        return ""

    # 2. Eliminar prefijo 57 (si existe)
    if limpio.startswith('57'):
        limpio = limpio[2:]

    # 3. Eliminar prefijo +57 (por si acaso, después de limpiar)
    if limpio.startswith('57'):
        limpio = limpio[2:]

    # 4. Si tiene 9 al inicio y más de 10 dígitos, quitar el 9
    if len(limpio) > 10 and limpio.startswith('9'):
        limpio = limpio[1:]

    # 5. Si tiene 10 dígitos, es celular colombiano
    if len(limpio) == 10:
        return limpio

    # 6. Si tiene 7 dígitos, es fijo (asumimos Bogotá, código 1)
    if len(limpio) == 7:
        return f"1{limpio}"

    # 7. Si tiene 8 dígitos, es fijo con código de ciudad
    if len(limpio) == 8:
        return limpio

    # 8. Otros casos, devolver el número limpio sin modificar
    return limpio


# ══════════════════════════════════════════════════════════════════════
# COMPLETAR LA CONSULTA AL FORMATO WOLKVOX
# La consulta puede traer solo Contacto__c. Lo que falte se toma de
# Campanas_intradia (una fila por Contacto__c); lo que traiga la
# consulta tiene prioridad.
# ══════════════════════════════════════════════════════════════════════

TABLA_INTRADIA = "capable-arbor-209819.Campanas.Campanas_intradia"

# Campo que usa Cargue_Wolkvox → nombres aceptados en la consulta
# (sin importar mayúsculas) y columna de Campanas_intradia que lo
# completa. Valor oferta no tiene columna: solo aplica en casos
# puntuales y va vacío si la consulta no lo trae.
CAMPOS_CONSULTA_WOLKVOX = {
    "Contacto__c": (("contacto__c", "contaco__c", "customer_id"), None),
    "tel1": (("tel1", "telefono", "telefono_1", "telefono1",
              "celular", "movil", "phone"), "Telefono_1"),
    "Name": (("name", "nombre", "customer_name", "nombre_cliente"), "Name"),
    "MailPreferente": (("mailpreferente", "email", "email_1", "correo"), "email_1"),
    "Saldo_Capital_cliente": (("saldo_capital_cliente", "saldo_capital",
                               "saldo"), "Saldo_Capital_cliente"),
    "AcuVrTotalAcuerdo": (("acuvrtotalacuerdo", "valor_oferta", "mejor_oferta",
                           "oferta"), None),
    "Telefono_2": (("telefono_2", "tel2"), "Telefono_2"),
    "Telefono_3": (("telefono_3", "tel3"), "Telefono_3"),
    # Solo para calcular el skill (SKILL_POR_OPERADOR).
    "Operado_Por__c": (("operado_por__c",), "Operado_Por__c"),
}

# Campos que se calculan si la consulta no los trae, con las mismas reglas
# de la consulta guía de campañas (ver skill_teleamigo y
# completar_consulta_wolkvox).
CAMPOS_CALCULADOS_WOLKVOX = {
    "Telefono_Whatsapp": ("telefono_whatsapp", "whatsapp", "tel4"),
    "Skill_TELEAMIGO": ("skill_teleamigo", "skill"),
    "Fecha_Gestion__c": ("fecha_gestion__c",),
}

# Skill de Wolkvox (opt10) según Operado_Por__c, en el orden del CASE de
# la consulta guía: el primero que coincide gana.
SKILL_POR_OPERADOR = (
    ("en", ("QNT_RBK_1.1", "QNT_RBK_1.2", "QNT_RBK_2"), "172897"),
    ("contiene", ("MANT",), "172895"),
    ("en", ("DIGITAL_1", "DIGITAL_2", "DIGITAL_ESPECIAL",
            "DIGITAL_MONTOS_BAJOS"), "172569"),
    ("contiene", ("RECAUDO",), "172585"),
    ("contiene", ("JUD",), "172586"),
    ("en", ("QNT_COBRO", "QNT_COBRO_2"), "172604"),  # QNT_COBRO_2 usa el skill de QNT_COBRO (19/11/2026)
    ("en", ("VICBRA",), "172606"),
    # Todos los Gennials (GENNIALS_BPO, GENNIALS_BPO_2, GENNIALS_BPO_CD...).
    ("contiene", ("GENNIALS",), "172607"),
    ("en", ("MORACERO_CD2", "MORACERO_CD"), "172609"),
    ("en", ("AVALOGIC",), "172611"),
)
# Inbound: cualquier otro operador (p. ej. HELLO_BPO, que ya no existe).
SKILL_POR_DEFECTO = "172583"


def skill_teleamigo(operado_por) -> str:
    """
    Skill_TELEAMIGO para un Operado_Por__c, igual que el CASE de la consulta
    guía (IN exacto / LIKE '%...%', sensible a mayúsculas como en BigQuery).
    Sin operador o sin coincidencia → SKILL_POR_DEFECTO.
    """
    operador = "" if _valor_vacio(operado_por) else str(operado_por).strip()
    if operador:
        for regla, valores, skill in SKILL_POR_OPERADOR:
            if regla == "en" and operador in valores:
                return skill
            if regla == "contiene" and any(v in operador for v in valores):
                return skill
    return SKILL_POR_DEFECTO


def whatsapp_desde_tel1(tel1) -> str:
    """57 + los 10 dígitos de tel1 (sin 9157/95/57), como en la consulta guía."""
    base = telefono_sin_prefijo(tel1)
    return f"57{base}" if base else ""


def _valor_vacio(valor) -> bool:
    if valor is None:
        return True
    if isinstance(valor, float) and math.isnan(valor):
        return True
    return str(valor).strip() in _VACIOS + ("<NA>",)


def _columna_de_consulta(columnas, aceptados):
    """Primera columna de la consulta cuyo nombre (sin mayúsculas) está en aceptados."""
    por_nombre = {str(c).strip().lower(): c for c in columnas}
    for nombre in aceptados:
        if nombre in por_nombre:
            return por_nombre[nombre]
    return None


def consultar_intradia(client, contactos) -> dict:
    """{Contacto__c: fila} de Campanas_intradia con las columnas que completan."""
    from google.cloud import bigquery

    columnas = sorted({col for _, col in CAMPOS_CONSULTA_WOLKVOX.values() if col})
    query = f"""
        SELECT Contacto__c, {", ".join(columnas)}
        FROM `{TABLA_INTRADIA}`
        WHERE Contacto__c IN UNNEST(@contactos)
    """
    config = bigquery.QueryJobConfig(query_parameters=[
        bigquery.ArrayQueryParameter("contactos", "STRING", list(contactos)),
    ])
    df = client.query(query, job_config=config).to_dataframe()
    return {str(fila["Contacto__c"]).strip(): fila for fila in df.to_dict("records")}


def completar_consulta_wolkvox(rows, client, ahora_utc=None):
    """
    Deja las filas de la consulta con los campos que usa Cargue_Wolkvox,
    replicando la consulta guía de campañas:

    - Lo que traiga la consulta (con cualquiera de los nombres aceptados)
      se usa tal cual. El teléfono con otra regla (p. ej. el de la última
      gestión contactada) se manda en la consulta como tel1.
    - Si la consulta trae Contacto__c, lo que falte de tel1, Name,
      MailPreferente, Saldo_Capital_cliente, Telefono_2 y Telefono_3 sale
      de Campanas_intradia.
    - Telefono_Whatsapp = 57 + tel1; Skill_TELEAMIGO según Operado_Por__c
      (skill_teleamigo); Fecha_Gestion__c = hora UTC de la carga, como
      CURRENT_DATETIME() de BigQuery (ahora_utc, para pruebas).
    - Valor oferta solo sale de la consulta (si no, vacío).

    Devuelve (filas, resumen). Las columnas originales se conservan.
    Si la consulta no trae Contacto__c, no se consulta el intradía.
    """
    from datetime import datetime, timezone

    if not rows:
        return rows, {}

    columnas = list(rows[0].keys())
    origen = {
        campo: _columna_de_consulta(columnas, aceptados)
        for campo, (aceptados, _) in CAMPOS_CONSULTA_WOLKVOX.items()
    }
    origen_calculado = {
        campo: _columna_de_consulta(columnas, aceptados)
        for campo, aceptados in CAMPOS_CALCULADOS_WOLKVOX.items()
    }

    completar = [
        campo for campo, (_, col_intradia) in CAMPOS_CONSULTA_WOLKVOX.items()
        if col_intradia
        # Operado_Por__c solo hace falta si la consulta no trae el skill.
        and not (campo == "Operado_Por__c" and origen_calculado["Skill_TELEAMIGO"])
    ]
    faltantes = set()
    contactos = set()
    if origen["Contacto__c"]:
        for row in rows:
            contacto = row.get(origen["Contacto__c"])
            if _valor_vacio(contacto):
                continue
            contacto = monto_texto_para_wolkvox(contacto)
            if any(_valor_vacio(row.get(origen[c])) if origen[c] else True for c in completar):
                contactos.add(contacto)
                faltantes.update(
                    c for c in completar
                    if not origen[c] or _valor_vacio(row.get(origen[c]))
                )

    intradia = consultar_intradia(client, contactos) if contactos else {}

    # Una sola hora para toda la carga, como CURRENT_DATETIME() en la consulta.
    fecha_gestion = ahora_utc or datetime.now(timezone.utc).replace(tzinfo=None)

    completados = {campo: 0 for campo in completar}
    salida = []
    for row in rows:
        nueva = dict(row)
        contacto = row.get(origen["Contacto__c"]) if origen["Contacto__c"] else None
        contacto = "" if _valor_vacio(contacto) else monto_texto_para_wolkvox(contacto)
        fila_intradia = intradia.get(contacto, {})

        for campo, (_, col_intradia) in CAMPOS_CONSULTA_WOLKVOX.items():
            valor = row.get(origen[campo]) if origen[campo] else None
            if _valor_vacio(valor) and col_intradia:
                valor = fila_intradia.get(col_intradia)
                if not _valor_vacio(valor):
                    completados[campo] = completados.get(campo, 0) + 1
            if campo == "Contacto__c":
                valor = contacto
            nueva[campo] = "" if _valor_vacio(valor) else valor

        calculados = {
            "Telefono_Whatsapp": lambda: whatsapp_desde_tel1(nueva["tel1"]),
            "Skill_TELEAMIGO": lambda: skill_teleamigo(nueva["Operado_Por__c"]),
            "Fecha_Gestion__c": lambda: fecha_gestion,
        }
        for campo, calcular in calculados.items():
            valor = row.get(origen_calculado[campo]) if origen_calculado[campo] else None
            nueva[campo] = calcular() if _valor_vacio(valor) else valor
        salida.append(nueva)

    resumen = {
        "columnas_consulta": {
            c: o for c, o in {**origen, **origen_calculado}.items() if o
        },
        "contactos_buscados": len(contactos),
        "encontrados_intradia": len(intradia),
        "no_encontrados_intradia": len(contactos) - len(intradia),
        "campos_faltantes": sorted(faltantes),
        "completados": {c: n for c, n in completados.items() if n},
    }
    return salida, resumen


def construir_blacklist(telefonos) -> set:
    """Arma el set de teléfonos bloqueados (normalizados + variantes con 57)."""
    blacklist = set()
    for telefono in telefonos:
        normalizado = normalizar_telefono(telefono)

        if normalizado:
            # Guardar el teléfono normalizado
            blacklist.add(normalizado)

            # Guardar variantes para comparación flexible
            if len(normalizado) == 10:
                # Celular con prefijo 57
                blacklist.add(f"57{normalizado}")
            elif len(normalizado) == 7:
                # Fijo con prefijo 57 + código de ciudad
                blacklist.add(f"571{normalizado}")
            elif len(normalizado) == 8:
                # Fijo con prefijo 57
                blacklist.add(f"57{normalizado}")
    return blacklist


def cargar_blacklist_tutelas(client) -> set:
    """
    Consulta Telefonos_Tutela y devuelve el set de teléfonos bloqueados.
    Lanza ErrorTutelas si no hay cliente o si la consulta falla: nunca
    devuelve un set vacío por error, para no cargar teléfonos con tutela.
    """
    if client is None:
        raise ErrorTutelas("No hay conexión a BigQuery para consultar la lista de tutelas.")
    import numeros_excluidos
    try:
        df = client.query(QUERY_TUTELAS).to_dataframe()
        telefonos = df['telefono'].astype(str)
    except Exception as exc:
        raise ErrorTutelas(f"No fue posible consultar la lista de tutelas: {exc}") from exc
    # Más los números que Omnic quita siempre (numeros_excluidos.py).
    return construir_blacklist(list(telefonos) + sorted(numeros_excluidos.telefonos()))


def telefonos_para_tutela(valor, prefijo=None) -> set:
    """
    Formas del teléfono a comparar contra tutelas.

    Siempre incluye la forma de telefono_para_comparar (comportamiento
    original). Si el registro trae un prefijo de marcación numérico (p. ej.
    '9157' en la carga desde Excel) y el teléfono empieza por él, agrega
    también la forma sin prefijo. Lo mismo con PREFIJOS_MARCACION
    ('9157', '95'), que agregan las consultas SQL o la carga. Solo para tutelas: los duplicados siguen
    usando telefono_para_comparar.
    """
    formas = set()
    original = telefono_para_comparar(valor)
    if original:
        formas.add(original)

    prefijo = re.sub(r'[^0-9]', '', str(prefijo or ''))
    digitos = digitos_telefono(valor)
    for pref in {prefijo, *PREFIJOS_MARCACION}:
        if pref and digitos.startswith(pref) and len(digitos) > len(pref):
            sin_prefijo = telefono_para_comparar(digitos[len(pref):])
            if sin_prefijo:
                formas.add(sin_prefijo)
    return formas


def telefono_bloqueado(valor, blacklist, prefijo=None) -> bool:
    """True si alguna forma del teléfono (con o sin prefijo) está en la lista."""
    return any(forma in blacklist for forma in telefonos_para_tutela(valor, prefijo))


def aplicar_tutelas_a_registro(record, blacklist, prefijo=None):
    """
    Revisa todos los teléfonos de un registro Wolkvox ya formateado.

    Devuelve (registro, principal_bloqueado, campos_vaciados):
      - principal_bloqueado: tel1 está en tutelas → el registro no debe cargarse.
      - campos_vaciados: teléfonos adicionales bloqueados que se dejaron vacíos.
    prefijo: prefijo de marcación del registro (carga desde Excel), o None.
    No modifica el registro recibido.
    """
    nuevo = dict(record)
    if telefono_bloqueado(nuevo.get("tel1", ""), blacklist, prefijo):
        return nuevo, True, []

    vaciados = []
    for campo in CAMPOS_TELEFONO_ADICIONALES:
        if telefono_bloqueado(nuevo.get(campo, ""), blacklist, prefijo):
            nuevo[campo] = ""
            vaciados.append(campo)
    return nuevo, False, vaciados


def host_de_url_wolkvox(url_o_prefijo) -> str:
    """
    Host en minúsculas de una URL de Wolkvox o del valor 'url' de un servidor
    en config.json (URL completa o prefijo tipo '0016' → wv0016.wolkvox.com).
    """
    valor = str(url_o_prefijo or "").strip()
    if not valor:
        return ""
    if not valor.lower().startswith(("http://", "https://")):
        valor = f"https://wv{valor.rstrip('/')}.wolkvox.com"
    try:
        return (urlsplit(valor).hostname or "").lower()
    except ValueError:
        return ""


def motivo_destino_otro_servidor(url_destino, url_config_servidor, server_name):
    """
    Una carga solo puede ir al servidor de su campaña: los ID de campaña son
    distintos en cada servidor. Devuelve el motivo para no cargar, o None si
    la URL de destino está en el mismo host que el servidor en config.json.
    """
    host_servidor = host_de_url_wolkvox(url_config_servidor)
    if not host_servidor:
        return f"El servidor '{server_name}' no tiene URL configurada en config.json."
    host_destino = host_de_url_wolkvox(url_destino)
    if host_destino != host_servidor:
        return (
            f"La URL de carga apunta a '{host_destino or 'sin host'}', pero el servidor "
            f"'{server_name}' está configurado en '{host_servidor}'. Los ID de campaña "
            f"son distintos en cada servidor: corrija la URL de carga."
        )
    return None


# ─── Una sola carga a la vez por campaña ────────────────────────────────────
# La app corre en un solo proceso (sin reloader), así que un registro en
# memoria basta. Clave: (servidor, campaña). La segunda carga se rechaza en
# vez de esperar: si esperara, su limpieza borraría lo que la primera cargó.

class CargaEnCurso(RuntimeError):
    """Ya hay una carga en curso a la misma campaña del mismo servidor."""


_cargas_en_curso = set()
_candado_cargas = threading.Lock()


def _clave_carga(server_name, campaign_id):
    return (str(server_name or "").strip().lower(), str(campaign_id or "").strip())


def reservar_carga(server_name, campaign_id):
    """
    Marca la campaña como "cargando" y devuelve la clave para liberarla.
    Lanza CargaEnCurso si ya hay otra carga en curso a esa campaña.
    """
    clave = _clave_carga(server_name, campaign_id)
    with _candado_cargas:
        if clave in _cargas_en_curso:
            raise CargaEnCurso(
                f"Ya hay una carga en curso a la campaña {clave[1]} del servidor "
                f"'{server_name}'. Espere a que termine e intente de nuevo; "
                f"no se limpió ni se envió nada."
            )
        _cargas_en_curso.add(clave)
    return clave


def liberar_carga(clave) -> None:
    """Libera la campaña reservada con reservar_carga (no falla si ya estaba libre)."""
    if clave is None:
        return
    with _candado_cargas:
        _cargas_en_curso.discard(clave)


# ─── Campañas terminadas en el servidor ─────────────────────────────────────
# Antes de cada carga se detienen y limpian las campañas del mismo servidor que
# ya terminaron, para liberar su cupo de "en play". Wolkvox baja "records" a
# medida que marca: una campaña en play con 0 registros ya no tiene a quién
# llamar y se queda ocupando el cupo hasta el día siguiente.

def campanas_terminadas(campanas, server_name, excluir_ids=()):
    """
    De la lista de information.php?api=campaigns, devuelve las campañas que
    están en play (estado distinto de 'stopped') con 0 registros.

    No devuelve:
      - las de excluir_ids (la campaña que se va a cargar);
      - las que tienen una carga en curso en este servidor (acaban de limpiarse
        y están a punto de recibir registros);
      - las que no traen un número de registros legible (ante la duda, no se tocan).
    """
    excluidas = {str(c).strip() for c in excluir_ids if str(c or "").strip()}
    servidor = str(server_name or "").strip().lower()
    with _candado_cargas:
        en_carga = {cid for (srv, cid) in _cargas_en_curso if srv == servidor}

    terminadas = []
    for camp in campanas or []:
        campaign_id = str(camp.get("campaign_id", "") or "").strip()
        if not campaign_id or campaign_id in excluidas or campaign_id in en_carga:
            continue
        estado = str(camp.get("status", "") or "").strip().lower()
        if not estado or estado == "stopped":
            continue
        try:
            registros = int(str(camp.get("records", "")).strip())
        except (TypeError, ValueError):
            continue
        if registros == 0:
            terminadas.append(camp)
    return terminadas
