const fs = require("node:fs");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const html = fs.readFileSync("static/index.html", "utf8")
  .replace("<!-- stickers-panel -->", fs.readFileSync("static/stickers.html","utf8"))
  .replace("<!-- soul-panel -->", fs.readFileSync("static/soul.html","utf8"));
// Follow the real deferred script order. Only suppress network startup in the VM.
const scripts = Array.from(html.matchAll(/<script defer src="\/static\/([^"]+\.js)"><\/script>/g), m => m[1]);
assert.equal(scripts.at(-1), "app.js");
const js = scripts.map(file => fs.readFileSync("static/" + file, "utf8")).join("\n").split("init().catch")[0];
const els = {};
for (const [, id] of html.matchAll(/id="([^"]+)"/g)) {
  assert(!els[id], id);
  els[id] = {
    click() {
      if (!this.disabled) return this.onclick({preventDefault(){},stopImmediatePropagation(){}});
    },
    style: {}, classList: { toggle() {}, add() {}, remove() {} },
    querySelector() { return {style: {}}; }, getAttribute() {}, removeAttribute() {}, pause() {},
  };
}
const presets = Array.from(html.matchAll(/data-key="([^"]+)"/g), m => ({ dataset: { key: m[1] } }));
const document = {
  getElementById(id) { assert(els[id], id); return els[id]; },
  querySelectorAll(key) { return key === "[data-key]" ? presets : []; },
};
const ui = vm.runInNewContext(js + "\n({bindEvents, encoding, placement, timeline, ...preflight, ...chroma, ...preview, state})", {document});
ui.bindEvents();
const {placement, timeline} = ui;
const near = (a,b) => assert(Math.abs(a-b)<1e-8, a+" != "+b);
const clip = timeline.interval(8.25,1.125,6.25,"cutOut");
assert.equal(clip.trim_end,2);
assert.equal(clip.end-clip.start,5.125);
assert.equal(timeline.interval(8,5,4,"cutIn").start,3.9);
assert.equal(timeline.interval(8,5,4,"cutOut").end,5.1);
assert.equal(timeline.interval(200,90,100,"cutIn").trim_end,100);
assert.equal(timeline.interval(240,140,200,"cutIn").start,120);
ui.state.ratios = {window_sit:.76};
const sit = {pose_id:"window_sit"};
near(placement.forPose(sit,{fill_ratio:0},"center","anchor",{fill_ratio:.9}).scale,.76);
near(placement.forPose(sit,{fill_ratio:.9},"center","anchor").scale,.9);
near(placement.forPose(sit,{fill_ratio:0},"center","anchor",{fill_ratio:.88},true).scale,.88);
near(placement.forPose({pose_id:"edge_peek"},{},"left_edge","legacy",
  {layout:{source_crop:[0,0,400,200]}}).y,(Math.round(348*.55)+252)/600);
