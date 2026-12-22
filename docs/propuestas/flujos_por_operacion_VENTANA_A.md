# Propuesta de flujos de contacto — Mantenimiento, Jurídico y Satélites (VENTANA A)

> **Nota (17/12/2026):** MANTENIMIENTO-QNT y MANTENIMIENTO_DIGITAL quedan fuera (en MAN solo ESP-QNT y MORAS-ALTAS). La versión que se usa es `flujos_por_operacion_UNION.md`.


Preparado por Claude Code (ventana A) la noche del 17/12/2026, sin cargar ni enviar nada.
Datos: foto del intradía del 17/12/2026 y comportamiento del 16/10 al 16/12/2026 (para perdidos y no
localizados, la foto de cierre del 31/10 y lo que pasó del 01/11 al 16/12). Solo cifras agregadas; las
consultas están en el Anexo. Lectura total en BigQuery: ~4,5 GB.

**Estado:** completo (secciones 1–8 y anexo).

---

## 1. Resumen (1 página)

### 1.1 Lo que dicen los datos (aplica a las tres operaciones)

1. **Hoy a casi todos les llega todo.** Entre noviembre y diciembre, al 90–100 % de los clientes de las tres
   operaciones los marcó el predictivo, al 78–100 % el IVR y al 98–100 % les llegó SMS, sin importar el segmento. No hay diferencia
   entre un caído de ayer y un perdido de hace 4 años. Esta propuesta separa por segmento y le quita
   intensidad a lo que no rinde.
2. **El que responde un canal barato vale el doble.** Quien hizo clic en un SMS tuvo el doble de contacto
   efectivo que quien no (MAN 31 % vs 18 %, JUD 10 % vs 5,5 %, SAT 7,7 % vs 4,2 %). Lo mismo con quien
   escuchó o marcó en el IVR (JUD 7,9 % vs 3,9 %, SAT 9,9 % vs 3,8 %). **Regla:** SMS / IVR primero y el
   predictivo solo a los que respondieron (puente), excepto en segmentos con teléfono bueno (caídos,
   recaudo, localizados).
3. **La mañana es la que rinde.** Contactos efectivos por cada 1.000 marcaciones del predictivo en Jurídico
   y Satélites: 13–25 a las 7 a. m. contra 2–3 a las 5 p. m. (Mantenimiento: 58–63 contra 8). Las
   máquinas pasan de 15–20 % a las 8 a. m. a 37–60 % entre 4 y 6 p. m. En la doble vía, los que contestan (escuchan o marcan)
   pasan de 8–62 % en la mañana a 1–5 % después de las 4 p. m. **Ojo:** el «Marcó 1» es apenas 0–0,6 % de las
   marcaciones; lo que rinde de la doble vía es detectar al que escuchó y pasarlo al predictivo.
   **Regla:** predictivo e IVR interactivo de 7:30 a 11:30. Las máquinas se repiten **al día siguiente
   a las 7:30**, no a las 5 p. m. Esto cambia el paso 4 de la receta Perdidos de hoy.
4. **Muchas recuperaciones entran porque el cliente llamó.** Del 15 al 46 % de los perdidos y no
   localizados que volvieron a tener contacto entraron por LLAMADA INBOUND (Satélites 26–46 %,
   Mantenimiento 31–41 %, Jurídico 15–28 %). Todo SMS y audio lleva la línea
   (601) 918 31 31, y hace falta gente en inbound de 8 a 11 y de 2 a 4 (los picos de llamadas entrantes).
5. **"Contestó agente" no es contacto.** El 24–29 % de las marcaciones del predictivo a perdidos terminan
   en "Predictivo - Contesto Agente", pero solo el 1–6 % de esos clientes tuvo contacto efectivo en 6
   semanas. Los flujos se miden con la gestión del asesor (titular contactado), no con el resultado
   del marcador.
6. **Recuperar perdidos y no localizados rinde poco y es caro:** en 6,5 semanas volvieron REC 3–6 %, ANT
   2–3 %, HIS ~1 %, no localizados ~1 %. Para ellos, canales baratos y el asesor solo con quien responde.

### 1.2 Segmento → flujo → canales

| Operación | Segmento (código) | Clientes hoy | Flujo corto | Canales en orden |
|---|---|---|---|---|
| MAN | Cuota del mes vencida sin pagar (RECA-VENC) | 170 | Manual hoy → doble vía → SMS | Manual, IVR2V, SMS |
| MAN | Cuota por vencer (RECA-PROX) | 603 | SMS D-2 → IVR D-1 → SMS D0 → predictivo D+1 → manual D+3 | SMS, IVR, Pred, Manual |
| MAN | Caídos recientes ≤ 6 meses (CAID-REC) | 317 | Predictivo 8:00 → doble vía tel 2/3 → SMS → predictivo día sig. → manual | Pred, IVR2V, SMS, Manual |
| MAN | Al día, sin cuota este mes (CUID-DIA) | 363 | Solo SMS antes de la cuota | SMS |
| MAN | Dormidos: último pago 2023–24 (RECU-DORM) | 1.939 | Semanal: IVR con oferta → puente al predictivo | IVR, SMS, Pred (solo positivos) |
| MAN | Muy viejos: último pago 2019–22 (RECU-VIEJ) | 3.548 | Quincenal: SMS + IVR con oferta; sin asesor salvo quien responda | SMS, IVR |
| MAN | Nunca pagaron (LOCA-NUNC) | 543 | IVR mudo → puente; SMS | IVR mudo, SMS |
| JUD | Caídos recientes (CAID-REC) | 110 | Como MAN caídos, manual con abogado/oferta | Pred, IVR2V, SMS, Manual |
| JUD | Localizados con contacto este mes sin acuerdo (VENT-MES) | 215 | Manual ≤ 48 h con oferta → WhatsApp/SMS → predictivo | Manual, SMS, Pred |
| JUD | Renuentes del mes (VENT-CAL) | 358 | 7 días sin llamar → SMS con oferta → IVR → puente | SMS, IVR, Pred |
| JUD | Localizados sin contacto este mes (CONT-LOC) | 2.629 | Predictivo 8:00 → doble vía tel 2/3 → SMS → predictivo día sig. | Pred, IVR2V, SMS |
| JUD | Perdidos REC / ANT / HIS | 1.587 / 2.938 / 6.163 | Receta Perdidos con máquinas al día siguiente; HIS solo semanal | IVR mudo, Pred (puente), SMS |
| JUD | No localizados (LOCA-NOLOC) | 5.302 | IVR mudo → puente; PERSONA_JURIDICA además email y búsqueda manual | IVR mudo, Pred, SMS, Email |
| JUD | Cuota por vencer (RECA-PROX) / al día (CUID-DIA) | 13 / 7 | Igual que MAN RECA-PROX / CUID-DIA | SMS, IVR, Pred, Manual / SMS |
| SAT | Cuota por vencer (RECA-PROX) / al día (CUID-DIA) | 23 / 33 | Igual que MAN, más el paso de QNT_COBRO (1.3) | SMS, IVR, Pred, Manual / SMS |
| SAT | Caídos recientes | 479 | Como MAN caídos | Pred, IVR2V, SMS, Manual |
| SAT | VENT-MES / VENT-CAL | 294 / 792 | Igual que JUD | Manual / SMS, IVR |
| SAT | CONT-LOC | 6.599 | Igual que JUD, una campaña por cuenta | Pred, IVR2V, SMS |
| SAT | Perdidos REC / ANT / HIS | 7.260 / 5.893 / 10.663 | Receta Perdidos (IVR primero: el predictivo solo rinde 2–4 veces menos) | IVR mudo, Pred (puente), SMS |
| SAT | No localizados | 23.583 | IVR mudo por cuenta (≤ 10.000) → puente | IVR mudo, Pred, SMS |
| Todas | Fuera: paz y salvo, pagó este mes, etapa judicial cerrada, sin dato | 3.298 | **No contactar** (motivo en la tabla 6) | — |

Nada queda sin flujo: los 85.722 clientes de las tres operaciones caen en una de estas filas (detalle en
cada sección).

### 1.3 Diferencias por cuenta (dónde el flujo cambia)

| Operación · cuenta | Qué la hace distinta (datos 16/10–16/12) | Cambio en el flujo |
|---|---|---|
| MAN · MANTENIMIENTO_DIGITAL (207) | 99 % pagó en el periodo; 77 % tiene la cuota por vencer | **Solo SMS** (D-2 y D0); llamada únicamente si no paga a D+3 |
| MAN · MANTENIMIENTO-QNT (109) | 97 % localizado; 45 acuerdos por cada 100 contactos (la mejor) | Flujo general **más un paso manual el día de la cuota** |
| MAN · MANTENIMIENTO-ESP-QNT (5.072) | 70 % dormido / muy viejo; 17 acuerdos por 100 contactos | General; el grueso va a recuperación barata |
| MAN · MORAS-ALTAS (3.564) | 83 % dormido / muy viejo; 12 acuerdos por 100 contactos | General; dormidos con oferta de Plan Rescate desde el paso 1 |
| JUD · QNT_JUD (19.299) | Saldo mediano $25 M (el más alto); 53 % de los contactos con voluntad, pero solo 3,4 acuerdos por 100 contactos | Hay voluntad pero no se cierra: **voluntad → manual con oferta jurídica** (no más predictivo) |
| JUD · QNT_PERSONA_JURIDICA (1.743) | Empresas: 70 % no localizados, 92 % con teléfono, contacto 3 veces menor; pero 14 acuerdos por 100 contactos y 72 % con voluntad | **Sin sábado**, horario de oficina 7–11, **email** y búsqueda manual del teléfono de la empresa |
| SAT · AVALOGIC (17.446) | 10,4 acuerdos por 100 contactos; 23 % de los acuerdos pagan | Sin cambios (es la referencia de Satélites) |
| SAT · QNT_COBRO (20.912) | 8,2 acuerdos por 100 contactos, pero solo 12 % de los acuerdos pagan (la mitad que AVALOGIC) | **Recaudo más fuerte:** paso de recordatorio D-1 + llamada D+1 a todo acuerdo nuevo |
| SAT · CYC (17.370) | Contacta igual que las otras, pero 2,4 acuerdos por 100 contactos, 27 % con voluntad y **$0 de pagos** en 2 meses | **Su contacto no se convierte:** voluntad → manual con equipo QNT; revisar guion/oferta con el líder antes de subir su volumen |

Las tres cuentas de Satélites tienen la misma mezcla de cartera (14–16 % localizados, 42 % no localizados,
43 % perdidos) y la misma tasa de contacto por marcación. **La diferencia es la agencia, no los clientes.**

---

## 2. Cómo se armó (reglas comunes)

- **Universo:** clientes del intradía de hoy cuyo operador cae en MANTENIMIENTO, JURIDICO o SATELITES según
  `ciclo._sql_grupo` (la misma regla de `informe_marcador.operacion`; MORACERO es OTROS). Satélites hoy
  tiene clientes solo en AVALOGIC, CYC y QNT_COBRO; Jurídico en QNT_JUD y QNT_PERSONA_JURIDICA.
- **Segmento:** reglas oficiales de Terminator (`terminator.sql_clientes`: caídos por valor sin gracia,
  recaudo = cuota de hoy a envío + 7 días, venta = contacto este mes sin acuerdo, contacto = localizado o
  perdido, localización = no localizado). Perdidos partidos por la fecha del último contacto: REC 6–12
  meses, ANT 12–24, HIS > 24 o sin fecha. Mantenimiento usa los grupos del plan de pagos
  (`MySql.qnt_PlanPagos` + `Registro_Pago__c`) porque ahí los acuerdos "VIGENTE" de hace años
  esconden clientes que no pagan.
- **Siempre fuera, antes de cualquier paso:** paz y salvo en trámite, acuerdo pagado completo, pagó este mes,
  etapa judicial cerrada (`filtro_cartera.ETAPAS_FUERA` / `SUBETAPAS_FUERA`), mora −99, asesor de
  confirmación (MAN), tutelas, lista negra, teléfonos desconectados o equivocados (`telefonos_estado`).
  Ningún paso se los salta: van por los mismos caminos de carga que ya aplican esos filtros.
- **Ventana Ley 2300:** L–V 07–19, sáb 08–15, nunca domingos ni festivos. Los pasos de 7:30 son de lunes a
  viernes; el sábado arrancan a las 8:00. Lo que caiga fuera de la ventana pasa al siguiente día hábil.
