"""1.2-rc9: a self-test step is never declared hung before its own waits can end.

Owner run 1.2-rc8: the Kling step waits up to 30 min (TURN + VIDEO_KIE_TIMEOUT), the watchdog fired at
20 min, ended the session and the six steps after it never ran.
"""
import re
import unittest
from pathlib import Path


class HangLimitsCoverTheWaits(unittest.TestCase):
    def test_every_step_limit_covers_its_longest_wait(self):
        import owner_self_test as o
        source = Path(o.__file__).read_text(encoding='utf-8')
        names = {k: getattr(o, k) for k in dir(o) if k.isupper() and isinstance(getattr(o, k), int)}
        bodies = re.split(r'\n    def ([a-z_]+)\(self, shots\)', source)
        checked = 0
        for name, body in zip(bodies[1::2], bodies[2::2]):
            waits = re.findall(r'(?:wait_turn\([^)]*?,\s*|wait\([^\n]*?,\s*|wait_job\([^,]*,\s*)([A-Z_]+|\d+)\)', body)
            seconds = [names[w] if w in names else int(w) for w in waits if w in names or w.isdigit()]
            turns = len(re.findall(r'\bturn\(\'', body))
            # Turns run one after another; other waits too.
            worst = sum(seconds) + max(0, turns - 1) * o.TURN_TIMEOUT
            limit = o.STEP_HANG_LIMITS.get(name, o.STEP_HANG_LIMIT)
            self.assertGreater(limit, worst, f'{name}: limit {limit // 60} min, waits up to {worst // 60} min')
            checked += 1
        self.assertGreater(checked, 15)

    def test_the_kling_step_case(self):
        import owner_self_test as o
        self.assertGreater(o.STEP_HANG_LIMITS['video_kie'], o.TURN_TIMEOUT + o.VIDEO_KIE_TIMEOUT)


if __name__ == '__main__':
    unittest.main()
