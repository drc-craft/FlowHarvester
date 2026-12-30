const timeline = (() => {
  const raw = () => $("sourceVideo");
  let url, fps, start, end, tick, version = 0;
  const clamp = (value,low,high) => Math.min(high,Math.max(low,value));
  function interval(total,from,to,handle) {
    const gap = Math.min(.1,total);
    if (handle === "cutIn") from = Math.min(from,to-gap);
    from = clamp(from,0,Math.min(120,total-gap));
    to = clamp(to,Math.max(from+gap,total-120),total);
    return {start:from,end:to,trim_end:Number((total-to).toFixed(3))};
  }
  function position() {
    $("position").textContent = raw().currentTime.toFixed(3)+"s"+(fps ? "" : " · 估算帧率");
  }
  function refresh(pose,params) {
    const total = raw().duration;
    const ready = Boolean(url && Number.isFinite(total) && total>0 && raw().readyState);
    for (const id of ["cutIn","cutOut","prevFrame","nextFrame","playSelection"]) $(id).disabled = !ready;
    const build = pose.assets?.processed?.build;
    const output = build?.frames_output && build.params?.fps
      ? (build.frames_output/build.params.fps).toFixed(3)+"s" : "未知";
    const info = $("durationInfo");
    const installed = " · 已安装自动修剪/寻缝输出 "+output;
    if (!ready) {
      info.textContent = (url ? "等待原视频" : "未选片或源视频缺失")+installed;
      $("position").textContent = "";
      return;
    }
    start = params.trim_start;
    end = total-params.trim_end;
    const valid = end-start >= Math.min(total,.1)-.00001;
    for (const [id,t] of [["cutIn",start],["cutOut",end]]) {
      $(id).max = total;
      $(id).value = t;
    }
    const track = $("cutIn").parentElement.style;
    track.setProperty("--from",100*start/total+"%");
    track.setProperty("--to",100*end/total+"%");
    info.textContent = valid ? "保留 ["+start.toFixed(3)+", "+end.toFixed(3)+"] · 手动保留 "+
      (end-start).toFixed(3)+"s"+installed : "裁切区间无效，请调整"+installed;
    if (!valid) raw().pause();
    for (const id of ["prevFrame","nextFrame","playSelection"]) $(id).disabled = !valid;
    if (valid && (raw().currentTime < start || raw().currentTime > end)) raw().currentTime = start;
    position();
  }
  function sync(pose,params) {
    const next = pose.assets?.videos?.find(v => v.filename === pose.selected_video)?.url;
    const video = raw();
    if (next !== url) {
      const ticket = ++version;
      video.pause();
      video.removeAttribute("src");
      fps = null;
      url = next;
      if (url) {
        video.src = url;
        const sid = state.currentSkin.skin_id;
        api("/api/skins/"+sid+"/poses/"+pose.pose_id+"/source-fps?video="+encodeURIComponent(pose.selected_video))
          .then(data => { if (ticket === version) fps = data.fps; }).catch(()=>{});
      }
      video.load();
    }
    refresh(pose,params);
  }
  function bind() {
    const video = raw();
    const handles = $("cutIn").parentElement;
    if (handles) handles.onpointermove = e => {
      if (e.buttons || !video.duration) return;
      const box = handles.getBoundingClientRect();
      const t = video.duration*(e.clientX-box.left)/box.width;
      const first = t < (start+end)/2;
      $("cutIn").style.zIndex = first ? 2 : 1;
      $("cutOut").style.zIndex = first ? 1 : 2;
    };
    const step = () => 1/(fps || Number($("pFps").value) || 24);
    video.onloadedmetadata = () => {
      const pose = getCurrentPose();
      if (!pose || !url) return;
      refresh(pose,chroma.collectChromaParams());
      if (end>start) video.currentTime = start;
    };
    video.onerror = () => { $("durationInfo").textContent = "原片无法播放，请检查文件或浏览器格式支持"; };
    video.ontimeupdate = position;
    video.onseeked = () => {
      if (url && video.paused) placement.seek(video.currentTime);
    };
    video.title = "双击放大查看原片";
    video.ondblclick = () => video.requestFullscreen?.();
    for (const id of ["cutIn","cutOut"]) $(id).oninput = () => {
      const total = video.duration;
      const range = interval(total,+$("cutIn").value,+$("cutOut").value,id);
      $("pTrimStart").value = range.start.toFixed(3);
      $("pTrimEnd").value = range.trim_end;
      chroma.rememberParams();
      video.currentTime = id === "cutIn" ? start : Math.max(start,end-step());
      placement.seek(video.currentTime);
    };
    for (const [id,sign] of [["prevFrame",-1],["nextFrame",1]]) $(id).onclick = () => {
      video.pause();
      video.currentTime = clamp(video.currentTime+sign*step(),start,Math.max(start,end-step()));
      placement.seek(video.currentTime);
    };
    function play() {
      if (video.currentTime < start || video.currentTime >= end) video.currentTime = start;
      video.play().catch(()=>toast("无法播放原视频","err"));
    }
    $("playSelection").onclick = () => video.paused ? play() : video.pause();
    function loop() {
      if (video.paused) return;
      if (video.currentTime >= end || video.currentTime < start) video.currentTime = start;
      tick = requestAnimationFrame(loop);
    }
    video.onplay = () => {
      $("playSelection").textContent = "暂停";
      cancelAnimationFrame(tick);
      loop();
    };
    video.onpause = () => {
      if (url && video.readyState) placement.seek(video.currentTime);
      cancelAnimationFrame(tick);
      $("playSelection").textContent = "循环";
    };
    video.onended = () => {
      if (url && $("studio").dataset.activeView === "stage") {
        video.currentTime = start;
        play();
      }
    };
  }
  return {bind,sync,interval};
})();
