# Decisiones de arquitectura (para asistentes)

Decisiones vigentes que condicionan cambios futuros. Cuando el motivo no está escrito en el código
o en la documentación del repositorio se indica «Motivo: no documentado». Historial completo de
cambios: `docs/novedades.md`. Índice general: `ZYRA_CONTEXT.md`. Verificado el 11/11/2026.

## D1. Multi-club por filtrado en la aplicación

- **Decisión**: un único esquema; cada fila de dominio cuelga de `Club` y las vistas filtran por
  `request.club` (`core/middleware.py`, `core/decorators.py`).
- **Motivo**: varios clubes en la misma instalación sin ver datos ajenos (`Readme.md` § Multi-club, docstring de `core.models.Club`).
- **Consecuencias**: toda consulta nueva debe filtrar por club; no hay protección a nivel de BD.
  `Team.club`, `Player.club` y `Match.club` son `null=True` solo por la migración de datos antiguos (comentario en `team/models.py`).

## D2. Una cuenta, un club

- **Decisión**: un usuario solo puede pertenecer a un club no suspendido (`core.services.club_of`).
- **Motivo**: no documentado. El modelo `Membership` y el selector `switch_club` siguen admitiendo varios.
- **Consecuencias**: comprobarlo en cualquier nueva vía de alta; cuentas antiguas pueden tener más de una membresía.

## D3. Identificadores públicos en las URLs

- **Decisión**: `PublicIdModel` (prefijo de 3 letras + 12 aleatorios) y conversor `<pid:...>`; el `pk` sigue en los FK.
- **Motivo**: que no se vean números consecutivos en las URLs (`Readme.md` § Identificadores públicos).
- **Consecuencias**: modelo nuevo visible en URLs → heredar `PublicIdModel` con prefijo único; plantillas y
  redirects usan `obj.public_id`. Las páginas de usuarios del back-office siguen con el id de Django.

## D4. Migraciones en git y verificadas en CI

- **Decisión**: migraciones versionadas; CI ejecuta `makemigrations --check`.
- **Motivo**: antes cada entorno generaba las suyas (`Readme.md` § Base de datos); el motivo exacto del cambio no está escrito.
- **Consecuencias**: cada cambio de modelo incluye su migración; las migraciones de datos pueden vivir en `migrations/`.

## D5. Configuración segura por defecto

- **Decisión**: todo por entorno; sin `DJANGO_DEBUG=True` se arranca como producción y faltar
  `DJANGO_SECRET_KEY` o `FIELD_ENCRYPTION_KEY` impide arrancar (`zyra/settings.py`).
- **Motivo**: no publicar secretos ni arrancar en producción con claves inseguras (`.env.example`, `netlify.toml`).
- **Consecuencias**: tests y comandos locales necesitan `DJANGO_DEBUG=True`.

## D6. Conservar el historial deportivo

- **Decisión**: borrar un jugador no borra partidos (`Game` FK `SET_NULL` + `removed_player_names`);
  `in_team=False` en vez de borrar; acta cerrada inmutable; `Match.location` es copia, no enlace.
- **Motivo**: que estadísticas y partidos pasados no cambien (comentarios en `match/models.py`, `call/views.py` y `Readme.md` § Portada).
- **Consecuencias**: no introducir `CASCADE` desde `Player` hacia `Game`; no recalcular datos de partidos cerrados.

## D7. Solo se guardan los jugadores propios en cada `Game`

- **Decisión**: el lado rival de un `Game` queda vacío; amistosos contra rival escrito a mano usan
  `Match.rival_name` sin crear `Team`.
- **Motivo**: Zyra gestiona un solo equipo por club; el amistoso con rival libre evita llenar la lista de equipos (docstrings de `match/models.py`; el segundo, inferido de `Match.rival_name`).
- **Consecuencias**: usar `local_name`/`visiting_name`/`rival_label` y no suponer que `local` y `visiting` existen.

## D8. Sin cola de tareas: hilos + lanzador por cron

- **Decisión**: `run_scheduler` cada minuto ejecuta `backoffice/jobs.py`; trabajo puntual en `threading.Thread`.
  El envío de informes es una cola en BD (`ReportDelivery`) con reintentos.
