"""
bases.py — arma una base del catálogo en una sola corrida (jcdelgadillo 30/11/2026, comando /bases).

Cada entrada del catálogo es un .sql de esta carpeta que devuelve UNA fila por Contacto__c (quiénes) con sus columnas de
detalle y usa los parámetros @desde / @hasta. bases.py le agrega lo que es igual para toda base para llamar:
  - exclusiones estándar: fallecidos (Temporal.Omnic_Clientes_Fallecidos, fallecidos.py), paz y salvo (operador
    PAZ_SALVO o acuerdo PYS), Altura_mora -99, saldo 0, fuera del intradía
    y contacto efectivo hoy (gestiones o intradía; sin página web, Facebook ni Instagram);
  - operación = los 6 grupos (MANTENIMIENTO, RECAUDO, DIGITAL, RBK, JURIDICO, EXTERNOS; resto OTROS);
  - teléfono = estrategia de Esteban (último contacto efectivo, llamada primero, sin bloqueados; si no hay, el 1.º del
    modelo; si no, relleno solo llamada) con la regla de consultas/telefonos_intradia_simulacion.py;
  - formato: Excel en Descargas, hoja Base (Consecutivo, Telefono, Contacto__c, Operador, Operacion) y hoja Detalle.

Uso (Omnic no tiene que estar detenido; solo lee BigQuery):
  python consultas/catalogo/bases.py lista
  python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO [--desde 2026-11-01] [--hasta 2026-11-28] --conteo
  python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO [--desde …] [--hasta …]
  opciones: --con-contactados-hoy (no los quita), --sql (solo imprime el SQL),
            --skill 9047 (@skill, para las entradas que lo piden), --operadores QNT_COBRO,QNT_COBRO_2 (Operado_Por__c de hoy)
"""
import argparse
import importlib.util
import os
import sys
import time
from datetime import date, timedelta

AQUI = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(os.path.dirname(AQUI))
sys.path.insert(0, RAIZ)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

P = "capable-arbor-209819"
OPERACIONES = ("MANTENIMIENTO", "RECAUDO", "DIGITAL", "RBK", "JURIDICO", "EXTERNOS")
WEB = "('PAGINA WEB','FACEBOOK','INSTAGRAM')"

