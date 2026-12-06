"""Two business modes with strict data boundaries.

Mode A (fixed demo): Midea 000333, inputs 2023-2024 FY only, forecast target 2025,
research PIT 2025-03-30. The 2025 annual report (published 2026-03-31) must never be
visible to the forecast, the agent investigation or the wiki lookup.

Mode B (uploaded): the anchor is the latest usable filing under the user's PIT, and
the forecast covers the three complete fiscal years after that filing's fiscal year.
A quarterly anchor keeps the remaining quarters of its own year as a current-year
estimate, which is separate from the three forward years.
"""
from __future__ import annotations

MODE_FIXED_DEMO = 'fixed_demo'
MODE_UPLOADED = 'uploaded'

#: The fixed research experiment. This is a product decision, not a data default:
#: adding newer filings to the database must not move these dates.
DEMO_COMPANY = '000333'
DEMO_INPUT_YEARS = (2023, 2024)
DEMO_TARGET_YEAR = 2025
DEMO_PIT = '2025-03-30'
DEMO_REQUIRED_PUBLISHED = {2023: '2024-03-28', 2024: '2025-03-29'}
DEMO_EXCLUDED_PUBLISHED = {2025: '2026-03-31'}
DEMO_EXCLUDED_QUARTERLY = {2025: '2025-10-30', 2026: '2026-10-30'}


def is_fixed_demo(mode: str | None) -> bool:
    return (mode or MODE_UPLOADED) == MODE_FIXED_DEMO


def demo_boundary() -> dict:
    """The immutable contract of the fixed demo."""
    return {
        'mode': MODE_FIXED_DEMO,
        'company': DEMO_COMPANY,
        'input_years': list(DEMO_INPUT_YEARS),
        'target_year': DEMO_TARGET_YEAR,
        'research_pit': DEMO_PIT,
        'required_published': DEMO_REQUIRED_PUBLISHED,
        'excluded_published': DEMO_EXCLUDED_PUBLISHED,
        'excluded_quarterly': DEMO_EXCLUDED_QUARTERLY,
        'note': ('The 2025 annual report is evaluation-only data. It is released only '
                 'after the 2025 forecast snapshot has been frozen.'),
    }


def forward_years(anchor_fiscal_year: int, count: int = 3) -> list[int]:
    """The three complete fiscal years following the anchor fiscal year."""
    return [int(anchor_fiscal_year) + offset for offset in range(1, count + 1)]
