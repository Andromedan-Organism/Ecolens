import asyncio
from collections.abc import Mapping
import re
from urllib.parse import urlsplit, urlunsplit

from backend.app.models import ImageResult, SearchResponse
from backend.app.providers import ImageSearchProvider, ProviderError


_QUERY_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "background", "be", "but", "by",
    "can", "could", "create", "depict", "depicting", "draw", "drawing",
    "find", "for", "from", "generate", "have", "has", "in", "image",
    "include", "it", "its", "make", "me", "must", "need", "of", "on",
    "or", "picture", "photo", "photograph", "please", "show", "showing",
    "should", "that", "the", "there", "this", "to", "want", "was", "were",
    "which", "with", "would",
}
_ERA_TERMS = {
    "age", "ages", "ancient", "classical", "early", "era", "historic",
    "historical", "late", "medieval", "modern", "period",
}
_QUERY_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
_REQUEST_PREFIX = re.compile(
    r"^(?:(?:please|i)\s+)*(?:(?:need|want|looking for|find me|show me)\s+)?"
    r"(?:an?\s+)?(?:image|picture|photo|photograph|illustration|drawing|"
    r"graphic|artwork)\s+(?:(?:showing|depicting|of)\s+)?",
    re.IGNORECASE,
)
_ILLUSTRATION_TERMS = re.compile(
    r"\b(?:illustration|illustrated|cartoon|sketch|vector|clipart|"
    r"diagram|infographic|icon|logo|comic)\b",
    re.IGNORECASE,
)
_ARTWORK_TERMS = re.compile(
    r"\b(?:painting|watercolor|oil painting|fine art|digitized artwork)\b",
    re.IGNORECASE,
)
_PHOTOGRAPH_TERMS = re.compile(
    r"\b(?:photograph|photographic|photorealistic|photo)\b",
    re.IGNORECASE,
)


def build_search_queries(query: str) -> list[str]:
    """Create concise and broad catalog queries without discarding the user's wording."""
    normalized = " ".join(query.split())
    clauses = [clause.strip() for clause in re.split(r"[,;.!?]+", normalized) if clause.strip()]
    subject = _REQUEST_PREFIX.sub("", clauses[0]) if clauses else normalized
    subject_terms = _content_terms(subject)
    focused_terms = [term for term in subject_terms if term not in _ERA_TERMS]
    if not focused_terms:
        focused_terms = subject_terms
    all_terms = _content_terms(normalized)
    if not focused_terms:
        focused_terms = all_terms

    queries = [" ".join(focused_terms)]
    if "temple" in focused_terms and "architecture" in focused_terms:
        queries.append(" ".join(term for term in focused_terms if term != "architecture"))
    queries.append(" ".join(dict.fromkeys([*focused_terms, *all_terms])))
    if len(normalized) > 60:
        queries.append(normalized)
    return list(dict.fromkeys(query for query in queries if query)) or [normalized]


def _content_terms(text: str) -> list[str]:
    return list(
        dict.fromkeys(
            token.lower()
            for token in _QUERY_TOKEN.findall(text)
            if token.lower() not in _QUERY_STOP_WORDS and len(token) > 1
        )
    )


def openverse_category_for_prompt(prompt: str) -> str | None:
    if _ILLUSTRATION_TERMS.search(prompt):
        return "illustration"
    if _ARTWORK_TERMS.search(prompt):
        return "digitized_artwork"
    if _PHOTOGRAPH_TERMS.search(prompt):
        return "photograph"
    return None


class ImageSearchService:
    """Coordinate provider searches through their common abstraction.

    The selected implementations are stored in ``_providers`` and called
    polymorphically through ``ImageSearchProvider.search``. Callers use the
    public ``search`` method without managing provider state or merge details.
    """

    _MAX_QUERY_LENGTH = 300
    _MAX_RESULTS = 12

    def __init__(self, providers: Mapping[str, ImageSearchProvider]) -> None:
        self._providers = providers

    async def search(self, query: str, sources: list[str]) -> SearchResponse:
        """Validate a query, fan out to selected providers, and normalize results."""
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("Query must not be empty")
        if len(normalized_query) > self._MAX_QUERY_LENGTH:
            raise ValueError(f"Query must be at most {self._MAX_QUERY_LENGTH} characters")

        selected_sources = list(dict.fromkeys(sources))
        if not selected_sources or any(
            source not in self._providers for source in selected_sources
        ):
            raise ValueError("Select at least one supported image source")

        search_queries = build_search_queries(normalized_query)
        openverse_category = openverse_category_for_prompt(normalized_query)
        requests = [
            (source, search_query, openverse_category if source == "openverse" else None)
            for source in selected_sources
            for search_query in search_queries
        ]
        outcomes = await asyncio.gather(
            *(
                self._providers[source].search(
                    search_query,
                    self._MAX_RESULTS,
                    category,
                )
                for source, search_query, category in requests
            ),
            return_exceptions=True,
        )
        results_by_query: list[list[ImageResult]] = []
        failed_sources: set[str] = set()
        successful_sources: set[str] = set()
        for (source, _, _), outcome in zip(requests, outcomes):
            if isinstance(outcome, ProviderError):
                failed_sources.add(source)
            elif isinstance(outcome, BaseException):
                raise outcome
            else:
                successful_sources.add(source)
                results_by_query.append(outcome)

        if not successful_sources:
            raise ProviderError("All selected image sources are temporarily unavailable")

        results = self._merge_results(results_by_query, _content_terms(search_queries[0]))
        warnings = [
            (
                f"Some {self._source_label(source)} query variants failed; results may be incomplete."
                if source in successful_sources
                else f"{self._source_label(source)} search failed; showing results from other sources."
            )
            for source in selected_sources
            if source in failed_sources
        ]
        return SearchResponse(
            results=results,
            warnings=warnings,
            search_queries=search_queries,
            search_filters=(
                [f"Openverse category: {openverse_category}"]
                if openverse_category
                else []
            ),
        )

    @classmethod
    def _merge_results(
        cls,
        result_sets: list[list[ImageResult]],
        subject_terms: list[str] | None = None,
    ) -> list[ImageResult]:
        ranked: dict[str, tuple[float, int, ImageResult]] = {}
        subject_terms = subject_terms or []
        sequence = 0
        for result_set in result_sets:
            for rank, result in enumerate(result_set, start=1):
                parsed_url = urlsplit(result.source_url)
                key = urlunsplit(
                    (
                        parsed_url.scheme.lower(),
                        parsed_url.netloc.lower(),
                        parsed_url.path.rstrip("/"),
                        "",
                        "",
                    )
                )
                title_terms = set(_content_terms(result.title))
                coverage = (
                    len(title_terms.intersection(subject_terms)) / len(subject_terms)
                    if subject_terms
                    else 0.0
                )
                score = 1 / (60 + rank) + 0.03 * coverage
                if key in ranked:
                    old_score, first_seen, existing_result = ranked[key]
                    ranked[key] = (old_score + score, first_seen, existing_result)
                else:
                    ranked[key] = (score, sequence, result)
                    sequence += 1

        return [
            result
            for _, _, result in sorted(
                ranked.values(),
                key=lambda entry: (-entry[0], entry[1]),
            )[: cls._MAX_RESULTS]
        ]

    @staticmethod
    def _source_label(source: str) -> str:
        return {
            "openverse": "Openverse",
            "wikimedia": "Wikimedia Commons",
            "clevelandart": "Cleveland Museum of Art",
        }[source]
