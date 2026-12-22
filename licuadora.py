"""
licuadora.py — reglas puras de la licuadora (oferta mensual de descuento por cliente de QNT).

jcdelgadillo 13/11/2026. Trae a Omnic los notebooks de Colab de la carpeta
«Embudo de Conversión/ML - Simulador - Descuentos/AAAA/NN. Mes» (octubre 2026):

  Paso 1  Código Licuadora      → oferta mínima aceptada por cliente (parámetros de Riesgos)
  Paso 2  Filtro Clientes       → solo los que pueden recibir oferta este mes
  ── APROBACIÓN ──              Carolina Bernal ajusta (carteras más castigadas) y Elizabeth Ramírez aprueba:
                                columna «Final oferta sobre capital aprobado» (sin GACS, IVA ni membresía)
  Paso 3  Membresía y GACS      → Valor_oferta + texto Campana_Accion__c (Excel 1, 2 y 3)
  Paso 4  Cargue BPM            → con_campanaAccion en Salesforce (services/bpm_rebanca.py)
  Paso 5  Cargue BigQuery       → Campanas.Campanas_licuadora_AAAAMM

Aquí no hay Flask, BigQuery ni red: todo recibe DataFrames y devuelve DataFrames, para poder
probarlo con datos falsos. Las consultas y archivos están en licuadora_bq.py. Detalle: docs/licuadora.md.

Las reglas del Paso 1 se copiaron TAL CUAL del notebook (incluidas sus rarezas, anotadas donde están):
cambiar una regla cambia las ofertas que aprueba Comercial, así que se cambia solo con su visto bueno.
"""

import re
import unicodedata

import numpy as np
import pandas as pd

# ---------------------------------------------------------------- operadores

# Cupos (riesgos.Parametro_cupos): operadores nuevos que toman el cupo de uno que ya está en la tabla.
CUPOS_HEREDADOS = {
    "QNT_RECAUDO_1_2": ["GENNIALS_BPO", "GENNIALS_BPO_2", "MAPNOVA", "ESTA_BIEN_GROUP", "QNT_COBRO",
                        "HELLO_BPO", "AVALOGIC", "ALVIA_TECH", "SATELITE_1", "VICBRA", "QNT_RECAUDO",
                        # satélites desde 11/2026 (no existían en octubre; jcdelgadillo 13/11/2026)
                        "QNT_COBRO_2", "CyC",
                        "AyS"],  # satélite desde 12/2026
    "QNT_RBK_2": ["QNT_RBK_1.1", "QNT_RBK_1.2", "QNT_RBK_2", "MANTENIMIENTO-QNT"],
    "DIGITAL_2": ["DIGITAL_ESPECIAL", "DIGITAL_1", "DIGITAL_2", "DIGITAL_MONTOS_BAJOS"],
    "QNT_JUD": ["QNT_JUD", "QNT_PERSONA_JURIDICA"],
    "MANTENIMIENTO-ESP-QNT": ["MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO-QNT-MORAS-ALTAS"],
    "MANTENIMIENTO_DIGITAL": ["MANTENIMIENTO_DIGITAL"],
}
# Operadores de la tabla de cupos que ya no se usan.
CUPOS_FUERA = ["COBYSER", "COLLECT_CENTER_1", "IBR_LATAM", "MORACERO", "LATOSENSU",
               "PISCINA_EXTERNO", "NEXTDATA", "RECUPERA", "SYNERJOY"]
# Jurídicos: entran aunque la deuda esté fuera del rango de cupos.
OPERADORES_SIN_RANGO = ["QNT_JUD", "QNT_PERSONA_JURIDICA"]

