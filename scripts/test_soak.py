import unittest

from soak import Stats, percentile


class SoakAccounting(unittest.TestCase):
    def test_raw_availability_keeps_failed_attempts_in_denominator(self):
        stats = Stats()
        for status in (503, 0, 200):
            stats.request('recovery', 'probe_readiness', status, 1)
        result = stats.snapshot()['phases']['recovery']['availability']['probe_readiness']
        self.assertEqual(result, {'successful': 1, 'attempted': 3, 'ratio': 1/3})

    def test_latency_uses_nearest_rank_and_admission_is_not_corruption(self):
        self.assertEqual(percentile(list(range(1, 101)), .95), 95)
        self.assertIsNone(percentile([], .95))
        stats = Stats()
        stats.count('overload', 'admission_rejected', 40)
        stats.count('overload', 'generator_dropped', 10)
        self.assertEqual(stats.snapshot()['correctness_errors'], [])


if __name__ == '__main__':
    unittest.main()