const p0 = {canvas_size:601,bottom_offset_px:60,offset_x_px:0,scale_factor:1};
const center = placement.geometry(p0,"center");
const zoomed = placement.geometry({...p0,scale_factor:1.5},"center");
const zoom = placement.transform(center,zoomed);
near(zoom.k,1.5);
near(zoom.y+center.y*zoom.k,center.y);
const moved = placement.geometry({...p0,offset_x_px:60,bottom_offset_px:0},"center");
const rectangle = [.2,.2,.4,.4];
const projected = placement.project(rectangle,placement.transform(center,moved));
projected.forEach((v,i)=>near(v,rectangle[i]+.1));
placement.mirror(placement.mirror(rectangle)).forEach((v,i)=>near(v,rectangle[i]));
near(placement.point({clientX:80,clientY:60},{left:20,top:10,width:300,height:300},true)[0],.8);
assert.equal(placement.geometry({...p0,offset_x_px:99},"right_edge").x,1);
assert.equal(placement.geometry({...p0,offset_x_px:99},"left_edge").x,0);
assert.equal(placement.geometry(p0,"bottom_edge").y,1);
const frame = {width:160,height:90,box:[0,20,120,90]};
assert.equal(ui.geometry(frame,.1).risks.join(), "左,下");
assert.equal(ui.geometry({...frame,anchor:"left_edge"},.1).risks.join(), "下");
const bottom = ui.geometry({...frame,anchor:"bottom_edge"},.1);
assert.equal(bottom.risks.join(), "左");
assert.equal(bottom.dest[1]+bottom.dest[3],1080);
const pose = {pose_id: "p", chroma_override: {
  scale_factor: 1.34, crossfade_duration: 0.38, loop_mode: "auto_seamless",
  protect_interior_color: true, interior_hole_min_area: 0, despill_strength: 0,
}};
ui.state.currentSkin = {poses: [pose], defaultPose: "p", default_video_url: "test.webm"};
ui.state.currentPoseId = "p";
ui.renderChromaParams(pose);
for (const [key, v] of Object.entries(pose.chroma_override)) assert.equal(ui.collectChromaParams()[key], v);
for (const scene of JSON.parse(fs.readFileSync("presets/chroma.json","utf8"))) {
  const result = ui.encoding.patch({scale_factor:1.34,offset_x_px:-11,bottom_offset_px:22},scene.patch);
  assert.equal(result.scale_factor,1.34);
  assert.equal(result.offset_x_px,-11);
  assert.equal(result.bottom_offset_px,22);
}
assert.equal(presets.length, 3);
presets[1].onclick();
assert.equal(ui.collectChromaParams().key_color, "#FF00FF");
assert(!ui.collectChromaParams().auto_sample_bg);
els.pBottomOffset.value = 80;
els.pCanvasSize.value = 400;
els.pCanvasSize.oninput();
assert.equal(els.rulerFoot.style.top, "80%");
assert.doesNotMatch(html.match(/<input[^>]*id="chkShowCenter"[^>]*>/)[0], /checked/);
for (const id of ["rulerCenterX", "rulerCenterY"]) assert.match(html, new RegExp('id="'+id+'"[^>]* hidden'));
for (const checked of [true, false]) {
  els.chkShowCenter.checked = checked;
  els.chkShowCenter.onchange();
  assert.equal(els.rulerCenterX.hidden, !checked);
  assert.equal(els.rulerCenterY.hidden, !checked);
}
els.chkShowGhost.checked = true;
els.chkShowGhost.onchange();
assert.equal(els.stageGhostVideo.src, "test.webm");
ui.state.currentSkin.reference_ghost_url = "custom.png";
ui.renderStage(pose);
assert.equal(els.stageGhost.src, "custom.png");