- **Tamaños:** predictivo 1.500–3.000 (si el segmento es más chico, se junta con el siguiente segmento de la
  misma operación en la misma campaña, como hace el Ciclo); SMS ≤ 30.000; IVR audio ≤ 10.000 (se parte
  por cuenta); doble/triple vía ≤ 1.500.
- **Parámetros por defecto** (los de la ruedita): predictivo 7 líneas, 4 reintentos, remarcado 5 min;
  "por debajo" 1 línea. Teléfono "mejor" = el del acuerdo, luego el del último contacto efectivo, luego
  `telefonos_estado` (como Terminator); "tel 2/3" = los siguientes de esa misma lista.
- **Código de cada paso:** OPERACION-OBJETIVO-SEGMENTO-CANAL-PASO, con los códigos de
  `flujos_seguimiento` (MANT, JUR, SAT; PRED, MUDO, IVR, IVR2V, SMS) y dos nuevos: MAN (manual) y WA
  (WhatsApp). Objetivos: RECA (pago), CAID (nuevo acuerdo), VENT (acuerdo), CONT (contacto del mes), PERD
  (recuperar), LOCA (localizar), CUID (cuidar al que paga), RECU (reactivar dormidos).
- **Doble vía / IVR, regla común:** Marcó 1 → cola del asesor (Listo); **Escuchó y no marcó → puente al
  predictivo del flujo con el mismo teléfono** y el SMS «escuchó» (`MENSAJES_SMS_ESCUCHO`). Con datos: el que
  escuchó tiene el doble de contacto, pero casi nadie marca 1 (0–0,6 % de las marcaciones).
- **Cajas de los resultados del marcador**, como `flujos_seguimiento.CAJAS`: Contestó (Escuchó, Marcó 1,
  Habló con asesor, Entró a la cola, Pidió WhatsApp), No contestó (No contestó, Ocupado, Contestó y colgó,
  Remarcar), Máquina, Número malo (Desconectado). No se marcó y Pendiente tel 2/3 siguen en el mismo paso.

---

## 3. MANTENIMIENTO (MAN) — completo

### 3.A Segmentos y qué ha funcionado

8.952 clientes en el intradía (83 de ellos van a "Fuera" por mora −99 u operador no permitido). Los grupos
salen del plan de pagos real de cada acuerdo (lo validamos con dos fuentes: solo
~640 clientes pagaron alguna cuota en 2026).

| Segmento | ESP-QNT | QNT | MORAS-ALTAS | DIGITAL | Total | Saldo mediano | Contactados 60 d | Con acuerdo 60 d | Pagaron 60 d |
|---|---|---|---|---|---|---|---|---|---|
| RECA-VENC cuota dic. 1–16 vencida | 64 | 13 | 67 | 26 | 170 | $7,8 M | 66,5 % | 26,5 % | 20,0 % |
| RECA-PROX cuota vence 17–31 dic. (447 el lunes 28) | 236 | 38 | 209 | 120 | 603 | $8,1 M | 54,7 % | 18,6 % | 27,7 % |
| CAID-REC caído ≤ 6 meses | 227 | 14 | 74 | 2 | 317 | $3,5 M | 59,3 % | 24,9 % | 3,8 % |
| CUID-DIA al día, sin cuota este mes | 177 | 7 | 172 | 7 | 363 | $5,2 M | 25,6 % | 0,8 % | 3,9 % |
| RECU-DORM último pago 2023–24 | 781 | 0 | 1.158 | 0 | 1.939 | $4,4 M | 17,1 % | **0 %** | **0 %** |
| RECU-VIEJ último pago 2019–22 | 1.958 | 1 | 1.589 | 0 | 3.548 | $3,4 M | 13,6 % | **0 %** | **0 %** |
| LOCA-NUNC nunca pagó | 492 | 0 | 51 | 0 | 543 | $4,1 M | 14,2 % | 0 % | 0 % |
| Fuera (paz y salvo, ya pagó, etapa cerrada, sin dato) | 1.137 | 36 | 244 | 52 | 1.469 | — | — | — | — |
| **Total** | 5.072 | 109 | 3.564 | 207 | **8.952** | | | | |

Lo que muestran los números:
- **Los 5.487 dormidos y muy viejos (62 %) no dieron ni un acuerdo ni un pago en 2 meses**, aunque al 99,9 %
  los marcó el predictivo (asesor en 20–22 % de las marcaciones; el 79–83 % llegó a un asesor al menos una vez) y al 99 % le llegó SMS. Ahí se va
  capacidad de asesores sin retorno.
- **Recaudo (RECA-PROX + RECA-VENC) es donde está la plata:** 773 clientes, $409 M por cobrar en
  diciembre, 20–28 % pagan. De sus contactos, 257 entraron por inbound y 133 por WhatsApp contra 192 del
  predictivo: el recordatorio hace que el cliente llame.
- **Caídos recientes:** 59 % contactados y 25 % con acuerdo nuevo, pero solo 3,8 % pagó en el periodo: el
  acuerdo se rehace y no se paga. Hace falta un paso de recaudo pegado al acuerdo nuevo.
- **Tipificaciones (30 días después):** "Seguimiento acuerdo" → 75 % pagó. "En negociación con voluntad"
  → 22,5 % acuerdo y 23 % pago. "Renuente" → 2,3 % acuerdo. "Mensaje con tercero" → 2,2 %.
  "Envío notificación" (WhatsApp) → 73 % pagó (son clientes que ya pagan).
- **Hora:** contactos por 1.000 marcaciones del predictivo: 63 a las 7, 43 a las 8, 30 a las 9, 21 a las
  10, ~20 hasta la 1 p. m. y 8–9 después de las 4 p. m. (ESP-QNT; MORAS-ALTAS igual). Doble vía: contestan
  (escuchan o marcan) 62 % a las 9 a. m., 61 % a las 11, 6 % a las 2 p. m. Sábado un poco peor que entre semana (6,7 vs
  8,7 contactos por cada 100 gestiones del marcador).

### 3.B Flujos

Los pasos van en el orden en que corren. "Ramas" usa las 4 cajas; "Listo" = ya habló con un asesor y
sigue la tabla de tipificaciones (sección 6).

#### MAN · RECA-VENC — cuota de diciembre vencida sin pagar (170)
Por qué este orden: es el segmento con más contacto (66,5 %) y con plata ya vencida. El asesor primero,
porque "con voluntad" convierte 22–23 %. El SMS va después para el que no contestó.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-RECA-VENC-MAN-1 | Manual (asesor) | 8:00–11:00 | Mejor | — (≤ 80 por asesor) | 170 | Contestó → Listo · No contestó / Máquina → 2 · Número malo → 2 |
| 2 | MANT-RECA-VENC-IVR2V-2 | Doble vía | 11:30 | Tel 2/3 (si no hay, el mismo) | 7 · 4 · 5 min | ≤ 170 | Marcó 1 → asesor (Listo) · Escuchó y no marcó → puente al predictivo (CAID-REC 1) + 3 · No contestó / Máquina → 3 · Número malo → 3 |
| 3 | MANT-RECA-VENC-SMS-3 | SMS | 12:30 | Mejor | — | lo que llegue | Sin ramas: al día siguiente el que no pagó entra a CAID-REC paso 1 |

#### MAN · RECA-PROX — cuota por vencer (603; el lunes 28 vencen 447)
Alternativas comparadas: (a) predictivo D-1 a todos, o (b) recordatorio barato y asesor solo si no paga.
Se elige (b): 54,7 % de este grupo ya se contacta solo, inbound y WhatsApp traen más contactos que el
predictivo (390 vs 192), y MANT_DIGITAL paga 99 % sin llamadas.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-RECA-PROX-SMS-1 | SMS | D-2, 8:00 | Mejor | — | 603 | (sin ramas) |
| 2 | MANT-RECA-PROX-IVR-2 | IVR audio informativo | D-1, 9:00 | Mejor | ruedita | 603 − pagaron | Escuchó → nada más hasta D+1 · No contestó / Máquina → 3 · Número malo → 3 |
| 3 | MANT-RECA-PROX-SMS-3 | SMS | D0, 8:00 | Mejor | — | no han pagado | (sin ramas) |
| 4 | MANT-RECA-PROX-PRED-4 | Predictivo | D+1, 7:30 | Mejor | 7 · 4 · 5 min | no pagaron (se junta con CAID-REC si < 1.500) | Habló con asesor → Listo · No contestó → 5 · Máquina → 6 · Número malo → 5 |
| 5 | MANT-RECA-PROX-IVR2V-5 | Doble vía | D+1, 10:30 | Tel 2/3 | 7 · 4 · 5 min | ramas de 4 | Marcó 1 → Listo · Escuchó → puente al predictivo + 7 · No contestó / Máquina / Malo → 7 |
| 6 | MANT-RECA-PROX-PRED-6 | Predictivo por debajo | D+2, 7:30 | Mismo | 1 · 2 · 10 min | máquinas de 4 | Habló → Listo · resto → 7 |
| 7 | MANT-RECA-PROX-MAN-7 | Manual (asesor) | D+3, 8:00 | El que respondió antes | — | cuota ≥ mediana ($308 mil) | Contestó → Listo · No → pasa a CAID-REC |

Cambios por cuenta: **DIGITAL** solo pasos 1 y 3, y el 4 únicamente si no pagó a D+3. **QNT** agrega un
paso manual el mismo D0 a las 10:00 (45 acuerdos por 100 contactos; son 38 clientes).

#### MAN · CAID-REC — caídos ≤ 6 meses (317)
Alternativas: SMS primero → predictivo, o predictivo primero → SMS. Se elige el **predictivo primero**: son
100 % localizados, el 59 % se contacta y la caja "Habló con asesor" llega a 27 % de las marcaciones. Un SMS
primero solo lo abre el 22 % (clic). El SMS queda para los que no contestaron.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-CAID-REC-PRED-1 | Predictivo | 7:30 | Del acuerdo / último contacto | 7 · 4 · 5 min | 317 + RECA-VENC que no pagó (juntos con JUD/SAT CAID si < 1.500, una campaña por operación) | Habló → Listo · No contestó → 2 · Máquina → 4 · Número malo → 2 |
| 2 | MANT-CAID-REC-IVR2V-2 | Doble vía | 10:30 | Tel 2/3 | 7 · 4 · 5 min | ramas de 1 | Marcó 1 → Listo · Escuchó → puente al 4 (mismo teléfono) + SMS 3 · No contestó / Máquina → 3 · Malo → 3 |
| 3 | MANT-CAID-REC-SMS-3 | SMS | 12:00 | Mejor | — | ramas de 2 | (sin ramas) |
| 4 | MANT-CAID-REC-PRED-4 | Predictivo por debajo | Día sig., 7:30 | Mismo de 1 | 1 · 2 · 10 min | máquinas de 1 | Habló → Listo · resto → 5 |
| 5 | MANT-CAID-REC-MAN-5 | Manual | Día sig., 9:00 | El que contestó alguna vez | — | no contactados con cuota ≥ $500 mil | Contestó → Listo · No → Dejar de marcar 3 días y vuelve al paso 1 |

Paso nuevo que falta hoy: **todo acuerdo nuevo de un caído entra a RECA-PROX** (recordatorio D-2/D0). Hoy el
25 % rehace el acuerdo y solo el 3,8 % paga.

#### MAN · CUID-DIA — al día, sin cuota este mes (363)
Solo **MANT-CUID-DIA-SMS-1**, el SMS de D-2 de su próxima cuota (en enero). Sin llamadas: con 25,6 % de
contacto en 60 días y 0,8 % de acuerdo, llamarlo no agrega nada. El día de la cuota entra a RECA-PROX.

