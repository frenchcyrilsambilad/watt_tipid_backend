"""Comparable demo candidates with model-specific manufacturer specifications."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ReplacementModel:
    category: str
    name_pattern: str
    name: str
    watts: float
    source: str
    url: str
    fit_note: str


SOURCE_REVIEWED_ON = date(2026, 11, 15)

REPLACEMENT_MODELS = (
    ReplacementModel(
        "entertainment", r"\b(?:tv|television)\b",
        "Samsung The Frame 43-inch (QA43LS03HEGXXP)", 69,
        "Samsung Philippines specifications",
        "https://www.samsung.com/ph/lifestyle-tvs/the-frame/ls03he-43-inch-4k-samsung-vision-ai-smart-tv-qa43ls03hegxxp/",
        "Compare with a similar 43-inch TV and use typical on-mode watts for your current TV. Art Mode and standby are excluded.",
    ),
    ReplacementModel(
        "lighting", r"\b(?:bulb|lightbulb)\b",
        "Philips Essential LED E27 806 lm (8719514441194)", 7,
        "Philips Philippines specifications",
        "https://www.lighting.philips.com.ph/consumer/p/led-bulb-70w-a60-e27/8719514441194",
        "Check for an E27 socket and similar brightness (806 lm). This bulb is warm white and non-dimmable.",
    ),
)
