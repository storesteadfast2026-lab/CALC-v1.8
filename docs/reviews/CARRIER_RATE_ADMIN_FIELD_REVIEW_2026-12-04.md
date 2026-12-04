# Revisión de campos de carriers y rates — 4 de diciembre de 2026

Alcance: validar campo por campo antes de una futura simplificación del administrador Django. Este informe no modifica formularios, modelos, tarifas, permisos ni datos.

Evidencia: código local en `main`, HEAD `6bf91ffc8437100600fe7ac070fda80e28011594`, VERSION `v1.8.30`, con cambios locales previos. No se ha consultado el servidor ni su base de datos. Por tanto, «se usa» describe el comportamiento del código inspeccionado, no confirma los valores o las fuentes activas en producción.

## Resultado principal

El cálculo operativo no depende exclusivamente de las rate cards. Antes de recorrerlas filtra servicios usando la configuración; después puede añadir overlength, uprate y handling. Por eso no corresponde ocultar todas las opciones de configuración suponiendo que ya no intervienen.

Hay dos rutas: si existe una pareja RATES/ZONES explícitamente activada para el cálculo, se usa el motor operativo; si no existe, se usa el motor antiguo basado en FreightRate/FreightZone. Una pareja operativa sin FUEL disponible no produce cotización operativa: no vuelve automáticamente al motor antiguo. Las recomendaciones de ocultar campos antiguos se limitan a la pantalla habitual en modo operativo; hay que conservar acceso técnico para la ruta antigua mientras siga disponible.

Fuentes: [selección del motor y ruta antigua](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:217), [motor operativo](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/operational_ratecards.py:32), [activación explícita](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/ratecard_operational.py).

## Criterio de origen y edición

Cada fila distingue procedencia, efecto y edición propuesta. «Importado» indica lo que escribe el código de importación; sin consultar la base de producción no prueba de dónde procede cada registro concreto ni si alguien lo cambió después.

- **Dato de una fuente importada vigente:** ocultar de la edición habitual; mostrar solo lectura cuando ayude a explicar el resultado. Corregir en la fuente y volver a importar.
- **Ajuste independiente que afecta al cálculo, elegibilidad o validación:** permitir edición. Que se inicializara desde el Excel antiguo no significa que RATES/ZONES lo suministren hoy.
- **Campo sin efecto en el motor operativo:** ocultar de su formulario habitual. Conservar el dato y el acceso técnico que necesite el motor antiguo.
- **Identidad, valores derivados y trazabilidad:** solo lectura en registros existentes; no son ajustes manuales de precio.

La columna «Edición propuesta en modo operativo» concreta la recomendación por campo. «Editable» significa que aporta al comportamiento comprobado; no que sea obligatorio ofrecerlo en la pantalla principal. Estas decisiones son una propuesta para la interfaz, todavía sin implementar. Ocultar un campo no apaga su valor guardado.

### Qué actualiza cada importación

1. **Excel antiguo completo:** FuelSurcharge inicializa la configuración; ZONES y RATES llenan FreightZone/FreightRate; SettingFlags aporta handling y cargos antiguos de tailgate. Una nueva ejecución puede sobrescribir ajustes manuales de configuración. Lee valores de Excel guardados, no recalcula sus fórmulas.
2. **RATES/ZONES operativos actuales:** escriben RateCardLine y ZoneSourceRow. No actualizan los interruptores ni Uprate/Handling de ClientCarrierConfig, ni las tablas FreightRate/FreightZone antiguas.
3. **FUEL activo:** suministra el combustible operativo y sus procesos de aplicación actualizan la copia de Fuel levy y sus metadatos.
4. **Alta de rutas demostradas:** crea configuraciones ausentes con valores predeterminados e inactivas; esos valores no se extraen de columnas RATES/ZONES.
5. **Overlength externo:** el comando de Excel inserta bandas constantes definidas en Python. Su documentación cita el workbook, pero el método no lee esas celdas en ejecución. Es una tabla independiente que hoy afecta al cálculo.

Fuentes de procedencia: [importación Excel y valores guardados](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:84), [configuración FuelSurcharge](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:196), [ZONES antiguo](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:245), [RATES antiguo](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:278), [tailgate antiguo](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:314), [bandas constantes](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/import_sth_excel.py:335), [carga operativa](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/rate_source_load.py:300), [configuraciones predeterminadas](C:/Docker-Projects/Calc-v1.8/app/apps/imports/management/commands/load_uploaded_rate_sources.py:36), [copia de FUEL](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/fuel.py:992).

