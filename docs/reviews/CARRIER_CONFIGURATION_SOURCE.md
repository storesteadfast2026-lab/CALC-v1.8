# Add configuration en Carriers

Decisión confirmada el 17 de diciembre de 2026, punto 2 de la auditoría.

- **Carriers** configura las condiciones del perfil. Al abrir **Add configuration** desde un servicio, **Carrier service** queda fijo. El formulario omite **Client** y **Customer code**.
- **Add configuration** toma la cuenta de origen del par activo y vinculado de **Rates** y **Zones**. Para el perfil nuevo guarda esa cuenta en `client` y su código en `customer_code`, siguiendo la convención del alta de rutas operativas. El alta requiere una sola cuenta de origen identificable. Cada combinación de cuenta de origen y servicio admite un perfil.
- **Customers** asigna los perfiles a los clientes. Varios clientes pueden usar el mismo perfil. Para una cotización de un perfil compartido, la calculadora usa los archivos de la cuenta de origen y el código del **Customer** que cotiza. El caso acordado fue **BAB** con **KTI GENERAL**.
- Al editar un perfil, se conservan `client` y `customer_code`. El cálculo que usa **Freight Rates** sigue leyendo `customer_code`. El motor operativo determina la **Ratecard** inicial a partir de **Carrier** y **Service**. Las importaciones y el cálculo mantienen sus flujos.

Referencias del acuerdo y del código

- [Reunión con Rhys](RHYS_RECORDING_603.md#L51) y [handoff del 17 de diciembre](../handoff/daily/HANDOFF_2026-12-17_0734.md#L49).
- [Alta de rutas operativas](../../app/apps/imports/management/commands/load_uploaded_rate_sources.py#L36) y [selección del par activo](../../app/apps/imports/services/ratecard_operational.py#L103).
- [Formulario de Carriers](../../app/apps/carriers/admin.py) y [cálculo de un perfil compartido](../../app/apps/freight/services/calculator.py#L249).
