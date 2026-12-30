import copy
import json
import unittest
from pathlib import Path

from jsonschema import ValidationError

from backend.life_contract import VALIDATOR, validate_life

ROOT = Path(__file__).resolve().parents[1]


class LifeContractTests(unittest.TestCase):
    def setUp(self):
        self.doc = json.loads((ROOT / "docs/life.example.json").read_text("utf8"))
        slots = json.loads((ROOT / "presets/l1_slots.json").read_text("utf8"))
        self.ids = {p["pose_id"] for p in slots}

    def test_example_and_all_official_presets(self):
        VALIDATOR.validate(self.doc)
        self.assertEqual(set(self.doc["presets"]), {"classic", "aloof", "focus", "relaxed"})
        for key in self.doc["presets"]:
            validate_life(dict(self.doc, active_preset=key), self.ids)

    def test_units_bounds_and_switches(self):
        for key, bad in (("idle_wait_seconds", 0), ("poke_window_seconds", 1.5),
                         ("greeting_enabled", 1), ("break_reminders", "yes"),
                         ("daily_rhythm", None), ("presence_enabled", 0), ("allow_roam", []),
                         ("late_night_sleep", "false"), ("persona_prompt", "a"*2001),
                         ("touch_lines", {"other": ""}), ("touch_lines", {"head": "摸"*61}),
                         ("example_dialogues", [{"user":"a","assistant":"b"}]*11),
                         ("example_dialogues", [{"user":" ","assistant":"b"}]),
                         ("example_dialogues", [{"user":"a","assistant":"b"*121}]),
                         ("warn_hits", True), ("angry_hits", 51), ("grudge_minutes", -1),
                         ("head_pat_comfort", "true"), ("roam_cooldown_minutes", 0),
                         ("ide_do_not_disturb", 1), ("ai_interval_minutes", 4),
                         ("mute_audio", None), ("mouse_dodge", True), ("mood_score", .3)):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                doc = copy.deepcopy(self.doc)
                doc["presets"]["focus"][key] = bad
                validate_life(doc, self.ids)

    def test_codex_and_preset_limits(self):
        self.doc["presets"]["classic"].update(
            persona_prompt="鲸"*2000, example_dialogues=[dict(user="问"*120, assistant="答"*120)]*10)
        entry = dict(title="题"*60, triggers=["词"*32]*12, content="文"*400)
        validate_life(dict(self.doc, codex=[entry]*40), self.ids)
        self.assertNotIn("enabled", entry)
        for bad in (None, [entry]*41, [{}], [dict(entry, extra=True)], [dict(entry, enabled=1)],
                    [dict(entry, suggest={})]):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                validate_life(dict(self.doc, codex=bad), self.ids)
        for key, values in (("title", [" ", "题"*61]), ("content", ["", "文"*401]),
                            ("triggers", [[], [" "], ["词"*33], ["词"]*13])):
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValidationError):
                    validate_life(dict(self.doc, codex=[{**entry, key: value}]), self.ids)

    def test_semantic_conflicts_including_inactive_presets(self):
        for values in (dict(angry_hits=2), dict(angry_hits=3, warn_hits=3),
                       dict(stay_quiet=True, ai_proactive=True)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                doc = copy.deepcopy(self.doc)
                doc["presets"]["classic"].update(values)
                validate_life(doc, self.ids)
        with self.assertRaisesRegex(ValueError, "active_preset"):
            validate_life(dict(self.doc, active_preset="unknown"), self.ids)

    def test_references(self):
        with self.assertRaisesRegex(ValueError, "pose_id"):
            validate_life(self.doc, self.ids - {"idle_calm"})
        self.doc["codex"] = [dict(title="鲸", triggers=["海"], content="深海",
                                  suggest=self.doc["reactions"]["warn"].copy())]
        for target in (self.doc["codex"][0]["suggest"], self.doc["reactions"]["warn"], self.doc["lorebook"][0]["suggest"],
                       self.doc["routines"][0]["steps"][0]["action"]):
            original = target.copy()
            for field, bad in (("intent", "missing"), ("pose_id", "sleep_cushion"), ("pose_id", "missing")):
                with self.subTest(field=field, bad=bad), self.assertRaisesRegex(ValueError, field):
                    target[field] = bad
                    validate_life(self.doc, self.ids)
                target.clear()
                target.update(original)

    def test_structure_triggers_and_version(self):
        for patch in (dict(version=2), dict(zones={}), dict(intents={}), dict(reactions={}),
                      dict(lorebook=[{"when": {}, "note": "x"}]),
                      dict(lorebook=[{"when": {"period": "noon"}, "note": "x"}]),
                      dict(lorebook=[{"when": {"mood": "calm"}, "note": "  "}])):
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                validate_life(dict(self.doc, **patch), self.ids)
        del self.doc["routines"][0]["steps"][0]["action"]["intent"]
        with self.assertRaises(ValidationError):
            validate_life(self.doc, self.ids)

    def test_routine_cooldown_and_identity(self):
        routine = self.doc["routines"][0]
        with self.assertRaisesRegex(ValueError, "名称重复"):
            validate_life(dict(self.doc, routines=[routine, routine]), self.ids)
        routine["cooldown_minutes"] = 4
        with self.assertRaises(ValidationError):
            validate_life(self.doc, self.ids)
        routine["cooldown_minutes"] = 5
        for step in routine["steps"]:
            step["duration_seconds"] = 100
        validate_life(self.doc, self.ids)
        routine["steps"][0]["duration_seconds"] += 1
        with self.assertRaisesRegex(ValueError, "时长"):
            validate_life(self.doc, self.ids)
