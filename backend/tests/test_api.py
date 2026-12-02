import unittest

import httpx

from backend.app.main import app, get_prompt_improvement_service, get_search_service
from backend.app.models import ImageResult, PromptIntent
from backend.app.providers import (
    ClevelandMuseumOpenAccessProvider,
    ImageSearchProvider,
    OpenverseImageSearchProvider,
    ProviderError,
    WikimediaCommonsImageSearchProvider,
)
from backend.app.prompting import PromptImprovementService
from backend.app.services import (
    ImageSearchService,
    build_fallback_search_queries,
    build_search_queries,
    decompose_prompt,
    openverse_category_for_prompt,
)


class StubProvider(ImageSearchProvider):
    def __init__(self) -> None:
        self.query: str | None = None
        self.limit: int | None = None
        self.category: str | None = None
        self.calls = 0

    async def search(
        self,
        query: str,
        limit: int,
        category: str | None = None,
    ) -> list[ImageResult]:
        self.calls += 1
        self.query = query
        self.limit = limit
        self.category = category
        return [
            ImageResult(
                id="image-1",
                title="Blue flower",
                thumbnail="https://images.example/thumb.jpg",
                source_url="https://images.example/source",
                image_url="https://images.example/image.jpg",
                creator="A. Artist",
                license="cc-by",
                license_version="4.0",
                license_url="https://creativecommons.org/licenses/by/4.0/",
                attribution="Blue flower by A. Artist",
                width=1200,
                height=800,
            )
        ]


class ImageSearchServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_uses_provider_contract_and_normalizes_query(self) -> None:
        provider = StubProvider()
        service = ImageSearchService({"openverse": provider})

        response = await service.search("  blue flower  ", ["openverse"])

        self.assertEqual(provider.query, "blue flower")
        self.assertEqual(provider.limit, 12)
        self.assertEqual(response.results[0].license_version, "4.0")
        self.assertEqual(response.search_queries, ["blue flower"])

    def test_verbose_prompt_produces_subject_keyword_and_original_queries(self) -> None:
        queries = build_search_queries(
            "need an image showing classical indian temple architecture of the "
            "medieval ages, the temple should have a clear blue sky as the background"
        )

        self.assertEqual(
            queries,
            [
                "indian temple architecture",
                "indian temple",
                "indian temple architecture classical medieval ages clear blue sky background",
                "need an image showing classical indian temple architecture of the "
                "medieval ages, the temple should have a clear blue sky as the background",
            ],
        )

    def test_prompt_facets_generate_independent_search_queries(self) -> None:
        prompt = (
            "little penguins playing on snow in antarctica digital art "
            "with white background"
        )
        facets = decompose_prompt(prompt)

        self.assertEqual(facets.subject, "little penguins")
        self.assertEqual(facets.action, "playing")
        self.assertEqual(facets.setting, "snow antarctica")
        self.assertEqual(facets.style, "digital art")
        self.assertEqual(facets.background, "white background")
        self.assertEqual(
            build_search_queries(prompt),
            [
                "little penguins",
                "little penguins playing",
                "penguins snow antarctica",
                "little penguins digital art",
                "little penguins white background",
                prompt,
            ],
        )
        watercolor_facets = decompose_prompt(
            "a watercolor painting of a fox in a garden"
        )
        self.assertEqual(watercolor_facets.subject, "fox")
        self.assertEqual(watercolor_facets.setting, "garden")

    def test_fallback_queries_add_spelling_variants_and_relax_color_modifiers(self) -> None:
        prompt = "watercolour of a blue whale"
        initial = build_search_queries(prompt)

        self.assertEqual(
            build_fallback_search_queries(prompt, initial),
            [
                "blue whale watercolor",
                "blue whale aquarelle",
                "whale watercolour",
            ],
        )

        self.assertEqual(
            build_fallback_search_queries("little penguins"),
            ["penguin"],
        )
        self.assertEqual(
            build_fallback_search_queries(
                "little penguins playing on snow in antarctica digital art "
                "with white background"
            ),
            ["penguin snow antarctica digital art"],
        )

    def test_explicit_visual_styles_select_openverse_categories(self) -> None:
        self.assertEqual(
            openverse_category_for_prompt("a vector illustration of a temple"),
            "illustration",
        )
        self.assertEqual(
            openverse_category_for_prompt("a watercolor painting of a temple"),
            "digitized_artwork",
        )
        self.assertEqual(
            openverse_category_for_prompt("a watercolour of a blue whale"),
            "digitized_artwork",
        )
        self.assertEqual(
            openverse_category_for_prompt("a photorealistic temple photograph"),
            "photograph",
        )
        self.assertEqual(
            openverse_category_for_prompt("little penguins in digital art"),
            "illustration",
        )
        self.assertIsNone(openverse_category_for_prompt("an Indian temple at sunrise"))

    async def test_explicit_illustration_prompt_filters_openverse_and_reports_filter(self) -> None:
        provider = StubProvider()

        response = await ImageSearchService(
            {"openverse": provider}
        ).search("a vector illustration of a temple", ["openverse"])

        self.assertEqual(provider.category, "illustration")
        self.assertEqual(response.search_filters, ["Openverse category: illustration"])

    async def test_verbose_search_fans_out_over_query_variants(self) -> None:
        class RecordingProvider(StubProvider):
            def __init__(self) -> None:
                super().__init__()
                self.queries: list[str] = []

            async def search(
                self,
                query: str,
                limit: int,
                category: str | None = None,
            ) -> list[ImageResult]:
                self.queries.append(query)
                return await super().search(query, limit, category)

        provider = RecordingProvider()
        service = ImageSearchService({"openverse": provider})
        response = await service.search(
            "need an image showing classical indian temple architecture "
            "of medieval ages, the temple should have a clear blue sky as the background",
            ["openverse"],
        )

        self.assertEqual(provider.calls, 4)
        self.assertEqual(provider.queries, response.search_queries)
        self.assertEqual(response.results[0].title, "Blue flower")

    async def test_zero_result_search_retries_with_deterministic_fallback_queries(self) -> None:
        class FallbackProvider(StubProvider):
            def __init__(self) -> None:
                super().__init__()
                self.queries: list[str] = []

            async def search(
                self,
                query: str,
                limit: int,
                category: str | None = None,
            ) -> list[ImageResult]:
                self.queries.append(query)
                if query != "blue whale watercolor":
                    return []
                return [
                    ImageResult(
                        id="whale-watercolor",
                        title="Blue whale watercolor",
                        thumbnail="https://images.example/whale-thumb.jpg",
                        source_url="https://images.example/whale",
                        image_url="https://images.example/whale.jpg",
                        creator="Creator",
                        license="cc0",
                        license_version="",
                        license_url="",
                        attribution="Blue whale watercolor",
                        source="Openverse",
                        width=None,
                        height=None,
                    )
                ]

        provider = FallbackProvider()
        response = await ImageSearchService(
            {"openverse": provider}
        ).search("watercolour of a blue whale", ["openverse"])

        self.assertEqual(
            provider.queries,
            [
                "blue whale",
                "blue whale watercolour",
                "blue whale watercolor",
                "blue whale aquarelle",
                "whale watercolour",
            ],
        )
        self.assertEqual(response.search_queries, provider.queries)
        self.assertEqual(response.results[0].title, "Blue whale watercolor")

    def test_merge_prefers_subject_matches_over_catalog_rank(self) -> None:
        irrelevant = ImageResult(
            id="book",
            title="Egyptian mythology book cover",
            thumbnail="https://images.example/book.jpg",
            source_url="https://images.example/book",
            image_url="https://images.example/book.jpg",
            creator="Creator",
            license="cc0",
            license_version="",
            license_url="",
            attribution="Book cover",
            width=None,
            height=None,
        )
        relevant = ImageResult(
            id="temple",
            title="Classical Indian temple architecture",
            thumbnail="https://images.example/temple.jpg",
            source_url="https://images.example/temple",
            image_url="https://images.example/temple.jpg",
            creator="Creator",
            license="cc0",
            license_version="",
            license_url="",
            attribution="Temple",
            width=None,
            height=None,
        )

        ranked = ImageSearchService._merge_results(
            [[irrelevant, relevant]],
            ["indian", "temple", "architecture"],
        )

        self.assertEqual(ranked[0].id, "temple")

    def test_merge_prefers_full_plural_subject_match_over_partial_matches(self) -> None:
        unrelated = ImageResult(
            id="hockey",
            title="Detroit Penguins hockey",
            thumbnail="https://images.example/hockey.jpg",
            source_url="https://images.example/hockey",
            image_url="https://images.example/hockey.jpg",
            creator="Creator",
            license="cc0",
            license_version="",
            license_url="",
            attribution="Hockey",
            width=None,
            height=None,
        )
        penguin = ImageResult(
            id="penguin",
            title="Little Blue Penguin",
            thumbnail="https://images.example/penguin.jpg",
            source_url="https://images.example/penguin",
            image_url="https://images.example/penguin.jpg",
            creator="Creator",
            license="cc0",
            license_version="",
            license_url="",
            attribution="Little Blue Penguin",
            width=None,
            height=None,
        )

        partial_results = [
            unrelated.model_copy(
                update={
                    "id": f"hockey-{index}",
                    "source_url": f"https://images.example/hockey-{index}",
                    "image_url": f"https://images.example/hockey-{index}.jpg",
                    "thumbnail": f"https://images.example/hockey-{index}.jpg",
                }
            )
            for index in range(4)
        ]
        ranked = ImageSearchService._merge_results(
            [partial_results, [penguin]],
            ["little", "penguins"],
        )

        self.assertEqual(ranked[0].id, "penguin")

    def test_merge_reserves_a_result_for_each_selected_source(self) -> None:
        results = [
            ImageResult(
                id=f"openverse:{index}",
                title=f"Openverse image {index}",
                thumbnail=f"https://images.example/{index}.jpg",
                source_url=f"https://openverse.example/{index}",
                image_url=f"https://images.example/{index}.jpg",
                creator="Creator",
                license="cc0",
                license_version="",
                license_url="",
                attribution="Image",
                source="Openverse",
                width=None,
                height=None,
            )
            for index in range(12)
        ]
        results.append(
            ImageResult(
                id="cleveland:temple",
                title="Vector",
                thumbnail="https://images.example/temple.jpg",
                source_url="https://clevelandart.org/art/1",
                image_url="https://images.example/temple.jpg",
                creator="Creator",
                license="cc0",
                license_version="",
                license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                attribution="Vector",
                source="Cleveland Museum of Art",
                width=None,
                height=None,
            )
        )

        ranked = ImageSearchService._merge_results(
            [results],
            source_order=["Openverse", "Cleveland Museum of Art"],
        )

        self.assertEqual(len(ranked), 12)
        self.assertIn("Cleveland Museum of Art", {result.source for result in ranked})

    async def test_service_rejects_empty_or_overlong_queries(self) -> None:
        service = ImageSearchService({"openverse": StubProvider()})

        with self.assertRaisesRegex(ValueError, "must not be empty"):
            await service.search("   ", ["openverse"])
        with self.assertRaisesRegex(ValueError, "at most 300"):
            await service.search("x" * 301, ["openverse"])

    async def test_service_deduplicates_results_and_reports_partial_source_failure(self) -> None:
        class FailingProvider(ImageSearchProvider):
            async def search(
                self,
                query: str,
                limit: int,
                category: str | None = None,
            ) -> list[ImageResult]:
                raise ProviderError("source unavailable")

        openverse = StubProvider()
        commons = StubProvider()
        response = await ImageSearchService(
            {"openverse": openverse, "wikimedia": commons}
        ).search("blue flower", ["openverse", "wikimedia"])

        self.assertEqual(len(response.results), 1)
        self.assertEqual(response.warnings, [])

        partial_response = await ImageSearchService(
            {"openverse": openverse, "wikimedia": FailingProvider()}
        ).search("blue flower", ["openverse", "wikimedia"])
        self.assertEqual(len(partial_response.results), 1)
        self.assertEqual(len(partial_response.warnings), 1)
        self.assertIn("Wikimedia Commons", partial_response.warnings[0])

    async def test_service_rejects_an_empty_source_selection(self) -> None:
        service = ImageSearchService({"openverse": StubProvider()})

        with self.assertRaisesRegex(ValueError, "at least one"):
            await service.search("blue flower", [])


class OpenverseProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_maps_openverse_result_metadata(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["q"], "blue flower")
            self.assertEqual(request.url.params["page_size"], "12")
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "image-1",
                            "title": "Blue flower",
                            "thumbnail": "https://images.example/thumb.jpg",
                            "url": "https://images.example/image.jpg",
                            "foreign_landing_url": "https://images.example/source",
                            "creator": "A. Artist",
                            "license": "cc-by",
                            "license_version": "4.0",
                            "license_url": "https://creativecommons.org/licenses/by/4.0/",
                            "width": 1200,
                            "height": "800",
                        },
                        {"thumbnail": "https://images.example/no-source.jpg"},
                    ]
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = OpenverseImageSearchProvider(client)
            results = await provider.search("blue flower", 12)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].source_url, "https://images.example/source")
        self.assertEqual(results[0].license_version, "4.0")
        self.assertEqual(results[0].height, 800)
        self.assertEqual(results[0].source, "Openverse")

    async def test_provider_sends_explicit_illustration_category(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["category"], "illustration")
            return httpx.Response(200, json={"results": []})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = OpenverseImageSearchProvider(client)
            self.assertEqual(
                await provider.search("vector illustration", 12, "illustration"),
                [],
            )

    async def test_provider_surfaces_upstream_errors(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(503)
            )
        ) as client:
            provider = OpenverseImageSearchProvider(client)

            with self.assertRaises(ProviderError):
                await provider.search("blue flower", 12)


class WikimediaCommonsProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_maps_reusable_license_metadata_and_skips_restricted_results(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["gsrsearch"], "blue flower")
            self.assertEqual(request.url.params["gsrnamespace"], "6")
            self.assertIn("mime", request.url.params["iiprop"])
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": [
                            {
                                "pageid": 42,
                                "title": "File:Blue flower.jpg",
                                "imageinfo": [
                                    {
                                        "url": "https://upload.wikimedia.org/blue.jpg",
                                        "thumburl": "https://upload.wikimedia.org/thumb.jpg",
                                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Blue_flower.jpg",
                                        "mime": "image/jpeg",
                                        "width": 1200,
                                        "height": 800,
                                        "extmetadata": {
                                            "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                            "LicenseUrl": {
                                                "value": "https://creativecommons.org/licenses/by-sa/4.0/"
                                            },
                                            "Artist": {"value": "<a>A. Artist</a>"},
                                        },
                                    }
                                ],
                            },
                            {
                                "pageid": 43,
                                "title": "File:Restricted.jpg",
                                "imageinfo": [
                                    {
                                        "url": "https://upload.wikimedia.org/restricted.jpg",
                                        "thumburl": "https://upload.wikimedia.org/restricted-thumb.jpg",
                                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:Restricted.jpg",
                                        "mime": "image/jpeg",
                                        "extmetadata": {
                                            "LicenseShortName": {"value": "CC BY-NC 4.0"}
                                        },
                                    }
                                ],
                            },
                            {
                                "pageid": 44,
                                "title": "File:History of Indian architecture.pdf",
                                "imageinfo": [
                                    {
                                        "url": "https://upload.wikimedia.org/book.pdf",
                                        "thumburl": "https://upload.wikimedia.org/book-thumb.jpg",
                                        "descriptionurl": "https://commons.wikimedia.org/wiki/File:History_of_Indian_architecture.pdf",
                                        "mime": "application/pdf",
                                        "extmetadata": {
                                            "LicenseShortName": {"value": "CC BY 4.0"}
                                        },
                                    }
                                ],
                            },
                        ]
                    }
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = WikimediaCommonsImageSearchProvider(client)
            results = await provider.search("blue flower", 12)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].title, "Blue flower.jpg")
        self.assertEqual(results[0].creator, "A. Artist")
        self.assertEqual(results[0].license, "cc-by-sa")
        self.assertEqual(results[0].license_version, "4.0")
        self.assertEqual(results[0].source, "Wikimedia Commons")
        self.assertEqual(results[0].width, 1200)

    async def test_provider_surfaces_upstream_errors(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _request: httpx.Response(503))
        ) as client:
            provider = WikimediaCommonsImageSearchProvider(client)

            with self.assertRaises(ProviderError):
                await provider.search("blue flower", 12)


class ClevelandMuseumOpenAccessProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_provider_requests_and_maps_only_cc0_art_with_images(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.params["q"], "indian temple")
            self.assertEqual(request.url.params["limit"], "12")
            self.assertEqual(request.url.params["cc0"], "1")
            self.assertEqual(request.url.params["has_image"], "1")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": 123,
                            "title": "Temple print",
                            "share_license_status": "CC0",
                            "url": "https://clevelandart.org/art/123",
                            "creators": [{"description": "A. Artist"}],
                            "images": {
                                "web": {
                                    "url": "https://images.example/artwork.jpg",
                                    "width": "800",
                                    "height": 600,
                                }
                            },
                        },
                        {
                            "id": 124,
                            "title": "Restricted painting",
                            "share_license_status": "Copyrighted",
                            "url": "https://clevelandart.org/art/124",
                            "images": {"web": {"url": "https://images.example/no.jpg"}},
                        },
                    ]
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider = ClevelandMuseumOpenAccessProvider(client)
            results = await provider.search("indian temple", 12)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].source, "Cleveland Museum of Art")
        self.assertEqual(results[0].license, "cc0")
        self.assertEqual(results[0].creator, "A. Artist")
        self.assertEqual(results[0].width, 800)
        self.assertEqual(
            results[0].license_url,
            "https://creativecommons.org/publicdomain/zero/1.0/",
        )

    async def test_provider_surfaces_upstream_errors(self) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _request: httpx.Response(503))
        ) as client:
            provider = ClevelandMuseumOpenAccessProvider(client)

            with self.assertRaises(ProviderError):
                await provider.search("indian temple", 12)


class SearchApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.provider = StubProvider()
        self.commons_provider = StubProvider()
        self.art_provider = StubProvider()
        app.dependency_overrides[get_search_service] = lambda: ImageSearchService(
            {
                "openverse": self.provider,
                "wikimedia": self.commons_provider,
                "clevelandart": self.art_provider,
            }
        )
        app.dependency_overrides[get_prompt_improvement_service] = (
            lambda: PromptImprovementService()
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        )

    async def asyncTearDown(self) -> None:
        app.dependency_overrides.clear()
        await self.client.aclose()

    async def test_search_returns_normalized_result(self) -> None:
        response = await self.client.post(
            "/api/search",
            json={"query": "blue flower", "sources": ["openverse"]},
        )

        self.assertEqual(response.status_code, 200)
        result = response.json()["results"][0]
        self.assertEqual(result["source_url"], "https://images.example/source")
        self.assertEqual(result["license_version"], "4.0")
        self.assertEqual(self.provider.query, "blue flower")
        self.assertEqual(self.commons_provider.calls, 0)

    async def test_search_rejects_empty_query(self) -> None:
        response = await self.client.post("/api/search", json={"query": ""})

        self.assertEqual(response.status_code, 422)

    async def test_search_defaults_to_all_sources(self) -> None:
        response = await self.client.post("/api/search", json={"query": "blue flower"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self.commons_provider.calls, 1)
        self.assertEqual(self.art_provider.calls, 1)

    async def test_search_rejects_unsupported_source(self) -> None:
        response = await self.client.post(
            "/api/search",
            json={"query": "blue flower", "sources": ["unknown"]},
        )

        self.assertEqual(response.status_code, 422)

    async def test_prompt_improvement_classifies_and_skips_search_for_edits(self) -> None:
        response = await self.client.post(
            "/api/prompt/improve",
            json={"prompt": "Edit this photo to remove the background"},
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["intent"], PromptIntent.PERSONAL_EDIT.value)
        self.assertEqual(payload["template_id"], "edit_existing")
        self.assertFalse(payload["should_search"])
        self.assertEqual(
            payload["improved_prompt"],
            "Edit this photo to remove the background.",
        )

    async def test_prompt_improvement_rejects_empty_and_overlong_prompts(self) -> None:
        empty_response = await self.client.post(
            "/api/prompt/improve",
            json={"prompt": ""},
        )
        long_response = await self.client.post(
            "/api/prompt/improve",
            json={"prompt": "x" * 301},
        )

        self.assertEqual(empty_response.status_code, 422)
        self.assertEqual(long_response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
