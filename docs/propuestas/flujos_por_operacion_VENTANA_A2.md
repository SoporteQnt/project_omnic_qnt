# Propuesta de flujos de contacto — Mantenimiento, Jurídico y Externos (VENTANA A2)

> **Nota (17/12/2026):** MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL quedan fuera (en MAN solo ESP-QNT y MORAS-ALTAS). La versión que se usa es `flujos_por_operacion_UNION.md`.


Hecho la noche del 16 al 17/12/2026 por una sesión de Claude Code trabajando sola (ventana «A2»: la otra sesión
que también recibió el prompt de la ventana A escribe `flujos_por_operacion_VENTANA_A.md` en la rama
`brayan/propuesta-flujos-A`; esta va en `brayan/propuesta-flujos-A2` para no pisarse).
**Nada de esto se cargó, envió ni programó.** Solo consultas de lectura en BigQuery (~12 GB en total) y la lectura
cliente por cliente de Terminator del 17/12/2026 (intradía de hoy). Solo cifras agregadas; ningún dato de cliente.

Cómo leer las cifras:
- **Cuenta** = `Operado_Por__c` de HOY del cliente. Un cliente que terminó de pagar se fue a PAZ_SALVO y ya no
  aparece en su cuenta, así que los pagos de meses pasados por cuenta salen **por debajo** de lo real (sesgo de
  sobreviviente). Sirven para comparar cuentas entre sí, no para cuadrar con el comité.
- **Periodo de historia**: 01/09 al 16/12/2026 (gestiones, marcador, SMS, inbound, acuerdos y pagos), salvo donde se dice.
- **% contacto del marcador** = gestiones del asesor con canal MARCADOR AUTOMATICO tipificadas CLIENTE CONTACTADO ÷
  gestiones del asesor de ese canal (es contacto **por llamada que llegó al asesor**, no por registro cargado).
- **Segmento al momento de marcar** (Q4): meses entre el día marcado y el último «CLIENTE CONTACTADO» anterior.
- Las consultas están completas en el Anexo A (Q1–Q5). Las cifras que vienen de módulos de Omnic dicen de qué función.

---

## 1. Resumen de una página

### 1.1 Qué dicen los datos (lo que manda en el diseño)

| | Mantenimiento | Jurídico | Externos |
|---|---|---|---|
| Clientes hoy | 8.869 | 21.029 | 55.659 |
| % contacto marcador (por llamada al asesor) | **7,9 %** | 4,5 % | **2,0 %** |
| De los contactados del marcador, % que firma en 7 días | 5,7–10,5 % | **0,5–1,2 %** | 1,1–3,8 % |
| Canal donde se cierra el acuerdo | **Landing** (asistido + página: 432 de 488) | Call center / outbound manual | Call center |
| SMS que sí hace responder | **WhatsApp** (150 escribieron; llamar a la línea: 7) | **WhatsApp** (216; línea: 0) | **Llamar a la línea** (AVALOGIC 126, QNT_COBRO 162) |
| SMS link de pago (a quien tiene cuota) | ESP: 82 pagaron de 455 | 55 de 59, $298 M | AVALOGIC 99 de 157; QNT_COBRO 64 de 109 |
| Inbound: de los atendidos, % que firma | 59–67 % | 39 % | 40–56 % |
| Mejor hora del predictivo | 07:00 (9,7 %) y 17–18 h | **07:00 (7,4 %)** | 08:00 y 17–18 h; **14:00 la peor** en las tres |

### 1.2 Segmento → flujo corto → canales

| Operación | Segmento (clientes hoy) | Flujo corto | Canales en orden |
|---|---|---|---|
| Todas | RECAUDO: cuota vence ≤ 7 días (MAN 35 · JUD 14 · EXT 23) | SMS link de pago D-3 → doble vía D-1 → asesor manual el día D → D+1 a Caídos si no pagó | SMS · Doble vía · Manual |
| Todas | AL DÍA sin cuota en 7 días (MAN 172 · JUD 7 · EXT 33) | Solo SMS link de pago 3 días antes de cada cuota; no se llama | SMS |
| MAN | CAÍDO REC ≤ 60 d (240) y ANT 61 d–6 m (301) | Predictivo 07:00 tel. del acuerdo → SMS WhatsApp → predictivo tel. 2/3 14:30 → por debajo 17:00 | Pred · SMS WS · Pred |
| MAN | VENTA (124) | SMS landing 08:00 → asesor manual con landing asistido → predictivo 17:00 | SMS LAN · Manual · Pred |
| MAN | CALENTAR / renuente (345) | Nunca predictivo: SMS WhatsApp cada 7 días + IVR audio informativo | SMS WS · IVR audio |
| MAN | LOCALIZADO sin contacto del mes (1.505) | Predictivo 07:00 mejor tel. → 2ª ola 17:00 → tel. 2/3 → SMS WhatsApp 18:00 | Pred · SMS WS |
| MAN | PERDIDO REC (790) / ANT (1.319) | Receta Perdidos (IVR mudo → puente → predictivo) | IVR mudo · Pred |
| MAN | PERDIDO HIS (2.608) y NO LOC (122) | IVR audio informativo (marca 1 / WhatsApp) + SMS WhatsApp; no predictivo directo | IVR audio · SMS WS |
| JUD | CAÍDOS (119) y VENTA (226) | **Asesor jurídico manual** 07:00 (el predictivo no cierra en JUD) → SMS WhatsApp → 2º intento manual 16:30 | Manual · SMS WS · Manual |
| JUD | LOCALIZADO (2.864) | Predictivo 07:00 que **encuentra y agenda** con el asesor jurídico → 2ª ola 17:00 → SMS WhatsApp | Pred · Manual · SMS WS |
| JUD | PERDIDO REC (1.748) / ANT (3.205) | Receta Perdidos con inicio 07:00 | IVR mudo · Pred |
| JUD | PERDIDO HIS (6.575) / NO LOC (5.800) | IVR audio (escucha 14–15 %) + SMS WhatsApp; barrido de NO LOC | IVR audio · SMS WS · IVR mudo |
| EXT | CAÍDOS (479) / VENTA (294) | Asesor del satélite manual 08:00 → SMS llamar a la línea → predictivo por debajo 17:00 | Manual · SMS PBX · Pred |
| EXT | LOCALIZADO (6.599) | Predictivo 08:00 al teléfono bueno → IVR mudo tel. 2/3 13–15 h → 2ª ola 17:00 → SMS línea 18:00 | Pred · IVR mudo · SMS PBX |
| EXT | PERDIDOS (23.816) y NO LOC (23.583) | IVR mudo / barrido → puente al predictivo; SMS línea a los que nunca contestan | IVR mudo · Pred · SMS PBX |
| Todas | FUERA: paz y salvo en trámite, pagado completo, pagó este mes, filtro de cartera | **No se contacta** (motivo guardado) | — |

### 1.3 Diferencias por cuenta (dónde el flujo cambia)

| Operación | Cuenta | En qué se diferencia (datos) | ¿Flujo distinto? Qué cambia |
|---|---|---|---|
| MAN | MANTENIMIENTO-ESP-QNT (5.072) | Mora mediana 0; 60 % perdidos; cierra por landing (284 de 308) | **Es el flujo general** de MAN |
| MAN | MANTENIMIENTO-QNT-MORAS-ALTAS (3.564) | Mora mediana 49 d; 69 % perdidos; inbound cierra 67 %; contacto→acuerdo 4,4 % (ESP 6,5 %) | Sí: después de contactar sin acuerdo, **SMS WhatsApp con oferta** en vez de reintento de predictivo; más peso a la receta Perdidos |
| MAN | MANTENIMIENTO-QNT (109) | Contacto 22,6 %; 43 pagadores al mes (39 %) | Sí: **sin predictivo** (base muy chica): asesor manual asignado + SMS link de pago |
| MAN | MANTENIMIENTO_DIGITAL (207) | Paga solo: ~205 pagadores al mes; contacto 38 % | Sí: **solo SMS link de pago** D-3; los 29 caídos recientes, a asesor manual el mismo día |
| JUD | QNT_JUD (19.299) | Saldo mediano $25,2 M; 99 % con etapa judicial; contacta pero no firma en el marcador (0,5 %) | **Es el flujo general** de JUD |
| JUD | QNT_PERSONA_JURIDICA (1.743) | Empresas: 68 % nunca localizadas; contacto 1,4 %; escuchan el audio 15 % | Sí: **email + investigación manual** de teléfono; IVR audio; predictivo solo a localizados |
| EXT | AVALOGIC (17.446) | Acuerdos al alza (70 en nov); SMS línea y link de pago responden; perdidos HIS que contestan firman 21 % | **Es el flujo general** de EXT |
| EXT | QNT_COBRO (20.912) | El que más llama por SMS (162); link de pago $158 M; 18 h 5,0 % | No cambia: igual a AVALOGIC (con 2ª ola 17:00) |
| EXT | CyC (17.370) | Contacta igual (2,1 %) pero **no firma**: 1,1 % de los contactados (AVALOGIC 2,8 %); SMS WhatsApp 0 respuestas; ~0 pagos | Sí: **menos volumen a perdidos**, foco en localizados ≤ 1 mes y caídos, y revisar oferta/guion con el líder antes de subir volumen |

---

## 2. Convenciones comunes a las tres operaciones

### 2.1 Reglas que ningún paso se salta
- Ventana Ley 2300: L–V 07:00–19:00, sábado 08:00–15:00, nunca domingos ni festivos (`horario_contacto.py`).
  Los pasos de 07:00 corren a las 08:00 los sábados; el de 18:00 no existe los sábados (pasa a 14:00).
- Antes de cada carga: filtro de cartera (`filtro_cartera.py`), tutelas y lista negra (`wolkvox_filtros.py`),
  teléfonos desconectados/equivocados/lista negra fuera (`telefonos_estado.py`). Si alguno no carga, no se carga.
- Tamaños: predictivo 1.500–3.000 (más chico → **asesor manual**, ver 2.4), SMS ≤ 30.000, IVR audio ≤ 10.000,
  doble/triple vía ≤ 1.500.
- Todo predictivo: 4 vueltas, remarcado cada 5 min, remarca Máquina, Ocupado, Ingreso cola y Contesta sin
  procesar (`revision_predictivos.py`). Líneas por defecto de la ruedita (7) salvo donde se dice.
- Un cliente está en **un solo flujo** a la vez (el de su segmento de hoy). Si cambia de segmento (p. ej. firma),
  sale del flujo al día siguiente y entra al nuevo.

### 2.2 Cajas del marcador (iguales a `flujos_seguimiento.CAJAS`)

| Caja | Resultados EstaQ | Regla general |
|---|---|---|
| Contestó | Efectiva Audio 1, Cola Opcion (Marco 1), Predictivo - Contesto Agente, Ingreso Cola, Envia WhatsApp | En IVR → puente al predictivo. En predictivo → manda la tipificación del asesor (sección 6). |
| No contestó | Marcado no contestado, Ocupado, Contestada sin Procesar, Remarcar | Siguiente ola el mismo día (17:00); al final del día, SMS. |
| Máquina | Maquina Contestadora | Predictivo por debajo a las 17:00, 1 línea, mismo teléfono. |
| Número malo | Desconectado | Teléfono 2/3 en la ola de las 14:30; sin más teléfonos → SMS al celular que quede o «dejar de marcar: sin teléfono útil». |
| Sigue en el paso | No Marcado, Pendiente Marcar Teléfono 2/3 | Se quedan en el paso (EstaQ los sigue marcando). |

### 2.3 Códigos
`OPERACION-OBJETIVO-SEGMENTO-CANAL-PASO`, como `flujos_seguimiento`:
- Operación: MANT, JUR, SAT. Para cuentas con flujo propio: MESP, MMA, MQNT, MDIG, JPJ, CYC.
  Para AVALOGIC y QNT_COBRO se usa su nombre, como en la ruedita (`QNT_COBRO-PERD-REC-PRED-3`).
