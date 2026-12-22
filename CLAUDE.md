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
| `docs/performance.md` | Performance: contacto, informe del marcador, resumen hora, comité/cumplimiento, acuerdos, recaudo esperado, ritmo, flujos, tables rebuilt by jobs |
| `docs/agentes.md` · `docs/ciclo.md` · `docs/agente_marcador.md` | Agentes · Ciclo, teléfonos, `/bases`, `/terminator`, estratega · agente del marcador and models |
| `docs/inbound.md` · `docs/whatsapp.md` · `docs/licuadora.md` · `docs/terceros.md` | Inbound · WhatsApp · Licuadora · Repositorio de terceros |
| `docs/transcripcion.md` · `docs/robot.md` | Call transcription · Robot greetings and Wolkvox voice flows |
| `docs/usuarios.md` · `docs/plataforma.md` · `docs/equipo.md` · `docs/diseno.md` | Users/permissions · test copy mode, logs, BigQuery consumption, satélites · team details · design |
| `docs/telefonos_intradia.md` · `docs/resumen-telefonos-equivocados.md` | The 5 phones of the intradía · wrong phones in Satélites (research) |

## Running

```bash
pip install -r requirements.txt   # also needs pytz, not listed
python app.py                      # http://localhost:5000 (PORT env var overrides)
```