# Catálogo: clave -> archivo, palabras clave, definición en español, orden de la base. Una entrada nueva = un .sql + una línea aquí
# + una fila en README.md.
CATALOGO = {
    "contacto_am": {
        "archivo": "contacto_am.sql", "titulo": "Contacto_AM",
        "palabras": ("contacto am", "franja am", "contacto de la mañana", "contacto de la manana", "contacto_am"),
        "definicion": "contacto efectivo por llamada en la mañana 07:00–11:59 entre @desde y @hasta, sin acuerdo no anulado ni pago "
                      "desde @desde; teléfono = último contacto en la mañana que se pueda marcar (sin tutela, lista negra, "
                      "equivocado, desconectado, ajeno ni fuera de familia)",
        "orden": [("Dias_contacto_am", False), ("Fecha_ultimo_contacto_am", False)],
        "telefono": "propio",
        "decidido": "18/12/2026",
    },
    "escainet": {
        "archivo": "escainet.sql", "titulo": "Escainet",
        "palabras": ("escainet", "ultima semana y negociacion", "última semana y negociación"),
        "definicion": "contacto efectivo en la última semana (últimos 8 días) de alguno de los 6 meses anteriores, intercalado 1 a 1 "
                      "con gestión «Otras Prioridades - Negociación» desde @desde; sin acuerdo no anulado ni pago desde @desde",
        "orden": [("Orden_intercalado", True)],
        "decidido": "16/12/2026",
    },
    "inbound_sin_acuerdo": {
        "archivo": "inbound_sin_acuerdo.sql", "titulo": "Inbound_sin_acuerdo",
        "palabras": ("inbound", "llamaron", "inbound sin acuerdo", "llamadas entrantes"),
        "definicion": "llamada entrante (inbound_qnt) entre @desde y @hasta sin acuerdo no anulado ni pago desde @desde",
        "orden": [("Fecha_llamada", False)],
        "decidido": "16/12/2026",
    },
    "contacto_ventana": {
        "archivo": "contacto_ventana.sql", "titulo": "Contacto_ventana",
        "palabras": ("contacto del", "todo el contacto", "contacto entre", "contacto sin acuerdo", "contacto ventana"),
        "definicion": "gestión CLIENTE CONTACTADO (cualquier canal con teléfono) entre @desde y @hasta, sin contacto después de "
                      "@hasta, sin acuerdo no anulado ni pago este mes; hora del último contacto en la ventana",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "17/12/2026",
    },
    "contacto_franja_pm": {
        "archivo": "contacto_franja_pm.sql", "titulo": "Contacto_franja_PM",
        "palabras": ("contacto franja pm", "contacto pm de 4 a 6", "contacto de 4 a 6", "franja pm 16 18", "contacto_franja_pm"),
        "definicion": "contacto efectivo por llamada entre @desde y @hasta de 16:00 a 17:59; sin acuerdo no anulado ni pago desde "
                      "@desde; teléfono y hora = último contacto PM que se pueda marcar",
        "orden": [("Dias_con_contacto_pm", False), ("Fecha_contacto_pm", False)],
        "telefono": "propio",
        "decidido": "17/12/2026",
    },
    "contacto_franja_11": {
        "archivo": "contacto_franja_11.sql", "titulo": "Contacto_franja_11_12",
        "palabras": ("franja 11 a 12", "contacto de 11 a 12", "franja 10:30 a 12", "contacto de 10:30 a 12", "contacto_franja_11"),
        "definicion": "contacto efectivo por llamada entre @desde y @hasta de 11:00 a 11:59; sin acuerdo no anulado ni pago desde "
                      "@desde; teléfono y hora = último contacto en la franja que se pueda marcar",
        "orden": [("Dias_con_contacto_franja", False), ("Fecha_contacto_franja", False)],
        "telefono": "propio",
        "decidido": "18/12/2026",
    },
    "caidos": {
        "archivo": "caidos.sql", "titulo": "Caidos",
        "palabras": ("caidos", "caídos", "acuerdos caidos", "acuerdos caídos", "incumplidos"),
        "definicion": "último acuerdo abierto con una fecha de pago entre @desde y @hasta sin pagar completa (sin gracia, por valor; "
                      "caídos nuevos: quien ya venía atrasado de antes no entra)",
        "orden": [("Fecha_caida", True)],
        "decidido": "30/11/2026",
    },
    "otras_prioridades": {
        "archivo": "otras_prioridades.sql", "titulo": "Otras_prioridades",
        "palabras": ("otras prioridades", "otras_prioridades", "op"),
        "definicion": "mejor gestión del mes = «Otras prioridades», sin acuerdo ni pago este mes (@desde = 1.º del mes actual)",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "30/11/2026",
    },
    "otras_prioridades_gestion": {
        "archivo": "otras_prioridades_gestion.sql", "titulo": "OP_gestiones",
        "palabras": ("otras prioridades ultimas semanas", "otras prioridades últimas semanas",
                     "otras prioridades en las gestiones", "otras_prioridades_gestion"),
        "definicion": "alguna gestión con explicación «Otras prioridades» entre @desde y @hasta (por defecto últimos 14 días, "
                      "cruza de mes), sin acuerdo ni pago desde el 1.º del mes en curso",
        "orden": [("Fecha_ultima_OP", False), ("Gestiones_OP", False)],
        "desde": 14,
        "decidido": "10/12/2026",
    },
    "vigentes": {
        "archivo": "vigentes.sql", "titulo": "Vigentes",
        "palabras": ("vigentes", "clientes vigentes", "acuerdos vigentes"),
        "definicion": "último acuerdo abierto cuya cuota inicial (Fecha_Cuota_1__c) es hoy o después, dentro de @desde..@hasta "
                      "(por defecto: solo hoy); NO quita a los contactados hoy (muchos firmaron hoy)",
        "orden": [("Fecha_cuota_inicial", True)],
        "desde": "hoy", "hasta": "hoy", "quitar_contactados_hoy": False,
        "decidido": "30/11/2026",
    },
    "renuentes": {
        "archivo": "renuentes.sql", "titulo": "Renuentes",
        "palabras": ("renuentes", "renuente", "clientes renuentes"),
        "definicion": "mejor gestión del mes (cierre del intradía del mes de @desde) = RENUENTE (sin «No interesado»); "
                      "salen los que después del mes firmaron acuerdo o pagaron; operación de hoy",
        "orden": [("Fecha_mejor_gestion_mes", False)],
        "decidido": "30/11/2026",
    },
    "renuentes_sin_cierre_localizados": {
        "archivo": "renuentes_sin_cierre_localizados.sql", "titulo": "Renuentes_sin_cierre_localizados",
        "palabras": ("renuentes sin cierre localizados", "altamente renuentes localizados", "renuentes duros localizados",
                     "hablados sin cierre localizados", "renuentes_sin_cierre_localizados"),
        "definicion": "LOCALIZADO hoy que habló con nosotros (CLIENTE CONTACTADO sin web/FB/IG, sin cuelga ni encuesta; MySql + "
                      "respaldo Salesforce, toda la historia) y nunca firmó acuerdo no anulado ni pagó; primero los que alguna "
                      "vez quedaron RENUENTE o NO INTERESADO, luego más días con conversación, luego mayor saldo",
        "orden": [("Renuente_o_no_interesado", False), ("Dias_con_conversacion", False), ("Saldo_capital", False)],
        "desde": 3650,
        "decidido": "16/12/2026",
    },
    "renuentes_sin_cierre_perdidos": {
        "archivo": "renuentes_sin_cierre_perdidos.sql", "titulo": "Renuentes_sin_cierre_perdidos",
        "palabras": ("renuentes sin cierre perdidos", "altamente renuentes perdidos", "renuentes duros perdidos",
                     "hablados sin cierre perdidos", "renuentes_sin_cierre_perdidos"),
        "definicion": "PERDIDO hoy que habló con nosotros (CLIENTE CONTACTADO sin web/FB/IG, sin cuelga ni encuesta; MySql + "
                      "respaldo Salesforce, toda la historia) y nunca firmó acuerdo no anulado ni pagó; primero los que alguna "
                      "vez quedaron RENUENTE o NO INTERESADO, luego más días con conversación, luego mayor saldo",
        "orden": [("Renuente_o_no_interesado", False), ("Dias_con_conversacion", False), ("Saldo_capital", False)],
        "desde": 3650,
        "decidido": "16/12/2026",
    },
    "localizados": {
        "archivo": "localizados.sql", "titulo": "Localizados",
        "palabras": ("localizados", "localizado", "clientes localizados", "localizados con telefono de contacto",
                     "localizados con teléfono de contacto"),
        "definicion": "estado de contacto de hoy en el intradía = LOCALIZADO (localizado_historico), sin acuerdo ni pago "
                      "este mes (@desde = 1.º del mes; acuerdos viejos se quedan); teléfono de contacto o el del modelo",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "01/12/2026",
    },
    "localizados_castigo": {
        "archivo": "localizados.sql", "titulo": "Localizados_menor_castigo",
        "palabras": ("localizados menor castigo", "localizados castigo", "castigo mas bajo", "castigo más bajo",
                     "localizados_castigo"),
        "definicion": "igual que localizados, ordenados por menos meses de castigo (TiempoCastigo__c del intradía) primero; "
                      "con --limite N quedan los N de castigo más reciente",
        "orden": [("Meses_castigo", True)],
        "decidido": "02/12/2026",
    },
    "loc_perd_mayor_saldo": {
        "archivo": "loc_perd_mayor_saldo.sql", "titulo": "Loc_perd_mayor_saldo",
        "palabras": ("localizados o perdidos de mayor saldo", "mayor saldo capital", "saldo capital mas alto",
                     "saldo capital más alto", "loc_perd_mayor_saldo"),
        "definicion": "estado de contacto de hoy en el intradía = LOCALIZADO o PERDIDO, sin acuerdo ni pago este mes "
                      "(@desde = 1.º del mes; acuerdos viejos se quedan), ordenados por Saldo_Capital_cliente de mayor a menor; "
                      "con --limite N quedan los N de mayor saldo",
        "orden": [("Saldo_capital", False)],
        "decidido": "14/12/2026",
    },
    "tiempo_hablado": {
        "archivo": "tiempo_hablado.sql", "titulo": "Tiempo_hablado",
        "palabras": ("tiempo hablado", "tiempo_hablado", "hablado", "base de tiempo hablado"),
        "definicion": "llamada del marcador en el skill --skill con más de 20 s hablados (toda la historia hasta @hasta) cuya "
                      "gestión de esa llamada es CLIENTE CONTACTADO sin cuelga/no contesta/apagado/tercero/encuesta/acuerdo "
                      "vigente/pago; salen los que firmaron acuerdo o pagaron desde @desde; operador con --operadores",
        "orden": [("Fecha_llamada", False)],
        "requiere": ("skill",),
        "decidido": "02/12/2026",
    },
    "localizados_mes_pasado": {
        "archivo": "localizados_mes_pasado.sql", "titulo": "Localizados_mes_pasado",
        "palabras": ("recien localizados del mes pasado", "localizados_mes_pasado"),
        "definicion": "primer contacto (Fecha_Primer_contacto) entre @desde y @hasta; salen acuerdo o pago desde @desde",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "11/12/2026",
    },
    "tiempo_hablado_corto": {
        "archivo": "tiempo_hablado_corto.sql", "titulo": "Tiempo_hablado_1a10",
        "palabras": ("tiempo hablado 1 a 10", "tiempo_hablado_corto"),
        "definicion": "como tiempo_hablado pero 1-10 s hablados y cualquier skill",
        "orden": [("Fecha_llamada", False)],
        "decidido": "11/12/2026",
    },
    "otras_prioridades_6m": {
        "archivo": "otras_prioridades_6m.sql", "titulo": "OP_ultimos_meses",
        "palabras": ("otras prioridades de los ultimos meses", "otras prioridades ultimos 6 meses", "otras_prioridades_6m"),
        "definicion": "«Otras prioridades» como mejor gestión del mes en algún mes desde el de @desde (cierres mensuales + mes en curso); "
                      "salen acuerdo o pago de este mes (@desde = 1.º del primer mes de la ventana)",
        "orden": [("Mes_ultima_OP", False), ("Fecha_ultimo_contacto", False)],
        "decidido": "15/12/2026",
    },
    "op_telefono_observacion": {
        "archivo": "op_telefono_observacion.sql", "titulo": "OP_tel_observacion",
        "palabras": ("otras prioridades telefono de la observacion", "otras prioridades teléfono de la observación",
                     "op con telefono de la observacion", "telefono de la observacion", "teléfono de la observación"),
        "definicion": "gestión «Otras prioridades» desde @desde (cualquier canal); teléfono = el escrito en la observación de su "
                      "OP más reciente que lo tenga (sin tutela, lista negra ni bloqueados), con la fecha de esa OP; "
                      "sin acuerdo ni pago este mes",
        "orden": [("Fecha_prioridad", False)],
        "telefono": "propio",
        "decidido": "17/12/2026",
    },
    "nuevos_localizados_u_op": {
        "archivo": "nuevos_localizados_u_op.sql", "titulo": "Nuevos_loc_u_OP",
        "palabras": ("nuevos localizados u otras prioridades", "nuevos localizados o otras prioridades",
                     "nuevos localizados", "nuevo localizado", "nuevos_localizados_u_op"),
        "definicion": "nuevo localizado (Fecha_Primer_contacto >= @desde) u «Otras prioridades» como mejor gestión del mes "
                      "en algún mes desde el de @desde (cierres mensuales + mes en curso); salen los que firmaron acuerdo o "
                      "pagaron desde @desde (@desde = hoy − 90 días)",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "02/12/2026",
    },
    "carteras_saldo": {
        "archivo": "carteras_saldo.sql", "titulo": "Carteras_saldo",
        "palabras": ("carteras por saldo", "carteras con contacto localizado y perdido", "carteras_saldo"),
        "definicion": "Entidad_principal en ITAU2, BBVA, BANCO DE BOGOTA5/6/7, BANCOLOMBIA3P1/P2, BANCOLOMBIA con saldo capital > 10 M "
                      "y contacto desde @desde, LOCALIZADO o PERDIDO hoy; sin acuerdo no anulado ni pago desde @desde",
        "orden": [("Orden_grupo", True), ("Saldo_capital", False)],
        "decidido": "21/12/2026",
    },
    "perdidos_saldo": {
        "archivo": "perdidos_saldo.sql", "titulo": "Perdidos_saldo",
        "palabras": ("perdidos por saldo", "perdidos de mayor saldo", "saldos mayores de perdidos", "perdidos_saldo"),
        "definicion": "estado de contacto de hoy = PERDIDO, sin acuerdo no anulado ni pago desde @desde; orden por saldo capital "
                      "de mayor a menor (con --limite N, los N de mayor saldo)",
        "orden": [("Saldo_capital", False)],
        "decidido": "21/12/2026",
    },
    "sin_contacto_mes": {
        "archivo": "sin_contacto_mes.sql", "titulo": "Sin_contacto_mes",
        "palabras": ("sin contacto este mes", "sin contacto en el mes", "todo sin contacto", "sin_contacto_mes"),
        "definicion": "todo cliente del intradía cuyo último contacto efectivo es antes del 1.º del mes en curso o que nunca "
                      "tuvo contacto; salen los que firmaron acuerdo o pagaron desde @desde (@desde = 1.º del mes)",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "16/12/2026",
    },
    "nuevos_localizados_sin_contacto_mes": {
        "archivo": "nuevos_localizados_sin_contacto_mes.sql", "titulo": "Nuevos_loc_sin_contacto_mes",
        "palabras": ("nuevos localizados sin contacto", "nuevos localizados sin contacto en el mes",
                     "nuevos localizados sin contacto este mes", "nuevos_localizados_sin_contacto_mes"),
        "definicion": "nuevo localizado (Fecha_Primer_contacto >= @desde) con último contacto efectivo antes del 1.º del mes "
                      "en curso (sin contacto este mes); salen los que firmaron acuerdo o pagaron desde @desde "
                      "(@desde = hoy − 90 días)",
        "orden": [("Fecha_ultimo_contacto", False)],
        "decidido": "09/12/2026",
    },
    "contactados_meses_anteriores": {
        "archivo": "contactados_meses_anteriores.sql", "titulo": "Contactados_meses_ant_sin_contacto",
        "palabras": ("contactados meses anteriores", "contacto de octubre y noviembre", "contacto de noviembre y octubre",
                     "contactados los dos meses anteriores sin contacto este mes", "super seguro", "súper seguro",
                     "recontacto seguro", "contactados_meses_anteriores"),
        "definicion": "contacto efectivo en el mes anterior (2+ días) Y en el de antes, ninguno desde @desde, sin acuerdo ni "
                      "pago desde @desde (@desde = 1.º del mes; acuerdos viejos se quedan); Nivel 1 = 3+ días el mes "
                      "anterior (~54 % de contacto si se marca), Nivel 2 = 2 días (~41 %)",
        "orden": [("Nivel", True), ("Dias_contacto_mes_anterior", False), ("Intentos_marcador_este_mes", True)],
        "decidido": "11/12/2026",
    },
    "op_asesoras": {
        "archivo": "op_asesoras.sql", "titulo": "OP_asesoras_Emily_Carol_Angela",
        "palabras": ("op asesoras", "otras prioridades por asesora", "contacto de emili", "contacto de emily",
                     "op_asesoras"),
        "definicion": "todo contacto efectivo entre @desde y @hasta de Emily González Osorio, Carol Calderón o Angela "
                      "Cadavid (sin No contesta, fallas, reclamo, acuerdo cumplido), para pasarlo a otro asesor; salen "
                      "acuerdo y pago del mes",
        "orden": [("Asesora", True), ("Explicacion", True), ("Fecha_gestion", False)],
        "decidido": "11/12/2026",
    },
    "contacto_asegurado": {
        "archivo": "contacto_asegurado.sql", "titulo": "Contacto_asegurado",
        "palabras": ("contacto asegurado", "asegurar contacto", "asegurar el contacto", "los que mas contestan",
                     "los que más contestan", "contacto_asegurado"),
        "definicion": "contacto efectivo (gestiones, sin web) entre @desde y @hasta (por defecto últimos 10 días); más días "
                      "contactado primero; salen último contacto renuente/no interesado, tercero, NO PERTENECE después del "
                      "contacto y acuerdo o pago desde el 1.º del mes",
        "orden": [("Dias_contactado", False), ("Fecha_ultimo_contacto", False), ("Contactos_efectivos", False)],
        "desde": 10,
        "decidido": "10/12/2026",
    },
    "contacto_historico_sin_contacto_mes": {
        "archivo": "contacto_historico_sin_contacto_mes.sql", "titulo": "Contacto_historico_sin_contacto_mes",
        "palabras": ("contacto asegurado sin contacto", "contacto historico", "contacto histórico",
                     "asegurar contacto por historia", "contacto_historico_sin_contacto_mes"),
        "definicion": "contacto efectivo entre @desde y @hasta (por defecto los 6 meses cerrados) y SIN contacto este mes; más "
                      "meses contactado primero; salen último contacto renuente/no interesado, tercero, NO PERTENECE después del "
                      "contacto, acuerdo o pago este mes y acuerdo abierto hoy; solo celular",
        "orden": [("Meses_contactado", False), ("Dias_contactado", False), ("Fecha_ultimo_contacto", False)],
        "desde": "6meses", "hasta": "fin_mes_anterior", "solo_celular": True,
        "decidido": "11/12/2026",
    },
    "voluntad_pago_2026": {
        "archivo": "voluntad_pago_2026.sql", "titulo": "Voluntad_pago_sin_contacto_mes",
        "palabras": ("voluntad de pago", "voluntad de pago sin contacto", "voluntad de pago del año",
                     "voluntad de pago del ano", "voluntad_pago_2026"),
        "definicion": "en algún mes entre @desde y @hasta el último contacto efectivo del mes (gestiones) quedó «En negociación "
                      "con voluntad de pago»; salen contacto u «Otras prioridades» este mes, acuerdo o pago este mes y acuerdo "
                      "abierto hoy; último contacto más antiguo primero",
        "orden": [("Fecha_ultimo_contacto", True)],
        "decidido": "11/12/2026",
    },
    "mant_especial_localizados": {
        "archivo": "mant_especial_localizados.sql", "titulo": "Mant_especial_localizados",
        "palabras": ("mantenimiento especial localizados", "moras altas localizados", "mant_especial_localizados"),
        "definicion": "Intradia_Mantenimiento: MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS, sin AsesorConfirmacion, "
                      "mora != -99, localizado_historico = LOCALIZADO, sin acuerdo ni pago desde @desde; menos barridos del mes primero",
        "orden": [("Num_Barridos_mes", True), ("Total_Barridos", True)],
        "decidido": "02/12/2026",
    },
    "mant_especial_perdidos": {
        "archivo": "mant_especial_perdidos.sql", "titulo": "Mant_especial_perdidos",
        "palabras": ("mantenimiento especial perdidos", "moras altas perdidos", "mant_especial_perdidos"),
        "definicion": "Intradia_Mantenimiento: MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS, sin AsesorConfirmacion, "
                      "mora != -99, localizado_historico = PERDIDO, sin acuerdo ni pago desde @desde; menos barridos del mes primero",
        "orden": [("Num_Barridos_mes", True), ("Total_Barridos", True)],
        "decidido": "02/12/2026",
    },
    "campanas_pm": {
        "archivo": "campanas_pm.sql", "titulo": "Campanas_PM",
        "palabras": ("campanas pm", "campañas pm", "campana pm", "campaña pm", "franja tarde", "contactados en la tarde",
                     "campanas_pm"),
        "definicion": "Intradia_Mantenimiento (MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS) sin AsesorConfirmacion, "
                      "mora != -99, último contacto antes de @desde y la mayoría "
                      "de sus días con contacto por llamada (toda la historia) en la tarde 12:00–17:59; sin acuerdo ni pago desde "
                      "@desde; teléfono = el del último contacto en la tarde",
        "orden": [("Fecha_ultimo_contacto_tarde", False)],
        "telefono": "propio",   # la entrada trae su columna Telefono (no se usa la estrategia de Esteban)
        "decidido": "07/12/2026",
    },
    "pm_mismo_corte": {
        "archivo": "pm_mismo_corte.sql", "titulo": "PM_mismo_corte",
        "palabras": ("pm mismo corte", "franja pm a corte del mismo dia", "franja pm a corte del mismo día", "pm_mismo_corte"),
        "definicion": "contacto efectivo por llamada en la tarde 12:00–17:59 del día 1 al día de @hasta en el mes anterior o "
                      "en el de antes, sin contacto desde @desde, sin acuerdo ni pago desde @desde; teléfono = último contacto en la tarde "
                      "que se pueda marcar (sin tutela, lista negra, equivocado, desconectado, ajeno ni fuera de familia)",
        "orden": [("Dias_tarde_mes_anterior", False), ("Dias_tarde_mes_antes", False)],
        "telefono": "propio",
        "decidido": "15/12/2026",
    },
}


