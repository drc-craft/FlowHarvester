const preview = (() => {
  function renderStage(pose) {
    const proc = pose.assets?.processed || {};
    const videoEl = $("stageVideo");
    const maskEl = $("stageHitmask");
    const placeholder = $("stagePlaceholder");

    if (proc.webm) {
      if (videoEl.getAttribute("data-src") !== proc.webm.url) {
        videoEl.src = proc.webm.url;
        videoEl.setAttribute("data-src", proc.webm.url);
        videoEl.load();
        videoEl.play().catch(() => {});
      }
      videoEl.classList.remove("hidden");
      placeholder.classList.add("hidden");
      const webmKb = (proc.webm.size_bytes / 1024).toFixed(1);
      const maskKb = proc.hitmask ? (proc.hitmask.size_bytes / 1024).toFixed(1) : "-";
      const build = proc.build;
      $("stageMeta").textContent = `WebM: ${webmKb} KB | HitMask: ${maskKb} KB | 源视频: ${build?.source?.filename || (proc.published_only ? "已发布成片 · 只读" : "旧产物 · 来源未知")}` + (build?.layout?.clipped_px?.some?.(n=>n>0) ? " · 有裁切" : "");
    } else {
      videoEl.pause();
      videoEl.removeAttribute("src");
      videoEl.removeAttribute("data-src");
      videoEl.classList.add("hidden");
      placement.status(pose);
    }

    if (proc.hitmask && $("chkShowHitmask").checked) {
      maskEl.src = proc.hitmask.url;
      maskEl.classList.remove("hidden");
    } else {
      maskEl.classList.add("hidden");
    }

    const skin = state.currentSkin;
    const assets = skin.poses.find(p => p.pose_id === skin.defaultPose)?.assets?.processed;
    const imageUrl = skin.reference_ghost_url || assets?.preview?.url;
    const videoUrl = assets?.webm?.url || skin.default_video_url;
    const show = $("chkShowGhost").checked;
    for (const [id, url] of [["stageGhost", imageUrl], ["stageGhostVideo", !imageUrl && videoUrl]]) {
      const layer = $(id);
      layer.classList.toggle("hidden", !show || !url);
      if (show && url && layer.getAttribute("src") !== url) layer.src = url;
      layer.style.opacity = String(Number($("rangeGhostOpacity").value) / 100);
    }
    $("rangeGhostOpacity").disabled = !show || !(imageUrl || videoUrl);
    $("chkShowGhost").title = skin.reference_ghost_url ? "自定义基准图" : "默认动作 " + skin.defaultPose;
    return Boolean(imageUrl || videoUrl);
  }

  function updateRulers() {
    const size = Math.floor((Number($("pCanvasSize").value) || 600) / 2) * 2;
    const offset = $("layoutMode").value === "anchor" && getCurrentPose()?.anchor === "bottom_edge" ? 0 : Number($("pBottomOffset").value);
    const y = size - offset;
    const line = $("rulerFoot");
    line.style.top = Math.max(0, Math.min(100, 100 * y / size)) + "%";
    line.style.transform = y >= size ? "translateY(-2px)" : "";
    line.classList.toggle("hidden", !$("chkShowBaseline").checked || y < 0 || y > size);
    line.querySelector("span").textContent = "脚底 Y=" + y;
    line.querySelector("span").style.top = y < size * 0.06 ? "2px" : "-18px";
    $("vBottomOffset").textContent = offset + "px (Y=" + y + ")" + (y < 0 || y > size ? " · 画布外" : "");
    for (const [id, name] of [["rulerTop", "头顶线"], ["rulerChin", "下巴线"]]) {
      const pos = Math.round(parseFloat($(id).style.top) * size / 100);
      $(id).querySelector("span").textContent = name + " Y=" + pos;
    }
  }

  // ==================== 头围参考线拖拽 ====================

  function setupRulerDrag(rulerId) {
    const ruler = $(rulerId);
    const stage = $("previewStage");
    let dragging = false;

    ruler.addEventListener("mousedown", (e) => {
      dragging = true;
      e.preventDefault();
    });

    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const rect = stage.getBoundingClientRect();
      let pct = ((e.clientY - rect.top) / rect.height) * 100;
      pct = Math.max(0, Math.min(100, pct));
      ruler.style.top = `${pct.toFixed(2)}%`;
      updateRulers();
    });

    window.addEventListener("mouseup", () => {
      dragging = false;
    });
  }

  function bindStage() {
    $("gachaTranscode").onclick = () => $("btnTranscode").click();
    $("gachaPublish").onclick = () => $("btnPublish").click();
    $("chkShowCenter").onchange = () => {
      $("rulerCenterX").hidden = $("rulerCenterY").hidden = !$("chkShowCenter").checked;
    };

    // 舞台底色与叠层控制
    document.querySelectorAll(".bg-btn").forEach((btn) => {
      btn.onclick = () => {
        document.querySelectorAll(".bg-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const stage = $("previewStage");
        stage.classList.remove("bg-checker", "bg-black", "bg-white", "bg-wallpaper");
        stage.classList.add(`bg-${btn.dataset.bg}`);
      };
    });

    $("chkShowHitmask").onchange = () => {
      const pose = getCurrentPose();
      if (pose) renderStage(pose);
    };
    $("chkShowGhost").onchange = () => {
      const pose = getCurrentPose();
      if (pose && !renderStage(pose) && $("chkShowGhost").checked) {
        toast("暂无默认动作，请先转码 " + state.currentSkin.defaultPose + " 或上传基准图", "warn");
      }
    };
    $("rangeGhostOpacity").oninput = () => {
      for (const id of ["stageGhost", "stageGhostVideo"]) {
        $(id).style.opacity = String(Number($("rangeGhostOpacity").value) / 100);
      }
    };
    $("chkShowRulers").onchange = (e) => {
      $("rulerTop").classList.toggle("hidden", !e.target.checked);
      $("rulerChin").classList.toggle("hidden", !e.target.checked);
    };

    // 基准站姿设置与上传
    $("btnSetCurrentAsGhost").onclick = async () => {
      const pose = getCurrentPose();
      if (!pose) return;
      try {
        const res = await api(`/api/skins/${state.currentSkin.skin_id}/ghost-from-pose/${pose.pose_id}`, { method: "POST" });
        state.currentSkin.reference_ghost_url = res.reference_ghost_url;
        $("chkShowGhost").checked = true;
        renderStage(pose);
        toast(`已将 ${pose.pose_id} 透明帧设为本角色基准站姿`, "ok");
      } catch (err) {
        toast(err.message, "err");
      }
    };

    $("inputUploadGhost").onchange = async (e) => {
      const file = e.target.files?.[0];
      if (!file || !state.currentSkin) return;
      try {
        const fd = new FormData();
        fd.append("file", file);
        const res = await api(`/api/skins/${state.currentSkin.skin_id}/ghost-upload`, { method: "POST", body: fd });
        state.currentSkin.reference_ghost_url = res.reference_ghost_url;
        $("chkShowGhost").checked = true;
        const pose = getCurrentPose();
        if (pose) renderStage(pose);
        toast("基准站姿图已上传", "ok");
      } catch (err) {
        toast(err.message, "err");
      } finally {
        e.target.value = "";
      }
    };
  }

  return { renderStage, updateRulers, setupRulerDrag, bindStage };
})();
