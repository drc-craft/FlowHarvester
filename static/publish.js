// Batch preflight collects warnings. Single-pose publish remains one independent request.
function bindPublishButton() {
  $("publishAll").onclick = async () => {
    const skin = state.currentSkin;
    if (!skin || !await editor.flush() || skin !== state.currentSkin) return;
    const url = "/api/skins/"+skin.skin_id+"/publish-all";
    $("publishAll").disabled = true;
    try {
      const plan = await api(url+"?check_only=true",{method:"POST"});
      if (skin !== state.currentSkin) return toast("角色已更新，请重新核对");
      const notes = [];
      for (const pose of skin.poses) {
        const id = pose.pose_id;
        if (Object.hasOwn(plan.skipped,id)) continue;
        const reasons = [plan.warnings[id],draftFor(pose).zone_draft && "未保存热区",
          alignment.changed(pose) && "待重编"].filter(Boolean);
        if (reasons.length) notes.push(pose.title+" ("+id+") · "+reasons.join("，"));
      }
      if (notes.length && !confirm("以下动作需复核。仅发布已安装成片和已保存热区，继续？\n"+notes.join("\n"))) return;
      const result = await api(url+"?confirmed="+Boolean(notes.length),{method:"POST"});
      if (result.needs_confirmation) return toast("发布前参数有变化，请重新核对","err");
      const skipped = Object.entries(result.skipped).map(([pid,note])=>pid+" · "+note);
      alert("已发布 "+result.published.length+" 项，跳过 "+skipped.length+" 项\n"+skipped.join("\n"));
      if (skin.skin_id === state.currentSkin?.skin_id) editor.changed("batch");
    } catch (err) { toast(err.message,"err"); }
    finally { $("publishAll").disabled = false; }
  };
  // 发布只读取当前完成的媒体，不动预览、参数面板或转码按钮。
  $("btnPublish").onclick = async event => {
    event.preventDefault();
    event.stopImmediatePropagation();
    if ($("btnPublish").disabled) return;
    const pose = getCurrentPose();
    if (!pose) return;
    if (draftFor(pose).zone_draft) return toast("请先保存动作热区草稿","err");
    const { webm, hitmask } = pose.assets?.processed || {};
    if (!(webm?.size_bytes > 0 && hitmask?.size_bytes > 0)) {
      toast("缺少有效的 WebM 或 HitMask，请先生成或重试同步产物", "err");
      return;
    }
    const btn = $("btnPublish");
    const title = btn.textContent;
    const sid = state.currentSkin.skin_id;
    btn.disabled = $("gachaPublish").disabled = true;
    btn.textContent = "正在同步现有产物…";
    try {
      const { published, revision, manifest } = await api(`/api/skins/${sid}/poses/${pose.pose_id}/publish`, {
        method: "POST", body: "{}",
      });
      editor.clear(sid, pose.pose_id);
      const current = state.currentSkin;
      if (current.skin_id === sid) {
        const item = current.poses.find(p => p.pose_id === pose.pose_id);
        if (item) {
          item.published = true;
          item.published_at = published.published_at;
          current.manifest = manifest;
          current.revision = revision;
          current.defaultPose = manifest.defaultPose;
          workspace.renderPoseList();
          if (getCurrentPose() === item) {
            $("posePublishedBadge").classList.remove("hidden");
            $("publishInfo").textContent = `上次发布：${published.published_at} → ${published.skin_dir}`;
            $("btnDeletePose").textContent = "清除本地任务";
            editor.published(item);
          }
        }
      }
      toast(`发布成功！已更新 ${published.manifest_path}`, "ok");
    } catch (err) {
      if (err.status === 409) editor.blocked(sid, pose.pose_id, "publish", err.message);
      else toast(err.message, "err");
    } finally {
      btn.disabled = $("gachaPublish").disabled = false;
      btn.textContent = title;
    }
  };
}
