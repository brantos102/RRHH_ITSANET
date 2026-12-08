# Cambiar cédula desde el sistema y «¿por qué no le llega el código?» (23/11/2026)

No trae migraciones.

## Por qué

Se cambió la cédula de una persona directamente en la base y no le llegaba
el código. La pantalla de ingreso muestra «Enviamos un código… a **su correo
institucional**» exista o no la cédula: así nadie puede averiguar quién está
registrado. **Si en vez del correo enmascarado (`ab•••@…`) sale «su correo
institucional», el sistema NO envió nada**: no encontró la cédula, la ficha
está inactiva o no tiene correo.

La causa más común al cambiar la cédula a mano: **DBeaver en modo de
confirmación manual**. El cambio se ve en DBeaver, pero el sistema no lo ve
hasta pulsar **Commit** (o Ctrl+Alt+Shift+C / icono de confirmar).

## Qué cambia

- **Ficha de la persona › «Cambiar cédula»** (Talento Humano). Pide la cédula
  correcta y el motivo. Valida el dígito verificador, que no sea de otra
  persona, cierra sus sesiones, anula los códigos pedidos con la anterior,
  deja la anterior y la nueva en la bitácora y le avisa por correo (solo
  con los últimos 4 dígitos). **Ya no hace falta tocar la base para esto.**
- **Administración › Correo del sistema › «¿Por qué no le llega el código a
  alguien?»**: escriba la cédula con la que intenta entrar y muestra, paso a
  paso, qué falla: si la cédula existe, si la ficha está activa, si tiene
  correo, si pidió demasiados códigos (bloqueo de una hora) y si el último
  código salió, falló o el sistema está en modo de prueba. Con lo que hay
  que hacer en cada caso.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Después, en el navegador: **Ctrl+F5** una vez.

### Si quiere revisar en la base (opcional)

Por qué no salieron los últimos códigos (no muestra cédulas ni correos):

```bash
sudo mysql rrhh -e "SELECT created_at, accion, JSON_UNQUOTE(JSON_EXTRACT(detalle,'$.motivo')) AS motivo FROM audit_logs WHERE accion IN ('otp_enviado','otp_cedula_no_registrada','otp_error_envio') ORDER BY id DESC LIMIT 5;"
```

`motivo` = `sin_usuario` (la cédula no existe: el cambio no se guardó o se
escribió distinta), `inactivo` o `sin_correo`.

Si la cédula nueva está guardada (cambie `NUEVA` por la cédula; debe salir
una fila con 10 dígitos, `activo` 1 y `tiene_correo` 1):

```bash
sudo mysql rrhh -e "SELECT CHAR_LENGTH(cedula) AS digitos, activo, email IS NOT NULL AS tiene_correo FROM users WHERE cedula='NUEVA';"
```

## Qué probar

1. Administración › Correo del sistema › escriba la cédula de la persona →
   **Revisar**. Debe decir qué paso falla.
2. Si dice «No hay ninguna persona registrada con esa cédula»: abra su ficha
   (búsquela por nombre en Colaboradores) › **Cambiar cédula** → la correcta
   y el motivo.
3. Vuelva a **Revisar**: todo en verde salvo, quizá, «No consta ningún
   código enviado». Pídale que solicite el código: ahora la pantalla debe
   mostrar su correo enmascarado.
4. En **Últimos envíos** debe aparecer «Código de acceso: ••••••» con
   «Salió».
