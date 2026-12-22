"""
parrilla_web.py — SMS › Parrilla, Apoyos, En vivo y Resultados (jcdelgadillo 18/12/2026).

Reglas puras en parrilla_omnic.py, tablas y consultas en parrilla_bq.py. Aquí la pantalla:

  - Parrilla: las líneas del día (Mensajeria.Omnic_Parrilla). «Revisar» lee la base de la línea
    y aplica, en orden: filtro de cartera (siempre; si no se puede leer no se carga), ley de
    contacto, datos que pide el texto, bancos excluidos, tutelas / lista negra, quien ya recibió
    un SMS hoy (Infobip cada 5 min + lo enviado desde Omnic) y repetidos. Muestra cuántos quedan,
    por qué salen los demás y cómo le llega a los primeros. «Cargar» manda lo revisado por la
    API de COCOM (Infobip) o de Raptor, en un hilo, por bloques de 5.000. Solo Admin y los
    usuarios de config.json mensajeria.cargadores; nunca fuera del horario de contacto; en la
    copia de prueba la API se niega (no sale nada).
  - Apoyos: Excel + texto + ID → una línea «apoyo» del día con su base y su control. La puede
    subir y cargar Comercial (decidido 18/12/2026).
  - En vivo: cada línea del día con lo que salió (desde Omnic o por fuera), entregados y
    respuestas del día frente al control.
  - Resultados: por línea y CTA en un periodo (parrilla_bq.resultados).

Se instala desde app.py con parrilla_web.instalar(app, bq=lambda: cliente).
"""
import io
import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta

import pytz
from flask import g, jsonify, render_template, request, send_file

import mensajeria as mj
import parrilla_bq as pbq
import parrilla_omnic as po
import registro_logs
from backend import app as _app, db
from database import AjusteMensajeria, CargueParrilla
from modo_prueba import es_copia_prueba

logger = logging.getLogger(__name__)
TZ = pytz.timezone("America/Bogota")
RAIZ = os.path.dirname(os.path.abspath(__file__))
BLOQUE = 5000                  # SMS por llamada a la API de COCOM (progreso y poder detener)
MINUTOS_REVISION = 30          # lo revisado se puede cargar durante 30 min
CACHE_SEGUNDOS = 600
MAX_FILAS_APOYO = 300000
SCOPE_SHEETS = "https://www.googleapis.com/auth/spreadsheets"

_bq = None
_preparados = {}               # linea_id → {"token", "filas", "expira", "resumen"}
_candado = threading.Lock()
_cache = {}
_detener = set()               # ids de cargue que se pidió detener


def _ahora():
    return datetime.now(TZ).replace(tzinfo=None)


def _usuario():
    u = g.get("usuario") if g else None
    return getattr(u, "usuario", "") or ""


def _nombre_usuario() -> str:
    """Nombre del usuario de Omnic que está en la sesión (o su usuario si no tiene nombre)."""
    u = g.get("usuario") if g else None
    return (getattr(u, "nombre", "") or "").strip() or _usuario()


def _perfil():
    u = g.get("usuario") if g else None
    return getattr(u, "perfil", "") or ""


def _config():
    try:
        with open(os.path.join(RAIZ, "config.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _conf_mensajeria():
    return _config().get("mensajeria") or {}


def puede_cargar(apoyo=False) -> bool:
    """Admin siempre; los de mensajeria.cargadores; en Apoyos también Comercial."""
    perfil = _perfil()
    if perfil == "admin":
        return True
    if _usuario().lower() in {str(x).strip().lower() for x in _conf_mensajeria().get("cargadores") or []}:
        return True
    return apoyo and perfil == "comercial"


def es_admin() -> bool:
    return _perfil() == "admin"


def _no_puede():
    return jsonify({"success": False, "message": "Tu usuario no puede cargar mensajería. Pídeselo a un Admin."}), 403


def _ajuste(clave, defecto=""):
    fila = AjusteMensajeria.query.filter_by(clave=clave).first()
    return fila.valor if fila else defecto


def _guardar_ajuste(clave, valor):
    fila = AjusteMensajeria.query.filter_by(clave=clave).first()
    if not fila:
        fila = AjusteMensajeria(clave=clave)
        db.session.add(fila)
    fila.valor, fila.usuario, fila.actualizado = valor, _usuario(), _ahora()


def _fecha_arg(nombre="fecha", defecto=None):
    try:
        return datetime.strptime(request.args.get(nombre) or "", "%Y-%m-%d").date()
    except ValueError:
        return defecto or _ahora().date()


def _con_cache(clave, funcion, refrescar=False):
    ahora = time.time()
    if not refrescar and clave in _cache and ahora - _cache[clave][0] < CACHE_SEGUNDOS:
        return _cache[clave][1]
    valor = funcion()
    _cache[clave] = (ahora, valor)
    return valor


def _linea_json(l, cargues=None):
    texto = l.get("texto") or ""
    salida = {k: l.get(k) for k in ("linea_id", "fecha", "tipo", "familia", "hilo", "operacion", "campana", "canal",
                                    "proveedor", "id_campana", "id_mensaje", "cta", "texto", "presentacion", "link",
                                    "pct_control", "clientes", "control", "solicitado_por", "notas", "origen", "estado",
                                    "creado_por", "fila_sheet", "seccion", "query", "caracteristicas", "objetivo",
                                    "semana", "dia", "pt", "enviado", "dias_enviados", "estrategia", "aprobado_por",
                                    "aprobado_en", "motivo_rechazo")}
    salida["largo"] = po.largo_estimado(texto) if texto else 0   # [link] = 23 (Infobip lo acorta)
    salida["errores"] = po.errores_linea(l)
    salida["link_final"] = po.link_de(l.get("cta"), l.get("link"))
    salida["cargues"] = cargues or []
    return salida


def _incluye_ya_recibieron(linea) -> bool:
    """El apoyo se armó con «enviar también a quienes ya recibieron SMS hoy»."""
    try:
        return bool(json.loads(linea.get("estrategia") or "{}").get("incluir_ya_recibieron"))
    except (ValueError, AttributeError):
        return False


def _texto_estado(linea) -> str:
    estado = linea.get("estado")
    if estado == "por_aprobar":
        return "Este apoyo todavía no está aprobado: lo aprueba un Admin."
    if estado == "rechazada":
        return "Este apoyo no se aprobó" + (f": {linea['motivo_rechazo']}" if linea.get("motivo_rechazo") else ".")
    return "Esta línea está anulada."


def _cargue_json(c):
    return {"id": c.id, "proveedor": c.proveedor, "estado": c.estado, "a_enviar": c.a_enviar or 0,
            "enviados": c.enviados or 0, "fallidos": c.fallidos or 0, "error": c.error or "",
            "usuario": c.usuario or "", "inicio": c.inicio.strftime("%I:%M %p").lstrip("0") if c.inicio else "",
            "fin": c.fin.strftime("%I:%M %p").lstrip("0") if c.fin else "", "bitacora": c.bitacora or ""}


# ══════════════════════════════════════════════════════════════════════
# PARRILLA DEL DÍA
# ══════════════════════════════════════════════════════════════════════

def _parrilla_dia():
    dia = _fecha_arg()
    try:
        lineas = pbq.leer_lineas(_bq(), dia, con_anuladas=request.args.get("anuladas") == "1")
    except Exception as exc:
        logger.exception("[PARRILLA] leer líneas")
        return jsonify({"success": False, "message": f"No se pudo leer la parrilla: {exc}"}), 500
    cargues = {}
    for c in CargueParrilla.query.filter_by(fecha=dia.isoformat()).order_by(CargueParrilla.id).all():
        cargues.setdefault(c.linea_id, []).append(_cargue_json(c))
    bitacora = {}
    try:
        for r in pbq.leer_bitacora(_bq(), dia):
            bitacora.setdefault(r["linea_id"], []).append(r)
    except Exception:
        logger.exception("[PARRILLA] leer bitácora")
    salida = []
    for l in lineas:
        j = _linea_json(l, cargues.get(l["linea_id"]))
        j["bitacora"] = bitacora.get(l["linea_id"], [])
        salida.append(j)
    from horario_contacto import motivo_fuera_de_horario
    return jsonify({
        "success": True, "fecha": dia.isoformat(), "es_hoy": dia == _ahora().date(),
        "lineas": salida,
        "puede_cargar": puede_cargar(), "copia_prueba": es_copia_prueba(),
        "fuera_de_horario": motivo_fuera_de_horario(_ahora()) or "",
        "control": [x.get("nombre") or "Control" for x in (_config().get("infobip") or {}).get("numeros_control") or []],
        "sheet": _ajuste(f"parrilla_sheet:{dia:%Y-%m}"),
    })


def _guardar_linea():
    """POST /api/sms/parrilla/linea: crea o edita una línea (versión nueva). Admin o cargador."""
    if not puede_cargar():
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    try:
        fecha = datetime.strptime(datos.get("fecha") or "", "%Y-%m-%d").date()
    except ValueError:
        fecha = _ahora().date()
    previa = pbq.leer_linea(_bq(), datos["linea_id"]) if datos.get("linea_id") else {}
    if previa:
        fecha = po.fecha_de(previa["fecha"])
        datos = {**previa, **{k: v for k, v in datos.items() if v is not None}}
    linea = po.normalizar_linea(datos, fecha, previa.get("origen") or "omnic", _usuario())
    if linea["estado"] != "anulada":
        errores = po.errores_linea(linea) + _error_id(linea)
        if errores:
            return jsonify({"success": False, "message": " ".join(errores)}), 400
    pbq.guardar_lineas(_bq(), [linea])
    with _candado:
        _preparados.pop(linea["linea_id"], None)
    return jsonify({"success": True, "linea": _linea_json(linea)})


def _error_id(linea) -> list:
    """Un ID de mensaje sirve para un solo texto en el mes."""
    usados = pbq.ids_del_mes(_bq(), po.fecha_de(linea["fecha"]))
    texto = usados.get(linea["id_mensaje"])
    if texto is not None and " ".join(texto.split()) != " ".join(linea["texto"].split()):
        return [f"El ID {linea['id_mensaje']} ya se usó este mes con otro texto. Usa el siguiente: "
                f"{siguiente_id(linea['id_mensaje'], usados)}."]
    return []


def siguiente_id(id_mensaje, usados) -> str:
    """APODIG-PBX40 → el siguiente número libre del mes con ese prefijo (APODIG-PBX47)."""
    import re
    m = re.match(r"^(.*?)(\d+)$", id_mensaje or "")
    if not m:
        return id_mensaje
    prefijo, ancho = m.group(1), len(m.group(2))
    numeros = [int(x.group(1)) for u in usados for x in [re.match(rf"^{re.escape(prefijo)}(\d+)$", u)] if x]
    return f"{prefijo}{(max(numeros) + 1 if numeros else 1):0{ancho}d}"


# ══════════════════════════════════════════════════════════════════════
# REVISAR Y CARGAR
# ══════════════════════════════════════════════════════════════════════

def _formatos():
    from services.sms_excel import _fecha_texto, formato_miles, formato_porcentaje
    return {"Fecha de Pago 2": _fecha_texto, "Valor a pagar 2": formato_miles,
            "Valor Oferta Esp 2": formato_miles, "Porcentaje 2": formato_porcentaje}


def _completar_ley(filas):
    faltan = {f["Id Cliente"] for f in filas if f.get("Id Cliente") and not f.get("Ley Contacto")}
    if not faltan:
        return
    from services.sms_excel import consultar_intradia_sms
    intradia = consultar_intradia_sms(_bq(), faltan)
    for f in filas:
        i = intradia.get(f.get("Id Cliente"))
        if i is not None and not f.get("Ley Contacto"):
            f["Ley Contacto"] = mj._txt(i.get("LEY_CONTACTO"))


def _ya_recibieron_hoy(celulares, hoy):
    """Celulares que ya recibieron un SMS hoy: Infobip (cada 5 min, incluye COCOM a mano) + SmsLog de Omnic."""
    if not celulares:
        return set()
    from google.cloud import bigquery
    sql = f"""
SELECT DISTINCT SUBSTR(destino, -10) AS cel FROM `{pbq.TABLA_INFOBIP}`
WHERE sent_at >= TIMESTAMP(@hoy, 'America/Bogota') AND SUBSTR(destino, -10) IN UNNEST(@cels)
UNION DISTINCT
SELECT DISTINCT SUBSTR(telefono, -10) FROM `{pbq.TABLA_SMSLOG}`
WHERE DATE(fecha_envio, 'America/Bogota') = @hoy AND SUBSTR(telefono, -10) IN UNNEST(@cels)"""
    cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ScalarQueryParameter("hoy", "DATE", hoy),
                                                    bigquery.ArrayQueryParameter("cels", "STRING", sorted(celulares))])
    return {r.cel for r in _bq().query(sql, job_config=cfg).result()}


