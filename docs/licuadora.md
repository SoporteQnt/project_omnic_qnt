# Licuadora

Oferta de descuento del mes para cada cliente de QNT: el valor con el que QNT acepta que salde la deuda.
Hasta octubre de 2026 se hacía con 5 notebooks de Colab en
`G:\Unidades compartidas\Analitica\Embudo de Conversión\ML - Simulador - Descuentos\AAAA\NN. Mes`.
Desde el 13/11/2026 (jcdelgadillo) vive en Omnic: **Licuadora** (`/licuadora`, debajo de Inicio, solo Admin).

Archivos: `licuadora.py` (reglas puras), `licuadora_bq.py` (consultas, archivos, cargue a BigQuery; CLI
`python licuadora_bq.py calcular [--sin-temporal]`), `services/bpm_rebanca.py` (BPM), bloque LICUADORA en
`app.py`, `templates/licuadora.html`. Datos de cada mes en `datos/licuadora/AAAA-MM/` (fuera de git):
`estado.json`, `propuesta.parquet`, el Excel para aprobación, `aprobado_subido.xlsx`, `aprobado.parquet`,
`final.parquet` y los Excel 1, 2 y 3 de mensajería.

## Flujo

1. **Calcular** (Paso 1 + Paso 2 de los notebooks). Intradía + perfil (`ML_conjunto_datos.Perfil_clientes`,
   buró, castigo) + parámetros de Riesgos (`riesgos.Parametro_descuentos`, `Parametro_cupos`,
   `Parametro_entidades`, `Produccion.maestra_parametros_ofertas`) → oferta mínima aceptada por cliente:
   `capital × (1 − (descuento + descuento autorizado)) × (1 + comisión)`, mínimo 10 % del capital, menos la
   rebaja de negociación (5 %, máximo $200.000), con piso 20 % (35 % entidades «Nueva», 15 % «Estrategicas»)
   y +5 %. Solo deudas > $500.000, una oferta por cliente (la de mayor recuperación). Después el filtro de
   clientes: estación de `Seguimiento_Intensidad_Estacion`, sin acuerdo ni pago del mes, sin «Otras
   prioridades» del mes, no judicializados, sin etapas de recompra/venta/medida cautelar. Guarda la propuesta
   en `Temporal.propuesta_descuento_licuadora_<Mes>_<AAAAMMDD>` (como antes) y arma el Excel para aprobación.
2. **Aprobación (manual, fuera de Omnic).** Se envía el Excel a **Carolina Bernal** (VP Comercial Masiva
   Adjunta), que ajusta a mano según las carteras más castigadas, y **Elizabeth Ramírez** (Gerente de
   Operaciones), que aprueba. En octubre también iban Hugo, Adriana Rodríguez, Jorge Loaiza y Ana María
   Cortés. Omnic nunca se salta este paso: no publica nada sin el Excel aprobado.
   El Excel trae las hojas **Licuadora Externos** (satélites, recaudo, jurídico: llevan GACS + IVA),
   **Licuadora Masivos** (internos: DIGITAL, QNT_RBK y MANTENIMIENTO, llevan membresía; Mantenimiento no va
   separado: en octubre se quedó por fuera por un error humano),
   con la columna verde «Final oferta sobre capital aprobado…» ya llena con la propuesta de Analítica.
   Comercial cambia esa columna o borra filas. Es el formato de la revisión de octubre
   (`Revision_de_licuadora_19102026_final.xlsx`).
3. **Subir el aprobado.** Valida hojas, columnas, repetidos y valores; compara con la propuesta (iguales,
   bajaron, subieron, quitados, nuevos, sobre el capital) y muestra el texto que verá el asesor.
4. **Publicar** (Paso 3 + 5 + 4). **El valor con cargos es el cálculo de Carolina** (jcdelgadillo 13/11/2026):
   columna «Valor con Gac» (Externos) o «Final oferta con membresia» (Masivos) del Excel
   aprobado, como en octubre. Solo las filas que no la traen (columna borrada o fórmulas sin calcular porque el
   archivo nunca se abrió en Excel) se calculan con los parámetros de la página, y Omnic lo avisa. Arma el texto
   con el mensaje del mes, vuelve a quitar a quien pagó o hizo acuerdo desde el cálculo, arma los Excel 1/2/3
   (19 columnas de siempre), reemplaza `Campanas.Campanas_licuadora_AAAAMM` (Contacto__c, Operado_Por__c,
   valor_oferta_bruto, Valor_oferta) y carga el BPM.

