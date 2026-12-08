/* La cámara de la tableta de la garita: abrirla bien y leer códigos QR.

   Lo que fallaba en la tableta de seguridad:
   - Solo se leía con BarcodeDetector, que Safari (iPad), Firefox y muchas
     tabletas Android no traen: ahí la cámara no servía. Ahora, si no está,
     se usa jsQR, copiado en vendor/jsqr (funciona sin internet).
   - Se pedía la cámara sin resolución ni enfoque: muchas tabletas abren a
     640×480 con enfoque fijo y un QR en la pantalla de un celular no se lee.
     Ahora se pide 1280×720 (o 1920×1080 para la cédula), enfoque continuo y
     se ofrece linterna si la cámara la tiene.
   - Se leía cada 400 ms aunque la lectura anterior no hubiera terminado, y
     siempre el fotograma completo. Ahora se lee sin solaparse, el centro
     del cuadro (donde se apunta) y más seguido.
   - La cámara elegida (delantera o trasera) se recuerda en este equipo.

   Nada sale del navegador: los fotogramas se leen aquí y no se guardan. */

const CLAVE_CAMARA = "rrhh.camara";
let cargaJsQR = null;

function leerPreferida() {
  try { return localStorage.getItem(CLAVE_CAMARA) || null; } catch { return null; }
}
function guardarPreferida(id) {
  try { if (id) localStorage.setItem(CLAVE_CAMARA, id); } catch { /* sin almacenamiento */ }
}

export const camaraDisponible = () => window.isSecureContext && !!navigator.mediaDevices?.getUserMedia;

/** Abre la cámara en el <video> dado. Devuelve un control con linterna,
    cambio de cámara y detener. Lanza un Error con mensaje en castellano. */
export async function abrirCamara(video, { alta = false } = {}) {
  if (!window.isSecureContext) {
    throw new Error("La cámara solo funciona con HTTPS. Entre por https:// o use el escáner de mano.");
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("Este navegador no permite usar la cámara. Use Chrome o el escáner de mano.");
  }
  video.setAttribute("playsinline", "");
  video.setAttribute("autoplay", "");
  video.muted = true;

  const control = { flujo: null, pista: null, linterna: false, tieneLinterna: false, camaras: [] };
  const medidas = alta ? { width: { ideal: 1920 }, height: { ideal: 1080 } }
                       : { width: { ideal: 1280 }, height: { ideal: 720 } };

  async function encender(deviceId) {
    control.flujo?.getTracks().forEach((t) => t.stop());
    const intentos = [
      deviceId ? { deviceId: { exact: deviceId }, ...medidas } : null,
      { facingMode: { ideal: "environment" }, ...medidas },
      { facingMode: { ideal: "environment" } },
      true,
    ].filter(Boolean);
    let ultimo;
    for (const video_ of intentos) {
      try {
        control.flujo = await navigator.mediaDevices.getUserMedia({ video: video_, audio: false });
        break;
      } catch (err) {
        ultimo = err;
        if (err?.name === "NotAllowedError" || err?.name === "SecurityError") break;
      }
    }
    if (!control.flujo) {
      throw new Error(ultimo?.name === "NotAllowedError"
        ? "El navegador no tiene permiso para usar la cámara. Toque el candado junto a la dirección y permita la cámara."
        : ultimo?.name === "NotReadableError"
          ? "La cámara está ocupada por otra aplicación. Ciérrela y vuelva a intentar."
          : "No se pudo abrir la cámara de este equipo.");
    }
    control.pista = control.flujo.getVideoTracks()[0];
    const cap = control.pista.getCapabilities?.() || {};
    // Enfoque continuo: sin esto varias tabletas se quedan enfocadas al
    // infinito y el código, a 20 cm, sale borroso.
    if (cap.focusMode?.includes?.("continuous")) {
      await control.pista.applyConstraints({ advanced: [{ focusMode: "continuous" }] }).catch(() => {});
    }
    control.tieneLinterna = !!cap.torch;
    control.linterna = false;
    guardarPreferida(control.pista.getSettings?.().deviceId);
    video.srcObject = control.flujo;
    await video.play().catch(() => {});
  }

  await encender(leerPreferida());
  control.camaras = (await navigator.mediaDevices.enumerateDevices().catch(() => []))
    .filter((d) => d.kind === "videoinput");

  control.alternarLinterna = async () => {
    if (!control.tieneLinterna) return false;
    control.linterna = !control.linterna;
    await control.pista.applyConstraints({ advanced: [{ torch: control.linterna }] }).catch(() => {
      control.linterna = false;
    });
    return control.linterna;
  };
  control.cambiar = async () => {
    if (control.camaras.length < 2) return;
    const actual = control.pista?.getSettings?.().deviceId;
    const i = control.camaras.findIndex((c) => c.deviceId === actual);
    await encender(control.camaras[(i + 1) % control.camaras.length].deviceId);
  };
  /* Una FOTO de la cámara, no un cuadro del video: en Chrome para Android
     (ImageCapture) sale a la resolución del sensor y con el enfoque y la
     exposición de foto. En una cámara modesta es la mejor imagen posible.
     Si el navegador no lo permite, devuelve null. */
  control.foto = async () => {
    if (!control.pista || !("ImageCapture" in window)) return null;
    try {
      const blob = await new window.ImageCapture(control.pista).takePhoto();
      return await createImageBitmap(blob);
    } catch { return null; }
  };
  control.detener = () => {
    control.flujo?.getTracks().forEach((t) => t.stop());
    control.flujo = control.pista = null;
    video.srcObject = null;
  };
  return control;
}

