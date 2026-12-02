import argparse
import json
import random
import re
from pathlib import Path
from typing import Any

from datasets import load_dataset
from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers
import torch
from torch import nn
from torch.nn.utils.rnn import pad_sequence
from torch.utils.data import DataLoader, Dataset

from model import AttentiveSeq2Seq


DATASET_ID = "synthdataq9x260918/synthetic-text-to-image-prompts-100k"
DATASET_REVISION = "295bb3a9139dcb20795a4dc6acda30e68429dcf4"
DATASET_URL = (
    f"https://huggingface.co/datasets/{DATASET_ID}/resolve/"
    f"{DATASET_REVISION}/synthetic_text_to_image_prompts.csv"
)
PAD_TOKEN = "[PAD]"
UNK_TOKEN = "[UNK]"
BOS_TOKEN = "[BOS]"
EOS_TOKEN = "[EOS]"
SPECIAL_TOKENS = [PAD_TOKEN, UNK_TOKEN, BOS_TOKEN, EOS_TOKEN]
OUTPUT_DIRECTORY = Path(__file__).parent / "generated"


def clean_target(text: str) -> str:
    without_variant = re.sub(r",?\s*synthetic-variant-\d+", "", text)
    return re.sub(r"\s+", " ", without_variant).strip(" ,;")


def load_splits() -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    records = load_dataset("csv", data_files=DATASET_URL, split="train")
    training = records.filter(lambda row: row["Split"] == "train")
    validation = records.filter(lambda row: row["Split"] == "validation")
    testing = records.filter(lambda row: row["Split"] == "test")
    return list(training), list(validation), list(testing)


def make_tokenizer(training_records: list[dict[str, Any]], vocabulary_size: int) -> Tokenizer:
    tokenizer = Tokenizer(models.BPE(unk_token=UNK_TOKEN))
    tokenizer.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tokenizer.decoder = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(
        vocab_size=vocabulary_size,
        min_frequency=2,
        special_tokens=SPECIAL_TOKENS,
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
    )
    tokenizer.train_from_iterator(
        (
            text
            for record in training_records
            for text in (
                record["Aesthetic_Concept"],
                clean_target(record["Full_Prompt_String"]),
            )
        ),
        trainer=trainer,
    )
    return tokenizer


def encode_text(tokenizer: Tokenizer, text: str, max_tokens: int) -> list[int]:
    start_id = tokenizer.token_to_id(BOS_TOKEN)
    end_id = tokenizer.token_to_id(EOS_TOKEN)
    if start_id is None or end_id is None:
        raise ValueError("Tokenizer is missing its sequence boundary tokens")
    return [start_id, *tokenizer.encode(text).ids[: max_tokens - 2], end_id]


class PromptPairs(Dataset):
    def __init__(
        self,
        records: list[dict[str, Any]],
        tokenizer: Tokenizer,
        max_tokens: int,
    ) -> None:
        self.examples = [
            (
                encode_text(tokenizer, row["Aesthetic_Concept"], max_tokens),
                encode_text(tokenizer, clean_target(row["Full_Prompt_String"]), max_tokens),
            )
            for row in records
        ]

    def __len__(self) -> int:
        return len(self.examples)

    def __getitem__(self, index: int) -> tuple[torch.Tensor, torch.Tensor]:
        source, target = self.examples[index]
        return torch.tensor(source), torch.tensor(target)


