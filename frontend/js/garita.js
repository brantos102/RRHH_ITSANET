/* Garita: validación de códigos y registro de visitas.

   El guardia está de pie, con poca luz y con gente esperando. Por eso:
   el foco vuelve solo al campo del escáner, el veredicto ocupa la pantalla
   entera con un color inequívoco, y Enter cierra y deja listo el siguiente. */
import { api, sesion, esc, fechaHora, validarCedula } from "./api.js";
import { escanearCedula } from "./escaner-cedula.js";
import { montarNavegacion } from "./navegacion.js";
import { abrirCamara, crearLectorQR, fotograma, leerEnBucle } from "./camara.js";
import { montarBuscador } from "./buscador.js";
import { escucharLector } from "./lector-teclado.js";
import { cedulaDeLectura } from "./cedula.js";

const $ = (id) => document.getElementById(id);
if (!sesion.vigente) location.replace("index.html");

let temporizadorAviso;
const avisar = (texto, error = false) => {
  const el = $("aviso");
  el.textContent = texto;
  el.className = `max-w-sm rounded-xl px-4 py-3 text-center text-sm shadow-lg ${
    error ? "bg-rose-600 text-white" : "bg-slate-900 text-white"}`;
  clearTimeout(temporizadorAviso);
  temporizadorAviso = setTimeout(() => el.classList.add("hidden"), 4000);
};

montarNavegacion($("barra"), { activo: "garita" });

