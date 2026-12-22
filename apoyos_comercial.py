"""
apoyos_comercial.py — la base de un apoyo de SMS armada por Omnic para Comercial (SMS › Subir apoyo, jcdelgadillo 18/12/2026).

Comercial no sabe armar el Excel de Infobip: elige operación, segmento, operador y una estrategia del catálogo de /bases
(consultas/catalogo/, las definiciones aprobadas), decide si deja o quita a los contactados este mes, busca un mensaje ya
usado y Omnic arma la base con las reglas de la mensajería:
  - catálogo /bases: la definición de la estrategia + sus exclusiones estándar (paz y salvo, mora -99, saldo 0, fuera del
    intradía, contacto efectivo hoy);
  - exclusiones de las bases SMS (skill /infobip, comun.motivos_sms): acuerdo, pago, paz y salvo, mantenimiento,
    otras prioridades, JUD desistimiento/concursal, ley de contacto sin SMS;
  - celular = Telefono_1 del intradía (decidido 18/12/2026; si no es celular, el cliente sale);
  - [Porcentaje] = oferta de licuadora del mes (valor bruto / saldo capital) o 20 % (regla 23/10).
Después parrilla_web.preparar_linea aplica lo de siempre (filtro de cartera, tutelas, bancos excluidos, ya recibió hoy).

Solo lee BigQuery. Las funciones puras (segmentos, periodo, motivos) se prueban sin red.
"""
import importlib.util
import os
import re
from datetime import date, timedelta

P = "capable-arbor-209819"
I = f"{P}.Campanas.Campanas_intradia"
AQUI = os.path.dirname(os.path.abspath(__file__))
CATALOGO_PY = os.path.join(AQUI, "consultas", "catalogo", "bases.py")
SQL_TODOS = os.path.join(AQUI, "consultas", "apoyos_todos.sql")

OPERACIONES = ("MANTENIMIENTO", "RECAUDO", "DIGITAL", "RBK", "JURIDICO", "EXTERNOS")

# Segmento de mensajería = familia de la parrilla, por operador (skill /infobip comun.py; AyS va con BLACK como en la
# estrategia de Externos de diciembre). Un operador que no está aquí es OTROS.
SEGMENTOS = {
    "AZUL": ("DIGITAL_1", "DIGITAL_2", "QNT_RBK_1.1", "QNT_RBK_1.2", "QNT_RBK_2"),
    "BLACK": ("DIGITAL_ESPECIAL", "QNT_COBRO", "QNT_COBRO_2", "CyC", "AVALOGIC", "QNT_RECAUDO", "AyS"),
    "JUD": ("QNT_JUD",),
    "MONTOS BAJOS": ("DIGITAL_MONTOS_BAJOS",),
    "MANTENIMIENTO": ("MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS", "MANTENIMIENTO_DIGITAL", "MANTENIMIENTO-QNT"),
}
# Prefijo del ID de mensaje por segmento (como los usa el equipo: APODIG-PBX37, APOSAT-PBX43, APOJUD-WS18, APOMANT-WS04).
PREFIJO_ID = {"AZUL": "APODIG", "BLACK": "APOSAT", "JUD": "APOJUD", "MONTOS BAJOS": "APODIG", "MANTENIMIENTO": "APOMANT"}

# Lo que va en [Operador] según el segmento del operador de cada cliente (jcdelgadillo 18/12/2026: AZUL = «QNT»,
# BLACK = «COBRO DIRECTO»; Mantenimiento y Montos Bajos firman QNT como en la parrilla, Jurídico COBRO DIRECTO).
PRESENTACION = {"AZUL": "QNT", "MONTOS BAJOS": "QNT", "MANTENIMIENTO": "QNT"}
PRESENTACION_OTROS = "COBRO DIRECTO"


def presentacion_de(operador: str) -> str:
    return PRESENTACION.get(segmento_de(operador), PRESENTACION_OTROS)


# Etapas del Ciclo de clientes (ciclo.ETAPAS, misma regla de ciclo._sql_base salvo «respondió a SMS/IVR/robot»).
ETAPAS = {"localizacion": "Nunca contactados", "perdidos": "Sin contacto hace más de 6 meses",
          "sin_contacto": "Localizados sin contacto este mes", "venta": "Contactados sin acuerdo",
          "recaudo": "Acuerdo vigente sin pago", "recuperacion": "Acuerdo caído"}

# Ley de contacto que no deja mandar SMS (skill /infobip comun.NO_SMS).
NO_SMS = ("BLOQUEO TOTAL", "SOLO EMAIL", "SOLO WHATSAPP")

