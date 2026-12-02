import torch
from torch import nn
from torch.nn.utils.rnn import pad_packed_sequence, pack_padded_sequence


class AttentiveSeq2Seq(nn.Module):
    """Small encoder-decoder LSTM with additive attention."""

    def __init__(
        self,
        vocabulary_size: int,
        padding_id: int,
        embedding_size: int = 96,
        hidden_size: int = 128,
    ) -> None:
        super().__init__()
        self.padding_id = padding_id
        self.embedding = nn.Embedding(
            vocabulary_size,
            embedding_size,
            padding_idx=padding_id,
        )
        self.encoder = nn.LSTM(embedding_size, hidden_size, batch_first=True)
        self.encoder_projection = nn.Linear(hidden_size, hidden_size, bias=False)
        self.decoder_projection = nn.Linear(hidden_size, hidden_size, bias=False)
        self.attention_score = nn.Linear(hidden_size, 1, bias=False)
        self.decoder = nn.LSTM(embedding_size + hidden_size, hidden_size, batch_first=True)
        self.output_projection = nn.Linear(hidden_size * 2, vocabulary_size)

    def encode(
        self,
        source: torch.Tensor,
        source_lengths: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        embedded = self.embedding(source)
        packed = pack_padded_sequence(
            embedded,
            source_lengths.cpu(),
            batch_first=True,
            enforce_sorted=False,
        )
        packed_outputs, (hidden, cell) = self.encoder(packed)
        outputs, _ = pad_packed_sequence(
            packed_outputs,
            batch_first=True,
            total_length=source.shape[1],
        )
        positions = torch.arange(source.shape[1], device=source.device)
        source_mask = positions.unsqueeze(0) < source_lengths.to(source.device).unsqueeze(1)
        return outputs, hidden, cell, source_mask

    def decode_step(
        self,
        previous_token: torch.Tensor,
        hidden: torch.Tensor,
        cell: torch.Tensor,
        encoder_outputs: torch.Tensor,
        source_mask: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        query = self.decoder_projection(hidden[-1]).unsqueeze(1)
        scores = self.attention_score(
            torch.tanh(self.encoder_projection(encoder_outputs) + query)
        ).squeeze(-1)
        scores = scores.masked_fill(~source_mask, torch.finfo(scores.dtype).min)
        weights = torch.softmax(scores, dim=-1)
        context = torch.bmm(weights.unsqueeze(1), encoder_outputs)

        decoder_input = torch.cat(
            (self.embedding(previous_token).unsqueeze(1), context),
            dim=-1,
        )
        decoder_output, (hidden, cell) = self.decoder(decoder_input, (hidden, cell))
        logits = self.output_projection(
            torch.cat((decoder_output, context), dim=-1).squeeze(1)
        )
        return logits, hidden, cell

    def forward(
        self,
        source: torch.Tensor,
        source_lengths: torch.Tensor,
        target: torch.Tensor,
        teacher_forcing_ratio: float = 1.0,
    ) -> torch.Tensor:
        encoder_outputs, hidden, cell, source_mask = self.encode(source, source_lengths)
        previous_token = target[:, 0]
        step_logits = []

        for step in range(1, target.shape[1]):
            logits, hidden, cell = self.decode_step(
                previous_token,
                hidden,
                cell,
                encoder_outputs,
                source_mask,
            )
            step_logits.append(logits)
            if step < target.shape[1] - 1 and torch.rand(()) < teacher_forcing_ratio:
                previous_token = target[:, step]
            else:
                previous_token = logits.argmax(dim=-1)

        return torch.stack(step_logits, dim=1)
