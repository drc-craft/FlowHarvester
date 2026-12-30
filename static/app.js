// Flow Harvester 前端主控制器（零构建原生模块化实现）

const state = {
  config: null,
  ffmpeg: null,
  watcher: null,
  skins: [],
  currentSkin: null,
  currentPoseId: null,
  sse: null,
};

const $ = (id) => document.getElementById(id);

function toast(msg, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 3800);
}

// 轻柔双音提示音（纯 Web Audio API）
let chimeContext;
function playChime() {
  if (state.config?.mute_sound) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const ctx = chimeContext ||= new AudioCtx();
    if (ctx.state === "suspended") ctx.resume().catch(()=>{});
    const now = ctx.currentTime;
    [587.33, 880].forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq, now + idx * 0.09);
      gain.gain.setValueAtTime(0.001, now + idx * 0.09);
      gain.gain.exponentialRampToValueAtTime(0.08, now + idx * 0.09 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + idx * 0.09 + 0.25);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now + idx * 0.09);
      osc.stop(now + idx * 0.09 + 0.26);
    });
  } catch (_) {}
}

async function api(url, options = {}) {
  const resp = await fetch(url, {
    headers: options.body instanceof FormData ? {} : { "Content-Type": "application/json" },
    ...options,
  });
  if (!resp.ok) {
    let detail = `请求失败 (${resp.status})`;
    try {
      const data = await resp.json();
      detail = data.detail || detail;
    } catch (_) {}
    throw Object.assign(new Error(detail), {status: resp.status});
  }
  return resp.json();
}

function getCurrentPose() {
  if (!state.currentSkin || !state.currentPoseId) return null;
  return state.currentSkin.poses.find((p) => p.pose_id === state.currentPoseId) || null;
}

// ==================== 全局配置与状态栏 ====================

function renderTopbar() {
  const cfg = state.config;
  if (!cfg) return;

  // FFmpeg 绿灯/红灯
  const ffBadge = $("ffmpegBadge");
  if (state.ffmpeg?.ok) {
    ffBadge.className = "badge badge-ok";
    ffBadge.textContent = "FFmpeg 正常";
    ffBadge.title = state.ffmpeg.version || state.ffmpeg.path;
  } else {
    ffBadge.className = "badge badge-err";
    ffBadge.textContent = "FFmpeg 异常";
    ffBadge.title = state.ffmpeg?.error || "未检测到 FFmpeg";
  }

  // 监听按钮与呼吸灯
  const running = Boolean(state.watcher?.running);
  const btnWatch = $("btnToggleWatcher");
  btnWatch.title = cfg.watcher_enabled ? "点击暂停监听" : "点击开启监听";
  $("watcherDot").className = `pulse-dot ${running ? "" : "paused"}`;

  // 激活监听槽位横幅
  const slot = cfg.active_slot;
  const modeLabel = slot.mode === "step2" ? "视频模式" : "底图模式";
  const status = running ? "监听中" : cfg.watcher_enabled ? "路径无效" : "已暂停";
  const target = slot.skin_id ? `${slot.skin_id} / ${slot.pose_id} · ${modeLabel}` : "未选择动作";
  $("activeSlotText").textContent = status+" · "+target;
  btnWatch.title += " · "+target;

  // 静音图标
  $("btnMute").textContent = cfg.mute_sound ? "🔇" : "🔔";

}

function fillSettings() {
  const cfg = state.config;
  // 监听状态变化不应覆盖尚未提交的路径。
  $("cfgWatchDir").value = cfg.watch_dir || "";
  $("cfgWorkspaceDir").value = cfg.workspace_dir || "";
  $("cfgMochiDir").value = cfg.mochidesk_dir || "";
  $("cfgFfmpegPath").value = cfg.ffmpeg_path || "ffmpeg";
  $("archivePolicy").value = cfg.archive_policy;
  $("cfgAutoPrefix").checked = Boolean(cfg.auto_prefix_pose_tag);
  $("cfgAutoTranscode").checked = Boolean(cfg.auto_transcode_on_video);
}

// 当前页面内的草稿按角色、动作隔离。异步保存只确认提交时的那一版。
const drafts = new Map();
const poseKey = (sid, pid) => JSON.stringify([sid, pid]);

function draftFor(pose) {
  const key = poseKey(state.currentSkin.skin_id, pose.pose_id);
  if (!drafts.has(key)) drafts.set(key, {});
  return drafts.get(key);
}

// ==================== 数据加载与 SSE 实时刷新 ====================

