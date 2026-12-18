"""Carga al repositorio de terceros (dataset `Terceros`) de lo que ya existe (fase 2, 09/12/2026).

Fuentes (decisión de jcdelgadillo, 09/12/2026: solo estas por ahora):
- Drive «Bases Terceros» sincronizado en G: (Enviados, Recibidos, FOLIOS).
- 4 correos de Cocomunicaciones Digital reenviados por jbernal@ (adjuntos en datos/terceros/correos/).

Solo AGREGA filas (terceros_bq: nada se borra). Un archivo ya cargado (misma huella sha256 en
Terceros_Archivos) no se vuelve a cargar, así que correrlo dos veces no duplica.

Uso:
  python terceros_carga.py simular      arma todo y muestra conteos, sin subir nada
  python terceros_carga.py subir        sube a BigQuery lo que falte
  python terceros_carga.py informe      Excel de control en Descargas (lee BigQuery)
"""

import hashlib
import json
import os
import re
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

import terceros_bq as tb

BASE = Path(__file__).resolve().parent
DRIVE = Path(os.environ.get("TERCEROS_DRIVE",
                            r"G:\.shortcut-targets-by-id\1omwyoitG1dPyBcYhVvEAztY4NGCLLA3M\Bases Terceros"))
CORREOS = BASE / "datos" / "terceros" / "correos"

COCOM = "Cocomunicaciones Digital S.A.S."
QNT1140 = "Proveedor orden QNT-1140"
NOTA_DRIVE = "Archivos en Drive «Bases Terceros» (subidos por ssvaldes@ y jatriana@)."

# ---------------------------------------------------------------------------------------------
# Catálogo: un pedido por fila. Los conteos (enviadas, recibidas, positivas) se calculan al cargar.
# ---------------------------------------------------------------------------------------------
SOLICITUDES = [
    dict(solicitud_id="COCOM-20260622-LABORAL", proveedor=COCOM, tipo_dato="LABORAL",
         descripcion="Empleador e ingresos (consulta básica). Correo «Consulta Empleadores».",
         solicitado_por="jbernal@qnt.com.co", fecha_solicitud="2026-06-17", fecha_entrega="2026-06-22",
         estado="SIN_BASE_ENVIADA",
         observacion="Respuesta al pedido del 17/06 (el mismo correo que la entrega del 26/06); "
                     "solo se tiene la respuesta, no la base enviada."),
    dict(solicitud_id="COCOM-20260626-LABORAL", proveedor=COCOM, tipo_dato="LABORAL",
         descripcion="Empleador e ingresos. Correo «Consulta Empleadores».",
         solicitado_por="jbernal@qnt.com.co", fecha_solicitud="2026-06-17", fecha_entrega="2026-06-26",
         estado="SIN_BASE_ENVIADA",
         observacion="Respuesta al pedido del 17/06; solo se tiene la respuesta, no la base enviada."),
    dict(solicitud_id="COCOM-20260714-LABORAL", proveedor=COCOM, tipo_dato="LABORAL",
         descripcion="Localización de empleadores. Correo «Localización empleadores».",
         solicitado_por="jdmedina@qnt.com.co", fecha_solicitud="2026-07-09", fecha_entrega="2026-07-14",
         estado="SIN_BASE_ENVIADA", observacion="Solo se tiene la respuesta, no la base enviada."),
    dict(solicitud_id="COCOM-20260921-DEMOGRAFICO", proveedor=COCOM, tipo_dato="DEMOGRAFICO",
         descripcion="Validación de datos demográficos (EPS, dirección, teléfonos, correo). "
                     "Correo «Consulta Demograficos».",
         solicitado_por="jbernal@qnt.com.co", fecha_solicitud="2026-09-16", fecha_entrega="2026-09-21",
         estado="SIN_BASE_ENVIADA", observacion="Solo se tiene la respuesta, no la base enviada."),
    dict(solicitud_id="CONSOLIDADO-EMPLEADORES", proveedor="Por confirmar", tipo_dato="LABORAL",
         descripcion="Consolidado de empleadores que alguna vez llegaron, usado en 3 envíos de SMS de marzo "
                     "de 2026 (16/03, 19/03, 30/03). Correo «CONSOLIDADO EMPLEADORES».",
         solicitado_por="ccarreno@qnt.com.co", fecha_solicitud=None, fecha_entrega="2026-12-09",
         estado="ORIGEN_POR_CONFIRMAR",
         observacion="Lo envió César Carreño a Carolina el 09/12/2026. Proveedor y fecha del pedido original "
                     "por confirmar: solo 4 de las 2.265 cédulas coinciden con los pedidos de junio y julio."),
    dict(solicitud_id="QNT1140-ENV-001", proveedor=QNT1140, orden_proveedor="QNT-1140", tipo_dato="INMUEBLES",
         descripcion="Localización de inmuebles (VUR) y folios de matrícula.",
         fecha_solicitud="2026-11-19", fecha_entrega="2026-11-28", observacion=NOTA_DRIVE),
    dict(solicitud_id="QNT1140-ENV-002", proveedor=QNT1140, orden_proveedor="QNT-1140", tipo_dato="LOCALIZACION",
         descripcion="Demográfico y localización de clientes de Jurídico (Registraduría, ADRES, "
                     "celulares, fijos, correos, direcciones).",
         fecha_solicitud="2026-11-19", fecha_entrega="2026-11-23", observacion=NOTA_DRIVE),
    dict(solicitud_id="QNT1140-ENV-003", proveedor=QNT1140, orden_proveedor="QNT-1140", tipo_dato="FOLIOS",
         descripcion="Folios de matrícula de clientes (lista de matrículas + PDF).",
         fecha_solicitud="2026-11-19", fecha_entrega="2026-11-19", observacion=NOTA_DRIVE),
    dict(solicitud_id="QNT1140-ENV-004", proveedor=QNT1140, orden_proveedor="QNT-1140", tipo_dato="INMUEBLES",
         descripcion="Localización de inmuebles: Digital y RBK contacto mayo, base Carolina 24/11, "
                     "base RP montos altos.",
         fecha_solicitud="2026-11-24", fecha_entrega=None, observacion=NOTA_DRIVE),
]

