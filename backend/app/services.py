import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
import re
from urllib.parse import urlsplit, urlunsplit

from backend.app.models import ImageResult, SearchResponse
from backend.app.providers import ImageSearchProvider, ProviderError


_QUERY_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by",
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
_SUBJECT_MODIFIERS = {"baby", "juvenile", "little", "small", "tiny", "young"}
_SUBJECT_COLOR_TERMS = {
    "black", "blue", "brown", "gray", "green", "grey", "orange", "pink",
    "purple", "red", "white", "yellow",
}
_SPELLING_VARIANTS = (
    (re.compile(r"\bwatercolor\b", re.IGNORECASE), "watercolour"),
    (re.compile(r"\bwatercolour\b", re.IGNORECASE), "watercolor"),
    (re.compile(r"\bgray\b", re.IGNORECASE), "grey"),
    (re.compile(r"\bgrey\b", re.IGNORECASE), "gray"),
    (re.compile(r"\bcolor\b", re.IGNORECASE), "colour"),
    (re.compile(r"\bcolour\b", re.IGNORECASE), "color"),
)
_QUERY_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)?", re.UNICODE)
_REQUEST_PREFIX = re.compile(
    r"^(?:(?:please|i)\s+)*(?:(?:need|want|looking for|find me|show me)\s+)?"
    r"(?:an?\s+)?(?:image|picture|photo|photograph|illustration|drawing|"
    r"graphic|artwork)\s+(?:(?:showing|depicting|of)\s+)?",
    re.IGNORECASE,
)
_VISUAL_STYLE_TERMS = re.compile(
    r"\b(?:digital artwork|digital art|digital illustration|digital painting|"
    r"pixel art|photorealistic|photographic|photograph|photo|watercolou?r|"
    r"aquarelle|"
    r"oil painting|painting|illustration|illustrated|cartoon|sketch|vector|"
    r"clipart|fine art|comic|drawing|logo|icon|infographic|diagram)\b",
    re.IGNORECASE,
)
_BACKGROUND_TERMS = re.compile(
    r"\b(?:plain|solid|clean|blank|white|black|transparent|colored|"
    r"colourful|colorful|light|dark)\s+background\b",
    re.IGNORECASE,
)
_ACTION_TERM = re.compile(
    r"\b(?:playing|running|walking|jumping|swimming|flying|sitting|standing|"
    r"climbing|dancing|sleeping|eating|fighting|chasing|hunting|sliding|"
    r"skating|building|gathering|roosting|diving|feeding|interacting|"
    r"celebrating|riding|looking|watching|waving)\b",
    re.IGNORECASE,
)
_SETTING_MARKER = re.compile(
    r"\b(?:in|at|on|under|near|beside|by|inside|outside|over|beneath|above|behind)\b",
    re.IGNORECASE,
)
_ILLUSTRATION_TERMS = re.compile(
    r"\b(?:illustration|illustrated|cartoon|sketch|vector|clipart|"
    r"diagram|infographic|icon|logo|comic|digital art(?:work)?|"
    r"digital illustration|digital painting|pixel art)\b",
    re.IGNORECASE,
)
_ARTWORK_TERMS = re.compile(
    r"\b(?:painting|watercolou?r|aquarelle|oil painting|fine art|digitized artwork)\b",
    re.IGNORECASE,
)
_PHOTOGRAPH_TERMS = re.compile(
    r"\b(?:photograph|photographic|photorealistic|photo)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PromptFacets:
    subject: str
    action: str = ""
    setting: str = ""
    style: str = ""
    background: str = ""


def decompose_prompt(query: str) -> PromptFacets:
    """Extract searchable subject, action, setting, style, and background facets."""
    normalized = " ".join(query.split())
    cleaned = _REQUEST_PREFIX.sub("", normalized)
    style_matches = list(_VISUAL_STYLE_TERMS.finditer(cleaned))
    background_matches = list(_BACKGROUND_TERMS.finditer(cleaned))
    aspect_matches = sorted(
        [*style_matches, *background_matches],
        key=lambda match: match.start(),
        reverse=True,
    )
    without_aspects = cleaned
    for match in aspect_matches:
        without_aspects = (
            without_aspects[:match.start()] + without_aspects[match.end():]
        )
    without_aspects = " ".join(without_aspects.split())

    action_match = _ACTION_TERM.search(without_aspects)
    if action_match:
        subject_text = without_aspects[:action_match.start()]
        setting_text = without_aspects[action_match.end():]
        subject_terms = _content_terms(subject_text)
        setting_terms = _content_terms(setting_text)
        action = action_match.group(0).lower()
    else:
        setting_match = _SETTING_MARKER.search(without_aspects)
        if setting_match:
            subject_text = without_aspects[:setting_match.start()]
            setting_text = without_aspects[setting_match.end():]
            subject_terms = _content_terms(subject_text)
            setting_terms = _content_terms(setting_text)
        else:
            clauses = [
                clause.strip()
                for clause in re.split(r"[,;.!?]+", without_aspects)
                if clause.strip()
            ]
            subject_terms = _content_terms(
                clauses[0] if clauses else without_aspects
            )
            setting_terms = []
        action = ""

    focused_terms = [term for term in subject_terms if term not in _ERA_TERMS]
    if not focused_terms:
        focused_terms = subject_terms
    return PromptFacets(
        subject=" ".join(focused_terms),
        action=action,
        setting=" ".join(setting_terms),
        style=" ".join(
            dict.fromkeys(match.group(0).lower() for match in style_matches)
        ),
        background=" ".join(
            dict.fromkeys(match.group(0).lower() for match in background_matches)
        ),
    )


def build_search_queries(query: str) -> list[str]:
    """Search focused prompt facets as well as a broad version of the wording."""
    normalized = " ".join(query.split())
    facets = decompose_prompt(normalized)
    subject_terms = _content_terms(facets.subject)
    if not subject_terms:
        return [normalized]

    queries = [facets.subject]
    if facets.action or facets.setting or facets.style or facets.background:
        if facets.action:
            queries.append(
                " ".join(
                    (facets.subject, facets.action)
                )
            )
        if facets.setting:
            setting_subject = " ".join(
                term
                for term in subject_terms
                if term not in _SUBJECT_MODIFIERS
            ) or facets.subject
            queries.append(" ".join((setting_subject, facets.setting)))
        if facets.style:
            queries.append(" ".join((facets.subject, facets.style)))
        if facets.background:
            queries.append(" ".join((facets.subject, facets.background)))
        if len(normalized) > 60:
            queries.append(normalized)
    else:
        focused_terms = [
            term for term in subject_terms if term not in _ERA_TERMS
        ] or subject_terms
        if "temple" in focused_terms and "architecture" in focused_terms:
            queries.append(
                " ".join(term for term in focused_terms if term != "architecture")
            )
        all_terms = _content_terms(normalized)
        queries.append(" ".join(dict.fromkeys([*focused_terms, *all_terms])))
        if len(normalized) > 60:
            queries.append(normalized)
    return list(dict.fromkeys(query for query in queries if query)) or [normalized]


def build_fallback_search_queries(
    query: str,
    existing_queries: list[str] | None = None,
) -> list[str]:
    """Build a small deterministic fallback set for a zero-result first pass."""
    normalized = " ".join(query.split())
    facets = decompose_prompt(normalized)
    existing = set(existing_queries or build_search_queries(normalized))
    fallback: list[str] = []
    facet_query = " ".join(
        part
        for part in (
            facets.subject,
            facets.action,
            facets.setting,
            facets.style,
            facets.background,
        )
        if part
    )

    for pattern, replacement in _SPELLING_VARIANTS:
        if pattern.search(facet_query):
            fallback.append(pattern.sub(replacement, facet_query, count=1))

    if re.search(r"\bwatercolou?r\b", facets.style):
        fallback.append(" ".join(part for part in (facets.subject, "aquarelle") if part))
    elif "aquarelle" in facets.style:
        fallback.extend(
            " ".join(part for part in (facets.subject, style) if part)
            for style in ("watercolor", "watercolour")
        )

    relaxed_subject = " ".join(
        _singularize_term(term)
        for term in _content_terms(facets.subject)
        if term not in _SUBJECT_MODIFIERS | _SUBJECT_COLOR_TERMS
    )
    if relaxed_subject and relaxed_subject != facets.subject:
        fallback.append(
            " ".join(
                part
                for part in (relaxed_subject, facets.setting, facets.style)
                if part
            )
        )

    return list(
        dict.fromkeys(
            candidate
            for candidate in fallback
            if candidate and candidate not in existing
        )
    )[:3]


def _content_terms(text: str) -> list[str]:
    return list(
        dict.fromkeys(
            token.lower()
            for token in _QUERY_TOKEN.findall(text)
            if token.lower() not in _QUERY_STOP_WORDS and len(token) > 1
        )
    )


def _singularize_term(term: str) -> str:
    if len(term) > 4 and term.endswith("ies"):
        return f"{term[:-3]}y"
    if len(term) > 3 and term.endswith("s") and not term.endswith(("ss", "us", "is")):
        return term[:-1]
    return term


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

        async def run_queries(
            queries: list[str],
        ) -> tuple[list[list[ImageResult]], set[str], set[str]]:
            requests = [
                (
                    source,
                    search_query,
                    openverse_category if source == "openverse" else None,
                )
                for source in selected_sources
                for search_query in queries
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
            result_sets: list[list[ImageResult]] = []
            failed: set[str] = set()
            successful: set[str] = set()
            for (source, _, _), outcome in zip(requests, outcomes):
                if isinstance(outcome, ProviderError):
                    failed.add(source)
                elif isinstance(outcome, BaseException):
                    raise outcome
                else:
                    successful.add(source)
                    result_sets.append(outcome)
            return result_sets, failed, successful

        results_by_query, failed_sources, successful_sources = await run_queries(
            search_queries
        )

        if not successful_sources:
            raise ProviderError("All selected image sources are temporarily unavailable")

        results = self._merge_results(
            results_by_query,
            _content_terms(search_queries[0]),
            [self._source_label(source) for source in selected_sources],
        )
        if not results:
            fallback_queries = build_fallback_search_queries(
                normalized_query,
                search_queries,
            )
            if fallback_queries:
                search_queries.extend(fallback_queries)
                fallback_results, fallback_failures, fallback_successes = (
                    await run_queries(fallback_queries)
                )
                results_by_query.extend(fallback_results)
                failed_sources.update(fallback_failures)
                successful_sources.update(fallback_successes)
                results = self._merge_results(
                    results_by_query,
                    _content_terms(search_queries[0]),
                    [self._source_label(source) for source in selected_sources],
                )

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
        source_order: list[str] | None = None,
    ) -> list[ImageResult]:
        ranked: dict[str, tuple[float, int, ImageResult, float]] = {}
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
                title_terms = {
                    _singularize_term(term) for term in _content_terms(result.title)
                }
                matching_subject_terms = {
                    _singularize_term(term) for term in subject_terms
                }
                coverage = (
                    len(title_terms.intersection(matching_subject_terms))
                    / len(matching_subject_terms)
                    if subject_terms
                    else 0.0
                )
                rank_score = 1 / (60 + rank)
                if 0 < coverage < 1:
                    rank_score *= 0.2
                relevance_score = 0.15 * coverage * coverage
                if key in ranked:
                    old_score, first_seen, existing_result, old_relevance = ranked[key]
                    ranked[key] = (
                        old_score + rank_score,
                        first_seen,
                        existing_result,
                        max(old_relevance, relevance_score),
                    )
                else:
                    ranked[key] = (rank_score, sequence, result, relevance_score)
                    sequence += 1

        ordered = sorted(
            ranked.items(),
            key=lambda item: (-(item[1][0] + item[1][3]), item[1][1]),
        )
        reserved: list[tuple[str, tuple[float, int, ImageResult, float]]] = []
        reserved_keys: set[str] = set()
        for source in source_order or []:
            candidate = next(
                (
                    (key, entry)
                    for key, entry in ordered
                    if key not in reserved_keys and entry[2].source == source
                ),
                None,
            )
            if candidate:
                reserved.append(candidate)
                reserved_keys.add(candidate[0])

        balanced = reserved + [
            item for item in ordered if item[0] not in reserved_keys
        ]
        return [entry[2] for _, entry in balanced[: cls._MAX_RESULTS]]

    @staticmethod
    def _source_label(source: str) -> str:
        return {
            "openverse": "Openverse",
            "wikimedia": "Wikimedia Commons",
            "clevelandart": "Cleveland Museum of Art",
        }[source]
