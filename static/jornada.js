(() => {
  const filtros = document.querySelector(".controles-locales");
  if (!filtros) return;
  const clave = "gool-ligas-favoritas";
  let favoritas = new Set();
  try {
    const ids = JSON.parse(localStorage.getItem(clave) || "[]");
    if (Array.isArray(ids)) favoritas = new Set(ids);
  } catch {}
  const grupos = document.querySelectorAll(".jornada-liga");
  const soloLigas = document.querySelector("#solo-favoritas");
  const soloAnalisis = document.querySelector("#solo-analisis");
  function filtrar() {
    let total = 0;
    grupos.forEach(grupo => {
      const favorita = favoritas.has(grupo.dataset.liga);
      const boton = grupo.querySelector(".favorita");
      boton.textContent = favorita ? "★" : "☆";
      boton.setAttribute("aria-pressed", String(favorita));
      let visibles = 0;
      grupo.querySelectorAll(".row").forEach(fila => {
        fila.hidden = (soloLigas.checked && !favorita) || (soloAnalisis.checked && fila.dataset.analisis !== "1");
        if (!fila.hidden) visibles++;
      });
      grupo.hidden = !visibles;
      total += visibles;
    });
    document.querySelector("#numero-partidos").textContent = total === 1 ? "1 partido" : total + " partidos";
  }
  filtros.hidden = false;
  grupos.forEach(grupo => {
    const boton = grupo.querySelector(".favorita");
    boton.hidden = false;
    boton.addEventListener("click", () => {
      const id = grupo.dataset.liga;
      if (favoritas.has(id)) favoritas.delete(id);
      else favoritas.add(id);
      try { localStorage.setItem(clave, JSON.stringify([...favoritas])); } catch {}
      filtrar();
    });
  });
  filtros.addEventListener("change", filtrar);
  filtrar();
})();
