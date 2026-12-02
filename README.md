
![Ecolens Logo](https://github.com/TherealArithmeticProgression/Ecolens/blob/master/0219380b-9c04-4815-a3ac-596a5c762b17.png)

# EcoLens 


A Manifest V3 browser extension with a Python/FastAPI backend for finding openly licensed images and reviewing their reuse details.

## Load in Chrome or Edge

1. Open the browser's extensions page and enable Developer mode.
2. Choose **Load unpacked** and select this folder. EcoLens opens in the browser's side panel, keeping the page visible beside it.
3. Configure and deploy the backend using the steps below.
4. Enter a prompt and select **Improve prompt / find images**. EcoLens classifies it with a rule-based heuristic and rewrites it as a concise image-making instruction, preserving the requested details.
5. Personal/edit prompts skip image-source search and show the improved prompt. Other prompts are searched across the selected Openverse, Wikimedia Commons, and Cleveland Museum of Art sources.
6. Select **Preview** on a result to inspect the full image without leaving the side panel. Select two results to compare their appearance, dimensions (when provided), and license details. Open source and license terms before reuse; copy the provided attribution when needed.

The side panel can be resized and moved to either side using the browser's side-panel controls. Closing and reopening EcoLens in the same browser session restores the current prompt, results, and comparison; session state is cleared when the browser session ends.

EcoLens bundles Space Grotesk for interface text and Fraunces for display headings. Both fonts are served locally under the SIL Open Font License, so the extension does not request fonts from an external service.

## Privacy

The entered prompt is sent to the EcoLens backend hosted on Render for rule-based classification, rewriting, and query planning. The rewrite turns fragments into direct instructions, preserves the user's details and requested medium, and adds only a few format-specific directions for logos and diagrams; it does not invent scene content or append generic composition, lighting, and palette slots. It is not AI-generated and does not infer missing creative details. Search-eligible prompts are decomposed into subject, action/setting, visual-style, and background facets; longer prompts also retain the original wording as a query. If the first search pass returns no results, a bounded deterministic fallback tries supported spelling variants and relaxes common color/size modifiers. The attempted query phrases and any detected visual-style filter are shown in the panel. Results are merged and ranked using their consistency across query variants and subject terms. Explicit illustration, artwork, and photography requests also apply Openverse's corresponding category filter; other selected catalogs still use their own text search. Prompts classified as personal/edit are not forwarded to image catalogs. This heuristic can misclassify prompts and is not a privacy or safety guarantee. The backend does not persist prompts. A small pattern-based check also runs locally and may warn about a few common personal details; it can miss sensitive text or image context, and a clean result does not mean a prompt is safe to share. Source preferences and reuse counts are stored locally by the browser extension.

The impact panel counts only results the user explicitly marks as reused instead of generating. It estimates 2.907 Wh per marked reuse from the mean image-generation inference energy reported by [Luccioni et al. (ACM FAccT 2024)](https://arxiv.org/abs/2311.16863), then estimates about 0.87 g CO2e using the study's AWS us-west-2 grid intensity of 297.6 g CO2e/kWh. This gross research-based proxy does not subtract EcoLens search/network energy or embodied hardware impacts; it is not a measurement of EcoLens use or an individual user's actual avoided emissions. Results vary by model, hardware, image settings, and electricity mix. The reuse count is stored locally in the extension.

The extension requests access to the EcoLens API and browser storage. Search drafts and results are kept in browser session storage so the panel can be closed and reopened without losing work; they are cleared when the browser session ends. Source preferences and reuse counts are stored locally by the browser extension. It does not read chat pages. The backend uses the Openverse API, Wikimedia Commons' MediaWiki API, and the Cleveland Museum of Art Open Access API. Cleveland Museum results are limited to records whose image assets are marked CC0; this is a curated museum collection, not a general digital-illustration library. Openverse and Wikimedia Commons can also return illustrations, prints, diagrams, vectors, and other non-photographic images when the prompt asks for them. EcoLens does not query Openclipart directly because its advertised v2 beta API is not a dependable self-serve integration; some Openclipart works may still appear through Openverse or Wikimedia Commons where indexed. Always verify the original license and source before reuse. See [Openverse API docs](https://api.openverse.org/v1/), [Openverse authentication and throttling](https://docs.openverse.org/api/reference/authentication_and_throttling.html), [Wikimedia Commons API: Search](https://www.mediawiki.org/wiki/API:Search), [API: Imageinfo](https://www.mediawiki.org/wiki/API:Imageinfo), [Cleveland Museum of Art Open Access API](https://openaccess-api.clevelandart.org/), [Openclipart](https://openclipart.org/), and [WordPress/openverse#1755](https://github.com/WordPress/openverse/issues/1755).

## Python backend and OOP design

- See [OOPS.md](OOPS.md) for a fuller explanation of how the backend applies the four OOP principles.
- `ImageSearchProvider` defines the abstract `search` contract (abstraction) in `backend/app/providers.py`.
- `OpenverseImageSearchProvider`, `WikimediaCommonsImageSearchProvider`, and `ClevelandMuseumOpenAccessProvider` inherit that contract and implement it (inheritance).
- `ImageSearchService` calls selected implementations through the shared interface, so it does not depend on a concrete provider (polymorphism).
- `Prompt` and `IntentClassifier` model the prompt and classify it as personal/edit, commonly depicted, or novel using a small keyword heuristic.
- `PromptTemplate` defines the prompt-rewriting contract; task-specific templates produce concise instructions for edits, visual mediums, logos, diagrams, and general image requests. `PromptImprovementService` selects and applies a rule-based rewrite.
- Provider clients and the service's provider mapping use underscore-prefixed, internal-by-convention attributes; callers use their public methods. `ImageResult` is the validated, normalized metadata boundary (encapsulation).

### Deploy to Render

The API is live at [https://ecolens-8mvu.onrender.com](https://ecolens-8mvu.onrender.com), with its health check at [https://ecolens-8mvu.onrender.com/health](https://ecolens-8mvu.onrender.com/health). The extension is configured to use this service.

To deploy it yourself, connect this repository in Render and create a Python web service using the settings in `render.yaml`. You can create the service manually; using a Render Blueprint is optional.

The API is public and has no user authentication in this MVP. CORS is not authentication; use provider-side rate limits/monitoring and add an access-control strategy before treating this as a production service. Render's free service may sleep when idle, so the first search after a quiet period can take longer.

If prompt improvement returns 404 while `/health` is healthy, redeploy the latest `master` commit on Render. The prompt-improvement route is part of the backend, but an older deployed build may not expose it yet.

## Tests

Run `npm test` with Node.js. On Windows, create a Python virtual environment and run the backend tests with:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s backend\tests
```

The focused tests cover prompt classification and templates, local privacy warnings, API response handling, license and attribution details, duplicate or overlapping searches, provider behavior, source selection, partial source failures, and API validation.

## Optional local SigLIP 2 benchmark

The optional benchmark compares EcoLens' source ordering with local SigLIP 2 reranking. It uses 50 generic prompts and up to 8 candidates per prompt from Openverse, Wikimedia Commons, and the Cleveland Museum of Art. Search candidates are fetched from the configured EcoLens API; relevance labels are reviewed by a person before ranking metrics are calculated.

Install the optional dependencies in the Python virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-benchmark.txt
```

Collect candidates and open `benchmarks\siglip2\generated\review.html` in a browser. Rate every image as `0` (irrelevant), `1` (partially relevant), or `2` (clearly relevant), then download `labels.csv` into the same `generated` folder. Candidate search uses the deployed API by default; set `ECOLENS_API_BASE_URL` or pass `--base-url` to use another backend.

Run the model locally after completing the labels:

```powershell
.\.venv\Scripts\python.exe benchmarks\siglip2\run.py --labels benchmarks\siglip2\generated\labels.csv --device cpu
```

The first run downloads the model from Hugging Face Hub and caches it on this machine; model inference does not use a hosted inference endpoint. The CPU option is intentionally explicit, and the model's first load includes the download if it is not already cached. The script writes rankings, timing details, image-load errors, and (when labels are supplied) Hit@5, MRR@5, and nDCG@5 under `benchmarks\siglip2\generated\`. Quality metrics compare baseline and SigLIP ordering over the same successfully loaded thumbnails; failed thumbnail loads are reported separately. Do not treat cosine similarity as a calibrated confidence score or interpret metrics as evidence of user benefit. Review labels first, and treat results as a small exploratory benchmark rather than a user study. Generated files and cached thumbnails are git-ignored.

A license-aware local image-and-embedding index is a future-work option for semantic retrieval beyond the keyword indexes exposed by current providers. The current fallback is deterministic and bounded; it does not invent arbitrary subject synonyms or search provider catalogs that their APIs do not return.

## Experimental prompt-refinement LSTM

`benchmarks\prompt_refinement\train.py` is an isolated architecture smoke test; it does not replace or connect to the production prompt refiner. It uses a one-layer encoder-decoder LSTM with Bahdanau attention and a 4,096-token byte-level BPE tokenizer. Embeddings are learned from the experiment data. The default run trains on only 2,000 rows and prints held-out generations for manual inspection.

The selected source, [Synthetic Text-to-Image Prompt Pairs](https://huggingface.co/datasets/synthdataq9x260918/synthetic-text-to-image-prompts-100k), is explicitly synthetic and licensed CC BY 4.0. Its `Aesthetic_Concept` → `Full_Prompt_String` fields are only a rough proxy for user prompt refinement; the dataset is formulaic and makes no quality claims. Manual review found repeated stock phrases such as “crisp material detail” and “polished commercial finish.” It also has only 10 distinct concepts across 100,000 rows: 8 in train, 1 in validation, and 1 in test. Therefore the held-out split cannot measure generalization to new prompt concepts. Treat results as an architecture smoke test, not evidence that the model improves real user prompts. The script removes the synthetic variant ID from targets but otherwise trains on the dataset's style-heavy wording. Retain the dataset attribution and license if redistributing derived artifacts.

Install the optional dependencies and inspect a reproducible sample from the held-out test split:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-prompt-refinement.txt
.\.venv\Scripts\python.exe benchmarks\prompt_refinement\train.py --audit-only --samples 20
```

Reproduce the two-epoch run below and refresh the embedded README plot:

```powershell
.\.venv\Scripts\python.exe benchmarks\prompt_refinement\train.py `
  --train-limit 10000 --validation-limit 512 --epochs 2 `
  --samples 3 --max-tokens 64 --vocabulary-size 2048 `
  --batch-size 64 --write-readme-plot
```

The run writes epoch metrics to `benchmarks\prompt_refinement\generated\loss-history.json` and a PNG curve beside it. `--write-readme-plot` also updates the tracked SVG shown here. Model/tokenizer outputs remain git-ignored. Do not treat lower token loss as proof of faithful prompt refinement.

![Training and validation loss for the two-epoch LSTM smoke test](./benchmarks/prompt_refinement/loss_curve.svg)

In this CPU run, training loss fell from 2.96 to 0.78, while validation loss only moved from 3.47 to 3.13. Held-out generations repeatedly substituted an unrelated concept (“editorial botanical portrait”) for the input (“high-fashion studio portrait”). The plot visualizes this run's fit gap; it does not establish that classical ML approaches are inherently unsuitable. Here, the tiny concept variety and formulaic targets are major limitations, and the model is not suitable for EcoLens.

## User validation

No user study has been run yet. Test the extension with people who create images for real tasks. Ask them to find a suitable image, explain its license and attribution obligations in their own words, and decide whether they would use it instead of generating an image. Record task completion, time, license comprehension, image choice, and reasons for rejecting a result. Do not treat stated preference alone as evidence of avoided generation.
