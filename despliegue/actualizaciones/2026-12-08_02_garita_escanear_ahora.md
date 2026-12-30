# Garita: botón «Escanear ahora» y foto del código (08/12/2026)

No trae migraciones. Solo cambia la pantalla de la garita.

## Qué cambia

- **📸 Escanear ahora**: con la cámara abierta, el guardia apunta y pulsa el
  botón. Se toma el cuadro de ese instante a resolución completa y se lee de
  varias formas: completo, al centro y ampliado, normal e invertido. Lee
  códigos pequeños, lejanos o corridos a un lado. Si no encuentra el código,
  dice qué hacer: acercar el teléfono, subir el brillo, evitar reflejos.
- **🖼️ Foto del código**: abre la aplicación de cámara de la tableta, que
  enfoca mejor que el video en vivo. Se toma la foto del QR y se valida.
  Funciona aunque la cámara en vivo no abra. La foto se lee en la tableta y
  no se guarda ni se envía.
- **Lectura sola más robusta**: alterna el centro, el cuadro entero y un
  acercamiento, para leer el código aunque no esté en el recuadro.
- **Compatibilidad**: se quitó una forma de escribir el código que los
  navegadores antiguos de algunas tabletas no entienden y que podía dejar la
  cámara sin funcionar.
- **Para diagnosticar**:
  - Debajo del botón se ve la resolución de la cámara, qué lector usa y
    cuántas lecturas hace por segundo.
  - Si el resultado es «No autorizado», aparece el **código leído**: así se
    sabe si la cámara leyó bien y el problema es la autorización (vencida,
    de otro día, ya usada) o si la cámara no leyó.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Responda `s`. Debe terminar con «El sistema responde».

En la tableta: cierre la pestaña del sistema y ábrala otra vez. Si aun así
no aparece el botón «Escanear ahora», borre la caché de Chrome: ⋮ ›
Configuración › Privacidad › Borrar datos de navegación › «Archivos e
imágenes en caché».

## Qué probar

1. En **Garita**, pulse **📷 Cámara**. Debajo del video deben aparecer el
   botón **📸 Escanear ahora** y una línea gris como «Cámara 1280×720 ·
   lector … · N lecturas/s».
2. Con un permiso aprobado para hoy, muestre el QR desde el teléfono a unos
   15–25 cm y pulse **Escanear ahora**: debe salir «SALIDA AUTORIZADA».
3. Cierre la cámara, pulse **🖼️ Foto del código**, tome la foto del QR y
   acéptela: debe validarse igual.

## Si sigue sin validar

Anote lo que dice la pantalla y envíelo a TI:

- la línea gris debajo de la cámara (resolución, lector, lecturas/s);
- si sale «NO AUTORIZADO», el motivo y el «Código leído»;
- si «Escanear ahora» dice «No se encontró el código», pruebe con «Foto del
  código».
