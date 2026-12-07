# Flujos generales por tipo de cliente (rodri 06/12/2026, primer día lunes 07/12/2026)

Un flujo por tipo de cliente para todas las operaciones a la vez. Prioridad: caídos → contacto → perdidos recientes (≤ 12 meses, 2 líneas) / antiguos (1 línea) → no localizados. Los renuentes no se llaman.
Las consultas `1`–`5` (7:00) comparten el bloque `base`, que pone a cada cliente en UN solo flujo. Las `6`–`11` son los cortes (11:00, 14:00, 14:30, 17:00) y leen los resultados de hoy en `SalesForce.Campanas_Marcador` por el código del nombre de la campaña (CAID-PRED-1, PERD-REC-MUDO-1…). `0-conteo-reparto.sql` es solo para validar.

- Predictivos: «Una campaña por operación» (`{OP}` en el nombre).
- IVR mudo: una sola campaña (no tiene skill); el Puente en vivo reparte a quien contesta a `{OP}-PUENTE-PRED`.
- `flujos-omnic.json`: los 5 flujos para Performance › Flujos (`POST /api/flujos`, uno por objeto, en ese orden), con la consulta de cada paso.

**Sin probar en BigQuery** cuando se subieron: validarlas antes de cargar. El paso a paso del día está en `docs/contexto-recaudo/prompts/flujos-generales/prompt-montar-flujos-generales-07dic.md` (rama `brayan/contexto-compartido`).