# Orden en que se cuenta por qué sale un cliente (el primero que aplica).
MOTIVOS = (
    "Fuera del estándar de /bases", "Contacto efectivo hoy", "Fuera de los filtros", "Fuera de las etapas elegidas", "Contacto efectivo este mes",
    "Acuerdo vigente o reciente",
    "Pagó", "Paz y salvo", "Mantenimiento", "Otras prioridades", "JUD desistimiento o concursal",
    "Ley de contacto sin SMS", "Sin celular en Telefono_1",
)
EXCLUIBLES = ("acuerdo", "pago", "paz_salvo", "mantenimiento", "otras_prioridades")   # reservado: hoy siempre salen


# Qué significan las fechas en cada estrategia (el calendario de Subir apoyo, 18/12/2026). Modo:
#   periodo = desde y hasta definen a quién toma la estrategia; desde = solo cuenta «desde»; mes = solo el mes en curso
#   (no se elige); None = no usa fechas. `ayuda` es lo que ve Comercial debajo del calendario.
FECHAS = {
    "todos": (None, "No usa fechas: todos los clientes de hoy."),
    # estrategias que bcrodriguez y jtortiz agregaron a /bases el 07–11/12/2026
    "localizados_mes_pasado": ("periodo", "Clientes con primer contacto entre «desde» y «hasta». Salen acuerdos o pagos desde «desde»."),
    "tiempo_hablado_corto": ("periodo", "Llamadas de 1 a 10 s hablados (cualquier skill) hasta «hasta». Salen acuerdos o pagos desde «desde»."),
    "contactados_meses_anteriores": ("desde", "Contacto en los dos meses antes de «desde» y ninguno desde «desde» (1.º del mes)."),
    "op_asesoras": ("periodo", "Contacto efectivo de Emily, Carol o Angela entre «desde» y «hasta»."),
    "campanas_pm": ("desde", "Mantenimiento que contesta en la tarde y sin contacto desde «desde» (1.º del mes)."),
    "caidos": ("periodo", "Cuotas que vencieron entre «desde» y «hasta» y no se pagaron completas."),
    "otras_prioridades": ("mes", "Solo el mes en curso (la mejor gestión del mes del intradía). Para meses anteriores "
                                 "usa «Otras prioridades en las gestiones» o el botón «Últimos 6 meses»."),
    "otras_prioridades_gestion": ("periodo", "Gestiones «Otras prioridades» entre «desde» y «hasta». Salen los que firmaron "
                                             "acuerdo o pagaron este mes."),
    "vigentes": ("periodo", "Acuerdos vigentes cuya primera cuota vence entre «desde» y «hasta»."),
    "renuentes": ("periodo", "Clientes que cerraron renuentes el mes de «desde» a «hasta» (elige un mes completo)."),
    "renuentes_sin_cierre_localizados": ("periodo", "Hablaron con nosotros entre «desde» y «hasta» y nunca cerraron "
                                                    "(por defecto, toda la historia)."),
    "renuentes_sin_cierre_perdidos": ("periodo", "Hablaron con nosotros entre «desde» y «hasta» y nunca cerraron "
                                                 "(por defecto, toda la historia)."),
    "localizados": ("desde", "Localizados de hoy. Salen los que firmaron acuerdo o pagaron desde «desde»."),
    "localizados_castigo": ("desde", "Localizados de hoy, menor castigo primero. Salen acuerdos o pagos desde «desde»."),
    "loc_perd_mayor_saldo": ("desde", "Localizados y perdidos de hoy, mayor saldo primero. Salen acuerdos o pagos desde «desde»."),
    "tiempo_hablado": ("periodo", "Llamadas de más de 20 s hasta «hasta». Salen acuerdos o pagos desde «desde»."),
    "nuevos_localizados_u_op": ("desde", "Primer contacto (nuevo localizado) u «Otras prioridades» desde «desde»."),
    "nuevos_localizados_sin_contacto_mes": ("desde", "Primer contacto desde «desde» y sin contacto este mes."),
    "contacto_asegurado": ("periodo", "Contacto efectivo entre «desde» y «hasta»; más días contactado primero."),
    "contacto_historico_sin_contacto_mes": ("periodo", "Contacto efectivo entre «desde» y «hasta» y ninguno este mes."),
    "voluntad_pago_2026": ("periodo", "Meses entre «desde» y «hasta» en que el último contacto quedó «con voluntad de pago»."),
    "mant_especial_localizados": ("desde", "Mantenimiento especial localizados. Salen acuerdos o pagos desde «desde»."),
    "mant_especial_perdidos": ("desde", "Mantenimiento especial perdidos. Salen acuerdos o pagos desde «desde»."),
    # estrategias que bcrodriguez agregó a /bases el 15–21/12/2026
    "contacto_am": ("periodo", "Contacto efectivo por llamada de 7:00 a 11:59 entre «desde» y «hasta». Salen acuerdos o pagos desde «desde»."),
    "escainet": ("desde", "Contacto en la última semana de alguno de los 6 meses anteriores, intercalado con «Otras Prioridades - "
                          "Negociación» desde «desde». Salen acuerdos o pagos desde «desde»."),
    "inbound_sin_acuerdo": ("periodo", "Llamaron (inbound) entre «desde» y «hasta». Salen acuerdos o pagos desde «desde»."),
    "contacto_ventana": ("periodo", "Contactados entre «desde» y «hasta» y sin contacto después de «hasta». Salen los que firmaron "
                                    "acuerdo o pagaron este mes."),
    "contacto_franja_pm": ("periodo", "Contacto efectivo por llamada de 16:00 a 17:59 entre «desde» y «hasta». Salen acuerdos o pagos desde «desde»."),
    "contacto_franja_11": ("periodo", "Contacto efectivo por llamada de 11:00 a 11:59 entre «desde» y «hasta». Salen acuerdos o pagos desde «desde»."),
    "otras_prioridades_6m": ("desde", "«Otras prioridades» como mejor gestión de algún mes desde el de «desde» (1.º del mes). "
                                      "Salen los que firmaron acuerdo o pagaron este mes."),
    "op_telefono_observacion": ("desde", "«Otras prioridades» desde «desde», con el teléfono escrito en la observación. Salen los que "
                                         "firmaron acuerdo o pagaron este mes."),
    "carteras_saldo": ("desde", "Carteras de saldo capital > 10 M con contacto desde «desde», localizados o perdidos hoy. Salen "
                                "acuerdos o pagos desde «desde»."),
    "perdidos_saldo": ("desde", "Perdidos de hoy, mayor saldo primero. Salen acuerdos o pagos desde «desde»."),
    "sin_contacto_mes": ("desde", "Sin contacto efectivo este mes (o nunca). Salen acuerdos o pagos desde «desde» (1.º del mes)."),
    "pm_mismo_corte": ("periodo", "Contacto en la tarde del día 1 al día de «hasta» del mes anterior o el de antes, sin contacto "
                                  "desde «desde». Salen acuerdos o pagos desde «desde»."),
}