Las tablas siguientes siguen el orden de los campos en cada formulario de edición, de arriba hacia abajo. La numeración empieza de nuevo en cada formulario. En las tablas de servicios integradas dentro de Carriers, los campos aparecen como columnas de izquierda a derecha y el transportista lo determina la fila padre.

## Client carrier configs: los 26 campos

Inventario y exposición actual: [modelo](C:/Docker-Projects/Calc-v1.8/app/apps/carriers/models.py:38), [administrador](C:/Docker-Projects/Calc-v1.8/app/apps/carriers/admin.py:236). Actualmente el formulario muestra los campos del modelo; solo los tres metadatos de combustible son de solo lectura y aparecen al final, después de Active.

| N.º | Campo de Django | Origen del valor / ¿se importa? | Función comprobada | Edición propuesta en modo operativo |
|---|---|---|---|---|
| 1 | Client (`client`) | Contexto del cliente elegido al importar; no es una columna de tarifa. | Selecciona la configuración del cliente y sus fuentes. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 2 | Carrier service (`carrier_service`) | Relación creada con los códigos de FuelSurcharge H/J; no la actualiza la carga operativa. | Identifica carrier/servicio y la ruta operativa admitida. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 3 | Customer code (`customer_code`) | Constante STH en el importador antiguo; el alta de rutas usa el código del cliente. No viene de RATES operativo. | Filtra FreightRate antiguo. El caso operativo usa por defecto `STH`; no recibe este campo. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 4 | Ratecard (`ratecard`) | Excel antiguo: FuelSurcharge I. No se sincroniza desde RATES operativo. | No selecciona la raíz del motor operativo: esta depende de carrier/servicio. Sigue vinculando configuraciones con los procesos de sincronización de combustible. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 5 | Fuel levy (`fuel_levy`) | Excel antiguo: FuelSurcharge K como inicio; después puede actualizarse desde FUEL activo. | Porcentaje usado por el motor antiguo. El operativo lee el archivo FUEL activo. La importación sigue actualizando esta copia. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 6 | Extra surcharge (`extra_surcharge`) | Excel antiguo: FuelSurcharge L. No lo actualiza RATES operativo. | Se suma al porcentaje de combustible antiguo. No se aplica en `_calculate_operational`. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 7 | Uprate (`uprate`) | Excel antiguo: FuelSurcharge M. No lo actualiza RATES operativo. | En ambos motores añade un porcentaje al subtotal antes de handling. En operativo el subtotal incluye el total recorrido y el overlength externo. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 8 | Cubic conversion (`cubic_conversion`) | Excel antiguo: FuelSurcharge P. Los factores de las tarjetas operativas son otra fuente. | Calcula el peso/unidades facturables antiguos. En operativo sigue afectando al detalle `chargeable_weight` y a validaciones; el recorrido calcula cargos con los factores de las tarjetas. | Editable en sección avanzada: afecta al peso mostrado y validación; comprobar coherencia con los factores importados. |
| 9 | Tailgate enabled (`tailgate_enabled`) | Excel antiguo: FuelSurcharge N. No lo actualiza RATES operativo. | Excluye este servicio cuando el pedido requiere tailgate y la opción está desmarcada. El cargo operativo procede del recorrido de tarjetas. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 10 | Warehouse handling enabled (`warehouse_handling_enabled`) | Excel antiguo: FuelSurcharge O. No lo actualiza RATES operativo. | Activa el cargo fijo externo en ambos motores. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 11 | Fixed handling charge (`fixed_handling_charge`) | Excel antiguo: SettingFlags E20, copiado a cada configuración. No viene de RATES operativo. | Importe sumado después del uprate cuando se habilita handling. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 12 | Hand unload enabled (`hand_unload_enabled`) | Excel antiguo: FuelSurcharge T. No lo actualiza RATES operativo. | En operativo pasa `hand_unload=True` al caso que evalúa las reglas de las tarjetas. Es una condición fijada por configuración, no una selección recibida del pedido. En antiguo activa su cálculo específico. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 13 | Subzone enabled (`subzone_enabled`) | Excel antiguo: FuelSurcharge U. No lo actualiza ZONES operativo. | Solo decide si se conserva la subzona en la búsqueda antigua. El operativo obtiene subzona de su fuente ZONES sin consultar este interruptor. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 14 | Area enabled (`area_enabled`) | Excel antiguo: FuelSurcharge V. No lo actualiza ZONES operativo. | Solo controla el área en la búsqueda antigua. No se pasa al caso operativo. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 15 | Overlength enabled (`overlength_enabled`) | Excel antiguo: FuelSurcharge W. No lo actualiza RATES operativo. | Activa un cargo adicional de CarrierOverlengthBreak, también después del recorrido operativo. Si la banda necesaria falta o es ambigua, el servicio no se cotiza. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 16 | Pallet enabled (`pallet_enabled`) | Excel antiguo: FuelSurcharge R. No lo actualiza RATES operativo. | Permite participar si hay al menos un pallet según el umbral del código. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 17 | Carton enabled (`carton_enabled`) | Excel antiguo: FuelSurcharge S. No lo actualiza RATES operativo. | Permite participar si hay al menos un carton según el umbral del código. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 18 | Zone enabled (`zone_enabled`) | Excel antiguo: FuelSurcharge AB. No lo actualiza ZONES operativo. | Controla la resolución de zonas antigua. No desactiva las zonas del motor operativo. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 19 | Postcode zones enabled (`postcode_zones_enabled`) | Excel antiguo: FuelSurcharge AD. No lo actualiza ZONES operativo. | Permite fallback por postcode en la búsqueda antigua, excepto TEAMEX. El operativo tiene su propia resolución. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 20 | Empty rate enabled (`empty_rate_enabled`) | Excel antiguo: FuelSurcharge AC. No lo actualiza RATES operativo. | Se conserva/importa desde Excel, pero no se encontró lectura en el cálculo de ninguno de los dos motores. | Ocultar en modo operativo; conservar dato y acceso técnico antiguo si corresponde. |
| 21 | Base status (`base_status`) | Excel antiguo: índice 25 de la fila, columna Z; vacío pasa a L. El alta de rutas nuevas usa X. | Debe valer exactamente `L` para participar, además de Active. Cualquier otro valor excluye el servicio. | Solo lectura: bloqueo adicional derivado. Mantener Active como ajuste editable; no cambiar ni unificar valores automáticamente. |
| 22 | Order ready rule (`order_ready_rule`) | Derivado en Python: CUST recibe WOODVILLE_NORTH_ONLY; los demás GOOD. No importa la fórmula de Q: la lee en una variable sin usarla. | Solo `WOODVILLE_NORTH_ONLY` restringe: exige suburb `WOODVILLE NORTH`. `GOOD` y los demás textos no añaden comprobación de preparación del pedido. | Editable como regla de destino con opciones controladas; solo WOODVILLE_NORTH_ONLY restringe hoy. |
| 23 | Active (`active`) | Derivado de base_status == L al importar Excel; el alta de rutas nuevas lo fija en False. | Apaga/enciende esta configuración, sujeto a Base status y al resto de filtros. | Editable: ajuste independiente con efecto comprobado; RATES/ZONES no lo mantienen. |
| 24 | Fuel levy source (`fuel_levy_source`) | Generado por el proceso: LEGACY_WORKBOOK o etiqueta de la fuente FUEL aplicada. | Procedencia de la copia de combustible de esta configuración. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 25 | Fuel levy updated at (`fuel_levy_updated_at`) | Fecha generada por el proceso al importar/aplicar combustible; no una celda. | Fecha de actualización de esa copia. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |
| 26 | Fuel data file (`fuel_data_file`) | Referencia generada al aplicar FUEL; None en la importación inicial del workbook. | Archivo asociado a esa copia; también aparece en la trazabilidad de cotizaciones antiguas. | Solo lectura: identidad, dato de origen o trazabilidad; no ajuste manual operativo. |

