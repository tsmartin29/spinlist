# SpinList en español: glosario de términos DJ

Español latinoamericano neutro. Se habla de "ustedes" (nunca "vosotros"); al usuario se le habla de "tú" (Elige, Arrastra, Selecciona). Frases cortas, claras y amables.
Los nombres de producto no se traducen: SpinList, ClubPlugins, rekordbox, Serato, CDJ, XDJ, OPUS-QUAD, OMNIS-DUO, OneLibrary, Pro DJ Link, Camelot, Master Tempo, AlphaTheta, Pioneer DJ.

## Cómo cambiar un término en un solo lugar

Los términos de la tabla "Términos con ficha" viven en `cratedeck/ui/lang/es.json`, en la sección `"@terms"` (al principio del archivo).
Las frases usan la ficha, por ejemplo `"{n} {@tracks} seleccionados"`; al cargar la app se reemplaza `{@tracks}` por lo que diga `@terms`.
Cambia el valor en `@terms` y cambia en toda la app. `{@Tracks}` (con mayúscula inicial) da el término con la primera letra en mayúscula.
Ojo con el género: si cambias un término por otro de distinto género (por ejemplo "tema" masculino por "pista" femenino), hay que revisar los artículos y adjetivos de las frases que lo usan (las frases están en `REVIEW_es.md`; busca el término).

## Términos con ficha (se cambian en `@terms`)

| Inglés | Ficha | Español actual | Género | Nota |
|---|---|---|---|---|
| track / tracks | `{@track}` / `{@tracks}` | tema / temas | m | Lo que el DJ pone: un tema de la biblioteca. |
| song / songs | `{@song}` / `{@songs}` | canción / canciones | f | Solo donde el inglés dice "song". |
| playlist(s) | `{@playlist}` / `{@playlists}` | playlist / playlists | f | Término común entre DJs. |
| cue(s) | `{@cue}` / `{@cues}` | cue / cues | m | |
| hot cue(s) | `{@hot_cue}` / `{@hot_cues}` | hot cue / hot cues | m | |
| memory cue(s) | `{@memory_cue}` / `{@memory_cues}` | memory cue / memory cues | m | |
| loop(s) | `{@loop}` / `{@loops}` | loop / loops | m | |
| beat grid | `{@grid}` / `{@grids}` | grid / grids | m | Corto, como lo dicen los DJs. |
| beat grid (explicación larga) | `{@beat_grid_long}` | rejilla de beats | f | Solo donde una frase larga necesita explicarlo. |
| waveform(s) | `{@waveform}` / `{@waveforms}` | forma de onda / formas de onda | f | |
| key (tonalidad musical) | `{@key}` / `{@keys}` | tonalidad / tonalidades | f | En frases. |
| Key (encabezado de columna) | `{@key_short}` | Key | f | Cabe en la columna angosta. |
| library | `{@library}` | biblioteca | f | |
| folder(s) | `{@folder}` / `{@folders}` | carpeta / carpetas | f | |
| stem(s) | `{@stem}` / `{@stems}` | stem / stems | m | Pistas separadas (voz, batería, bajo, otros). |

## Términos fijos (se escriben igual en todas las frases)

| Inglés | Español | Nota |
|---|---|---|
| BPM | BPM | Nunca "pulsos por minuto". |
| Camelot (1A, 8B…) | Camelot | Notación de tonalidad; no se traduce. |
| USB | USB | "stick" en inglés es "USB" en español. |
| drive | unidad | Disco o USB conectado. |
| eject | expulsar | |
| export / Send to USB | exportar / Enviar a USB | |
| import | importar | |
| analyze / analysis | analizar / análisis | |
| energy | energía | |
| rating | calificación | Estrellas. |
| genre | género | |
| artist | artista | |
| title | título | |
| label (sello) | sello | Sello discográfico. |
| remixer | remixer | |
| comment | comentario | |
| tag | etiqueta | |
| smart playlist | playlist inteligente | |
| duplicates | duplicados | |
| missing files | archivos faltantes | |
| library health | estado de la biblioteca | |
| grid check | revisión de grids | |
| purchases | compras | |
| backup / restore | copia de seguridad / restaurar | |
| undo / redo | deshacer / rehacer | |
| settings / preferences | preferencias | La ventana se llama "Preferences". |
| language | idioma | |
| player menu | menú del reproductor | Menú del CDJ. |
| tempo range | rango de tempo | |
| transition / mix | transición / mezcla | |
| harmonic | armónico | |
| hide missing | ocultar faltantes | |
| Link Export | Link Export | Nombre de función; no se traduce. |
| Master Tempo | Master Tempo | Nombre de función Pioneer. |
| Report bug | Reportar un error | |

## Se quedan en inglés (aceptados en el test)

