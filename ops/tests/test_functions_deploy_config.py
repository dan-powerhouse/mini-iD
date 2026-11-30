import tomllib
import unittest

from ops.deploy import functions_deploy_config as fdc

FUNCTIONS = {"mcp", "import", "export", "publish", "exchange-cleanup"}


class FunctionsDeployConfigTest(unittest.TestCase):
    def test_enables_exactly_the_deployed_functions_and_keeps_the_rest(self):
        source = fdc.SOURCE.read_text()
        result = tomllib.loads(fdc.enable(source, FUNCTIONS))
        original = tomllib.loads(source)
        for name in FUNCTIONS:
            self.assertIs(original["functions"][name]["enabled"], False)
            self.assertIs(result["functions"][name]["enabled"], True)
            self.assertIs(result["functions"][name]["verify_jwt"], False)
        for key in original:
            if key != "functions":
                self.assertEqual(result[key], original[key])

    def test_enabling_one_function_leaves_the_others_disabled(self):
        result = tomllib.loads(fdc.enable(fdc.SOURCE.read_text(), {"mcp"}))
        self.assertIs(result["functions"]["mcp"]["enabled"], True)
        self.assertIs(result["functions"]["import"]["enabled"], False)

    def test_unknown_function_fails_instead_of_deploying_nothing(self):
        with self.assertRaises(SystemExit):
            fdc.enable(fdc.SOURCE.read_text(), {"mcp", "not-a-function"})


if __name__ == "__main__":
    unittest.main()