/* --------------------------------------------------------------- el reloj */
function reloj() {
  const d = new Date();
  $("reloj").textContent =
    `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
}
reloj();
setInterval(reloj, 1000);

/* ------------------------------------------------------------- veredicto */
function mostrarVeredicto(r) {
  const ok = r.autorizado;
  // El mismo código leído dos veces: la primera es la salida, la segunda el
  // regreso. Se distinguen en pantalla porque el guardia necesita saber de un
  // vistazo cuál de los dos acaba de anotar, y si la persona volvió tarde.
  const retorno = r.movimiento === "retorno";
  const tarde = retorno && r.retorno && r.retorno.a_tiempo === false;

  const fondo = !ok ? "bg-rose-700"
    : tarde ? "bg-amber-600"
    : retorno ? "bg-sky-700"
    : r.movimiento === "ya_completo" ? "bg-slate-600"
    : "bg-emerald-600";
  $("veredicto-fondo").className =
    `flex h-full w-full flex-col items-center justify-center px-6 text-center text-white ${fondo}`;

  $("veredicto-icono").textContent = !ok ? "⛔"
    : tarde ? "⏰" : retorno ? "↩️" : r.movimiento === "ya_completo" ? "✔️" : "✅";
  $("veredicto-titulo").textContent = !ok ? "NO AUTORIZADO"
    : tarde ? "REGRESO FUERA DE HORA"
    : retorno ? "REGRESO REGISTRADO"
    : r.movimiento === "ya_completo" ? "YA COMPLETO"
    : "SALIDA AUTORIZADA";
  $("veredicto-motivo").textContent = r.motivo || "";

  const filas = [];
  if (r.nombre) filas.push(["Empleado", r.nombre]);
  if (r.cedula) filas.push(["Cédula", r.cedula]);
  if (r.cargo) filas.push(["Cargo", [r.cargo, r.departamento].filter(Boolean).join(" · ")]);
  if (r.folio) filas.push(["Solicitud", `Nº ${r.folio}`]);
  if (r.tipo) filas.push(["Tipo", r.tipo]);
  if (r.hora_inicio) filas.push(["Horario", `${r.hora_inicio} a ${r.hora_fin}`]);
  if (retorno && r.retorno) {
    const hora = (v) => v ? new Date(v).toLocaleTimeString("es-EC",
      { hour: "2-digit", minute: "2-digit" }) : "—";
    filas.push(["Salió", hora(r.retorno.salio)]);
    filas.push(["Volvió", hora(r.retorno.volvio)]);
    filas.push(["Debía volver", hora(r.retorno.esperado)]);
    const min = r.retorno.exceso_minutos;
    if (min !== null && min !== undefined && min > 0) {
      const h = Math.floor(min / 60), m = min % 60;
      filas.push(["Se pasó", h ? (m ? `${h} h ${m} min` : `${h} h`) : `${m} min`]);
    } else if (r.retorno.exceso_dias) {
      filas.push(["Se pasó", `${r.retorno.exceso_dias} día(s)`]);
    }
  } else if (!ok && r.leido) {
    // Para saber si el problema es la lectura o la autorización.
    filas.push(["Código leído", r.leido]);
  } else if (ok) {
    // Quién autorizó: es lo que el guardia debe poder mostrar si alguien
    // pregunta por qué dejó salir a esta persona.
    filas.push(["Autorizó el jefe", r.autorizo_jefe || "—"]);
    filas.push(["Autorizó Talento Humano", r.autorizo_rrhh || "—"]);
    if (r.ya_usado_antes) filas.push(["Atención", "Este código ya se usó antes"]);
  }

  $("veredicto-datos").innerHTML = filas.length
    ? filas.map(([k, v]) =>
        `<div class="flex justify-between gap-4">
           <dt class="text-sm opacity-80">${esc(k)}</dt>
           <dd class="text-right text-sm font-medium">${esc(v)}</dd>
         </div>`).join("")
    : "";
  $("veredicto-datos").classList.toggle("hidden", filas.length === 0);

  $("veredicto").showModal();
  $("veredicto-cerrar").focus();
}

/* En una tableta, poner el foco en el campo abre el teclado en pantalla y
   tapa la cámara. El foco automático es solo para equipos con lector de mano
   y mouse; en pantalla táctil se toca el campo cuando se quiere escribir. */
const TACTIL = window.matchMedia?.("(pointer: coarse)").matches;
// En la tableta, el campo abre el teclado de números: lo que se escribe a
// mano es el código de 8 dígitos (un lector de mano escribe igual).
if (TACTIL) $("entrada-qr").setAttribute("inputmode", "numeric");
const enfocar = () => { if (!TACTIL && !camara) $("entrada-qr").focus(); };

let alCerrarVeredicto = null;
function cerrarVeredicto() {
  $("veredicto").close();
}
$("veredicto-cerrar").addEventListener("click", cerrarVeredicto);
$("veredicto").addEventListener("close", () => {
  $("entrada-qr").value = "";
  cargarTodo();
  enfocar();
  const seguir = alCerrarVeredicto;
  alCerrarVeredicto = null;
  seguir?.();
});

/* ------------------------------------------------------------- escaneo */
$("form-qr").addEventListener("submit", async (e) => {
  e.preventDefault();
  const codigo = $("entrada-qr").value.trim();
  if (!codigo) return;
  try {
    mostrarVeredicto(await api.validarQR(codigo));
  } catch (err) {
    mostrarVeredicto({ autorizado: false, motivo: err.message });
  }
});

/* Un lector de código de barras «teclea» muy rápido y termina con Enter:
   si llega un UUID completo de golpe, se valida sin esperar al botón. */
let ultimaTecla = 0;
$("entrada-qr").addEventListener("input", (e) => {
  const ahora = Date.now();
  const rafaga = ahora - ultimaTecla < 40;
  ultimaTecla = ahora;
  const valor = e.target.value.trim();
  if (rafaga && /^[0-9a-f-]{36}$/i.test(valor)) $("form-qr").requestSubmit();
});

// El foco siempre vuelve al escáner: el guardia no debe tener que buscarlo
document.addEventListener("click", (e) => {
  if (!e.target.closest("input, select, textarea, button, a, dialog")) enfocar();
});

/* ------------------------------------------- lector externo (USB/Bluetooth)
   Con la pantalla sin ningún campo elegido, lo que «teclea» el lector se
   recoge igual y se valida: el guardia solo acerca el teléfono al lector. */
escucharLector(async (texto) => {
  const valor = texto.trim();
  const ocho = valor.replace(/[\s-]/g, "");
  if (!/^[0-9a-f-]{36}$/i.test(valor) && !/^\d{8}$/.test(ocho)) {
    // ¿Es una cédula? Entonces es una visita que entra o sale.
    const cedula = cedulaDeLectura(valor);
    if (cedula && validarCedula(cedula)) return atenderCedulaVisita(cedula);
    return avisar("Lo leído no es un código de salida. Escanee el QR del permiso.", true);
  }
  if ($("veredicto").open) $("veredicto").close();
  if (document.querySelector("dialog[open]")) return;   // hay otra ventana abierta
  const r = await api.validarQR(valor).catch((err) => ({ autorizado: false, motivo: err.message }));
  r.leido = valor;
  mostrarVeredicto(r);
});

/* --------------------------------------------------------------- cámara */
/* La cámara queda abierta: lee un código, muestra el resultado y, al cerrarlo,
   sigue leyendo. Antes se cerraba tras cada lectura y había que volver a
   abrirla por cada persona. El mismo código leído dos veces seguidas (la
   persona sigue delante) no se vuelve a validar durante unos segundos. */
let camara = null, bucle = null, lector = null;
let ultimoCodigo = "", ultimoMomento = 0;

const estadoCamara = (texto) => { $("estado-camara").textContent = texto; };

async function alLeerQR(codigo, { aOrden = false } = {}) {
  const ahora = Date.now();
  // Leído solo, el mismo código no se repite enseguida; pedido con el botón, sí.
  if (!aOrden && codigo === ultimoCodigo && ahora - ultimoMomento < 8000) return;
  ultimoCodigo = codigo;
  ultimoMomento = ahora;
  navigator.vibrate?.(80);
  estadoCamara("Código leído. Validando…");
  const r = await api.validarQR(codigo).catch((err) => ({ autorizado: false, motivo: err.message }));
  r.leido = codigo.length > 40 ? `${codigo.slice(0, 40)}…` : codigo;
  // Mientras el resultado está en pantalla no se lee nada más.
  await new Promise((seguir) => {
    alCerrarVeredicto = () => { ultimoMomento = Date.now(); seguir(); };
    mostrarVeredicto(r);
  });
  estadoCamara("Apunte el código al recuadro. Se valida solo, o pulse «Escanear ahora».");
}

/* Lo que se ve debajo de la cámara: si algo no lee, dice por qué (lector,
   resolución, cuántas lecturas por segundo). Sirve para reportarlo a TI. */
let diagnostico = null;
function mostrarDiagnostico() {
  clearInterval(diagnostico);
  let antes = 0;
  diagnostico = setInterval(() => {
    if (!camara || !bucle) return;
    const v = $("video");
    const porSegundo = Math.round((bucle.lecturas - antes) / 2);
    antes = bucle.lecturas;
    $("diagnostico-camara").textContent =
      `Cámara ${v.videoWidth}×${v.videoHeight} · lector ${lector?.nativo ? "del navegador" : "de respaldo (jsQR)"} · `
      + `${porSegundo} lecturas/s${camara.tieneLinterna ? " · con linterna" : ""}`;
  }, 2000);
}

/* «Escanear ahora»: el cuadro de este instante, a resolución completa y
   leído a fondo (varios recortes, normal e invertido). */
async function escanearAhora() {
  if (!camara || !lector) return;
  const boton = $("btn-escanear-ahora");
  boton.disabled = true;
  boton.textContent = "Leyendo…";
  await bucle?.pausar();
  try {
    // Primero una foto de verdad (más resolución y mejor enfoque); si el
    // navegador no la permite o no se lee, el cuadro del video.
    let texto = null;
    const foto = await camara.foto();
    if (foto) {
      estadoCamara("Foto tomada. Leyendo…");
      texto = await lector.leeAFondo(foto, foto.width, foto.height);
      foto.close?.();
    }
    if (!texto) {
      const cuadro = fotograma($("video"));
      texto = await lector.leeAFondo(cuadro, cuadro.width, cuadro.height);
      cuadro.width = cuadro.height = 0;
    }
    if (texto) await alLeerQR(texto, { aOrden: true });
    else {
      navigator.vibrate?.([60, 60, 60]);
      estadoCamara("No se encontró el código. Acerque el teléfono (15 a 25 cm), suba el brillo de su pantalla, "
        + "evite reflejos y vuelva a pulsar, o escriba el código de 8 dígitos que aparece bajo el QR.");
    }
  } catch (err) {
    estadoCamara(err.message || "No se pudo leer.");
  } finally {
    bucle?.seguir();
    boton.disabled = false;
    boton.textContent = "📸 Escanear ahora";
  }
}

/* «Foto del código»: la aplicación de cámara de la tableta, que enfoca mejor.
   La foto se lee aquí y no se guarda ni se envía. */
$("foto-qr").addEventListener("change", async (e) => {
  const archivo = e.target.files?.[0];
  e.target.value = "";
  if (!archivo) return;
  let mapa;
  try {
    avisar("Leyendo la foto…");
    mapa = await createImageBitmap(archivo);
    const lectorFoto = lector || await crearLectorQR();
    const texto = await lectorFoto.leeAFondo(mapa, mapa.width, mapa.height);
    if (!lector) lectorFoto.liberar();
    if (!texto) return avisar("No se encontró un código QR en la foto. Tómela más cerca, sin reflejos.", true);
    const r = await api.validarQR(texto).catch((err) => ({ autorizado: false, motivo: err.message }));
    r.leido = texto.length > 40 ? `${texto.slice(0, 40)}…` : texto;
    mostrarVeredicto(r);
  } catch (err) {
    avisar(err.message || "No se pudo leer la foto.", true);
  } finally {
    mapa?.close?.();
  }
});

async function abrirCamaraGarita() {
  $("caja-camara").classList.remove("hidden");
  $("btn-camara").textContent = "📷 Cámara abierta";
  estadoCamara("Abriendo la cámara…");
  try {
    camara = await abrirCamara($("video"));
    lector = await crearLectorQR();
  } catch (err) {
    detenerCamara();
    avisar(err.message, true);
    return;
  }
  $("btn-linterna").classList.toggle("hidden", !camara.tieneLinterna);
  $("btn-cambiar-camara").classList.toggle("hidden", camara.camaras.length < 2);
  estadoCamara("Apunte el código al recuadro. Se valida solo, o pulse «Escanear ahora».");
  bucle = leerEnBucle($("video"), lector, (t) => alLeerQR(t));
  mostrarDiagnostico();
}

function detenerCamara() {
  clearInterval(diagnostico);
  bucle?.detener();
  bucle = null;
  camara?.detener();
  camara = null;
  lector?.liberar();
  lector = null;
  $("caja-camara").classList.add("hidden");
  $("btn-camara").textContent = "📷 Cámara";
  enfocar();
}

$("btn-camara").addEventListener("click", () => (camara ? detenerCamara() : abrirCamaraGarita()));
$("btn-cerrar-camara").addEventListener("click", detenerCamara);
$("btn-escanear-ahora").addEventListener("click", escanearAhora);
$("btn-linterna").addEventListener("click", async () => {
  const encendida = await camara?.alternarLinterna();
  $("btn-linterna").textContent = encendida ? "🔦 Apagar linterna" : "🔦 Linterna";
});
$("btn-cambiar-camara").addEventListener("click", async () => {
  try { await camara?.cambiar(); } catch (err) { avisar(err.message, true); }
});
// Pantalla apagada o pestaña en segundo plano: se suelta la cámara (batería
// y privacidad) y se vuelve a abrir al regresar.
let reabrir = false;
document.addEventListener("visibilitychange", () => {
  if (document.hidden && camara) { reabrir = true; detenerCamara(); }
  else if (!document.hidden && reabrir) { reabrir = false; abrirCamaraGarita(); }
});

/* ----------------------------------------------------- personal de hoy

   El estado sale de `situacion`, que es lo mismo que mira el panel de
   arriba. Antes esta lista lo deducía de `qr_usado_en` y el panel de los
   registros de acceso: dos fuentes para el mismo hecho, y dos sitios de la
   misma pantalla diciendo cosas distintas sobre si alguien salió o no. Eso
   no se discute, se elimina. */
const ETIQUETA_SITUACION = {
  sin_salir:      ["puede salir", "text-emerald-700"],
  fuera:          ["fuera", "text-amber-700"],
  fuera_atrasado: ["fuera y atrasado", "text-rose-700"],
  no_vuelve_hoy:  ["fuera, no vuelve hoy", "text-sky-700"],
  completo:       ["salió y volvió", "text-slate-500"],
};

function tarjetaPersona(p, autorizada, situacion) {
  const horas = p.hora_inicio ? `${p.hora_inicio} a ${p.hora_fin}` : "todo el día";
  const [texto, tinta] = autorizada
    ? (ETIQUETA_SITUACION[situacion] || ETIQUETA_SITUACION.sin_salir)
    : ["en trámite", "text-amber-700"];
  return `
    <div class="flex items-center gap-3 rounded-xl px-3 py-2.5 ${
      autorizada ? "bg-emerald-50 ring-1 ring-emerald-100" : "bg-amber-50 ring-1 ring-amber-100"}">
      <span class="grid h-9 w-9 shrink-0 place-items-center rounded-full ${
        autorizada ? "bg-emerald-600" : "bg-amber-500"} text-xs font-bold text-white">
        ${esc((p.nombre || "?").split(" ").map((x) => x[0]).slice(0, 2).join(""))}
      </span>
      <div class="min-w-0 flex-1">
        <p class="truncate text-sm font-medium">${esc(p.nombre)}</p>
        <p class="truncate text-xs text-slate-600">
          ${esc(p.cedula)} · ${esc(p.departamento || "—")} · ${esc(horas)}
        </p>
      </div>
      <span class="shrink-0 text-xs font-medium ${tinta}">${texto}</span>
    </div>`;
}

async function cargarHoy() {
  const datos = await api.garitaHoy();
  $("cuenta-hoy").textContent = `${datos.aprobadas.length} autorizada(s)`;
  const situaciones = Object.fromEntries(
    (datos.movimientos || []).map((m) => [m.request_id, m.situacion]));
  $("lista-hoy").innerHTML = datos.aprobadas.length
    ? datos.aprobadas.map((p) => tarjetaPersona(p, true, situaciones[p.id])).join("")
    : `<p class="rounded-xl bg-slate-50 p-4 text-center text-sm text-slate-500">
         Nadie tiene autorización vigente hoy.</p>`;

  $("caja-tramite").classList.toggle("hidden", datos.en_tramite.length === 0);
  $("cuenta-tramite").textContent = datos.en_tramite.length;
  $("lista-tramite").innerHTML = datos.en_tramite.map((p) => tarjetaPersona(p, false, null)).join("");

  pintarPanelDelDia(datos);
}

/* --------------------------------------------------------- panel del día

   Cinco situaciones, y solo una exige actuar. El atrasado va primero, en
   rojo y con los minutos contados, porque es lo único que el guardia tiene
   que hacer algo al respecto; el resto es contexto.

   «No vuelve hoy» merece su propia categoría: quien salió por una ausencia
   de jornada completa no está atrasado, y marcarlo como tal sería una falsa
   alarma diaria que enseña a ignorar el panel. */
const SITUACION = {
  fuera_atrasado: ["Fuera y atrasado", "bg-rose-50 ring-rose-300", "text-rose-800"],
  fuera:          ["Fuera, se le espera", "bg-amber-50 ring-amber-200", "text-amber-800"],
  sin_salir:      ["Sin salir todavía", "bg-slate-50 ring-slate-200", "text-slate-600"],
  no_vuelve_hoy:  ["Fuera, no vuelve hoy", "bg-sky-50 ring-sky-200", "text-sky-800"],
  completo:       ["Salió y volvió", "bg-emerald-50 ring-emerald-200", "text-emerald-800"],
};

const soloHora = (v) => v
  ? new Date(v).toLocaleTimeString("es-EC", { hour: "2-digit", minute: "2-digit" })
  : "—";

function conAtraso(minutos) {
  const h = Math.floor(minutos / 60), m = minutos % 60;
  return h ? `${h} h ${m} min` : `${m} min`;
}

function pintarPanelDelDia(datos) {
  const gente = datos.movimientos || [];
  $("panel-dia").classList.toggle("hidden", gente.length === 0);
  if (!gente.length) return;

  $("panel-cuenta").innerHTML = Object.entries(SITUACION)
    .filter(([clave]) => datos.cuenta?.[clave])
    .map(([clave, [texto, fondo, tinta]]) => `
      <span class="rounded-full px-2.5 py-1 font-medium ring-1 ${fondo} ${tinta}">
        ${datos.cuenta[clave]} ${texto.toLowerCase()}
      </span>`).join("");

  $("panel-lista").innerHTML = gente.map((p) => {
    const [texto, fondo, tinta] = SITUACION[p.situacion] || SITUACION.sin_salir;
    return `
    <article class="flex flex-wrap items-center gap-3 rounded-xl p-3 ring-1 ${fondo}">
      <div class="min-w-0 flex-1">
        <p class="font-medium">${esc(p.nombre)}</p>
        <p class="text-xs text-slate-600">
          ${esc(p.cedula)}${p.cargo ? ` · ${esc(p.cargo)}` : ""} · Nº ${p.folio}
          ${p.hora_inicio ? ` · permiso de ${esc(p.hora_inicio)} a ${esc(p.hora_fin)}` : ""}
        </p>
        <p class="mt-0.5 text-xs ${tinta}">
          ${p.salio_en ? `Salió ${soloHora(p.salio_en)}` : "Aún no ha salido"}${
            p.retorno_en ? ` · volvió ${soloHora(p.retorno_en)}` : ""}${
            p.debe_volver_hoy && !p.retorno_en
              ? ` · debía volver ${soloHora(p.se_espera_a_las)}` : ""}
        </p>
      </div>
      <div class="shrink-0 text-right">
        <span class="rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ${fondo} ${tinta}">
          ${texto}
        </span>
        ${p.minutos_de_atraso
          ? `<p class="mt-1 text-sm font-bold text-rose-700">${conAtraso(p.minutos_de_atraso)}</p>`
          : ""}
      </div>
    </article>`;
  }).join("");
}

const TIPOS_VISITA = {
  courier: { texto: "Courier", motivo: "Retiro o entrega de paquetes" },
  cliente: { texto: "Cliente", motivo: "Revisión de productos o reunión" },
  proveedor: { texto: "Proveedor", motivo: "Entrega o servicio de proveedor" },
  evaluacion: { texto: "Evaluación", motivo: "Evaluación o auditoría de la empresa" },
  otro: { texto: "Otro", motivo: "" },
};
let visitasDentro = [];

async function cargarVisitas() {
  const visitas = await api.visitantesDentro();
  visitasDentro = visitas;
  $("lista-visitas").innerHTML = visitas.length
    ? visitas.map((v) => `
        <div class="rounded-xl bg-slate-50 px-3 py-2.5">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0">
              <p class="truncate text-sm font-medium">${esc(v.nombre)}${v.tipo_visita
                ? ` <span class="ml-1 rounded-full bg-sky-100 px-2 py-0.5 text-xs font-medium text-sky-800">${esc(TIPOS_VISITA[v.tipo_visita]?.texto || v.tipo_visita)}</span>` : ""}</p>
              <p class="truncate text-xs text-slate-600">
                ${esc(v.cedula)}${v.empresa ? " · " + esc(v.empresa) : ""}${v.placa ? " · 🚗 " + esc(v.placa) : ""}
              </p>
              <p class="mt-0.5 truncate text-xs text-slate-500">
                ${esc(v.motivo_visita)}${v.visita_a ? " · visita a " + esc(v.visita_a) : ""}
              </p>
            </div>
            <button data-salida="${v.id}"
                    class="shrink-0 rounded-lg bg-white px-2.5 py-1.5 text-xs font-medium
                           text-slate-700 ring-1 ring-slate-200 hover:bg-slate-100">
              Salida
            </button>
          </div>
          <p class="mt-1 text-xs text-slate-400">Desde ${fechaHora(v.ingreso_en)}</p>
        </div>`).join("")
    : `<p class="rounded-xl bg-slate-50 p-4 text-center text-sm text-slate-500">
         No hay visitas dentro.</p>`;
}

async function cargarBitacora() {
  const accesos = await api.garitaAccesos(25);
  $("bitacora").innerHTML = accesos.length
    ? `<table class="w-full text-left text-sm">
         <thead class="text-xs uppercase tracking-wide text-slate-400">
           <tr><th class="pb-2 pr-3">Hora</th><th class="pb-2 pr-3">Persona</th>
               <th class="pb-2 pr-3">Movimiento</th><th class="pb-2">Resultado</th></tr>
         </thead>
         <tbody class="divide-y divide-slate-100">
           ${accesos.map((a) => `
             <tr>
               <td class="py-2 pr-3 whitespace-nowrap text-slate-500">${fechaHora(a.created_at)}</td>
               <td class="py-2 pr-3">${esc(a.persona || a.cedula || "—")}</td>
               <td class="py-2 pr-3 text-slate-600">${esc(MOVIMIENTOS[a.tipo_acceso] || a.tipo_acceso)}</td>
               <td class="py-2">
                 <span class="rounded-full px-2 py-0.5 text-xs font-medium ${
                   a.autorizado ? "bg-emerald-100 text-emerald-800" : "bg-rose-100 text-rose-800"}">
                   ${a.autorizado ? "autorizado" : esc(a.observacion || "denegado")}
                 </span>
               </td>
             </tr>`).join("")}
         </tbody>
       </table>`
    : `<p class="text-sm text-slate-500">Sin movimientos registrados.</p>`;
}

const MOVIMIENTOS = {
  salida_empleado: "Salida de empleado", retorno_empleado: "Retorno de empleado",
  ingreso_visita: "Ingreso de visita", salida_visita: "Salida de visita",
  acceso_denegado: "Intento denegado",
};

/* ------------------------------------------------------------- visitas */
let tipoVisita = null;
let motivoSugerido = "";
function elegirTipo(tipo) {
  tipoVisita = tipo;
  document.querySelectorAll("#v-tipos [data-tipo]").forEach((b) => {
    b.className = `rounded-full px-3 py-1.5 font-medium ${b.dataset.tipo === tipo
      ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"}`;
  });
  // El motivo se propone según quién llega, sin pisar lo que el guardia escribió.
  const motivo = TIPOS_VISITA[tipo]?.motivo || "";
  if (!$("v-motivo").value.trim() || $("v-motivo").value === motivoSugerido) {
    $("v-motivo").value = motivo;
    motivoSugerido = motivo;
  }
  // El courier retira o entrega en garita/bodega: no siempre visita a alguien.
  $("v-anfitrion-opcional").classList.toggle("hidden", tipo !== "courier");
}
document.querySelectorAll("#v-tipos [data-tipo]").forEach((b) =>
  b.addEventListener("click", () => elegirTipo(b.dataset.tipo)));

