# Changelog

Todos los cambios notables de este proyecto se documentan en este fichero.

El formato se basa en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/)
y el proyecto sigue [Versionado Semántico](https://semver.org/lang/es/).

## [Unreleased]

### Corregido

- **Orden de las métricas**: los reportes listan las métricas en el orden del registro; antes
  cambiaba entre ejecuciones según `PYTHONHASHSEED`.
- **Puntuación de calidad avanzada**: cuenta cada entidad una vez, ponderada por su peor nivel
  (1 en `high`, 0.5 en `medium`), en lugar de `100 - 30 * pares (entidad, métrica) / entidades`.
  Es coherente con la puntuación básica y no depende del número de métricas activas.
- **Evaluación de clases**: las clases solo se evalúan con métricas de clase (`lcom4`,
  `advanced_coupling`, `lines_of_code`); un método complejo ya no señala también a su clase.
- **LCOM4 en interfaces**: los métodos abstractos y los stubs de `ABC` y `Protocol` ya no forman
  componentes propios; una interfaz sin métodos concretos tiene LCOM4 = 0.
- **Acoplamiento entre módulos**: las métricas de acoplamiento (CBO, RFC, MPC) ya no cuentan
  las llamadas a métodos de la propia clase, y el Fan-In se calcula desde un grafo de llamadas
  sin estado.
- **Codificaciones del parser**: corrección en la lectura de ficheros con distintas codificaciones
  y en la gestión de errores del parser.
- **Coincidencia de patrones glob**: corrección del matching de patrones de archivos y del
  recuento de ficheros fallidos.
- **Imports**: el parser gestiona correctamente `ImportFrom.level` nulo.
- **Umbrales personalizados**: los umbrales personalizados y sin tipo se respetan en la
  clasificación de métricas.
- **Seguridad del reporte HTML**: se escapan los datos no confiables y se elimina un XSS
  en la búsqueda.
- **Reporters de consola y JSON**: salida coherente entre reporters y manejadores de registro corregidos.
- **Barras de progreso**: se escriben en `stderr`, así que ya no contaminan el reporte al
  redirigir `stdout`.
- **Reporte HTML en móvil**: la página ya no se ensancha más que la pantalla, las tablas de
  métricas no quedan recortadas y un sidebar colapsado en escritorio no deja el contenido sin
  ancho. Los saltos a una sección ya no la dejan bajo la cabecera.
- **Perfil `permissive`**: el README y la ayuda del reporte HTML decían que usaba umbrales
  `low`; usa `medium` escalado por 1.5.

### Cambiado

- **Umbrales de `design_complexity`**: pasan de 2/5/10 a 5/10/20, la escala de McCabe para v(G)
  (límite 10 por función). Con `medium = 5` se marcaba en torno al 23 % de las funciones normales.
- **Reporte de consola**: todos los textos están en español, como el resto de PyPex.
- **Experiencia de usuario de los reporters**: mejoras de UX en el reporte HTML, incluida la
  barra lateral en móvil, y uso seguro del almacenamiento del navegador.
- **Iconos SVG**: `SVGIconManager` carga los iconos desde el paquete `pypex.assets` con
  `importlib.resources` en lugar de rutas relativas a `__file__`, de modo que funciona igual
  desde el árbol de fuentes y desde un wheel instalado.
- **Documentación**: el README, la configuración de ejemplo y la documentación de métricas
  se alinean con el comportamiento real del CLI y de los reporters.
- **Metadatos del paquete**: se añaden las URL de página principal y de incidencias.
- **Hook de pre-commit**: `ruff-pre-commit` usa la misma versión (`v0.17.3`) que el entorno de desarrollo.

### Eliminado

- Código muerto: el método `ResultsProcessor._generate_advanced_recommendations`, sin uso.

### CI

- Nuevo job `Build & Wheel Smoke Test`: construye el wheel, comprueba que incluye los
  recursos estáticos (`scripts.js`, `styles.css` e iconos SVG), lo instala en un entorno
  aislado y ejecuta `pypex --version` y un análisis HTML de prueba.
- El workflow de GitHub Pages crea `.nojekyll` para que se sirva el `index.html` generado.

## [1.0.0] - Versión inicial

### Añadido

- Análisis de 16 métricas de complejidad, tamaño, acoplamiento, cohesión y diseño para código Python,
  con umbrales configurables (perfiles `strict`, `normal` y `permissive`).
- Interfaz de línea de comandos `pypex` con los subcomandos `analyze` y `thresholds`.
- Reporters de consola (con cuatro niveles de verbosidad), JSON y HTML autocontenido,
  con navegación por árbol de paquetes, búsqueda y documentación integrada de métricas.
- Configuración mediante fichero YAML o JSON.
- Suite de tests unitarios, de integración y de referencia (golden).
