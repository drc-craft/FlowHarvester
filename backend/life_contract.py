"""Offline life v1 checks. No workspace lookup, runtime integration or writes."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.validators import extend

SCHEMA = json.loads((Path(__file__).resolve().parents[1] / "docs/life.schema.json").read_text("utf8"))
Draft202012Validator.check_schema(SCHEMA)
# Rust u16/u8 reject JSON floating-point tokens, including 1.0.
LifeValidator = extend(Draft202012Validator, type_checker=Draft202012Validator.TYPE_CHECKER.redefine(
    "integer", lambda _, value: type(value) is int))
VALIDATOR = LifeValidator(SCHEMA)


def validate_life(doc: dict, pose_ids) -> None:
    """Raise ValidationError for schema violations, ValueError for semantic conflicts."""
    VALIDATOR.validate(doc)
    if doc["active_preset"] not in doc["presets"]:
        raise ValueError("active_preset 未定义")
    for key, p in doc["presets"].items():
        if p["angry_hits"] <= p["warn_hits"]:
            raise ValueError(f"{key}: angry_hits 必须大于 warn_hits")
        if p["stay_quiet"] and p["ai_proactive"]:
            raise ValueError(f"{key}: stay_quiet 与 ai_proactive 不能同时开启")

    available = set(pose_ids)
    intents = doc["intents"]
    for key, spec in intents.items():
        missing = set(spec["pose_ids"]) - available
        if missing:
            raise ValueError(f"{key}: 未声明的 pose_id {sorted(missing)}")

    def check(action, location):
        intent = action["intent"]
        if intent not in intents:
            raise ValueError(f"{location}: 未定义的 intent {intent}")
        if "pose_id" in action and action["pose_id"] not in intents[intent]["pose_ids"]:
            raise ValueError(f"{location}: pose_id 不属于 {intent}")

    for event, action in doc["reactions"].items():
        check(action, f"reactions.{event}")
    for section in ("lorebook", "codex"):
        for i, entry in enumerate(doc.get(section, [])):
            if "suggest" in entry:
                check(entry["suggest"], f"{section}[{i}].suggest")
    names = set()
    for i, routine in enumerate(doc["routines"]):
        name = routine["name"].strip()
        if name in names:
            raise ValueError(f"routines[{i}]: 微剧本名称重复")
        names.add(name)
        if sum(step["duration_seconds"] for step in routine["steps"]) > 60 * routine["cooldown_minutes"]:
            raise ValueError(f"routines[{i}]: 演出时长超过冷却")
        for j, step in enumerate(routine["steps"]):
            check(step["action"], f"routines[{i}].steps[{j}]")
