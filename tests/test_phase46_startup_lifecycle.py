"""Phase 46 regression checks for backend startup resource ordering."""

import ast
import unittest
from pathlib import Path


class StartupLifecycleOrderingTests(unittest.TestCase):
    def test_worker_pool_starts_after_configuration_and_service_initialization(self):
        source_path = Path(__file__).resolve().parents[1] / "backend" / "app" / "main.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        startup = next(
            node for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "startup"
        )

        def called_name(node):
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                return None
            func = node.value.func
            if isinstance(func, ast.Name):
                return func.id
            if isinstance(func, ast.Attribute):
                owner = func.value
                if isinstance(owner, ast.Name):
                    return f"{owner.id}.{func.attr}"
            return None

        names = [called_name(node) for node in startup.body]
        validation_index = names.index("validate_production_secrets")
        runtime_index = names.index("async_runtime.startup")
        schema_functions = {
            "init_db",
            "init_memory_settings_schema",
            "init_security_schema",
            "init_rate_limit_schema",
            "init_mobile_companion_schema",
            "init_remote_control_schema",
            "init_knowledge_schema",
            "init_personal_intelligence_schema",
            "init_task_intelligence_schema",
            "init_proactive_intelligence_schema",
            "init_automation_planner_schema",
            "init_automation_schema",
            "init_multimodal_schema",
        }
        schema_init_indices = [
            index for index, name in enumerate(names) if name in schema_functions
        ]

        self.assertLess(validation_index, runtime_index)
        self.assertTrue(schema_init_indices)
        self.assertLess(max(schema_init_indices), runtime_index)


if __name__ == "__main__":
    unittest.main()
