"""rc3: режим ассистента в шапке чата, окно проверки для Claude, «зависший» шаг запуска."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import ai_mode_panel as M
import independent_acceptance_editor as E
import project_launch as L
from assistant_cloud import set_cloud_consent
from test_rc2_project_launch import FakeStudio, add_doc, make_db

KEY = {'ANTHROPIC_API_KEY': 'k'}
REQUEST = 'Сделай SMM-стратегию проекта на 3 месяца: цели и KPI, аудитории, рубрики, форматы и частоту.'



def setUpModule():
    # 26.12.2026: direct Anthropic/OpenAI are a reserve the owner allows per session.
    # These tests exercise those transports, so the reserve is allowed here.
    import direct_fallback
    direct_fallback.allow(True)


def tearDownModule():
    import direct_fallback
    direct_fallback.allow(False)

def long_strategy():
    parts = ['# SMM-стратегия']
    for i in range(1, 9):
        parts.append(f'## Раздел {i}')
        parts += [f'- Пункт {i}.{j}: аптека делает акцент на доставке за два часа и консультации '
                  'фармацевта, рубрика помогает семьям выбирать средства без медицинских обещаний.'
                  for j in range(14)]
    return '\n'.join(parts)


class ModeTests(unittest.TestCase):
    def setUp(self):
        self.db = make_db()

    def test_four_modes(self):
        self.assertEqual(M.current_mode(self.db, 'p1', {}).code, 'no_key')
        self.assertEqual(M.current_mode(self.db, 'p1', KEY).code, 'pending')
        set_cloud_consent(self.db, 'p1', True)
        self.assertEqual(M.current_mode(self.db, 'p1', KEY).code, 'cloud')
        set_cloud_consent(self.db, 'p1', False)
        mode = M.current_mode(self.db, 'p1', KEY)
        self.assertEqual(mode.code, 'denied')
        self.assertTrue(mode.local)
        self.assertIn('облако для проекта запрещено', M.local_warning(mode))
        self.assertEqual(M.local_warning(M.current_mode(self.db, 'p1', {})).count('нет ключа Claude'), 1)

    def test_launch_card_warns_before_a_local_run(self):
        self.assertTrue(L.estimate_text(self.db, 'p1', 4, environ={}).startswith('⚠'))
        text = L.estimate_text(self.db, 'p1', 4, environ=KEY)
        self.assertIn('$', text)
        self.assertIn('спросит разрешение', text)
        set_cloud_consent(self.db, 'p1', True)
        self.assertNotIn('спросит', L.estimate_text(self.db, 'p1', 4, environ=KEY))


class CloudReviewWindowTests(unittest.TestCase):
    def test_budget_follows_the_reviewer(self):
        self.assertEqual(E.editor_character_budget('anthropic/claude-haiku-5-5'), E.CLOUD_EDITOR_CHARACTER_BUDGET)
        self.assertEqual(E.editor_character_budget('qwen3:8b'), E.EDITOR_CHARACTER_BUDGET)
        self.assertEqual(E.editor_character_budget(None), E.EDITOR_CHARACTER_BUDGET)

    def test_long_claude_strategy_fits_one_cloud_window(self):
        strategy = long_strategy()
        self.assertGreater(len(strategy), E.EDITOR_CHARACTER_BUDGET)
        with self.assertRaises(E.EditorialContextError):          # так было в rc2
            E._typed_editor_windows(REQUEST, strategy, '', allow_partial=True)
        windows = E._typed_editor_windows(REQUEST, strategy, '', allow_partial=True,
                                          budget=E.editor_character_budget('anthropic/claude-haiku-5-5'))
        covered = {row['evidence_id'] for w in windows for row in w.segments}
        self.assertEqual(len(windows), 1)
        self.assertTrue(covered)


class StuckStepTests(unittest.TestCase):
    def setUp(self):
        self.s = FakeStudio()
        self.launcher = L.ProjectLauncher(self.s)
        self.launcher._start_timer = lambda: None

    def test_a_step_whose_execution_died_stops_the_launch(self):
        from assistant_tasks import list_tasks
        self.launcher.start('p1', L.build_steps(('strategy', 'plans')))
        for _ in range(L.ProjectLauncher.IDLE_POLLS - 1):   # «resolving», но в окне ничего не идёт
            self.launcher.poll()
        self.assertTrue(self.launcher.active)
        self.launcher.poll()
        self.assertFalse(self.launcher.active)
        self.assertEqual(len(list_tasks(self.s.db, 'p1')), 2)

    def test_launch_phrase_while_running_does_not_go_to_the_model(self):
        self.launcher.start('p1', L.build_steps(('strategy',)))
        self.assertTrue(self.launcher.intercept('Запусти ведение проекта'))
        self.assertIn('уже идёт', self.s.chat[-1][1])
        self.assertEqual(len(self.s.sent), 1)

    def test_a_finished_document_is_not_mistaken_for_a_dead_step(self):
        self.launcher.start('p1', L.build_steps(('strategy', 'plans')))
        add_doc(self.s.db, 'st', 'strategy')
        self.launcher.poll()
        self.assertTrue(self.launcher.active)
        self.assertEqual(len(self.s.sent), 2)


if __name__ == '__main__':
    unittest.main()
