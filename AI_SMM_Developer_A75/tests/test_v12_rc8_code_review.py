"""1.2-rc8: findings of the code review after the owner run of 1.2-rc6."""
import unittest


def plan(text, steps):
    import media_commands as mc
    return [(s.tool, s.prompt or s.target) for s in mc.plan_for(text, 'photo', steps).steps]


class PhotoPaidStepFollowsTheWords(unittest.TestCase):
    """The chat model may send a plain colour request to the paid Kie editor."""

    def test_colour_request_stays_local_and_free(self):
        import media_commands as mc
        steps = mc.plan_for('сделай потеплее и ярче', 'photo',
                            [{'tool': 'photo_generative', 'prompt': 'сделай потеплее и ярче'}]).steps
        self.assertEqual([s.tool for s in steps], ['photo_color'])
        self.assertEqual((steps[0].warmth, steps[0].brightness), (25, 15))

    def test_paid_requests_keep_the_paid_step(self):
        for text in ('добавь на стол чашку кофе', 'убери фон', 'в стиле акварели', 'замени небо на закат'):
            self.assertEqual(plan(text, [{'tool': 'photo_generative', 'prompt': text}]),
                             [('photo_generative', text)], text)

    def test_mixed_request_splits(self):
        got = plan('сделай ярче и добавь вывеску', [{'tool': 'photo_generative', 'prompt': 'сделай ярче'},
                                                    {'tool': 'photo_generative', 'prompt': 'добавь вывеску'}])
        self.assertEqual(got, [('photo_color', ''), ('photo_generative', 'добавь вывеску')])

    def test_unknown_request_is_not_dropped(self):
        self.assertEqual(plan('сделай красивее', [{'tool': 'photo_generative', 'prompt': 'сделай красивее'}]),
                         [('photo_generative', 'сделай красивее')])

    def test_local_steps_untouched(self):
        self.assertEqual(plan('убери провод', [{'tool': 'photo_remove', 'target': 'провод'}]),
                         [('photo_remove', 'провод')])


class CostEstimateMatchesRealSpend(unittest.TestCase):
    """The launch card said $0.22 for 4 documents; the real launch took 129.6 Kie credits ($0.65)."""

    def test_measured_price(self):
        from usage_ledger import KIE_USD_PER_CREDIT, estimate_document_cost
        measured = 129.6 * KIE_USD_PER_CREDIT
        self.assertAlmostEqual(estimate_document_cost('kie', 4), measured, delta=0.1)
        self.assertGreater(estimate_document_cost('anthropic', 1), estimate_document_cost('kie', 1))
        self.assertEqual(estimate_document_cost('kie', 0), estimate_document_cost('kie', 1))

    def test_launch_card_text(self):
        import project_launch as L
        from assistant_cloud import set_cloud_consent
        from test_rc2_project_launch import make_db
        db = make_db()
        set_cloud_consent(db, 'p1', True)
        text = L.estimate_text(db, 'p1', 4, environ={'KIE_AI_API_KEY': 'k'})
        self.assertIn('$0.68', text)
        self.assertIn('с проверкой', text)

if __name__ == '__main__':
    unittest.main()
