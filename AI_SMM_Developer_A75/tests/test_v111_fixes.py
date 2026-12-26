"""Version 1.1.1: release window title, project operation blocked by a running task."""
import ast
import re
import unittest
from pathlib import Path

APP = Path(__file__).with_name('app.py').read_text(encoding='utf-8')


def method(name):
    tree = ast.parse(APP)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(APP, node)
    raise AssertionError(name)


class ReleaseTitle(unittest.TestCase):
    def test_candidate_mark_only_for_non_release_builds(self):
        line = next(i for i, l in enumerate(APP.splitlines()) if 'ТЕСТОВЫЙ КАНДИДАТ' in l)
        guard = APP.splitlines()[line - 1]
        self.assertIn("RELEASE_STATUS != 'RELEASE'", guard)
        self.assertIn('RELEASE_STATUS', APP.splitlines()[18])


class ProjectControlStatuses(unittest.TestCase):
    def test_every_status_of_execute_project_control_is_handled(self):
        produced = set(re.findall(r"'status':'(\w+)'", method('execute_project_control')))
        self.assertIn('blocked', produced)
        caller = method('_apply_dialogue_finished')
        accepted = re.search(r"result\.get\('status'\) not in \(([^)]*)\)", caller).group(1)
        self.assertEqual(produced, set(re.findall(r"'(\w+)'", accepted)))

    def test_blocked_turn_is_answered_and_not_marked_done(self):
        caller = method('_apply_dialogue_finished')
        block = caller[caller.index("if status=='blocked':"):]
        block = block[:block.index('return')]
        self.assertIn('_dialogue_reply', block)
        self.assertIn('_fail_dialogue_intake', block)
        self.assertNotIn('_finish_dialogue_intake', block)


if __name__ == '__main__':
    unittest.main()