Nombres de producto y de formatos: SpinList, ClubPlugins, rekordbox, Serato, CDJ, XDJ, OPUS-QUAD, OMNIS-DUO, OneLibrary, Pro DJ Link, Camelot, Master Tempo, AlphaTheta, Pioneer, macOS, Mac, Finder, Wi-Fi, Ethernet, MP3, WAV, AIFF, FLAC, M4A, AAC, ALAC, ID3, exFAT, FAT32, HFS+, APFS, USB, BPM, CSV, PDF, ZIP, DMG, ms, dB, RMS, VU, LD-1, MT, RGB, SQLite.
Nombres de función de Serato: crates, Smart crates, Flips. Nombre de función propia: Auto-cue, LINK EXPORT, SpinList pick (se traduce como "Selección de SpinList").
Términos DJ que los DJs dicen en inglés: cue, hot cue, memory cue, loop, grid, playlist, stems, remixer, Key (encabezado de columna), beat, breakdown, build, drop, outro, mix, matching, bitrate, firmware, acapella, instrumental.
La lista que usa el test está en `tests/i18n_test.py` (`ALLOWED_ENGLISH`); si agregas una palabra aquí, agrégala allá.

Los términos de la sección anterior (tema, playlist, cue…) nunca se escriben a mano en las frases: siempre con su ficha `{@…}`, y el test falla si aparecen sueltos.

## Estilo

- Tú, nunca vosotros: "Elige una unidad", "Arrastra los temas aquí". Para dirigirse a varios: "ustedes" (rara vez necesario).
- Imperativo para botones y acciones: "Exportar", "Analizar", "Cancelar". Infinitivo en etiquetas de botón; tú-imperativo en instrucciones ("Selecciona un tema").
- Frases cortas. Sin jerga innecesaria. Sin signos de exclamación salvo que el inglés los tenga.
- Signos de apertura ¿ ¡ siempre.
- Comillas tipográficas “ ” como en el inglés. Puntos suspensivos … igual que en el inglés.
- Fechas, números y horas salen del idioma elegido (por ejemplo 1,204 y 19 oct 2026); no se escriben a mano.
- Plurales con las reglas `one` / `other` de `es.json` ("1 tema", "2 temas").
- Mayúsculas como en español: solo la primera palabra de un título o botón lleva mayúscula inicial ("Enviar a USB", no "Enviar A USB").

## Referencias públicas y diferencias (20 de octubre de 2026)

Comparación de este glosario con fuentes públicas, leídas el 20 de octubre de 2026. No se cambió ninguna fila anterior; las recomendaciones están abajo y las decide el dueño. Reglas completas para el traductor: `Release_Tool/i18n_sync/styles/STYLE_es.md`.

Fuentes abiertas:
1. Microsoft, guía de estilo del español neutro (56 páginas): https://download.microsoft.com/download/4/3/1/431d9836-40dc-4f2b-aafc-def5c7b5d0f3/spa-neu-StyleGuide.pdf
2. Microsoft, guía de estilo del español de México (62 páginas): https://download.microsoft.com/download/9/0/1/9016efc5-6455-4a9d-ae78-ed3df93b2851/spa-mex-StyleGuide.pdf
3. Unicode CLDR, es-419 (cldr-json, rama main): https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/cldr-numbers-full/main/es-419/numbers.json (y currencies.json, cldr-dates-full/main/es-419/ca-gregorian.json, cldr-misc-full/main/es-419/listPatterns.json)
4. Manual de rekordbox 6.6.5 en español (247 páginas): https://cdn.rekordbox.com/files/20221004201932/rekordbox6.6.5_manual_ES.pdf
5. Sitio de rekordbox en español: https://rekordbox.com/es/
6. Notas de versión de Serato DJ 1.7.7 (idiomas: alemán, francés, español, portugués, japonés, chino simplificado): https://serato.com/dj/pro/downloads/1.7.7/releasenotes

No se pudo verificar: RAE (DLE, DPD) devolvió 403 y FundéuRAE no se puede descargar con nuestras herramientas, así que lo que dicen sobre playlist, plug-in, software y email queda "sin verificar". Las páginas de ayuda de Serato en español no se encontraron (403/404). La búsqueda de Microsoft Terminology es una página de Power BI y la lista completa es un ZIP; no se consultó término por término. El manual de rekordbox en español es de España (ordenador, "usted"): sirve para ver qué términos DJ traducen, no para copiar el registro.