- Objetivo: RECA (pagar la cuota), SEG (al día), CAID (nuevo acuerdo), VENT (acuerdo), CAL (calentar),
  CONT (contacto del mes), PERD (perdidos), LOC (nuevo localizado).
- Segmento: CUO (cuota), REC/ANT/HIS (antigüedad), LOC, NOL.
- Canal: PRED, IVR (audio), MUDO, IVR2V (doble vía), SMS, EMAIL. Hacen falta dos códigos nuevos: **WA** (WhatsApp) y **MANU** (gestión manual del asesor). Ver sección 8.

### 2.4 Cuándo «manual» en vez de predictivo
Si un segmento de una cuenta tiene < 1.500 clientes con teléfono, no hay predictivo que valga: el asesor llama la
lista desde Salesforce (≈ 60 llamadas efectivas por asesor/día, SUPUESTO). Aplica a RECAUDO, CAÍDOS y VENTA de
casi todas las cuentas, y a toda MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL. La excepción es CAÍDOS de
Mantenimiento: Terminator pide «predictivo por operación aunque sea chico». Ahí se deja un predictivo de 2 líneas.

### 2.5 Grupo de control y KPI (vale para todos los flujos)
- **Control 10 %** (ruedita) en todo segmento con ≥ 1.000 clientes: ese 10 % no entra a ningún paso automático
  (sí puede llamar y escribir él). Con < 1.000 clientes un 10 % son menos de 100 personas y no da diferencia
  medible, así que **control 0 %** y se compara contra el mismo segmento del mes anterior (pre/post).
- KPI por segmento (clientes únicos, mes): contacto efectivo ÷ base; acuerdo ÷ base; pago ÷ base y $ recaudo.
  Recaudo/Al día: % de cuotas pagadas a tiempo. Perdidos/No loc: nuevos localizados ÷ base. Se miden en
  Performance › Flujos (`/api/ivr/dashboard` + `/api/ivr/resultados` con el código de cada paso).
- **Gana el flujo** si en 4 semanas el grupo flujo supera al control en el KPI del segmento con diferencia mayor
  que el ruido (prueba de proporciones al 90 %). Si no, se vuelve al paso que funcionaba.

---

## 3. MANTENIMIENTO (MAN)

### 3.1 Cuentas y por qué se separan

| Cuenta | Clientes | Mora mediana | Saldo mediano | % no loc / perdido | % contacto marcador | Mejores horas | Peor hora | Acuerdos/mes | Pagadores/mes | Acuerdos por canal (sep–16 dic) |
|---|---|---|---|---|---|---|---|---|---|---|
| MANTENIMIENTO-ESP-QNT | 5.072 | 0 | $4,2 M | 2 / 60 | 7,8 | 07 h (9,6 %), 12 h (10,7 %) | 16 h (6,2 %) | 81 | 34 | Landing asistido 163, Landing 121, Call center 24 |
| MANTENIMIENTO-QNT-MORAS-ALTAS | 3.564 | 49 | $4,5 M | 1 / 69 | 7,4 | 07 h (9,5 %), 12 h (10,5 %) | 16 h (6,0 %) | 31 | 15 | Landing asistido 74, Landing 41, Call center 1 |
| MANTENIMIENTO-QNT | 109 | 0 | $6,8 M | 0 / 2 | 22,6 | (pocas llamadas) | — | 14 | 43 | Call center 27, Landing asistido 13, Landing 6 |
| MANTENIMIENTO_DIGITAL | 207 | 0 | $9,2 M | 0 / 0 | 38,4 | (pocas llamadas) | — | 5 | 205 | Landing asistido 8, Landing 6, Call center 4 |

Fuente: Q3 (perfil, acuerdos y pagos) y Q2 (contacto por hora, solo horas con ≥ 300 gestiones).

**Lo que hace distinta a Mantenimiento de JUD y Externos:**
1. **Cierra por landing, no por el asesor en la llamada.** De los 488 acuerdos de sus clientes de hoy, 432 son
   landing (asistido o página) y 56 call center. El asesor tiene que **mandar el link** (landing asistido); el SMS con
   link también sirve.
2. **El SMS de «llame a la línea» no funciona y el de WhatsApp sí.** ESP: 19.697 clientes-mes recibieron SMS PBX → 7
   llamaron; 22.511 recibieron SMS WhatsApp → 150 escribieron (187 conversaciones). MORAS-ALTAS: PBX 0, WhatsApp 56
   (Q5 + `positivos_sms`). Contacto por WhatsApp: 31,7 % entrante, 79,6 % saliente (Q2).
3. **Contestan más**: 7,9 % de contacto por llamada al asesor (externos 2,0 %), con números malos solo en el 4,6 %
   (externos 7 %) (Q1).
4. Inbound: de los que llaman y los atienden, **59 % (ESP) y 67 % (moras altas) firman** (`inbound.llamadas`).

### 3.2 Segmentos de hoy (17/12/2026) por cuenta

| Segmento | ESP | MORAS-ALTAS | QNT | DIGITAL | **Total** |
|---|---|---|---|---|---|
| RECAUDO (cuota vence ≤ 7 días) | 24 | 10 | 1 | 0 | **35** |
| CAÍDO REC (≤ 60 días) | 139 | 51 | 21 | 29 | **240** |
| CAÍDO ANT (61 días–6 meses) | 193 | 78 | 25 | 5 | **301** |
| VENTA (contactado este mes sin acuerdo) | 69 | 50 | 2 | 3 | **124** |
| CALENTAR (renuente / no interesado) | 193 | 152 | 0 | 0 | **345** |
| LOCALIZADO sin contacto del mes | 876 | 627 | 2 | 0 | **1.505** |
| PERDIDO REC (6–12 m) | 440 | 348 | 2 | 0 | **790** |
| PERDIDO ANT (1–2 años) | 661 | 658 | 0 | 0 | **1.319** |
| PERDIDO HIS (> 2 años) | 1.270 | 1.338 | 0 | 0 | **2.608** |
| NO LOCALIZADO | 92 | 30 | 0 | 0 | **122** |
| AL DÍA (acuerdo sin cuota en 7 días) | 13 | 11 | 27 | 121 | **172** |
| FUERA: paz y salvo en trámite | 965 | 107 | 3 | 13 | **1.088** |
| FUERA: acuerdo pagado completo | 65 | 95 | 12 | 13 | **185** |
| FUERA: pagó este mes | 6 | 1 | 10 | 18 | **35** |
| **Total** | 5.006 | 3.556 | 105 | 202 | **8.869** |

Fuente: Terminator (`terminator.leer`, reglas oficiales de caídos y recaudo del 30/11/2026), agrupado por cuenta.
Perdidos REC/ANT/HIS por la fecha del último contacto; caídos REC/ANT por la fecha de la cuota que no se cubrió.

### 3.3 Qué ha funcionado, por segmento (Mantenimiento)

**Contacto según cuánto hace del último contacto** (Q4, gestiones del marcador 01/10–16/12, por día × cliente):

| Al marcar, último contacto hace… | Días-cliente | % contacto | De los contactados, % firma en 7 días |
|---|---|---|---|
| ≤ 1 mes (≈ VENTA / CALENTAR / LOCALIZADO reciente) | 18.381 | **17,5 %** | 5,7 % |
| 1–6 meses (≈ LOCALIZADO) | 16.388 | 5,1 % | 8,5 % |
| 6–12 meses (PERDIDO REC) | 5.591 | 2,4 % | 10,5 % |
| 1–2 años (PERDIDO ANT) | 4.075 | 1,5 % | 4,8 % |
| > 2 años (PERDIDO HIS) | 1.549 | 0,7 % | 0 % |
| Nunca (NO LOC) | 6.002 | 0,5 % | (3 casos) |

**Por canal y tipo de campaña** (grupo MANTENIMIENTO, sep–16 dic, atribución de `resultados_marcador`; contactos
y acuerdos por cada 1.000 registros cargados):

| Familia de campaña | Registros | Contactos /1000 | Acuerdos /1000 |
|---|---|---|---|
| Caídos / recuperación | 7.285 | 10,6 | **1,10** |
| Otras prioridades | 5.928 | 10,0 | **1,35** |
| Recaudo / tiempo hablado | 18.598 | **12,7** | 0,43 |
| Contacto / intensidad | 101.431 | 8,3 | 0,43 |
| Ventas / localizados recientes | 34.304 | 6,8 | 0,64 |
| Perdidos / no localizados | 28.936 | 2,6 | 0,17 |
| IVR / audio | 76.054 | **0,5** | 0,18 |

**IVR** (Q1): audio informativo, escuchó 12,4–12,9 %; IVR con opción, escuchó 6,4–6,6 % e interactuó ≈ 0,1 %; IVR
directo a cola, interactuó 3,4–3,6 %. **El IVR no sirve para contactar a Mantenimiento** (0,5 contactos por 1.000
registros): se deja solo para perdidos HIS y no localizados, que no tienen mejor opción.

**SMS**: link de pago (PAG): ESP 455 clientes-mes → 82 pagaron ($65,0 M); MORAS-ALTAS 330 → 36 ($23,8 M); DIGITAL
303 → 144 ($100,5 M); QNT 65 → 35 ($14,5 M). Es recordatorio a quien ya tiene cuota, por eso la tasa es alta.
WhatsApp: ver 3.1. Mejor SMS por llamadas que terminan en acuerdo: «APOYO MTO» (WhatsApp/línea), 33.663 clientes →
81 llamaron → 45 firmaron (1,34 por 1.000) (`inbound` + `positivos_sms`).

**Predictivo por caja** (Q1, registro × día): contestó 17–19 %, no contestó 24–25 %, máquina 23 %, número malo
4,6–5,0 %, sigue marcando 22–31 %.

### 3.4 Flujos de Mantenimiento

Alternativas comparadas (con los números de 3.3):
- *Primero SMS y luego predictivo* vs *primero predictivo*. En CAÍDOS y LOCALIZADO, el predictivo contacta al
  10–17 % y el SMS hace responder al < 1 %. **Primero el predictivo**; el SMS al final del día recoge a los que no
  contestaron.
- *IVR mudo* vs *predictivo directo*. En Mantenimiento el predictivo contacta 8 % por llamada y el IVR da 0,5
  contactos por 1.000 registros. **IVR mudo solo para perdidos** (receta Perdidos), donde el predictivo directo
  gasta líneas en buzones.
- *SMS de «llame a la línea»* vs *SMS de WhatsApp*. WhatsApp: 150 respuestas; línea: 7. **Siempre WhatsApp.**
- *Cerrar en la llamada* vs *mandar el link*. El 89 % de los acuerdos de MAN es por landing. **El asesor manda el
  link en la misma llamada** (landing asistido) y, si no cierra, el SMS con landing llega esa tarde.

#### F-MANT-1 · RECAUDO (35) y AL DÍA (172): pagar la cuota

| Paso | Código | Canal | Cuándo | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-RECA-CUO-SMS-1 | SMS link de pago | D-3, 08:00 | celular del acuerdo (ta) → último contacto | 207 (todo RECAUDO + AL DÍA) | Recordatorio con valor y fecha | pagó → Listo; no pagó → 2 (solo RECAUDO) |
| 2 | MANT-RECA-CUO-IVR2V-2 | Doble vía | D-1, 09:00 | ta → uc | 35 | Audio recordatorio; «marque 1» pasa al asesor | Contestó → 4; No contestó / Máquina → 3; Número malo → 3 con tel. 2 |
| 3 | MANT-RECA-CUO-MANU-3 | Manual (asesor) | Día D, 07:00–10:00 | ta → uc → h1 | lista ≤ 35 | El asesor llama y manda link de pago | ver tipificaciones (sección 6) |
| 4 | MANT-RECA-CUO-SMS-4 | SMS link de pago | Día D, 16:00 | ta | quienes no han pagado | «Hoy vence» | D+1 sin pago → entra a F-MANT-2 (CAÍDO REC) |

