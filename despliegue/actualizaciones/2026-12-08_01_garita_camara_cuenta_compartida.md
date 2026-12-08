# Garita: cámara, cuenta compartida y borrar personal temporal (08/12/2026)

Trae la migración `0026_garita_compartida.sql`: una tabla nueva
(`miembros_garita`) y columnas nuevas en `users`, `sesiones`, `access_logs` y
`jornadas_temporales`. No borra ni cambia datos.

## Qué cambia

### 1. La cámara de la tableta lee de verdad

- **Lee en cualquier tableta.** Antes solo leía con el lector que traen
  algunos navegadores (BarcodeDetector); en iPad, Firefox y muchas tabletas
  Android la cámara no servía. Ahora, si el navegador no lo trae, usa un
  lector propio (jsQR), copiado en el servidor y que funciona sin internet.
- **Mejor imagen.** Pide resolución alta y enfoque continuo. Si la cámara
  tiene linterna, aparece el botón **🔦 Linterna**; si hay más de una
  cámara, aparece **🔄 Cambiar cámara**, y la elegida se recuerda en la
  tableta.
- **La cámara queda abierta.** Lee un código, muestra el resultado y, al
  pulsar «Continuar», sigue leyendo: ya no hay que abrirla por cada persona.
  El mismo código no se valida dos veces seguidas por error. Un recuadro
  marca dónde apuntar.
- **Sin teclado en pantalla.** En la tableta, el campo de texto ya no toma el
  foco solo, así que el teclado no aparece ni tapa la cámara. El lector de
  mano (USB o Bluetooth) sigue funcionando en un computador.
- **Escanear cédula** (personal temporal):
  - se lee **sola** en cuanto las tres líneas con «<<<» del reverso están
    dentro del recuadro, sin pulsar «Leer ahora»;
  - lee solo esa franja, por eso tarda pocos segundos;
  - tiene linterna y cambio de cámara;
  - tolera el error más común del OCR, que es contar mal los «<<<<».

### 2. Cuenta de garita compartida (guardias que rotan)

- Talento Humano crea **una cuenta para la tableta de la garita**: en
  Administración › Personal de seguridad, marque **«Cuenta de garita
  compartida»**. Pide estos datos:
  - el nombre de la garita (p. ej. «Garita Matriz»);
  - la cédula del responsable de la contratista, que es con la que se entra;
  - un correo que se pueda abrir desde la garita, porque ahí llega el código;
  - la empresa y la sede.
- Al empezar el turno, la tableta pregunta **«¿Quién está de turno?»**. Cada
  guardia toca su nombre; la primera vez lo escribe una sola vez (la cédula es
  opcional).
- Arriba queda la franja **«De turno: Fulano»**, con los botones «Cambiar de
  guardia» y «Terminar mi turno».
- **Sin guardia de turno, la cuenta no registra nada.** Cada salida, retorno,
  visita y entrada o salida de personal temporal guarda la cuenta **y** el
  guardia de turno.
- En **Registro de garita**, el resumen y el Excel/PDF muestran el **guardia
  de turno** de cada registro.
- En la lista de guardias, cada cuenta compartida muestra a sus guardias.
  **+ Agregar** carga uno por adelantado y **×** lo da de baja; si estaba de
  turno, la tableta vuelve a preguntar quién está.
- Las cuentas personales de guardia siguen funcionando igual que antes.

### 3. Borrar personal temporal ingresado por error

- En **Personal temporal**, cada persona tiene el botón **Borrar**. Pide un
  motivo (p. ej. «cédula mal escrita», «registrado dos veces»).
- **La garita** solo puede borrar a quien registró **hoy** y que no tiene
  jornadas de días anteriores: corrige el error al momento sin poder tocar
  horas ya trabajadas, que son las que se pagan.
- **Talento Humano** puede borrar siempre. Si la persona tiene jornadas de
  otros días, el sistema avisa que esas horas desaparecen del informe para
  Finanzas y pide confirmar.
- Todo borrado queda en la bitácora con una copia de lo borrado: datos,
  jornadas, quién, cuándo, por qué y el guardia de turno.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Responda `s` cuando pregunte. Debe terminar con «El sistema responde».

Después, **en la tableta de la garita**, abra el sistema y recargue la página
sin caché: en Chrome, menú ⋮ › Configuración › Privacidad › Borrar datos de
navegación › «Archivos e imágenes en caché»; o cierre y vuelva a abrir la
pestaña. En un computador basta **Ctrl+F5**.

## Qué probar

1. **Cuenta compartida.** En Administración › Personal de seguridad, marque
   «Cuenta de garita compartida» y créela. Entre con esa cédula en la
   tableta: debe preguntar «¿Quién está de turno?». Escriba un nombre de
   prueba: arriba debe aparecer «De turno: …».
2. **Cámara.** En Garita, pulse **📷 Cámara** y apunte el QR de una salida
   autorizada al recuadro: debe validarse solo. Pulse «Continuar» y apunte
   otro: debe seguir leyendo sin volver a abrir la cámara.
3. **Cédula.** En Personal temporal › Escanear, ponga el reverso de una
   cédula con las tres líneas dentro del recuadro: debe leerse sola.
4. **Borrar.** Registre un temporal de prueba y pulse **Borrar** con un
   motivo: debe desaparecer.
5. **Registro de garita.** En Administración › Personal de seguridad ›
   Registro de garita, lo de las pruebas debe aparecer con el nombre del
   guardia de turno.

## Si la cámara no abre

- Debe entrar por **https://192.168.4.94:8444**. Con `http://` el navegador
  no ofrece la cámara.
- Si dice que no tiene permiso: toque el candado junto a la dirección ›
  Permisos › Cámara › Permitir.
- Si dice que la cámara está ocupada: cierre otras aplicaciones que la usen
  (por ejemplo, la cámara de la tableta).