def preparar_linea(linea: dict, quitar_ya_hoy=True, base=None) -> dict:
    """La revisión completa de una línea. Lanza ValueError con un mensaje claro si no se puede.
    `base` = filas ya armadas (consolidado de Subir apoyo); si no, la base subida de la línea."""
    import filtro_cartera
    from services.sms_exclusiones import aplicar_exclusiones
    from services.sms_service import verificar_lista_negra
    from services.sms_excel import con_contacto

    errores = po.errores_linea(linea)
    if errores:
        raise ValueError(" ".join(errores))
    if linea.get("canal") == "MAIL":
        raise ValueError("Las líneas de correo todavía se cargan a mano en COCOM: usa «Archivo».")
    if base is None:
        base = pbq.leer_base(_bq(), linea, "envio")
    if not base:
        raise ValueError("La línea no tiene base subida. Súbela desde la skill /mensajeria o desde Apoyos.")
    hoy = _ahora().date()
    total = len(base)
    quitados = {}
    r = filtro_cartera.filtrar(_bq(), con_contacto(base))      # ErrorFiltroCartera: no se carga
    if r.get("quitados"):
        quitados["Filtro de cartera"] = r["quitados"]
    columnas = set()
    for f in r["filas"][:2000]:
        columnas.update(f.keys())
    mapeo = {c: c for c in mj.COLUMNAS_COCOM if c in columnas}
    envio = {"id_campana": linea.get("id_campana") or "", "id_mensaje": linea.get("id_mensaje") or "",
             "nombre": linea["campana"], "link": po.link_de(linea.get("cta"), linea.get("link"))}
    filas = mj.armar_filas(r["filas"], mapeo, "SMS", envio, _formatos())
    _completar_ley(filas)
    plantilla = po.plantilla_linea(linea)
    filas, excl = aplicar_exclusiones(filas, mj.variables_de(plantilla))
    for k, v in excl.items():
        quitados[k] = quitados.get(k, 0) + v
    cels = {f["Celular"] for f in filas if f.get("Celular")}
    bloqueados = verificar_lista_negra(_bq(), sorted(cels)) if cels else set()   # lanza si no puede leer
    ya = _ya_recibieron_hoy(cels, hoy) if quitar_ya_hoy else set()
    quedan, q2 = mj.separar(filas, "SMS", plantilla, {}, bloqueados, ya, quitar_ya_hoy)
    for k, v in q2.items():
        quitados[k] = quitados.get(k, 0) + v
    salida, partes = [], 0
    link = envio["link"]
    medir = (lambda t: po.partes_sms(t.replace(link, "x" * 23))) if link else po.partes_sms   # Infobip acorta el link
    for f in quedan:
        texto = mj.texto_mensaje(f, plantilla, {})
        partes += medir(texto)
        salida.append({"Celular": f["Celular"], "Mensaje": texto, "Id Cliente": f.get("Id Cliente", ""),
                       "Id Mensaje": envio["id_mensaje"], "Id Campaña": envio["id_campana"],
                       "Nombre Campaña": linea["campana"]})
    largos = [len(s["Mensaje"].replace(link, "x" * 23) if link else s["Mensaje"]) for s in salida]
    return {"filas": salida, "total": total, "quitados": quitados, "partes": partes,
            "dos_o_mas": sum(1 for s in salida if medir(s["Mensaje"]) > 1),
            "largo_max": max(largos) if largos else 0,
            "ejemplos": [{"celular": s["Celular"][:3] + "****" + s["Celular"][-3:], "texto": s["Mensaje"]}
                         for s in salida[:3]],
            "filtro_cartera": filtro_cartera.texto(r)}