#### MAN · RECU-DORM — último pago 2023–24 (1.939) y RECU-VIEJ — 2019–22 (3.548)
Hoy: 0 acuerdos y 0 pagos en 2 meses aunque se les marca. Se cambia a **oferta + canal barato, una vez por
semana (dormidos) o cada 15 días (viejos)**, y el asesor solo con quien responde.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | MANT-RECU-DORM-SMS-1 | SMS con oferta | Lunes 8:00 | Mejor | — | 1.939 (viejos: lunes alternos, 3.548) | (sin ramas; el clic va por el puente al 3) |
| 2 | MANT-RECU-DORM-IVR2V-2 | Doble vía con oferta | Martes 9:00 | Mejor | 7 · 4 · 5 min | ≤ 1.500 por campaña (2 campañas) | Marcó 1 → Listo · Escuchó → 3 · No contestó / Máquina → Dejar de marcar hasta la próxima semana · Malo → tel 2/3 la próxima semana |
| 3 | MANT-RECU-DORM-PRED-3 | Predictivo (puente) | Martes desde las 9:30 | El que respondió | 7 · 4 · 5 min | clic SMS + escuchó | Habló → Listo · resto → Dejar de marcar hasta la próxima semana |

Los 636 dormidos localizados pueden entrar al paso 3 directamente una vez al mes. Decisión de negocio
pendiente (sección 7): si estos 5.487 siguen en Mantenimiento o pasan a Recuperación/Jurídico.

#### MAN · LOCA-NUNC — nunca pagó (543)
Receta Perdidos (sección 4) con IVR mudo al mejor teléfono, puente al predictivo y máquinas al día
siguiente. Código MANT-LOCA-NUNC-MUDO-1… Se junta con los no localizados de otra operación si no llega a
tamaño.

### 3.C Textos (MAN)

SMS (≤ 160 caracteres, sin saldo ni banco; `{{dia}}` y `{{valor_cuota}}` salen del acuerdo):
- RECA-PROX D-2: `QNT: Tu cuota de {{valor_cuota}} vence el {{dia}}. Paga a tiempo y conserva tu acuerdo. Ayuda: (+601) 918 31 31 https://qnt.com.co/wp-content/llamar.html`
- RECA-PROX D0 / RECA-VENC: `QNT: Hoy vence tu cuota. Si ya pagaste, ignora este mensaje. Si necesitas ayuda llama al (+601) 918 31 31 o ingresa a https://qnt.com.co/wp-content/llamar.html`
- CAID-REC: `QNT: Tu acuerdo tiene un pago pendiente. Aun puedes ponerte al dia sin perder tus beneficios. Llama al (+601) 918 31 31 o ingresa a https://qnt.com.co/wp-content/llamar.html`
- RECU-DORM / VIEJ: `QNT: Tenemos una nueva propuesta para retomar tu acuerdo. Conocela en https://qnt.com.co/wp-content/llamar.html o llama al (+601) 918 31 31`

Audio IVR informativo (RECA-PROX D-1): «Hola, te llamamos de QNT para recordarte que mañana vence la cuota de
tu acuerdo. Si ya pagaste, gracias. Si necesitas ayuda, llámanos al 601 918 31 31.»

Doble vía (RECA-VENC, CAID-REC): el de hoy de Mantenimiento (`MENSAJES_DOBLE_VIA["MANTENIMIENTO"]`).
Dormidos: «Hola, te llamamos de QNT. Tenemos una nueva propuesta para que retomes el pago de tu obligación
con beneficios. Para conocerla, marca 1 y te atiende un asesor, o llámanos al 601 918 31 31.»

### 3.D Medición (MAN)

| Segmento | KPI principal | KPI secundario | Hoy (línea base 60 d) | Control |
|---|---|---|---|---|
| RECA-PROX / RECA-VENC | % de cuotas del mes pagadas (plan de pagos) | contacto | 20–28 % de clientes pagan | 10 % sin llamada (sí reciben el SMS D0, por ética de recaudo) |
| CAID-REC | % con acuerdo nuevo **y** primer pago en 30 días | acuerdo | 25 % acuerdo / 3,8 % pago | 10 % |
| CUID-DIA | % que paga su próxima cuota a tiempo | — | — | 10 % sin SMS |
| RECU-DORM / VIEJ | acuerdos y pagos por cada 1.000 clientes al mes | clic SMS, Marcó 1 | 0 | 20 % (la tasa es tan baja que con 10 % no se ve nada) |
| LOCA-NUNC | % con contacto efectivo (nuevo localizado) | — | 14 % | 10 % |

El control se toma por `Contacto__c` (hash fijo, como `control_pct` de la ruedita) y se compara a las 4
semanas.

---

## 4. JURÍDICO (JUR) — completo

### 4.A Segmentos y qué ha funcionado

21.042 clientes: QNT_JUD 19.299 (saldo mediano $25 M, 98 % judicializado) y QNT_PERSONA_JURIDICA 1.743
(empresas, saldo mediano $5,9 M). 13.522 están en etapa RIESGO y 2.282 con proceso VIGENTE.

| Segmento | QNT_JUD | PERSONA_JUR. | Total | % marcados pred. | Asesor por marcación | Contactados 60 d | Con acuerdo 60 d |
|---|---|---|---|---|---|---|---|
| CAID-REC caído ≤ 6 meses | 104 | 6 | 110 | 100 % | 29,9 % | 61,8 % | 28,2 % |
| RECA-PROX cuota próxima | 13 | 0 | 13 | 100 % | 25,5 % | 100 % | 100 % |
| CUID-DIA al día | 6 | 1 | 7 | 100 % | 29,0 % | 100 % | 100 % |
| VENT-MES contacto este mes, sin acuerdo | 207 | 8 | 215 | 100 % | 40,6 % | 100 % | 0,5 % |
| VENT-CAL contacto este mes, renuente | 358 | 0 | 358 | 100 % | 49,3 % | 100 % | 0 % |
| CONT-LOC localizado sin contacto este mes | 2.557 | 72 | 2.629 | 100 % | 34,1 % | 28,9 % | 0 % |
| PERD-REC 6–12 meses | 1.544 | 43 | 1.587 | 100 % | 29,1 % | (ver 4.A.2) | |
| PERD-ANT 12–24 meses | 2.864 | 74 | 2.938 | 96 % | 26,8 % | | |
| PERD-HIS > 24 meses | 5.959 | 204 | 6.163 | 95 % | 26,0 % | | |
| LOCA-NOLOC no localizado | 4.328 | 974 | 5.302 | 99 % | 23,0 % | | |
| Fuera: etapa judicial cerrada (CONCURSAL, INEFICAZ, TERMINADO…) | 1.247 | 356 | 1.603 | | | | |
| Fuera: paz y salvo / ya pagó / sin dato | 112 | 5 | 117 | | | | |
| **Total** | 19.299 | 1.743 | **21.042** | | | | |

**4.A.2 Recuperación (estado al 31/10 → contacto 01/11–16/12):**

| Estado al 31/10 | Clientes | Contacto | Acuerdo | Pago | 1.er contacto por (top) |
|---|---|---|---|---|---|
| Localizado | 3.980 | 22,8 % | 0,93 % | 0,48 % | — |
| PERD-REC | 1.739 | 4,5 % | 0 % | 0 % | Marcador 72 %, inbound 20 % |
| PERD-ANT | 3.292 | 2,4 % | 0,33 % | 0,15 % | Marcador 70 %, inbound 15 % |
| PERD-HIS | 6.144 | 1,3 % | 0,11 % | 0,03 % | Marcador 61 %, inbound 26 % |
| No localizado | 5.886 | 1,5 % | 0,07 % | 0,02 % | Marcador 55 %, inbound 28 % |

Lo que muestran los números:
- **El problema de Jurídico es el cierre, no el contacto.** 53 de cada 100 contactos de QNT_JUD quedan "en
  negociación con voluntad de pago", pero solo 3,4 terminan en acuerdo, y de "voluntad" a acuerdo en 30
  días va el 6,6 % (en Mantenimiento 22,5 %, en Satélites 20,3 %). El flujo manda la voluntad a un asesor
  con oferta jurídica (licuadora / descuento por terminación del proceso) en menos de 48 h.
- **Renuentes (358):** 0 % acuerdo a 30 días y 19 % se vuelve a contactar solo. Llamarlos más no sirve:
  7 días sin llamada y luego mensaje con la oferta.
- **El IVR que responde vale el doble** (contacto 7,9 % con IVR positivo vs 3,9 % sin). La doble vía a las
  7 a. m. tiene **36 % que contestan** (escuchan o marcan) contra 8–9 % el resto de la mañana: es la mejor hora de toda la
  operación.
- **Hora del predictivo:** contactos por 1.000 marcaciones: 24,9 a las 7, 12,2 a las 8, 11,0 a las 9, 6–8 de
  10 a 12, 4–5 en la tarde, 2,3–2,7 a las 5–6 p. m. Máquinas: 15–20 % hasta las 8 y 43–53 % de 4 a 6 p. m.
- **Sábado:** QNT_JUD igual (3,5 vs 3,7 contactos por 100 gestiones); PERSONA_JURIDICA cae a la mitad (0,8
  vs 1,5).
- **Tipificaciones (30 días):** voluntad → 6,6 % acuerdo, 1,2 % pago; renuente → 0 %; tercero relacionado →
  0,4 %; seguimiento de acuerdo → 15 % acuerdo y 23 % pago; "envío notificación" → 26 % recontacto.

### 4.B Flujos

#### JUR · CAID-REC (110)
Igual que MANT-CAID-REC (pasos 1–5, códigos JUR-CAID-REC-…), con dos cambios: el paso 5 manual lo hace el
asesor jurídico con la oferta de terminación del proceso, y como son solo 110, **el paso 1 va en la misma
campaña predictivo que JUR-VENT-MES** (juntos 325; con CONT-LOC llegan a tamaño).

#### JUR · RECA-PROX (13) y CUID-DIA (7)
Mismos flujos de Mantenimiento (JUR-RECA-PROX-…, JUR-CUID-DIA-SMS-1). Son pocos: los pasos 4 y 6 van en la
campaña de JUR-CAID-REC.

#### JUR · VENT-MES — contacto este mes, sin acuerdo (215)
Por qué manual primero: la voluntad existe (53 %), lo que falta es negociar. Un predictivo reparte la
llamada al asesor que esté libre; el manual la da al asesor que ya habló con el cliente, con la oferta
lista.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | JUR-VENT-MES-MAN-1 | Manual (mismo asesor) | ≤ 48 h desde el contacto, 8:00–11:00 | El del contacto | — (≤ 80 por asesor) | 215 | Contestó → Listo · No contestó / Máquina → 2 · Malo → 3 |
| 2 | JUR-VENT-MES-WA-2 | WhatsApp con la propuesta (o SMS si no hay WhatsApp) | mismo día 12:00 | El del contacto | — | ramas de 1 | (sin ramas: si responde, Listo; si no, 3) |
| 3 | JUR-VENT-MES-PRED-3 | Predictivo | día sig. 7:30 | Mejor, luego tel 2/3 | 7 · 4 · 5 min | junto con CAID-REC | Habló → Listo · No contestó / Máquina → 4 · Malo → Dejar de marcar ese teléfono |
| 4 | JUR-VENT-MES-IVR2V-4 | Doble vía | D+2, 7:30 | Tel 2/3 | 7 · 4 · 5 min | ramas de 3 | Marcó 1 → Listo · Escuchó → puente al 3 + SMS escuchó · resto → pasa a CONT-LOC al mes siguiente |

#### JUR · VENT-CAL — renuentes (358)
Alternativas: (a) seguir con predictivo diario (hoy: 49 % de las marcaciones van al asesor y 0 % de
acuerdo); (b) descanso y mensaje con oferta. Se elige (b).

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | — | Descanso | 7 días sin llamadas | — | — | 358 | — |
| 2 | JUR-VENT-CAL-SMS-2 | SMS con oferta | día 8, 8:00 | Mejor | — | 358 | (clic → puente al 4) |
| 3 | JUR-VENT-CAL-IVR2V-3 | Doble vía con oferta | día 9, 7:30 | Mejor | 7 · 4 · 5 min | 358 | Marcó 1 → Listo · Escuchó → 4 · No contestó / Máquina → Dejar de marcar 15 días · Malo → tel 2/3 en 15 días |
| 4 | JUR-VENT-CAL-PRED-4 | Predictivo (puente) | día 9 desde las 8:00 | El que respondió | 7 · 4 · 5 min | clic + escuchó | Habló → Listo · resto → Dejar de marcar 15 días |

