"""1.2-rc3: Gemma 4 E4B is the chat model by default; an incomplete plan becomes a question."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import chat_benchmark as cb  # noqa: E402
import dialogue_runtime as dr  # noqa: E402
import local_chat as lc  # noqa: E402
from test_stage8_media_commands import decision, snapshot  # noqa: E402


class DefaultChatModel(unittest.TestCase):
    def setUp(self):
        lc._INSTALLED_CACHE.update(at=0.0, names=None)

    def pick(self, names):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lc, 'installed_models', return_value=names):
            lc._INSTALLED_CACHE.update(at=0.0, names=None)
            return lc.chat_model({}, root=tmp)

    def test_gemma_when_downloaded(self):
        self.assertEqual(self.pick({'qwen3:8b', lc.DEFAULT_MODEL + ':latest'}), lc.DEFAULT_MODEL)

    def test_qwen_while_gemma_is_not_downloaded(self):
        self.assertEqual(self.pick({'qwen3:8b', 'gemma3:4b'}), 'qwen3:8b')

    def test_gemma_when_ollama_is_silent_or_has_neither(self):
        self.assertEqual(self.pick(None), lc.DEFAULT_MODEL)
        self.assertEqual(self.pick(set()), lc.DEFAULT_MODEL)

    def test_owner_choice_wins(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(lc, 'installed_models', return_value={'qwen3:8b'}):
            lc.set_chat_model('qwen3:8b', root=tmp)
            self.assertEqual(lc.chat_model({}, root=tmp), 'qwen3:8b')

    def test_installed_list_is_cached(self):
        with mock.patch.object(lc, 'installed_models', return_value={'qwen3:8b'}) as call:
            lc.default_model(); lc.default_model(); lc.default_model()
        self.assertEqual(call.call_count, 1)


def answers(*replies):
    queue = list(replies)
    return lambda payload, **kw: {'message': {'content': json.dumps(queue.pop(0), ensure_ascii=False)}}


class IncompletePlanAsks(unittest.TestCase):
    def run_turn(self, source, *replies):
        with mock.patch('central_dialogue_transport.request_central_dialogue', side_effect=answers(*replies)):
            return dr.understand_dialogue('обреж видео с пятой по десятую секунду', snapshot(source), model='m')

    def test_trim_without_interval_twice_becomes_a_question(self):
        bad = decision('video_trim')  # the 1.2-rc2 Gemma answer: trim without start and end
        plan = self.run_turn('clip.mp4', bad, bad)
        self.assertEqual(plan.action['operation'], 'clarify')
        self.assertIn('секунд', plan.action['reply'])
        self.assertEqual(plan.normalizations[-1]['basis'], 'invalid_plan_asks_user')

    def test_frame_format_question(self):
        bad = decision('image_edit', media_steps=[{'tool': 'video_crop'}])  # «фото потеплее» → a video crop
        plan = self.run_turn('photo.jpg', bad, bad)
        self.assertEqual(plan.action['operation'], 'clarify')
        self.assertTrue(plan.action['reply'].strip())
        self.assertEqual(plan.normalizations[-1]['basis'], 'invalid_plan_asks_user')

    def test_a_corrected_second_answer_is_still_used(self):
        bad = decision('video_trim')
        good = decision('video_trim', start=5, end=10)
        plan = self.run_turn('clip.mp4', bad, good)
        self.assertEqual(plan.action['operation'], 'video_trim')

    def test_generic_question_for_unknown_errors(self):
        self.assertIn('Уточните', dr.clarify_question('что-то совсем другое'))


if __name__ == '__main__':
    unittest.main()
