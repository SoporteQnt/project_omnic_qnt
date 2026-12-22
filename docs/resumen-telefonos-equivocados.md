# Teléfonos equivocados en la piscina de Satélites (11/11/2026)

Investigación solo de lectura en BigQuery (`capable-arbor-209819`): no se creó, borró ni cambió ninguna tabla.
Sin nombres, cédulas ni teléfonos completos; los ejemplos muestran solo los 4 últimos dígitos.

**Datos de la piscina**
- Archivo: `BASE5_Prueba_06_11_completa.xlsx`.
- Campañas EstaQ: 177650 a 177656, skill 9005, predictivo.
- Día: 11/11/2026. Corte del marcador: las llamadas de 15:00 a 16:05, la primera hora de la piscina; la campaña siguió marcando después.

**GB leídos (dry run antes de cada consulta):**

| Consulta | GB |
|---|--:|
| Campaña | 0,02 |
| Tipificaciones de Salesforce del último mes | 0,02 |
| Gestiones de 6 meses de los clientes de la piscina (`MySql.qnt_GestionOportunidad`) | 1,85 |
| Intradía | 0,04 |
| `Omnic_Telefonos_Estado` | 0,92 |
| Tutelas | 0,01 |
| Marcador de 6 meses | 2,10 |
| Consulta corregida | 1,64 |
| Transcripciones del 9005 del 11/11 (`Temporal.transcripciones_llamadas`, Paso 8) | < 0,01 |
| **Total** | **≈ 6,6** |

## Conclusión

**No fue un error de cargue.**
- El teléfono marcado es el del archivo en los 11.867 registros.
- En los 2.796 audios, el Contacto__c y el teléfono del nombre del audio coinciden con Info1 y Telefono1.
- No hay corrimiento de filas: 0 de 12.239.
- El intradía no tiene clientes de Satélites repetidos.

**El problema es el teléfono que se escogió.**

| De dónde salen los «no es el titular» de la primera hora (237 equivocados + 30 terceros = 267) | Casos | % de los 267 |
|---|--:|--:|
| Teléfonos que hoy ya no se marcan por la regla de `telefonos_estado`: de otro cliente («ajeno», desde 09/11), fuera de la familia (desde 10/11), equivocado, lista negra o desconectado | 126 | 47 % |
| «Contestó alguien» (pasó a asesor) pero nunca el titular, en un número que no está en el intradía del cliente | 70 | 26 % |
| El resto | 71 | 27 % |

- La piscina no se filtró con los estados del día. Trae 818 contestadas en números que esa misma mañana ya figuraban como no marcables. El archivo se llama «06_11»: si se armó ese día, fue antes de las dos reglas de jcdelgadillo («ajeno» y «fuera de la familia»).
- El origen «1. Último contacto efectivo (audio), teléfono nuevo» es el peor:
  - Esa mañana, el 87 % de esos 470 teléfonos ya estaba como equivocado, fuera de la familia, lista negra o ajeno.
  - El día de ese audio solo 3 de 456 tuvieron gestión de contacto con el titular.
  - Que haya audio solo dice que alguien contestó y lo pasaron a un asesor. No dice que fuera el cliente.
- Los teléfonos que no están en el intradía del cliente son el 41 % de las contestadas, pero dejan el 81 % de los equivocados (193 de 237).
- La consulta corregida (Paso 7) habría evitado 235 de los 237 equivocados. A cambio, en 27 de los 74 contactos con el titular de esa hora habría marcado otro número del cliente.
- **Las grabaciones dicen lo mismo (Paso 8), sin depender de la tipificación del asesor:**
  - En 216 contestadas la persona dice que no es el titular («no lo conozco», «está equivocado», «no sé quién es»).
  - 195 de esas 216 (90 %) están en teléfonos que la consulta corregida quitaría. En los teléfonos que quita, el 26 % de las grabaciones con texto son «no es el titular»; en los que deja, el 3,4 %.
  - 71 de las 216 no quedaron tipificadas como equivocado: 29 «sin gestión» y 42 «no contesta». Son un 27 % más que los 267 de la tabla de arriba. Como no hay gestión de equivocado, `telefonos_estado` no los saca y se pueden volver a marcar.
- **Aparte:** 54 teléfonos de la piscina están en `Tablas_Reporteria.Telefonos_Tutela` («Correo SAC», «múltiples repeticiones»). 29 de ellos contestaron. El cargue a EstaQ no pasó por el filtro de tutelas.