async function loadConfig() {
  const data = await api("/api/config");
  $("versionAlert").classList.toggle("hidden", data.api_version >= 15);
  state.ratios = data.pose_box_ratio || {};
  state.config = data.config;
  $("installedRoot").disabled = !data.installed_root;
  $("installedRoot").title = data.installed_root || "未检测到安装版目录，或已设置 MOCHIDESK_DIR";
  $("installedRoot").onclick = async () => {
    if (!await editor.flush()) return;
    try {
      const res = await api("/api/config",{method:"PATCH",body:JSON.stringify({mochidesk_dir:data.installed_root})});
      state.config.mochidesk_dir = $("cfgMochiDir").value = res.config.mochidesk_dir;
      await workspace.loadSkins();
      toast("已切换到安装版皮肤目录","ok");
    } catch (err) { toast(err.message,"err"); }
  };
  state.ffmpeg = data.ffmpeg;
  state.watcher = data.watcher;
  renderTopbar();
  fillSettings();
}

const clientId = Math.random().toString(36).slice(2);
const mediaRequests = new Map();
async function refreshMedia(sid, pid) {
  if (state.currentSkin?.skin_id !== sid) return;
  const key = poseKey(sid, pid);
  const request = Symbol();
  mediaRequests.set(key, request);
  const before = state.currentSkin.poses.find(p => p.pose_id === pid);
  if (!before) return;
  const {selected_image, selected_video} = before;
  const next = await api(`/api/skins/${sid}/poses/${pid}/media`);
  if (state.currentSkin?.skin_id !== sid || mediaRequests.get(key) !== request) return;
  const pose = state.currentSkin.poses.find(p => p.pose_id === pid);
  mediaRequests.delete(key);
  if (!pose) return;
  if (pose.selected_image === selected_image) pose.selected_image = next.selected_image;
  if (pose.selected_video === selected_video) pose.selected_video = next.selected_video;
  for (const k of ["assets", "pending", "chroma_override", "layout_mode", "image_confirmed", "video_confirmed"]) pose[k] = next[k];
  state.currentSkin.reference_ghost_url = next.reference_ghost_url;
  alignment.update(pose);
  workspace.renderPoseList();
  const current = getCurrentPose();
  if (current === pose) {
    workspace.renderAssets(pose);
    if (!draftFor(pose).params) chroma.renderChromaParams(pose);
    else encoding.changes(pose, chroma.collectChromaParams());
    editor.retryState(sid, pose);
  }
  if (current) preview.renderStage(current);
}

function connectSSE(skinId) {
  if (state.sse) state.sse.close();
  const es = new EventSource("/api/events?skin_id=" + encodeURIComponent(skinId));
  es.onmessage = async (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (state.sse !== es) return;
      if (msg.type === "slot_changed") {
        state.config.active_slot = {skin_id: msg.skin_id, pose_id: msg.pose_id, mode: msg.mode};
        renderTopbar();
        workspace.renderPoseList();
      } else if (msg.type === "manifest_revision") {
        editor.changed(msg.switched ? null : msg.revision);
      } else if (msg.type === "asset_archived") {
        playChime();
        const kindTxt = msg.kind === "image" ? "底图" : "视频";
        toast(`捕获新${kindTxt}：${msg.pose_id} -> ${msg.filename} (${msg.route_reason === "fingerprint" ? "指纹匹配" : "激活槽位"})`, "ok");
        if (state.currentSkin && state.currentSkin.skin_id === msg.skin_id) {
          await refreshMedia(msg.skin_id, msg.pose_id);
        }
      } else if (msg.type === "media_updated") {
        if (msg.client !== clientId) await refreshMedia(msg.skin_id, msg.pose_id);
      } else if (msg.type === "transcode_started") {
        toast(`后台正在自动转码：${msg.pose_id} (${msg.video})...`);
      } else if (msg.type === "transcode_done") {
        toast(`后台自动转码完成：${msg.pose_id}.webm 与 HitMask 已更新`, "ok");
        if (state.currentSkin && state.currentSkin.skin_id === msg.skin_id) {
          await refreshMedia(msg.skin_id, msg.pose_id);
        }
      } else if (msg.type === "sync_pending") {
        editor.blocked(msg.skin_id, msg.pose_id, "retry", msg.error);
      } else if (msg.type === "transcode_error") {
        toast(`转码失败 (${msg.pose_id}): ${msg.error}`, "err");
      } else if (msg.type === "watcher_error") {
        toast(`监听归档异常 (${msg.file}): ${msg.error}`, "err");
      } else if (msg.type === "watcher_status") {
        state.watcher = msg;
        state.config.watcher_enabled = msg.enabled;
        renderTopbar();
      }
    } catch (err) { toast(err.message, "err"); }
  };
  state.sse = es;
}