Por qué: el link de pago es lo que más paga (ESP 82 de 455, DIGITAL 144 de 303). La doble vía es el único IVR
pensado para recordatorio. El manual es porque 35 clientes no alcanzan para un predictivo.
**MANTENIMIENTO_DIGITAL y MANTENIMIENTO-QNT**: solo pasos 1 y 4. Pagan solos (DIGITAL ~205 de 207 pagan cada mes) y
llamarlos gasta asesor sin cambiar nada. Si en D+1 no pagó, pasa a CAÍDO REC → asesor manual.

#### F-MANT-2 · CAÍDOS REC (240) y ANT (301): nuevo acuerdo

Una sola campaña de Caídos ordenada por la caída más reciente (Terminator). REC y ANT se miden por separado con su código.

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-CAID-REC-PRED-1 / MANT-CAID-ANT-PRED-1 | Predictivo | 07:00 | del acuerdo (ta) → último contacto | 541 · **2 líneas** | El asesor ofrece re-acuerdo y manda link (landing asistido) | Habló con asesor → tipificación; No contestó → 2; Máquina → 4; Número malo → 3 |
| 2 | MANT-CAID-REC-WA-2 | SMS WhatsApp | 10:30 | celular del paso 1 | no contestaron | «Armamos contigo una nueva fecha» | Escribió → asesor WhatsApp (MANU); no → 3 |
| 3 | MANT-CAID-REC-PRED-3 | Predictivo | 14:30 | teléfono 2/3 (h2, h3, t1–t5) | los de 1 sin contacto + malos · 2 líneas | Otro número | Habló → tipificación; resto → 4 |
| 4 | MANT-CAID-REC-PRED-4 | Predictivo por debajo | 17:00 | mismo del paso 1 | máquinas + no contestó · 1 línea | 17–18 h es la mejor franja (17,6 %) | Habló → tipificación; nada → mañana vuelve al paso 1 (máx. 5 días hábiles en el mes, luego solo SMS WA semanal) |

Por qué: Caídos es la familia con más acuerdos por registro de MAN (1,10 por 1.000) y el contacto ≤ 1 mes es de
17,5 %. El SMS WhatsApp (no «llame») es el que responde en MAN. Las 17:00 son la mejor hora del día.
**MORAS-ALTAS**: igual, pero en el paso 2 el SMS lleva la oferta del mes ({{VALOR_OFERTA}}). Su inbound cierra 67 % y
su contacto→acuerdo en la llamada es más bajo (4,4 % vs 6,5 %): conviene que el cliente vuelva por WhatsApp con la
oferta en la mano.
**QNT y DIGITAL** (46 + 34 caídos): sin predictivo; el paso 1 es MANU (asesor asignado).

#### F-MANT-3 · VENTA (124): contactado este mes sin acuerdo

| Paso | Código | Canal | Hora | Teléfono | Tamaño | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-VENT-LOC-SMS-1 | SMS landing | 08:00 | último contacto efectivo (uc) | 124 | Link a su oferta | Entró a la landing y aceptó → Listo; no → 2 |
| 2 | MANT-VENT-LOC-MANU-2 | Manual (landing asistido) | 09:00–12:00 | uc → h1 | 124 | El asesor llama y manda el link mientras habla | tipificación |
| 3 | MANT-VENT-LOC-PRED-3 | Predictivo por debajo | 17:00 | uc | los no contactados en 2 · 1 línea (o MANU si < 100) | 2º intento a la mejor hora | tipificación; nada → mañana paso 1 sin SMS (SMS solo cada 3 días) |

Por qué: son clientes que ya contestaron este mes (17,5 % vuelve a contestar) y el 89 % de los acuerdos de MAN
sale por landing.

#### F-MANT-4 · CALENTAR / renuentes (345): nunca predictivo

| Paso | Código | Canal | Cuándo | Tamaño | Qué hace | Ramas |
|---|---|---|---|---|---|---|
| 1 | MANT-CAL-LOC-WA-1 | SMS WhatsApp | lunes 09:00, cada 7 días | 345 | Mensaje suave, sin presión | Escribió → asesor WhatsApp (MANU); no → 2 |
| 2 | MANT-CAL-LOC-IVR-2 | IVR audio informativo | jueves 10:00 | 345 | Audio con opción 1 = WhatsApp, 2 = asesor | Marcó 1/2 → MANU; nada → vuelve a 1 la semana siguiente |

Por qué: la regla del Ciclo dice que los renuentes no van a predictivo. El IVR de MAN lo escucha 12–13 %, así que
sirve para recordar sin gastar asesor. A los 30 días sin respuesta: «dejar de marcar» hasta el mes siguiente.

#### F-MANT-5 · LOCALIZADO sin contacto del mes (1.505)

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-CONT-LOC-PRED-1 | Predictivo | 07:00 | h1 (donde contestó el titular) | 1.505 · 7 líneas | Contacto + oferta con link | Habló → tipificación; No contestó → 2; Máquina → 2; Número malo → 3 |
| 2 | MANT-CONT-LOC-PRED-2 | Predictivo 2ª ola | 17:00 | h1 | resto · 3 líneas | Mejor franja del día | Habló → tipificación; resto → 4 |
| 3 | MANT-CONT-LOC-PRED-3 | Predictivo | 14:30 | h2/h3 | números malos de 1 · 2 líneas | Otro teléfono | Habló → tipificación; malo otra vez → 4 |
| 4 | MANT-CONT-LOC-WA-4 | SMS WhatsApp | 18:00 (sáb 14:00) | celular | los no contactados del día | «Escríbenos» | Escribió → MANU; no → mañana paso 1 |

Por qué: localizados 1–6 m contestan 5,1 % y, de esos, 8,5 % firma. Son los que más acuerdos dan por contacto en el
predictivo de MAN. Reintentar el mismo número no baja la probabilidad de contacto (análisis anterior: ~0,6 % por
día aunque lleve 8 días sin contestar), así que se marca todos los días hábiles hasta contactarlo.
**MORAS-ALTAS**: igual. **QNT** (2 clientes): MANU.

#### F-MANT-6 · PERDIDOS REC (790) y ANT (1.319): receta Perdidos de Omnic

Se usa la receta `perdidos` de `flujos_seguimiento.RECETAS` tal cual, con dos cambios: hora de inicio **07:00** (no
08:00) y SMS WhatsApp al final.

| Paso | Código | Canal | Hora | Teléfono | Ramas |
|---|---|---|---|---|---|
| 1 | MANT-PERD-REC-MUDO-1 | IVR mudo | 07:00 | mejor teléfono | Contestó → 3; No contestó / Número malo → 2; Máquina → 4 |
| 2 | MANT-PERD-REC-MUDO-2 | IVR mudo | 14:30 | teléfono 2 y 3 | Contestó → 3; Máquina → 4; Número malo → 5 |
| 3 | MANT-PERD-REC-PRED-3 | Predictivo (destino del puente) | puente cada 3 min | el que contestó | Habló con asesor → Listo (tipificación) |
| 4 | MANT-PERD-REC-PRED-4 | Predictivo por debajo | 17:00 | mismo · 1 línea | Habló → Listo |
| 5 | MANT-PERD-REC-WA-5 | SMS WhatsApp | 18:00 | cualquier celular no malo | Escribió → MANU; nada → mañana vuelve a 1 con el siguiente teléfono |

Por qué: perdidos REC/ANT contestan al asesor solo 1,5–2,4 %. El IVR mudo filtra a quién vale la pena pasarle al
asesor, y cuando lo contactan **firman bien** (REC: 10,5 %).
Tamaño: REC + ANT = 2.109 → un IVR mudo (≤ 10.000) y el predictivo destino del puente de la operación.

#### F-MANT-7 · PERDIDOS HIS (2.608) y NO LOCALIZADOS (122)

| Paso | Código | Canal | Cuándo | Qué hace | Ramas |
|---|---|---|---|---|---|
| 1 | MANT-PERD-HIS-IVR-1 | IVR audio informativo | martes y jueves 10:00 | Audio con 1 = asesor (cola), 2 = WhatsApp | Marcó 1 → cola del asesor (Listo si habla); Marcó 2 → WhatsApp MANU; Escuchó sin marcar → 2; Número malo → siguiente teléfono (barrido) |
| 2 | MANT-PERD-HIS-WA-2 | SMS WhatsApp | mismo día 16:00 | «Te buscamos para darte una salida» | Escribió → MANU; nada → próxima semana |
| 3 | MANT-PERD-HIS-MUDO-3 | IVR mudo (barrido) | lunes 07:00 | Siguiente número sin probar | Contestó → puente al predictivo F-MANT-6 paso 3; resto → «dejar de marcar» al acabar los números (motivo: sin teléfono útil) |

Por qué: HIS contesta 0,7 % y NO LOC 0,5 % al asesor; meterlos al predictivo gasta líneas. El audio en MAN lo escucha 12–13 %.

#### F-MANT-0 · FUERA (1.308): no se contacta
Paz y salvo en trámite (1.088), pagado completo (185), pagó este mes (35) y los que quite el filtro de cartera:
**no entran a ningún flujo** (motivo guardado). Se revisa el día 1 del mes siguiente.

### 3.5 Textos de Mantenimiento (borrador: jurídico los aprueba)

Reglas: sin amenazas de embargo que no correspondan al cliente, sin cédula, ≤ 160 caracteres cuando se pueda,
remitente QNT.

| Código | Texto |
|---|---|
| MANT-RECA-CUO-SMS-1 | QNT: {{NOMBRE}}, tu cuota de ${{VALOR_CUOTA}} vence el {{FECHA_CUOTA}}. Págala aquí y mantén tu acuerdo al día: {{LINK_PAGO}} |
| MANT-RECA-CUO-IVR2V-2 (audio) | «Hola, te habla QNT. Te recordamos que la cuota de tu acuerdo vence mañana. Si necesitas ayuda para pagar, marca 1 y te atiende un asesor.» |
| MANT-RECA-CUO-SMS-4 | QNT: {{NOMBRE}}, hoy vence tu cuota de ${{VALOR_CUOTA}}. Paga aquí y conserva las condiciones de tu acuerdo: {{LINK_PAGO}} |
| MANT-CAID-REC-WA-2 | QNT: {{NOMBRE}}, tu acuerdo quedó con una cuota pendiente. Escríbenos al WhatsApp {{WHATSAPP}} y armamos una fecha que sí puedas cumplir. |
| MANT-CAID (MORAS-ALTAS) | QNT: {{NOMBRE}}, este mes puedes retomar tu acuerdo desde ${{VALOR_OFERTA}}. Escríbenos al WhatsApp {{WHATSAPP}} y lo dejamos listo hoy. |
| MANT-VENT-LOC-SMS-1 | QNT: {{NOMBRE}}, aquí está la propuesta que hablamos para tu obligación con {{ENTIDAD}}. Revísala y acéptala en línea: {{LINK_LANDING}} |
| MANT-CAL-LOC-WA-1 | QNT: {{NOMBRE}}, sabemos que no es un buen momento. Cuando quieras revisar opciones para tu deuda con {{ENTIDAD}}, escríbenos al {{WHATSAPP}}. |
| MANT-CAL-LOC-IVR-2 (audio) | «Hola, te habla QNT por tu obligación con {{ENTIDAD}}. Tenemos opciones para ti. Marca 1 para recibir un WhatsApp o 2 para hablar con un asesor.» |
| MANT-CONT-LOC-WA-4 / MANT-PERD-REC-WA-5 | QNT: {{NOMBRE}}, intentamos comunicarnos contigo por tu obligación con {{ENTIDAD}}. Escríbenos al WhatsApp {{WHATSAPP}}. |
| MANT-PERD-HIS-IVR-1 (audio) | «Hola, te habla QNT por tu obligación con {{ENTIDAD}}. Queremos ayudarte a cerrarla. Marca 1 para hablar con un asesor o 2 para recibir un WhatsApp.» |
| MANT-PERD-HIS-WA-2 | QNT: {{NOMBRE}}, te estamos buscando para darte una salida a tu obligación con {{ENTIDAD}}. Escríbenos al WhatsApp {{WHATSAPP}}. |