def buscar(nombre: str) -> str:
    n = nombre.strip().lower().replace("-", "_")
    if n in CATALOGO:
        return n
    for k, v in CATALOGO.items():
        if n in v["palabras"] or n.replace("_", " ") in v["palabras"]:
            return k
    sys.exit(f"«{nombre}» no está en el catálogo. Opciones: {', '.join(CATALOGO)}")


def sql_grupo(col: str) -> str:
    import ciclo as ci
    return ci._sql_grupo(col).replace("'SATELITES'", "'EXTERNOS'")


def sql_base(clave: str) -> str:
    from filtro_cartera import TABLA_FALLECIDOS
    with open(os.path.join(AQUI, CATALOGO[clave]["archivo"]), encoding="utf-8") as f:
        q = f.read()
    q = "\n".join(l for l in q.splitlines() if not l.lstrip().startswith("--")).strip().rstrip(";")
    return f"""
WITH q AS (
{q}
),
i AS (
  SELECT Contacto__c, Operado_Por__c, Altura_mora, Saldo_Capital_cliente, Estado_Acuerdo_Pago_1, Fecha_Ultimo_contacto, Canal_Ult_Contacto
  FROM `{P}.Campanas.Campanas_intradia`
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
),
fal AS (SELECT DISTINCT TRIM(Contacto__c) AS cli FROM `{TABLA_FALLECIDOS}` WHERE Contacto__c IS NOT NULL),
pys AS (SELECT DISTINCT Contacto__c FROM `{P}.Temporal.Omnic_Acuerdos_Ultima`
        WHERE IFNULL(Contacto__c, '') != '' AND UPPER(IFNULL(Estado__c, '')) LIKE '%PYS%'),
hoy AS (
  SELECT DISTINCT ID_ContactoSalesforce AS cli FROM `{P}.MySql.qnt_GestionOportunidad`
  WHERE DATE(ges_fechaGestion) = @hoy AND UPPER(ges_estadoContacto) IN ('CLIENTE CONTACTADO', 'CLIENTE_CONTACTADO')
    AND UPPER(IFNULL(ges_canal, '')) NOT IN {WEB} AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM q)
)
SELECT q.*, i.Saldo_Capital_cliente AS Saldo_capital, i.Operado_Por__c AS Operador, {sql_grupo('i.Operado_Por__c')} AS Operacion,
  CASE WHEN fal.cli IS NOT NULL THEN 'fallecido'
       WHEN i.Contacto__c IS NULL THEN 'no está en el intradía'
       WHEN UPPER(TRIM(IFNULL(i.Operado_Por__c, ''))) = 'PAZ_SALVO' OR pys.Contacto__c IS NOT NULL
            OR UPPER(IFNULL(i.Estado_Acuerdo_Pago_1, '')) LIKE '%PYS%' THEN 'paz y salvo / PYS'
       WHEN IFNULL(i.Altura_mora, 0) = -99 THEN 'mora -99'
       WHEN IFNULL(i.Saldo_Capital_cliente, 0) <= 0 THEN 'saldo 0'
  END AS fuera_estandar,
  (hoy.cli IS NOT NULL OR (DATE(i.Fecha_Ultimo_contacto) = @hoy AND UPPER(IFNULL(i.Canal_Ult_Contacto, '')) NOT IN {WEB})) AS contacto_hoy
FROM q
LEFT JOIN i ON i.Contacto__c = q.Contacto__c
LEFT JOIN pys ON pys.Contacto__c = q.Contacto__c
LEFT JOIN fal ON fal.cli = TRIM(q.Contacto__c)
LEFT JOIN hoy ON hoy.cli = q.Contacto__c
"""


