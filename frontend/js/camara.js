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
  cargaJsQR ??= new Promise((ok, mal) => {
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

/** Crea un lector: lee(origen, ancho, alto) → texto del QR o null.
    Usa el lector del navegador y, si no hay, jsQR. */
export async function crearLectorQR() {
  const nativo = await detectorNativo();
  const lienzo = document.createElement("canvas");
  const ctx = lienzo.getContext("2d", { willReadFrequently: true });
  const jsQR = nativo ? null : await cargarJsQR();
  let vuelta = 0;

  async function lee(origen, ancho, alto, { recorte = 0.75 } = {}) {
    if (!ancho || !alto) return null;
    // El centro del cuadro, donde se apunta: menos píxeles, lectura más rápida.
    const lado = Math.round(Math.min(ancho, alto) * recorte);
    const x = Math.round((ancho - lado) / 2), y = Math.round((alto - lado) / 2);
    const destino = Math.min(lado, nativo ? 900 : 640);
    lienzo.width = lienzo.height = destino;
    ctx.drawImage(origen, x, y, lado, lado, 0, 0, destino, destino);
    if (nativo) {
      const r = await nativo.detect(lienzo).catch(() => []);
      if (r.length) return r[0].rawValue;
      // De vez en cuando, el cuadro entero: por si el código quedó en un borde.
      if (++vuelta % 4 === 0) {
        const t = await nativo.detect(origen).catch(() => []);
        if (t.length) return t[0].rawValue;
      }
      return null;
    }
    const img = ctx.getImageData(0, 0, destino, destino);
    // Normal la mayoría de las veces; invertido de vez en cuando (pantallas
    // en modo oscuro muestran el QR en blanco sobre negro).
    const r = jsQR(img.data, destino, destino,
                   { inversionAttempts: ++vuelta % 3 === 0 ? "attemptBoth" : "dontInvert" });
    return r?.data || null;
  }
  return { lee, nativo: !!nativo, liberar: () => { lienzo.width = lienzo.height = 0; } };
}

/** Lee QR del <video> en bucle, sin solaparse, hasta detener(). alLeer(texto)
    puede devolver una promesa: mientras se resuelve, no se lee. */
export function leerEnBucle(video, lector, alLeer, { cada = 120 } = {}) {
  let activo = true, ocupado = false, ultimo = 0, temporizador = null;
  const paso = async () => {
    if (!activo) return;
    const ahora = performance.now();
    if (!ocupado && ahora - ultimo >= cada && video.readyState >= 2) {
      ocupado = true;
      ultimo = ahora;
      try {
        const texto = await lector.lee(video, video.videoWidth, video.videoHeight);
        if (texto && activo) await alLeer(texto);
      } catch { /* un fotograma ilegible no corta la lectura */ }
      ocupado = false;
    }
    temporizador = requestAnimationFrame(paso);
  };
  temporizador = requestAnimationFrame(paso);
  return { detener: () => { activo = false; cancelAnimationFrame(temporizador); } };
}