## BPM

`apirebanca.qnt.com.co` → `POST /api/GenericFunctions/bulk-update`, campo `con_campanaAccion` del Contacto,
lotes de 5.000 con 3 intentos. El notebook borraba a todo el intradía y luego cargaba; Omnic lo hace en una
sola pasada (primero los que tienen oferta, luego vacía al resto del intradía): mismo resultado, sin ratos
con todos los asesores sin oferta. Los lotes que fallan se pueden reintentar solos. Credenciales en
`config.json` → `licuadora.bpm` (`url`, `usuario`, `clave`); el notebook las tenía escritas en el código.

## Reglas que no se rompen

- Sin Excel aprobado no se publica. Comercial decide; las reglas del Paso 1 se cambian solo con su visto bueno.
- Porcentaje de recuperación para mensajería = `valor_oferta_bruto ÷ Saldo_Capital_cliente` (no Saldo_Total).
- La copia de prueba no escribe en BigQuery ni en el BPM (solo genera los Excel).
- Volver a calcular borra el aprobado del mes.

## Diferencias con los notebooks (a propósito)

- El mes anterior del perfil se calcula bien en enero (el notebook tenía el año escrito a mano).
- Los filtros usan el primer día del mes actual (el notebook «corregido» de octubre quedó con 2026-08-01).
- GACS y membresía salen del Excel de Carolina (octubre: GACS 23,8 %; membresía 200.000 hasta 500.000 de
  oferta y 350.000 encima). El código viejo tenía 21,5 % y leía la membresía de `app_OfertasParametrizacion`;
  ya no se usan. Los parámetros de la página son solo el respaldo y llenan la hoja Parámetros del Excel.
- El «Plan tasa 0» no se calcula (la causal siempre es «Disminución de ingresos», nunca aplicaba).

## Operadores

`OPERADORES_LICUADORA` y `CUPOS_HEREDADOS` en `licuadora.py`. Los satélites toman el cupo de
`QNT_RECAUDO_1_2`. QNT_COBRO_2 y CyC (satélites desde 11/2026, antes HELLO_BPO, ALVIA_TECH, SATELITE_1 y VICBRA)
se agregaron el 13/11/2026 (jcdelgadillo): no estaban en octubre porque no existían. Cuando llegue un
satélite nuevo hay que agregarlo en las dos listas (y en la lista de satélites de Omnic, ver CLAUDE.md).

`ENTIDADES_EXCLUIDAS` (`Entidad_principal` sin espacios): nunca reciben oferta, ni al calcular
(`calcular_ofertas`, conteo `sin_entidad_excluida`) ni al publicar (`sql_campos`). Desde el 10/12/2026
(jcdelgadillo): BANCODEBOGOTA9, cartera que salió (38.050 clientes en el intradía de noviembre → 4.935 en diciembre).

**Filtro de cartera** (`quitar_filtro_cartera` en `licuadora_bq.py`, desde el 10/12/2026): el mismo de toda base de
Omnic (`filtro_cartera.py`) se aplica al calcular (conteo `sin_filtro_cartera` y `filtro_cartera_motivos`) y
otra vez al publicar (`preparar_final`, antes de los Excel de mensajería, BigQuery y BPM). Si no se puede leer,
el cálculo o la publicación se cancelan (`ErrorFiltroCartera`). En diciembre quitó 29 (25 asesor de
confirmación, 3 etapa judicial, 1 recaudo del mes).

## Pendientes

- Mantenimiento de octubre se hizo aparte (`Temporal.LICUA_MAN_JUANCA`, 7.202, sumado a la tabla final:
  295.107 = 288.028 + 7.079) porque se excluyó por error. Ahora va en la hoja Licuadora Masivos.
- Fase 3: automatizar (calcular solo a inicio de mes y avisar).