Variables: {{NOMBRE}} (primer nombre), {{VALOR_CUOTA}}, {{FECHA_CUOTA}}, {{VALOR_OFERTA}} (licuadora del mes),
{{ENTIDAD}}, {{LINK_PAGO}}, {{LINK_LANDING}}, {{WHATSAPP}}. **No usar los textos que dicen «sus recursos en Nequi y
Daviplata serán retenidos» ni los que llevan la cédula** (los más respondidos de MAN, «MTO CC COMPLETA» y «APOYO MTO»):
ver supuestos.

### 3.6 KPI de Mantenimiento (además de 2.5)

| Segmento | KPI principal | Hoy (referencia) | Meta de la prueba (4 semanas) | Control |
|---|---|---|---|---|
| RECAUDO / AL DÍA | % de cuotas pagadas a tiempo | (medir en la 1ª semana) | +10 pp vs mes anterior | 0 % (pre/post) |
| CAÍDOS | re-acuerdo en el mes ÷ base | Caídos: 1,1 acuerdos por 1.000 registros | duplicar | 0 % (541) |
| VENTA | acuerdo ÷ base | contacto→acuerdo 5,7 % | > 10 % | 0 % |
| LOCALIZADO | contacto ÷ base y acuerdo ÷ contacto | 5,1 % · 8,5 % | ≥ 7 % · ≥ 8,5 % | 10 % |
| PERDIDOS REC/ANT | nuevo contacto ÷ base | 1,5–2,4 % | ≥ 3 % | 10 % |
| PERDIDOS HIS / NO LOC | contacto ÷ base; respuestas WhatsApp | 0,5–0,7 % | ≥ 1 % | 10 % |

---

## 4. JURÍDICO (JUD)

### 4.1 Cuentas y por qué se separan

| Cuenta | Clientes | Saldo mediano | Con etapa judicial | % no loc / perdido | % contacto marcador | Mejores horas | Peor hora | Acuerdos/mes | Acuerdos por canal (sep–16 dic) |
|---|---|---|---|---|---|---|---|---|---|
| QNT_JUD | 19.299 | **$25,2 M** | 19.062 (99 %) | 24 / 58 | 4,5 | **07 h (7,4 %)**, 08 h (5,4 %) | 14 h (3,4 %) | 22 (dic. al 16: 40) | Call center 65, Landing 25, Landing asistido 16 |
| QNT_PERSONA_JURIDICA | 1.743 | $12,6 M | 846 (49 %) | **68** / 25 | 1,4 | 11 h (1,9 %), 13 h (2,1 %) | 10 h (0,4 %) | 2 | Landing 4, Call center 2, Landing asistido 2 |

Fuente: Q2, Q3. A las 18 h el contacto es 12,2 %, pero con solo 115 gestiones en 3,5 meses (muestra chica; ver supuestos).

**Lo que hace distinto a Jurídico:**
1. **Contesta, pero no firma en el marcador.** De los contactados por el predictivo, solo **0,5 % (≤ 1 mes) y 0,8 %
   (1–6 m)** firman en 7 días (Q4). En Mantenimiento es 5,7–8,5 %. Los 65 acuerdos «call center» de JUD juntan
   inbound, outbound y predictivo (el canal del acuerdo no los separa). Lo que sí se ve: el **outbound manual
   contacta 19,6 %** (el más alto de JUD), el inbound cierra 39 % de los atendidos y WhatsApp contacta 52,8 %
   (entrante).
2. **Saldos 5 veces más grandes** ($25 M mediana): un acuerdo de JUD vale mucho. El link de pago a quien ya tiene
   cuota trajo **$297,9 M de 55 clientes** (de 59 que lo recibieron) (`positivos_sms`, destino PAG).
3. **El SMS de «llame a la línea» no responde** (76.261 clientes-mes → 0 llamadas a la línea 9057 opción 1). El de
   **WhatsApp sí**: 76.187 → 216 escribieron (288 conversaciones) (Q5).
4. **Muchos buzones**: JUD tiene 10.950 tipificaciones BUZÓN DE VOZ y 14.704 NO CONTACTO/NO CONTESTA (la mayor parte
   de esas dos de las tres operaciones), y el 28 % de sus registros del predictivo terminan en máquina (Q1, Q2).
5. **El audio informativo lo escuchan más** que en ninguna otra operación: 14,2 % (persona jurídica 15,0 %) (Q1).

### 4.2 Segmentos de hoy por cuenta

| Segmento | QNT_JUD | PERSONA_JURIDICA | **Total** |
|---|---|---|---|
| RECAUDO (cuota ≤ 7 días) | 14 | 0 | **14** |
| CAÍDO REC (≤ 60 d) | 40 | 4 | **44** |
| CAÍDO ANT (61 d–6 m) | 72 | 3 | **75** |
| VENTA | 218 | 8 | **226** |
| CALENTAR | 359 | 0 | **359** |
| LOCALIZADO sin contacto del mes | 2.761 | 103 | **2.864** |
| PERDIDO REC | 1.689 | 59 | **1.748** |
| PERDIDO ANT | 3.100 | 105 | **3.205** |
| PERDIDO HIS | 6.310 | 265 | **6.575** |
| NO LOCALIZADO | 4.611 | 1.189 | **5.800** |
| AL DÍA | 6 | 1 | **7** |
| FUERA (paz y salvo en trámite 105, pagado 4, pagó este mes 3) | 106 | 6 | **112** |
| **Total** | 19.286 | 1.743 | **21.029** |

### 4.3 Qué ha funcionado, por segmento (Jurídico)

| Al marcar, último contacto hace… | Días-cliente | % contacto | % de contactados que firma en 7 d |
|---|---|---|---|
| ≤ 1 mes | 6.407 | **9,8 %** | 0,5 % |
| 1–6 meses | 15.718 | 5,0 % | 0,8 % |
| 6–12 meses (REC) | 5.289 | 2,7 % | 0 % |
| 1–2 años (ANT) | 2.978 | **2,9 %** | 1,2 % |
| > 2 años (HIS) | 1.535 | 1,9 % | 3,4 % |
| Nunca (NO LOC) | 11.741 | 0,7 % | 1,2 % |

(Q4.) Los perdidos de JUD contestan más que los de las otras operaciones (ANT 2,9 % vs 0,9–1,5 %). Por eso la receta
Perdidos de JUD llega hasta ANT, y para HIS se usa el audio.

**Canales donde JUD contacta** (Q2, gestiones sep–16 dic): marcador 4,5 % · inbound 13,7 % · **outbound manual
19,6 %** · WhatsApp entrante 52,8 % · WhatsApp saliente 37,5 %.

**SMS que llevaron a acuerdos** (grupo Montos altos, que incluye JUD; `inbound` + `positivos_sms`): APOYO REC JUD
(WhatsApp) 0,39 acuerdos por 1.000 clientes; APOYO JUD PRESIÓN (WhatsApp) 0,24; APOYO RECAUDO (línea, «hoy vence el
beneficio») 0,27 con $42 M en pagos; APOYO JUD DESCUENTO (WhatsApp) 0,10 pero acuerdos de $37,5 M. En JUD **el
WhatsApp es el canal de vuelta**.

**IVR** (Q1): audio 14,2 % escuchó; IVR con opción 1,5 % escuchó / 0,4 % interactuó; directo a cola 2,7 % interactuó.

### 4.4 Flujos de Jurídico

Alternativas comparadas:
- *Que el asesor del predictivo cierre* vs *que el predictivo solo encuentre y el cierre lo haga un asesor jurídico
  manual*. El predictivo contacta 5–10 % pero cierra 0,5–0,8 %; el outbound manual contacta 19,6 %, más del doble
  que el predictivo (4,5 %). **El predictivo encuentra y agenda; el asesor jurídico cierra** (MANU con
  callback en ≤ 24 h, con la oferta de la licuadora). Es una hipótesis que se prueba con el control (SUPUESTO S7).
- *Arrancar 08:00* vs *07:00*: 07 h 7,4 % vs 08 h 5,4 % y el resto del día 3,4–4,7 %. **Todos los pasos de voz de JUD
  arrancan a las 07:00** (sábados 08:00).
- *SMS línea* vs *WhatsApp*: 0 vs 216 respuestas. **WhatsApp**.
- *IVR mudo* vs *audio*: en HIS y NO LOC el audio informativo lo escucha 14–15 % y el asesor no gasta líneas. En
  REC/ANT la receta Perdidos con IVR mudo, porque esos sí contestan al asesor (2,7–2,9 %).

#### F-JUR-1 · RECAUDO (14) y AL DÍA (7)
Igual a F-MANT-1 con código JUR-RECA-CUO-*. Los pasos 1 y 4 son SMS link de pago (55 de 59 pagaron, $297,9 M). El
paso 3 es MANU con el **asesor jurídico que firmó el acuerdo** (saldos grandes: no se arriesga a un predictivo).

#### F-JUR-2 · CAÍDOS (119) y VENTA (226)

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | JUR-CAID-REC-MANU-1 / JUR-VENT-LOC-MANU-1 | Manual (asesor jurídico) | 07:00–11:00 | ta / uc → h1 | 345 (≈ 6 asesores-día) | Llamada uno a uno con la oferta de la licuadora | tipificación |
| 2 | JUR-CAID-REC-WA-2 | SMS WhatsApp | 11:30 | celular | los no contactados en 1 | «Escríbenos para revisar tu proceso» | Escribió → asesor WhatsApp (MANU) |
| 3 | JUR-CAID-REC-MANU-3 | Manual, 2º intento | 16:30–18:30 | teléfono 2/3 | no contactados | | tipificación; nada → mañana paso 1 (máx. 5 días hábiles, luego solo WhatsApp semanal) |

Por qué: son 345 clientes de saldo alto. El predictivo no firma en JUD y el outbound manual contacta el doble.

#### F-JUR-3 · CALENTAR (359)
Igual a F-MANT-4 (WhatsApp semanal + audio informativo), con código JUR-CAL-LOC-*. El audio de JUD lo escucha 14 %.

#### F-JUR-4 · LOCALIZADO sin contacto del mes (2.864)

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | JUR-CONT-LOC-PRED-1 | Predictivo | **07:00** | h1 | 2.864 · 7 líneas | **Encuentra y agenda**: el asesor confirma titular, ofrece y agenda callback con el asesor jurídico | Habló → tipificación (acuerdo o voluntad → MANU jurídico ≤ 24 h); No contestó → 2; Máquina → 3; Número malo → 4 |
| 2 | JUR-CONT-LOC-PRED-2 | Predictivo 2ª ola | 17:00 | h1 | resto · 3 líneas | | Habló → tipificación; resto → 5 |
| 3 | JUR-CONT-LOC-PRED-3 | Predictivo por debajo | 17:30 | h1 · 1 línea | máquinas (28 % en JUD) | | Habló → tipificación; resto → 5 |
| 4 | JUR-CONT-LOC-PRED-4 | Predictivo | 14:30 | h2/h3 · 2 líneas | malos | | Habló → tipificación; resto → 5 |
| 5 | JUR-CONT-LOC-WA-5 | SMS WhatsApp | 18:00 | celular | no contactados del día | | Escribió → MANU; nada → mañana paso 1 |

#### F-JUR-5 · PERDIDOS REC (1.748) y ANT (3.205)
Receta Perdidos (como F-MANT-6) con códigos JUR-PERD-REC-* y JUR-PERD-ANT-*, inicio **07:00**. IVR mudo de 4.953
(≤ 10.000). Al predictivo destino del puente, lo que el asesor tipifique con voluntad → MANU jurídico.