# Los únicos que reciben licuadora (Paso 1 y Paso 2).
OPERADORES_LICUADORA = [
    "GENNIALS_BPO", "MAPNOVA", "QNT_COBRO", "HELLO_BPO", "GENNIALS_BPO_2", "ESTA_BIEN_GROUP",
    "DIGITAL_2", "DIGITAL_MONTOS_BAJOS", "DIGITAL_1", "DIGITAL_ESPECIAL",
    "QNT_RBK_1.1", "QNT_RBK_2", "QNT_RBK_1.2",
    "QNT_RECAUDO", "ALVIA_TECH", "SATELITE_1", "VICBRA",
    "QNT_JUD", "QNT_PERSONA_JURIDICA",
    "MANTENIMIENTO-QNT-MORAS-ALTAS", "MANTENIMIENTO-ESP-QNT", "MANTENIMIENTO_DIGITAL",
    "MANTENIMIENTO-QNT", "AVALOGIC",
    "QNT_COBRO_2", "CyC",  # satélites desde 11/2026
    "AyS",  # satélite desde 12/2026
]

# Operadores que nunca reciben oferta (filtro de clientes, Pasos 2, 3 y 5).
OPERADORES_EXCLUIDOS = [
    "PAZ_SALVO", "GRADUADOS", "MORACERO_CD", "MORACERO_CD2", "MORACERO_CD3", "QNT_FALLECIDOS",
    "QNT_OPERADOR_ESPECIAL", "OPERACIONES_INTERNO", "GENNIALS_BPO_CD", "VENTAS_TERCEROSJUD",
    "QNT_INSOLVENCIA", "VENTAS",
]

# Entidades (Entidad_principal sin espacios) que nunca reciben oferta.
ENTIDADES_EXCLUIDAS = [
    "BANCODEBOGOTA9",  # jcdelgadillo 10/12/2026: cartera que salió (38.050 clientes en nov → 4.935 en dic)
]

ESTACIONES = [
    "A. NO LOCALIZADO BAJA", "B. NO LOCALIZADO MEDIA", "C. NO LOCALIZADO ALTA",
    "D. PERDIDO BAJA", "E. PERDIDO MEDIA", "F. PERDIDO ALTA",
    "J. LOCALIZADO CUELGA", "K. LOCALIZADO NO INTERESADO", "L. LOCALIZADO INGRESOS",
    "M. LOCALIZADO OTRAS PRIORIDADES - NEGOCIACIÓN", "N. LOCALIZADO VOLUNTAD",
]
ETAPAS_JUDICIALES_FUERA = ["RECOMPRA", "VENTA A TERCERO CESION", "VENTA A TERCEROS CESION",
                           "VENTA DEUDU", "PAGO DIRECTO", "CONCURSAL"]
SUBETAPAS_JUDICIALES_FUERA = ["CON MEDIDA CAUTELAR"]

# ---------------------------------------------------------------- números del Paso 1

CUOTA_DEFECTO = 350000
CAPITAL_MINIMO = 500000          # deudas de $500.000 o menos no reciben oferta
PISO_GENERAL = 0.20              # la oferta mínima nunca baja del 20 % del capital…
PISO_NUEVA = 0.35                # …35 % en entidades «Nueva»
PISO_ESTRATEGICA = 0.15          # …15 % en entidades «Estrategicas»
DESCUENTO_MAXIMO_PESOS = 200000  # rebaja de negociación: 5 % del capital, máximo $200.000
SUBIDA_OFERTA = 0.05             # la oferta sale 5 % por encima del mínimo

# ---------------------------------------------------------------- aprobación y cargos

HOJA_EXTERNOS = "Licuadora Externos"
HOJA_MASIVOS = "Licuadora Masivos"
HOJAS = [HOJA_EXTERNOS, HOJA_MASIVOS]  # Mantenimiento va en Masivos (jcdelgadillo 13/11/2026: en octubre
                                       # se quedó por fuera por error y no debe ir separado)

COL_APROBADO = {
    HOJA_EXTERNOS: "Final oferta sobre capital aprobado sin gacs",
    HOJA_MASIVOS: "Final oferta sobre capital aprobado sin membresia",
}
COL_CON_CARGO = {
    HOJA_EXTERNOS: "Valor con Gac",
    HOJA_MASIVOS: "Final oferta con membresia",
}

# Los de la revisión de octubre (Carolina Bernal, 19/10/2026). Se cambian en la página cada mes.
PARAMETROS_DEFECTO = {
    "gac": 0.238,                 # GACS + IVA de los externos
    "umbral_membresia": 500000,   # oferta ≤ umbral → membresía baja; si no, alta
    "membresia_baja": 200000,
    "membresia_alta": 350000,
    "mensaje": "🎃✨ Este octubre, que tus metas financieras no se queden en un susto. 💳 ",
}

