const encoding = (() => {
  let scenes = [], timer, request = 0;
  const titles = {queued:"等待", running:"编码中", cancelled:"已取消", failed:"失败",
    done:"已完成", pending:"待重试安装", retried:"已重新排队"};
  const allowed = ["auto_sample_bg","sample_mode","choke","despill_strength","smooth_strength",
    "protect_interior_color","interior_hole_min_area","key_color"];

  function patch(base, values) {
    const params = {...base};
    for (const k of allowed) if (Object.hasOwn(values,k)) params[k] = values[k];
    return params;
  }

  async function load() {
    refresh();
    scenes = await api("/api/chroma-presets");
    scenes.forEach(({name},index) => $("scene").add(new Option(name,String(index))));
  }

  function layout(pose) {
    const draft = draftFor(pose);
    $("layoutMode").value = draft.layout ?? pose.layout_mode ?? "legacy";
    const anchored = $("layoutMode").value === "anchor";
    const side = anchored ? ["left_edge","right_edge"].includes(pose.anchor)
      : ["edge_peek","peek_side","dock_peek_left"].includes(pose.pose_id);
    $("pOffsetX").disabled = side;
    $("pBottomOffset").disabled = (side && !anchored) || (anchored ? pose.anchor === "bottom_edge"
      : /^peek_bottom|^peek$/.test(pose.pose_id));
    $("btnTranscode").disabled = $("gachaTranscode").disabled = Boolean(draft.busy);
    $("btnTranscode").textContent = draft.busy ? "排队或编码中…" : "🎬 执行透明转码 & 生成 HitMask";
    preview.updateRulers();
  }

  function changes(pose, params) {
    const draft = draftFor(pose);
    placement.sync(pose,params);
    timeline.sync(pose,params);
    const box = $("paramChanges");
    box.textContent = "";
    $("scene").value = draft.scene?.index ?? "";
    const build = pose.assets?.processed?.build;
    const oldSide = build?.pipeline_version < 3 && build.layout_mode === "anchor" &&
      ["left_edge","right_edge"].includes(build.anchor);
    const dirty = build ? oldSide || build.source?.filename !== pose.selected_video ||
      build.layout_mode !== $("layoutMode").value || build.anchor !== pose.anchor ||
      Object.keys(params).some(k=>params[k] !== build.params?.[k]) : draft.params || draft.layout;
    $("needsEncode").textContent = dirty ? "待重编 · 发布仍使用已安装产物" : "";
    if (!draft.scene) return;
    for (const [key,val] of Object.entries(draft.scene.baseline)) {
      if (params[key] === val) continue;
      const button = document.createElement("button");
      button.className = "btn btn-xs btn-ghost";
      button.textContent = key+" · "+params[key]+" ↺ "+val;
      button.onclick = () => {
        draft.params = {...chroma.collectChromaParams(),[key]:val};
        chroma.renderChromaParams(pose);
      };
      box.appendChild(button);
    }
  }

  async function refresh() {
    clearTimeout(timer);
    const ticket = ++request;

    const list = $("jobList");
    try {
      const {jobs} = await api("/api/jobs");
      if (ticket !== request) return;
      alignment.progress(jobs,titles);
      const active = jobs.filter(j => ["running","queued"].includes(j.status));
      const running = active.find(j => j.status === "running");
      $("jobProgress").classList.toggle("hidden",!active.length);
      $("jobProgress").textContent = "队列 "+active.length+" · "+Math.round(running?.progress || 0)+"%";
      if (!$("jobPanel").open) {
        timer = setTimeout(refresh,active.length ? 1200 : 3500);
        return;
      }
      list.textContent = jobs.length ? "" : "暂无任务";
      for (const job of jobs.reverse()) {
        const row = document.createElement("div");
        row.textContent = [job.skin_id,job.pose_id,job.video,titles[job.status],job.error].filter(Boolean).join(" · ");
        if (job.status === "running") {
          const bar = document.createElement("progress");
          bar.max = 100;
          bar.value = job.progress;
          row.appendChild(bar);
        }
        if (job.origin !== "preview" && ["queued","failed","cancelled"].includes(job.status)) {
          const cancel = job.status === "queued";
          const action = document.createElement("button");
          action.className = "btn btn-xs btn-secondary";
          action.textContent = cancel ? "取消排队" : "重试";
          action.onclick = async () => {
            action.disabled = true;
            try {
              await api("/api/jobs/"+job.id+(cancel ? "" : "/retry"),{method:cancel ? "DELETE":"POST"});
            } catch (err) { toast(err.message,"err"); }
            refresh();
          };
          row.appendChild(action);
        }
        list.appendChild(row);
      }
    } catch (err) { list.textContent = err.message; }
    if (ticket === request) timer = setTimeout(refresh,1200);
  }

  function bind() {
    $("jobPanel").ontoggle = refresh;
    $("layoutMode").onchange = () => {
      const pose = getCurrentPose();
      if (!pose) return;
      draftFor(pose).layout = $("layoutMode").value;
      layout(pose);
      chroma.rememberParams();
    };
    $("scene").onchange = () => {
      const pose = getCurrentPose(), index = $("scene").value;
      if (!pose || !scenes[index]) return;
      const draft = draftFor(pose);
      draft.params = patch(chroma.collectChromaParams(),scenes[index].patch);
      draft.scene = {index, baseline:{...draft.params}};
      chroma.renderChromaParams(pose);
    };
  }
  return {bind, refresh, load, changes, layout, patch};
})();