#### JUR · CONT-LOC — localizados sin contacto este mes (2.629)
Predictivo primero porque el teléfono es conocido (34 % de las marcaciones llegan al asesor, la más alta
después de venta). El IVR es para los otros teléfonos.

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | JUR-CONT-LOC-PRED-1 | Predictivo | 7:30 | Último contacto efectivo | 7 · 4 · 5 min | 2.629 (una campaña) | Habló → Listo · No contestó → 2 · Máquina → 4 · Malo → 2 |
| 2 | JUR-CONT-LOC-IVR2V-2 | Doble vía | 10:30 | Tel 2/3 | 7 · 4 · 5 min | ramas de 1 (≤ 1.500; si pasa, dos campañas) | Marcó 1 → Listo · Escuchó → puente al 4 + SMS 3 · No contestó / Máquina → 3 · Malo → 3 |
| 3 | JUR-CONT-LOC-SMS-3 | SMS | 12:00 | Mejor | — | ramas de 2 | (clic → puente al 4) |
| 4 | JUR-CONT-LOC-PRED-4 | Predictivo por debajo | día sig. 7:30 | Mismo de 1 | 1 · 2 · 10 min | máquinas de 1 + clic de 3 | Habló → Listo · resto → Dejar de marcar 7 días (vuelve al paso 1 la semana siguiente) |

#### JUR · PERD-REC / PERD-ANT / PERD-HIS (1.587 / 2.938 / 6.163)
**Receta Perdidos de Omnic con un cambio de hora** (con datos): el paso 4 (máquinas por debajo) pasa de las
17:00 del mismo día a las **7:30 del día siguiente**. A las 5 p. m. el 51 % de las marcaciones son máquina y
salen 2,7 contactos por 1.000; a las 7 a. m. 15 % máquina y 24,9 contactos por 1.000.

| Paso | Código (REC) | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | JUR-PERD-REC-MUDO-1 | IVR mudo | 7:30 | Mejor | ruedita | 1.587 (ANT 2.938, HIS 6.163) | Contestó → 3 · No contestó / Malo → 2 · Máquina → 4 |
| 2 | JUR-PERD-REC-MUDO-2 | IVR mudo | 14:30 | Tel 2/3 | ruedita | ramas de 1 | Contestó → 3 · Máquina → 4 · Malo → Dejar de marcar (sin teléfonos: pasa a LOCA-NOLOC) |
| 3 | JUR-PERD-REC-PRED-3 | Predictivo (puente) | cada 3 min | El que contestó | 7 · 4 · 5 min | contestaron en 1 y 2 | Habló → Listo · No contestó → 5 |
| 4 | JUR-PERD-REC-PRED-4 | Predictivo por debajo | **día sig. 7:30** | Mismo | 1 · 2 · 10 min | máquinas | Habló → Listo · resto → 5 |
| 5 | JUR-PERD-REC-SMS-5 | SMS | día sig. 12:00 | Mejor | — | todos los que no hablaron | (clic → puente al 3 el día que haga clic) |

Frecuencia: REC todos los días hábiles de la semana 1 y luego 2 veces por semana; ANT 2 veces por semana;
**HIS una vez por semana**, solo pasos 1, 3 y 5 (recupera 1,3 % en 6 semanas: el asesor solo con quien
contesta). HIS además recibe **un email al mes** (83 % de QNT_JUD tiene email; ver supuestos).

#### JUR · LOCA-NOLOC — no localizados (5.302)
Receta Perdidos (pasos 1, 2, 3, 5) con IVR mudo, 1 vez por semana, código JUR-LOCA-NOLOC-…; los teléfonos
que salgan "Número malo" en los dos intentos se marcan en `telefonos_estado` y no se vuelven a usar.
**Cambio para PERSONA_JURIDICA (974 no localizados):** sin sábado, IVR solo de 7:30 a 11:00, **email** a la
empresa (72 % tiene email) y un paso **manual de búsqueda** (JUR-LOCA-NOLOC-MAN-6): el asesor busca el
teléfono de la empresa (RUES / página web) para los de saldo ≥ mediana.

### 4.C Textos (JUR)

- SMS general (el de hoy, `MENSAJES_SMS["JURIDICO"]`): `QNT: Tu obligacion esta en proceso juridico; aun puedes llegar a un acuerdo. Llama al (+601) 918 31 31 o ingresa a https://qnt.com.co/wp-content/llamar.html`
- SMS con oferta (VENT-CAL, PERD): `QNT: Tienes una propuesta para terminar tu proceso con descuento. Conocela en https://qnt.com.co/wp-content/llamar.html o llama al (+601) 918 31 31`
- Doble vía: el de hoy (`MENSAJES_DOBLE_VIA["JURIDICO"]`). Para VENT-CAL: «Hola, te llamamos de QNT. Tienes una
  propuesta para terminar tu proceso jurídico con descuento. Para conocerla marca 1 y te atiende un asesor,
  o llámanos al 601 918 31 31.»
- Email PERSONA_JURIDICA / HIS (asunto: «Propuesta para cerrar su obligación»): texto corto con la línea y el
  link, sin saldo ni número de obligación.
- WhatsApp VENT-MES: la propuesta que el asesor negoció (plantilla aprobada de WhatsApp; ver supuestos).

### 4.D Medición (JUR)

| Segmento | KPI principal | Línea base | Control |
|---|---|---|---|
| VENT-MES | % con acuerdo en 30 días | 6,6 % de "voluntad" → acuerdo | 10 % sigue con el flujo de hoy |
| VENT-CAL | acuerdos por 1.000 renuentes | 0 | 10 % |
| CAID-REC | acuerdo nuevo + primer pago 30 días | 28 % acuerdo | 10 % |
| CONT-LOC | % con contacto en el mes | 22,8 % (localizados en 6,5 semanas) | 10 % |
| PERD-REC/ANT/HIS, NOLOC | recuperados (contacto efectivo) por día hábil, como la tarjeta Recuperados de Flujos | REC 4,5 % · ANT 2,4 % · HIS 1,3 % · NOLOC 1,5 % en 6,5 semanas | **20 %** (tasas bajas) |

---

## 5. EXTERNOS / SATÉLITES (SAT) — completo

### 5.A Segmentos y qué ha funcionado

55.728 clientes en tres agencias (la lista `contacto.OPERADORES_EXTERNOS` tiene 12 nombres, pero hoy solo
estas tres tienen clientes en el intradía). Las tres tienen la misma mezcla de cartera, así que comparar sus
resultados es comparar agencias.

| Segmento | AVALOGIC | CYC | QNT_COBRO | Total | Asesor por marcación | Contactados 60 d | Con acuerdo 60 d |
|---|---|---|---|---|---|---|---|
| CAID-REC | 193 | 118 | 168 | 479 | 29,2 % | 58,5 % | 33,6 % (pago 1,9 %) |
| RECA-PROX / CUID-DIA | 9 / 21 | 2 / 1 | 12 / 11 | 23 / 33 | 21–30 % | 100 % | 100 % |
| VENT-MES | 85 | 73 | 136 | 294 | 40,7 % | 100 % | 0 % |
| VENT-CAL renuentes | 166 | 312 | 314 | 792 | 48,2 % | 100 % | 0 % |
| CONT-LOC | 2.229 | 2.001 | 2.369 | 6.599 | 32,7 % | 25,3 % | 0 % |
| PERD-REC | 2.267 | 2.373 | 2.620 | 7.260 | 29,2 % | (ver 5.A.2) | |
| PERD-ANT | 1.835 | 1.713 | 2.345 | 5.893 | 26,6 % | | |
| PERD-HIS | 3.278 | 3.313 | 4.072 | 10.663 | 23,9 % | | |
| LOCA-NOLOC | 7.321 | 7.458 | 8.804 | 23.583 | 20,3 % | | |
| Fuera (paz y salvo, ya pagó, sin dato) | 42 | 6 | 61 | 109 | | | |
| **Total** | 17.446 | 17.370 | 20.912 | **55.728** | | | |

**5.A.2 Recuperación por cuenta (estado al 31/10 → 01/11–16/12): contacto / acuerdo / pago**

| Estado al 31/10 | AVALOGIC | CYC | QNT_COBRO | Total SAT | 1.er contacto por |
|---|---|---|---|---|---|
| Localizado | 13,4 % / 1,51 % / 0,81 % | 17,1 % / **0,36 %** / **0,08 %** | 17,2 % / 1,86 % / 0,64 % | 16,0 % / 1,28 % / 0,52 % | — |
| PERD-REC | 3,0 % / 0,59 % / 0,13 % | 3,1 % / 0 % / 0 % | 3,9 % / 0,35 % / 0,12 % | 3,3 % | Marcador 60 %, inbound 26 % |
| PERD-ANT | 2,3 % / 0,58 % / 0,29 % | 2,6 % / 0,24 % / 0,06 % | 1,6 % / 0,17 % / 0,09 % | 2,1 % | Marcador 53 %, inbound 36 % |
| PERD-HIS | 1,2 % / 0,42 % / 0,16 % | 0,9 % / 0 % / 0 % | 0,7 % / 0,11 % / 0,05 % | 0,9 % | Marcador 50 %, inbound 33 % |
| No localizado | 1,3 % / 0,45 % / 0,26 % | 0,8 % / 0,03 % / 0,01 % | 0,9 % / 0,21 % / 0,14 % | 1,0 % | **Inbound 46 %**, marcador 38 % |

Lo que muestran los números:
- **IVR primero, con datos:** a los perdidos y no localizados que solo marcó el predictivo (sin IVR) les fue
  2 a 7 veces peor que a los que también pasaron por IVR: NOLOC 0,49 % vs 1,05 %, REC 0,95 % vs 3,78 %, ANT
  0,48 % vs 2,54 %, HIS 0,15 % vs 1,09 %. Puede haber sesgo de selección (no fue un experimento), pero va
  en la misma dirección que "el que escuchó tiene el doble de contacto" (9,9 % vs 3,8 %). Eso confirma la
  receta Perdidos: IVR mudo y puente.
- **No localizados: casi la mitad de los que aparecen llamaron ellos** (inbound 46 %). El SMS con la línea es
  parte del flujo, no un adorno.
- **Teléfonos malos:** "Equivocado" son 21.173 gestiones de Satélites en 2 meses (más de 6.000 clientes solo entre el 16/10 y el 16/11) y el 10,7 %
  de las marcaciones a no localizados sale desconectado. Usar `telefonos_estado` y dejar de marcar
  equivocados/desconectados ahorra líneas.
- **Hora:** contactos por 1.000 marcaciones del predictivo: 13–21 a las 7, ~9 a las 8, 6–8 de 9 a 10, 3–6 de
  11 a 1, 2–4 en la tarde. Máquinas: 16–20 % a las 8 y 38–52 % de 4 a 6 p. m. Doble vía: contestan 14–20 %
  de 8 a 1 y menos de 5 % después de las 4.
- **Sábado sí sirve en Satélites:** AVALOGIC 2,8 vs 2,0 y QNT_COBRO 2,7 vs 2,1 contactos por 100 gestiones
  del marcador (35 % mejor que entre semana); CYC igual (2,2).
- **Tipificaciones (30 días):** voluntad → 20,3 % acuerdo, 5,9 % pago; renuente → 1,8 %; tercero
  relacionado → 1,1 %; seguimiento de acuerdo → 17,8 % acuerdo, 9,6 % pago.
- **Caídos:** 34 % rehace acuerdo, 1,9 % paga. Igual que en Mantenimiento, falta el recaudo pegado al
  acuerdo nuevo.

### 5.B Flujos

Todo flujo de Satélites va **por cuenta**: una campaña por agencia en cada paso (la receta «Todas las
operaciones» ya lo hace con `por_operacion`; las campañas destino del puente ya están en la ruedita: CYC
181606, AVALOGIC 181559, QNT_COBRO 181527). Códigos con la cuenta: `AVALOGIC-PERD-REC-MUDO-1`,
`CYC-…`, `QNT_COBRO-…`.

- **SAT · CAID-REC (479), RECA-PROX (23), CUID-DIA (33):** mismos flujos que Mantenimiento (sección 3.B)
  con códigos por cuenta. Los caídos se juntan con CONT-LOC de su cuenta en el paso 1 para llegar a 1.500.
- **SAT · VENT-MES (294) y VENT-CAL (792):** mismos flujos que Jurídico (4.B), con el texto de Satélites.
- **SAT · CONT-LOC (6.599):** mismo flujo que JUR-CONT-LOC, **una campaña predictivo por cuenta** (2.001–2.369,
  dentro de 1.500–3.000) y **una ola de sábado a las 8:00** (paso 1 repetido) para AVALOGIC y QNT_COBRO.
