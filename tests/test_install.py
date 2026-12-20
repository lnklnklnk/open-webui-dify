import inspect
import unittest

from configure import ROOT, render
from tests.support import ORIGIN, WORKSPACE


class InstallTests(unittest.TestCase):
    def test_license_in_source_and_rendered_tool(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License\n"))
        notice = "\n".join(f"# {line}" if line else "#" for line in license_text.splitlines())
        self.assertIn(notice, (ROOT / "dify_workflows.py").read_text(encoding="utf-8"))
        self.assertIn(notice, render(ORIGIN, WORKSPACE))

    def test_single_file_loader(self):
        source = render(ORIGIN, WORKSPACE)
        self.assertNotIn("/openapi/", source)
        self.assertNotIn("DIFY_TOKEN", source)
        self.assertTrue(source.isascii())
        namespace = {"__name__": "tool_test"}
        exec(compile(source, "dify_workflows.py", "exec"), namespace)
        self.assertEqual(namespace["_site"]()[:2], (ORIGIN, WORKSPACE))
        tool = namespace["Tools"]()
        methods = [
            getattr(tool, name)
            for name in dir(tool)
            if not name.startswith("_")
            and callable(getattr(tool, name))
            and not inspect.isclass(getattr(tool, name))
        ]
        self.assertEqual(len(methods), 13)
        self.assertTrue(all(inspect.iscoroutinefunction(m) for m in methods))

    def test_site_config_rejects_credentials_and_keys(self):
        for url in [
            "http://some.test",
            "https://name@some.test",
            "https://some.test/path",
            "https://some.test?key=x",
        ]:
            with self.assertRaises(ValueError):
                render(url, WORKSPACE)
        with self.assertRaises(ValueError):
            render(ORIGIN, WORKSPACE, "-----BEGIN PRIVATE KEY-----")
        with self.assertRaises(ValueError):
            render(ORIGIN, "invalid-workspace")