def fechas_de(clave: str):
    return FECHAS.get(clave, ("periodo", "Fechas de la estrategia (ver /bases)."))


def texto_periodo(modo, desde: date, hasta: date) -> str:
    if modo == "periodo":
        return f"{desde:%d/%m/%Y} a {hasta:%d/%m/%Y}"
    if modo == "desde":
        return f"desde {desde:%d/%m/%Y}"
    if modo == "mes":
        return "mes en curso"
    return "clientes de hoy"


def validar_fechas(desde: date, hasta: date, hoy: date):
    """Lanza ValueError con un mensaje claro si el rango no sirve."""
    if desde > hasta:
        raise ValueError("La fecha «desde» es posterior a «hasta».")
    if desde > hoy:
        raise ValueError("La fecha «desde» no puede ser futura.")
    if (hoy - desde).days > 3660:
        raise ValueError("El rango no puede empezar hace más de 10 años.")


def segmento_de(operador: str) -> str:
    o = (operador or "").strip()
    for seg, ops in SEGMENTOS.items():
        if o in ops or o.upper() in {x.upper() for x in ops}:
            return seg
    return "OTROS"


def operadores_de_segmentos(segmentos) -> list:
    salida = []
    for s in segmentos or []:
        salida += list(SEGMENTOS.get(s, ()))
    return salida