## Paso 0. Cómo se marca «no es el titular»

**En `SalesForce.Gestion_Oportunidad__c`:**
- Los campos son `Estado_Contacto__c`, `Resultado_Principal__c` y `Resultado_Detalle__c`. El teléfono no está en esta tabla, así que para cruzar por número se usó `MySql.qnt_GestionOportunidad`: es la réplica casi en vivo, trae el teléfono en `ges_ubicacionContactoName` y es la misma fuente que usa Omnic.
- Valores del último mes:

| Estado | Principal | Detalle | Gestiones |
|---|---|---|--:|
| NO CONTACTADO | EQUIVOCADO | NO APLICA | 22.679 |
| NO CONTACTADO | NO PERTENECE | NO APLICA | 5.401 |
| CONTACTO CON TERCERO | MENSAJE CON TERCERO | TERCERO RELACIONADO | 6.638 |
| CONTACTO CON TERCERO | CONTACTO CON TERCERO | TERCERO NO RELACIONADO | 1.844 |
| NO CONTACTADO | NO CONTACTO | NUMERO ERRADO | 682 |

**Valores usados:**
- **Equivocado** (el número no es del cliente): principal EQUIVOCADO o NO PERTENECE, o detalle TERCERO NO RELACIONADO, NUMERO ERRADO o EQUIVOCADO. Es la regla de `telefonos_estado.py` más NUMERO ERRADO, que a ella se le escapa.
- **Tercero**: estado CONTACTO CON TERCERO, que es un familiar o conocido.
- **Titular**: CLIENTE CONTACTADO sin canal web.

**`Campanas_Marcador.resultado` de la campaña:** No Marcado 5.561 · Predictivo - Contesto Agente 2.796 · Marcado, no contestado 1.688 · Máquina Contestadora 1.498 · Desconectado 249 · Contestada sin Procesar 63 · Ingreso Cola 12.

## Paso A. El archivo y el «mejor teléfono»

**El archivo:**
- Columnas: `consecutivo`, `Telefono 1`, `Contacto__c`, `Origen`, `Probabilidad_contacto`, `Esta_en_el_archivo`.
- 12.241 filas, 12.241 clientes y 12.155 teléfonos distintos. Una fila no tiene teléfono. 54 teléfonos están en 2 o más clientes.

| Origen | Teléfonos | Contestadas | Equivocado | Tercero | Titular | % no titular |
|---|--:|--:|--:|--:|--:|--:|
| 1. Último contacto efectivo (audio), teléfono nuevo | 470 | 255 | 31 | 2 | 10 | 12,9 % |
| 2. Modelo de teléfono | 11.692 | 2.513 | 201 | 28 | 63 | 9,1 % |
| 3. Sin teléfono en el modelo: Telefono_1 del archivo | 79 | 28 | 5 | 0 | 1 | 17,9 % |

| ¿Está en el archivo (intradía)? | Contestadas | % no titular | % titular |
|---|--:|--:|--:|
| Sí (8.030 teléfonos) | 1.631 | 3,9 % | 3,5 % |
| No (4.211 teléfonos) | 1.165 | 17,4 % | 1,5 % |

**Cómo escoge el teléfono (en palabras simples):** es el esquema de jcdelgadillo.
- `Temporal.Omnic_Telefonos_Estado` (`telefonos_estado.py`) se rehace todos los días a las 05:30.
  - Tiene una fila por cliente × teléfono: la familia `Motor_Localizacion.Telefonos_Familia_2`, más los números que se marcaron o gestionaron.
  - Le pone a cada número un estado, que también es el orden: contacto → tercero → contestó → buzón → sin probar → no contesta. Los que no se marcan son desconectado, equivocado, lista negra, ajeno (09/11) y fuera de la familia (10/11).
  - Se arma con 24 meses de gestiones y con el marcador de los registros de un solo teléfono.
- `modelo_telefono.py` le da a cada número de ese estado una probabilidad de contacto con el titular (`Probabilidad_contacto`).
- El origen 1 toma el número del último audio contestado cuando no está en el archivo.

**Probabilidad del modelo:** en el cuarto de abajo (≤ 0,005) la tasa de no titular es 12,4 %, y en el siguiente 15,6 %. En los dos cuartos de arriba baja a 4,9 % y 3,5 %.

