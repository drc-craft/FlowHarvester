const editor = (() => {
  const slots = {
    proud_hips:"傲娇和好", screen_squish_peek:"偷看", idle_playful:"玩耍", sad_cry:"难过",
    dock_peek_left:"左探头", dock_peek_right:"右探头", eat_rice:"吃饭", wave_hello:"招手",
    dock_sit:"窗口坐姿", dizzy_overload:"眩晕过载", state_overload:"系统过载", walk_step:"漫游",
    touch_warn:"触摸警告", peek_bottom:"底边探头", drink_boba:"喝饮料", pose_drink_boba:"点心",
    pose_angry_tantrum: "生气反馈", touch_angry: "戳击生气", thinking: "思考",
    work_notebook: "笔记本思考", sleep: "睡眠", pose_sleep_hug_tail: "抱尾入睡",
    pose_work_laptop: "工作", work_typing: "打字", touch_happy: "开心触摸",
    pose_music_chill: "听歌", music_groove: "律动", pose_music_drums: "架子鼓",
  };
  const pending = new Map();
  const key = (sid, pid) => "fh.pending." + sid + "." + pid;
  let timer, saving, lastPose, refresh = false;

  function status(message, error = false) {
    $("syncStatus").textContent = message;
    $("syncStatus").classList.toggle("error", error);
  }
  function queue(field, value, global = false) {
    const skin = state.currentSkin;
    const pid = global ? null : state.currentPoseId;
    const base = "/api/skins/" + skin.skin_id;
    const url = pid ? base + "/poses/" + pid : base + "/manifest";
    const change = pending.get(url) || { skin, pid, fields: {} };
    if (field === "slots") value = {...change.fields.slots, ...value};
    change.fields[field] = value;
    pending.set(url, change);
    status("等待保存…");
    clearTimeout(timer);
    timer = setTimeout(flush, 350);
  }
  async function drain() {
    while (pending.size) {
      const [url, {skin, pid, fields}] = pending.entries().next().value;
      pending.delete(url);
      let result;
      try {
        result = await api(url, {method: pid ? "PUT" : "PATCH", body: JSON.stringify(fields), keepalive:true});
      } catch (err) {
        const newer = pending.get(url)?.fields || {};
        const retry = {...fields, ...newer};
        if (fields.slots) retry.slots = {...fields.slots, ...newer.slots};
        pending.set(url, {skin, pid, fields:retry});
        throw err;
      }
      if (state.currentSkin !== skin) continue;
      if (pid) {
        const pose = skin.poses.find(p => p.pose_id === pid);
        if (!pose) continue;
        const updated = result.pose;
        for (const k of ["title","category","tags","anchor","layout_mode","menuVisible","loop","slots"]) pose[k] = updated[k];
        if (pose.published && fields.slots) {
          const map = skin.manifest.fallbacks ||= {};
          for (const [slot, checked] of Object.entries(fields.slots)) {
            if (checked) map[slot] = pid;
            else if (map[slot] === pid) delete map[slot];
          }
        }
        if (pid === state.currentPoseId && !pending.has(url)) {
          $("poseTitleView").textContent = pose.title;
          $("poseCategoryBadge").textContent = pose.category;
          $("poseCategoryBadge").className = "cat-badge cat-" + pose.category.slice(0,2);
          if (document.activeElement !== $("pubTags")) $("pubTags").value = pose.tags.join(", ");
          if (document.activeElement !== $("menuTags")) $("menuTags").value = $("pubTags").value;
          if ("anchor" in fields) {
            delete draftFor(pose).layout;
            encoding.layout(pose);
            encoding.changes(pose,chroma.collectChromaParams());
          }
          hint(pose);
        }
        workspace.renderPoseList();
        status(pose.published ? "已同步至 skin.json" : "草稿已保存 · 发布后写入清单");
      } else {
        skin.name = result.name;
        for (const [k, v] of Object.entries(fields)) {
          if (k === "zones") (skin.manifest.interaction ||= {}).zones = v;
          else if (k === "name" || k === "defaultPose") skin.manifest[k] = v;
          else (skin.manifest[k === "systemPrompt" ? "persona" : "theme"] ||= {})[k] = v;
        }
        const option = state.skins.find(s => s.skin_id === skin.skin_id);
        if (option) option.name = skin.name;
        workspace.renderSkinSelector();
        status(skin.revision ? "已同步至 skin.json" : "全局草稿已保存");
      }
      refresh = true;
    }
  }
  async function flush() {
    clearTimeout(timer);
    if (saving) return saving;
    if (!pending.size) return true;
    saving = drain().then(() => true).catch(e => { status("保存失败 · " + e.message, true); toast(e.message,"err"); return false; })
      .finally(() => { saving = null; });
    return saving;
  }
  function hint(pose) {
    const missing = !/[一-鿿]/.test(pose.title);
    $("menuState").classList.toggle("warn", missing);
    $("menuState").textContent = missing ? "请补充中文标题" : pose.published ? "实时同步" : "发布前草稿";
    if (missing) $("menuEditor").open = true;
  }
  function fill(id, values) {
    for (const el of $(id).querySelectorAll("[data-keyname]")) {
      const k = el.dataset.keyname;
      if (el.type === "checkbox") el.checked = values[k] ?? true;
      else el.value = k === "tags" ? values.tags.join(", ") : values[k] ?? "";
    }
  }
  function poseOptions(doc) {
    const select = $("globalFields").querySelector("select");
    select.replaceChildren();
    for (const [pid, entry] of Object.entries(doc.poses)) select.add(new Option(entry.label || pid, pid));
    select.disabled = !select.length;
    if (select.disabled) select.add(new Option("首次发布后可选", ""));
    select.value = doc.defaultPose || "";
  }
  function render(pose) {
    const skin = state.currentSkin;
    if (!skin) return;
    const doc = skin.manifest;
    poseOptions(doc);
    fill("globalFields", {accentColor:"#38bdf8", ...doc.theme, ...doc.persona, name:skin.name, defaultPose:doc.defaultPose});
    if (!pose) return;
    if (lastPose !== skin.skin_id + "/" + pose.pose_id) {
      lastPose = skin.skin_id + "/" + pose.pose_id;
      status(pose.published ? "已读取 skin.json" : "动作尚未发布");
    }
    fill("menuFields", pose);
    const kind = doc.poses[pose.pose_id]?.kind;
    const locked = !!kind && kind !== "video";
    for (const el of [...$("menuFields").querySelectorAll("[data-keyname]"),$("saveMenu"),$("pubTags"),$("pubLoop")])
      el.disabled = locked;
    $("btnPublish").title = locked ? "仅支持视频姿态" : "";
    hint(pose);
    const choices = $("slotChoices");
    choices.replaceChildren();
    for (const slot of new Set([...Object.keys(slots), ...Object.keys(doc.fallbacks || {})])) {
      const label = document.createElement("label");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = pose.published ? doc.fallbacks?.[slot] === pose.pose_id : pose.slots.includes(slot);
      check.onchange = () => queue("slots", {[slot]:check.checked});
      label.title = slot + " → " + (doc.fallbacks?.[slot] || "未绑定");
      label.append(check, " " + (Object.hasOwn(slots, slot) ? slots[slot] : slot));
      choices.append(label);
    }
    retryState(skin.skin_id, pose);
  }
  function retryState(sid, pose) {
    const issue = JSON.parse(localStorage.getItem(key(sid, pose.pose_id)) || "null");
    $("syncIssue").textContent = issue?.message || (pose.pending ? "有已编码的暂存批次，等待同步。" : "");
    $("retrySync").classList.toggle("hidden", !issue && !pose.pending);
    $("retrySync").onclick = async () => {
      if (issue?.action === "publish") return $("btnPublish").click();
      try {
        await api("/api/skins/" + sid + "/poses/" + pose.pose_id + "/retry", {method:"POST"});
        clear(sid, pose.pose_id);
        if (state.currentSkin.skin_id === sid) await workspace.loadSkinDetail(sid);
        toast("暂存产物已同步至工作区","ok");
      } catch (e) { blocked(sid, pose.pose_id, "retry", e.message); }
    };
  }
  function clear(sid, pid) { localStorage.removeItem(key(sid, pid)); }
  function blocked(sid, pid, action, message) {
    localStorage.setItem(key(sid, pid), JSON.stringify({action, message}));
    if (state.currentSkin.skin_id === sid && state.currentPoseId === pid) retryState(sid, getCurrentPose());
    toast(message, "err");
  }
  function published(pose) {
    poseOptions(state.currentSkin.manifest);
    hint(pose);
    retryState(state.currentSkin.skin_id, pose);
    status("已同步至 skin.json");
  }
  function changed(revision) {
    if (state.currentSkin && revision !== state.currentSkin.revision) refresh = true;
  }
  function bindText(el, save) {
    let composing = false;
    el.oncompositionstart = () => { composing = true; };
    el.oncompositionend = () => {
      composing = false;
      save();
    };
    el.oninput = e => {
      if (!composing && !e.isComposing) save();
    };
  }

  function bind() {
    const tags = str => str.split(/[,，]/).map(s => s.trim()).filter(Boolean);
    for (const el of document.querySelectorAll("[data-keyname]")) {
      const k = el.dataset.keyname;
      bindText(el, () => {
        const v = el.type === "checkbox" ? el.checked : k === "tags" ? tags(el.value) : el.value;
        queue(k, v, !!el.closest("#globalFields"));
      });
    }
    bindText($("pubTags"), () => queue("tags", tags($("pubTags").value)));
    $("pubLoop").onchange = () => queue("loop", $("pubLoop").checked);
    $("saveMenu").onclick = () => { queue("title", $("menuLabel").value); flush(); };
    for (const symbol of ["✨","💢","🙇‍♀️","🛟","🐳","💤","🎧","💡","💻","🫧","☕","❤️"]) {
      const btn = document.createElement("button");
      btn.textContent = symbol;
      btn.onclick = () => {
        const el = $("menuLabel");
        if (el.disabled) return;
        el.value = symbol + " " + el.value.replace(/^[^\p{L}\p{N}]+/u, "");
        queue("title", el.value);
      };
      $("emojiChoices").append(btn);
    }
    window.addEventListener("pagehide", flush);
    let checking = false;
    setInterval(async () => {
      if (!refresh || checking) return;
      const skin = state.currentSkin;
      const busy = () => placement.dragging() || saving || pending.size || document.hidden || document.activeElement?.closest("input, select, textarea");
      if (!skin || busy()) return;
      checking = true;
      try {
        const url = "/api/skins/" + skin.skin_id;
        const {skin: next} = await api(url);
        if (busy() || skin !== state.currentSkin) return;
        refresh = false;
        state.currentSkin = next;
        const replaced = !next.poses.some(p=>p.pose_id === state.currentPoseId);
        if (replaced) state.currentPoseId = next.poses[0]?.pose_id || null;
        alignment.render();
        const option = state.skins.find(s => s.skin_id === next.skin_id);
        if (option) option.name = next.name;
        workspace.renderSkinSelector();
        workspace.renderPoseList();
        const pose = getCurrentPose();
        if (replaced) workspace.renderPoseDetail();
        else render(pose);
        product.colors();
        product.choices();
        if (pose) {
          $("poseTitleView").textContent = pose.title;
          $("poseCategoryBadge").textContent = pose.category;
          $("poseCategoryBadge").className = "cat-badge cat-" + pose.category.slice(0,2);
          if (document.activeElement !== $("pubTags")) $("pubTags").value = pose.tags.join(", ");
          $("pubLoop").checked = pose.loop;
          $("posePublishedBadge").classList.toggle("hidden", !pose.published);
          $("btnDeletePose").textContent = pose.published ? "清除本地任务" : "删除动作";
          workspace.renderAssets(pose);
          preview.renderStage(pose);
          if (!draftFor(pose).zone_draft) placement.reset(draftFor(pose));
          chroma.renderChromaParams(pose);
        }
      } catch (e) { status(e.message,true); }
      finally { checking = false; }
    }, 2500);
  }
  return {queue,dirty: () => Boolean(saving || pending.size), bind, render, flush, changed, published, blocked, clear, retryState};
})();
