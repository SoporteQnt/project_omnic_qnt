# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Flask + SQLite (Flask-SQLAlchemy) + APScheduler web app «Omnic» (AdminLTE 4 UI, Jinja templates) that schedules and runs contact-center campaigns on **Wolkvox** (Robot) and **EstaQ** (Marcador), sends SMS/email, and reads/writes **Google BigQuery** (project `capable-arbor-209819`). Code, comments, logs and UI are in Spanish — keep new code in the same language and style. `README.md` lists files that no longer exist; trust the tree.

**This file is read on EVERY message of every Claude Code session, so it is only an index: max 25,000 characters, checked by `tests/test_claude_md.py`.** Detail lives in `docs/`: before changing a module, read its doc. A new module gets 1–2 lines here (files, route, doc, rules that must not be broken); validations, history, dates and who asked go in its `docs/*.md`.

| Doc | Covers |
|---|---|
| `docs/marcador.md` | Marcador/EstaQ: Enviar, filtro de cartera, positivos IVR, tipificación, puente en vivo, censo, seguimiento, señuelos, bitácora, Campañas EstaQ, gastos IVR |
| `docs/programaciones.md` | Programaciones: IVR, cada N minutos, General, Horarios, vigía, one PC per programación, orders between PCs, resumen a líderes |
| `docs/sms_email.md` | SMS and Email: programaciones, Raptor, `Omnic_SMS`, gastos, reportes, positivos, email keys and menu, respuestas |
| `docs/performance.md` · `docs/flujos.md` | Performance: contacto, informe del marcador, resumen hora, comité/cumplimiento, acuerdos, recaudo esperado, ritmo · Flujos (recetas, ruedita, Activar, atribución); tables rebuilt by jobs |
| `docs/agentes.md` · `docs/ciclo.md` · `docs/agente_marcador.md` | Agentes · Ciclo, teléfonos, `/bases`, `/terminator`, estratega · agente del marcador and models |
| `docs/inbound.md` · `docs/whatsapp.md` · `docs/licuadora.md` | Inbound · WhatsApp · Licuadora |
| `docs/transcripcion.md` · `docs/robot.md` | Call transcription · Robot greetings and Wolkvox voice flows |
| `docs/usuarios.md` · `docs/plataforma.md` · `docs/equipo.md` · `docs/diseno.md` | Users/permissions · test copy mode, logs, BigQuery consumption, satélites · team details · design |
| `docs/telefonos_intradia.md` · `docs/resumen-telefonos-equivocados.md` | The 5 phones of the intradía · wrong phones in Satélites (research) |

## Running

```bash
pip install -r requirements.txt   # also needs pytz, not listed
python app.py                      # http://localhost:5000 (PORT env var overrides)
```

