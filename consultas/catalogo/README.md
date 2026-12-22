# Catálogo de bases (`/bases`)

Cada concepto que el negocio pide por nombre («caídos», «otras prioridades», …) tiene aquí UNA definición aprobada por
jcdelgadillo, en un `.sql` que devuelve una fila por `Contacto__c` con sus columnas de detalle y usa `@desde` / `@hasta`.
`bases.py` le agrega lo que es igual para toda base para llamar (aprobado 30/11/2026):

- **Exclusiones estándar:** paz y salvo (operador PAZ_SALVO o acuerdo PYS), `Altura_mora` −99, saldo 0, fuera del intradía,
  contacto efectivo hoy (gestiones o intradía; sin página web, Facebook ni Instagram).
- **Operación:** los 6 grupos (MANTENIMIENTO, RECAUDO, DIGITAL, RBK, JURIDICO, EXTERNOS; el resto es OTROS), regla de `ciclo._sql_grupo`.
- **Teléfono:** estrategia de Esteban (`consultas/telefonos_intradia_simulacion.py`): último contacto efectivo, llamada primero, sin bloqueados.
- **Formato:** Excel en Descargas, hoja **Base** (Consecutivo, Telefono, Contacto__c, Operador, Operacion) y hoja **Detalle**.

```bash
python consultas/catalogo/bases.py lista
python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO --desde 2026-11-01 --hasta 2026-11-28 --conteo
python consultas/catalogo/bases.py caidos --operaciones RBK,DIGITAL,RECAUDO --desde 2026-11-01 --hasta 2026-11-28
```

`--conteo` solo cuenta (segundos); sin él también busca el teléfono y deja el Excel (~30 s). Opciones: `--con-contactados-hoy`, `--sql`,
`--skill` (entradas que lo piden, p. ej. `tiempo_hablado`), `--operadores QNT_COBRO,QNT_COBRO_2` (filtra el `Operado_Por__c` de hoy), `--limite N` (los N primeros según el orden de la entrada).

```bash
python consultas/catalogo/bases.py tiempo_hablado --skill 9047 --operaciones EXTERNOS --operadores QNT_COBRO,QNT_COBRO_2 --desde 2026-11-01 --hasta 2026-12-01
```

## Entradas