#### F-JUR-6 · PERDIDOS HIS (6.575) y NO LOCALIZADOS (5.800)

| Paso | Código | Canal | Cuándo | Tamaño | Ramas |
|---|---|---|---|---|---|
| 1 | JUR-PERD-HIS-IVR-1 / JUR-LOC-NOL-IVR-1 | IVR audio informativo (1 = asesor, 2 = WhatsApp) | mar/jue 07:00, en 2 campañas (≤ 10.000 c/u) | 12.375 | Marcó 1 → cola (Listo si habla); 2 → WhatsApp MANU; Escuchó sin marcar → 2; Número malo → siguiente teléfono (barrido) |
| 2 | JUR-PERD-HIS-WA-2 | SMS WhatsApp | mismo día 15:00 | quienes escucharon o no contestaron | Escribió → MANU; nada → próxima semana |
| 3 | JUR-LOC-NOL-MUDO-3 | IVR mudo barrido | lunes 07:00 | NO LOC con números sin probar | Contestó → puente al predictivo de F-JUR-5; sin números → «dejar de marcar» (motivo: sin teléfono útil) |

#### F-JPJ · QNT_PERSONA_JURIDICA (flujo propio, 1.743)
Empresas: 68 % nunca localizadas, 1,4 % de contacto, solo 2 acuerdos al mes.
1. **JPJ-LOC-NOL-EMAIL-1**: email a la empresa (correo del NIT si existe en Salesforce), martes 09:00.
2. **JPJ-LOC-NOL-MANU-2**: investigación manual de teléfono (RUES / página web de la empresa) por un asesor,
   50 empresas por día, ordenadas por saldo.
3. **JPJ-PERD-HIS-IVR-3**: IVR audio (lo escucha 15 %) con 1 = asesor.
4. Las 103 localizadas → F-JUR-4 con su propio código JPJ-CONT-LOC-PRED (mezcladas en el predictivo de QNT_JUD,
   medidas aparte por código).

### 4.5 Textos de Jurídico (borrador: jurídico los aprueba)
Solo se dice «proceso jurídico» a quien **tiene** etapa judicial (99 % de QNT_JUD; en PERSONA_JURIDICA solo al 49 % que la tiene).

| Código | Texto |
|---|---|
| JUR-RECA-CUO-SMS-1 | QNT: {{NOMBRE}}, tu cuota de ${{VALOR_CUOTA}} vence el {{FECHA_CUOTA}}. Paga aquí y mantén tu acuerdo vigente: {{LINK_PAGO}} |
| JUR-CAID-REC-WA-2 | QNT: {{NOMBRE}}, tu acuerdo con {{ENTIDAD}} quedó con una cuota pendiente. Escríbenos al WhatsApp {{WHATSAPP}} y lo retomamos antes de que avance tu proceso. |
| JUR-CONT-LOC-WA-5 | QNT: {{NOMBRE}}, tu obligación con {{ENTIDAD}} está en etapa jurídica. Este mes hay descuentos. Escríbenos al WhatsApp {{WHATSAPP}}. |
| JUR-PERD-HIS-IVR-1 (audio) | «Hola, te habla QNT, área jurídica, por tu obligación con {{ENTIDAD}}. Este mes tenemos descuentos para cerrarla. Marca 1 para hablar con un asesor o 2 para recibir un WhatsApp.» |
| JUR-PERD-HIS-WA-2 | QNT: {{NOMBRE}}, queremos cerrar contigo tu obligación con {{ENTIDAD}} con un descuento. Escríbenos al WhatsApp {{WHATSAPP}}. |
| JPJ-LOC-NOL-EMAIL-1 (asunto) | {{RAZON_SOCIAL}}: obligación pendiente con {{ENTIDAD}} — propuesta de pago |
| JPJ-LOC-NOL-EMAIL-1 (cuerpo) | Buen día. QNT administra la obligación de {{RAZON_SOCIAL}} con {{ENTIDAD}} por ${{SALDO}}. Queremos proponerle una forma de pago. Responda este correo con un teléfono de contacto o llame al {{LINEA}}. |

### 4.6 KPI de Jurídico

| Segmento | KPI principal | Hoy | Meta 4 semanas | Control |
|---|---|---|---|---|
| CAÍDOS / VENTA | acuerdo ÷ base | contacto→acuerdo 0,5–0,8 % (predictivo) | ≥ 5 % con el asesor jurídico manual | 0 % (pre/post) |
| LOCALIZADO | % contactados que pasan a acuerdo en 7 d | 0,8 % | ≥ 3 % | 10 % |
| PERDIDOS REC/ANT | contacto ÷ base | 2,7–2,9 % | ≥ 4 % | 10 % |
| PERDIDOS HIS / NO LOC | escuchó + WhatsApp ÷ base | 14 % escucha | +200 conversaciones de WhatsApp al mes | 10 % |
| PERSONA_JURIDICA | nuevos localizados ÷ base | 1,4 % contacto | 100 empresas localizadas en 4 semanas | 0 % |

---

## 5. EXTERNOS / SATÉLITES (contacto.OPERADORES_EXTERNOS)

De la lista `OPERADORES_EXTERNOS` (QNT_COBRO, QNT_COBRO_2, CYC, AVALOGIC, HELLO BPO, VICBRA, GENNIALS_BPO(_2),
ALVIA_TECH, SATELITE_1), **hoy solo tienen clientes en el intradía AVALOGIC, CyC y QNT_COBRO**. Las demás no tienen
base y no se diseña nada para ellas (si vuelven, toman el flujo general de AVALOGIC). MORACERO es OTROS y no entra.

### 5.1 Cuentas y por qué se separan

| Cuenta | Clientes | Mora mediana | Saldo mediano | % no loc / perdido | % contacto marcador | Mejores horas | Peor hora | Acuerdos/mes (sep–nov) | Dic. al 16 | Acuerdos por canal |
|---|---|---|---|---|---|---|---|---|---|---|
| AVALOGIC | 17.446 | 0 | $5,3 M | 42 / 42 | 2,1 | 08 h (2,6 %), 18 h (4,1 %) | 14 h (1,6 %) | 44 (nov. 70) | 51 | Call center 101, Landing 42, Landing asistido 39 |
| QNT_COBRO | 20.912 | −14 | $8,9 M | 42 / 43 | 2,0 | 07 h (2,9 %), 18 h (5,0 %) | 14 h (1,6 %) | 37 | **64** | Call center 86, Landing 47, Landing asistido 42 |
| CyC | 17.370 | 18 | $8,9 M | 43 / 43 | 2,1 | 09 h (2,6 %), 18 h (3,5 %) | 14 h (1,7 %) | 18 (nov. 9) | 10 | Call center 33, Landing 20, Landing asistido 11 |

**Contacto según antigüedad y cuánto firma** (Q4):

| Último contacto hace… | EXT % contacto | AVALOGIC % firma | QNT_COBRO % firma | CyC % firma |
|---|---|---|---|---|
| ≤ 1 mes | 8,4 % | 2,8 % | 3,2 % | **1,1 %** |
| 1–6 meses | 2,2 % | 5,3 % | 3,8 % | **1,6 %** |
| 6–12 m (REC) | 1,1 % | 4,3 % | 4,3 % | 3,0 % |
| 1–2 años (ANT) | 0,9 % | 13,5 % | 2,6 % | 2,1 % |
| > 2 años (HIS) | 0,6 % | 21,4 % (14 contactos) | 16,7 % (12) | 0 % (14) |
| Nunca | 0,4 % | 7,9 % | 7,8 % | 0 % |

**SMS por cuenta** (Q5 + `positivos_sms`, sep–16 dic):

| Cuenta | SMS «llame a la línea»: clientes-mes → llamaron | SMS WhatsApp → escribieron | SMS link de pago → pagaron |
|---|---|---|---|
| AVALOGIC | 68.713 → **126** (157 llamadas) | 19.176 → 65 | 157 → **99 ($155,4 M)** |
| QNT_COBRO | 82.265 → **162** (191 llamadas) | 23.093 → 4 | 109 → **64 ($158,0 M)** |
| CyC | 68.512 → 47 (56) | 19.393 → **0** | 53 → 9 ($12,4 M) |

**Inbound** (`inbound.llamadas`, cobro + seguimiento): AVALOGIC 156 llamaron → 140 atendidos → 62 firmaron (44 %);
QNT_COBRO 200 → 176 → 71 (40 %); CyC 22 → 18 → 10 (56 %, muestra chica).

**Lo que hace distinto a Externos:**
1. **El marcador casi no contacta**: 2,0 % por llamada al asesor (MAN 7,9 %). La tipificación más frecuente después
   de NO CONTESTA es **EQUIVOCADO: 35.028** (10 % de sus gestiones del marcador) (Q2). En el análisis anterior, el 26 %
   de las llamadas de externos al asesor iba a números ya malos o nunca probados, y marcar el teléfono bueno daría
   **+272 contactos al mes**.
2. **Aquí sí sirve el SMS de llamar a la línea** (AVALOGIC y QNT_COBRO), al revés que en MAN y JUD. Y el WhatsApp no.
3. **El 85 % de la base es perdida o nunca localizada**: 47.399 de 55.659.
4. Predictivo por caja (Q1): contestó 22 %, no contestó 19 %, **máquina 26 %**, **número malo 7 %** (MAN 4,6 %).
5. IVR (Q1): audio escuchó 7,6–8,3 % (el más bajo de las 3 operaciones); IVR directo a cola interactuó 15,9–17,7 %.
6. Familias del marcador en satélites (sep–dic, contactos por 1.000 registros): Contacto/intensidad 3,8;
   Ventas/localizados recientes 3,3; Piscina 2,4; Caídos 2,2; Perdidos 1,6; IVR 0,7. Ninguna pasa de 0,2 acuerdos por 1.000.

**Por qué CyC tiene flujo propio**: contesta igual que las otras (2,1 %), pero de los contactados firma 1,1–1,6 %,
la mitad o menos que AVALOGIC (2,8–5,3 %). No responde al WhatsApp (0) y paga casi nada por link (9). El problema
no es encontrarlo sino **la oferta o el guion**: subir volumen de marcación ahí es gastar líneas.

### 5.2 Segmentos de hoy por cuenta

| Segmento | AVALOGIC | CyC | QNT_COBRO | **Total** |
|---|---|---|---|---|
| RECAUDO (cuota ≤ 7 días) | 9 | 2 | 12 | **23** |
| CAÍDO REC (≤ 60 d) | 75 | 26 | 73 | **174** |
| CAÍDO ANT (61 d–6 m) | 118 | 92 | 95 | **305** |
| VENTA | 85 | 73 | 136 | **294** |
| CALENTAR | 166 | 312 | 314 | **792** |
| LOCALIZADO sin contacto del mes | 2.229 | 2.001 | 2.369 | **6.599** |
| PERDIDO REC | 2.267 | 2.373 | 2.620 | **7.260** |
| PERDIDO ANT | 1.835 | 1.713 | 2.345 | **5.893** |
| PERDIDO HIS | 3.278 | 3.313 | 4.072 | **10.663** |
| NO LOCALIZADO | 7.321 | 7.458 | 8.804 | **23.583** |
| AL DÍA | 21 | 1 | 11 | **33** |
| FUERA (paz y salvo en trámite 25, pagado 1, pagó este mes 14) | 12 | 4 | 24 | **40** |
| **Total** | 17.416 | 17.368 | 20.875 | **55.659** |

### 5.3 Flujos de Externos

Alternativas comparadas:
- *Predictivo a todos* vs *predictivo solo a quien contestó en los últimos 6 meses*. ≤ 1 mes 8,4 %, 1–6 m 2,2 %,
  perdidos 0,6–1,1 %, nunca 0,4 %. **Predictivo directo solo a VENTA, CAÍDOS y LOCALIZADOS**; perdidos y no
  localizados por IVR mudo + puente (receta Perdidos), donde el asesor solo recibe a quien contestó.
