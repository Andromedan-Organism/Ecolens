import argparse
import csv
import html
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlparse

import httpx


ROOT = Path(__file__).resolve().parents[2]
PROMPTS_PATH = ROOT / "benchmarks" / "siglip2" / "prompts.json"
OUTPUT_DIR = ROOT / "benchmarks" / "siglip2" / "generated"
PROMPT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
REVIEW_GRADES = (
    ("0", "0 — irrelevant"),
    ("1", "1 — partially relevant"),
    ("2", "2 — clearly relevant"),
)


def is_https_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.hostname) and not parsed.username


def load_prompts(path: Path) -> list[dict[str, str]]:
    prompts = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(prompts, list) or not prompts:
        raise ValueError(f"{path} must contain a non-empty JSON list")

    seen_ids: set[str] = set()
    for item in prompts:
        if not isinstance(item, dict):
            raise ValueError("Every prompt entry must be an object")
        query_id = item.get("id")
        prompt = item.get("prompt")
        if (
            not isinstance(query_id, str)
            or not PROMPT_ID_PATTERN.fullmatch(query_id)
            or query_id in seen_ids
        ):
            raise ValueError(f"Invalid or duplicate prompt id: {query_id!r}")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(f"Prompt {query_id} must have non-empty text")
        seen_ids.add(query_id)
    return prompts


