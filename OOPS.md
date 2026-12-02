# Object-Oriented Programming in EcoLens

EcoLens uses object-oriented design mainly in its Python backend. The browser
extension's JavaScript is organized around functions and event handlers rather
than a class hierarchy.

## Prompt classification and improvement

`Prompt` carries the user's text and its `PromptIntent`. `IntentClassifier`
uses a small keyword heuristic to classify prompts as personal/edit, commonly
depicted, or novel. It is not a machine-learning intent model and can
misclassify ambiguous prompts.

`PromptTemplate` defines the contract for rewriting a request as a concise
image-making instruction. Implementations preserve the user's details, turn
fragments into direct instructions, and add a small number of useful
format-specific directions for logos and diagrams. They do not append generic
composition, lighting, palette, and aspect-ratio slots or invent scene details.
`PromptImprovementService` selects a rewrite based on the request. Personal/edit
prompts remain edit instructions and bypass image-source search. The rewrites
are deterministic; they do not call an LLM.

## Abstraction

`ImageSearchProvider` in `backend/app/providers.py` is an abstract base class.
Its abstract `search(query, limit, category=None)` method defines the operation
every image provider supports; providers that support visual-style filtering can
use the optional category without exposing their API details.
`PromptTemplate` also abstracts how each prompt type is rewritten.
`ImageSearchService` can therefore request image results without knowing how
each provider makes its HTTP request or interprets a response.

## Inheritance

`OpenverseImageSearchProvider`, `WikimediaCommonsImageSearchProvider`, and
`ClevelandMuseumOpenAccessProvider` inherit from `ImageSearchProvider` and
implement its `search` contract. The
Wikimedia provider also inherits from Python's `HTMLParser` through the private
`_TextExtractor` helper, which extracts readable text from HTML-formatted
metadata. The prompt template classes inherit from `PromptTemplate` and
provide different task-specific rewrites.

## Polymorphism

The application creates both provider implementations and passes them to
`ImageSearchService` as a mapping of `ImageSearchProvider` instances. The
service calls `search` on the selected provider through that shared contract.
The same call works with any selected implementation, while each provider performs
its own source-specific request and result conversion. This is runtime
polymorphism: the selected implementation determines the behavior.
`PromptImprovementService` uses the same idea when it selects a
`PromptTemplate` implementation and applies its rewrite.

## Encapsulation

Each provider keeps its HTTP client in `_client`, and the service keeps its
provider mapping in `_providers`. The leading underscore marks these attributes
as internal by Python convention; it is not strict access control. Callers use
public operations such as `search` instead of managing those details.

Provider-specific parsing and normalization are kept inside provider methods.
All providers return `ImageResult` objects, whose Pydantic model validates the
common result shape. `SearchRequest` similarly validates API input, and
`SearchResponse` defines the result, warning, and generated search-phrase
shape. These boundaries keep source/API details separate from the rest of the
application.

## Where to look

- `backend/app/providers.py`: provider abstraction, implementations, and
  source-specific parsing.
- `backend/app/prompting.py`: intent classifier, prompt templates, and
  improvement service.
- `backend/app/services.py`: concise query planning, provider fan-out, relevance ranking, and merging.
- `backend/app/models.py`: validated request, result, and response models.
- `backend/app/main.py`: provider construction and injection into the service.
