import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import ai_service as ai
from backend.routes_workspace import public_config


class AdviceTests(unittest.TestCase):
    def test_offline_online_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(ai, "CREDENTIALS", Path(tmp)/"ai.json"):
            action = dict(pose_id="x", title="彩蛋", idea="喝茶", anchor="center", composition="", motion="")
            req = ai.Brief(appearance="猫", anatomy="耳朵", props="茶杯", actions=[action])
            offline = ai.suggest(req)["instruction"]
            self.assertFalse(ai.CREDENTIALS.exists())
            secret = "fake-credential"
            settings = ai.configure(ai.Credentials(endpoint="https://example.invalid/v1", model="test",key=secret))
            self.assertNotIn(secret,json.dumps(settings))
            self.assertEqual(public_config({"extension":{"api_key":secret,"x":1}}),{"extension":{"x":1}})
            item = dict(pose_id="x",composition="茶杯",motion="抖耳")
            with patch.object(ai,"complete",return_value=json.dumps({"actions":[item]})) as call:
                self.assertEqual(ai.suggest(req).actions[0].motion,"抖耳")
                self.assertEqual(call.call_args.args[1],offline)
            fenced = "建议如下\n```json\n"+json.dumps({"actions":[item]})+"\n```\n请核对"
            self.assertEqual(ai.suggest(req.model_copy(update={"pasted":fenced})).actions[0].motion,"抖耳")
            with self.assertLogs(level="WARNING") as logs, patch.object(ai,"complete",side_effect=ValueError(secret)):
                with self.assertRaises(HTTPException) as error:
                    ai.suggest(req)
                self.assertNotIn(secret,str(error.exception))
            self.assertNotIn(secret,str(logs.output))
            for actions in [[],[item,item],[dict(item,pose_id="y")],[dict(item,motion=" ")],[dict(item,extra=1)]]:
                with self.assertLogs(level="WARNING"), self.assertRaises(HTTPException):
                    ai.suggest(req.model_copy(update={"pasted":json.dumps(dict(actions=actions))}))
            self.assertFalse(ai.clear()["configured"])