def _revisar(linea_id):
    if not puede_cargar(apoyo=True):
        return _no_puede()
    linea = pbq.leer_linea(_bq(), linea_id)
    if not linea:
        return jsonify({"success": False, "message": "No existe esa línea."}), 404
    if linea.get("tipo") != "apoyo" and not puede_cargar():
        return _no_puede()
    if linea.get("estado") != "activa":
        return jsonify({"success": False, "message": _texto_estado(linea)}), 400
    datos = request.get_json(silent=True) or {}
    try:
        prep = preparar_linea(linea, datos.get("quitar_ya_hoy", not _incluye_ya_recibieron(linea)) not in (False, "false", 0))
    except Exception as exc:
        logger.warning(f"[PARRILLA] revisar {linea_id}: {exc}")
        return jsonify({"success": False, "message": str(exc)}), 400
    token = uuid.uuid4().hex
    with _candado:
        _preparados[linea_id] = {"token": token, "filas": prep["filas"],
                                 "expira": _ahora() + timedelta(minutes=MINUTOS_REVISION),
                                 "quitados": prep["quitados"], "total": prep["total"]}
    return jsonify({"success": True, "token": token, "cantidad": len(prep["filas"]), "total": prep["total"],
                    "quitados": prep["quitados"], "partes": prep["partes"], "dos_o_mas": prep["dos_o_mas"],
                    "largo_max": prep["largo_max"], "ejemplos": prep["ejemplos"],
                    "filtro_cartera": prep["filtro_cartera"], "proveedor": linea.get("proveedor") or "COCOM",
                    "minutos": MINUTOS_REVISION})


def _cargar(linea_id):
    if not puede_cargar(apoyo=True):
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    linea = pbq.leer_linea(_bq(), linea_id)
    if not linea:
        return jsonify({"success": False, "message": "No existe esa línea."}), 404
    if linea.get("tipo") != "apoyo" and not puede_cargar():
        return _no_puede()
    if linea.get("estado") != "activa":
        return jsonify({"success": False, "message": _texto_estado(linea)}), 400
    from horario_contacto import motivo_fuera_de_horario
    fuera = motivo_fuera_de_horario(_ahora())
    if fuera:
        return jsonify({"success": False, "message": fuera}), 400
    if linea.get("fecha") != _ahora().date().isoformat():
        return jsonify({"success": False, "message": "Solo se cargan las líneas de hoy."}), 400
    with _candado:
        prep = _preparados.get(linea_id)
    if not prep or prep["token"] != datos.get("token") or prep["expira"] < _ahora():
        return jsonify({"success": False, "message": "Vuelve a «Revisar» antes de cargar (la revisión venció o cambió)."}), 400
    if not prep["filas"]:
        return jsonify({"success": False, "message": "No quedó ningún cliente para enviar."}), 400
    en_curso = CargueParrilla.query.filter(CargueParrilla.linea_id == linea_id,
                                           CargueParrilla.estado.in_(("enviando", "en_cola"))).first()
    if en_curso:
        return jsonify({"success": False, "message": "Esta línea ya se está cargando."}), 409
    hecho = CargueParrilla.query.filter(CargueParrilla.linea_id == linea_id,
                                        CargueParrilla.estado.in_(("terminado", "parcial"))).first()
    if hecho and not datos.get("repetir"):
        return jsonify({"success": False, "ya_cargada": True,
                        "message": f"Esta línea ya se cargó hoy ({hecho.enviados} SMS). ¿Cargar lo que falte?"}), 409
    proveedor = (datos.get("proveedor") or linea.get("proveedor") or "COCOM").upper()
    if proveedor not in po.PROVEEDORES:
        proveedor = "COCOM"
    c = CargueParrilla(fecha=linea["fecha"], linea_id=linea_id, campana=linea["campana"], proveedor=proveedor,
                       estado="en_cola", a_enviar=len(prep["filas"]),
                       quitados=json.dumps(prep["quitados"], ensure_ascii=False), usuario=_usuario(), inicio=_ahora())
    db.session.add(c)
    db.session.commit()
    with _candado:
        _preparados.pop(linea_id, None)
    hilo = threading.Thread(target=_correr_cargue, name=f"parrilla-{c.id}", daemon=True,
                            args=(c.id, linea, prep["filas"], prep["total"], proveedor, _usuario()))
    hilo.start()
    return jsonify({"success": True, "cargue": _cargue_json(c)})


def _correr_cargue(cargue_id, linea, filas, total_base, proveedor, usuario):
    """Envía en segundo plano. COCOM por bloques de 5.000; Raptor con su propio trabajo."""
    with _app.app_context():
        c = db.session.get(CargueParrilla, cargue_id)
        c.estado = "enviando"
        db.session.commit()
        config = _config()
        t0 = time.time()
        enviados = fallidos = 0
        errores = []
        try:
            if proveedor == "RAPTOR":
                from services import raptor_sms
                r = raptor_sms.iniciar_envio(filas, "{{Mensaje}}", client=_bq(), config_general=config,
                                             campaign=linea["campana"], usuario=usuario, allow_resend=True)
                c.trabajo_id = r.get("trabajo_id")
                db.session.commit()
                while True:
                    time.sleep(5)
                    e = raptor_sms.estado(c.trabajo_id) or {}
                    c.enviados, c.fallidos = e.get("enviados", 0), e.get("fallidos", 0)
                    db.session.commit()
                    if cargue_id in _detener:
                        raptor_sms.detener(c.trabajo_id)
                    if e.get("estado") in ("terminado", "error", "detenido", "fallido") or e.get("fin"):
                        if e.get("error"):
                            errores.append(str(e["error"]))
                        break
                enviados, fallidos = c.enviados, c.fallidos
            else:
                from services.sms_service import enviar_sms_desde_filas
                conf = dict(config.get("infobip") or {})
                for i in range(0, len(filas), BLOQUE):
                    if cargue_id in _detener:
                        errores.append("Detenido por el usuario.")
                        break
                    if i:
                        conf["numeros_control"] = []           # la copia de control, solo una vez
                    r = enviar_sms_desde_filas(filas[i:i + BLOQUE], "{{Mensaje}}", conf, client=_bq(),
                                               campaign=linea["campana"], usuario=usuario, allow_resend=True)
                    enviados += r.get("enviados", 0)
                    fallidos += r.get("fallidos", 0)
                    errores += r.get("errores") or []
                    c.enviados, c.fallidos = enviados, fallidos
                    db.session.commit()
            c.estado = ("detenido" if cargue_id in _detener else
                        "terminado" if enviados and not fallidos else "parcial" if enviados else "fallido")
        except Exception as exc:
            logger.exception(f"[PARRILLA] cargue {cargue_id}")
            errores.append(str(exc))
            c.estado = "parcial" if enviados else "fallido"
        c.enviados, c.fallidos = enviados, fallidos
        c.error = "; ".join(dict.fromkeys(errores))[:900]
        c.fin = _ahora()
        db.session.commit()
        _detener.discard(cargue_id)
        quitados = json.loads(c.quitados or "{}")
        registro_logs.registrar_envio(
            "SMS", {"terminado": "ENVIADO", "parcial": "PARCIAL", "detenido": "PARCIAL"}.get(c.estado, "ERROR"),
            usuario=usuario, campana=linea["campana"], consulta=f"Parrilla › línea {linea['linea_id']}",
            clientes={"en la base": total_base, "a enviar": len(filas), "enviados": enviados, "fallidos": fallidos,
                      **{f"quitados: {k}": v for k, v in quitados.items()}},
            datos={"Proveedor": proveedor, "ID Mensaje": linea.get("id_mensaje"), "CTA": linea.get("cta")},
            error=c.error or None, duracion=time.time() - t0, origen="SMS › Parrilla")
        if enviados:
            try:
                pbq.guardar_bitacora(_bq(), [po.registro_bitacora(
                    linea, enviados, c.inicio or c.fin, proveedor, "omnic", usuario,
                    f"{c.estado}; fallidos {fallidos}" if fallidos else "", cargue_id=c.id)])
            except Exception:
                logger.exception(f"[PARRILLA] bitácora de Omnic del cargue {cargue_id}")
        _escribir_bitacora(c, linea)


