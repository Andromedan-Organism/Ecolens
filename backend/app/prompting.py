from abc import ABC, abstractmethod
from dataclasses import dataclass
import re

from backend.app.models import PromptImprovementResponse, PromptIntent


@dataclass(frozen=True)
class Prompt:
    text: str
    intent: PromptIntent


class IntentClassifier:
    """Classify prompts using a small, explainable keyword heuristic."""

    _PERSONAL_EDIT = re.compile(
        r"\b(?:me|my|our|this photo|this image|this picture|edit|modify|"
        r"change|remove|replace)\b",
        re.IGNORECASE,
    )
    _COMMON_SUBJECT = re.compile(
        r"\b(?:cats?|dogs?|birds?|flowers?|trees?|mountains?|beaches?|"
        r"forests?|cities?|sunsets?|portraits?|cars?|houses?|food|penguins?)\b",
        re.IGNORECASE,
    )

    def classify(self, text: str) -> PromptIntent:
        if self._PERSONAL_EDIT.search(text):
            return PromptIntent.PERSONAL_EDIT
        if self._COMMON_SUBJECT.search(text):
            return PromptIntent.COMMONLY_DEPICTED
        return PromptIntent.NOVEL


class PromptTemplate(ABC):
    template_id: str
    label: str

    @abstractmethod
    def slots(self) -> dict[str, str]:
        """Return the template-specific guidance for each prompt slot."""

    def apply(self, prompt: Prompt) -> str:
        slots = self.slots()
        return "\n".join(
            (
                f"Subject/request: {prompt.text}",
                f"Composition: {slots['composition']}",
                f"Lighting: {slots['lighting']}",
                f"Palette: {slots['palette']}",
                f"Style: {slots['style']}",
                f"Aspect ratio: {slots['aspect_ratio']}",
            )
        )


class EditPromptTemplate(PromptTemplate):
    template_id = "edit_existing"
    label = "Edit existing image"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Preserve the original unless the request asks for a change.",
            "lighting": "Preserve the original lighting unless asked otherwise.",
            "palette": "Preserve the original colors unless asked otherwise.",
            "style": "Preserve the original visual style.",
            "aspect_ratio": "Preserve the original image dimensions.",
        }


class PhotorealisticPromptTemplate(PromptTemplate):
    template_id = "photorealistic"
    label = "Photorealistic"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Use a clear focal subject and scene-appropriate framing.",
            "lighting": "Use lighting appropriate to the scene.",
            "palette": "Use a cohesive palette suited to the scene.",
            "style": "Photorealistic.",
            "aspect_ratio": "Use the requested ratio, or square (1:1) if none is given.",
        }


class DigitalArtPromptTemplate(PromptTemplate):
    template_id = "digital_art"
    label = "Digital art"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Make the main subject and its interaction easy to read.",
            "lighting": "Use lighting that supports the requested setting and mood.",
            "palette": "Honor specified colors and keep the subject distinct from the background.",
            "style": "Digital art; preserve the requested visual medium and do not default to photography.",
            "aspect_ratio": "Use the requested ratio, or choose framing that suits the composition.",
        }


class IllustrationPromptTemplate(PromptTemplate):
    template_id = "illustration"
    label = "Illustration"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Keep the subject clear and visually distinct.",
            "lighting": "Use lighting that supports the scene's mood.",
            "palette": "Use a cohesive illustrative palette.",
            "style": "Illustration.",
            "aspect_ratio": "Use the requested ratio, or square (1:1) if none is given.",
        }


class LogoPromptTemplate(PromptTemplate):
    template_id = "logo_icon"
    label = "Logo or icon"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Use a simple, legible silhouette and uncluttered layout.",
            "lighting": "Use flat, even lighting.",
            "palette": "Use a limited, cohesive palette.",
            "style": "Clean logo or icon design.",
            "aspect_ratio": "Use a square (1:1) canvas unless specified otherwise.",
        }