- **SAT · PERD-REC / ANT / HIS (7.260 / 5.893 / 10.663):** receta Perdidos con las máquinas al día siguiente
  (como JUR-PERD, 4.B), por cuenta. IVR mudo por cuenta: REC 2.267–2.620, ANT 1.713–2.345, HIS
  3.278–4.072 (todas ≤ 10.000). Frecuencia: REC diaria la primera semana y luego 2 por semana; ANT 2 por
  semana; HIS 1 por semana sin predictivo directo (solo el puente).
- **SAT · LOCA-NOLOC (23.583):** IVR mudo 1 vez por semana por cuenta (7.321 / 7.458 / 8.804, ≤ 10.000),
  puente al predictivo de la cuenta, SMS con la línea el mismo día a las 12:00 (por el 46 % que entra por
  inbound) y email mensual. "Número malo" dos veces → `telefonos_estado`, no se vuelve a usar.

Pasos de SAT-PERD-REC (ejemplo con AVALOGIC; las otras cuentas, igual con su código):

| Paso | Código | Canal | Hora | Teléfono | Líneas · reint. · remarcado | Base | Ramas |
|---|---|---|---|---|---|---|---|
| 1 | AVALOGIC-PERD-REC-MUDO-1 | IVR mudo | 7:30 (sáb. 8:00) | Mejor | ruedita | 2.267 | Contestó → 3 · No contestó / Malo → 2 · Máquina → 4 |
| 2 | AVALOGIC-PERD-REC-MUDO-2 | IVR mudo | 14:30 | Tel 2/3 | ruedita | ramas de 1 | Contestó → 3 · Máquina → 4 · Malo → Dejar de marcar ese teléfono |
| 3 | AVALOGIC-PERD-REC-PRED-3 | Predictivo (puente a 181559) | cada 3 min | El que contestó | 7 · 4 · 5 min | contestaron | Habló → Listo · No contestó → 5 |
| 4 | AVALOGIC-PERD-REC-PRED-4 | Predictivo por debajo | día sig. 7:30 | Mismo | 1 · 2 · 10 min | máquinas | Habló → Listo · resto → 5 |
| 5 | AVALOGIC-PERD-REC-SMS-5 | SMS | día sig. 12:00 | Mejor | — | no hablaron | (clic → puente al 3) |

### 5.C Cambios por cuenta (Satélites)

- **AVALOGIC — sin cambios.** Es la que mejor convierte (10,4 acuerdos por 100 contactos, 23 % de los acuerdos
  pagan, $19 M pagados en 2 meses). Su flujo es el general.
- **QNT_COBRO — más recaudo.** Cierra casi como AVALOGIC (8,2 acuerdos por 100 contactos) pero solo paga el
  12 % de sus acuerdos. Cambio: **todo acuerdo nuevo entra a RECA-PROX con un paso manual de bienvenida el
  día siguiente** (QNT_COBRO-RECA-NUEVO-MAN-0: confirmar fecha, valor y medio de pago) y llamada D+1 si no
  paga la cuota inicial.
- **CYC — el contacto no se convierte.** Contacta igual o más que las otras (17,1 % de los localizados) pero
  hace 2,4 acuerdos por 100 contactos, solo 27 % queda con voluntad y en 2 meses **no registró ningún pago**
  ($0). Cambio: (1) sus VENT-MES y "voluntad" van al **manual con un asesor de QNT** (CYC-VENT-MES-MAN-1 con
  asesor QNT) y no al de la agencia; (2) **no subir el volumen de predictivo de CYC** hasta revisar con el
  líder guion, oferta y tipificación (¿registra los acuerdos en Salesforce?); (3) sin ola de sábado (no
  mejora).

### 5.C.1 Textos (SAT)

- SMS (sin «QNT:», como hoy en `MENSAJES_SMS["SATELITES"]`): `Te intentamos contactar por tu obligacion. Comunicate al (+601) 918 31 31 o ingresa a https://qnt.com.co/wp-content/llamar.html`
- SMS con oferta (VENT-CAL, PERD): `Tienes una propuesta para ponerte al dia con descuento. Conocela en https://qnt.com.co/wp-content/llamar.html o llama al (+601) 918 31 31`
- Doble vía: el de hoy (`MENSAJES_DOBLE_VIA["SATELITES"]`).
- SMS a quien escuchó y no marcó: `MENSAJES_SMS_ESCUCHO["SATELITES"]` (sin «QNT:»).

### 5.D Medición (SAT)

Igual que Jurídico (4.D), **separado por cuenta**: cada agencia con su 10 % (20 % en perdidos y no
localizados) de control, para no mezclar el efecto del flujo con el de la agencia. KPI extra para
QNT_COBRO: % de acuerdos nuevos que pagan la cuota inicial (hoy ~12 %). KPI extra para CYC: acuerdos por 100
contactos (hoy 2,4; meta: el nivel de AVALOGIC, 10).

---

## 6. Cada resultado y cada tipificación → siguiente paso — completo

### 6.1 Resultados del marcador (los 14 de `flujos_seguimiento.RESULTADOS`)

Vale para las tres operaciones. "Paso siguiente" es la regla por defecto; cada flujo de las secciones 3–5 la
concreta con su número de paso.

| Resultado (pantalla) | Caja | En un predictivo | En IVR mudo / audio | En doble vía |
|---|---|---|---|---|
| Efectiva Audio 1 (Escuchó el audio) | Contestó | — | Puente al predictivo, mismo teléfono | Puente al predictivo + SMS «escuchó» |
| Contestada sin Procesar (Contestó y colgó) | No contestó | Reintento en el mismo paso (4 reint., 5 min) | Siguiente ola, tel 2/3 | Siguiente ola, tel 2/3 |
| Cola Opcion (Marcó 1) | Contestó | — | — | Cola del asesor → **Listo** (tipificación 6.2) |
| Predictivo - Contesto Agente (Habló con asesor) | Contestó | **Listo**: manda la tipificación del asesor (6.2) | Listo (6.2) | Listo (6.2) |
| Ingreso Cola (Entró a la cola) | Contestó | Listo (6.2); si colgó en cola → predictivo puente | Igual | Igual |
| Envia WhatsApp (Pidió WhatsApp) | Contestó | — | Paso WhatsApp manual el mismo día | Paso WhatsApp manual el mismo día |
| Maquina Contestadora (Buzón / máquina) | Máquina | **Predictivo por debajo al día siguiente 7:30**, mismo teléfono | Igual | Igual |
| Marcado, no contestado (No contestó) | No contestó | Reintentos del paso; al agotarse → tel 2/3 (doble vía o IVR mudo) | Tel 2/3 a las 14:30 | SMS + próxima ola |
| Ocupado | No contestó | Igual que No contestó | Igual | Igual |
| Remarcar | No contestó | Sigue en el paso (EstaQ lo remarca) | Igual | Igual |
| Desconectado (Número malo) | Número malo | Tel 2/3; si no hay más → `telefonos_estado` + segmento LOCA-NOLOC | Igual | Igual |
| No Marcado | (sin caja) | Sigue en el paso; si al cierre no se marcó, entra al día siguiente en el mismo paso | Igual | Igual |
| Pendiente Marcar Telefono 2 | (sin caja) | Sigue en el paso | Igual | Igual |
| Pendiente Marcar Telefono 3 | (sin caja) | Sigue en el paso | Igual | Igual |

Al agotar los pasos del flujo sin contacto, el cliente queda en **«Dejar de marcar»** con el motivo «flujo
completo sin contacto» y vuelve a entrar en la siguiente vuelta de su segmento (diaria, 2/semana o
semanal según la sección del segmento).

### 6.2 Tipificaciones del asesor (las 45 que aparecieron en MAN/JUD/SAT del 16/10 al 16/12)

Columnas de datos: gestiones en 2 meses MAN / JUD / SAT, y «A30 / P30» = % de clientes con acuerdo / pago
en los 30 días siguientes (MAN · JUD · SAT; «—» = menos de 20 casos).

| # | Estado · Resultado · Detalle | Gestiones M/J/S | A30 · P30 | Siguiente paso |
|---|---|---|---|---|
| 1 | No contactado · NO CONTESTA · No aplica | 40.118 / 30.088 / 201.764 | A 2,6·0,2·0,6 · P 1,6·0,1·0,2 | Caja No contestó (6.1) |
| 2 | No contactado · EQUIVOCADO · No aplica | 1.186 / 2.318 / 21.173 | A 1,3·0,1·0,3 | **Dejar de marcar ese teléfono** (`telefonos_estado` = equivocado) → tel 2/3; sin más → LOCA-NOLOC |
| 3 | No contactado · NO CONTACTO · No contesta | 8.552 / 8.992 / 524 | A 1,5·0,2·0,0 | Caja No contestó |
| 4 | Contactado · LOCALIZADO SIN ACUERDO · Renuente | 3.165 / 1.294 / 3.922 | A 2,3·0,0·1,8 | **VENT-CAL:** 7 días sin llamadas → SMS con oferta → doble vía → puente |
| 5 | No contactado · BUZON DE VOZ · No aplica | 131 / 6.094 / 1.566 | A 2,0·0,2·0,8 | Caja Máquina: predictivo por debajo día siguiente 7:30 |
| 6 | Contactado · LOCALIZADO SIN ACUERDO · En negociación: con voluntad de pago | 2.124 / 1.843 / 3.140 | **A 22,5·6,6·20,3 · P 23,1·1,2·5,9** | **VENT-MES: manual ≤ 48 h, mismo asesor, con oferta** → WhatsApp con la propuesta → predictivo. CYC: asesor QNT. JUD: oferta de terminación del proceso |
| 7 | Tercero · MENSAJE CON TERCERO · Tercero relacionado | 1.553 / 643 / 3.266 | A 2,2·0,4·1,1 | SMS al titular el mismo día + doble vía a ese teléfono en otra franja (D+2); el teléfono se conserva |
| 8 | No contactado · NO PERTENECE · No aplica | 535 / 286 / 2.220 | A 1,2·0,0·0,8 | Como #2 (no es del titular) |
| 9 | Tercero · CONTACTO CON TERCERO · Tercero no relacionado | 1.000 / 755 / 1.027 | A 1,6·0,0·0,6 | Como #2: ese teléfono no es del titular → tel 2/3 |
| 10 | Contactado · ACUERDO VIGENTE · Seguimiento acuerdo | 1.925 / 155 / 396 | P **75,0**·23,1·9,6 | **RECA-PROX** de su próxima cuota (SMS D-2, IVR D-1, SMS D0) |
| 11 | No contactado · ENVIADO · Envío notificación | 1.172 / 449 / 515 | P 73,0·0,0·1,0 | No es contacto: sigue su flujo; si responde por WhatsApp → Listo |
| 12 | No contactado · NO CONTACTO · Número errado | 683 / 792 / 10 | A 2,3·1,4·— | Caja Número malo |
| 13 | No contactado · TELÉFONO APAGADO · No aplica | 551 / 4 / 37 | P 17,9·—·0,0 | Caja No contestó, reintento en la otra franja (mañana ↔ 14:30) |
| 14 | No contactado · SERVICIO SUSPENDIDO · No aplica | 48 / 91 / 330 | A —·0,0·0,0 | Caja Número malo |
| 15 | Contactado · TITULAR CUELGA LLAMADA · No aplica | 2 / 105 / 326 | A —·1,5·0,9 | 3 días sin llamadas → SMS con la línea (que él decida) → luego VENT-CAL |
| 16 | Contactado · NUEVO PRODUCTO · Tarjeta de crédito | 312 / 0 / 4 | A 2,9 · P 4,3 (MAN) | Sale de cobranza: aviso a Comercial; **dejar de marcar 30 días** (motivo «nuevo producto») |
| 17 | Contactado · ENCUESTA · Actualización de datos | 46 / 20 / 144 | — | Al flujo de su segmento con el teléfono nuevo como «mejor» |
| 18 | No contactado · ENVIADO · No aplica | 10 / 43 / 107 | — | Como #11 |
| 19 | Contactado · ACUERDO VIGENTE · Acuerdo cumplido | 103 / 11 / 42 | P 63,6 (MAN) | **CUID-DIA** (solo SMS antes de la próxima cuota); si era la última → Fuera (paz y salvo) |
| 20 | No contactado · BLOQUEADO · No aplica | 0 / 59 / 12 | — | Dejar de llamar a ese número 30 días; solo SMS / WhatsApp / email |
| 21 | No contactado · DAÑADO · No aplica | 3 / 2 / 62 | — | Caja Número malo |
| 22 | Contactado · ACUERDO VIGENTE · Actualización de datos | 3 / 0 / 51 | — | RECA-PROX con el dato nuevo |
| 23 | Contactado · INFORMACION CARTERA · Negociación | 12 / 1 / 34 | — | VENT-MES (manual ≤ 48 h) |
| 24 | Contactado · ACUERDO VIGENTE · Acuerdo incumplido | 4 / 6 / 35 | — | **CAID-REC** paso 5 (manual) |
| 25 | Contactado · SEGUIMIENTO ACUERDO VIGENTE · Confirma pago acepta TDC | 13 / 0 / 26 | — | RECA-PROX; verificar el pago a D+2 |
| 26 | Contactado · SEGUIMIENTO ACUERDO VIGENTE · Actualización de datos | 0 / 2 / 36 | — | RECA-PROX con el dato nuevo |
| 27 | Contactado · ACUERDO VIGENTE · Acuerdo nuevo | 14 / 0 / 9 | — | **RECA-PROX** desde la cuota inicial (en QNT_COBRO, con el paso manual de bienvenida) |
| 28 | No contactado · NO CONTACTO · Llamada muda | 0 / 22 / 0 | — | Caja No contestó |
| 29 | No contactado · ENVIADO · Envío oferta landing | 5 / 9 / 7 | — | Como #11; clic en la landing → puente al predictivo |
| 30 | No contactado · NO CONTACTO · Buzón de voz | 1 / 15 / 1 | — | Caja Máquina |
| 31 | Contactado · LOCALIZADO SIN ACUERDO · Actualización de datos | 2 / 3 / 9 | — | VENT-MES con el teléfono nuevo |
| 32 | No contactado · CLIENTE EN REVISIÓN · No aplica | 0 / 6 / 3 | — | **Dejar de marcar** hasta que se resuelva (motivo «en revisión»); lo revisa el líder |
| 33 | No contactado · NO CONTACTO · Fuera de servicio | 7 / 0 / 0 | — | Caja Número malo |
| 34 | No contactado · NO CONTESTA · Número errado | 7 / 0 / 0 | — | Caja Número malo |
| 35 | No contactado · NO CONTESTA · No contesta | 4 / 2 / 0 | — | Caja No contestó |
| 36 | No contactado · NO CONTACTO · Envío WhatsApp | 6 / 0 / 0 | — | Como #11 |
| 37 | Contactado · ACUERDO VIGENTE · Renegociación | 5 / 0 / 0 | — | Manual con supervisor ≤ 48 h → si rehace acuerdo, RECA-PROX |
| 38 | Contactado · NUEVO PRODUCTO · Tarjeta de crédito digital | 1 / 0 / 1 | — | Como #16 |
| 39 | Contactado · SEGUIMIENTO ACUERDO VIGENTE · Confirma pago rechaza TDC | 0 / 0 / 2 | — | RECA-PROX con llamada manual D0 |
| 40 | No contactado · NO CONTACTO · Teléfono ocupado | 1 / 0 / 0 | — | Caja No contestó |
| 41 | No contactado · NO CONTACTO · No aplica | 1 / 0 / 0 | — | Caja No contestó |
| 42 | Contactado · SERVICIO AL CLIENTE · Paz y salvo | 0 / 0 / 1 | — | **Dejar de marcar** (motivo «paz y salvo»), verificar en Salesforce |
| 43 | No contactado · NO PERTENECE · Número errado | 1 / 0 / 0 | — | Como #2 |
| 44 | Contactado · NO CONTESTA · No aplica (mal tipificado) | 0 / 0 / 1 | — | Caja No contestó; avisar al líder (tipificación inconsistente) |
| 45 | Tercero · NO CONTESTA · No aplica (mal tipificado) | 0 / 0 / 1 | — | Caja No contestó; avisar al líder |