| Clave | Palabras clave | Definición | Parámetros | Decidido |
|---|---|---|---|---|
| `caidos` | caídos, acuerdos caídos, incumplidos | Último acuerdo abierto con una fecha de pago entre `@desde` y `@hasta` sin pagar completa. Sin días de gracia, por valor (pagado desde la firma vs. acordado acumulado), solo caídos **nuevos** del periodo. | `@desde` (1.º del mes), `@hasta` (ayer) | 30/11/2026 (152 en RBK/DIGITAL/RECAUDO, 01–28/11) |
| `otras_prioridades` | otras prioridades, OP | Mejor gestión del mes del intradía = «Otras prioridades», sin acuerdo ni pago en el mes. Detalle con fecha, agente, canal y observación de la última gestión OP del mes (14/12/2026, no cambia quién entra). | `@desde` = 1.º del mes actual | 30/11/2026 (289 en RBK/DIGITAL/RECAUDO); 14/12 128 |
| `otras_prioridades_gestion` | otras prioridades de las últimas semanas, otras prioridades en las gestiones | Al menos una gestión (`qnt_GestionOportunidad`) con explicación que empieza por «Otras prioridades» entre `@desde` y `@hasta` (puede cruzar de mes), sin acuerdo no anulado ni pago desde el 1.º del mes en curso. Columnas: gestiones OP, fecha y explicación de la última. | `@desde` = hoy − 14 días (por defecto), `@hasta` = hoy | 10/12/2026 (28 de RECAUDO, 26/11–10/12; 1.449 en todas) |
| `vigentes` | vigentes, clientes vigentes, acuerdos vigentes | Último acuerdo abierto (VIGENTE, PENDIENTE APROBACION, GENERADO) cuya cuota inicial (`Fecha_Cuota_1__c`) es hoy o después, dentro de `@desde`..`@hasta`. **No quita a los contactados hoy** (muchos firmaron hoy). | `@desde` y `@hasta` = hoy (solo las cuotas que vencen hoy) | 30/11/2026 (243 en las 6 operaciones) |
| `localizados` | localizados, localizado, localizados con teléfono de contacto | Estado de contacto de **hoy** en el intradía = LOCALIZADO (`localizado_historico`: contacto efectivo en los últimos 6 meses), tenga o no contacto este mes; sin acuerdo firmado (no anulado) ni pago desde `@desde`; los acuerdos más viejos se quedan. Teléfono estándar (el del contacto o, si no, el del modelo). | `@desde` = 1.º del mes; el 1.º de un mes, usar el mes anterior (`--desde` 1.º del mes pasado) | 01/12/2026 bcrodriguez (2.355 de MANTENIMIENTO con `--desde 2026-11-01`; 2.628 solo con diciembre) |
| `localizados_castigo` | localizados con menor castigo, castigo más bajo | Igual que `localizados`, ordenados por menos meses de castigo (`TiempoCastigo__c` del intradía, columna `Meses_castigo`) primero; con `--limite N` quedan los N de castigo más reciente. | Como `localizados` + `--limite` | 02/12/2026 (4.000 de 7.492 en RBK, `--desde 2026-11-01`: castigo de 32 a 92 meses) |
| `loc_perd_mayor_saldo` | localizados o perdidos de mayor saldo, saldo capital más alto | Estado de contacto de **hoy** en el intradía = LOCALIZADO o PERDIDO, sin acuerdo firmado (no anulado) ni pago desde `@desde`; acuerdos más viejos se quedan. Orden: `Saldo_Capital_cliente` de mayor a menor; con `--limite N` quedan los N de mayor saldo. | `@desde` = 1.º del mes, `--limite` | 14/12/2026 (29.387 en RBK; 200 con `--limite 200`) |
| `tiempo_hablado` | tiempo hablado, hablado, base de tiempo hablado | Llamada del marcador en el skill `--skill` con **más de 20 s hablados** (toda la historia hasta `@hasta`) cuya gestión **de esa llamada** (regla de Tipificación por campaña: de 2 min antes a 3 min después de colgar, la del asesor y de mayor contacto) es CLIENTE CONTACTADO y no es cuelga, no contesta, apagado, tercero, encuesta, acuerdo vigente, seguimiento acuerdo vigente ni pago realizado. Una fila por cliente (su última llamada que cumple). Salen los que firmaron acuerdo (no anulado) o pagaron desde `@desde`; los acuerdos viejos se quedan. Operador de hoy en el intradía con `--operadores`. | `--skill` (obligatorio), `--operadores` (opcional), `@desde` = desde cuándo saca acuerdo/pago, `@hasta` = ayer | 02/12/2026 bcrodriguez (1.863 de QNT_COBRO + QNT_COBRO_2, skill 9047, `--desde 2026-11-01`) |
| `otras_prioridades_6m` | otras prioridades de los últimos meses, OP últimos 6 meses | «Otras prioridades» como mejor gestión del mes en algún cierre mensual desde el mes de `@desde` o en el mes en curso. Salen acuerdo no anulado o pago **de este mes**; los viejos se quedan. Columnas `Mes_ultima_OP`, `Meses_con_OP`. | `@desde` = 1.º del primer mes de la ventana | 15/12/2026 bcrodriguez (442 de QNT_COBRO + QNT_COBRO_2, `--desde 2026-06-01`) |
| `nuevos_localizados_u_op` | nuevos localizados, nuevos localizados u otras prioridades | Nuevo localizado (`Fecha_Primer_contacto` del intradía ≥ `@desde`) **o** «Otras prioridades» como mejor gestión del mes en algún cierre mensual desde el mes de `@desde` (o en el mes en curso). Salen los que firmaron acuerdo no anulado o pagaron desde `@desde`; acuerdos más viejos se quedan. Columna `Motivo` (NUEVO LOCALIZADO / OTRAS PRIORIDADES / AMBOS). | `@desde` = hoy − 90 días | 02/12/2026 (206 de CyC, `--operadores CyC --desde 2026-09-03`) |
| `nuevos_localizados_sin_contacto_mes` | nuevos localizados sin contacto (este mes / en el mes) | Nuevo localizado (`Fecha_Primer_contacto` del intradía ≥ `@desde`) cuyo último contacto efectivo (`Fecha_Ultimo_contacto`) es antes del 1.º del mes en curso. Salen los que firmaron acuerdo no anulado o pagaron desde `@desde`; acuerdos más viejos se quedan. | `@desde` = hoy − 90 días | 09/12/2026 (176 de RBK, `--desde 2026-09-10`; 1.339 en todas) |
| `sin_contacto_mes` | sin contacto este mes, todo sin contacto en el mes | Todo cliente del intradía cuyo último contacto efectivo (`Fecha_Ultimo_contacto`) es antes del 1.º del mes en curso **o que nunca tuvo contacto** (localizados, perdidos y nunca localizados). Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. | `@desde` = 1.º del mes | 16/12/2026 bcrodriguez (27.835 de RBK) |
| `contactados_meses_anteriores` | contacto de octubre y noviembre sin contacto en diciembre, súper seguro, recontacto seguro, contactados los dos meses anteriores | Contacto efectivo (`Temporal.Contacto_Foto_Diaria`, un día por fila) en el mes anterior **con 2 o más días** Y en el mes de antes, ninguno desde `@desde` (foto + intradía). Sin acuerdo firmado no anulado ni pago desde `@desde`; acuerdos más viejos se quedan. `Nivel` 1 = 3+ días el mes anterior, 2 = 2 días. Columnas: días con contacto, intentos del marcador este mes, hora recomendada. **Revisar el estado del teléfono** (`Omnic_Telefonos_Estado`): el 11/12 57 teléfonos de contacto quedaron «equivocado» después del contacto y se sacaron a mano. | `@desde` = 1.º del mes | 11/12/2026 bcrodriguez (592 en las 6 operaciones: Nivel 1 221 · Nivel 2 371) |
| `op_asesoras` | contacto de Emili / Carol / Angela, pasar contacto a otro asesor | Todo contacto efectivo (CLIENTE CONTACTADO, sin No contesta, Fallas, reclamo, no reconoce, acuerdo cumplido) entre `@desde` y `@hasta` de Emily Geraldyn González Osorio, Carol Valentina Calderón Babativa o Angela Verónica Cadavid («Angela Suárez» no existe en gestiones), para pasarlo a otro asesor. Una fila por cliente (última gestión). Salen acuerdo no anulado o pago desde el 1.º del mes. Orden: asesora, explicación. | `@desde`, `@hasta` = la ventana | 11/12/2026 bcrodriguez (319 de MANTENIMIENTO, 03–09/12: Angela 211, Emily 69, Carol 39) |
| `contacto_historico_sin_contacto_mes` | contacto asegurado sin contacto este mes, contacto histórico | Contacto efectivo (gestiones, sin web) entre `@desde` y `@hasta` y **sin** contacto efectivo desde el 1.º del mes (gestiones ni intradía). Orden: más meses distintos contactado, luego más días, luego el más reciente. Salen último contacto renuente/no interesado, tercero, NO PERTENECE después del contacto, acuerdo no anulado o pago este mes y último acuerdo abierto hoy (VIGENTE, PENDIENTE APROBACION, GENERADO). **Solo celular** (sale quien no tiene celular). | `@desde` = 1.º del mes hace 6 meses, `@hasta` = fin del mes anterior (por defecto), `--limite` | 11/12/2026 (2.155 de JURIDICO, jun–nov; 100 con `--limite 100`) |
| `voluntad_pago_2026` | voluntad de pago, voluntad de pago sin contacto este mes | En algún mes entre `@desde` y `@hasta`, el **último contacto efectivo del mes** (gestiones, sin web/FB/IG) quedó «En negociación con voluntad de pago». Salen contacto efectivo u «Otras prioridades» este mes, acuerdo no anulado o pago desde el 1.º del mes y quien tiene hoy su último acuerdo abierto (VIGENTE, PENDIENTE APROBACION, GENERADO). Orden: último contacto más antiguo primero. | `@desde` = 2026-01-01, `@hasta` = fin del mes anterior | 11/12/2026 (5.743 de RBK; 5.000 subidos al Ciclo como Piscina 1–5/5) |
| `mant_especial_localizados` / `mant_especial_perdidos` | mantenimiento especial, moras altas, localizados, perdidos, menos barridos | `QNT_Comercial.Intradia_Mantenimiento` con `Operado_Por__c` MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS, `AsesorConfirmacion` vacío, mora ≠ −99 y `localizado_historico` = LOCALIZADO (o PERDIDO). Salen acuerdo no anulado o pago desde `@desde`. Orden: menos `Num_Barridos_mes`, desempata `Total_Barridos`; con `--limite 1500` quedan los primeros. | `@desde` (02/12: 2026-11-01), `--limite` | 02/12/2026 (1.500 + 1.500; cumplían 2.198 localizados y 4.628 perdidos) |
| `campanas_pm` | campañas PM, franja tarde, contactados en la tarde | `Intradia_Mantenimiento` con `Operado_Por__c` MANTENIMIENTO-ESP-QNT o MANTENIMIENTO-QNT-MORAS-ALTAS (sin MANTENIMIENTO_DIGITAL ni MANTENIMIENTO-QNT), sin `AsesorConfirmacion`, mora ≠ −99, último contacto antes de `@desde` (no contactados este mes; los intentos sin contestar no cuentan) y la **mayoría de sus días con contacto efectivo por llamada** (toda la historia, `qnt_GestionOportunidad`) en la tarde 12:00–17:59. Salen acuerdo no anulado (`Omnic_Acuerdos_Ultima` o `Fecha_Acuerdo_de_Pago__c_1` del intradía) o pago desde `@desde`. **Teléfono = el del último contacto en la tarde** (sin tutela ni lista negra), no la estrategia estándar. | `@desde` = 1.º del mes | 07/12/2026 jtortiz (2.229: ESP-QNT 1.120 + MORAS-ALTAS 1.109) |
| `pm_mismo_corte` | franja PM a corte del mismo día, PM mismo corte | Contacto efectivo por llamada en la tarde (12:00–17:59) del día 1 al día de `@hasta` en el mes anterior o en el de antes; sin contacto desde `@desde`; salen acuerdo no anulado o pago desde `@desde`. Teléfono = último contacto en la tarde que se pueda marcar (sin tutela, lista negra, equivocado, desconectado, ajeno ni fuera de familia; 16/12). Orden: más días en la tarde el mes anterior. | `@desde` = 1.º del mes, `@hasta` = ayer | 15/12/2026 bcrodriguez (397 de MANTENIMIENTO, corte día 14; 16/12 lee el intradía general: 484 de RBK, corte día 15) |
| `escainet` | escainet, última semana y negociación | **Una sola base intercalada 1 a 1** (`Orden_intercalado`): (a) contacto efectivo (`Contacto_Foto_Diaria`) en los **últimos 8 días** de alguno de los 6 meses anteriores (p. ej. 23–30/11, 24–31/10), tenga o no contacto este mes; (b) alguna gestión desde `@desde` con explicación «Otras Prioridades - Negociación». Si está en los dos, va como Negociación. Columna `Grupo` (ULTIMA SEMANA / NEGOCIACION). **Mantenimiento: solo ESP-QNT y MORAS-ALTAS** (MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL no se suben, 16/12). Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. | `@desde` = 1.º del mes | 16/12/2026 bcrodriguez (647 de MANTENIMIENTO: 621 última semana + 26 negociación; subida al Ciclo como predictivo PM) |
| `contacto_am` | contacto AM, franja AM, contacto de la mañana | Contacto efectivo por llamada en la mañana (07:00–11:59) entre `@desde` y `@hasta`, tenga o no contacto después. Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. Teléfono = el del último contacto en la mañana que se pueda marcar (sin tutela, lista negra, equivocado, desconectado, ajeno ni fuera de familia). Orden: más días con contacto AM. | `@desde`, `@hasta` = la ventana | 18/12/2026 bcrodriguez (337 de MANTENIMIENTO, 01–14/12; subidos 265 de ESP-QNT + MORAS-ALTAS al Ciclo) |
| `contacto_franja_11` | contacto de 11 a 12, franja 11:00–12:00 con teléfono y hora | Igual que `contacto_franja_pm` pero con hora (Colombia) de **11:00:00 a 11:59:59** (primero se pidió 10:30–12:00, cambiado el mismo día): contacto efectivo por llamada entre `@desde` y `@hasta`; un contacto en otra hora no lo saca. Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. Teléfono, fecha y hora del **último contacto en la franja** que se pueda marcar + `Dias_con_contacto_franja`. | `@desde`, `@hasta` = la ventana | 18/12/2026 bcrodriguez (412 de RBK, 01–15/12; 10 salieron por contacto hoy) |
| `renuentes` | renuentes, renuente, clientes renuentes | Mejor gestión del mes (cierre del intradía `Tablas_Mensuales.Campanas_intradia_AAAA_MM`, mes de `@desde`) con resultado RENUENTE; «No interesado» no cuenta. Salen los que después del mes firmaron acuerdo no anulado o pagaron. Operación de hoy. | `@desde`, `@hasta` = el mes (p. ej. 2026-08-01 a 2026-08-31) | 30/11/2026 (540 de RBK, agosto) |
| `renuentes_sin_cierre_localizados` / `renuentes_sin_cierre_perdidos` | altamente renuentes, renuentes duros, renuentes sin cierre, se habla pero no se cierra, hablados sin cierre (+ localizados / perdidos) | Estado de contacto de **hoy** = LOCALIZADO (o PERDIDO) que **habló con nosotros y nunca cerró**: al menos una conversación (CLIENTE CONTACTADO sin web/FB/IG, sin «titular cuelga» ni encuesta) entre `@desde` y `@hasta` en MySql + respaldo de Salesforce `BK_SF.Gestion_Oportunidad__BK_20251219` (2019–2025, la migración a MySql no pasó toda la historia), y **ningún acuerdo no anulado ni pago en toda la historia**. Orden: 1.º alguna vez RENUENTE (detalle) o NO INTERESADO (resultado principal), 2.º más días distintos con conversación, 3.º mayor saldo; con `--limite N` quedan los N primeros. «renuentes» a secas sigue siendo la entrada del mes. | `@desde` = hoy − 3650 días (toda la historia), `@hasta` = ayer, `--limite` | 16/12/2026 (RBK: cumplían 6.161 localizados y 19.042 perdidos; 2.000 + 6.000 con `--limite`, todos con algún RENUENTE/NO INTERESADO) |

