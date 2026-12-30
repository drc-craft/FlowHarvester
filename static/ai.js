const ai = (() => {
  let serial = 0;
  function reset() {
    serial++;
    $("aiDiff").textContent = "";
    $("aiAccept").classList.add("hidden");
    $("aiAccept").onclick = null;
  }
  function show(cfg) {
    $("aiStatus").textContent = cfg.configured ? "已配置" : "未配置 · 复制模式";
    $("aiEndpoint").value = cfg.endpoint;
    $("aiModel").value = cfg.model;
  }
  async function load() {
    const cfg = await api("/api/ai/settings");
    if (!$("aiEndpoint").value && !$("aiModel").value) show(cfg);
  }
  function targets() {
    return $("aiScope").value === "all"
      ? state.currentSkin.poses.filter(p=>p.category.startsWith("L1")) : [getCurrentPose()];
  }
  function brief() {
    const {appearance="",anatomy="",props=""} = prompts.currentGenes();
    const actions = targets().map(p => {
      const data = {...p,...draftFor(p)};
      return {pose_id:p.pose_id,title:p.title,idea:p.description || "",anchor:p.anchor,
        composition:data.composition || "",motion:data.motion || ""};
    });
    return JSON.stringify({appearance,anatomy,props,actions});
  }
  function preview(snapshot, actions) {
    const choices = [];
    for (const candidate of actions) {
      const pose = targets().find(p=>p.pose_id === candidate.pose_id);
      const before = {...pose,...draftFor(pose)};
      const row = document.createElement("label");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = true;
      const text = document.createElement("pre");
      text.textContent = [
        pose.title+" · "+pose.pose_id,
        "构图  "+(before.composition || "空")+" → "+candidate.composition,
        "微动  "+(before.motion || "空")+" → "+candidate.motion
      ].join("\n");
      row.append(check,text);
      $("aiDiff").appendChild(row);
      choices.push({pose,check,candidate});
    }
    $("aiAccept").classList.remove("hidden");
    $("aiAccept").onclick = async () => {
      if (snapshot !== brief()) {
        reset();
        return toast("基因或配方已修改，请重新预览","err");
      }
      $("aiAccept").disabled = true;
      try {
        const ticket = serial;
        await prompts.batch(choices.filter(row=>row.check.checked));
        if (ticket === serial) reset();
      } catch (err) { toast(err.message,"err"); }
      finally { $("aiAccept").disabled = false; }
    };
  }
  async function suggest(importing) {
    if (!await editor.flush()) return;
    reset();
    const ticket = serial;
    if (!targets().length) throw Error("没有可用动作");
    const snapshot = brief();
    const body = importing ? JSON.stringify({...JSON.parse(snapshot),pasted:$("aiPaste").value}) : snapshot;
    const result = await api("/api/ai/suggest",{method:"POST",body});
    if (ticket !== serial) return;
    if (result.instruction) {
      await prompts.copyText(result.instruction);
      return toast("已复制指令，生成后可导入 JSON","ok");
    }
    if (snapshot !== brief()) throw Error("输入发生变化，请重新生成");
    preview(snapshot,result.actions);
  }
  function bind() {
    function button(id, action) {
      $(id).onclick = async () => {
        $(id).disabled = true;
        try { await action(); }
        catch (err) { toast(err.message,"err"); }
        finally { $(id).disabled = false; }
      };
    }
    $("aiScope").onchange = reset;
    button("aiGenerate",()=>suggest(false));
    button("aiImport",()=>suggest(true));
    button("aiSave",async () => {
      const body = JSON.stringify({key:$("aiKey").value,endpoint:$("aiEndpoint").value,model:$("aiModel").value});
      $("aiKey").value = "";
      show(await api("/api/ai/settings",{method:"PUT",body}));
      toast("AI 设置已保存","ok");
    });
    button("aiClear",async () => {
      $("aiKey").value = "";
      show(await api("/api/ai/settings",{method:"DELETE"}));
    });
  }
  return {bind, load, reset, preview, brief};
})();
