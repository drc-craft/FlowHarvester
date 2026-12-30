const prompts = (() => {
  const genes = ["appearance","anatomy","props","backdrop"];
  const geneDrafts = new Map();
  const blocks = ["composition","motion"];
  const steps = ["step1","step2"];
  const inputs = key => $("inputStep" + key.at(-1) + "Prompt");
  function currentGenes() {
    const skin = state.currentSkin;
    return {backdrop:"#00FF00",...skin.genes, ...geneDrafts.get(skin.skin_id)};
  }
  function render(pose) {
    ai.reset();
    for (const k of genes) $(k).value = currentGenes()[k] ?? "";
    if (!pose) return;
    const data = {...pose, ...draftFor(pose)};
    for (const k of blocks) $(k).value = data[k] ?? "";
    for (const step of steps) {
      const locked = Boolean(data[step+"_locked"]);
      $("lock"+step.at(-1)).checked = locked;
    }
  }
  function build(p, g) {
    const framing = {
      left_edge:"Peek in from the left edge, touching only the left border.",
      right_edge:"Peek in from the right edge, touching only the right border.",
      bottom_edge:"Peek up from the bottom edge, touching only the bottom border."
    }[p.anchor] || "Centered full body, generous clear margins on all sides.";
    const color = (g.backdrop || "#00FF00").toUpperCase();
    return [
      [g.appearance,g.anatomy,g.props,p.composition || p.description || p.title,
        "Stable static first frame, sharp focus, no motion blur.",framing,
        "Uniform solid "+color+" chroma backdrop, no ground shadow, no green/chroma spill, 16:9, no text or watermark."
      ].filter(Boolean).join(" "),
      [g.anatomy,p.motion || "Subtle breathing and natural blinking.",
        p.loop === false ? "Single gentle movement, settle smoothly." : "Seamless subtle motion loop, matching first and last frames.",
        "fixed static eye-level camera, zero camera movement, consistent background exposure, no subject drift."
      ].filter(Boolean).join(" ")
    ];
  }
  function fill(pose, replace = 0) {
    const draft = draftFor(pose);
    const p = {...pose,...draft};
    const recipe = build(p,currentGenes());
    let count = 0;
    steps.forEach((step,i) => {
      const k = step+"_prompt";
      if (p[step+"_locked"] || (replace ? replace !== i+1 : p[k])) return;
      draft[k] = recipe[i];
      if (pose === getCurrentPose()) inputs(step).value = recipe[i];
      count++;
    });
    return count;
  }

  async function batch(rows, ask = false) {
    const skin = state.currentSkin, changes = Object.create(null), snapshots = [];
    for (const {pose,candidate} of rows) {
      const draft = draftFor(pose);
      const patch = candidate ? {composition:candidate.composition,motion:candidate.motion} : {};
      const p = {...pose,...draft,...patch};
      const recipe = build(p,currentGenes());
      steps.forEach((step,i) => {
        const key = step+"_prompt";
        if (!p[step+"_locked"] && !pose[step+"_locked"] && !pose[key]?.trim() && !(key in draft))
          patch[key] = recipe[i];
      });
      if (!Object.keys(patch).length) continue;
      changes[pose.pose_id] = patch;
      snapshots.push({pose,draft,before:{...draft},patch});
    }
    if (!snapshots.length) return toast("没有可写入的动作");
    if (ask && !confirm("确认保存以下提示词？\n"+snapshots.map(({pose,patch}) =>
      pose.title+" · "+Object.values(patch).join("\n")).join("\n"))) return;
    await api('/api/skins/'+skin.skin_id+'/prompts',{method:"PATCH",body:JSON.stringify(changes)});
    for (const {pose,draft,before,patch} of snapshots) {
      Object.assign(pose,patch);
      for (const k of Object.keys(patch)) {
        if (draft[k] === before[k]) delete draft[k];
        if (pose === getCurrentPose() && !(k in draft)) {
          (blocks.includes(k) ? $(k) : inputs(k.slice(0,5))).value = patch[k];
        }
      }
    }
    toast("已保存 "+snapshots.length+" 个动作","ok");
  }

  function bindPromptDrafts() {
    for (const step of [1, 2]) {
      const input = $("inputStep" + step + "Prompt");
      input.oninput = () => {
        const pose = getCurrentPose();
        if (!pose) return;
        const draft = draftFor(pose);
        draft["step"+step+"_prompt"] = input.value;
        if (input.value.trim()) {
          $("lock"+step).checked = true;
          draft["step"+step+"_locked"] = true;
        }
      };
    }
  }

  async function savePrompts(sid, pose) {
    const fields = {
      step1_prompt: $("inputStep1Prompt").value,
      step2_prompt: $("inputStep2Prompt").value,
    };
    const draft = draftFor(pose);
    for (const k of [...blocks,"step1_locked","step2_locked"]) {
      if (k in draft) fields[k] = draft[k];
    }
    for (const step of steps) {
      const key = step+"_prompt";
      if (fields[key] === pose[key]) {
        if (draft[key] === fields[key]) delete draft[key];
        delete fields[key];
      }
    }
    await api(`/api/skins/${sid}/poses/${pose.pose_id}`, {
      method: "PUT", body: JSON.stringify(fields),
    });
    const current = state.currentSkin.skin_id === sid &&
      state.currentSkin.poses.find(p => p.pose_id === pose.pose_id);
    if (current) Object.assign(current, fields);
    for (const k of Object.keys(fields)) {
      if (draft[k] === fields[k]) delete draft[k];
    }
    return {...pose,...fields};
  }

  // ==================== 剪贴板与锁定监听槽位 ====================

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    const copied = document.execCommand("copy");
    ta.remove();
    if (!copied) throw Error("剪贴板不可用");
  }

  async function copyPromptAndLock(mode) {
    const pose = getCurrentPose();
    if (!pose) return;

    const sid = state.currentSkin.skin_id;
    const fields = await savePrompts(sid, pose);
    if (state.currentSkin.skin_id !== sid || state.currentPoseId !== pose.pose_id) return;
    const rawPrompt = fields[mode + "_prompt"];
    const prefix = state.config.auto_prefix_pose_tag ? `FH_${sid.length}_${sid}_POSE_${pose.pose_id.toUpperCase()} ` : "";
    await copyText(`${prefix}${rawPrompt}`);

    const slot = {
      skin_id: sid,
      pose_id: pose.pose_id,
      mode,
    };
    await api("/api/active-slot", { method: "POST", body: JSON.stringify(slot) });
    state.config.active_slot = slot;
    renderTopbar();
    workspace.renderPoseList();
    toast(`已复制并锁定监听：${pose.pose_id} [${mode === "step1" ? "底图模式" : "视频模式"}]`, "ok");
  }

  async function advance() {
    const pose = getCurrentPose(), skin = state.currentSkin;
    const kind = $("advanceMode").value, key = "selected_"+kind;
    const flag = kind+"_confirmed", mode = kind === "image" ? "step1" : "step2";
    if (!pose.assets[kind+"s"].some(a => a.filename === pose[key])) throw Error("请先选定有效素材");
    if (!await editor.flush() || getCurrentPose() !== pose) return;
    await savePrompts(skin.skin_id,pose);
    if (getCurrentPose() !== pose) return;
    const selected = pose[key];
    await api(`/api/skins/${skin.skin_id}/poses/${pose.pose_id}`, {
      method:"PUT", body:JSON.stringify({[key]:selected,[flag]:true})
    });
    pose[flag] = true;
    if (getCurrentPose() !== pose || pose[key] !== selected) return;
    workspace.renderAssets(pose);
    const i = skin.poses.indexOf(pose);
    const next = [...skin.poses.slice(i+1),...skin.poses.slice(0,i)].find(p => !p[flag]);
    if (!next) return toast("本轮全部确认","ok");
    state.currentPoseId = next.pose_id;
    workspace.renderPoseList();
    workspace.renderPoseDetail();
    if (!inputs(mode).value.trim()) return toast("下一条提示词为空，请先填写");
    await copyPromptAndLock(mode);
  }

  async function saveGenes(generate) {
    const skin = state.currentSkin, sid = skin.skin_id;
    if (!await editor.flush() || state.currentSkin !== skin) return;
    const draft = geneDrafts.get(sid), values = currentGenes();
    const patch = Object.fromEntries(genes.map(k=>[k,values[k] ?? ""]));
    skin.genes = await api("/api/skins/"+sid+"/genes",{method:"PATCH",body:JSON.stringify(patch)});
    if (draft === geneDrafts.get(sid)) geneDrafts.delete(sid);
    if (!generate) return toast("基因已保存","ok");
    if (state.currentSkin !== skin || geneDrafts.has(sid)) return toast("基因已保存，页面已变化，请重新生成");
    if (!skin.poses.length) {
      await api("/api/skins/"+sid+"/templates/minimal",{method:"POST"});
      if (state.currentSkin !== skin) return;
      await workspace.loadSkinDetail(sid);
    }
    if (state.currentSkin?.skin_id !== sid || geneDrafts.has(sid)) return;
    await batch(state.currentSkin.poses.map(pose=>({pose})));
    if (state.currentSkin?.skin_id === sid && $("combo").open) product.choices();
  }

  function bindPrompts() {
    const run = fn => async e => {
      e.target.disabled = true;
      try { await fn(); } catch (err) { toast(err.message,"err"); }
      finally { e.target.disabled = false; }
    };
    $("advance").onclick = run(advance);
    $("supplement").onclick = run(async () => {
      const sid = state.currentSkin.skin_id;
      const res = await api(`/api/skins/${sid}/templates/${$("package").value}`,{method:"POST"});
      if (state.currentSkin.skin_id === sid) await workspace.loadSkinDetail(sid);
      toast(`新增 ${res.added} 个动作`,"ok");
    });
    for (const k of genes) $(k).oninput = () => {
      const sid = state.currentSkin.skin_id;
      geneDrafts.set(sid,{...geneDrafts.get(sid),[k]:$(k).value});
    };
    for (const button of document.querySelectorAll("[data-color]")) button.onclick = () => {
      $("backdrop").value = button.dataset.color;
      $("backdrop").oninput();
      product.colors();
    };
    $("saveGenes").onclick = run(() => saveGenes(false));
    $("fillAll").onclick = run(() => saveGenes(true));
    for (const k of blocks) $(k).oninput = () => draftFor(getCurrentPose())[k] = $(k).value;
    for (const n of [1,2]) {
      $("lock"+n).onchange = run(async () => {
        const pose = getCurrentPose();
        const locked = $("lock"+n).checked;
        draftFor(pose)[`step${n}_locked`] = locked;
        await savePrompts(state.currentSkin.skin_id,pose);
      });
      $("redo"+n).onclick = () => {
        if (confirm("替换本步未锁的原文草稿？")) fill(getCurrentPose(),n);
      };
    }
    $("assemble").onclick = () => fill(getCurrentPose());

    // Prompt 复制与保存
    $("btnCopyStep1").onclick = () => copyPromptAndLock("step1");
    $("btnCopyStep2").onclick = () => copyPromptAndLock("step2");
    $("btnSavePrompts").onclick = async () => {
      const pose = getCurrentPose();
      if (!pose) return;
      await savePrompts(state.currentSkin.skin_id, pose);
      toast("Prompt 已保存", "ok");
    };
  }

  return { forget:sid=>geneDrafts.delete(sid), saveGenes, batch, dirty: () => geneDrafts.size > 0, render, build, fill, currentGenes, copyText, savePrompts, bindPrompts, bindPromptDrafts };
})();
