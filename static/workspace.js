const workspace = (() => {
  // ==================== 皮肤与动作列表 ====================

  function renderSkinSelector() {
    product.wall();
    const sel = $("skinSelect");
    sel.innerHTML = "";
    for (const s of state.skins) {
      const opt = document.createElement("option");
      opt.value = s.skin_id;
      opt.textContent = `${s.name} (${s.skin_id})`;
      sel.appendChild(opt);
    }
    if (state.currentSkin) {
      sel.value = state.currentSkin.skin_id;
      $("skinDesc").textContent = state.currentSkin.description || `共 ${state.currentSkin.poses.length} 个动作`;
    }
  }

  function renderPoseList() {
    const box = $("poseList");
    box.innerHTML = "";
    const skin = state.currentSkin;
    if (!skin) return;

    const activeSlot = state.config?.active_slot;

    for (const pose of skin.poses) {
      const filter = $("poseFilter").value, query = ($("poseSearch").value || "").trim().toLowerCase();
      if (query && !(pose.title+" "+pose.pose_id).toLowerCase().includes(query)) continue;
      if (filter === "dirty" && !alignment.changed(pose) || filter === "new" && pose.published ||
          filter?.startsWith("L") && !pose.category.startsWith(filter)) continue;
      const isSelected = pose.pose_id === state.currentPoseId;
      const isListening = activeSlot && activeSlot.skin_id === skin.skin_id && activeSlot.pose_id === pose.pose_id;
      const catKey = pose.category.startsWith("L1") ? "L1" : pose.category.startsWith("L2") ? "L2" : "L3";
      const imgN = pose.assets?.images?.length || 0;
      const vidN = pose.assets?.videos?.length || 0;
      const hasWebm = Boolean(pose.assets?.processed?.webm);

      const item = document.createElement("div");
      item.className = `pose-item ${isSelected ? "active" : ""} ${isListening ? "listening" : ""}`;
      item.innerHTML = `
        <div class="pose-item-top">
          <span class="pose-item-title"></span>
          <span class="cat-badge cat-${catKey}">${catKey}</span>
        </div>
        <div class="pose-item-meta">
          <span><code>${pose.pose_id}</code></span>
          <span>🖼${imgN} 🎬${vidN} ${hasWebm ? "✨" : ""} ${pose.published ? "✅" : ""}</span>
        </div>
      `;
      item.querySelector(".pose-item-title").textContent = pose.title;
      item.classList.toggle("missing-label", !/[一-鿿]/.test(pose.title));
      item.onclick = async () => {
        if (!await editor.flush()) return;
        delete $("studio").dataset.side;
        state.currentPoseId = pose.pose_id;
        renderPoseList();
        renderPoseDetail();
      };
      box.appendChild(item);
    }
  }

  function renderPoseDetail() {
    const pose = getCurrentPose();
    preflight.close();
    editor.render(pose);
    prompts.render(pose);
    if (!pose) {
      $("sourceVideo").pause();
      $("poseEmptyState").classList.remove("hidden");
      $("poseWorkbench").classList.add("hidden");
      return;
    }
    $("poseEmptyState").classList.add("hidden");
    $("poseWorkbench").classList.remove("hidden");

    $("btnDeletePose").textContent = pose.published ? "清除本地任务" : "删除动作";
    $("poseTitleView").textContent = pose.title;
    $("poseIdView").textContent = pose.pose_id;
    const catKey = pose.category.startsWith("L1") ? "L1" : pose.category.startsWith("L2") ? "L2" : "L3";
    const catEl = $("poseCategoryBadge");
    catEl.textContent = pose.category;
    catEl.className = `cat-badge cat-${catKey}`;
    $("poseDescView").textContent = pose.description || "";
    $("posePublishedBadge").classList.toggle("hidden", !pose.published);

    const draft = draftFor(pose);
    $("inputStep1Prompt").value = draft.step1_prompt ?? pose.step1_prompt ?? "";
    $("inputStep2Prompt").value = draft.step2_prompt ?? pose.step2_prompt ?? "";

    // 发布字段
    $("pubLoop").checked = Boolean(pose.loop);
    $("pubTags").value = (pose.tags || []).join(", ");
    $("publishInfo").textContent = pose.published_at
      ? `上次发布：${pose.published_at} -> ${state.config.mochidesk_dir}\\skins\\${state.currentSkin.skin_id}`
      : `目标目录：${state.config.mochidesk_dir}\\skins\\${state.currentSkin.skin_id}`;

    renderAssets(pose);
    preview.renderStage(pose);
    chroma.renderChromaParams(pose);
  }

  function renderAssets(pose) {
    $("confirmed").textContent = [pose.image_confirmed && "底图✓", pose.video_confirmed && "视频✓"].filter(Boolean).join(" ");
    const images = pose.assets?.images || [];
    const videos = pose.assets?.videos || [];
    $("imgCount").textContent = images.length;
    $("vidCount").textContent = videos.length;

    // Step 1 底图画廊
    const imgBox = $("imageGallery");
    imgBox.innerHTML = "";
    if (!images.length) {
      imgBox.innerHTML = `<div class="muted-text">暂无底图，点击上方「复制并锁定 [底图]」后去 Flow 下载即可自动归档。</div>`;
    } else {
      for (const img of images) {
        const isStar = pose.selected_image === img.filename;
        const card = document.createElement("div");
        card.className = `thumb-card ${isStar ? "selected" : ""}`;
        card.innerHTML = `
          <img src="${img.url}" alt="${img.filename}" title="点击设为选定底图" />
          <div class="thumb-meta">
            <div class="thumb-name" title="${img.filename}">${isStar ? "★ " : ""}${img.filename}</div>
            <div class="thumb-actions">
              <button class="btn btn-xs btn-secondary btn-png">复制 PNG</button>
              <button class="btn btn-xs btn-ghost btn-check">预检</button>
            </div>
            <div class="thumb-actions">
              <button class="btn btn-xs ${isStar ? "btn-primary" : "btn-secondary"} btn-star">${isStar ? "★已选" : "☆选定"}</button>
              <button class="btn btn-xs btn-ghost btn-copypath" title="复制本地绝对路径">路径</button>
              <button class="btn btn-xs btn-ghost btn-reveal" title="在资源管理器中定位">📂</button>
            </div>
          </div>
        `;
        card.querySelector(".btn-png").onclick = () => preflight.copy(card.querySelector("img"));
        card.querySelector(".btn-check").onclick = () => preflight.open(img);
        const selectImg = async () => {
          await api(`/api/skins/${state.currentSkin.skin_id}/poses/${pose.pose_id}`, {
            method: "PUT",
            body: JSON.stringify({ selected_image: img.filename }),
          });
          if (pose.selected_image !== img.filename) pose.image_confirmed = false;
          pose.selected_image = img.filename;
          if (getCurrentPose() === pose) renderAssets(pose);
          toast(`已标为选定底图: ${img.filename}`, "ok");
        };
        card.querySelector("img").onclick = selectImg;
        card.querySelector(".btn-star").onclick = selectImg;
        card.querySelector(".btn-copypath").onclick = async () => {
          await prompts.copyText(img.abs_path);
          toast("已复制图片路径，可直接粘贴到 Flow 上传窗口", "ok");
        };
        card.querySelector(".btn-reveal").onclick = async () => {
          await api("/api/system/reveal", { method: "POST", body: JSON.stringify({ path: img.abs_path }) });
        };
        imgBox.appendChild(card);
      }
    }

    // Step 2 视频列表
    const vidBox = $("videoGallery");
    vidBox.innerHTML = "";
    if (!videos.length) {
      vidBox.innerHTML = `<div class="muted-text">暂无视频，下载 .mp4 后自动归档。</div>`;
    } else {
      for (const vid of videos) {
        const isSel = pose.selected_video === vid.filename;
        const row = document.createElement("div");
        row.className = `video-row ${isSel ? "selected" : ""}`;
        const sizeKb = (vid.size_bytes / 1024).toFixed(0);
        row.innerHTML = `
          <div>
            <div>${isSel ? "▶ " : ""}${vid.filename}</div>
            <div class="muted-text">${sizeKb} KB</div>
          </div>
          <div>
            <button class="btn btn-xs btn-ghost btn-reveal" title="在资源管理器定位">📂</button>
          </div>
        `;
        row.onclick = async (e) => {
          if (e.target.closest(".btn-reveal")) return;
          await api(`/api/skins/${state.currentSkin.skin_id}/poses/${pose.pose_id}`, {
            method: "PUT",
            body: JSON.stringify({ selected_video: vid.filename }),
          });
          if (pose.selected_video !== vid.filename) pose.video_confirmed = false;
          pose.selected_video = vid.filename;
          if (getCurrentPose() === pose) renderAssets(pose);
          if (getCurrentPose() === pose) encoding.changes(pose, chroma.collectChromaParams());
          toast(`已选定视频源: ${vid.filename}`);
        };
        row.querySelector(".btn-reveal").onclick = async () => {
          await api("/api/system/reveal", { method: "POST", body: JSON.stringify({ path: vid.abs_path }) });
        };
        vidBox.appendChild(row);
      }
    }
  }

  async function loadSkins(targetSkinId = null) {
    const data = await api("/api/skins");
    state.skins = data.skins;
    const pickId = [targetSkinId,state.currentSkin?.skin_id,state.config?.active_slot?.skin_id]
      .find(id=>state.skins.some(s=>s.skin_id === id)) || state.skins[0]?.skin_id;
    if (pickId) {
      await loadSkinDetail(pickId);
    } else {
      ++loadSerial;
      state.sse?.close();
      state.sse = state.currentSkin = state.currentPoseId = null;
      $("skinDesc").textContent = "请先新建角色";
      $("poseWorkbench").classList.add("hidden");
      $("poseEmptyState").classList.remove("hidden");
      $("sourceVideo").pause();
      renderSkinSelector();
      renderPoseList();
      navigation.go("character");
    }
  }

  let loadSerial = 0;
  async function loadSkinDetail(skinId) {
    const serial = ++loadSerial;
    if (!await editor.flush()) return;
    const data = await api(`/api/skins/${skinId}`);
    if (serial !== loadSerial) return;
    const switched = state.currentSkin?.skin_id !== skinId;
    state.currentSkin = data.skin;
    alignment.render();
    if (switched || !state.sse) connectSSE(skinId);
    const option = state.skins.find(s => s.skin_id === skinId);
    if (option) Object.assign(option,{name:data.skin.name, action_count:data.skin.poses.length,
      published_count:data.skin.poses.filter(p=>p.published).length});
    product.choices();
    renderSkinSelector();

    const exists = state.currentSkin.poses.some((p) => p.pose_id === state.currentPoseId);
    if (!exists) {
      state.currentPoseId = state.currentSkin.poses[0]?.pose_id || null;
    }
    renderPoseList();
    renderPoseDetail();
    product.colors();
  }

  function bindWorkspace() {
    $("poseSearch").oninput = e => { if (!e.isComposing) renderPoseList(); };
    $("poseSearch").oncompositionend = $("poseFilter").onchange = renderPoseList;
    // 皮肤切换与新建
    $("skinSelect").onchange = async (e) => {
      await loadSkinDetail(e.target.value);
    };

    $("btnNewSkin").onclick = () => {
      $("newPackage").value = "minimal";
      $("modalNewSkin").classList.remove("hidden");
    };
    $("btnConfirmNewSkin").onclick = async () => {
      try {
        const skin_id = $("newSkinId").value.trim();
        const name = $("newSkinName").value.trim();
        const description = $("newSkinDesc").value.trim();
        const res = await api("/api/skins", { method: "POST", body: JSON.stringify({ skin_id, name, description, package: $("newPackage").value }) });
        $("modalNewSkin").classList.add("hidden");
        $("newSkinId").value = "";
        $("newSkinName").value = "";
        $("newSkinDesc").value = "";
        await loadSkins(res.skin.skin_id);
        navigation.go("character");
        toast(`已创建角色：${res.skin.name}`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    };

    // 新建与删除动作
    $("btnNewPose").onclick = () => $("modalNewPose").classList.remove("hidden");
    $("btnConfirmNewPose").onclick = async () => {
      try {
        const req = {
          pose_id: $("newPoseId").value.trim(),
          title: $("newPoseTitle").value.trim(),
          category: $("newPoseCategory").value,
          description: $("newPoseDesc").value.trim(),
        };
        const res = await api(`/api/skins/${state.currentSkin.skin_id}/poses`, {
          method: "POST",
          body: JSON.stringify(req),
        });
        $("modalNewPose").classList.add("hidden");
        $("newPoseId").value = "";
        $("newPoseTitle").value = "";
        $("newPoseDesc").value = "";
        state.currentPoseId = res.pose.pose_id;
        await loadSkinDetail(state.currentSkin.skin_id);
        toast(`已添加动作：${res.pose.title}`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    };

    $("btnDeletePose").onclick = async () => {
      const pose = getCurrentPose();
      if (!pose) return;
      const sid = state.currentSkin.skin_id;
      const warning = pose.published
        ? `清除「${pose.title}」的本地提示词、选片与参数覆盖？已发布的动作仍会从 skin.json 读取，磁盘素材保留。`
        : `确定删除动作槽位「${pose.title} (${pose.pose_id})」吗？（不会删除已归档的磁盘素材）`;
      if (!confirm(warning) || !await editor.flush()) return;
      await api(`/api/skins/${sid}/poses/${pose.pose_id}`, { method: "DELETE" });
      drafts.delete(poseKey(sid, pose.pose_id));
      if (state.currentSkin.skin_id !== sid) return;
      if (state.currentPoseId === pose.pose_id) state.currentPoseId = null;
      await loadSkinDetail(sid);
      toast(`已删除动作：${pose.pose_id}`);
    };
  }

  return { renderSkinSelector, renderPoseList, renderPoseDetail, renderAssets, loadSkins, loadSkinDetail, bindWorkspace };
})();
