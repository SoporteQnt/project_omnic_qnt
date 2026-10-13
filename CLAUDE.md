# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Flask + SQLite (Flask-SQLAlchemy) + APScheduler web app (AdminLTE 4 UI, Jinja templates) that schedules and runs contact-center campaigns on **Wolkvox**, sends SMS/email, and reads/writes **Google BigQuery** (project `capable-arbor-209819`). Code, comments, logs and UI are in Spanish — keep new code in the same language and style. `README.md` has a long per-module/per-route reference, but it lists some files that no longer exist (e.g. `bigquery_cdr_processor.py`, `bigquery_upload.py`, `models.py`); trust the tree over the README.

## Running

```bash
pip install -r requirements.txt   # also needs pytz, not listed
python app.py                      # http://localhost:5000 (PORT env var overrides)
```

- The app runs with `debug=False, use_reloader=False` on purpose: the reloader spawned two processes → two schedulers → every job ran twice. **After editing any `.py` file, restart the process manually.**
- BigQuery credentials: `config/google_key.json` (service account) or gcloud ADC — see `conexion_bigquery.get_bigquery_client()`.
- `config.json` is not in git (holds Wolkvox/Infobip/email tokens and the `estaq` section). New copies start from `config.example.json` (same structure, empty tokens) and fill the tokens by hand. Scripts must read credentials from `config.json`, never hardcode them.
- There is no test suite, linter or build step. `wolkvox_filtros.py` and `wolkvox_programaciones.py` are deliberately free of Flask/DB/network (BigQuery client passed as a parameter) so they can be exercised with fake objects; keep new business rules there in the same style.

### Test copy mode (`modo_prueba.py`)

`WOLKVOX_COPIA_PRUEBA=1` runs the app as a safe test copy: it must run from a different folder and on a port other than 5000 (checked in `proteger_arranque_copia_prueba`, called at the top of `app.py` *before* `backend` is imported), skips automatic CDR/AMD downloads and BigQuery writes (`Temporal.WolkvoxLog`, campaign sync), and only allows Wolkvox actions against server `prueba` → `wv0016.wolkvox.com`, campaign `20213`. Any new code path that touches Wolkvox or writes to BigQuery must respect these guards (`es_copia_prueba`, `motivo_bloqueo_servidor`, `motivo_bloqueo_objetivo`, `AccionBloqueadaEnCopia`).

