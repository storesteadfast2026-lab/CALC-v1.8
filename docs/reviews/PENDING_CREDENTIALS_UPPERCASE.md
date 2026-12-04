# Pendiente: credenciales en mayúsculas

Fecha: 2026-12-04 (Australia/Adelaide).

Estado: implementado localmente el 2026-12-04, tras autorización del usuario. Ver `INTERFACE_CHANGES_2026-12-04.md`.

Solicitud del usuario: «user and password must be in capital letters. internally wen goning to handle in upper cases al password and user. leave it as an pendant».

Comportamiento solicitado: usuario y contraseña en mayúsculas, también en su tratamiento interno.

Antes de implementar, revisar el alcance de los accesos afectados, la compatibilidad con usuarios existentes y posibles colisiones entre nombres de usuario. Acordar el tratamiento de contraseñas existentes: convertir una contraseña a mayúsculas cambia su significado y reduce las combinaciones posibles; los hashes existentes no permiten recuperar ni convertir la contraseña original. No guardar contraseñas en texto claro.

Decisión posterior del usuario: «Restablecer las claves actuales desde Administración».

Los usuarios existentes se convierten a mayúsculas mediante la migración 0002, con comprobación previa de colisiones. Los hashes actuales se conservan. Las contraseñas nuevas o restablecidas desde Administración se normalizan a mayúsculas antes de generar el hash. Hasta restablecerlas, las claves antiguas conservan su escritura original.
