const stickerPanel = (() => {
  const presets = {
    gif: [[240, 300], "目标 ≤ 1 MiB，超限时自动降低帧率或色数。GIF 仅支持二值透明。"],
    webm: [[512], "VP9 透明、无音轨，取前 3 秒，最高 20 fps。目标 ≤ 256 KiB。"],
    webp: [[360, 512], "透明循环动图。适合 QQ、Discord 和展示分享。"],
  };
  const el = key => $("sticker" + key);
  const panel = () => $("stickers");
  let sid, rows, active, max, timer, revision = 0, running = false, packing = false;
  let preview, pending;

  function status(message, error = false) {
    el("Status").textContent = message;
    el("Status").classList.toggle("error", error);
  }

  function reset() {
    ++revision;
    clearTimeout(timer);
    pending = null;
    el("Viewer").replaceChildren();
    if (preview) URL.revokeObjectURL(preview.url);
    preview = null;
    el("Single").disabled = true;
    el("Report").replaceChildren();
    el("Metrics").textContent = "";
  }

  function preset() {
    const format = el("Format").value;
    const [sizes, hint] = presets[format];
    el("Size").replaceChildren(...sizes.map(n => new Option(n+" × "+n, n)));
    el("Size").disabled = sizes.length === 1;
    el("Bg").hidden = format !== "gif";
    el("Hint").textContent = hint;
  }

  const selected = () => rows.filter(r => r.box.checked).map(r => r.id);
  function count() {
    const n = selected().length;
    el("Count").textContent = "已选 "+n+" / "+rows.length;
    el("Batch").textContent = n > max ? "最多 "+max+" 个" : "打包 ZIP · "+n;
    el("Batch").disabled = packing || running || !preview || n < 2 || n > max;
  }

  function describe(info) {
    const limit = info.limit === 1048576 ? "1 MiB" : "256 KiB";
    return [info.size+" × "+info.size, info.seconds+" 秒", (info.bytes/1024).toFixed(1)+" KiB",
      info.limit ? (info.ok ? "达标 ≤ " : "超限 > ")+limit : "无体积目标",
      info.trimmed && "已截短", info.reduced && "已压缩至 "+info.fps+" fps"].filter(Boolean).join(" · ");
  }

  async function encode(poses) {
    const format = el("Format").value;
    const body = {poses, format, size:Number(el("Size").value), tight:el("Tight").checked,
      white:format === "gif" && el("Color").value === "white"};
    const response = await fetch("/api/skins/"+sid+"/stickers", {
      method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)
    });
    if (!response.ok) throw Error((await response.json()).detail || "生成失败");
    const report = JSON.parse(response.headers.get("X-Sticker-Report"));
    const name = sid+"-"+(poses.length === 1 ? poses[0]+"."+format : format+".zip");
    return {name, report, format, blob:await response.blob()};
  }

  // Keep only the latest pending change. Aborting fetch would leave FFmpeg running.
  async function pump() {
    if (running || !pending) return;
    const token = pending;
    pending = null;
    running = true;
    try {
      const file = await encode([active.id]);
      if (token !== revision) return;
      const [info] = file.report;
      preview = {url:URL.createObjectURL(file.blob), name:file.name};
      const media = document.createElement(file.format === "webm" ? "video" : "img");
      media.muted = media.autoplay = media.loop = media.playsInline = true;
      media.src = preview.url;
      media.setAttribute("aria-label", active.title);
      el("Viewer").replaceChildren(media);
      el("Metrics").textContent = active.title+" · "+describe(info);
      el("Metrics").classList.toggle("error", !info.ok);
      el("Single").disabled = false;
      status("点动作名预览，勾选多个可打包。");
    } catch (error) {
      if (token === revision) status(error.message, true);
    } finally {
      running = false;
      count();
      pump();
    }
  }

  function refresh() {
    reset();
    count();
    for (const row of rows) row.button.setAttribute("aria-pressed", String(active === row));
    status("正在生成 "+active.title+"…");
    timer = setTimeout(() => { pending = revision; pump(); }, 240);
  }

  function makeRow(item) {
    const line = document.createElement("div");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.setAttribute("aria-label", "选择 "+item.title);
    box.onchange = count;
    const button = document.createElement("button");
    button.textContent = item.title;
    const meta = document.createElement("small");
    meta.textContent = item.id+" · "+(item.published ? "已发布" : "工作区");
    button.appendChild(meta);
    const row = {...item, box, button};
    button.onclick = () => { active = row; refresh(); };
    line.append(box, button);
    el("List").appendChild(line);
    return row;
  }

  async function open(event) {
    if (event?.isComposing || panel().open) return;
    if (packing) return toast("上次打包仍在进行，请稍后重试");
    sid = state.currentSkin?.skin_id;
    if (!sid) return toast("请先选择角色");
    reset();
    const token = revision;
    rows = [];
    el("List").replaceChildren();
    el("Title").textContent = "导出表情包 · "+state.currentSkin.name;
    el("Fields").disabled = true;
    status("读取透明动作…");
    count();
    panel().showModal();
    try {
      const data = await api("/api/skins/"+sid+"/stickers");
      if (token !== revision) return;
      if (!data.items.length) return status("还没有透明动作，请先转码或导入已发布角色。");
      max = data.max;
      rows = data.items.map(makeRow);
      active = rows.find(r => r.id === state.currentPoseId) || rows[0];
      active.box.checked = true;
      el("Fields").disabled = false;
      refresh();
    } catch (error) {
      if (token === revision) status(error.message, true);
    }
  }

  function download(file) {
    const a = document.createElement("a");
    a.download = file.name;
    a.href = file.url;
    a.click();
  }

  async function pack() {
    const ids = selected();
    const token = revision;
    packing = el("Fields").disabled = true;
    count();
    el("Report").replaceChildren();
    status("正在打包 "+ids.length+" 个动作，关闭后仍会下载。");
    try {
      const file = await encode(ids);
      const url = URL.createObjectURL(file.blob);
      download({name:file.name, url});
      setTimeout(() => URL.revokeObjectURL(url), 30000);
      const over = file.report.filter(item => !item.ok).length;
      if (token !== revision) return toast(file.name+" 已打包，"+over+" 个超限。");
      file.report.forEach((info, i) => {
        const line = document.createElement("div");
        line.textContent = ids[i]+" · "+describe(info);
        line.classList.toggle("error", !info.ok);
        el("Report").appendChild(line);
      });
      status("已打包 "+ids.length+" 个，"+over+" 个超限。", over > 0);
    } catch (error) {
      if (token === revision) status(error.message, true);
      else toast(error.message);
    } finally {
      packing = el("Fields").disabled = false;
      count();
    }
  }

  function bind() {
    preset();
    $("openStickers").onclick = $("stageStickers").onclick = open;
    el("Close").onclick = () => panel().close();
    panel().onclose = reset;
    el("All").onclick = () => { rows.forEach(r => r.box.checked = true); count(); };
    el("Invert").onclick = () => { rows.forEach(r => r.box.checked = !r.box.checked); count(); };
    el("Format").onchange = () => { preset(); refresh(); };
    el("Size").onchange = el("Color").onchange = el("Tight").onchange = refresh;
    el("Single").onclick = () => download(preview);
    el("Batch").onclick = pack;
  }
  return {bind};
})();