ESPERA_DESCARGA = 45   # s; una descarga sana de estas bases tarda 1–3 s


def traer(client, sql: str, params: list):
    """Corre la consulta y baja el resultado con límite de tiempo (30/11/2026: sin Storage API la descarga va por HTTP y,
    si la red corta la conexión a mitad de camino (SSL EOF), se quedaba ~2,5 min esperando). Si la descarga se pasa de
    ESPERA_DESCARGA o falla, la repite leyendo la tabla de resultados del mismo trabajo: no vuelve a correr la consulta
    ni lee más GB."""
    import concurrent.futures as cf
    from google.cloud import bigquery
    import time
    t0 = time.time()
    for intento in range(2):
        try:
            # envío: sano < 5 s; si la red lo deja colgado, la librería lo reintenta sola al pasar este límite
            job = client.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=params), timeout=10)
            t1 = time.time()
            job.result(timeout=300)
            t2 = time.time()
            break
        except Exception as e:
            if intento:
                raise
            print(f"  (la consulta falló por la red: {type(e).__name__}; se repite una vez)")
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        for intento in range(3):
            if intento == 0:
                fut = ex.submit(lambda: job.to_dataframe(create_bqstorage_client=False))
            else:
                fut = ex.submit(lambda: client.list_rows(job.destination, timeout=30).to_dataframe(create_bqstorage_client=False))
            try:
                df = fut.result(timeout=ESPERA_DESCARGA)
                t3 = time.time()
                if t3 - t0 > 15:
                    print(f"  (lento: enviar {t1 - t0:.0f} s · BigQuery {t2 - t1:.0f} s · descargar {t3 - t2:.0f} s)")
                return df, job
            except Exception as e:
                motivo = "se demoró más de %d s" % ESPERA_DESCARGA if isinstance(e, cf.TimeoutError) else type(e).__name__
                print(f"  (la descarga {motivo}; se repite sin volver a correr la consulta)")
        raise RuntimeError("No se pudo bajar el resultado de BigQuery después de 3 intentos (revisar la red).")