Fuentes de comportamiento: [controles comunes](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:415), [ajustes posteriores a tarjetas](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:331), [búsqueda antigua de zonas/tarifas](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:432), [datos enviados al recorrido](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/operational_ratecards.py:63), [raíces y caso operativo](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/ratecard_walk.py:26), [sincronización de combustible](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/fuel.py:994), [validación con factor cúbico](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/ratecard_validate.py:168).

## Carriers y sus servicios: 7 campos

Fuentes: [modelos](C:/Docker-Projects/Calc-v1.8/app/apps/carriers/models.py:6), [formularios y tabla](C:/Docker-Projects/Calc-v1.8/app/apps/carriers/admin.py:17), [selección de configuraciones](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:234), [servicios operativos admitidos](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/operational_ratecards.py:57).

### Carrier — 3 campos

| N.º | Modelo / campo | Origen del valor / ¿se importa? | Función comprobada | Edición propuesta en modo operativo |
|---|---|---|---|---|
| 1 | Carrier / `code` | Código extraído del workbook antiguo (FuelSurcharge/ZONES/RATES); también puede crearse por alta de rutas constantes. | Identifica el transportista y sus rutas; integra claves antiguas. | Solo lectura en esta revisión de cálculo; la gestión del catálogo se trata aparte. |
| 2 | Carrier / `name` | Inicializado como copia del código, no como nombre leído de una columna; se conserva si ya existe. | Nombre visible del transportista. | Solo lectura en esta revisión de cálculo; la gestión del catálogo se trata aparte. |
| 3 | Carrier / `active` | Valor predeterminado True del modelo o del alta de rutas; no leído de una columna de archivo. | Está en el formulario, pero el calculador inspeccionado no filtra por este valor. | Ocultar como ajuste de cálculo: el calculador no lo comprueba. |