async function checkFastPreview() {
  const timers = new Map(), calls = [], revoked = [];
  const nodes = Object.fromEntries(Object.keys(els).map(id => {
    const classes = new Set();
    return [id,{...els[id],style:{},classList:{
      add:k=>classes.add(k),remove:k=>classes.delete(k),contains:k=>classes.has(k),
      toggle:(k,v)=>v ? classes.add(k) : classes.delete(k)
    }}];
  }));
  const page = vm.runInNewContext(js + `
    state.config = {default_chroma:{}};
    state.currentSkin = {skin_id:"test",poses:[{pose_id:"idle",assets:{}}]};
    state.currentPoseId = "idle";
    api = async () => ({fps:24});
    editor.queue = fail;
    ({placement,preview,chroma,timeline,pose:getCurrentPose(),draft:draftFor(getCurrentPose())})
  `, {
    document:{...document,getElementById:id=>nodes[id]}, AbortController,
    fail:()=>assert.fail("preview must not save"),
    URL:{createObjectURL:blob=>blob,revokeObjectURL:url=>revoked.push(url)},
    setTimeout(fn,ms) { timers.set(fn,ms); return fn; }, clearTimeout:fn=>timers.delete(fn),
    fetch:(url,opts)=>new Promise(resolve=>calls.push({url,opts,resolve})),
  });
  const {pose,draft,chroma,placement,preview} = page;
  const runTimer = ms => {
    assert.equal(timers.size,1);
    const [[fn,delay]] = timers;
    timers.delete(fn);
    assert.equal(delay,ms);
    return fn();
  };
  const reply = (i,name) => calls[i].resolve({ok:true,blob:async()=>name,headers:{get:key=>{
    assert.equal(key,"X-Layout");
    return JSON.stringify({canvas:[600,600],effective_anchor:"center",layout_mode:"legacy",
      fill_ratio:.92,layout:{foot_y:540,paste_x:100,paste_y:40,dst_w:400,clipped_px:[0,0,0,0]}});
  }}});
  nodes.sourceVideo.load = () => {};
  nodes.sourceVideo.paused = true;
  page.timeline.bind();
  nodes.previewStage.addEventListener = () => {};
  placement.bind();
  chroma.renderChromaParams(pose);
  assert.equal(timers.size,0);
  pose.selected_video = "raw.mp4";
  pose.assets.videos = [{filename:pose.selected_video,url:"raw"}];
  chroma.renderChromaParams(pose);
  const first = runTimer(0);
  assert.match(calls[0].url,/preview-frame.*fast=true/);
  assert.equal(JSON.parse(calls[0].opts.body).video_filename,"raw.mp4");
  const zones = draft.zone_draft = {source:"raw.mp4",zones:{head:[.1,.1,.4,.4]}};
  reply(0,"first");
  await first;
  assert.equal(draft.zone_draft,zones);
  assert.equal(nodes.exactImage.src,"first");
  preview.renderStage(pose);
  assert(nodes.stagePlaceholder.classList.contains("hidden"));
  assert.match(nodes.stageMeta.textContent,/单帧快速预览/);
  nodes.pOffsetX.value = 60;
  nodes.pScaleFactor.value = 1.2;
  chroma.rememberParams();
  assert.equal(timers.size,0);
  near(parseFloat(nodes.subject.style.transform.split("scale(")[1]),1.2);
  near(+nodes.subject.style.transform.split(",")[1].split("%")[0],100*(553/600-.9*1.2));
  for (const choke of [.07,.08,.09]) {
    nodes.pChoke.value = choke;
    chroma.rememberParams();
  }
  const slow = runTimer(350);
  assert.equal(JSON.parse(calls[1].opts.body).params.choke,.09);
  nodes.sourceVideo.currentTime = 1.5;
  nodes.sourceVideo.onseeked();
  assert(calls[1].opts.signal.aborted);
  const latest = runTimer(350);
  assert.match(calls[2].url,/t=1.5&fast=true/);
  reply(2,"new");
  await latest;
  reply(1,"late");
  await slow;
  assert.equal(nodes.exactImage.src,"new");
  assert.equal(nodes.stageMeta.classList.contains("preview-status"),true);
  assert.deepEqual(revoked,["first"]);
  placement.seek(2);
  const pending = runTimer(350);
  pose.assets.processed = {webm:{url:"done.webm",size_bytes:100}};
  Object.assign(nodes.stageVideo,{setAttribute(){},load(){},play:async()=>{}});
  chroma.renderChromaParams(pose);
  preview.renderStage(pose);
  reply(3,"obsolete");
  await pending;
  assert(nodes.exactImage.classList.contains("hidden"));
  assert.equal(nodes.stageVideo.src,"done.webm");
  assert.deepEqual(revoked,["first","new"]);
  assert.equal(timers.size,0);
  const exact = nodes.exactFrame.onclick();
  assert(!calls[4].url.includes("fast="));
  reply(4,"exact");
  await exact;
  assert.equal(nodes.exactImage.src,"exact");
  nodes.exactFrame.onclick();
  assert(nodes.exactImage.classList.contains("hidden"));
}

async function checkTranscode() {
  const calls = [];
  const page = vm.runInNewContext(js + `
    api = send;
    toast = () => {};
    editor.flush = async () => true;
    editor.clear = () => {};
    refreshMedia = async () => {};
    bindEvents();
    ({state, encoding})
  `, {document, send: async url => calls.push(url)});
  const item = {pose_id:"idle"};
  page.state.currentSkin = {skin_id:"test", poses:[item]};
  page.state.currentPoseId = item.pose_id;
  const pending = els.gachaTranscode.click();
  assert(els.btnTranscode.disabled && els.gachaTranscode.disabled);
  els.gachaTranscode.click();
  page.encoding.layout({pose_id:"other"});
  assert(!els.btnTranscode.disabled && !els.gachaTranscode.disabled);
  page.encoding.layout(item);
  assert(els.btnTranscode.disabled && els.gachaTranscode.disabled);
  await pending;
  assert.deepEqual(calls, ["/api/skins/test/poses/idle/transcode"]);
  assert(!els.btnTranscode.disabled && !els.gachaTranscode.disabled);
}

