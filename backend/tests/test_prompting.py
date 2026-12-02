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
    def test_selects_templates_for_explicit_styles_and_neutral_prompts(self) -> None:
        service = PromptImprovementService()
        examples = {
            "edit_existing": "Edit this photo to brighten it",
            "photorealistic": "A photorealistic mountain landscape",
            "digital_art": "Little penguins in digital art",
            "illustration": "A watercolor painting of a fox",
            "logo_icon": "A logo for a bakery",
            "diagram": "A diagram of the water cycle",
            "style_transfer": "Apply style transfer to a street scene",
            "style_aware": "A mountain landscape",
        }

        for expected_template, prompt in examples.items():
            with self.subTest(template=expected_template):
                result = service.improve(prompt)
                self.assertEqual(result.template_id, expected_template)
                self.assertIn(f"Subject/request: {prompt}", result.improved_prompt)
                for slot in ("Composition:", "Lighting:", "Palette:", "Style:", "Aspect ratio:"):
                    self.assertIn(slot, result.improved_prompt)

    def test_digital_art_prompt_keeps_the_requested_medium_and_background(self) -> None:
        result = PromptImprovementService().improve(
            "little penguins playing on snow in antarctica digital art "
            "with white background"
        )

        self.assertEqual(result.intent, PromptIntent.COMMONLY_DEPICTED)
        self.assertEqual(result.template_id, "digital_art")
        self.assertIn("Style: Digital art;", result.improved_prompt)
        self.assertIn("white background", result.improved_prompt)
        self.assertNotIn("Photorealistic", result.improved_prompt)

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