**No hay «bpmt».** No aparece ninguna tabla ni vista con ese nombre en `INFORMATION_SCHEMA` del proyecto.

**El teléfono del audio por posición fija** (`SUBSTR(audio, 70, 10)`):
- Hoy coincide con el REGEXP `PREDICTIVO-<Contacto__c>-<telefono>-` en los 2.796 audios, porque todos los Contacto__c tienen 18 caracteres.
- Un `CON_`+UUID corre la posición; conviene usar el REGEXP.

**¿El «teléfono del audio» era del titular?** 470 teléfonos de origen 1:
- **Estado esa mañana:** equivocado 232, fuera de la familia 129, lista negra 42, contacto 29, contesta 26, ajeno 8, otros 4.
- **El día de su último audio:** 400 sin gestión con ese número, 27 «no contesta», 25 equivocado, 3 titular, 1 tercero.

## Paso 1. Resumen de la campaña (15:00–16:05)

| Resultado | Registros | Clientes | Teléfonos | Transferidas (audio) |
|---|--:|--:|--:|--:|
| No Marcado | 5.561 | 5.561 | 5.531 | 0 |
| Predictivo - Contesto Agente | 2.796 | 2.796 | 2.782 | 2.796 |
| Marcado, no contestado | 1.688 | 1.688 | 1.683 | 0 |
| Maquina Contestadora | 1.498 | 1.498 | 1.490 | 0 |
| Desconectado | 249 | 249 | 248 | 0 |
| Contestada sin Procesar | 63 | 63 | 63 | 0 |
| Ingreso Cola | 12 | 12 | 12 | 0 |

**Gestión del asesor en las 2.796 contestadas** (la del mismo cliente, de 2 min antes a 60 min después, prefiriendo el mismo número):

| Gestión | Llamadas |
|---|--:|
| Sin gestión en esa hora (hablado mediano 11 s) | 1.239 |
| No contesta (el asesor no oyó a nadie) | 1.189 |
| **Equivocado** | **237** |
| Titular | 74 |
| Tercero | 30 |
| Buzón | 26 |

- De las 341 llamadas donde el asesor identificó a la persona, el 70 % fue equivocado, el 9 % tercero y solo el 22 % el titular.
- La transcripción del 9005 (en curso, ver README) va a mostrar qué se dijo en las «sin gestión» y en las «no contesta».

## Paso 2. ¿El teléfono marcado es de ese cliente? (contra los 5 teléfonos del intradía)

| Clase | Registros | Contestadas | Equivocado | Tercero | Titular | % no titular |
|---|--:|--:|--:|--:|--:|--:|
| TEL_DEL_CLIENTE | 7.788 | 1.640 | 44 | 20 | 58 | 3,9 % |
| TEL_DE_NADIE (no está en el intradía) | 3.038 | 889 | 146 | 10 | 14 | 17,5 % |
| TEL_DE_OTRO_CLIENTE | 1.041 | 267 | 47 | 0 | 2 | 17,6 % |
| INFO1_DIFERENTE_AL_AUDIO | 0 | 0 | — | — | — | — |

**Corrimiento:** el teléfono de la fila N está en los del cliente N−1 o N+1 en 0 de 12.239 casos. Los TEL_DE_OTRO_CLIENTE no salen de un archivo corrido: son números que el modelo o el audio le asignaron a este cliente y que están en el intradía de otro.

**10 ejemplos de TEL_DE_OTRO_CLIENTE contestados:**

| Consecutivo | Teléfono | Origen | Otros clientes con el número | Estado 05:30 | Gestión |
|---|---|---|--:|---|---|
| 49 | …0422 | 1 audio | 1 | equivocado | equivocado |
| 104 | …7379 | 1 audio | 1 | ajeno | titular |
| 144 | …1127 | 1 audio | 1 | equivocado | no contesta |
| 264 | …9000 | 1 audio | 1 | equivocado | equivocado |
| 391 | …7127 | 1 audio | 1 | equivocado | titular |
| 434 | …2654 | 1 audio | 1 | ajeno | equivocado |
| 2833 | …6259 | 2 modelo | 1 | contacto | no contesta |
| 4851 | …9997 | 2 modelo | 1 | contacto | no contesta |
| 5349 | …2543 | 2 modelo | 1 | ajeno | equivocado |
| 5359 | …6556 | 2 modelo | 1 | ajeno | no contesta |

