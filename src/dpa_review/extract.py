"""Propose facts from the text of a DPA, for a person to review.

    dpa-review-extract --input dpa.md --out review
    python -m dpa_review.extract --input data/sample_dpa_text.md

Reads English DPA text (plain text or Markdown) and lists the facts of the input contract
(contract.py) that its wording suggests, each with the clause, the lines and the quote it comes
from. With --out, writes fact-proposal.json, the file to review, and fact-proposal.md, the same as
a table.

Every fact has the status "proposed". No check reads a proposal: dpa-review refuses the file
(exit 3), and dpa-review-convert (convert.py) writes a DPA description only once a person has
accepted or rejected every fact. Neither command runs a rule.

The extraction is a fixed list of wording patterns. The same text gives the same proposal, with no
model and no network. A pattern finds words, not legal effect: whether a clause does what the GDPR
requires is for the reviewer to decide. Wording that is negative, optional or close to a pattern
without matching it is listed under `to_check` and is not proposed.

Exit codes: 0 the proposal was written, whatever it holds; 3 it was not.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import re
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from dpa_review import __version__
from dpa_review.cli import EXIT_INPUT_ERROR, STDIN, ReviewArgumentParser
from dpa_review.contract import CONTRACT, YES_NO_PATTERN
from dpa_review.countries import countries_in, countries_in_cell

SCHEMA = "dpa-review.fact-proposal.v1"
PROPOSED, ACCEPTED, REJECTED = STATUSES = ("proposed", "accepted", "rejected")
# What the reviewer confirms before a conversion. A sub-processor or a destination that is missing from
# the input is never checked, so the lists must be complete, and a pattern cannot show that.
CONFIRMATIONS = {
    "all_subprocessors_listed": "the accepted facts name every sub-processor the DPA names or authorises",
    "all_destinations_listed": "the accepted facts name every country the processor transfers personal data to directly",
}
# List facts are proposed one by one, under the path of a new entry.
NEW_SUBPROCESSOR = "subprocessors[]"
NEW_DESTINATION = "transfers.destinations[]"

# Facts of the contract that no pattern looks for: they need a source other than the DPA's wording
# (the date of the review, the Data Privacy Framework List) or a judgement about the importer or the data.
NEVER_PROPOSED = (
    "review_date",
    "processing.includes_non_hr_data",
    "processing.includes_hr_data",
    *(
        f"{place}.{fact}"
        for place in (NEW_SUBPROCESSOR, "transfers")
        for fact in (
            "dpf_certified",
            "dpf_covers_non_hr_data",
            "dpf_covers_hr_data",
            "occasional_and_not_repetitive",
            "recipient_type",
            "scope_carve_out",
            "automated_processing",
        )
    ),
)

HOW_TO_REVIEW = (
    "Compare every fact with the lines it comes from. Set its status to \"accepted\" or \"rejected\"; correct "
    "the value first where it is wrong.",
    "Add a fact the text states and the list lacks as {\"status\": \"accepted\", \"path\": ..., \"value\": ...}; "
    "docs/input-format.md lists the paths.",
    "Read the entries under to_check and not_found: nothing was proposed for them.",
    "Set both entries under confirm to true once the accepted facts name every sub-processor and every "
    "destination country.",
    "Run dpa-review-convert on this file. It refuses the file while a fact is still \"proposed\".",
)
DISCLAIMER = (
    "These facts were proposed by fixed wording patterns and have not been reviewed. They are not legal advice "
    "and no check has read them."
)


# --- The text ----------------------------------------------------------------


@dataclass(frozen=True)
class Passage:
    """One heading, sentence, list item or table row of the DPA."""

    kind: str  # "heading", "text", "item" or "row"
    start: int  # offsets into the text
    end: int
    text: str  # the words to match: no markup, single spaces
    section: int  # the number of the heading above it
    headings: str  # the headings above it, lower case
    clause: str = ""  # the number the DPA gives it, such as "7.2" or "Annex 3"
    lead: Passage | None = None  # the line that opens the list the item is in ("The Processor shall:")
    cells: tuple[str, ...] = ()
    header: tuple[str, ...] = ()  # the first row of the table; empty for that row itself

    @property
    def words(self) -> str:
        return _lower(self.text)

    @property
    def context(self) -> str:
        """The passage with the lines that open its list, which hold the subject and any "not"."""
        return f"{self.lead.context} {self.words}" if self.lead else self.words


def _lower(text: str) -> str:
    """Lower case, with one spelling of sub-processor so that "processor" never matches inside it."""
    return re.sub(r"\bsub[- ]?(?:data )?(processor|contractor)", r"sub\1", text.lower())


# Characters replaced one for one, so offsets stay those of the text.
_PLAIN = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u2010": "-", "\u2011": "-",
    "\u00a0": " ", "\u202f": " ", "\t": " ", "\f": " ", "\v": " ", "\ufeff": " ",
})
# Wording a redline strikes out, within one paragraph.
_STRUCK = re.compile(r"~~(?:(?!\n[ ]*\n).)+?~~", re.DOTALL)
_FENCE = re.compile(r"^ {0,3}(?:`{3,}|~{3,})[^\n]*$", re.MULTILINE)
_LINK = re.compile(r"!?\[([^\[\]\n]*)\]\([^()\n]*\)")
_EMPHASIS = re.compile(r"\*(?! )|(?<=\S)\*|`|(?<!\w)_+(?=\w)|(?<=\w)_+(?!\w)|^ {0,3}>", re.MULTILINE)

_MARKDOWN_HEADING = re.compile(r" {0,3}(#{1,6}) +(.+?) *#* *")
_SEPARATOR = re.compile(r" *\|? *:?-{2,}:? *(?:\| *:?-{2,}:? *)*\|? *")
_UNDERLINE = re.compile(r" *(?:(?:- *){3,}|(?:= *){3,}|(?:\* *){3,}|(?:_ *){3,})")
_MARKER = re.compile(
    r" *(?:(?P<bullet>[-*+\u2022\u2013\u25aa\u25cf])|(?P<number>\d{1,3}(?:\.\d{1,3})+\.?|\d{1,3}[.)])"
    r"|(?P<letter>\((?:[a-z]|[ivx]{1,5}|\d{1,2})\)|(?:[a-z]|[ivx]{1,5})[.)])) +(?=\S)"
)
_LISTED = re.compile(r" *\d{1,3}[.)] ")  # two such lines in a row are a list, not headings
_ANNEX = re.compile(r"(?:annex|appendix|schedule|exhibit|attachment) (?:[ivx]+|\d+|[a-z])\b", re.IGNORECASE)
_NUMBERED = re.compile(
    r"(?P<named>\u00a7+ ?\d+[a-z]?|(?:article|art\.|clause|section) \d+(?:\.\d+)*)|(?P<number>\d{1,3}(?:\.\d{1,3})*)[.)]?(?= )",
    re.IGNORECASE,
)
_VERB = re.compile(
    r"\b(?:shall|will|must|may|can|is|are|has|have|does|applies|sets?|lists?|describes?|contains?|forms?|agrees?|"
    r"undertakes?|processes|includes?)\b",
    re.IGNORECASE,
)
_ABBREVIATION = re.compile(
    r"(?:\b(?:arts?|nos?|paras?|lit|sec|cl|inc|ltd|co|corp|llc|etc|cf|vs|st|abs|approx|e\.g|i\.e|u\.s|u\.k|u\.s\.a)"
    r"|^\(?\w{1,3}\)?)\.$",
    re.IGNORECASE,
)
# A sentence ends before a capital letter or a bracket; a semicolon only before the next "(b)" of a list.
_SENTENCE_END = re.compile(
    r"[.!?][\"')\]]* +(?=[\"'(\[]?[A-Z\u00a7(])|; *(?:(?:and|or) +)?(?=\((?:[a-z]|[ivx]{1,5}|\d{1,2})\) )"
)


def _spaces(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group())


def _without_comments(text: str) -> str:
    """The text with each HTML comment replaced by spaces; a comment is not part of the agreement."""
    parts, left = [], 0
    while (start := text.find("<!--", left)) >= 0 and (end := text.find("-->", start)) >= 0:
        parts += [text[left:start], re.sub(r"[^\n]", " ", text[start : end + 3])]
        left = end + 3
    return "".join([*parts, text[left:]])


def _collapse(text: str) -> str:
    return " ".join(text.split())


class Document:
    """The text of a DPA, split into passages that know their lines."""

    def __init__(self, text: str):
        self.text = text.replace("\r\n", "\n").replace("\r", "\n")
        self._newlines = [match.start() for match in re.finditer("\n", self.text)]
        self.passages: list[Passage] = []
        plain = _STRUCK.sub(_spaces, _without_comments(self.text.translate(_PLAIN)))
        plain = _FENCE.sub(_spaces, plain)
        plain = _LINK.sub(lambda m: (" " + m.group(1)).ljust(len(m.group())), plain)
        self._plain = _EMPHASIS.sub(_spaces, plain)
        self._headings: dict[int, tuple[str, str]] = {}  # level -> (text, clause)
        self._section = 0
        self._clause = ""
        self._leads: list[tuple[Any, Passage]] = []  # (marker style of the line that opens the list, the line)
        self._parse()

    # Positions

    def lines(self, start: int, end: int) -> list[int]:
        """The first and last line (1-based) of a span."""
        return [bisect.bisect_left(self._newlines, offset) + 1 for offset in (start, end - 1)]

    def quote(self, start: int, end: int) -> str:
        """The DPA's own words in a span, with its line breaks and block-quote marks as spaces."""
        return _collapse(re.sub(r"\n {0,3}>", "\n", self.text[start:end]))

    @property
    def line_count(self) -> int:
        return len(self._newlines) + (not self.text.endswith("\n") if self.text else 0)

    # Parsing

    def _parse(self) -> None:
        lines: list[tuple[int, str]] = []
        offset = 0
        for line in self._plain.split("\n"):
            lines.append((offset, line))
            offset += len(line) + 1
        self._markdown = any(_MARKDOWN_HEADING.fullmatch(line) for _, line in lines)
        block: list[Any] | None = None  # [start, end, match of the list marker or None]
        index = 0
        while index < len(lines):
            start, line = lines[index]
            following = lines[index + 1][1] if index + 1 < len(lines) else ""
            listed = _LISTED.match(line) and (_LISTED.match(following) or index and _LISTED.match(lines[index - 1][1]))
            index += 1
            is_table = "|" in line and "|" in following and _SEPARATOR.fullmatch(following)
            heading = _MARKDOWN_HEADING.fullmatch(line)
            marker = _MARKER.match(line)
            labelled = _LABEL_LINE.match(line)
            alone = block is None and not following.strip()
            if not line.strip() or is_table or heading or marker or labelled or _UNDERLINE.fullmatch(line):
                self._flush(block)
                block = None
            if not line.strip():
                continue
            if is_table:
                index = self._table(lines, index - 1)
            elif heading:
                self._heading(start + heading.start(2), start + heading.end(2), len(heading.group(1)))
            elif _UNDERLINE.fullmatch(line):
                continue
            elif not listed and self._is_plain_heading(line.strip(), following.strip(), alone):
                self._flush(block)
                block = None
                left = start + len(line) - len(line.lstrip())
                number = _NUMBERED.match(line.strip())
                level = 1 if _ANNEX.match(line.strip()) or not number else 2 + (number["number"] or "").count(".")
                self._heading(left, start + len(line.rstrip()), level)
            elif marker or block is None:
                block = [start, start + len(line), marker]
            else:
                block[1] = start + len(line)
        self._flush(block)

    def _is_plain_heading(self, line: str, following: str, alone: bool) -> bool:
        """Whether a line without Markdown markup is a heading: short, without a verb or a full stop."""
        words = len(line.split())
        if words > 12 or line[-1] in ".;:," or "|" in line or _VERB.search(line):
            return False
        if following and not re.match(r"[A-Z\d(\u00a7\-*\u2022|]", following):
            return False  # the line runs on
        if _ANNEX.match(line):
            return True
        if self._markdown or ": " in line or self._leads and _MARKER.match(line):
            return False
        if _NUMBERED.match(line) or (line.isupper() and len(line) > 3):
            return True
        return alone and line[0].isupper() and words <= 8 and not _MARKER.match(line)

    def _heading(self, start: int, end: int, level: int) -> None:
        text = _collapse(self._plain[start:end])
        annex, number = _ANNEX.match(text), _NUMBERED.match(text)
        clause = annex.group() if annex else (number["named"] or number["number"]) if number else ""
        self._headings = {depth: item for depth, item in self._headings.items() if depth < level}
        self._headings[level] = (text, clause)
        self._clause = next((item[1] for _, item in sorted(self._headings.items(), reverse=True) if item[1]), "")
        self._section += 1
        self._leads = []
        self._add("heading", start, end, self._clause)

    def _add(self, kind: str, start: int, end: int, clause: str, **more: Any) -> Passage:
        # The title of the document names no topic of a section, so it is left out.
        above = [text for text, _ in self._headings.values()]
        if self._section > 1 and len(above) > 1 and self.passages[0].text == above[0]:
            above = above[1:]
        text = more.pop("text", None) or _collapse(self._plain[start:end])
        passage = Passage(kind, start, end, text, self._section, _lower(" / ".join(above)), clause, **more)
        self.passages.append(passage)
        return passage

    def _flush(self, block: list[Any] | None) -> None:
        """Split a finished paragraph or list item into sentences."""
        if block is None:
            return
        start, end, marker = block
        clause, style = self._clause, None
        if marker:
            style = self._marker_style(marker)
            while self._leads and self._leads[-1][0] == style:
                self._leads.pop()  # this item follows the one that opened the inner list
            clause = self._item_clause(marker)
            start += marker.end()
        else:
            self._leads = []
        lead = self._leads[-1][1] if self._leads else None
        kind = "item" if marker else "text"
        last = None
        for left, right in self._sentences(start, end):
            last = self._add(kind, left, right, clause, lead=lead)
        if last and last.text.endswith(":"):
            self._leads.append((style, last))

    @staticmethod
    def _marker_style(marker: re.Match) -> tuple[Any, ...]:
        if marker["bullet"]:
            return ("bullet", len(marker.group()) - len(marker.group().lstrip()))
        if marker["number"]:
            return ("number", marker["number"].strip(".)").count("."))
        return ("letter", marker["letter"][0] == "(")

    def _item_clause(self, marker: re.Match) -> str:
        """The clause number of a list item: "7.2" for itself, "7.2(a)" for a letter under it."""
        if marker["number"]:
            number = marker["number"].strip(".)")
            if "." in number or not self._clause:
                self._clause = number
            return self._clause
        if marker["letter"] and self._clause:
            return f"{self._clause}({marker['letter'].strip('().')})"
        return self._clause

    def _sentences(self, start: int, end: int) -> Iterable[tuple[int, int]]:
        block = self._plain[start:end].replace("\n", " ")
        spans, left = [], 0
        for match in _SENTENCE_END.finditer(block):
            before = block[left : match.start() + 1].split()
            if match.group()[0] == "." and before and _ABBREVIATION.search(before[-1]):
                continue
            spans.append((left, match.end()))
            left = match.end()
        spans.append((left, len(block)))
        for first, last in spans:
            text = block[first:last]
            if text.strip():
                yield start + first + len(text) - len(text.lstrip()), start + first + len(text.rstrip())

    def _table(self, lines: list[tuple[int, str]], index: int) -> int:
        """Add the rows of a Markdown table and return the index of the line after it."""
        header: tuple[str, ...] = ()
        first = index
        while index < len(lines) and "|" in lines[index][1]:
            start, line = lines[index]
            if index != first + 1:  # the separator below the header
                cells = [_collapse(cell.replace("\\|", "|")) for cell in re.split(r"(?<!\\)\|", line)]
                if line.strip().startswith("|"):
                    cells = cells[1:]
                if line.strip().endswith("|"):
                    cells = cells[:-1]
                left = start + len(line) - len(line.lstrip())
                self._add(
                    "row", left, start + len(line.rstrip()), self._clause,
                    text=" | ".join(cells) or "|", cells=tuple(cells), header=header,
                )
                header = header or tuple(cells)
            index += 1
        self._leads = []
        return index


