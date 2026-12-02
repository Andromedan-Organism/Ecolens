import unittest

import torch

from model import AttentiveSeq2Seq
from train import clean_target


class AttentiveSeq2SeqTests(unittest.TestCase):
    def test_clean_target_removes_only_the_synthetic_variant_id(self) -> None:
        self.assertEqual(
            clean_target(
                "portrait, polished finish, synthetic-variant-000001; "
                "constraints: no text"
            ),
            "portrait, polished finish; constraints: no text",
        )

    def test_forward_returns_one_distribution_per_target_token(self) -> None:
        model = AttentiveSeq2Seq(vocabulary_size=20, padding_id=0)
        source = torch.tensor(
            [
                [2, 5, 3, 0],
                [2, 6, 7, 3],
            ]
        )
        source_lengths = torch.tensor([3, 4])
        target = torch.tensor(
            [
                [2, 8, 3, 0],
                [2, 9, 10, 3],
            ]
        )

        logits = model(source, source_lengths, target)

        self.assertEqual(logits.shape, (2, 3, 20))
        self.assertTrue(torch.isfinite(logits).all())

    def test_forward_backpropagates_through_attention_and_decoder(self) -> None:
        model = AttentiveSeq2Seq(vocabulary_size=20, padding_id=0)
        source = torch.tensor([[2, 5, 3], [2, 6, 3]])
        source_lengths = torch.tensor([3, 3])
        target = torch.tensor([[2, 8, 3], [2, 9, 3]])
        logits = model(source, source_lengths, target)
        loss = torch.nn.functional.cross_entropy(
            logits.reshape(-1, logits.shape[-1]),
            target[:, 1:].reshape(-1),
        )

        loss.backward()

        self.assertIsNotNone(model.attention_score.weight.grad)
        self.assertIsNotNone(model.decoder.weight_ih_l0.grad)


if __name__ == "__main__":
    unittest.main()