def telefonos(client, clis: list):
    """Teléfono de la estrategia de Esteban para estos clientes (una consulta, ~10 GB, ~15 s)."""
    from google.cloud import bigquery
    argv, sys.argv = sys.argv, [sys.argv[0]]
    spec = importlib.util.spec_from_file_location("sim", os.path.join(RAIZ, "consultas", "telefonos_intradia_simulacion.py"))
    sim = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sim)
    sys.argv = argv
    sql = "WITH i AS" + sim.SQL.split(" AS\nWITH i AS", 1)[1]
    sql = sql.replace(f"FROM `{sim.P}.Campanas.Campanas_intradia` GROUP BY 1",
                      f"FROM `{sim.P}.Campanas.Campanas_intradia` WHERE Contacto__c IN UNNEST(@clis) GROUP BY 1", 1)
    assert "UNNEST(@clis)" in sql, "cambió telefonos_intradia_simulacion.py: revisar el recorte"
    t, j = traer(client, sql, [bigquery.ArrayQueryParameter("clis", "STRING", clis)])
    si = lambda x: bool(x) if x is not None and x == x and str(x) != "<NA>" else False   # bool de numpy / NA de pandas
    t["Tipo_telefono"] = [
        "relleno (solo llamada)" if si(r) else (f"contacto {tt}" if si(tc) else "modelo")
        for r, tc, tt in zip(t["n1_relleno"], t["n1_es_tc"], t["tc_tipo"])]
    return t.rename(columns={"n1": "Telefono"})[["Contacto__c", "Telefono", "Tipo_telefono", "localizado_historico"]], j


