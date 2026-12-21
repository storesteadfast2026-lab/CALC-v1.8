# Propuesta móvil — 4 de diciembre de 2026

## Alternativa 3 aplicada al calculador

La alternativa 3 ya está implementada en `app/templates/freight/calculator.html` y `app/static/css/calculator-mobile.css`: formulario continuo, accesos a las tres secciones, productos verticales y resumen con Calcular fijo abajo. Se aplica hasta 760 px. El administrador Django conserva su diseño actual; las propuestas anteriores siguen siendo prototipos.

Se comprobaron anchos de 320, 360, 390 y 760 px sin desbordamiento horizontal, y 1366 px con la tabla de escritorio. Se verificaron el menú, añadir/quitar productos, validación del margen y presentación de resultados. Pasaron 31 pruebas existentes del calculador, opciones del cliente y cotizaciones guardadas.

`implemented-route.png`, `implemented-items.png` y `implemented-results.png` muestran la plantilla real con datos ficticios y respuestas simuladas. No son cotizaciones del servidor. `implementation-checks.json` registra las comprobaciones del navegador. Esta implementación local aún requiere despliegue mediante Toolkit.

Las secciones siguientes describen los prototipos previos.

## Alternativas del calculador en una sola página

`calculator-options.html` contiene tres alternativas: tarjetas apiladas, vista compacta y formulario continuo. Cada alternativa se muestra en tres posiciones de desplazamiento de la misma página: ruta, productos y resultados. Todas conservan las tres secciones en el mismo documento, con accesos que desplazan la página y Calcular siempre visible. No hay un asistente por pasos.

Las imágenes comparativas son `calculator-option-1.png`, `calculator-option-2.png` y `calculator-option-3.png`. Se verificaron las nueve vistas a 360 px, sin desplazamiento horizontal, además del menú y añadir un producto. Son propuestas visuales y no calculan ni guardan datos. Recomendación de diseño: opción 1 por la separación clara entre secciones; opción 2 prioriza reducir desplazamiento y opción 3 una lectura continua.

Abrir `index.html` en un navegador. El tablero muestra seis pantallas. Cada enlace **Abrir pantalla** permite probar una vista a tamaño completo, también desde un celular si se sirve este directorio por HTTP.

## Alcance

- Frontend: ruta y opciones, productos y dimensiones, resultados.
- Django: inicio del administrador, transportistas y servicios, configuración del transportista.
- Propuesta: formularios en una columna, productos y resultados en tarjetas, menú plegable y acciones principales accesibles abajo.
- Las pantallas tienen desplazamiento vertical dentro del teléfono; las imágenes muestran solo la primera parte.
- No se modificó la aplicación, la base de datos, los permisos ni el servidor.
- Es un prototipo visual: no calcula, guarda ni consulta datos. Las cantidades, precios y estados de resultado vacíos no representan una cotización. Los valores de configuración y nombres usados como referencia proceden de capturas históricas del proyecto; no confirman el estado del servidor. Las casillas ilustran controles, no su configuración vigente.
- Los campos actuales se conservan. Ocultar o bloquear campos importados, asunto del informe anterior, queda fuera de esta propuesta.

## Fuentes del proyecto

Se revisaron el README y el código local. El diseño mantiene las identidades del calculador (azul y dorado) y de Django (azul verdoso).

- `app/templates/freight/calculator.html`: campos, opciones, productos y resultados del calculador.
- `app/static/css/app.css`: colores y disposición responsive existente; la tabla de productos requiere desplazamiento horizontal.
- `app/templates/saved_estimates/_result_actions.html`: Save, Saved quotations y New calculation, sujetos a la configuración y permisos actuales.
- `app/templates/admin/base_site.html`: administrador y navegación.
- `app/apps/carriers/admin.py`: listado y edición de transportistas/servicios; metadatos de combustible de solo lectura.
- `app/apps/carriers/models.py`: campos de ClientCarrierConfig.
- `tmp/pdfs/django_admin_manual/admin_home_full.png` y `carrier_configs.png`: referencias visuales históricas, subordinadas al código actual.

Las tarjetas de transportistas y el formulario agrupado son una propuesta de presentación móvil, no una captura de funcionalidad ya implementada. Las acciones no desarrolladas muestran un aviso de demostración.

## Archivos

- `frontend.png`: tres mockups del calculador.
- `django.png`: tres mockups del administrador.
- `index.html`: prototipo autónomo, sin dependencias externas.

La carpeta `.browser-profile` es temporal de la revisión visual; no forma parte del prototipo para compartir.