# --- Wording -----------------------------------------------------------------

_PROCESSOR = r"(?:data )?(?:processor|vendor|supplier|service provider|provider|data importer)"
_CONTROLLER = r"(?:data )?(?:controller|customer|client|data exporter)"
_PARTY = rf"\b(?:(?P<sub>subprocessors?|subcontractors?)|(?P<processor>{_PROCESSOR})|(?P<controller>{_CONTROLLER}))\b(?!')"
_ANY_PARTY = rf"\b(?:subprocessors?|subcontractors?|{_PROCESSOR}|{_CONTROLLER})\b"
_SUBJECT = re.compile(
    _PARTY + rf"(?:(?!{_ANY_PARTY}|\b(?:it|they)\b)[^.:]){{0,80}}?\b(?:shall|will|must|may|can|should|agrees?|undertakes?|warrants?|"
    r"ensures?|assists?|notifies|informs?|processes|implements?|takes?|maintains?|transfers|deletes|returns|"
    r"permits?|allows?|is (?:not )?(?:obliged|required)|acts?)\b"
)
_PRONOUN = re.compile(r"\b(?:it|they) (?:shall|will|must|may)\b")
_TOLD = re.compile(rf"\b{_CONTROLLER} (?:shall|will|must) be (?:notified|informed)\b")
# Negative words that belong to a positive clause.
_HARMLESS = re.compile(
    r"\bwithout (?:undue|unreasonable|any|any undue|culpable) delay\b|\b(?:not|no) later than\b|\bnot limited to\b"
    r"|\bwhether or not\b|\bnot only\b|\b(?:no|not) less (?:\w+ )?than\b|\bdoes not (?:relieve|affect)\b"
)
_NEGATIVE = re.compile(
    r"\b(?:not|no|never|neither|nor|none|cannot|waives?|waived|disclaims?|excludes?|excluded|exempt|declines?|refuses?)\b"
    r"|\b\w+n't\b"
)
_OPTIONAL = re.compile(rf"\b{_PROCESSOR} (?:may|might|can|could|should)\b|\bat (?:its|the processor's) (?:sole |own )?discretion\b")
_ASSIST = r"\b(?:assist|support|help|cooperat|co-operat|aid)\w*"
_INSTRUCTIONS = r"\b(?:documented|written)\b(?: \w+){0,2} instructions?\b"
_NOT_NAMED = "names no more than part of what this fact needs, or uses other words"


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text) is not None