### Carrier service — 4 campos

Orden del formulario independiente del servicio; en la tabla integrada de Carriers se omite el campo padre `carrier`.

| N.º | Modelo / campo | Origen del valor / ¿se importa? | Función comprobada | Edición propuesta en modo operativo |
|---|---|---|---|---|
| 1 | CarrierService / `carrier` | Relación creada a partir del código del carrier; en el inline la determina el padre. | Relación con el transportista. | Solo lectura en esta revisión de cálculo; la gestión del catálogo se trata aparte. |
| 2 | CarrierService / `service_code` | Código extraído del workbook antiguo (FuelSurcharge/ZONES/RATES); también puede crearse por alta de rutas constantes. | Selecciona servicio/ruta y participa en claves. | Solo lectura en esta revisión de cálculo; la gestión del catálogo se trata aparte. |
| 3 | CarrierService / `service_name` | Inicializado como copia del código, no como nombre leído de una columna; se conserva si ya existe. | Nombre descriptivo visible. | Solo lectura en esta revisión de cálculo; la gestión del catálogo se trata aparte. |
| 4 | CarrierService / `active` | Valor predeterminado True del modelo o del alta de rutas; no leído de una columna de archivo. | El calculador no filtra por este valor; comprueba el Active de ClientCarrierConfig. | Ocultar como ajuste de cálculo: el calculador no lo comprueba. |

CarrierService no aparece como módulo separado del administrador: se gestiona desde Carriers. El inline de ClientCarrierConfig dentro del servicio ya es de solo lectura. Esto no equivale a quitar los formularios de configuración independientes.

## Rates: pantallas y sus 41 campos

Fuentes de inventario: [modelos de rates](C:/Docker-Projects/Calc-v1.8/app/apps/rates/models.py), [administrador de rates](C:/Docker-Projects/Calc-v1.8/app/apps/rates/admin.py).

### Freight zones — 11 campos

El motor operativo usa ZoneSourceRow, no esta tabla. FreightZone sigue siendo fuente del motor antiguo y además se consulta para bloquear ciertas reversiones de postcodes. Ocultar el módulo en modo operativo es una propuesta de interfaz; no autoriza borrar registros.

| N.º | Campo | Origen del valor / ¿se importa? | Edición propuesta en modo operativo |
|---|---|---|---|
| 1 | `client` | Contexto del cliente elegido al importar. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 2 | `carrier_service` | Excel antiguo: ZONES D/E, resueltos a una relación. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 3 | `suburb` | Excel antiguo: ZONES F. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 4 | `state` | Excel antiguo: ZONES G. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 5 | `postcode` | Excel antiguo: ZONES H. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 6 | `zone` | Excel antiguo: ZONES I. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 7 | `subzone` | Excel antiguo: ZONES J. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 8 | `area` | Excel antiguo: ZONES K. No se actualiza desde ZONES operativo. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 9 | `lookup_key_suburb` | Clave calculada en Python con los datos importados; se regenera al guardar. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 10 | `lookup_key_postcode` | Clave calculada en Python con los datos importados; se regenera al guardar. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |
| 11 | `source_row` | Número de fila generado al recorrer ZONES antiguo; no un dato editable de zona. | Ocultar módulo en modo operativo; solo lectura en consulta técnica de datos importados/derivados. |