- *SMS WhatsApp* vs *SMS línea*: en AVALOGIC/QNT_COBRO la línea responde 126–162 y WhatsApp 4–65. **Línea**, con
  WhatsApp de opción en el texto.
- *Una ola* vs *dos olas*: la peor hora es 14:00 (1,6 %) y la mejor 17–18 h (3,5–5,0 %). **Segunda ola a las 17:00**
  y nada de predictivo nuevo entre 13:00 y 15:00 (ese rato va al IVR mudo del teléfono 2/3).

#### F-SAT-1 · RECAUDO (23) y AL DÍA (33)
Igual a F-MANT-1 con códigos SAT-RECA-CUO-* (AVALOGIC-RECA-CUO-* por cuenta). Link de pago: AVALOGIC 99 de 157 pagaron;
QNT_COBRO 64 de 109. El paso 3 es MANU del satélite.

#### F-SAT-2 · CAÍDOS (479) y VENTA (294)

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Ramas |
|---|---|---|---|---|---|---|
| 1 | SAT-CAID-REC-MANU-1 / SAT-VENT-LOC-MANU-1 | Manual (asesor del satélite) | 08:00–11:00 | ta / uc → h1 | 773 (≈ 13 asesores-día; si no hay, predictivo 2 líneas) | tipificación |
| 2 | SAT-CAID-REC-SMS-2 | SMS «llame a la línea» | 11:30 | celular | no contactados | Llamó → inbound (44 % firma); no → 3 |
| 3 | SAT-CAID-REC-PRED-3 | Predictivo por debajo | 17:00 | mismo + tel. 2 | resto · 2 líneas | Habló → tipificación; nada → mañana 1 (máx. 5 días hábiles, luego SMS semanal) |

#### F-SAT-3 · CALENTAR (792)
Igual a F-MANT-4 pero con **SMS de línea** (no WhatsApp) para AVALOGIC/QNT_COBRO. **CyC (312): solo IVR audio informativo
semanal**, porque no responde SMS (WhatsApp 0; línea 47 de 68.512).

#### F-SAT-4 · LOCALIZADO sin contacto del mes (6.599)

| Paso | Código | Canal | Hora | Teléfono | Tamaño / líneas | Qué hace | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | SAT-CONT-LOC-PRED-1 | Predictivo | 08:00 (QNT_COBRO 07:00) | h1 (solo teléfono donde contestó el titular; nunca uno ya equivocado) | 3 campañas de ~2.200 (una por cuenta) · 7 líneas | Contacto + oferta | Habló → tipificación; No contestó → 3; Máquina → 3; Número malo → 2 |
| 2 | SAT-CONT-LOC-MUDO-2 | IVR mudo | 13:00–15:00 | h2/h3 | malos de 1 | Probar otro número en la peor hora del asesor | Contestó → puente al predictivo 3; resto → 4 |
| 3 | SAT-CONT-LOC-PRED-3 | Predictivo 2ª ola | 17:00 | h1 | no contestó + máquinas · 3 líneas | Mejor franja | Habló → tipificación; resto → 4 |
| 4 | SAT-CONT-LOC-SMS-4 | SMS «llame a la línea» | 18:00 (sáb 14:00) | celular | no contactados del día (≤ 30.000) | | Llamó → inbound; nada → mañana 1 |

**CyC**: pasos 1 y 3 iguales, pero **solo a localizados con contacto ≤ 1 mes** (los únicos donde firma algo); el
resto de sus localizados → IVR audio semanal hasta que el líder cambie la oferta (ver supuesto S9).

#### F-SAT-5 · PERDIDOS REC (7.260) y ANT (5.893): receta Perdidos por cuenta
Receta `perdidos` de Omnic, **una campaña por cuenta** (como la receta «Todas»: `QNT_COBRO-PERD-REC-MUDO-1`,
`AVALOGIC-PERD-REC-MUDO-1`, `CYC-PERD-REC-MUDO-1`). Inicio 08:00, IVR mudo de ≤ 10.000 por campaña (REC y ANT
juntos: AVALOGIC 4.102, CyC 4.086, QNT_COBRO 4.965), 2ª ola 14:30 teléfono 2/3, puente al predictivo destino de
cada satélite, máquinas a las 17:00. Al final del día, SMS «llame a la línea» a los que contestaron el IVR pero no
llegaron al asesor. AVALOGIC: sus perdidos que contestan firman bien (ANT 13,5 %), así que es la cuenta donde más
vale la receta.

#### F-SAT-6 · PERDIDOS HIS (10.663) y NO LOCALIZADOS (23.583)

| Paso | Código | Canal | Cuándo | Tamaño | Ramas |
|---|---|---|---|---|---|
| 1 | SAT-LOC-NOL-MUDO-1 | IVR mudo barrido (siguiente número sin probar) | L–V 08:00, por cuenta | ≤ 10.000 por campaña: rotar la base en 4 días | Contestó → puente al predictivo de F-SAT-5 (paso 3); Número malo → siguiente número mañana; No contestó/Máquina → 2 |
| 2 | SAT-LOC-NOL-SMS-2 | SMS «llame a la línea» | viernes 10:00 | ≤ 30.000 | Llamó → inbound; nada → se repite cada 15 días |
| 3 | — | Dejar de marcar | al acabar los números | — | Motivo: «sin teléfono útil tras barrido completo». Vuelve si el motor de localización trae un número nuevo |

Por qué: perdidos HIS contestan 0,6 % y NO LOC 0,4 % al asesor; no se les gasta predictivo directo. El IVR mudo
filtra y el puente pasa solo a quien contestó. Cuando AVALOGIC y QNT_COBRO los contactan, firman 8–21 %: vale la pena
encontrarlos.

### 5.4 Textos de Externos (borrador: jurídico los aprueba)
Remitente: el nombre de la casa de cobranza del satélite ({{OPERADOR_MARCA}}), no QNT (SUPUESTO S10).

| Código | Texto |
|---|---|
| SAT-RECA-CUO-SMS-1 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tu cuota de ${{VALOR_CUOTA}} vence el {{FECHA_CUOTA}}. Págala aquí: {{LINK_PAGO}} |
| SAT-CAID-REC-SMS-2 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tu acuerdo con {{ENTIDAD}} tiene una cuota pendiente. Llama hoy al {{LINEA}} y lo retomamos. |
| SAT-CONT-LOC-SMS-4 | {{OPERADOR_MARCA}}: {{NOMBRE}}, tenemos una alternativa para tu obligación con {{ENTIDAD}}. Llama hoy al {{LINEA}} o escribe al {{WHATSAPP}}. |
| SAT-LOC-NOL-SMS-2 | {{OPERADOR_MARCA}}: {{NOMBRE}}, te buscamos por tu obligación con {{ENTIDAD}}. Paga ${{VALOR_OFERTA}} de ${{SALDO}} este mes. Llama al {{LINEA}}. |
| SAT-CAL (CyC, audio) | «Hola, te llamamos de {{OPERADOR_MARCA}} por tu obligación con {{ENTIDAD}}. Tenemos un descuento este mes. Marca 1 para hablar con un asesor.» |

El texto «pague $X de $Y» (licuadora: LIC 1 BLACK, LIC 2 SAT PERDIDO, 0,28–0,32 acuerdos por 1.000) es de los mejores
de satélites; el «APOYO SAT ETAPA BLACK» («su deuda registra medidas cautelares») trajo 23 acuerdos, pero dice algo que
solo es cierto si hay medida: **solo a clientes con etapa judicial** (AVALOGIC 1.022, CyC 1.800, QNT_COBRO 2.065).

### 5.5 KPI de Externos

| Segmento | KPI principal | Hoy | Meta 4 semanas | Control |
|---|---|---|---|---|
| CAÍDOS / VENTA | acuerdo ÷ base | contacto→acuerdo 1,1–3,2 % | ≥ 4 % (AVALOGIC/QNT_COBRO); CyC ≥ 2,5 % | 0 % |
| LOCALIZADO | contacto ÷ base | ≤ 1 m 8,4 %; 1–6 m 2,2 % | +30 % (teléfono bueno + 2ª ola) | 10 % |
| PERDIDOS REC/ANT | contacto ÷ base | 0,9–1,1 % | ≥ 1,5 % | 10 % |
| HIS / NO LOC | nuevos localizados ÷ base | 0,4–0,6 % | ≥ 1 % y llamadas por SMS | 10 % |
| Por cuenta | acuerdos al mes | AVALOGIC 44, QNT_COBRO 37, CyC 18 | +25 % | — |

---

## 6. Cada resultado y cada tipificación → siguiente paso

### 6.1 Resultados del marcador (EstaQ) — las 14 que lee `flujos_seguimiento.RESULTADOS`

| Resultado EstaQ | Caja | En IVR (mudo / audio / doble vía) | En predictivo |
|---|---|---|---|
| Efectiva Audio 1 | Contestó | Mudo → puente al predictivo. Audio → SMS de seguimiento esa tarde | — |
| Cola Opcion (Marco 1) | Contestó | Pasa a la cola del asesor → tipificación | — |
| Predictivo - Contesto Agente | Contestó | (IVR → cola) → tipificación | **Listo en el flujo**: manda la tipificación (6.2) |
| Ingreso Cola | Contestó | Cola → tipificación; si cuelga en cola: predictivo 17:00 | Igual |
| Envia WhatsApp | Contestó | Asesor de WhatsApp (MANU) el mismo día | — |
| Contestada sin Procesar | No contestó | Siguiente ola / teléfono 2 | Siguiente ola (EstaQ la remarca) |
| Marcado, no contestado | No contestó | Teléfono 2/3 a las 14:30 | 2ª ola 17:00 |
| Ocupado | No contestó | Remarca en el paso (5 min) | Remarca en el paso |
| Remarcar | No contestó | Sigue en el paso | Sigue en el paso |
| Maquina Contestadora | Máquina | Predictivo por debajo 17:00 (1 línea) | Por debajo 17:00 |
| Desconectado | Número malo | Teléfono 2/3; sin más → SMS al celular que quede; sin celular → «dejar de marcar: sin teléfono útil» | Igual |
| No Marcado | Sigue | Se queda en el paso | Se queda en el paso |
| Pendiente Marcar Telefono 2 / 3 | Sigue | Se queda en el paso | Se queda en el paso |

### 6.2 Tipificaciones del asesor — las 49 que aparecieron sep–16 dic en las tres operaciones

`MANU` = gestión manual del asesor. `Siguiente día hábil` respeta la ventana Ley 2300. Gestiones sep–16 dic (Q2):
EXT / JUD / MAN.