**Estado del par cliente × teléfono esa mañana** (`Omnic_Telefonos_Estado`, rehecho a las 05:30, antes de marcar):

| Estado | Contestadas | Equivocado | Tercero | Titular | % no titular |
|---|--:|--:|--:|--:|--:|
| contacto | 1.544 | 42 | 17 | 57 | 3,8 % |
| contesta | 362 | 68 | 6 | 2 | 20,4 % |
| ajeno | 314 | 47 | 0 | 2 | 15,0 % |
| fuera_familia | 242 | 31 | 5 | 6 | 14,9 % |
| equivocado | 237 | 37 | 1 | 6 | 16,0 % |
| buzón / no contesta / lista negra / tercero / otros | 97 | 12 | 1 | 1 | 13,4 % |

- «contesta» = alguien contestó y nunca hubo contacto con el titular.
- Dentro de «contesta», fuera del intradía da 23,7 % de no titular; dentro, 6,0 %.

## Paso 3. Teléfonos compartidos (intradía de todas las operaciones)

| Clientes con ese número | Registros | Contestadas | % no titular |
|---|--:|--:|--:|
| 0 (no está en el intradía) | 3.038 | 889 | 17,5 % |
| 1 | 8.470 | 1.820 | 5,7 % |
| 2 | 341 | 78 | 9,0 % |
| 3–5 | 9 | 5 | 20,0 % |
| Más de 5 | 9 | 4 | 0,0 % |

- Si otro cliente ya tuvo contacto como titular en ese número, la tasa sube a 17,2 % (169 contestadas), frente a 9,1 %.
- Los números compartidos son pocos; pesan más los que no están en el intradía.

## Paso 4. Posición del teléfono

| Posición | Contestadas | % no titular |
|---|--:|--:|
| Telefono_1 | 1.327 | 2,9 % |
| Telefono_2 | 197 | 8,1 % |
| Telefono_3 | 109 | 8,3 % |
| Tel_Prioridad_4 / 5 | 7 | 0 % |
| No está en el intradía | 1.156 | 17,6 % |

## Paso 5. Historia del número (marcador de 6 meses, contestó un asesor y hablaron más de 20 s)

| Historia | Contestadas | % no titular |
|---|--:|--:|
| Ya tenía una tipificación de no titular antes | 1.010 | 6,8 % |
| Contacto con este cliente | 737 | 8,4 % |
| Contacto con este y con otro | 25 | 20,0 % |
| Contacto solo con OTRO cliente | 120 | 14,2 % |
| Sin contacto con asesor | 904 | 12,6 % |

753 de los 1.010 que «ya tenían» una tipificación de no titular tuvieron después contacto con el titular, y siguen en estado «contacto». Por eso la regla corregida no quita todo número con un equivocado viejo: solo quita los que no tuvieron contacto con el titular después.

## Paso 6. Duplicados en el intradía

- Satélites tiene 35.695 clientes en el intradía con la lista del prompt. Ninguno tiene más de una fila ni teléfonos distintos entre filas.
- Los 12.241 clientes de la piscina están hoy en el intradía: QNT_COBRO 4.040, AVALOGIC 3.084, QNT_COBRO_2 2.634 y CyC 2.483. Los dos últimos no están en la lista del prompt.

## Paso 7. Consulta corregida

Validaciones:
1. Una fila por cliente con desempate fijo.
2. Celular o fijo de 10 dígitos y sin tutela.
3. Sin «no es el titular» previo, salvo que después hubo contacto con el titular.
4. Teléfono compartido o de otro cliente: solo si este cliente tuvo contacto con el titular en él.
5. Fuera del intradía, solo números con contacto del titular. Fuera también los estados que ya no se marcan.
6. Primero el número con contacto del titular más reciente; después la posición.

**Resultado (solo SELECT, no se cargó):**
- Sobre todo el intradía de esos 8 operadores: 66.355 clientes con un número válido (66.352 teléfonos distintos). En 15.225 es un número con contacto del titular.
- Frente a la piscina original, de sus 12.241 clientes:
  - 11.613 quedan con teléfono: 6.824 con el mismo número y 4.789 con otro.
  - 628 no tienen ningún número válido.
  - Teléfonos distintos: 12.155 antes, 11.611 ahora.
- Con las contestadas de la primera hora:
  - **Teléfonos que seguirían (1.342):** 2 equivocados, 15 terceros y 47 titulares (1,3 % de no titular).
  - **Teléfonos que se quitarían (1.454):** 235 equivocados, 15 terceros y 27 titulares (17,2 %).

