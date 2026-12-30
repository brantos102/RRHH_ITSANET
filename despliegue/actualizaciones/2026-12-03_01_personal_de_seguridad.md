# Personal de seguridad: solo garita y personal temporal (03/12/2026)

Trae la migración `0025_seguridad_externa.sql`, que agrega a `users` la columna
`empresa_externa`. No borra ni cambia datos.

## Por qué

Los guardias del área Seguridad Corporativa son empleados de otra empresa:
sus vacaciones, permisos y datos laborales los lleva su empleador. Hasta hoy,
en el sistema se los trataba como personal propio:

- entraban a «Mi panel» y podían pedir vacaciones y permisos;
- se les devengaban días de vacaciones;
- se les pedía la ficha inicial (nacimiento, jefe, contacto de emergencia);
- contaban en la planilla, los tableros, las exportaciones y el informe de
  calidad de datos.

En el sistema solo deben hacer dos cosas: **habilitar la salida** de quien
tiene un permiso aprobado y **registrar al personal temporal**. Todo lo que
registran tiene que quedar a su nombre, para que lo auditen Talento Humano y
Finanzas (pagos).

## Qué cambia

- **El guardia solo puede usar la garita y el personal temporal.** Lo decide
  el servidor con una lista cerrada: cualquier otra cosa se le niega aunque
  escriba la dirección a mano. Al entrar va directo a la garita. Su menú tiene
  solo «Garita» y «Personal temporal», sin «Mi panel», chat, buscador de
  personas ni «Mi ficha». Esto vale para cualquier persona con rol «Guardia de
  seguridad», tenga el rol de antes o se le haya puesto desde «Usuarios».
- **Sin vacaciones ni ficha laboral.** Al guardia no se le devengan días, no
  se le carga saldo y no se le pide la ficha inicial.
- **Fuera de la planilla.** Los guardias dejan de contar en:
  - los tableros (personas activas, sin jefe, altas y bajas);
  - las exportaciones;
  - «Períodos del equipo»;
  - el informe de calidad de datos y la depuración;
  - las alertas de saldo;
  - la búsqueda de anfitrión de visitas.
- **Nueva sección Administración › Personal de seguridad**:
  - **Lista de guardias**, con empresa, sede, último ingreso y cuántos
    registros hicieron en 30 días. Se les puede cambiar la empresa y dar de
    baja (pierden el acceso al instante) o volver a habilitar.
  - **Habilitar un guardia**: pide solo cédula, nombre, correo (para el código
    de acceso), empresa de seguridad y sede.
  - **«Parecen del área de seguridad»**: muestra a quien está cargado como
    empleado o jefe con área o cargo de seguridad (guardia, vigilante…), con
    su saldo. Se marcan y se pasan a personal de seguridad con un motivo. No
    se borra nada: lo anterior queda como constancia. Quien tenga solicitudes
    en trámite o personas a cargo se resuelve primero.
  - **Registro de garita**: por fechas y por guardia, qué registró cada uno
    (salidas autorizadas, negadas, retornos, visitas, entradas y salidas del
    personal temporal), con descarga en **Excel o PDF** para Finanzas. Avisa
    si hay jornadas de personal temporal sin cerrar en el período.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Después, en el navegador: **Ctrl+F5** una vez.

## Qué hacer después (Talento Humano)

1. Abra **Administración › Personal de seguridad**.
2. Si aparece el recuadro ámbar «Cargados como personal de la empresa, pero
   parecen del área de seguridad», revise la lista:
   - Marque solo a los guardias de la contratista: si alguien de seguridad es
     personal propio, no lo marque.
   - Escriba la empresa de seguridad y el motivo, y pulse **Pasar a personal de
     seguridad**.
   - Si alguien aparece con «solicitudes en trámite», resuélvalas primero
     (aprobar, rechazar o eliminar) y vuelva a intentarlo.
3. En la lista de guardias, pulse **Empresa** en quien aparezca sin empresa.
4. Para un guardia nuevo, use **Habilitar un guardia**.

## Qué probar

1. Entre con la cédula de un guardia: debe llegar directo a **Garita**, con
   solo «Garita» y «Personal temporal» en el menú.
2. Con esa sesión, escriba en la barra del navegador
   `https://192.168.4.94:8444/dashboard.html`: debe volver a la garita.
3. Haga que el guardia registre la entrada de un temporal de prueba. En
   **Registro de garita** debe aparecer a su nombre y con su empresa.
4. Pulse **Excel** en el Registro de garita y ábralo: es el archivo para
   Finanzas.
5. En **Tableros**, «Personas activas» ya no incluye a los guardias.

## Protección de datos (LOPDP)

De los guardias se guarda lo mínimo: cédula, nombre, correo, sede, empresa y
lo que registran en la garita. Conviene informar a la empresa de seguridad,
por escrito, que el sistema registra esos datos y la actividad de sus guardias
en la garita, para qué (control de salidas y pagos del personal temporal) y
quién los ve (Talento Humano y Finanzas).
