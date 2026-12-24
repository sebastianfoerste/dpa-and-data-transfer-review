"""Deterministic DPA and international data-transfer checks.

Each rule maps a single, observable feature of a Data Processing Agreement (DPA)
to a citation, a severity, and a plain-language finding. The rules are intentionally
boring: they do not interpret, they check whether a required, citeable element is
present, missing, or needs human review. This is a review packet, never legal advice.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, asdict, replace
from datetime import date
from typing import Any, Callable, Mapping

# --- Reference data (kept small, explicit, and citeable) ---------------------

# EEA member states (data transfers within the EEA are not "third country" transfers): the 27 Member
# States named in Article 3 of European Council Decision (EU) 2023/2061, and the EFTA States of Article
# 2(b) of the EEA Agreement. In the GDPR as incorporated into that Agreement, "Member State(s)" includes
# the EFTA States (Decision of the EEA Joint Committee No 154/2018, Article 1, adaptation (b)).
# sources/manifest.json records the texts and which codes rest on each ("eea_states").
EEA = {
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU",
    "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES",
    "SE", "IS", "LI", "NO",
}
# The date those texts were read.
EEA_AS_OF = "2026-12-22"


_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _day(text: str) -> date:
    """A date as the Official Journal writes it, such as "26 January 2026"."""
    day, month, year = text.split()
    return date(int(year), _MONTHS.index(month) + 1, int(day))


# Whether a decision covers the importer, judged from the facts the input records about it.
COVERED = "COVERED"
NOT_COVERED = "NOT_COVERED"
UNRESOLVED = "UNRESOLVED"

# How a decision stood on the review date.
IN_FORCE = "IN_FORCE"
NOT_YET_APPLICABLE = "NOT_YET_APPLICABLE"
EXPIRED = "EXPIRED"
EARLIER_VERSION = "EARLIER_VERSION"

# The kinds of importer `recipient_type` records, and the values of `scope_carve_out`.
RECIPIENT_TYPES = ("private_commercial", "public_body", "non_profit")
SCOPE_CARVE_OUT_VALUES = ("none", "applies")
# The facts about an importer that the scope conditions of a decision read: per destination under
# `transfers`, or on a sub-processor entry. Each is optional, and an omitted or null fact leaves the
# condition it decides unresolved.
RECIPIENT_FACTS = ("recipient_type", "scope_carve_out", "automated_processing")

# Interpretation, adopted as the owner's answer of 10 November 2026 ("adoption dates, with a note").
ADOPTION_DATE_NOTE = (
    "the decision sets no date from which it applies; it is addressed to the Member States and takes effect "
    "on notification, which its Official Journal text does not date, so the tool reads it as applying from "
    "its date of adoption"
)
AMENDMENT_DATE_NOTE = (
    "an amending act that sets no date from which it applies takes effect on notification, which its "
    "Official Journal text does not date, so the tool dates the amendment by its adoption"
)


@dataclass(frozen=True)
class Condition:
    """One scope condition a decision's operative part sets, read from a recorded fact about the importer.

    `fact` is one of RECIPIENT_FACTS. A recorded value in `covered` meets the condition, one in
    `not_covered` fails it, and anything else, an omitted or null fact included, leaves it unresolved:
    an unresolved condition never counts as adequacy. `interpretation` states a reading of the decision
    that maps the input's categories onto its text; a finding the condition decides repeats it.
    """

    fact: str
    covered: frozenset
    not_covered: frozenset
    pinpoint: str
    requirement: str
    interpretation: str = ""


@dataclass(frozen=True)
class Amendment:
    """An act that changed a decision's scope or validity, dated by its adoption (ADOPTION_DATE_NOTE)."""

    act: str
    adopted: str
    celex: str
    effect: str  # what it changed, completing "which ..."


@dataclass(frozen=True)
class AdequacyDecision:
    """A Commission adequacy decision for one third country or international organisation, as its
    Official Journal text (snapshotted under sources/oj) states it.

    `scope_limit` restates the limit the decision's operative part sets on what it covers: the
    recipients, the processing or the purposes. It is empty when Article 1 covers personal data
    transferred from the Union without such a limit. `conditions` model that limit as facts the input
    records about the importer; a decision with a scope limit and no conditions (Brazil, the Faroe
    Islands) is read as covering every importer, a reading `scope_reading` states, and a finding that
    relies on it asks the reviewer to confirm the limit. A decision whose conditions model only part of
    its limit (Israel: Article 2) states the reading of the rest in `scope_reading` too. `directive_era` marks a decision adopted under
    Article 25(6) of Directive 95/46/EC, which stays in force under Art. 45(9) GDPR until amended,
    replaced or repealed. `amending_acts` are the acts its citation names; `amended` says what they
    changed, for the reference table in docs/rules.md; `amendments` are the acts that changed its scope
    or validity, which a review date before them turns into a review state. `expires` is the date the
    decision itself sets for its expiry, read as its last day of validity, and `applies_from` the date it
    sets for its application (`applies_from_source` names the article). Dates are written as the
    Official Journal writes them. `international_organisation` describes a destination that is an
    international organisation rather than a country; its code is not an ISO country code.
    """

    country: str  # ISO 3166-1 alpha-2 code, or "EPO" for the European Patent Organisation
    name: str
    act: str
    adopted: str
    oj: str
    celex: str
    directive_era: bool = False
    scope_limit: str = ""
    amending_acts: tuple[str, ...] = ()
    amended: str = ""
    expires: str = ""
    provision: str = "Art. 1"  # the operative provision a citation names
    conditions: tuple[Condition, ...] = ()
    scope_reading: str = ""
    amendments: tuple[Amendment, ...] = ()
    applies_from: str = ""
    applies_from_source: str = ""
    international_organisation: str = ""

    @property
    def limited(self) -> bool:
        return bool(self.scope_limit)

    @property
    def articles(self) -> tuple[str, ...]:
        """The GDPR provisions a transfer on this decision rests on."""
        return ("45(1)", "45(9)") if self.directive_era else ("45(1)",)

    @property
    def documents(self) -> tuple[str, ...]:
        """The acts a finding that relies on this decision cites, the decision with its operative provision."""
        return (f"{self.act}, {self.provision}", *self.amending_acts)

    @property
    def basis(self) -> str:
        """The decision as a finding names it."""
        text = f"Art. 45(1); {self.act} of {self.adopted}, {self.provision}"
        if self.amending_acts:
            text += ", as last amended by " + " and ".join(self.amending_acts)
        if self.directive_era:
            text += ", in force under Art. 45(9)"
        if self.expires:
            text += f", which expires on {self.expires}"
        return text

    @property
    def start(self) -> str:
        """The first day the tool reads the decision as applying."""
        return self.applies_from or self.adopted

    @property
    def start_note(self) -> str:
        if self.applies_from:
            return f"{self.applies_from_source} of the decision says that it applies from {self.applies_from}."
        return f"Interpretation: {ADOPTION_DATE_NOTE}."

    @property
    def expiry_note(self) -> str:
        return (
            f"Interpretation: the decision says that it shall expire on {self.expires}; the tool reads that "
            "day as its last day of validity."
        )

    def standing(self, review_date: date | None) -> tuple[str, str]:
        """How the decision stood on the review date, and why when it did not stand as modelled.

        Without a review date the decision is read as it stands in this table. Before its start date
        or after its expiry it does not apply. Before an amending act that changed its scope or validity
        it stood in an earlier version, which the table does not model; the reason names every such act
        adopted after the review date, because an earlier one may change only the expiry while a later one
        changes the scope.
        """
        if review_date is None:
            return IN_FORCE, ""
        on = f"on the review date, {review_date.isoformat()}"
        if review_date < _day(self.start):
            start = (
                f"{self.applies_from_source} says that it applies from {self.start}"
                if self.applies_from
                else f"the tool reads it as applying from {self.start}"
            )
            return NOT_YET_APPLICABLE, f"{on}, it did not yet apply: {start}"
        if self.expires and review_date > _day(self.expires):
            return EXPIRED, f"{on}, it had expired: the tool reads {self.expires} as its last day of validity"
        later = [amendment for amendment in self.amendments if review_date < _day(amendment.adopted)]
        if later:
            acts = ", and before ".join(f"{a.act} of {a.adopted}, which {a.effect}" for a in later)
            return EARLIER_VERSION, (
                f"{on}, it stood before {acts}; the tool models only the decision as last amended"
            )
        return IN_FORCE, ""

    def evaluate(self, facts: Mapping[str, Any]) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        """(outcome, reasons, interpretations) for an importer with these recorded facts.

        A failed condition makes the outcome NOT_COVERED, whatever the others record; otherwise an
        unresolved one makes it UNRESOLVED. The reasons and interpretations are those of the conditions
        that decided the outcome. A decision without conditions covers every importer.
        """
        met: list[Condition] = []
        failed: list[Condition] = []
        unresolved: list[Condition] = []
        for condition in self.conditions:
            value = facts.get(condition.fact)
            if isinstance(value, (str, bool)) and value in condition.covered:
                met.append(condition)
            elif isinstance(value, (str, bool)) and value in condition.not_covered:
                failed.append(condition)
            else:
                unresolved.append(condition)
        if failed:
            outcome, decisive = NOT_COVERED, failed
        elif unresolved:
            outcome, decisive = UNRESOLVED, unresolved
        else:
            outcome, decisive = COVERED, met
        reasons = tuple(
            f"under {c.pinpoint}, {c.requirement} ({_recorded_as(c.fact, facts.get(c.fact))})" for c in decisive
        )
        return outcome, reasons, tuple(c.interpretation for c in decisive if c.interpretation)


def _recorded_as(fact: str, value: Any) -> str:
    """What the input records for a fact, in the words of the input."""
    if value is None:
        return f"{fact} not recorded"
    if isinstance(value, bool):
        return f"recorded: {fact} {'true' if value else 'false'}"
    return f'recorded: {fact} "{value}"'


# The date every entry below was last read against the decision's record on EUR-Lex: the operative
# part (Article 1 and, for Israel, Article 2), the date of adoption, the OJ reference, and the
# EUR-Lex record of the act's status (in force; an end of validity only for the United Kingdom). The
# amending acts were read too: Implementing Decision (EU) 2016/2295 replaced the articles on suspending
# data flows and on monitoring in each decision adopted under Directive 95/46/EC and left Article 1
# unchanged; the Isle of Man corrigendum (OJ L 208, 10.6.2004, p. 47) restates the same Article 1. The
# EUR-Lex record of the Israel decision lists one corrigendum (CELEX 32011D0061R(01)), for the Hungarian
# text only. The Uruguay decision's title refers to automated processing, but its Article 1 sets no such
# limit, so the entry has none.
ADEQUACY_VERIFIED_ON = "2026-11-10"

# The date the table was last checked as a whole: every Official Journal text it rests on (sources/oj)
# re-fetched and found byte-identical, and the Publications Office's Cellar searched for later adequacy
# acts (sources/manifest.json, "recheck"). A review date after it gets a note that later acts are not
# reflected, and `dpa-review-table-age` reports how old it is.
TABLE_AS_OF = "2026-11-14"

# GDPR Art. 99(2): "It shall apply from 25 May 2018." Before that day Directive 95/46/EC governed
# transfers (repealed by Art. 94(1) GDPR). The tool models only the GDPR, so a review date before it
# gets a note on every transfer finding and no change of state (owner question 5, answer A, of
# 15 November 2026).
GDPR_APPLIES_FROM = "2018-05-25"

# The United Kingdom before its adequacy decision, as Implementing Decision (EU) 2021/1772 describes it.
# Recital 12: it "withdrew from the European Union on 31 January 2020", and "Union law continued to apply in
# the United Kingdom during the transition period until 31 December 2020". Recital 288 and footnote 79 then
# refer to "the interim provision under Article 782 of the EU-UK Trade and Cooperation Agreement", the
# footnote for "a period of maximum six months ending at the latest on 30 June 2021". The Agreement itself
# is not among the sources, so a finding cites the decision and says only that the provision may have
# covered the transfer.
UK_COUNTRY = "GB"
UK_UNION_LAW_UNTIL = "2020-12-31"
UK_INTERIM_PROVISION = "the interim provision under Article 782 of the EU-UK Trade and Cooperation Agreement"

# The reading of Article 1 of the Canadian decision through its recital 5 (owner's answer of
# 10 November 2026: private-sector scope; a non-profit goes to review).
_CANADA_RECIPIENTS = (
    "recital 5 says that the Act applies to private sector organisations acting in the course of "
    "commercial activities, not to organisations under the Federal Privacy Act or regulated by the public "
    "sector at a provincial level, nor to non-profit organisations and charitable activities unless they "
    "are of a commercial nature; the tool reads a private commercial organisation as covered, a public body "
    "as not covered and a non-profit as unresolved. It does not model recital 5's statement that the Act does "
    "not cover employment data used for non-commercial purposes other than that relating to employees in the "
    "federally regulated private sector, or the exemptions for organisations under substantially similar "
    "provincial laws (recital 6)."
)
_JAPAN_RECIPIENTS = (
    "recital 32 excludes the government and administrative agencies at central and local level from the "
    "definition of a personal information handling business operator, and recital 33 reads 'business' to "
    "include not-for-profit activities; the tool reads a private commercial organisation and a non-profit "
    "as business operators and a public body as not covered."
)

