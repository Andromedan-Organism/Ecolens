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
    def apply(self, prompt: Prompt) -> str:
        """Rewrite a prompt as a concise, task-specific instruction."""


class EditPromptTemplate(PromptTemplate):
    template_id = "edit_existing"
    label = "Edit existing image"

    def apply(self, prompt: Prompt) -> str:
        return _complete_sentence(prompt.text)


class PhotorealisticPromptTemplate(PromptTemplate):
    template_id = "photorealistic"
    label = "Photorealistic"

    _PREFIX = re.compile(
        r"^\s*(?P<article>a|an|the)\s+"
        r"(?:photorealistic|photographic|photo|photograph)\s+"
        r"(?:(?:image|picture|photo|photograph)\s+)?(?:of\s+)?"
        r"(?P<subject>.+)$",
        re.IGNORECASE,
    )

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        match = self._PREFIX.match(prompt.text)
        if match:
            subject = match.group("subject").strip()
            has_determiner = re.match(
                r"^(?:a|an|the|this|these|those|my|our)\b",
                subject,
                re.IGNORECASE,
            )
            if not has_determiner:
                article = match.group("article").lower()
                if article in {"a", "an"}:
                    article = "an" if subject[0].lower() in "aeiou" else "a"
                subject = f"{article} {subject}"
            return _complete_sentence(f"Create a photorealistic image of {subject}")
        return _create_image(prompt.text)


class DigitalArtPromptTemplate(PromptTemplate):
    template_id = "digital_art"
    label = "Digital art"

    _SUFFIX = re.compile(
        r"^(?P<subject>.+?)\s+(?:in\s+)?digital\s+"
        r"(?:art|artwork|illustration|painting)(?P<details>\s+.*)?$",
        re.IGNORECASE,
    )

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        match = self._SUFFIX.match(prompt.text.strip())
        if match:
            subject = match.group("subject").strip()
            details = (match.group("details") or "").strip()
            description = f"Create a digital artwork depicting {subject}"
            if details:
                description += f", {details}"
            return _complete_sentence(description)
        return _create_image(prompt.text)


class IllustrationPromptTemplate(PromptTemplate):
    template_id = "illustration"
    label = "Illustration"

    _WATERCOLOR = re.compile(
        r"^\s*(?:a|an|the)\s+watercolou?r\s+"
        r"(?:(?:painting|illustration|drawing)\s+)?of\s+",
        re.IGNORECASE,
    )

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        subject = self._WATERCOLOR.sub("", prompt.text).strip()
        if subject != prompt.text:
            return _complete_sentence(f"Create a watercolor illustration of {subject}")
        return _create_image(prompt.text)


class LogoPromptTemplate(PromptTemplate):
    template_id = "logo_icon"
    label = "Logo or icon"

    _LOGO_FOR = re.compile(r"^\s*(?:a|an|the)\s+(?:logo|icon)\s+for\s+", re.IGNORECASE)

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        subject = self._LOGO_FOR.sub("", prompt.text).strip()
        if subject != prompt.text:
            return _complete_sentence(
                f"Design a logo for {subject}. Keep it simple, recognizable, "
                "and legible at small sizes"
            )
        return _create_image(prompt.text)


class DiagramPromptTemplate(PromptTemplate):
    template_id = "diagram"
    label = "Diagram"

    _DIAGRAM_OF = re.compile(
        r"^\s*(?:a|an|the)\s+(?:diagram|chart|flowchart)\s+of\s+",
        re.IGNORECASE,
    )

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        subject = self._DIAGRAM_OF.sub("", prompt.text).strip()
        if subject != prompt.text:
            return _complete_sentence(
                f"Create a diagram showing {subject}. Organize the information "
                "clearly and use concise, legible labels"
            )
        return _create_image(prompt.text)


class StyleTransferPromptTemplate(PromptTemplate):
    template_id = "style_transfer"
    label = "Style transfer"

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        return _create_image(prompt.text)


class StyleAwarePromptTemplate(PromptTemplate):
    template_id = "style_aware"
    label = "Style-aware"

    def apply(self, prompt: Prompt) -> str:
        if _is_instruction(prompt.text):
            return _complete_sentence(prompt.text)
        return _create_image(prompt.text)


def _is_instruction(text: str) -> bool:
    return bool(
        re.match(
            r"^\s*(?:create|generate|draw|paint|illustrate|design|make|show|"
            r"depict|render|edit|modify|remove|replace|add|turn|transform|"
            r"apply|produce|visuali[sz]e)\b",
            text,
            re.IGNORECASE,
        )
    )


def _create_image(text: str) -> str:
    subject = text.strip()
    subject = re.sub(r"^(A|An|The)\b", lambda match: match.group(1).lower(), subject)
    return _complete_sentence(f"Create an image of {subject}")


def _complete_sentence(text: str) -> str:
    sentence = re.sub(r"\s+", " ", text.strip())
    if not sentence:
        return sentence
    sentence = sentence[0].upper() + sentence[1:]
    if sentence[-1] not in ".!?":
        sentence += "."
    return sentence


class PromptImprovementService:
    """Classify a prompt and rewrite it using a task-specific rule."""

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
