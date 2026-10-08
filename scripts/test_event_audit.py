import unittest

from event_audit import Cursor


class EventCursorTests(unittest.TestCase):
    def test_gaps_are_valid_but_nonmonotonic_batch_cannot_advance(self):
        cursor = Cursor()
        cursor.consume([{'id': 2, 'job_id': 'a', 'state': 'queued'},
                        {'id': 9, 'job_id': 'a', 'state': 'succeeded'}])
        self.assertEqual(cursor.after, 9)
        self.assertEqual(cursor.latest['a'], 'succeeded')
        with self.assertRaises(ValueError):
            cursor.consume([{'id': 10, 'job_id': 'b', 'state': 'queued'},
                            {'id': 9, 'job_id': 'a', 'state': 'succeeded'}])
        self.assertEqual(cursor.after, 9)
        self.assertNotIn(10, cursor.seen)


if __name__ == '__main__':
    unittest.main()