# Third countries and international organisations with a Commission adequacy decision (Art. 45),
# keyed by ISO code ("EPO" for the European Patent Organisation). The EU-US Data Privacy Framework
# decision is DPF_ADEQUACY below: it covers only listed organisations, so a US transfer relies on it
# through the dpf mechanism and the US is not on this list.
ADEQUACY: dict[str, AdequacyDecision] = {
    decision.country: decision
    for decision in (
        AdequacyDecision(
            "AD", "Andorra", "Commission Decision 2010/625/EU", "19 October 2010",
            "OJ L 277, 21.10.2010, p. 27", "32010D0625", directive_era=True,
        ),
        AdequacyDecision(
            "AR", "Argentina", "Commission Decision 2003/490/EC", "30 June 2003",
            "OJ L 168, 5.7.2003, p. 19", "32003D0490", directive_era=True,
        ),
        AdequacyDecision(
            "BR", "Brazil", "Commission Implementing Decision (EU) 2026/179", "26 January 2026",
            "OJ L, 2026/179, 28.1.2026", "32026D0179",
            scope_limit=(
                "Its Article 1 covers only personal data transferred to controllers and processors in "
                "Brazil subject to the General Data Protection Law (LGPD)."
            ),
            scope_reading=(
                "the input records no fact for this limit, and the tool reads every importer in Brazil as "
                "a controller or processor subject to the LGPD, public or private (recitals 25 and 26); the "
                "exemptions from the LGPD the decision describes from recital 30 are not modelled"
            ),
        ),
        AdequacyDecision(
            "CA", "Canada", "Commission Decision 2002/2/EC", "20 December 2001",
            "OJ L 2, 4.1.2002, p. 13", "32002D0002", directive_era=True,
            scope_limit=(
                "Its Article 1 covers only personal data transferred to recipients subject to the "
                "Personal Information Protection and Electronic Documents Act."
            ),
            conditions=(
                Condition(
                    "recipient_type",
                    covered=frozenset({"private_commercial"}),
                    not_covered=frozenset({"public_body"}),
                    pinpoint="Art. 1 and recital 5",
                    requirement=(
                        "the importer must be subject to the Personal Information Protection and Electronic "
                        "Documents Act"
                    ),
                    interpretation=_CANADA_RECIPIENTS,
                ),
            ),
        ),
        AdequacyDecision(
            "CH", "Switzerland", "Commission Decision 2000/518/EC", "26 July 2000",
            "OJ L 215, 25.8.2000, p. 1", "32000D0518", directive_era=True,
        ),
        AdequacyDecision(
            "EPO", "European Patent Organisation", "Commission Implementing Decision (EU) 2025/1382",
            "15 July 2025", "OJ L, 2025/1382, 18.7.2025", "32025D1382",
            international_organisation=(
                "The European Patent Organisation is an international organisation with its seat in Munich "
                "(recital 7 of the decision)"
            ),
        ),
        AdequacyDecision(
            "FO", "Faroe Islands", "Commission Decision 2010/146/EU", "5 March 2010",
            "OJ L 58, 9.3.2010, p. 17", "32010D0146", directive_era=True,
            scope_limit=(
                "Its Article 1 covers only personal data transferred to recipients subject to the Act on "
                "Processing of Personal Data (the Faeroese Act)."
            ),
            scope_reading=(
                "the input records no fact for this limit, and the tool reads every recipient in the Faroe "
                "Islands as subject to the Faeroese Act"
            ),
            applies_from="15 June 2010",
            applies_from_source="Article 7",
        ),
        AdequacyDecision(
            "GB", "United Kingdom", "Commission Implementing Decision (EU) 2021/1772", "28 June 2021",
            "OJ L 360, 11.10.2021, p. 1", "32021D1772",
            amending_acts=("Commission Implementing Decision (EU) 2025/2574",),
            amended=(
                "Implementing Decision (EU) 2025/1226 of 24 June 2025 extended it to 27 December 2025; "
                "Implementing Decision (EU) 2025/2574 of 19 December 2025 (OJ L, 2025/2574, 23.12.2025) "
                "repealed its Article 1(2), which excluded data transferred for purposes of United Kingdom "
                "immigration control, and replaced its Article 4, so that it expires on 27 December 2031"
            ),
            expires="27 December 2031",
            provision="Art. 1(1)",
            amendments=(
                Amendment(
                    "Commission Implementing Decision (EU) 2025/1226", "24 June 2025", "32025D1226",
                    "moved its expiry from 27 June 2025 to 27 December 2025",
                ),
                Amendment(
                    "Commission Implementing Decision (EU) 2025/2574", "19 December 2025", "32025D2574",
                    "repealed its Article 1(2), the exclusion of data transferred for purposes of United "
                    "Kingdom immigration control, and moved its expiry to 27 December 2031",
                ),
            ),
        ),
        AdequacyDecision(
            "GG", "Guernsey", "Commission Decision 2003/821/EC", "21 November 2003",
            "OJ L 308, 25.11.2003, p. 27", "32003D0821", directive_era=True,
        ),
        AdequacyDecision(
            "IL", "Israel", "Commission Decision 2011/61/EU", "31 January 2011",
            "OJ L 27, 1.2.2011, p. 39", "32011D0061", directive_era=True,
            scope_limit=(
                "Its Article 1 covers only automated international transfers of personal data or, "
                "where a transfer is not automated, data subject to further automated processing in "
                "Israel, and its Article 2 limits it to the State of Israel as defined in accordance "
                "with international law."
            ),
            provision="Art. 1(1)",
            scope_reading=(
                "the input records no fact for the limit of Article 2, and the tool reads every importer as "
                "located in the State of Israel as defined in accordance with international law"
            ),
            conditions=(
                Condition(
                    "automated_processing",
                    covered=frozenset({True}),
                    not_covered=frozenset({False}),
                    pinpoint="Art. 1(1)",
                    requirement=(
                        "the transfer must be automated or, where it is not, the data must be subject to "
                        "further automated processing in the State of Israel"
                    ),
                ),
            ),
        ),
        AdequacyDecision(
            "IM", "Isle of Man", "Commission Decision 2004/411/EC", "28 April 2004",
            "OJ L 151, 30.4.2004, p. 48", "32004D0411", directive_era=True,
        ),
        AdequacyDecision(
            "JE", "Jersey", "Commission Decision 2008/393/EC", "8 May 2008",
            "OJ L 138, 28.5.2008, p. 21", "32008D0393", directive_era=True,
        ),
        AdequacyDecision(
            "JP", "Japan", "Commission Implementing Decision (EU) 2019/419", "23 January 2019",
            "OJ L 76, 19.3.2019, p. 1", "32019D0419",
            scope_limit=(
                "Its Article 1 covers only personal data transferred to personal information handling "
                "business operators in Japan subject to the Act on the Protection of Personal "
                "Information as complemented by the Supplementary Rules set out in its Annex I, and "
                "Article 1(2) excludes, to the extent of the purposes it lists, press organisations, "
                "persons engaged in professional writing, universities and other organisations or "
                "groups aimed at academic studies, religious bodies and political bodies."
            ),
            conditions=(
                Condition(
                    "recipient_type",
                    covered=frozenset({"private_commercial", "non_profit"}),
                    not_covered=frozenset({"public_body"}),
                    pinpoint="Art. 1(1) and recitals 32 and 33",
                    requirement=(
                        "the importer must be a personal information handling business operator subject to "
                        "the Act on the Protection of Personal Information"
                    ),
                    interpretation=_JAPAN_RECIPIENTS,
                ),
                Condition(
                    "scope_carve_out",
                    covered=frozenset({"none"}),
                    not_covered=frozenset({"applies"}),
                    pinpoint="Art. 1(2)",
                    requirement=(
                        "the importer must fall within none of the categories of Art. 1(2)(a) to (e) (press "
                        "organisations, persons engaged in professional writing, academic organisations, "
                        "religious bodies and political bodies, each to the extent of the purposes listed "
                        "there)"
                    ),
                ),
            ),
        ),
        AdequacyDecision(
            "KR", "Republic of Korea", "Commission Implementing Decision (EU) 2022/254", "17 December 2021",
            "OJ L 44, 24.2.2022, p. 1", "32022D0254",
            scope_limit=(
                "Its Article 1 covers only personal data transferred to entities in the Republic of "
                "Korea subject to the Personal Information Protection Act as complemented by the "
                "additional safeguards set out in its Annex I, and Article 1(2) excludes, to the extent "
                "of the purposes it lists, religious organisations (missionary activities), political "
                "parties (nomination of candidates) and entities subject to oversight by the Financial "
                "Services Commission for the processing of personal credit information under the "
                "Credit Information Act."
            ),
            conditions=(
                Condition(
                    "scope_carve_out",
                    covered=frozenset({"none"}),
                    not_covered=frozenset({"applies"}),
                    pinpoint="Art. 1(2)",
                    requirement=(
                        "the importer must fall within none of the categories of Art. 1(2)(a) to (c) (religious "
                        "organisations for their missionary activities, political parties for the "
                        "nomination of candidates, and entities overseen by the Financial Services "
                        "Commission for personal credit information under the Credit Information Act)"
                    ),
                ),
            ),
        ),
        AdequacyDecision(
            "NZ", "New Zealand", "Commission Implementing Decision 2013/65/EU", "19 December 2012",
            "OJ L 28, 30.1.2013, p. 12", "32013D0065", directive_era=True, provision="Art. 1(1)",
        ),
        AdequacyDecision(
            "UY", "Uruguay", "Commission Implementing Decision 2012/484/EU", "21 August 2012",
            "OJ L 227, 23.8.2012, p. 11", "32012D0484", directive_era=True, provision="Art. 1(1)",
            scope_reading=(
                "the decision's title refers to automated processing of personal data, but its Article 1(1) "
                "sets no such limit, and the tool follows Article 1(1)"
            ),
        ),
    )
}

# Destinations that are international organisations rather than countries. A transfer to one is a
# Chapter V transfer (Art. 44) even where its seat is in the EEA, so the EEA exemption never applies.
INTERNATIONAL_ORGANISATIONS = frozenset(
    code for code, decision in ADEQUACY.items() if decision.international_organisation
)

# EU-US Data Privacy Framework (DPF): Commission Implementing Decision (EU) 2023/1795 of
# 10 July 2023, adopted under Art. 45(3). It is an adequacy decision, not an Art. 46
# safeguard. Its Article 1 limits the adequacy finding to organisations in the United
# States that are included in the "Data Privacy Framework List" maintained by the U.S.
# Department of Commerce. A listed certification states the data it covers, and the
# exporter checks that it covers the type of data transferred (HR or non-HR data). HR data
# from the employment context is covered only where the organisation's self-certification
# extends to it (DPF Principles, Annex I, Supplemental Principles 6 "Self-Certification"
# and 9 "Human Resources Data").
DPF_COUNTRY = "US"
DPF_DECISION = "Commission Implementing Decision (EU) 2023/1795"
DPF_ADEQUACY = AdequacyDecision(
    DPF_COUNTRY, "United States", DPF_DECISION, "10 July 2023", "OJ L 231, 20.9.2023, p. 118", "32023D1795",
    scope_limit=(
        "Its Article 1 covers only personal data transferred to organisations in the United States that "
        "are included in the 'Data Privacy Framework List' maintained by the U.S. Department of Commerce."
    ),
)
# The decision for the United States before the DPF decision. Recital 5 of Implementing Decision (EU) 2023/1795:
# the judgment of 16 July 2020 in Case C-311/18 "invalidated Commission Implementing Decision (EU) 2016/1250
# on a previous transatlantic data flow framework, the EU-U.S. Privacy Shield"; its footnote 10 dates that
# decision to 12 July 2016. The table does not model it.
PRIVACY_SHIELD_INVALIDATED = "2020-07-16"
PRIVACY_SHIELD_NOTE = (
    "The earlier Privacy Shield decision (Implementing Decision (EU) 2016/1250), which the Court of Justice "
    "invalidated on 16 July 2020 (C-311/18), is not modelled; confirm whether it covered the importer"
)
# The status of the DPF decision, as EUR-Lex recorded it on ADEQUACY_VERIFIED_ON. The General Court
# dismissed the action for its annulment in Latombe v Commission (judgment of 3 September 2025,
# T-553/23, ECLI:EU:T:2025:831, CELEX 62023TJ0553). EUR-Lex records an appeal against that judgment
# (Case C-703/25 P, brought on 31 October 2025, OJ C, C/2025/6610, 22.12.2025; CELEX 62025CN0703) and
# lists no judgment on it. The EUR-Lex record of the decision also lists a request for a preliminary
# ruling from the Cour d'appel de Bruxelles (Case C-804/25, lodged on 10 December 2025, OJ C,
# C/2026/2199, 27.4.2026), whose tenth question asks whether the decision is an adequacy decision for
# the tax-data transfers at issue there.
DPF_STATUS_NOTE = (
    "Re-check the status of Commission Implementing Decision (EU) 2023/1795: the "
    "General Court dismissed an action for its annulment (Latombe v Commission, T-553/23, judgment of "
    "3 September 2025), and EUR-Lex records an appeal against that judgment (Case C-703/25 P, brought on "
    f"31 October 2025) with no judgment on it as of {ADEQUACY_VERIFIED_ON}."
)

# Standard Contractual Clauses (Art. 46(2)(c)): Commission Implementing Decision (EU)
# 2021/914 of 4 June 2021 on standard contractual clauses for the transfer of personal data
# to third countries pursuant to Regulation (EU) 2016/679 (OJ L 199, 7.6.2021, p. 31).
# Since CJEU C-311/18 (Schrems II), an exporter relying on an Art. 46 tool assesses the
# destination's law and practice and adds supplementary measures where needed: EDPB
# Recommendations 01/2020 on measures that supplement transfer tools to ensure compliance
# with the EU level of protection of personal data, version 2.0, adopted 18 June 2021.
SCC_DECISION = "Commission Implementing Decision (EU) 2021/914"
# Its Article 4(1): in force on the twentieth day following its publication of 7 June 2021. Until then the
# clauses were those of Decisions 2001/497/EC and 2010/87/EU, which stayed in force under Art. 46(5) GDPR
# (recital 6). Article 4(4): contracts concluded on them before 27 September 2021 are deemed to provide
# appropriate safeguards until 27 December 2022, on conditions.
SCC_IN_FORCE_FROM = "2021-06-27"
EARLIER_SCC_DECISIONS = "Decision 2001/497/EC or 2010/87/EU"
EARLIER_SCCS_UNTIL = "2022-12-27"
SUPPLEMENTARY_MEASURES = "EDPB Recommendations 01/2020"
SUPPLEMENTARY_MEASURES_TITLE = (
    "EDPB Recommendations 01/2020 on measures that supplement transfer tools to ensure "
    "compliance with the EU level of protection of personal data, version 2.0, adopted "
    "18 June 2021"
)