- **Motivo**: no documentado. [I] Mantener el despliegue simple, sin Redis/Celery.
- **Consecuencias**: el servidor debe programar `run_scheduler`; los hilos mueren con el proceso; un
  proceso no se lanza dos veces mientras dé latido (`backoffice/scheduler.py`).

## D9. SNP por scraping con límites

- **Decisión**: Playwright contra snpgalaxy.com con lotes, pausas aleatorias y freno ante 403/429/503;
  credenciales cifradas con Fernet.
- **Motivo**: evitar que SNP bloquee a Zyra o la cuenta del capitán (`Readme.md` § Puntos SNP). Que no haya API oficial: no documentado.
- **Consecuencias**: cambios en el HTML de SNP rompen `players/scraper.py`; no reintentar fallos de credenciales.

## D10. Idioma: español fuente, inglés opcional

- **Decisión**: msgid en español; inglés en `locale/en/`; no se usa el idioma del navegador (`core.middleware.LanguageMiddleware`).
- **Motivo**: la web sale en español hasta que alguien elige otro idioma (docstring del middleware).
- **Consecuencias**: todo texto nuevo con `gettext`/`{% translate %}` y su traducción.

## D11. Back-office propio; Django admin solo de emergencia

- **Decisión**: panel en `/backoffice/` para staff; admin de Django solo superusuarios en `ADMIN_URL`.
- **Motivo**: panel del dueño de la plataforma (`Readme.md` § Back-office); el admin se oculta cambiando la ruta.
- **Consecuencias**: funciones de gestión nuevas van en `backoffice/`, protegidas con `staff_required`/`superuser_required`.

## D12. Documentación viva

- **Decisión**: docstring obligatorio en español (CI), web MkDocs generada del código, changelog en `docs/novedades.md`,
  y este índice para asistentes (`ZYRA_CONTEXT.md` + `docs/ai/`).
- **Motivo**: `docs/mantener-documentacion.md`.
- **Consecuencias**: `docs/ai/` no está en la navegación de `mkdocs.yml` (se construye pero no se enlaza en el menú).
  El índice se consulta con `grep` (columna *Claves* con sinónimos) más que leyéndolo entero, porque así lo usan
  los asistentes; `scripts/check_ai_docs.py` en CI evita que se quede desfasado.

## D13. Etiqueta «Capitán» sobre el valor `admin`

- **Decisión**: `Membership.ADMIN = "admin"` se muestra como «Capitán» (`core/models.py`).
- **Motivo**: cambio de nombre en la interfaz; el valor guardado se mantuvo. Por qué no se migró: no documentado.
- **Consecuencias**: en código se sigue usando `is_admin` / `club_admin_required`.

## D14. Reglas de competición en una ficha

- **Decisión**: las reglas que cambian entre competiciones (partidos, puntos por partido, convocados mínimos, desempate) viven en `core/competitions.py` y el código las pide con `competition_for(club o enfrentamiento)`.
- **Motivo**: preparar otras competiciones además de la SNP (LAPI, más adelante Federados), cada una como un espacio (club) con su competición. Estudio del 28/10/2026.
- **Consecuencias**: no escribir «5», «10» ni «3-3-2-2-2» en lógica, plantillas ni textos; usar la ficha. `competition_for` la lee de `Club.competition` (si el club no está cargado, una consulta): en listados se pide una vez al club (`request.club`) y `phases_for` la carga para todos los clubes de una vez.

## D15. Un espacio = un club con su competición

- **Decisión**: cada club tiene una competición fija (`Club.competition`: `snp` o `lapi`) y una cuenta tiene como mucho un espacio por competición (`club_of(user, competition)`, `free_competitions`). El selector de club de la cabecera pasa a «Cambiar de espacio» y el menú ofrece «Crear otro espacio» (`register_club`, con los datos del equipo propuestos). Revisado el 28/10/2026: la interfaz no habla de espacios; el menú solo informa («Tus equipos») y ofrece «Añadir equipo de otra competición», y el espacio activo cambia solo según la página (`core/spaces.py`).
- **Motivo**: estudio de competiciones del 28/10/2026 (opción B): el aislamiento por club, los roles y la cabecera ya funcionan por club, así que capitanes distintos por competición salen gratis.
- **Consecuencias**: lo propio de la SNP (cuenta, sincronización, «Completar equipo») solo se ofrece si `club.rules.has_snp`; las divisiones de los equipos salen de la ficha (`divisions_for`). Los clubes que ya existían quedan como SNP.