def _sesion_sheets():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    clave = os.path.join(RAIZ, "config", "google_key.json")
    return AuthorizedSession(service_account.Credentials.from_service_account_file(clave, scopes=[SCOPE_SHEETS]))


def _escribir_bitacora(c, linea):
    """La fila de la bitácora del mes (si hay link guardado). Nunca rompe el cargue."""
    sheet_id = _ajuste(f"bitacora:{c.fecha[:7]}")
    if es_copia_prueba() or not sheet_id or not c.enviados:
        c.bitacora = "" if not sheet_id else ("copia de prueba" if es_copia_prueba() else "")
        db.session.commit()
        return
    envio = {"canal": "SMS", "nombre": linea["campana"], "id_campana": linea.get("id_campana"),
             "id_mensaje": linea.get("id_mensaje"), "operador": linea.get("operacion") or linea.get("familia"),
             "texto": linea.get("texto"), "cantidad": c.enviados}
    try:
        mj.escribir_bitacora(_sesion_sheets(), sheet_id, int(c.fecha[8:10]), [mj.fila_bitacora(envio, c.fin or _ahora())])
        c.bitacora = "ok"
    except Exception as exc:
        c.bitacora = f"error: {exc}"[:300]
    db.session.commit()


def _archivo(linea_id):
    """Excel de COCOM con lo revisado (para cargar a mano si la API falla)."""
    with _candado:
        prep = _preparados.get(linea_id)
    if not prep:
        return jsonify({"success": False, "message": "Primero «Revisar» la línea."}), 400
    filas = [{**{c: "" for c in mj.COLUMNAS_COCOM}, **{k: v for k, v in f.items() if k in mj.COLUMNAS_COCOM},
              "Objetivo": f["Mensaje"]} for f in prep["filas"]]
    contenido = mj.excel_cocom(filas, "SMS")
    return send_file(io.BytesIO(contenido), as_attachment=True, download_name=f"{linea_id}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ══════════════════════════════════════════════════════════════════════
# APOYOS (Excel)
# ══════════════════════════════════════════════════════════════════════

def _subir_apoyo():
    if not puede_cargar(apoyo=True):
        return _no_puede()
    archivo = request.files.get("archivo")
    if not archivo or not archivo.filename.lower().endswith((".xlsx", ".xls", ".csv")):
        return jsonify({"success": False, "message": "Sube la base en Excel (.xlsx)."}), 400
    datos = request.form.to_dict()
    hoy = _ahora().date()
    datos.update({"tipo": "apoyo", "origen": "apoyo-excel"})
    if not datos.get("solicitado_por"):
        datos["solicitado_por"] = _usuario()
    datos["estado"] = "por_aprobar"   # todo apoyo llega a la parrilla por aprobar; aprueba un Admin (18/12/2026)
    datos["pct_control"] = 0   # los apoyos van sin grupo de control (jcdelgadillo 18/12/2026)
    linea = po.normalizar_linea(datos, hoy, "apoyo-excel", _usuario())
    errores = po.errores_linea(linea) + _error_id(linea)
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    existente = pbq.leer_linea(_bq(), linea["linea_id"])
    if existente and existente.get("estado") != "anulada" and not datos.get("reemplazar"):
        return jsonify({"success": False, "existe": True,
                        "message": f"Ya hay una línea hoy llamada «{linea['campana']}». Cambia el nombre "
                                   "(p. ej. agrega 2) o confirma que la reemplazas."}), 409
    try:
        from services.sms_excel import completar_filas_sms, leer_excel_sms
        filas, _ = leer_excel_sms(archivo)
        if len(filas) > MAX_FILAS_APOYO:
            raise ValueError(f"La base tiene {len(filas):,} filas; el máximo es {MAX_FILAS_APOYO:,}.")
        filas, _ = completar_filas_sms(filas, _bq())
    except Exception as exc:
        logger.warning(f"[PARRILLA] apoyo: {exc}")
        return jsonify({"success": False, "message": f"No se pudo leer el Excel: {exc}"}), 400
    base = po.filas_base(filas)
    if not base:
        return jsonify({"success": False, "message": "El Excel no trae clientes."}), 400
    envio, control = po.separar_control(base, linea["pct_control"], linea["linea_id"])
    linea["clientes"], linea["control"] = len(envio), len(control)
    pbq.guardar_base(_bq(), linea, envio + control, _usuario())
    pbq.guardar_lineas(_bq(), [linea])
    fila_sheet = _copiar_a_sheet(linea) if linea["estado"] == "activa" else ""
    registro_logs.registrar_envio("SMS", "APOYO SUBIDO" if linea["estado"] == "activa" else "APOYO POR APROBAR",
                                  campana=linea["campana"], consulta=f"Excel: {archivo.filename}",
                                  clientes={"en el Excel": len(base), "a enviar": len(envio), "control": len(control)},
                                  datos={"ID Mensaje": linea["id_mensaje"], "CTA": linea["cta"]})
    return jsonify({"success": True, "linea": _linea_json(linea), "sheet": fila_sheet})


# ══════════════════════════════════════════════════════════════════════
# APOYOS ARMADOS EN OMNIC (Comercial: estrategia de /bases + mensaje → por aprobar)
# ══════════════════════════════════════════════════════════════════════

_borradores = {}              # token -> {"expira", "base", "linea", "resumen"}: consolidado de Subir apoyo
MINUTOS_BORRADOR = 30


def _opciones_apoyo():
    """GET /api/sms/apoyos/opciones: estrategias de /bases, operaciones, segmentos y operadores de hoy."""
    import apoyos_comercial as ac

    def calcular():
        mod = ac.bases()
        sql = f"""SELECT Operado_Por__c AS operador, {mod.sql_grupo('Operado_Por__c')} AS operacion, COUNT(DISTINCT Contacto__c) AS n
                  FROM `{ac.I}` WHERE IFNULL(Operado_Por__c, '') NOT IN ('', 'PAZ_SALVO') GROUP BY 1, 2 ORDER BY 3 DESC"""
        ops = [{"operador": r.operador, "operacion": r.operacion, "segmento": ac.segmento_de(r.operador), "clientes": r.n}
               for r in _bq().query(sql).result(timeout=120)]
        return {"estrategias": ac.estrategias(), "operaciones": list(ac.OPERACIONES),
                "etapas": [{"clave": k, "nombre": v} for k, v in ac.ETAPAS.items()],
                "prefijos": ac.PREFIJO_ID,
                "operadores": [o for o in ops if o["operacion"] in ac.OPERACIONES]}
    try:
        return jsonify({"success": True, **_con_cache("apoyo-opciones", calcular, request.args.get("refrescar") == "1")})
    except Exception as exc:
        logger.exception("[PARRILLA] opciones de apoyo")
        return jsonify({"success": False, "message": f"No se pudieron leer las opciones: {exc}"}), 500


def _buscar_mensajes():
    """GET /api/sms/apoyos/mensajes?q=palabras: textos de la parrilla (6 meses) y de la biblioteca de lo enviado."""
    import unicodedata
    q = unicodedata.normalize("NFD", request.args.get("q") or "")
    q = "".join(c for c in q if unicodedata.category(c) != "Mn").upper()
    palabras = [p for p in re.split(r"\s+", q) if len(p) >= 2][:6]
    try:
        filas = pbq.buscar_mensajes(_bq(), palabras, _ahora().date() - timedelta(days=183))
    except Exception as exc:
        logger.exception("[PARRILLA] buscar mensajes")
        return jsonify({"success": False, "message": f"No se pudo buscar: {exc}"}), 500
    # + la biblioteca: lo que de verdad salió por COCOM/Raptor desde agosto (biblioteca_mensajes, plantillas por ID × mes)
    import biblioteca_mensajes as bm
    vistos = {" ".join(f["texto"].split()).upper() for f in filas}
    try:
        for b in bm.buscar(_bq(), palabras, limite=100):
            clave_txt = " ".join(b["texto"].split()).upper()
            if clave_txt in vistos:
                continue
            vistos.add(clave_txt)
            filas.append({"texto": b["texto"], "id_mensaje": b["id_mensaje"], "cta": b["cta"], "familias": b["familia"] or "",
                          "link": "", "presentacion": b["presentacion"] or "", "campana": b["campanas"] or "",
                          "veces": b["enviados"], "ultima_fecha": b["ultima"].isoformat(), "enviados": True,
                          "campanas": b["campanas"] or ""})
    except Exception:
        logger.exception("[PARRILLA] biblioteca de mensajes")
    usados = pbq.ids_del_mes(_bq(), _ahora().date())
    for f in filas:
        f["largo"] = po.largo_estimado(f["texto"])
        # el mismo texto ya tiene ID este mes → se reutiliza; si no, uno nuevo con el prefijo del segmento
        f["id_mes"] = f["id_mensaje"] if " ".join((usados.get(f["id_mensaje"]) or "").split()) == " ".join(f["texto"].split()) else ""
    return jsonify({"success": True, "mensajes": filas, "palabras": palabras})


def _pedido_apoyo(datos) -> dict:
    """Lo elegido en Subir apoyo, limpio (operadores = los elegidos o los del segmento)."""
    import apoyos_comercial as ac
    lista = lambda k: [str(x).strip() for x in (datos.get(k) or []) if str(x).strip()]
    operadores = lista("operadores")
    def fecha(k):
        try:
            return datetime.strptime(str(datos.get(k) or ""), "%Y-%m-%d").date().isoformat()
        except ValueError:
            return ""
    return {"estrategia": str(datos.get("estrategia") or "todos"), "desde": fecha("desde"), "hasta": fecha("hasta"),
            "incluir_ya_recibieron": datos.get("incluir_ya_recibieron") in (True, "true", 1, "1"),
            "operaciones": [x for x in lista("operaciones") if x in ac.OPERACIONES],
            "etapas": [x for x in lista("etapas") if x in ac.ETAPAS], "operadores": operadores, "skill": str(datos.get("skill") or "").strip(),
            "quitar_contacto_mes": datos.get("quitar_contacto_mes", True) not in (False, "false", 0, "0"),
            "filtros": datos.get("filtros") if isinstance(datos.get("filtros"), dict) else None}


def _frase_filtros(pedido) -> str:
    import filtros_intradia as fi
    return fi.frase(pedido.get("filtros")) if pedido.get("filtros") else ""


def _campos_filtro():
    """GET /api/sms/apoyos/campos: variables del intradía para el constructor de filtros."""
    import filtros_intradia as fi
    return jsonify({"success": True, "campos": fi.catalogo()})


def _sugerencias_campo():
    """GET /api/sms/apoyos/campo?c=Saldo_Capital_cliente&ops=RBK,DIGITAL: rangos o valores (guardados 10 min)."""
    import filtros_intradia as fi
    c = request.args.get("c") or ""
    ops = sorted(x for x in (request.args.get("ops") or "").split(",") if x)
    try:
        r = _con_cache(f"campo:{c}:{','.join(ops)}:{_ahora().date()}", lambda: fi.sugerencias(_bq(), c, ops))
    except fi.FiltroInvalido as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("[PARRILLA] sugerencias de filtro")
        return jsonify({"success": False, "message": f"No se pudo leer la variable: {exc}"}), 500
    return jsonify({"success": True, **r})


def _contar_filtros():
    """POST /api/sms/apoyos/contar: cuántos del intradía cumplen los filtros (rápido, sin estrategia ni exclusiones)."""
    import filtros_intradia as fi
    if not puede_cargar(apoyo=True):
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    pedido = _pedido_apoyo(datos)
    try:
        r = fi.contar(_bq(), pedido["filtros"], pedido["operaciones"], pedido["operadores"], _ahora().date())
    except fi.FiltroInvalido as exc:
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("[PARRILLA] contar filtros")
        return jsonify({"success": False, "message": f"No se pudo contar: {exc}"}), 500
    return jsonify({"success": True, **r})


def _familia(segmentos: dict) -> str:
    """Familia de la línea: el segmento de todos sus clientes, o MIXTA si mezcla (AZUL y BLACK)."""
    llenos = [k for k, v in (segmentos or {}).items() if v]
    return llenos[0] if len(llenos) == 1 else ("MIXTA" if llenos else "OTRA")


def _semilla_apoyo(linea) -> str:
    """El control de un apoyo armado en Omnic se sortea con el día + el ID del mensaje (no con el nombre, que se pone
    después): el consolidado y lo guardado tienen el mismo control."""
    return f"{linea['fecha']}|{linea['id_mensaje']}"


def _consolidado_apoyo():
    """POST /api/sms/apoyos/consolidado: arma la base de la estrategia, aplica el mensaje y todas las exclusiones
    (las de la mensajería + filtro de cartera, tutelas, bancos, ya recibió hoy) y dice cuántos se enviarían."""
    import apoyos_comercial as ac
    if not puede_cargar(apoyo=True):
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    pedido = _pedido_apoyo(datos)
    if not pedido["operaciones"] and not pedido["operadores"]:
        return jsonify({"success": False, "message": "Elige al menos una operación o un operador."}), 400
    hoy = _ahora().date()
    clave = "apoyo-base:" + json.dumps(pedido, sort_keys=True) + hoy.isoformat()
    try:
        fd = lambda k: date.fromisoformat(pedido[k]) if pedido[k] else None
        armado = _con_cache(clave, lambda: ac.armar(_bq(), pedido["estrategia"], pedido["operaciones"], pedido["operadores"],
                                                    pedido["quitar_contacto_mes"], hoy, pedido["skill"], fd("desde"), fd("hasta"),
                                                    pedido["etapas"], pedido["filtros"]),
                            datos.get("refrescar") in (True, 1, "1"))
    except ValueError as exc:   # también filtros_intradia.FiltroInvalido
        return jsonify({"success": False, "message": str(exc)}), 400
    except Exception as exc:
        logger.exception("[PARRILLA] armar apoyo")
        return jsonify({"success": False, "message": f"No se pudo armar la base: {exc}"}), 500
    if len(armado["quedan"]) > MAX_FILAS_APOYO:
        return jsonify({"success": False, "message": f"La base queda en {len(armado['quedan']):,} clientes; el máximo de un apoyo es "
                                                     f"{MAX_FILAS_APOYO:,}. Elige menos operadores o una estrategia más precisa."}), 400
    linea = po.normalizar_linea({**datos, "pct_control": 0, "tipo": "apoyo", "presentacion": po.PRESENTACION_AUTO,
                                 "campana": datos.get("campana") or "APOYO EN PREPARACION", "familia": _familia(armado["segmentos"])},
                                hoy, "apoyo-omnic", _usuario())
    resumen = {"cumplen": armado["total"], "motivos": list(armado["motivos"].items()), "base": len(armado["quedan"]),
               "por_operador": armado["por_operador"], "por_etapa": armado["por_etapa"], "segmentos": armado["segmentos"],
               "comerciales": armado["comerciales"], "quitar_contacto_mes": armado["quitar_contacto_mes"], "periodo": armado["periodo"], "definicion": armado["definicion"]}
    if not armado["quedan"]:
        return jsonify({"success": True, "resumen": resumen, "a_enviar": 0, "control": 0, "quitados": {}, "token": ""})
    base = po.filas_base(armado["quedan"])
    envio, control = po.separar_control(base, linea["pct_control"], _semilla_apoyo(linea))
    filas_envio = [{**f["datos"], "Id Cliente": f["contacto"], "Celular": f["celular"]} for f in envio]
    try:
        prep = preparar_linea(linea, not pedido["incluir_ya_recibieron"], base=filas_envio)
    except Exception as exc:
        logger.warning(f"[PARRILLA] consolidado apoyo: {exc}")
        return jsonify({"success": False, "message": str(exc), "resumen": resumen}), 400
    token = uuid.uuid4().hex
    with _candado:
        for t in [t for t, b in _borradores.items() if b["expira"] < _ahora()]:
            _borradores.pop(t, None)
        _borradores[token] = {"expira": _ahora() + timedelta(minutes=MINUTOS_BORRADOR), "base": base, "pedido": pedido,
                              "resumen": resumen, "usuario": _usuario(),
                              "mensaje": [linea[k] for k in ("texto", "id_mensaje", "link", "presentacion", "pct_control")]}
    return jsonify({"success": True, "token": token, "resumen": resumen, "control": len(control), "envio_base": len(envio),
                    "a_enviar": len(prep["filas"]), "quitados": prep["quitados"], "partes": prep["partes"],
                    "dos_o_mas": prep["dos_o_mas"], "largo_max": prep["largo_max"], "ejemplos": prep["ejemplos"],
                    "filtro_cartera": prep["filtro_cartera"], "minutos": MINUTOS_BORRADOR})


def _enviar_a_aprobar():
    """POST /api/sms/apoyos/enviar-aprobar: guarda el apoyo del consolidado como línea del día «por aprobar» con su
    base (todos, también los de un Admin: llegan a la parrilla y un Admin los aprueba)."""
    import apoyos_comercial as ac
    if not puede_cargar(apoyo=True):
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    with _candado:
        borrador = _borradores.get(datos.get("token") or "")
    if not borrador or borrador["expira"] < _ahora() or borrador["usuario"] != _usuario():
        return jsonify({"success": False, "message": "Vuelve a pulsar «Ver consolidado»: el anterior venció o cambió."}), 400
    hoy = _ahora().date()
    pedido, resumen = borrador["pedido"], borrador["resumen"]
    if _pedido_apoyo(datos) != pedido:
        return jsonify({"success": False, "message": "Cambiaste a quién va el apoyo: vuelve a «Ver consolidado»."}), 400
    estrategia = next((e["titulo"] for e in ac.estrategias() if e["clave"] == pedido["estrategia"]), pedido["estrategia"])
    aprobado = False
    linea = po.normalizar_linea({
        **{k: datos.get(k) for k in ("campana", "texto", "id_mensaje", "link", "proveedor",
                                     "objetivo", "notas")},
        "solicitado_por": _nombre_usuario(),   # siempre quien está en Omnic (no se escribe a mano)
        "presentacion": po.PRESENTACION_AUTO,
        "pct_control": 0,   # los apoyos van sin grupo de control (18/12/2026)
        "tipo": "apoyo", "estado": "activa" if aprobado else "por_aprobar",
        "familia": _familia(resumen.get("segmentos")),
        "operacion": ", ".join(pedido["operadores"] or pedido["operaciones"]),
        "seccion": "APOYOS", "query": f"Estrategia /bases: {pedido['estrategia']}",
        "caracteristicas": ac.descripcion(estrategia, pedido["operaciones"], pedido["etapas"], pedido["operadores"],
                                          pedido["quitar_contacto_mes"], resumen["base"], resumen["periodo"],
                                          pedido["incluir_ya_recibieron"], _frase_filtros(pedido)),
        "estrategia": json.dumps(pedido, ensure_ascii=False),
        "aprobado_por": _usuario() if aprobado else "", "aprobado_en": _ahora().isoformat(timespec="seconds") if aprobado else None,
    }, hoy, "apoyo-omnic", _usuario())
    if not linea["solicitado_por"]:
        linea["solicitado_por"] = _usuario()
    if [linea[k] for k in ("texto", "id_mensaje", "link", "presentacion", "pct_control")] != borrador["mensaje"]:
        return jsonify({"success": False, "message": "Cambiaste el mensaje: vuelve a «Ver consolidado»."}), 400
    errores = po.errores_linea(linea) + _error_id(linea)
    if errores:
        return jsonify({"success": False, "message": " ".join(errores)}), 400
    existente = pbq.leer_linea(_bq(), linea["linea_id"])
    if existente and existente.get("estado") not in po.ESTADOS_FUERA and not datos.get("reemplazar"):
        return jsonify({"success": False, "existe": True,
                        "message": f"Ya hay una línea hoy llamada «{linea['campana']}». Cambia el nombre o confirma que la reemplazas."}), 409
    envio, control = po.separar_control(borrador["base"], linea["pct_control"], _semilla_apoyo(linea))
    linea["clientes"], linea["control"] = len(envio), len(control)
    pbq.guardar_base(_bq(), linea, envio + control, _usuario())
    pbq.guardar_lineas(_bq(), [linea])
    with _candado:
        _borradores.pop(datos.get("token"), None)
    fila_sheet = _copiar_a_sheet(linea) if aprobado else ""
    registro_logs.registrar_envio("SMS", "APOYO SUBIDO" if aprobado else "APOYO POR APROBAR", campana=linea["campana"],
                                  consulta=linea["caracteristicas"],
                                  clientes={"cumplen": resumen["cumplen"], "en la base": resumen["base"],
                                            "a enviar": len(envio), "control": len(control)},
                                  datos={"ID Mensaje": linea["id_mensaje"], "CTA": linea["cta"]})
    return jsonify({"success": True, "linea": _linea_json(linea), "aprobado": aprobado, "sheet": fila_sheet})


def _aprobar(linea_id):
    """POST /api/sms/parrilla/<id>/aprobar {aprobar: true|false, motivo}: solo Admin (jcdelgadillo 18/12/2026)."""
    if not es_admin():
        return jsonify({"success": False, "message": "Solo un Admin aprueba apoyos."}), 403
    datos = request.get_json(silent=True) or {}
    linea = pbq.leer_linea(_bq(), linea_id)
    if not linea:
        return jsonify({"success": False, "message": "No existe esa línea."}), 404
    if linea.get("estado") != "por_aprobar":
        return jsonify({"success": False, "message": "Este apoyo ya no está por aprobar (alguien lo aprobó o rechazó)."}), 409
    aprueba = datos.get("aprobar") not in (False, "false", 0, "0")
    motivo = str(datos.get("motivo") or "").strip()
    if not aprueba and not motivo:
        return jsonify({"success": False, "message": "Escribe por qué no se aprueba (le llega a quien lo pidió)."}), 400
    linea = {**linea, "estado": "activa" if aprueba else "rechazada", "aprobado_por": _usuario(),
             "aprobado_en": _ahora().isoformat(timespec="seconds"), "motivo_rechazo": "" if aprueba else motivo}
    linea = po.normalizar_linea(linea, po.fecha_de(linea["fecha"]), linea.get("origen") or "apoyo-omnic", linea.get("creado_por"))
    pbq.guardar_lineas(_bq(), [linea])
    fila_sheet = _copiar_a_sheet(linea) if aprueba else ""
    registro_logs.registrar_envio("SMS", "APOYO APROBADO" if aprueba else "APOYO RECHAZADO", campana=linea["campana"],
                                  consulta=motivo or "", clientes={"a enviar": linea.get("clientes") or 0},
                                  datos={"ID Mensaje": linea["id_mensaje"], "Aprobó": _usuario()})
    return jsonify({"success": True, "linea": _linea_json(linea), "sheet": fila_sheet})


def _copiar_a_sheet(linea) -> str:
    """Copia la línea al Google Sheet de la parrilla del mes (mientras se prueba). '' si no hay Sheet."""
    sheet_id = _ajuste(f"parrilla_sheet:{linea['fecha'][:7]}")
    hoja = _ajuste(f"parrilla_hoja:{linea['fecha'][:7]}")
    if not sheet_id or not hoja or es_copia_prueba():
        return ""
    from urllib.parse import quote
    fila = [linea.get("seccion") or "APOYOS", linea.get("id_campana") or "APOC-01", linea.get("query") or "Manual",
            linea["campana"], linea.get("familia"),
            linea.get("caracteristicas") or f"{linea.get('solicitado_por')} · {linea.get('clientes')} clientes (Omnic)",
            linea.get("objetivo") or "", linea.get("notas") or "", linea.get("semana") or "", linea.get("dia") or "",
            linea["id_mensaje"], linea["texto"], linea.get("pt") or len(linea["texto"]), bool(linea.get("enviado"))]
    try:
        rango = quote(f"'{hoja}'!A:N")
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rango}:append"
        r = _sesion_sheets().post(url, params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
                                  json={"values": [fila]}, timeout=60)
        if r.status_code >= 400:
            return f"error {r.status_code}: comparte el Sheet (Editor) con la cuenta de servicio de Omnic"
        return r.json().get("updates", {}).get("updatedRange", "ok")
    except Exception as exc:
        return f"error: {exc}"[:200]


