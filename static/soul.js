const soulEditor = (() => {
  const events = {
    startup_greeting:"启动问候", touch_head:"摸头", poke_body:"戳身体", touch_angry:"生气",
    touch_soothe:"安抚", life_morning:"早安", life_afternoon:"午安", life_evening:"傍晚",
    life_back:"回到桌前", life_rest:"休息", life_late:"深夜"
  };
  const traits = {
    idle_wait_seconds:"闲置多久开始活动（秒）", poke_window_seconds:"连续戳的计时窗口（秒）",
    warn_hits:"戳几次会警告", angry_hits:"戳几次会生气", grudge_minutes:"记仇多久（分钟）",
    roam_cooldown_minutes:"漫游间隔（分钟）", ai_interval_minutes:"主动聊天间隔（分钟）",
    head_pat_comfort:"摸头能安抚", allow_roam:"允许漫游", ide_do_not_disturb:"写代码时勿扰",
    ai_proactive:"主动找我聊天", stay_quiet:"保持安静", mute_audio:"静音",
    greeting_enabled:"主动问候", break_reminders:"提醒休息", daily_rhythm:"跟随作息",
    presence_enabled:"感知离开与返回", late_night_sleep:"深夜入睡"
  };
  let sid, snapshot, value, changed, composing, busy, candidate;
  const panel = () => $("soulPanel");
  const url = () => "/api/skins/" + sid + "/soul";
  function status(message, error=false) {
    $("soulStatus").textContent = message;
    $("soulStatus").classList.toggle("error",error);
  }
  function invalidate() {
    candidate = null;
    $("soulAccept").classList.add("hidden");
    $("soulDiff").textContent = "";
  }
  function field(group, label, initial, update, type="text") {
    const wrap = document.createElement("label");
    const input = document.createElement(type === "area" ? "textarea" : "input");
    if (type !== "area") input.type = type;
    if (type === "checkbox") input.checked = initial;
    else input.value = initial ?? "";
    if (type === "number") input.step = "any";
    input.oninput = e => {
      if (!e.isComposing && !composing)
        update(type === "checkbox" ? input.checked : type === "number" ? input.valueAsNumber : input.value);
    };
    input.addEventListener("compositionend", () => update(input.value));
    wrap.append(label,input);
    $(group).append(wrap);
  }
  function render() {
    const {life,voice,dialogues} = value;
    const presets = {...snapshot.presets,...life.presets};
    const p = life.presets[life.active_preset];
    $("soulPreset").replaceChildren(...Object.entries(presets).map(([id,item]) =>
      new Option(item.name+" · "+id,id,false,id === life.active_preset)));
    for (const id of ["soulBasics","soulTraits","soulLines"]) $(id).replaceChildren();
    field("soulBasics","性格名称",p.name,v=>p.name=v);
    field("soulBasics","人设与说话方式",p.persona_prompt,v=>p.persona_prompt=v,"area");
    field("soulBasics","音色 URI（留空使用默认）",voice.ttsVoiceUri,v=>voice.ttsVoiceUri=v);
    field("soulBasics","语速（0.5～2）",voice.ttsSpeed,v=>voice.ttsSpeed=v,"number");
    for (const [key,label] of Object.entries(traits)) {
      const initial = p[key] ?? (key !== "late_night_sleep");
      field("soulTraits",label,initial,v=>p[key]=v,typeof initial === "boolean" ? "checkbox" : "number");
    }
    const examples = Array.from({length:10},(_,i)=>({...p.example_dialogues?.[i]}));
    for (const [i,row] of examples.entries()) {
      for (const [key,title] of [["user","我说"],["assistant","角色回应"]]) {
        field("soulTraits","示例 "+(i+1)+" · "+title,row[key],v=>{
          row[key] = v;
          p.example_dialogues = examples.filter(pair=>pair.user || pair.assistant);
        });
      }
    }
    for (const [key,label] of Object.entries({head:"摸头",belly:"肚子",tail:"尾巴",special:"特殊区域",
        poke:"轻戳",warn:"警告",angry:"生气",grudge:"记仇",comfort:"安抚"})) {
      field("soulLines","当前性格覆盖 · "+label,p.touch_lines?.[key],v=>{
        if (v) (p.touch_lines ??= {})[key] = v;
        else if (p.touch_lines) delete p.touch_lines[key];
      });
    }
    for (const key of snapshot.events)
      field("soulLines","通用 · "+events[key],(dialogues[key] || []).join("\n"),
        v=>dialogues[key]=v.split("\n").filter(s=>s.trim()),"area");
    const {intents,reactions,lorebook,routines,codex} = life;
    $("soulRules").value = JSON.stringify({intents,reactions,lorebook,routines,codex},null,2);
    invalidate();
  }
  function rules() {
    const data = JSON.parse($("soulRules").value);
    const keys = Object.keys(data ?? {}).filter(k=>k !== "codex");
    if (keys.sort().join() !== "intents,lorebook,reactions,routines")
      throw Error("高级设置需要 intents、reactions、lorebook 和 routines，可选 codex");
    if ("codex" in data && !Array.isArray(data.codex)) throw Error("codex 须为数组");
    if (!("codex" in data)) delete value.life.codex;
    Object.assign(value.life,data);
  }
  async function run(action) {
    if (composing || busy) return;
    busy = true;
    $("soulFields").disabled = $("soulSave").disabled = true;
    try { await action(); }
    catch (err) {
      if (panel().open) status(err.message,true);
      else toast(err.message,"err");
    } finally {
      busy = false;
      $("soulFields").disabled = $("soulSave").disabled = false;
    }
  }
  async function open() {
    if (!await editor.flush() || !state.currentSkin) return;
    sid = state.currentSkin.skin_id;
    snapshot = await api(url());
    if (sid !== state.currentSkin?.skin_id) return;
    value = snapshot.value;
    $("soulTitle").textContent = "灵魂与台词 · "+sid;
    $("soulHint").textContent = snapshot.draft
      ? "保存到本地草稿。首次请发布下方意图引用的动作，灵魂与台词会一起发布。"
      : "保存会同步更新桌宠目录的 life.json、dialogues.json 和皮肤语音。";
    $("soulPoses").textContent = "可引用动作 · "+snapshot.poses.join("、");
    $("soulIdea").value = $("soulPaste").value = "";
    for (const el of panel().querySelectorAll("details")) el.open = false;
    changed = composing = false;
    render();
    status(snapshot.draft ? "首次发布动作 · "+Object.values(value.life.intents)[0].pose_ids[0] : "修改后请保存");
    panel().showModal();
    panel().scrollTop = 0;
  }
  function close() {
    if (busy || composing || (changed && !confirm("放弃尚未保存的灵魂与台词草稿？"))) return;
    changed = false;
    panel().close();
  }
  async function save() {
    rules();
    const result = await api(url(),{method:"PUT",body:JSON.stringify({revision:snapshot.revision,value})});
    changed = false;
    panel().close();
    if (!result.draft) editor.changed(null);
    toast(result.draft ? "已保存本地灵魂草稿" : "灵魂、台词和语音已同步","ok");
  }
  async function suggest(pasted) {
    rules();
    invalidate();
    status("正在准备候选…");
    const result = await api(url()+"/suggest",{method:"POST",body:JSON.stringify({
      value,idea:$("soulIdea").value,pasted:pasted ? $("soulPaste").value : undefined
    })});
    if (result.instruction) {
      $("soulDiff").textContent = result.instruction;
      await prompts.copyText(result.instruction);
      return status("提示词已复制，粘贴模型返回的 JSON 后预览");
    }
    const changes = [];
    function compare(label,a,b) {
      if (JSON.stringify(a) !== JSON.stringify(b))
        changes.push(label+"\n− "+JSON.stringify(a ?? "空")+"\n+ "+JSON.stringify(b));
    }
    const key = value.life.active_preset;
    for (const k of ["persona_prompt","example_dialogues"])
      compare(k,value.life.presets[key][k],result.value.life.presets[key][k]);
    for (const k of snapshot.events) compare(events[k],value.dialogues[k],result.value.dialogues[k]);
    $("soulDiff").textContent = changes.join("\n\n");
    candidate = result.value;
    $("soulAccept").classList.toggle("hidden",!changes.length);
    status(changes.length ? "采用后仍需校验并保存" : "候选没有变化");
  }
  async function download() {
    if (!await editor.flush() || !state.currentSkin) return;
    const id = state.currentSkin.skin_id;
    const resp = await fetch("/api/skins/"+id+"/mochipack",{cache:"no-store"});
    if (!resp.ok) throw Error((await resp.json()).detail);
    const link = document.createElement("a");
    link.href = URL.createObjectURL(await resp.blob());
    link.download = id+".mochipack";
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),60000);
  }
  async function upload() {
    const file = $("packFile").files[0];
    $("packFile").value = "";
    if (!file || !await editor.flush()) return;
    if (file.size > 264*1024*1024) throw Error("角色包超过 264 MiB");
    const body = new FormData();
    body.append("file",file);
    const result = await api("/api/mochipack",{method:"POST",body});
    await workspace.loadSkins(result.skin_id);
    toast((result.renamed ? "同名角色已另存为 " : "已导入 ")+result.skin_id,"ok");
  }
  function bind() {
    $("packImport").onclick = ()=>$("packFile").click();
    $("packFile").onchange = ()=>run(upload);
    $("packExport").onclick = ()=>run(download);
    $("editSoul").onclick = ()=>run(open);
    panel().oncancel = e=>{ e.preventDefault(); close(); };
    $("soulClose").onclick = close;
    panel().addEventListener("compositionstart",()=>composing=true);
    panel().addEventListener("compositionend",()=>{
      composing = false;
      changed = true;
      invalidate();
    });
    panel().oninput = ()=>{ changed=true; invalidate(); status("草稿未保存"); };
    $("soulPreset").onchange = e=>{
      const life = value.life;
      try {
        rules();
        life.active_preset = e.target.value;
        life.presets[life.active_preset] ??= structuredClone(snapshot.presets[life.active_preset]);
        changed = true;
        render();
      } catch (err) { e.target.value = life.active_preset; status(err.message,true); }
    };
    $("soulSave").onclick = ()=>run(save);
    $("soulGenerate").onclick = ()=>run(()=>suggest(false));
    $("soulImport").onclick = ()=>run(()=>suggest(true));
    $("soulAccept").onclick = ()=>{
      if (!candidate || composing || busy) return;
      value = candidate;
      changed = true;
      render();
      status("已采用候选，请校验并保存");
    };
  }
  return {bind,dirty:()=>Boolean(changed)};
})();