```sql
-- Piscina de Satélites con teléfonos validados (solo SELECT; no carga nada).
-- Una fila por cliente: Telefono1 = el teléfono a marcar, Info1 = su Contacto__c, tel_ultimos4 para revisar a ojo.
WITH
-- 1) Clientes: una fila por Contacto__c con desempate fijo (no ORDER BY Contacto__c).
--    Operadores de la piscina del 11/11 (el prompt nombra QNT_COBRO, VICBRA, SATELITE_1, HELLO_BPO, AVALOGIC;
--    la piscina real trae además QNT_COBRO_2 y CyC). Si la piscina lleva otro filtro (Base 5, nivel…), va aquí.
cli AS (
  SELECT * EXCEPT (rn) FROM (
    SELECT Contacto__c, Operado_Por__c, Telefono_1, Telefono_2, Telefono_3, Tel_Prioridad_4, Tel_Prioridad_5,
           ROW_NUMBER() OVER (PARTITION BY Contacto__c
                              ORDER BY Fecha DESC, Saldo_Capital_cliente DESC, Telefono_1, Telefono_2) AS rn
    FROM `capable-arbor-209819.Campanas.Campanas_intradia`
    WHERE Operado_Por__c IN ('QNT_COBRO', 'QNT_COBRO_2', 'VICBRA', 'SATELITE_1', 'HELLO_BPO', 'HELLO BPO', 'AVALOGIC', 'CyC')
      AND REGEXP_CONTAINS(IFNULL(Contacto__c, ''), r'^003[0-9A-Za-z]{15}$'))   -- fuera los CON_+UUID
  WHERE rn = 1
),
-- Teléfonos del intradía de cada cliente con su posición (1 = Telefono_1 … 5 = Tel_Prioridad_5).
pos AS (
  SELECT Contacto__c, RIGHT(REGEXP_REPLACE(IFNULL(x.t, ''), r'\D', ''), 10) AS tel, MIN(x.p) AS p
  FROM cli, UNNEST([STRUCT(Telefono_1 AS t, 1 AS p), (Telefono_2, 2), (Telefono_3, 3),
                    (Tel_Prioridad_4, 4), (Tel_Prioridad_5, 5)]) x
  GROUP BY 1, 2
),
-- Estado de cada teléfono de cada cliente (jcdelgadillo, se rehace a las 05:30 con 24 meses de gestiones
-- y el marcador de un teléfono): contacto con el titular, equivocado, ajeno, fuera de la familia…
est AS (
  SELECT Contacto__c, telefono AS tel, estado, IFNULL(contacto, 0) AS contacto, ult_contacto
  FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE Contacto__c IN (SELECT Contacto__c FROM cli)
),
-- 2) Candidatos: los del intradía y, fuera del intradía, SOLO los números donde un asesor ya registró
--    contacto con el titular. (Medido el 11/11: el teléfono fuera del intradía dio 17,5 % de «no es el
--    titular» frente a 3,9 %; el «contestó alguien» fuera del intradía, 23,7 %.)
cand AS (
  SELECT Contacto__c, tel, MIN(p) AS p FROM (
    SELECT Contacto__c, tel, p FROM pos
    UNION ALL
    SELECT Contacto__c, tel, 9 FROM est WHERE contacto > 0)
  WHERE REGEXP_CONTAINS(tel, r'^(3\d{9}|60\d{8})$')                       -- celular o fijo de 10 dígitos
  GROUP BY 1, 2
),
tutela AS (
  SELECT DISTINCT RIGHT(REGEXP_REPLACE(CAST(Telefono AS STRING), r'\D', ''), 10) AS tel
  FROM `capable-arbor-209819.Tablas_Reporteria.Telefonos_Tutela`
),
-- 3) «No es el titular» previo para ese cliente en ese número: EQUIVOCADO / NO PERTENECE /
--    TERCERO NO RELACIONADO y también NUMERO ERRADO (telefonos_estado no lo cuenta). Solo saca el número
--    si después NO hubo contacto con el titular en él (753 de las 1.544 contestadas en «contacto» tenían
--    un equivocado viejo y hoy dieron 3,8 % de no titular: quitarlas todas botaría números buenos).
no_tit AS (
  SELECT ID_ContactoSalesforce AS Contacto__c,
         RIGHT(REGEXP_REPLACE(IFNULL(ges_ubicacionContactoName, ''), r'\D', ''), 10) AS tel,
         MAX(ges_fechaGestion) AS ult_no_tit
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ges_fechaGestion >= DATETIME_SUB(CURRENT_DATETIME('America/Bogota'), INTERVAL 12 MONTH)
    AND ID_ContactoSalesforce IN (SELECT Contacto__c FROM cli)
    AND (UPPER(ges_resultadoPrincipal) IN ('EQUIVOCADO', 'NO PERTENECE')
         OR UPPER(ges_resultadoDetalle) IN ('TERCERO NO RELACIONADO', 'NUMERO ERRADO', 'EQUIVOCADO'))
  GROUP BY 1, 2
),
-- 4) Teléfonos compartidos: cuántos clientes lo tienen en el intradía (todas las operaciones) y cuántos
--    tuvieron contacto con el titular en él.
compartido AS (
  SELECT tel, COUNT(DISTINCT Contacto__c) AS n_clientes FROM (
    SELECT Contacto__c, RIGHT(REGEXP_REPLACE(IFNULL(t, ''), r'\D', ''), 10) AS tel
    FROM `capable-arbor-209819.Campanas.Campanas_intradia`,
         UNNEST([Telefono_1, Telefono_2, Telefono_3, Tel_Prioridad_4, Tel_Prioridad_5]) t)
  WHERE tel IN (SELECT tel FROM cand) GROUP BY 1
),
titular_en AS (
  SELECT telefono AS tel, COUNT(DISTINCT Contacto__c) AS n_titular
  FROM `capable-arbor-209819.Temporal.Omnic_Telefonos_Estado`
  WHERE IFNULL(contacto, 0) > 0 AND telefono IN (SELECT tel FROM cand) GROUP BY 1
),
valido AS (
  SELECT c.Contacto__c, c.tel, c.p, IFNULL(e.contacto, 0) AS contacto, e.ult_contacto
  FROM cand c
  LEFT JOIN est e USING (Contacto__c, tel)
  LEFT JOIN no_tit n USING (Contacto__c, tel)
  LEFT JOIN compartido s USING (tel)
  LEFT JOIN titular_en ti USING (tel)
  WHERE c.tel NOT IN (SELECT tel FROM tutela)
    -- desconectado, equivocado, lista negra, de otro cliente, fuera de la familia (telefonos_estado.NO_MARCAR)
    AND IFNULL(e.estado, '') NOT IN ('desconectado', 'equivocado', 'lista_negra', 'ajeno', 'fuera_familia')
    AND (n.ult_no_tit IS NULL OR (e.ult_contacto IS NOT NULL AND DATETIME(e.ult_contacto) > n.ult_no_tit))
    -- compartido por 2+ clientes: solo se deja al cliente con contacto del titular en ese número
    AND (IFNULL(s.n_clientes, 1) < 2 OR IFNULL(e.contacto, 0) > 0)
    -- si otro cliente tuvo contacto como titular en él y este no, es de otro
    AND (IFNULL(ti.n_titular, 0) - IF(IFNULL(e.contacto, 0) > 0, 1, 0) = 0 OR IFNULL(e.contacto, 0) > 0)
),
-- 5) Orden: primero el número con contacto del titular (el más reciente), luego la posición del intradía.
mejor AS (
  SELECT * EXCEPT (rn) FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY Contacto__c
                                 ORDER BY IF(contacto > 0, 0, 1), ult_contacto DESC, p, tel) AS rn
    FROM valido)
  WHERE rn = 1
)
-- 6) Archivo final: teléfono y cliente en la MISMA fila, más los 4 últimos dígitos para revisar.
SELECT m.tel AS Telefono1, m.Contacto__c AS Info1, RIGHT(m.tel, 4) AS tel_ultimos4,
       c.Operado_Por__c, m.p AS posicion_intradia, m.contacto > 0 AS con_contacto_titular
FROM mejor m JOIN cli c USING (Contacto__c)
```

