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

import re

MODE_FIXED_DEMO = 'fixed_demo'
MODE_UPLOADED = 'uploaded'

#: Built-in demo companies. This is a display list, never a production whitelist:
#: uploaded/reviewed production data may use any valid company identifier.
BUILTIN_COMPANIES = {
    '000333': '美的集团 Midea Group',
    '000651': '格力电器 Gree',
    '002594': '比亚迪 BYD',
}

_BUILTIN_SLUGS = {'000333': 'Midea', '000651': 'Gree', '002594': 'BYD'}
_COMPANY_CODE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$')


def normalize_company(company) -> str:
    """Validate an opaque company identifier without restricting it to the demo set."""
    code = str(company or '').strip()
    if not code:
        raise ValueError('company is required')
    if not _COMPANY_CODE.fullmatch(code):
        raise ValueError('company must be 1-32 letters, digits, dots, dashes or underscores')
    return code


def company_name(company: str) -> str:
    """Display name for built-in companies; custom identifiers remain unchanged."""
    code = str(company or '').strip()
    return BUILTIN_COMPANIES.get(code, code)


def company_slug(company: str) -> str:
    """Short export label for built-in companies; custom identifiers stay opaque."""
    code = str(company or '').strip()
    return _BUILTIN_SLUGS.get(code, code or 'company')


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