def _subject(text: str) -> str:
    """Whose duty the wording states: "processor", "controller", "sub", or "" when it names no one."""
    if _TOLD.search(text):
        return ""
    match, pronoun = _SUBJECT.search(text), _PRONOUN.search(text)
    if pronoun and not (match and match.start() < pronoun.start()):
        # "Where the processor engages ..., it shall": the first party named.
        match = re.search(_PARTY, text[: pronoun.start()])
    return match.lastgroup or "" if match else ""


def _is_negative(text: str) -> bool:
    return _NEGATIVE.search(_HARMLESS.sub(" ", text)) is not None


@dataclass(frozen=True)
class Rule:
    """The wording that suggests one yes/no fact.

    `wording` holds alternatives; one of them must be found in full. `despite` is a positive clause
    worded with a negative ("shall not process ... except on documented instructions"). `apart_from`
    is wording that belongs to another clause. `topic` finds passages close to the fact, which are
    listed for the reviewer when no passage matches in full.
    """

    path: str
    wording: tuple[tuple[str, ...], ...]
    topic: tuple[str, ...]
    by: tuple[str, ...] = ("processor", "")
    despite: str = ""
    apart_from: str = ""


RULES = (
    Rule(
        "roles_defined",
        (
            (
                r"\bcontroller\b",
                r"\bprocessor\b",
                r"\bdetermines the purposes\b|\bprocess(?:es)?\b.*\bon behalf of the controller\b|\bacts? as\b",
            ),
            (r'\bcontroller\b', r'\bprocessor\b', r'\bis the (?:data )?(?:controller|processor)\b|"\s*(?:the )?(?:data )?processor\s*"'),
        ),
        (r"\broles? of the parties\b",),
        by=("processor", "controller", ""),
        apart_from=r"\bsubprocessor",
    ),
    Rule(
        "art28_clauses.process_on_documented_instructions",
        (
            (r"\bprocess(?:es|ed|ing)?\b", _INSTRUCTIONS, r"\b(?:only|solely|exclusively)\b"),
            (rf"\bnot (?:\w+ ){{0,2}}process\b.*\b(?:except|unless|other than|otherwise than|save)\b.*{_INSTRUCTIONS}",),
        ),
        (r"\binstructions?\b", r"\bprocess"),
        despite=rf"\bnot (?:\w+ ){{0,2}}process\b.*\b(?:except|unless|other than|otherwise than|save)\b.*{_INSTRUCTIONS}",
    ),
    Rule(
        "art28_clauses.confidentiality_commitment",
        (
            (
                r"\bconfidentiality\b|\bconfidential\b|\bsecrecy\b",
                r"\b(?:persons?|personnel|employees?|staff|individuals|people)\b",
                r"\b(?:bound|committed|commit|commitments?|obliged|undertaken?|undertakings?|subject to|obligations?|duty|duties)\b",
            ),
        ),
        (r"\bconfidential|\bsecrecy\b",),
    ),
    Rule(
        "art28_clauses.security_measures_art32",
        (
            (
                r"\btechnical and organi[sz]ational (?:security )?measures\b",
                r"\b(?:implement|maintain|take|adopt|apply|put in place)(?:s|ed)?\b",
            ),
            (r"\b(?:articles?|arts?\.?) 32\b", r"\bmeasures\b"),
        ),
        (r"\bsecurity measures\b|\borgani[sz]ational measures\b|\b(?:article|art\.?) 32\b",),
        apart_from=_ASSIST + r"|\bsubprocessor",
    ),
    Rule(
        "art28_clauses.assist_data_subject_requests",
        ((_ASSIST, r"\bdata subjects?\b", r"\brequests?\b|\brights\b"),),
        (r"\bdata subjects?\b.*\b(?:requests?|rights)\b|\b(?:requests?|rights)\b.*\bdata subjects?\b",),
    ),
    Rule(
        "art28_clauses.assist_security_breach",
        (
            (_ASSIST, r"\b(?:articles?|arts?\.?) 32 ?(?:to|-|\u2013|through|and) ?(?:(?:article|art\.?) )?36\b"),
            (_ASSIST, r"\bsecurity\b", r"\bbreach", r"\bimpact assessments?\b"),
        ),
        (_ASSIST, r"\bsecurity of (?:the )?processing\b|\bbreach|\bdata protection impact assessments?\b|\bprior consultation\b"),
    ),
    Rule(
        "art28_clauses.delete_or_return_on_termination",
        (
            (
                r"\b(?:delet|eras|destroy|return)\w*",
                r"\b(?:end|terminat\w+|expiry|expiration|expires?|completion|cessation)\b",
                r"\bdata\b|\bcopies\b",
            ),
        ),
        (r"\b(?:delet|eras|destroy)\w*|\breturn\w*\b.*\bdata\b", r"\bdata\b|\bcopies\b|\bbackups?\b"),
        apart_from=r"\bsubprocessor",
    ),
    Rule(
        "art28_clauses.audit_and_inspection_rights",
        (
            (
                r"\baudits?\b|\binspections?\b",
                r"\b(?:allow|permit|contribut|enabl|submit|entitl)\w*|\bright to\b|\bmake available\b|\bmay (?:conduct|carry out|perform|audit|inspect)\b",
            ),
        ),
        (r"\baudits?\b|\binspections?\b",),
        by=("processor", "controller", ""),
    ),
    Rule(
        "art28_clauses.subprocessor_flowdown",
        (
            (
                r"\bsub(?:processor|contractor)s?\b|\bother processors?\b|\banother processor\b",
                r"\bsame (?:\w+[ -]){0,3}obligations?\b",
                r"\b(?:impos|bind|bound|requir|subject|enter)\w*|\bflow(?:s|ed)? down\b",
            ),
        ),
        (r"\bsub(?:processor|contractor)s?\b|\bother processors?\b", r"\bobligations?\b|\bterms\b|\bprotections?\b"),
        by=("processor", "sub", ""),
        despite=r"\bnot (?:\w+ ){0,3}(?:engage|appoint|use|subcontract)\b.*\b(?:without|unless|until|before)\b.*\bsame\b",
    ),
    Rule(
        "breach_notification.controller_notifies_authority_art33",
        ((r"\bcontroller\b", r"\bnotif\w+\b", r"\bsupervisory authorit(?:y|ies)\b", r"\bbreach"),),
        (r"\bnotif\w+\b", r"\bsupervisory authorit"),
        by=("controller",),
    ),
    Rule(
        "transfers.transfer_impact_assessment",
        (
            (
                r"\btransfer impact assessments?\b|\btias?\b",
                r"\b(?:has|have) (?:been )?(?:\w+ ){0,2}(?:carried out|conducted|completed|performed|documented|prepared)\b"
                r"|\bis (?:attached|annexed|documented|set out)\b|\b(?:carried out|conducted|completed|documented|dated) (?:on|in)\b",
            ),
        ),
        (r"\btransfer impact assessments?\b|\btias?\b",),
        by=("processor", "controller", "sub", ""),
    ),
    Rule(
        "ccpa.service_provider_terms",
        ((r"\b(?:sell|selling|sale)\b", r"\b(?:retain|retaining|retention)\b", r"\bpersonal information\b|\bccpa\b|\bcpra\b"),),
        (r"\bccpa\b|\bcpra\b|\bcalifornia (?:consumer|privacy)\b|\bsell\b.*\bpersonal information\b",),
        despite=r"\b(?:not|neither|never|prohibited|refrain)\b.*\b(?:sell|selling|sale)\b|\bprohibit\w*\b.*\b(?:sell|selling|sale)\b",
    ),
)


