# Cédula en segundos, lector externo y equipos para la garita (08/12/2026)

No trae migraciones. Solo cambia la garita y el personal temporal.

## Diagnóstico

La tableta de la garita es una **Hyundai Koral 10X3 con cámara de 5 MP**.
En esta gama la cámara suele ser de **foco fijo**: enfoca bien de lejos,
pero a 10–20 cm (donde se pone una cédula o un teléfono) la imagen sale
blanda. Además el procesador es modesto y el reconocimiento de texto (OCR)
tarda.

- Un **QR** es grande y de alto contraste: se lee aun con esa cámara.
- Las **tres líneas de letras** (MRZ) de la cédula son pequeñas: con foco
  fijo muchas veces no se pueden leer, por más software que se le ponga.
- El **QR del reverso de la cédula** trae solo el número de cédula, no los
  nombres. Los nombres solo están en las tres líneas (o en el anverso).

Además había un **fallo**: en el escáner de cédula, la búsqueda del QR
esperaba a que terminara la lectura de las líneas, que casi nunca termina en
esa tableta, y solo miraba el centro de la imagen (el QR va en una esquina).
Resultado: no leía nada. Corregido.

## Qué cambia

- **La cédula queda lista en menos de un segundo** con el QR del reverso. Se
  puede pulsar «Usar estos datos» enseguida:
  - si la persona ya está registrada como temporal, aparece con su nombre
    para marcar la jornada;
  - si es nueva, se abre el alta con la cédula puesta y solo se escribe el
    nombre una vez.

  Mientras tanto se sigue intentando leer las tres líneas y, si se logra,
  completa los nombres verificados.
- **«📷 Tomar foto (más nítida)»** en el escáner: usa la cámara completa con
  su enfoque, que da mejor imagen que el video. Se lee primero la franja de
  las tres líneas (rápido) y el QR de la foto se busca a fondo.
- **Lector externo listo para usar** (USB o Bluetooth): en la **garita**, lo
  que lee el lector se valida solo, sin tocar la pantalla. En **personal
  temporal**, pasar el QR de la cédula por el lector busca a la persona o
  abre el alta con su número. El sistema distingue el lector (escribe muy
  rápido) de una persona tecleando.

## Complementos recomendados para la garita

**Recomendado: un lector de códigos 2D («imager»).** Es lo que hace la
lectura rápida y segura:

- Lee el QR de salida desde la pantalla del teléfono en menos de un segundo,
  con cualquier luz.
- Lee el QR del reverso de la cédula, es decir, el número.
- Se conecta a la tableta por **Bluetooth** o por **USB con un adaptador
  OTG** y funciona como un teclado. No hay que instalar nada: el sistema ya
  lo reconoce.

Qué pedir al comprarlo:

- «Lector 2D» o «imager» que **lea códigos en pantallas de celular**. Un
  lector 1D o láser no sirve.
- Conexión **Bluetooth (modo teclado HID)** o **USB** con adaptador **OTG**
  al conector de la tableta.
- Mejor si es **de presentación** o trae **base**: lee solo al acercar el
  código, sin apretar gatillo.
- Que lea al menos QR. Otros formatos 2D (PDF417, Data Matrix) son un extra.

Precios de referencia (verificar en el mercado local):

| Tipo | Ejemplos de modelos | Precio aproximado (USD) |
|---|---|---|
| Lector 2D económico, inalámbrico | Netum, Eyoyo, Symcode (2D, Bluetooth) | 35–70 |
| Lector 2D de marca, de mostrador | Zebra DS2208, Honeywell Voyager 1470g | 120–200 |
| Lector 2D de marca, inalámbrico | Zebra DS2278, Honeywell Voyager 1472g | 200–300 |

Para una sola garita alcanza uno económico con base. Si se usará todo el día,
conviene uno de marca: dura más y lee mejor las pantallas.

**Opcional y barato: un soporte para la tableta** (o para la cédula) a una
distancia fija de unos 25–30 cm, y buena luz sin reflejos. Ayuda a que la
cámara de foco fijo lea el QR.

**No recomendado por ahora**:

- **Lectores de documentos con OCR de MRZ** (los de pasaporte): leen los
  nombres, pero cuestan varios cientos de dólares y requieren integración.
  Con el QR, la cédula queda lista y el nombre se escribe una sola vez por
  persona.
- **Cambiar de tableta** solo por la cámara. Si algún día se cambia, que
  tenga **cámara trasera con autoenfoque (AF)** de 8 MP o más.

## Comandos, uno por uno

En la terminal de VS Code conectada al servidor (`enicolalde@apps`):

```bash
cd ~/bryan/RRHH_ITSANET
```
```bash
bash despliegue/actualizar.sh
```

Responda `s`. Debe terminar con «El sistema responde». En la tableta, cierre
y vuelva a abrir la pestaña del sistema.

## Qué probar

1. **Personal temporal › Escanear**: ponga el **reverso** de una cédula
   frente a la cámara. En un segundo debe aparecer la cédula y habilitarse
   «Usar estos datos».
2. Si la persona es nueva, «Usar estos datos» abre el alta con la cédula:
   escriba el nombre y registre.
3. Pruebe **«📷 Tomar foto (más nítida)»** con la cédula sobre la mesa, con
   buena luz.
4. Con un **lector externo** conectado, en la garita pase el QR de un permiso
   sin tocar la pantalla: debe validarse solo.
