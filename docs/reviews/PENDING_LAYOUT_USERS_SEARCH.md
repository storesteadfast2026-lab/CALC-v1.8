# Pendientes: diseño, usuarios y búsquedas

Fecha: 2026-12-04 (Australia/Adelaide).

Estado: implementado localmente el 2026-12-04 tras la solicitud posterior «has esos cambios». Detalle y comprobaciones en `INTERFACE_CHANGES_2026-12-04.md`. Se conserva debajo el registro original.

## 1. Calculador al reducir la ventana

Corregir la distribución cuando se reduce el ancho de la ventana: la sección Shipment pierde su forma y requiere desplazamiento horizontal. Revisar también los campos de ruta y las acciones de resultados en tamaños intermedios entre escritorio y celular.

Fuente: comentario del usuario sobre `section#calculator-items` y captura de `http://192.168.16.120:8018/`.

## 2. Usuarios: código de cliente y fecha de creación

Añadir un filtro por código de cliente (por ejemplo, STH o ABC), en lugar de utilizar el nombre del cliente.

Añadir una columna con la fecha de creación del usuario. Interpretación pendiente de confirmar al implementar: el usuario escribió «added a title option when they were created»; podría referirse además a un filtro u ordenación por esa fecha.

Fuente: comentario del usuario sobre la lista de usuarios en `http://localhost:8018/admin/auth/user/`.

## 3. Búsqueda mientras se escribe

Los campos destinados a buscar deben comenzar a filtrar automáticamente mientras se escribe, sin exigir pulsar Search. El usuario solicita este comportamiento para todos los campos de búsqueda. Al implementar, revisar el alcance de cada buscador y conservar permisos, filtros existentes y resultados entre páginas.

Fuente: comentario del usuario sobre `input#searchbar` y su indicación de aplicar el comportamiento a todos los cuadros relacionados con búsquedas.

## 4. Ocultar los botones «+ Add» de los menús

Ocultar los enlaces «+ Add» de todos los menús laterales del administrador Django. El usuario marcó el enlace junto a Users y pidió ocultar este tipo de botones en todos los menús.

Fuente: dos comentarios del usuario en `http://localhost:8018/admin/carriers/carrier/`, sobre `table > tbody > tr.model-user > td`. El alcance señalado corresponde a los accesos de los menús; no se ha solicitado eliminar las funciones de creación ni los botones del contenido principal, como Add carrier o Add service.

Estado: pendiente; no aplicado.

## 5. Enter y autoguardado configurable

Evitar que pulsar Enter al trabajar en una opción o campo guarde automáticamente el formulario. Añadir autoguardado cada 5 minutos, con intervalo programable desde la configuración de la propia plataforma.

Fuente: solicitud directa del usuario del 2026-12-04. La pantalla abierta como contexto era `/admin/imports/ftpimportschedule/1/change/`; el usuario expresó el comportamiento de forma general, no limitado explícitamente a ese formulario.

Al implementar, concretar dónde se configura el intervalo y qué formularios admiten autoguardado. Conservar validación y permisos; revisar especialmente los formularios que disparan operaciones además de guardar datos, y el tratamiento de cambios simultáneos o errores de guardado.

Estado: pendiente; no aplicado. Los 5 minutos son el intervalo inicial solicitado.

Actualización: los puntos 1–5 ya están implementados. La fecha de creación tiene columna y filtro. El autoguardado se configura en Authentication and access → Interface settings; las excepciones que requieren guardado manual se detallan en el informe de implementación.