# A placeholder, or a pointer to another part of the document, is not a description.
_PLACEHOLDER = re.compile(
    r"\W*|(?:tbd|tbc|n/?a|none|not applicable)\W*|to be (?:completed|agreed|defined|confirmed|determined|inserted).*"
    r"|\[.*\]\W*|\W*_{2,}\W*|\W*x{3,}\W*",
    re.IGNORECASE,
)
_POINTER = re.compile(
    r"(?:is |are )?(?:please )?(?:see|refer to|cf\.?|as (?:set out|described|specified|defined|listed|agreed) in|"
    r"(?:set out|described|specified|defined|listed) in)\b.*",
    re.IGNORECASE,
)
_YES_NO = re.compile(YES_NO_PATTERN)
_NOT_APPLICABLE = re.compile(r"\W*(?:n/?a|none|not applicable)?\W*", re.IGNORECASE)
# A list item that opens like a sentence is a clause, not the name of a sub-processor.
_CLAUSE_START = re.compile(r"(?:the|an?|each|every|any|all|where|if|when|no|this|these|such|as|in|for|upon) ", re.IGNORECASE)

_PROCESSING = r"(?: of (?:the )?(?:data )?processing(?: of personal data)?)?"
# The labels a DPA puts before each processing detail, as a whole heading, table cell or "Label:".
_LABELS = {
    "processing.subject_matter": rf"subject[- ]matter{_PROCESSING}(?: of (?:this |the )?(?:agreement|dpa))?",
    "processing.duration": rf"duration{_PROCESSING}(?: of (?:this |the )?(?:agreement|dpa))?|term of (?:the )?processing",
    "processing.nature_and_purpose": rf"nature and purposes?{_PROCESSING}|purposes? and nature{_PROCESSING}",
    "processing.data_types": r"(?:types?|categories|category|kinds?) of (?:the )?(?:personal )?data\b(?! subjects?)(?: (?:processed|concerned|transferred))?|personal data (?:types|categories)",
    "processing.data_subjects": r"(?:(?:categories|category|types?|groups?) of )?(?:the )?data subjects?(?: (?:concerned|affected|categories))?"
    r"(?: whose personal data (?:is|are) (?:processed|transferred))?",
}
_NATURE_OR_PURPOSE = rf"(?:nature|purposes?){_PROCESSING}"  # one of the two alone
_LISTS = ("processing.data_types", "processing.data_subjects")
# Such a line starts a new paragraph, also without a blank line above it.
_LABEL_LINE = re.compile(
    r" *(?:the )?(?:" + "|".join((*_LABELS.values(), _NATURE_OR_PURPOSE, _CONTROLLER, _PROCESSOR))
    + r")(?: *:| [\u2013\u2014-] )",
    re.IGNORECASE,
)
_NUMBERING = re.compile(r"^(?:\u00a7+ ?\d+\w?|\(?[\da-z]{1,3}(?:\.\d+)*[.)]|\d+(?:\.\d+)*)\s+|^(?:the|our)\s+", re.IGNORECASE)
_STATES = r"(?:is|are|shall be|will be|includes?|comprises?|covers?|consists? of|corresponds to|equals|concerns?|lasts?)"