## Notas por entrada

### `tiempo_hablado` (bcrodriguez 02/12/2026)

**Para qué:** base para un predictivo con los clientes que ya **hablaron** con un asesor del marcador (más de 20 s) en el
skill en que se va a enfocar la operación, cruzada con el intradía de hoy para que no se cuelen clientes que hoy son de
otra operación u operador. Normalmente: skill 9047 (COBRO), operadores QNT_COBRO y QNT_COBRO_2 (los dos están en EXTERNOS).

**La consulta de la que salió** (la que usaba el área, corrida a mano cambiando las fechas):

```sql
select ci.Contacto__c, ci.Operado_Por__c as operador,
       SAFE_CAST(cm.Tiempo_Hablado AS INT64) as segundos_hablados,
       cm.Telefono1 as telefono, gp.ges_resultadoPrincipal as tipificacion
from Campanas.Campanas_intradia ci
inner join SalesForce.Campanas_Marcador cm on cm.Info1 = ci.Contacto__c
inner join MySql.qnt_GestionOportunidad gp
  on gp.ID_ContactoSalesforce = ci.Contacto__c and DATE(gp.ges_fechaGestion) = cm.Fecha
where ci.Operado_Por__c in ('QNT_COBRO', 'QNT_COBRO_2') AND cm.Skill = "9047"
  and (ci.Altura_mora != -99 OR ci.Altura_mora IS NULL)
  and (ci.Fecha_Acuerdo_de_Pago__c_1 < "2026-11-01" OR ci.Fecha_Acuerdo_de_Pago__c_1 IS NULL)
  and ci.Recaudo_Mes_Actual IS NULL
  and gp.ges_estadoContacto in ("CLIENTE CONTACTADO")
  and gp.ges_resultadoPrincipal not in ("TITULAR CUELGA LLAMADA", "NO CONTESTA", "TELÉFONO APAGADO",
      "MENSAJE CON TERCERO", "ENCUESTA", "ACUERDO VIGENTE", "SEGUIMIENTO ACUERDO VIGENTE", "PAGO REALIZADO")
  and cm.Fecha <= "2026-11-01" and SAFE_CAST(cm.Tiempo_Hablado AS INT64) > 20
QUALIFY ROW_NUMBER() OVER (PARTITION BY ci.Contacto__c ORDER BY cm.Fecha DESC, gp.ges_fechaGestion DESC) = 1
```

