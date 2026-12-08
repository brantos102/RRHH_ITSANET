/* Guardia de turno en una cuenta de garita compartida.

   La tableta de la garita queda con una sola cuenta abierta y los guardias
   rotan. Al empezar el turno, cada uno toca su nombre (o lo escribe una vez,
   la primera). Desde ese momento todo lo que se registra queda también a su
   nombre. En una cuenta personal esto no aparece. */
import { api, esc } from "./api.js";

let estado = null;            // lo último que dijo el servidor
let abierto = false;

function franja() {
  let el = document.getElementById("franja-turno");
  if (!el) {
    el = document.createElement("div");
    el.id = "franja-turno";
    el.className = "sticky top-0 z-30 flex flex-wrap items-center gap-x-3 gap-y-1 bg-cyan-900 px-4 py-2 text-sm text-white lg:pl-[17rem]";
    document.body.prepend(el);
  }
  return el;
}

function pintarFranja() {
  const el = franja();
  const m = estado?.miembro;
  el.innerHTML = m
    ? `<span>De turno: <b>${esc(m.nombre)}</b></span>
       <span class="text-xs text-cyan-200">Lo que registre queda a su nombre.</span>
       <span class="ml-auto flex gap-2">
         <button data-turno-cambiar class="rounded-lg bg-white/15 px-3 py-1 text-xs font-medium hover:bg-white/25">Cambiar de guardia</button>
         <button data-turno-terminar class="rounded-lg bg-white/15 px-3 py-1 text-xs font-medium hover:bg-white/25">Terminar mi turno</button>
       </span>`
    : `<span><b>Nadie de turno.</b> Elija su nombre para empezar a registrar.</span>
       <button data-turno-cambiar class="ml-auto rounded-lg bg-white px-3 py-1 text-xs font-semibold text-cyan-900">Elegir guardia</button>`;
  el.querySelector("[data-turno-cambiar]")?.addEventListener("click", () => elegir());
  el.querySelector("[data-turno-terminar]")?.addEventListener("click", async () => {
    if (!confirm("¿Terminar su turno? El siguiente guardia elegirá su nombre.")) return;
    await api.terminarTurno().catch(() => {});
    await refrescar();
    elegir();
  });
}

function dialogo() {
  const d = document.createElement("dialog");
  d.className = "w-[min(100vw-1.5rem,32rem)] rounded-2xl p-0";
  d.innerHTML = `
    <div class="border-b border-slate-200 px-5 py-4">
      <h2 class="text-lg font-semibold">¿Quién está de turno?</h2>
      <p class="mt-0.5 text-sm text-slate-600">${esc(estado.cuenta || "Garita")}. Toque su nombre. Lo que registre
        queda a su nombre.</p>
    </div>
    <div class="max-h-[50vh] space-y-2 overflow-y-auto px-5 py-4" data-lista></div>
    <form class="space-y-2 border-t border-slate-200 px-5 py-4" data-nuevo>
      <p class="text-sm font-medium">¿Es su primera vez? Escriba su nombre una sola vez:</p>
      <input data-nombre maxlength="120" required placeholder="Nombres y apellidos"
             class="w-full rounded-xl border-0 bg-slate-50 px-3 py-3 text-base ring-1 ring-slate-300">
      <input data-cedula inputmode="numeric" maxlength="10" placeholder="Cédula (opcional)"
             class="w-full rounded-xl border-0 bg-slate-50 px-3 py-3 text-base ring-1 ring-slate-300">
      <p data-error class="hidden text-sm text-rose-700"></p>
      <button class="w-full rounded-xl bg-slate-900 px-4 py-3 font-medium text-white">Registrarme y empezar</button>
    </form>`;
  document.body.appendChild(d);
  return d;
}

/** Abre el selector. No se puede cerrar sin elegir: sin guardia de turno
    la cuenta compartida no registra nada. Sí se cierra si ya hay uno. */
export function elegir() {
  if (!estado?.compartida || abierto) return;
  abierto = true;
  const d = dialogo();
  const cerrar = () => { abierto = false; d.close(); d.remove(); };
  d.addEventListener("cancel", (e) => { if (!estado?.miembro) e.preventDefault(); else cerrar(); });
  const lista = d.querySelector("[data-lista]");
  lista.innerHTML = estado.miembros.length
    ? estado.miembros.map((m) => `
        <button type="button" data-id="${esc(m.id)}"
                class="block w-full rounded-xl px-4 py-3 text-left text-base font-medium ring-1 ${
                  estado.miembro?.id === m.id ? "bg-cyan-50 ring-cyan-400" : "bg-white ring-slate-200 hover:bg-slate-50"}">
          ${esc(m.nombre)}</button>`).join("")
    : `<p class="text-sm text-slate-500">Todavía no hay guardias en la lista.</p>`;
  lista.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-id]");
    if (!b) return;
    try { await api.elegirTurno(b.dataset.id); cerrar(); await refrescar(); }
    catch (err) { alert(err.message); }
  });
  d.querySelector("[data-cedula]").addEventListener("input", (e) => {
    e.target.value = e.target.value.replace(/\D/g, "").slice(0, 10);
  });
  d.querySelector("[data-nuevo]").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = d.querySelector("[data-error]");
    try {
      await api.nuevoMiembroGarita({ nombre: d.querySelector("[data-nombre]").value.trim(),
                                     cedula: d.querySelector("[data-cedula]").value.trim() || null });
      cerrar();
      await refrescar();
    } catch (x) { err.textContent = x.message; err.classList.remove("hidden"); }
  });
  d.showModal();
}

async function refrescar() {
  estado = await api.garitaTurno();
  if (estado.compartida) pintarFranja();
  return estado;
}

/** Lo llama la navegación en las pantallas del guardia. */
export async function montarTurno() {
  try { await refrescar(); } catch { return; }
  if (estado.compartida && !estado.miembro) elegir();
  // Si alguna acción llega sin turno (lo cerró otra pestaña, o Talento
  // Humano dio de baja al guardia), se vuelve a preguntar.
  document.addEventListener("rrhh:elegir-turno", async () => { await refrescar().catch(() => {}); elegir(); });
}
