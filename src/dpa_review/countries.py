"""English country names as a DPA writes them, and the ISO 3166-1 alpha-2 code the input records.

Only the fact extractor (extract.py) reads this module. It says nothing about adequacy or the EEA:
those lists are in checks.py.
"""

from __future__ import annotations

import re

from dpa_review.contract import NOT_ISO_COUNTRIES

# Every ISO 3166-1 alpha-2 code with the names to look for, separated by "|".
_NAMES = {
    "AD": "Andorra", "AE": "United Arab Emirates|UAE|U.A.E.", "AF": "Afghanistan", "AG": "Antigua and Barbuda",
    "AI": "Anguilla", "AL": "Albania", "AM": "Armenia", "AO": "Angola", "AQ": "Antarctica", "AR": "Argentina",
    "AS": "American Samoa", "AT": "Austria", "AU": "Australia|New South Wales", "AW": "Aruba",
    "AX": "Åland Islands|Aland Islands", "AZ": "Azerbaijan", "BA": "Bosnia and Herzegovina|Bosnia", "BB": "Barbados",
    "BD": "Bangladesh", "BE": "Belgium", "BF": "Burkina Faso", "BG": "Bulgaria", "BH": "Bahrain", "BI": "Burundi",
    "BJ": "Benin", "BL": "Saint Barthélemy", "BM": "Bermuda", "BN": "Brunei Darussalam|Brunei", "BO": "Bolivia",
    "BQ": "Bonaire, Sint Eustatius and Saba|Bonaire", "BR": "Brazil", "BS": "Bahamas", "BT": "Bhutan",
    "BV": "Bouvet Island", "BW": "Botswana", "BY": "Belarus", "BZ": "Belize", "CA": "Canada",
    "CC": "Cocos (Keeling) Islands|Cocos Islands",
    "CD": "Democratic Republic of the Congo|Democratic Republic of Congo|DR Congo",
    "CF": "Central African Republic", "CG": "Republic of the Congo|Congo-Brazzaville", "CH": "Switzerland",
    "CI": "Côte d'Ivoire|Cote d'Ivoire|Ivory Coast", "CK": "Cook Islands", "CL": "Chile", "CM": "Cameroon",
    "CN": "People's Republic of China|China", "CO": "Colombia", "CR": "Costa Rica", "CU": "Cuba",
    "CV": "Cabo Verde|Cape Verde", "CW": "Curaçao|Curacao", "CX": "Christmas Island", "CY": "Cyprus",
    "CZ": "Czechia|Czech Republic", "DE": "Federal Republic of Germany|Germany", "DJ": "Djibouti", "DK": "Denmark",
    "DM": "Dominica", "DO": "Dominican Republic", "DZ": "Algeria", "EC": "Ecuador", "EE": "Estonia", "EG": "Egypt",
    "EH": "Western Sahara", "ER": "Eritrea", "ES": "Spain", "ET": "Ethiopia", "FI": "Finland", "FJ": "Fiji",
    "FK": "Falkland Islands", "FM": "Micronesia", "FO": "Faroe Islands|Faeroe Islands", "FR": "France", "GA": "Gabon",
    "GB": "United Kingdom|Great Britain|Northern Ireland|England|Scotland|Wales|UK|U.K.", "GD": "Grenada",
    "GE": "Georgia", "GF": "French Guiana", "GG": "Guernsey", "GH": "Ghana", "GI": "Gibraltar", "GL": "Greenland",
    "GM": "Gambia", "GN": "Guinea", "GP": "Guadeloupe", "GQ": "Equatorial Guinea", "GR": "Greece",
    "GS": "South Georgia and the South Sandwich Islands|South Georgia", "GT": "Guatemala", "GU": "Guam",
    "GW": "Guinea-Bissau", "GY": "Guyana", "HK": "Hong Kong", "HM": "Heard Island and McDonald Islands",
    "HN": "Honduras", "HR": "Croatia", "HT": "Haiti", "HU": "Hungary", "ID": "Indonesia",
    "IE": "Republic of Ireland|Ireland", "IL": "Israel", "IM": "Isle of Man", "IN": "India",
    "IO": "British Indian Ocean Territory", "IQ": "Iraq", "IR": "Iran", "IS": "Iceland", "IT": "Italy", "JE": "Jersey",
    "JM": "Jamaica", "JO": "Jordan", "JP": "Japan", "KE": "Kenya", "KG": "Kyrgyzstan", "KH": "Cambodia",
    "KI": "Kiribati", "KM": "Comoros", "KN": "Saint Kitts and Nevis|St. Kitts and Nevis",
    "KP": "Democratic People's Republic of Korea|North Korea", "KR": "Republic of Korea|South Korea|Korea",
    "KW": "Kuwait", "KY": "Cayman Islands", "KZ": "Kazakhstan", "LA": "Laos", "LB": "Lebanon",
    "LC": "Saint Lucia|St. Lucia", "LI": "Liechtenstein", "LK": "Sri Lanka", "LR": "Liberia", "LS": "Lesotho",
    "LT": "Lithuania", "LU": "Luxembourg|Luxemburg", "LV": "Latvia", "LY": "Libya", "MA": "Morocco", "MC": "Monaco",
    "MD": "Moldova", "ME": "Montenegro", "MF": "Saint Martin", "MG": "Madagascar", "MH": "Marshall Islands",
    "MK": "North Macedonia", "ML": "Mali", "MM": "Myanmar|Burma", "MN": "Mongolia", "MO": "Macao|Macau",
    "MP": "Northern Mariana Islands", "MQ": "Martinique", "MR": "Mauritania", "MS": "Montserrat", "MT": "Malta",
    "MU": "Mauritius", "MV": "Maldives", "MW": "Malawi", "MX": "Mexico", "MY": "Malaysia", "MZ": "Mozambique",
    "NA": "Namibia", "NC": "New Caledonia", "NE": "Niger", "NF": "Norfolk Island", "NG": "Nigeria", "NI": "Nicaragua",
    "NL": "Netherlands", "NO": "Norway", "NP": "Nepal", "NR": "Nauru", "NU": "Niue", "NZ": "New Zealand", "OM": "Oman",
    "PA": "Panama", "PE": "Peru", "PF": "French Polynesia", "PG": "Papua New Guinea", "PH": "Philippines",
    "PK": "Pakistan", "PL": "Poland", "PM": "Saint Pierre and Miquelon", "PN": "Pitcairn", "PR": "Puerto Rico",
    "PS": "State of Palestine|Palestine", "PT": "Portugal", "PW": "Palau", "PY": "Paraguay", "QA": "Qatar",
    "RE": "Réunion", "RO": "Romania", "RS": "Serbia", "RU": "Russian Federation|Russia", "RW": "Rwanda",
    "SA": "Saudi Arabia", "SB": "Solomon Islands", "SC": "Seychelles", "SD": "Sudan", "SE": "Sweden", "SG": "Singapore",
    "SH": "Saint Helena, Ascension and Tristan da Cunha|Saint Helena", "SI": "Slovenia",
    "SJ": "Svalbard and Jan Mayen|Svalbard", "SK": "Slovakia|Slovak Republic", "SL": "Sierra Leone",
    "SM": "San Marino", "SN": "Senegal", "SO": "Somalia", "SR": "Suriname", "SS": "South Sudan",
    "ST": "Sao Tome and Principe|São Tomé and Príncipe", "SV": "El Salvador", "SX": "Sint Maarten", "SY": "Syria",
    "SZ": "Eswatini|Swaziland", "TC": "Turks and Caicos Islands", "TD": "Chad", "TF": "French Southern Territories",
    "TG": "Togo", "TH": "Thailand", "TJ": "Tajikistan", "TK": "Tokelau", "TL": "Timor-Leste|East Timor",
    "TM": "Turkmenistan", "TN": "Tunisia", "TO": "Tonga", "TR": "Türkiye|Turkey", "TT": "Trinidad and Tobago",
    "TV": "Tuvalu", "TW": "Taiwan", "TZ": "Tanzania", "UA": "Ukraine", "UG": "Uganda",
    "UM": "United States Minor Outlying Islands",
    # New Jersey, New Mexico and Jersey City are listed so that they are not read as Jersey or Mexico.
    "US": "United States of America|United States|USA|U.S.A.|US|U.S.|New Jersey|New Mexico|Jersey City",
    "UY": "Uruguay", "UZ": "Uzbekistan", "VA": "Holy See|Vatican City", "VC": "Saint Vincent and the Grenadines",
    "VE": "Venezuela", "VG": "British Virgin Islands", "VI": "U.S. Virgin Islands|US Virgin Islands",
    "VN": "Vietnam|Viet Nam", "VU": "Vanuatu", "WF": "Wallis and Futuna", "WS": "Samoa", "YE": "Yemen",
    "YT": "Mayotte", "ZA": "South Africa", "ZM": "Zambia", "ZW": "Zimbabwe",
}
# The one international organisation the input has a code for (checks.INTERNATIONAL_ORGANISATIONS).
_ORGANISATIONS = {"EPO": "European Patent Organisation|European Patent Organization|European Patent Office"}

