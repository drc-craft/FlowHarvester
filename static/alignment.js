const alignment = (() => {
  const labels = {stand:"居中站姿",rest:"坐躺休息",float:"悬浮",side:"侧边探头",bottom:"底边探头"};
  const walls = new Map(), cards = new Map(), edited = new Set();
  const finished = new Set();
  let current, jobs = [], titles = {}, submitting = false;
  const visible = () => $("studio").dataset.activeView === "align";
  const local = p => p.chroma_override || state.config.default_chroma;
  const params = p => draftFor(p).params || local(p);
  const mode = p => draftFor(p).layout || p.layout_mode || "legacy";
  const build = p => p.assets?.processed?.build;
  const video = p => p.assets?.videos?.find(v=>v.filename === p.selected_video);
  function suggest(p) {
    if (placement.side(p.anchor)) return "side";
    if (p.anchor === "bottom_edge") return "bottom";
    const name = p.pose_id+" "+p.title;
    if (/float|hover|fly|悬浮|漂浮|飞行/i.test(name)) return "float";
    if (/sit|sleep|rest|lying|躺|趴|睡|坐/i.test(name)) return "rest";
    const anchor = placement.anchorFor(p,"legacy");
    return placement.side(anchor) ? "side" : anchor === "bottom_edge" ? "bottom" : "stand";
  }
  function changed(p) {
    const b = build(p), v = video(p);
    const base = b?.params || local(p);
    if (Object.keys(params(p)).some(k=>typeof params(p)[k] !== "object" && params(p)[k] !== base[k])) return true;
    if (!b?.params) return mode(p) !== (p.layout_mode || "legacy");
    if (!params(p).fill_ratio && b.fill_ratio && state.ratios?.[p.pose_id.toLowerCase()] &&
        Math.abs(b.fill_ratio-state.ratios[p.pose_id.toLowerCase()]) > .00001) return true;
    return b.layout_mode !== mode(p) || b.anchor !== p.anchor ||
      (b.pipeline_version < 3 && mode(p)==="anchor" && placement.side(p.anchor)) ||
      b.source?.filename !== p.selected_video || walls.get(state.currentSkin.skin_id)?.stale.has(p.pose_id) ||
      (v && (b.source?.size !== v.size_bytes || String(b.source?.mtime_ns) !== v.url.split("?t=")[1]));
  }
  function simulate(p,moveZones=false) {
    const b = build(p);
    const geo = (q,m,a=placement.anchorFor(p,m)) => placement.forPose(p,q,a,m,b);
    const initial = geo(local(p),p.layout_mode || "legacy");
    const target = geo(params(p),mode(p));
    if (moveZones) placement.shiftZones(p,initial,target);
    const base = b?.params ? placement.forPose(p,b.params,b.effective_anchor,b.layout_mode,b,true) : initial;
    const t = placement.transform(base,target);
    return "translate("+t.x*100+"%,"+t.y*100+"%) scale("+t.k+")";
  }
  function add(parent,tag,text="",className="") {
    const el = document.createElement(tag);
    el.textContent = text;
    el.className = className;
    parent.appendChild(el);
    return el;
  }
  function button(parent,text,action) {
    const el = add(parent,"button",text,"btn btn-xs btn-secondary");
    el.onclick = action;
    return el;
  }
  function select(parent,options,value,action) {
    const el = add(parent,"select");
    for (const [id,name] of Object.entries(options)) el.add(new Option(name,id));
    el.value = value;
    el.onchange = () => action(el.value);
    return el;
  }
  function check(parent,name,value,action) {
    const el = add(add(parent,"label",name),"input");
    el.type = "checkbox";
    el.checked = value;
    el.onchange = () => action(el.checked);
  }
  async function jump(p,view) {
    const sid = state.currentSkin.skin_id;
    if (!await editor.flush()) return;
    if (state.currentSkin?.skin_id !== sid || !state.currentSkin.poses.some(item=>item.pose_id===p.pose_id))
      return toast("动作已变化，请重新选择","err");
    state.currentPoseId = p.pose_id;
    navigation.go(view);
    workspace.renderPoseList();
    workspace.renderPoseDetail();
  }
  function paint(img,p) {
    const proc = p.assets?.processed;
    const url = proc?.preview?.url || proc?.webm?.url;
    if (img.tagName && (img.tagName === "VIDEO") !== Boolean(!proc?.preview && proc?.webm)) {
      render();
      return;
    }
    img.hidden = !url;
    if (url && img.getAttribute("src") !== url) img.src = url;
    img.style.transform = simulate(p);
  }
  function update(p) {
    const c = cards.get(p.pose_id);
    if (!c || !visible()) return;
    paint(c.image,p);
    for (const other of cards.values()) if (other.ref === p.pose_id) paint(other.ghost,p);
    c.note.className = changed(p) ? "warn" : "";
    c.note.textContent = [changed(p) ? "待重编" : build(p)?.params ? "已对齐构建参数" : "无构建记录",
      c.image.hidden && "暂无透明图",!video(p) && "请确认视频",p.pending && "待安装"].filter(Boolean).join(" · ");
  }
  function card(grid,p,key,ref) {
    const box = add(grid,"article"), id = p.pose_id, wall = current;
    check(box,"勾选 · "+id,wall.checked.has(id),v=>v ? wall.checked.add(id) : wall.checked.delete(id));
    button(box,p.title+" → 抠像精修",()=>jump(p,"stage"));
    select(box,labels,key,value=>{
      wall.members[id] = value;
      wall.version++;
      render();
    });
    const frame = add(box,"figure");
    const media = pose => {
      const proc = pose.assets?.processed;
      return add(frame,!proc?.preview && proc?.webm ? "video" : "img");
    };
    const image = media(p), ghost = media(ref);
    ghost.style.display = wall.ghost[key] && ref !== p ? "" : "none";
    for (let i=0;i<3;i++) add(frame,"i");
    paint(ghost,ref);
    const anchor = placement.anchorFor(p,mode(p)), side = placement.side(anchor);
    for (const [k,name,min,max,step,disabled] of [
      ["scale_factor","缩放",.3,2.5,.01,false],["offset_x_px","横移 px",-1200,1200,1,side],
      ["bottom_offset_px","底距 px",-200,300,1,anchor==="bottom_edge" || (side && mode(p)==="legacy")]
    ]) {
      const row = add(box,"label",name), slider = add(row,"input"), field = add(row,"input");
      for (const input of [slider,field]) {
        Object.assign(input,{type:input===slider ? "range":"number",min,max,step,disabled,value:params(p)[k]});
        input.oninput = () => {
          if (!input.value || !input.validity.valid) return;
          slider.value = field.value = input.value;
          draftFor(p).params = {...params(p),[k]:Number(input.value)};
          edited.add(poseKey(state.currentSkin.skin_id,id));
          simulate(p,true);
          update(p);
        };
        input.onchange = () => { input.value = params(p)[k]; };
      }
    }
    cards.set(id,{image,ghost,ref:ref.pose_id,note:add(box,"div"),job:add(box,"div")});
    update(p);
  }
  function group(root,key,poses) {
    const wall = current;
    const guide = wall.groups[key] ||= {top:.08,chin:.4,foot:.92};
    const ref = poses.find(p=>p.pose_id===guide.reference) || poses[0];
    guide.reference = ref.pose_id;
    const header = add(root,"header");
    add(header,"strong",labels[key]+" · "+poses.length);
    const options = Object.fromEntries(poses.map(p=>[p.pose_id,p.title+" / "+p.pose_id]));
    select(add(header,"label","参考"),options,ref.pose_id,id=>{
      guide.reference = id;
      wall.version++;
      render();
    });
    check(header,"参考叠影",!!wall.ghost[key],v=>{ wall.ghost[key]=v; render(); });
    const grid = add(root,"div","","align-grid");
    for (const [k,name] of [["top","头顶"],["chin","下巴"],["foot","脚底"]]) {
      const field = add(add(header,"label",name+" %"),"input");
      Object.assign(field,{type:"range",min:0,max:100,step:.1,value:guide[k]*100});
      const value = add(field.parentElement,"output");
      function line() {
        grid.style.setProperty("--"+k,guide[k]*100+"%");
        value.textContent = (guide[k]*100).toFixed(1);
      }
      field.oninput = () => { guide[k]=Number(field.value)/100; wall.version++; line(); };
      line();
    }
    poses.forEach(p=>card(grid,p,key,ref));
  }
  function render() {
    const skin = state.currentSkin;
    if (!skin || !visible()) return;
    const sid = skin.skin_id;
    if (!walls.has(sid)) walls.set(sid,{members:{...skin.alignment?.members},
      groups:JSON.parse(JSON.stringify(skin.alignment?.groups || {})),version:0,saved:0,
      checked:new Set(),ghost:{},stale:new Set()});
    const wall = walls.get(sid);
    if (current !== wall || wall.skin?.skin_id !== sid) $("inspection").textContent = "";
    wall.skin = skin;
    current = wall;
    cards.clear();
    const root = $("wall");
    root.textContent = skin.poses.length ? "" : "请先在素材制作页添加动作";
    for (const p of skin.poses) wall.members[p.pose_id] ||= suggest(p);
    for (const key of Object.keys(labels)) {
      const poses = skin.poses.filter(p=>wall.members[p.pose_id]===key);
      if (poses.length) group(root,key,poses);
    }
    $("saveWall").onclick = async e=>{
      const version = wall.version;
      const members = Object.fromEntries(skin.poses.map(p=>[p.pose_id,wall.members[p.pose_id]]));
      const groups = Object.fromEntries(Object.values(members).map(k=>[k,wall.groups[k]]));
      e.target.disabled = true;
      try {
        skin.alignment = await api("/api/skins/"+sid+"/alignment",{method:"PATCH",body:JSON.stringify({groups,members})});
        wall.saved = version;
        toast("分组与参考线已保存","ok");
      } catch (err) { toast(err.message,"err"); }
      finally { e.target.disabled = false; }
    };
    $("buildWall").onclick = ()=>submit(false);
    $("buildChecked").onclick = ()=>submit(true);
    $("inspectWall").onclick = inspect;
    progress(jobs,titles);
  }
  async function submit(checked) {
    const skin = state.currentSkin, wall = current;
    if (!await editor.flush() || submitting || skin !== state.currentSkin) return;
    submitting = true;
    let count = 0;
    try {
      for (const p of skin.poses) {
        if (skin !== state.currentSkin) break;
        if ((checked && !wall.checked.has(p.pose_id)) || !video(p) || !changed(p)) continue;
        const d = draftFor(p), submitted = d.params, layout_mode = mode(p), zone_draft = d.zone_draft;
        try {
          const result = await api("/api/skins/"+skin.skin_id+"/poses/"+p.pose_id+"/rebuild",{
            method:"POST",body:JSON.stringify({params:params(p),video_filename:p.selected_video,layout_mode,zone_draft})
          });
          if (!result.id) continue;
          count++;
          Object.assign(p,{chroma_override:result.params,layout_mode});
          if (zone_draft) p.zone_draft = zone_draft;
          if (d.params === submitted && d.zone_draft === zone_draft) {
            delete d.params; delete d.layout; delete d.zone_draft; placement.reset(d);
          }
          update(p);
        } catch (err) { toast(p.pose_id+" · "+err.message,"err"); }
      }
      toast("已入队 "+count+" 项 · 跳过未变更或无有效选片项");
    } finally { submitting = false; encoding.refresh(); }
  }
  function progress(list,names) {
    jobs = list;
    titles = names;
    if (!visible() || !state.currentSkin) return;
    const sid = state.currentSkin.skin_id;
    for (const [id,c] of cards) {
      const j = jobs.filter(j=>j.skin_id===sid && j.pose_id===id && j.origin==="alignment").at(-1);
      if (!j) continue;
      c.job.textContent = [titles[j.status],j.status==="running" && Math.round(j.progress)+"%",j.error].filter(Boolean).join(" ");
      if (j.status==="done" && !finished.has(j.id)) {
        finished.add(j.id);
        current.stale.delete(id);
        refreshMedia(sid,id).catch(()=>finished.delete(j.id));
      }
      const cancel = j.status==="queued";
      if (cancel || ["failed","cancelled"].includes(j.status))
        button(c.job,cancel ? "取消排队":"重试",async ()=>{
          try { await api("/api/jobs/"+j.id+(cancel ? "":"/retry"),{method:cancel?"DELETE":"POST"}); }
          catch (err) { toast(err.message,"err"); }
          encoding.refresh();
        });
    }
  }
  async function inspect() {
    const skin = state.currentSkin, panel = $("inspection");
    $("inspectWall").disabled = true;
    panel.textContent = "正在核对已保存任务与磁盘内容…";
    try {
      const result = await api("/api/skins/"+skin.skin_id+"/inspection");
      if (skin !== state.currentSkin) return;
      current.stale = new Set(result["源视频变化"]?.map(x=>x.pose_id));
      skin.poses.forEach(update);
      panel.textContent = Object.keys(result).length ? "体检快照 · 修正后请重新检查" : "未发现异常";
      for (const [kind,items] of Object.entries(result)) {
        const section = add(panel,"details");
        section.open = true;
        add(section,"summary",kind+" · "+items.length);
        for (const item of items) {
          const p = skin.poses.find(p=>p.pose_id===item.pose_id);
          if (p) button(section,p.pose_id+" · "+item.detail+" ↗",()=>jump(p,item.view));
        }
      }
    } catch (err) { if (skin===state.currentSkin) panel.textContent = err.message; }
    finally { $("inspectWall").disabled = false; }
  }
  return {forget:sid=>walls.delete(sid),render,update,progress,suggest,changed,edited:p=>edited.has(poseKey(state.currentSkin.skin_id,p.pose_id)),
    dirty:()=>[...walls.values()].some(w=>w.saved!==w.version)};
})();