# ══════════════════════════════════════════════════════════════════════
# EN VIVO Y RESULTADOS
# ══════════════════════════════════════════════════════════════════════

def _vivo_dia(dia, refrescar=False) -> dict:
    """En vivo de un día (caché 10 min): lo usan En vivo y la Bitácora."""
    def calcular():
        lineas = pbq.leer_lineas(_bq(), dia)
        frags = {l["linea_id"]: po.fragmento(l) for l in lineas}
        datos = {r["linea_id"]: r for r in pbq.en_vivo(_bq(), dia, frags)}
        salida = []
        for l in lineas:
            r = dict(datos.get(l["linea_id"]) or {})
            r = po.resumen_linea({**r, "cta": l.get("cta")})
            salida.append({**_linea_json(l), "vivo": r, "frag": frags.get(l["linea_id"]) or ""})
        return {"lineas": salida, "hora": _ahora().strftime("%I:%M %p").lstrip("0")}
    return _con_cache(f"vivo:{dia}:{es_copia_prueba()}", calcular, refrescar)


def _en_vivo():
    dia = _fecha_arg()
    refrescar = request.args.get("refrescar") == "1"
    try:
        datos = _vivo_dia(dia, refrescar)
    except Exception as exc:
        logger.exception("[PARRILLA] en vivo")
        return jsonify({"success": False, "message": f"No se pudo leer: {exc}"}), 500
    cargues = {}
    for c in CargueParrilla.query.filter_by(fecha=dia.isoformat()).all():
        cargues.setdefault(c.linea_id, []).append(_cargue_json(c))
    for l in datos["lineas"]:
        l["cargues"] = cargues.get(l["linea_id"], [])
    return jsonify({"success": True, "fecha": dia.isoformat(), **datos})


