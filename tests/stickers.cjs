const assert = require("node:assert/strict");

module.exports = async function checkStickers(nodes, context) {
  nodes.stickers.showModal = () => nodes.stickers.open = true;
  nodes.stickers.close = () => { nodes.stickers.open = false; nodes.stickers.onclose(); };
  nodes.stickerSize.value = "240";
  nodes.stickerTight.checked = true;
  const originalFetch = context.fetch;
  const originalTimer = context.setTimeout;
  const requests = [], revoked = [], downloads = [];
  const create = context.document.createElement;
  context.document.createElement = tag => tag === "a"
    ? {click() { downloads.push(this.download); }} : create(tag);
  let render;
  context.setTimeout = (fn, ms) => { if (ms === 240) render = fn; };
  context.URL = {createObjectURL: () => "blob:demo", revokeObjectURL: url => revoked.push(url)};
  context.fetch = async (url,opts) => {
    assert.equal(url, "/api/skins/demo/stickers");
    if (!opts.method) return {ok:true,json:async()=>({max:24,items:[
      {id:"idle",title:"Idle"},{id:"wave",title:"Wave",published:true}]})};
    const body = JSON.parse(opts.body);
    requests.push(body);
    const report = body.poses.map(() => ({size:240,seconds:1,bytes:2048,ok:true}));
    return {ok:true,headers:{get:()=>JSON.stringify(report)},blob:async()=>({})};
  };
  await nodes.stageStickers.onclick({isComposing:true});
  assert(!nodes.stickers.open);
  await nodes.openStickers.onclick();
  assert(nodes.stickers.open);
  render();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(requests,[{format:"gif",size:240,tight:true,white:false,poses:["idle"]}]);
  assert.match(nodes.stickerMetrics.textContent,/2.0 KiB/);
  assert(!nodes.stickerSingle.disabled);
  nodes.stickerAll.onclick();
  assert(!nodes.stickerBatch.disabled);
  nodes.stickerSingle.onclick();
  await nodes.stickerBatch.onclick();
  assert.deepEqual(downloads, ["demo-idle.gif","demo-gif.zip"]);
  assert.deepEqual(requests[1].poses, ["idle","wave"]);
  assert.equal(nodes.stickerReport.children.length, 2);
  nodes.stickerInvert.onclick();
  assert(nodes.stickerBatch.disabled);
  nodes.stickerFormat.value = "webm";
  nodes.stickerFormat.onchange();
  assert(nodes.stickerBg.hidden && nodes.stickerSize.disabled && nodes.stickerSingle.disabled);
  assert.deepEqual(revoked,["blob:demo"]);
  nodes.stickerClose.onclick();
  context.setTimeout = originalTimer;
  context.document.createElement = create;
  context.fetch = originalFetch;
};
