import unittest

from backend.app.models import PromptIntent
from backend.app.prompting import IntentClassifier, PromptImprovementService


class IntentClassifierTests(unittest.TestCase):
    def test_classifies_personal_common_and_novel_prompts(self) -> None:
        classifier = IntentClassifier()

        self.assertEqual(
            classifier.classify("Edit this photo to brighten it"),
            PromptIntent.PERSONAL_EDIT,
        )
        self.assertEqual(
            classifier.classify("A cat sitting beside a window"),
            PromptIntent.COMMONLY_DEPICTED,
        )
        self.assertEqual(
            classifier.classify("A glass whale floating through a nebula"),
            PromptIntent.NOVEL,
        )


class PromptImprovementServiceTests(unittest.TestCase):
    def test_rewrites_prompts_as_concise_task_instructions(self) -> None:
        service = PromptImprovementService()
        examples = {
            "edit_existing": (
                "Edit this photo to brighten it",
                "Edit this photo to brighten it.",
            ),
            "photorealistic": (
                "A photorealistic mountain landscape",
                "Create a photorealistic image of a mountain landscape.",
            ),
            "digital_art": (
                "Little penguins playing on snow in antarctica digital art "
                "with white background",
                "Create a digital artwork depicting Little penguins playing on "
                "snow in antarctica, with white background.",
            ),
            "illustration": (
                "A watercolor painting of a fox",
                "Create a watercolor illustration of a fox.",
            ),
            "logo_icon": (
                "A logo for a bakery",
                "Design a logo for a bakery. Keep it simple, recognizable, "
                "and legible at small sizes.",
            ),
            "diagram": (
                "A diagram of the water cycle",
                "Create a diagram showing the water cycle. Organize the "
                "information clearly and use concise, legible labels.",
            ),
            "style_transfer": (
                "Apply style transfer to a street scene",
                "Apply style transfer to a street scene.",
            ),
            "style_aware": (
                "A mountain landscape",
                "Create an image of a mountain landscape.",
            ),
        }

        for expected_template, (prompt, expected_rewrite) in examples.items():
            with self.subTest(template=expected_template):
                result = service.improve(prompt)
                self.assertEqual(result.template_id, expected_template)
                self.assertEqual(result.improved_prompt, expected_rewrite)
                self.assertNotIn("Composition:", result.improved_prompt)

    def test_rewrite_keeps_requested_medium_and_background_without_generic_slots(self) -> None:
        result = PromptImprovementService().improve(
            "little penguins playing on snow in antarctica digital art "
            "with white background"
        )

        self.assertEqual(result.intent, PromptIntent.COMMONLY_DEPICTED)
        self.assertEqual(result.template_id, "digital_art")
        self.assertIn("digital artwork", result.improved_prompt)
        self.assertIn("white background", result.improved_prompt)
        self.assertNotIn("Photorealistic", result.improved_prompt)

    def test_photo_rewrite_does_not_repeat_the_media_phrase(self) -> None:
        result = PromptImprovementService().improve("A photo of a blue flower")

        self.assertEqual(
            result.improved_prompt,
            "Create a photorealistic image of a blue flower.",
        )

    def test_only_personal_edit_intent_bypasses_source_search(self) -> None:
        service = PromptImprovementService()

        edit_result = service.improve("Make my photo brighter")
        common_result = service.improve("A dog in a garden")

        self.assertFalse(edit_result.should_search)
        self.assertTrue(common_result.should_search)

    def test_rejects_blank_and_overlong_prompts(self) -> None:
        service = PromptImprovementService()

        with self.assertRaisesRegex(ValueError, "must not be empty"):
            service.improve("   ")
        with self.assertRaisesRegex(ValueError, "at most 300"):
            service.improve("x" * 301)


if __name__ == "__main__":
    unittest.main()