Fuentes: [resolución antigua](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:432), [fuente operativa de zonas](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/operational_ratecards.py:14), [dependencia de postcodes](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/postcodes.py:627).

### Freight rates — 19 campos

Esta tabla ya está oculta del índice mediante `has_module_permission=False`. Eso no elimina sus registros ni constituye por sí solo un bloqueo de todas sus URLs. No es RateCardLine: el motor operativo no usa FreightRate.

| N.º | Campo | Origen del valor / ¿se importa? | Edición propuesta en modo operativo |
|---|---|---|---|
| 1 | `client` | Contexto del cliente elegido al importar. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 2 | `carrier_service` | Excel antiguo: RATES C/D, resueltos a una relación. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 3 | `zone` | Excel antiguo: RATES E. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 4 | `subzone` | Excel antiguo: RATES F. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 5 | `area` | Excel antiguo: RATES G. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 6 | `weight_break` | Excel antiguo: RATES H. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 7 | `freight_type` | Excel antiguo: RATES I. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 8 | `customer_code` | Excel antiguo: RATES R. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 9 | `minimum_charge` | Excel antiguo: RATES J. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 10 | `basic_charge` | Excel antiguo: RATES K. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 11 | `per_subsequent_basic` | Excel antiguo: RATES L. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 12 | `per_kg` | Excel antiguo: RATES M. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 13 | `overweight_charge` | Excel antiguo: RATES N. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 14 | `remote_charge` | Excel antiguo: RATES O. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 15 | `offshore_charge` | Excel antiguo: RATES P. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 16 | `overlength_charge` | Excel antiguo: RATES Q. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 17 | `margin` | Excel antiguo: RATES S. No se actualiza desde RATES operativo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 18 | `lookup_key` | Clave calculada en Python con los datos importados; se regenera al guardar. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |
| 19 | `source_row` | Número de fila generado al recorrer RATES antiguo. | Mantener oculto en modo operativo; solo lectura técnica. Correcciones de datos por la fuente antigua. |

Fuentes: [búsqueda](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:465), [fórmula antigua](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:506), [cargos antiguos](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:265). Se buscaron además referencias a los campos sin uso en la aplicación, excluyendo migraciones y pruebas.

### Carrier tailgate charges — 5 campos

La tabla monetaria antigua no se consulta en la ruta operativa. Eso no vuelve obsoletos los interruptores Tailgate enabled / Hand unload enabled de la configuración.

| N.º | Campo | Origen del valor / ¿se importa? | Edición propuesta en modo operativo |
|---|---|---|---|
| 1 | `client` | Contexto del cliente elegido al importar. | Ocultar módulo en modo operativo; solo lectura técnica de los cargos importados antiguos. |
| 2 | `carrier` | Excel antiguo: SettingFlags C, filas 34 a 52. | Ocultar módulo en modo operativo; solo lectura técnica de los cargos importados antiguos. |
| 3 | `minimum_charge` | Excel antiguo: SettingFlags E, filas 34 a 52. | Ocultar módulo en modo operativo; solo lectura técnica de los cargos importados antiguos. |
| 4 | `per_subsequent_charge` | Excel antiguo: SettingFlags F, filas 34 a 52. | Ocultar módulo en modo operativo; solo lectura técnica de los cargos importados antiguos. |
| 5 | `hand_unload_charge` | Excel antiguo: SettingFlags G, filas 34 a 52. | Ocultar módulo en modo operativo; solo lectura técnica de los cargos importados antiguos. |

Fuentes: [llamadas en la ruta antigua](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:266), [fórmulas de tailgate y descarga manual](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/tailgate_calculator.py:5). La ruta operativa calcula estas condiciones mediante el recorrido de tarjetas y no llama a esos helpers.

### Carrier overlength breaks — 6 campos

Esta tabla sí interviene en ambos motores cuando Overlength enabled está activo. No ocultar el módulo como tabla antigua sin uso.

