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
    capacity: str | None = None
    affiliate_setting: str | None = None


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
    ReplacementModel(
        "cooling", r"\b(?:air\s*con(?:ditioner)?|a/c|ac)\b",
        "Panasonic 1.0 HP ECO Premium Inverter (CS-U9CKQ / CU-U9CKQ)", 75.6 * 1000 / (30 * 9),
        "Panasonic Philippines U-series energy label",
        "https://www.panasonic.com/content/dam/pim/ph/en/RA/RAC-CS/RAC-CS-U-CKQ-SPP/Panasonic_RAC_PH_U_Leaflet_2026.pdf",
        "About 75.6 kWh per 30-day month at 9 hours/day under label conditions. The estimate scales with your saved hours. Room size, heat and thermostat settings affect actual use.",
        capacity="ac_1hp", affiliate_setting="AFFILIATE_URL_CS_U9CKQ",
    ),
    ReplacementModel(
        "kitchen", r"\b(?:refrigerator|fridge|ref)\b",
        "Haier 211 L frost-free refrigerator (HT220IVFBPH)", 23.7 * 1000 / (30 * 24),
        "Philippine DOE active refrigerator energy labels, June 2026",
        "https://d24qbtp4vooyzi.cloudfront.net/api/media/file/4.4%20List%20of%20Issued%20EL%20REF%20from%20January%20to%20June%2030%202026.pdf?prefix=dev%2Fmedia",
        "23.7 kWh per month on the DOE label. Compare with a similar-capacity frost-free refrigerator plugged in day and night. Temperature and door openings affect actual use.",
        capacity="fridge_210l", affiliate_setting="AFFILIATE_URL_HT220IVFBPH",
    ),
)