Además, lo que no es tipificación pero cambia el flujo:
- **Se creó un acuerdo** (`Acuerdo_Pago__c`) → sale del flujo en que esté y entra a RECA-PROX con su cuota inicial.
- **Pagó** (`Registro_Pago__c`) → Fuera «pagó este mes» hasta el mes siguiente (regla del filtro de cartera).
- **Entró por inbound o WhatsApp** → la tipificación de esa gestión decide igual que en la tabla.
- **Tipificación nueva que no está en la tabla** → caja No contestó si es «No contactado», VENT-MES si es
  «Cliente contactado»; el líder la clasifica en la tabla (ver 8).

---

## 7. SUPUESTOS y qué toca validar

| # | Supuesto que tomé | Quién valida |
|---|---|---|
| S1 | Segmento = estado de **hoy**. Los resultados de 60 días se miden sobre ese mismo grupo; para perdidos y no localizados usé la foto del 31/10 para no medir "hacia atrás". Las comparaciones entre canales (solo predictivo vs predictivo + IVR) **no son un experimento**: puede haber sesgo de selección. | Brayan |
| S2 | Perdidos REC 6–12 m, ANT 12–24 m, HIS > 24 m por la fecha del último contacto (la receta Perdidos dice "por confirmar con rodri"). | rodri |
| S3 | "Contacto" = gestión de Salesforce con Estado «Cliente contactado» (titular). "Habló con asesor" del marcador no cuenta como contacto. | Brayan |
| S4 | El paso "manual" es una lista diaria por asesor (≤ 80 clientes) que sale como tarea del Ciclo o Excel; hoy no existe como canal en Flujos (ver 8). | líderes |
| S5 | La capacidad de asesores alcanza para los pasos manuales: MAN ~170–500/día en diciembre, JUD ~215, SAT ~294 + voluntades. No lo medí contra la nómina. | líderes |
| S6 | Oferta para dormidos/viejos (MAN), renuentes y perdidos: licuadora / Plan Rescate / descuento por terminación del proceso (JUD). El texto dice "propuesta" sin número. | Carolina Bernal / Elizabeth Ramírez (licuadora), jurídico |
| S7 | WhatsApp con plantilla aprobada para enviar la propuesta (VENT-MES). No revisé qué plantillas hay. | Brayan / WhatsApp |
| S8 | Email mensual a HIS y no localizados (72–97 % tienen email); no hay datos de resultado del email por cliente para medir antes. | Brayan |
| S9 | CYC: los $0 de pagos pueden ser de registro (acuerdos/pagos que no se cargan a nombre de la cuenta) y no de gestión. Antes de cambiar su flujo, confirmar con el líder de CYC. | líder Satélites |
| S10 | MANTENIMIENTO_DIGITAL paga sola (99 %): solo SMS. Si su pago es débito automático, ni el SMS hace falta. | líder MAN |
| S11 | Los 5.487 dormidos y viejos de MAN siguen en Mantenimiento; si pasan a Recuperación o Jurídico, toman el flujo de perdidos de esa operación. | jcdelgadillo / líder MAN |
| S12 | Máquinas al día siguiente 7:30 en vez de 17:00: lo dicen los datos de los 2 meses, pero conviene probarlo 2 semanas con un control (mitad 17:00, mitad 7:30). | rodri |
| S13 | Control 10 % (20 % en perdidos/no localizados) por hash fijo de Contacto__c. Con tasas de 1 %, aun 20 % necesita ~4 semanas para ver una mejora de un tercio. | Brayan |
| S14 | Las agencias siguen teniendo sus campañas destino de la ruedita (CYC 181606, AVALOGIC 181559, QNT_COBRO 181527). | Brayan |
| S15 | Los textos van sin saldo, banco ni número de obligación (datos sensibles); `{{valor_cuota}}` y `{{dia}}` en recaudo sí, porque son del acuerdo del cliente. Revisar con jurídico. | jurídico |

---

## 8. Qué haría falta en Omnic para montarlo

Nada de esto se hizo: es la lista para cuando se apruebe.

1. **Recetas nuevas en `flujos_seguimiento.RECETAS`** (hoy solo existe `perdidos`): `recaudo` (RECA-PROX:
   SMS D-2 → IVR D-1 → SMS D0 → predictivo D+1 → doble vía → por debajo → manual), `caidos` (CAID-REC),
   `venta` (VENT-MES), `renuentes` (VENT-CAL), `localizados` (CONT-LOC), `no_localizados`, `cuidado`
   (CUID-DIA, un SMS) y `reactivar` (RECU-DORM/VIEJ, semanal). Con los segmentos de esta propuesta.
2. **Cambio en la receta `perdidos`:** paso 4 a `hora_dia_siguiente` (7:30 del día hábil siguiente) en vez
   de `hora_por_debajo` (17:00), y paso 5 SMS. Nueva hora en la ruedita (`GENERAL_DEFECTO`).
3. **Pasos de varios días:** hoy «Activar» arma solo el día de hoy (`flujos_activar`). Recaudo necesita D-2,
   D-1, D0, D+1 respecto a la fecha de la cuota de cada cliente → un campo `dia_relativo` por paso y
   activación diaria del flujo.
4. **Canales nuevos en `CANALES`:** «Manual» (lista por asesor como tarea del Ciclo/Excel, sin campaña) y
   «WhatsApp» (plantilla). Códigos MAN y WA en `CODIGO_CANAL`.
5. **Ramas por tipificación** además de las cajas del marcador: `ramas_tipificacion` con la tabla 6.2 (hoy
   las ramas solo leen `Campanas_Marcador.resultado`). La tipificación sale de `Gestion_Oportunidad__c` / la
   regla de `tipificacion_marcador` (la gestión del asesor en esa llamada).
6. **Rama "clic en SMS" → puente:** el puente hoy lee positivos de EstaQ o una consulta. Falta una fuente
   «positivos SMS» (`positivos_sms` ya sabe quién hizo clic) para el paso «clic → puente al predictivo».
7. **"Dejar de marcar N días" con motivo** (descanso de renuentes 7 días, bloqueado 30, nuevo producto 30):
   hoy `parar` es definitivo dentro del flujo. Hace falta una lista de exclusión temporal que lean las cargas.
8. **Ruedita por cuenta:** ya existe `operador:<X>`; agregar por cuenta: ola de sábado sí/no (SAT
   AVALOGIC/QNT_COBRO sí, CYC no, PERSONA_JURIDICA no), horario máximo (PERSONA_JURIDICA 7:30–11:00) y
   "voluntad → asesor QNT" (CYC).
9. **Grupo control:** `control_pct` existe en la ruedita; falta aplicarlo por hash fijo de Contacto__c en
   cada segmento y sacar el KPI del control al lado del flujo (la tarjeta Recuperados ya tiene la forma).
10. **Teléfonos:** que los pasos "mejor" y "tel 2/3" usen `telefonos_estado` (como el Ciclo) y que "Número
    malo" dos veces y "Equivocado / No pertenece / Tercero no relacionado" marquen el teléfono para no volver
    a usarlo.
11. **Mensajes por segmento** (hoy son por flujo y operación): RECA-PROX con `{{valor_cuota}}` y `{{dia}}`;
    hace falta que `sql_con_mensaje` traiga esas columnas del acuerdo.

---

## Anexo — Consultas usadas (todas de solo lectura)

Además de estas, los segmentos usan dos lecturas que ya existen en el repo, sin cambios:
- **Terminator** (`terminator.leer(client, 17/12/2026, 18/12/2026)` = `terminator.sql_clientes()`): campaña/KPI de cada cliente (caídos, recaudo, venta, contacto, localización) y motivo de «fuera».
- **Mantenimiento por plan de pagos:** `terminator.sql_clientes()` filtrado a operadores con «MANT», más el plan de pagos (`MySql.qnt_PlanPagos`, última versión por `ID_PlanPago`, cuotas de diciembre pagadas o no) y el último pago (`Registro_Pago__c`), para los grupos RECA-VENC, RECA-PROX, CAID-REC, CUID-DIA, RECU-DORM, RECU-VIEJ y LOCA-NUNC.

Costo total aproximado: 4,5 GB. Todas pasaron por dry run antes de correr.