/* -------------------------------------------------------------- QR */

function cargarJsQR() {
  if (window.jsQR) return Promise.resolve(window.jsQR);
  if (!cargaJsQR) cargaJsQR = new Promise((ok, mal) => {
    const s = document.createElement("script");
    s.src = "vendor/jsqr/jsQR.js";
    s.onload = () => (window.jsQR ? ok(window.jsQR) : mal(new Error("No se pudo cargar el lector de QR.")));
    s.onerror = () => { cargaJsQR = null; mal(new Error("No se pudo cargar el lector de QR.")); };
    document.head.appendChild(s);
  });
  return cargaJsQR;
}

async function detectorNativo() {
  if (!("BarcodeDetector" in window)) return null;
  try {
    const formatos = await window.BarcodeDetector.getSupportedFormats?.();
    if (formatos && !formatos.includes("qr_code")) return null;
    return new window.BarcodeDetector({ formats: ["qr_code"] });
  } catch { return null; }
}

/* Contraste estirado (percentiles 2 y 98 del gris) y promedio de 2×2. Medido
   con imágenes degradadas: rescata el moiré de una pantalla filmada, que sin
   esto no se lee. */
export function suavizar(img) {
  const { data: d, width: w, height: h } = img;
  const n = w * h, gris = new Uint8Array(n), hist = new Uint32Array(256);
  for (let i = 0; i < n; i++) {
    const g = (d[i * 4] * 77 + d[i * 4 + 1] * 150 + d[i * 4 + 2] * 29) >> 8;
    gris[i] = g; hist[g]++;
  }
  let acc = 0, lo = 0, hi = 255;
  for (let v = 0; v < 256; v++) { acc += hist[v]; if (acc >= n * 0.02) { lo = v; break; } }
  acc = 0;
  for (let v = 255; v >= 0; v--) { acc += hist[v]; if (acc >= n * 0.02) { hi = v; break; } }
  const k = 255 / Math.max(1, hi - lo);
  const W = w >> 1, H = h >> 1, salida = new ImageData(W, H), o = salida.data;
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const i = 2 * y * w + 2 * x;
      const v = ((gris[i] + gris[i + 1] + gris[i + w] + gris[i + w + 1]) / 4 - lo) * k;
      const j = (y * W + x) * 4;
      o[j] = o[j + 1] = o[j + 2] = v; o[j + 3] = 255;
    }
  }
  return salida;
}

/** Crea un lector: lee(origen, ancho, alto) → texto del QR o null.
    Usa el lector del navegador y, si no hay, jsQR. */
