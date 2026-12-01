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
    def test_selects_each_of_the_six_prompt_templates(self) -> None:
        service = PromptImprovementService()
        examples = {
            "edit_existing": "Edit this photo to brighten it",
            "photorealistic": "A mountain landscape",
            "illustration": "A watercolor painting of a fox",
            "logo_icon": "A logo for a bakery",
            "diagram": "A diagram of the water cycle",
            "style_transfer": "Apply style transfer to a street scene",
        }

        for expected_template, prompt in examples.items():
            with self.subTest(template=expected_template):
                result = service.improve(prompt)
                self.assertEqual(result.template_id, expected_template)
                self.assertIn(f"Subject/request: {prompt}", result.improved_prompt)
                for slot in ("Composition:", "Lighting:", "Palette:", "Style:", "Aspect ratio:"):
                    self.assertIn(slot, result.improved_prompt)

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
