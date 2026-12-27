# Flujos de trabajo y comandos (para asistentes)

Solo comandos que existen en el repositorio (`Readme.md`, `.github/workflows/`, `docs/`,
`<app>/management/commands/`). Índice general: `ZYRA_CONTEXT.md`. Verificado el 11/11/2026.

## Entorno local

```bash
pip install -r requirements.txt
cp .env.example .env            # en local basta DJANGO_DEBUG=True
python manage.py migrate
python manage.py runserver
```

- Sin `DJANGO_DEBUG=True` la configuración arranca en modo producción y exige
  `DJANGO_SECRET_KEY` y `FIELD_ENCRYPTION_KEY` (`zyra/settings.py`).
- Sin `DATABASE_URL` usa SQLite (`db.sqlite3`). PostgreSQL local con Docker: `Readme.md` § PostgreSQL.
- Scraper SNP: además `playwright install chromium` (`Readme.md` § Puntos SNP).
- Sin `EMAIL_HOST_PASSWORD` los correos salen por consola.

## Tests y comprobaciones (lo mismo que el CI)

`.github/workflows/tests.yml` (SQLite y PostgreSQL 16, Python 3.11):

```bash
DJANGO_DEBUG=True python manage.py makemigrations --check --dry-run
DJANGO_DEBUG=True python manage.py test --noinput
DJANGO_DEBUG=True python manage.py test match.tests_flow     # una app o módulo concreto
DJANGO_DEBUG=True python manage.py test --noinput --parallel   # local: ~1 min con 4 núcleos
```

En `manage.py test` las contraseñas se hashean con MD5 (`zyra/settings_test.py`, que `manage.py test` selecciona): ahorra ~80 % del
tiempo. `--parallel` oculta el traceback de un test que falla (falta `tblib`); si falla, repite sin él.

Referencia: el 09/10/2026 la suite completa (519 tests) pasó en SQLite en unos 11 minutos;
mejor lanzar primero solo los tests del área tocada.

En PostgreSQL el CI corre además `python manage.py check --deploy --fail-level WARNING` con
`DJANGO_DEBUG=False` y claves generadas al vuelo (ver el workflow).

`.github/workflows/docs.yml`:

```bash
pip install --only-binary ':all:' --require-hashes -r requirements-docs.txt
python scripts/check_docstrings.py    # falla si falta un docstring (excluye migraciones y tests)
python scripts/check_ai_docs.py       # falla si el índice para asistentes cita rutas que no existen o le faltan JS/tests/comandos
mkdocs build --strict                 # falla con enlaces rotos
mkdocs serve                          # vista local en http://127.0.0.1:8000
```

Tests por área: tabla de `ZYRA_CONTEXT.md`. No hay linter ni formateador configurado en el repositorio.

Accesibilidad con la web arrancada (Playwright + axe-core):
`python scripts/auditoria_accesibilidad.py --usuario <u> --contrasena '<p>' [--movil]`.

## Base de datos

- Cambio de modelo: `python manage.py makemigrations` y subir la migración en el mismo PR.
- Desplegar: `python manage.py migrate` (las migraciones están en git).
- Bases anteriores a las migraciones en git: `python manage.py adopt_repo_migrations [--dry-run]`.
- Empezar de cero (destructivo, pide confirmación): `python clear_database.py`
  (`--conservar-fotos` mantiene `media/`) y, opcional, `python populate_db.py` (club de pruebas
  LOS GLADIADORES; pide usuario, email y contraseña del capitán).
- Cuenta de demostración para el revisor de Apple: `python manage.py create_review_account [--usuario … --email …]` (pide la contraseña por teclado); `python manage.py seed_review_data [--usuario …]` le añade dos enfrentamientos pasados con resultados y el acta cerrada (sin enviar correo; no repite si ya hay cerrados).
  (capitán con club «ZYRA PADEL» ficticio; pide la contraseña por teclado y no toca cuentas existentes).
