"""Local, versioned classification engines; scores are similarities, not probabilities."""
import re
import time

MINILM_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


class Deterministic:
    name = "deterministic"
    revision = "builtin-v1"

    def predict(self, job):
        started = time.perf_counter()
        text = set(re.findall(r"\w+", job["text"].lower()))
        scores = []
        for label in job["labels"]:
            words = set(re.findall(r"\w+", label["description"].lower()))
            score = len(text & words) / max(1, len(words))
            scores.append({"label": label["name"], "score": score})
        scores.sort(key=lambda x: (-x["score"], x["label"]))
        abstained = scores[0]["score"] == 0
        return self.result(scores, abstained, False, started)

    def result(self, scores, abstained, truncated, started):
        return {
            "label": "" if abstained else scores[0]["label"],
            "abstained": abstained,
            "scores": scores,
            "model_name": self.name,
            "model_revision": self.revision,
            "input_truncated": truncated,
            "latency_ms": round((time.perf_counter() - started) * 1000, 3),
        }


class MiniLM(Deterministic):
    name = "minilm"
    revision = MINILM_REVISION

    def __init__(self):
        import torch
        from transformers import AutoModel, AutoTokenizer

        torch.set_num_threads(1)
        self.torch = torch
        model = "sentence-transformers/all-MiniLM-L6-v2"
        self.tokenizer = AutoTokenizer.from_pretrained(model, revision=self.revision)
        self.model = AutoModel.from_pretrained(
            model, revision=self.revision, use_safetensors=True
        ).eval()

    def predict(self, job):
        started = time.perf_counter()
        texts = [job["text"]] + [x["description"] for x in job["labels"]]
        truncated = len(self.tokenizer.encode(texts[0], add_special_tokens=True)) > 256
        encoded = self.tokenizer(
            texts, padding=True, truncation=True, max_length=256, return_tensors="pt"
        )
        with self.torch.inference_mode():
            tokens = self.model(**encoded).last_hidden_state
            mask = encoded["attention_mask"].unsqueeze(-1).expand(tokens.size()).float()
            embeddings = (tokens * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
            embeddings = self.torch.nn.functional.normalize(embeddings, p=2, dim=1)
            similarity = embeddings[1:] @ embeddings[0]
        scores = [
            {"label": x["name"], "score": max(-1.0, min(1.0, round(float(score), 6)))}
            for x, score in zip(job["labels"], similarity)
        ]
        scores.sort(key=lambda x: (-x["score"], x["label"]))
        # An explicit heuristic, not a calibrated confidence estimate.
        return self.result(scores, scores[0]["score"] < 0.25, truncated, started)