def make_collator(padding_id: int):
    def collate(
        examples: list[tuple[torch.Tensor, torch.Tensor]],
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        sources, targets = zip(*examples)
        source_lengths = torch.tensor([source.numel() for source in sources])
        return (
            pad_sequence(sources, batch_first=True, padding_value=padding_id),
            source_lengths,
            pad_sequence(targets, batch_first=True, padding_value=padding_id),
        )

    return collate


def batch_loss(
    model: AttentiveSeq2Seq,
    batch: tuple[torch.Tensor, torch.Tensor, torch.Tensor],
    padding_id: int,
    device: torch.device,
    teacher_forcing_ratio: float,
) -> torch.Tensor:
    source, source_lengths, target = (part.to(device) for part in batch)
    logits = model(source, source_lengths, target, teacher_forcing_ratio)
    return nn.functional.cross_entropy(
        logits.reshape(-1, logits.shape[-1]),
        target[:, 1:].reshape(-1),
        ignore_index=padding_id,
    )


def evaluate(
    model: AttentiveSeq2Seq,
    loader: DataLoader,
    padding_id: int,
    device: torch.device,
) -> float:
    model.eval()
    total_loss = 0.0
    batches = 0
    with torch.inference_mode():
        for batch in loader:
            total_loss += batch_loss(model, batch, padding_id, device, 1.0).item()
            batches += 1
    if not batches:
        raise ValueError("The evaluation split is empty")
    return total_loss / batches


def save_loss_artifacts(
    history: list[dict[str, float]],
    args: argparse.Namespace,
    training_rows: int,
    validation_rows: int,
) -> None:
    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    history_path = OUTPUT_DIRECTORY / "loss-history.json"
    history_path.write_text(
        json.dumps(
            {
                "dataset_id": DATASET_ID,
                "dataset_revision": DATASET_REVISION,
                "training_rows": training_rows,
                "validation_rows": validation_rows,
                "seed": args.seed,
                "history": history,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    epochs = [point["epoch"] for point in history]
    figure, axis = plt.subplots(figsize=(7, 4))
    axis.plot(
        epochs,
        [point["train_loss"] for point in history],
        marker="o",
        label="Training",
    )
    axis.plot(
        epochs,
        [point["validation_loss"] for point in history],
        marker="o",
        label="Validation",
    )
    axis.set(
        title="Attention LSTM on synthetic prompt pairs",
        xlabel="Epoch",
        ylabel="Mean cross-entropy loss",
        xticks=epochs,
    )
    axis.grid(alpha=0.25)
    axis.legend()
    figure.tight_layout()
    figure.savefig(OUTPUT_DIRECTORY / "loss-curve.png", dpi=160)
    if args.write_readme_plot:
        figure.savefig(Path(__file__).with_name("loss_curve.svg"))
    plt.close(figure)


def generate(
    model: AttentiveSeq2Seq,
    tokenizer: Tokenizer,
    prompt: str,
    device: torch.device,
    max_tokens: int,
) -> str:
    source_ids = encode_text(tokenizer, prompt, max_tokens)
    source = torch.tensor(source_ids, device=device).unsqueeze(0)
    source_lengths = torch.tensor([len(source_ids)])
    encoder_outputs, hidden, cell, source_mask = model.encode(source, source_lengths)
    previous_token = torch.tensor(
        [tokenizer.token_to_id(BOS_TOKEN)],
        device=device,
    )
    forbidden_ids = [
        token_id
        for token_id in (tokenizer.token_to_id(PAD_TOKEN), tokenizer.token_to_id(BOS_TOKEN))
        if token_id is not None
    ]
    end_id = tokenizer.token_to_id(EOS_TOKEN)
    generated: list[int] = []

    model.eval()
    with torch.inference_mode():
        for _ in range(max_tokens):
            logits, hidden, cell = model.decode_step(
                previous_token,
                hidden,
                cell,
                encoder_outputs,
                source_mask,
            )
            logits[:, forbidden_ids] = torch.finfo(logits.dtype).min
            previous_token = logits.argmax(dim=-1)
            token_id = previous_token.item()
            if token_id == end_id:
                break
            generated.append(token_id)
    return tokenizer.decode(generated, skip_special_tokens=True).strip()


def print_audit_sample(
    records: list[dict[str, Any]],
    sample_count: int,
    seed: int,
) -> None:
    concepts = {record["Aesthetic_Concept"] for record in records}
    print(f"Held-out rows: {len(records)}; distinct concepts: {len(concepts)}")
    selected = random.Random(seed).sample(records, min(sample_count, len(records)))
    for record in selected:
        print(f"\nConcept: {record['Aesthetic_Concept']}")
        print(f"Target:  {clean_target(record['Full_Prompt_String'])}")


def run(args: argparse.Namespace) -> None:
    if min(
        args.train_limit,
        args.validation_limit,
        args.epochs,
        args.batch_size,
        args.max_tokens,
        args.vocabulary_size,
        args.embedding_size,
        args.hidden_size,
    ) <= 0 or args.samples < 0:
        raise ValueError("Training sizes must be positive and sample count cannot be negative")
    if args.max_tokens < 3 or args.vocabulary_size < 260:
        raise ValueError("max-tokens must be at least 3 and vocabulary-size at least 260")
    if args.learning_rate <= 0 or not 0 <= args.teacher_forcing <= 1:
        raise ValueError("Learning rate must be positive and teacher-forcing must be in [0, 1]")

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    training_records, validation_records, testing_records = load_splits()
    if not training_records or not validation_records or not testing_records:
        raise ValueError("The pinned dataset revision must contain all three splits")
    print(
        "Distinct concepts by split: "
        f"train={len({row['Aesthetic_Concept'] for row in training_records})}, "
        f"validation={len({row['Aesthetic_Concept'] for row in validation_records})}, "
        f"test={len({row['Aesthetic_Concept'] for row in testing_records})}"
    )

    if args.audit_only:
        print_audit_sample(testing_records, args.samples, args.seed)
        return

    random.Random(args.seed).shuffle(training_records)
    training_records = training_records[: min(args.train_limit, len(training_records))]
    random.Random(args.seed).shuffle(validation_records)
    validation_records = validation_records[: min(args.validation_limit, len(validation_records))]
    tokenizer = make_tokenizer(training_records, args.vocabulary_size)
    padding_id = tokenizer.token_to_id(PAD_TOKEN)
    if padding_id is None:
        raise ValueError("Tokenizer is missing its padding token")

    random.Random(args.seed).shuffle(testing_records)
    review_records = testing_records[: args.samples]
    collate = make_collator(padding_id)
    training_loader = DataLoader(
        PromptPairs(training_records, tokenizer, args.max_tokens),
        batch_size=args.batch_size,
        shuffle=True,
        collate_fn=collate,
    )
    validation_loader = DataLoader(
        PromptPairs(validation_records, tokenizer, args.max_tokens),
        batch_size=args.batch_size,
        collate_fn=collate,
    )

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = AttentiveSeq2Seq(
        tokenizer.get_vocab_size(),
        padding_id,
        embedding_size=args.embedding_size,
        hidden_size=args.hidden_size,
    ).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.learning_rate)
    history: list[dict[str, float]] = []
    print(
        f"Dataset: {DATASET_ID}@{DATASET_REVISION} "
        f"(synthetic, CC-BY-4.0); device={device}; "
        f"train_rows={len(training_records)}"
    )

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        batches = 0
        for batch in training_loader:
            optimizer.zero_grad(set_to_none=True)
            loss = batch_loss(model, batch, padding_id, device, args.teacher_forcing)
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), max_norm=1.0)
            optimizer.step()
            total_loss += loss.item()
            batches += 1
        if not batches:
            raise ValueError("The training split is empty")
        validation_loss = evaluate(model, validation_loader, padding_id, device)
        epoch_train_loss = total_loss / batches
        history.append(
            {
                "epoch": float(epoch),
                "train_loss": epoch_train_loss,
                "validation_loss": validation_loss,
            }
        )
        print(
            f"epoch={epoch} train_loss={epoch_train_loss:.4f} "
            f"validation_loss={validation_loss:.4f}"
        )

    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    save_loss_artifacts(
        history,
        args,
        len(training_records),
        len(validation_records),
    )
    tokenizer_path = OUTPUT_DIRECTORY / "tokenizer.json"
    tokenizer.save(str(tokenizer_path))
    torch.save(
        {
            "model_state_dict": model.state_dict(),
            "vocabulary_size": tokenizer.get_vocab_size(),
            "padding_id": padding_id,
            "embedding_size": args.embedding_size,
            "hidden_size": args.hidden_size,
            "dataset_id": DATASET_ID,
            "dataset_revision": DATASET_REVISION,
            "train_limit": len(training_records),
            "epochs": args.epochs,
            "max_tokens": args.max_tokens,
        },
        OUTPUT_DIRECTORY / "lstm-smoke-test.pt",
    )

    print("\nHeld-out generation samples (inspect for unsupported additions):")
    for record in review_records:
        concept = record["Aesthetic_Concept"]
        expected = clean_target(record["Full_Prompt_String"])
        print(f"\nConcept:    {concept}")
        print(f"Reference:  {expected}")
        print(f"Generated:  {generate(model, tokenizer, concept, device, args.max_tokens)}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Train an experimental attention-LSTM on synthetic prompt pairs."
    )
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--train-limit", type=int, default=2000)
    parser.add_argument("--validation-limit", type=int, default=256)
    parser.add_argument("--samples", type=int, default=8)
    parser.add_argument("--epochs", type=int, default=1)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--max-tokens", type=int, default=96)
    parser.add_argument("--vocabulary-size", type=int, default=4096)
    parser.add_argument("--embedding-size", type=int, default=96)
    parser.add_argument("--hidden-size", type=int, default=128)
    parser.add_argument("--learning-rate", type=float, default=0.001)
    parser.add_argument("--teacher-forcing", type=float, default=0.5)
    parser.add_argument("--seed", type=int, default=550031)
    parser.add_argument("--write-readme-plot", action="store_true")
    return parser.parse_args()


if __name__ == "__main__":
    run(parse_args())
