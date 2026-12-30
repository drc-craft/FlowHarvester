const navigation = (() => {
  const views = ["character","gacha","stage","align","settings"];
  function go(view) {
    const studio = $("studio");
    studio.dataset.activeView = views.includes(view) ? view : "gacha";
    delete studio.dataset.side;
    if (view === "character" && state.config) {
      api("/api/skins").then(({skins})=>{
        if (studio.dataset.activeView !== "character") return;
        state.skins = skins;
        product.wall();
      }).catch(err=>toast(err.message,"err"));
    }
    if (view === "align") alignment.render();
    else if (getCurrentPose() && alignment.edited(getCurrentPose())) chroma.renderChromaParams(getCurrentPose());
    if (studio.dataset.activeView !== "stage") $("sourceVideo").pause();
    for (const button of document.querySelectorAll("[data-go]")) {
      button.setAttribute("aria-current",String(button.dataset.go === studio.dataset.activeView));
    }
    try { localStorage.setItem("fh.view",studio.dataset.activeView); } catch {}
  }
  function bind() {
    let saved;
    try { saved = localStorage.getItem("fh.view"); } catch {}
    go(saved);
    for (const button of document.querySelectorAll("[data-go]")) button.onclick = () => go(button.dataset.go);
    for (const [id,side] of [["showPoses","poses"],["showEncoding","params"]]) {
      $(id).onclick = () => {
        const data = $("studio").dataset;
        data.side = data.side === side ? "" : side;
      };
    }
    window.addEventListener("keydown", e => {
      if (!e.altKey || e.ctrlKey || e.isComposing || !/^[1-5]$/.test(e.key) ||
          e.target.closest("input,textarea,select,dialog,[contenteditable]")) return;
      e.preventDefault();
      go(views[Number(e.key)-1]);
    });
    window.addEventListener("beforeunload", e => {
      if (soulEditor.dirty() || alignment.dirty() || editor.dirty() || prompts.dirty() || [...drafts.values()].some(d =>
          Object.keys(d).some(k => !["scene","busy"].includes(k)))) {
        e.preventDefault();
        e.returnValue = "";
      }
    });
  }
  return {go,bind};
})();