_marcando = set()


def _marcar_cargada(linea_id):
    """POST: la línea se cargó por fuera de Omnic (COCOM o Raptor a mano) → pasa a la bitácora."""
    linea = pbq.leer_linea(_bq(), linea_id)
    if not linea:
        return jsonify({"success": False, "message": "No existe esa línea."}), 404
    if not puede_cargar(apoyo=linea.get("tipo") == "apoyo"):
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    cantidad = po._entero(datos.get("cantidad"))
    if not cantidad or cantidad < 0:
        return jsonify({"success": False, "message": "Escribe cuántos SMS salieron."}), 400
    try:
        hora = datetime.strptime(f"{linea['fecha']} {datos.get('hora') or _ahora().strftime('%H:%M')}", "%Y-%m-%d %H:%M")
    except ValueError:
        return jsonify({"success": False, "message": "La hora va como 09:30."}), 400
    origen = "detectada" if datos.get("origen") == "detectada" else "manual"
    if not datos.get("registro_id"):
        ya = [b for b in pbq.leer_bitacora(_bq(), po.fecha_de(linea["fecha"])) if b["linea_id"] == linea_id]
        if ya and not datos.get("otra_vez"):
            return jsonify({"success": False, "message": "Esa línea ya está en la Bitácora "
                            f"({ya[0]['cantidad']:,} SMS a las {ya[0]['cargado_en'][11:16]}). Usa «Corregir» si cambió."}), 409
    with _candado:   # dos clics seguidos no anotan dos veces la misma línea
        if linea_id in _marcando:
            return jsonify({"success": False, "message": "Ya se está anotando esa línea."}), 409
        _marcando.add(linea_id)
    try:
        r = po.registro_bitacora(linea, cantidad, hora, datos.get("proveedor"), origen, _usuario(), datos.get("notas"),
                                 registro_id=datos.get("registro_id") or "")
        pbq.guardar_bitacora(_bq(), [r])
    finally:
        with _candado:
            _marcando.discard(linea_id)
    return jsonify({"success": True, "registro": r})


