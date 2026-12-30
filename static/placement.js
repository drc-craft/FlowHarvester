const placement = (() => {
  const stage = () => $("previewStage");
  const clamp = (n,lo=0,hi=1) => Math.max(lo,Math.min(hi,n));
  const even = p => Math.floor((p.canvas_size || 600)/2)*2;
  const side = anchor => ["left_edge","right_edge"].includes(anchor);
  const mirror = rect => [1-rect[2],rect[1],1-rect[0],rect[3]];
  const editing = () => $("studio").dataset.activeView === "stage" && $("editMode").value !== "view";
  let gesture, active, frame, timer, controller, fastKey, manualKey, ticket = 0;
  let sampleTime = 0, message = "";
  const bases = new WeakMap();
  const legacyMedia = new Map();
  function anchorFor(pose,mode) {
    if (mode === "anchor") return pose.anchor || "center";
    const id = pose.pose_id.toLowerCase();
    return ["edge_peek","peek_side","dock_peek_left"].includes(id) ? "left_edge" :
      /^peek_bottom|^peek$/.test(id) ? "bottom_edge" : "center";
  }
  // Normalized foot pivot and size, independent of the displayed lens or magnification.
  function geometry(p,anchor,ratio,legacy=false) {
    const n = even(p);
    const scale = Math.max(32,Math.round(n*(p.fill_ratio || ratio || .92)))*(p.scale_factor || 1)/n;
    const x = side(anchor) ? Number(anchor === "right_edge") : .5+(p.offset_x_px || 0)/n;
    const y = anchor === "bottom_edge" ? 1 : legacy && side(anchor) ? .55+.45*scale :
      1-(p.bottom_offset_px ?? 47)/n;
    return {x,y,scale};
  }
  function forPose(pose,p,anchor,mode,build,installed=false) {
    const auto = state.ratios?.[pose.pose_id.toLowerCase()] ??
      (build?.params?.fill_ratio === 0 && build.effective_anchor === anchor ? build.fill_ratio : null) ??
      (side(anchor) ? .84 : anchor==="bottom_edge" ? .86 : .92);
    const geo = geometry(p,anchor,installed ? build?.fill_ratio || auto : auto,mode==="legacy");
    const crop = build?.layout?.source_crop || build?.union_bbox;
    if (side(anchor) && mode==="legacy" && crop) {
      const h = Math.max(2,crop[3]-crop[1]), w = Math.max(2,crop[2]-crop[0]);
      const n = even(p), height = Math.max(2,Math.round(geo.scale*n*h/Math.max(h,w)));
      geo.y = (Math.round((n-height)*.55)+height)/n;
    }
    if (installed && build.layout?.foot_y != null && build.canvas?.[0])
      geo.y = build.layout.foot_y/build.canvas[0];
    return geo;
  }
  function transform(from,to) {
    const k = to.scale/from.scale;
    return {k,x:to.x-from.x*k,y:to.y-from.y*k};
  }
  function project(rect,t) {
    return rect.map((v,i)=>clamp(v*t.k+(i%2 ? t.y : t.x)));
  }
  function point(e,box,flip) {
    const x = (e.clientX-box.left)/box.width;
    return [flip ? 1-x : x,(e.clientY-box.top)/box.height];
  }
  const defaults = () => $("zoneScope").value === "skin";
  const labels = {head:"头部",belly:"肚子",tail:"尾巴",special:"特殊"};
  function visibleZones(pose) {
    const common = state.currentSkin.default_zones || {};
    const local = (draftFor(pose).zone_draft || pose.zone_draft)?.zones;
    return defaults() ? common : {...common,...local};
  }
  function displayZones(pose) {
    if (!pose) return;
    const draft = draftFor(pose);
    const data = draft.zone_draft || pose.zone_draft;
    const selected = $("zoneKey").value;
    const layer = $("zoneLayer");
    layer.textContent = "";
    const value = defaults() ? state.currentSkin.default_zones?.[selected] : data?.zones[selected];
    $("overrideZone").classList.toggle("hidden",defaults());
    $("inheritZone").textContent = defaults() ? "清除" : "继承";
    const status = value === null ? "禁用" : value ? "已绘制" : defaults() ? "未设置" : "继承";
    $("zoneState").textContent = status + (defaults() ? " · 自动保存" : " · 保存草稿后发布");
    if ($("editMode").value !== "zones") return;
    for (const [name,rect] of Object.entries(visibleZones(pose))) {
      if (!rect) continue;
      const [x,y,r,b] = $("mirror").checked ? mirror(rect) : rect;
      const box = document.createElement("div");
      box.dataset.zone = name;
      box.textContent = labels[name]+(!defaults() && !data?.zones[name] ? " · 继承" : "");
      box.className = "zone-box"+(name === selected ? " current" : "");
      Object.assign(box.style,{left:x*100+"%",top:y*100+"%",width:(r-x)*100+"%",height:(b-y)*100+"%"});
      if (name === selected) box.appendChild(document.createElement("i"));
      layer.appendChild(box);
    }
  }
  function setZone(rect) {
    const pose = getCurrentPose(), draft = draftFor(pose);
    const previous = draft.zone_draft || pose.zone_draft;
    const zones = {...(defaults() ? state.currentSkin.default_zones : previous?.zones)};
    if (rect === undefined) delete zones[$("zoneKey").value];
    else zones[$("zoneKey").value] = rect;
    if (defaults()) {
      state.currentSkin.default_zones = zones;
      editor.queue("zones",zones,true);
      displayZones(pose);
      return;
    }
    draft.zone_draft = {zones,source:previous?.source ?? (pose.selected_video || "")};
    bases.set(draft,{zones,geo:active.geo});
    sync(pose,chroma.collectChromaParams());
  }
  function cancelRequest() {
    ticket++;
    if (timer != null) clearTimeout(timer);
    timer = null;
    controller?.abort();
    controller = null;
  }
  function clearFrame() {
    cancelRequest();
    if (frame) URL.revokeObjectURL(frame.src);
    frame = fastKey = manualKey = null;
    message = "";
    $("exactImage").classList.add("hidden");
    $("exactImage").removeAttribute("src");
    stage().classList.remove("precise");
    $("exactFrame").textContent = "原片精确预览帧";
  }
  function status(pose) {
    const meta = $("stageMeta");
    const current = !pose.assets?.processed?.webm && active?.pose === pose;
    meta.classList.toggle("preview-status",Boolean(current && message));
    meta.title = current && message ? message+" · 最多采样 5 帧估算构图，精确位置请用原片精确预览帧核对。" : "";
    if (pose.assets?.processed?.webm) return;
    $("stagePlaceholder").classList.toggle("hidden", Boolean(current && frame));
    meta.textContent = current ? message : "";
  }
  function schedule() {
    const {pose,p,mode,anchor,url} = active;
    if (!url || pose.assets?.processed?.webm || manualKey) return;
    const t = Math.min(120,Math.max(p.trim_start,sampleTime));
    const next = JSON.stringify([mode,anchor,t,p.key_color,p.auto_sample_bg,p.sample_mode,p.choke,
      p.despill_strength,p.smooth_strength,p.protect_interior_color,p.interior_hole_min_area,
      p.canvas_size,p.trim_start,p.trim_end]);
    if (next === fastKey) return;
    cancelRequest();
    const first = !fastKey;
    fastKey = next;
    message = frame ? "⚡ 正在更新单帧预览…" : "⚡ 正在生成单帧预览…";
    status(pose);
    const request = ticket;
    timer = setTimeout(() => {
      timer = null;
      if (ticket === request && active.pose === getCurrentPose()) return requestFrame(true,t);
    },first ? 0 : 350);
  }
  function seek(time) {
    if (!active || active.pose !== getCurrentPose() || !Number.isFinite(time)) return;
    sampleTime = time;
    schedule();
  }
  function shiftZones(pose,initial,geo,notes=[]) {
    const draft = draftFor(pose);
    if (!bases.has(draft)) bases.set(draft,{geo:initial,zones:pose.zone_draft?.zones || {}});
    const origin = bases.get(draft);
    const shift = transform(origin.geo,geo);
    const current = draft.zone_draft || pose.zone_draft;
    if (current && Object.keys(origin.zones).length) {
      if (current.source !== (pose.selected_video || "")) notes.push("源视频已更换，请人工复核热区");
      const zones = {};
      for (const [name,rect] of Object.entries(origin.zones)) {
        zones[name] = rect && project(rect,shift);
        if (rect && (zones[name][0]>=zones[name][2] || zones[name][1]>=zones[name][3]))
          notes.push(name+" 热区已移出画布，请调回或重新绘制");
      }
      if (JSON.stringify(zones)!==JSON.stringify(current.zones)) draft.zone_draft = {...current,zones};
    }
  }
  function sync(pose,p) {
    const draft = draftFor(pose), mode = $("layoutMode").value;
    const build = pose.assets?.processed?.build, anchor = anchorFor(pose,mode);
    const url = pose.selected_video && pose.assets?.videos?.find(v=>v.filename===pose.selected_video)?.url;
    const identity = JSON.stringify([state.currentSkin.skin_id,pose.pose_id,pose.selected_video,url,
      pose.assets?.processed?.webm?.url]);
    const signature = JSON.stringify([mode,anchor,p]);
    if (active?.identity !== identity) {
      clearFrame();
      sampleTime = p.trim_start;
    } else if (manualKey && signature !== manualKey) clearFrame();
    const saved = pose.chroma_override || state.config.default_chroma;
    const geo = forPose(pose,p,anchor,mode,build);
    const initial = forPose(pose,saved,anchorFor(pose,pose.layout_mode),pose.layout_mode || "legacy",build);
    const media = pose.assets?.processed?.webm?.url;
    if (media && !build && !legacyMedia.has(media)) legacyMedia.set(media,initial);
    const base = build?.params ? forPose(pose,build.params,build.effective_anchor,build.layout_mode,build,true)
      : legacyMedia.get(media) || initial;
    const notes = [];
    shiftZones(pose,initial,geo,notes);
    active = {pose,geo,anchor,url,identity,signature,p,mode,base,notes};
    schedule();
    paint();
    const current = draft.zone_draft || pose.zone_draft;
    $("reviewZones").classList.toggle("hidden",!current || !Object.keys(current.zones).length ||
      current.source === (pose.selected_video || ""));
    if (gesture?.kind === "move") preview.updateRulers();
    $("exactFrame").disabled = !url || Boolean(manualKey && controller);
    displayZones(pose);
  }
  // Applying an async PNG must never project zones or write back a stale parameter snapshot.
  function paint() {
    const {pose,p,mode,anchor,base,geo} = active;
    const build = frame?.build || pose.assets?.processed?.build;
    const delta = frame?.build ? transform(
      forPose(pose,build.params,build.effective_anchor,build.layout_mode,build,true),
      forPose(pose,p,anchor,mode,build)) : transform(base,geo);
    const flip = $("mirror").checked;
    const precise = frame && !frame.build;
    $("subject").style.transform = (flip ? "translateX(100%) scaleX(-1) " : "")+
      (precise ? "" : "translate("+delta.x*100+"%,"+delta.y*100+"%) scale("+delta.k+")");
    stage().classList.toggle("flipped",Boolean(flip));
    status(pose);
    const notes = [...active.notes];
    if (pose.assets?.processed?.webm && !build) notes.push("旧媒体无 build.json，摆位精度有限");
    if (build?.layout?.dst_w && build.canvas?.[0] && !precise) {
      const layout = build.layout, n = build.canvas[0];
      const edges = [layout.paste_x,layout.paste_y,layout.paste_x+layout.dst_w,layout.foot_y];
      const bounds = edges.map((v,i)=>v/n*delta.k+(i%2 ? delta.y : delta.x));
      if (bounds.some(v=>v < -.0001 || v > 1.0001)) notes.push("主体超出画布，重编时将裁切");
    }
    if (mode === "legacy" && side(anchor)) notes.push("旧 ID 固定侧边位置，请切换为跟随动作锚点以竖向摆位");
    if (build?.layout?.clipped_px?.some(v=>v>0)) notes.push("已裁像素无法从成片恢复，请用原片精确预览帧");
    if (build?.source && build.source.filename !== pose.selected_video) notes.push("当前成片来自其他源视频");
    $("stageWarning").textContent = notes.join(" · ");
  }
  function begin(e) {
    if (!editing() || !active || e.button !== 0) return;
    const box = stage().getBoundingClientRect(), flip = $("mirror").checked;
    const [x,y] = point(e,box,flip);
    const pose = getCurrentPose();
    const hit = e.target.closest(".zone-box");
    if (hit) {
      $("zoneKey").value = hit.dataset.zone;
      displayZones(pose);
    }
    const rect = visibleZones(pose)[$("zoneKey").value];
    gesture = {box,flip,x,y,pose,rect,p:chroma.collectChromaParams(),id:e.pointerId,
      kind:$("editMode").value === "move" ? "move" : hit ?
        (e.target.tagName === "I" ? "resize" : "slide") : "draw"};
    stage().setPointerCapture(e.pointerId);
    e.preventDefault();
  }
  function drag(e) {
    const g = gesture;
    if (!g || g.id !== e.pointerId || getCurrentPose() !== g.pose || !editing()) return;
    let [x,y] = point(e,g.box,g.flip);
    const dx = x-g.x, dy = y-g.y;
    if (g.kind === "move") {
      const n = even(g.p);
      if (!$("pOffsetX").disabled) $("pOffsetX").value = clamp(Math.round(g.p.offset_x_px+dx*n),-1200,1200);
      if (!$("pBottomOffset").disabled) $("pBottomOffset").value = clamp(Math.round(g.p.bottom_offset_px-dy*n),-200,300);
      chroma.rememberParams();
      return;
    }
    if (g.kind === "slide") {
      const [a,b,c,d] = g.rect;
      setZone(project(g.rect,{k:1,x:clamp(dx,-a,1-c),y:clamp(dy,-b,1-d)}));
      return;
    }
    const a = g.kind === "resize" ? g.rect[g.flip ? 2 : 0] : g.x;
    const b = g.kind === "resize" ? g.rect[1] : g.y;
    x = clamp(x); y = clamp(y);
    if (Math.abs(x-a)>.002 && Math.abs(y-b)>.002)
      setZone([Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)]);
  }
  function exact() {
    if (!active?.url || active.pose !== getCurrentPose()) return;
    if (manualKey) {
      clearFrame();
      schedule();
      paint();
      return;
    }
    cancelRequest();
    manualKey = active.signature;
    $("exactFrame").textContent = "排队生成中…";
    $("exactFrame").disabled = true;
    return requestFrame(false, Math.min(120,$("sourceVideo").currentTime || active.p.trim_start));
  }
  async function requestFrame(fast,t) {
    const {pose,p:params,mode,identity} = active;
    const request = ++ticket;
    controller = new AbortController();
    const current = () => request === ticket && active.identity === identity && active.pose === getCurrentPose();
    try {
      const path = "/api/skins/"+state.currentSkin.skin_id+"/poses/"+pose.pose_id+"/preview-frame?t="+t;
      const response = await fetch(path+(fast ? "&fast=true" : ""),{
        method:"POST",headers:{"Content-Type":"application/json"},signal:controller.signal,
        body:JSON.stringify({params,layout_mode:mode,video_filename:pose.selected_video})
      });
      if (!response.ok) throw Error("预览失败，请检查选片与裁切范围");
      const blob = await response.blob();
      if (!current()) return;
      const build = fast ? JSON.parse(response.headers.get("X-Layout")) : null;
      if (fast && !build?.layout) throw Error("缺少预览构图数据");
      if (fast) build.params = params;
      const src = URL.createObjectURL(blob);
      if (frame) URL.revokeObjectURL(frame.src);
      frame = {src,build};
      $("exactImage").src = src;
      $("exactImage").classList.remove("hidden");
      stage().classList.add("precise");
      message = fast ? "⚡ 单帧快速预览（未生成 WebM，调满意后点「执行转码」只压一次）" : "原片精确预览帧";
      if (!fast) $("exactFrame").textContent = pose.assets?.processed?.webm ? "返回成片" : "返回快速预览";
      paint();
    } catch (err) {
      if (!current()) return;
      if (fast) {
        message = "单帧预览失败，请检查选片、幕布色与裁切范围"+(frame ? "（仍显示上次预览）" : "");
        status(active.pose);
      } else {
        manualKey = fastKey = null;
        $("exactFrame").textContent = "原片精确预览帧";
        schedule();
        toast(err.message,"err");
      }
    } finally {
      if (current()) {
        controller = null;
        $("exactFrame").disabled = !active.url;
      }
    }
  }
  async function save() {
    const pose = getCurrentPose(), draft = draftFor(pose);
    if (!await editor.flush() || getCurrentPose() !== pose) return;
    const params = chroma.collectChromaParams(), layout_mode = $("layoutMode").value;
    const submitted = draft.params, zones = draft.zone_draft;
    $("saveStage").disabled = true;
    try {
      await api("/api/skins/"+state.currentSkin.skin_id+"/poses/"+pose.pose_id,{
        method:"PUT",body:JSON.stringify({chroma_override:params,layout_mode,zone_draft:zones})
      });
      Object.assign(pose,{chroma_override:params,layout_mode});
      if (zones) Object.assign(pose,{zone_draft:zones,zones_pending:true});
      if (draft.zone_draft === zones) { delete draft.zone_draft; bases.delete(draft); }
      if (draft.params === submitted) { delete draft.params; delete draft.layout; }
      if (pose === getCurrentPose()) chroma.renderChromaParams(pose);
      toast("已保存至本地动作任务","ok");
    } catch (err) { toast(String(err.message),"err"); }
    finally { $("saveStage").disabled = false; }
  }
  function bind() {
    const el = stage();
    el.onpointerdown = begin;
    el.onpointermove = drag;
    el.onlostpointercapture = el.onpointercancel = el.onpointerup = () => { gesture = null; };
    el.addEventListener("wheel", e => {
      if (!editing() || $("editMode").value !== "move") return;
      e.preventDefault();
      const input = $("pScaleFactor");
      input.value = clamp(+input.value-Math.sign(e.deltaY)*.03,.3,2.5).toFixed(2);
      $("vScaleFactor").textContent = input.value;
      chroma.rememberParams();
    },{passive:false});
    $("editMode").onchange = () => {
      const zones = $("editMode").value === "zones";
      el.classList.toggle("editing",$("editMode").value !== "view");
      el.classList.toggle("drawing",zones);
      $("zoneTools").classList.toggle("hidden",!zones);
      $("zoom").disabled = $("editMode").value !== "view";
      if ($("zoom").disabled) { $("zoom").value = "1"; $("zoom").onchange(); }
      displayZones(getCurrentPose());
    };
    $("mirror").onchange = () => sync(getCurrentPose(),chroma.collectChromaParams());
    $("editDefaults").onclick = () => {
      if (!getCurrentPose()) return toast("请先选择一个动作");
      navigation.go("stage");
      $("zoneScope").value = "skin";
      $("editMode").value = "zones";
      $("editMode").onchange();
    };
    $("zoneScope").onchange = $("zoneKey").onchange = () => displayZones(getCurrentPose());
    $("reviewZones").onclick = () => {
      const pose = getCurrentPose(), draft = draftFor(pose);
      draft.zone_draft = {...(draft.zone_draft || pose.zone_draft),source:pose.selected_video || ""};
      sync(pose,chroma.collectChromaParams());
    };
    $("overrideZone").onclick = () => {
      const rect = state.currentSkin.default_zones?.[$("zoneKey").value];
      if (rect) setZone([...rect]);
      else toast("请在画布上拖出覆盖框");
    };
    $("inheritZone").onclick = () => setZone(undefined);
    $("disableZone").onclick = () => setZone(null);
    $("exactFrame").onclick = exact;
    $("saveStage").onclick = save;
  }
  return {dragging:()=>!!gesture,bind,sync,status,seek,forPose,anchorFor,side,shiftZones,reset:d=>bases.delete(d),geometry,transform,project,mirror,point};
})();
