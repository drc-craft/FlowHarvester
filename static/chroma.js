const chroma = (() => {
  function rememberParams() {
    const pose = getCurrentPose();
    if (!pose) return;
    const draft = draftFor(pose);
    draft.params = collectChromaParams();
    encoding.changes(pose, draft.params);
  }

  function bindParamDrafts() {
    for (const el of document.querySelectorAll(".param-group input, .param-group select")) {
      el.addEventListener("input", rememberParams);
      el.addEventListener("change", rememberParams);
    }
  }

  // ==================== 抠像参数绑定 ====================

  function formatFillRatioText(val) {
    const n = Number(val);
    return n <= 0 ? "自动 (0)" : `${n.toFixed(2)}`;
  }

  function updateParamVisibility() {
    $("holeRow").classList.toggle("hidden", !$("pProtectInterior").checked);
    const mode = $("pLoopMode").value;
    $("pTrimRatio").disabled = mode === "auto_seamless";
    $("pFadeDuration").disabled = !["crossfade", "auto_seamless"].includes(mode);
  }

  function renderChromaParams(pose) {
    const params = draftFor(pose).params ?? pose.chroma_override ?? state.config.default_chroma;
    $("pOffsetX").value = params.offset_x_px ?? 0;
    $("pSampleMode").value = params.sample_mode ?? "first_frame";
    encoding.layout(pose);
    const badge = $("overrideBadge");
    if (pose.chroma_override) {
      badge.className = "badge badge-warn";
      badge.textContent = "单动作覆盖";
    } else {
      badge.className = "badge badge-muted";
      badge.textContent = "全局默认";
    }

    const autoBg = params.auto_sample_bg !== false;
    $("pAutoSampleBg").checked = autoBg;
    $("manualKeyColorRow").style.opacity = autoBg ? "0.5" : "1";

    $("pKeyColorPicker").value = params.key_color || "#00FF00";
    $("pKeyColorText").value = (params.key_color || "#00FF00").toUpperCase();

    const choke = params.choke ?? 0.06;
    $("pChoke").value = choke;
    $("vChoke").textContent = Number(choke).toFixed(2);

    const smooth = params.smooth_strength ?? 0.65;
    $("pSmoothStrength").value = smooth;
    $("vSmooth").textContent = Number(smooth).toFixed(2);

    const fillRatio = params.fill_ratio ?? 0.0;
    $("pFillRatio").value = fillRatio;
    $("vFillRatio").textContent = formatFillRatioText(fillRatio);

    const canvasSize = params.canvas_size ?? 600;
    const bottomOffset = params.bottom_offset_px ?? 47;
    $("pCanvasSize").value = canvasSize;
    $("pBottomOffset").value = bottomOffset;
    preview.updateRulers();

    $("pFps").value = params.fps ?? 24;

    const trimRatio = params.trim_ratio ?? 0.24;
    $("pTrimRatio").value = trimRatio;
    $("vTrimRatio").textContent = trimRatio <= 0 ? "关闭 (0)" : Number(trimRatio).toFixed(2);

    $("pLoopMode").value = params.loop_mode || "none";

    $("pProtectInterior").checked = params.protect_interior_color ?? false;
    $("pHoleArea").value = params.interior_hole_min_area ?? 800;
    for (const [name, value] of [
      ["Despill", params.despill_strength ?? 0.70],
      ["ScaleFactor", params.scale_factor ?? 1],
      ["FadeDuration", params.crossfade_duration ?? 0.25],
    ]) {
      $("p" + name).value = value;
      $("v" + name).textContent = Number(value).toFixed(2);
    }
    updateParamVisibility();

    const crf = params.crf ?? 24;
    $("pCrf").value = crf;
    $("vCrf").textContent = crf;

    $("pTrimStart").value = params.trim_start ?? 0;
    $("pTrimEnd").value = params.trim_end ?? 0;
    $("pHitmaskSize").value = params.hitmask_size ?? 256;
    $("pHitmaskThreshold").value = params.hitmask_threshold ?? 32;
    encoding.changes(pose, collectChromaParams());
  }

  function collectChromaParams() {
    return {
      sample_mode: $("pSampleMode").value,
      offset_x_px: Number($("pOffsetX").value),
      auto_sample_bg: $("pAutoSampleBg").checked,
      key_color: $("pKeyColorText").value.trim() || "#00FF00",
      despill_strength: Number($("pDespill").value),
      protect_interior_color: $("pProtectInterior").checked,
      interior_hole_min_area: $("pHoleArea").value === "" ? 800 : Number($("pHoleArea").value),
      scale_factor: Number($("pScaleFactor").value),
      crossfade_duration: Number($("pFadeDuration").value),
      choke: Number($("pChoke").value),
      smooth_strength: Number($("pSmoothStrength").value),
      fill_ratio: Number($("pFillRatio").value),
      bottom_offset_px: Number($("pBottomOffset").value),
      canvas_size: Number($("pCanvasSize").value) || 600,
      fps: Number($("pFps").value) || 24,
      crf: Number($("pCrf").value) || 24,
      trim_ratio: Number($("pTrimRatio").value),
      loop_mode: $("pLoopMode").value || "none",
      trim_start: Number($("pTrimStart").value) || 0,
      trim_end: Number($("pTrimEnd").value) || 0,
      hitmask_size: Number($("pHitmaskSize").value) || 256,
      hitmask_threshold: Number($("pHitmaskThreshold").value) || 32,
    };
  }

  // ==================== 吸管取色弹窗 ====================

  async function loadEyedropperFrame() {
    const pose = getCurrentPose();
    if (!pose) return;
    const videoName = pose.selected_video || pose.assets?.videos?.[pose.assets.videos.length - 1]?.filename;
    if (!videoName) {
      toast("当前动作没有原始视频可供截帧", "warn");
      return;
    }
    const t = Math.max(0,Math.min(120,Number($("eyedropTime").value || 0.2)));
    const url = `/api/skins/${state.currentSkin.skin_id}/poses/${pose.pose_id}/raw-frame?video=${encodeURIComponent(videoName)}&t=${t}&_=${Date.now()}`;

    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      const canvas = $("eyedropperCanvas");
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(img, 0, 0);
    };
    img.onerror = () => toast("抽取视频截帧失败", "err");
    img.src = url;
  }

  function rgbToHex(r, g, b) {
    return "#" + [r, g, b].map((x) => x.toString(16).padStart(2, "0")).join("").toUpperCase();
  }

  function setupEyedropper() {
    const canvas = $("eyedropperCanvas");
    const getPixelHex = (e) => {
      const rect = canvas.getBoundingClientRect();
      const x = Math.floor(((e.clientX - rect.left) / rect.width) * canvas.width);
      const y = Math.floor(((e.clientY - rect.top) / rect.height) * canvas.height);
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      const [r, g, b] = ctx.getImageData(Math.max(0,Math.min(x,canvas.width-1)), Math.max(0,Math.min(y,canvas.height-1)), 1, 1).data;
      return rgbToHex(r, g, b);
    };

    canvas.addEventListener("mousemove", (e) => {
      if (!canvas.width) return;
      const hex = getPixelHex(e);
      $("hoverColorSwatch").style.background = hex;
      $("hoverColorHex").textContent = hex;
    });

    canvas.addEventListener("click", (e) => {
      if (!canvas.width) return;
      const hex = getPixelHex(e);
      $("pAutoSampleBg").checked = false;
      $("manualKeyColorRow").style.opacity = "1";
      $("pKeyColorPicker").value = hex;
      $("pKeyColorText").value = hex;
      rememberParams();
      $("modalEyedropper").classList.add("hidden");
      toast(`已吸取幕布主色：${hex}（已切换为手动背景色）`, "ok");
    });
  }

  function bindChroma() {
    encoding.bind();
    // 吸管取色
    $("btnOpenEyedropper").onclick = () => {
      $("modalEyedropper").classList.remove("hidden");
      loadEyedropperFrame();
    };
    $("btnReloadFrame").onclick = loadEyedropperFrame;

    // 参数滑块数值联动
    $("pAutoSampleBg").onchange = (e) => {
      $("manualKeyColorRow").style.opacity = e.target.checked ? "0.5" : "1";
    };
    $("pKeyColorPicker").oninput = (e) => ($("pKeyColorText").value = e.target.value.toUpperCase());
    $("pKeyColorText").oninput = (e) => {
      if (/^#[0-9a-fA-F]{6}$/.test(e.target.value)) $("pKeyColorPicker").value = e.target.value;
    };
    $("pChoke").oninput = (e) => ($("vChoke").textContent = Number(e.target.value).toFixed(2));
    $("pSmoothStrength").oninput = (e) => ($("vSmooth").textContent = Number(e.target.value).toFixed(2));
    $("pFillRatio").oninput = (e) => ($("vFillRatio").textContent = formatFillRatioText(e.target.value));
    $("pBottomOffset").oninput = $("pCanvasSize").oninput = $("chkShowBaseline").onchange = preview.updateRulers;
    $("pLoopMode").onchange = $("pProtectInterior").onchange = updateParamVisibility;
    for (const name of ["Despill", "ScaleFactor", "FadeDuration"]) {
      $("p" + name).oninput = e => $("v" + name).textContent = Number(e.target.value).toFixed(2);
    }
    document.querySelectorAll("[data-key]").forEach(btn => {
      btn.onclick = () => {
        $("pAutoSampleBg").checked = false;
        $("manualKeyColorRow").style.opacity = "1";
        $("pKeyColorPicker").value = $("pKeyColorText").value = btn.dataset.key;
        rememberParams();
      };
    });
    $("pTrimRatio").oninput = (e) => {
      const v = Number(e.target.value);
      $("vTrimRatio").textContent = v <= 0 ? "关闭 (0)" : v.toFixed(2);
    };
    $("pCrf").oninput = (e) => ($("vCrf").textContent = e.target.value);

    // 转码按钮
    $("btnTranscode").onclick = async event => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if ($("btnTranscode").disabled) return;
      const pose = getCurrentPose();
      if (!pose) return;
      const btn = $("btnTranscode");
      const sid = state.currentSkin.skin_id;
      const draft = draftFor(pose);
      const params = collectChromaParams();
      const zones = draft.zone_draft;
      const submitted = draft.params;
      draft.busy = true;
      btn.disabled = $("gachaTranscode").disabled = true;
      btn.textContent = "⏳ FFmpeg 正在抠像与压制...";
      try {
        if (!await editor.flush() || getCurrentPose() !== pose) return;
        await api(`/api/skins/${sid}/poses/${pose.pose_id}/transcode`, {
          method: "POST",
          body: JSON.stringify({
            client: clientId,
            zone_draft: zones,
            layout_mode: $("layoutMode").value,
            video_filename: pose.selected_video,
            params,
            save_as_override: true,
            save_as_default: false,
          }),
        });
        editor.clear(sid, pose.pose_id);
        if (zones) pose.zone_draft = zones;
        if (draft.zone_draft === zones) delete draft.zone_draft;
        if (draft.params === submitted) { delete draft.params; delete draft.layout; }
        await refreshMedia(sid, pose.pose_id);
        toast("幕布抠像转码与 HitMask 生成完成！", "ok");
      } catch (err) {
        if (err.status === 409) editor.blocked(sid, pose.pose_id, "retry", err.message);
        else toast(err.message, "err");
        if (getCurrentPose()) preview.renderStage(getCurrentPose());
      } finally {
        delete draft.busy;
        if (state.currentSkin?.skin_id === sid && getCurrentPose()?.pose_id === pose.pose_id) encoding.layout(getCurrentPose());
      }
    };

    $("btnSaveAsDefault").onclick = async () => {
      const updated = { default_chroma: collectChromaParams() };
      const res = await api("/api/config", { method: "PATCH", body: JSON.stringify(updated) });
      state.config.default_chroma = res.config.default_chroma;
      toast("当前抠像参数已保存为全局默认", "ok");
    };

    $("btnResetOverride").onclick = async () => {
      const pose = getCurrentPose();
      if (!pose) return;
      const sid = state.currentSkin.skin_id;
      const draft = draftFor(pose);
      const submitted = draft.params;
      await api(`/api/skins/${sid}/poses/${pose.pose_id}`, {
        method: "PUT",
        body: JSON.stringify({ clear_chroma_override: true }),
      });
      if (draft.params === submitted) { delete draft.params; delete draft.scene; }
      if (state.currentSkin.skin_id === sid) {
        const item = state.currentSkin.poses.find(p => p.pose_id === pose.pose_id);
        if (item) item.chroma_override = null;
        if (item && item === getCurrentPose()) renderChromaParams(item);
      }
      toast("已恢复使用全局默认参数");
    };
  }

  return { renderChromaParams, collectChromaParams, rememberParams, bindParamDrafts, setupEyedropper, bindChroma };
})();