function abrirVisita(datos = null) {
  $("form-visita").reset();
  motivoSugerido = "";
  ultimaConsultada = "";
  elegirTipo(null);
  $("v-error").classList.add("hidden");
  $("v-error-cedula").classList.add("hidden");
  $("v-conocido").classList.add("hidden");
  api.empresasVisitantes().then((lista) => {
    $("v-empresas").innerHTML = lista.map((v) => `<option value="${esc(v)}">`).join("");
  }).catch(() => {});
  $("modal-visita").showModal();
  if (datos?.cedula) {
    $("v-cedula").value = datos.cedula;
    if (datos.nombre) $("v-nombre").value = datos.nombre;
    completarConocido(datos.cedula);
  } else {
    $("v-cedula").focus();
  }
}
$("btn-nueva-visita").addEventListener("click", () => abrirVisita());

/* Quien ya vino antes (el courier de todos los días): sus datos se llenan
   solos y el guardia solo confirma. Nada se inventa: son los de su última
   visita y se pueden corregir. */
let ultimaConsultada = "";
async function completarConocido(cedula) {
  if (cedula === ultimaConsultada) return;
  ultimaConsultada = cedula;
  try {
    const c = await api.visitanteConocido(cedula);
    if (!c.conocido || $("v-cedula").value !== cedula) return;
    const poner = (id, valor) => { if (valor && !$(id).value.trim()) $(id).value = valor; };
    poner("v-nombre", c.nombre);
    poner("v-empresa", c.empresa);
    poner("v-telefono", c.telefono);
    poner("v-placa", c.placa);
    if (c.tipo_visita && !tipoVisita) elegirTipo(c.tipo_visita);
    $("v-conocido").textContent = `Ya vino antes (${fechaHora(c.ingreso_en)}). Revise que los datos sigan correctos.`;
    $("v-conocido").classList.remove("hidden");
  } catch { /* es una ayuda */ }
}