// ==================== 事件绑定 ====================

function bindEvents() {

  $("btnCloseConfig").onclick = () => navigation.go("gacha");
  $("copyVideo").onclick = () => $("btnCopyStep2").click();
  $("zoom").onchange = () => $("previewStage").style.setProperty("--zoom",$("zoom").value);
  $("previewStage").onmousemove = e => {
    if ($("editMode").value !== "view") return;
    const lens = e.currentTarget.parentElement.getBoundingClientRect();
    const size = Math.min(lens.width,lens.height);
    const pct = n => Math.max(0,Math.min(100,50+100*n/size))+"%";
    e.currentTarget.style.setProperty("--origin",pct(e.clientX-lens.left-lens.width/2)+" "+pct(e.clientY-lens.top-lens.height/2));
  };

  $("btnSaveConfig").onclick = async () => {
    try {
      if (!await editor.flush()) return;
      const updated = {
        watch_dir: $("cfgWatchDir").value.trim(),
        workspace_dir: $("cfgWorkspaceDir").value.trim() || "./workspace",
        mochidesk_dir: $("cfgMochiDir").value.trim(),
        ffmpeg_path: $("cfgFfmpegPath").value.trim() || "ffmpeg",
        archive_policy: $("archivePolicy").value,
        auto_prefix_pose_tag: $("cfgAutoPrefix").checked,
        auto_transcode_on_video: $("cfgAutoTranscode").checked,
      };
      const res = await api("/api/config", { method: "PATCH", body: JSON.stringify(updated) });
      if (res.config.mochidesk_dir !== state.config.mochidesk_dir) {
        state.sse?.close();
        state.sse = null;
      }
      Object.assign(state.config, Object.fromEntries(Object.keys(updated).map(k => [k, res.config[k]])));
      state.ffmpeg = res.ffmpeg;
      state.watcher = res.watcher;
      renderTopbar();
      await workspace.loadSkins();
      toast("全局配置已保存并生效", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  };

  $("btnToggleWatcher").onclick = async () => {
    try {
      const next = !state.config.watcher_enabled;
      const st = await api(`/api/watcher/toggle?enabled=${next}`, { method: "POST" });
      state.config.watcher_enabled = next;
      state.watcher = st;
      renderTopbar();
      toast(next ? "已开启下载目录实时监听" : "已暂停下载目录监听");
    } catch (err) {
      toast(err.message, "err");
    }
  };

  $("btnScanHistory").onclick = async () => {
    try {
      const res = await api("/api/watcher/scan-history", { method: "POST" });
      toast(`历史扫描完成：归档 ${res.archived_count} 个匹配指纹的文件`, res.archived_count > 0 ? "ok" : "info");
      if (res.archived_count > 0 && state.currentSkin) {
        await workspace.loadSkinDetail(state.currentSkin.skin_id);
      }
    } catch (err) {
      toast(err.message, "err");
    }
  };

  $("btnMute").onclick = async () => {
    const updated = { mute_sound: !state.config.mute_sound };
    const res = await api("/api/config", { method: "PATCH", body: JSON.stringify(updated) });
    state.config.mute_sound = res.config.mute_sound;
    renderTopbar();
  };

  workspace.bindWorkspace();
  ai.bind();
  prompts.bindPrompts();
  preview.bindStage();
  chroma.bindChroma();
  bindPublishButton();

  // 通用关闭弹窗
  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.onclick = () => $(btn.dataset.closeModal).classList.add("hidden");
  });
}

async function init() {
  bindEvents();
  product.bind();
  soulEditor.bind();
  stickerPanel.bind();
  navigation.bind();
  placement.bind();
  timeline.bind();
  prompts.bindPromptDrafts();
  chroma.bindParamDrafts();
  editor.bind();
  preview.setupRulerDrag("rulerTop");
  preview.setupRulerDrag("rulerChin");
  chroma.setupEyedropper();
  await loadConfig();
  encoding.load().catch(() => toast("场景预设加载失败","err"));
  ai.load().catch(() => toast("AI 设置加载失败","err"));
  await workspace.loadSkins();
}

init().catch((err) => toast(`初始化失败: ${err.message}`, "err"));
