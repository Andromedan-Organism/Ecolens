import argparse
import csv
import hashlib
import ipaddress
import json
import math
from pathlib import Path
import sys
import time
from urllib.parse import urljoin, urlsplit


ROOT = Path(__file__).resolve().parents[2]
PROMPTS_PATH = ROOT / "benchmarks" / "siglip2" / "prompts.json"
OUTPUT_DIR = ROOT / "benchmarks" / "siglip2" / "generated"
MODEL_ID = "google/siglip2-base-patch16-224"
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def validate_image_url(value: str) -> None:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        raise ValueError("only public HTTPS image URLs are supported")
    hostname = parsed.hostname.lower()
    if hostname == "localhost" or hostname.endswith(".localhost"):
        raise ValueError("local hostnames are not allowed")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return
    if not address.is_global:
        raise ValueError("non-public IP addresses are not allowed")


def download_image(url: str, cache_path: Path, client, max_bytes: int) -> Path:
    import httpx

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        return cache_path

    temporary_path = cache_path.with_suffix(".part")
    current_url = url
    try:
        for _ in range(6):
            validate_image_url(current_url)
            with client.stream(
                "GET",
                current_url,
                follow_redirects=False,
                timeout=httpx.Timeout(30.0),
            ) as response:
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("image redirect had no location")
                    current_url = urljoin(current_url, location)
                    continue
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > max_bytes:
                    raise ValueError(f"image exceeds {max_bytes} byte limit")
                total_bytes = 0
                with temporary_path.open("wb") as file:
                    for chunk in response.iter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > max_bytes:
                            raise ValueError(f"image exceeds {max_bytes} byte limit")
                        file.write(chunk)
            temporary_path.replace(cache_path)
            return cache_path
        raise ValueError("image exceeded redirect limit")
    except (OSError, ValueError, httpx.HTTPError):
        temporary_path.unlink(missing_ok=True)
        raise


def load_rgb_image(path: Path):
    from PIL import Image

    with Image.open(path) as image:
        image.load()
        return image.convert("RGB")


def pooled_features(output, torch, modality: str):
    if isinstance(output, torch.Tensor):
        return output
    features = getattr(output, "pooler_output", None)
    if isinstance(features, torch.Tensor):
        return features
    raise TypeError(f"SigLIP 2 returned no pooled {modality} features")


def metrics_at_k(
    query_ids: list[str],
    ranked_ids_by_query: dict[str, list[str]],
    candidate_ids_by_query: dict[str, list[str]],
    relevance: dict[str, int],
    cutoff: int = 5,
) -> dict[str, float | int]:
    if cutoff < 1:
        raise ValueError("cutoff must be positive")
    if not query_ids:
        raise ValueError("at least one query is required")

    hits = 0
    reciprocal_ranks = []
    ndcg_values = []
    for query_id in query_ids:
        ranked = ranked_ids_by_query.get(query_id, [])
        top_results = ranked[:cutoff]
        top_grades = [relevance.get(candidate_id, 0) for candidate_id in top_results]
        hits += int(any(grade > 0 for grade in top_grades))

        reciprocal_rank = 0.0
        for rank, grade in enumerate(top_grades, start=1):
            if grade > 0:
                reciprocal_rank = 1 / rank
                break
        reciprocal_ranks.append(reciprocal_rank)

        def dcg(grades: list[int]) -> float:
            return sum(
                (2**grade - 1) / math.log2(rank + 1)
                for rank, grade in enumerate(grades, start=1)
            )

        ideal_grades = sorted(
            (relevance.get(candidate_id, 0) for candidate_id in candidate_ids_by_query.get(query_id, [])),
            reverse=True,
        )[:cutoff]
        ideal_dcg = dcg(ideal_grades)
        ndcg_values.append(dcg(top_grades) / ideal_dcg if ideal_dcg else 0.0)

    query_count = len(query_ids)
    return {
        f"hit_rate_at_{cutoff}": hits / query_count,
        f"mrr_at_{cutoff}": sum(reciprocal_ranks) / query_count,
        f"ndcg_at_{cutoff}": sum(ndcg_values) / query_count,
        "query_count": query_count,
    }


def read_labels(path: Path, candidate_ids: set[str]) -> dict[str, int]:
    rows = load_csv(path)
    labels: dict[str, int] = {}
    for row in rows:
        candidate_id = row.get("candidate_id", "").strip()
        value = row.get("relevance", "").strip()
        if not candidate_id or value not in {"0", "1", "2"}:
            raise ValueError("labels.csv must contain candidate_id and relevance (0, 1, or 2)")
        if candidate_id in labels:
            raise ValueError(f"duplicate label for candidate {candidate_id}")
        labels[candidate_id] = int(value)

    missing = candidate_ids - labels.keys()
    unknown = labels.keys() - candidate_ids
    if missing or unknown:
        details = []
        if missing:
            details.append(f"{len(missing)} candidates are unlabeled")
        if unknown:
            details.append(f"{len(unknown)} labels reference unknown candidates")
        raise ValueError("; ".join(details))
    return labels