def _anular_bitacora(registro_id):
    """POST: quita un registro de la bitácora (la línea vuelve a «Por cargar»)."""
    if not puede_cargar():
        return _no_puede()
    datos = request.get_json(silent=True) or {}
    dia = _fecha_arg()
    previo = next((r for r in pbq.leer_bitacora(_bq(), dia) if r["registro_id"] == registro_id), None)
    if not previo:
        return jsonify({"success": False, "message": "No está en la bitácora de ese día."}), 404
    previo = {**previo, "estado": "anulada", "usuario": _usuario(),
              "notas": f"Anulado: {datos.get('motivo') or ''}"[:500]}
    pbq.guardar_bitacora(_bq(), [previo])
    return jsonify({"success": True})


def _bitacora():
    """GET /api/sms/bitacora?desde=&hasta=: lo que salió, y del día las líneas vistas en Infobip sin registro."""
    desde = _fecha_arg("desde")
    hasta = _fecha_arg("hasta", desde)
    if (hasta - desde).days > 62:
        return jsonify({"success": False, "message": "Máximo dos meses."}), 400
    try:
        registros = pbq.leer_bitacora(_bq(), desde, hasta)
        detectadas, vivo = [], {}
        if desde == hasta:
            datos = _vivo_dia(desde, request.args.get("refrescar") == "1")
            vivo = {l["linea_id"]: l["vivo"] for l in datos["lineas"]}
            con_registro = {r["linea_id"] for r in registros}
            for l in datos["lineas"]:
                v = l["vivo"]
                if l["linea_id"] not in con_registro and (v.get("por_fuera") or v.get("por_omnic")):
                    detectadas.append({**{k: l.get(k) for k in ("linea_id", "campana", "id_campana", "id_mensaje",
                                                                 "familia", "texto", "proveedor", "cta")},
                                       "cantidad": (v.get("por_fuera") or 0) + (v.get("por_omnic") or 0),
                                       "primera": v.get("primera"), "ultima": v.get("ultima")})
    except Exception as exc:
        logger.exception("[PARRILLA] bitácora")
        return jsonify({"success": False, "message": f"No se pudo leer la bitácora: {exc}"}), 500
    # Respuesta de cada envío según su CTA: hoy, lo del mismo día (En vivo); días anteriores, Resultados
    # con la ventana de `dias` (COCOM reporta al día siguiente, así que ayer hacia atrás).
    hoy = _ahora().date()
    try:
        dias = max(1, min(int(request.args.get("dias") or 3), 15))
    except ValueError:
        dias = 3
    try:
        if any(r["fecha"] == hoy.isoformat() for r in registros) and not vivo:
            vivo = {l["linea_id"]: l["vivo"] for l in _vivo_dia(hoy)["lineas"]}
        pasado = {}
        hasta_res = min(hasta, hoy - timedelta(days=1))
        if desde <= hasta_res:
            pasado = _con_cache(f"bit-res:{desde}:{hasta_res}:{dias}:{es_copia_prueba()}",
                                lambda: {x["linea_id"]: x for x in pbq.resultados(_bq(), desde, hasta_res, dias)},
                                request.args.get("refrescar") == "1")
    except Exception as exc:
        logger.exception("[PARRILLA] respuestas de la bitácora")
        pasado, aviso_resp = {}, f"No se pudieron leer las respuestas: {exc}"
    else:
        aviso_resp = ""
    for r in registros:
        v = vivo.get(r["linea_id"]) or {}
        r["entregados"] = v.get("entregados")
        r["fallidos"] = v.get("fallidos")
        cta = po.cta_de_id(r.get("id_mensaje"))
        fuente = v if r["fecha"] == hoy.isoformat() else (pasado.get(r["linea_id"]) or {})
        res = po.resumen_linea({**{k: fuente.get(k) for k in fuente if k.startswith(("env_", "ctl_"))}, "cta": cta})
        r["cta"] = cta
        r["respuesta"] = {
            "cta": cta, "que": po.RESPUESTA_CTA.get(cta, ""),
            "base": res.get("env_clientes") or 0,
            "n": (res.get(f"env_{po.RESPUESTA_CTA[cta]}") or 0) if cta in po.RESPUESTA_CTA else None,
            "tasa": res.get("tasa_cta"), "tasa_control": res.get("tasa_cta_control"), "efecto": res.get("efecto"),
            "ctl_base": res.get("ctl_clientes") or 0,
            "inbound": res.get("env_inbound") or 0, "whatsapp": res.get("env_whatsapp") or 0,
            "pago": res.get("env_pago") or 0, "clic": res.get("env_clic") or 0,
            "valor_pago": float(res.get("env_valor_pago") or 0),
            "ventana": "hoy" if r["fecha"] == hoy.isoformat() else f"{dias} días",
            "sin_datos": not fuente,
        }
    return jsonify({"success": True, "registros": registros, "detectadas": detectadas, "dias": dias,
                    "aviso_respuestas": aviso_resp,
                    "puede_cargar": puede_cargar(), "desde": desde.isoformat(), "hasta": hasta.isoformat()})


