"""rc17: a long reviewed document keeps its large review trace (owner rc16 run, 24.12.2026)."""
import json
import unittest

import file_effect_outbox
from test_architecture_durable_file_effects import DurableFileEffects


class LargeReviewTrace(DurableFileEffects):
    def receipt_data(self):
        data = super().receipt_data()
        # The rc16 storyboard review: 163 checked fragments, about 300 KB of trace.
        data['quality_review'] = {'status': 'PASS', 'findings': [
            {'finding': f'F{i}', 'claim_excerpt': '| 1 | Утро: открывается дверь аптеки | Общий | 4 сек |' * 4}
            for i in range(1200)]}
        self.assertGreater(len(json.dumps(data, ensure_ascii=False)), 250_000)
        return data

    def test_large_trace_is_queued_and_drained(self):
        self._queue()
        self._drain()
        self.assertTrue(json.loads(self.receipt.read_text(encoding='utf-8'))['saved_and_read_back'])

    def test_runaway_trace_is_still_refused(self):
        data = super().receipt_data()
        data['quality_review'] = {'blob': 'x' * (file_effect_outbox.RECEIPT_MAX_CHARS + 1)}
        self.db.execute('BEGIN IMMEDIATE')
        with self.assertRaisesRegex(ValueError, 'Слишком большой'):
            file_effect_outbox.queue_document_completion(
                self.db, project_id=self.pid, artifact_id=self.artifact, content=self.body,
                request=self.request, receipt_path=self.receipt, pending_path=self.pending,
                project_workspace=self.root, receipt_data=data)
        self.db.rollback()


del DurableFileEffects

if __name__ == '__main__':
    unittest.main()
