const preflight = (() => {
  let revision = 0;
  function close() {
    revision++;
    $("preflight").classList.add("hidden");
    $("pfMargin").oninput = $("pfColor").oninput = $("pfSave").onclick = null;
  }

  function png(canvas) {
    return new Promise((resolve,reject) => canvas.toBlob(
      blob => blob ? resolve(blob) : reject(Error("PNG 编码失败")), "image/png"));
  }

  async function copy(img) {
    try {
      if (!window.isSecureContext || !navigator.clipboard?.write || !window.ClipboardItem) throw Error();
      const canvas = document.createElement("canvas");
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      canvas.getContext("2d").drawImage(img,0,0);
      await navigator.clipboard.write([new ClipboardItem({"image/png":png(canvas)})]);
      toast("已复制 PNG，可在 Flow 粘贴","ok");
    } catch {
      toast("无法写入图片，请复制路径或点 📂 定位后拖入","err");
    }
  }

  const W = 1920, H = 1080;
  function geometry({width,height,box,anchor}, margin) {
    const left = anchor === "left_edge", right = anchor === "right_edge", bottom = anchor === "bottom_edge";
    const x = left ? 0 : W*margin, y = H*margin;
    const w = W-x-(right ? 0 : W*margin), h = H-y-(bottom ? 0 : H*margin);
    const fit = Math.min(W/width,H/height);
    const ox = (W-width*fit)/2, oy = (H-height*fit)/2;
    const [a,b,c,d] = box;
    const scale = Math.min(w/(c-a),h/(d-b));
    const dw = (c-a)*scale, dh = (d-b)*scale;
    const risks = [];
    if (!left && a < width*margin) risks.push("左");
    if (!right && width-c < width*margin) risks.push("右");
    if (b < height*margin) risks.push("上");
    if (!bottom && height-d < height*margin) risks.push("下");
    return {
      risks, safe:[x,y,w,h], source:[ox,oy,width*fit,height*fit],
      subject:[ox+a*fit,oy+b*fit,(c-a)*fit,(d-b)*fit],
      dest:[left ? 0 : right ? W-dw : (W-dw)/2,bottom ? H-dh : (H-dh)/2,dw,dh]
    };
  }

  function draw(data, img, cut) {
    const margin = Number($("pfMargin").value);
    $("pfPercent").textContent = margin+"%";
    const {risks,safe,source,subject,dest} = geometry(data,margin/100);
    const svg = $("pfOverlay");
    svg.replaceChildren();
    function shape(type, [x,y,width,height], attrs) {
      const node = document.createElementNS("http://www.w3.org/2000/svg",type);
      for (const [k,v] of Object.entries({x,y,width,height,...attrs})) node.setAttribute(k,v);
      svg.appendChild(node);
    }
    shape("image",source,{href:img.url});
    const [x,y,w,h] = safe;
    for (const rect of [[0,0,W,y],[0,y,x,h],[x+w,y,W-x-w,h],[0,y+h,W,H-y-h]]) {
      shape("rect",rect,{fill:"red",opacity:0.32});
    }
    shape("rect",safe,{fill:"none",stroke:"white","stroke-width":6,"stroke-dasharray":"18 12"});
    shape("rect",subject,{fill:"none",stroke:"#397bff","stroke-width":7});
    const ctx = $("pfCanvas").getContext("2d");
    ctx.fillStyle = $("pfColor").value;
    ctx.fillRect(0,0,W,H);
    ctx.drawImage(cut,...dest);
    $("pfRisk").textContent = [
      Math.abs(data.width/data.height-16/9) > .01 && "原图非 16:9",
      risks.length ? risks.join("、")+"侧留白不足，截断内容无法补回" : "留白通过",
      "幕布 "+data.color, data.noise > .02 && "边缘有杂色或遮挡"
    ].filter(Boolean).join(" · ");
  }

  async function open(img) {
    close();
    const ticket = revision, pose = getCurrentPose(), sid = state.currentSkin.skin_id;
    const url = `/api/skins/${sid}/poses/${pose.pose_id}`;
    try {
      if (!await editor.flush() || ticket !== revision) return;
      const data = await api(url+"/preflight?filename="+encodeURIComponent(img.filename));
      const cut = new Image();
      cut.src = data.cut;
      await cut.decode();
      if (ticket !== revision) return;
      $("pfName").textContent = img.filename+" · 原图安全框 / 重铺预览";
      $("pfMargin").oninput = $("pfColor").oninput = () => draw(data,img,cut);
      $("pfClose").onclick = close;
      $("pfSave").onclick = async () => {
        $("pfSave").disabled = true;
        try {
          const body = new FormData();
          body.append("image",await png($("pfCanvas")),"candidate.png");
          const response = await fetch(url+"/candidate",{method:"POST",body});
          const result = await response.json();
          if (!response.ok) throw Error(result.detail);
          toast("已另存 "+result.filename,"ok");
          await refreshMedia(sid,pose.pose_id);
        } catch (err) { toast(err.message,"err"); }
        finally { $("pfSave").disabled = false; }
      };
      draw(data,img,cut);
      $("preflight").classList.remove("hidden");
      $("preflight").scrollIntoView({block:"nearest"});
    } catch (err) { toast("预检失败 · "+err.message,"err"); }
  }
  return {open, close, copy, geometry};
})();