_TIME = (
    r"(?:with(?:out| no)? (?:any )?(?:undue |unreasonable |culpable )?delay|immediately|promptly|as soon as (?:reasonably )?(?:possible|practicable)"
    r"|(?:within|(?:not|no) later than|at the latest within|at the latest)(?: a (?:maximum|period) of)?(?: at most)? "
    r"(?:\w+(?:-\w+)? )?\(?\d*\)? ?(?:\w+ )?(?:hours?|days?|h)\b)"
)
_TIMING = re.compile(rf"\b{_TIME}(?:[^.;:]{{0,100}}?\b{_TIME})*", re.IGNORECASE)

# What a DPA calls each transfer mechanism of the contract. The other mechanisms are recorded by hand.
_MECHANISMS = {
    "sccs": r"\bstandard contractual clauses\b|\bsccs?\b",
    "dpf": r"\bdata privacy framework\b|\bdpf\b",
    "bcr": r"\bbinding corporate rules\b|\bbcrs?\b",
    "adequacy": r"(?<!no )(?<!an )\badequacy\b|(?<!absence of )(?<!without )\ban adequacy decision\b",
    "code_of_conduct": r"\bcodes? of conduct\b",
    "derogation_art49": r"\bderogations?\b|\b(?:article|art\.?) 49\b",
}


def _mechanisms(text: str) -> list[str]:
    found = [name for name, pattern in _MECHANISMS.items() if _has(pattern, _lower(text))]
    # The Data Privacy Framework rests on an adequacy decision, and the contract records it as dpf.
    return [name for name in found if not (name == "adequacy" and "dpf" in found)]


_NAME_COLUMN = r"(?:legal |company |full )?name\b.*|subprocessors?\b.*|company|(?:legal )?entity|vendor|provider"
_COUNTRY_COLUMN = r".*\b(?:country|countries|locations?|place|region|seat|address)\b.*"
_MECHANISM_COLUMN = r".*\b(?:mechanism|safeguards?|transfers?|basis)\b.*"
_PURPOSE_COLUMN = r".*\b(?:purpose|services?|activity|activities|function|description|tasks?|role|processing|subject)\b.*"


# --- Facts -------------------------------------------------------------------