class DiagramPromptTemplate(PromptTemplate):
    template_id = "diagram"
    label = "Diagram"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Arrange elements logically with clear visual hierarchy.",
            "lighting": "Use flat, even lighting.",
            "palette": "Use a restrained palette with readable contrast.",
            "style": "Clear, legible diagram.",
            "aspect_ratio": "Use a landscape layout unless specified otherwise.",
        }


class StyleTransferPromptTemplate(PromptTemplate):
    template_id = "style_transfer"
    label = "Style transfer"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Preserve the requested subject and composition.",
            "lighting": "Use lighting consistent with the requested style.",
            "palette": "Use a palette consistent with the requested style.",
            "style": "Apply the visual style described in the request.",
            "aspect_ratio": "Use the requested ratio, or preserve the source ratio.",
        }


class StyleAwarePromptTemplate(PromptTemplate):
    template_id = "style_aware"
    label = "Style-aware"

    def slots(self) -> dict[str, str]:
        return {
            "composition": "Keep the main subject clear and arrange requested scene details coherently.",
            "lighting": "Use lighting suited to the setting and mood.",
            "palette": "Honor requested colors and preserve any specified background.",
            "style": "Use the visual medium requested; otherwise choose a fitting cohesive style, not an assumed photograph.",
            "aspect_ratio": "Use the requested ratio, or choose framing that suits the composition.",
        }


class PromptImprovementService:
    """Classify a prompt, select a template, and fill its structured slots."""

    def __init__(self, classifier: IntentClassifier | None = None) -> None:
        self._classifier = classifier or IntentClassifier()
        self._templates: dict[str, PromptTemplate] = {
            "edit": EditPromptTemplate(),
            "photorealistic": PhotorealisticPromptTemplate(),
            "digital_art": DigitalArtPromptTemplate(),
            "illustration": IllustrationPromptTemplate(),
            "logo_icon": LogoPromptTemplate(),
            "diagram": DiagramPromptTemplate(),
            "style_transfer": StyleTransferPromptTemplate(),
            "style_aware": StyleAwarePromptTemplate(),
        }

    def improve(self, text: str) -> PromptImprovementResponse:
        normalized = text.strip()
        if not normalized:
            raise ValueError("Prompt must not be empty")
        if len(normalized) > 300:
            raise ValueError("Prompt must be at most 300 characters")

        intent = self._classifier.classify(normalized)
        prompt = Prompt(text=normalized, intent=intent)
        template = self._select_template(prompt)
        return PromptImprovementResponse(
            original_prompt=normalized,
            intent=intent,
            template_id=template.template_id,
            template_label=template.label,
            improved_prompt=template.apply(prompt),
            should_search=intent is not PromptIntent.PERSONAL_EDIT,
        )

    def _select_template(self, prompt: Prompt) -> PromptTemplate:
        if prompt.intent is PromptIntent.PERSONAL_EDIT:
            return self._templates["edit"]
        if re.search(r"\b(?:logo|icon)\b", prompt.text, re.IGNORECASE):
            return self._templates["logo_icon"]
        if re.search(r"\b(?:diagram|chart|flowchart)\b", prompt.text, re.IGNORECASE):
            return self._templates["diagram"]
        if re.search(
            r"\b(?:style transfer|in the style of|inspired by)\b",
            prompt.text,
            re.IGNORECASE,
        ):
            return self._templates["style_transfer"]
        if re.search(
            r"\b(?:digital artwork|digital art|digital illustration|"
            r"digital painting)\b",
            prompt.text,
            re.IGNORECASE,
        ):
            return self._templates["digital_art"]
        if re.search(
            r"\b(?:illustration|illustrated|cartoon|sketch|watercolou?r|aquarelle|"
            r"painting|drawing|comic|vector|clipart|pixel art)\b",
            prompt.text,
            re.IGNORECASE,
        ):
            return self._templates["illustration"]
        if re.search(
            r"\b(?:photorealistic|photographic|photograph|photo)\b",
            prompt.text,
            re.IGNORECASE,
        ):
            return self._templates["photorealistic"]
        return self._templates["style_aware"]