| Nuestro término o regla | Qué dicen las referencias | Recomendación |
|---|---|---|
| track = tema | rekordbox (manual y sitio) usa "pista"; Microsoft no opina [4][5] | Mantener "tema" (decisión; "pista" ya es la pista de un DAW). Es la diferencia más grande con rekordbox. |
| playlist | rekordbox usa "lista de reproducción" en todo el manual [4][5]; RAE y Fundéu sin verificar | Mantener "playlist" (término DJ ya decidido). Riesgo: quien viene de rekordbox lee "lista de reproducción". |
| grid / beat grid / "rejilla de beats" | rekordbox deja "BPM / Grid" y "beatgrid" en inglés; no usa "cuadrícula" ni "rejilla" [4] | Mantener "grid". Cambiar la forma larga "rejilla de beats" por "beatgrid" (así lo escribe rekordbox). |
| loop | rekordbox traduce "bucle" en prosa y deja "Loop" en etiquetas; su sitio dice "bucles" [4][5] | Mantener "loop" (decisión; es la etiqueta que el DJ ve). |
| cue, hot cue, memory cue | rekordbox: "Hot Cue", "Memory Cue", "punto de cue" [4][5] | Mantener. |
| tonalidad (key) | rekordbox: "tonalidad", y deja "Key" en etiquetas como Key Sync [4][5] | Mantener. |
| forma de onda | rekordbox: "forma de onda" (unas 90 veces) [4] | Mantener. |
| biblioteca | rekordbox: "biblioteca" (y "Colección" para su propia colección) [4][5] | Mantener. |
| copia de seguridad / restaurar | rekordbox: "copia de seguridad", "restaurar" [4][5] | Mantener. |
| unidad (drive) | Microsoft: "unidad flash USB", "unidad C" [1]; rekordbox: "dispositivo de almacenamiento USB" [4] | Mantener "unidad" para discos; "USB" para el dispositivo de bolsillo. |
| analizar, importar, exportar | rekordbox: "Analizar la pista", "Importar", "Exportar" [4] | Mantener. |
| archivos faltantes | rekordbox: "archivos que faltan" y "Administrador de archivos faltantes" [4] | Mantener. |
| preferencias | rekordbox: ventana "Preferencias" [4] | Mantener. |
| tú (sin "usted") | Microsoft usa tú en Store, Skype, consumo y todo el marketing de producto; usted en Office, Exchange, nube y Dynamics [1 s3.3]; la guía de México recomienda tú [2]; rekordbox mezcla (tú en marketing, usted en facturación y manual) [4][5] | Mantener "tú". |
| "ustedes" (la app lo permite "rara vez"; el sitio nunca) | Microsoft no da regla sobre "ustedes" (que "vosotros" es solo de España es conocimiento general, no verificado en las fuentes) | Mantener; alinear la app con el sitio: evitar "ustedes". |
| correo (de lanzamiento) | Microsoft: "correo electrónico" y "cuenta de correo"; la guía de México tolera "email" en formas cortas [1][2] | Mantener "correo". |
| números en formato inglés (67.4%, 40,000) | CLDR es-419: decimal ".", miles ",", porcentaje sin espacio [3] | Mantener (coincide exactamente con es-419). En español de España sería distinto; no aplica. |
| fechas "19 de octubre de 2026" | CLDR es-419 largo: "d 'de' MMMM 'de' y"; medio "19 oct 2026" ("sept" para septiembre) [3] | Mantener (la app usa el formato medio del sistema). |
| dólares $10 / US$100 | CLDR es-419: símbolo de USD = "USD", símbolo estrecho "$" (el mismo del peso mexicano) [3]; "US$" no sale de CLDR | Mantener; usar "US$" en páginas de precios para que "$" no se lea como pesos. |
| comillas rectas " (sitio) / “ ” (app) | Microsoft usa comillas tipográficas en español y dice seguir el texto fuente; RAE prefiere « » [1 s5.1.14] | Mantener cada una como su inglés; no mezclar dentro de la misma pantalla. |
| mayúsculas | Microsoft: solo la primera palabra y los nombres propios en títulos, botones y menús; meses y días en minúscula [1 s5.1.5] | Mantener (revisar títulos del sitio). |
| "app" ("app standalone") | Microsoft: no abreviar "app" ni "info"; usar "aplicación", "información" [1 s3.1] | Cambiar en el texto corrido a "aplicación" (prioridad baja); "standalone" puede quedar. |
| plug-in con guion | Microsoft español no lo trata; RAE y Fundéu sin verificar | Mantener (sin verificar). |
| reproductores de DJ / reproductor | rekordbox: "reproductor DJ" [4] | Mantener (diferencia menor). |
| calificación (rating), stems, crate/smart crate | rekordbox en español no los usa; Serato en español sin verificar | Mantener (sin verificar). |
| gratis, prueba, política de privacidad, condiciones de uso | rekordbox: "gratis", "prueba gratuita", "Política de privacidad", "Condiciones de uso" [5] | Mantener; usar esos nombres para las páginas legales. |
