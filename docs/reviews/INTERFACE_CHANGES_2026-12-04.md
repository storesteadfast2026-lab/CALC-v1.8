# Cambios de interfaz y credenciales

Fecha: 2026-12-04, Australia/Adelaide. Aplicación local; sin despliegue remoto.

Fuente: solicitudes del usuario en este chat y sus comentarios sobre la calculadora, Users y los enlaces Add del menú. Autorización final: «has esos cambios y los delas mayusculas cambia las claves a mayusculas tambien». Para las claves existentes eligió «Restablecer las claves actuales desde Administración».

## Funcionamiento

1. La calculadora adapta Shipment a tarjetas y una columna en tamaños intermedios. En escritorio amplio conserva la tabla.
2. Users incorpora filtro Customer code, columna Date joined y filtro de fecha. El código se obtiene del cliente asignado o los clientes seleccionados; una cuenta con acceso a todos los clientes no equivale a una asignación individual.
3. Los buscadores de formularios GET de Administración consultan al servidor 400 ms después de escribir. Conservan los filtros enviados por el formulario y vuelven a la primera página. Los autocompletados y formularios de edición conservan sus propios controles. No se navega si hay cambios pendientes en el formulario editable reconocido.
4. Se ocultan los enlaces Add del menú lateral y del índice. Los botones de creación del contenido principal siguen disponibles.
5. Enter en campos de formularios POST de Administración pasa al siguiente campo de texto editable y visible, sin guardar. Omite campos ocultos, deshabilitados y de solo lectura; en el último permanece allí. Los botones explícitos, áreas de texto y acceso conservan su comportamiento.
6. Authentication and access → Interface settings permite activar/desactivar el autoguardado y elegir entre 1 y 120 minutos; valor inicial: 5. Solo guarda formularios existentes reconocidos cuando cambian y la pestaña está visible. Incluye el editor de transportistas. Validación, permisos y registro normal del Admin siguen aplicándose. Un cambio concurrente rechaza el guardado y exige recargar/revisar.

Las altas, nuevos registros relacionados, archivos, eliminaciones, cuentas, permisos y la configuración del intervalo requieren Save manual. Los botones de importación/ejecución no se disparan desde el autoguardado. No hay autoguardado de la cotización del frontend. El intervalo se lee al cargar la página: recargar las pestañas abiertas después de cambiarlo.

## Usuarios y claves

La migración `authentication_gateway.0002_interfacesettings` crea la configuración y convierte los nombres actuales a mayúsculas. Aborta ante colisiones o nombres que superarían 150 caracteres. No altera los hashes de contraseña ni promueve cuentas.

Las altas/ediciones de usuarios y los cambios de contraseña del Admin normalizan a mayúsculas antes de validar y guardar. El comando propio `create_calculator_user` también lo hace. Los comandos nativos de Django y las llamadas directas a `User.set_password()` no se han modificado: deben recibir credenciales ya normalizadas cuando se utilicen por programación.

Para convertir una clave actual: Administration → Users → abrir usuario → enlace de cambio de contraseña → introducir y confirmar una nueva clave → guardar. Administrators solo pueden restablecer cuentas que ya tienen autorización para gestionar; las cuentas Super User requieren un Super User. No es posible convertir un hash existente a mayúsculas.

Mientras no se restablezcan, las contraseñas antiguas siguen aceptando su escritura exacta. Las nuevas se comparan usando mayúsculas. Los campos de contraseña siguen enmascarados; no se guarda texto claro.

La migración ya se aplicó a la base local: comprobados cinco hashes antes/después, idénticos. El servidor remoto no se modificó; su despliegue deberá ejecutar las migraciones.

## Verificación

- 51 pruebas de `apps.authentication_gateway`: correctas. Incluyen claves antiguas/nuevas, restablecimiento, filtros, permisos, validación de intervalo, guardado válido, rechazo de altas relacionadas y conflicto entre ediciones.
- Django system check correcto; `makemigrations --check --dry-run` sin cambios pendientes de generar.
- JavaScript nuevo: comprobación sintáctica con Node correcta.
- Navegador con formulario de prueba y scripts reales: Enter bloqueado, usuario convertido a mayúsculas, intervalo de 300000 ms, cero envíos sin cambios, guardado con cambios y aviso de conflicto. Respuestas de guardado simuladas; la persistencia real se comprueba en las pruebas Django. Evidencia en `output/admin-interface-browser-check.json`.
- Navegador con plantilla real y respuestas de cotización simuladas: anchos 320, 360, 390, 760, 800, 1035, 1200 y 1366 sin desbordamiento horizontal; añadir/quitar artículos, margen y resultados comprobados. Las respuestas simuladas verifican interfaz, no exactitud de tarifas. Evidencia en `output/mobile-mockups/implementation-checks.json`.
- Suite general en Windows: 704 pruebas, 5 omitidas, 3 fallos y 1 error. Se repitieron esas cuatro pruebas en Linux: dos pasan (archivo temporal Excel y registro FTP); quedan dos fallos fuera del módulo modificado. No se afirma que la suite completa esté correcta.
- Fallos reproducidos en Linux: `ChannelTests.test_paired_diagnostic_is_read_only_and_shows_carrier_coverage` espera el texto “Read-only diagnostic”, ausente en la respuesta; `IsolationTests.test_nothing_that_quotes_imports_the_walker` detecta la importación de `ratecard_walk` en `freight/tests/test_operational_ratecards.py`. Se documentan sin corregirlos fuera del alcance.

Fuentes de implementación: `app/apps/authentication_gateway/{credentials,admin_interface,admin_site,admin,models}.py`, migración 0002, `app/apps/carriers/admin.py`, `app/static/js/{credentials,admin_interface}.js`, `app/static/css/{calculator-mobile,admin_interface}.css` y `app/apps/authentication_gateway/tests/test_interface.py`.

## Ajuste de Enter

Interface settings incluye Enter moves to next field, activado inicialmente. Al desactivarlo, Enter permanece en el campo sin guardar. Recargar las páginas abiertas tras cambiarlo. Migración 0003 aplicada en local. Verificado en navegador: avance, exclusión de campos ocultos/deshabilitados/de solo lectura, permanencia en el último y opción desactivada. Las 51 pruebas del módulo pasan.


## Iconos de relaciones

Se ocultan los accesos de editar (lápiz), añadir (+) y ver (ojo) junto a los selectores de relaciones en Administración. El selector sigue disponible; los permisos no cambian.


## Menú Freight zones

Freight zones se muestra bajo Locations en el índice y menú de Administración. Se conserva su modelo, URL y permisos originales. Comprobado que aparece en Locations y no en Rates.


## Acceso directo a Interface settings

El enlace del menú abre directamente la configuración única (registro 1). La URL antigua de lista redirige al mismo formulario, respetando permisos. Comprobados enlace y redirección; 51 pruebas del módulo correctas.