@dataclass(frozen=True)
class Safeguard:
    """An Art. 46 safeguard the input can record as a transfer mechanism.

    Art. 46(1) makes these the transfer basis in the absence of an adequacy decision. The tool
    cannot verify an approval, an authorisation or an importer's commitments, so a transfer on any
    of them goes to review, with a transfer impact assessment as for the SCCs.
    """

    mechanism: str
    label: str  # how a finding names the safeguard, with its provision
    short: str  # how a later sentence refers back to it
    articles: tuple[str, ...]
    documents: tuple[str, ...] = ()
    unverifiable: str = ""  # what the tool cannot check; empty for the SCCs and BCR
    confirm: str = "validity"  # what a reviewer confirms, besides the transfer impact assessment
    covers: str = ""  # "Confirm that <covers> the transfer to ..."


# GDPR Art. 46(2) and (3), with Art. 40(3) and 42(2) for codes of conduct and certification, as
# read on EUR-Lex (CELEX 32016R0679) on ADEQUACY_VERIFIED_ON.
SAFEGUARDS: dict[str, Safeguard] = {
    safeguard.mechanism: safeguard
    for safeguard in (
        Safeguard(
            "sccs",
            f"Standard Contractual Clauses (Art. 46(2)(c); {SCC_DECISION})",
            "the SCCs",
            ("46(2)(c)",),
            (SCC_DECISION,),
            covers=f"the SCCs of {SCC_DECISION} cover",
        ),
        Safeguard(
            "bcr",
            "Binding Corporate Rules (Art. 46(2)(b), 47)",
            "the BCR",
            ("46(2)(b)", "47"),
            covers="approved Binding Corporate Rules (Art. 47) cover",
        ),
        Safeguard(
            "public_bodies_instrument",
            "a legally binding and enforceable instrument between public authorities or bodies (Art. 46(2)(a))",
            "the instrument",
            ("46(2)(a)",),
            unverifiable="the instrument",
            confirm="that a legally binding and enforceable instrument between public authorities or bodies covers it",
            covers="a legally binding and enforceable instrument between public authorities or bodies covers",
        ),
        Safeguard(
            "sa_standard_clauses",
            "standard data protection clauses adopted by a supervisory authority and approved by the "
            "Commission (Art. 46(2)(d))",
            "the clauses",
            ("46(2)(d)",),
            unverifiable="the adoption or the approval of the clauses",
            confirm=(
                "that a supervisory authority adopted the clauses and the Commission approved them "
                "pursuant to the examination procedure referred to in Art. 93(2)"
            ),
            covers="standard data protection clauses adopted by a supervisory authority and approved by the Commission cover",
        ),
        Safeguard(
            "code_of_conduct",
            "an approved code of conduct with binding and enforceable commitments of the importer "
            "(Art. 46(2)(e), 40(3))",
            "the code of conduct",
            ("46(2)(e)", "40(3)"),
            unverifiable="the approval of the code or the importer's commitments",
            confirm=(
                "that the code is approved under Art. 40(5) and has general validity under Art. 40(9), and "
                "that the importer has made binding and enforceable commitments, via contractual or other "
                "legally binding instruments, to apply the appropriate safeguards, including with regard to "
                "the rights of data subjects (Art. 40(3))"
            ),
            covers="an approved code of conduct, with the importer's binding and enforceable commitments, covers",
        ),
        Safeguard(
            "certification",
            "an approved certification mechanism with binding and enforceable commitments of the importer "
            "(Art. 46(2)(f), 42(2))",
            "the certification",
            ("46(2)(f)", "42(2)"),
            unverifiable="the approval of the certification mechanism or the importer's commitments",
            confirm=(
                "that the certification mechanism, seal or mark is approved under Art. 42(5), and that the "
                "importer has made binding and enforceable commitments, via contractual or other legally "
                "binding instruments, to apply the appropriate safeguards, including with regard to the "
                "rights of data subjects (Art. 42(2))"
            ),
            covers="an approved certification mechanism, with the importer's binding and enforceable commitments, covers",
        ),
        Safeguard(
            "authorised_clauses",
            "contractual clauses authorised by the competent supervisory authority (Art. 46(3)(a))",
            "the authorised clauses",
            ("46(3)(a)",),
            unverifiable="the authorisation",
            confirm=(
                "that the competent supervisory authority authorised the clauses (Art. 46(3)), or that an "
                "authorisation given on the basis of Article 26(2) of Directive 95/46/EC remains valid "
                "(Art. 46(5))"
            ),
            covers="contractual clauses authorised by the competent supervisory authority cover",
        ),
        Safeguard(
            "administrative_arrangement",
            "provisions in administrative arrangements between public authorities or bodies, authorised by "
            "the competent supervisory authority (Art. 46(3)(b))",
            "the administrative arrangement",
            ("46(3)(b)",),
            unverifiable="the authorisation",
            confirm=(
                "that the competent supervisory authority authorised the provisions (Art. 46(3)), that the "
                "arrangement is between public authorities or bodies and that the provisions include "
                "enforceable and effective data subject rights"
            ),
            covers="provisions in an administrative arrangement authorised by the competent supervisory authority cover",
        ),
    )
}

# The SCCs a transfer could rely on before Implementing Decision (EU) 2021/914 was in force. The input does
# not record which decision a set of clauses comes from, so nothing here names one.
_EARLIER_SCCS = replace(
    SAFEGUARDS["sccs"],
    label="Standard Contractual Clauses (Art. 46(2)(c))",
    documents=(),
    covers="the SCCs cover",
)


def _recorded_safeguard(mech: str, on: date | None) -> Safeguard | None:
    """The Art. 46 safeguard a mechanism records, as it stood on the review date, or None for another mechanism."""
    if mech == "sccs" and on is not None and on < date.fromisoformat(SCC_IN_FORCE_FROM):
        return _EARLIER_SCCS
    return SAFEGUARDS.get(mech)


# Every value the input may record as a transfer mechanism, in the order the docs list them: "none"
# for a recorded absence, then the Art. 45, Art. 46 and Art. 49 bases.
TRANSFER_MECHANISMS = ("none", "adequacy", *SAFEGUARDS, "dpf", "derogation_art49")
VALID_TRANSFER_MECHANISMS = set(TRANSFER_MECHANISMS) - {"none"}

# Art. 49 derogations apply only in the absence of an Art. 45(3) adequacy decision or of
# Art. 46 safeguards (Art. 49(1)). EDPB Guidelines 2/2018 on derogations of Article 49
# under Regulation 2016/679 (adopted 25 May 2018), section 1, require them to be interpreted
# restrictively, and say that a transfer that occurs regularly within a stable relationship
# between exporter and importer "can basically be deemed as systematic and repeated", so it
# cannot be considered occasional or not repetitive. Recital 111 expressly limits only the
# contract and legal-claims derogations (Art. 49(1)(b), (c) and (e)) to occasional
# transfers, and the second subparagraph of Art. 49(1) requires a transfer that is not
# repetitive; the guidelines read the other derogations as exceptions too. A DPA governs an
# ongoing processing relationship, so as a conservative tool default a derogation is treated
# like a missing basis unless the input records the transfer as occasional and not
# repetitive.
ART49_GUIDELINES = "EDPB Guidelines 2/2018, section 1"
ART49_GUIDELINES_TITLE = (
    "EDPB Guidelines 2/2018 on derogations of Article 49 under Regulation 2016/679, "
    "adopted 25 May 2018, section 1"
)

SEVERITY_ORDER = {"HIGH": 3, "MEDIUM": 2, "LOW": 1, "INFO": 0}

SUBPROCESSOR_TRANSFER_PREFIX = "transfer.subprocessor."


def subprocessor_rule_id(name: Any) -> str:
    """The rule id of a sub-processor's transfer finding, derived from its name.

    The rules, the fact mapping (facts.py), the evidence graph (transfer_graph.py) and the input
    contract (contract.py) must all derive it here, or a name with punctuation gives the graph a
    rule id the packet never emits and a blocked transfer renders as passed.

    The name is put in Unicode normalisation form NFC, so its decomposed and its composed spelling
    ("u" followed by the combining mark U+0308, or "ü") give one id. It is then put in lower case
    and in NFC again, because a few letters have a composed form only in lower case ("T" followed by
    U+0308 lowers to "t" and the mark, which compose into "ẗ"), so an accent NFC can compose stays
    part of its letter. Letters and digits of every script are then kept, so "Müller Inc",
    "Múller Inc" and "Möller Inc", composed or decomposed, or two names written in Chinese, get
    distinct ids. Each space becomes "_", and every other run of characters that are not letters,
    digits or "_" becomes one "_", so "Support Tools, LLC." gives "support_tools__llc". Only letters
    and digits are sure to keep names apart: where one symbol, or one combining mark NFC cannot
    compose into a letter, stands in for another ("Acme™"/"Acme®", "q" followed by U+0308 or by
    U+0303), the names share an id, and a symbol, mark or extra space that only one name has changes
    only the underscores ("Acme™ Inc" gives "acme__inc", "Acme Inc" "acme_inc"). The input contract
    compares names without any of these, so it refuses both kinds of pair, as it refuses any two
    names that would share an id and a name that would give an empty one. A caller that skips it
    (build_packet without validate) gets two findings with one id, which the fact mapping and the
    evidence graph cannot tell apart (the graph attaches the finding that comes first in the packet
    to both entries).
    """
    name = unicodedata.normalize("NFC", unicodedata.normalize("NFC", str(name)).lower())
    return SUBPROCESSOR_TRANSFER_PREFIX + re.sub(r"\W+", "_", name.replace(" ", "_")).strip("_")


@dataclass
class Finding:
    rule_id: str
    title: str
    citation: str
    severity: str           # HIGH | MEDIUM | LOW | INFO
    status: str             # PRESENT | MISSING | NEEDS_REVIEW
    detail: str
    remediation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class InvalidInputError(ValueError):
    """A DPA input field has the wrong shape, so the review cannot run on it."""


def _get(d: dict, path: str, default=None):
    """The value at a dotted path, or `default` when it is absent or null.

    Every field on the path above the value must be an object: a review cannot run on a
    section given as a list or a scalar, so that is refused rather than read as absent.
    """
    cur: Any = d
    walked: list[str] = []
    for part in path.split("."):
        if cur is None:
            return default
        if not isinstance(cur, dict):
            raise InvalidInputError(f"{'.'.join(walked)} must be an object, got {cur!r}.")
        if part not in cur:
            return default
        cur = cur[part]
        walked.append(part)
    return default if cur is None else cur


def _flag(value: Any, field: str) -> bool | None:
    """A recorded yes/no fact: a JSON boolean, or None when the input does not say."""
    if value is None or isinstance(value, bool):
        return value
    raise InvalidInputError(f"{field} must be true or false, got {value!r}.")


def _recorded(dpa: dict, path: str) -> bool:
    """A yes/no fact that counts only when the input records it as true."""
    return bool(_flag(_get(dpa, path), path))


# Strings that read as an answer to a yes/no question rather than as a description.
_YES_NO_WORDS = {"true", "false", "yes", "no"}


def _described(dpa: dict, path: str) -> bool:
    """A part of the processing description, given as a description or as `true`.

    A non-empty description counts as stated; `false`, an empty string, null or an omitted
    value counts as not stated. A string such as "false" is refused rather than read as a
    description, and so is any other type.
    """
    value = _get(dpa, path)
    if value is None or isinstance(value, bool):
        return bool(value)
    if isinstance(value, str):
        if value.strip().lower() in _YES_NO_WORDS:
            raise InvalidInputError(
                f"{path} must be a description or true/false, got {value!r}; record yes/no as a JSON boolean."
            )
        return bool(value.strip())
    raise InvalidInputError(f"{path} must be a description (a string) or true/false, got {value!r}.")


def _text(value: Any, field: str) -> str | None:
    """A recorded word or phrase, or None when the input does not say."""
    if value is None or isinstance(value, str):
        return value
    raise InvalidInputError(f"{field} must be a string, got {value!r}.")


def recorded_text(dpa: dict, path: str) -> str | None:
    """The string at a dotted path, or None when it is omitted or null."""
    return _text(_get(dpa, path), path)


def _labels(dpa: dict, path: str, example: str) -> list[str]:
    """A list of non-empty strings, such as the categories of data subjects."""
    value = _get(dpa, path)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise InvalidInputError(
            f"{path} must be a list of non-empty strings, such as {example}; got {value!r}."
        )
    return value


def _objects(dpa: dict, path: str) -> list[dict]:
    """A list of objects, such as the sub-processors."""
    value = _get(dpa, path)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise InvalidInputError(f"{path} must be a list of objects, got {value!r}.")
    return value


def _by_country(dpa: dict, path: str, read: Callable[[Any, str], Any], example: str) -> dict[str, Any]:
    """A fact recorded per destination, as an object keyed by country code.

    Country codes are compared without case, as assess_transfer does, so a flag keyed "us"
    applies to the destination "US". Two keys for the same country are refused.
    """
    value = _get(dpa, path)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise InvalidInputError(
            f"{path} must be an object keyed by country code, such as {example}; got {value!r}."
        )
    recorded: dict[str, Any] = {}
    for key, item in value.items():
        country = key.upper()
        if country in recorded:
            raise InvalidInputError(f"{path} records {country} more than once (country codes ignore case).")
        recorded[country] = read(item, f"{path}.{key}")
    return recorded


def _country_flags(dpa: dict, path: str) -> dict[str, bool | None]:
    """A yes/no fact recorded per destination."""
    return _by_country(dpa, path, _flag, '{"US": true}')


def transfer_mechanisms(dpa: dict) -> dict[str, str | None]:
    """The transfer mechanism recorded per destination, keyed by upper-case country code."""
    return _by_country(dpa, "transfers.mechanisms", _text, '{"US": "sccs"}')