/* Cédula escaneada en la garita: si esa persona está dentro como visita, se
   registra su salida; si no, se abre el registro con la cédula puesta. */
async function atenderCedulaVisita(cedula) {
  if (document.querySelector("dialog[open]")) return;
  const dentro = visitasDentro.find((v) => v.cedula === cedula);
  if (!dentro) return abrirVisita({ cedula });
  try {
    avisar((await api.salidaVisita(dentro.id)).mensaje);
    await cargarTodo();
  } catch (err) {
    avisar(err.message, true);
  }
}

document.addEventListener("click", async (e) => {
  if (e.target.closest("[data-cerrar]")) {
    e.target.closest("dialog")?.close();
    enfocar();
    return;
  }
  const salida = e.target.closest("[data-salida]");
  if (salida) {
    salida.disabled = true;
    try {
      avisar((await api.salidaVisita(salida.dataset.salida)).mensaje);
      await cargarTodo();
    } catch (err) {
      avisar(err.message, true);
      salida.disabled = false;
    }
  }
});

$("v-escanear").addEventListener("click", async () => {
  const datos = await escanearCedula();
  if (!datos) return;
  $("v-cedula").value = datos.cedula;
  if (datos.nombre) $("v-nombre").value = datos.nombre;
  $("v-error-cedula").classList.add("hidden");
  completarConocido(datos.cedula);
});