| Estado | Resultado · Detalle | EXT | JUD | MAN | Siguiente paso |
|---|---|---|---|---|---|
| NO CONTACTADO | NO CONTESTA · NO APLICA | 350.705 | 43.869 | 83.982 | Sigue el flujo del segmento (2ª ola / otro teléfono / SMS del final del día) |
| NO CONTACTADO | NO CONTESTA · NO CONTESTA | 0 | 3 | 5 | Igual |
| NO CONTACTADO | NO CONTESTA · NUMERO ERRADO | 0 | 0 | 10 | Teléfono a «equivocado» → siguiente teléfono |
| NO CONTACTADO | EQUIVOCADO · NO APLICA | 35.028 | 3.815 | 3.263 | Teléfono a «equivocado» (nunca más se marca) → siguiente teléfono de la familia; sin más → SMS a otro celular o «dejar de marcar: sin teléfono útil» |
| NO CONTACTADO | EQUIVOCADO · ENVIO NOTIFICACIÓN | 1 | 0 | 0 | Igual que EQUIVOCADO |
| NO CONTACTADO | NO CONTACTO · NO CONTESTA | 1.653 | 14.704 | 14.337 | Como NO CONTESTA |
| NO CONTACTADO | NO CONTACTO · NUMERO ERRADO | 117 | 1.881 | 1.006 | Como EQUIVOCADO |
| NO CONTACTADO | NO CONTACTO · BUZON DE VOZ | 1 | 30 | 1 | Máquina → por debajo 17:00 |
| NO CONTACTADO | NO CONTACTO · LLAMADA MUDA | 8 | 68 | 2 | Remarcar 2ª ola (mismo número) |
| NO CONTACTADO | NO CONTACTO · FUERA DE SERVICIO | 1 | 11 | 7 | Como número malo → teléfono 2/3 |
| NO CONTACTADO | NO CONTACTO · CUELGA LLAMADA | 1 | 13 | 0 | 2ª ola 17:00 + SMS de la tarde |
| NO CONTACTADO | NO CONTACTO · ENVIO WHATSAPP | 0 | 1 | 6 | Asesor de WhatsApp (MANU) |
| NO CONTACTADO | NO CONTACTO · TELEFONO OCUPADO | 0 | 0 | 1 | Remarcar en el paso |
| NO CONTACTADO | NO CONTACTO · NO APLICA | 0 | 0 | 3 | Como NO CONTESTA |
| NO CONTACTADO | BUZON DE VOZ · NO APLICA | 4.594 | 10.950 | 201 | Máquina → por debajo 17:00; 3 buzones seguidos en el mismo número → teléfono 2 |
| NO CONTACTADO | NO PERTENECE · NO APLICA | 4.236 | 551 | 952 | Como EQUIVOCADO |
| NO CONTACTADO | NO PERTENECE · NUMERO ERRADO | 0 | 0 | 2 | Como EQUIVOCADO |
| NO CONTACTADO | ENVIADO · ENVIO NOTIFICACIÓN | 1.044 | 939 | 2.402 | Ya recibió mensaje: no repetir SMS en 3 días; sigue la voz del flujo |
| NO CONTACTADO | ENVIADO · NO APLICA | 259 | 47 | 16 | Igual |
| NO CONTACTADO | ENVIADO · ENVIO OFERTA LANDING | 13 | 10 | 7 | Esperar 24 h la landing; si no entra → MANU landing asistido |
| NO CONTACTADO | TELÉFONO APAGADO · NO APLICA | 202 | 24 | 959 | 2ª ola 17:00; 3 veces apagado → teléfono 2 |
| NO CONTACTADO | SERVICIO SUSPENDIDO · NO APLICA | 495 | 146 | 117 | Número malo → teléfono 2/3 |
| NO CONTACTADO | DAÑADO · NO APLICA | 117 | 40 | 6 | Número malo |
| NO CONTACTADO | BLOQUEADO · NO APLICA | 33 | 97 | 1 | Número malo; revisar si pidió no ser contactado → lista negra |
| NO CONTACTADO | CLIENTE EN REVISION · NO APLICA | 14 | 24 | 1 | **Dejar de marcar** hasta que el líder lo libere (motivo: en revisión) |
| CONTACTO CON TERCERO | MENSAJE CON TERCERO · TERCERO RELACIONADO | 5.546 | 1.103 | 3.295 | Mismo número en la 2ª ola (17:00, cuando el titular suele estar) + SMS WhatsApp/línea al titular; el teléfono queda como «tercero», no «equivocado» |
| CONTACTO CON TERCERO | CONTACTO CON TERCERO · TERCERO NO RELACIONADO | 2.720 | 1.029 | 2.802 | Como EQUIVOCADO para ese número |
| CONTACTO CON TERCERO | NO CONTESTA · NO APLICA | 1 | 0 | 0 | Como MENSAJE CON TERCERO |
| CLIENTE CONTACTADO | LOCALIZADO SIN ACUERDO · RENUENTE | 7.239 | 2.012 | 6.004 | Sale del predictivo → **CALENTAR** (SMS/IVR semanal) |
| CLIENTE CONTACTADO | LOCALIZADO SIN ACUERDO · EN NEGOCIACIÓN: CON VOLUNTAD DE PAGO | 5.637 | 3.183 | 4.059 | **MANU en ≤ 24 h con el mismo asesor**: MAN landing asistido; JUD asesor jurídico; EXT asesor del satélite + SMS de línea |
| CLIENTE CONTACTADO | LOCALIZADO SIN ACUERDO · ACTUALIZACION DE DATOS | 32 | 13 | 6 | Pasa a VENTA con el teléfono nuevo como h1 |
| CLIENTE CONTACTADO | TITULAR CUELGA LLAMADA · NO APLICA | 476 | 613 | 91 | No re-llamar ese día; SMS (WA en MAN/JUD, línea en EXT) esa tarde; mañana sigue VENTA |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · SEGUIMIENTO ACUERDO | 663 | 239 | 3.258 | Sale del flujo de contacto → **AL DÍA** (solo SMS link de pago D-3) |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · ACUERDO NUEVO | 16 | 0 | 41 | → AL DÍA; SMS de confirmación con link de pago de la primera cuota |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · ACUERDO CUMPLIDO | 49 | 17 | 154 | **Dejar de marcar** (motivo: cumplido) |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · ACUERDO INCUMPLIDO | 69 | 7 | 13 | → **CAÍDO REC** (re-acuerdo) |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · RENEGOCIACION | 1 | 0 | 9 | MANU en ≤ 24 h (re-acuerdo) |
| CLIENTE CONTACTADO | ACUERDO VIGENTE · ACTUALIZACION DE DATOS | 58 | 0 | 10 | → AL DÍA con el teléfono nuevo |
| CLIENTE CONTACTADO | SEGUIMIENTO ACUERDO VIGENTE · CONFIRMA PAGO ACEPTA TDC | 68 | 0 | 61 | → AL DÍA; avisar a Comercial (tarjeta) |
| CLIENTE CONTACTADO | SEGUIMIENTO ACUERDO VIGENTE · CONFIRMA PAGO RECHAZA TDC | 2 | 0 | 0 | → AL DÍA |
| CLIENTE CONTACTADO | SEGUIMIENTO ACUERDO VIGENTE · ACTUALIZACION DE DATOS | 40 | 2 | 6 | → AL DÍA |
| CLIENTE CONTACTADO | NUEVO PRODUCTO · TARJETA DE CRÉDITO | 5 | 0 | 511 | **Dejar de marcar en cobranza** (motivo: venta de tarjeta); lo toma Comercial |
| CLIENTE CONTACTADO | NUEVO PRODUCTO · TARJETA DE CREDITO - DIGITAL | 1 | 0 | 1 | Igual |
| CLIENTE CONTACTADO | ENCUESTA · ACTUALIZACION DE DATOS | 254 | 30 | 78 | Vuelve a su segmento con el teléfono actualizado como h1 |
| CLIENTE CONTACTADO | INFORMACION CARTERA · NEGOCIACION | 43 | 2 | 25 | Como VOLUNTAD DE PAGO (MANU ≤ 24 h) |
| CLIENTE CONTACTADO | VOLVER A LLAMAR · CALLBACK | 0 | 2 | 0 | MANU a la hora pedida (agenda del asesor) |
| CLIENTE CONTACTADO | NO CONTESTA · NO APLICA | 1 | 0 | 0 | Error de tipificación: como NO CONTESTA |
| CLIENTE CONTACTADO | NO INTERESADO · GENERAL | 1 | 0 | 0 | → CALENTAR |
| CLIENTE CONTACTADO | SERVICIO AL CLIENTE · PAZ Y SALVO | 1 | 0 | 0 | **Dejar de marcar** (motivo: paz y salvo); revisar con servicio al cliente |
| (cualquiera nueva que aparezca) | — | — | — | — | Por su estado: NO CONTACTADO → como NO CONTESTA; TERCERO → como MENSAJE CON TERCERO; CLIENTE CONTACTADO → MANU ≤ 24 h, y se agrega a esta tabla |

### 6.3 Fuera de flujo (también es un destino)

| Motivo | MAN | JUD | EXT | Qué pasa |
|---|---|---|---|---|
| Paz y salvo en trámite | 1.088 | 105 | 25 | No se contacta |
| Acuerdo pagado completo | 185 | 4 | 1 | No se contacta |
| Pagó este mes | 35 | 3 | 14 | No se contacta en el mes (regla de Terminator) |
| Filtro de cartera (etapas cerradas, recaudo del mes, AsesorConfirmacion, mora −99) | se calcula al cargar | | | No se carga (`filtro_cartera.py`) |
| Tutela / lista negra | se calcula al cargar | | | No se carga |
| Sin teléfono útil tras barrido | (sale en F-*-7 / F-SAT-6) | | | Se deja de marcar; vuelve con número nuevo del motor de localización |

---

## 7. SUPUESTOS y qué validar

| # | Supuesto | Quién valida |
|---|---|---|
| S1 | La cuenta es el `Operado_Por__c` de hoy; la historia de clientes que ya se fueron a PAZ_SALVO no está en su cuenta, así que los pagos por cuenta salen bajos. | — (limitación) |
| S2 | La llamada por SMS «llame a la línea» solo cuenta la línea 9057 opción 1 (`positivos_sms`). Si MAN o JUD llaman a otra cola, su respuesta a ese SMS está subestimada. | Líder inbound |
| S3 | El SMS link de pago se mandó a quien ya tenía cuota: su tasa de pago (50–90 %) es de recordatorio, no de venta. | — |
| S4 | Las 17–18 h salen como la mejor franja, pero con poco volumen (MAN 227, JUD 115, EXT 1.081 gestiones en 18 h). Puede ser que a esa hora solo se llame a callbacks. Se prueba con la 2ª ola de las 17:00 contra control. | Líderes |
| S5 | ~60 llamadas efectivas por asesor/día en gestión manual. | Líderes |
| S6 | Límites de frecuencia de la Ley 2300 (cuántas veces por día/semana y por canal): **no los verifiqué**. Los flujos usan hasta 3 intentos de voz + 1 SMS por día. Si la norma pide menos, se quitan primero el paso por debajo y el SMS diario. | **Jurídico** |
| S7 | En JUD el cierre por asesor jurídico manual es mejor que en el predictivo: hipótesis por el 19,6 % de contacto del outbound y el 0,5–0,8 % de cierre del predictivo, no medido directamente. | Líder JUD |
| S8 | Los textos con amenaza de embargo («sus recursos en Nequi y Daviplata serán retenidos», «orden en curso para embargo») y los que llevan la cédula completa fueron de los más respondidos, pero se mandaron también a clientes sin proceso. No se replican; los nuevos textos solo dicen «proceso jurídico / medidas» a quien tiene etapa judicial. | **Jurídico** |
| S9 | CyC no firma por la oferta o el guion, no por el contacto. No se ve en los datos: es la explicación más razonable. | Líder del satélite CyC |
| S10 | En Externos el remitente del SMS y del audio es la marca del satélite, no QNT. | Líderes de satélites |
| S11 | Segmentos con < 1.000 clientes sin grupo de control (pre/post). | Analítica |
| S12 | «Gana» = diferencia contra control con prueba de proporciones al 90 % en 4 semanas. | Analítica |
| S13 | AYS tuvo contactos en diciembre pero **no está en `OPERADORES_EXTERNOS`**: queda en OTROS y fuera de esta propuesta. Si es satélite, hay que agregarlo a la lista (ver CLAUDE.md, «Satélites») y toma el flujo de AVALOGIC. | jcdelgadillo |
| S14 | Correo de empresa para PERSONA_JURIDICA: no verifiqué que Salesforce lo tenga. | Líder JUD |
| S15 | QNT_COBRO tiene mora mediana −14 en el intradía (¿al día con anticipo?, ¿dato raro?). No cambia el flujo. | Analítica |

---

## 8. Qué haría falta en Omnic para montarlo

1. **Recetas nuevas en `flujos_seguimiento.RECETAS`** (hoy solo existe `perdidos`): `recaudo` (F-*-1),
   `caidos` (F-*-2), `venta`, `calentar`, `localizados` (F-*-4/5) y `perdidos_his` (audio + SMS + barrido). Con su
   `codigo` (RECA, CAID, VENT, CAL, CONT, LOC) y segmentos (CUO; REC/ANT; LOC; HIS/NOL).