// Publishing must never touch a media handle or the encoder button.
async function checkPublish() {
  const requests = [];
  const messages = [];
  const context = {
    document,
    fakeEditor: {flush: () => assert.fail("publish must not flush other requests"), clear() {}, published() {}},
    record: msg => messages.push(msg),
    send: async url => {
      requests.push(url);
      return {manifest:{poses:{}},revision:"42",published: {published_at:"now", pose_entry:{}, skin_dir:"test", manifest_path:"skin.json"}};
    },
  };
  const stage = vm.runInNewContext(js + `
    api = send;
    toast = record;
    Object.assign(editor, fakeEditor);
    workspace.renderPoseList = () => {};
    ({bindEvents, state, draftFor})
  `, context);
  stage.bindEvents();
  const pose = {pose_id:"feast",assets:{processed:{webm:{size_bytes:1740439},hitmask:{size_bytes:1554}}}};
  stage.state.currentSkin = {skin_id:"whale",poses:[pose],manifest:{poses:{}}};
  stage.state.currentPoseId = pose.pose_id;
  const accessed = [];
  for (const id of ["stageVideo", "stageGhostVideo", "btnTranscode"]) {
    els[id] = new Proxy(els[id], {
      get(obj,k) { accessed.push([id,k]); return obj[k]; },
      set(obj,k,v) { accessed.push([id,k]); obj[k]=v; return true; },
    });
  }
  const draft = stage.draftFor(pose);
  draft.zone_draft = {};
  await els.gachaPublish.click();
  assert.match(messages.pop(), /热区/);
  assert.equal(requests.length, 0);
  delete draft.zone_draft;
  const pending = els.gachaPublish.click();
  assert(els.btnPublish.disabled && els.gachaPublish.disabled);
  els.gachaPublish.click();
  await pending;
  assert(!els.btnPublish.disabled && !els.gachaPublish.disabled);
  assert.equal(pose.published, true);
  assert.deepEqual(requests, ["/api/skins/whale/poses/feast/publish"]);
  assert.deepEqual(accessed, []);
  assert.equal(messages.length, 1);
  assert.match(messages[0], /发布成功/);
  pose.assets.processed.hitmask.size_bytes = 0;
  await els.gachaPublish.click();
  assert.equal(requests.length, 1);
  assert.deepEqual(accessed, []);
}
async function checkDraftsAndEvents() {
  let release;
  const errors = [];
  const context = {
    document, EventSource: class { close() {} },
    fakeEditor: {render() {}, retryState() {}, flush: () => assert.fail("media must not flush forms")},
    send: async (url, options) => {
      if (options) return new Promise(resolve => { release = resolve; });
      assert.equal(url, "/api/skins/a/poses/p/media");
      return {assets:{images:[]}, selected_image:"new.jpg"};
    },
    notice: (text, kind) => { if (kind === "err") errors.push(text); },
  };
  const page = vm.runInNewContext(js + `
    api = send;
    toast = notice;
    Object.assign(editor, fakeEditor);
    workspace.renderPoseList = workspace.renderAssets = preview.renderStage = () => {};
    prompts.bindPromptDrafts();
    ({state, ai, connectSSE, ...workspace, ...chroma, ...prompts})
  `, context);
  const {state} = page;
  const p = {pose_id:"p", category:"L1", step1_prompt:"original", step2_prompt:"video"};
  const other = {...p, pose_id:"q"};
  state.config = {default_chroma:{}, mute_sound:true, active_slot:{}};
  state.currentSkin = {skin_id:"a", poses:[p, other]};
  state.currentPoseId = "p";
  p.step1_locked = true;
  p.step2_prompt = "";
  assert.equal(page.fill(p), 1);
  const [still,moving] = page.build({...p,anchor:"bottom_edge",motion:"眨眼"}, {appearance:"外观",props:"道具",backdrop:"#ff00ff"});
  assert.match(still,/bottom edge.*#FF00FF/);
  assert.doesNotMatch(still,/眨眼/);
  assert.match(moving,/眨眼.*zero camera movement/);
  assert.doesNotMatch(moving,/16:9|bottom edge|道具|#FF00FF/);
  assert(!page.build(p,{appearance:"外观"})[1].includes("外观"));
  p.step1_locked = false;
  document.createElement = () => ({append(){}});
  els.aiDiff.appendChild = () => {};
  page.ai.preview(page.ai.brief(),[{pose_id:"p",composition:"坐下",motion:"抬头"}]);
  assert.notEqual(els.composition.value,"坐下");
  const accepted = els.aiAccept.onclick();
  release({saved:1});
  await accepted;
  assert.equal(p.motion,"抬头");
  assert.equal(els.composition.value,"坐下");
  assert.equal(p.step1_prompt,"original");
  page.connectSSE("a");
  page.renderPoseDetail();
  els.inputStep1Prompt.value = "";
  els.inputStep1Prompt.oninput();
  els.pChoke.value = "0.18";
  page.rememberParams();
  for (const type of ["asset_archived", "media_updated", "transcode_done"]) {
    await state.sse.onmessage({data:JSON.stringify({type, skin_id:"a", pose_id:"p"})});
    assert.equal(els.inputStep1Prompt.value, "");
    assert.equal(Number(els.pChoke.value), .18);
  }
  assert.deepEqual(errors, []);
  assert.equal(p.selected_image, "new.jpg");
  state.currentPoseId = "q";
  page.renderPoseDetail();
  assert.equal(els.inputStep1Prompt.value, "original");
  state.currentPoseId = "p";
  state.currentSkin.skin_id = "b";
  page.renderPoseDetail();
  assert.equal(Number(els.pChoke.value), .06);
  state.currentSkin.skin_id = "a";
  page.renderPoseDetail();
  assert.equal(Number(els.pChoke.value), .18);
  assert.equal(els.inputStep1Prompt.value, "");
  const saving = page.savePrompts("a", p);
  els.inputStep1Prompt.value = "保存期间新输入";
  els.inputStep1Prompt.oninput();
  release({});
  await saving;
  page.renderPoseDetail();
  assert.equal(els.inputStep1Prompt.value, "保存期间新输入");
  assert.equal(els.lock1.checked,true);
  assert(!els.inputStep1Prompt.readOnly);
  els.cfgWatchDir.value = "unsubmitted";
  await state.sse.onmessage({data:JSON.stringify({type:"slot_changed", skin_id:"b", pose_id:"q", mode:"step2"})});
  assert.equal(state.config.active_slot.pose_id, "q");
  assert.equal(state.currentPoseId, "p");
  assert.equal(els.cfgWatchDir.value, "unsubmitted");
  assert.deepEqual(errors, []);
}

async function checkComposition() {
  const changes = [];
  const timers = [];
  const field = {dataset:{keyname:"title"}, closest:()=>null};
  const context = {
    document: {querySelectorAll: () => [field], createElement: () => ({})},
    window: {addEventListener() {}}, setInterval() {}, clearTimeout() {},
    setTimeout(fn) { timers.push(fn); },
    state: {currentSkin:{skin_id:"a", poses:[]}, currentPoseId:"p"},
    $: id => els[id],
    api: async (url, options) => { changes.push(JSON.parse(options.body)); return {}; },
  };
  els.emojiChoices.append = () => {};
  const editor = vm.runInNewContext(fs.readFileSync("static/manifest.js","utf8") + "\neditor", context);
  editor.bind();
  for (const input of [field, els.pubTags]) {
    input.oncompositionstart();
    input.value = "pin";
    input.oninput({isComposing:true});
    input.oninput({isComposing:false});
    assert.equal(timers.length, 0);
    input.value = "标题";
    input.oncompositionend();
    timers.length = 0;
  }
  await editor.flush();
  assert.deepEqual(changes, [{title:"标题", tags:["标题"]}]);
}

// Execute separate classic scripts in HTML order, including the real init path.
async function checkStartup() {
  function element() {
    return {
      dataset:{}, style: {setProperty() {}}, classList: {toggle() {}, add() {}, remove() {}},
      children:[], validity:{valid:true},
      setAttribute(k,v) { this[k]=v; }, append(...items) { this.children.push(...items); }, appendChild(child) { child.parentElement=this; this.children.push(child); },
      addEventListener() {}, replaceChildren() {},
      querySelectorAll: () => [], querySelector: element, add() {},
      getAttribute() {}, removeAttribute() {}, pause() {},
    };
  }
  const local = new Map();
  const nodes = Object.fromEntries(Object.keys(els).map(id => [id, element()]));
  const composition = {};
  nodes.stickerFormat.value = "gif";
  nodes.soulPanel.addEventListener = (k,fn)=>composition[k]=fn;
  nodes.soulPanel.showModal = ()=>nodes.soulPanel.open=true;
  nodes.soulPanel.close = ()=>nodes.soulPanel.open=false;
  const skin = {skin_id:"demo", name:"Demo", manifest:{poses:{}}, poses:[
    {pose_id:"idle", title:"待机", category:"L1", slots:[], step1_prompt:"test"},
  ]};
  const responses = {
    "/api/jobs": {jobs:[]},
    "/api/chroma-presets": [],
    "/api/ai/settings": {configured:false},
    "/api/config": {config:{active_slot:{skin_id:"demo"}, default_chroma:{}}},
    "/api/skins": {skins:[skin]},
    "/api/skins/demo": {skin},
  };
  const handlers = {};
  const context = vm.createContext({
    document: {documentElement:element(), getElementById: id => nodes[id], createElement: element, querySelectorAll: () => []},
    window: {addEventListener(k,fn) { handlers[k] = fn; }}, localStorage: {getItem:k=>local.get(k),setItem:(k,v)=>local.set(k,v)},
    setInterval(fn,ms) { if (ms===2500) handlers.poll=fn; }, setTimeout() {}, clearTimeout() {}, FormData: class {}, Option: class {},
    EventSource: class {}, fetch: async url => ({ok:true, json:async () => responses[url]}),
  });
  nodes.toastContainer.appendChild = el => assert.fail(el.textContent);
  for (const file of scripts) {
    await vm.runInContext(fs.readFileSync("static/" + file, "utf8"), context, {filename:file});
  }
  assert.equal(nodes.studio.dataset.activeView,"gacha");
  const alt3 = {altKey:true,key:"3",target:{closest:()=>true},preventDefault(){}};
  handlers.keydown(alt3);
  assert.equal(nodes.studio.dataset.activeView,"gacha");
  handlers.keydown({...alt3,target:{closest:()=>false}});
  let warned = false;
  handlers.beforeunload({preventDefault(){warned=true;}});
  assert(!warned);
  nodes.inputStep1Prompt.value = "修改";
  nodes.inputStep1Prompt.oninput();
  handlers.beforeunload({preventDefault(){warned=true;}});
  assert(warned);
  const run = code => vm.runInContext(code,context);
  const initial = JSON.parse(fs.readFileSync("docs/life.example.json","utf8"));
  const value = {life:initial,dialogues:{},voice:{ttsVoiceUri:"",ttsSpeed:1}};
  const changes = [];
  const originalFetch = context.fetch;
  await require("./stickers.cjs")(nodes, context);
  context.fetch = async (url,opts)=>{
    if (!url.includes("/soul")) return originalFetch(url,opts);
    if (opts.method) changes.push([opts.method,JSON.parse(opts.body)]);
    return {ok:true,json:async()=> url.endsWith("suggest")
      ? {value:{...value,dialogues:{touch_head:["新的台词"]}}}
      : {value,revision:"v1",poses:["idle"],events:["touch_head"],presets:initial.presets}};
  };
  await nodes.editSoul.onclick();
  assert(nodes.soulPanel.open);
  nodes.soulPreset.onchange({target:{value:"aloof"}});
  composition.compositionstart();
  await nodes.soulSave.onclick();
  assert.equal(changes.length,0);
  composition.compositionend();
  await nodes.soulImport.onclick();
  assert.match(nodes.soulDiff.textContent,/新的台词/);
  assert.equal(changes.length,1);
  nodes.soulAccept.onclick();
  assert(run("soulEditor.dirty()"));
  const denyToast = nodes.toastContainer.appendChild;
  nodes.toastContainer.appendChild = el=>assert.match(el.textContent,/已同步/);
  await nodes.soulSave.onclick();
  nodes.toastContainer.appendChild = denyToast;
  assert.equal(changes[1][0],"PUT");
  assert.equal(changes[1][1].value.life.active_preset,"aloof");
  assert.deepEqual(changes[1][1].value.dialogues.touch_head,["新的台词"]);
  assert(!nodes.soulPanel.open);
  context.fetch = originalFetch;
  nodes.themePreset.onchange({target:{value:"mist"}});
  nodes.themeRadius.onchange({target:{value:"round"}});
  assert.equal(context.document.documentElement.dataset.theme,"mist");
  assert.equal(JSON.parse(local.get("fh.theme")).radius,"round");
  skin.manifest.theme = {accentColor:"#234567"};
  nodes.themePreset.onchange({target:{value:"skin"}});
  assert.equal(nodes.themeAccent.value,"#234567");
  nodes.themeAccent.oninput({target:{value:"#abcdef"}});
  assert.equal(JSON.parse(local.get("fh.theme")).custom,"#abcdef");
  nodes.resetAccent.onclick();
  assert.equal(nodes.themeAccent.value,"#234567");
  const stage = nodes.previewStage;
  stage.getBoundingClientRect = () => ({left:40,top:20,width:300,height:300});
  stage.setPointerCapture = () => {};
  const pointer = (x,y) => ({clientX:40+x*300,clientY:20+y*300,button:0,
    target:{closest:()=>null},preventDefault(){}});
  function drag(mode,x,y) {
    nodes.editMode.value = mode;
    stage.onpointerdown(pointer(.2,.2));
    stage.onpointermove(pointer(x,y));
    stage.onpointerup();
  }
  nodes.zoneKey.value = "head";
  nodes.mirror.checked = true;
  drag("zones",.4,.5);
  const zones = () => run("draftFor(getCurrentPose()).zone_draft.zones");
  near(zones().head[0],.6);
  near(zones().head[2],.8);
  nodes.mirror.checked = false;
  drag("move",.3,.3);
  assert.equal(nodes.pOffsetX.value,60);
  assert.equal(nodes.pBottomOffset.value,-13);
  assert.equal(nodes.vBottomOffset.textContent,"-13px (Y=613) · 画布外");
  near(zones().head[0],.7);
  near(zones().head[1],.3);
  nodes.editMode.value = "zones";
  nodes.zoneKey.value = "tail";
  const hit = nodes.zoneLayer.children.at(-1);
  assert.match(hit.textContent,/头部/);
  stage.onpointerdown({...pointer(.75,.35),target:{closest:()=>hit}});
  assert.equal(nodes.zoneKey.value,"head");
  stage.onpointermove(pointer(.7,.35));
  stage.onpointerup();
  near(zones().head[0],.65);
  nodes.disableZone.onclick();
  assert.equal(zones().head,null);
  nodes.inheritZone.onclick();
  assert(!("head" in zones()));
  nodes.zoneScope.value = "skin";
  drag("zones",.4,.45);
  assert.deepEqual([...run("state.currentSkin.default_zones.head")],[.2,.2,.4,.45]);
  nodes.zoneScope.value = "pose";
  nodes.overrideZone.onclick();
  assert.deepEqual([...zones().head],[.2,.2,.4,.45]);
  nodes.inheritZone.onclick();
  assert(!("head" in zones()));
  responses["/api/skins/demo/manifest"] = {name:"Demo"};
  await run("editor.flush()");
  const raw = nodes.sourceVideo;
  Object.assign(raw,{load(){},readyState:1,duration:8,currentTime:0});
  nodes.cutIn.parentElement = {style:{setProperty(){}}};
  run('Object.assign(getCurrentPose(),{selected_video:"a",assets:{videos:[{filename:"a",url:"demo"}]}});chroma.rememberParams()');
  nodes.cutIn.value = 1;
  nodes.cutIn.oninput();
  nodes.cutOut.value = 6.5;
  nodes.cutOut.oninput();
  assert.equal(+nodes.pTrimStart.value,1);
  assert.equal(+nodes.pTrimEnd.value,1.5);
  near(raw.currentTime,6.5-1/24);
  nodes.prevFrame.onclick();
  near(raw.currentTime,6.5-2/24);
  assert.equal(nodes.studio.dataset.activeView,"stage");
  assert.equal(nodes.poseTitleView.textContent, "待机");
  assert.equal(nodes.inputStep1Prompt.value, "修改");
  assert.equal(nodes.layoutMode.value,"legacy");
  assert.equal(nodes.pSampleMode.value,"first_frame");
  assert.equal(nodes.pOffsetX.value,60);
  run(`Object.assign(getCurrentPose(),{anchor:"center",layout_mode:"legacy",
    chroma_override:{...draftFor(getCurrentPose()).params}});
    getCurrentPose().assets.processed = {preview:{url:"preview.png"}};
    navigation.go("align")`);
  assert.equal(run("alignment.suggest({anchor:'left_edge'})"),"side");
  assert.equal(run("alignment.suggest({title:'午睡',pose_id:'nap'})"),"rest");
  assert.equal(run("alignment.changed(getCurrentPose())"),false);
  const card = nodes.wall.children.at(-1).children[0];
  const image = card.children[3].children[0];
  const scale = card.children[4].children[0];
  const oldScale = scale.value;
  assert.equal(image.src,"preview.png");
  scale.value = 1.35;
  scale.oninput();
  near(Number(image.style.transform.match(/scale\(([^)]+)/)[1]),1.35);
  assert.equal(run("alignment.changed(getCurrentPose())"),true);
  scale.value = oldScale;
  scale.oninput();
  assert.equal(run("alignment.changed(getCurrentPose())"),false);
  nodes.unconfirmed.onclick();
  assert.match(nodes.comboText.value,/共 1 个动作 × 每动作 2 份 = 共 2 份/);
  assert.match(nodes.comboText.value,/修改/);
  run("state.config.auto_prefix_pose_tag=true");
  const combined = run(`product.combine([{pose_id:"a",title:"坐",step2_prompt:"下坐"},
    {pose_id:"b",title:"跳",step2_prompt:"向上跳"}],"step2",7)`);
  assert.match(combined,/FH_4_demo_POSE_A 下坐/);
  assert.match(combined,/共 2 个动作 × 每动作 4 份 = 共 8 份/);
  assert(combined.includes("坐 [a]") && combined.includes("下坐") && combined.includes("向上跳"));
  assert.equal(typeof nodes.previewStage.ondrop,"function");
  assert.equal(typeof nodes.stageFiles.onchange,"function");
  assert.equal(typeof nodes.publishAll.onclick,"function");
  const batch = "/api/skins/demo/publish-all";
  responses[batch+"?check_only=true"] = {warnings:{idle:"热区变更"},skipped:{}};
  let warning = "";
  context.confirm = text => { warning=text; return false; };
  await nodes.publishAll.onclick();
  assert.match(warning,/待机.*热区变更/);
  const next = JSON.parse(JSON.stringify(skin));
  next.poses[0].tags = [];
  next.poses[0].title = "刷新后";
  responses["/api/skins/demo"] = {skin:next};
  run('editor.changed("external")');
  await handlers.poll();
  assert.equal(run("getCurrentPose().title"),"刷新后");
  assert.match(nodes.wall.children.at(-1).children[0].children[1].textContent,/刷新后/);
  await card.children[1].onclick();
  assert.equal(nodes.studio.dataset.activeView,"stage");
  assert.equal(nodes.poseTitleView.textContent,"刷新后");
  assert.equal(nodes.inputStep1Prompt.value,"修改");
  for (const id of ["btnSavePrompts", "btnPublish", "btnTranscode", "btnNewPose", "btnOpenEyedropper"]) {
    assert.equal(typeof nodes[id].onclick, "function", id);
  }
}

async function checkGenes() {
  const calls = [];
  const page = vm.runInNewContext(js + `
    api = send;
    toast = () => {};
    editor.flush = async () => true;
    workspace.loadSkinDetail = async () => {
      state.currentSkin.poses = [{pose_id:"a",title:"待机",step2_locked:true},
        {pose_id:"b",title:"起跳",step1_prompt:"保留原文"}];
    };
    state.currentSkin = {skin_id:"demo",poses:[],genes:{appearance:"蓝鲸",anatomy:"尾巴",props:"帽子"}};
    prompts.bindPrompts();
    prompts
  `, {document, send:async (url,options)=>{
    const body = options.body && JSON.parse(options.body);
    calls.push({url,body});
    return body;
  }});
  await page.saveGenes(false);
  assert.equal(calls.length,1);
  assert.equal(Object.keys(calls[0].body).length,4);
  await page.saveGenes(true);
  assert.deepEqual(calls.slice(1).map(c=>c.url),["genes","templates/minimal","prompts"].map(k=>"/api/skins/demo/"+k));
  const patch = calls.at(-1).body;
  assert.match(patch.a.step1_prompt,/蓝鲸.*帽子/);
  assert(!("step2_prompt" in patch.a));
  assert(!("step1_prompt" in patch.b));
  assert.match(patch.b.step2_prompt,/尾巴/);
}

checkFastPreview().then(checkTranscode).then(checkPublish).then(checkGenes).then(checkDraftsAndEvents).then(checkComposition).then(checkStartup).then(()=>console.log("workbench OK"))
  .catch(err => {console.error(err); process.exitCode = 1;});
