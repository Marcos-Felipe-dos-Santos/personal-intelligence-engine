"""Recognize Markdown files that PIE generated from the diary.

Notes, reports and exports are copied around by sync tools. Wherever they
land, they must not enter the document index, which Claude can always read.
Here because the diary writes the marker and the index, which cannot import
`app`, looks for it.
"""

from __future__ import annotations

import re

DIARY_MARKER = "<!-- pie:diary -->"

# Files written before the marker existed: notes have raw_entry_id in the
# frontmatter, most reports and exports cite raw entries, two reports do not.
_OLDER = re.compile(
    r"\A---\n(?:.*\n)*?raw_entry_id: |^\s*(?:- )?\*{0,2}Raw Entry ID:|\A# (?:Decisions|Pending Tasks) Report\n\n\*\*Generated:",
    re.MULTILINE,
)


def is_diary_file(text: str) -> bool:
    return DIARY_MARKER in text or _OLDER.search(text) is not None