- Datos de prueba para un equipo propio de un club de pruebas (un solo usuario, el capitán): `python manage.py seed_team_data --team TEAXXXXXXXXXXXX` completa hasta ocho jugadores «Jugador Test N», crea tres rivales «Rival Test N», tres enfrentamientos cerrados con resultados y uno futuro por convocar, sin enviar correos; se niega si el equipo es rival o el club tiene más usuarios que el capitán (salvo con `--con-otros-usuarios`), y no repite.
- SQLite → PostgreSQL vacío: `python manage.py copy_sqlite_to_db [ruta.sqlite3]`.
- Comandos de migraciones de datos antiguas: `assign_public_ids`,
  `fill_match_locations`, `fix_duplicate_games [--dry-run]`, `move_photos_to_media`.

## Procesos programados

Definidos en `backoffice/jobs.py` (`JOBS`, horario cron en hora de Madrid). Un único lanzador
que el servidor debe ejecutar cada minuto:

```bash
python manage.py run_scheduler
```

o, como servicio que no termina, `python manage.py run_scheduler --loop [--interval 30]` (cada proceso
en su hilo). Cada pasada actualiza `SchedulerState.last_pass_at`; `scheduler_status()` marca el
lanzador como parado si pasan más de 3 min o hay procesos atrasados más de 10 min, y el aviso sale
en el dashboard, *Salud* y *Procesos*. «Ejecutar ahora» deja el pedido (`run_requested_at`) al
lanzador si está vivo y, si no, lo ejecuta en un hilo. Las ejecuciones sin nada que hacer
(`JobSpec.idle_output`) no se guardan; los correos de fallo salen al primero, cada 6 h y al recuperarse.

| Proceso | Comando | Horario |
|---|---|---|
| `purge_request_metrics` | `purge_request_metrics` | 03:00 diario |
| `purge_job_runs` | `purge_job_runs` | 03:10 diario |
| `clear_sessions` | `clearsessions` (Django) | 03:30 diario |
| `update_snp_scores` | `update_snp_scores [--club X] [--all] [--batch-size N] [--headed]` | lunes, martes y miércoles 05:00 |
| `send_snp_reminders` | `send_snp_reminders` | diario 11:00 |
| `send_call_reports` | `send_call_reports` | cada 5 min (informes de convocatoria y avisos de resultado) |
| `send_match_reminders` | `send_match_reminders` | cada 5 min (aviso push 2 h antes del enfrentamiento; sin `APNS_*` no hace nada) |
| `send_monthly_reports` | `send_monthly_reports [--month AAAA-MM] [--dry-run] [--limit N]` | día 1 a las 09:00 |
| `purge_backoffice_data` | `purge_backoffice_data` (consultas, auditoría 2 años, correos 6 meses, errores, actividad) | 03:20 diario |
| `purge_usage_stats` | `purge_usage_stats` (telemetría por endpoint, inicios de sesión y correos a 400 días; privacidad a 24 meses) | 03:25 diario |
| `purge_pending_recordings` | `purge_pending_recordings [--days N]` (grabaciones del reloj sin asignar en 30 días) | 03:35 diario |
| `snapshot_daily_metrics` | `snapshot_daily_metrics` (guarda `DailyMetric`) | 23:55 diario |
| `send_staff_alerts` | `send_staff_alerts` (avisos al personal con `AlertState`) | cada 15 min |
| `check_server_health` | `check_server_health` (muestra de web, base de datos, disco, memoria y carga en `HealthSample`; avisos `web_down`, `disk_full`, `disk_low`, `memory_high`) | cada 5 min |
| `send_staff_digest` | `send_staff_digest [--dry-run]` | lunes 08:00 |
| `send_query_exports` | `send_query_exports` (CSV de `SavedQuery.export_every` a emails del personal) | 07:00 diario |
| `send_mass_emails` | `send_mass_emails` (cola de `MassEmail`, con el cupo diario) | cada 5 min |
| `complete_snp_team` | `complete_snp_team <TEA...> [--dry-run]` | solo a mano |
| `show_pairing_analysis` | `show_pairing_analysis <MAT…> [--save]` (muestra el análisis de parejas de la convocatoria; con `--save` lo guarda) | solo a mano |
| `evaluate_pairing` | `evaluate_pairing [--competition snp] [--min-history N] [--grid]` (backtest del modelo de parejas, solo lectura) | solo a mano |
| `rotate_encryption_key` | `rotate_encryption_key [--dry-run]` (re-cifra las cuentas SNP con la primera clave de `FIELD_ENCRYPTION_KEY`) | solo a mano, al rotar la clave |
| `add_group_teams` | `add_group_teams <TEA...> [--dry-run]` | solo a mano |

