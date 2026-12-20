"""Offline parity with Open WebUI v0.14.3's get_tool_specs for our flat method arguments."""

import inspect
import json
from pathlib import Path
import re
import unittest

from pydantic import Field, create_model

from configure import render
from tests.support import ORIGIN, WORKSPACE


def public_schema(method):
    doc, *params = inspect.getdoc(method).split(":param ")
    descriptions = dict(line.strip().split(": ", 1) for line in params)
    fields = {}
    for key, arg in inspect.signature(method).parameters.items():
        default = ... if arg.default is inspect.Parameter.empty else arg.default
        if key.startswith("__"):
            continue
        fields[key] = (arg.annotation, Field(default, description=descriptions[key]))
    model = create_model(method.__name__, **fields)
    schema = model.model_json_schema()
    schema.pop("title")
    for prop in schema["properties"].values():
        prop.pop("title", None)
    return {"name": method.__name__, "description": doc.strip(), "parameters": schema}


class SchemaTests(unittest.TestCase):
    def test_rendered_profiles_match_webui_snapshot(self):
        # Snapshot produced with tagged WebUI loader functions, not the helper above.
        snapshot = json.loads(Path(__file__).with_name("webui-0.14.3.json").read_text())
        for groups, count in [(("read",), 11), (("edit",), 7), (("register",), 1), (("run",), 4),
                              (("read", "edit", "run", "register"), 23)]:
            namespace = {"__name__": "tool_test"}
            exec(compile(render(ORIGIN, WORKSPACE, permissions=groups), "dify_workflows.py", "exec"), namespace)
            tool = namespace["Tools"]()
            methods = [method for name, method in inspect.getmembers(tool, inspect.ismethod)
                       if not name.startswith("_")]
            actual = [public_schema(m) for m in methods]
            self.assertEqual(len(actual), count)
            self.assertEqual(actual, [item for item in snapshot if item["name"] in dir(tool)])
            for spec in actual:
                props = spec["parameters"]["properties"]
                self.assertFalse(any(re.match(r"__|password|token|session", k) for k in props))
                self.assertTrue(all(p["description"].strip() for p in props.values()))
            budget = 5500 if groups == ("read",) else 12000
            self.assertLessEqual(len(json.dumps(actual, separators=(",", ":")).encode()), budget)

    def test_only_admin_controls_strict_mode(self):
        for bad in ((), ("everything",)):
            with self.assertRaises(ValueError):
                render(ORIGIN, WORKSPACE, permissions=bad)
        pin = WORKSPACE + "=" + "c" * 64
        for bad in ([pin, pin], ["invalid"], [pin[:-1]]):
            with self.assertRaises(ValueError):
                render(ORIGIN, WORKSPACE, pins=bad)
        ns = {"__name__": "tool_test"}
        exec(render(ORIGIN, WORKSPACE, pins=[pin]), ns)
        self.assertTrue(ns["_SITE"]["strict_tools"])
        self.assertEqual(ns["_SITE"]["pins"], {WORKSPACE: "c" * 64})