class Extractor:
    """Applies the wording patterns to one document."""

    def __init__(self, text: str):
        self.document = Document(text)
        self.passages = self.document.passages
        self.prose = [passage for passage in self.passages if passage.kind in {"text", "item"}]
        self.facts: list[dict[str, Any]] = []
        self.to_check: list[dict[str, Any]] = []

    def run(self) -> None:
        self._names()
        for rule in RULES:
            self._flag(rule)
        self._processing()
        self._authorisation()
        self._breach()
        used = self._subprocessors()
        self._transfers(used)
        order = {path: index for index, path in enumerate(_all_paths())}
        self.facts.sort(key=lambda fact: (order[_general(fact["path"])], fact["source"]["lines"][0]))
        self.to_check.sort(key=lambda entry: (entry["lines"], entry["about"]))

    # Recording

    def _source(self, passage: Passage) -> dict[str, Any]:
        source: dict[str, Any] = {}
        if passage.clause:
            source["clause"] = passage.clause
        source["lines"] = self.document.lines(passage.start, passage.end)
        source["quote"] = self.document.quote(passage.start, passage.end)
        if passage.lead:
            source["lead_in"] = {
                "lines": self.document.lines(passage.lead.start, passage.lead.end),
                "quote": self.document.quote(passage.lead.start, passage.lead.end),
            }
        return source

    def _propose(self, path: str, value: Any, passage: Passage, note: str = "") -> None:
        for fact in self.facts:
            # Two entries of a list may be equal by mistake, which is for the reviewer to see.
            if fact["path"] == path and fact["value"] == value and path != NEW_SUBPROCESSOR:
                return
        fact = {"status": PROPOSED, "path": path, "value": value, "source": self._source(passage)}
        if note:
            fact["note"] = note
        self.facts.append(fact)

    def _check(self, about: str, reason: str, passage: Passage) -> None:
        source = self._source(passage)
        entry = {"about": about, "reason": reason, "lines": source["lines"], "quote": source["quote"]}
        if entry not in self.to_check:
            self.to_check.append(entry)

    def _proposed(self, path: str) -> bool:
        return any(_general(fact["path"]) == path for fact in self.facts)

    def _where(self, passages: Iterable[Passage]) -> str:
        spans = []
        for passage in passages:
            first, last = self.document.lines(passage.start, passage.end)
            spans.append(str(first) if first == last else f"{first}-{last}")
        return ("line " if len(spans) == 1 and "-" not in spans[0] else "lines ") + ", ".join(spans)

    def _doubt(self, passage: Passage, despite: str = "") -> str:
        """Why wording that matches is not proposed, or ""."""
        if despite and _has(despite, passage.context):
            return ""
        if _is_negative(passage.context):
            return "the wording is negative or holds a negative part"
        if _OPTIONAL.search(passage.context):
            return "the wording gives an option, not a duty"
        return ""

    # Yes/no facts

    def _flag(self, rule: Rule) -> None:
        matched, doubtful, near = [], [], []
        for passage in self.prose:
            words, context = passage.words, passage.context
            # An item may take part of the wording from the line that opens its list, but not all of it.
            full = any(
                all(_has(pattern, context) for pattern in alternative)
                and any(_has(pattern, words) for pattern in alternative)
                and not (passage.lead and all(_has(pattern, passage.lead.context) for pattern in alternative))
                for alternative in rule.wording
            )
            if full and not (rule.apart_from and _has(rule.apart_from, context)):
                if _subject(context) not in rule.by:
                    continue
                doubt = self._doubt(passage, rule.despite)
                (doubtful if doubt else matched).append((passage, doubt))
            elif all(_has(pattern, context) for pattern in rule.topic) and any(_has(p, words) for p in rule.topic):
                near.append(passage)
        for passage, doubt in doubtful:
            self._check(rule.path, doubt, passage)
        if matched:
            notes = []
            if len(matched) > 1:
                notes.append(f"Also matched: {self._where(p for p, _ in matched[1:])}.")
            if doubtful:
                notes.append(f"Compare {self._where(p for p, _ in doubtful)}, listed under to_check.")
            self._propose(rule.path, True, matched[0][0], " ".join(notes))
        else:
            for passage in near:
                if passage.lead not in near:  # the line that opens a list stands for its items
                    self._check(rule.path, _NOT_NAMED, passage)

    # Title and parties

    def _names(self) -> None:
        titles = [p for p in self.passages if p.kind != "row"][:1]
        if titles and len(titles[0].text.split()) <= 14 and _has(r"\bagreement\b|\baddendum\b|\bdpa\b", titles[0].words):
            self._propose("agreement", titles[0].text, titles[0])
        defined = re.compile(
            r'\(\s*(?:(?:hereinafter|hereafter|the|as|also)\s+|referred to as\s+)*"\s*(?:the )?'
            rf'(?:(?P<controller>{_CONTROLLER})|(?P<processor>{_PROCESSOR}))\s*"[^()]*\)',
            re.IGNORECASE,
        )
        for passage in self.prose:
            left = 0
            for match in defined.finditer(passage.text):
                before = re.split(r"\bbetween\b:?", passage.text[left : match.start()])[-1]
                name = re.sub(r"^(?:[\s,;:]|\(?\d\)|and\b|by\b)+", "", before).split(",")[0].strip()
                left = match.end()
                if name and len(name) <= 100:
                    self._propose(match.lastgroup, name, passage)
        for passage in self.passages:
            label, value = self._label(passage)
            for path, party in (("controller", _CONTROLLER), ("processor", _PROCESSOR)):
                if value and re.fullmatch(rf"(?:the )?{party}(?: name)?", label) and len(value) <= 100:
                    if not _VERB.search(value) and not _PLACEHOLDER.fullmatch(value):
                        self._propose(path, value.rstrip(". "), passage)

    @staticmethod
    def _label(passage: Passage) -> tuple[str, str]:
        """The label and the value of "Label: value" or of a two-column table row."""
        if passage.kind == "row":
            if len(passage.cells) < 2:
                return "", ""
            label, value = passage.cells[:2]
        elif passage.kind in {"text", "item"}:
            match = re.fullmatch(r"(.{3,90}?) ?(?::| [\u2013\u2014-](?= ))(.*)", passage.text)
            label, value = match.groups() if match else (passage.text, "")
        else:
            label, value = passage.text, ""
        return _NUMBERING.sub("", _NUMBERING.sub("", label.strip(" :"))).lower(), value.strip()

    # The processing details

    def _processing(self) -> None:
        for path, pattern in _LABELS.items():
            # "The duration of the processing is ...": the label opens the sentence.
            stated = re.compile(rf"(?:the |our )?(?:{pattern}) (?:[^.:,]{{0,40}} )?{_STATES}\b(?: the following:?)?:?(.*)", re.IGNORECASE)
            for index, passage in enumerate(self.passages):
                label, value = self._label(passage)
                if label and re.fullmatch(pattern, label):
                    if value:
                        self._detail(path, value, passage)
                    else:
                        self._detail_below(path, passage, self.passages[index + 1 :])
                    continue
                sentence = stated.match(passage.text) if passage.kind in {"text", "item"} else None
                if sentence and sentence.group(1).strip(" :."):
                    if _is_negative(passage.words):
                        self._check(path, "the wording is negative or holds a negative part", passage)
                    else:
                        self._detail(path, sentence.group(1).strip(), passage)
                elif sentence or passage.text.endswith(":") and _has(rf"\b(?:{pattern})\b", passage.words):
                    self._detail_below(path, passage, self.passages[index + 1 :])
            if not self._proposed(path) and not any(entry["about"] == path for entry in self.to_check):
                for passage in self.passages:
                    if passage.kind == "heading" and _has(rf"\b(?:{pattern})\b", passage.words):
                        self._check(path, "a heading names it, but the text below was not read as a value", passage)
        if not self._proposed("processing.nature_and_purpose"):
            for passage in self.passages:
                label, _ = self._label(passage)
                if re.fullmatch(_NATURE_OR_PURPOSE, label):
                    self._check("processing.nature_and_purpose", "nature and purpose are stated apart", passage)

    def _detail(self, path: str, value: str, passage: Passage) -> None:
        value = value.strip().rstrip(".;").strip()
        if _PLACEHOLDER.fullmatch(value) or _YES_NO.fullmatch(value):
            self._check(path, "the value is a placeholder", passage)
        elif _POINTER.fullmatch(value):
            self._check(path, "the value only points to another part of the document", passage)
        else:
            self._propose(path, _split_list(value) if path in _LISTS else value, passage)

    def _detail_below(self, path: str, label: Passage, below: list[Passage]) -> None:
        """The value of a label that stands alone: the list or the first sentence below it."""
        own = [p for p in below if p.section == label.section and p.kind != "heading"]
        opens = label.kind != "heading" and label.text.endswith(":")
        if opens:
            own = [p for p in own if p.lead == label]
        items: list[Passage] = []
        for passage in own:
            if passage.kind != "item" or _has(r"\b(?:shall|must|will|may)\b", passage.words):
                break  # a clause is not an entry of the list
            items.append(passage)
        if items and path in _LISTS:
            values = [value for item in items if (value := item.text.rstrip(".;, ")) and not _PLACEHOLDER.fullmatch(value)]
            values = [re.sub(r"[;,] (?:and|or)$", "", value) for value in values]
            if values:
                whole = Passage(
                    "item", items[0].start, items[-1].end, "", label.section, label.headings, label.clause,
                    lead=label if opens else None,
                )
                self._propose(path, list(dict.fromkeys(values)), whole)
                return
        first = own[0] if own else None
        # The sentence below may state the detail itself, or label another one; then it is read on its own.
        if first and first.kind == "text" and not first.text.endswith(":"):
            if not any(_has(rf"\b(?:{pattern})\b", first.words) for pattern in _LABELS.values()):
                self._detail(path, first.text, first)
                return
        if label.kind != "heading":
            self._check(path, "a label without a value that a pattern could read", label)

    # Sub-processor authorisation

    def _authorisation(self) -> None:
        path = "art28_clauses.subprocessor_authorization"
        about = r"\bsub(?:processor|contractor|contract)\w*|\banother processor\b|\bother processors?\b"
        written = r"(?:(?:prior|written|and|or|general|specific) )*"
        kinds = {
            "general": rf"\bgeneral {written}(?:authori[sz]ation|consent|approval)\b|\bgenerally authori[sz]e",
            "specific": rf"\bspecific {written}(?:authori[sz]ation|consent|approval)\b|\bspecifically authori[sz]e",
        }
        refused = r"\b(?:not|no) (?:\w+ ){0,4}(?:grant|give|provide|constitute)\w*\b|\bno (?:general|specific)\b"
        near = []
        for passage in self.prose:
            if not _has(about, passage.context) or not _has(r"\bauthori[sz]|\bconsent|\bapprov", passage.words):
                continue
            found = [kind for kind, pattern in kinds.items() if _has(pattern, passage.words)]
            if len(found) == 2:
                self._check(path, "names both a general and a specific authorisation", passage)
            elif found and _has(refused, passage.context):
                self._check(path, "the wording is negative or holds a negative part", passage)
            elif found:
                self._propose(path, found[0], passage)
            else:
                near.append(passage)
        if not self._proposed(path):
            for passage in near:
                self._check(path, "an authorisation or consent that is called neither general nor specific", passage)

    # Breach notification

    def _breach(self) -> None:
        path, timing = "breach_notification.processor_notifies_controller", "breach_notification.timing"
        breach = r"\bbreach|\bsecurity incident"
        told = (
            rf"\b(?:notif(?:y|ies)|informs?|reports?|alerts?)\b(?:(?!{_ANY_PARTY}).){{0,120}}\b{_CONTROLLER}\b"
            rf"|\b{_CONTROLLER} (?:shall|will|must) be (?:notified|informed)\b"
            rf"|\b(?:notified|reported|communicated) (?:\w+ ){{0,3}}to (?:the )?{_CONTROLLER}\b"
        )
        matched, near = [], []
        for passage in self.prose:
            if not _has(breach, passage.context):
                continue
            if _has(told, passage.context) and _subject(passage.context) in {"processor", ""}:
                doubt = self._doubt(passage)
                if doubt:
                    self._check(path, doubt, passage)
                else:
                    matched.append(passage)
            elif _has(r"\bnotif|\binform|\breport", passage.words) and not _has(r"\bauthorit", passage.words):
                if _subject(passage.context) != "controller":
                    near.append(passage)
        if not matched:
            for passage in near:
                self._check(path, _NOT_NAMED, passage)
            return
        note = f"Also matched: {self._where(matched[1:])}." if len(matched) > 1 else ""
        self._propose(path, True, matched[0], note)
        sections = {passage.section for passage in matched}
        for passage in self.prose:
            follows = passage.section in sections and _has(r"\bnotif|\binform|\breport", passage.words)
            if passage not in matched and (not follows or _has(r"\bauthorit", passage.context)):
                continue
            stated = _TIMING.search(passage.text)
            if not stated:
                continue
            if passage in matched or not self._doubt(passage) and _subject(passage.context) in {"processor", ""}:
                self._propose(timing, stated.group(), passage)
            else:
                self._check(timing, "a time for a notice, in wording that is negative, optional or about another party", passage)

    # Sub-processors

    def _subprocessors(self) -> set[int]:
        """Propose one entry per sub-processor listed. Returns the starts of the passages it read."""
        used: set[int] = set()
        for passage in self.passages:
            under = "subprocessor" in passage.headings or passage.lead and "subprocessor" in passage.lead.words
            if passage.kind == "row":
                columns = _columns(passage.header)
                if not passage.header or not (under or "subprocessor" in _lower(" ".join(passage.header))):
                    continue
                used.add(passage.start)
                if "name" not in columns:
                    self._check("subprocessors", "a table on sub-processors without a name column", passage)
                    continue
                self._subprocessor(
                    passage,
                    **{key: passage.cells[column] for key, column in columns.items() if column < len(passage.cells)},
                )
            elif passage.kind == "item" and under and not _VERB.search(passage.text) and not _CLAUSE_START.match(passage.text):
                match = re.match(r"(.+?)(?:,| \(| [\u2013\u2014-] |:| in (?=(?:the )?[A-Z]))(.*)", passage.text)
                places = _codes(match.group(2)) if match else []
                if match and places and match.group(1)[0].isupper():
                    used.add(passage.start)
                    purpose = re.search(r"(?:: | [\u2013\u2014-] )([^:\u2013\u2014]+)$", passage.text)
                    self._subprocessor(
                        passage, name=match.group(1), country=match.group(2),
                        purpose=purpose.group(1).rstrip(".;") if purpose and not _codes(purpose.group(1)) else "",
                        mechanism=match.group(2),
                    )
                elif passage.text[0].isupper():
                    self._check("subprocessors", "listed below a line on sub-processors, but names no country the tool knows", passage)
        return used

    def _subprocessor(self, passage: Passage, name: str = "", country: str = "", purpose: str = "", mechanism: str = "") -> None:
        name, notes = name.strip(" .;"), []
        if _PLACEHOLDER.fullmatch(name):
            self._check("subprocessors", "a row without a name", passage)
            return
        places = _codes(country)
        entry: dict[str, Any] = {"name": name, "country": places[0] if len(places) == 1 else None}
        if not places:
            notes.append("No country the tool knows is named: add the code before accepting.")
        elif len(places) > 1:
            notes.append(f"More than one country is named ({', '.join(places)}): add one entry per country.")
        if purpose and not _PLACEHOLDER.fullmatch(purpose):
            entry["purpose"] = purpose.strip()
        bases = _mechanisms(mechanism)
        if len(bases) == 1 and not _is_negative(_lower(mechanism)):
            entry["transfer_mechanism"] = bases[0]
        elif bases:
            notes.append(f"The transfer mechanism is not clear ({', '.join(bases)}): add transfer_mechanism.")
        elif re.fullmatch(r"\W*none\W*", mechanism, re.IGNORECASE):
            entry["transfer_mechanism"] = "none"
        elif passage.kind == "row" and not _NOT_APPLICABLE.fullmatch(mechanism):
            notes.append("The transfer mechanism was not recognised: add transfer_mechanism if the DPA names one.")
        self._propose(NEW_SUBPROCESSOR, entry, passage, " ".join(notes))

    # Transfers

    def _transfers(self, used: set[int]) -> None:
        moves = r"\btransfers?\b|\btransferred\b|\btransferring\b|\bexport(?:s|ed)?\b"
        kept = r"\b(?:stor|host|process|access|locat|replicat)\w*|\bdata cent(?:re|er)s?\b"
        for passage in self.passages:
            if passage.start in used:
                continue
            if passage.kind == "row":
                columns = _columns(passage.header)
                if "country" not in columns or "mechanism" not in columns or len(passage.cells) <= max(columns.values()):
                    if countries_in(passage.text):
                        self._check("subprocessors", "a table row that names a country, in a table not known to list sub-processors", passage)
                    continue
                places, bases = _codes(passage.cells[columns["country"]]), _mechanisms(passage.cells[columns["mechanism"]])
                if not places:
                    self._check("transfers.destinations", "a row on transfers that names no country the tool knows", passage)
                self._destinations(passage, places, bases)
                continue
            if passage.kind == "heading":
                continue
            places, words = countries_in(passage.text), passage.words
            if _has(moves, words) and _has(r"\bdata\b|\bthird countr", passage.context):
                if not places:
                    if _has(r"\bthird countr|\boutside (?:of )?the (?:eea|eu|european)|\binternational", words) or _mechanisms(words):
                        self._check("transfers.destinations", "a transfer to a country that is not named", passage)
                elif "subprocessor" in passage.context:
                    self._check("transfers.destinations", "a transfer that involves a sub-processor: record it on the entry of the sub-processor or as a direct destination", passage)
                elif _subject(passage.context) == "controller":
                    self._check("transfers.destinations", "a transfer by the controller, not by the processor", passage)
                elif _is_negative(passage.context):
                    self._check("transfers.destinations", "the wording is negative or holds a negative part", passage)
                else:
                    self._destinations(passage, places, _mechanisms(words))
            elif places and "subprocessor" in passage.context:
                self._check("subprocessors", "a sentence on sub-processors that names a country", passage)
            elif places and _has(kept, words) and _has(r"\bdata\b", words):
                self._check("transfers.destinations", "names a country where data is kept, processed or accessed", passage)

    def _destinations(self, passage: Passage, places: list[str], bases: list[str]) -> None:
        for place in places:
            self._propose(NEW_DESTINATION, place, passage)
            if len(places) == 1 or len(bases) == 1:
                for basis in bases:
                    self._propose(f"transfers.mechanisms.{place}", basis, passage)
        if len(places) > 1 and len(bases) > 1:
            self._check("transfers.mechanisms", "more than one country and more than one mechanism in one passage", passage)