**Current state (issue #27, decided not to change `config.json`):** the test server in `config.json` is `{"name": "Prueba", "url": "prueba"}` with a token that wv0016 rejects (403). `prueba` resolves to the non-existent `wvprueba.wolkvox.com`, and the copy mode looks for a server named exactly `prueba` (lowercase), so **the test copy currently blocks every Wolkvox action**. Real tests are done from the normal app on port 5000 against `operacion-interna` / campaign `20213` ("Prueba_api", wv0016), stopping and clearing the campaign right after each load. Loading there also stops/clears finished campaigns (Started, 0 records) of that production server.

## Architecture

- **`backend.py`** — importing it has side effects: creates the Flask `app`, configures SQLite (`app.db`), logging to `execution_log.txt` (with rotation), loads `config.json`, and **starts the global `BackgroundScheduler` (timezone `America/Bogota`)**. It also holds `execute_pending_tasks()`, the periodic orchestrator for `Campaign` rows and `AutoCampaign` schedules. Everything else imports `app`, `db`, `scheduler` from here.
- **`app.py`** (~5k lines) — nearly all HTTP routes plus several scheduler jobs registered at import time (SMS programaciones, scheduled emails, `wolkvox_schedule_scanner` every 60 s, per-programación jobs with ids like `wolkvox_simple_<id>` / `wolkvox_recurrente_<id>`, `email_programado_<id>`). No blueprints. When removing/editing a schedule, also remove/replace its job by id.
- **`database.py`** — all SQLAlchemy models (`Campaign`, `AutoCampaign`, `ProgramacionCampana`, `ProgramacionSms`, logs, etc.). There is no migration tool: new columns are added via the `_ensure_*_columns()` helpers that run `ALTER TABLE ... ADD COLUMN` on startup. Add new columns to both the model and the matching `_ensure_*` dict.
- **`config.json`** — Wolkvox tokens per server, server list, API registry and the server × API matrix; edited through `servers.py`, `apis.py`, `server_apis.py`, `general_params.py`.
- **Campaign flows** (several coexist):
  - `campaigns.py` / `campaign_execution.py` — parametrized campaigns: pull clients from a BigQuery SELECT, push to Wolkvox.
  - `auto_campaigns.py` / `auto_campaign_executor.py` — automatic campaigns with SQL queries and precounts.
  - `ProgramacionCampana` + `wolkvox_programaciones.py` — Wolkvox programaciones with retry rules (max 2 attempts/day, 10 min apart, failures stay `pendiente` with `ultimo_error`). Datetimes stored naive in Colombia time.
  - `wolkvox_filtros.py` — pre-upload filtering: duplicate removal, phone normalization, and the tutelas blacklist (`Tablas_Reporteria.Telefonos_Tutela`); if the blacklist can't be loaded (`ErrorTutelas`) the upload must be cancelled.
  - `services/excel_campaigns.py` — campaign bases uploaded from Excel.
- **`saludos_robot.py`** + `SaludoRobot` (issue #30) — robot greetings managed in the "Saludos robot" tab (`/saludos-robot`) and picked in Terminator (Enviar, Programar, Excel; `ProgramacionCampana.saludo_id`). `Cargue_Wolkvox(saludo=...)` puts the same text in `customer_last_name` for every record, drops records missing the data of a placeholder it uses (`{OFERTA}`→`AcuVrTotalAcuerdo`, `{SALDO}`→`Saldo_Capital_cliente`) and appends `· Saludo <nombre>` to the load name. A used greeting's text is locked (`usos`). The "Pedir ideas a Claude" button only opens `claude.ai/new?q=` (no API key, no client data).
- **`wolkvox_flujos.py`** — reads/edits Wolkvox Studio voice flows (`.rbx`/`.sgp`, Delphi `TPF0` binary streams, text in cp1252) downloaded/imported only from the desktop Manager (`C:\ipdialbox`). Round-trips byte-identical; `Flujo.cambiar_tts`, `cambiar_a_php` (TurboSyntax PHP node), `resumen` (`python wolkvox_flujos.py resumen <archivo>`). Routing point 61174 = copy of 61171: a PHP node sets `$saludo = str_replace(['{OFERTA}','{SALDO}'], [$va_pred_opt12, $va_pred_opt11], $va_pred_apellido_cliente)` and the greeting TTS says `$va_pred_nombre_cliente, $saludo`. The message travels in `customer_last_name` (exact column name; `Cargue_Wolkvox` ignores aliases like `apellido`). Wolkvox does NOT expand a `$variable` written inside another variable's value — use placeholders + the PHP node.
- **`contacto.py`** + `templates/contacto/` — "Performance" menu group (was "Contacto"; ids, routes and endpoints keep the `contacto` name) (Diario, Gráficas, Clientes, Alertas; routes `/contacto/*`, data `/api/contacto/*`, Excel `/api/contacto/excel?tipo=`). One row per client × day (last "Cliente contactado" gestión of the day); the client's first day in the month is `Nuevo_Localizado`/`Contacto_Mes`, the other days `Recontacto_Mes`; `Fecha_Gestion__c` is UTC → converted to America/Bogota. Monthly contact and its comparison with other months at the same business days to close come from `Contactos_Dias_Habiles` (cumulative, compared on the last business day with data because the table lags), as do the contact chart and the current-day card. Ventas = acuerdos (`Fecha_Acuerdo_de_Pago__c_1` in the month, 1 per date, payment irrelevant); cierres = pagos; recaudo = `Recaudo_Dias_Habiles_2`. EXTERNOS also includes ALVIA_TECH, SATELITE_1 and HELLO_BPO; operator lists hold the real spellings. Gráficas also has the funnel by `Estado_Contacto_Inicio_Mes` and "próximos a perderse" (last contact 6 months back). Closed months read `Tablas_Mensuales.Campanas_intradia_AAAA_MM`. Month comparisons use the same business days left to close (Mon–Sat, no Colombian holidays). Daily photos in `Temporal.Contacto_Foto_Diaria` (job `contacto_foto_diaria` 23:55 + catch-up at startup; skipped in test copy mode). Prohibited operators, the EXTERNOS list and alert thresholds are constants at the top of `contacto.py`.
- **`api_runner.py` + `api_handlers/`** — handlers are loaded dynamically by filename and the function named after the HTTP method (`post`, `get`, …) is called. The "API DEMO" entry/`DEMO.py` is a system template and must not be deleted.
- **`services/`** — `sms_service.py`, `email_service.py`/`email_client.py`, `wolkvox_service.py`, `campaign_engine.py`, `query_validator.py` (column alias normalization for BigQuery results).
- **BigQuery pipelines** — `bigquery.py` (campaign results, SELECT helpers, SQLite→BQ sync), `bigquery_processor.py` (CDR/embudo processing), `download_auto.py` / `download_campaign_detail.py` / `download_reports.py` (scheduled CDR/AMD downloads configured in `config.py`).

## Working notes

- `app.db` is the live database; timestamped `app_backup_*.db` copies sit alongside it. Back it up before schema or data changes.
- `execution_log.txt` is what the dashboard's live log (`/api/recent_logs`) reads; use `backend.log_activity` / `log_task` so messages show up there.

## Team workflow (two developers, each with their own Claude Code)

Since 05/10/2026 two people work on this repo: **jcdelgadillo** (repo `jcdelgadillo-jpg/Python_Qnt-`) and **bcrodriguez** (repo `bcrodriguez-lab/Python_Qnt-`). Both repos share the same `develop`, which is the common version. This file is the only memory the two Claude Code sessions share: when a team rule changes, change it here and push it.

- **Ownership.** Wolkvox/Terminator (programaciones, saludos, filtros, tutelas, positivos, tablero robots, gastos Wolkvox, flujos `.rbx`) → jcdelgadillo. SMS, email and Campañas IVR (EstaQ) → bcrodriguez. Before touching the other person's area, ask your user to check with them.
- **Branches.** Every change goes in its own branch off an up-to-date `develop` (e.g. `jc/...`, `brayan/...`), small commits, then a PR or merge into `develop`, pushed to both remotes. Pull `develop` before starting and before pushing. Never force-push `develop`. `respaldo-sms` and other old branches are not merged as-is: bring over only what is missing, in a new branch.
- **No credentials in git.** `config.json` (Wolkvox/Infobip/email tokens, `estaq` user and password), `config/google_key.json`, `app.db` and the logs are ignored and stay local to each copy. New config keys go in `config.example.json` with empty values. Scripts read credentials from `config.json` or environment variables, never hardcoded. Before every commit check `git diff --cached` for tokens, passwords or client data.
- **One production app.** Only one instance with the scheduler may run against Wolkvox/SMS (today jcdelgadillo's PC, port 5000; later the company server). Each `app.db` holds its own programaciones (Wolkvox, SMS, email); data does not travel through git. Two running apps with active programaciones = duplicate loads/messages.
- **Developing.** Use the test copy mode (`WOLKVOX_COPIA_PRUEBA=1`, `PORT=5001`, different folder). It blocks Wolkvox and BigQuery writes but **not** SMS/email programaciones: develop with an `app.db` that has none active. After editing any `.py`, the app must be restarted by hand; tell your user when a change needs a restart.
- **Pulls that remove tracked files.** When a commit stops tracking a file (as with the logs and `config.json`), the other person must back it up outside the folder before `git pull` and restore it after; with the app running on Windows the pull can fail on open log files, so stop the app first.