def load_runtime(device_request: str, torch_threads: int):
    import torch
    from transformers import AutoModel, AutoProcessor

    if device_request == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is not available")
    device = (
        "cuda"
        if device_request == "auto" and torch.cuda.is_available()
        else "cpu" if device_request == "auto" else device_request
    )
    if device == "cpu":
        torch.set_num_threads(torch_threads)
    return torch, AutoModel, AutoProcessor, device


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run local SigLIP 2 reranking and compare it with source order."
    )
    parser.add_argument("--candidates", type=Path, default=OUTPUT_DIR / "candidates.csv")
    parser.add_argument("--prompts", type=Path, default=PROMPTS_PATH)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--model-id", default=MODEL_ID)
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--torch-threads", type=int, default=4)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--max-image-mb", type=int, default=5)
    args = parser.parse_args()

    if min(args.batch_size, args.torch_threads, args.top_k, args.max_image_mb) < 1:
        parser.error("--batch-size, --torch-threads, --top-k, and --max-image-mb must be positive")

    prompts = json.loads(args.prompts.read_text(encoding="utf-8"))
    if not isinstance(prompts, list) or not prompts:
        raise ValueError(f"{args.prompts} must contain a non-empty JSON list")
    prompt_ids = [item["id"] for item in prompts]
    prompt_texts = [item["prompt"] for item in prompts]
    if len(set(prompt_ids)) != len(prompt_ids):
        raise ValueError("prompt ids must be unique")
    prompt_index = {query_id: index for index, query_id in enumerate(prompt_ids)}

    candidates = load_csv(args.candidates)
    candidate_ids: set[str] = set()
    candidates_by_query: dict[str, list[dict[str, str]]] = {
        query_id: [] for query_id in prompt_ids
    }
    for row in candidates:
        candidate_id = row.get("candidate_id", "").strip()
        query_id = row.get("query_id", "").strip()
        if not candidate_id or candidate_id in candidate_ids:
            raise ValueError(f"missing or duplicate candidate id: {candidate_id!r}")
        if query_id not in candidates_by_query:
            raise ValueError(f"candidate {candidate_id} refers to unknown query {query_id!r}")
        row["baseline_rank"] = str(int(row["baseline_rank"]))
        candidate_ids.add(candidate_id)
        candidates_by_query[query_id].append(row)
    if not candidates:
        raise ValueError("no candidates found; run prepare.py first")

    relevance = read_labels(args.labels, candidate_ids) if args.labels else None
    torch, auto_model, auto_processor, device = load_runtime(
        args.device,
        args.torch_threads,
    )
    model_started = time.perf_counter()
    processor = auto_processor.from_pretrained(args.model_id)
    model = auto_model.from_pretrained(args.model_id).to(device).eval()
    model_load_seconds = time.perf_counter() - model_started

    text_started = time.perf_counter()
    text_inputs = processor(
        text=prompt_texts,
        padding="max_length",
        max_length=64,
        truncation=True,
        return_tensors="pt",
    )
    text_inputs = {key: value.to(device) for key, value in text_inputs.items()}
    with torch.inference_mode():
        text_features = pooled_features(
            model.get_text_features(**text_inputs),
            torch,
            "text",
        )
        text_features = torch.nn.functional.normalize(text_features, dim=-1)
    text_encoding_seconds = time.perf_counter() - text_started

    unique_urls: dict[str, dict[str, str]] = {}
    for row in candidates:
        unique_urls.setdefault(row["thumbnail_url"], row)
    image_rows = list(unique_urls.values())
    image_vectors = {}
    image_errors = []
    image_cache = args.output_dir / "image-cache"
    image_cache.mkdir(parents=True, exist_ok=True)
    max_bytes = args.max_image_mb * 1024 * 1024
    image_download_seconds = 0.0
    image_encoding_seconds = 0.0
    scored_images = 0

    import httpx

    with httpx.Client(
        headers={"User-Agent": "EcoLens-SigLIP2-Benchmark/1.0"},
        timeout=30.0,
    ) as client:
        for offset in range(0, len(image_rows), args.batch_size):
            batch_rows = image_rows[offset : offset + args.batch_size]
            batch_images = []
            encodable_rows = []
            for row in batch_rows:
                cache_key = hashlib.sha256(row["thumbnail_url"].encode("utf-8")).hexdigest()
                cache_path = image_cache / f"{cache_key}.image"
                download_started = time.perf_counter()
                try:
                    image_path = download_image(
                        row["thumbnail_url"],
                        cache_path,
                        client,
                        max_bytes,
                    )
                    image = load_rgb_image(image_path)
                except (httpx.HTTPError, OSError, ValueError) as error:
                    cache_path.unlink(missing_ok=True)
                    image_errors.append(
                        {
                            "candidate_id": row["candidate_id"],
                            "thumbnail_url": row["thumbnail_url"],
                            "error": str(error),
                        }
                    )
                    print(
                        f"Could not load {row['candidate_id']}: {error}",
                        file=sys.stderr,
                    )
                    continue
                image_download_seconds += time.perf_counter() - download_started
                batch_images.append(image)
                encodable_rows.append(row)

            if not batch_images:
                continue
            encoding_started = time.perf_counter()
            image_inputs = processor(images=batch_images, return_tensors="pt")
            image_inputs = {key: value.to(device) for key, value in image_inputs.items()}
            with torch.inference_mode():
                image_features = pooled_features(
                    model.get_image_features(**image_inputs),
                    torch,
                    "image",
                )
                image_features = torch.nn.functional.normalize(image_features, dim=-1)
            image_encoding_seconds += time.perf_counter() - encoding_started
            scored_images += len(encodable_rows)
            for index, row in enumerate(encodable_rows):
                image_vectors[row["thumbnail_url"]] = image_features[index].cpu()
            for image in batch_images:
                image.close()

    if scored_images == 0:
        raise RuntimeError("No candidate thumbnails could be loaded; check URLs and network access")

    scores: dict[str, float] = {}
    for row in candidates:
        image_vector = image_vectors.get(row["thumbnail_url"])
        if image_vector is None:
            continue
        query_vector = text_features[prompt_index[row["query_id"]]].cpu()
        scores[row["candidate_id"]] = float(torch.dot(image_vector, query_vector).item())

    ranked_ids_by_query: dict[str, list[str]] = {}
    baseline_ids_by_query: dict[str, list[str]] = {}
    ranked_rows = []
    for query_id, query_candidates in candidates_by_query.items():
        baseline = sorted(query_candidates, key=lambda row: int(row["baseline_rank"]))
        reranked = sorted(
            query_candidates,
            key=lambda row: (
                row["candidate_id"] not in scores,
                -scores.get(row["candidate_id"], float("-inf")),
                int(row["baseline_rank"]),
            ),
        )
        baseline_ids_by_query[query_id] = [row["candidate_id"] for row in baseline]
        ranked_ids_by_query[query_id] = [row["candidate_id"] for row in reranked]
        for rank, row in enumerate(reranked, start=1):
            ranked_rows.append(
                {
                    "query_id": query_id,
                    "prompt": row["prompt"],
                    "candidate_id": row["candidate_id"],
                    "baseline_rank": row["baseline_rank"],
                    "siglip_rank": str(rank),
                    "similarity_score": (
                        f"{scores[row['candidate_id']]:.6f}"
                        if row["candidate_id"] in scores
                        else ""
                    ),
                    "relevance": str(relevance[row["candidate_id"]]) if relevance else "",
                    "title": row["title"],
                    "source": row["source"],
                    "source_url": row["source_url"],
                    "thumbnail_url": row["thumbnail_url"],
                }
            )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    ranking_path = args.output_dir / "siglip-rankings.csv"
    with ranking_path.open("w", newline="", encoding="utf-8-sig") as file:
        fields = [
            "query_id",
            "prompt",
            "candidate_id",
            "baseline_rank",
            "siglip_rank",
            "similarity_score",
            "relevance",
            "title",
            "source",
            "source_url",
            "thumbnail_url",
        ]
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(ranked_rows)

    summary = {
        "model_id": args.model_id,
        "device": device,
        "torch_version": torch.__version__,
        "query_count": len(prompts),
        "candidate_count": len(candidates),
        "unique_thumbnail_count": len(image_rows),
        "scored_thumbnail_count": scored_images,
        "thumbnail_errors": image_errors,
        "model_load_seconds": round(model_load_seconds, 3),
        "text_encoding_seconds": round(text_encoding_seconds, 3),
        "image_download_and_decode_seconds": round(image_download_seconds, 3),
        "image_encoding_seconds": round(image_encoding_seconds, 3),
        "quality_metrics": None,
    }
    if relevance is not None:
        evaluated_ids_by_query = {
            query_id: [
                row["candidate_id"]
                for row in rows
                if row["candidate_id"] in scores
            ]
            for query_id, rows in candidates_by_query.items()
        }
        summary["quality_metrics"] = {
            "baseline_order": metrics_at_k(
                prompt_ids,
                {
                    query_id: [
                        candidate_id
                        for candidate_id in candidate_ids
                        if candidate_id in scores
                    ]
                    for query_id, candidate_ids in baseline_ids_by_query.items()
                },
                evaluated_ids_by_query,
                relevance,
                args.top_k,
            ),
            "siglip_order": metrics_at_k(
                prompt_ids,
                {
                    query_id: [
                        candidate_id
                        for candidate_id in candidate_ids
                        if candidate_id in scores
                    ]
                    for query_id, candidate_ids in ranked_ids_by_query.items()
                },
                evaluated_ids_by_query,
                relevance,
                args.top_k,
            ),
        }
    summary_path = args.output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Rankings written to {ranking_path}")
    print(f"Summary written to {summary_path}")
    if relevance is None:
        print("No labels supplied: timing and ranking output only; no quality metrics computed.")
    else:
        print(json.dumps(summary["quality_metrics"], indent=2))


if __name__ == "__main__":
    main()