COLUMNAS_MENSAJERIA = [
    "Contacto__c", "Operado_Por__c_x", "Valor_oferta", "Campana_Accion__c_Nueva", "Campana_Accion__c",
    "Operado_Por__c_y", "correo", "celular", "entidad", "Saldo_Total_cliente", "Name", "CANAL_LEY",
    "LEY_CONTACTO", "localizado_historico", "Fecha_Ultimo_contacto", "TiempoCastigo__c",
    "Judicializado__c", "Etapa_Judicial__c", "Estacion_Actual",
]

MESES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre",
         "Octubre", "Noviembre", "Diciembre"]


def nombre_mes(mes: int) -> str:
    return MESES[mes - 1]


# ================================================================ Paso 1

def puntaje_acierta(coacierta: pd.Series) -> pd.Series:
    """«726 - 797» → 726; «EXC…» → -1; «MAY…» → 800 (como el notebook: los 3 primeros caracteres)."""
    tres = coacierta.astype("string").str[0:3]
    valor = pd.to_numeric(tres, errors="coerce")
    valor = valor.mask(tres == "EXC", -1).mask(tres == "MAY", 800)
    return valor.astype(float)


def descuento_autorizado(perfil: pd.DataFrame, reglas: pd.DataFrame) -> pd.Series:
    """
    Puntos de riesgos.Parametro_descuentos (Variable, Frontera, Tipo, Peso) → % de descuento.

    BASE da los puntos de partida; cada regla STR suma su peso si la columna es igual a la frontera
    y cada FLOAT si está en el rango «[min,max]». Menos de 10 puntos → 10 %; si no, puntos / 100.
    (Se compara como texto: el notebook comparaba Perfil__c, que es número, con «1»…«9» y nunca
    coincidía; hoy esas reglas pesan 0, así que no cambia nada.)
    """
    r = reglas.reset_index(drop=True)
    variable, frontera, tipo, peso = (r.iloc[:, i] for i in range(4))
    puntos = pd.Series(float(peso[tipo == "BASE"].iloc[0]), index=perfil.index)
    for v, f, t, p in zip(variable, frontera, tipo, peso):
        if t == "STR":
            # fillna(False): con pandas 3 un campo vacío da NA (no False) y np.where se cae.
            igual = (perfil[v].astype("string") == str(f)).fillna(False).to_numpy(dtype=bool)
            puntos = puntos + np.where(igual, p, 0)
        elif t == "FLOAT":
            inf, sup = (float(x) for x in str(f).strip("[]").split(","))
            dentro = pd.to_numeric(perfil[v], errors="coerce").astype(float).between(inf, sup).to_numpy(dtype=bool)
            puntos = puntos + np.where(dentro, p, 0)
    return pd.Series(np.where(puntos < 10, 0.1, puntos / 100), index=perfil.index)


def armar_cupos(cupos: pd.DataFrame) -> pd.DataFrame:
    """Tabla de cupos + operadores nuevos que heredan cupos; quita los que ya no operan."""
    nuevos = []
    for origen, destinos in CUPOS_HEREDADOS.items():
        base = cupos[cupos["operador"] == origen]
        for d in destinos:
            nuevos.append(base.assign(operador=d))
    return pd.concat([cupos[~cupos["operador"].isin(CUPOS_FUERA)], *nuevos], ignore_index=True)


