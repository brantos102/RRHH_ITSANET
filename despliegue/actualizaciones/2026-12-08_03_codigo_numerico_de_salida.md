# Código numérico de salida (8 dígitos) y cámara para pantallas (08/12/2026)

Trae la migración `0027_codigo_de_salida.sql`, con una tabla nueva
(`codigos_salida`). No cambia ni borra datos.

## Por qué

La cámara de algunas tabletas de garita no logra leer el QR que el
colaborador muestra en su teléfono: no enfoca, tiene poca resolución o el
brillo de la pantalla lo lava. El QR está bien (el sistema lo lee sin
problema de una imagen nítida); el problema es la imagen de la cámara.

## Qué cambia

- **Cada permiso aprobado tiene un código de 8 dígitos**, además del QR:
  - El colaborador lo ve **debajo de su QR** en el sistema, con el texto «Si
    la cámara de garita no lo lee, dé este número al guardia», y también le
    llega en el **correo de aprobación**.
  - El guardia lo escribe en el campo de la garita (en la tableta se abre el
    teclado de números) y pulsa **Validar**. Sirve escrito «1234 5678»,
    «1234-5678» o «12345678».
  - Vale **exactamente lo mismo que el QR**: mismas fechas, mismas horas,
    salida y retorno, «ya usado» y la misma bitácora, a nombre del guardia
    (y del guardia de turno en una cuenta compartida).
- **Contra quien pruebe números al azar**:
  - Solo valen los códigos de permisos aprobados y vigentes.
  - Tras 10 códigos equivocados en 15 minutos, esa garita queda en pausa
    15 minutos y se avisa de que alguien podría estar probando.
  - Cada intento queda registrado.
- **Cámara**:
  - «Escanear ahora» toma, cuando la tableta lo permite (Chrome en Android),
    una **foto a la resolución completa del sensor**, que es mejor que un
    cuadro del video.
  - Se agregó un tratamiento de la imagen (más contraste y suavizado) que,
    medido con imágenes degradadas, rescata el QR filmado desde una pantalla
    (las rayas que aparecen al fotografiar un monitor).
  - Si aun así no lee, la pantalla sugiere escribir el código de 8 dígitos.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Responda `s`. Debe terminar con «El sistema responde». Después cierre y
vuelva a abrir la pestaña del sistema en la tableta y en los teléfonos.

## Qué probar

1. Con la cuenta de un colaborador que tenga un permiso aprobado para hoy,
   abra «Mis solicitudes» › ver código QR: debajo debe aparecer un número
   como **9483 7141**.
2. En la tableta de la garita, toque el campo «QR o código de 8 dígitos»:
   debe abrirse el teclado de números. Escriba el número y pulse
   **Validar**: «SALIDA AUTORIZADA».
3. Escriba el mismo número otra vez: debe registrar el **retorno**, igual
   que con el QR.
4. Escriba un número inventado: «Ese código de 8 dígitos no corresponde a
   ningún permiso».

Los permisos aprobados antes de esta actualización también tienen su
número: se crea la primera vez que el colaborador abre su QR.