def _resultados():
    hoy = _ahora().date()
    desde = _fecha_arg("desde", hoy.replace(day=1))
    hasta = _fecha_arg("hasta", hoy)
    if hasta < desde:
        desde, hasta = hasta, desde
    if (hasta - desde).days > 92:
        return jsonify({"success": False, "message": "Máximo 3 meses."}), 400
    try:
        dias = max(1, min(int(request.args.get("dias") or 3), 15))
    except ValueError:
        dias = 3

    def calcular():
        lineas = {l["linea_id"]: l for l in pbq.leer_lineas(_bq(), desde, hasta)}
        filas = []
        for r in pbq.resultados(_bq(), desde, hasta, dias):
            l = lineas.get(r["linea_id"])
            if not l:
                continue
            res = po.resumen_linea({**r, "cta": l.get("cta")})
            filas.append({**{k: l.get(k) for k in ("linea_id", "fecha", "tipo", "familia", "hilo", "campana",
                                                   "id_mensaje", "cta", "texto", "proveedor", "solicitado_por")},
                          **{k: (float(v) if isinstance(v, (int, float)) else v) for k, v in res.items()
                             if k not in ("linea_id", "cta")}})
        return filas

    try:
        filas = _con_cache(f"res:{desde}:{hasta}:{dias}:{es_copia_prueba()}", calcular, request.args.get("refrescar") == "1")
    except Exception as exc:
        logger.exception("[PARRILLA] resultados")
        return jsonify({"success": False, "message": f"No se pudo leer: {exc}"}), 500
    return jsonify({"success": True, "desde": desde.isoformat(), "hasta": hasta.isoformat(), "dias": dias,
                    "filas": filas})


# ══════════════════════════════════════════════════════════════════════
# INSTALAR
# ══════════════════════════════════════════════════════════════════════

def instalar(app, bq):
    """Registra páginas y rutas. bq = función que devuelve el cliente de BigQuery."""
    global _bq
    _bq = bq

    @app.route("/sms/parrilla")
    def sms_parrilla_pagina():
        return render_template("mensajeria/parrilla.html", puede_cargar=puede_cargar(), es_admin=es_admin())

    @app.route("/sms/apoyos")
    def sms_apoyos_pagina():
        return render_template("mensajeria/apoyos.html", puede_cargar=puede_cargar(apoyo=True), aprueba=es_admin(),
                               solicita=_nombre_usuario())

    @app.route("/sms/en-vivo")
    def sms_en_vivo_pagina():
        return render_template("mensajeria/en_vivo.html")

    @app.route("/sms/resultados")
    def sms_resultados_pagina():
        return render_template("mensajeria/resultados.html")

    app.add_url_rule("/api/sms/parrilla", "sms_parrilla_api", _parrilla_dia, methods=["GET"])
    app.add_url_rule("/api/sms/parrilla/linea", "sms_parrilla_linea", _guardar_linea, methods=["POST"])
    app.add_url_rule("/api/sms/parrilla/<linea_id>/revisar", "sms_parrilla_revisar", _revisar, methods=["POST"])
    app.add_url_rule("/api/sms/parrilla/<linea_id>/cargar", "sms_parrilla_cargar", _cargar, methods=["POST"])
    app.add_url_rule("/api/sms/parrilla/<linea_id>/archivo", "sms_parrilla_archivo", _archivo, methods=["GET"])
    app.add_url_rule("/api/sms/apoyos", "sms_apoyos_subir", _subir_apoyo, methods=["POST"])
    app.add_url_rule("/api/sms/apoyos/opciones", "sms_apoyos_opciones", _opciones_apoyo, methods=["GET"])
    app.add_url_rule("/api/sms/apoyos/mensajes", "sms_apoyos_mensajes", _buscar_mensajes, methods=["GET"])
    app.add_url_rule("/api/sms/apoyos/campos", "sms_apoyos_campos", _campos_filtro, methods=["GET"])
    app.add_url_rule("/api/sms/apoyos/campo", "sms_apoyos_campo", _sugerencias_campo, methods=["GET"])
    app.add_url_rule("/api/sms/apoyos/contar", "sms_apoyos_contar", _contar_filtros, methods=["POST"])
    app.add_url_rule("/api/sms/apoyos/consolidado", "sms_apoyos_consolidado", _consolidado_apoyo, methods=["POST"])
    app.add_url_rule("/api/sms/apoyos/enviar-aprobar", "sms_apoyos_enviar_aprobar", _enviar_a_aprobar, methods=["POST"])
    app.add_url_rule("/api/sms/parrilla/<linea_id>/aprobar", "sms_parrilla_aprobar", _aprobar, methods=["POST"])
    app.add_url_rule("/api/sms/en-vivo", "sms_en_vivo_api", _en_vivo, methods=["GET"])
    app.add_url_rule("/api/sms/bitacora", "sms_bitacora_api", _bitacora, methods=["GET"])
    app.add_url_rule("/api/sms/parrilla/<linea_id>/marcar-cargada", "sms_parrilla_marcar", _marcar_cargada,
                     methods=["POST"])
    app.add_url_rule("/api/sms/parrilla/bitacora/<registro_id>/anular", "sms_bitacora_anular", _anular_bitacora,
                     methods=["POST"])

    @app.route("/sms/bitacora")
    def sms_bitacora_pagina():
        return render_template("mensajeria/bitacora.html")
    app.add_url_rule("/api/sms/resultados", "sms_resultados_api", _resultados, methods=["GET"])

    @app.route("/api/sms/parrilla/cargue/<int:cargue_id>")
    def sms_parrilla_cargue(cargue_id):
        c = db.session.get(CargueParrilla, cargue_id)
        if not c:
            return jsonify({"success": False, "message": "No existe ese cargue."}), 404
        return jsonify({"success": True, "cargue": _cargue_json(c)})

    @app.route("/api/sms/parrilla/cargue/<int:cargue_id>/detener", methods=["POST"])
    def sms_parrilla_detener(cargue_id):
        if not puede_cargar(apoyo=True):
            return _no_puede()
        _detener.add(cargue_id)
        return jsonify({"success": True})

    @app.route("/api/sms/apoyos/siguiente-id")
    def sms_apoyos_siguiente_id():
        prefijo = (request.args.get("prefijo") or "").strip().upper()
        if not prefijo:
            return jsonify({"success": False, "message": "Falta el prefijo."}), 400
        usados = pbq.ids_del_mes(_bq(), _ahora().date())
        return jsonify({"success": True, "id": siguiente_id(prefijo + "00", usados)})

    @app.route("/api/sms/parrilla/ajustes", methods=["POST"])
    def sms_parrilla_ajustes():
        """Links del mes: bitácora (Google Sheet) y parrilla (Sheet + hoja). Admin."""
        if _perfil() != "admin":
            return _no_puede()
        datos = request.get_json(silent=True) or {}
        mes = datos.get("mes") or _ahora().strftime("%Y-%m")
        for clave in ("bitacora", "parrilla_sheet"):
            if datos.get(clave) is not None:
                _guardar_ajuste(f"{clave}:{mes}", mj.id_hoja(datos[clave]))
        if datos.get("parrilla_hoja") is not None:
            _guardar_ajuste(f"parrilla_hoja:{mes}", datos["parrilla_hoja"].strip())
        db.session.commit()
        return jsonify({"success": True})


def marcar_interrumpidos():
    """Al arrancar: un cargue que quedó «enviando» se cortó con Omnic (se marca, nunca se reintenta solo)."""
    try:
        for c in CargueParrilla.query.filter(CargueParrilla.estado.in_(("enviando", "en_cola"))).all():
            c.estado = "parcial" if c.enviados else "fallido"
            c.error = ((c.error or "") + " Omnic se reinició durante el cargue: revisa En vivo antes de volver a cargar.")[:900]
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception("[PARRILLA] marcar interrumpidos")