def _gb(j) -> float:
    return round((j.total_bytes_processed or 0) / 1e9, 1)


def main():
    ap = argparse.ArgumentParser(description="Bases del catálogo (/bases)")
    ap.add_argument("nombre", help="clave o palabra clave del catálogo, o «lista»")
    ap.add_argument("--operaciones", default="", help="separadas por coma (vacío = todas las 6)")
    ap.add_argument("--desde", help="AAAA-MM-DD (por defecto 1.º del mes)")
    ap.add_argument("--hasta", help="AAAA-MM-DD (por defecto ayer)")
    ap.add_argument("--conteo", action="store_true", help="solo cuenta (sin teléfono ni Excel)")
    ap.add_argument("--con-contactados-hoy", action="store_true", help="no quitar los contactados hoy")
    ap.add_argument("--sql", action="store_true", help="solo imprimir el SQL")
    ap.add_argument("--skill", default="", help="skill del marcador (@skill), para las entradas que lo piden")
    ap.add_argument("--limite", type=int, default=0, help="deja solo los N primeros según el orden de la entrada (0 = todos)")
    ap.add_argument("--operadores", default="", help="Operado_Por__c del intradía separados por coma (vacío = todos)")
    a = ap.parse_args()

    if a.nombre == "lista":
        for k, v in CATALOGO.items():
            print(f"{k:20} {', '.join(v['palabras'])}\n{'':20} {v['definicion']} (decidido {v['decidido']})")
        return
    clave = buscar(a.nombre)
    cat = CATALOGO[clave]
    hoy = date.today()
    # valores por defecto: los de la entrada del catálogo («hoy») o 1.º del mes y ayer
    if a.desde:
        desde = date.fromisoformat(a.desde)
    elif cat.get("desde") == "hoy":
        desde = hoy
    elif isinstance(cat.get("desde"), int):  # días hacia atrás desde hoy
        desde = hoy - timedelta(days=cat["desde"])
    elif cat.get("desde") == "6meses":  # 1.º del mes, 6 meses atrás (ventana de meses cerrados)
        m = hoy.year * 12 + hoy.month - 1 - 6
        desde = date(m // 12, m % 12 + 1, 1)
    else:
        desde = hoy.replace(day=1)
    if a.hasta:
        hasta = date.fromisoformat(a.hasta)
    elif cat.get("hasta") == "hoy":
        hasta = hoy
    elif cat.get("hasta") == "fin_mes_anterior":
        hasta = hoy.replace(day=1) - timedelta(days=1)
    else:
        hasta = hoy - timedelta(days=1)
    ops = [o.strip().upper() for o in a.operaciones.split(",") if o.strip()] or list(OPERACIONES)
    malas = [o for o in ops if o not in OPERACIONES]
    if malas:
        sys.exit(f"Operación desconocida: {malas}. Opciones: {', '.join(OPERACIONES)}")
    if "skill" in cat.get("requiere", ()) and not a.skill.strip():
        sys.exit(f"«{clave}» necesita --skill (p. ej. --skill 9047)")
    opers = [o.strip().upper() for o in a.operadores.split(",") if o.strip()]
    sql = sql_base(clave)
    if a.sql:
        print(sql)
        return

    from google.cloud import bigquery
    from conexion_bigquery import get_bigquery_client
    t0 = time.time()
    client = get_bigquery_client()
    params = [bigquery.ScalarQueryParameter("desde", "DATE", desde), bigquery.ScalarQueryParameter("hasta", "DATE", hasta),
              bigquery.ScalarQueryParameter("hoy", "DATE", hoy)]
    if a.skill.strip():
        params.append(bigquery.ScalarQueryParameter("skill", "STRING", a.skill.strip()))
    d, j = traer(client, sql, params)
    print(f"{clave}: {cat['definicion']}")
    print(f"Periodo {desde} a {hasta} · operaciones {', '.join(ops)}"
          + (f" · skill {a.skill.strip()}" if a.skill.strip() else "")
          + (f" · operadores {', '.join(opers)}" if opers else "") + f" · leyó {_gb(j)} GB")
    print(f"Cumplen la definición (todas las operaciones): {len(d)}")
    d = d[d["Operacion"].isin(ops)]
    print(f"En las operaciones pedidas: {len(d)}")
    if opers:
        d = d[d["Operador"].fillna("").str.strip().str.upper().isin(opers)]
        print(f"De los operadores pedidos: {len(d)}")
    for motivo, n in d["fuera_estandar"].value_counts().items():
        print(f"  salen {motivo}: {n}")
    d = d[d["fuera_estandar"].isna()]
    if not a.con_contactados_hoy and cat.get("quitar_contactados_hoy", True):
        print(f"  salen contactados hoy: {int(d['contacto_hoy'].sum())}")
        d = d[~d["contacto_hoy"]]
    print(f"Quedan: {len(d)}  " + " · ".join(f"{k} {v}" for k, v in d["Operacion"].value_counts().items()))
    if a.conteo or d.empty:
        print(f"({time.time() - t0:.0f} s)")
        return

    import pandas as pd
    if cat.get("telefono") == "propio":   # la entrada ya trae el teléfono (p. ej. el del contacto en la tarde)
        b = d.copy()
        b["Tipo_telefono"], b["localizado_historico"] = "de la entrada", None
        sin = int(b["Telefono"].isna().sum())
        print("Teléfono: el de la entrada" + (f" · salen sin teléfono: {sin}" if sin else ""))
    else:
        t, jt = telefonos(client, d["Contacto__c"].tolist())
        b = d.merge(t, on="Contacto__c", how="left")
        sin = int(b["Telefono"].isna().sum())
        print(f"Teléfono (leyó {_gb(jt)} GB): " + " · ".join(f"{k} {v}" for k, v in b["Tipo_telefono"].value_counts().items())
              + (f" · salen sin teléfono: {sin}" if sin else ""))
    b = b[b["Telefono"].notna()]
    if cat.get("solo_celular"):
        cel = b["Telefono"].astype(str).str.replace(r"\D", "", regex=True).str[-10:].str.match(r"^3\d{9}$")
        print(f"  salen sin celular (fijo u otro): {int((~cel).sum())}")
        b = b[cel]
    if a.limite and len(b) > a.limite:
        cols = [c for c, _ in cat["orden"]] + ["Contacto__c"]
        b = b.sort_values(cols, ascending=[x for _, x in cat["orden"]] + [True]).head(a.limite)
        print(f"Límite: quedan los {a.limite} primeros por {', '.join(c for c, _ in cat['orden'])}")
    cols_orden = ["Operacion", "Operador"] + [c for c, _ in cat["orden"]] + ["Contacto__c"]
    asc = [True, True] + [x for _, x in cat["orden"]] + [True]
    b = b.sort_values(cols_orden, ascending=asc).reset_index(drop=True)
    b.insert(0, "Consecutivo", range(1, len(b) + 1))
    base = ["Consecutivo", "Telefono", "Contacto__c", "Operador", "Operacion"]
    detalle = base + ["Tipo_telefono", "localizado_historico"] + [
        c for c in b.columns if c not in base + ["Tipo_telefono", "localizado_historico", "fuera_estandar", "contacto_hoy"]]
    etiqueta = "_".join(opers) if opers else ("_".join(ops) if len(ops) < len(OPERACIONES) else "TODAS")
    if a.skill.strip():
        etiqueta = f"skill{a.skill.strip()}_{etiqueta}"
    nombre = f"{cat['titulo']}_{etiqueta}_{desde.strftime('%d-%m')}_a_{hasta.strftime('%d-%m')}_{hoy.strftime('%d-%m-%Y')}.xlsx"
    ruta = os.path.join(os.path.expanduser("~"), "Downloads", nombre)
    with pd.ExcelWriter(ruta) as w:
        b[base].to_excel(w, sheet_name="Base", index=False)
        b[detalle].to_excel(w, sheet_name="Detalle", index=False)
    print(f"BASE: {len(b)} clientes · " + " · ".join(f"{k} {v}" for k, v in b["Operacion"].value_counts().items()))
    print(f"Excel: {ruta}")
    print(f"({time.time() - t0:.0f} s)")


if __name__ == "__main__":
    main()
