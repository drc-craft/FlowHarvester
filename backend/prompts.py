import json
from pathlib import Path

from .models import PoseTask


def supplement(skin, package):
    if package == "blank":
        return
    rows = json.loads((Path(__file__).parents[1] / "presets/l1_slots.json").read_text("utf8"))
    ids = {p.pose_id for p in skin.poses}
    bound = {slot for p in skin.poses for slot in p.slots}
    for row in rows:
        if not row.pop("minimal") and package == "minimal":
            continue
        if row["pose_id"] in ids or bound.intersection(row["slots"]):
            continue
        skin.poses.append(PoseTask(**row, layout_mode="anchor", tags=["L1"]))