**Qué se cambió y por qué (decidido con bcrodriguez el 02/12/2026):**

| Punto | Consulta original | En el catálogo | Por qué |
|---|---|---|---|
| Periodo de llamadas | `cm.Fecha <= "2026-11-01"` fijo, sin inicio | Toda la historia hasta `@hasta` (ayer) | Él lo pidió así; la fecha fija se quedaba vieja cada mes |
| Acuerdo / pago | Acuerdo del intradía desde 01/11 sale; `Recaudo_Mes_Actual IS NULL` | Sale quien firmó acuerdo no anulado (`Omnic_Acuerdos_Ultima` + intradía) o pagó (`Registro_Pago__c`) desde `@desde`; los acuerdos viejos se quedan | `Recaudo_Mes_Actual` viene vacío el 99,97 %: ese filtro no sacaba a nadie. El 02/12 se usó `--desde 2026-11-01` (diciembre llevaba 1 día) |
| Tipificación | Cualquier gestión del cliente ese **mismo día** (podía ser WhatsApp, inbound u otra llamada) | La gestión que el asesor guardó en **esa** llamada (regla de Tipificación por campaña, `tipificacion_marcador`) | Él prefirió la de la llamada: más exacta |
| Skill y operador | 9047 y QNT_COBRO / QNT_COBRO_2 fijos | `--skill` (obligatorio) y `--operadores` (opcional) en `bases.py` | Para usarla con cualquier skill u operador sin otra entrada |
| Mora −99, fuera del intradía | En el `WHERE` | Exclusiones estándar de `bases.py` (más paz y salvo, saldo 0 y contactados hoy) | Iguales para toda base |
| Teléfono | `cm.Telefono1` de la llamada | Estrategia estándar (último contacto efectivo; casi siempre el mismo número) | Default del catálogo, sin tutela ni lista negra |

