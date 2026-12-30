# Mantener la documentación

La documentación vive en el repositorio y se publica sola. En cada pull request:

1. **Docstrings.** Toda función, clase y módulo nuevo lleva su docstring en español: qué hace y,
   si no es obvio, por qué. En las vistas, quién puede entrar y qué pasa con GET y POST.
   El CI lo comprueba (`python scripts/check_docstrings.py`) y falla si falta alguno.
2. **Funcionalidades.** Si cambia lo que ve o puede hacer un usuario, actualiza
   [Funcionalidades](funcionalidades.md) (`docs/funcionalidades.md`).
3. **Novedades.** Añade una línea arriba del todo en [Novedades](novedades.md)
   (`docs/novedades.md`) con el número de la pull request.
4. **Índice para asistentes.** Si cambian rutas, reglas de negocio, modelos o comandos, actualiza
   `ZYRA_CONTEXT.md` (raíz del repositorio) y el documento afectado de `docs/ai/`. Un JS, una
   plantilla principal o un test nuevo va a la fila de su área; el CI lo comprueba con
   `python scripts/check_ai_docs.py`.

La [Referencia del código](referencia/index.md) no se escribe a mano: `docs/gen_ref_pages.py` crea
una página por módulo en cada build, y un módulo nuevo aparece solo.

## Cómo se publica

- `.github/workflows/docs.yml` construye la web en cada pull request (falla si un enlace o una
  referencia está rota, con `mkdocs build --strict`) y la publica en GitHub Pages en cada push a `main`.
- Dirección: <https://edubusluc.github.io/Zyra/>.
- Requisito (una sola vez): en GitHub, *Settings › Pages › Build and deployment › Source* tiene que
  estar en **GitHub Actions**.

## Verla en tu ordenador

```bash
pip install --only-binary :all: --require-hashes -r requirements-docs.txt
mkdocs serve          # http://127.0.0.1:8000, se recarga al guardar
python scripts/check_docstrings.py   # lista lo que falta por documentar
```

## Accesibilidad

Cada página nueva tiene que pasar `core/tests_accessibility.py` (corre en CI con el resto de
tests): añade su URL a la lista del test. Comprueba texto alternativo en las imágenes (`alt=""` solo
si la imagen es decorativa o el nombre ya está escrito al lado), un solo `<h1>` y encabezados sin
saltos (de `h1` a `h2`, no a `h4`), un título propio con `{% block page_title %}`, etiquetas en los
campos, iconos con `aria-hidden="true"` y gráficos `<canvas>` con `role="img"` y `aria-label`.

Para el contraste y lo que crea el JavaScript, con la web arrancada:

```bash
python scripts/auditoria_accesibilidad.py --usuario capitan --contrasena '...'          # escritorio
python scripts/auditoria_accesibilidad.py --usuario capitan --contrasena '...' --movil  # móvil
```

## Guía de estilo de textos

Una sola página para que todas las pantallas hablen igual.

| Concepto | Se escribe | No se escribe |
|---|---|---|
| Cruce entre dos equipos (modelo `Match`) | **Enfrentamiento** | partido, encuentro |
| Cada una de las 5 parejas de un enfrentamiento (modelo `Game`) | **Partido 1-5** (en cursiva de apoyo: «pareja») | juego, game |
| Registrar quién juega con quién | **Alinear parejas** | crear partidos |
| Ver la lista de jugadores citados | **Convocatoria** / **Convocar** | llamada |
| Terminar un enfrentamiento | **Cerrar acta** | finalizar |
| Menú de equipo | **Club** (Miembros e invitaciones, Mi equipo, Equipos rivales, Cuenta SNP) | Equipos |
| Catálogo de equipos contra los que se juega | **Equipos rivales** (el balance contra cada uno es la pestaña **Rivales** de Estadísticas) | Equipos |
| Estados del enfrentamiento | Borrador · Convocado · Alineado · Jugado · Acta cerrada | otros sinónimos |
| Pestañas de Estadísticas | Yo · Equipo · Jugadores · Parejas · Rivales | Mis estadísticas, Jugador |

Formatos comunes:

- **Puntos SNP**: filtro `snp_points` (`{% load zyra_format %}`), entero con separador de miles y «Sin SNP» si no hay dato.
- **Fechas**: `D j M Y` (p. ej. «mié 15 oct 2026»); `j M` solo en listas muy compactas. Las horas, `H:i`.
- **Paginación**: siempre `includes/pagination.html`; no se pagina hasta 30 elementos (jugadores, rivales).
- **Temporada por defecto**: `core/season_choice.choose_season` (temporada actual, «Todas» a un toque y se recuerda la última elección en la sesión).
- **Crear algo**: el botón que abre el formulario dice «Nuevo…» («Nuevo rival»); el título y el botón de enviar, «Crear…» («Crear rival»).
- **Volver**: el enlace lleva el nombre que tiene el destino en el menú («Plantilla», no «Jugadores»).
- **Nombres de jugadores**: `short_name` o `full_name`, con mayúscula inicial; en mayúsculas solo los titulares y el PDF de la convocatoria.
- **Botones**: verbo en infinitivo y una sola acción primaria por pantalla («Siguiente: …»).
- **Mensajes**: éxito como aviso breve («Resultado del partido 2 guardado.»), error como ventana; nunca «Error» a secas, siempre qué falló y cómo arreglarlo.
- **Tono**: tuteo, frases cortas, sin tecnicismos ni siglas sin explicar.
- **Traducciones**: el msgid es el texto en español; el inglés va en `locale/en/LC_MESSAGES/*.po`.

## Norma de diseño

Las piezas ya existen en `static/style.css` (tokens `--z-*` y clases `z-`). Lo nuevo, y lo que se toque, sigue
esta norma; lo demás no se migra de golpe. Antes de diseñar una pantalla, abre la que más se le parezca y reutiliza
sus piezas: Enfrentamientos para un listado, Estadísticas para cifras, Miembros para gestionar personas, Crear
enfrentamiento o Nuevo jugador para un formulario, Alinear parejas para repartir elementos.

