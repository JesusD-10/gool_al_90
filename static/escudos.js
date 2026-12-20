// Mantiene el espacio del escudo cuando el proveedor de imágenes está fuera de línea.
function mostrarIniciales(imagen) {
  const insignia = document.createElement("i");
  insignia.className = imagen.classList.contains("big") ? "ph big" : "ph";
  insignia.setAttribute("aria-hidden", "true");
  insignia.textContent = imagen.dataset.iniciales;
  imagen.replaceWith(insignia);
}

document.addEventListener("error", (evento) => {
  if (evento.target instanceof HTMLImageElement && evento.target.hasAttribute("data-iniciales")) {
    mostrarIniciales(evento.target);
  }
}, true);

document.querySelectorAll("img[data-iniciales]").forEach((imagen) => {
  if (imagen.complete && imagen.naturalWidth === 0) mostrarIniciales(imagen);
});