export async function crearLectorQR() {
  const nativo = await detectorNativo();
  const lienzo = document.createElement("canvas");
  const ctx = lienzo.getContext("2d", { willReadFrequently: true });
  const jsQR = nativo ? null : await cargarJsQR();
  let vuelta = 0;

  /* Una lectura: un recorte centrado (recorte = fracción del lado menor; 1 =
     el cuadro entero en su proporción) llevado a «maximo» píxeles. Con
     «suave», además se estira el contraste y se promedian los píxeles de dos
     en dos: es lo que rescata el QR filmado desde la pantalla de un teléfono
     con una cámara modesta (las rayas de moiré y el brillo que lo lavan). */
  async function intento(origen, ancho, alto, recorte, maximo, invertir, suave = false) {
    let sx, sy, sw, sh;
    if (recorte >= 1) { sx = 0; sy = 0; sw = ancho; sh = alto; }
    else {
      sw = sh = Math.round(Math.min(ancho, alto) * recorte);
      sx = Math.round((ancho - sw) / 2); sy = Math.round((alto - sh) / 2);
    }
    const escala = Math.min(1, maximo / Math.max(sw, sh));
    lienzo.width = Math.max(1, Math.round(sw * escala));
    lienzo.height = Math.max(1, Math.round(sh * escala));
    ctx.drawImage(origen, sx, sy, sw, sh, 0, 0, lienzo.width, lienzo.height);
    if (suave && lienzo.width > 80) {
      const tratada = suavizar(ctx.getImageData(0, 0, lienzo.width, lienzo.height));
      lienzo.width = tratada.width;
      lienzo.height = tratada.height;
      ctx.putImageData(tratada, 0, 0);
    }
    if (nativo) {
      const r = await nativo.detect(lienzo).catch(() => []);
      return r.length ? r[0].rawValue : null;
    }
    const img = ctx.getImageData(0, 0, lienzo.width, lienzo.height);
    const r = jsQR(img.data, lienzo.width, lienzo.height,
                   { inversionAttempts: invertir ? "attemptBoth" : "dontInvert" });
    return r?.data || null;
  }

  // En vivo se alterna el tamaño del recorte en cada vuelta: el centro (lo
  // normal), el cuadro entero (teléfono lejos o corrido) y un acercamiento
  // (teléfono lejos y código pequeño).
  const VUELTAS = [[0.75, 900], [1, 1000], [0.5, 800], [0.75, 1200, true]];

  async function lee(origen, ancho, alto, { recorte = null } = {}) {
    if (!ancho || !alto) return null;
    vuelta += 1;
    const [r, maximo, suave] = recorte ? [recorte, 900, false] : VUELTAS[vuelta % VUELTAS.length];
    // Invertido de vez en cuando: pantallas en modo oscuro (blanco sobre negro).
    return intento(origen, ancho, alto, r, maximo, vuelta % 5 === 0, suave);
  }

  /** A fondo, para «Escanear ahora» y la foto: varios recortes y tamaños, normal
      e invertido. Más lento (medio segundo o un segundo) pero mucho más seguro. */
  async function leeAFondo(origen, ancho, alto) {
    if (!ancho || !alto) return null;
    for (const [r, maximo, suave] of [[1, 1600], [0.75, 1200], [0.75, 2000, true], [0.5, 1000],
                                      [0.5, 1600, true], [1, 2400, true], [0.35, 900], [1, 900]]) {
      const texto = await intento(origen, ancho, alto, r, maximo, true, suave);
      if (texto) return texto;
    }
    return null;
  }

  return { lee, leeAFondo, nativo: !!nativo, liberar: () => { lienzo.width = lienzo.height = 0; } };
}

/** Lee QR del <video> en bucle, sin solaparse, hasta detener(). alLeer(texto)
    puede devolver una promesa: mientras se resuelve, no se lee. */
export function leerEnBucle(video, lector, alLeer, { cada = 120 } = {}) {
  let activo = true, pausado = false, ocupado = false, ultimo = 0, temporizador = null;
  const control = { lecturas: 0 };
  const paso = async () => {
    if (!activo) return;
    const ahora = performance.now();
    if (!pausado && !ocupado && ahora - ultimo >= cada && video.readyState >= 2) {
      ocupado = true;
      ultimo = ahora;
      try {
        control.lecturas += 1;
        const texto = await lector.lee(video, video.videoWidth, video.videoHeight);
        if (texto && activo && !pausado) await alLeer(texto);
      } catch { /* un fotograma ilegible no corta la lectura */ }
      ocupado = false;
    }
    temporizador = requestAnimationFrame(paso);
  };
  temporizador = requestAnimationFrame(paso);
  /* Para «Escanear ahora»: espera a que termine la lectura en curso y no
     deja empezar otra mientras dure la orden. */
  control.pausar = async () => {
    pausado = true;
    while (ocupado) await new Promise((r) => setTimeout(r, 20));
  };
  control.seguir = () => { pausado = false; };
  control.detener = () => { activo = false; cancelAnimationFrame(temporizador); };
  return control;
}

/** Un fotograma del video a resolución completa, para leerlo con calma. */
export function fotograma(video) {
  const c = document.createElement("canvas");
  c.width = video.videoWidth;
  c.height = video.videoHeight;
  c.getContext("2d").drawImage(video, 0, 0);
  return c;
}