def subprocessors(dpa: dict) -> list[dict]:
    """The sub-processor entries; an omitted or null list means none."""
    return _objects(dpa, "subprocessors")


def subprocessor_text(sp: dict, index: int, key: str) -> str | None:
    """A string field of a sub-processor entry, or None when it is omitted or null."""
    return _text(sp.get(key), f"subprocessors[{index}].{key}")


def subprocessor_name(sp: dict, index: int) -> str:
    """The sub-processor's name, or its position in the list when it has none."""
    return subprocessor_text(sp, index, "name") or f"Sub-processor {index + 1}"


def subprocessor_country(sp: dict, index: int) -> str:
    """The sub-processor's country as an upper-case code, or "" when none is recorded."""
    return (subprocessor_text(sp, index, "country") or "").upper()


def transfer_destinations(dpa: dict) -> list[str]:
    """The direct transfer destinations as upper-case country codes, each listed once."""
    destinations = [country.upper() for country in _labels(dpa, "transfers.destinations", '["US"]')]
    repeated = sorted({country for country in destinations if destinations.count(country) > 1})
    if repeated:
        raise InvalidInputError(
            f"transfers.destinations lists {', '.join(repeated)} more than once (country codes ignore case)."
        )
    return destinations


# --- Article 28(3) mandatory processor clauses -------------------------------

_ART28_CLAUSES: list[tuple[str, str, str]] = [
    # (json key, citation, human title)
    ("process_on_documented_instructions", "GDPR Art. 28(3)(a)", "Processing only on documented instructions"),
    ("confidentiality_commitment", "GDPR Art. 28(3)(b)", "Confidentiality commitment for authorised persons"),
    ("security_measures_art32", "GDPR Art. 28(3)(c) / Art. 32", "Security of processing (technical & organisational measures)"),
    ("assist_data_subject_requests", "GDPR Art. 28(3)(e)", "Assistance with data-subject rights requests"),
    ("assist_security_breach", "GDPR Art. 28(3)(f)", "Assistance with security, breach, DPIA obligations"),
    ("delete_or_return_on_termination", "GDPR Art. 28(3)(g)", "Deletion or return of data on termination"),
    ("audit_and_inspection_rights", "GDPR Art. 28(3)(h)", "Audit and inspection rights"),
]


def check_art28_core(dpa: dict) -> list[Finding]:
    findings: list[Finding] = []
    for key, citation, title in _ART28_CLAUSES:
        present = _recorded(dpa, f"art28_clauses.{key}")
        findings.append(
            Finding(
                rule_id=f"art28.{key}",
                title=title,
                citation=citation,
                severity="HIGH",
                status="PRESENT" if present else "MISSING",
                detail=(
                    f"Clause '{title}' is present in the DPA."
                    if present
                    else f"Mandatory Art. 28(3) clause '{title}' was not found."
                ),
                remediation=(
                    "" if present else f"Add an explicit clause satisfying {citation}."
                ),
            )
        )
    return findings


# --- Processing description (Art. 28(3) opening / Art. 30) --------------------

def check_processing_description(dpa: dict) -> list[Finding]:
    required = {
        "subject_matter": "subject matter of the processing",
        "duration": "duration of the processing",
        "nature_and_purpose": "nature and purpose of the processing",
    }
    findings: list[Finding] = []
    for key, label in required.items():
        present = _described(dpa, f"processing.{key}")
        findings.append(
            Finding(
                rule_id=f"processing.{key}",
                title=f"Processing description: {label}",
                citation="GDPR Art. 28(3)",
                severity="MEDIUM",
                status="PRESENT" if present else "MISSING",
                detail=(
                    f"The DPA specifies the {label}."
                    if present
                    else f"The DPA does not clearly specify the {label}."
                ),
                remediation="" if present else f"State the {label} in the processing schedule.",
            )
        )
    data_types = _labels(dpa, "processing.data_types", '["account data"]')
    findings.append(
        Finding(
            rule_id="processing.data_types",
            title="Processing description: type of personal data",
            citation="GDPR Art. 28(3)",
            severity="MEDIUM",
            status="PRESENT" if data_types else "MISSING",
            detail=(
                f"The types of personal data are listed: {', '.join(data_types)}."
                if data_types
                else "The type of personal data is not listed."
            ),
            remediation="" if data_types else "List the type of personal data processed.",
        )
    )
    data_subjects = _labels(dpa, "processing.data_subjects", '["customer end users"]')
    findings.append(
        Finding(
            rule_id="processing.data_subjects",
            title="Processing description: categories of data subjects",
            citation="GDPR Art. 28(3)",
            severity="MEDIUM",
            status="PRESENT" if data_subjects else "MISSING",
            detail=(
                f"Categories of data subjects are listed: {', '.join(data_subjects)}."
                if data_subjects
                else "No categories of data subjects are listed."
            ),
            remediation="" if data_subjects else "List the categories of data subjects whose personal data is processed.",
        )
    )
    return findings


# --- Sub-processor authorisation and flow-down (Art. 28(2) and 28(4)) --------

# Art. 28(2), second sentence, for a general authorisation. No input records it, so the finding says so.
_CHANGE_NOTICE_NOTE = (
    " The input does not record whether the DPA obliges the processor to inform the controller of any intended "
    "changes concerning the addition or replacement of other processors and gives the controller the "
    "opportunity to object to such changes (Art. 28(2)); confirm it."
)


def check_subprocessors(dpa: dict) -> list[Finding]:
    findings: list[Finding] = []
    path = "art28_clauses.subprocessor_authorization"
    auth = recorded_text(dpa, path) or "none"
    findings.append(
        Finding(
            rule_id="subprocessor.authorization",
            title="Sub-processor authorisation",
            citation="GDPR Art. 28(2)",
            severity="HIGH",
            status="PRESENT" if auth in {"specific", "general"} else "MISSING",
            detail=(
                f"Sub-processor authorisation is '{auth}'." + (_CHANGE_NOTICE_NOTE if auth == "general" else "")
                if auth in {"specific", "general"}
                else "No prior written sub-processor authorisation mechanism found."
            ),
            remediation=(
                "" if auth in {"specific", "general"}
                else "Add specific or general written authorisation with a change-notice right."
            ),
        )
    )
    flowdown = _recorded(dpa, "art28_clauses.subprocessor_flowdown")
    findings.append(
        Finding(
            rule_id="subprocessor.flowdown",
            title="Sub-processor flow-down of data-protection obligations",
            citation="GDPR Art. 28(4)",
            severity="HIGH",
            status="PRESENT" if flowdown else "MISSING",
            detail=(
                "The DPA imposes the same data-protection obligations on sub-processors."
                if flowdown
                else "The DPA does not flow the same data-protection obligations down to sub-processors."
            ),
            remediation=(
                "" if flowdown
                else (
                    "Add a clause imposing the same data protection obligations as set out in the DPA on every "
                    "sub-processor (Art. 28(4))."
                )
            ),
        )
    )
    return findings


# --- Breach notification (Art. 33) -------------------------------------------

# Art. 33(2): "without undue delay". "with undue delay" states the opposite, so "without" is part of the match.
_WITHOUT_UNDUE_DELAY = re.compile(r"\b(?:without|with no)\s+(?:any\s+)?(?:undue\s+)?delay\b")
# A number of hours, days, weeks or months, such as "24 hours", "72h", "three (3) business days", "a week".
_TIME_LIMIT = re.compile(
    r"\b(?:\d+|an?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen"
    r"|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)\)?[\s-]*(?:\(\d+\)\s*)?(?:(?:business|working|calendar|consecutive)\s+)?"
    r"(?:h|hrs?|hours?|days?|weeks?|months?)\b"
)


def check_breach_notification(dpa: dict) -> list[Finding]:
    processor_notifies = _recorded(dpa, "breach_notification.processor_notifies_controller")
    timing = (recorded_text(dpa, "breach_notification.timing") or "").lower()
    acceptable_timing = _WITHOUT_UNDUE_DELAY.search(timing) is not None
    status = "PRESENT" if (processor_notifies and acceptable_timing) else (
        "NEEDS_REVIEW" if processor_notifies else "MISSING"
    )
    return [
        Finding(
            rule_id="breach.processor_notifies",
            title="Personal-data breach notification to controller",
            citation="GDPR Art. 33(2)",
            severity="HIGH",
            status=status,
            detail=(
                f"Processor notifies controller; timing recorded as '{timing or 'unspecified'}'."
                + (
                    " It also states a time limit; confirm that the limit does not allow a later notice than "
                    '"without undue delay" (Art. 33(2)).'
                    if acceptable_timing and _TIME_LIMIT.search(timing)
                    else ""
                )
                if processor_notifies
                else "No processor-to-controller breach-notification obligation found."
            ),
            remediation=(
                "" if status == "PRESENT"
                else "State that the processor notifies the controller without undue delay after becoming aware."
            ),
        )
    ]


# --- Chapter V international transfers (Art. 44-49) ---------------------------

def reference_data() -> dict[str, Any]:
    """The dates and sizes of the lists the transfer rules read, printed in every output.

    The table date is TABLE_AS_OF, on which the adequacy table was last checked as a whole. A DPF finding
    also names ADEQUACY_VERIFIED_ON, the date the EUR-Lex record of that one decision was read.
    """
    return {
        "adequacy_table_as_of": TABLE_AS_OF,
        "adequacy_decisions": len(ADEQUACY) + 1,  # the DPF decision is DPF_ADEQUACY, off the list
        "eea_list_as_of": EEA_AS_OF,
        "eea_states": len(EEA),
    }


def reference_data_line(data: dict[str, Any]) -> str:
    """reference_data() as one sentence for a Markdown output."""
    return (
        f"Reference data: adequacy table as at {data['adequacy_table_as_of']} "
        f"({data['adequacy_decisions']} decisions), EEA list as at {data['eea_list_as_of']} "
        f"({data['eea_states']} states). The dates record the last comparison with the sources and imply no "
        "legal sign-off."
    )


def table_age(today: date) -> dict[str, Any]:
    """How old the adequacy table is on `today`. The caller reads the clock, never the rules."""
    as_of = date.fromisoformat(TABLE_AS_OF)
    return {
        "table_as_of": TABLE_AS_OF,
        "today": today.isoformat(),
        "age_days": (today - as_of).days,
        "decisions": reference_data()["adequacy_decisions"],
    }


_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def parse_review_date(value: Any, field: str = "review_date") -> date | None:
    """The review date as a date, or None when it is omitted or null; anything but YYYY-MM-DD is refused."""
    if value is None:
        return None
    if isinstance(value, str) and _ISO_DATE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise InvalidInputError(f"{field} must be a calendar date written as YYYY-MM-DD, got {value!r}.")


def recorded_review_date(dpa: dict) -> date | None:
    """The date the input asks the transfers to be assessed on (`review_date`), or None."""
    return parse_review_date(_get(dpa, "review_date"))


