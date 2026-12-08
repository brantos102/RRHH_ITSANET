/* Lector de códigos externo (USB o Bluetooth) conectado a la tableta.

   Esos lectores «escriben» como un teclado: cada carácter llega en pocos
   milisegundos y al final mandan Enter. En la tableta, el campo de la garita
   no tiene el foco (para que no salga el teclado en pantalla), así que esas
   teclas se perdían. Esto las recoge aunque no haya ningún campo elegido:
   reconoce la ráfaga por la velocidad (una persona no teclea 20 caracteres en
   medio segundo) y entrega el texto leído.

   Si el foco está en un campo de texto, no se interviene: lo leído entra en
   ese campo como siempre. */

const ENTRE_TECLAS_MS = 60;     // más lento que esto ya es una persona
const MINIMO = 6;               // un código de verdad tiene al menos esto

export function escucharLector(alLeer) {
  let texto = "", ultima = 0;
  const enCampo = () => {
    const el = document.activeElement;
    return el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT"
                  || el.isContentEditable);
  };
  document.addEventListener("keydown", (e) => {
    if (enCampo() || e.ctrlKey || e.altKey || e.metaKey) return;
    const ahora = performance.now();
    if (ahora - ultima > ENTRE_TECLAS_MS) texto = "";
    ultima = ahora;
    if (e.key === "Enter" || e.key === "Tab") {
      const leido = texto;
      texto = "";
      if (leido.length >= MINIMO) {
        e.preventDefault();
        alLeer(leido);
      }
      return;
    }
    if (e.key.length === 1) texto += e.key;
  }, true);
}
