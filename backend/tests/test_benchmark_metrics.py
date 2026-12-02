from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from benchmarks.siglip2.run import (
    metrics_at_k,
    pooled_features,
    read_labels,
    validate_image_url,
)


class FakeTensor:
    pass


class FakeTorch:
    Tensor = FakeTensor


class SiglipBenchmarkMetricsTests(unittest.TestCase):
    def test_feature_extraction_accepts_tensor_and_pooled_output_apis(self) -> None:
        tensor = FakeTensor()

        class PooledOutput:
            pooler_output = tensor

        self.assertIs(pooled_features(tensor, FakeTorch, "text"), tensor)
        self.assertIs(pooled_features(PooledOutput(), FakeTorch, "image"), tensor)

    def test_feature_extraction_rejects_unexpected_output(self) -> None:
        with self.assertRaisesRegex(TypeError, "pooled text features"):
            pooled_features(object(), FakeTorch, "text")

    def test_metrics_use_all_queries_and_discount_late_relevant_results(self) -> None:
        metrics = metrics_at_k(
            query_ids=["q1", "q2"],
            ranked_ids_by_query={"q1": ["partial", "clear"], "q2": []},
            candidate_ids_by_query={"q1": ["partial", "clear"], "q2": []},
            relevance={"partial": 1, "clear": 2},
            cutoff=1,
        )

        self.assertEqual(metrics["hit_rate_at_1"], 0.5)
        self.assertEqual(metrics["mrr_at_1"], 0.5)
        self.assertAlmostEqual(metrics["ndcg_at_1"], 1 / 6)
        self.assertEqual(metrics["query_count"], 2)

    def test_image_urls_must_use_https_and_must_not_target_local_ip_addresses(self) -> None:
        validate_image_url("https://images.example.org/thumb.jpg")

        with self.assertRaisesRegex(ValueError, "HTTPS"):
            validate_image_url("http://images.example.org/thumb.jpg")
        with self.assertRaisesRegex(ValueError, "non-public"):
            validate_image_url("https://127.0.0.1/private.jpg")

    def test_labels_must_cover_only_known_candidates_with_valid_grades(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "labels.csv"
            path.write_text(
                "candidate_id,relevance\nfirst,0\nsecond,2\n",
                encoding="utf-8",
            )
            self.assertEqual(
                read_labels(path, {"first", "second"}),
                {"first": 0, "second": 2},
            )

            path.write_text(
                "candidate_id,relevance\nfirst,3\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "relevance"):
                read_labels(path, {"first"})

            path.write_text(
                "candidate_id,relevance\nfirst,1\nunknown,0\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unknown candidates"):
                read_labels(path, {"first"})


if __name__ == "__main__":
    unittest.main()