ISO_CODES = frozenset(_NAMES)
NAMES: dict[str, str] = {
    name: code for code, names in {**_NAMES, **_ORGANISATIONS}.items() for name in names.split("|")
}
_CODE_OF = {**NAMES, **{name.upper(): code for name, code in NAMES.items()}}
# The longest name first, so "Papua New Guinea" is not read as Guinea. Case matters: "Turkey" and
# "TURKEY" are names, "turkey" is not, and neither is the pronoun "us". A name after a hyphen, as in
# "EU-US Data Privacy Framework", names no destination.
_NAME = re.compile(
    r"(?<![\w-])(?:" + "|".join(re.escape(name) for name in sorted(_CODE_OF, key=len, reverse=True)) + r")(?!\w)"
)
# The place whose law or courts a contract names is not a place the data goes to.
_LAW_OF = re.compile(r"\b(?:laws?|courts?|legislation|jurisdiction) (?:of|in) (?:the )?$", re.IGNORECASE)
# Codes people write that are not ISO codes, with the code the input wants (contract.NOT_ISO_COUNTRIES).
_ALIASES = {"UK": "GB", "EL": "GR"}
assert set(_ALIASES) < set(NOT_ISO_COUNTRIES), "the contract refuses every alias"


def countries_in(text: str) -> list[str]:
    """The codes of the countries `text` names, in order, each once."""
    found: list[str] = []
    for match in _NAME.finditer(text):
        code = _CODE_OF[match.group()]
        if code not in found and not _LAW_OF.search(text[: match.start()]):
            found.append(code)
    return found


def countries_in_cell(text: str) -> list[str]:
    """The same for a table cell or a bracket, which may also hold bare codes: "US", or "DE, FR"."""
    words = [word for word in re.split(r"[\s,;/]+", text.strip()) if word]
    codes = [_ALIASES.get(word, word) for word in words]
    if codes and all(code in ISO_CODES for code in codes):
        return list(dict.fromkeys(codes))
    return countries_in(text)
