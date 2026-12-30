/* Primer ingreso de un guardia con la contraseña que le dio Talento Humano:
   tiene que cambiarla antes de trabajar. Así nadie más la conoce. */
import { api, sesion } from "./api.js";

const CAMPO = "mt-1 w-full rounded-xl border-0 bg-slate-50 px-3 py-3 text-base ring-1 ring-slate-300";

export function exigirCambio() {
  if (!sesion.leer()?.cambiar_contrasena) return;
  const d = document.createElement("dialog");
  d.className = "w-[min(100vw-1.5rem,26rem)] rounded-2xl p-0";
  d.innerHTML = `
    <form class="space-y-3 px-5 py-5">
      <h2 class="text-lg font-semibold">Cambie su contraseña</h2>
      <p class="text-sm text-slate-600">La que usó es temporal. Elija una propia: 8 o más caracteres, con letras y
        números, que no contenga su usuario ni su cédula.</p>
      <label class="block text-sm font-medium">Contraseña actual
        <input data-actual type="password" autocomplete="current-password" class="${CAMPO}"></label>
      <label class="block text-sm font-medium">Contraseña nueva
        <input data-nueva type="password" autocomplete="new-password" class="${CAMPO}"></label>
      <label class="block text-sm font-medium">Repita la nueva
        <input data-repetir type="password" autocomplete="new-password" class="${CAMPO}"></label>
      <p data-error class="hidden text-sm text-rose-700"></p>
      <button class="w-full rounded-xl bg-slate-900 px-4 py-3 font-medium text-white">Guardar y seguir</button>
    </form>`;
  document.body.appendChild(d);
  d.addEventListener("cancel", (e) => e.preventDefault());       // no se puede saltar
  const q = (s) => d.querySelector(s);
  q("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = q("[data-error]");
    const nueva = q("[data-nueva]").value;
    if (nueva !== q("[data-repetir]").value) {
      err.textContent = "Las dos contraseñas nuevas no coinciden.";
      return err.classList.remove("hidden");
    }
    try {
      await api.cambiarContrasenaGarita(q("[data-actual]").value, nueva);
      sesion.guardar({ ...sesion.leer(), cambiar_contrasena: false });
      d.close();
      d.remove();
    } catch (x) {
      err.textContent = x.message;
      err.classList.remove("hidden");
    }
  });
  d.showModal();
}
