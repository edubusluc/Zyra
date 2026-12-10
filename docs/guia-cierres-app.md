# Guía: ver los cierres de la app (Xcode Organizer)

Los cierres inesperados (*crashes*) de la app iOS no pasan por el servidor: los recoge Apple y se ven en Xcode. Decisión de Edu
(10/12/2026): por ahora sin Sentry en iOS; se reconsidera al publicar en la App Store.

## Dónde verlos
1. Abre Xcode en el Mac del proyecto.
2. Menú **Window → Organizer**.
3. Elige la app (**Zyra**) y, en la barra lateral, **Crashes**.
4. Filtra por versión de la app, versión de iOS y periodo. Cada grupo de cierres muestra cuántos dispositivos afecta y la traza.
5. Para ver la línea de código: **Open in Project** (necesita las firmas de símbolos de esa compilación, que Xcode guarda al
   archivar).

## Cuándo hay datos
- Solo de compilaciones distribuidas por **TestFlight** o la **App Store**, y de personas que hayan aceptado compartir datos de
  análisis con los desarrolladores (Ajustes de iOS → Privacidad → Análisis y mejoras). Las compilaciones de Xcode al iPhone no salen en Organizer.
- Los datos tardan hasta un día en aparecer.

## Qué mirar
- Los cierres por **versión de la app** (usa la versión de *Versiones de la app* en Back-office → Actividad web y app para saber cuántas
  personas la tienen).
- Los cierres por **versión de iOS**: si se concentran en una, es un problema de compatibilidad.
- Un cierre nuevo tras una versión nueva es el síntoma más claro de una regresión.

## Cuándo reconsiderar Sentry en iOS
Cuando haya más usuarios en la App Store y quieras avisos al momento (Organizer no avisa) o cierres de compilaciones de pruebas.
Supondría una dependencia nueva en la app y añadir a Sentry como proveedor en los textos legales de la app.