## D16. API para la app iOS aparte de la web, con token por dispositivo

- **Decisión**: `/api/v1/` (app `api/`) sin sesión: token por dispositivo (hash, revocable, caducidad deslizante), límite por token y no por IP, y toda vista por `ApiView`. La web no cambia: lo único tocado en código web es exentar `/api/` del freno por IP.
- **Motivo**: estudio de viabilidad de carga (Fase B): las IP móviles se comparten, las sesiones y consultas por petición no escalan y las tareas largas no van en los hilos web.
- **Consecuencias**: el freno del login (`core/login_throttle.py`) es uno solo para la web y la API; un endpoint nuevo hereda de `ApiView` (si no, `api/tests_routes.py` falla); nada de SQL, hash ni límites dentro de una vista; no hay escritura por petición salvo el renovado de `last_used_at`.

## D17. Los datos del reloj cuelgan de la cuenta y no del club

- **Decisión**: app `performance` aparte; `Recording.user` obligatorio y `Recording.match` opcional con `SET_NULL` y copia. El servidor calcula todas las cifras.
- **Motivo**: son datos de salud de una persona, sirven también sin equipo (un `Match` exige club) y deben sobrevivir a cambiar de equipo o a cerrar el club.
- **Consecuencias**: no se filtran por `request.club` sino por cuenta; la consola SQL no puede leer sus tablas; una página web que los enseñe tiene que bloquearse en «Entrar como» (`backoffice/impersonation.py`).

## D18. El partido apuntado vive aparte de la grabación del reloj

- **Decisión**: app `friends` con el partido (día, jugadores y sets); `Recording.friend_match` apunta a él y no hay camino de vuelta.
- **Motivo**: el partido se va a compartir con quienes lo jugaron y los datos de salud nunca. Con las dos cosas en la misma fila, abrir una era abrir la otra.
- **Consecuencias**: `friends` no puede importar `performance` y sus campos son una lista cerrada (`friends/tests.py` falla si cambia); la hora grabada no se copia al partido.

## D19. En un partido compartido cada jugador guarda lo que aceptó

- **Decisión**: el partido es una fila y cada puesto lleva su estado y una copia del día y el resultado que aceptó esa cuenta (`counted_on`, `counted_sets`). Todas las respuestas salen de `friends/cards.py`, con una lista cerrada de campos.
- **Motivo**: nadie puede cambiarle a otro un partido que ya aceptó, y quien lo apuntó puede corregirlo o borrarlo sin quitárselo a los demás.
- **Consecuencias**: los balances leen el puesto, no el partido; una pantalla nueva reutiliza `cards` y `people.Circle` (quién ve a quién) en vez de consultar los modelos; la web de Amigos está bloqueada en «Entrar como» (`backoffice/impersonation.py`) y para pintar «Tu reloj» es `performance` quien pregunta por el partido, nunca al revés.

## Documentación del repositorio desfasada respecto al código

Comprobado el 09/10/2026; manda el código:

| Dónde | Dice | El código hace |
|---|---|---|
| `Readme.md` § Multi-club | Roles «Administrador» / «Miembro» | La etiqueta es «Capitán» (`core/models.py`) |
| `Readme.md` § Multi-club | Enlace de invitación de un solo uso | Enlace compartido de varios usos; solo vale el último (`core/views.py`, `create_invitation_link`) |
| `Readme.md` § Multi-club | Un usuario puede pertenecer a varios clubes | Un club por cuenta (`core.services.club_of`) |
| `Readme.md` § Completar equipo | Los existentes nunca se modifican | Actualiza los puntos SNP de los existentes (`players.snp_import.confirm`) |
| `Readme.md` § Informe automático | PDF de 2 páginas | Intenta 2; si no cabe, más páginas numeradas sobre el total real (`match/report_pdf.py`) |