# ---------------------------------------------------------------------------------------------
# Limpieza (reglas puras)
# ---------------------------------------------------------------------------------------------
RE_MATRICULA = re.compile(r"^\s*([0-9]{2,3}[A-Z]?)-([0-9]+)\s*$")


def cedula(v) -> str | None:
    """Solo dígitos, sin ceros a la izquierda; None si no queda nada."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = re.sub(r"\.0$", "", str(v).strip())
    s = re.sub(r"\D", "", s).lstrip("0")
    return s or None


def texto(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).strip()
    return s or None


def nombre(v) -> str | None:
    """Quita la basura del portal del proveedor: «\\nTotal:1\\n\\nVer más»."""
    s = texto(v)
    if not s:
        return None
    s = re.split(r"\s*(?:\n|Total:)", s)[0].strip()
    return s or None


def numero(v) -> str | None:
    s = texto(v)
    if s is None:
        return None
    s = re.sub(r"\.0$", "", s.replace(",", ""))
    return s if re.fullmatch(r"-?\d+(\.\d+)?", s) else None


def fecha(v) -> str | None:
    s = texto(v)
    if not s:
        return None
    try:
        d = pd.to_datetime(s, dayfirst=not re.match(r"^\d{4}-", s), errors="coerce")
    except Exception:
        return None
    return None if pd.isna(d) else d.date().isoformat()


def telefono(v) -> str | None:
    s = re.sub(r"\D", "", texto(v) or "")
    return s or None


def contacto_norm(tipo: str, v) -> str | None:
    s = texto(v)
    if not s:
        return None
    if tipo in ("CELULAR", "FIJO"):
        return telefono(s)
    if tipo == "CORREO":
        return s.lower()
    return re.sub(r"\s+", " ", s.upper())


def es_si(v) -> bool | None:
    s = texto(v)
    return None if s is None else s.upper().startswith("S")


HUELLAS = BASE / "datos" / "terceros" / "huellas.json"
_huellas = None


def sha256(p: Path) -> str:
    """Huella del archivo; se guarda por ruta + tamaño + fecha para no volver a leerlo desde Drive."""
    global _huellas
    if _huellas is None:
        _huellas = json.loads(HUELLAS.read_text(encoding="utf-8")) if HUELLAS.exists() else {}
    st = p.stat()
    clave = f"{p}|{st.st_size}|{int(st.st_mtime)}"
    if clave in _huellas:
        return _huellas[clave]
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    _huellas[clave] = h.hexdigest()
    if len(_huellas) % 100 == 0:
        guardar_huellas()
    return _huellas[clave]


def guardar_huellas():
    if _huellas is not None:
        HUELLAS.parent.mkdir(parents=True, exist_ok=True)
        HUELLAS.write_text(json.dumps(_huellas), encoding="utf-8")


def hojas(p: Path) -> dict:
    x = pd.ExcelFile(p)
    return {sh: x.parse(sh, dtype=str) for sh in x.sheet_names}


# ---------------------------------------------------------------------------------------------
# Armado
# ---------------------------------------------------------------------------------------------
class Carga:
    def __init__(self):
        self.carga_id = str(uuid.uuid4())
        self.cargado = datetime.now(timezone.utc).isoformat()
        self.filas = {k: [] for k in tb.ESQUEMAS}
        self.archivos = {}          # ruta → archivo_id
        self.avisos = []

    # -- comunes --------------------------------------------------------------------------------
    def _traza(self, aid, hoja=None, fila=None):
        return dict(carga_id=self.carga_id, cargado=self.cargado, archivo_id=aid, hoja=hoja, fila=fila)

    def archivo(self, p: Path, origen, solicitud_id, rol, fecha_archivo, ruta=None, correo_id=None,
                correo_fecha=None, ced=None, matricula=None, drive_id=None):
        aid = sha256(p)
        self.archivos[str(p)] = aid
        self.filas["Archivos"].append(dict(
            archivo_id=aid, nombre=p.name, tipo="PDF" if p.suffix.lower() == ".pdf" else
            ("EXCEL" if p.suffix.lower() in (".xlsx", ".xls") else "OTRO"),
            tamano_bytes=p.stat().st_size, origen=origen, ruta=ruta or str(p.parent.relative_to(p.anchor)),
            drive_id=drive_id, correo_id=correo_id, correo_fecha=correo_fecha, solicitud_id=solicitud_id,
            rol=rol, cedula=ced, matricula=matricula, fecha_archivo=fecha_archivo,
            carga_id=self.carga_id, cargado=self.cargado))
        return aid

    def crudo(self, aid, tablas: dict):
        for sh, df in tablas.items():
            df = df.dropna(axis=1, how="all")
            cols = [str(c) for c in df.columns]
            for i, row in enumerate(df.itertuples(index=False), start=1):
                d = {c: str(v) for c, v in zip(cols, row) if not (isinstance(v, float) and pd.isna(v))}
                if d:
                    self.filas["Crudo"].append(dict(archivo_id=aid, hoja=sh, fila=i,
                                                    datos=json.dumps(d, ensure_ascii=False),
                                                    carga_id=self.carga_id, cargado=self.cargado))

    def consulta(self, sol, tipo_dato, ced, resultado, aid, hoja, fila, fecha_dato=None, nombre_=None,
                 motivo=None, enviada=None, tipo_doc=None, contacto=None):
        self.filas["Consultas"].append(dict(
            solicitud_id=sol, cedula=ced, tipo_documento=tipo_doc, Contacto__c=contacto,
            fecha_dato=fecha_dato, tipo_dato=tipo_dato, nombre=nombre_, enviada=enviada,
            resultado=resultado, motivo=motivo, **self._traza(aid, hoja, fila)))

    def contacto(self, sol, ced, fecha_dato, tipo, valor, aid, hoja, fila, ciudad=None, fuentes=None,
                 compartido=None, usar=None):
        v = texto(valor)
        if not v:
            return
        self.filas["Contactos"].append(dict(
            solicitud_id=sol, cedula=ced, fecha_dato=fecha_dato, tipo=tipo, valor=v,
            valor_normalizado=contacto_norm(tipo, v), ciudad=texto(ciudad), fuentes=texto(fuentes),
            compartido_con=texto(compartido), usar=usar, **self._traza(aid, hoja, fila)))

    # -- Cocomunicaciones: laboral -----------------------------------------------------------------
    def cocom_laboral(self, sol, p: Path, fecha_dato, correo_id, correo_fecha, pos_hoja, neg_hoja):
        aid = self.archivo(p, "CORREO", sol, "RECIBIDO", fecha_dato, ruta=f"Gmail: {correo_id}",
                           correo_id=correo_id, correo_fecha=correo_fecha)
        t = hojas(p)
        self.crudo(aid, t)
        pos = t[pos_hoja].copy()
        pos["_fila"] = range(1, len(pos) + 1)
        sigue = pos["CEDULA"].isna()                     # segundo empleador del cliente de arriba
        pos["CEDULA"] = pos["CEDULA"].ffill()
        if "NOMBRE" in pos:
            pos["NOMBRE"] = pos["NOMBRE"].where(~sigue, None).ffill()
        pos["ESTADO"] = pos["ESTADO"].fillna(pos["ESTADO"].ffill())
        vistos = set()
        for r in pos.to_dict("records"):
            c = cedula(r["CEDULA"])
            if not c:
                continue
            if c not in vistos:
                vistos.add(c)
                self.consulta(sol, "LABORAL", c, "POSITIVO", aid, pos_hoja, r["_fila"], fecha_dato,
                              nombre(r.get("NOMBRE")), tipo_doc="CC")
            self.filas["Laboral"].append(dict(
                solicitud_id=sol, cedula=c, tipo_documento="CC", fecha_dato=fecha_dato,
                estado=texto(r.get("ESTADO")), empleador=texto(r.get("EMPLEADOR")),
                nit_empleador=cedula(r.get("NIT/CC")), tipo_contrato=texto(r.get("TIPO DE CONTRATO")),
                ultimo_ingreso=numero(r.get("ULTIMO INGRESO REPORTADO")),
                deducciones_ley=numero(r.get("DEDUCCIONES LEY")),
                deduccion_libranza=numero(r.get("DEDUCCION LIBRANZA")),
                otras_deducciones=numero(r.get("OTRAS DEDUCCIONES")),
                correo_empleador=texto(r.get("CORREO") or r.get("CORREO ELECTRONICO")),
                telefono_empleador=texto(r.get("TELEFONOS") or r.get("TELEFONO")),
                direccion_empleador=texto(r.get("DIRECCION ") or r.get("DIRECCION")),
                ciudad_empleador=texto(r.get("CIUDAD")),
                **self._traza(aid, pos_hoja, r["_fila"])))
        neg = t[neg_hoja]
        for i, r in enumerate(neg.to_dict("records"), start=1):
            c = cedula(r.get("CEDULA"))
            if c:
                self.consulta(sol, "LABORAL", c, "NEGATIVO", aid, neg_hoja, i, fecha_dato,
                              nombre(r.get("NOMBRE")), motivo=texto(r.get("ESTADO")), tipo_doc="CC")

    # -- Cocomunicaciones: demográfico -------------------------------------------------------------
    def cocom_demografico(self, sol, p: Path, fecha_dato, correo_id, correo_fecha):
        aid = self.archivo(p, "CORREO", sol, "RECIBIDO", fecha_dato, ruta=f"Gmail: {correo_id}",
                           correo_id=correo_id, correo_fecha=correo_fecha)
        t = hojas(p)
        self.crudo(aid, t)
        for hoja, resultado in (("DATOS POSITIVOS", "POSITIVO"), ("DATOS CORREOS", "POSITIVO"),
                                ("DATOS NEGATIVOS", "NEGATIVO")):
            for i, r in enumerate(t[hoja].to_dict("records"), start=1):
                c = cedula(r.get("IDENTIFICACION"))
                if not c:
                    continue
                eps = texto(r.get("EPS"))
                alerta = None
                if eps and "NO SE ENCUENTRA" in eps.upper():
                    alerta, eps = re.sub(r"^\d+\s*", "", eps), None
                estado = texto(r.get("ESTADO"))
                self.consulta(sol, "DEMOGRAFICO", c, resultado, aid, hoja, i, fecha_dato, nombre(r.get("NOMBRE")),
                              motivo=(estado or alerta) if resultado == "NEGATIVO" else None, tipo_doc="CC")
                self.filas["Demografico"].append(dict(
                    solicitud_id=sol, cedula=c, tipo_documento="CC", fecha_dato=fecha_dato,
                    nombre=nombre(r.get("NOMBRE")), estado_adres=estado, eps=eps,
                    municipio=texto(r.get("CIUDAD")), alerta=alerta, **self._traza(aid, hoja, i)))
                for tipo, col in (("DIRECCION", "DIRECCION"), ("FIJO", "TELEFONO"), ("CELULAR", "CELULAR"),
                                  ("CELULAR", "CELULAR 2"), ("CORREO", "CORREO")):
                    self.contacto(sol, c, fecha_dato, tipo, r.get(col), aid, hoja, i, ciudad=r.get("CIUDAD"))

    # -- Consolidado de empleadores (origen por confirmar) -------------------------------------------
    def consolidado_empleadores(self, sol, p: Path, correo_id, correo_fecha):
        aid = self.archivo(p, "CORREO", sol, "RECIBIDO", "2026-12-09", ruta=f"Gmail: {correo_id}",
                           correo_id=correo_id, correo_fecha=correo_fecha)
        t = hojas(p)
        self.crudo(aid, t)
        hoja = next(iter(t))
        for i, r in enumerate(t[hoja].to_dict("records"), start=1):
            c = cedula(r.get("Cedula"))
            if not c:
                continue
            emp = texto(r.get("EMPRESA_"))
            clase = (emp or "").upper()
            # Fecha del dato desconocida: se usó en SMS de marzo de 2026 (va en Crudo).
            if clase in ("NEGATIVO", ""):
                self.consulta(sol, "LABORAL", c, "NEGATIVO", aid, hoja, i, None, motivo="NEGATIVO",
                              tipo_doc="CC", contacto=texto(r.get("Contacto__c")))
                continue
            self.consulta(sol, "LABORAL", c, "POSITIVO", aid, hoja, i, None, tipo_doc="CC",
                          contacto=texto(r.get("Contacto__c")))
            independiente = clase in ("INDEPENDIENTE", "PENSIONADO")
            self.filas["Laboral"].append(dict(
                solicitud_id=sol, cedula=c, tipo_documento="CC", Contacto__c=texto(r.get("Contacto__c")),
                fecha_dato=None, empleador=None if independiente else emp,
                tipo_contrato=clase.capitalize() if independiente else None, **self._traza(aid, hoja, i)))

    # -- Base enviada (ENV-00X) --------------------------------------------------------------------
    def enviada(self, sol, p: Path, fecha_archivo, col_ced, col_nombre=None, col_contacto=None, drive_id=None):
        aid = self.archivo(p, "DRIVE", sol, "ENVIADO", fecha_archivo, drive_id=drive_id)
        t = hojas(p)
        self.crudo(aid, t)
        df = next(iter(t.values()))
        base = {}
        for i, r in enumerate(df.to_dict("records"), start=1):
            c = cedula(r.get(col_ced))
            if c and c not in base:
                base[c] = dict(fila=i, nombre=nombre(r.get(col_nombre)) if col_nombre else None,
                               contacto=texto(r.get(col_contacto)) if col_contacto else None,
                               tipo=texto(r.get("Tipo")) or texto(r.get("Tipo ID")))
        repetidas = len(df) - len(base)
        if repetidas:
            self.avisos.append(f"{sol}: la base enviada {p.name} tiene {repetidas} filas repetidas o sin cédula.")
        return aid, base

    def pendientes(self, sol, tipo_dato, base, recibidas: set, aid):
        for c, b in base.items():
            if c not in recibidas:
                self.consulta(sol, tipo_dato, c, "PENDIENTE", aid, None, b["fila"], None, b["nombre"],
                              enviada=True, contacto=b["contacto"])

    # -- Inmuebles (VUR) ----------------------------------------------------------------------------
    def vur(self, sol, df, hoja, aid, fecha_dato, base, ya: set | None = None, solo_extra=False):
        """Una fila por cliente en la hoja VUR; matrículas en grupos Matricula, Direccion, Depto, Ciudad.
        ya = (cedula, matricula) cargadas antes (para la re-entrega con matrículas extra)."""
        vistos, nuevas = set(), 0
        cols = list(df.columns)
        for i, row in enumerate(df.itertuples(index=False), start=1):
            vals = [texto(v) for v in row]
            r = dict(zip(cols, vals))
            c = cedula(r.get("Identificacion"))
            if not c:
                continue
            mats = []
            for j, v in enumerate(vals):
                if v and RE_MATRICULA.match(v) and j >= 3:
                    mats.append((v, *(vals[j + k] if j + k < len(vals) else None for k in (1, 2, 3))))
            if not solo_extra and c not in vistos:
                vistos.add(c)
                self.consulta(sol, "INMUEBLES", c, "POSITIVO" if mats else "NEGATIVO", aid, hoja, i, fecha_dato,
                              nombre(r.get("Nombres")), motivo=None if mats else "Sin inmuebles registrados en VUR",
                              enviada=c in base, tipo_doc=texto(r.get("Tipo")))
            for mat, direc, depto, ciudad in mats:
                m = RE_MATRICULA.match(mat)
                clave = (c, f"{m.group(1)}-{m.group(2)}")
                if ya is not None and clave in ya:
                    continue
                if ya is not None:
                    ya.add(clave)
                nuevas += 1
                self.filas["Inmuebles"].append(dict(
                    solicitud_id=sol, cedula=c, tipo_documento=texto(r.get("Tipo")), fecha_dato=fecha_dato,
                    matricula=clave[1], circulo=m.group(1), direccion=direc, departamento=depto, ciudad=ciudad,
                    **self._traza(aid, hoja, i)))
        return vistos, nuevas

    # -- Localización (ENV-002) ---------------------------------------------------------------------
    def localizacion(self, sol, p: Path, fecha_dato, base, drive_id=None):
        aid = self.archivo(p, "DRIVE", sol, "RECIBIDO", fecha_dato, drive_id=drive_id)
        t = hojas(p)
        self.crudo(aid, t)
        recibidas = set()
        con = t["Consolidado"]
        k = {re.sub(r"[^a-z#]", "", str(c).lower().replace("é", "e").replace("ú", "u").replace("í", "i")
                    .replace("ó", "o").replace("á", "a")): c for c in con.columns}
        for i, r in enumerate(con.to_dict("records"), start=1):
            c = cedula(r.get(k["cedula"]))
            if not c:
                continue
            recibidas.add(c)
            si = es_si(r.get(k["contactable"]))
            alerta = texto(r.get(k["alerta"]))
            self.consulta(sol, "LOCALIZACION", c, "POSITIVO" if si else "NEGATIVO", aid, "Consolidado", i, fecha_dato,
                          nombre(r.get(k["nombre"])), motivo=None if si else (alerta or "No contactable"),
                          enviada=c in base, tipo_doc="CC")
            self.filas["Demografico"].append(dict(
                solicitud_id=sol, cedula=c, tipo_documento="CC", fecha_dato=fecha_dato,
                nombre=nombre(r.get(k["nombre"])), estado_registraduria=texto(r.get(k["registraduria"])),
                estado_adres=texto(r.get(k["estadoadres"])), eps=texto(r.get(k["eps"])),
                regimen=texto(r.get(k["regimen"])), tipo_afiliado=texto(r.get(k["tipoafiliado"])),
                fecha_fin_afiliacion=fecha(r.get(k["fechafinafiliacion"])),
                fecha_nacimiento=fecha(r.get(k["fechanacimiento"])), sexo=texto(r.get(k["sexo"])),
                departamento=texto(r.get(k["departamento"])), municipio=texto(r.get(k["municipio"])),
                alerta=alerta, **self._traza(aid, "Consolidado", i)))
        det = t["Contactos detalle"]
        tipos = {"CELULAR": "CELULAR", "FIJO": "FIJO", "CORREO": "CORREO", "DIRECCION": "DIRECCION",
                 "DIRECCIÓN": "DIRECCION"}
        cols = list(det.columns)
        for i, r in enumerate(det.to_dict("records"), start=1):
            c = cedula(r.get(cols[0]))
            tipo = tipos.get((texto(r.get("Tipo")) or "").upper())
            if not c or not tipo:
                continue
            self.contacto(sol, c, fecha_dato, tipo, r.get("Valor"), aid, "Contactos detalle", i,
                          fuentes=r.get("Fuentes"), compartido=r.get(cols[-2]), usar=es_si(r.get("Usar")))
        return recibidas

    # -- Folios PDF -----------------------------------------------------------------------------------
    def folios(self):
        raiz = DRIVE / "FOLIOS"
        indice = {}
        pdfs = sorted(raiz.rglob("*.pdf"))
        for n, p in enumerate(pdfs, start=1):
            if n % 200 == 0:
                print(f"  folios: {n}/{len(pdfs)}", flush=True)
            carpeta = p.parent.relative_to(raiz).parts[0]
            fecha_archivo = re.search(r"(\d{4}-\d{2}-\d{2})", carpeta).group(1)
            sol = "QNT1140-ENV-003" if fecha_archivo == "2026-11-19" else "QNT1140-ENV-001"
            b = p.stem.strip()
            ced = mat = None
            m = (re.match(r"^(?:repetido_)?C_(\d+|SINCEDULA)_M_(.+)$", b) or None)
            if m:
                ced = cedula(m.group(1)) if m.group(1) != "SINCEDULA" else None
                mat = m.group(2).strip()
            elif re.match(r"^(\d+)_(\d+)$", b):
                ced, mat = cedula(b.split("_")[0]), b.split("_")[1]
            elif re.match(r"^(null)?_(\d+)$", b):
                mat = b.split("_")[-1]
            else:
                m = re.match(r"^(?:CC|NIT)\s*(\d+)", b, re.I)
                ced = cedula(m.group(1)) if m else None
            aid = self.archivo(p, "DRIVE", sol, "FOLIO", fecha_archivo, ced=ced, matricula=mat)
            if ced and mat:
                indice.setdefault((ced, mat), aid)
                indice.setdefault((ced, mat.split("-")[-1]), aid)
        for r in self.filas["Inmuebles"]:
            r["folio_archivo_id"] = indice.get((r["cedula"], r["matricula"])) or \
                indice.get((r["cedula"], r["matricula"].split("-")[-1]))

    # -- Todo -------------------------------------------------------------------------------------------
    def armar(self):
        env, rec = DRIVE / "Enviados", DRIVE / "Recibidos"
        # Cocomunicaciones (correos)
        self.cocom_laboral("COCOM-20260622-LABORAL", CORREOS / "RESULTADO EMPLEADOR E INGRESOS BASICA 22-06-2026.1.xlsx",
                           "2026-06-22", "1a25b30071ec3d36", "2026-06-22T20:36:00Z", "POSITIVOS", "NEGATIVOS")
        self.cocom_laboral("COCOM-20260626-LABORAL", CORREOS / "RESULTADO EMPLEADOR E INGRESOS 26-06-2026.xlsx",
                           "2026-06-26", "1a25b30d90cbfde4", "2026-06-26T21:38:00Z",
                           "RESULTADO POSITIVO", "RESULTADO NEGATIVO")
        self.cocom_laboral("COCOM-20260714-LABORAL", CORREOS / "RESULTADO EMPLEADOR E INGRESOS 14-07-2026.xlsx",
                           "2026-07-14", "1a25b31e3f66e713", "2026-07-14T17:43:00Z",
                           "RESULTADO GENERAL", "RESULTADO NEGATIVO")
        self.cocom_demografico("COCOM-20260921-DEMOGRAFICO", CORREOS / "ENTREGA LOCALIZACION EPS 21-09-2026.xlsx",
                               "2026-09-21", "1a25b2e2cf9144c3", "2026-09-21T20:44:00Z")

        self.consolidado_empleadores("CONSOLIDADO-EMPLEADORES", CORREOS / "Base Empleador Resultado_Consolidado.xlsx",
                                     "1a25b8b837407106", "2026-12-09T16:03:02Z")

        # ENV-001 inmuebles: base enviada + entrega 1 (VUR) + entrega 2 (VUR2 y matrículas extra de VUR1)
        s = "QNT1140-ENV-001"
        aid_b, base = self.enviada(s, env / "ENV-001-BASE LOCALIZACION INMUEBLES.xlsx", "2026-11-19", "CEUDLA ",
                                   "NOMBRE", drive_id="1o89xkQ7i_hWSfmmQnhXKeKza92ZV3yrD")
        p1 = rec / "ENV-001-ENTREGAPARCIAL_INMUEBLES_QNT1140.xlsx"
        a1 = self.archivo(p1, "DRIVE", s, "RECIBIDO", "2026-11-23", drive_id="16ZcOmzg6HCxlixHg6TIEJwXLuKgGlbTj")
        t1 = hojas(p1)
        self.crudo(a1, t1)
        ya = set()
        r1, _ = self.vur(s, t1["VUR"], "VUR", a1, "2026-11-23", base, ya=ya)
        p2 = rec / "ENTREGAPARCIAL2_INMUEBLES_QNT_1140.xlsx"
        a2 = self.archivo(p2, "DRIVE", s, "RECIBIDO", "2026-11-28", drive_id="1HTQCdRhwQsUe1XO63T8DanzDOtfCN70v")
        t2 = hojas(p2)
        self.crudo(a2, t2)
        _, extra = self.vur(s, t2["VUR1 entrega"], "VUR1 entrega", a2, "2026-11-28", base, ya=ya, solo_extra=True)
        self.avisos.append(f"{s}: la hoja «VUR1 entrega» de la 2.ª entrega repite las {len(r1)} cédulas de la 1.ª; "
                           f"solo se tomaron {extra} matrículas que la 1.ª no traía.")
        r2, _ = self.vur(s, t2["VUR2"], "VUR2", a2, "2026-11-28", base, ya=ya)
        self.pendientes(s, "INMUEBLES", base, r1 | r2, aid_b)

        # ENV-002 localización Jurídico
        s = "QNT1140-ENV-002"
        aid_b, base = self.enviada(s, env / "ENV-002-BASE LOCALIZACION JURIDICO.xlsx", "2026-11-19", "Identificacion",
                                   "Nombres", drive_id="1G9mIb-9NiJsaCI29RNZvYl2IHa1uCwyy")
        ra = self.localizacion(s, rec / "ENV-002-ENTREGA PARCIAL 1 QNT LOCALIZACION_QNT-1140.xlsx", "2026-11-23", base,
                               drive_id="1sPsRw8kgToMsxIwQppxmatFlnphM9hTy")
        rb = self.localizacion(s, rec / "ENV-002-ENTREGA PARCIAL 2  LOCALIZACION QNT_1140.xlsx", "2026-11-23", base,
                               drive_id="18-1JsqyCdEm2fprS-pqzuwSQ_eLVdqe1")
        if ra & rb:
            self.avisos.append(f"{s}: {len(ra & rb)} cédulas llegaron en las dos entregas parciales.")
        self.pendientes(s, "LOCALIZACION", base, ra | rb, aid_b)

        # ENV-003 folios: lista enviada + matrículas recibidas
        s = "QNT1140-ENV-003"
        aid_b, base = self.enviada(s, env / "ENV-003 - FOLIOS ENVIADOS.xlsx", "2026-11-19", "Identificacion", "Nombres",
                                   drive_id="1rtvGkF9m8yDdcyLcmMIIojv79MXm2dc3")
        p = rec / "ENV-003-FOLIOS RECIBIDOS 19112026.xlsx"
        a = self.archivo(p, "DRIVE", s, "RECIBIDO", "2026-11-19", drive_id="1WphnJcnoTRPekCDarKJaM0j80YKI4Nph")
        t = hojas(p)
        self.crudo(a, t)
        recibidas = set()
        for i, r in enumerate(next(iter(t.values())).to_dict("records"), start=1):
            c = cedula(r.get("Identificacion"))
            if not c:
                continue
            recibidas.add(c)
            mats = [texto(r.get(f"m{j}")) for j in range(1, 11)]
            mats = [m for m in mats if m and RE_MATRICULA.match(m)]
            self.consulta(s, "FOLIOS", c, "POSITIVO" if mats else "NEGATIVO", a, "Hoja1", i, "2026-11-19",
                          nombre(r.get("Nombres")), motivo=None if mats else "Sin matrículas",
                          enviada=c in base, tipo_doc="CC")
            for mat in mats:
                m = RE_MATRICULA.match(mat)
                self.filas["Inmuebles"].append(dict(
                    solicitud_id=s, cedula=c, tipo_documento="CC", fecha_dato="2026-11-19",
                    matricula=f"{m.group(1)}-{m.group(2)}", circulo=m.group(1), **self._traza(a, "Hoja1", i)))
        self.pendientes(s, "FOLIOS", base, recibidas, aid_b)

        # ENV-004 inmuebles (sin entrega todavía)
        s = "QNT1140-ENV-004"
        aid_b, base = self.enviada(s, env / "ENV-004-Consolidado contacto 24_11_2026_inmuebles.xlsx", "2026-11-25",
                                   "Cédula", "Nombre completo", "Contacto__c", drive_id="1GDj89DJwesSOOO2o3tRI6A2bFwk69awU")
        self.pendientes(s, "INMUEBLES", base, set(), aid_b)

        print("Excel listos; folios PDF…", flush=True)
        self.folios()
        guardar_huellas()
        self.solicitudes()

    def solicitudes(self):
        con = pd.DataFrame(self.filas["Consultas"])
        env = {r["solicitud_id"]: r for r in self.filas["Archivos"] if r["rol"] == "ENVIADO"}
        for s in SOLICITUDES:
            d = con[con.solicitud_id == s["solicitud_id"]]
            enviadas = d[d.enviada.fillna(False).astype(bool)].cedula.nunique() if s["solicitud_id"] in env else None
            recib = d[d.resultado != "PENDIENTE"].cedula.nunique()
            pos = d[d.resultado == "POSITIVO"].cedula.nunique()
            pend = d[d.resultado == "PENDIENTE"].cedula.nunique()
            estado = s.get("estado") or ("ABIERTA" if pend else "ENTREGADA")
            fila = {k: None for k in ("orden_proveedor", "solicitado_por", "fecha_entrega")}
            fila.update(s)
            fila.update(cedulas_enviadas=int(enviadas) if enviadas is not None else None,
                        cedulas_recibidas=int(recib), positivas=int(pos), estado=estado,
                        carga_id=self.carga_id, cargado=self.cargado)
            self.filas["Solicitudes"].append(fila)

    # -- Contacto__c ------------------------------------------------------------------------------------
    def cruzar_salesforce(self, client):
        ceds = sorted({r["cedula"] for k in ("Consultas", "Laboral", "Demografico", "Inmuebles", "Contactos")
                       for r in self.filas[k] if r.get("cedula")})
        from google.cloud import bigquery
        sql = """
        SELECT ced, ARRAY_AGG(Id ORDER BY SystemModstamp DESC LIMIT 1)[OFFSET(0)] AS Contacto__c,
               COUNT(DISTINCT Id) AS contactos
        FROM (
          SELECT Id, SystemModstamp,
                 LTRIM(REGEXP_REPLACE(CAST(ID_Cliente__c AS STRING), r'\\D', ''), '0') AS ced
          FROM `capable-arbor-209819.SalesForce.Contact`
          WHERE ID_Cliente__c IS NOT NULL
          QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY SystemModstamp DESC) = 1
        )
        WHERE ced IN UNNEST(@ceds)
        GROUP BY ced"""
        # El cruce lee ~4 GB de SalesForce.Contact: se guarda el del día para no repetirlo (simular → subir).
        cache = BASE / "datos" / "terceros" / f"cruce_salesforce_{date.today().isoformat()}.parquet"
        df = pd.read_parquet(cache) if cache.exists() else None
        if df is None or not set(ceds) <= set(df.attrs.get("ceds", [])) and \
                not set(ceds) <= set(pd.read_parquet(cache.with_suffix(".ceds.parquet")).ced):
            cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("ceds", "STRING", ceds)])
            df = client.query(sql, job_config=cfg).to_dataframe()
            cache.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(cache)
            pd.DataFrame({"ced": ceds}).to_parquet(cache.with_suffix(".ceds.parquet"))
        mapa = dict(zip(df.ced, df.Contacto__c))
        varios = int((df.contactos > 1).sum())
        for k in ("Consultas", "Laboral", "Demografico", "Inmuebles", "Contactos"):
            for r in self.filas[k]:
                if not r.get("Contacto__c") and r.get("cedula"):
                    r["Contacto__c"] = mapa.get(r["cedula"])
        self.avisos.append(f"Salesforce: {len(mapa)} de {len(ceds)} cédulas tienen Contacto__c "
                           f"({varios} con más de un contacto: se tomó el modificado más reciente).")

    def resumen(self):
        for k, v in self.filas.items():
            print(f"  {k:12s} {len(v):8d} filas")
        con = pd.DataFrame(self.filas["Consultas"])
        print(con.groupby(["solicitud_id", "resultado"]).cedula.nunique().unstack(fill_value=0).to_string())
        for a in self.avisos:
            print("  ·", a)


# ---------------------------------------------------------------------------------------------
# Subida (solo agrega)
# ---------------------------------------------------------------------------------------------
def subir(carga: Carga, client):
    from google.cloud import bigquery
    tb.asegurar(client)
    hechos = set(client.query(f"SELECT DISTINCT archivo_id FROM `{tb.tabla('Archivos')}`").to_dataframe().archivo_id)
    sol_hechas = set(client.query(f"SELECT DISTINCT solicitud_id FROM `{tb.tabla('Solicitudes')}`")
                     .to_dataframe().solicitud_id)
    if hechos:
        print(f"Ya hay {len(hechos)} archivos cargados: se omiten sus filas.")
    for nombre, filas in carga.filas.items():
        if nombre == "Solicitudes":
            filas = [r for r in filas if r["solicitud_id"] not in sol_hechas]
        else:
            filas = [r for r in filas if r.get("archivo_id") not in hechos]
        if not filas:
            print(f"  {nombre}: nada nuevo")
            continue
        esquema = tb.ESQUEMAS[nombre]
        nombres = {f.name for f in esquema}
        filas = [{k: v for k, v in r.items() if k in nombres} for r in filas]
        cfg = bigquery.LoadJobConfig(schema=esquema, write_disposition="WRITE_APPEND",
                                     source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON)
        client.load_table_from_json(filas, tb.tabla(nombre), job_config=cfg).result()
        print(f"  {nombre}: {len(filas)} filas agregadas")


def main():
    accion = sys.argv[1] if len(sys.argv) > 1 else ""
    if accion not in ("simular", "subir", "informe"):
        print(__doc__)
        sys.exit(1)
    from conexion_bigquery import get_bigquery_client
    client = get_bigquery_client()
    if accion == "informe":
        import terceros_informe
        print(terceros_informe.generar(client))
        return
    carga = Carga()
    carga.armar()
    carga.cruzar_salesforce(client)
    carga.resumen()
    if accion == "subir":
        subir(carga, client)


if __name__ == "__main__":
    main()