## Paso 8. Lo que dicen las grabaciones (transcripción del 9005, 12/11/2026)

**Fuente:** `Temporal.transcripciones_llamadas` (`skill = '9005'`, `fecha = '2026-11-11'`), transcrita con Whisper local, sin costo.
- De las 2.082 contestadas de la primera hora con Id_Llamada, 1.941 tienen transcripción: 1.376 con texto y 565 sin voz (mediana: 4 s hablados).
- Tienen texto el 97–99 % de las tipificadas como equivocado, tercero o titular. De las «no contesta», el 71 %; de las «sin gestión», el 54 %.
- 180 de esas llamadas se volvieron a transcribir el 12/11. La pista de vocabulario hacía que Whisper la repitiera en vez de transcribir; sin esa corrección, las cuentas de abajo salían más bajas.

**Método:** frases buscadas en el texto. El asesor y el cliente van mezclados en un solo canal. Las cuentas son un piso: «otra conversación» guarda llamadas que no usan ninguna de estas frases.

| Lo que se oye | Frases (ejemplos) |
|---|---|
| Dice que no es el titular | «no lo conozco», «está equivocado», «no sé quién es», «esa persona», «este número no»; el cierre del asesor «disculpe la molestia» |
| Un tercero | «no se encuentra», «salió», «le doy el recado», «es mi hijo / esposa…» |
| Habla el titular | «soy yo», «con él habla», o se habla de plata: «millones», «un valor de», «descuento», «cuánto debo» |
| Nadie responde / solo «aló» | el asesor cierra «por falta de interacción»; o el 80 % o más de las palabras son saludos |