def periodo(cat: dict, hoy: date):
    """@desde / @hasta por defecto de una entrada del catálogo (la misma regla de bases.py main)."""
    d = cat.get("desde")
    if d == "hoy":
        desde = hoy
    elif isinstance(d, int):
        desde = hoy - timedelta(days=d)
    elif d == "6meses":
        m = hoy.year * 12 + hoy.month - 1 - 6
        desde = date(m // 12, m % 12 + 1, 1)
    else:
        desde = hoy.replace(day=1)
    h = cat.get("hasta")
    if h == "hoy":
        hasta = hoy
    elif h == "fin_mes_anterior":
        hasta = hoy.replace(day=1) - timedelta(days=1)
    else:
        hasta = hoy - timedelta(days=1)
    return desde, hasta


def inicio_mes_anterior(hoy: date) -> date:
    """Desde cuándo un acuerdo o un pago saca al cliente (skill /infobip comun.desde: 1.º del mes anterior)."""
    primero = hoy.replace(day=1)
    return (primero - timedelta(days=1)).replace(day=1)


def banco(x) -> str:
    """Entidad_principal sin P1/P2 y cortada en el primer dígito ("BANCOLOMBIA3P2" → "BANCOLOMBIA")."""
    x = str(x or "").strip().replace("P1", "").replace("P2", "")
    return re.split(r"\d", x, maxsplit=1)[0].strip()


# Primer nombre real (regla de la skill /infobip primer_nombre.py, 18/11/2026): ~7 % de los clientes están guardados como
# APELLIDOS NOMBRES y el Name trae el apellido. Con los nombres del intradía se mide qué tan «nombre» es cada palabra:
# cuántas veces sale de primera frente a cuántas en las dos últimas posiciones.
PARTICULAS = {"DE", "DEL", "LA", "LAS", "LOS", "SAN", "Y", "VDA", "VIUDA", "DA", "DI", "MC", "E"}


def _limpiar(s):
    s = "" if s is None else str(s).upper().replace("\ufffd", "Ñ")
    return re.sub(r"[^A-ZÁÉÍÓÚÜÑ ]", " ", s).split()


def _sin_tilde(t):
    import unicodedata
    return "".join(ch for ch in unicodedata.normalize("NFD", t) if unicodedata.category(ch) != "Mn")


def estadistica_nombres(nombres):
    from collections import Counter
    pri, ape = Counter(), Counter()
    for s in nombres:
        tk = [_sin_tilde(t) for t in _limpiar(s) if t not in PARTICULAS]
        if len(tk) < 3:
            continue
        pri[tk[0]] += 1
        for t in tk[-2:]:
            ape[t] += 1
    return pri, ape


def _es_nombre(t, pri, ape):
    t = _sin_tilde(t)
    f, a = pri.get(t, 0), ape.get(t, 0)
    return (f + 1) / (f + a + 2), f + a


def primer_nombre_real(completo, pri, ape) -> str:
    """Primer nombre de un NombreCompleto que puede venir APELLIDO1 APELLIDO2 NOMBRE1 NOMBRE2 ('' si solo hay apellidos)."""
    crudo = _limpiar(completo)
    tk = [t for t in crudo if t not in PARTICULAS]
    if not tk:
        return ""
    apellido = lambda t: (lambda g, n: g < 0.35 and n >= 20)(*_es_nombre(t, pri, ape))
    nombre = lambda t: (lambda g, n: g >= 0.6 and n >= 20)(*_es_nombre(t, pri, ape))
    if crudo[0] in {"DE", "DEL", "LA", "LAS", "LOS", "SAN"} and len(tk) >= 2:
        tk = ["<APELLIDO>"] + tk[1:]
    elif _es_nombre(tk[0], pri, ape)[0] >= 0.35 or len(tk) < 2:
        return tk[0]
    if len(tk) >= 3 and apellido(tk[-1]) and apellido(tk[-2]):
        return tk[0]
    if nombre(tk[1]):
        return tk[1]
    if len(tk) >= 3 and not apellido(tk[2]):
        return tk[2]
    if not apellido(tk[1]):
        return tk[1]
    for t in tk[1:]:
        if nombre(t):
            return t
    return "" if tk[0] == "<APELLIDO>" else tk[0]


def primer_nombre(name, completo="", stats=None) -> str:
    """Nombre para [Nombre]: el validado del NombreCompleto si hay estadística; si no, la primera palabra del Name."""
    if stats and str(completo or "").strip():
        n = primer_nombre_real(completo, *stats)
        return n.title() if n and n != "<APELLIDO>" else ""
    partes = str(name or "").split()
    return partes[0].title() if partes else ""


_stats = {}


def stats_nombres(client, hoy: date):
    """Estadística de nombres del intradía, una vez al día por proceso (~0,5 M nombres, segundos)."""
    if _stats.get("dia") != hoy:
        sql = f"SELECT ANY_VALUE(NombreCompleto) AS n FROM `{I}` WHERE NombreCompleto IS NOT NULL GROUP BY Contacto__c"
        _stats.update(dia=hoy, valor=estadistica_nombres(r.n for r in client.query(sql).result(timeout=180)))
    return _stats["valor"]


def celular(valor) -> str:
    d = re.sub(r"\D", "", str(valor or ""))[-10:]
    return d if re.match(r"^3\d{9}$", d) else ""


# ══════════════════════════════════════════════════════════════════════
# CATÁLOGO /bases
# ══════════════════════════════════════════════════════════════════════

_bases = None


def bases():
    """consultas/catalogo/bases.py (el mismo de /bases) cargado como módulo, con la entrada «todos» de Omnic."""
    global _bases
    if _bases is None:
        spec = importlib.util.spec_from_file_location("catalogo_bases", CATALOGO_PY)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.CATALOGO.setdefault("todos", {
            "archivo": SQL_TODOS, "titulo": "Todos", "palabras": ("todos",),
            "definicion": "todos los clientes del intradía de hoy de la operación, el segmento o el operador elegidos",
            "orden": [], "decidido": "18/12/2026"})
        _bases = mod
    return _bases


def estrategias() -> list:
    """Lista para el desplegable: «todos» primero y luego las del catálogo (sin las que piden skill del marcador)."""
    cat = bases().CATALOGO
    claves = ["todos"] + [k for k in cat if k != "todos"]
    hoy = date.today()
    salida = []
    for k in claves:
        modo, ayuda = fechas_de(k)
        desde, hasta = periodo(cat[k], hoy)
        salida.append({"clave": k, "titulo": cat[k]["titulo"].replace("_", " "), "definicion": cat[k]["definicion"],
                       "decidido": cat[k].get("decidido", ""), "requiere": list(cat[k].get("requiere", ())),
                       "fechas": modo, "ayuda_fechas": ayuda, "desde": desde.isoformat(), "hasta": hasta.isoformat()})
    return salida


def sql_apoyo(clave: str, licuadora: str = "", filtro: str = "") -> str:
    """La consulta completa: estrategia del catálogo + datos del intradía + motivo por el que sale (NULL = queda)."""
    base = bases().sql_base(clave)
    lic = (f"lic AS (SELECT Contacto__c, ANY_VALUE(valor_oferta_bruto) AS bruto FROM `{licuadora}` GROUP BY 1),"
           if licuadora else "lic AS (SELECT CAST(NULL AS STRING) AS Contacto__c, CAST(NULL AS FLOAT64) AS bruto),")
    no_sms = ", ".join(f"'{x}'" for x in NO_SMS)
    # constructor de filtros (filtros_intradia.compilar): condición sobre el intradía, valores como parámetros
    fil = (f"fil AS (SELECT DISTINCT Contacto__c FROM `{I}` WHERE Contacto__c IN (SELECT Contacto__c FROM b) AND {filtro}),"
           if filtro else "fil AS (SELECT Contacto__c FROM b),")
    return f"""
WITH b AS ({base}),
d AS (
  SELECT Contacto__c, ANY_VALUE(Name) AS Name, ANY_VALUE(NombreCompleto) AS NombreCompleto, ANY_VALUE(Telefono_1) AS Telefono_1, ANY_VALUE(Entidad_principal) AS Entidad,
         ANY_VALUE(Saldo_Capital_cliente) AS Saldo, ANY_VALUE(LEY_CONTACTO) AS LEY_CONTACTO, ANY_VALUE(CANAL_LEY) AS CANAL_LEY,
         ANY_VALUE(localizado_historico) AS localizado_historico, ANY_VALUE(Nivel_p) AS Nivel_p,
         ANY_VALUE(ESTADO) AS ESTADO, ANY_VALUE(SUB_ESTADO) AS SUB_ESTADO,
         ANY_VALUE(Estado_Acuerdo_Pago_1) AS Estado_Acuerdo, ANY_VALUE(Fecha_Acuerdo_de_Pago__c_1) AS Fecha_Acuerdo,
         ANY_VALUE(Pago_mes_actual) AS Pago_mes_actual, ANY_VALUE(Recaudo_Mes_Actual) AS Recaudo_Mes_Actual,
         ANY_VALUE(Fecha_Ultimo_Pago) AS Fecha_Ultimo_Pago,
         ANY_VALUE(Explicacion__c_ultima_gestion) AS Exp_ultima, ANY_VALUE(Explicacion__c_mejor_gestion_mes) AS Exp_mejor,
         ANY_VALUE(Fecha_Ultimo_contacto) AS Fecha_Ultimo_contacto, ANY_VALUE(Canal_Ult_Contacto) AS Canal_Ult_Contacto,
         ANY_VALUE(Etapa_Judicial__c) AS Etapa_J, ANY_VALUE(SubEtapa_Judicial__c) AS SubEtapa_J
  FROM `{I}` WHERE Contacto__c IN (SELECT Contacto__c FROM b) GROUP BY 1
),
{lic}
{fil}
acu AS (
  SELECT Contacto__c, UPPER(IFNULL(Estado__c, '')) AS est, DATE(Fecha_Acuerdo_de_Pago__c) AS f, CreatedDate
  FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
  WHERE NOT IFNULL(IsDeleted, FALSE) AND Contacto__c IN (SELECT Contacto__c FROM b)
),
acu_mes AS (SELECT DISTINCT Contacto__c FROM acu WHERE NOT STARTS_WITH(est, 'ANULADO') AND f >= @ini),
ult_acu AS (
  SELECT Contacto__c, est FROM acu WHERE est != 'CANCELACION TDC'
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY f DESC, CreatedDate DESC) = 1
),
pag_mes AS (
  SELECT DISTINCT Contacto__c FROM (
    SELECT Contacto__c, Estado__c, Fecha_Pago__c, Valor_Pago__c, IsDeleted FROM `{P}.SalesForce.Registro_Pago__c`
    WHERE Contacto__c IN (SELECT Contacto__c FROM b)
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
  WHERE IFNULL(Estado__c, '') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0
    AND SAFE_CAST(SUBSTR(Fecha_Pago__c, 1, 10) AS DATE) >= @ini
),
e AS (
  SELECT d.Contacto__c,
    CASE
      WHEN UPPER(IFNULL(d.Estado_Acuerdo, '')) = 'PAGADO PTE PYS' OR ua.est = 'PAGADO PTE PYS' THEN NULL
      WHEN UPPER(IFNULL(d.Estado_Acuerdo, '')) IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
           THEN IF(pm.Contacto__c IS NOT NULL OR IFNULL(d.Recaudo_Mes_Actual, 0) > 0, NULL, 'recaudo')
      WHEN pm.Contacto__c IS NOT NULL OR IFNULL(d.Recaudo_Mes_Actual, 0) > 0 OR am.Contacto__c IS NOT NULL
           OR SAFE_CAST(SUBSTR(d.Fecha_Acuerdo, 1, 10) AS DATE) >= @ini THEN NULL
      WHEN ua.est = 'ANULADO_VENCIMIENTO' THEN 'recuperacion'
      WHEN DATE(d.Fecha_Ultimo_contacto) >= @ini AND UPPER(IFNULL(d.Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM')
           THEN 'venta'
      WHEN d.localizado_historico = 'LOCALIZADO' THEN 'sin_contacto'
      WHEN d.localizado_historico = 'PERDIDO' THEN 'perdidos'
      WHEN d.localizado_historico = 'NO_LOCALIZADO' THEN 'localizacion'
    END AS etapa
  FROM d LEFT JOIN ult_acu ua ON ua.Contacto__c = d.Contacto__c LEFT JOIN acu_mes am ON am.Contacto__c = d.Contacto__c
  LEFT JOIN pag_mes pm ON pm.Contacto__c = d.Contacto__c
),
x AS (
  SELECT b.Contacto__c, b.Operador, b.Operacion, e.etapa, d.*  EXCEPT (Contacto__c),
    CAST(ROUND(100 * SAFE_DIVIDE(lic.bruto, d.Saldo)) AS INT64) AS pct_licuadora,
    REGEXP_REPLACE(IFNULL(d.Telefono_1, ''), r'\\D', '') AS tel,
    CASE
      WHEN b.fuera_estandar IS NOT NULL THEN 'Fuera del estándar de /bases'
      WHEN b.contacto_hoy AND @quitar_hoy THEN 'Contacto efectivo hoy'
      WHEN fil.Contacto__c IS NULL THEN 'Fuera de los filtros'
      WHEN IFNULL(ARRAY_LENGTH(@etapas), 0) > 0 AND IFNULL(e.etapa, '') NOT IN UNNEST(@etapas) THEN 'Fuera de las etapas elegidas'
      WHEN @quitar_mes AND DATE(d.Fecha_Ultimo_contacto) >= DATE_TRUNC(@hoy, MONTH)
           AND UPPER(IFNULL(d.Canal_Ult_Contacto, '')) NOT IN ('PAGINA WEB', 'FACEBOOK', 'INSTAGRAM') THEN 'Contacto efectivo este mes'
      WHEN @comerciales AND (UPPER(IFNULL(d.Estado_Acuerdo, '')) IN ('VIGENTE', 'PENDIENTE APROBACION', 'GENERADO')
           OR SAFE_CAST(SUBSTR(d.Fecha_Acuerdo, 1, 10) AS DATE) >= @desde_acuerdo) THEN 'Acuerdo vigente o reciente'
      WHEN @comerciales AND (d.Pago_mes_actual = 'SI' OR IFNULL(d.Recaudo_Mes_Actual, 0) > 0
           OR SAFE_CAST(SUBSTR(d.Fecha_Ultimo_Pago, 1, 10) AS DATE) >= @desde_acuerdo) THEN 'Pagó'
      WHEN UPPER(IFNULL(d.Estado_Acuerdo, '')) LIKE '%PYS%' OR d.SUB_ESTADO = 'PAGO' THEN 'Paz y salvo'
      WHEN d.ESTADO = 'MANTENIMIENTO' THEN 'Mantenimiento'
      WHEN @comerciales AND (UPPER(IFNULL(d.Exp_ultima, '')) LIKE '%OTRAS PRIORIDADES%' OR UPPER(IFNULL(d.Exp_mejor, '')) LIKE '%OTRAS PRIORIDADES%')
           THEN 'Otras prioridades'
      WHEN b.Operador = 'QNT_JUD' AND (UPPER(IFNULL(d.SubEtapa_J, '')) LIKE '%DESISTIMIENTO%'
           OR UPPER(IFNULL(d.Etapa_J, '')) LIKE '%CONCURSAL%' OR UPPER(IFNULL(d.SubEtapa_J, '')) LIKE '%CONCURSAL%')
           THEN 'JUD desistimiento o concursal'
      WHEN UPPER(TRIM(IFNULL(d.LEY_CONTACTO, ''))) IN ({no_sms}) THEN 'Ley de contacto sin SMS'
      WHEN NOT REGEXP_CONTAINS(RIGHT(REGEXP_REPLACE(IFNULL(d.Telefono_1, ''), r'\\D', ''), 10), r'^3\\d{{9}}$')
           THEN 'Sin celular en Telefono_1'
    END AS motivo
  FROM b JOIN d ON d.Contacto__c = b.Contacto__c LEFT JOIN e ON e.Contacto__c = b.Contacto__c
  LEFT JOIN lic ON lic.Contacto__c = b.Contacto__c LEFT JOIN fil ON fil.Contacto__c = b.Contacto__c
  WHERE b.Operacion IN UNNEST(@operaciones)
    AND (IFNULL(ARRAY_LENGTH(@operadores), 0) = 0 OR UPPER(IFNULL(b.Operador, '')) IN UNNEST(@operadores))
)
SELECT * FROM x"""


def tabla_licuadora(client, hoy: date) -> str:
    """Campanas.Campanas_licuadora_AAAAMM del mes si existe ('' si no)."""
    nombre = f"{P}.Campanas.Campanas_licuadora_{hoy:%Y%m}"
    try:
        client.get_table(nombre)
        return nombre
    except Exception:
        return ""


def armar(client, clave: str, operaciones, operadores, quitar_contacto_mes: bool, hoy: date, skill: str = "",
          desde: date = None, hasta: date = None, etapas=None, filtros=None) -> dict:
    """
    Exclusiones comerciales (acuerdo, pago, otras prioridades) solo con «Todos» sin etapa: cada estrategia de /bases y
    cada etapa ya dicen a quién toman (aplicarlas encima dejaba a «Caídos» o «Vigentes» casi vacíos, 18/12/2026).
    «Contactados sin acuerdo» (venta) son justamente los contactados del mes: con esa etapa no se quitan.
    """
    etapas = [x for x in (etapas or []) if x in ETAPAS]
    if "venta" in etapas:
        quitar_contacto_mes = False
    comerciales = clave == "todos" and not etapas and not filtros
    # Corre la estrategia y devuelve {'quedan': filas COCOM, 'motivos': {motivo: n}, 'total': n, 'por_operador': {...}}.
    from google.cloud import bigquery
    mod = bases()
    if clave not in mod.CATALOGO:
        raise ValueError("Esa estrategia no está en el catálogo de /bases.")
    cat = mod.CATALOGO[clave]
    if "skill" in cat.get("requiere", ()) and not str(skill).strip():
        raise ValueError("Esa estrategia necesita el skill del marcador (p. ej. 9047).")
    d0, h0 = periodo(cat, hoy)
    modo = fechas_de(clave)[0]
    desde = desde if desde and modo in ("periodo", "desde") else d0
    hasta = hasta if hasta and modo == "periodo" else h0
    validar_fechas(desde, hasta, hoy)
    ops = [o for o in (operaciones or []) if o in OPERACIONES] or list(OPERACIONES)
    params = [
        bigquery.ScalarQueryParameter("desde", "DATE", desde), bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
        bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
        bigquery.ScalarQueryParameter("desde_acuerdo", "DATE", inicio_mes_anterior(hoy)),
        bigquery.ScalarQueryParameter("quitar_hoy", "BOOL", cat.get("quitar_contactados_hoy", True)),
        bigquery.ScalarQueryParameter("quitar_mes", "BOOL", bool(quitar_contacto_mes)),
        bigquery.ScalarQueryParameter("comerciales", "BOOL", comerciales),
        bigquery.ScalarQueryParameter("ini", "DATE", hoy.replace(day=1)),
        bigquery.ArrayQueryParameter("etapas", "STRING", etapas),
        bigquery.ArrayQueryParameter("operaciones", "STRING", ops),
        bigquery.ArrayQueryParameter("operadores", "STRING", [o.upper() for o in (operadores or [])]),
    ]
    if str(skill).strip():
        params.append(bigquery.ScalarQueryParameter("skill", "STRING", str(skill).strip()))
    import filtros_intradia as fi
    cond, params_f = fi.compilar(filtros, hoy)
    params += params_f
    sql = sql_apoyo(clave, tabla_licuadora(client, hoy), cond)
    filas = [dict(r) for r in client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params)).result(timeout=300)]
    try:
        stats = stats_nombres(client, hoy)
    except Exception:
        stats = None   # sin estadística: primera palabra del Name (como antes del 18/11)
    motivos, quedan, por_op, por_seg, por_etapa = {}, [], {}, {}, {}
    vistos = set()
    for f in filas:
        if f["Contacto__c"] in vistos:
            continue
        vistos.add(f["Contacto__c"])
        if f.get("motivo"):
            motivos[f["motivo"]] = motivos.get(f["motivo"], 0) + 1
            continue
        pct = f.get("pct_licuadora")
        quedan.append({
            "Celular": celular(f.get("tel")), "Nombre Cliente": primer_nombre(f.get("Name"), f.get("NombreCompleto"), stats), "Id Cliente": f["Contacto__c"],
            "Valor a pagar": int(round(f.get("Saldo") or 0)), "Porcentaje": f"{pct}%" if pct and 0 < pct < 100 else "20%",
            "Segmento": f.get("Operador") or "", "Nombre Banco": banco(f.get("Entidad")),
            "Presentacion": presentacion_de(f.get("Operador")), "Etapa": ETAPAS.get(f.get("etapa") or "", ""),
            "Canal Ley": f.get("CANAL_LEY") or "", "Ley Contacto": f.get("LEY_CONTACTO") or "",
            "Localizado_historico": f.get("localizado_historico") or "", "Nivel_P": f.get("Nivel_p") or "",
            "Operacion": f.get("Operacion") or "",
        })
        clave_op = f"{f.get('Operacion')} · {f.get('Operador')}"
        por_op[clave_op] = por_op.get(clave_op, 0) + 1
        seg = segmento_de(f.get("Operador"))
        por_seg[seg] = por_seg.get(seg, 0) + 1
        et = ETAPAS.get(f.get("etapa") or "", "Sin etapa")
        por_etapa[et] = por_etapa.get(et, 0) + 1
    return {"quedan": quedan, "motivos": {m: motivos[m] for m in MOTIVOS if m in motivos}, "total": len(vistos),
            "por_operador": dict(sorted(por_op.items(), key=lambda kv: -kv[1])),
            "por_etapa": dict(sorted(por_etapa.items(), key=lambda kv: -kv[1])), "segmentos": por_seg,
            "comerciales": comerciales, "quitar_contacto_mes": quitar_contacto_mes,
            "periodo": texto_periodo(modo, desde, hasta), "definicion": cat["definicion"]}


def descripcion(estrategia: str, operaciones, etapas, operadores, quitar_mes: bool, n: int,
                periodo_txt: str = "", incluir_ya_recibieron: bool = False, filtros_txt: str = "") -> str:
    """Texto de «Características» de la línea (columna F de la parrilla)."""
    partes = [f"Estrategia «{estrategia}»" + (f" ({periodo_txt})" if periodo_txt else "")]
    if operaciones:
        partes.append("operación " + ", ".join(operaciones))
    if etapas:
        partes.append("etapa " + ", ".join(ETAPAS.get(e, e) for e in etapas))
    if operadores:
        partes.append("operador " + ", ".join(operadores))
    if filtros_txt:
        partes.append("filtros: " + filtros_txt)
    partes.append("sin los contactados este mes" if quitar_mes else "con los contactados este mes")
    if incluir_ya_recibieron:
        partes.append("incluye a quienes ya recibieron SMS hoy")
    partes.append(f"{n:,} clientes".replace(",", "."))
    return " · ".join(partes)