| N.º | Campo | Origen del valor / ¿se importa? | Edición propuesta en modo operativo |
|---|---|---|---|
| 1 | `client` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Solo lectura en registros existentes: identidad de la banda. |
| 2 | `carrier` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Solo lectura en registros existentes: identidad de la banda. |
| 3 | `tier` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Solo lectura en registros existentes: identidad de la banda. |
| 4 | `length_from_m` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Editable: ajuste independiente de bandas/cargos que interviene en ambos motores. |
| 5 | `length_to_m` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Editable: ajuste independiente de bandas/cargos que interviene en ambos motores. |
| 6 | `charge` | Constante/contexto del método import_overlength para STH/TEAMEX; no lee celdas ni RATES en ejecución. | Editable: ajuste independiente de bandas/cargos que interviene en ambos motores. |

Fuentes: [selección de banda](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:193), [aplicación operativa](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/calculator.py:350), [validación de bandas](C:/Docker-Projects/Calc-v1.8/app/apps/rates/models.py:72).

## Rate cards operativas: diferencia que debe mostrar la interfaz

RateCardLine y ZoneSourceRow son filas importadas/versionadas, distintas de FreightRate/FreightZone. Sus columnas forman parte del procedimiento de cálculo y de la trazabilidad; no se propone suprimir columnas del archivo ni alterar el esquema por esta revisión de pantallas. La carga/revisión se realiza mediante los controles de fuentes de Rates/Zones. Ocultar FreightRate no elimina ni desactiva las rate cards operativas.

Fuentes: [construcción de fuentes operativas](C:/Docker-Projects/Calc-v1.8/app/apps/freight/services/operational_ratecards.py:14), [mapeo de columnas](C:/Docker-Projects/Calc-v1.8/app/apps/imports/services/ratecard_walk.py:133), [controles de carga](C:/Docker-Projects/Calc-v1.8/app/apps/imports/admin_ratecards.py).

## Propuesta para una implementación posterior

1. Aplicar la columna de edición campo por campo: ocultar lo ajeno al motor operativo, dejar datos importados/derivados en solo lectura y permitir los ajustes independientes con efecto comprobado.
2. En Client carrier configs, permitir Uprate, Cubic conversion en avanzado, Tailgate, Warehouse handling, Fixed handling, Hand unload, Overlength, Pallet, Carton, Order ready rule y Active. Proceden en parte de la inicialización antigua, pero no los mantiene la importación operativa; sus valores todavía cambian el comportamiento. No presentarlos como valores leídos de RATES actuales.
3. Mostrar identidad, Ratecard, combustible y metadatos solo lectura; ocultar Customer code, Extra surcharge, Subzone, Area, Zone, Postcode zones y Empty rate del formulario operativo. Mantener Base status solo lectura y no modificar su valor automáticamente.
4. Mantener FreightZone/FreightRate/CarrierTailgateCharge fuera de la edición operativa: provienen del workbook antiguo y no son las fuentes operativas actuales. Proteger su consulta técnica frente a edición accidental. En CarrierOverlengthBreak permitir límites e importe; proteger identidad de bandas existentes.
5. Para datos operativos importados, corregir archivos RATES/ZONES/FUEL mediante su flujo de importación. Para configuración independiente, guardar en la plataforma. Advertir en una futura importación del workbook completo que puede volver a escribir ajustes manuales.
6. Tratar aparte la gestión del catálogo de carriers, la ausencia de efecto de sus Active y la unificación de Base status/Active. No se implementa nada de eso en este informe.

Antes de aplicar estas recomendaciones al servidor falta confirmar qué clientes tienen una pareja operativa activa y qué configuración/cargos guardados usan. Este informe no demuestra duplicación real de cargos ni propone ponerlos a cero: documenta que ambos mecanismos pueden intervenir y que habría que contrastarlos con las tarjetas y datos efectivos.

## Comprobación realizada

Se inventariaron los campos declarados de siete modelos (74 campos explícitos, sin los identificadores automáticos), se revisó su exposición en Django y se siguieron sus lecturas en cálculo, importación de combustible, validación operativa y postcodes. No se ejecutaron pruebas funcionales ni cotizaciones contra producción. El resultado es una revisión estática con recomendaciones; la pantalla sigue sin cambios.