def _recipient_fact(value: Any, field: str) -> str | bool | None:
    """A recorded fact about an importer: a word in lower case, a JSON boolean, or None when not recorded."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower()
    raise InvalidInputError(f"{field} must be a string or true/false, got {value!r}.")


def destination_facts(dpa: dict, country: str) -> dict[str, Any]:
    """The facts recorded about the importer at a direct destination (`transfers.<fact>.<COUNTRY>`)."""
    country = country.upper()
    return {
        fact: _by_country(dpa, f"transfers.{fact}", _recipient_fact, '{"CA": "private_commercial"}').get(country)
        for fact in RECIPIENT_FACTS
    }


def subprocessor_facts(sp: dict, index: int) -> dict[str, Any]:
    """The facts recorded about a sub-processor as an importer."""
    return {fact: _recipient_fact(sp.get(fact), f"subprocessors[{index}].{fact}") for fact in RECIPIENT_FACTS}


def _join(labels: list[str]) -> tuple[str, str]:
    """Join data-type labels for a sentence, with the matching verb."""
    return " and ".join(labels), ("are" if len(labels) > 1 else "is")


def _assess_dpf(
    country: str,
    *,
    certified: bool,
    covers_hr_data: bool,
    covers_non_hr_data: bool,
    includes_hr_data: bool | None,
    includes_non_hr_data: bool | None,
) -> tuple[str, str, str]:
    """A DPF transfer relies on an Art. 45 adequacy decision limited to listed US organisations.

    The listed certification must also cover each type of data transferred: non-HR data,
    and HR data where HR data is in scope. An `includes_*` value of None means the DPA does
    not say whether that type of data is transferred. A coverage the input leaves open is an
    unknown adequacy condition, NEEDS_REVIEW with HIGH severity like any other (owner's answer of
    10 November 2026). A finding that the DPF may carry (PRESENT, or NEEDS_REVIEW on the data
    covered) ends with DPF_STATUS_NOTE.
    """
    basis = f"the EU-US Data Privacy Framework adequacy decision (Art. 45(1); {DPF_DECISION}, Art. 1)"
    if country != DPF_COUNTRY:
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} is recorded as relying on {basis}, which covers only "
                "organisations in the United States."
            ),
        )
    if not certified:
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} is recorded as relying on {basis}, but the importer is not "
                "recorded as actively certified on the Data Privacy Framework List; the decision "
                "covers only organisations on that list."
            ),
        )
    if includes_hr_data is False and includes_non_hr_data is False:
        # Every personal datum is HR or non-HR data, so the input contradicts itself.
        return (
            "NEEDS_REVIEW",
            "HIGH",
            (
                f"Transfer to {country} relies on {basis}; the importer is recorded as certified on the "
                "Data Privacy Framework List, but the DPA records that neither non-HR data nor HR data "
                "is transferred, so the data the certification must cover is unclear. Confirm the data "
                f"transferred and that the certification covers it. {DPF_STATUS_NOTE}"
            ),
        )
    uncovered: list[str] = []
    unknown: list[str] = []
    for label, covered, in_scope in (
        ("non-HR data", covers_non_hr_data, includes_non_hr_data),
        ("HR data", covers_hr_data, includes_hr_data),
    ):
        if covered or in_scope is False:
            continue
        (uncovered if in_scope else unknown).append(label)
    if uncovered:
        data, verb = _join(uncovered)
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} relies on {basis}, and {data} {verb} in scope, but the "
                f"importer's DPF certification is not recorded as covering {data}."
            ),
        )
    if unknown:
        data, verb = _join(unknown)
        return (
            "NEEDS_REVIEW",
            "HIGH",
            (
                f"Transfer to {country} relies on {basis}; the importer is recorded as certified on the "
                f"Data Privacy Framework List, but its certification is not recorded as covering "
                f"{data}, and the DPA does not say whether {data} {verb} transferred. "
                f"Confirm the data the certification covers. {DPF_STATUS_NOTE}"
            ),
        )
    return (
        "PRESENT",
        "LOW",
        (
            f"Transfer to {country} relies on {basis}; the importer is recorded as actively certified "
            "on the Data Privacy Framework List for the data transferred. As an Art. 45 basis it needs "
            f"no transfer impact assessment; re-check the listing before relying on it. {DPF_STATUS_NOTE}"
        ),
    )


def _dpf_certification(
    *,
    dpf_certified: bool,
    dpf_covers_hr_data: bool,
    dpf_covers_non_hr_data: bool,
    includes_hr_data: bool | None,
    includes_non_hr_data: bool | None,
) -> str:
    """Whether a recorded DPF certification covers the data transferred, read as `_assess_dpf` reads it.

    COVERED, UNRESOLVED or NOT_COVERED for an importer recorded as certified, "" for any other.
    """
    if not dpf_certified:
        return ""
    status = _assess_dpf(
        DPF_COUNTRY,
        certified=True,
        covers_hr_data=dpf_covers_hr_data,
        covers_non_hr_data=dpf_covers_non_hr_data,
        includes_hr_data=includes_hr_data,
        includes_non_hr_data=includes_non_hr_data,
    )[0]
    return {"PRESENT": COVERED, "NEEDS_REVIEW": UNRESOLVED}.get(status, NOT_COVERED)


def _assess_derogation(country: str, occasional_and_not_repetitive: bool) -> tuple[str, str, str]:
    """An Art. 49 derogation is an exception, not a basis for systematic or repeated transfers."""
    if occasional_and_not_repetitive:
        return (
            "NEEDS_REVIEW",
            "MEDIUM",
            (
                f"Transfer to {country} relies on an Art. 49 derogation and is recorded as occasional "
                "and not repetitive; confirm which Art. 49(1) derogation applies and that its "
                f"conditions are met. Derogations are interpreted restrictively ({ART49_GUIDELINES_TITLE})."
            ),
        )
    return (
        "MISSING",
        "HIGH",
        (
            f"Transfer to {country} relies on an Art. 49 derogation, but it is not recorded as "
            "occasional and not repetitive. Derogations are interpreted restrictively, and a transfer "
            "that occurs regularly within a stable relationship between exporter and importer can "
            f"basically be deemed systematic and repeated ({ART49_GUIDELINES_TITLE}). For the ongoing "
            "transfers a DPA governs, this tool treats such a derogation as a missing basis; no "
            "Art. 45 adequacy decision or Art. 46 safeguard is recorded for this transfer."
        ),
    )


# Recorded mechanisms that do not fit a destination with its own adequacy decision: the DPF
# covers only organisations in the United States, and Art. 49 applies only in the absence of
# an Art. 45(3) adequacy decision or Art. 46 safeguards (Art. 49(1)).
_ADEQUACY_REDUNDANT = {
    "dpf": "the EU-US Data Privacy Framework, which covers only organisations in the United States",
    "derogation_art49": (
        "an Art. 49 derogation, which applies only in the absence of an adequacy decision or "
        "appropriate safeguards (Art. 49(1))"
    ),
}

# What a finding asks where the same mechanisms are recorded and the destination's decision has a scope
# condition the input leaves open.
_OPEN_SCOPE_ADVICE = {
    "dpf": (
        "The EU-US Data Privacy Framework covers only organisations in the United States and cannot carry this "
        "transfer. If the decision covers the importer, record the mechanism as adequacy; if not, record an "
        "Art. 46 safeguard."
    ),
    "derogation_art49": (
        "The transfer is recorded as relying on an Art. 49 derogation. If the decision covers the importer, "
        "record the mechanism as adequacy, because Art. 49(1) applies only in the absence of an adequacy "
        "decision; if not, confirm the derogation and its conditions."
    ),
}


def _mechanism(mechanism: str | None) -> str:
    """A recorded transfer mechanism in lower case, or "none" when none is recorded."""
    return (mechanism or "none").lower()


def _impact_assessment_status(recorded: bool) -> str:
    return "A transfer impact assessment is recorded" if recorded else "The input records no transfer impact assessment"


@dataclass(frozen=True)
class _Route:
    """Which Chapter V path a transfer takes, and what decided it.

    kind is one of: eea; union_law (the United Kingdom while Union law still applied there); interim (the
    United Kingdom after that and before its decision); interim_safeguard (the same, with an Art. 46
    safeguard recorded); adequacy (the destination's decision, judged by its conditions); lapsed (its
    decision did not apply on the review date); earlier_version (the review date falls before an
    amendment); version_question (the same, with an Art. 46 safeguard recorded); redundant (dpf or a
    derogation recorded for an importer the decision covers); open_scope (the same, where the tool cannot
    tell whether the decision covers the importer); certified (a derogation recorded for a United States
    importer with a DPF certification that covers the data transferred or leaves that open);
    covered_safeguard (a safeguard recorded for an importer the decision covers); scope_question (a
    safeguard recorded where the tool cannot tell whether the decision covers the importer); outside_scope
    (a safeguard recorded for an importer the decision does not cover); unlisted_adequacy; unrecognised;
    dpf; derogation; safeguard; none.

    `certification` is what a certification recorded for a United States importer covers
    (_dpf_certification), or "" when none is recorded or the DPF decision did not apply on the review date.
    """

    kind: str
    decision: AdequacyDecision | None = None
    reason: str = ""
    outcome: str = ""
    reasons: tuple[str, ...] = ()
    interpretations: tuple[str, ...] = ()
    certification: str = ""


def _route(
    country: str, mechanism: str | None, facts: Mapping[str, Any], on: date | None, certification: str = ""
) -> _Route:
    """The Chapter V path for a transfer to `country` on `mechanism`, assessed on the review date `on`.

    A decision that did not apply on the review date counts as no decision, except where the transfer is
    recorded as relying on adequacy: then the finding says why the decision does not carry it. The United
    Kingdom before its decision has routes of its own, from what that decision says about the time before it.
    """
    country = country.upper()
    mech = _mechanism(mechanism)
    if country in EEA:
        return _Route("eea")
    recognised = mech == "none" or mech in VALID_TRANSFER_MECHANISMS
    decision = ADEQUACY.get(country)
    if _union_law_applied(country, on):
        return _Route("union_law", decision)
    if decision is not None:
        standing, reason = decision.standing(on)
        if standing == NOT_YET_APPLICABLE and country == UK_COUNTRY and recognised:
            return _Route("interim_safeguard" if mech in SAFEGUARDS else "interim", decision, reason)
        if standing in {NOT_YET_APPLICABLE, EXPIRED}:
            if mech in {"none", "adequacy"}:
                return _Route("lapsed", decision, reason)
        elif standing == EARLIER_VERSION:
            kind = "version_question" if mech in SAFEGUARDS else "earlier_version"
            return _Route(kind, decision, reason)
        else:
            outcome, reasons, interpretations = decision.evaluate(facts)
            found = dict(decision=decision, outcome=outcome, reasons=reasons, interpretations=interpretations)
            if mech in {"none", "adequacy"}:
                return _Route("adequacy", **found)
            if mech in _ADEQUACY_REDUNDANT and outcome in {COVERED, UNRESOLVED}:
                return _Route("redundant" if outcome == COVERED else "open_scope", **found)
            if mech in SAFEGUARDS:
                if decision.limited and not decision.conditions:
                    return _Route("scope_question", **found)
                kind = {COVERED: "covered_safeguard", NOT_COVERED: "outside_scope"}.get(outcome, "scope_question")
                return _Route(kind, **found)
            # dpf or a derogation recorded for an importer the decision does not cover: those paths decide,
            # and their findings say why the decision does not carry the transfer.
            if mech in _ADEQUACY_REDUNDANT:
                return _Route("dpf" if mech == "dpf" else "derogation", **found)
    if country == DPF_COUNTRY:
        standing, reason = DPF_ADEQUACY.standing(on)
        dpf_applies = standing == IN_FORCE
        if not dpf_applies:
            certification = ""
        if mech in SAFEGUARDS and dpf_applies:
            return _Route("scope_question", DPF_ADEQUACY, certification=certification)
        if mech == "dpf" and not dpf_applies:
            return _Route("lapsed", DPF_ADEQUACY, reason)
        if mech == "adequacy":
            return _Route("unlisted_adequacy", DPF_ADEQUACY, reason, certification=certification)
        if mech == "derogation_art49" and certification in {COVERED, UNRESOLVED}:
            return _Route("certified", DPF_ADEQUACY, certification=certification)
    else:
        certification = ""
    if mech == "adequacy":
        return _Route("unlisted_adequacy")
    if not recognised:
        return _Route("unrecognised")
    if mech == "dpf":
        return _Route("dpf", DPF_ADEQUACY if country == DPF_COUNTRY else None)
    if mech == "derogation_art49":
        return _Route("derogation", certification=certification)
    if mech in SAFEGUARDS:
        return _Route("safeguard")
    return _Route("none", certification=certification)


def _privacy_shield_question(on: date | None) -> bool:
    """Whether the review date falls before the judgment that invalidated the Privacy Shield decision."""
    return on is not None and on < date.fromisoformat(PRIVACY_SHIELD_INVALIDATED)


def _union_law_applied(country: str, on: date | None) -> bool:
    """Whether the review date falls before the day Union law stopped applying in the United Kingdom."""
    return country == UK_COUNTRY and on is not None and on <= date.fromisoformat(UK_UNION_LAW_UNTIL)


def _destination(decision: AdequacyDecision) -> str:
    """How a finding introduces the destination of a decision."""
    if decision.international_organisation:
        return (
            f"{decision.international_organisation}. A transfer to it is a transfer to an international "
            "organisation under Chapter V (Art. 44), so the EEA exemption does not apply. "
            f"{decision.country}"
        )
    return decision.country


def _interpretations(route: _Route) -> list[str]:
    """The readings behind the conditions that decided the route, and the entry's own reading of its scope."""
    notes = [f"Interpretation: {text}" for text in route.interpretations]
    decision = route.decision
    if decision is not None and decision.scope_reading and route.outcome == COVERED and (
        route.kind != "scope_question"
    ):
        notes.append(f"Interpretation: {decision.scope_reading}.")
    return notes


def _date_notes(decision: AdequacyDecision, on: date | None) -> list[str]:
    """What a finding says about the review date: the date readings it turned on, and the table's age."""
    if on is None:
        return []
    notes: list[str] = []
    if on == _day(decision.start):
        notes.append(decision.start_note)
    if decision.expires and on == _day(decision.expires):
        notes.append(decision.expiry_note)
    if on > date.fromisoformat(TABLE_AS_OF):
        notes.append(
            f"The adequacy table was last checked on {TABLE_AS_OF}, so later Commission acts are not reflected."
        )
    return notes