**Por tipificación del asesor** (llamadas con transcripción):

| Tipificación | Llamadas | Dice que no es el titular | Tercero | Titular | Nadie responde / solo «aló» | Otra conversación | Sin texto |
|---|--:|--:|--:|--:|--:|--:|--:|
| Equivocado | 237 | 133 (56 %) | 7 | 1 | 9 | 79 | 8 |
| Tercero | 30 | 3 | 11 | 2 | 1 | 12 | 1 |
| Titular | 73 | 9 | 3 | 28 | 0 | 32 | 1 |
| Sin gestión | 497 | 29 | 4 | 5 | 67 | 165 | 227 |
| No contesta | 1.080 | 42 | 4 | 28 | 202 | 486 | 318 |
| Buzón | 24 | 0 | 0 | 0 | 5 | 9 | 10 |

- **Equivocados:** el 56 % lo dicen con todas las letras y solo 1 de 237 suena a titular. El resto son conversaciones sin una de esas frases.
- **No titulares sin tipificar:** 71 (29 «sin gestión» + 42 «no contesta»). 58 de ellos están en teléfonos que la consulta corregida quitaría.
- **«No contesta»:**
  - 202 son el asesor que cierra por falta de interacción o solo «aló»: llamada muda o la persona no oye. 318 no tienen texto.
  - 28 hablan de plata. Puede ser el asesor leyendo la oferta sin respuesta, o un titular mal tipificado; habría que escucharlas.
- **Titular:** 9 de 73 tienen frases de no titular. Puede ser el titular que niega la deuda («no sé de qué me habla»).
- **Duración:** mediana de 23 s hablados cuando dicen que no es el titular, 39 s con un tercero y 56 s con el titular.

**Por grupo** (los de la conclusión):

| Grupo | Llamadas con transcripción | Dice que no es el titular | % |
|---|--:|--:|--:|
| No se debía marcar (regla 10/11) | 563 | 116 | 21 % |
| Contestó alguien y fuera del intradía | 214 | 49 | 23 % |
| El resto | 1.164 | 51 | 4 % |

**Frente a la consulta corregida (Paso 7):**

| Teléfono de la llamada | Llamadas con transcripción | Dice que no es el titular | % (sobre las que tienen texto) | Habla el titular |
|---|--:|--:|--:|--:|
| Se quitaría | 1.025 | 195 | 19,0 % (26,0 %) | 22 |
| Seguiría | 916 | 21 | 2,3 % (3,4 %) | 42 |

**Por estado del teléfono esa mañana** (% de grabaciones donde dice que no es el titular):
- Contacto: 4 % (40 de 1.059).
- Contestó: 19 % (51 de 263).
- Equivocado: 21 % (35 de 165).
- Ajeno: 22 % (47 de 210).
- Fuera de la familia: 17 % (29 de 171).
- Lista negra: 5 de 16.

**Por origen del teléfono:**
- «1. Último contacto efectivo (audio)»: 22 % (38 de 171).
- Modelo: 10 % (174 de 1.748).
- Telefono_1: 4 de 22. El README de esta rama muestra el avance cada hora.
