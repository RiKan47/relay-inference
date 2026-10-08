import unittest
from models import Deterministic


class ClassificationContract(unittest.TestCase):
    def test_label_scores_and_version(self):
        result = Deterministic().predict({"text": "refund my invoice", "labels": [{"name": "billing", "description": "refund invoice"}, {"name": "technical", "description": "device broken"}]})
        self.assertEqual(result["label"], "billing")
        self.assertFalse(result["abstained"])
        self.assertEqual(result["model_revision"], "builtin-v1")
        self.assertEqual(result["scores"][0]["score"], 1)

    def test_no_evidence_abstains(self):
        result = Deterministic().predict({"text": "hello", "labels": [{"name": "billing", "description": "invoice"}, {"name": "technical", "description": "device"}]})
        self.assertTrue(result["abstained"])
        self.assertEqual(result["label"], "")


if __name__ == "__main__":
    unittest.main()
