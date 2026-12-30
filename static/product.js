const product = (() => {
  const presets = {midnight:"#8baaff", mist:"#345bcc", parchment:"#96552c", skin:"#38bdf8"};
  const radii = {compact:5, standard:11, round:19};
  const valid = value => /^#[0-9a-f]{6}$/i.test(value);
  let prefs = {preset:"midnight", radius:"standard"};
  const hexLabels = new Map();

  function applyTheme(save = false) {
    const {preset, radius, custom} = prefs;
    const role = state.currentSkin?.manifest?.theme?.accentColor;
    const accent = valid(custom) ? custom : preset === "skin" && valid(role) ? role : presets[preset];
    const root = document.documentElement;
    root.dataset.theme = preset;
    root.style.setProperty("--radius", radii[radius]+"px");
    root.style.setProperty("--primary", accent);
    const [r,g,b] = accent.slice(1).match(/../g).map(x => parseInt(x,16)/255);
    const light = x => x <= .04045 ? x/12.92 : ((x+.055)/1.055)**2.4;
    const luminance = .2126*light(r)+.7152*light(g)+.0722*light(b);
    root.style.setProperty("--ink", luminance > .18 ? "#080e19" : "#ffffff");
    $("themePreset").value = preset;
    $("themeRadius").value = radius;
    $("themeAccent").value = accent;
    colors();
    if (save) {
      try { localStorage.setItem("fh.theme", JSON.stringify(prefs)); }
      catch { toast("浏览器未允许保存主题","err"); }
    }
  }
  function colors() {
    for (const [input,label] of hexLabels) label.textContent = input.value.toUpperCase();
  }
  function theme() {
    try {
      const saved = JSON.parse(localStorage.getItem("fh.theme"));
      if (Object.hasOwn(presets,saved.preset) && Object.hasOwn(radii,saved.radius)) prefs = saved;
    } catch {}
    for (const input of document.querySelectorAll('input[type="color"]:not(#pKeyColorPicker)')) {
      const label = document.createElement("code");
      input.after(label);
      hexLabels.set(input,label);
      input.addEventListener("input",colors);
    }
    $("themePreset").onchange = e => { prefs.preset = e.target.value; delete prefs.custom; applyTheme(true); };
    $("themeRadius").onchange = e => { prefs.radius = e.target.value; applyTheme(true); };
    $("themeAccent").oninput = e => { prefs.custom = e.target.value; applyTheme(true); };
    $("resetAccent").onclick = () => { delete prefs.custom; applyTheme(true); };
    applyTheme();
  }

  function remove(sid) {
    $("removeTitle").textContent = "删除角色 · "+sid;
    $("removeId").value = "";
    $("removeFolder").textContent = "workspace/"+sid;
    $("removeLocal").checked = true;
    $("removePublished").checked = false;
    const button = $("removeConfirm");
    button.disabled = true;
    $("removeId").oninput = e => { button.disabled = e.isComposing || e.target.value !== sid; };
    $("modalRemove").classList.remove("hidden");
    $("removeId").focus();
    button.onclick = async () => {
      const confirm_id = $("removeId").value;
      if (confirm_id !== sid || !await editor.flush()) return;
      button.disabled = true;
      try {
        const result = await api("/api/skins/"+sid, {method:"DELETE", body:JSON.stringify({
          confirm_id, delete_workspace:$("removeLocal").checked, delete_published:$("removePublished").checked
        })});
        $("modalRemove").classList.add("hidden");
        for (const key of drafts.keys()) if (JSON.parse(key)[0] === sid) drafts.delete(key);
        try {
          for (const key of Object.keys(localStorage)) {
            if (key.startsWith("fh.pending."+sid+".")) localStorage.removeItem(key);
          }
        } catch {}
        prompts.forget(sid);
        alignment.forget(sid);
        combinations.delete(sid);
        if (state.currentSkin?.skin_id === sid) {
          state.sse?.close();
          state.sse = state.currentSkin = state.currentPoseId = null;
        }
        const {config,watcher} = await api("/api/config");
        Object.assign(state.config,{active_slot:config.active_slot,watcher_enabled:config.watcher_enabled});
        state.watcher = watcher;
        renderTopbar();
        await workspace.loadSkins();
        if (result.leftovers.length) toast("已移除角色，仍有占用目录需手动清理 "+result.leftovers.join("、"),"err");
        else toast("已删除角色 "+sid,"ok");
      } catch (err) { toast(err.message,"err"); button.disabled = false; }
    };
  }

  function wall() {
    const root = $("skinWall"), current = state.currentSkin;
    root.replaceChildren();
    $("skinCount").textContent = state.skins.length;
    $("skinHeading").textContent = current?.name || "";
    $("studio").classList.toggle("no-skin", !current);
    $("btnNewPose").disabled = !current;
    for (const card of state.skins) {
      const sid = card.skin_id, active = sid === current?.skin_id;
      const box = document.createElement("article");
      box.classList.toggle("selected",active);
      const pick = document.createElement("button");
      pick.className = "pick";
      const thumb = document.createElement(card.thumbnail?.includes("default-video") ? "video" : card.thumbnail ? "img" : "span");
      thumb.className = "thumb";
      if (card.thumbnail) { thumb.muted = true; thumb.src = card.thumbnail; }
      else thumb.textContent = card.name.slice(0,1);
      const title = document.createElement("strong"), info = document.createElement("small");
      title.textContent = card.name;
      const total = active ? current.poses.length : card.action_count ?? card.poses.length;
      const count = active ? current.poses.filter(p=>p.published).length : card.published_count;
      info.textContent = sid+"\n"+total+" 个动作 · 已发布 "+(count || 0)+"\n"+
        (card.warning || (card.workspace_bytes == null ? "占用未知" : formatBytes(card.workspace_bytes)));
      pick.append(thumb,title,info);
      pick.onclick = () => workspace.loadSkinDetail(sid).catch(err=>toast(err.message,"err"));
      const open = document.createElement("button"), del = document.createElement("button");
      open.className = "btn btn-ghost";
      open.textContent = "打开素材目录";
      open.onclick = () => api("/api/skins/"+sid+"/open-folder",{method:"POST"}).catch(err=>toast(err.message,"err"));
      del.className = "btn btn-danger-ghost";
      del.textContent = "删除";
      del.onclick = () => remove(sid);
      box.append(pick,open,del);
      root.appendChild(box);
    }
    applyTheme();
  }

  function formatBytes(bytes) {
    return bytes >= 2**30 ? (bytes/2**30).toFixed(2)+" GB" : (bytes/2**20).toFixed(2)+" MB";
  }

  async function upload(kind, files) {
    const sid = state.currentSkin?.skin_id, pid = state.currentPoseId;
    if (!sid || !pid || !files.length) return;
    let n = 0;
    for (const file of files) {
      try {
        const body = new FormData();
        body.append("file",file);
        await api(`/api/skins/${sid}/poses/${pid}/upload/${kind}?client=${clientId}`,{method:"POST",body});
        n++;
      } catch (err) { toast(file.name+" · "+err.message,"err"); }
    }
    if (n) {
      toast("已导入 "+n+" 个文件 · "+pid,"ok");
      try { await refreshMedia(sid,pid); } catch (err) { toast(err.message,"err"); }
    }
  }

  const combinations = new Map();
  function combine(poses,step,m) {
    if (!poses.length) return "";
    const count = Math.min(4,Math.max(1,Math.trunc(Number(m)) || 2));
    const video = step === "step2";
    const lines = poses.map((pose,i) => {
      const p = {...pose,...draftFor(pose)};
      const raw = p[step+"_prompt"];
      const sid = state.currentSkin.skin_id;
      const prefix = state.config.auto_prefix_pose_tag ? "FH_"+sid.length+"_"+sid+"_POSE_"+p.pose_id.toUpperCase()+" " : "";
      const prompt = raw?.trim() ? raw : prompts.build(p,prompts.currentGenes())[Number(video)];
      return `${i+1}. ${p.title} [${p.pose_id}] × ${count}\n${prefix}${prompt}`;
    });
    return [`${video ? "Step 2 视频" : "Step 1 底图"} · 共 ${poses.length} 个动作 × 每动作 ${count} 份 = 共 ${poses.length*count} 份`,
      "按编号依次生成，每份独立输出，保持角色一致，勿拼图或合并动作。", ...lines].join("\n\n");
  }

  function choices() {
    const {skin_id:sid,poses} = state.currentSkin;
    const container = $("comboChoices"), area = $("comboText");
    const data = combinations.get(sid) || {step:"step1",count:2,ids:new Set()};
    combinations.set(sid,data);
    $("copies").value = data.count;
    $("comboStep").value = data.step;
    container.replaceChildren();
    const checks = [];
    const generate = () => {
      data.step = $("comboStep").value;
      data.count = Math.min(4,Math.max(1,Math.trunc(+$("copies").value) || 2));
      $("copies").value = data.count;
      const selected = poses.filter((_,i)=>checks[i].checked);
      data.ids = new Set(selected.map(p=>p.pose_id));
      area.value = data.text = combine(selected,data.step,data.count);
      data.edited = false;
    };
    for (const p of poses) {
      const label = document.createElement("label"), check = document.createElement("input");
      check.type = "checkbox";
      check.checked = data.ids.has(p.pose_id);
      check.onchange = generate;
      label.append(check,p.title+" · "+p.pose_id);
      container.appendChild(label);
      checks.push(check);
    }
    $("unconfirmed").onclick = () => {
      const key = $("comboStep").value === "step1" ? "image_confirmed" : "video_confirmed";
      checks.forEach((c,i)=>c.checked = !poses[i][key]);
      generate();
    };
    area.oninput = () => { data.text = area.value; data.edited = true; };
    $("comboStep").onchange = $("copies").onchange = $("comboBuild").onclick = generate;
    $("combo").ontoggle = () => { if ($("combo").open && !data.edited) generate(); };
    if (data.edited) area.value = data.text;
    else generate();
  }

  function bind() {
    theme();
    $("addSkin").onclick = () => $("btnNewSkin").click();
    $("comboCopy").onclick = async () => {
      if (!$("comboText").value.trim()) return toast("请先勾选动作");
      try { await prompts.copyText($("comboText").value); toast("组合指令已复制","ok"); }
      catch (err) { toast(err.message,"err"); }
    };
    $("showRemoved").onclick = async () => {
      try {
        const ids = await api("/api/library/removed");
        const list = $("removedList");
        list.replaceChildren();
        ids.forEach(id=>list.add(new Option(id,id)));
        for (const el of [list,$("restoreSkin")]) el.classList.toggle("hidden",!ids.length);
        if (!ids.length) toast("没有已移除角色");
      } catch (err) { toast(err.message,"err"); }
    };
    $("restoreSkin").onclick = async () => {
      const sid = $("removedList").value;
      if (!sid || !await editor.flush()) return;
      try {
        await api("/api/skins/"+sid+"/restore",{method:"POST"});
        await workspace.loadSkins(sid);
        for (const id of ["removedList","restoreSkin"]) $(id).classList.add("hidden");
        toast("已重新接管保留成品，已删除的素材和任务无法恢复","ok");
      } catch (err) { toast(err.message,"err"); }
    };
    $("stagePick").onclick = () => $("btnOpenEyedropper").click();
    for (const kind of ["image","video","stage"]) {
      const input = $(kind+"Files"), box = kind==="stage" ? $("previewStage") : $(kind+"Drop");
      input.onchange = () => { upload(kind==="stage" ? "video" : kind,[...input.files]); input.value = ""; };
      box.ondragover = e => { e.preventDefault(); box.classList.add("over"); };
      box.ondragleave = e => { if (!box.contains(e.relatedTarget)) box.classList.remove("over"); };
      box.ondrop = e => {
        e.preventDefault();
        box.classList.remove("over");
        upload(kind==="stage" ? "video" : kind,[...e.dataTransfer.files]);
      };
    }
  }
  return {bind,wall,colors,choices,combine};
})();