def calcular_ofertas(clientes: pd.DataFrame, perfil: pd.DataFrame, reglas: pd.DataFrame,
                     cupos: pd.DataFrame, entidades: pd.DataFrame, ml: pd.DataFrame) -> tuple:
    """
    Paso 1. clientes: Contacto__c, ID_Cliente__c, Entidad_contacto__c, Operado_Por__c, Vr_Capital_Deuda__c
    (intradía). perfil: consulta de perfil (licuadora_bq.SQL_PERFIL). Devuelve (propuesta, conteo) donde
    propuesta es una fila por cliente con Vr_Propuesta_Nueva y Recuperacion, y conteo dice cuántos
    clientes quedaron en cada filtro.
    """
    conteo = {"intradia": clientes["Contacto__c"].nunique()}
    perfil = perfil.copy()
    perfil["ACIERTA"] = puntaje_acierta(perfil["COACIERTA_MAS"])
    perfil["descuento_autorizado"] = descuento_autorizado(perfil, reglas)
    usar = ["Contacto__c", "gestion_cliente", "Telefono_1", "Email_1", "Perfil__c", "Saldo_Capital_cliente",
            "Saldo_Total_cliente", "Saldo_Pagado_cliente", "Altura_mora", "Judicializado__c",
            "Etapa_Judicial__c", "SubEtapa_Judicial__c", "tiempo_castigo", "descuento_autorizado"]
    df = clientes.merge(perfil[usar], on="Contacto__c", how="left")
    df = df.merge(armar_cupos(cupos)[["operador", "Saldo_min", "Saldo_max", "cuota"]],
                  how="left", left_on="Operado_Por__c", right_on="operador")
    df["Vr_Capital_Deuda__cx"] = df["Vr_Capital_Deuda__c"] - df["Saldo_Pagado_cliente"].fillna(0)

    # Deuda dentro del cupo del operador (los jurídicos entran igual).
    juridico = df["Operado_Por__c"].isin(OPERADORES_SIN_RANGO)
    en_rango = (df["Vr_Capital_Deuda__cx"] <= df["Saldo_max"]) & (df["Vr_Capital_Deuda__cx"] > df["Saldo_min"])
    df = df[juridico | en_rango.fillna(False)]
    conteo["con_cupo"] = df["Contacto__c"].nunique()

    df = df.assign(
        Etapa_Judicial__c=df["Etapa_Judicial__c"].astype(str).str.upper(),
        SubEtapa_Judicial__c=df["SubEtapa_Judicial__c"].astype(str).str.upper(),
        cuota=df["cuota"].fillna(CUOTA_DEFECTO),
        Plazo=1,  # Plazo__c siempre es 1 en el notebook
        Entidad_contacto__c=df["Entidad_contacto__c"].astype(str).str.replace(" ", "", regex=False),
    )
    df = df[~df["Entidad_contacto__c"].isin(ENTIDADES_EXCLUIDAS)]
    conteo["sin_entidad_excluida"] = df["Contacto__c"].nunique()
    df = df.merge(entidades[["Entidad", "Tipo"]], how="left", left_on="Entidad_contacto__c", right_on="Entidad")
    df["Perfil__c"] = pd.to_numeric(df["Perfil__c"], errors="coerce")
    ml = ml.assign(perfil=pd.to_numeric(ml["perfil"], errors="coerce"),
                   plazo=pd.to_numeric(ml["plazo"], errors="coerce"))
    df = df.merge(ml[["entidad", "perfil", "plazo", "descuento", "comision_qnt", "capital_min", "capital_max"]],
                  how="left", left_on=["Entidad_contacto__c", "Perfil__c", "Plazo"],
                  right_on=["entidad", "perfil", "plazo"])
    df = df[df["capital_min"].notna()]
    cap_min = df["capital_min"].astype(np.int64)
    cap_max = df["capital_max"].astype(np.int64)
    df = df[(df["Vr_Capital_Deuda__c"] <= cap_max) & (df["Vr_Capital_Deuda__c"] > cap_min)]
    conteo["con_parametro"] = df["Contacto__c"].nunique()

    # Valor mínimo aceptado. (El «Plan tasa 0» del notebook no aplica: la causal siempre es
    # «Disminución de ingresos».)
    cx = df["Vr_Capital_Deuda__cx"]
    valor_ml = cx * (1 - (df["descuento"] + df["descuento_autorizado"])) * (1 + df["comision_qnt"])
    aprobado = np.where(valor_ml < 0.1 * cx, 0.1 * cx, valor_ml)
    rebaja = np.where(cx * 0.05 > DESCUENTO_MAXIMO_PESOS, DESCUENTO_MAXIMO_PESOS, cx * 0.05)
    minimo = aprobado - rebaja
    ratio = minimo / cx
    minimo = np.where((ratio < PISO_NUEVA) & (df["Tipo"] == "Nueva"), cx * PISO_NUEVA,
             np.where((ratio < PISO_ESTRATEGICA) & (df["Tipo"] == "Estrategicas"), cx * PISO_ESTRATEGICA,
             np.where(ratio < PISO_GENERAL, cx * PISO_GENERAL, minimo)))
    df = df.assign(Vr_Propuesta_Nueva=minimo * (1 + SUBIDA_OFERTA))

    df = df[df["Vr_Capital_Deuda__cx"] > CAPITAL_MINIMO].rename(columns={"Vr_Capital_Deuda__cx": "Valor_Capital__c"})
    df["Recuperacion"] = df["Vr_Propuesta_Nueva"] / df["Valor_Capital__c"]
    df = (df.sort_values(["Contacto__c", "Recuperacion"], ascending=[True, False])
            .drop_duplicates("Contacto__c", keep="first"))
    conteo["mas_de_500_mil"] = len(df)
    df = df[df["Operado_Por__c"].isin(OPERADORES_LICUADORA)]
    conteo["operador_licuadora"] = len(df)
    columnas = ["Contacto__c", "ID_Cliente__c", "Operado_Por__c", "Entidad_contacto__c", "Saldo_Capital_cliente",
                "Saldo_Total_cliente", "Saldo_Pagado_cliente", "tiempo_castigo", "Judicializado__c",
                "Etapa_Judicial__c", "SubEtapa_Judicial__c", "Altura_mora", "Telefono_1", "Email_1",
                "Vr_Propuesta_Nueva", "Recuperacion"]
    return df[columnas].reset_index(drop=True), conteo