def _codes(text: str) -> list[str]:
    """The countries a cell or a list item names, by name or by a code on its own or in brackets."""
    found = countries_in_cell(text)
    for bracket in re.findall(r"\(([A-Z, /]+)\)?", text):
        found += [code for code in countries_in_cell(bracket) if code not in found]
    return found


def _columns(header: tuple[str, ...]) -> dict[str, int]:
    """Which column of a table holds the name, the country, the mechanism and the purpose."""
    found: dict[str, int] = {}
    for key, pattern in (
        ("name", _NAME_COLUMN), ("mechanism", _MECHANISM_COLUMN), ("country", _COUNTRY_COLUMN), ("purpose", _PURPOSE_COLUMN),
    ):
        for index, cell in enumerate(header):
            if index not in found.values() and re.fullmatch(pattern, _lower(cell)):
                found[key] = index
                break
    return found


def _split_list(text: str) -> list[str]:
    """The entries of "a, b (c, d) and e", without splitting inside brackets."""
    text = re.sub(r"<br ?/?>", ";", text)
    separator = r"; ?" if ";" in text else r", ?"
    parts = re.split(separator + r"(?![^()]*\))", text)
    if ";" not in text:
        parts[-1:] = re.split(r" and (?![^()]*\))", parts[-1], maxsplit=1)
    entries = [re.sub(r"^(?:and|or) ", "", part.strip()).rstrip(". ") for part in parts]
    return list(dict.fromkeys(entry for entry in entries if entry))