`complete_snp_team` y `add_group_teams` comparten la base `_snp_import_command` (resolver equipo propio, buscar en SNP,
mostrar el plan, `--dry-run`); `sql_readonly_role [--apply]` genera el rol PostgreSQL de solo lectura para la
consola SQL (`SQL_CONSOLE_DATABASE_URL`, `SQL_CONSOLE_DB_PASSWORD`; en producción la consola no ejecuta nada sin ese rol); `add_group_teams` solo lee la «Clasificación» (`group_only`) y no toca jugadores.

Proceso nuevo: crear el comando de Django y añadir un `JobSpec` a `JOBS`; aparece en
*Back-office → Procesos*. Ejecutar a mano desde el back-office no espera al lanzador.

## Traducciones

Requiere `gettext` instalado:

```bash
python manage.py makemessages -l en -d django --no-obsolete -i "*/tests*.py"
python manage.py makemessages -l en -d djangojs --no-obsolete
python manage.py compilemessages -l en
```

Los `.po` y `.mo` de `locale/en/LC_MESSAGES/` están en git. Los msgid son el texto en español.

## Despliegue

- Producción: VPS Ubuntu único con Docker Compose (`db`, `web`, `scheduler`, `caddy`), usuario SSH `ubuntu`, app en `/opt/zyra`. `Dockerfile` (dos imágenes: `web` sin navegador y `scheduler` con Chromium; base fijada por digest), `docker-compose.yml`, `Caddyfile`, `deploy/deploy.sh`, `deploy/backup.sh` y `.github/workflows/deploy.yml`. Guía paso a paso: `docs/despliegue.md`. [V]
- `.github/workflows/deploy.yml`: en PR construye la imagen y comprueba Chromium y `check --deploy`; en `main` publica la imagen en GHCR (`sha-<commit>`); el despliegue por SSH solo corre con la variable de repositorio `DEPLOY_ENABLED=true`, espera a los tests (`.github/workflows/tests.yml` se llama desde `.github/workflows/deploy.yml` en `main`) y exige la huella del servidor en el secreto `DEPLOY_KNOWN_HOSTS`.
- Estáticos: WhiteNoise + `core/storage.py` (manifiesto con hash, tolerante a referencias rotas de `static/vendor/`) solo con `DJANGO_DEBUG=False`; `collectstatic` se ejecuta al construir la imagen. Las fotos (`media/`) las sirve Caddy.
- Las migraciones las lanza `deploy.sh` (no el arranque del contenedor, porque web y scheduler arrancan a la vez).
- Lista de variables y cómo generar claves: `.env.example`. Comprobación: `python manage.py check --deploy`.
- Pasos por versión (pip, `migrate`, comandos de relleno): secciones «Desplegar esta versión» de `Readme.md`.
- La web de documentación se publica sola en GitHub Pages en cada push a `main` (`.github/workflows/docs.yml`).
- Netlify: solo previews estáticas, no ejecuta Django (`netlify.toml`).

## Checklist de un PR

Según `docs/mantener-documentacion.md` y el CI:

1. Migración incluida si cambia un modelo.
2. Docstring en español en todo lo nuevo.
3. Textos nuevos traducidos (`makemessages` + `compilemessages`).
4. Página nueva → URL en `core/tests_accessibility.py`.
5. Comportamiento visible → `docs/funcionalidades.md`; línea en `docs/novedades.md` con el número del PR.
6. Afecta a la tabla, reglas, modelos o comandos → actualizar `ZYRA_CONTEXT.md` y el `docs/ai/*.md` correspondiente
   (`python scripts/check_ai_docs.py` avisa de JS, tests o comandos sin apuntar).

## Validar la documentación para IA

```bash
python scripts/check_ai_docs.py
```

Lo corre el CI (`.github/workflows/docs.yml`). Falla si una ruta citada entre comillas invertidas en
`ZYRA_CONTEXT.md`, `CLAUDE.md` o `docs/ai/` no existe, si un archivo de `static/js/` o de tests no
aparece en la tabla del índice, o si un comando de gestión no aparece en el índice ni en `docs/ai/`.
Escribe siempre la ruta completa desde la raíz para que la comprobación la cubra.