# ================================================================ Paso 2

def filtrar_clientes(propuesta: pd.DataFrame, estacion: pd.DataFrame) -> tuple:
    """
    Paso 2. estacion: Seguimiento_Intensidad_Estacion ya filtrada en BigQuery (sin acuerdo ni pago
    del mes, sin «Otras prioridades», no judicializados, operador permitido). Cruza por cliente y
    operador, deja las estaciones de la licuadora y saca las etapas judiciales de venta o recompra.
    """
    df = propuesta.merge(estacion, on=["Contacto__c", "Operado_Por__c"], how="inner")
    conteo = {"con_estacion": len(df)}
    df = df[df["Estacion_Actual"].isin(ESTACIONES) & df["Operado_Por__c"].isin(OPERADORES_LICUADORA)]
    df = df[~df["Etapa_Judicial__c"].isin(ETAPAS_JUDICIALES_FUERA)
            & ~df["SubEtapa_Judicial__c"].isin(SUBETAPAS_JUDICIALES_FUERA)]
    conteo["final"] = len(df)
    return df.reset_index(drop=True), conteo


def hoja_de(operador: str) -> str:
    """Hoja del Excel de aprobación. Externos = satélites, recaudo y jurídico (llevan GACS);
    Masivos = internos con membresía: DIGITAL, QNT_RBK y MANTENIMIENTO."""
    op = str(operador or "").upper()
    if op.startswith("DIGITAL") or op.startswith("QNT_RBK") or op.startswith("MANTENIMIENTO"):
        return HOJA_MASIVOS
    return HOJA_EXTERNOS


# ================================================================ aprobación