$("v-cedula").addEventListener("input", (e) => {
  // Un lector externo deja aquí el contenido del QR de la cédula: se saca el número.
  if (/[^\d\s]/.test(e.target.value) && e.target.value.length > 12) {
    e.target.value = cedulaDeLectura(e.target.value) || "";
  }
  e.target.value = e.target.value.replace(/\D/g, "").slice(0, 10);
  const error = $("v-error-cedula");
  if (e.target.value.length === 10 && !validarCedula(e.target.value)) {
    error.textContent = "Esta cédula no es válida. Verifique los dígitos.";
    error.classList.remove("hidden");
  } else {
    error.classList.add("hidden");
    if (e.target.value.length === 10) completarConocido(e.target.value);
  }
});

let buscando;
$("v-anfitrion").addEventListener("input", (e) => {
  clearTimeout(buscando);
  const q = e.target.value.trim();
  if (q.length < 2) return;
  buscando = setTimeout(async () => {
    try {
      const gente = await api.buscarAnfitrion(q);
      $("anfitriones").innerHTML = gente
        .map((p) => `<option value="${esc(p.nombre)}">${esc(p.cargo || "")}</option>`).join("");
    } catch { /* la sugerencia es una ayuda, no un requisito */ }
  }, 250);
});

$("form-visita").addEventListener("submit", async (e) => {
  e.preventDefault();
  const cedula = $("v-cedula").value.trim();
  if (!validarCedula(cedula)) {
    $("v-error-cedula").textContent = "Esta cédula no es válida. Verifique los dígitos.";
    $("v-error-cedula").classList.remove("hidden");
    return $("v-cedula").focus();
  }
  try {
    const r = await api.registrarVisita({
      cedula,
      nombre: $("v-nombre").value.trim(),
      empresa: $("v-empresa").value.trim() || null,
      telefono: $("v-telefono").value.trim() || null,
      motivo_visita: $("v-motivo").value.trim(),
      a_quien_visita_texto: $("v-anfitrion").value.trim() || null,
      tipo_visita: tipoVisita,
      placa: $("v-placa").value.trim() || null,
    });
    $("modal-visita").close();
    avisar(r.mensaje);
    await cargarTodo();
    enfocar();
  } catch (err) {
    $("v-error").textContent = err.message;
    $("v-error").classList.remove("hidden");
  }
});

/* --------------------------------------------------------------- carga */
async function cargarTodo() {
  await Promise.all([
    cargarHoy().catch(() => {}),
    cargarVisitas().catch(() => {}),
    cargarBitacora().catch(() => {}),
  ]);
}

cargarTodo();
// El guardia tiene delante a alguien y necesita encontrarlo ya. Las listas se
// refrescan solas cada treinta segundos, y el buscador se reaplica al
// repintarse: sin eso, el filtro se le borraba en la cara cada medio minuto.
montarBuscador({ campo: "buscar-autorizado", contenedor: "lista-hoy",
                 filas: ":scope > *", vacio: "autorizados-vacio" });
montarBuscador({ campo: "buscar-visita", contenedor: "lista-visitas",
                 filas: ":scope > *", vacio: "visitas-vacio" });

// Se refresca solo: el guardia no debería tener que recargar la página
setInterval(cargarTodo, 30000);
enfocar();