| Pieza | Norma |
|---|---|
| Cabecera de sección | `.z-ml-head` (o `.z-page-head.is-section` si vuelve a otra sección): el título en Anton, 80 px en escritorio y el mismo en todas, con el equipo encima y las cifras a la derecha. Ni más grande ni sin título |
| Selector de equipo | `includes/team_switcher.html`, debajo del título y solo en Equipo, Miembros y Equipos rivales, con más de un equipo: sustituye al nombre de encima. Todos los equipos a la vista, con escudo, nombre e insignia. El elegido va en blanco, porque el lima es de la sección activa y de las acciones. En móvil solo el elegido enseña su nombre. En Plantilla y Enfrentamientos el equipo es un filtro del panel, y en Estadísticas, los botones SNP y LAPI |
| Cabecera de un enfrentamiento | `{% match_strip match %}` en sus subpantallas: los dos equipos, la competición y la fecha en una franja |
| Botón principal (`btn-primary`) | Uno por zona, lima, píldora de 44 px. En móvil crece hasta llenar la fila |
| Botón secundario (`btn-secondary`) y discreto (`btn-outline-secondary`) | Alternativas y filtros; «Cancelar» y acciones de fila |
| Botón de peligro | Rojo, con verbo concreto («Eliminar», «Quitar») y a 8 px o más de los demás |
| Filtros | `includes/filter_bar.html` y panel lateral que aplica al momento y cierra con «Ver» y el contenido. El contador solo cuenta lo que se aparta del valor por defecto. Equipos rivales conserva su interruptor: es su único filtro |
| Formularios | `includes/form_head.html` y `form_actions.html`: volver, título fuera de la tarjeta, campos y barra. 760 px como máximo, o dos columnas si hay ficha previa. Sin aspecto de formulario típico: se escribe sobre una línea (`form_line.html`), y lo que se rellena se ve al momento en la ficha, la pista o el marcador. Primero lo que condiciona al resto (el país, y de él las competiciones) |
| Elegir entre pocas opciones | A la vista, nunca en un desplegable: pastillas (`choice_chips.html`) o fichas con icono. Se pulsa la opción entera y la marcada va en lima; al pasar el ratón solo se aclara el borde, para que no parezca elegida. Desplegable o buscador solo con listas largas |
| Crear y editar lo mismo | La misma pieza en un `include` (`includes/penalty_kinds.html`): mismas opciones, iconos y orden |
| Reordenar o completar | Lo que cambia de sitio se desliza hasta él en el momento (`static/js/lineup.js`), no de golpe al final |
| Cifra que decide | En Anton y más grande que el texto que la acompaña (puntos SNP, marcador, balance) |
| Paneles laterales y popups | Entran y salen con la misma suavidad. El anillo lima de foco solo se ve con teclado |
| Explicaciones | Ninguna nota a la vista: van en el globo «i» (`includes/stat_tip.html`). Lo que no aplica a una competición no se pinta, sin decir por qué |
| Móvil | Lo primero que se ve es contenido, la barra de guardar es fija y baja, y todo lo que se toca mide 44 px, sin desplazamiento horizontal desde 320 px |
| Gráficos | Dibujados en la plantilla con `static/charts.css` (clases `z-ch-`), sin librería. Cada columna, partido o temporada es un botón que se elige con ratón, toque o flechas y enseña su detalle debajo (`static/js/charts.js`). Lima ganado, rojo perdido, y la cifra escrita en su barra o punto. En «Forma reciente» y «Mi forma» todos los recuadros miden lo mismo y llenan su mitad del carril: arriba ganado, abajo perdido. El color de la competición solo si se comparan dos. Los ganados y perdidos de sets, partidos y compañeros, y las convocatorias, van siempre en la misma barra continua con la cifra dentro de cada tramo (`{% split_bar %}`), haya pocos casos o muchos (en «Mi forma» las convocatorias van por meses, una columna por mes con las jugadas encima); también los elegibles para fases finales, con lo pendiente en ámbar. En un anillo, las victorias quedan a la izquierda, como su cifra. Varios gráficos en una tarjeta comparten las líneas de título, gráfico y pie (`subgrid`). Las columnas llenan su carril y, con menos de ocho temporadas, el detalle va a su derecha. Cada temporada ocupa 44 px como mínimo: si no caben, se deslizan dentro de la tarjeta empezando por la última (`z-ch-scroll`). Un gráfico que sale en varias pantallas usa la misma plantilla en todas: si se cambia, cambia en todas. Cada escala lleva su referencia (la mitad, la media o el 50 %). «Partidos y sets» son tres tarjetas: «Por número de partido» a todo el ancho y, debajo, «Set a set» y «Análisis de sets». Quien no está en una convocatoria se pinta según lo que respondió: gris claro «Sí», ámbar pendiente, gris «No» y solo el borde sin respuesta. Lo que se mide cada semana (puntos SNP) es una curva continua con columnas más estrechas que las de temporada, que se deslizan si no caben. Una cuadrícula de la plantilla (mapa de parejas) pasa en móvil a lista con un jugador elegido, y la columna de nombres se ajusta al más largo: un nombre nunca se corta, como mucho pasa a dos líneas |
| Listas | Filas con línea divisoria para recorrer, tabla para comparar cifras, tarjeta si hay imagen o acción propia |
| Confirmaciones | Popup (`data-confirm`) con `data-confirm-title`, que nombra la acción, `data-confirm-action`, que repite el verbo, y el texto con la consecuencia y a quién afecta. `data-confirm-danger` si se pierde algo. Página completa si hay mucho que leer |
| Carga | Lo que se sustituye sin recargar lleva `aria-busy="true"` mientras llega: baja al 60 % si tarda |
| Marcos | Nada de cajas dentro de tarjetas: los apartados se separan con una línea |
| Tipografía | Anton (`--z-display`) en titulares y cifras protagonistas, Archivo en el resto; tamaños `--z-fs-*` |
| Color | Lima: hecho, ganado, activo o acción principal. Ámbar: pendiente. Rojo: perdido o peligro. La competición, solo en su insignia y en sus series de «Yo». Sobre lima, texto `--z-ink` |
| Espacio | `--z-sp-1` a `--z-sp-9`: 4, 8, 12, 16, 20, 24, 32, 48 y 64 px |
| Radios | `--z-radius-sm` en campos, `--z-radius` y `--z-radius-lg` en tarjetas, píldora en acciones |
| Movimiento | `--z-dur-1` (150 ms) botones, enlaces e interruptores; `--z-dur-2` (250 ms) filas, tarjetas, paneles y modales; `--z-dur-3` (450 ms) entradas. Con `--z-ease` y solo color, opacidad o transformación; con movimiento reducido se anulan |
| Hojas de estilo | Lo común en `static/style.css`; lo de una pantalla, en su hoja y dentro de `@layer screens` |
| Cortes | 576, 768, 992 y 1200 px; `max-width` siempre con `.98` |

Un rediseño empieza por un mockup y no se programa hasta que el dueño lo valida. Se comprueba en 320, 390, 768 y
1280 px, con teclado y con movimiento reducido. No se quitan gráficos ni funciones que ya existen.

`core/tests_styles.py` comprueba las duraciones, los títulos de las confirmaciones y los nombres de jugador.