- `debug=False, use_reloader=False` on purpose (the reloader made two schedulers → every job ran twice). **After editing any `.py`, the process must be restarted by hand** — tell the user.
- BigQuery credentials: `config/google_key.json` or gcloud ADC (`conexion_bigquery.get_bigquery_client()`).
- `config.json` is not in git (Wolkvox/Infobip/EstaQ/email tokens); new copies start from `config.example.json`. Credentials are always read from `config.json` or env vars, never hardcoded.
- Tests (no linter/build): `python -m unittest tests.<módulo> -v`. `tests.test_vueltas_ivr` (~30 s) runs full days of a Marcador programación with the real `app.py` in a temporary copy (empty app.db, no network, scheduler off). Business rules go in pure modules without Flask/DB/network, BigQuery client as a parameter (`wolkvox_filtros.py`, `wolkvox_programaciones.py`, `filtro_cartera.py`, `programaciones_intervalo.py`…), so they can be tested with fakes.
- **Test copy mode** (`modo_prueba.py`: `WOLKVOX_COPIA_PRUEBA=1`, another folder, port ≠ 5000): skips CDR downloads and BigQuery writes, refuses SMS sends, Wolkvox only against server `prueba` / campaign 20213. Any new code that touches Wolkvox, EstaQ, SMS or writes BigQuery must respect `es_copia_prueba`, `motivo_bloqueo_servidor`, `motivo_bloqueo_objetivo`, `AccionBloqueadaEnCopia`. Email programaciones in app.db are NOT blocked. Today the copy blocks every Wolkvox action (issue #27): real Wolkvox tests go from port 5000 against `operacion-interna` / campaign 20213, stopping and clearing it right after. Detail: `docs/plataforma.md`.

## Architecture

- **`backend.py`** — importing it has side effects: creates `app`, SQLite `app.db`, logging to `execution_log.txt` (what `/api/recent_logs` shows; use `backend.log_activity` / `log_task`), loads `config.json` and **starts the global `BackgroundScheduler` (`America/Bogota`)**. Everything imports `app`, `db`, `scheduler` from here.
- **`app.py`** (~19k lines, ~1 MB) — nearly all routes plus scheduler jobs registered at import (ids like `wolkvox_simple_<id>`, `wolkvox_recurrente_<id>`, `ivr_programado_<id>`, `email_programado_<id>`). No blueprints: search it with grep and read only the part you need. When removing/editing a schedule, also remove/replace its job by id.
- **`database.py`** — every model. No migrations: a new column goes in the model AND in the matching `_ensure_*_columns()` dict (`ALTER TABLE ... ADD COLUMN` at startup). `app.db` is the live DB: back it up before schema or data changes.
- **`usuarios.py`** — login, profiles (`admin`; `analitica` and `comercial` = read-only), action log, users shared through `Temporal.Omnic_Usuarios`. **Every new non-GET route is Admin-only by default**; new GET pages that load, send, schedule or configure go in `BLOQUEADAS_LECTORES`; Admin-only buttons are hidden in `templates/layouts/adminlte.html`. Never log request bodies, phones, e-mails or passwords. Detail: `docs/usuarios.md`.
- **`config.json`** — tokens per server, servers, APIs, server × API matrix (edited via `servers.py`, `apis.py`, `server_apis.py`, `general_params.py`). New keys go in `config.example.json` with empty values.
- **`api_runner.py` + `api_handlers/`** — handlers loaded by filename, function named after the HTTP method. "API DEMO" / `DEMO.py` is a system template: never delete it.
- **`services/`** — `sms_service.py`, `email_service.py`, `wolkvox_service.py`, `estaq_api.py`, `raptor_sms.py`, `campaign_engine.py`, `query_validator.py` (column aliases), `excel_campaigns.py`, `transcripcion_llamadas.py`.
- **BigQuery pipelines** — `bigquery.py`, `bigquery_processor.py`, `download_auto.py` / `download_campaign_detail.py` / `download_reports.py` (a copy turns the downloads off with `descargas_wolkvox.activo` = false).

## Rules for every load or send (never break them)

- **Filtro de cartera** (`filtro_cartera.py`) — ALWAYS removed by `Contacto__c` from every base before loading or sending (Marcador, Robot, SMS/Email, automatic campaigns): fallecidos (`Temporal.Omnic_Clientes_Fallecidos`), closed judicial etapas, Mantenimiento with `AsesorConfirmacion` / mora −99, clients with recaudo this month. If it fails, `ErrorFiltroCartera` cancels the load. New base-building queries use `filtro_cartera.sql_no_fallecido`. **New load/send paths must apply it.**
- **Tutelas / lista negra** (`wolkvox_filtros.py`, `Tablas_Reporteria.Telefonos_Tutela`) — if the blacklist can't be loaded (`ErrorTutelas`) the upload is cancelled. Never deliver a phone in tutela or lista negra.
- **Contact window** (`horario_contacto.py`, Ley 2300: Mon–Fri 07–19, Sat 08–15) — every channel waits for the opening and never runs after the close. Omnic's adjustments can only shorten or close a day, never widen it (that needs jurídico).
- **Logs** — new send paths call `registro_logs.registrar_envio` (client counts only). A programación run with nobody to send logs `SIN CLIENTES` (`_registrar_sin_clientes`), a skipped one `NO CORRIÓ`. New run paths of a programación call `_otro_pc_la_corre` before sending or loading; programación actions that must work from another PC go in `programaciones_remoto.RUTAS`. New pages with their own `showToast` call `registrarAvisoPantalla(message, type)` first.
- **Retries** — programaciones: max 2 attempts/day, 10 min apart; a failing recurrente stays `pendiente` with `ultimo_error`. Every exception happens before calling the provider, so a retry never repeats SMS or loads. Datetimes stored naive in Colombia time.
- **Each copy executes only its own app.db programaciones** (they are shown and changed from other PCs through BigQuery and orders, never executed from there: it would duplicate loads/SMS).
- **EstaQ** — ONE session per user: always take `estaq_service.SESION_UNICA`. API (`services/estaq_api.py`): always `?token=` in the URL (the `Authorization` header triggers 429); each `Solati_MarcadorAdd` record is a real dialer task: never retry a POST (only after an HTTP 429). EstaQ ignores a record whose client code (CSV column 1) is already in the campaign: uploads to a campaign with records continue the numbering (`ivr_programaciones.numerar_desde`). Señuelos are appended whenever a campaign is set up with records (`_ivr_con_senuelos`); every channel (SMS, Raptor, EstaQ, email) takes them from config.json `senuelos` (`senuelos.py`, `docs/sms_email.md`). Every Predictivo goes with 4 vueltas and remarcado every 5 min (`revision_predictivos.py`).
- **Wolkvox** — the robot message travels in `customer_last_name`; Wolkvox does not expand a `$variable` inside another variable's value (placeholders + PHP node, `docs/robot.md`).
- **Positivos IVR** (constants in `dashboard_marcador`) — only IVR campaigns (`TIPOS_IVR`): Escuchó = "Efectiva Audio 1"; Interactuó = "Cola Opcion (Marco 1)", "Envia WhatsApp", "Predictivo - Contesto Agente", "Ingreso Cola" inside an IVR. "Contestada sin Procesar" is not positive. % over loaded records of IVR campaigns (`filas_ivr`). Detail: `docs/marcador.md`.

## Data traps (BigQuery)

- ~4.7 TB/day shared by every copy: measure in `region-us.INFORMATION_SCHEMA.JOBS_BY_PROJECT` before optimizing. Reads over ~1 GB only on demand, never on a timer (pages already pause timers ≥ 1 min at night/idle with `static/omnic/pausa-refresco.js`). Detail: `docs/plataforma.md`.
- `Campanas_intradia.Fecha_Ultimo_contacto` / `Fecha_Primer_contacto` hold Colombia time labelled UTC: `DATE(col)`, never `DATE(col, 'America/Bogota')`. `Fecha_Gestion__c` is real UTC.
- Always filter `SalesForce.Acuerdo_Pago__c` by its partition `Fecha_Acuerdo_de_Pago`; pages needing the last version of each acuerdo read `Temporal.Omnic_Acuerdos_Ultima`. Payments from `Registro_Pago__c` (`Recaudo_Mes_Actual` is almost always NULL).
- `MySql.qnt_GestionOportunidad` has no partition: every read scans whole columns.
- SMS embudo (`Mensajeria.Embudo_Diario_Sms_Mes`) has duplicated rows: dedup by client × day. Inbound calls = `QNT_Comercial.inbound_qnt`, one row per `id_llamada`.
- **Comité / Looker "Reporte Gerencial"** is the directors' official figure; Inicio and Cumplimiento replicate it (closed months from `Tablas_Mensuales.reporte_AAAA_MM`). Read the Looker, never edit it. Detail: `docs/performance.md`.
- **Satélites** (December 2026: QNT_COBRO, CyC, AVALOGIC, AyS; QNT_COBRO_2 has no clients; MORACERO* is OTROS, never a satélite) — the list lives in ~9 places that must change together: see `docs/plataforma.md`.

## Modules (detail in each doc)

- **Marcador** (`docs/marcador.md`) — Enviar (`ivr_validacion`: una campaña por operación, excluir ya cargados con alcance, audio con voz `voz_ivr.py` only for tests); Tablero/En vivo (`dashboard_marcador.py`, `resultados_marcador.py`, `tipificacion_marcador.py` ~1.1 GB per read, on demand); Censo and Seguimiento (`seguimiento_procesos.py`, Admin only, agents ~2.4 GB never on a timer); Puente en vivo (`puente_ivr.py`, `puente_ivr_web.py`, `puentes_bq.py`, `/ivr/puente`; each PC runs only its own); Campañas EstaQ (`/ivr/campanas-estaq`), Positivos, Bitácora + `aviso_campanas.py`, Bitácora de tareas (`bitacora_tareas.py`, `/bitacora/tareas`: design + results of every campaign the team uploads; fichas in `Temporal.Omnic_Bitacora_Fichas`), Bitácora en Google Sheets (`bitacora_sheets.py`, job `bitacora_sheets` cada 2 h; todas las campañas del día; never writes the manual columns; only where `bitacora_sheets.activo`, one copy), Remarcar (`remarcar_marcador.py`, ♻ in Campañas EstaQ: reciclar a state via `Solati_MarcadorReciclar`, never 91 whole; re-add only transferidos ≤ 10 s after cartera/tutelas, manual with preview), Canales en vivo (`canales_estaq.py`, `/ivr/canales`: EstaQ channels per minute, alert at `canales_estaq.umbral` 430; background job only where `canales_estaq.activo`, one copy), `gastos_ivr.py`.
- **Programaciones** (`docs/programaciones.md`) — Wolkvox (`ProgramacionCampana`, `wolkvox_programaciones.py`), IVR (`ProgramacionIvr`, `ivr_programaciones.py`), SMS (`ProgramacionSms`, `execute_sms_schedule`), cada N minutos (`programaciones_intervalo.py`, `ClienteEnviadoVuelta`); Centro de control (`centro_control.py`, `/programaciones/centro`: hoy de programaciones + puentes por operación/operador; la operación se deduce, nunca decide cargas), General/Horarios (`historial_programaciones.py`, `vigia_programaciones.py`, `programaciones_dueno.py`, `programaciones_bq.py`, `programaciones_remoto.py`, `horario_bq.py`); `resumen_lideres.py`.
- **Other campaign flows** — `campaigns.py` / `campaign_execution.py`, `auto_campaigns.py` / `auto_campaign_executor.py`. Robot: `saludos_robot.py` (`/saludos-robot`), `wolkvox_flujos.py` (`docs/robot.md`).
- **SMS / Email** (`docs/sms_email.md`) — Infobip control numbers `infobip.numeros_control` (not counted); Raptor (`services/raptor_sms.py`, `sms_raptor.py`); `Mensajeria.Omnic_SMS` (`sms_omnic.py`; never delete or truncate a day); `gastos_sms.py`, `gastos_email.py`, `reportes_sms.py`, `positivos_sms.py`, `dashboard_email.py` (no new columns in `Email_Envios_Temporal` without asking jtortiz), `email_respuestas.py`; email keys in `config.json` `email`; Valoro pages `/plantillas`, `/programaciones`, `/envios`.
- **Inbound** — `inbound.py`, `reportes_inbound.py` (`docs/inbound.md`). **WhatsApp** — `whatsapp_tablero.py`; never show `ges_observacion` (`docs/whatsapp.md`).
- **Performance** (`docs/performance.md`) — `contacto.py` (today from the intradía, past days from gestiones), `informe_marcador.py` (hourly e-mail; HTML under Gmail's ~102 KB), `resumen_hora.py` (only where `resumen_hora.activo`), `cumplimiento.py`, `acuerdos.py`, `acuerdos_ultima.py`, `recaudo_esperado.py`, `ritmo_recaudo.py`, `flujos_seguimiento.py` + `flujos_activar.py` + `flujos_recuperados.py` (`docs/flujos.md`; recetas only build the flow; only «Sí, activar» creates campaigns; «Recuperados» card = perdidos back to contacto efectivo vs `META_DIA`), `estrategias.py` (bump `VERSION_HISTORIA` when its query changes), `intensidad_venta.py` (`/contacto/intensidad`: barridos at the acuerdo from `Contacto_Foto_Diaria`, never month-end barridos of those who closed), `embudo_omnicanal.py`, `mantenimiento_operadores.py`, `segmento_black.py` (rebuilds, not in test copy), `reporte_acuerdos.py` + `consultas/reporte_acuerdos_ayer.sql` (hourly e-mail at :15, 7:15–18:15: 7:15 = yesterday, the rest = today so far, acuerdos by operator, Excel with a real pivot table; cuota inicial 0 → `Vr_Total_Acuerdo__c`; only where `config.json` `reporte_acuerdos.activo`, today only bcrodriguez's PC: keep it off in every other copy), `recaudo_rebancarizacion.py` (7:30 e-mail: membresía Rebancarización + GACS from MySql, last version per ID; only where `recaudo_rebancarizacion.activo`, bcrodriguez's PC), `seguimiento_diario.py` (7:30 Mon–Sat e-mail to jbernal: Gacs/Programa + indicadores vs previous and best month at the same business days left to close, cut = last closed business day; only where `seguimiento_diario.activo`, bcrodriguez's PC).
- **Agentes** — `agentes.py`, `estaq_agentes.py`, `agentes_esperado.py` (`docs/agentes.md`).
- **Ciclo** (`docs/ciclo.md`) — `ciclo.py` + `ciclo_bq.py` (approving never loads to EstaQ), `telefonos_estado.py` (desconectado/equivocado/lista negra never dialed), skills `/bases` and `/terminator`, agent `estratega` (BigQuery read-only, never loads or sends; sizes: predictivo 1,500–3,000, SMS ≤ 30,000, IVR Audio ≤ 10,000).
- **Agente del marcador** — `agente_marcador.py`, `modelo_contacto.py`, `modelo_telefono.py`, `linea_base.py`; `modo` `simular` by default and always in test copy (`docs/agente_marcador.md`).
- **Licuadora** — `licuadora.py`, `licuadora_bq.py`, `services/bpm_rebanca.py`, `/licuadora`, Admin only; **never publish without the approved column** (Carolina Bernal adjusts, Elizabeth Ramírez approves) (`docs/licuadora.md`).
- **Transcripción** — `services/transcripcion_llamadas.py`, `/transcripcion`: faster-whisper local, never EstaQ's paid sentiment analysis; off by default (`transcripcion.activo`), only one copy may run it (`docs/transcripcion.md`).

## Working notes

- **Design** — tokens in `static/omnic/tokens.css` (`var(--…)`, never hex in templates), charts with `static/omnic/graficas.js`, menu order inside each group Resultados → Descargas → Operación → Ajustes. Responsive: grids `repeat(auto-fit, minmax(min(NNNpx, 100%), 1fr))`, tables inside `.tbl-wrap`; a new scroll box class goes in the «Primera columna fija» list. Detail: `docs/diseno.md`.
- **Google Chat** — `google_chat.py`: webhooks entrantes por espacio en `config.json` `google_chat.espacios` (la URL es secreta, nunca en git); jobs solo con `google_chat.activo` (UNA copia), nunca en copia de prueba, sin reintentos; prueba: `python google_chat.py prueba tmo`. Detalle: `docs/plataforma.md`.
- **`logs/`** (`registro_logs.py`, gitignored) — consola, errores, envios (one block per send), acciones, usuarios. Detail: `docs/plataforma.md`.

## Team workflow

Two developers, each with their own Claude Code: **jcdelgadillo** (`jcdelgadillo-jpg/Python_Qnt-`) and **bcrodriguez** (`bcrodriguez-lab/Python_Qnt-`), same `develop`. This file is the only memory both sessions share: when a team rule changes, change it here (briefly) and push it.

- jcdelgadillo manages and approves all of Omnic; bcrodriguez builds in SMS, email and Campañas IVR/EstaQ and tells jcdelgadillo's session about changes there.
- Every change in its own branch off an up-to-date `develop` (`jc/...`, `brayan/...`), small commits, PR or merge into `develop`, pushed to both remotes. Pull before starting and before pushing. Never force-push `develop`. Old branches: bring over only what is missing, in a new branch.
- No credentials in git (`config.json`, `config/google_key.json`, `app.db` and logs are ignored). Check `git diff --cached` for tokens, passwords or client data before every commit.
- **One production app** with the scheduler (jcdelgadillo's PC, port 5000). Two running apps with active programaciones = duplicate loads/messages.
- **Marcador report e-mail** only from jcdelgadillo's PC (`gmail.activo` true only there, false in every other copy or the directors get it twice), every hour at :20, 8–18, Mon–Sat; tests only to the sender with "(PRUEBA)". Recipients and history: `docs/equipo.md`.
- Develop with the test copy mode and an `app.db` with no active email programaciones. When a pull removes tracked files, back them up first and stop the app (`docs/equipo.md`).