def _sentences(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def _assess_adequate_destination(
    route: _Route, mech: str, impact_assessment_recorded: bool, on: date | None
) -> tuple[str, str, str]:
    """A destination whose own adequacy decision applied on the review date (or with no review date).

    Art. 45(1): a transfer on an adequacy decision needs no specific authorisation, and Art. 46(1)
    makes Art. 46 safeguards the basis only in the absence of such a decision. Where the decision covers
    only some importers, the facts the input records about the importer decide: a failed condition means
    the decision does not cover it, and an unresolved condition never counts as adequacy (NEEDS_REVIEW,
    HIGH, on the owner's answer of 10 November 2026). With a safeguard recorded, the safeguard carries a
    transfer the decision does not cover, so the finding takes the severity the safeguard path would
    give: MEDIUM while no transfer impact assessment is recorded, LOW once one is.
    """
    decision = route.decision
    assert decision is not None
    has_decision = f"{_destination(decision)} benefits from an adequacy decision ({decision.basis})."
    scope = decision.scope_limit
    reasons = "; ".join(route.reasons)
    notes = _sentences(*_interpretations(route), *_date_notes(decision, on))
    if route.kind == "adequacy":
        if route.outcome == NOT_COVERED:
            return (
                "MISSING",
                "HIGH",
                _sentences(
                    has_decision, scope, f"It does not cover this importer: {reasons}.",
                    "No Art. 46 safeguard or Art. 49 derogation is recorded for this transfer.", notes,
                ),
            )
        if route.outcome == UNRESOLVED:
            return (
                "NEEDS_REVIEW",
                "HIGH",
                _sentences(
                    has_decision, scope, f"Whether it covers this importer is unresolved: {reasons}.",
                    "An unresolved condition never counts as adequacy.", notes,
                ),
            )
        met = f"Conditions met: {reasons}." if decision.conditions else ""
        confirm = "Confirm that the importer is within it." if decision.limited and not decision.conditions else ""
        return ("PRESENT", "LOW", _sentences(has_decision, scope, met, confirm, notes))
    if route.kind == "redundant":
        met = f"Conditions met: {reasons}." if decision.conditions else ""
        return (
            "NEEDS_REVIEW",
            "LOW",
            _sentences(
                has_decision, scope, met,
                f"The transfer is recorded as relying on {_ADEQUACY_REDUNDANT[mech]}. Confirm the basis "
                "relied on and record the adequacy decision.",
                notes,
            ),
        )
    if route.kind == "open_scope":
        return (
            "NEEDS_REVIEW",
            "HIGH",
            _sentences(
                has_decision, scope, f"Whether it covers this importer is unresolved: {reasons}.",
                _OPEN_SCOPE_ADVICE[mech], notes,
            ),
        )
    safeguard = _recorded_safeguard(mech, on)
    assert safeguard is not None
    recorded = f"The transfer is recorded as relying on {safeguard.label}."
    not_needed = (
        "The adequacy decision covers the transfer, so Chapter V needs no Art. 46 safeguard and no transfer "
        f"impact assessment for it; {safeguard.short} may still serve other purposes."
    )
    if route.kind == "covered_safeguard" and not decision.limited:
        return (
            "PRESENT",
            "LOW",
            _sentences(
                f"{_destination(decision)} benefits from an adequacy decision ({decision.basis}), and its "
                "Article 1 sets no limit on the recipients or the purposes it covers.",
                recorded, not_needed, notes,
            ),
        )
    if route.kind == "covered_safeguard":
        return (
            "PRESENT",
            "LOW",
            _sentences(has_decision, scope, f"Conditions met: {reasons}.", recorded, not_needed, notes),
        )
    if route.kind == "outside_scope":
        return (
            "NEEDS_REVIEW",
            "LOW" if impact_assessment_recorded else "MEDIUM",
            _sentences(
                has_decision, scope, f"It does not cover this importer: {reasons}.", recorded,
                f"The transfer therefore relies on {safeguard.short}: confirm {safeguard.confirm}, and record a "
                f"transfer impact assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES}).",
                f"{_impact_assessment_status(impact_assessment_recorded)}.", notes,
            ),
        )
    status, severity, detail = _scope_question(decision, safeguard, impact_assessment_recorded, route.reasons)
    return (status, severity, _sentences(detail, notes))


def _scope_question(
    decision: AdequacyDecision,
    safeguard: Safeguard,
    impact_assessment_recorded: bool,
    unresolved: tuple[str, ...] = (),
    certification: str = "",
) -> tuple[str, str, str]:
    """An Art. 46 safeguard recorded for a destination whose adequacy decision covers only some importers.

    The tool cannot tell from the input whether the importer is within the decision's scope, so the
    finding asks exactly that: if it is, the decision covers the transfer (Art. 45(1)) and Art. 46(1)
    leaves no room for the safeguard as the Chapter V basis; if not, the safeguard carries the transfer
    and needs a transfer impact assessment. The severity is the one the safeguard path would give if the
    importer is not covered: MEDIUM while no transfer impact assessment is recorded, LOW once one is.
    For the United States the decision is the DPF decision, which covers only organisations on the Data
    Privacy Framework List; `certification` is what a certification the input records for the importer
    covers (_dpf_certification), and the finding asks a reviewer to confirm it instead of assuming it.
    `unresolved` names the conditions the input leaves open, for a decision the tool models them for.
    """
    country = decision.country
    recorded = f"The transfer is recorded as relying on {safeguard.label}."
    otherwise = "If it is not"
    if decision is DPF_ADEQUACY:
        opening = f"An adequacy decision covers some importers in {country} ({decision.basis})."
        unknown = (
            "The input records no certification of the importer on that list, so it does not record whether "
            "the importer is within the decision's scope."
        )
        covered = (
            "If it is, with a certification that covers the data transferred, the decision covers the "
            "transfer: record the mechanism as dpf, and Chapter V needs no Art. 46 safeguard and no transfer "
            "impact assessment for it."
        )
        if certification:
            limit = ", but not for all the data recorded as transferred" if certification == NOT_COVERED else ""
            unknown = (
                f"The input records an active certification of the importer on that list{limit}; confirm that "
                "it covers the data transferred."
            )
            covered = (
                "If it does, the decision covers the transfer: record the mechanism as dpf, and Chapter V "
                "needs no Art. 46 safeguard and no transfer impact assessment for it."
            )
            otherwise = "If it does not"
        note = f" {DPF_STATUS_NOTE}"
    else:
        opening = f"{_destination(decision)} benefits from an adequacy decision ({decision.basis})."
        unknown = "The input does not record whether the importer is within the decision's scope."
        if unresolved:
            unknown = unknown[:-1] + ": " + "; ".join(unresolved) + "."
        covered = (
            "If it is, the decision covers the transfer and Chapter V needs no Art. 46 safeguard and no "
            "transfer impact assessment for it."
        )
        note = ""
    return (
        "NEEDS_REVIEW",
        "LOW" if impact_assessment_recorded else "MEDIUM",
        (
            f"{opening} {decision.scope_limit} {recorded} {unknown} {covered} {otherwise}, the transfer "
            f"relies on {safeguard.short}: confirm {safeguard.confirm}, and record a transfer impact "
            f"assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES}). "
            f"{_impact_assessment_status(impact_assessment_recorded)}.{note}"
        ),
    )


def _assess_certified(route: _Route, on: date | None) -> tuple[str, str, str]:
    """An Art. 49 derogation recorded for a United States importer with a recorded DPF certification.

    Art. 49(1) applies only "In the absence of an adequacy decision pursuant to Article 45(3), or of
    appropriate safeguards pursuant to Article 46". The severity is LOW where the certification covers the
    data transferred, as for a derogation recorded beside any decision that covers the importer, and HIGH
    where the input leaves that open, as for any unresolved adequacy condition.
    """
    decision = DPF_ADEQUACY
    if route.certification == COVERED:
        severity = "LOW"
        recorded = " for the data transferred, so the decision covers the transfer as recorded."
        ask = "Confirm the certification and record the mechanism as dpf."
    else:
        severity = "HIGH"
        recorded = ", but leaves open whether it covers the data transferred."
        ask = (
            "If the certification covers that data, record the mechanism as dpf; if not, confirm the derogation "
            "and its conditions."
        )
    return (
        "NEEDS_REVIEW",
        severity,
        _sentences(
            f"An adequacy decision covers some importers in {decision.country} ({decision.basis}).",
            decision.scope_limit,
            f"The input records an active certification of the importer on that list{recorded}",
            f"The transfer is recorded as relying on {_ADEQUACY_REDUNDANT['derogation_art49']}.",
            ask, DPF_STATUS_NOTE, *_date_notes(decision, on),
        ),
    )


def _outside_decision_note(route: _Route, on: date | None) -> list[str]:
    """Why the destination's adequacy decision does not carry a transfer recorded on the dpf or a derogation."""
    decision = route.decision
    if decision is None or route.outcome != NOT_COVERED:
        return []
    return [
        f"{_destination(decision)} has an adequacy decision ({decision.basis}), but it does not cover this "
        f"importer: {'; '.join(route.reasons)}.",
        *_interpretations(route),
        *_date_notes(decision, on),
    ]


def _assess_safeguard(country: str, safeguard: Safeguard) -> tuple[str, str, str]:
    """An Art. 46 safeguard for a third country with no adequacy decision at all (not even the DPF's)."""
    if safeguard.unverifiable:
        detail = (
            f"Transfer to {country} relies on {safeguard.label}. The tool cannot verify "
            f"{safeguard.unverifiable}: confirm {safeguard.confirm}, and record a transfer impact "
            f"assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES})."
        )
    else:
        detail = (
            f"Transfer to {country} relies on {safeguard.label}; confirm {safeguard.confirm}, a transfer "
            f"impact assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES})."
        )
    return ("NEEDS_REVIEW", "LOW", detail)


def assess_transfer(
    country: str,
    mechanism: str | None,
    *,
    dpf_certified: bool = False,
    dpf_covers_hr_data: bool = False,
    dpf_covers_non_hr_data: bool = False,
    includes_hr_data: bool | None = None,
    includes_non_hr_data: bool | None = None,
    occasional_and_not_repetitive: bool = False,
    impact_assessment_recorded: bool = False,
    recipient: Mapping[str, Any] | None = None,
    review_date: str | date | None = None,
) -> tuple[str, str, str]:
    """Return (status, severity, detail) for a single destination country.

    The `dpf_*` keywords describe the importer's entry on the Data Privacy Framework List:
    an active certification, and whether it covers HR and non-HR data. They are read for the dpf mechanism
    and, while the DPF decision applies, for a United States importer on any mechanism. The `includes_*`
    keywords say whether the DPA transfers HR and non-HR data (None means it does not say).
    `occasional_and_not_repetitive` is the recorded nature of a derogation-based transfer.
    `impact_assessment_recorded` is read where an Art. 46 safeguard is recorded for a destination whose
    adequacy decision may not cover the importer, the United States (the DPF decision) included.
    `recipient` holds the facts recorded about the importer (RECIPIENT_FACTS), which a decision's scope
    conditions read; `review_date` (YYYY-MM-DD) is the date the decisions are read on. A review date
    before GDPR_APPLIES_FROM adds a note that the GDPR did not yet apply; the state does not change. With the
    SCCs recorded, a review date up to EARLIER_SCCS_UNTIL adds a note on the clauses in use then.
    """
    on = review_date if isinstance(review_date, date) or review_date is None else parse_review_date(review_date)
    status, severity, detail = _assess_transfer(
        country,
        mechanism,
        dpf_certified=dpf_certified,
        dpf_covers_hr_data=dpf_covers_hr_data,
        dpf_covers_non_hr_data=dpf_covers_non_hr_data,
        includes_hr_data=includes_hr_data,
        includes_non_hr_data=includes_non_hr_data,
        occasional_and_not_repetitive=occasional_and_not_repetitive,
        impact_assessment_recorded=impact_assessment_recorded,
        recipient=recipient,
        on=on,
    )
    return (status, severity, _sentences(detail, *_scc_date_note(country, mechanism, on), *_before_gdpr_note(on)))


def _scc_date_note(country: str, mechanism: str | None, on: date | None) -> list[str]:
    """What the review date says about SCCs recorded for a transfer outside the EEA (Art. 4 of the SCC decision)."""
    country = (country or "").upper()
    if on is None or _mechanism(mechanism) != "sccs" or country in EEA or _union_law_applied(country, on):
        return []
    if on < date.fromisoformat(SCC_IN_FORCE_FROM):
        return [
            "On the review date Implementing Decision (EU) 2021/914 was not yet in force; confirm that the "
            f"clauses are those of {EARLIER_SCC_DECISIONS}."
        ]
    if on <= date.fromisoformat(EARLIER_SCCS_UNTIL):
        return [
            f"Clauses concluded before 27 September 2021 under {EARLIER_SCC_DECISIONS} counted as appropriate "
            "safeguards until 27 December 2022, on the conditions of Art. 4(4) of Implementing Decision (EU) "
            "2021/914."
        ]
    return []


def _before_gdpr_note(on: date | None) -> list[str]:
    if on is None or on >= date.fromisoformat(GDPR_APPLIES_FROM):
        return []
    return [
        f"On the review date, {on.isoformat()}, the GDPR did not yet apply: it applies from 25 May 2018 "
        "(Art. 99(2) GDPR). Transfers were then governed by Directive 95/46/EC, repealed by Art. 94(1) GDPR, "
        "which this tool does not model; the Chapter V citations describe the later law."
    ]


def _assess_transfer(
    country: str,
    mechanism: str | None,
    *,
    dpf_certified: bool,
    dpf_covers_hr_data: bool,
    dpf_covers_non_hr_data: bool,
    includes_hr_data: bool | None,
    includes_non_hr_data: bool | None,
    occasional_and_not_repetitive: bool,
    impact_assessment_recorded: bool,
    recipient: Mapping[str, Any] | None,
    on: date | None,
) -> tuple[str, str, str]:
    """assess_transfer for a parsed review date, before the note on dates before the GDPR."""
    country = (country or "").upper()
    mech = _mechanism(mechanism)
    certification = _dpf_certification(
        dpf_certified=dpf_certified,
        dpf_covers_hr_data=dpf_covers_hr_data,
        dpf_covers_non_hr_data=dpf_covers_non_hr_data,
        includes_hr_data=includes_hr_data,
        includes_non_hr_data=includes_non_hr_data,
    )
    route = _route(country, mechanism, recipient or {}, on, certification)
    safeguard = _recorded_safeguard(mech, on)
    if route.kind == "eea":
        return ("PRESENT", "INFO", f"{country} is within the EEA; no Chapter V transfer mechanism required.")
    if route.kind == "union_law":
        return (
            "PRESENT",
            "INFO",
            (
                "The United Kingdom withdrew from the Union on 31 January 2020, and Union law continued to apply "
                "there during the transition period until 31 December 2020 (Implementing Decision (EU) 2021/1772, "
                "recital 12); no Chapter V mechanism was required."
            ),
        )
    if route.kind in {"adequacy", "redundant", "open_scope", "covered_safeguard", "outside_scope"} or (
        route.kind == "scope_question" and route.decision is not DPF_ADEQUACY
    ):
        return _assess_adequate_destination(route, mech, impact_assessment_recorded, on)
    if route.kind == "scope_question":
        assert safeguard is not None
        status, severity, detail = _scope_question(
            DPF_ADEQUACY, safeguard, impact_assessment_recorded, certification=route.certification
        )
        return (status, severity, _sentences(detail, *_date_notes(DPF_ADEQUACY, on)))
    if route.kind == "certified":
        return _assess_certified(route, on)
    if route.kind in {"interim", "interim_safeguard"}:
        return _assess_interim(route, mech, impact_assessment_recorded, on)
    if route.kind in {"lapsed", "earlier_version", "version_question"}:
        return _assess_out_of_date(route, mech, impact_assessment_recorded, on)
    if route.kind == "unlisted_adequacy":
        # Recorded as adequacy, but the destination has no decision on the tool's list.
        detail = (
            f"Transfer to {country} is recorded as relying on an Art. 45 adequacy decision, but no "
            f"Commission adequacy decision for {country} is on the tool's adequacy list."
        )
        if route.reason:  # the United States before the DPF decision applied
            detail += (
                f" On the review date the EU-US Data Privacy Framework adequacy decision ({DPF_DECISION} of "
                f"{DPF_ADEQUACY.adopted}) did not yet apply, so it does not cover this transfer; record an "
                "Art. 46 safeguard or check the review date."
            )
            if _privacy_shield_question(on):
                return ("NEEDS_REVIEW", "HIGH", f"{detail} {PRIVACY_SHIELD_NOTE}.")
        elif country == DPF_COUNTRY:
            detail += (
                f" For the United States, the adequacy decision ({DPF_DECISION}) covers only "
                "organisations on the Data Privacy Framework List: "
            )
            if route.certification == NOT_COVERED:
                detail += (
                    "the input records an active certification of the importer on that list, but not for all the "
                    "data recorded as transferred, so that decision does not cover the transfer as recorded."
                )
            elif route.certification:
                detail += (
                    "the input records an active certification of the importer on that list, so record the "
                    "mechanism as dpf and confirm that the certification covers the data transferred."
                )
            else:
                detail += "record the mechanism as dpf, with the importer's certification."
        else:
            detail += (
                f" The list was last checked for later decisions on {TABLE_AS_OF}; confirm whether a later "
                "adequacy decision covers it."
            )
        return ("MISSING", "HIGH", detail)
    if route.kind == "unrecognised":
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} is recorded as relying on '{mechanism}', which is not a Chapter V "
                f"basis this tool recognises ({', '.join(TRANSFER_MECHANISMS[1:-1])} or "
                f"{TRANSFER_MECHANISMS[-1]}); no Art. 45 adequacy decision, Art. 46 safeguard or Art. 49 "
                "derogation is recorded."
            ),
        )
    if route.kind == "dpf":
        status, severity, detail = _assess_dpf(
            country,
            certified=dpf_certified,
            covers_hr_data=dpf_covers_hr_data,
            covers_non_hr_data=dpf_covers_non_hr_data,
            includes_hr_data=includes_hr_data,
            includes_non_hr_data=includes_non_hr_data,
        )
        # The DPF decision is dated like any other: its start-date reading and the table's age.
        notes = _date_notes(DPF_ADEQUACY, on) if country == DPF_COUNTRY else _outside_decision_note(route, on)
        return (status, severity, _sentences(detail, *notes))
    if route.kind == "derogation":
        status, severity, detail = _assess_derogation(country, occasional_and_not_repetitive)
        if route.certification:
            detail += (
                " The input records an active certification of the importer on the Data Privacy Framework List, "
                "but not for all the data recorded as transferred, so the EU-US Data Privacy Framework adequacy "
                f"decision ({DPF_DECISION}) does not cover the transfer as recorded."
            )
        return (status, severity, _sentences(detail, *_outside_decision_note(route, on)))
    if route.kind == "safeguard":
        assert safeguard is not None
        return _assess_safeguard(country, safeguard)
    if route.certification == NOT_COVERED:
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} has no recorded Chapter V mechanism. The input records an active "
                "certification of the importer on the Data Privacy Framework List, but not for all the data "
                "recorded as transferred, so the EU-US Data Privacy Framework adequacy decision "
                f"({DPF_DECISION}) does not cover the transfer as recorded. No Art. 46 safeguard or Art. 49 "
                "derogation is recorded."
            ),
        )
    if route.certification:
        return (
            "MISSING",
            "HIGH",
            (
                f"Transfer to {country} has no recorded Chapter V mechanism. The input records an active "
                "certification of the importer on the Data Privacy Framework List: if the transfer relies on the "
                f"EU-US Data Privacy Framework adequacy decision (Art. 45(1); {DPF_DECISION}, Art. 1), record the "
                "mechanism as dpf and confirm that the certification covers the data transferred. No Art. 46 "
                "safeguard or Art. 49 derogation is recorded."
            ),
        )
    return (
        "MISSING",
        "HIGH",
        (
            f"Transfer to {country} has no recorded Chapter V basis: no Art. 45 adequacy decision "
            "(including the EU-US Data Privacy Framework), Art. 46 safeguard or Art. 49 derogation "
            "is recorded."
        ),
    )