2. **Canales nuevos** en `CANALES` y `CODIGO_CANAL`: `WhatsApp` → `WA` y `Manual` → `MANU`. Un paso MANU no carga
   nada: genera la lista del asesor (Excel o vista en Salesforce) y se mide por las gestiones de esos clientes.
3. **Ramas por tipificación del asesor**: hoy las ramas solo leen el resultado de EstaQ (`RESULTADOS` / `CAJAS`).
   Hace falta leer la última gestión del cliente en esa llamada (`tipificacion_marcador.py` ya lo hace por
   campaña) y mandar cada tipificación al destino de la tabla 6.2.
4. **Horas en la ruedita**: agregar `hora_temprana` = 07:00 (JUD y MAN arrancan a las 07:00; QNT_COBRO también) y
   `hora_sms_tarde` = 18:00 (sábado 14:00). Hoy la ruedita tiene 08:00 / 14:30 / 17:00.
5. **Pasos con fecha relativa a la cuota** (D-3, D-1, D, D+1) para RECAUDO: hoy un paso tiene hora, no «días antes de
   la cuota». La fecha sale de `terminator` (`vence`).
6. **Cuentas con fila propia en la ruedita** (`operador:<OPERADOR>`): MANTENIMIENTO-QNT-MORAS-ALTAS (MMA),
   MANTENIMIENTO-QNT (MQNT), MANTENIMIENTO_DIGITAL (MDIG), QNT_PERSONA_JURIDICA (JPJ), CyC (CYC), AVALOGIC, QNT_COBRO,
   con su skill y predictivo destino del puente.
7. **Consultas de cada segmento** (`consulta` del paso 1): la clasificación de Terminator (`terminator.sql_clientes`)
   ya da RECAUDO / CAÍDOS / VENTA / CALENTAR / LOCALIZADO / PERDIDO / NO LOC. Falta partir perdidos en REC/ANT/HIS por
   `f_ult_contacto` y caídos en REC/ANT por `vence` (como en la sección 3.2), y guardarlas en `consultas/flujos/`.
8. **«Dejar de marcar» con motivo** en el flujo (hoy `parar` no guarda por qué) para poder contar cuántos salen por
   cada motivo de 6.3.
9. **Teléfono bueno en todas las cargas**: ningún paso puede usar un número con estado «equivocado» o «tercero no
   relacionado» si el cliente tiene otro donde contestó el titular (`telefonos_estado`). En Externos es lo que más
   contacto suma (+272 al mes).
10. Activar (fase 2 de Flujos) sigue pendiente: hasta entonces estos flujos se pueden **guardar y medir**, pero
    cargar cada paso sigue siendo a mano por Marcador › Enviar.

---

## Anexo A. Consultas usadas (solo lectura)

Proyecto `capable-arbor-209819`. Costo medido con dry run antes de correr. Cifras de módulos de Omnic:
`terminator.leer` (segmentos, ~12 GB, lectura guardada del 17/12/2026), `resultados_marcador.sql_marcador`
(atribución por campaña sep–16 dic), `positivos_sms._consultar` (SMS por campaña, mes a mes),
`inbound.llamadas` (llamadas entrantes con su disparador, 01/09–16/12).

### Q1 — Marcador por cuenta, tipo y resultado (0,87 GB)
```sql
WITH op AS (
  SELECT Contacto__c c, ANY_VALUE(Operado_Por__c) o FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE UPPER(Operado_Por__c) LIKE '%MANTENIMIENTO%' OR UPPER(Operado_Por__c) = 'QNT_JUD' OR UPPER(Operado_Por__c) LIKE '%JURID%'
     OR UPPER(Operado_Por__c) IN ('QNT_COBRO','QNT_COBRO_2','CYC','AVALOGIC','HELLO BPO','HELLO_BPO','VICBRA','GENNIALS_BPO','GENNIALS_BPO_2','ALVIA_TECH','SATELITE_1')
  GROUP BY 1),
m AS (
  SELECT DISTINCT Fecha, Info1 c, CodCampanna, Tipo, resultado
  FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
  WHERE Fecha BETWEEN '2026-09-01' AND '2026-12-16')
SELECT op.o operador, m.Tipo tipo, m.resultado, COUNT(*) registros_dia, COUNT(DISTINCT m.c) clientes
FROM m JOIN op ON op.c = m.c
GROUP BY 1,2,3
```

### Q2 — Gestiones del asesor por cuenta, canal, hora y tipificación (1,67 GB)
```sql
WITH op AS ( /* igual que Q1 */ )
SELECT op.o operador, IFNULL(g.ges_canal,'?') canal, EXTRACT(HOUR FROM g.ges_fechaGestion) hora,
  EXTRACT(DAYOFWEEK FROM g.ges_fechaGestion) dow,
  IFNULL(g.ges_estadoContacto,'?') estado, IFNULL(g.ges_resultadoPrincipal,'?') resultado, IFNULL(g.ges_resultadoDetalle,'') detalle,
  COUNT(*) gestiones, COUNT(DISTINCT g.ID_ContactoSalesforce) clientes
FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad` g JOIN op ON op.c = g.ID_ContactoSalesforce
WHERE DATE(g.ges_fechaGestion) BETWEEN '2026-09-01' AND '2026-12-16'
GROUP BY 1,2,3,4,5,6,7
```

### Q3 — Perfil de la cuenta y acuerdos/pagos sep–16 dic (0,20 GB)
```sql
WITH i AS (
  SELECT Contacto__c c, ANY_VALUE(Operado_Por__c) o, ANY_VALUE(Altura_mora) mora, ANY_VALUE(Saldo_Capital_cliente) saldo,
    ANY_VALUE(localizado_historico) loc, ANY_VALUE(Etapa_Judicial__c) etapa
  FROM `capable-arbor-209819.Campanas.Campanas_intradia`
  WHERE /* mismas cuentas que Q1 */ GROUP BY 1),
a AS (
  SELECT Contacto__c c, FORMAT_DATE('%Y-%m', Fecha_Acuerdo_de_Pago) mes, IFNULL(Canal_Acuerdo__c,'(vacío)') canal, Vr_Cuota_1__c v
  FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
  WHERE Fecha_Acuerdo_de_Pago BETWEEN '2026-09-01' AND '2026-12-16' AND NOT IFNULL(IsDeleted, FALSE)
    AND LOWER(Estado__c) NOT LIKE 'anulado%'),
p AS (
  SELECT Contacto__c c, SUBSTR(Fecha_Pago__c,1,7) mes, Valor_Pago__c v FROM (
    SELECT Contacto__c, Fecha_Pago__c, Valor_Pago__c, Estado__c, IsDeleted
    FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
    WHERE Fecha_Pago__c >= '2026-09-01' AND Fecha_Pago__c < '2026-12-17'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC) = 1)
  WHERE IFNULL(Estado__c,'') != 'ANULADO' AND NOT IFNULL(IsDeleted, FALSE) AND Valor_Pago__c > 0)
SELECT 'perfil' tipo, i.o operador, CAST(NULL AS STRING) mes, IFNULL(i.loc,'?') canal, COUNT(*) n,
  APPROX_QUANTILES(i.mora, 2)[OFFSET(1)] mediana_mora, APPROX_QUANTILES(i.saldo, 2)[OFFSET(1)] mediana_saldo,
  COUNTIF(IFNULL(i.etapa,'') != '') con_etapa_judicial, CAST(NULL AS FLOAT64) valor
FROM i GROUP BY 1,2,3,4
UNION ALL
SELECT 'acuerdo', i.o, a.mes, a.canal, COUNT(DISTINCT a.c), NULL, NULL, NULL, SUM(a.v) FROM a JOIN i USING (c) GROUP BY 1,2,3,4
UNION ALL
SELECT 'pago', i.o, p.mes, CAST(NULL AS STRING), COUNT(DISTINCT p.c), NULL, NULL, NULL, SUM(p.v) FROM p JOIN i USING (c) GROUP BY 1,2,3,4
```

### Q4 — Contacto y acuerdo según cuánto hace del último contacto (1,16 GB)
```sql
WITH op AS ( /* igual que Q1 */ ),
g AS (
  SELECT ID_ContactoSalesforce c, DATE(ges_fechaGestion) f, ges_canal canal, ges_estadoContacto = 'CLIENTE CONTACTADO' k
  FROM `capable-arbor-209819.MySql.qnt_GestionOportunidad`
  WHERE ID_ContactoSalesforce IN (SELECT c FROM op) AND DATE(ges_fechaGestion) >= '2023-01-01'),
dia AS (
  SELECT c, f, LOGICAL_OR(k) k FROM g WHERE canal = 'MARCADOR AUTOMATICO' AND f BETWEEN '2026-10-01' AND '2026-12-16' GROUP BY 1,2),
prev AS (
  SELECT d.c, d.f, d.k, MAX(IF(g.k, g.f, NULL)) ult_k
  FROM dia d LEFT JOIN g ON g.c = d.c AND g.f < d.f GROUP BY 1,2,3),
acu AS (SELECT DISTINCT Contacto__c c, Fecha_Acuerdo_de_Pago fa FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
        WHERE Fecha_Acuerdo_de_Pago BETWEEN '2026-10-01' AND '2026-12-23' AND NOT IFNULL(IsDeleted,FALSE))
SELECT op.o operador,
  CASE WHEN ult_k IS NULL THEN '9 nunca contactado (desde 2023)'
       WHEN DATE_DIFF(p.f, ult_k, DAY) <= 30 THEN '1 contacto ≤1 mes'
       WHEN DATE_DIFF(p.f, ult_k, DAY) <= 180 THEN '2 contacto 1–6 meses'
       WHEN DATE_DIFF(p.f, ult_k, DAY) <= 365 THEN '3 perdido REC 6–12 m'
       WHEN DATE_DIFF(p.f, ult_k, DAY) <= 730 THEN '4 perdido ANT 1–2 años'
       ELSE '5 perdido HIS >2 años' END antiguedad,
  COUNT(*) cliente_dia, COUNTIF(p.k) contactos,
  COUNTIF(p.k AND EXISTS (SELECT 1 FROM acu WHERE acu.c = p.c AND acu.fa BETWEEN p.f AND DATE_ADD(p.f, INTERVAL 7 DAY))) contacto_con_acuerdo7
FROM prev p JOIN op ON op.c = p.c
GROUP BY 1,2
```

### Q5 — SMS entregados por cuenta y destino (1,58 GB)
```sql
WITH op AS ( /* igual que Q1 */ )
SELECT op.o operador, FORMAT_DATE('%Y-%m', s.Done_At) mes,
  IFNULL(REGEXP_EXTRACT(UPPER(IFNULL(s.Id_Mensaje_, '')), r'-([A-Z]+)\d*$'), '(sin)') destino,
  COUNT(*) sms, COUNT(DISTINCT s.Contacto__c) clientes, COUNTIF(IFNULL(s.Clicks,0) > 0) con_clic
FROM `capable-arbor-209819.Mensajeria.Mensajeria_SMS` s JOIN op ON op.c = s.Contacto__c
WHERE s.Done_At BETWEEN '2026-09-01' AND '2026-12-16' AND s.Status = 'Delivered'
GROUP BY 1,2,3
```

### Segmentos (sección 3.2, 4.2, 5.2)
`terminator.leer_con_cache(client, hoy=2026-12-17, envio=2026-12-18)` → por cliente `campana`, `sub`, `fuera`,
`vence`, `f_ult_contacto`, `operador`. Reglas de corte usadas sobre esa lectura:
- caído REC si `vence` ≥ hoy − 60 días, si no ANT;
- perdido REC si `f_ult_contacto` ≥ hoy − 12 meses, ANT ≤ 24 meses, HIS el resto;
- `sub = calentar` → CALENTAR.
