// Pequenos comportamentos do painel. Fica em arquivo separado porque a política de
// segurança (CSP) bloqueia scripts escritos direto no HTML — isso protege contra XSS.
document.addEventListener("DOMContentLoaded", () => {
  // pede confirmação antes de ações destrutivas
  document.querySelectorAll("form[data-confirm]").forEach((f) => {
    f.addEventListener("submit", (e) => {
      if (!window.confirm(f.dataset.confirm)) e.preventDefault();
    });
  });
  // mostra a escolha de publicação só quando "específica" estiver selecionado
  const scope = document.getElementById("media_scope");
  const box = document.getElementById("media_box");
  if (scope && box) {
    const sync = () => box.classList.toggle("hidden", scope.value !== "specific");
    scope.addEventListener("change", sync);
    sync();
  }
});