def _assess_out_of_date(
    route: _Route, mech: str, impact_assessment_recorded: bool, on: date | None
) -> tuple[str, str, str]:
    """A destination whose decision did not stand on the review date as the table models it.

    Before its start date or after its expiry the decision does not apply, so a transfer recorded as
    relying on it has no basis (MISSING, HIGH). Before an amendment that changed its scope or validity
    the decision stood in a version the table does not model, so the transfer goes to review (owner's
    answer of 10 November 2026): HIGH, because whether it was adequate then is unknown, unless an Art. 46
    safeguard is recorded, which would carry the transfer if the decision did not.
    """
    decision = route.decision
    assert decision is not None
    name = _destination(decision)
    if route.kind == "lapsed":
        if "did not yet apply" in route.reason:
            date_note = "" if decision.applies_from else decision.start_note
        else:
            date_note = decision.expiry_note
        if decision is DPF_ADEQUACY:
            opening = (
                f"Transfer to {decision.country} is recorded as relying on the EU-US Data Privacy Framework "
                f"adequacy decision ({decision.basis})"
            )
        else:
            opening = f"{name} has an adequacy decision ({decision.basis})"
        return (
            "MISSING",
            "HIGH",
            _sentences(
                f"{opening}, but {route.reason}.", date_note,
                "No other Chapter V basis is recorded for this transfer.",
            ),
        )
    opening = f"{name} has an adequacy decision ({decision.basis}), but {route.reason}."
    if route.kind == "earlier_version":
        return (
            "NEEDS_REVIEW",
            "HIGH",
            _sentences(
                opening,
                "Confirm that the decision as it stood on that date covered the transfer; until then the "
                "transfer has no confirmed basis.",
                f"Interpretation: {AMENDMENT_DATE_NOTE}.",
            ),
        )
    safeguard = _recorded_safeguard(mech, on)
    assert safeguard is not None
    return (
        "NEEDS_REVIEW",
        "LOW" if impact_assessment_recorded else "MEDIUM",
        _sentences(
            opening,
            f"The transfer is recorded as relying on {safeguard.label}. If the decision as it stood on that "
            "date covered the transfer, Chapter V needed no Art. 46 safeguard and no transfer impact "
            f"assessment for it. If it did not, the transfer relies on {safeguard.short}: confirm "
            f"{safeguard.confirm}, and record a transfer impact assessment and any supplementary measures "
            f"({SUPPLEMENTARY_MEASURES}).",
            f"{_impact_assessment_status(impact_assessment_recorded)}.",
            f"Interpretation: {AMENDMENT_DATE_NOTE}.",
        ),
    )


def _assess_interim(
    route: _Route, mech: str, impact_assessment_recorded: bool, on: date | None
) -> tuple[str, str, str]:
    """A transfer to the United Kingdom after Union law stopped applying there and before its decision.

    The decision refers to the interim provision under Article 782 of the Trade and Cooperation Agreement for
    that time, and the tool does not model the Agreement, so the transfer goes to review: HIGH, because
    whether the provision covered it is unknown, unless an Art. 46 safeguard is recorded, which would carry
    the transfer if the provision did not (MEDIUM without a transfer impact assessment, LOW with one).
    """
    decision = route.decision
    assert decision is not None
    opening = _sentences(
        f"{_destination(decision)} has an adequacy decision ({decision.basis}), but {route.reason}.",
        decision.start_note,
        "Union law applied in the United Kingdom until 31 December 2020 (recital 12 of the decision). For the "
        f"time after that the decision refers to {UK_INTERIM_PROVISION} (recital 288; footnote 79: a period of "
        "maximum six months ending at the latest on 30 June 2021). The tool does not model that provision: confirm "
        "whether it covered the transfer.",
    )
    if route.kind == "interim":
        basis = {
            "dpf": (
                "If it did not, record an Art. 46 safeguard: the EU-US Data Privacy Framework covers only "
                "organisations in the United States and cannot carry this transfer."
            ),
            "derogation_art49": "If it did not, confirm the recorded Art. 49 derogation and its conditions.",
        }.get(mech, "If it did not, the transfer has no recorded basis.")
        return ("NEEDS_REVIEW", "HIGH", _sentences(opening, basis))
    safeguard = _recorded_safeguard(mech, on)
    assert safeguard is not None
    return (
        "NEEDS_REVIEW",
        "LOW" if impact_assessment_recorded else "MEDIUM",
        _sentences(
            opening,
            f"The transfer is recorded as relying on {safeguard.label}. If the provision did not cover the "
            f"transfer, it relies on {safeguard.short}: confirm {safeguard.confirm}, and record a transfer impact "
            f"assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES}).",
            f"{_impact_assessment_status(impact_assessment_recorded)}.",
        ),
    )


def relies_on_art46_safeguard(
    country: str,
    mechanism: str | None,
    recipient: Mapping[str, Any] | None = None,
    review_date: date | None = None,
) -> bool:
    """Whether a transfer relies on an Art. 46 safeguard, so that rule transfer.impact_assessment is due.

    A destination inside the EEA is not a Chapter V transfer (Art. 44 covers transfers to a third
    country or an international organisation), and Art. 46(1) makes the safeguards the basis only
    in the absence of an adequacy decision, so a safeguard recorded for either is not relied on here.
    Where the destination's decision may not cover the importer, the United States included, the
    transfer finding itself asks for the assessment (scope_question_reads_impact_assessment), as it does for
    the United Kingdom between the end of the transition period and its decision. Any other decision that
    did not apply on the review date counts as no decision.
    """
    return _route(country, mechanism, recipient or {}, review_date).kind == "safeguard"


# Routes whose finding reads `transfers.transfer_impact_assessment` itself.
_READS_IMPACT_ASSESSMENT = {"scope_question", "outside_scope", "version_question", "interim_safeguard"}


def scope_question_reads_impact_assessment(
    country: str,
    mechanism: str | None,
    recipient: Mapping[str, Any] | None = None,
    review_date: date | None = None,
) -> bool:
    """Whether the transfer finding reads `transfers.transfer_impact_assessment`.

    It does for an Art. 46 safeguard recorded for a destination whose adequacy decision may not cover the
    importer, the United States and its DPF decision included, or stood in an earlier version on the
    review date, and for the United Kingdom between the transition period and its decision: the finding
    states whether an assessment is recorded and takes its severity from that.
    """
    return _route(country, mechanism, recipient or {}, review_date).kind in _READS_IMPACT_ASSESSMENT


def reads_dpf_certification(country: str, mechanism: str | None, review_date: date | None = None) -> bool:
    """Whether the transfer finding reads the importer's DPF certification and the data transferred.

    It does for the dpf mechanism and, while the DPF decision applies, for a United States importer on any
    mechanism, because a certified importer may be within the decision whatever mechanism is recorded.
    """
    if _mechanism(mechanism) == "dpf":
        return True
    return country.upper() == DPF_COUNTRY and DPF_ADEQUACY.standing(review_date)[0] == IN_FORCE


def _cite(articles: tuple[str, ...], documents: tuple[str, ...] = ()) -> str:
    return "Art. " + ", ".join(articles) + "".join(f"; {document}" for document in documents)


# Routes whose finding cites the destination's decision alone.
_CITES_THE_DECISION = {
    "adequacy", "lapsed", "earlier_version", "interim", "redundant", "open_scope", "certified", "covered_safeguard",
}


def _transfer_articles(
    country: str,
    mechanism: str | None,
    recipient: Mapping[str, Any] | None = None,
    review_date: date | None = None,
    certification: str = "",
) -> str:
    """Chapter V provisions behind a transfer finding, for its citation."""
    route = _route(country, mechanism, recipient or {}, review_date, certification)
    decision = route.decision
    safeguard = _recorded_safeguard(_mechanism(mechanism), review_date)
    if route.kind in {"eea", "union_law"}:
        return "Art. 44-46"  # no Chapter V transfer; the recorded mechanism is not relied on
    if route.kind in _READS_IMPACT_ASSESSMENT:
        assert decision is not None and safeguard is not None
        return _cite(
            ("44", *decision.articles, *safeguard.articles),
            (*decision.documents, *safeguard.documents, SUPPLEMENTARY_MEASURES),
        )
    if decision is not None and route.kind in _CITES_THE_DECISION:
        return _cite(("44", *decision.articles), decision.documents)
    if route.kind == "dpf":
        return _cite(("44", "45(1)"), DPF_ADEQUACY.documents)
    if route.kind == "derogation":
        return f"Art. 44, 49; {ART49_GUIDELINES}"
    if route.kind == "safeguard":
        assert safeguard is not None
        return _cite(("44", *safeguard.articles), safeguard.documents)
    return "Art. 44-46"


def _fact_names(route: _Route) -> str:
    """The facts a decision's unresolved conditions read, for a remediation."""
    assert route.decision is not None
    names = [c.fact for c in route.decision.conditions if c.fact in " ".join(route.reasons)]
    return " and ".join(dict.fromkeys(names))


