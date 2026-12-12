import importlib.util
from pathlib import Path
import unittest

MODULE = Path(__file__).parents[1] / "desktop-agent" / "agent.py"
spec = importlib.util.spec_from_file_location("nexora_agent", MODULE)
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class TestDesktopAgent(unittest.TestCase):
    def test_dry_run_does_not_execute(self):
        result = agent.run_action("system_info", execute=False)
        self.assertTrue(result["dry_run"])

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            agent.run_action("run_shell", execute=True)


if __name__ == "__main__":
    unittest.main()
