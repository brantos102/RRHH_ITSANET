# Garita: usuario y contraseña, temporales en hora pico y visitas rápidas (08/12/2026)

Trae la migración `0028_garita_usuario_y_visitas.sql`. Solo **agrega
columnas** (no borra ni cambia datos):

- en `users`: `usuario`, `contrasena_hash`, `contrasena_temporal` y
  `acceso_solicitado_en`;
- en `visitors`: `tipo_visita` y `placa`.

## Qué cambia

### 1. Guardias con usuario y contraseña

Los guardias son personal externo y muchos no tienen correo de la empresa.

- **Ingreso**: en la pantalla de inicio, botón «🛡️ Personal de garita:
  ingresar con usuario y contraseña».
- **Alta por Talento Humano** (Administración › Seguridad):
  - Al dar de alta un guardia se puede poner **usuario y contraseña
    temporal** en vez de correo. El nombre completo y la cédula se registran
    como siempre.
  - En la tabla de guardias, el botón **«Contraseña»** (o «Dar usuario»)
    asigna o restablece la contraseña. Eso cierra sus sesiones abiertas y lo
    desbloquea si se había bloqueado.
- **Solicitud del guardia nuevo**: en el ingreso de garita, «Soy guardia
  nuevo». Llena nombre, cédula, empresa de seguridad, sede, usuario y
  contraseña.
  - La cuenta queda **inactiva** hasta que Talento Humano la apruebe en
    Administración › Seguridad › «Solicitudes de acceso».
  - **Aprobar**: la cuenta se activa.
  - **Rechazar**: la solicitud se borra.
  - Talento Humano de la sede recibe un aviso.
- **Cambio obligatorio**: con una contraseña temporal, el sistema obliga a
  cambiarla en el primer ingreso.
- **Seguridad**:
  - **Contraseña**: mínimo 8 caracteres, con letras y números. No puede
    contener el usuario ni la cédula.
  - **Cifrado**: se guarda con scrypt y nunca en claro.
  - **Bloqueo**: tras 5 intentos fallidos el usuario queda bloqueado 15
    minutos. El mensaje de error no revela si el usuario existe.
  - **Registro**: cada ingreso, intento fallido, solicitud, aprobación y
    cambio queda en la bitácora.
  - **Límite de solicitudes**: máximo 5 por hora y equipo, y 20 pendientes
    en total por hora.
- **Correo**: el ingreso con correo y código sigue igual para quien ya lo
  usa.

### 2. Personal temporal más rápido

- **Registro manual más claro**:
  - «Viene de parte de» (agencia o empresa que lo envía) y «Trabajará
    para» (área, cliente o labor).
  - Ambos campos sugieren lo que más se ha escrito, para no teclearlo cada
    vez.
- **Entrada en el mismo paso**: «Registrar su entrada ahora» viene marcado.
  - La hora la pone el sistema.
  - Si la persona entró antes (fila en la hora pico), el guardia cambia la
    hora. Solo vale una hora de hoy, nunca futura ni de más de 16 horas
    atrás.
- **Búsqueda para la hora pico**:
  - Filtros «Dentro ahora» (para las salidas) y «Por entrar».
  - Escribir parte de la cédula y pulsar **Enter**: si queda una sola
    persona, se registra su entrada o su salida al instante.
- **Escaneo**: al escanear la cédula (cámara o lector externo) de alguien ya
  registrado, se marca directamente su entrada o su salida. Si es nuevo, se
  abre el registro con sus datos.
- **🕒 Otra hora**: en cada fila, registrar la entrada o la salida con la hora
  real.
- **«Deshacer»**: tras cada movimiento aparece un aviso con «Deshacer», por si
  se tocó a la persona equivocada.
  - Vale 10 minutos y solo para quien lo registró; Talento Humano puede
    siempre.
  - Queda en la bitácora.

### 3. Visitas rápidas

- **«¿Quién llega?»**: Courier / retiro (Tramaco, Servientrega…), Cliente,
  Proveedor, Evaluación / auditoría u Otro.
  - El motivo se propone solo y se puede cambiar.
  - Para el courier, «¿A quién visita?» es opcional.
- **Empresa**: sugiere las que más vienen.
- **Placa**: campo nuevo para la placa del vehículo.
- **Quien ya vino antes** (por ejemplo, el mensajero de todos los días): al
  poner o escanear su cédula se completan nombre, empresa, teléfono, placa y
  tipo de su última visita. El guardia solo revisa y confirma.
- **Salida con un escaneo**: si una visita está dentro y se escanea su cédula
  con el lector externo, se registra su salida.
- **Lista**: en «Visitas dentro» se ven el tipo y la placa.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Responda `s`. Debe terminar con «El sistema responde». Después cierre y
vuelva a abrir la pestaña del sistema en la tableta de garita y en los
equipos de Talento Humano.

## Qué probar

1. **Usuario de garita** (Talento Humano): en Administración › Seguridad,
   dé de alta un guardia de prueba con usuario (por ejemplo `prueba.garita`)
   y una contraseña temporal como `Inicio2026`, sin correo.
2. **Primer ingreso** (tableta): en el inicio, «Personal de garita», ingrese
   con ese usuario. Debe pedir cambiar la contraseña. Cámbiela y debe abrir
   la garita.
3. **Bloqueo**: ingrese 5 veces con la contraseña equivocada. La sexta debe
   decir que espere 15 minutos. En Administración › Seguridad, «Contraseña»,
   ponga una nueva: debe poder entrar al momento (y cambiarla otra vez).
4. **Solicitud de guardia nuevo**: «Soy guardia nuevo», llene los datos y
   envíe.
   - Mientras no se apruebe, no puede entrar.
   - En Administración › Seguridad aparece en «Solicitudes de acceso»:
     apruébela y pruebe el ingreso.
5. **Personal temporal**:
   - «+ Registrar» a una persona con «Registrar su entrada ahora»: debe
     quedar «Dentro».
   - En la búsqueda escriba 4 dígitos de su cédula y pulse Enter: debe
     registrar su salida.
   - Pulse «Deshacer»: vuelve a «Dentro».
6. **🕒 en una fila**: registre la salida con una hora anterior. Una hora
   futura debe rechazarse.
7. **Visita courier**:
   - «+ Registrar» en Visitas, elija «📦 Courier / retiro», cédula, nombre,
     empresa y placa.
   - En «Visitas dentro» deben verse el tipo y la placa.
   - Si hay lector externo, escanee su cédula: registra su salida.
   - Vuelva a registrarla: los datos se completan solos.
8. **Borrar la prueba**: dé de baja al guardia de prueba en Administración ›
   Seguridad.