def _clave(texto) -> str:
    """Encabezado comparable: sin tildes, minúsculas, espacios simples."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip().lower()


def columna_aprobada(columnas) -> str | None:
    """La columna verde «Final oferta sobre capital aprobado…» (acepta los espacios dobles de octubre)."""
    for c in columnas:
        k = _clave(c)
        if k.startswith("final oferta sobre capital aprobado"):
            return c
    return None


def leer_hojas_aprobadas(hojas: dict) -> tuple:
    """
    hojas: nombre de hoja → DataFrame (lo que trae el Excel subido). Devuelve (aprobado, avisos):
    aprobado = Contacto__c, Operado_Por__c, Hoja, valor_oferta_bruto (+ Valor_con_cargo_excel si la hoja
    traía la columna con cargo calculada). Lanza ValueError si el archivo no sirve.
    """
    avisos, partes = [], []
    por_clave = {_clave(n): n for n in hojas}
    for hoja in HOJAS:
        nombre = por_clave.get(_clave(hoja))
        if nombre is None:
            continue
        d = hojas[nombre].copy()
        d.columns = [str(c).strip() for c in d.columns]
        if "Contacto__c" not in d.columns:
            raise ValueError(f"La hoja «{nombre}» no tiene la columna Contacto__c.")
        col = columna_aprobada(d.columns)
        if col is None:
            raise ValueError(f"La hoja «{nombre}» no tiene la columna «{COL_APROBADO[hoja]}».")
        d = d[d["Contacto__c"].notna() & (d["Contacto__c"].astype(str).str.strip() != "")]
        valor = pd.to_numeric(d[col], errors="coerce")
        malos = int(valor.isna().sum())
        if malos:
            avisos.append(f"{hoja}: {malos:,} clientes sin valor aprobado (no se publican).".replace(",", "."))
        p = pd.DataFrame({
            "Contacto__c": d["Contacto__c"].astype(str).str.strip(),
            # Sin pasar a mayúsculas: «CyC» se escribe así en Operado_Por__c.
            "Operado_Por__c": d.get("Operado_Por__c", pd.Series(index=d.index, dtype=str)).astype(str).str.strip(),
            "Hoja": hoja,
            "valor_oferta_bruto": valor.round(0),
        })
        con_cargo = next((c for c in d.columns if _clave(c) == _clave(COL_CON_CARGO[hoja])), None)
        if con_cargo:
            p["Valor_con_cargo_excel"] = pd.to_numeric(d[con_cargo], errors="coerce")
        partes.append(p[p["valor_oferta_bruto"].notna()])
    if not partes:
        raise ValueError("El Excel no tiene ninguna de las hojas " + ", ".join(f"«{h}»" for h in HOJAS) + ".")
    aprobado = pd.concat(partes, ignore_index=True)
    repetidos = aprobado["Contacto__c"].duplicated(keep=False)
    if repetidos.any():
        n = aprobado.loc[repetidos, "Contacto__c"].nunique()
        raise ValueError(f"Hay {n:,} clientes repetidos (en dos filas u hojas). Déjalos una sola vez.".replace(",", "."))
    if (aprobado["valor_oferta_bruto"] <= 0).any():
        n = int((aprobado["valor_oferta_bruto"] <= 0).sum())
        raise ValueError(f"Hay {n:,} ofertas en cero o negativas.".replace(",", "."))
    return aprobado, avisos


def aplicar_cargos(aprobado: pd.DataFrame, parametros: dict) -> pd.DataFrame:
    """
    Paso 3: valor con GACS + IVA (externos) o con membresía (masivos y mantenimiento).

    Manda el cálculo de Carolina (decisión de jcdelgadillo 13/11/2026): se toma la columna «Valor con Gac»
    o «Final oferta con membresia» del Excel aprobado, como hizo octubre. Solo si una fila no la trae
    (columna borrada, o un Excel que nunca se abrió en Excel y tiene las fórmulas sin calcular) se calcula
    con los parámetros del mes, y la columna Cargo_calculado_por queda en «omnic» para avisarlo.
    """
    p = {**PARAMETROS_DEFECTO, **(parametros or {})}
    bruto = aprobado["valor_oferta_bruto"].astype(float)
    externo = aprobado["Hoja"] == HOJA_EXTERNOS
    membresia = np.where(bruto <= float(p["umbral_membresia"]), float(p["membresia_baja"]), float(p["membresia_alta"]))
    calculado = np.where(externo, bruto * (1 + float(p["gac"])), bruto + membresia)
    if "Valor_con_cargo_excel" in aprobado.columns:
        excel = pd.to_numeric(aprobado["Valor_con_cargo_excel"], errors="coerce")
        de_excel = (excel > 0).to_numpy()
        valor = np.where(de_excel, excel.fillna(0).to_numpy(), calculado)
    else:
        de_excel = np.zeros(len(aprobado), dtype=bool)
        valor = calculado
    sufijo = np.where(externo, " Incluyendo GACS+IVA", " Incluyendo Membresía")
    out = aprobado.assign(Valor_oferta=np.round(valor, 0),
                          Cargo_calculado_por=np.where(de_excel, "excel", "omnic"))
    out["Campana_Accion__c_Nueva"] = [f"{pesos(v)}{s}" for v, s in zip(out["Valor_oferta"], sufijo)]
    out["Campana_Accion__c"] = str(p["mensaje"]) + out["Campana_Accion__c_Nueva"]
    return out


def pesos(valor) -> str:
    return f"${int(round(float(valor))):,}".replace(",", ".")


def comparar_con_propuesta(aprobado: pd.DataFrame, propuesta: pd.DataFrame | None) -> dict:
    """Cuánto cambió Comercial: iguales, subidas, bajadas, nuevos y quitados; por operador."""
    if propuesta is None or propuesta.empty:
        return {}
    pr = propuesta[["Contacto__c", "Operado_Por__c", "Vr_Propuesta_Nueva", "Saldo_Capital_cliente"]]
    m = aprobado.merge(pr.drop(columns="Operado_Por__c"), on="Contacto__c", how="left")
    antes = m["Vr_Propuesta_Nueva"].round(0)
    dif = m["valor_oferta_bruto"] - antes
    estado = np.where(antes.isna(), "nuevo", np.where(dif.abs() <= 1, "igual", np.where(dif > 0, "subio", "bajo")))
    m["estado"] = estado
    quitados = pr[~pr["Contacto__c"].isin(aprobado["Contacto__c"])]
    por_op = (m.groupby("Operado_Por__c")
                .agg(clientes=("Contacto__c", "size"), propuesta=("Vr_Propuesta_Nueva", "sum"),
                     aprobado=("valor_oferta_bruto", "sum"),
                     cambiados=("estado", lambda s: int((s != "igual").sum())))
                .reset_index())
    q = quitados.groupby("Operado_Por__c").size().rename("quitados").reset_index()
    por_op = por_op.merge(q, on="Operado_Por__c", how="outer").fillna(0).sort_values("clientes", ascending=False)
    return {
        "iguales": int((estado == "igual").sum()), "subieron": int((estado == "subio").sum()),
        "bajaron": int((estado == "bajo").sum()), "nuevos": int((estado == "nuevo").sum()),
        "quitados": int(len(quitados)),
        "suma_propuesta": float(m["Vr_Propuesta_Nueva"].sum()), "suma_aprobada": float(m["valor_oferta_bruto"].sum()),
        "sobre_capital": int((m["valor_oferta_bruto"] > m["Saldo_Capital_cliente"]).sum()),
        "por_operador": [{k: (v if isinstance(v, str) else float(v)) for k, v in r.items()}
                         for r in por_op.to_dict("records")],
    }


def tabla_licuadora(final: pd.DataFrame) -> pd.DataFrame:
    """Las 4 columnas de Campanas.Campanas_licuadora_AAAAMM (Paso 5)."""
    t = final[["Contacto__c", "Operado_Por__c", "valor_oferta_bruto", "Valor_oferta"]].copy()
    t["valor_oferta_bruto"] = t["valor_oferta_bruto"].astype("float64").round(0)
    t["Valor_oferta"] = t["Valor_oferta"].astype("float64")
    return t.drop_duplicates("Contacto__c").reset_index(drop=True)


def registros_bpm(todos: pd.Series, final: pd.DataFrame) -> pd.DataFrame:
    """
    Paso 4 en una sola pasada: los clientes con oferta llevan su texto y el resto del intradía queda
    vacío. El notebook primero borraba a todos y después cargaba (mientras tanto el asesor no veía
    oferta); el resultado final es el mismo. Primero van los que tienen oferta.
    """
    con = final[["Contacto__c", "Campana_Accion__c"]].drop_duplicates("Contacto__c")
    sin = pd.DataFrame({"Contacto__c": pd.Series(todos, dtype=str).dropna().drop_duplicates()})
    sin = sin[~sin["Contacto__c"].isin(con["Contacto__c"])].assign(Campana_Accion__c="")
    return (pd.concat([con, sin], ignore_index=True)
              .rename(columns={"Contacto__c": "ID_salesforce", "Campana_Accion__c": "con_campanaAccion"}))