### Q0. Universo: clientes de hoy de MAN/JUD/SAT (CTE `u` de todas las consultas; `op` = `ciclo._sql_grupo`)
```sql
u AS (SELECT Contacto__c AS cli, UPPER(TRIM(Operado_Por__c)) AS cuenta, CASE
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'DIGITAL') THEN 'DIGITAL'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'QNT_RBK') THEN 'RBK'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END AS op
  FROM `capable-arbor-209819.Campanas.Campanas_intradia` WHERE CASE
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'DIGITAL') THEN 'DIGITAL'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'QNT_RBK') THEN 'RBK'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END IN ('MANTENIMIENTO','JURIDICO','SATELITES')
  QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1)
```

### Q1. Foto de hoy por cliente (saldo, localizado, etapa, acuerdo, hora recomendada) — tablas de segmentos 3.A, 4.A, 5.A; 0,11 GB
```sql
-- Foto de hoy (intradía) de MAN, JUD y SATÉLITES: una fila por cliente
SELECT Contacto__c AS cli, UPPER(TRIM(Operado_Por__c)) AS cuenta, CASE
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'DIGITAL') THEN 'DIGITAL'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'QNT_RBK') THEN 'RBK'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END AS op,
  UPPER(TRIM(IFNULL(CAST(Entidad_principal AS STRING),''))) AS entidad,
  IFNULL(Saldo_Capital_cliente,0) AS saldo, Dias_Mora AS dias_mora, Altura_mora AS altura_mora,
  localizado_historico AS loc, Estado_Contacto_Inicio_Mes AS loc_inicio_mes,
  DATE(Fecha_Ultimo_contacto) AS f_ult_contacto, DATE(Fecha_Primer_contacto) AS f_primer_contacto,
  UPPER(IFNULL(Estado_Acuerdo_Pago_1,'')) AS est_acuerdo, Etapa_Judicial__c AS etapa_jud, SubEtapa_Judicial__c AS subetapa_jud,
  Judicializado__c AS judicializado, nivel_intencion_pago AS intencion, Hora_Recomendado AS hora_rec, Dia_Recomendado AS dia_rec,
  Num_Barridos_mes AS barridos_mes, Total_Barridos AS barridos_total, Division_Mantenimiento AS division,
  segmentacion_analitica AS seg_analitica, segmento_comercial AS seg_comercial, Etapa_Black AS etapa_black, Mejor_Descuento AS mejor_desc,
  Productos_cliente AS productos, Antiguedad_telefono AS antig_tel, TiempoCastigo__c AS castigo,
  Resultado_Detalle__c_ultima_gestion AS ult_det, Resultado_Principal__c_ultima_gestion AS ult_res
FROM `capable-arbor-209819.Campanas.Campanas_intradia`
WHERE CASE
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'DIGITAL') THEN 'DIGITAL'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('ALVIA_TECH', 'AVALOGIC', 'CYC', 'ESTA_BIEN_GROUP', 'GENNIALS_BPO', 'GENNIALS_BPO_2', 'HELLO BPO', 'HELLO_BPO', 'MAPNOVA', 'QNT_COBRO', 'QNT_COBRO_2', 'SATELITE_1', 'VICBRA') THEN 'SATELITES'
      WHEN STRPOS(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'MANT') > 0 THEN 'MANTENIMIENTO'
      WHEN STARTS_WITH(UPPER(TRIM(IFNULL(Operado_Por__c, ''))), 'QNT_RBK') THEN 'RBK'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) IN ('QNT_JUD', 'QNT_PERSONA_JURIDICA') THEN 'JURIDICO'
      WHEN UPPER(TRIM(IFNULL(Operado_Por__c, ''))) = 'QNT_RECAUDO' THEN 'RECAUDO'
      ELSE 'OTROS' END IN ('MANTENIMIENTO','JURIDICO','SATELITES')
QUALIFY ROW_NUMBER() OVER (PARTITION BY Contacto__c ORDER BY Contacto__c) = 1
```

### Q2. Marcador por cliente y tipo 16/10–16/12 — % marcados, asesor por marcación, máquina, número malo; 0,73 GB
```sql
-- Marcador 16/10–16/12/2026 por cliente y tipo de campaña (DISTINCT: EstaQ repite filas de agente)
WITH u AS (… Q0 …),
m AS (SELECT DISTINCT TRIM(Info1) AS cli, CodCampanna, Tipo, resultado, Telefono1, FechaMod
      FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
      WHERE Fecha BETWEEN '2026-10-16' AND '2026-12-16' AND IFNULL(TRIM(Info1),'')!='')
SELECT m.cli, IFNULL(m.Tipo,'?') AS tipo,
  COUNT(*) AS registros,
  COUNTIF(resultado NOT IN ('No Marcado') AND NOT STARTS_WITH(IFNULL(resultado,''),'Pendiente')) AS marcados,
  COUNTIF(resultado IN ('Efectiva Audio 1','Cola Opcion (Marco 1)','Predictivo - Contesto Agente','Ingreso Cola','Envia WhatsApp')) AS contesto,
  COUNTIF(resultado='Efectiva Audio 1') AS escucho,
  COUNTIF(resultado IN ('Cola Opcion (Marco 1)','Ingreso Cola','Envia WhatsApp')) AS interactuo,
  COUNTIF(resultado='Predictivo - Contesto Agente') AS asesor,
  COUNTIF(resultado IN ('Marcado, no contestado','Ocupado','Contestada sin Procesar','Remarcar')) AS no_contesto,
  COUNTIF(resultado='Maquina Contestadora') AS maquina,
  COUNTIF(resultado='Desconectado') AS malo,
  COUNT(DISTINCT CodCampanna) AS campanas
FROM m JOIN u ON u.cli = m.cli GROUP BY 1,2
```

### Q3. Marcador por cuenta, tipo, día y hora — hallazgo 3 y horas de cada sección; 0,73 GB
```sql
-- Marcador 16/10–16/12/2026 por operación, cuenta, tipo, día de semana y hora (hora = FechaMod)
WITH u AS (… Q0 …),
m AS (SELECT DISTINCT TRIM(Info1) AS cli, CodCampanna, Tipo, resultado, Telefono1, FechaMod
      FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
      WHERE Fecha BETWEEN '2026-10-16' AND '2026-12-16' AND IFNULL(TRIM(Info1),'')!='')
SELECT u.op, u.cuenta, IFNULL(m.Tipo,'?') AS tipo,
  EXTRACT(DAYOFWEEK FROM SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS dow,
  EXTRACT(HOUR FROM SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod)) AS hora,
  COUNTIF(resultado NOT IN ('No Marcado') AND NOT STARTS_WITH(IFNULL(resultado,''),'Pendiente')) AS marcados,
  COUNTIF(resultado IN ('Efectiva Audio 1','Cola Opcion (Marco 1)','Predictivo - Contesto Agente','Ingreso Cola','Envia WhatsApp')) AS contesto,
  COUNTIF(resultado='Predictivo - Contesto Agente') AS asesor,
  COUNTIF(resultado='Maquina Contestadora') AS maquina,
  COUNTIF(resultado='Desconectado') AS malo
FROM m JOIN u ON u.cli = m.cli GROUP BY 1,2,3,4,5
```

### Q4. Resultado por cliente 16/10–16/12: contacto y canal, acuerdo, pago, SMS y clic — columnas «60 d» y cuentas 1.3; 1,83 GB
```sql
-- Resultado por cliente 16/10–16/12/2026: contacto (canal), acuerdo (canal), pago, SMS y clics
WITH u AS (… Q0 …),
g AS (SELECT Contacto__c AS cli, DATETIME(Fecha_Gestion__c,'America/Bogota') AS t, UPPER(TRIM(IFNULL(Canal__c,''))) AS canal,
        UPPER(TRIM(IFNULL(Estado_Contacto__c,''))) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO') AS contactado
      FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
      WHERE Fecha_Gestion__c >= '2026-10-16 05:00:00' AND Fecha_Gestion__c < '2026-12-17 05:00:00' AND NOT IFNULL(IsDeleted,FALSE)),
gc AS (SELECT cli, COUNT(*) AS gestiones, COUNTIF(contactado) AS g_contacto,
        MIN(IF(contactado, t, NULL)) AS f_contacto,
        ARRAY_AGG(IF(contactado, canal, NULL) IGNORE NULLS ORDER BY t LIMIT 1)[SAFE_OFFSET(0)] AS canal_contacto,
        COUNTIF(contactado AND canal='MARCADOR AUTOMATICO') AS c_marcador, COUNTIF(contactado AND canal='LLAMADA OUTBOUND') AS c_manual,
        COUNTIF(contactado AND canal='LLAMADA INBOUND') AS c_inbound, COUNTIF(contactado AND STARTS_WITH(canal,'WHATSAPP')) AS c_whatsapp,
        COUNTIF(canal='LLAMADA OUTBOUND') AS g_manual
      FROM g GROUP BY 1),
a AS (SELECT Contacto__c AS cli, COUNT(*) AS acuerdos, MIN(DATETIME(SAFE_CAST(CreatedDate AS TIMESTAMP),'America/Bogota')) AS f_acuerdo,
        ARRAY_AGG(UPPER(IFNULL(Canal_Acuerdo__c,'')) ORDER BY CreatedDate LIMIT 1)[SAFE_OFFSET(0)] AS canal_acuerdo,
        SUM(IFNULL(SAFE_CAST(Vr_Total_Acuerdo__c AS FLOAT64),0)) AS valor_acuerdo
      FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
      WHERE NOT IFNULL(IsDeleted,FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c,'')),'ANULADO PROPUESTA')
        AND DATETIME(SAFE_CAST(CreatedDate AS TIMESTAMP),'America/Bogota') BETWEEN '2026-10-16' AND '2026-12-16 23:59:59' GROUP BY 1),
p AS (SELECT Contacto__c AS cli, COUNT(*) AS pagos, SUM(v) AS valor_pagado, MIN(f) AS f_pago FROM (
        SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v, Estado__c, IsDeleted
        FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
      WHERE IFNULL(Estado__c,'')!='ANULADO' AND NOT IFNULL(IsDeleted,FALSE) AND v > 0 AND f BETWEEN '2026-10-16' AND '2026-12-16' GROUP BY 1),
s AS (SELECT Contacto__c AS cli, COUNT(*) AS sms, SUM(IFNULL(SAFE_CAST(Clicks AS INT64),0)) AS sms_clics, COUNT(DISTINCT DATE(Done_At)) AS sms_dias
      FROM `capable-arbor-209819.Mensajeria.Omnic_SMS`
      WHERE Done_At >= '2026-10-16' AND Done_At < '2026-12-17' AND IFNULL(Contacto__c,'')!='' GROUP BY 1),
e AS (SELECT Contacto__c AS cli, MAX(IFNULL(SAFE_CAST(Clics AS INT64),0)>0) AS emb_clic, COUNT(DISTINCT fecha_) AS emb_dias FROM (
        SELECT fecha_, Contacto__c, Clics FROM `capable-arbor-209819.Tablas_Mensuales.Embudo_Diario_Sms_Mes_2026_10` WHERE fecha_ >= '2026-10-16'
        UNION ALL SELECT fecha_, Contacto__c, Clics FROM `capable-arbor-209819.Tablas_Mensuales.Embudo_Diario_Sms_Mes_2026_11`
        UNION ALL SELECT fecha_, Contacto__c, Clics FROM `capable-arbor-209819.Mensajeria.Embudo_Diario_Sms_Mes` WHERE fecha_ <= '2026-12-16')
      GROUP BY 1)
SELECT u.cli, u.op, u.cuenta, gc.* EXCEPT(cli), a.* EXCEPT(cli), p.* EXCEPT(cli), s.* EXCEPT(cli), e.* EXCEPT(cli)
FROM u LEFT JOIN gc USING(cli) LEFT JOIN a USING(cli) LEFT JOIN p USING(cli) LEFT JOIN s USING(cli) LEFT JOIN e USING(cli)
```