def review_page(prompts: list[dict[str, str]], candidates: list[dict[str, str]]) -> str:
    candidates_by_query: dict[str, list[dict[str, str]]] = {}
    for candidate in candidates:
        candidates_by_query.setdefault(candidate["query_id"], []).append(candidate)

    sections = []
    for prompt in prompts:
        query_id = html.escape(prompt["id"], quote=True)
        prompt_text = html.escape(prompt["prompt"])
        cards = []
        for candidate in candidates_by_query.get(prompt["id"], []):
            candidate_id = html.escape(candidate["candidate_id"], quote=True)
            thumbnail_url = html.escape(candidate["thumbnail_url"], quote=True)
            source_url = html.escape(candidate["source_url"], quote=True)
            title = html.escape(candidate["title"])
            source = html.escape(candidate["source"])
            rank = html.escape(candidate["baseline_rank"])
            options = "\n".join(
                f'<option value="{value}">{label}</option>'
                for value, label in REVIEW_GRADES
            )
            cards.append(
                f"""
                <article class="card">
                  <img src="{thumbnail_url}" alt="{title}" loading="lazy">
                  <div class="card-info">
                    <strong>Baseline rank {rank}: {title}</strong>
                    <span>{source}</span>
                    <a href="{source_url}" target="_blank" rel="noopener noreferrer">Open source</a>
                    <label>Relevance
                      <select data-candidate-id="{candidate_id}">
                        <option value="">Choose a rating</option>
                        {options}
                      </select>
                    </label>
                  </div>
                </article>
                """
            )
        content = "\n".join(cards) or "<p>No candidates returned for this query.</p>"
        sections.append(
            f"""
            <section class="query" id="{query_id}">
              <h2>{query_id}: {prompt_text}</h2>
              <div class="cards">{content}</div>
            </section>
            """
        )

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>EcoLens SigLIP 2 relevance review</title>
  <style>
    body {{ margin: 0; padding: 20px; color: #173c32; background: #f4f8f5; font: 14px/1.5 system-ui, sans-serif; }}
    header {{ position: sticky; top: 0; z-index: 1; padding: 12px; border: 1px solid #23755b; background: #fff; }}
    header p {{ margin: 4px 0; }}
    .query {{ margin: 18px 0; padding: 12px; border: 1px solid #91b4a4; background: #fff; }}
    .query h2 {{ margin: 0 0 10px; font-size: 17px; }}
    .cards {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }}
    .card {{ overflow: hidden; border: 1px solid #c4d8cd; }}
    .card img {{ display: block; width: 100%; height: 160px; object-fit: contain; background: #e8f2ec; }}
    .card-info {{ display: grid; gap: 5px; padding: 8px; }}
    .card-info span {{ color: #61756b; }}
    .card-info label {{ display: grid; gap: 3px; }}
    button {{ padding: 8px 12px; color: #fff; background: #164b3b; border: 0; cursor: pointer; }}
    #status {{ margin-left: 8px; }}
  </style>
</head>
<body>
  <header>
    <strong>Rate candidate relevance before seeing model rankings</strong>
    <p>0 = irrelevant; 1 = partly relevant; 2 = clearly relevant to the prompt. Rate the image itself, not its license or source.</p>
    <button id="download-labels" type="button">Download labels.csv</button>
    <span id="status" role="status"></span>
  </header>
  <main>
    {"".join(sections)}
  </main>
  <script>
    document.getElementById("download-labels").addEventListener("click", () => {{
      const selects = [...document.querySelectorAll("select[data-candidate-id]")];
      const unlabeled = selects.filter((select) => !select.value);
      const status = document.getElementById("status");
      if (unlabeled.length) {{
        status.textContent = `${{unlabeled.length}} candidate(s) still need a rating.`;
        unlabeled[0].focus();
        return;
      }}
      const rows = ["candidate_id,relevance", ...selects.map((select) =>
        `${{select.dataset.candidateId}},${{select.value}}`
      )];
      const blob = new Blob([rows.join("\\r\\n")], {{ type: "text/csv;charset=utf-8" }});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "labels.csv";
      link.click();
      URL.revokeObjectURL(link.href);
      status.textContent = "Labels downloaded.";
    }});
  </script>
</body>
</html>
"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fetch EcoLens candidates and create a human relevance-review page."
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("ECOLENS_API_BASE_URL", "https://ecolens-8mvu.onrender.com"),
        help="EcoLens API base URL (default: ECOLENS_API_BASE_URL or the deployed API)",
    )
    parser.add_argument("--prompts", type=Path, default=PROMPTS_PATH)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--per-query", type=int, default=8)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    if not 1 <= args.per_query <= 12:
        parser.error("--per-query must be between 1 and 12")
    if args.delay < 0:
        parser.error("--delay must not be negative")

    prompts = load_prompts(args.prompts)
    base_url = args.base_url.rstrip("/")
    candidates: list[dict[str, str]] = []
    query_status: list[dict[str, str]] = []
    headers = {"User-Agent": "EcoLens-SigLIP2-Benchmark/1.0"}

    with httpx.Client(timeout=args.timeout, headers=headers) as client:
        for index, prompt in enumerate(prompts):
            started = time.perf_counter()
            response = client.post(
                f"{base_url}/api/search",
                json={
                    "query": prompt["prompt"],
                    "sources": ["openverse", "wikimedia", "clevelandart"],
                },
            )
            response.raise_for_status()
            payload = response.json()
            results = payload.get("results")
            if not isinstance(results, list):
                raise ValueError(f"Search response for {prompt['id']} has no results list")
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            query_status.append(
                {
                    "query_id": prompt["id"],
                    "prompt": prompt["prompt"],
                    "result_count": str(min(len(results), args.per_query)),
                    "search_ms": str(elapsed_ms),
                    "warnings": " | ".join(payload.get("warnings", [])),
                }
            )

            for rank, result in enumerate(results[: args.per_query], start=1):
                thumbnail_url = str(result.get("thumbnail") or "")
                source_url = str(result.get("source_url") or "")
                if not is_https_url(thumbnail_url):
                    print(
                        f"Skipping non-HTTPS thumbnail for {prompt['id']} rank {rank}",
                        file=sys.stderr,
                    )
                    continue
                if urlparse(source_url).scheme not in {"http", "https"}:
                    print(
                        f"Skipping invalid source URL for {prompt['id']} rank {rank}",
                        file=sys.stderr,
                    )
                    continue
                candidates.append(
                    {
                        "candidate_id": f"{prompt['id']}-r{rank:02d}",
                        "query_id": prompt["id"],
                        "prompt": prompt["prompt"],
                        "baseline_rank": str(rank),
                        "title": str(result.get("title") or "Untitled image"),
                        "source": str(result.get("source") or "Unknown source"),
                        "license": str(result.get("license") or "License not listed"),
                        "source_url": source_url,
                        "thumbnail_url": thumbnail_url,
                    }
                )
            print(
                f"{prompt['id']}: {len(results)} candidates returned in {elapsed_ms:.0f} ms",
                flush=True,
            )
            if index + 1 < len(prompts):
                time.sleep(args.delay)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    candidate_fields = [
        "candidate_id",
        "query_id",
        "prompt",
        "baseline_rank",
        "title",
        "source",
        "license",
        "source_url",
        "thumbnail_url",
    ]
    with (args.output_dir / "candidates.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as file:
        writer = csv.DictWriter(file, fieldnames=candidate_fields)
        writer.writeheader()
        writer.writerows(candidates)
    with (args.output_dir / "query-status.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["query_id", "prompt", "result_count", "search_ms", "warnings"],
        )
        writer.writeheader()
        writer.writerows(query_status)
    (args.output_dir / "review.html").write_text(
        review_page(prompts, candidates),
        encoding="utf-8",
    )
    print(f"Prepared {len(candidates)} candidates from {len(prompts)} prompts.")
    print(f"Review and label candidates in {args.output_dir / 'review.html'}")


if __name__ == "__main__":
    main()