def _transfer_remediation(
    country: str,
    mechanism: str | None,
    occasional_and_not_repetitive: bool,
    importer: str | None = None,
    recipient: Mapping[str, Any] | None = None,
    review_date: date | None = None,
    certification: str = "",
) -> str:
    """What to record or confirm for an open transfer finding.

    `importer` names a sub-processor; a direct transfer is described by its country alone.
    The same defect gets the same remediation in either place.
    """
    mech = _mechanism(mechanism)
    country = country.upper()
    route = _route(country, mechanism, recipient or {}, review_date, certification)
    decision = route.decision
    where = country
    if importer:
        where = f"{importer} ({country})" if country in INTERNATIONAL_ORGANISATIONS else f"{importer} in {country}"
    transfer = f"the transfer to {importer}" if importer else "the transfer"
    who = importer or f"the importer in {country}"
    certification = f"the active certification of {importer}" if importer else "the importer's active certification"
    safeguard = _recorded_safeguard(mech, review_date)
    tia = f"with a transfer impact assessment and any supplementary measures ({SUPPLEMENTARY_MEASURES})"
    recorded_certification = f"the recorded certification of {who} on the Data Privacy Framework List"
    record_as_dpf = (
        f"Record the mechanism for {where} as dpf if the transfer relies on {recorded_certification}, and confirm "
        "that the certification covers the data transferred"
    )
    # A certification recorded for only part of the data: recording dpf would give the next open finding.
    correct_coverage = (
        f"{recorded_certification} does not cover all the data recorded as transferred. If it does cover that "
        "data, correct the recorded coverage and record the mechanism as dpf"
    )
    if route.kind == "redundant":
        return f"Record reliance on the Art. 45 adequacy decision for {country} as the basis for {transfer}."
    if route.kind == "adequacy" and decision is not None:
        if route.outcome == NOT_COVERED:
            return (
                f"{decision.act} does not cover {who} as recorded: record an Art. 46 safeguard for {where}, "
                "or correct the recorded facts."
            )
        return (
            f"Confirm whether {who} is within the scope of Article 1 of {decision.act} ({_fact_names(route)} "
            f"decides it), or record an Art. 46 safeguard for {where}."
        )
    if route.kind == "lapsed" and decision is not None:
        return (
            f"{decision.act} did not apply on the review date: record another Chapter V basis for {where}, or "
            "check the review date."
        )
    if route.kind == "earlier_version" and decision is not None:
        return (
            f"Confirm that {decision.act}, as it stood on the review date, covered {transfer}, or record an "
            f"Art. 46 safeguard for {where}."
        )
    if route.kind == "version_question" and decision is not None and safeguard is not None:
        return (
            f"Confirm whether {decision.act}, as it stood on the review date, covered {transfer}; if not, "
            f"confirm that {safeguard.covers} the transfer to {where}, {tia}."
        )
    if route.kind == "interim":
        return (
            f"Confirm whether {UK_INTERIM_PROVISION} covered {transfer} on the review date, or record an Art. 46 "
            f"safeguard for {where}."
        )
    if route.kind == "interim_safeguard" and safeguard is not None:
        return (
            f"Confirm whether {UK_INTERIM_PROVISION} covered {transfer} on the review date; if not, confirm that "
            f"{safeguard.covers} the transfer to {where}, {tia}."
        )
    if route.kind == "open_scope" and decision is not None:
        otherwise = (
            f"record an Art. 46 safeguard for {where}"
            if mech == "dpf"
            else f"record which Art. 49(1) derogation applies to the transfer to {where} and how its conditions are met"
        )
        return (
            f"Confirm whether {who} is within the scope of Article 1 of {decision.act} ({_fact_names(route)} "
            f"decides it). If it is, record the mechanism as adequacy; if not, {otherwise}."
        )
    if route.kind == "certified":
        if route.certification == COVERED:
            return (
                f"Confirm that {recorded_certification} covers the data transferred, and record the mechanism "
                f"for {where} as dpf."
            )
        return (
            f"Confirm whether {recorded_certification} covers the data transferred. If it does, record the mechanism "
            f"for {where} as dpf; if not, record which Art. 49(1) derogation applies and how its conditions are met."
        )
    if route.kind == "outside_scope" and safeguard is not None:
        return f"Confirm that {safeguard.covers} the transfer to {where}, {tia}."
    if route.kind == "scope_question" and decision is not None and safeguard is not None:
        if route.certification:
            covered = (
                f"Confirm that {recorded_certification} covers the data transferred. If it does, record the "
                "mechanism as dpf with that certification"
            )
        elif decision is DPF_ADEQUACY:
            covered = (
                f"Confirm whether {who} is within the scope of Article 1 of {decision.act}: on the Data "
                "Privacy Framework List, with a certification that covers the data transferred. If it is, "
                "record the mechanism as dpf with that certification"
            )
        elif decision.conditions:
            covered = (
                f"Confirm whether {who} is within the scope of Article 1 of {decision.act}, and record "
                f"{_fact_names(route)}. If it is, record the mechanism as adequacy"
            )
        else:
            covered = (
                f"Confirm whether {who} is within the scope of Article 1 of {decision.act}. If it is, record "
                "the mechanism as adequacy"
            )
        return f"{covered}; if not, confirm that {safeguard.covers} the transfer to {where}, {tia}."
    if route.kind == "unlisted_adequacy":
        if route.reason:  # the United States before the DPF decision applied
            shield = (
                " Before that, confirm whether the earlier Privacy Shield decision (Implementing Decision (EU) "
                f"2016/1250), which the tool does not model, covered {who}."
                if _privacy_shield_question(review_date)
                else ""
            )
            return (
                f"On the review date the EU-US Data Privacy Framework adequacy decision ({DPF_DECISION} of "
                f"{DPF_ADEQUACY.adopted}) did not yet apply, so it does not cover {transfer}: record an Art. 46 "
                f"safeguard for {where} or check the review date.{shield}"
            )
        if country == DPF_COUNTRY and route.certification == NOT_COVERED:
            return f"Record an Art. 46 safeguard for {where}: {correct_coverage}."
        if country == DPF_COUNTRY and route.certification:
            return f"{record_as_dpf}, or record an Art. 46 safeguard."
        if country == DPF_COUNTRY:
            return (
                f"Record the mechanism for {where} as dpf, with {certification} on the Data Privacy "
                "Framework List and the data it covers, or record an Art. 46 safeguard."
            )
        return (
            f"Confirm that a current Commission adequacy decision covers {country} (the tool's adequacy "
            f"list was last checked for later decisions on {TABLE_AS_OF}), or record an Art. 46 safeguard "
            f"for {where}."
        )
    if route.kind == "dpf" and country != DPF_COUNTRY:
        return (
            f"The EU-US Data Privacy Framework adequacy decision ({DPF_DECISION}) covers only organisations in the "
            f"United States: record another Chapter V basis for {where}, such as an Art. 46 safeguard."
        )
    if route.kind == "dpf" or (route.kind == "lapsed" and mech == "dpf"):
        return (
            f"Record {certification} on the Data Privacy Framework List and the data it covers "
            "(non-HR data, and HR data if HR data is transferred), or another Chapter V basis for "
            f"{where}."
        )
    if mech == "derogation_art49" and occasional_and_not_repetitive:
        return f"Record which Art. 49(1) derogation applies to the transfer to {where} and how its conditions are met."
    if mech == "derogation_art49":
        return (
            f"Record an Art. 45 adequacy basis or an Art. 46 safeguard for {where}, or record that "
            "the transfer is occasional and not repetitive and which Art. 49(1) derogation applies."
        )
    if safeguard:
        return f"Confirm that {safeguard.covers} the transfer to {where}, {tia}."
    if route.certification == NOT_COVERED:
        return f"Record an Art. 46 safeguard or another Chapter V basis for {where}: {correct_coverage}."
    if route.certification:
        return f"{record_as_dpf}, or record another Chapter V basis."
    return f"Record an Art. 45 adequacy basis or an Art. 46 safeguard for {where}."


def _subprocessor_location(name: str, country: str) -> str:
    """How a finding introduces a sub-processor: by its country, or as the international organisation it is."""
    if country in INTERNATIONAL_ORGANISATIONS:
        return f"{name} is recorded as part of an international organisation, the {ADEQUACY[country].name} ({country})."
    return f"{name} processes data in {country}."


def check_transfers(dpa: dict) -> list[Finding]:
    findings: list[Finding] = []
    destinations = transfer_destinations(dpa)
    mechanisms = transfer_mechanisms(dpa)
    entries = subprocessors(dpa)
    on = recorded_review_date(dpa)
    dpf_certified = _country_flags(dpa, "transfers.dpf_certified")
    dpf_covers_hr_data = _country_flags(dpa, "transfers.dpf_covers_hr_data")
    dpf_covers_non_hr_data = _country_flags(dpa, "transfers.dpf_covers_non_hr_data")
    occasional = _country_flags(dpa, "transfers.occasional_and_not_repetitive")
    tia = _recorded(dpa, "transfers.transfer_impact_assessment")
    # None: the DPA does not say whether that type of data is transferred.
    includes_hr_data = _flag(_get(dpa, "processing.includes_hr_data"), "processing.includes_hr_data")
    includes_non_hr_data = _flag(
        _get(dpa, "processing.includes_non_hr_data"), "processing.includes_non_hr_data"
    )

    relies_on_safeguards = False
    for country in destinations:
        is_occasional = bool(occasional.get(country))
        facts = destination_facts(dpa, country)
        dpf = {
            "dpf_certified": bool(dpf_certified.get(country)),
            "dpf_covers_hr_data": bool(dpf_covers_hr_data.get(country)),
            "dpf_covers_non_hr_data": bool(dpf_covers_non_hr_data.get(country)),
            "includes_hr_data": includes_hr_data,
            "includes_non_hr_data": includes_non_hr_data,
        }
        certification = _dpf_certification(**dpf)
        status, severity, detail = assess_transfer(
            country,
            mechanisms.get(country),
            **dpf,
            occasional_and_not_repetitive=is_occasional,
            impact_assessment_recorded=tia,
            recipient=facts,
            review_date=on,
        )
        relies_on_safeguards |= relies_on_art46_safeguard(country, mechanisms.get(country), facts, on)
        findings.append(
            Finding(
                rule_id=f"transfer.{str(country).lower()}",
                title=f"International transfer to {country}",
                citation="GDPR " + _transfer_articles(str(country), mechanisms.get(country), facts, on, certification),
                severity=severity,
                status=status,
                detail=detail,
                remediation=(
                    "" if status == "PRESENT"
                    else _transfer_remediation(
                        country, mechanisms.get(country), is_occasional, recipient=facts, review_date=on,
                        certification=certification,
                    )
                ),
            )
        )

    # Sub-processor located in a third country is itself a transfer.
    for index, sp in enumerate(entries):
        for key in ("name", "country", "transfer_mechanism"):
            subprocessor_text(sp, index, key)
        flags = {
            key: bool(_flag(sp.get(key), f"subprocessors[{index}].{key}"))
            for key in ("dpf_certified", "dpf_covers_hr_data", "dpf_covers_non_hr_data")
        }
        is_occasional = bool(
            _flag(sp.get("occasional_and_not_repetitive"), f"subprocessors[{index}].occasional_and_not_repetitive")
        )
        dpf = {**flags, "includes_hr_data": includes_hr_data, "includes_non_hr_data": includes_non_hr_data}
        certification = _dpf_certification(**dpf)
        facts = subprocessor_facts(sp, index)
        country = subprocessor_country(sp, index)
        name = subprocessor_name(sp, index)
        if country and country not in EEA:
            mechanism = sp.get("transfer_mechanism")
            status, severity, detail = assess_transfer(
                country,
                mechanism,
                **dpf,
                occasional_and_not_repetitive=is_occasional,
                impact_assessment_recorded=tia,
                recipient=facts,
                review_date=on,
            )
            relies_on_safeguards |= relies_on_art46_safeguard(country, mechanism, facts, on)
            findings.append(
                Finding(
                    rule_id=subprocessor_rule_id(name),
                    title=f"Sub-processor transfer: {name} ({country})",
                    citation="GDPR Art. 28(4) / " + _transfer_articles(country, mechanism, facts, on, certification),
                    severity=severity,
                    status=status,
                    detail=f"{_subprocessor_location(name, country)} {detail}",
                    remediation=(
                        "" if status == "PRESENT"
                        else _transfer_remediation(
                            country,
                            mechanism,
                            is_occasional,
                            importer=name,
                            recipient=facts,
                            review_date=on,
                            certification=certification,
                        )
                    ),
                )
            )

    # Transfer impact assessment (Schrems II): required where an Art. 46 safeguard is relied on for a
    # transfer to a third country with no adequacy decision (or none that applied on the review date).
    # DPF transfers rely on an Art. 45 adequacy decision and therefore do not trigger it; a safeguard
    # recorded for a destination whose decision may not cover the importer (the United States and its
    # DPF decision included) is asked about in its own transfer finding, which reads the recorded
    # assessment.
    if relies_on_safeguards:
        findings.append(
            Finding(
                rule_id="transfer.impact_assessment",
                title="Transfer impact assessment (Schrems II)",
                citation=f"GDPR Art. 46 (CJEU C-311/18); {SUPPLEMENTARY_MEASURES}",
                severity="MEDIUM",
                status="PRESENT" if tia else "NEEDS_REVIEW",
                detail=(
                    "A transfer impact assessment is recorded for safeguard-based transfers."
                    if tia
                    else "Safeguard-based transfers are present but no transfer impact assessment is recorded."
                ),
                remediation=(
                    "" if tia
                    else (
                        "Document a transfer impact assessment, and any supplementary measures, for each "
                        f"Art. 46-based transfer ({SUPPLEMENTARY_MEASURES_TITLE})."
                    )
                ),
            )
        )
    return findings


# --- CCPA service-provider basics (secondary, US) ----------------------------

def check_ccpa(dpa: dict) -> list[Finding]:
    sp_terms = _recorded(dpa, "ccpa.service_provider_terms")
    return [
        Finding(
            rule_id="ccpa.service_provider_terms",
            title="CCPA/CPRA service-provider terms",
            citation="Cal. Civ. Code §§ 1798.140(ag), 1798.100(d) (CCPA, as amended by the CPRA)",
            severity="LOW",
            status="PRESENT" if sp_terms else "NEEDS_REVIEW",
            detail=(
                "Service-provider / contractor terms restricting sale and retention are present."
                if sp_terms
                else "No CCPA/CPRA service-provider terms detected; review if US personal information is in scope."
            ),
            remediation="" if sp_terms else "Add CCPA/CPRA service-provider language if California personal information is processed.",
        )
    ]


ALL_CHECKS: list[Callable[[dict], list[Finding]]] = [
    check_processing_description,
    check_art28_core,
    check_subprocessors,
    check_breach_notification,
    check_transfers,
    check_ccpa,
]


def run_all_checks(dpa: dict) -> list[Finding]:
    findings: list[Finding] = []
    for check in ALL_CHECKS:
        findings.extend(check(dpa))
    return findings