- `debug=False, use_reloader=False` on purpose (the reloader made two schedulers → every job ran twice). **After editing any `.py`, the process must be restarted by hand** — tell the user.
- BigQuery credentials (`conexion_bigquery.get_bigquery_client()`): `config/google_usuario.json` (a person's session, temporary; `credenciales_google.py --login` / `--probar`) if it exists, else `config/google_key.json`.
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
- **EstaQ** — ONE session per user: always take `estaq_service.SESION_UNICA`. API (`services/estaq_api.py`): always `?token=` in the URL (the `Authorization` header triggers 429); each `Solati_MarcadorAdd` record is a real dialer task: never retry a POST (only after an HTTP 429). EstaQ ignores a record whose client code (CSV column 1) is already in the campaign: uploads to a campaign with records continue the numbering (`ivr_programaciones.numerar_desde`). Señuelos are appended whenever a campaign is set up with records (`_ivr_con_senuelos`). Every Predictivo goes with 4 vueltas and remarcado every 5 min (`revision_predictivos.py`).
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

- **Marcador** (`docs/marcador.md`) — Enviar (`ivr_validacion`: una campaña por operación, excluir ya cargados con alcance, audio con voz `voz_ivr.py` only for tests); Tablero/En vivo (`dashboard_marcador.py`, `resultados_marcador.py`, `tipificacion_marcador.py` ~1.1 GB per read, on demand); Censo and Seguimiento (`seguimiento_procesos.py`, Admin only, agents ~2.4 GB never on a timer); Puente en vivo (`puente_ivr.py`, `puente_ivr_web.py`, `puentes_bq.py`, `/ivr/puente`; each PC runs only its own); Campañas EstaQ (`/ivr/campanas-estaq`), Positivos, Bitácora + `aviso_campanas.py`, `gastos_ivr.py`.
- **Programaciones** (`docs/programaciones.md`) — Wolkvox (`ProgramacionCampana`, `wolkvox_programaciones.py`), IVR (`ProgramacionIvr`, `ivr_programaciones.py`), SMS (`ProgramacionSms`, `execute_sms_schedule`), cada N minutos (`programaciones_intervalo.py`, `ClienteEnviadoVuelta`); General/Horarios (`historial_programaciones.py`, `vigia_programaciones.py`, `programaciones_dueno.py`, `programaciones_bq.py`, `programaciones_remoto.py`, `horario_bq.py`); `resumen_lideres.py`.
- **Other campaign flows** — `campaigns.py` / `campaign_execution.py`, `auto_campaigns.py` / `auto_campaign_executor.py`. Robot: `saludos_robot.py` (`/saludos-robot`), `wolkvox_flujos.py` (`docs/robot.md`).
- **SMS / Email** (`docs/sms_email.md`) — Infobip control numbers `infobip.numeros_control` (not counted); Raptor (`services/raptor_sms.py`, `sms_raptor.py`); `Mensajeria.Omnic_SMS` (`sms_omnic.py`; never delete or truncate a day); `gastos_sms.py`, `gastos_email.py`, `reportes_sms.py`, `positivos_sms.py`, `dashboard_email.py` (no new columns in `Email_Envios_Temporal` without asking jtortiz), `email_respuestas.py`; email keys in `config.json` `email`; Valoro pages `/plantillas`, `/programaciones`, `/envios`.
- **Parrilla de mensajería** (`parrilla_omnic.py` pure + `parrilla_bq.py` + `parrilla_web.py`, `static/omnic/parrilla.*`, `templates/mensajeria/`; jcdelgadillo 18/12/2026) — SMS › Parrilla de hoy / Subir apoyo (`apoyos_comercial.py`: estrategia de `/bases` + mensaje → consolidado → every apoyo arrives `por_aprobar`; only Admin approves) / Bitácora (+ En vivo) / Resultados por campaña; SMS menu = 10 entries with tabs (`templates/mensajeria/_pestanas.html`). Lines, bases and what went out in BigQuery `Mensajeria.Omnic_Parrilla` + `_Base` + `_Bitacora` (a loaded line leaves «Por cargar» and moves to the Bitácora) (append-only versions, latest wins; `_Prueba` in test copy), written by Omnic and by the skill `/mensajeria` (`subir_omnic.py`). «Revisar y cargar» (Admin + `mensajeria.cargadores`; approved apoyos also Comercial; only `estado = activa`) sends through the Infobip API (COCOM) or Raptor with filtro de cartera, tutelas, bank exclusions, «ya recibió hoy» and contact window; fills `[Operador]`/`[link]` from the line. Results by CTA (PBX/WS/PAG/LAND = suffix of the ID) vs the line's control group. Detail: `docs/sms_email.md`.
- **Inbound** — `inbound.py`, `reportes_inbound.py` (`docs/inbound.md`). **WhatsApp** — `whatsapp_tablero.py`; never show `ges_observacion` (`docs/whatsapp.md`).
- **Performance** (`docs/performance.md`) — `contacto.py` (today = the intradía PLUS the Salesforce contactados it does not have yet, past days from gestiones; Diario's «Metas de contacto por operación» = best month of the year 75/25, `cuadro_metas_contacto`), `informe_marcador.py` (hourly e-mail; HTML under Gmail's ~102 KB), `resumen_hora.py` (only where `resumen_hora.activo`), `cumplimiento.py`, `acuerdos.py`, `acuerdos_ultima.py`, `recaudo_esperado.py`, `ritmo_recaudo.py`, `flujos_seguimiento.py` + `flujos_activar.py` (recetas only build the flow; only «Sí, activar» creates campaigns), `estrategias.py` (bump `VERSION_HISTORIA` when its query changes), `embudo_omnicanal.py`, `mantenimiento_operadores.py`, `segmento_black.py` (rebuilds, not in test copy).
- **Agentes** — `agentes.py`, `estaq_agentes.py`, `agentes_esperado.py` (`docs/agentes.md`).
- **Ciclo** (`docs/ciclo.md`) — `ciclo.py` + `ciclo_bq.py` (approving never loads to EstaQ), `telefonos_estado.py` (desconectado/equivocado/lista negra never dialed), skills `/bases` and `/terminator`, agent `estratega` (BigQuery read-only, never loads or sends; sizes: predictivo 1,500–3,000, SMS ≤ 30,000, IVR Audio ≤ 10,000).
- **Agente del marcador** — `agente_marcador.py`, `modelo_contacto.py`, `modelo_telefono.py`, `linea_base.py`; `modo` `simular` by default and always in test copy (`docs/agente_marcador.md`).
- **Licuadora** — `licuadora.py`, `licuadora_bq.py`, `services/bpm_rebanca.py`, `/licuadora`, Admin only; **never publish without the approved column** (Carolina Bernal adjusts, Elizabeth Ramírez approves) (`docs/licuadora.md`).
- **Transcripción** — `services/transcripcion_llamadas.py`, `/transcripcion`: faster-whisper local, never EstaQ's paid sentiment analysis; off by default (`transcripcion.activo`), only one copy may run it (`docs/transcripcion.md`).
- **Repositorio de terceros** — `terceros_bq.py`, `terceros_carga.py`, dataset `Terceros`: **append-only forever, never DELETE/TRUNCATE/replace or expire** (`docs/terceros.md`).
- **`interacciones_temporal.py`** — `Temporal.Interacciones_2026_Omnic` replaces IT's broken `Interacciones_2026` (job Mon–Sat 7/10/13/16/19 h, ~31 GB, not in test copy); remove when IT fixes theirs (`docs/performance.md`).

## Working notes

- **Data freshness needs jcdelgadillo's approval (04/12/2026).** Any change that makes data arrive later or refresh less often (a slower source table, longer caches/TTLs, fewer or later jobs) must be approved by jcdelgadillo BEFORE merging; say in the PR/commit how freshness changes.
- **Design** — tokens in `static/omnic/tokens.css` (`var(--…)`, never hex in templates), charts with `static/omnic/graficas.js`, menu order inside each group Resultados → Descargas → Operación → Ajustes. Responsive: grids `repeat(auto-fit, minmax(min(NNNpx, 100%), 1fr))`, tables inside `.tbl-wrap`; a new scroll box class goes in the «Primera columna fija» list. Detail: `docs/diseno.md`.
- **`logs/`** (`registro_logs.py`, gitignored) — consola, errores, envios (one block per send), acciones, usuarios. Detail: `docs/plataforma.md`.

## Team workflow

Two developers, each with their own Claude Code: **jcdelgadillo** (`jcdelgadillo-jpg/Python_Qnt-`) and **bcrodriguez** (`bcrodriguez-lab/Python_Qnt-`), same `develop`. This file is the only memory both sessions share: when a team rule changes, change it here (briefly) and push it.

- jcdelgadillo manages and approves all of Omnic; bcrodriguez builds in SMS, email and Campañas IVR/EstaQ and tells jcdelgadillo's session about changes there.
- Every change in its own branch off an up-to-date `develop` (`jc/...`, `brayan/...`), small commits, PR or merge into `develop`, pushed to both remotes. Pull before starting and before pushing. Never force-push `develop`. Old branches: bring over only what is missing, in a new branch.
- No credentials in git (`config.json`, `config/google_key.json`, `app.db` and logs are ignored). Check `git diff --cached` for tokens, passwords or client data before every commit.
- **One production app** with the scheduler (jcdelgadillo's PC, port 5000). Two running apps with active programaciones = duplicate loads/messages.
- **Marcador report e-mail** only from jcdelgadillo's PC (`gmail.activo` true only there, false in every other copy or the directors get it twice), every hour at :20, 8–18, Mon–Sat; tests only to the sender with "(PRUEBA)". Recipients and history: `docs/equipo.md`.
- Develop with the test copy mode and an `app.db` with no active email programaciones. When a pull removes tracked files, back them up first and stop the app (`docs/equipo.md`).