**Primera corrida (02/12/2026, skill 9047, QNT_COBRO + QNT_COBRO_2, `--desde 2026-11-01 --hasta 2026-12-01`):**
3.758 clientes cumplen en todas las operaciones → 3.172 en EXTERNOS → 1.870 de los dos operadores → salen 3 paz y salvo,
3 contactados hoy y 1 sin teléfono = **1.863** (QNT_COBRO 1.147 · QNT_COBRO_2 716). Leyó 14,4 GB la base + 9,6 GB el
teléfono, ~30 s. Ojo: solo 264 tienen la llamada en nov–dic 2026, el resto viene de llamadas desde oct 2025 (por «toda
la historia»); si se quiere solo lo reciente, hay que poner una fecha de inicio a `llam0`. Casi todos quedan con
LOCALIZADO SIN ACUERDO (1.856 de 1.863); mediana 96 s hablados.

### `contactados_meses_anteriores` (bcrodriguez 11/12/2026)

**Para qué:** «pásame el contacto de noviembre y octubre con el que no hayamos tenido contacto en diciembre, que sea súper
seguro que va a salir». Seguro = más días con contacto en los meses anteriores; se midió con el mes análogo.

**Análogo (noviembre 2026):** clientes con contacto en septiembre (`Campanas_intradia_2026_09`) y en octubre (foto), sin
contacto el 1–10/11, marcados el 11–30/11 → contacto efectivo el 11–30/11:

| Días con contacto el mes anterior | Marcados | Contacto | % |
|---|---|---|---|
| Solo octubre (sin septiembre) | 4.571 | 897 | 19,6 % |
| Sep y oct, 1 día | 2.600 | 802 | 30,8 % |
| Sep y oct, 2 días (Nivel 2) | 974 | 403 | 41,4 % |
| Sep y oct, 3+ días (Nivel 1) | 638 | 343 | 53,8 % |

Con muchos intentos sin contacto en los primeros 10 días baja poco: con 11–20 intentos, Nivel 1 46 % y Nivel 2 43 %.
El 11/12/2026 casi toda la base ya llevaba 11–20 intentos en diciembre. Con 1 día (Nivel 3) habrían entrado 1.516 más.
Los de PAZ_SALVO (OTROS) no entran.

## Cómo se agrega una entrada

1. Aclarar la definición con jcdelgadillo (todas las preguntas juntas) y mostrarle los filtros como lista sí/no.
2. Escribir `<clave>.sql`: un solo `SELECT` (puede tener `WITH`), una fila por `Contacto__c`, sin `DECLARE`, con `@desde` / `@hasta`;
   no repetir las exclusiones estándar.
3. Agregar la línea en `CATALOGO` de `bases.py` y la fila de esta tabla, con la fecha de la decisión.
4. Si una definición cambia, se cambia aquí con la fecha nueva (no se crea otra con el mismo nombre).
| `inbound_sin_acuerdo` | inbound, llamaron, llamadas entrantes | Cliente con llamada entrante (`QNT_Comercial.inbound_qnt`, cualquier opción o cola) entre `@desde` y `@hasta`, sin acuerdo no anulado ni pago desde `@desde`. Una fila por cliente (su última llamada; columna `Llamadas`). | `@desde` = `@hasta` = día de las llamadas | 16/12/2026 bcrodriguez (2 de RBK el 15/12; 75 en todas) |
| `contacto_ventana` | todo el contacto del X al Y, contacto sin acuerdo, con la hora del contacto | Gestión CLIENTE CONTACTADO (`qnt_GestionOportunidad`, cualquier canal con teléfono: sin página web, Facebook ni Instagram) entre `@desde` y `@hasta`. Salen los que tuvieron contacto **después** de `@hasta` (gestiones o intradía) y los que firmaron acuerdo no anulado o pagaron **este mes**; acuerdos más viejos se quedan. Una fila por cliente: fecha, hora (Colombia), canal, asesor, resultado y explicación del último contacto en la ventana + `Dias_con_contacto`. | `@desde`, `@hasta` = la ventana del contacto | 17/12/2026 bcrodriguez (1.980 de RBK, 15/11–14/12: se quitaron los contactados 15–17/12) |
| `contacto_franja_pm` | contacto en la franja PM de 4 a 6, contacto de 16 a 18 con la hora | Contacto efectivo **por llamada** (marcador, llamada, inbound, outbound en `qnt_GestionOportunidad`) entre `@desde` y `@hasta` con hora (Colombia) de 16:00 a 17:59; un contacto en la mañana no lo saca. Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. Una fila por cliente: teléfono, fecha y hora del **último contacto PM** que se pueda marcar (sin tutela, lista negra ni equivocado/desconectado/ajeno/fuera de familia), asesor, resultado y `Dias_con_contacto_pm`. Mantenimiento: `--operadores MANTENIMIENTO-ESP-QNT,MANTENIMIENTO-QNT-MORAS-ALTAS`. | `@desde` = 1.º del mes, `@hasta` = ayer | 17/12/2026 bcrodriguez (112 de MANTENIMIENTO, 01–16/12: ESP-QNT 65 + MORAS-ALTAS 47) |
| `op_telefono_observacion` | otras prioridades con teléfono de la observación, fecha de la prioridad | Alguna gestión con explicación «Otras prioridades…» (`qnt_GestionOportunidad`, cualquier canal) desde `@desde`. **Teléfono = el celular (3XXXXXXXXX) o fijo (60XXXXXXXX) escrito en la observación** de su OP más reciente que tenga uno marcable (sin tutela, lista negra ni equivocado/desconectado/ajeno/fuera de familia); sin teléfono en ninguna observación OP, sale (casi todos son OP de landing page). Columnas `Fecha_prioridad` / `Hora_prioridad` / `Canal_prioridad` (la OP de donde sale el número), `Fecha_ultima_OP`, `OP_en_ventana`. Salen acuerdo no anulado o pago **este mes**. La observación no va al Excel. | `@desde` = 1.º del primer mes (2026-10-01 = últimos tres meses) | 17/12/2026 bcrodriguez (217 de RBK, oct–dic; 90 salieron sin teléfono en la observación) |
| `perdidos_saldo` | perdidos por saldo, saldos mayores de perdidos, perdidos de mayor saldo | Estado de contacto de **hoy** en el intradía = PERDIDO, con saldo capital ≥ 10 M (piso para que la descarga no traiga todos los perdidos). Salen acuerdo no anulado o pago desde `@desde`; acuerdos más viejos se quedan. Orden: saldo capital de mayor a menor; con `--limite N` quedan los N de mayor saldo. | `@desde` = 1.º del mes, `--limite` | 21/12/2026 bcrodriguez (800 de RBK de 7.279 ≥ 10 M: de 25,7 M a 422 M; solo 584 tenían ≥ 30 M) |