### Q5. Tipificaciones 16/10–16/11 y qué pasó en 30 días (A30/P30) — tabla 6.2; 0,24 GB
```sql
-- Tipificaciones 16/10–16/11/2026 (para ver 30 días después): qué pasó con el cliente después de cada una
WITH u AS (… Q0 …),
g AS (SELECT Contacto__c AS cli, DATETIME(Fecha_Gestion__c,'America/Bogota') AS t, UPPER(TRIM(IFNULL(Canal__c,''))) AS canal,
        UPPER(TRIM(IFNULL(Estado_Contacto__c,''))) AS estado, UPPER(TRIM(IFNULL(Resultado_Principal__c,''))) AS res,
        UPPER(TRIM(IFNULL(Resultado_Detalle__c,''))) AS det
      FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
      WHERE Fecha_Gestion__c >= '2026-10-16 05:00:00' AND Fecha_Gestion__c < '2026-11-17 05:00:00' AND NOT IFNULL(IsDeleted,FALSE)),
-- la última tipificación de cada cliente por día
gd AS (SELECT * FROM g QUALIFY ROW_NUMBER() OVER (PARTITION BY cli, DATE(t) ORDER BY t DESC) = 1),
a AS (SELECT Contacto__c AS cli, DATETIME(SAFE_CAST(CreatedDate AS TIMESTAMP),'America/Bogota') AS t
      FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
      WHERE NOT IFNULL(IsDeleted,FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c,'')),'ANULADO PROPUESTA')
        AND CreatedDate >= '2026-10-15'),
p AS (SELECT Contacto__c AS cli, f FROM (
        SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v, Estado__c, IsDeleted
        FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
      WHERE IFNULL(Estado__c,'')!='ANULADO' AND NOT IFNULL(IsDeleted,FALSE) AND v > 0 AND f >= '2026-10-16'),
x AS (SELECT u.op, gd.*,
        EXISTS(SELECT 1 FROM a WHERE a.cli=gd.cli AND a.t BETWEEN DATETIME_SUB(gd.t, INTERVAL 10 MINUTE) AND DATETIME_ADD(gd.t, INTERVAL 30 DAY)) AS acu30,
        EXISTS(SELECT 1 FROM p WHERE p.cli=gd.cli AND p.f BETWEEN DATE(gd.t) AND DATE_ADD(DATE(gd.t), INTERVAL 30 DAY)) AS pago30,
        EXISTS(SELECT 1 FROM g g2 WHERE g2.cli=gd.cli AND g2.t > DATETIME_ADD(gd.t, INTERVAL 1 HOUR) AND g2.t <= DATETIME_ADD(gd.t, INTERVAL 30 DAY)
               AND g2.estado IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO')) AS recontacto30
      FROM gd JOIN u ON u.cli=gd.cli)
SELECT op, estado, res, det, COUNT(*) AS gestiones_dia, COUNT(DISTINCT cli) AS clientes,
  ROUND(100*AVG(IF(acu30,1,0)),1) AS pct_acuerdo30, ROUND(100*AVG(IF(pago30,1,0)),1) AS pct_pago30, ROUND(100*AVG(IF(recontacto30,1,0)),1) AS pct_recontacto30,
  ROUND(100*COUNTIF(canal='MARCADOR AUTOMATICO')/COUNT(*)) AS pct_marcador, ROUND(100*COUNTIF(canal='LLAMADA OUTBOUND')/COUNT(*)) AS pct_manual,
  ROUND(100*COUNTIF(canal='LLAMADA INBOUND')/COUNT(*)) AS pct_inbound, ROUND(100*COUNTIF(STARTS_WITH(canal,'WHATSAPP'))/COUNT(*)) AS pct_wa
FROM x GROUP BY 1,2,3,4 HAVING gestiones_dia >= 20 ORDER BY op, gestiones_dia DESC
```

### Q6. Catálogo completo de tipificaciones 16/10–16/12 por operación — tabla 6.2; 0,07 GB
```sql
-- Catálogo completo de tipificaciones 16/10–16/12/2026 de clientes MAN/JUD/SAT (todas las gestiones)
WITH u AS (… Q0 …)
SELECT UPPER(TRIM(IFNULL(Estado_Contacto__c,''))) AS estado, UPPER(TRIM(IFNULL(Resultado_Principal__c,''))) AS res,
  UPPER(TRIM(IFNULL(Resultado_Detalle__c,''))) AS det,
  COUNTIF(u.op='MANTENIMIENTO') AS man, COUNTIF(u.op='JURIDICO') AS jud, COUNTIF(u.op='SATELITES') AS sat, COUNT(*) AS total
FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` g JOIN u ON u.cli = g.Contacto__c
WHERE Fecha_Gestion__c >= '2026-10-16 05:00:00' AND Fecha_Gestion__c < '2026-12-17 05:00:00' AND NOT IFNULL(IsDeleted,FALSE)
GROUP BY 1,2,3 ORDER BY total DESC
```

### Q7. Estado al 31/10 (foto de cierre) y qué pasó 01/11–16/12 por canal — recuperación 4.A.2, 5.A.2 y hallazgos 1, 2, 4, 6; ~2 GB
```sql
-- Estado al 31/10/2026 (foto de cierre) y qué pasó 01/11–16/12 con cada cliente de MAN/JUD/SAT de hoy
WITH u AS (… Q0 …),
f AS (SELECT Contacto__c AS cli, ANY_VALUE(localizado_historico) AS loc_oct, ANY_VALUE(DATE(Fecha_Ultimo_contacto)) AS fuc_oct,
        ANY_VALUE(UPPER(IFNULL(Estado_Acuerdo_Pago_1,''))) AS est_oct
      FROM `capable-arbor-209819.Tablas_Mensuales.Campanas_intradia_2026_10_BkOct31` GROUP BY 1),
m AS (SELECT TRIM(Info1) AS cli,
        COUNTIF(Tipo='Predictivo' AND resultado!='No Marcado' AND NOT STARTS_WITH(IFNULL(resultado,''),'Pendiente')) AS pred_marc,
        COUNTIF(Tipo='Predictivo' AND resultado='Predictivo - Contesto Agente') AS pred_asesor,
        COUNTIF(Tipo='Audio' AND resultado!='No Marcado' AND NOT STARTS_WITH(IFNULL(resultado,''),'Pendiente')) AS audio_marc,
        COUNTIF(Tipo='Audio' AND resultado='Efectiva Audio 1') AS audio_escucho,
        COUNTIF(Tipo IN ('ColaOpcion','Cola') AND resultado!='No Marcado' AND NOT STARTS_WITH(IFNULL(resultado,''),'Pendiente')) AS v2_marc,
        COUNTIF(Tipo IN ('ColaOpcion','Cola') AND resultado IN ('Cola Opcion (Marco 1)','Ingreso Cola','Envia WhatsApp','Predictivo - Contesto Agente')) AS v2_interactuo,
        MIN(IF(resultado='Predictivo - Contesto Agente', SAFE.PARSE_DATETIME('%Y-%m-%d %H:%M:%S', FechaMod), NULL)) AS f_asesor
      FROM (SELECT DISTINCT Info1, CodCampanna, Tipo, resultado, Telefono1, FechaMod FROM `capable-arbor-209819.SalesForce.Campanas_Marcador`
            WHERE Fecha BETWEEN '2026-11-01' AND '2026-12-16' AND IFNULL(TRIM(Info1),'')!='') GROUP BY 1),
g AS (SELECT Contacto__c AS cli, DATETIME(Fecha_Gestion__c,'America/Bogota') AS t, UPPER(TRIM(IFNULL(Canal__c,''))) AS canal
      FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c`
      WHERE Fecha_Gestion__c >= '2026-11-01 05:00:00' AND Fecha_Gestion__c < '2026-12-17 05:00:00' AND NOT IFNULL(IsDeleted,FALSE)
        AND UPPER(TRIM(IFNULL(Estado_Contacto__c,''))) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO')),
gc AS (SELECT cli, MIN(t) AS f_contacto, ARRAY_AGG(canal ORDER BY t LIMIT 1)[OFFSET(0)] AS canal_contacto,
         ARRAY_AGG(EXTRACT(HOUR FROM t) ORDER BY t LIMIT 1)[OFFSET(0)] AS hora_contacto FROM g GROUP BY 1),
a AS (SELECT Contacto__c AS cli, MIN(DATETIME(SAFE_CAST(CreatedDate AS TIMESTAMP),'America/Bogota')) AS f_acuerdo
      FROM `capable-arbor-209819.Temporal.Omnic_Acuerdos_Ultima`
      WHERE NOT IFNULL(IsDeleted,FALSE) AND NOT STARTS_WITH(UPPER(IFNULL(Estado__c,'')),'ANULADO PROPUESTA') AND CreatedDate >= '2026-11-01' GROUP BY 1),
p AS (SELECT Contacto__c AS cli, MIN(f) AS f_pago, SUM(v) AS pagado FROM (
        SELECT Contacto__c, SAFE_CAST(SUBSTR(Fecha_Pago__c,1,10) AS DATE) AS f, SAFE_CAST(Valor_Pago__c AS FLOAT64) AS v, Estado__c, IsDeleted
        FROM `capable-arbor-209819.SalesForce.Registro_Pago__c`
        QUALIFY ROW_NUMBER() OVER (PARTITION BY Id ORDER BY LastModifiedDate DESC, SystemModstamp DESC) = 1)
      WHERE IFNULL(Estado__c,'')!='ANULADO' AND NOT IFNULL(IsDeleted,FALSE) AND v > 0 AND f BETWEEN '2026-11-01' AND '2026-12-16' GROUP BY 1),
s AS (SELECT Contacto__c AS cli, COUNT(*) AS sms, SUM(IFNULL(SAFE_CAST(Clicks AS INT64),0)) AS clics FROM `capable-arbor-209819.Mensajeria.Omnic_SMS`
      WHERE Done_At >= '2026-11-01' AND Done_At < '2026-12-17' AND IFNULL(Contacto__c,'')!='' GROUP BY 1)
SELECT u.cli, u.op, u.cuenta, f.loc_oct, f.fuc_oct, f.est_oct, m.* EXCEPT(cli), gc.* EXCEPT(cli), a.f_acuerdo, p.f_pago, p.pagado, s.sms, s.clics
FROM u LEFT JOIN f USING(cli) LEFT JOIN m USING(cli) LEFT JOIN gc USING(cli) LEFT JOIN a USING(cli) LEFT JOIN p USING(cli) LEFT JOIN s USING(cli)
```

### Q8. Gestiones por cuenta, canal, día y hora — sábado, horas de contacto e inbound; 0,07 GB
```sql
-- Gestiones 16/10–16/12/2026 por operación, cuenta, canal, día y hora (Colombia): cuántas y cuántas con contacto del titular
WITH u AS (… Q0 …)
SELECT u.op, u.cuenta, UPPER(TRIM(IFNULL(Canal__c,''))) AS canal,
  EXTRACT(DAYOFWEEK FROM DATETIME(Fecha_Gestion__c,'America/Bogota')) AS dow, EXTRACT(HOUR FROM DATETIME(Fecha_Gestion__c,'America/Bogota')) AS hora,
  COUNT(*) AS gestiones, COUNTIF(UPPER(TRIM(IFNULL(Estado_Contacto__c,''))) IN ('CLIENTE CONTACTADO','CLIENTE_CONTACTADO')) AS contactos,
  COUNTIF(UPPER(TRIM(IFNULL(Resultado_Detalle__c,''))) LIKE 'EN NEGOCIACI%') AS voluntad
FROM `capable-arbor-209819.SalesForce.Gestion_Oportunidad__c` g JOIN u ON u.cli = g.Contacto__c
WHERE Fecha_Gestion__c >= '2026-10-16 05:00:00' AND Fecha_Gestion__c < '2026-12-17 05:00:00' AND NOT IFNULL(IsDeleted,FALSE)
GROUP BY 1,2,3,4,5
```

### Q9. Clientes con email y etapa judicial por cuenta — 4.A y supuestos; 0,03 GB
```sql
-- Cuántos clientes tienen email y en qué etapa judicial están (solo conteos)
WITH u AS (… Q0 …)
SELECT u.op, u.cuenta, COUNT(*) AS clientes,
  COUNTIF(REGEXP_CONTAINS(IFNULL(i.email_1,''), r'@')) AS con_email,
  COUNTIF(UPPER(IFNULL(i.Etapa_Judicial__c,''))='RIESGO') AS etapa_riesgo,
  COUNTIF(UPPER(IFNULL(i.Etapa_Judicial__c,'')) LIKE 'VIGENTE%') AS etapa_vigente,
  COUNTIF(IFNULL(i.Judicializado__c,FALSE)) AS judicializado
FROM u JOIN `capable-arbor-209819.Campanas.Campanas_intradia` i ON i.Contacto__c = u.cli
GROUP BY 1,2 ORDER BY 1,2
```