# --- The proposal ------------------------------------------------------------


def _general(path: str) -> str:
    """A fact path without its country: transfers.mechanisms.US is transfers.mechanisms."""
    return ".".join(path.split(".")[:2])


def _all_paths() -> list[str]:
    """Every fact the extractor may propose, in the order of the contract."""
    paths = []
    for key, spec in CONTRACT.items():
        if key in {"$schema", "evidence"}:
            continue
        if spec.kind == "section":
            paths += [NEW_DESTINATION if f"{key}.{name}" == "transfers.destinations" else f"{key}.{name}" for name in spec.fields]
        else:
            paths.append(NEW_SUBPROCESSOR if spec.kind == "entries" else key)
    return [path for path in paths if path not in NEVER_PROPOSED]


def propose(content: bytes, name: str) -> dict[str, Any]:
    """The proposal for one DPA text. Raises ValueError when the content is not UTF-8 text."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{name} is not valid UTF-8 text: {exc.reason}") from exc
    if "\0" in text:
        raise ValueError(f"{name} is not a text file. Save the DPA as plain text or Markdown first.")
    if not text.strip("\ufeff \t\r\n"):
        raise ValueError(f"{name} holds no text")
    extractor = Extractor(text)
    extractor.run()
    found = {_general(fact["path"]) for fact in extractor.facts}
    return {
        "schema": SCHEMA,
        "text": {
            "file": name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "lines": extractor.document.line_count,
        },
        "how_to_review": list(HOW_TO_REVIEW),
        "confirm": dict.fromkeys(CONFIRMATIONS, False),
        "facts": extractor.facts,
        "to_check": extractor.to_check,
        "not_found": [path for path in _all_paths() if path not in found],
        "disclaimer": DISCLAIMER,
    }


def proposal_json(proposal: dict[str, Any]) -> str:
    """The text of fact-proposal.json."""
    return json.dumps(proposal, indent=2, ensure_ascii=False) + "\n"


def _cell(text: str) -> str:
    """Text made safe for one Markdown table cell."""
    return _collapse(text).replace("|", "\\|").replace("<", "&lt;")


def _lines(lines: list[int]) -> str:
    return str(lines[0]) if lines[0] == lines[1] else f"{lines[0]}-{lines[1]}"


def quoted(source: dict[str, Any]) -> str:
    """The quote of a source, after the line that opens its list."""
    lead = source.get("lead_in")
    return f"{lead['quote']} [\u2026] {source['quote']}" if lead else source["quote"]


def render_markdown(proposal: dict[str, Any]) -> str:
    """The proposal as Markdown, to read next to the DPA."""
    facts, text = proposal["facts"], proposal["text"]
    count = f"{len(facts)} fact{'s' if len(facts) != 1 else ''}"
    lines = [
        f"# Facts proposed from {_cell(text['file'])}",
        "",
        f"**Not reviewed: {count} proposed. No check has read them.**",
        "",
        f"Text: {text['lines']} lines, SHA-256 {text['sha256']}",
        "",
        "## Proposed facts",
        "",
    ]
    if facts:
        lines += ["| Status | Fact | Value | Clause | Lines | Quote | Note |", "| --- | --- | --- | --- | --- | --- | --- |"]
        for fact in facts:
            source = fact["source"]
            lines.append(
                f"| {fact['status']} | `{fact['path']}` | {_cell(json.dumps(fact['value'], ensure_ascii=False))} "
                f"| {_cell(source.get('clause', 'none'))} | {_lines(source['lines'])} | {_cell(quoted(source))} "
                f"| {_cell(fact.get('note', 'none'))} |"
            )
    else:
        lines.append("No pattern matched. The patterns read English text only.")
    lines += ["", "## To check by hand", "", "Passages near a fact for which nothing was proposed from them.", ""]
    if proposal["to_check"]:
        lines += ["| About | Lines | Reason | Quote |", "| --- | --- | --- | --- |"]
        for entry in proposal["to_check"]:
            lines.append(
                f"| `{entry['about']}` | {_lines(entry['lines'])} | {_cell(entry['reason'])} | {_cell(entry['quote'])} |"
            )
    else:
        lines.append("None.")
    lines += [
        "",
        "## No fact proposed",
        "",
        "The text may still state these: " + (", ".join(f"`{path}`" for path in proposal["not_found"]) or "none") + ".",
        "",
        "## How to review",
        "",
        "Edit `fact-proposal.json`:",
        "",
        *(f"{number}. {step}" for number, step in enumerate(proposal["how_to_review"], 1)),
        "",
        "---",
        "",
        f"_{proposal['disclaimer']}_",
        "",
    ]
    return "\n".join(lines)


# --- Command line ------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = ReviewArgumentParser(
        prog="dpa-review-extract",
        description="Propose facts from the English text of a DPA for a person to review. No check reads a proposal.",
        epilog="Exit codes: 0 the proposal was written, whatever it holds; 3 it was not (unreadable text, an output "
        "file that already exists, or a usage error).",
    )
    parser.add_argument("--input", required=True, help="The DPA as plain text or Markdown, or '-' for standard input.")
    parser.add_argument(
        "--out",
        default=None,
        help="Output directory for fact-proposal.json and fact-proposal.md. Existing files are never overwritten, "
        "because they may hold a review.",
    )
    parser.add_argument(
        "--format", choices=("md", "json"), default="md", help="What to print: Markdown (default) or JSON."
    )
    parser.add_argument("--quiet", action="store_true", help="Print nothing on standard output; needs --out.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.quiet and not args.out:
        parser.error("--quiet needs --out: without it the proposal would be written nowhere")
    try:
        return _run(args)
    except Exception:
        # Python exits 1 on an uncaught exception, which reads as NEEDS_REVIEW for dpa-review.
        traceback.print_exc()
        print("error: dpa-review-extract failed unexpectedly, so no proposal was written.", file=sys.stderr)
        return EXIT_INPUT_ERROR


def _run(args: argparse.Namespace) -> int:
    try:
        content = sys.stdin.buffer.read() if args.input == STDIN else Path(args.input).read_bytes()
        proposal = propose(content, "standard input" if args.input == STDIN else Path(args.input).name)
    except OSError as exc:
        print(f"error: cannot read {args.input}: {exc.strerror or exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    outputs = {"fact-proposal.json": proposal_json(proposal), "fact-proposal.md": render_markdown(proposal)}
    if args.out:
        out_dir = Path(args.out)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            existing = [name for name in outputs if (out_dir / name).exists()]
            if existing:
                print(
                    f"error: {args.out} already holds {' and '.join(existing)}, which may record a review. "
                    "Choose another --out directory.",
                    file=sys.stderr,
                )
                return EXIT_INPUT_ERROR
            for name, text in outputs.items():
                (out_dir / name).write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"error: cannot write to {args.out}: {exc.strerror or exc}", file=sys.stderr)
            return EXIT_INPUT_ERROR
    if not args.quiet:
        sys.stdout.write(outputs["fact-proposal.json" if args.format == "json" else "fact-proposal.md"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
