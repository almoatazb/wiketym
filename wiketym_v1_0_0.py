#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
  ARABIC ETYMOLOGICAL DICTIONARY BUILDER  v1.0.0
  A Lemma-Centric Automated Arabic Etymological Dictionary from Wiktionary
================================================================================
Author:       Almoataz B. Al-Said
Organization: Moataz Tools
Year:         2026
License:      MIT License (see LICENSE file)

Public release notes:
  This is the first public release (v1.0.0), corresponding to internal
  development version 2.10. It incorporates three corrections identified
  during preparation of the accompanying WIKETYM Data Descriptor
  (temporal-depth ordering, epistemic-status labelling, and attestation-
  passage extraction); see the CHANGELOG / paper's Technical Validation
  section for details and quantified impact.

Source data:
  Processes the English Wiktionary XML dump, filtered to pages in the
  category "Arabic lemmas". The dictionary and statistics accompanying
  the associated Data Descriptor were built from the dump dated below;
  results depend on Wiktionary's coverage as of that date and will differ
  for other dump dates.

--------------------------------------------------------------------------------
DESIGN PHILOSOPHY
-----------------
A lexicographic dictionary is built on LEMMAS — independent lexical units
that carry full semantic and morphological identity.  Non-lemma forms (verb
conjugations, broken plurals, participle inflections) are NOT dictionary
entries; they belong to the lemma's paradigm.

This tool therefore:

  (1) Processes ONLY Arabic lemmas (category "Arabic lemmas").

  (2) For each lemma, resolves etymology through THREE ordered evidence layers:

      Layer A — Direct documentary evidence  [★★★ / ★★★★]
        Etymology section templates: {{der|ar|pal|...}}, {{inh|ar|...}},
        {{bor|ar|en|...}}.  Rich, structured, carries source form + gloss.
        Combined with category evidence → ★★★★.

      Layer B — Proximate derivation linkage  [★★]
        The lemma has no etymology section but its wikitext names a parent
        word explicitly: "passive participle of {{m|ar|رَزَقَ}}" or
        "verbal noun of {{m|ar|كَتَبَ}}".  We resolve that parent's etymology
        and set proximate_relation = "internally derived from [parent]".

      Layer C — Root-index linkage  [★]
        The lemma shares a Semitic root with a documented lemma but no
        explicit parent is named.  The root connects them structurally.
        This is the weakest inference; used only when A and B both fail.

  (3) Distinguishes two complementary etymology planes:

      PROXIMATE ETYMOLOGY   — how this specific Arabic word was formed
        relation: internally_derived | loanword | inherited_cognate

      ULTIMATE ETYMOLOGY    — the deepest documented source
        source language, original form, temporal stratum

      Example: مرزوق
        proximate = "passive participle of رَزَقَ (internally derived)"
        ultimate  = "Middle Persian rōzīg" (via رزق → رَزَقَ → مرزوق)

  (4) Assigns a four-star reliability rating that tracks evidence quality
      and propagation depth, fully aligned with Al-Said (2024).

--------------------------------------------------------------------------------
THREE CLASSIFICATION AXES  (Al-Said 2024)
-----------------------------------------

  Axis 1 — Derivation type (proximate)
    loanword            : directly borrowed from another language
    inherited_cognate   : cognate inherited from a proto-language
    internally_derived  : formed within Arabic from existing material
    native_arabic       : no documented etymology (default assumption)

  Axis 2 — Temporal stratum (ultimate source)
    proto_semitic   : Proto-Semitic / Proto-West Semitic / Proto-Afroasiatic
    inscriptional   : Old Arabic, Ancient South Arabian (pre-classical texts)
    classical_semitic: co-Semitic borrowings (Aramaic, Hebrew, Syriac, Ge'ez)
    ancient_world   : Persian, Greek, Latin, Sanskrit, Akkadian, Coptic …
    medieval        : Ottoman Turkish, Italian, Spanish, Portuguese
    modern          : English, French, German, Russian …
    native          : no identified external source

  Axis 3 — Spatial / dialectal stratum
    shared_arabic   : Classical / Modern Standard Arabic
    tribal          : documented pre-Islamic tribal dialect
    dialectal       : urban or regional post-classical dialect

--------------------------------------------------------------------------------
RELIABILITY SCALE
-----------------
  ★★★★  Template evidence + category evidence corroborate each other
  ★★★   Template evidence alone (Etymology section parsed)
  ★★    Category evidence alone  OR  proximate linkage to ★★★+ lemma
  ★     Root-index linkage only (weakest inference)

--------------------------------------------------------------------------------
OUTPUT FILES
------------
  arabic_etymdict_lemmas.jsonl        — full record per lemma
  arabic_etymdict_by_source.jsonl     — grouped by ultimate source language
  arabic_etymdict_by_stratum.jsonl    — grouped by temporal stratum
  arabic_etymdict_statistics.json     — corpus statistics
  arabic_etymdict_sample.json         — human-readable annotated sample
  README.md                           — documentation

--------------------------------------------------------------------------------
USAGE
-----
  python wiketym_v1_0_0.py \\
      --input  /path/to/arabic_pure.xml.gz \\
      --output /path/to/output_dir        \\
      [--verbose]                         \\
      [--sample-only]

  Input: arabic_pure.xml.gz  produced by WIKILEXIS v1.0
================================================================================
"""

import re
import unicodedata
import gzip
import json
import sys
import time
import argparse
import logging
from pathlib import Path
from collections import Counter, defaultdict

# Source dump used to build the corpus and statistics reported in the
# accompanying WIKETYM Data Descriptor (Methods, §Data Source and Corpus
# Construction). Re-running against a different dump date will not
# reproduce the exact figures reported there, since Wiktionary's Arabic
# etymology coverage changes over time.
WIKTIONARY_DUMP_DATE = "2026-03"
TOOL_VERSION = "1.0.0"
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, field, asdict
from enum import Enum


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 1 — KNOWLEDGE BASE
# ══════════════════════════════════════════════════════════════════════════════

class Stratum(str, Enum):
    PROTO_SEMITIC      = "proto_semitic"
    INSCRIPTIONAL      = "inscriptional"
    CLASSICAL_SEMITIC  = "classical_semitic"
    ANCIENT_WORLD      = "ancient_world"
    MEDIEVAL           = "medieval"
    MODERN             = "modern"
    NATIVE             = "native"

STRATUM_LABEL: Dict[str, str] = {
    Stratum.PROTO_SEMITIC:     "Pre-documentary — Proto-Semitic / Afroasiatic",
    Stratum.INSCRIPTIONAL:     "Pre-classical — Inscriptions (Old Arabic / South Arabian)",
    Stratum.CLASSICAL_SEMITIC: "Classical — Co-Semitic (Aramaic, Hebrew, Syriac, Geez)",
    Stratum.ANCIENT_WORLD:     "Ancient-world loanword (Persian, Greek, Latin, Sanskrit…)",
    Stratum.MEDIEVAL:          "Medieval loanword (Ottoman Turkish, Italian, Spanish…)",
    Stratum.MODERN:            "Modern loanword (English, French, German…)",
    Stratum.NATIVE:            "Native Arabic — no documented external source",
}

# Wiktionary language code → canonical source name
LANG_CODE_TO_NAME: Dict[str, str] = {
    # Proto-languages
    "sem-pro":      "Proto-Semitic",
    "sem-wes-pro":  "Proto-West Semitic",
    "sem-cen-pro":  "Proto-Central Semitic",
    "afa-pro":      "Proto-Afroasiatic",
    "iir-pro":      "Proto-Indo-Iranian",
    "ine-pro":      "Proto-Indo-European",
    "ira-pro":      "Proto-Iranian",
    # Ancient Semitic
    "akk":          "Akkadian",
    "arc":          "Aramaic",
    "syc":          "Classical Syriac",
    "syr":          "Syriac",
    "hbo":          "Biblical Hebrew",
    "he":           "Hebrew",
    "phn":          "Phoenician",
    "ugr":          "Ugaritic",
    "xpu":          "Punic",
    "gez":          "Geez",
    "xna":          "Ancient North Arabian",
    "xsa":          "Ancient South Arabian",
    "inm":          "Minaic",
    # Iranian
    "pal":          "Middle Persian",
    "fa-cls":       "Classical Persian",
    "fa":           "Persian",
    "peo":          "Old Persian",
    "xco":          "Chorasmian",
    "sog":          "Sogdian",
    "xpr":          "Parthian",
    "ira":          "Iranian languages",
    "xmn":          "Manichaean Middle Persian",
    # Indo-Aryan
    "sa":           "Sanskrit",
    "pi":           "Pali",
    "hi":           "Hindi",
    "ur":           "Urdu",
    "bn":           "Bengali",
    # Greek / Latin
    "grc":          "Ancient Greek",
    "el":           "Greek",
    "la":           "Latin",
    # Afroasiatic
    "cop":          "Coptic",
    "egy":          "Ancient Egyptian",
    "ber":          "Berber",
    "kab":          "Kabyle",
    # Ethiopic
    "am":           "Amharic",
    "ti":           "Tigrinya",
    # Turkic
    "ota":          "Ottoman Turkish",
    "tr":           "Turkish",
    "chg":          "Chagatai",
    # European
    "en":           "English",
    "fr":           "French",
    "it":           "Italian",
    "es":           "Spanish",
    "pt":           "Portuguese",
    "de":           "German",
    "ru":           "Russian",
    "nl":           "Dutch",
    # Other
    "ms":           "Malay",
    "sw":           "Swahili",
    "ja":           "Japanese",
    "zh":           "Chinese",
    "ta":           "Tamil",
}

# Source normalisation — collapse variant names into canonical form
SOURCE_CANONICAL: Dict[str, str] = {
    "Classical Syriac":          "Aramaic",
    "Biblical Hebrew":           "Hebrew",
    "Classical Persian":         "Persian",
    "Old Persian":               "Persian",
    "Pahlavi":                   "Middle Persian",
    "Byzantine Greek":           "Ancient Greek",
    "Medieval Latin":            "Latin",
    "Late Latin":                "Latin",
    "Iranian languages":         "Persian",
    "Middle Iranian languages":  "Middle Persian",
    "Turkic languages":          "Ottoman Turkish",
    "Berber languages":          "Berber",
    "Proto-Afroasiatic":         "Proto-Semitic",
    "Proto-Central Semitic":     "Proto-West Semitic",
    # Noise — not real etymology sources; map to None to filter
    "active participles":        None,
    "passive participles":       None,
    "Translingual":              None,
    "Egyptian Arabic":           None,
    "Levantine Arabic":          None,
    "Gulf Arabic":               None,
    "Moroccan Arabic":           None,
    "Iraqi Arabic":              None,
}

# Canonical source name → temporal stratum
SOURCE_TO_STRATUM: Dict[str, str] = {
    "Proto-Semitic":        Stratum.PROTO_SEMITIC,
    "Proto-West Semitic":   Stratum.PROTO_SEMITIC,
    "Proto-Indo-European":  Stratum.PROTO_SEMITIC,   # external proto
    "Proto-Indo-Iranian":   Stratum.PROTO_SEMITIC,
    "Proto-Iranian":        Stratum.PROTO_SEMITIC,
    "Old Arabic":           Stratum.INSCRIPTIONAL,
    "Ancient South Arabian":Stratum.INSCRIPTIONAL,
    "Ancient North Arabian":Stratum.INSCRIPTIONAL,
    "Minaic":               Stratum.INSCRIPTIONAL,
    "Akkadian":             Stratum.ANCIENT_WORLD,
    "Ancient Egyptian":     Stratum.ANCIENT_WORLD,
    "Sumerian":             Stratum.ANCIENT_WORLD,
    "Aramaic":              Stratum.CLASSICAL_SEMITIC,
    "Hebrew":               Stratum.CLASSICAL_SEMITIC,
    "Syriac":               Stratum.CLASSICAL_SEMITIC,
    "Geez":                 Stratum.CLASSICAL_SEMITIC,
    "Phoenician":           Stratum.CLASSICAL_SEMITIC,
    "Ugaritic":             Stratum.CLASSICAL_SEMITIC,
    "Ancient Greek":        Stratum.ANCIENT_WORLD,
    "Latin":                Stratum.ANCIENT_WORLD,
    "Persian":              Stratum.ANCIENT_WORLD,
    "Middle Persian":       Stratum.ANCIENT_WORLD,
    "Sanskrit":             Stratum.ANCIENT_WORLD,
    "Coptic":               Stratum.ANCIENT_WORLD,
    "Berber":               Stratum.ANCIENT_WORLD,
    "Chorasmian":           Stratum.ANCIENT_WORLD,
    "Sogdian":              Stratum.ANCIENT_WORLD,
    "Parthian":             Stratum.ANCIENT_WORLD,
    "Ottoman Turkish":      Stratum.MEDIEVAL,
    "Italian":              Stratum.MEDIEVAL,
    "Spanish":              Stratum.MEDIEVAL,
    "Portuguese":           Stratum.MEDIEVAL,
    "Chagatai":             Stratum.MEDIEVAL,
    "English":              Stratum.MODERN,
    "French":               Stratum.MODERN,
    "German":               Stratum.MODERN,
    "Russian":              Stratum.MODERN,
    "Dutch":                Stratum.MODERN,
    "Malay":                Stratum.MODERN,
    "Japanese":             Stratum.MODERN,
    "Hindi":                Stratum.MODERN,
    "Urdu":                 Stratum.MODERN,
}

# Wiktionary template name → relation type
TEMPLATE_RELATION: Dict[str, str] = {
    "der":      "derived",
    "inh":      "inherited",
    "bor":      "borrowed",
    # Variants with trailing + (cite the source more prominently in Wikitext)
    # — semantically identical to the base form
    "der+":     "derived",
    "inh+":     "inherited",
    "bor+":     "borrowed",
    "doublet":  "doublet",
    "calque":   "calque",
    "psm":      "phono_semantic_matching",
}

# Templates that indicate proximate (internal) derivation from a parent form
PROXIMATE_TEMPLATES = {
    "ar-passive participle",
    "ar-active participle",
    "ar-verbal noun",
    "ar-collective noun",
    "ar-singulative",
    "ar-elative",
    "ar-noun-pl",
}

# Pattern to extract a linked parent form from proximate derivation text
# e.g. "passive participle of the verb {{m|ar|رَزَقَ|...}}"
_PARENT_TEMPLATE = re.compile(
    r"\{\{m\|ar\|([^\|}\n]+)(?:\|[^}]*)?\}\}"
)
_PARENT_PLAIN = re.compile(
    r"(?:of|from)\s+(?:the\s+)?(?:verb|noun|root)?\s*"
    r"\{\{(?:m|l)\|ar\|([^\|}\n]+)"
)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 2 — DATA STRUCTURES
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class UltimateEtymology:
    """
    The deepest documented etymological source for a lemma.
    Corresponds to the 'ultimate etymology' plane.
    """
    source_lang:    str          # canonical source language name
    source_code:    str          # Wiktionary language code
    relation:       str          # inherited | borrowed | derived | doublet | calque
    original_form:  str = ""     # form in source language (e.g. "rōzīg")
    gloss:          str = ""     # meaning in source language
    stratum:        str = Stratum.NATIVE
    evidence:       str = ""     # "template" | "category" | "root_index"
    raw:            str = ""     # verbatim template / category (audit trail)


@dataclass
class EtymChainStep:
    """
    One step in the full etymology chain.

    Example for إبريق:
      step 1 — Old Iranian (pal/xpr) *ābrēk  [ultimate_source]
      step 2 — Classical Syriac ܐܒܪܝܩܐ      [intermediary, via bor]
      step 3 → Arabic إبريق                  [result — implicit]

    role values
    ───────────
      ultimate_source  : deepest documented source (no earlier step)
      intermediary     : a "via" language that relayed the word
      parallel_source  : alternative source proposed alongside the main one
      cognate          : a related word in another language (not a source)
      internal         : derived within Arabic from an existing form
    """
    step:           int           # 1 = deepest, ascending toward Arabic
    role:           str           # ultimate_source | intermediary | parallel_source | cognate | internal
    source_lang:    str           # canonical source language name
    source_lang_ar: str = ""      # Arabic name of source language
    source_code:    str = ""      # Wiktionary language code
    form:           str = ""      # attested/reconstructed form in source lang
    transliteration:str = ""      # romanisation if form is non-Latin
    gloss:          str = ""      # meaning in source language
    relation:       str = ""      # borrowed | inherited | derived | calque | cognate
    uncertain:      bool = False  # marked with "possibly" / "unc" flag
    stratum:        str = ""      # temporal stratum of this step
    raw_template:   str = ""      # verbatim Wikitext template (audit)


@dataclass
class Attestation:
    """
    A textual attestation of the word (Quran, hadith, classical text, etc.)
    Extracted from {{RQ:...}} and {{Q:...}} templates in the entry text.
    """
    source:      str   # e.g. "Quran 56:17-18", "R:ar:Cheung"
    form:        str = ""   # the specific form attested (e.g. أَبَارِيقَ)
    passage_ar:  str = ""   # Arabic passage text
    translation: str = ""   # English translation if available
    reference:   str = ""   # full bibliographic reference


@dataclass
class BibReference:
    """
    A bibliographic reference to a scholarly source.
    Extracted from {{R:ar:...}}, {{R:akk:...}}, {{R:xsa:...}}, etc.

    Examples:
      {{R:ar:Fraenkel|page=62}}          → Fraenkel's Aramaic loanwords study
      {{R:Kaufman-Infl.|pages=63–64}}    → Kaufman's inflection study
      {{R:akk:Zimmern|page=36}}          → Zimmern's Akkadian lexicon
    """
    ref_id:    str         # e.g. "ar:Fraenkel", "akk:Zimmern"
    pages:     str = ""    # page / pages cited
    note:      str = ""    # any extra parameter
    raw:       str = ""    # verbatim template


@dataclass
class ProximateEtymology:
    """
    How this specific Arabic form was derived — the 'proximate' plane.
    Populated only when the lemma is a derived form (participle, verbal
    noun, elative, etc.) whose parent is explicitly identified.
    """
    relation:       str          # e.g. "passive_participle_of"
    parent_title:   str          # Arabic title of the parent lemma
    parent_root:    str = ""     # Semitic root of the parent
    linkage_method: str = ""     # "text_explicit" | "root_index"


@dataclass
class LexicalEntry:
    """
    Complete etymological record for one Arabic lemma.
    """
    # Identity
    title:           str
    page_id:         int
    root:            str = ""
    pos_tags:        List[str] = field(default_factory=list)
    dialect_tags:    List[str] = field(default_factory=list)

    # Etymology planes
    proximate:       Optional[ProximateEtymology] = None
    ultimate:        Optional[UltimateEtymology]  = None
    # Full etymology chain (replaces single ultimate for complex entries)
    etym_chain:      List["EtymChainStep"] = field(default_factory=list)
    # Textual attestations extracted from the entry
    attestations:    List["Attestation"]   = field(default_factory=list)

    # Classification axes (computed)
    axis1_derivation: str = "native_arabic"  # proximate derivation type
    axis2_stratum:    str = Stratum.NATIVE    # ultimate temporal stratum
    axis3_spatial:    str = "shared_arabic"   # spatial / dialectal stratum

    # Reliability (1–4 stars)
    reliability:     int = 1

    # BUGFIX (v2.9): epistemic_status was previously inferred solely from
    # axis1_derivation == "native_arabic". Layer C (root-index) entries set
    # axis1_derivation to a copied, non-native value (e.g. "internally_derived")
    # per RootIndex.link()'s documented design (axis1 reflects what the
    # ENTRY is, not what the donor is) — so they were silently mislabeled
    # "documented" despite resting entirely on indirect root-index inference.
    # This explicit flag decouples "is this a computational hypothesis?"
    # from "is this entry native Arabic?", which are independent questions.
    is_presumed:      bool = False

    # Script flag — False for entries with non-Arabic script titles
    is_arabic_script: bool = True
    # Entry type: "single" | "compound" | "non_arabic_script"
    entry_type:       str  = "single"
    # Named entity type: None | "person" | "place" | "divine" | "other_proper"
    named_entity_type: Optional[str] = None

    # Scholarly references (from {{R:...}} templates in ===References=== section)
    references:      List["BibReference"] = field(default_factory=list)
    # Sibling-language forms (from {{m|syc|...}} {{m|hbo|...}} in Etymology text)
    # These are parallel attestations in related languages, not sources per se
    sibling_forms:   List[Dict] = field(default_factory=list)
    # Descendants (from {{desc|...}} templates — languages that borrowed FROM Arabic)
    descendants:     List[Dict] = field(default_factory=list)

    # Raw data (audit)
    raw_etym_text:   str = ""
    categories:      List[str] = field(default_factory=list)

    # Human-readable labels for axis1
    _AXIS1_LABEL = {
        "loanword":           "دخيل",
        "inherited_cognate":  "موروث سامي",
        "internally_derived": "مشتق عربي",
        "native_arabic":      "عربي الأصل (ترجيح)",
    }

    # Human-readable labels for axis2 (Arabic)
    _AXIS2_LABEL_AR = {
        "proto_semitic":     "طبقة ما قبل التدوين — الساميات الأمّ",
        "inscriptional":     "طبقة النقوش — العربية القديمة",
        "classical_semitic": "طبقة الساميات الشقيقة — آرامية وعبرية وسريانية",
        "ancient_world":     "دخيل قديم — فارسي/يوناني/لاتيني/سنسكريتي",
        "medieval":          "دخيل وسيط — تركي/إيطالي/إسباني",
        "modern":            "دخيل حديث — إنجليزي/فرنسي/ألماني",
        "native":            "عربي الأصل (لا تأثيل موثق)",
    }

    def to_dict_ar(self, include_categories: bool = False) -> Dict:
        """
        Arabic-interface dictionary record.
        All labels, descriptions and field names are in Arabic only.
        """
        u = self.ultimate
        p = self.proximate

        entry = {
            "المدخل":        self.title,
            "الجذر":         self.root,
            "الفئة_الصرفية": self.pos_tags,
            "السياق_المكاني": {
                "shared_arabic": "العربية المشتركة",
                "tribal":        "عربية القبائل",
                "dialectal":     "عربية اللهجات",
            }.get(self.axis3_spatial, self.axis3_spatial),
            "اللهجات_المرتبطة": self.dialect_tags,
            "التأثيل": {
                "نوع_الاشتقاق":   self._AXIS1_LABEL.get(
                                      self.axis1_derivation, self.axis1_derivation),
                "الوضع_المعرفي": (
                    "ترجيح — لا تأثيل موثق في المصادر الحديثة"
                    if (self.axis1_derivation == "native_arabic" or self.is_presumed)
                    else "موثّق"
                ),
                "الطبقة_الزمنية": self._AXIS2_LABEL_AR.get(
                                      self.axis2_stratum, self.axis2_stratum),
                "التأثيل_المباشر": {
                    "النوع":       p.relation,
                    "الكلمة_الأم": p.parent_title,
                } if p else None,
                "الأصل_البعيد": {
                    "اللغة_المصدر":    self._source_ar(u.source_lang),
                    "الشكل_الأصلي":   u.original_form,
                    "المعنى_الأصلي":  u.gloss,
                    "الطبقة_الزمنية": self._AXIS2_LABEL_AR.get(u.stratum, u.stratum),
                    "نوع_العلاقة": {
                        "borrowed":   "اقتراض",
                        "inherited":  "موروث",
                        "derived":    "اشتقاق",
                        "calque":     "ترجمة اقتراضية",
                        "doublet":    "مزدوج",
                    }.get(u.relation, u.relation),
                    "نوع_الدليل": {
                        "template":           "قالب نصي",
                        "category":           "تصنيف",
                        "proximate_resolved": "تحليل تأثيلي",
                        "root_index":         "مؤشر جذري",
                    }.get(u.evidence, u.evidence),
                } if u else None,
                "سلسلة_التأثيل": [
                    {
                        "الخطوة":          s.step,
                        "الدور": {
                            "ultimate_source":  "المصدر الأصلي",
                            "intermediary":     "وسيط",
                            "parallel_source":  "مصدر موازٍ",
                            "cognate":          "معرفة لغوية",
                            "component":        "مكوّن",
                            "internal":         "مشتق داخلي",
                        }.get(s.role, s.role),
                        "اللغة":           self._source_ar(s.source_lang),
                        "الشكل":           s.form,
                        "النقحرة":         s.transliteration,
                        "المعنى":          s.gloss,
                        "العلاقة": {
                            "borrowed":  "اقتراض",
                            "inherited": "موروث",
                            "derived":   "اشتقاق",
                            "cognate":   "معرفة",
                            "component": "مكوّن",
                            "calque":    "ترجمة اقتراضية",
                        }.get(s.relation, s.relation),
                        "غير_مؤكد":  s.uncertain,
                        "الطبقة_الزمنية": self._AXIS2_LABEL_AR.get(s.stratum, s.stratum),
                    }
                    for s in self.etym_chain
                ] if self.etym_chain else None,
            },
            "الشواهد": [
                {
                    "المصدر":       a.source,
                    "الشكل_المشهود": a.form,
                    "النص_العربي":  a.passage_ar,
                    "الترجمة":      a.translation,
                    "المرجع":       a.reference,
                }
                for a in self.attestations
                if a.passage_ar or a.form
            ] if self.attestations else None,
            "أشكال_موازية": [
                {
                    "اللغة":      self._source_ar(s["language"]),
                    "الشكل":      s["form"],
                    "النقحرة":    s["transliteration"],
                    "المعنى":     s["gloss"],
                }
                for s in self.sibling_forms
            ] if self.sibling_forms else None,
            "اللغات_المستعيرة": [
                {
                    "اللغة":      self._source_ar(d["language"]),
                    "الشكل":      d["form"],
                    "النقحرة":    d["transliteration"],
                    "اقتراض_مباشر": d["borrowed"],
                }
                for d in self.descendants
            ] if self.descendants else None,
            "المراجع_العلمية": [
                {
                    "المرجع":    r.ref_id,
                    "الصفحات":   r.pages,
                    "ملاحظة":    r.note,
                }
                for r in self.references
            ] if self.references else None,
            "الموثوقية": {
                "الدرجة":         self.reliability,
                "رمز_الموثوقية":  ["A","B","C","D"][4 - self.reliability],
                "الوصف": {
                    4: "دليل قالب + تصنيف (متطابقان)",
                    3: "دليل قالب نصي فقط",
                    2: "دليل تصنيف أو ربط تأثيلي",
                    1: "ربط مؤشر جذري (استنتاج غير مباشر)",
                }.get(self.reliability, "غير محدد"),
            },
            "نوع_العَلَم": {
                "person":        "علم شخص",
                "place":         "علم مكان",
                "divine":        "اسم ديني / إلهي",
                "other_proper":  "علم آخر",
            }.get(self.named_entity_type) if self.named_entity_type else None,
            "رقم_الصفحة": self.page_id,
        }
        if include_categories:
            entry["تصنيفات_ويكشنري"] = self.categories
        return entry

    def to_dict_en(self, include_categories: bool = False) -> Dict:
        """
        English-interface dictionary record.
        All labels and descriptions are in English only.
        """
        u = self.ultimate
        p = self.proximate

        entry = {
            "headword":         self.title,
            "root":             self.root,
            "part_of_speech":   self.pos_tags,
            "spatial_register": {
                "shared_arabic": "Classical / Modern Standard Arabic",
                "tribal":        "Pre-Islamic tribal dialect",
                "dialectal":     "Urban or regional dialect",
            }.get(self.axis3_spatial, self.axis3_spatial),
            "dialect_variants": self.dialect_tags,
            "etymology": {
                "derivation_type":  self.axis1_derivation,
                "epistemic_status": (
                    "presumed — no etymology documented in modern sources"
                    if (self.axis1_derivation == "native_arabic" or self.is_presumed)
                    else "documented"
                ),
                "temporal_stratum": self.axis2_stratum,
                "stratum_label":    STRATUM_LABEL.get(
                                        self.axis2_stratum, self.axis2_stratum),
                "proximate_etymology": {
                    "relation":    p.relation,
                    "parent_word": p.parent_title,
                } if p else None,
                "ultimate_etymology": {
                    "source_language":   u.source_lang,
                    "original_form":     u.original_form,
                    "gloss":             u.gloss,
                    "temporal_stratum":  u.stratum,
                    "stratum_label":     STRATUM_LABEL.get(u.stratum, u.stratum),
                    "relation":          u.relation,
                    "evidence_type":     u.evidence,
                } if u else None,
                "etymology_chain": [
                    {
                        "step":            s.step,
                        "role":            s.role,
                        "source_language": s.source_lang,
                        "form":            s.form,
                        "transliteration": s.transliteration,
                        "gloss":           s.gloss,
                        "relation":        s.relation,
                        "uncertain":       s.uncertain,
                        "temporal_stratum":s.stratum,
                        "stratum_label":   STRATUM_LABEL.get(s.stratum, s.stratum),
                    }
                    for s in self.etym_chain
                    if s.role not in ("component",)   # components shown in sibling_forms
                ] if self.etym_chain else None,
            },
            "attestations": [
                {
                    "source":      a.source,
                    "form":        a.form,
                    "passage_ar":  a.passage_ar,
                    "translation": a.translation,
                    "reference":   a.reference,
                }
                for a in self.attestations
                if a.passage_ar or a.form
            ] if self.attestations else None,
            "sibling_forms": self.sibling_forms if self.sibling_forms else None,
            "descendants":   self.descendants   if self.descendants   else None,
            "scholarly_references": [
                {
                    "ref_id": r.ref_id,
                    "pages":  r.pages,
                    "note":   r.note,
                }
                for r in self.references
            ] if self.references else None,
            "reliability": {
                "score":       self.reliability,
                "grade":       ["A","B","C","D"][4 - self.reliability],
                "description": {
                    4: "Template + category evidence (corroborated)",
                    3: "Template evidence only",
                    2: "Category evidence or proximate linkage",
                    1: "Root-index linkage (indirect inference)",
                }.get(self.reliability, "Unknown"),
            },
            "named_entity_type": self.named_entity_type,
            "page_id":           self.page_id,
        }
        if include_categories:
            entry["wiktionary_categories"] = self.categories
        return entry

    def to_dict(self, include_categories: bool = False) -> Dict:
        """Backward-compatible: returns English-interface dict."""
        return self.to_dict_en(include_categories=include_categories)

    @staticmethod
    def _reliability_label(score: int) -> str:
        return {
            4: "Template + category evidence corroborate",
            3: "Template evidence (Etymology section)",
            2: "Category evidence or proximate linkage",
            1: "Root-index linkage (indirect inference)",
        }.get(score, "Unknown")

    @staticmethod
    def _source_ar(source: str) -> str:
        """Map canonical source name to Arabic label."""
        _MAP = {
            "Proto-Semitic":      "البروتوسامية",
            "Proto-West Semitic": "البروتوسامية الغربية",
            "Akkadian":           "الأكادية",
            "Aramaic":            "الآرامية",
            "Hebrew":             "العبرية",
            "Syriac":             "السريانية",
            "Geez":               "الجعزية (الحبشية القديمة)",
            "Ancient South Arabian": "العربية الجنوبية القديمة",
            "Persian":            "الفارسية",
            "Middle Persian":     "الفهلوية (الفارسية الوسطى)",
            "Ancient Greek":      "اليونانية القديمة",
            "Latin":              "اللاتينية",
            "Sanskrit":           "السنسكريتية",
            "Coptic":             "القبطية",
            "Berber":             "الأمازيغية",
            "Ottoman Turkish":    "التركية العثمانية",
            "Turkish":            "التركية",
            "Italian":            "الإيطالية",
            "Spanish":            "الإسبانية",
            "Portuguese":         "البرتغالية",
            "English":            "الإنجليزية",
            "French":             "الفرنسية",
            "German":             "الألمانية",
            "Russian":            "الروسية",
            "Parthian":           "الفارثية (البارثية)",
            "Sogdian":            "السغدية",
            "Chorasmian":         "الخوارزمية",
            "Phoenician":         "الفينيقية",
            "Ugaritic":           "الأوغاريتية",
            "Akkadian":           "الأكادية",
            "Ancient Egyptian":   "المصرية القديمة",
            "Sumerian":           "السومرية",
            "Hindi":              "الهندية",
            "Urdu":               "الأردية",
            "Malay":              "الملايوية",
            "Chinese":            "الصينية",
            "Japanese":           "اليابانية",
            "Dutch":              "الهولندية",
            # Semitic siblings
            "Mandaic":            "المندائية",
            "Classical Mandaic":  "المندائية الكلاسيكية",
            "Jewish Babylonian Aramaic": "الآرامية البابلية اليهودية",
            "Jewish Palestinian Aramaic": "الآرامية الفلسطينية اليهودية",
            "Classical Syriac":   "السريانية الكلاسيكية",
            "Ugaritic":           "الأوغاريتية",
            "Phoenician":         "الفينيقية",
            "Punic":              "البونيقية",
            "Ancient South Arabian": "العربية الجنوبية القديمة",
            "Sabaean":            "السبئية",
            "Geez":               "الجعزية (الحبشية القديمة)",
            "Tigrinya":           "التيغرينية",
            "Tigre":              "التيغرية",
            "Amharic":            "الأمهرية",
            "Somali":             "الصومالية",
            "Maltese":            "المالطية",
            "Swahili":            "السواحيلية",
            "Hausa":              "الهوسا",
        }
        return _MAP.get(source, source)


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 3 — WIKITEXT PARSERS
# ══════════════════════════════════════════════════════════════════════════════

class TemplateParser:
    """
    Parse Wikitext etymology templates into structured chain steps.

    Handles the full range of Wiktionary etymology templates:
      {{der|ar|pal|rōzīg|gloss=daily bread}}   — derived from
      {{inh|ar|sem-wes-pro|*ʕayr-}}             — inherited cognate
      {{bor|ar|syc|ܐܒܪܝܩܐ|tr=ʾaḇrēqā}}         — borrowed from
      {{der|ar|pal|-}} or {{der|ar|xpr||*ābrēk}} — parallel sources
      {{cog|fa|...}}                              — cognate (not source)
      {{m|fa|آب|t=water}}                        — mention / component

    Chain-building strategy
    ──────────────────────
    Within an Etymology section the templates are ordered textually from
    the DIRECT source toward deeper origins.  We reverse this to assign
    step numbers so that step 1 = deepest (ultimate) and the last step =
    direct source.

    "possibly via {{bor|ar|syc|...}}" → role = intermediary
    "or {{der|ar|xpr|...}}"           → role = parallel_source
    "{{cog|...}}"                     → role = cognate
    "{{m|ar|...}}"                    → role = internal (Arabic component)
    """

    _TMPL = re.compile(r'\{\{([^{}]+?)\}\}')
    _KV   = re.compile(r'^(\w[\w-]*)=(.+)$')

    # Words that signal an intermediary role in surrounding text
    _VIA_PATTERN = re.compile(
        r'(?:possibly\s+)?via\s+\{\{|through\s+\{\{', re.I)
    # Words that signal a parallel/alternative source
    _OR_PATTERN  = re.compile(r'\bor\b\s+\{\{', re.I)
    # Uncertainty markers
    _UNC_PARAMS  = {"unc", "uncertain", "unc:1"}

    # Arabic variety codes (target languages we process)
    _AR_CODES = {
        "ar", "arb", "acw", "arz", "apc", "ary", "afb",
        "acq", "ayl", "ajp", "afb", "acm", "ayn",
    }

    @classmethod
    def all_templates(cls, text: str) -> List[Dict]:
        """Return all parsed templates with position info.

        HTML entities (&lt; &gt; &amp;) are unescaped before parsing so that
        {{ety|ar|:bor|hbo:אַהֲרֹן&lt;tr:ʔahăron&gt;}} is seen as
        {{ety|ar|:bor|hbo:אַהֲרֹן<tr:ʔahăron>}} internally.
        """
        import html as _html
        results = []
        for m in cls._TMPL.finditer(text):
            raw_orig = m.group(1).strip()
            # Unescape HTML entities that the XML serialiser may have introduced
            raw = _html.unescape(raw_orig)
            parts = [p.strip() for p in raw.split('|')]
            name  = parts[0].lower().strip()
            pos, named = [], {}
            for p in parts[1:]:
                kv = cls._KV.match(p)
                if kv:
                    named[kv.group(1)] = kv.group(2).strip()
                else:
                    pos.append(p)
            results.append({
                "name":       name,
                "positional": pos,
                "named":      named,
                "raw":        "{{" + raw + "}}",
                "start":      m.start(),
            })
        return results

    # ── {{ety}} / {{etymon}} inline syntax parsers ───────────────────────────

    # Parse one "entry" in an ety template: LANG_CODE:FORM<tr:X><t:Y><unc:1>
    _ETY_ENTRY  = re.compile(
        r'([a-z][-a-z0-9]*)'          # language code
        r'(?::([^<|}\s]*))?'           # :form (optional)
        r'((?:<[^>]*>)*)'              # inline params <tr:...><t:...><unc:1>
    )
    _ETY_PARAM  = re.compile(r'<(\w+):([^>]*)>')
    _ETY_NESTED = re.compile(r'<ety:(.+?)(?=>|$)', re.S)

    @classmethod
    def _parse_ety_entry(cls, entry_str: str) -> Optional[Dict]:
        """
        Parse a single source entry within {{ety}} syntax.
        e.g.  "hbo:אַהֲרֹן<tr:ʔahăron>"
              "syc:ܐܒܪܝܩܐ<tr:ʾaḇrēqā><unc:1>"
        Returns dict with keys: code, form, tr, gloss, uncertain
        """
        import html as _html
        entry_str = _html.unescape(entry_str.strip())
        if not entry_str or entry_str.startswith(':'):
            return None

        m = cls._ETY_ENTRY.match(entry_str)
        if not m:
            return None

        code = m.group(1)
        form = (m.group(2) or "").strip()
        inline = m.group(3) or ""

        params = dict(cls._ETY_PARAM.findall(inline))
        translit  = params.get("tr", "")
        gloss     = params.get("t", "") or params.get("gloss", "")
        uncertain = params.get("unc", "0") == "1"

        # If form looks like a reconstruction marker, keep it
        if form in ("-", "+", ""):
            form = ""

        return {
            "code":      code,
            "form":      form,
            "translit":  translit,
            "gloss":     gloss,
            "uncertain": uncertain,
        }

    @classmethod
    def _parse_ety_template(cls, t: Dict) -> List[Dict]:
        """
        Parse {{ety}} or {{etymon}} template into raw_steps list.

        Template positional args after the target-lang code follow the pattern:
          :RELATION   — sets the borrowing relation for the NEXT source entry
          LANG:FORM<...>  — the source entry

        Additional complexity handled:
          <ety:...>  — nested deeper etymology (sets role of preceding entry
                       to "intermediary" if the nested entry becomes ultimate)
          :unc       — uncertainty flag
        """
        pos  = t["positional"]
        if not pos:
            return []

        target = pos[0]
        if target not in cls._AR_CODES:
            return []

        raw_steps = []
        current_relation = "derived"  # default

        # Relations signalled by :MARKER in positional args
        rel_map = {
            ":bor": "borrowed",
            ":inh": "inherited",
            ":der": "derived",
            ":cal": "calque",
        }

        for p in pos[1:]:
            p = p.strip()
            # Relation marker
            if p.startswith(":"):
                # Could be ":bor", ":inh", ":der" or ":unc"
                clean = p.split("<")[0].lower()
                if clean in rel_map:
                    current_relation = rel_map[clean]
                elif clean == ":unc":
                    pass   # uncertainty marker only, no source
                # Check for nested <ety:...> inside this marker
                # (used in {{etymon}} for complex chains)
                nested_m = cls._ETY_NESTED.search(p)
                if nested_m:
                    nested_str = nested_m.group(1)
                    # Parse nested as additional (deeper) source
                    for nested_part in re.split(r':(?=[a-z])', nested_str):
                        entry = cls._parse_ety_entry(nested_part)
                        if entry:
                            src_name = cls._resolve_source(entry["code"])
                            if src_name:
                                raw_steps.append({
                                    "src_name":  src_name,
                                    "src_code":  entry["code"],
                                    "form":      entry["form"],
                                    "translit":  entry["translit"],
                                    "gloss":     entry["gloss"],
                                    "relation":  current_relation,
                                    "uncertain": entry["uncertain"],
                                    "role":      "ultimate_source",
                                    "stratum":   SOURCE_TO_STRATUM.get(
                                                     src_name, Stratum.NATIVE),
                                    "raw":       p,
                                })
                continue

            # Source entry: LANG:FORM<params>
            entry = cls._parse_ety_entry(p)
            if entry:
                src_name = cls._resolve_source(entry["code"])
                if src_name:
                    raw_steps.append({
                        "src_name":  src_name,
                        "src_code":  entry["code"],
                        "form":      entry["form"],
                        "translit":  entry["translit"],
                        "gloss":     entry["gloss"],
                        "relation":  current_relation,
                        "uncertain": entry["uncertain"],
                        "role":      "ultimate_source",   # refined below
                        "stratum":   SOURCE_TO_STRATUM.get(src_name, Stratum.NATIVE),
                        "raw":       t["raw"][:80],
                    })

        # If multiple sources: first is ultimate, rest are parallel
        for i, s in enumerate(raw_steps):
            if i > 0 and s["role"] == "ultimate_source":
                s["role"] = "parallel_source"

        return raw_steps

    @classmethod
    def build_etym_chain(cls, etym_text: str) -> List["EtymChainStep"]:
        """
        Extract the complete etymology chain from the Etymology section text.

        Returns steps ordered from DEEPEST source (step=1) to DIRECT source
        (highest step number).  Role is assigned by analysing the surrounding
        text context of each template.

        Example output for إبريق:
          step=1  role=ultimate_source   Middle Persian  *ābrēk
          step=2  role=parallel_source   Parthian        *ābrēk
          step=3  role=intermediary      Classical Syriac ܐܒܪܝܩܐ
        """
        templates = cls.all_templates(etym_text)
        raw_steps: List[Dict] = []

        for t in templates:
            rel = TEMPLATE_RELATION.get(t["name"])
            pos = t["positional"]

            # ── {{ety}} / {{etymon}} — rich compact syntax ────────────────
            if t["name"] in ("ety", "etymon"):
                ety_steps = cls._parse_ety_template(t)
                for s in ety_steps:
                    raw_steps.append(s)
                continue

            # ── Etymology source templates: der / inh / bor / calque ───────
            if rel and len(pos) >= 2:
                target = pos[0]
                if target not in cls._AR_CODES:
                    continue
                src_code = pos[1]
                src_name = cls._resolve_source(src_code)
                if src_name is None:
                    continue

                form   = ""
                if len(pos) > 2 and pos[2] not in ("-", "+", ""):
                    form = pos[2]
                form  = form or t["named"].get("alt", "") or t["named"].get("tr", "")
                gloss  = t["named"].get("gloss", "") or t["named"].get("t", "")
                translit = t["named"].get("tr", "")
                uncertain = any(
                    v in pos or v in t["named"].values()
                    for v in cls._UNC_PARAMS
                )

                # Determine role from surrounding text (50-char window)
                context_before = etym_text[max(0, t["start"]-50): t["start"]]
                # Strip wikitext markup from context for cleaner matching
                ctx_clean = re.sub(r'\{\{[^}]*\}\}', "", context_before).strip()
                if re.search(r'\b(?:possibly\s+)?(?:via|through|by\s+way\s+of)\s*$',
                             ctx_clean, re.I):
                    role = "intermediary"
                elif re.search(r'\bor\s*$', ctx_clean, re.I):
                    role = "parallel_source"
                else:
                    role = "ultimate_source"

                raw_steps.append({
                    "src_name":   src_name,
                    "src_code":   src_code,
                    "form":       form,
                    "translit":   translit,
                    "gloss":      gloss,
                    "relation":   rel,
                    "uncertain":  uncertain,
                    "role":       role,
                    "stratum":    SOURCE_TO_STRATUM.get(src_name, Stratum.NATIVE),
                    "raw":        t["raw"],
                })

            # ── Cognate templates: cog ────────────────────────────────────
            elif t["name"] == "cog" and len(pos) >= 2:
                src_name = cls._resolve_source(pos[1])
                if src_name is None:
                    continue
                form   = pos[2] if len(pos) > 2 else ""
                gloss  = t["named"].get("t", "") or t["named"].get("gloss", "")
                raw_steps.append({
                    "src_name": src_name,
                    "src_code": pos[1],
                    "form":     form,
                    "translit": t["named"].get("tr", ""),
                    "gloss":    gloss,
                    "relation": "cognate",
                    "uncertain": False,
                    "role":     "cognate",
                    "stratum":  SOURCE_TO_STRATUM.get(src_name, Stratum.NATIVE),
                    "raw":      t["raw"],
                })

            # ── Mention / component: m, l ────────────────────────────────
            # Keep mentions of meaningful component/sibling languages.
            # Arabic varieties (ar, acw…) are excluded (not external sources).
            elif t["name"] in ("m", "l") and len(pos) >= 2:
                if pos[0] in cls._AR_CODES:
                    continue   # skip Arabic self-references
                comp_lang = cls._resolve_source(pos[0])
                if comp_lang is None:
                    continue
                form  = pos[1] if len(pos) > 1 else ""
                gloss = t["named"].get("t", "") or t["named"].get("gloss", "")
                if form or gloss:
                    raw_steps.append({
                        "src_name": comp_lang,
                        "src_code": pos[0],
                        "form":     form,
                        "translit": t["named"].get("tr", ""),
                        "gloss":    gloss,
                        "relation": "component",
                        "uncertain": False,
                        "role":     "component",
                        "stratum":  SOURCE_TO_STRATUM.get(comp_lang, Stratum.NATIVE),
                        "raw":      t["raw"],
                    })

        if not raw_steps:
            return []

        # ── Refine roles and assign step numbers ──────────────────────────
        # Separate source steps from cognates/components
        source_steps = [s for s in raw_steps
                        if s["role"] not in ("cognate", "component")]
        other_steps  = [s for s in raw_steps
                        if s["role"] in ("cognate", "component")]

        # Sort source steps by stratum depth: deepest (oldest) = step 1.
        # "from Aramaic, from Akkadian" → Akkadian is step 1, Aramaic is step 2.
        # Intermediaries are kept in textual order relative to their neighbours.
        # BUGFIX (v2.9): the previous mapping keyed depth=2 to the entire
        # "ancient_world" stratum with the comment "Akkadian = older". This
        # incorrectly elevated ALL ancient-world languages (Persian, Greek,
        # Latin, Sanskrit, Coptic — not just Akkadian) above classical
        # co-Semitic (Aramaic, Hebrew, Syriac, Ge'ez), contradicting the
        # documented stratum ordering (ancient_world = depth 4, after
        # classical_semitic = depth 3) and silently corrupting
        # axis2_stratum for any chain mixing a non-Akkadian ancient-world
        # source with a classical-Semitic source (via _select_ultimate,
        # which takes the first — i.e. "oldest" — record after this sort).
        # Akkadian's independently attested earlier documentary record is
        # now elevated individually, by source language, not by stratum.
        _SDEPTH = {
            "proto_semitic": 1, "inscriptional": 2,
            "classical_semitic": 3, "ancient_world": 4,
            "medieval": 5, "modern": 6, "native": 7,
        }

        def _step_depth(s: Dict) -> int:
            if s["src_name"] == "Akkadian":
                return 2
            return _SDEPTH.get(s["stratum"], 5)

        # Stable sort: ultimate_source steps sorted by depth (oldest first)
        # intermediaries and parallel_sources keep their relative position
        ultimate_steps = [s for s in source_steps
                          if s["role"] == "ultimate_source"]
        non_ultimate   = [s for s in source_steps
                          if s["role"] != "ultimate_source"]
        # Sort ultimate steps: smaller depth value = older = lower step number
        ultimate_steps.sort(key=_step_depth)
        source_steps = ultimate_steps + non_ultimate

        # Assign step numbers: 1 = deepest
        final_chain: List[EtymChainStep] = []
        step_num = 1

        for s in source_steps:
            final_chain.append(EtymChainStep(
                step            = step_num,
                role            = s["role"],
                source_lang     = s["src_name"],
                source_lang_ar  = LexicalEntry._source_ar(s["src_name"]),
                source_code     = s["src_code"],
                form            = s["form"],
                transliteration = s["translit"],
                gloss           = s["gloss"],
                relation        = s["relation"],
                uncertain       = s["uncertain"],
                stratum         = s["stratum"],
                raw_template    = s["raw"],
            ))
            step_num += 1

        # Append cognates and components at the end (no step number overlap)
        for s in other_steps:
            final_chain.append(EtymChainStep(
                step            = step_num,
                role            = s["role"],
                source_lang     = s["src_name"],
                source_lang_ar  = LexicalEntry._source_ar(s["src_name"]),
                source_code     = s["src_code"],
                form            = s["form"],
                transliteration = s["translit"],
                gloss           = s["gloss"],
                relation        = s["relation"],
                uncertain       = s["uncertain"],
                stratum         = s["stratum"],
                raw_template    = s["raw"],
            ))
            step_num += 1

        return final_chain

    @classmethod
    def extract_ultimate_records(cls, etym_text: str) -> List[UltimateEtymology]:
        """
        Backward-compatible: return list of UltimateEtymology objects.
        Derived from the full chain — selects the first ultimate_source step.
        """
        chain = cls.build_etym_chain(etym_text)
        records = []
        for step in chain:
            if step.role in ("ultimate_source", "parallel_source"):
                records.append(UltimateEtymology(
                    source_lang   = step.source_lang,
                    source_code   = step.source_code,
                    relation      = step.relation,
                    original_form = step.form,
                    gloss         = step.gloss,
                    stratum       = step.stratum,
                    evidence      = "template",
                    raw           = step.raw_template,
                ))
        return records

    @staticmethod
    def _resolve_source(code: str) -> Optional[str]:
        """Wiktionary lang code → canonical source name, or None if noise."""
        name = LANG_CODE_TO_NAME.get(code)
        if name is None:
            name = code if (code and code[0].isupper()) else None
        if name is None:
            return None
        return SOURCE_CANONICAL.get(name, name)


class ProximateParser:
    """
    Detect explicit proximate derivation in Etymology section text.

    Recognises patterns like:
      "{{ar-passive participle}} of the verb {{m|ar|رَزَقَ}}"
      "verbal noun of {{m|ar|كَتَبَ}}"
      "active participle of {{m|ar|دَرَسَ}}"
      "elative of {{m|ar|كَبِيرٌ}}"
    """

    # Match any proximate-derivation template
    _PROX_TMPL = re.compile(
        r"\{\{ar-(passive participle|active participle|verbal noun|"
        r"collective noun|singulative|elative|noun-pl)\}\}",
        re.I
    )
    # Match "of {{m|ar|WORD}}" or "of {{l|ar|WORD}}"
    _OF_PARENT = re.compile(
        r"(?:of|from)\s+(?:the\s+)?(?:verb|noun|adjective|form|word)?\s*"
        r"\{\{(?:m|l)\|ar\|([^\|}\n]+)",
        re.I
    )
    # Fallback: any {{m|ar|WORD}} in etym section
    _ANY_PARENT = re.compile(r"\{\{(?:m|l)\|ar\|([^\|}\n]+)")

    @classmethod
    def detect(cls, etym_text: str) -> Optional[ProximateEtymology]:
        """Return ProximateEtymology if proximate derivation is found."""
        # 1. Look for explicit proximate template
        pm = cls._PROX_TMPL.search(etym_text)
        if pm:
            relation_raw = pm.group(1).lower().replace(" ", "_")
            # Try to find the parent form
            parent = cls._find_parent(etym_text)
            if parent:
                return ProximateEtymology(
                    relation=f"{relation_raw}_of",
                    parent_title=parent,
                    linkage_method="text_explicit",
                )

        # 2. Look for "verbal noun / elative / etc." in plain text with parent
        plain_patterns = [
            r"(?:passive|active)\s+participle\s+of",
            r"verbal\s+noun\s+of",
            r"elative\s+of",
            r"collective\s+noun\s+of",
            r"plural\s+of",
            r"singulative\s+of",
        ]
        for pat in plain_patterns:
            if re.search(pat, etym_text, re.I):
                parent = cls._find_parent(etym_text)
                if parent:
                    rel = re.search(pat, etym_text, re.I).group(0)
                    return ProximateEtymology(
                        relation=rel.strip().lower().replace(" ", "_"),
                        parent_title=parent,
                        linkage_method="text_explicit",
                    )
        return None

    @classmethod
    def _find_parent(cls, text: str) -> str:
        """Extract the Arabic parent title from an etymology text."""
        # Prefer "of {{m|ar|WORD}}" pattern
        m = cls._OF_PARENT.search(text)
        if m:
            return m.group(1).strip()
        # Fallback: first {{m|ar|WORD}} in text
        m = cls._ANY_PARENT.search(text)
        if m:
            return m.group(1).strip()
        return ""


class AttestationParser:
    """
    Extract textual attestations from Wiktionary entry text.

    Recognises:
      {{RQ:Qur'an|56|17-18|passage=...|t=...}}   — Quranic quotation
      {{RQ:...|passage=...}}                       — any classical text
      {{Q|ar|...}}                                 — quotation template
      * {{R:ar:Cheung|pages=2-3}}                 — bibliography reference
    """

    # Match {{RQ:Source|args...}} — source name only; passage/t/translation
    # are extracted independently below (see BUGFIX note).
    _RQ_HEAD = re.compile(r'\{\{RQ:([^|}]+)', re.I)

    # Match Quran specifically: {{RQ:Qur'an|SURA|VERSE|...}}
    _QURAN_HEAD = re.compile(r"\{\{RQ:Qur.an\|(\d+)\|([\d–-]+)", re.I)

    # Match {{Q|ar|AUTHOR|WORK|...}}
    _Q_HEAD = re.compile(r'\{\{Q\|ar\|([^|}]*)\|([^|}]*)', re.I)

    # BUGFIX (v2.9): passage=/t=/translation= were previously captured as
    # sequential optional groups chained after an ambiguous "skip other
    # args" group: (?:\|[^}]*?)?(?:\|passage=...)?(?:\|t=...)?. Because all
    # three groups are optional, the lazy middle group would greedily
    # consume just the bare "|" immediately preceding "passage=" (matching
    # zero further characters), leaving no leading "|" for the passage=
    # group to match against — so passage_ar/form/translation were empty
    # in effectively 100% of real citations (verified: 13,581/13,581 in
    # the v2.8 output), even though the source arguments were present and
    # well-formed in the underlying wikitext. Extracting each named
    # argument independently, order-agnostic, avoids this failure mode.
    _ARG_PASSAGE     = re.compile(r'\|\s*passage\s*=\s*([^|}]*)', re.I)
    _ARG_T           = re.compile(r'\|\s*t\s*=\s*([^|}]*)', re.I)
    _ARG_TRANSLATION = re.compile(r'\|\s*translation\s*=\s*([^|}]*)', re.I)

    # Match references: * {{R:ar:NAME|...}}
    _REF = re.compile(r'\{\{R:ar:([^|}]+)(?:\|([^}]*))?\}\}')

    # Extract attested form from surrounding Arabic text (bold form in passage)
    _BOLD = re.compile(
        r"(?:'''|\*\*\*)([\u0600-\u06FF\u064B-\u065F\s]+)(?:'''|\*\*\*)"
    )

    @classmethod
    def _extract_passage_and_trans(cls, line: str):
        """Order-agnostic extraction of passage=/t=/translation= from a
        single citation line (see BUGFIX note on _ARG_PASSAGE)."""
        pm = cls._ARG_PASSAGE.search(line)
        tm = cls._ARG_T.search(line) or cls._ARG_TRANSLATION.search(line)
        passage = (pm.group(1).strip() if pm else "")
        trans   = (tm.group(1).strip() if tm else "")
        trans   = re.sub(r"'''|''|\[\[|\]\]", "", trans).strip()
        return passage, trans

    @classmethod
    def extract(cls, wikitext: str) -> List["Attestation"]:
        """Return list of Attestation objects from the full entry wikitext.

        Processed line-by-line: Wiktionary convention places one quotation
        template per line (typically prefixed '#*'), which lets passage=/
        t=/translation= be extracted independently of argument order
        without needing to locate the template's true closing '}}' in the
        presence of nested templates (e.g. {{w|...}} inside footer=).
        """
        attestations = []

        for line in wikitext.split("\n"):
            # ── Quranic attestations ────────────────────────────────────
            qm = cls._QURAN_HEAD.search(line)
            if qm:
                sura, verse = qm.group(1), qm.group(2)
                passage, trans = cls._extract_passage_and_trans(line)
                bold_matches = cls._BOLD.findall(passage)
                form = bold_matches[0].strip() if bold_matches else ""
                passage_clean = re.sub(r"'''|''|\[\[|\]\]", "", passage).strip()
                attestations.append(Attestation(
                    source      = f"Quran {sura}:{verse}",
                    form        = form,
                    passage_ar  = passage_clean,
                    translation = trans,
                    reference   = f"{{{{RQ:Qur'an|{sura}|{verse}}}}}",
                ))
                continue  # a Quran line is not also processed as general RQ

            # ── General {{RQ:...}} quotations ───────────────────────────
            rm = cls._RQ_HEAD.search(line)
            if rm:
                src_name = rm.group(1).strip()
                if "qur" in src_name.lower():
                    continue  # already handled above; head regex missed it
                passage, trans = cls._extract_passage_and_trans(line)
                bold_matches = cls._BOLD.findall(passage)
                form = bold_matches[0].strip() if bold_matches else ""
                passage_clean = re.sub(r"'''|''|\[\[|\]\]", "", passage).strip()
                if passage_clean or trans:
                    attestations.append(Attestation(
                        source      = src_name,
                        form        = form,
                        passage_ar  = passage_clean,
                        translation = trans,
                        reference   = line.strip()[:80],
                    ))
                continue

            # ── {{Q|ar|...}} quotations ──────────────────────────────────
            qqm = cls._Q_HEAD.search(line)
            if qqm:
                passage, trans = cls._extract_passage_and_trans(line)
                bold_matches = cls._BOLD.findall(passage)
                form = bold_matches[0].strip() if bold_matches else ""
                passage_clean = re.sub(r"'''|''|\[\[|\]\]", "", passage).strip()
                if passage_clean or trans:
                    attestations.append(Attestation(
                        source      = f"{qqm.group(1).strip()} — {qqm.group(2).strip()}",
                        form        = form,
                        passage_ar  = passage_clean,
                        translation = trans,
                        reference   = line.strip()[:80],
                    ))

        # ── Bibliography references {{R:ar:...}} ─────────────────────────
        for m in cls._REF.finditer(wikitext):
            ref_name = m.group(1).strip()
            ref_args = (m.group(2) or "").strip()
            attestations.append(Attestation(
                source    = f"R:ar:{ref_name}",
                reference = f"{{{{R:ar:{ref_name}|{ref_args}}}}}",
            ))

        return attestations


class ReferenceParser:
    """
    Extract scholarly references, sibling-language forms, and descendants.

    Scholarly references  (===References=== section)
    ─────────────────────────────────────────────────
    {{R:ar:Fraenkel|page=62}}        → BibReference(ref_id="ar:Fraenkel", pages="62")
    {{R:akk:Zimmern|page=36}}        → BibReference(ref_id="akk:Zimmern", pages="36")
    {{R:Kaufman-Infl.|pages=63–64}}  → BibReference(ref_id="Kaufman-Infl.", pages="63–64")

    Sibling-language forms (===Etymology=== section)
    ─────────────────────────────────────────────────
    {{m|syc|ܟܠܺܝܠܳܐ|tr=klīlā|t=wreath}}  → sibling form in Classical Syriac
    {{m|myz|ࡊࡋࡉࡋࡀ}}                   → sibling form in Mandaic
    {{m|hbo|יִשְׂרָאֵל}}                 → sibling form in Biblical Hebrew

    Descendants (===Descendants=== section)
    ────────────────────────────────────────
    {{desc|mt|klin}}                 → Maltese borrowed from Arabic
    {{desc|fa|اکلیل|tr=eklil|bor=1}} → Persian borrowed from Arabic
    """

    # Match {{R:PREFIX:ID|pages=X}} or {{R:ID|pages=X}}
    _REF = re.compile(
        r'\{\{R:([^|}]+?)(?:\|([^}]*))?\}\}',
        re.I
    )
    # Match {{desc|LANG|FORM|...}}
    _DESC = re.compile(
        r'\{\{(?:desc|desctree)\|([a-z][a-z0-9-]*)\|([^|}]*)(?:\|([^}]*))?\}\}',
        re.I
    )
    # Languages we treat as "sibling" (related languages, not Arabic varieties)
    _SIBLING_LANGS = {
        "syc", "arc", "hbo", "he", "myz", "sam", "tmr",  # Semitic
        "akk", "gez", "syr", "ug", "phn",                 # more Semitic
        "grc", "la", "cop",                               # classical world
    }

    @classmethod
    def extract_references(cls, wikitext: str) -> List["BibReference"]:
        """Extract {{R:...}} templates from the full entry text."""
        import html as _html
        text = _html.unescape(wikitext)
        refs = []
        for m in cls._REF.finditer(text):
            ref_id   = m.group(1).strip()
            params   = m.group(2) or ""
            # Parse named params from the params string
            pages = ""
            note  = ""
            for part in params.split("|"):
                part = part.strip()
                if part.startswith("page=") or part.startswith("pages="):
                    pages = part.split("=", 1)[1]
                elif "=" not in part and part:
                    note = part
            refs.append(BibReference(
                ref_id = ref_id,
                pages  = pages,
                note   = note,
                raw    = m.group(0)[:80],
            ))
        return refs

    @classmethod
    def extract_sibling_forms(cls, etym_text: str,
                               resolve_fn) -> List[Dict]:
        """
        Extract {{m|LANG|FORM|tr=X|t=Y}} templates for sibling languages
        in the Etymology section.  These are parallel forms that illuminate
        the word's history without being the direct source.

        resolve_fn: TemplateParser._resolve_source
        """
        import html as _html
        text = _html.unescape(etym_text)
        forms = []
        # Match {{m|LANG|FORM|params}}
        _M = re.compile(r'\{\{(?:m|l)\|([a-z][a-z0-9-]*)\|([^|}]*)(?:\|([^}]*))?\}\}')
        for m in _M.finditer(text):
            lang_code = m.group(1).strip()
            if lang_code not in cls._SIBLING_LANGS:
                continue
            form   = m.group(2).strip()
            params = m.group(3) or ""
            named  = {}
            for p in params.split("|"):
                p = p.strip()
                if "=" in p:
                    k, v = p.split("=", 1)
                    named[k.strip()] = v.strip()
            lang_name = resolve_fn(lang_code) or lang_code
            forms.append({
                "language":       lang_name,
                "language_code":  lang_code,
                "form":           form,
                "transliteration":named.get("tr", ""),
                "gloss":          named.get("t", "") or named.get("gloss", ""),
            })
        return forms

    @classmethod
    def extract_descendants(cls, wikitext: str, resolve_fn) -> List[Dict]:
        """
        Extract {{desc|LANG|FORM|...}} from ===Descendants=== section.
        Returns list of languages that borrowed the Arabic word.
        """
        import html as _html
        text = _html.unescape(wikitext)
        # Find descendants section
        desc_section = re.search(
            r'===+\s*Descendants\s*===+(.*?)(?:===+|$)', text, re.S
        )
        if not desc_section:
            return []
        section = desc_section.group(1)
        results = []
        for m in cls._DESC.finditer(section):
            lang_code  = m.group(1).strip()
            form       = m.group(2).strip()
            params_str = m.group(3) or ""
            named      = {}
            for p in params_str.split("|"):
                p = p.strip()
                if "=" in p:
                    k, v = p.split("=", 1)
                    named[k.strip()] = v.strip()
            lang_name = resolve_fn(lang_code) or lang_code
            borrowed  = "bor" in named or "bor=1" in params_str
            results.append({
                "language":      lang_name,
                "language_code": lang_code,
                "form":          form,
                "transliteration": named.get("tr", ""),
                "borrowed":      borrowed,
            })
        return results


class CategorySignalParser:
    """
    Extract etymology and morphological signals from Wiktionary categories.
    """

    # "Arabic terms borrowed/inherited/derived from X"
    _ETYM_CAT = re.compile(
        r"^Arabic\s+terms\s+(borrowed|inherited|derived)\s+from\s+(.+)$", re.I)

    # "Arabic terms belonging to the root ر ز ق"
    _ROOT_CAT = re.compile(
        r"^Arabic\s+terms\s+belonging\s+to\s+the\s+root\s+([\u0600-\u06FF\s]+)$",
        re.I
    )

    # POS categories
    _POS_CAT = re.compile(
        r"^Arabic\s+(nouns|verbs|adjectives|adverbs|pronouns|particles|"
        r"interjections|numerals|proper\s+nouns|suffixes|prefixes|"
        r"phrases|proverbs|participles|passive\s+participles|"
        r"active\s+participles|verbal\s+nouns|given\s+names)$",
        re.I
    )

    # Dialect categories
    _DIALECT_CAT = re.compile(
        r"^(Egyptian|Levantine|Iraqi|Gulf|Moroccan|Tunisian|Algerian|"
        r"Yemeni|Hijazi|South Levantine|North Levantine)\s+Arabic",
        re.I
    )

    @classmethod
    def parse(cls, categories: List[str]) -> Dict:
        result = {
            "etym_records": [],
            "root": "",
            "pos_tags": [],
            "dialect_tags": [],
        }
        for cat in categories:
            m = cls._ETYM_CAT.match(cat)
            if m:
                rel     = m.group(1).lower()
                src_raw = m.group(2).strip()
                src     = SOURCE_CANONICAL.get(src_raw, src_raw)
                if src is not None:
                    result["etym_records"].append(UltimateEtymology(
                        source_lang=src,
                        source_code="",
                        relation=rel,
                        stratum=SOURCE_TO_STRATUM.get(src, Stratum.NATIVE),
                        evidence="category",
                        raw=cat,
                    ))
                continue

            m = cls._ROOT_CAT.match(cat)
            if m:
                result["root"] = m.group(1).strip()
                continue

            m = cls._POS_CAT.match(cat)
            if m:
                result["pos_tags"].append(m.group(1).lower())
                continue

            m = cls._DIALECT_CAT.match(cat)
            if m:
                result["dialect_tags"].append(m.group(1).lower())

        return result


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 4 — ETYMOLOGY SECTION EXTRACTOR
# ══════════════════════════════════════════════════════════════════════════════

class EtymSectionExtractor:
    """
    Isolate the Arabic Etymology section(s) from a Wiktionary page.
    A page may have one section (=== Etymology ===) or multiple numbered
    blocks (=== Etymology 1 ===, === Etymology 2 ===, …).
    """

    _AR_L2      = re.compile(r"^==\s*Arabic\s*==", re.M)
    _NEXT_L2    = re.compile(r"^==\s*[^=]", re.M)
    _ETYM_HDR   = re.compile(r"^={2,4}\s*Etymology(?:\s+\d+)?\s*={2,4}", re.M)
    _NEXT_HDR   = re.compile(r"^={2,4}\s*\S", re.M)

    @classmethod
    def extract(cls, wikitext: str) -> List[str]:
        # Unescape HTML entities from the XML serialiser so that
        # <tr:...> inline params in {{ety}} templates are visible to parsers
        import html as _html
        wikitext = _html.unescape(wikitext)
        m_ar = cls._AR_L2.search(wikitext)
        if not m_ar:
            return []
        ar_start = m_ar.end()
        m_end = cls._NEXT_L2.search(wikitext, ar_start)
        ar_text = wikitext[ar_start: m_end.start() if m_end else len(wikitext)]

        blocks = []
        for em in cls._ETYM_HDR.finditer(ar_text):
            body_start = em.end()
            mn = cls._NEXT_HDR.search(ar_text, body_start)
            body_end = mn.start() if mn else len(ar_text)
            blocks.append(ar_text[body_start:body_end].strip())
        return blocks


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 5 — XML STREAM READER
# ══════════════════════════════════════════════════════════════════════════════

class XMLStreamReader:
    """
    Stream-parse arabic_pure.xml.gz page by page without loading into RAM.
    Only yields pages tagged as Arabic lemmas.
    """

    _LEMMA_CAT = "Arabic lemmas"

    # Arabic Unicode block: U+0600–U+06FF (core Arabic letters)
    # Exclude: purely Latin, Hebrew, punctuation, symbols, digits-only,
    #          multi-word entries (title with space > 1 token = compound)
    _ARABIC_FIRST = re.compile(r"^[؀-ۿ]")
    _NON_ARABIC   = re.compile(r"^[A-Za-z0-9֐-׿ -鿿◌]")

    @staticmethod
    def _is_valid_arabic_lemma(title: str) -> bool:
        """
        Return True only if the title is a genuine Arabic lexical unit:
          1. First character is in the Arabic Unicode block (U+0600–U+06FF)
          2. Not purely symbols, digits, punctuation, or diacritics alone
          3. At most two orthographic words (space-separated tokens)
             — excludes long phrases that are not dictionary headwords
        """
        t = title.strip()
        if not t:
            return False
        # Must start with an Arabic letter
        if not XMLStreamReader._ARABIC_FIRST.match(t):
            return False
        # Reject if it contains Latin letters (mixed-script titles)
        if re.search(r"[A-Za-z]", t):
            return False
        # Reject purely numeric or punctuation
        if not re.search(r"[؀-ۿ]", t):
            return False
        # Reject titles that are only diacritics / combining marks
        stripped = re.sub(r"[؀-؅ؐ-ًؚ-ٰٟ]", "", t)
        if not stripped.strip():
            return False
        return True

    @staticmethod
    def _entry_type(title: str) -> str:
        """
        Classify an Arabic lemma title:
          "single"   — one orthographic word  (رزق، هارون، موسيقى)
          "compound" — two or more tokens     (يوم الاثنين، أبو الهول)
        """
        return "single" if len(title.strip().split()) == 1 else "compound"

    def __init__(self, path: Path):
        self.path = path

    def __iter__(self):
        open_fn = gzip.open if self.path.suffix == ".gz" else open
        with open_fn(self.path, "rt", encoding="utf-8", errors="replace") as f:
            pid = title = None
            cats: List[str] = []
            text_lines: List[str] = []
            in_text = False

            for raw in f:
                line = raw.strip()

                if "<page>" in line:
                    pid = title = None
                    cats = []
                    text_lines = []
                    in_text = False

                elif line.startswith("<id>") and pid is None:
                    m = re.search(r"<id>(\d+)</id>", line)
                    if m:
                        pid = int(m.group(1))

                elif "<title>" in line:
                    m = re.search(r"<title>(.*?)</title>", line)
                    if m:
                        title = m.group(1)

                elif "<category>" in line:
                    m = re.search(r"<category>(.*?)</category>", line)
                    if m:
                        cats.append(m.group(1))

                elif '<text xml:space="preserve">' in line:
                    in_text = True
                    after = line.split('<text xml:space="preserve">', 1)[1]
                    if "</text>" in after:
                        text_lines.append(after.split("</text>")[0])
                        in_text = False
                    else:
                        text_lines.append(after)

                elif in_text:
                    if "</text>" in line:
                        text_lines.append(line.split("</text>")[0])
                        in_text = False
                    else:
                        text_lines.append(raw.rstrip("\n"))

                elif "</page>" in line:
                    if title and pid and self._LEMMA_CAT in cats:
                        if self._is_valid_arabic_lemma(title):
                            yield {
                                "page_id":     pid,
                                "title":       title,
                                "categories":  cats,
                                "text":        "\n".join(text_lines),
                                "is_arabic_script": True,
                                "entry_type":  self._entry_type(title),
                            }
                        else:
                            # Non-Arabic script: still yield for appendix
                            yield {
                                "page_id":     pid,
                                "title":       title,
                                "categories":  cats,
                                "text":        "\n".join(text_lines),
                                "is_arabic_script": False,
                                "entry_type":  "non_arabic_script",
                            }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 6 — ENTRY BUILDER
# ══════════════════════════════════════════════════════════════════════════════

class EntryBuilder:
    """
    Build a LexicalEntry from raw page data.

    Evidence priority:
      1. Template-based ultimate etymology  (★★★ / ★★★★)
      2. Category-based ultimate etymology  (★★)
      3. Proximate linkage (text-explicit)  (★★)
      4. No documentary evidence → native_arabic (★)
    """

    @staticmethod
    def build(page: Dict) -> LexicalEntry:
        title            = page["title"]
        page_id          = page["page_id"]
        categories       = page["categories"]
        wikitext         = page["text"]
        is_arabic_script = page.get("is_arabic_script", True)
        entry_type_raw   = page.get("entry_type", "single")

        # ── Category signals ──────────────────────────────────────────────
        cat = CategorySignalParser.parse(categories)

        # Deduplicate dialect and POS tags (same dialect may appear many times
        # because multiple lect-specific subcategories map to the same name)
        unique_dialects = sorted(set(cat["dialect_tags"]))
        unique_pos      = sorted(set(cat["pos_tags"]))

        entry = LexicalEntry(
            title=title,
            page_id=page_id,
            root=cat["root"],
            pos_tags=unique_pos,
            dialect_tags=unique_dialects,
            categories=categories,
            is_arabic_script=is_arabic_script,
            entry_type=entry_type_raw,
            axis3_spatial=(
                "dialectal" if unique_dialects else "shared_arabic"
            ),
        )

        # ── Etymology section text ────────────────────────────────────────
        etym_blocks = EtymSectionExtractor.extract(wikitext)
        full_etym   = "\n".join(etym_blocks)
        # Fallback: if no dedicated Etymology section is found, scan the
        # full Arabic section — many entries inline their derivation notes
        # in POS sections (e.g. "{{ar-passive participle}} of ...").
        if not full_etym.strip():
            ar_match = re.search(r"==\s*Arabic\s*==(.+?)(?:^==\s*[^=]|\Z)",
                                  wikitext, re.M | re.S)
            if ar_match:
                full_etym = ar_match.group(1)
        entry.raw_etym_text = full_etym

        # ── Layer A1: full etymology chain from templates ────────────────────
        # Build chain from ALL Etymology blocks (some entries have 1, 2, or 3)
        # Merge chains; deduplicate by (source_lang, form) to avoid repeats
        etym_chain: List[EtymChainStep] = []
        seen_steps: set = set()
        for block in etym_blocks:
            for step in TemplateParser.build_etym_chain(block):
                key = (step.source_lang, step.form, step.relation)
                if key not in seen_steps:
                    seen_steps.add(key)
                    # Renumber steps after merge
                    step.step = len(etym_chain) + 1
                    etym_chain.append(step)

        # Backward-compat: extract ultimate records from full combined text
        tmpl_records = TemplateParser.extract_ultimate_records(full_etym) if full_etym else []

        # ── Layer A2: category-based ultimate etymology ─────────────────────
        cat_records = cat["etym_records"]

        # Select best ultimate etymology record (backward-compat)
        ultimate = EntryBuilder._select_ultimate(tmpl_records, cat_records)

        # ── Proximate derivation detection ────────────────────────────────
        proximate = ProximateParser.detect(full_etym) if full_etym else None

        # ── Attestations ──────────────────────────────────────────────────
        attestations = AttestationParser.extract(wikitext)

        # ── Scholarly references ──────────────────────────────────────────
        references = ReferenceParser.extract_references(wikitext)

        # ── Sibling forms (parallel attestations in related languages) ────
        sibling_forms = ReferenceParser.extract_sibling_forms(
            full_etym, TemplateParser._resolve_source
        ) if full_etym else []

        # ── Descendants ───────────────────────────────────────────────────
        descendants = ReferenceParser.extract_descendants(
            wikitext, TemplateParser._resolve_source
        )

        # ── Populate entry ────────────────────────────────────────────────
        entry.ultimate      = ultimate
        entry.proximate     = proximate
        entry.etym_chain    = etym_chain
        entry.attestations  = attestations
        entry.references    = references
        entry.sibling_forms = sibling_forms
        entry.descendants   = descendants

        EntryBuilder._classify(entry,
                               has_template=bool(tmpl_records),
                               has_category=bool(cat_records))
        entry.named_entity_type = EntryBuilder._detect_named_entity(
            pos_tags=unique_pos,
            categories=categories,
            wikitext=wikitext,
        )
        return entry

    @staticmethod
    def _detect_named_entity(
        pos_tags: List[str],
        categories: List[str],
        wikitext:   str,
    ) -> Optional[str]:
        """
        Classify the named-entity type of a proper noun entry.

        Returns one of:
          "person"        — human name (prophet, historical figure, given name)
          "place"         — toponym (city, country, region, river)
          "divine"        — divine / religious name (Allah, Quran titles)
          "other_proper"  — proper noun not fitting other categories
          None            — not a proper noun

        Evidence sources (in priority order):
          1. Wiktionary category signals (most reliable)
          2. POS tag "proper nouns"
          3. Wikitext template signals ({{given name}}, {{place}}, etc.)
        """
        if "proper nouns" not in pos_tags:
            return None

        cats_lc = " ".join(c.lower() for c in categories)
        text_lc = wikitext[:2000].lower()   # first 2000 chars is enough

        # ── Divine / Islamic ──────────────────────────────────────────────
        if any(s in cats_lc for s in [
            "ar:allah", "names of god", "islamic terminology",
            "names of the quran",
        ]):
            return "divine"

        # ── Person names ─────────────────────────────────────────────────
        person_signals = [
            "given names", "male given names", "female given names",
            "islamic prophets", "arabic male given names",
            "arabic female given names", "arabic given names",
            "arabic surnames",
        ]
        if any(s in cats_lc for s in person_signals):
            return "person"
        if "{{given name" in wikitext or "{{surname" in wikitext:
            return "person"

        # ── Place names ───────────────────────────────────────────────────
        place_signals = [
            "countries", "cities", "places", "governorates",
            "regions", "rivers", "mountains", "islands", "capitals",
            "ar:places", "ar:countries", "ar:cities",
        ]
        if any(s in cats_lc for s in place_signals):
            return "place"
        if "{{place|ar|" in wikitext:
            return "place"

        # ── Fallback: other proper noun ───────────────────────────────────
        return "other_proper"

    @staticmethod
    def _select_ultimate(
        tmpl: List[UltimateEtymology],
        cat:  List[UltimateEtymology],
    ) -> Optional[UltimateEtymology]:
        """
        Choose the single most informative ultimate etymology record.
        Prefer template (richer data) over category; prefer
        non-cognate relations over cognate mentions.
        """
        for pool in (tmpl, cat):
            # Skip pure cognate mentions — prefer actual source relations
            sourced = [r for r in pool
                       if r.relation in ("derived", "inherited", "borrowed",
                                         "calque", "doublet",
                                         "phono_semantic_matching")]
            if sourced:
                return sourced[0]
            if pool:
                return pool[0]
        return None

    @staticmethod
    def _classify(entry: LexicalEntry,
                  has_template: bool,
                  has_category: bool) -> None:
        """Set axis1, axis2, reliability from the available evidence."""

        if entry.ultimate is None:
            # No external etymology documented
            if entry.proximate:
                # Internally derived — no external source identified at this stage
                entry.axis1_derivation = "internally_derived"
                entry.axis2_stratum    = Stratum.NATIVE
                entry.reliability      = 2
            else:
                entry.axis1_derivation = "native_arabic"
                entry.axis2_stratum    = Stratum.NATIVE
                entry.reliability      = 1
            return

        u = entry.ultimate
        # Map Wiktionary relation → Axis 1
        if u.relation in ("borrowed", "calque", "phono_semantic_matching"):
            entry.axis1_derivation = "loanword"
        elif u.relation in ("inherited",):
            entry.axis1_derivation = "inherited_cognate"
        elif u.relation in ("derived", "doublet"):
            entry.axis1_derivation = "internally_derived"
        else:
            entry.axis1_derivation = "native_arabic"

        entry.axis2_stratum = u.stratum

        # Reliability
        if has_template and has_category:
            entry.reliability = 4
        elif has_template:
            entry.reliability = 3
        elif has_category:
            entry.reliability = 2
        else:
            entry.reliability = 1


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 7 — ROOT INDEX & PROXIMATE LINKER
# ══════════════════════════════════════════════════════════════════════════════

class RootIndex:
    """
    Phase-2 engine: link undocumented lemmas to documented ones
    via shared Semitic roots (Layer C — weakest inference).

    CRITICAL DESIGN: axis1 reflects what THIS entry IS, not what the donor is.
    ─────────────────────────────────────────────────────────────────────────
    Example:  مرزوق (passive participle) ← root ر ز ق ← رزق (loanword from Persian)
      • axis2 (ultimate stratum) = ancient_world  [copied from رزق — correct]
      • axis1 (proximate)        = internally_derived  [مرزوق is Arabic-formed]
      ✗ WRONG: axis1 = "loanword"  (مرزوق is NOT a loanword)
      ✓ RIGHT: axis1 = "internally_derived"

    Guard: only link to entries with reliability ≥ 2 (direct evidence).
    Do NOT propagate from root_index entries (reliability=1) — that
    creates uncontrolled speculation chains.
    """

    def __init__(self, all_entries: List[LexicalEntry]):
        # root → best documented entry (direct evidence only: reliability ≥ 2)
        self._index: Dict[str, LexicalEntry] = {}
        for e in all_entries:
            if e.root and e.ultimate is not None and e.reliability >= 2:
                prev = self._index.get(e.root)
                if prev is None or e.reliability > prev.reliability:
                    self._index[e.root] = e

    def link(self, entry: LexicalEntry) -> bool:
        """
        Attempt root-index linkage for an undocumented lemma.
        Returns True if linkage was applied.
        """
        if entry.ultimate is not None:
            return False   # already documented
        if not entry.root or entry.root not in self._index:
            return False

        donor = self._index[entry.root]
        if donor.title == entry.title:
            return False   # do not link to self

        u = donor.ultimate
        entry.ultimate = UltimateEtymology(
            source_lang=u.source_lang,
            source_code=u.source_code,
            relation=u.relation,
            original_form=u.original_form,
            gloss=u.gloss,
            stratum=u.stratum,
            evidence="root_index",
            raw=f"root-inherited from '{donor.title}' (root {entry.root})",
        )
        entry.proximate = ProximateEtymology(
            relation="root_sibling_of",
            parent_title=donor.title,
            parent_root=donor.root,
            linkage_method="root_index",
        )
        # axis1: this entry is internally derived IN ARABIC regardless of
        # whether the root's ultimate source is borrowed or inherited.
        entry.axis1_derivation = "internally_derived"
        # axis2: ultimate stratum from the root's documented origin
        entry.axis2_stratum    = donor.axis2_stratum
        entry.reliability      = 1
        # BUGFIX (v2.9): mark explicitly as a presumed/inferential assignment,
        # independent of axis1_derivation — see field definition above.
        entry.is_presumed      = True
        return True


class ProximateLinkageResolver:
    """
    Phase-2 engine: resolve proximate parent references to full etymology.

    For lemmas where Layer B identified a parent (e.g. "passive participle
    of رَزَقَ"), this engine looks up that parent in the lemma index and
    copies its ultimate etymology, preserving the proximate relation label.

    KEY CHALLENGE — Diacritic mismatch:
    ─────────────────────────────────────
    ProximateParser extracts the parent title from Etymology section text,
    which may carry full diacritics: "رَزَقَ".  The actual page title in
    the index is often unvocalised: "رزق".

    Solution: build TWO lookup tables —
      _by_title_exact  : exact Unicode match (fastest)
      _by_title_bare   : stripped of all Arabic diacritics (fallback)

    Also build _by_root: root → documented entry, as a last-resort
    when the parent title cannot be found but we know both entries share
    the same root.
    """

    @staticmethod
    def _strip(text: str) -> str:
        """Remove Arabic diacritics (harakat + shadda + sukun + tatweel)."""
        return "".join(
            c for c in unicodedata.normalize("NFD", text)
            if unicodedata.category(c) != "Mn"
        ).replace("\u0640", "")   # remove tatweel ـ

    def __init__(self, all_entries: List[LexicalEntry]):
        documented = [e for e in all_entries if e.ultimate is not None]
        # exact title → entry
        self._by_title_exact: Dict[str, LexicalEntry] = {
            e.title: e for e in documented
        }
        # bare (diacritic-stripped) title → entry
        self._by_title_bare: Dict[str, LexicalEntry] = {}
        for e in documented:
            bare = self._strip(e.title)
            if bare not in self._by_title_bare or                e.reliability > self._by_title_bare[bare].reliability:
                self._by_title_bare[bare] = e
        # root → best documented entry (fallback)
        self._by_root: Dict[str, LexicalEntry] = {}
        for e in documented:
            if e.root:
                prev = self._by_root.get(e.root)
                if prev is None or e.reliability > prev.reliability:
                    self._by_root[e.root] = e

    def _find_parent(self, parent_title: str,
                     entry_root: str) -> Optional[LexicalEntry]:
        """Look up parent using exact → bare → root fallback chain."""
        # 1. Exact match
        p = self._by_title_exact.get(parent_title)
        if p:
            return p
        # 2. Bare (diacritic-stripped) match
        bare = self._strip(parent_title)
        p = self._by_title_bare.get(bare)
        if p:
            return p
        # 3. Root fallback (weakest)
        if entry_root:
            return self._by_root.get(entry_root)
        return None

    def resolve(self, entry: LexicalEntry) -> bool:
        """
        If this entry has a proximate link to a parent, and that parent
        has a documented ultimate etymology, copy it.
        Returns True if resolution was applied.
        """
        if entry.ultimate is not None:
            return False
        if entry.proximate is None or not entry.proximate.parent_title:
            return False

        parent = self._find_parent(entry.proximate.parent_title, entry.root)
        if parent is None or parent.ultimate is None:
            return False
        if parent.title == entry.title:
            return False   # do not resolve to self

        pu = parent.ultimate
        entry.ultimate = UltimateEtymology(
            source_lang=pu.source_lang,
            source_code=pu.source_code,
            relation=pu.relation,
            original_form=pu.original_form,
            gloss=pu.gloss,
            stratum=pu.stratum,
            evidence="proximate_resolved",
            raw=f"resolved via proximate parent '{parent.title}'",
        )
        entry.axis1_derivation = "internally_derived"
        entry.axis2_stratum    = pu.stratum
        entry.reliability      = min(2, parent.reliability)
        return True


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 8 — STATISTICS ENGINE
# ══════════════════════════════════════════════════════════════════════════════

class StatisticsEngine:
    """Compute corpus-level statistics suitable for academic publication."""

    # Arabic labels for strata (used in statistics output)
    _STRATUM_AR = {
        "proto_semitic":     "ساميات أمّ",
        "inscriptional":     "نقوش عربية قديمة",
        "classical_semitic": "ساميات شقيقة كلاسيكية",
        "ancient_world":     "دخيل عالم قديم",
        "medieval":          "دخيل وسيط",
        "modern":            "دخيل حديث",
        "native":            "عربي الأصل",
    }

    def compute(self, entries: List[LexicalEntry]) -> Dict:
        total = len(entries)
        if total == 0:
            return {}

        documented = [e for e in entries if e.ultimate is not None]
        native     = [e for e in entries if e.ultimate is None]

        # Stratum distribution
        stratum_dist = Counter(e.axis2_stratum for e in entries)
        # Derivation type
        deriv_dist = Counter(e.axis1_derivation for e in entries)

        # Source language — direct evidence ONLY (A1 + A2, no root_index)
        direct_doc = [e for e in documented
                      if e.ultimate.evidence in ("template", "category",
                                                  "proximate_resolved")]
        source_dist = Counter(e.ultimate.source_lang for e in direct_doc)

        # Evidence type distribution
        evidence_dist = Counter(e.ultimate.evidence for e in documented)

        # Reliability
        rel_dist = Counter(e.reliability for e in entries)

        # Proximate relations
        prox_dist = Counter(
            e.proximate.relation for e in entries if e.proximate
        )

        # Per-stratum with pct of TOTAL and pct of DOCUMENTED
        total_doc = len(documented)

        def pct(n, base=None):
            base = base or total
            return round(n / max(1, base) * 100, 2)

        # Stratum breakdown: both absolute and relative
        stratum_breakdown = {}
        stratum_order = [
            "proto_semitic", "inscriptional", "classical_semitic",
            "ancient_world", "medieval", "modern", "native",
        ]
        for s in stratum_order:
            n = stratum_dist.get(s, 0)
            stratum_breakdown[s] = {
                "label_ar":        self._STRATUM_AR.get(s, s),
                "label_en":        STRATUM_LABEL.get(s, s),
                "count":           n,
                "pct_of_total":    pct(n, total),
                "pct_of_documented": pct(n, total_doc) if s != "native" else None,
            }

        # Source language table (direct evidence, top 30)
        source_table = []
        for src, cnt in source_dist.most_common(30):
            src_stratum = SOURCE_TO_STRATUM.get(src, "native")
            source_table.append({
                "source_language":    src,
                "source_language_ar": LexicalEntry._source_ar(src),
                "stratum":            src_stratum,
                "stratum_ar":         self._STRATUM_AR.get(src_stratum, src_stratum),
                "count":              cnt,
                "pct_of_total":       pct(cnt, total),
                "pct_of_documented":  pct(cnt, total_doc),
            })

        return {
            "corpus_overview": {
                "total_lemmas":                total,
                "with_documented_etymology":   len(documented),
                "with_documented_pct":         pct(len(documented)),
                "native_arabic_default":       len(native),
                "native_arabic_pct":           pct(len(native)),
                "direct_evidence_count":       len(direct_doc),
                "direct_evidence_pct":         pct(len(direct_doc)),
                "note": (
                    "'documented' includes all four layers. "
                    "'direct_evidence' = layers A1+A2+B only (no root-index)."
                ),
            },
            "evidence_layers": {
                "Layer_A1_template": {
                    "count": evidence_dist.get("template", 0),
                    "pct":   pct(evidence_dist.get("template", 0)),
                    "description": "Etymology section templates {{der}}, {{inh}}, {{bor}}",
                },
                "Layer_A2_category": {
                    "count": evidence_dist.get("category", 0),
                    "pct":   pct(evidence_dist.get("category", 0)),
                    "description": "Wiktionary category labels",
                },
                "Layer_B_proximate": {
                    "count": evidence_dist.get("proximate_resolved", 0),
                    "pct":   pct(evidence_dist.get("proximate_resolved", 0)),
                    "description": "Proximate derivation resolved to parent etymology",
                },
                "Layer_C_root_index": {
                    "count": evidence_dist.get("root_index", 0),
                    "pct":   pct(evidence_dist.get("root_index", 0)),
                    "description": "Root-index linkage (indirect inference)",
                },
            },
            "derivation_types": {
                k: {
                    "count": v,
                    "pct_of_total": pct(v),
                    "label_ar": LexicalEntry._AXIS1_LABEL.get(k, k),
                }
                for k, v in deriv_dist.most_common()
            },
            "temporal_stratum_distribution": stratum_breakdown,
            "top_30_source_languages":        source_table,
            "reliability_distribution": {
                "Grade_A": {
                    "count": rel_dist.get(4, 0),
                    "pct":   pct(rel_dist.get(4, 0)),
                    "label": "Template + category evidence (★★★★)",
                },
                "Grade_B": {
                    "count": rel_dist.get(3, 0),
                    "pct":   pct(rel_dist.get(3, 0)),
                    "label": "Template evidence only (★★★)",
                },
                "Grade_C": {
                    "count": rel_dist.get(2, 0),
                    "pct":   pct(rel_dist.get(2, 0)),
                    "label": "Category or proximate linkage (★★)",
                },
                "Grade_D": {
                    "count": rel_dist.get(1, 0),
                    "pct":   pct(rel_dist.get(1, 0)),
                    "label": "Root-index linkage only (★)",
                },
            },
            "proximate_relations_top_10": [
                {"relation": k, "count": v, "pct": pct(v)}
                for k, v in prox_dist.most_common(10)
            ],
            "comparison_with_existing_resources": {
                "doha_dictionary":    {
                    "etymologised_lemmas": "~300", "years_of_work": "5+",
                    "approach": "manual",
                },
                "sharjah_dictionary": {
                    "etymologised_lemmas": "~300", "years_of_work": "5+",
                    "approach": "manual",
                },
                "this_dictionary": {
                    "total_lemmas":          total,
                    "documented_lemmas":     len(documented),
                    "documented_pct":        pct(len(documented)),
                    "direct_evidence":       len(direct_doc),
                    "direct_evidence_pct":   pct(len(direct_doc)),
                    "via_root_index":        evidence_dist.get("root_index", 0),
                    "approach":              "automated (three-layer linkage)",
                    "note": (
                        "Orders of magnitude beyond manual resources. "
                        "Reliability grades A/B = direct evidence; C/D = inference."
                    ),
                },
            },

            # ── Extended statistics ─────────────────────────────────────────
            "pos_distribution": {
                pos: {"count": cnt, "pct": pct(cnt)}
                for pos, cnt in Counter(
                    tag for e in entries for tag in e.pos_tags
                ).most_common()
            },
            "spatial_distribution": {
                k: {"count": v, "pct": pct(v)}
                for k, v in Counter(e.axis3_spatial for e in entries).most_common()
            },
            "dialect_coverage": {
                "entries_with_dialect_tag": sum(1 for e in entries if e.dialect_tags),
                "pct": pct(sum(1 for e in entries if e.dialect_tags)),
                "top_dialects": [
                    {"dialect": d, "count": cnt}
                    for d, cnt in Counter(
                        d for e in entries for d in e.dialect_tags
                    ).most_common(15)
                ],
            },
            "etymology_chain_stats": {
                "entries_with_chain":       sum(1 for e in entries if e.etym_chain),
                "entries_with_chain_pct":   pct(sum(1 for e in entries if e.etym_chain)),
                "avg_chain_length":         round(
                    sum(len(e.etym_chain) for e in entries if e.etym_chain) /
                    max(1, sum(1 for e in entries if e.etym_chain)), 2
                ),
                "max_chain_length":         max(
                    (len(e.etym_chain) for e in entries if e.etym_chain), default=0
                ),
                "entries_with_intermediary": sum(
                    1 for e in entries
                    if any(s.role == "intermediary" for s in e.etym_chain)
                ),
                "entries_with_parallel_source": sum(
                    1 for e in entries
                    if any(s.role == "parallel_source" for s in e.etym_chain)
                ),
            },
            "attestation_stats": {
                "entries_with_attestations":     sum(1 for e in entries if e.attestations),
                "entries_with_attestations_pct": pct(sum(1 for e in entries if e.attestations)),
                "quran_attestations":            sum(
                    1 for e in entries
                    for a in e.attestations if "Quran" in a.source
                ),
                "total_attestations":            sum(len(e.attestations) for e in entries),
            },
            "root_coverage": {
                "entries_with_root":     sum(1 for e in entries if e.root),
                "entries_with_root_pct": pct(sum(1 for e in entries if e.root)),
                "unique_roots":          len({e.root for e in entries if e.root}),
                "avg_entries_per_root":  round(
                    sum(1 for e in entries if e.root) /
                    max(1, len({e.root for e in entries if e.root})), 2
                ),
            },
            "named_entity_distribution": {
                "proper_nouns_total":   sum(1 for e in entries
                                           if "proper nouns" in e.pos_tags),
                "proper_nouns_pct":     pct(sum(1 for e in entries
                                               if "proper nouns" in e.pos_tags)),
                "person_names":         sum(1 for e in entries
                                           if e.named_entity_type == "person"),
                "place_names":          sum(1 for e in entries
                                           if e.named_entity_type == "place"),
                "divine_names":         sum(1 for e in entries
                                           if e.named_entity_type == "divine"),
                "other_proper":         sum(1 for e in entries
                                           if e.named_entity_type == "other_proper"),
            },
            "compound_entries": {
                "count":    sum(1 for e in entries if e.entry_type == "compound"),
                "pct":      pct(sum(1 for e in entries
                                    if e.entry_type == "compound")),
            },
            "sibling_forms_stats": {
                "entries_with_sibling_forms": sum(
                    1 for e in entries if e.sibling_forms
                ),
                "total_sibling_forms": sum(
                    len(e.sibling_forms) for e in entries
                ),
            },
            "scholarly_reference_stats": {
                "entries_with_references": sum(
                    1 for e in entries if e.references
                ),
                "total_references": sum(len(e.references) for e in entries),
                "top_cited": [
                    {"ref_id": ref_id, "count": cnt}
                    for ref_id, cnt in Counter(
                        r.ref_id
                        for e in entries
                        for r in e.references
                    ).most_common(15)
                ],
            },
            "descendants_stats": {
                "entries_with_descendants": sum(
                    1 for e in entries if e.descendants
                ),
                "total_descendant_connections": sum(
                    len(e.descendants) for e in entries
                ),
                "top_recipient_languages": [
                    {"language": lang, "count": cnt}
                    for lang, cnt in Counter(
                        d["language"]
                        for e in entries
                        for d in e.descendants
                    ).most_common(10)
                ],
            },
        }


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 9 — OUTPUT WRITERS
# ══════════════════════════════════════════════════════════════════════════════

class OutputWriter:
    """Write all output artefacts."""

    def __init__(self, out_dir: Path):
        self.out = out_dir
        self.out.mkdir(parents=True, exist_ok=True)

    # ── Primary output: one record per lemma ──────────────────────────────
    def write_lemmas(self, entries: List[LexicalEntry]) -> Path:
        path = self.out / "arabic_etymdict_lemmas.jsonl"
        with open(path, "w", encoding="utf-8") as f:
            for e in sorted(entries, key=lambda x: x.title):
                f.write(json.dumps(e.to_dict(include_categories=True),
                                   ensure_ascii=False) + "\n")
        return path

    # ── Grouped by ultimate source language ──────────────────────────────
    def write_by_source(self, entries: List[LexicalEntry]) -> Path:
        path = self.out / "arabic_etymdict_by_source.jsonl"
        by_src: Dict[str, List[Dict]] = defaultdict(list)
        for e in entries:
            src = e.ultimate.source_lang if e.ultimate else "native_arabic"
            by_src[src].append({
                "title":         e.title,
                "root":          e.root,
                "axis1":         e.axis1_derivation,
                "reliability":   e.reliability,
                "proximate":     e.proximate.relation if e.proximate else None,
                "original_form": e.ultimate.original_form if e.ultimate else "",
                "gloss":         e.ultimate.gloss if e.ultimate else "",
            })
        with open(path, "w", encoding="utf-8") as f:
            for src in sorted(by_src):
                rec = {
                    "source_language": src,
                    "stratum":         SOURCE_TO_STRATUM.get(src, Stratum.NATIVE),
                    "stratum_label":   STRATUM_LABEL.get(
                                           SOURCE_TO_STRATUM.get(src, Stratum.NATIVE),
                                           ""),
                    "entry_count":     len(by_src[src]),
                    "entries":         sorted(by_src[src], key=lambda x: x["title"]),
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return path

    # ── Grouped by temporal stratum ───────────────────────────────────────
    def write_by_stratum(self, entries: List[LexicalEntry]) -> Path:
        path = self.out / "arabic_etymdict_by_stratum.jsonl"
        by_str: Dict[str, List[Dict]] = defaultdict(list)
        for e in entries:
            by_str[e.axis2_stratum].append({
                "title":       e.title,
                "root":        e.root,
                "source_lang": e.ultimate.source_lang if e.ultimate else "",
                "relation":    e.axis1_derivation,
                "reliability": e.reliability,
            })
        order = [
            Stratum.PROTO_SEMITIC, Stratum.INSCRIPTIONAL,
            Stratum.CLASSICAL_SEMITIC, Stratum.ANCIENT_WORLD,
            Stratum.MEDIEVAL, Stratum.MODERN, Stratum.NATIVE,
        ]
        with open(path, "w", encoding="utf-8") as f:
            for stratum in order:
                items = by_str.get(stratum, [])
                rec = {
                    "stratum":       stratum,
                    "stratum_label": STRATUM_LABEL.get(stratum, stratum),
                    "entry_count":   len(items),
                    "entries":       sorted(items, key=lambda x: x["title"]),
                }
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return path

    # ── Statistics ────────────────────────────────────────────────────────
    def write_statistics(self, stats: Dict) -> Path:
        path = self.out / "arabic_etymdict_statistics.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        return path

    # ── Human-readable sample ─────────────────────────────────────────────
    def write_sample(self, entries: List[LexicalEntry]) -> Path:
        """
        Build a rich annotated sample covering all strata and evidence types.
        Useful for manual review and paper illustrations.
        """
        path = self.out / "arabic_etymdict_sample.json"

        buckets: Dict[str, List[LexicalEntry]] = defaultdict(list)
        for e in entries:
            key = f"{e.axis2_stratum}_rel{e.reliability}"
            buckets[key].append(e)

        sample_sections: Dict[str, List[Dict]] = {}
        PER_BUCKET = 8
        for key in sorted(buckets):
            pool = sorted(buckets[key], key=lambda x: -x.reliability)[:PER_BUCKET]
            sample_sections[key] = [e.to_dict(include_categories=True) for e in pool]

        with open(path, "w", encoding="utf-8") as f:
            json.dump({
                "description": (
                    "Annotated sample covering all temporal strata and "
                    "reliability levels. Each entry shows both proximate "
                    "(how formed in Arabic) and ultimate (deepest source) "
                    "etymology planes."
                ),
                "sections": sample_sections,
            }, f, ensure_ascii=False, indent=2)
        return path

    # ── README ────────────────────────────────────────────────────────────
    def write_readme(self, stats: Dict, elapsed: float) -> Path:
        path = self.out / "README.md"
        # Guard: stats may be empty if corpus was empty (testing edge case)
        if not stats or "corpus_overview" not in stats:
            path.write_text("# Arabic Etymological Dictionary\n\nNo data.\n",
                            encoding="utf-8")
            return path
        ov   = stats["corpus_overview"]
        ev   = stats["evidence_layers"]
        rel  = stats["reliability_distribution"]
        comp = stats["comparison_with_existing_resources"]
        top  = stats["top_30_source_languages"][:12]

        # Convenience accessors using the new key names
        total          = ov["total_lemmas"]
        with_etym      = ov["with_documented_etymology"]
        with_etym_pct  = ov["with_documented_pct"]
        direct_ev      = ov["direct_evidence_count"]
        direct_ev_pct  = ov["direct_evidence_pct"]
        native_n       = ov["native_arabic_default"]
        native_pct     = ov["native_arabic_pct"]

        a1_n  = ev["Layer_A1_template"]["count"]
        a1_p  = ev["Layer_A1_template"]["pct"]
        a2_n  = ev["Layer_A2_category"]["count"]
        a2_p  = ev["Layer_A2_category"]["pct"]
        b_n   = ev["Layer_B_proximate"]["count"]
        b_p   = ev["Layer_B_proximate"]["pct"]
        c_n   = ev["Layer_C_root_index"]["count"]
        c_p   = ev["Layer_C_root_index"]["pct"]

        r4_n  = rel["Grade_A"]["count"];  r4_p = rel["Grade_A"]["pct"]
        r3_n  = rel["Grade_B"]["count"];  r3_p = rel["Grade_B"]["pct"]
        r2_n  = rel["Grade_C"]["count"];  r2_p = rel["Grade_C"]["pct"]
        r1_n  = rel["Grade_D"]["count"];  r1_p = rel["Grade_D"]["pct"]

        this  = comp["this_dictionary"]

        lines = [
            "# Arabic Etymological Dictionary — Auto-Generated (v2.0)",
            "",
            f"**Author:** Almoataz B. Al-Said — Cairo University, Faculty of Arts  ",
            f"**Generator:** Arabic Etymological Dictionary Builder v2.0  ",
            f"**Source:** English Wiktionary via WIKILEXIS v1.0  ",
            f"**Processing time:** {elapsed:.1f} s  ",
            "",
            "---",
            "",
            "## Corpus Statistics",
            "",
            "| Metric | Count | % of total |",
            "|--------|------:|----------:|",
            f"| Total lemma entries (Arabic script) | {total:,} | 100% |",
            f"| With documented etymology | {with_etym:,} | {with_etym_pct}% |",
            f"| Direct evidence (layers A+B) | {direct_ev:,} | {direct_ev_pct}% |",
            f"| Native Arabic — no evidence | {native_n:,} | {native_pct}% |",
            "",
            "## Evidence Layers",
            "",
            "| Layer | Method | Count | % |",
            "|-------|--------|------:|--:|",
            f"| A1 | Etymology section templates `{{{{der}}}}` `{{{{inh}}}}` `{{{{bor}}}}` | {a1_n:,} | {a1_p}% |",
            f"| A2 | Wiktionary category labels | {a2_n:,} | {a2_p}% |",
            f"| B  | Proximate derivation resolved to parent | {b_n:,} | {b_p}% |",
            f"| C  | Root-index linkage (indirect) | {c_n:,} | {c_p}% |",
            "",
            "## Reliability Distribution",
            "",
            "| Stars | Description | Count | % |",
            "|-------|-------------|------:|--:|",
            f"| A | Template + category corroborate | {r4_n:,} | {r4_p}% |",
            f"| B | Template evidence only | {r3_n:,} | {r3_p}% |",
            f"| C | Category or proximate linkage | {r2_n:,} | {r2_p}% |",
            f"| D | Root-index linkage (indirect) | {r1_n:,} | {r1_p}% |",
            "",
            "## Temporal Stratum Distribution",
            "",
            "| Stratum | Arabic Label | Count | % of total | % of documented |",
            "|---------|-------------|------:|----------:|---------------:|",
        ]

        strata_data = stats.get("temporal_stratum_distribution", {})
        for s_key in ["proto_semitic","inscriptional","classical_semitic",
                      "ancient_world","medieval","modern","native"]:
            s = strata_data.get(s_key, {})
            if not s:
                continue
            pct_doc = f"{s['pct_of_documented']}%" if s.get("pct_of_documented") else "—"
            lines.append(
                f"| `{s_key}` | {s.get('label_ar','')} "
                f"| {s.get('count',0):,} | {s.get('pct_of_total',0)}% | {pct_doc} |"
            )

        lines += [
            "",
            "## Comparison with Existing Resources",
            "",
            "| Resource | Etymologised Lemmas | Approach |",
            "|----------|--------------------:|---------|",
            f"| Doha Dictionary | ~300 | Manual (5+ years) |",
            f"| Sharjah Dictionary | ~300 | Manual (5+ years) |",
            f"| **This dictionary (direct evidence)** | **{direct_ev:,}** | Automated |",
            f"| **This dictionary (all layers)** | **{with_etym:,}** | Automated |",
            "",
            "## Top Source Languages",
            "",
            "| Rank | Source | Arabic Name | Count | % | Stratum |",
            "|------|--------|------------|------:|--:|---------|",
        ]
        for i, s in enumerate(top, 1):
            lines.append(
                f"| {i} | {s['source_language']} | {s['source_language_ar']} "
                f"| {s['count']:,} | {s['pct_of_total']}% | {s['stratum']} |"
            )

        lines += [
            "",
            "## Output Files",
            "",
            "| File | Content |",
            "|------|---------|",
            "| `arabic_etymological_dictionary_ar.json` | Main dictionary — Arabic interface |",
            "| `arabic_etymological_dictionary_en.json` | Main dictionary — English interface |",
            "| `arabic_etymological_dictionary_appendix.json` | Non-Arabic-script entries |",
            "| `arabic_etymdict_lemmas.jsonl` | Full detail per lemma (with categories) |",
            "| `arabic_etymdict_by_source.jsonl` | Grouped by source language |",
            "| `arabic_etymdict_by_stratum.jsonl` | Grouped by temporal stratum |",
            "| `arabic_etymdict_statistics.json` | Full corpus statistics |",
            "| `arabic_etymdict_sample.json` | Annotated sample across all strata |",
            "",
            "## Classification Scheme",
            "",
            "### Axis 1 — Derivation Type",
            "| Value | Arabic | Meaning |",
            "|-------|--------|---------|",
            "| `loanword` | دخيل | Directly borrowed from another language |",
            "| `inherited_cognate` | موروث سامي | Inherited from a proto-language ancestor |",
            "| `internally_derived` | مشتق عربي | Formed within Arabic |",
            "| `native_arabic` | عربي الأصل | No documented external source |",
            "",
            "### Axis 2 — Temporal Stratum",
            "| Value | Arabic | English |",
            "|-------|--------|---------|",
        ]
        stratum_ar_map = {
            "proto_semitic":     "ساميات أمّ",
            "inscriptional":     "نقوش عربية قديمة",
            "classical_semitic": "ساميات شقيقة كلاسيكية",
            "ancient_world":     "دخيل عالم قديم",
            "medieval":          "دخيل وسيط",
            "modern":            "دخيل حديث",
            "native":            "عربي الأصل",
        }
        for s_key, label_en in STRATUM_LABEL.items():
            label_ar = stratum_ar_map.get(s_key, "")
            lines.append(f"| `{s_key}` | {label_ar} | {label_en} |")

        lines += [
            "",
            "### Reliability Scale",
            "| Grade | Evidence type |",
            "|-------|--------------|",
            "| A | Etymology template + category label (corroborated) |",
            "| B | Etymology template only |",
            "| C | Category label or proximate derivation linkage |",
            "| D | Root-index linkage only (indirect inference) |",
        ]

        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return path



    # ── Structured dictionary file (main deliverable) ─────────────────────
    def write_dictionary(self, entries: List[LexicalEntry],
                         stats: Dict, elapsed: float) -> List[Path]:
        """
        Write THREE structured dictionary files:

          arabic_etymological_dictionary_ar.json  — Arabic interface
          arabic_etymological_dictionary_en.json  — English interface
          arabic_etymological_dictionary_appendix.json
              — Non-Arabic-script entries (Hebrew, mixed, symbols)
                grouped with note: "Arabic word documented in non-Arabic script"

        Both AR and EN editions share the same dictionary entries
        (to_dict() output is language-neutral by design) but differ
        in metadata language and field labels.
        The appendix is informational — it documents the existence of these
        entries without polluting the main dictionary.
        

        Schema
        ──────
        {
          "metadata": { ... },        — authorship, version, methodology
          "statistics": { ... },      — corpus-level numbers
          "dictionary": [ ... ]       — one record per lemma, alphabetical
        }

        Each dictionary record (LexicalEntry.to_dict()) carries:
          title, root, pos_tags, dialect_tags,
          axis1_derivation, axis2_stratum, axis3_spatial,
          reliability, reliability_stars,
          proximate_etymology, ultimate_etymology,
          categories
        """
        path_ar     = self.out / "arabic_etymological_dictionary_ar.json"
        path_en     = self.out / "arabic_etymological_dictionary_en.json"
        path_app    = self.out / "arabic_etymological_dictionary_appendix.json"
        path_comp   = self.out / "arabic_etymological_dictionary_compounds.json"
        path = path_ar   # kept for backward-compat reference

        # Guard: stats may be {} if corpus is empty
        if not stats or "corpus_overview" not in stats:
            for _p in [path_ar, path_en, path_app]:
                _p.write_text('{"metadata":{},"dictionary":[]}\n', encoding="utf-8")
            return [path_ar, path_en, path_app, path_comp]

        ov  = stats["corpus_overview"]
        ev  = stats["evidence_layers"]
        top = stats["top_30_source_languages"][:10]

        _today = time.strftime("%Y-%m-%d")

        # ── Arabic-edition metadata (Arabic only) ─────────────────────────
        metadata_ar_base = {
            "العنوان":    "المعجم التأثيلي للغة العربية",
            "الوصف":      "معجم تأثيلي آلي للغة العربية مستخرج من بيانات ويكشنري",
            "الإصدار":    "1.0.0",
            "التاريخ":    _today,
            "المؤلف": {
                "الاسم":        "المعتزّ بالله السَّعيد",
                "الجامعة":      "جامعة الكويت؛ جامعة القاهرة",
                "البريد":       "moataz.alsaid@ku.edu.kw؛ moataz@cu.edu.eg",
            },
            "الأداة": {
                "الاسم":         "WIKETYM",
                "الإصدار":       "1.0.0",
                "المنظومة":      "ويكيلكسس WIKILEXIS v1.0",
            },
            "المصدر": {
                "الاسم":         "ويكشنري الإنجليزي",
                "الرابط":        "https://en.wiktionary.org",
                "الملف":         "enwiktionary — arabic_pure.xml",
                "الترخيص":       "مشاع إبداعي: نسب المصنف - الترخيص بالمثل 4.0 دولي (CC BY-SA 4.0)",
                "رابط_الترخيص":  "https://creativecommons.org/licenses/by-sa/4.0/",
            },
        }

        # ── English-edition metadata (English only) ───────────────────────
        metadata_en_base = {
            "title":       "Arabic Etymological Dictionary",
            "subtitle":    "An Automated Etymological Dictionary Built from Wiktionary Data",
            "version":     "1.0.0",
            "date":        _today,
            "author": {
                "name":         "Almoataz B. Al-Said",
                "affiliation":  "Kuwait University; Cairo University",
                "email":        "moataz.alsaid@ku.edu.kw; moataz@cu.edu.eg",
            },
            "tool": {
                "name":         "WIKETYM",
                "version":      "1.0.0",
                "component_of": "WIKILEXIS v1.0",
            },
            "source": {
                "name":         "English Wiktionary",
                "url":          "https://en.wiktionary.org",
                "dump_used":    "enwiktionary — arabic_pure.xml (via WIKILEXIS v1.0)",
                "license":      "Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)",
                "license_url":  "https://creativecommons.org/licenses/by-sa/4.0/",
            },
        }

        # Keep a shared base (used for methodology section appended below)
        metadata = {
            "title": "Arabic Etymological Dictionary",
            "title_ar": "المعجم التأثيلي للغة العربية",
            "subtitle": "An Automated Etymological Dictionary Built from Wiktionary Data",
            "version": "1.0.0",
            "date": _today,
            "author": {
                "name":         "Almoataz B. Al-Said",
                "name_ar":      "المعتزّ بالله السَّعيد",
                "affiliation":  "Kuwait University; Cairo University",
                "email":        "moataz.alsaid@ku.edu.kw; moataz@cu.edu.eg",
            },
            "tool": {
                "name":         "WIKETYM",
                "version":      "1.0.0",
                "component_of": "WIKILEXIS v1.0",
            },
            "source": {
                "name":         "English Wiktionary",
                "url":          "https://en.wiktionary.org",
                "dump_used":    "enwiktionary — arabic_pure.xml (via WIKILEXIS v1.0)",
                "license":      "Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)",
                "license_url":  "https://creativecommons.org/licenses/by-sa/4.0/",
            },
            "methodology": {
                "description": (
                    "Three-layer automated etymological linkage applied to Arabic lemmas "
                    "extracted from English Wiktionary. Each lemma is classified on three "
                    "orthogonal axes (derivation type, temporal stratum, spatial stratum) "
                    "and assigned a four-star reliability rating."
                ),
                "evidence_layers": {
                    "Layer_A1": "Etymology section templates {{der}}, {{inh}}, {{bor}} — direct template evidence",
                    "Layer_A2": "Wiktionary category labels 'Arabic terms borrowed/inherited/derived from X'",
                    "Layer_B":  "Proximate derivation text ('passive participle of X') resolved to parent's etymology",
                    "Layer_C":  "Root-index linkage — shared Semitic root connects undocumented lemmas to documented ones",
                },
                "classification_axes": {
                    "axis1_derivation": {
                        "loanword":           "Directly borrowed from another language",
                        "inherited_cognate":  "Inherited from a proto-language ancestor",
                        "internally_derived": "Formed within Arabic from existing material",
                        "native_arabic":      "No documented external source (default)",
                    },
                    "axis2_stratum": {k: v for k, v in STRATUM_LABEL.items()},
                    "axis3_spatial": {
                        "shared_arabic": "Classical / Modern Standard Arabic",
                        "tribal":        "Pre-Islamic tribal dialect",
                        "dialectal":     "Urban or regional post-classical dialect",
                    },
                },
                "reliability_scale": {
                    "4": "Template evidence + category evidence (both corroborate) — ★★★★",
                    "3": "Template evidence alone (Etymology section parsed) — ★★★",
                    "2": "Category evidence alone OR proximate linkage to documented parent — ★★",
                    "1": "Root-index linkage only (weakest inference) — ★",
                },
                "reference": (
                    "Al-Said, A. B. (2024). The Arabic Etymological Dictionary: "
                    "Methodology and Model. Annals of the Faculty of Arts and "
                    "Social Sciences, Kuwait University, 44."
                ),
            },
            "corpus_summary": {
                "total_lemmas":            ov["total_lemmas"],
                "with_etymology":          ov["with_documented_etymology"],
                "with_etymology_pct":      ov["with_documented_pct"],
                "direct_evidence":         ov["direct_evidence_count"],
                "direct_evidence_pct":     ov["direct_evidence_pct"],
                "native_arabic_default":   ov["native_arabic_default"],
                "native_arabic_pct":       ov["native_arabic_pct"],
                "layer_A1_template": {
                    "count": ev["Layer_A1_template"]["count"],
                    "pct":   ev["Layer_A1_template"]["pct"],
                },
                "layer_A2_category": {
                    "count": ev["Layer_A2_category"]["count"],
                    "pct":   ev["Layer_A2_category"]["pct"],
                },
                "layer_B_proximate": {
                    "count": ev["Layer_B_proximate"]["count"],
                    "pct":   ev["Layer_B_proximate"]["pct"],
                },
                "layer_C_root_index": {
                    "count": ev["Layer_C_root_index"]["count"],
                    "pct":   ev["Layer_C_root_index"]["pct"],
                },
                "top_10_source_languages": [
                    {
                        "source":    s["source_language"],
                        "source_ar": s["source_language_ar"],
                        "count":     s["count"],
                        "pct":       s["pct_of_total"],
                        "stratum":   s["stratum"],
                    }
                    for s in top
                ],
                "processing_time_seconds": round(elapsed, 1),
            },
            "comparison_with_existing_resources": {
                "doha_dictionary": {
                    "etymologised_lemmas": "~300",
                    "years_of_work": "5+",
                    "approach": "manual",
                },
                "sharjah_dictionary": {
                    "etymologised_lemmas": "~300",
                    "years_of_work": "5+",
                    "approach": "manual",
                },
                "this_dictionary": {
                    "etymologised_lemmas": ov["with_documented_etymology"],
                    "direct_evidence":     ov["direct_evidence_count"],
                    "approach":            "automated (three-layer linkage)",
                    "note": (
                        "Orders of magnitude beyond manual resources, "
                        "with explicit reliability ratings."
                    ),
                },
            },
            "citation": (
                f"Al-Said, A. B. ({time.strftime('%Y')}). "
                "Arabic Etymological Dictionary (v2.0) [Dataset]. "
                "Generated from English Wiktionary via WIKILEXIS. "
                f"Available: arabic_etymological_dictionary.json"
            ),
        }

        # ── Partition entries: Arabic-script vs. non-Arabic-script ─────────
        # Sort: entries with a root first (grouped by root, then title),
        # followed by entries without a root (sorted by title only).
        def _sort_key(e: LexicalEntry) -> tuple:
            """
            Primary key: root (entries with root come first, sorted by root).
            Secondary key: title (within the same root, or for rootless entries).
            Diacritics are stripped so that حَمَلَ sorts with حمل, etc.
            """
            import unicodedata as _ud
            def _bare(s: str) -> str:
                return "".join(
                    c for c in _ud.normalize("NFD", s)
                    if _ud.category(c) != "Mn"
                ).replace("\u0640", "")

            has_root  = bool(e.root.strip())
            root_bare = _bare(e.root)   if has_root else ""
            title_bare= _bare(e.title)
            # (0, root, title) for entries with root → sorted first by root
            # (1, "",   title) for rootless entries   → after all rooted ones
            return (0 if has_root else 1, root_bare, title_bare)

        all_arabic       = [e for e in entries if e.is_arabic_script]
        single_entries   = sorted(
            [e for e in all_arabic if e.entry_type == "single"],
            key=_sort_key
        )
        compound_entries = sorted(
            [e for e in all_arabic if e.entry_type == "compound"],
            key=lambda e: e.title
        )
        # backward-compat alias used by _stream_write calls
        arabic_entries   = single_entries
        appendix_entries = sorted(
            [e for e in entries if not e.is_arabic_script],
            key=lambda e: e.title
        )

        _log = logging.getLogger("ArabicEtymDictV2")
        _log.info(
            "  Arabic-script lemmas: %s | Non-Arabic-script appendix: %s",
            f"{len(arabic_entries):,}", f"{len(appendix_entries):,}"
        )

        # ── Helper: stream-write with proper indented tree structure ─────
        def _stream_write(file_path: Path, meta: Dict,
                          entry_list: List[LexicalEntry],
                          dict_key: str = "dictionary",
                          entry_fn = None) -> None:
            """
            Write a well-formatted JSON file with indented tree structure.
            Each entry is serialised with indent=2, indented 4 spaces inside
            the array, producing human-readable output like a proper JSON tree.
            """
            if entry_fn is None:
                entry_fn = lambda e: e.to_dict_en()

            meta_str = json.dumps(meta, ensure_ascii=False, indent=2)
            # Indent metadata block by 2 spaces
            meta_indented = meta_str.replace("\n", "\n  ")

            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write("{\n")
                fh.write(f'  "{dict_key}_metadata": ')
                fh.write(meta_indented)
                fh.write(",\n")
                fh.write(f'  "{dict_key}": [\n')
                n = len(entry_list)
                for idx, e in enumerate(entry_list):
                    # Serialise entry with indent=2, then indent each line by 4
                    entry_str = json.dumps(
                        entry_fn(e), ensure_ascii=False, indent=2
                    )
                    indented = "\n".join(
                        "    " + line for line in entry_str.splitlines()
                    )
                    comma = "," if idx < n - 1 else ""
                    fh.write(indented + comma + "\n")
                fh.write("  ]\n")
                fh.write("}\n")

        # ── Arabic edition (all labels in Arabic) ─────────────────────────
        metadata_ar           = dict(metadata_ar_base)
        metadata_ar["النسخة"] = "النسخة العربية"
        metadata_ar["ملاحظة"] = (
            "هذه نسخة المعجم بأسماء حقول ووصف بالعربية؛ "
            "محتوى المداخل مطابق للنسخة الإنجليزية."
        )
        _stream_write(
            path_ar, metadata_ar, arabic_entries,
            dict_key="المعجم",
            entry_fn=lambda e: e.to_dict_ar()
        )
        _log.info("  ✓ %s  (%.1f MB)",
                  path_ar.name, path_ar.stat().st_size/1024/1024)

        # ── English edition (all labels in English) ───────────────────────
        metadata_en              = dict(metadata_en_base)
        metadata_en["edition"]   = "English Edition"
        metadata_en["note"]      = (
            "This edition uses English field names and labels; "
            "entry content is identical to the Arabic edition."
        )
        _stream_write(
            path_en, metadata_en, arabic_entries,
            dict_key="dictionary",
            entry_fn=lambda e: e.to_dict_en()
        )
        _log.info("  ✓ %s  (%.1f MB)",
                  path_en.name, path_en.stat().st_size/1024/1024)

        # ── Appendix: non-Arabic-script entries ───────────────────────────
        app_meta = {
            "title":    "Appendix — Arabic Words in Non-Arabic Scripts",
            "title_ar": "ملحق — كلمات عربية بخطوط غير عربية",
            "note_en": (
                "These entries appear in Wiktionary under 'Arabic lemmas' "
                "but their titles use non-Arabic scripts (Hebrew, Latin, symbols). "
                "They represent Arabic words that have been documented or "
                "transliterated using other writing systems. "
                "Etymology data is included where available."
            ),
            "note_ar": (
                "هذه المداخل مسجّلة في ويكشنري ضمن 'Arabic lemmas' "
                "لكن عناوينها بخطوط غير عربية (عبرية، لاتينية، رموز). "
                "تمثّل كلمات عربية وُثِّقت أو نُقلت بكتابة غير عربية. "
                "تشمل بيانات التأثيل حيثما توفرت."
            ),
            "entry_count": len(appendix_entries),
            "parent_dictionary": "arabic_etymological_dictionary_ar.json",
        }
        def _append_entry(e):
            rec = e.to_dict_en()
            rec["script_note_ar"] = "كلمة عربية موثّقة بخط غير عربي"
            rec["script_note_en"] = "Arabic word documented in non-Arabic script"
            return rec

        _stream_write(
            path_app, app_meta, appendix_entries,
            dict_key="appendix",
            entry_fn=_append_entry
        )

        # ── Compounds file ────────────────────────────────────────────────
        comp_meta = {
            "title":    "Arabic Etymological Dictionary — Compound Entries",
            "title_ar": "المعجم التأثيلي — المداخل المركبة",
            "note_en": (
                "Multi-word Arabic lemmas (two or more orthographic tokens). "
                "Includes collocations, proper names, and frozen expressions "
                "that appear as independent headwords in Wiktionary. "
                "Etymology data is included where documented."
            ),
            "note_ar": (
                "المداخل العربية المركبة من كلمتين أو أكثر (يوم الاثنين، أبو الهول…). "
                "تشمل المصطلحات المركبة والأعلام والتعابير الجامدة "
                "المدرجة كمداخل مستقلة في ويكشنري."
            ),
            "entry_count": len(compound_entries),
            "parent_dictionary": "arabic_etymological_dictionary_en.json",
        }
        _stream_write(
            path_comp, comp_meta, compound_entries,
            dict_key="compounds",
            entry_fn=lambda e: e.to_dict_en()
        )
        _log.info("  ✓ %s  (%d compound entries)",
                  path_comp.name, len(compound_entries))
        _log.info("  ✓ %s  (%d entries)",
                  path_app.name, len(appendix_entries))

        return [path_ar, path_en, path_app, path_comp]


    # ── Overview report (human-readable summary + annotated samples) ────────
    def write_overview_report(self, entries: List[LexicalEntry],
                               stats: Dict, elapsed: float) -> Path:
        """
        Write arabic_etymdict_overview.json — a self-contained document
        combining:
          (a) Full statistics with explanatory notes
          (b) Annotated examples covering every derivation type, stratum,
              reliability grade, chain role, and attestation type
          (c) A methodology note explaining how to interpret each field

        Intended audience: researcher reading the output for the first time.
        """
        path = self.out / "arabic_etymdict_overview.json"
        if not stats or "corpus_overview" not in stats:
            path.write_text("{}", encoding="utf-8")
            return path

        ov   = stats["corpus_overview"]
        ev   = stats["evidence_layers"]
        rel  = stats["reliability_distribution"]
        strat= stats["temporal_stratum_distribution"]
        top  = stats["top_30_source_languages"][:15]

        # ── Pick illustrative examples ────────────────────────────────────
        examples: Dict[str, Dict] = {}

        # Best documented per stratum
        for stratum in ["proto_semitic","inscriptional","classical_semitic",
                        "ancient_world","medieval","modern"]:
            best = sorted(
                [e for e in entries
                 if e.axis2_stratum == stratum and e.reliability >= 3
                 and e.is_arabic_script],
                key=lambda x: (-x.reliability, -len(x.etym_chain))
            )
            if best:
                examples[f"stratum_{stratum}"] = best[0].to_dict_en()

        # Best per grade
        for grade, score in [("A",4),("B",3),("C",2),("D",1)]:
            best = sorted(
                [e for e in entries if e.reliability == score
                 and e.is_arabic_script and e.etym_chain],
                key=lambda x: -len(x.etym_chain)
            )
            if best:
                examples[f"grade_{grade}"] = best[0].to_dict_en()

        # Entry with longest chain
        longest = sorted(
            [e for e in entries if e.etym_chain and e.is_arabic_script],
            key=lambda x: -len(x.etym_chain)
        )
        if longest:
            examples["longest_chain"] = longest[0].to_dict_en()

        # Entry with Quran attestation
        quranic = [
            e for e in entries
            if any("Quran" in a.source for a in e.attestations)
            and e.is_arabic_script
        ]
        if quranic:
            examples["with_quran_attestation"] = quranic[0].to_dict_en()

        # Entry with parallel sources
        parallel = [
            e for e in entries
            if any(s.role == "parallel_source" for s in e.etym_chain)
            and e.is_arabic_script
        ]
        if parallel:
            examples["with_parallel_source"] = parallel[0].to_dict_en()

        # ── Field guide ───────────────────────────────────────────────────
        field_guide = {
            "headword": "Arabic title of the entry (unvocalised, as in a dictionary).",
            "root": "Semitic trilateral/quadrilateral root. Empty if not attested.",
            "part_of_speech": "Wiktionary POS tags for this entry.",
            "spatial_register": "shared_arabic | tribal | dialectal",
            "dialect_variants": "Lect names (hijazi, south levantine, etc.) if attested.",
            "etymology.derivation_type": (
                "loanword — borrowed directly from another language. "
                "inherited_cognate — cognate descended from a proto-language. "
                "internally_derived — formed within Arabic (participle, verbal noun…). "
                "native_arabic — NO documented external etymology; this is a "
                "probabilistic default, not an assertion of pure Arabic origin."
            ),
            "etymology.epistemic_status": (
                "'documented' when derivation_type is loanword/inherited/derived. "
                "'presumed — no etymology documented…' when derivation_type is "
                "native_arabic, indicating the absence of evidence rather than "
                "positive proof of Arabic origin."
            ),
            "etymology.temporal_stratum": (
                "proto_semitic     — Proto-Semitic / Afroasiatic (pre-documentary). "
                "inscriptional     — Pre-classical (Old Arabic, Ancient South Arabian). "
                "classical_semitic — Co-Semitic borrowings (Aramaic, Hebrew, Syriac, Geez). "
                "ancient_world     — Persian, Greek, Latin, Sanskrit, Akkadian, Coptic. "
                "medieval          — Ottoman Turkish, Italian, Spanish, Portuguese. "
                "modern            — English, French, German, Russian."
            ),
            "etymology.ultimate_etymology": (
                "The single deepest documented source. Populated when at least "
                "one etymology template ({{der}}/{{inh}}/{{bor}}/{{ety}}) is found."
            ),
            "etymology.etymology_chain": (
                "Full ordered chain from deepest source to direct borrowing. "
                "role values: ultimate_source | parallel_source | intermediary | "
                "cognate | component. "
                "uncertain=true means the step is marked as uncertain in Wiktionary."
            ),
            "attestations": (
                "Textual attestations extracted from {{RQ:Qur'an}}, {{RQ:...}}, "
                "and {{R:ar:...}} templates. passage_ar = Arabic text; "
                "translation = English rendering."
            ),
            "reliability.grade": (
                "A — Etymology template + Wiktionary category both present and agree. "
                "B — Etymology section template only (no confirming category). "
                "C — Wiktionary category only, OR proximate linkage to A/B parent. "
                "D — Root-index linkage only (indirect inference; treat as hypothesis)."
            ),
        }

        report = {
            "document_title":    "Arabic Etymological Dictionary — Overview Report",
            "document_title_ar": "المعجم التأثيلي للغة العربية — تقرير استعراضي",
            "generated":         __import__("time").strftime("%Y-%m-%d %H:%M"),
            "processing_time_s": round(elapsed, 1),

            # ── Statistics block ──────────────────────────────────────────
            "statistics": {
                "corpus_overview":       ov,
                "evidence_layers":       ev,
                "reliability_distribution": rel,
                "temporal_stratum_distribution": strat,
                "top_15_source_languages": top,
                "pos_distribution":      stats.get("pos_distribution", {}),
                "dialect_coverage":      stats.get("dialect_coverage", {}),
                "etymology_chain_stats": stats.get("etymology_chain_stats", {}),
                "attestation_stats":     stats.get("attestation_stats", {}),
                "root_coverage":         stats.get("root_coverage", {}),
            },

            # ── Field guide ───────────────────────────────────────────────
            "field_guide": field_guide,

            # ── Annotated examples ────────────────────────────────────────
            "annotated_examples": {
                key: {
                    "description": {
                        "stratum_proto_semitic":    "Example with proto-Semitic ultimate source",
                        "stratum_inscriptional":    "Example with pre-classical inscriptional source",
                        "stratum_classical_semitic":"Example with co-Semitic borrowing",
                        "stratum_ancient_world":    "Example of ancient-world loanword",
                        "stratum_medieval":         "Example of medieval loanword",
                        "stratum_modern":           "Example of modern loanword",
                        "grade_A":                  "Grade A — template + category evidence",
                        "grade_B":                  "Grade B — template evidence only",
                        "grade_C":                  "Grade C — category or proximate linkage",
                        "grade_D":                  "Grade D — root-index inference",
                        "longest_chain":            "Entry with the most complex etymology chain",
                        "with_quran_attestation":   "Entry with a Quranic attestation",
                        "with_parallel_source":     "Entry with parallel (alternative) sources",
                    }.get(key, key),
                    "entry": val,
                }
                for key, val in examples.items()
            },
        }

        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

        kb = path.stat().st_size / 1024
        logging.getLogger("ArabicEtymDictV2").info(
            "  ✓ %s  (%.0f KB)", path.name, kb
        )
        return path


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 10 — PIPELINE ORCHESTRATOR
# ══════════════════════════════════════════════════════════════════════════════

class Pipeline:
    """
    Three-phase pipeline:

    Phase 1  Parse every Arabic lemma; apply Layer A evidence (templates
             + categories) and Layer B proximate detection.

    Phase 2a ProximateLinkageResolver: for lemmas with a named parent,
             resolve that parent's ultimate etymology (Layer B full).

    Phase 2b RootIndex: for remaining undocumented lemmas, attempt
             root-index linkage (Layer C).

    Phase 3  Statistics + all output files.
    """

    def __init__(self, xml_path: Path, out_dir: Path, verbose: bool = False):
        self.xml_path = xml_path
        self.out_dir  = out_dir
        logging.basicConfig(
            level=logging.DEBUG if verbose else logging.INFO,
            format="[%(asctime)s] %(levelname)-7s  %(message)s",
            datefmt="%H:%M:%S",
        )
        self.log = logging.getLogger("ArabicEtymDictV2")

    # ─────────────────────────────────────────────────────────────────────
    def run(self, sample_only: bool = False) -> Dict:
        t0 = time.time()

        # ── Phase 1: parse ────────────────────────────────────────────────
        self.log.info("Phase 1 — Parsing Arabic lemmas from %s", self.xml_path.name)
        entries: List[LexicalEntry] = []
        n = 0
        for page in XMLStreamReader(self.xml_path):
            entries.append(EntryBuilder.build(page))
            n += 1
            if n % 5_000 == 0:
                self.log.info("  %s lemmas parsed …", f"{n:,}")
            if sample_only and n >= 3_000:
                self.log.info("  [sample-only] stopping at %s lemmas", n)
                break

        documented_after_p1 = sum(1 for e in entries if e.ultimate is not None)
        self.log.info(
            "Phase 1 done — %s lemmas total, %s with Layer-A evidence",
            f"{len(entries):,}", f"{documented_after_p1:,}"
        )

        # ── Phase 2a: proximate linkage resolution ────────────────────────
        self.log.info("Phase 2a — Resolving proximate parent links …")
        resolver = ProximateLinkageResolver(entries)
        resolved = sum(1 for e in entries if resolver.resolve(e))
        self.log.info("  %s lemmas resolved via proximate linkage", f"{resolved:,}")

        # ── Phase 2b: root-index linkage ──────────────────────────────────
        self.log.info("Phase 2b — Root-index linkage for remaining lemmas …")
        root_idx = RootIndex(entries)
        linked = sum(1 for e in entries if root_idx.link(e))
        self.log.info("  %s lemmas linked via root index", f"{linked:,}")

        # ── Phase 3: statistics + output ─────────────────────────────────
        self.log.info("Phase 3 — Computing statistics and writing output …")
        stats   = StatisticsEngine().compute(entries)
        elapsed = time.time() - t0
        writer  = OutputWriter(self.out_dir)

        dict_paths = writer.write_dictionary(entries, stats, elapsed)
        overview_path = writer.write_overview_report(entries, stats, elapsed)
        paths = {
            "overview":       overview_path,
            "dictionary_ar":  dict_paths[0],
            "dictionary_en":  dict_paths[1],
            "appendix":       dict_paths[2],
            "lemmas":         writer.write_lemmas(entries),
            "by_source":  writer.write_by_source(entries),
            "by_stratum": writer.write_by_stratum(entries),
            "statistics": writer.write_statistics(stats),
            "sample":     writer.write_sample(entries),
            "readme":     writer.write_readme(stats, elapsed),
        }

        self._print_summary(stats, elapsed, paths)
        return stats

    # ─────────────────────────────────────────────────────────────────────
    def _print_summary(self, stats: Dict, elapsed: float, paths: Dict) -> None:
        ov  = stats["corpus_overview"]
        ev  = stats["evidence_layers"]
        rel = stats["reliability_distribution"]

        print(f"""
{'═'*70}
  ARABIC ETYMOLOGICAL DICTIONARY BUILDER v2.0 — COMPLETE
{'═'*70}

  CORPUS
  ──────
  Total lemma entries:          {ov['total_lemmas']:>10,}
  With documented etymology:    {ov['with_documented_etymology']:>10,}  ({ov['with_documented_pct']}%)
  Direct evidence (A+B):        {ov['direct_evidence_count']:>10,}  ({ov['direct_evidence_pct']}%)
  Native Arabic (no evidence):  {ov['native_arabic_default']:>10,}  ({ov['native_arabic_pct']}%)

  EVIDENCE LAYERS
  ───────────────
  Layer A1  Template (Etymology section):    {ev['Layer_A1_template']['count']:>8,}  ({ev['Layer_A1_template']['pct']}%)
  Layer A2  Category labels:                 {ev['Layer_A2_category']['count']:>8,}  ({ev['Layer_A2_category']['pct']}%)
  Layer B   Proximate derivation resolved:   {ev['Layer_B_proximate']['count']:>8,}  ({ev['Layer_B_proximate']['pct']}%)
  Layer C   Root-index linkage:              {ev['Layer_C_root_index']['count']:>8,}  ({ev['Layer_C_root_index']['pct']}%)

  RELIABILITY
  ───────────
  Grade A  {rel['Grade_A']['count']:>8,}  ({rel['Grade_A']['pct']}%)
  Grade B  {rel['Grade_B']['count']:>8,}  ({rel['Grade_B']['pct']}%)
  Grade C  {rel['Grade_C']['count']:>8,}  ({rel['Grade_C']['pct']}%)
  Grade D  {rel['Grade_D']['count']:>8,}  ({rel['Grade_D']['pct']}%)

  Processing time:              {elapsed:>9.1f} s

  OUTPUT FILES
  ────────────""")
        for p in paths.values():
            kb = p.stat().st_size / 1024
            sz = f"{kb/1024:.1f} MB" if kb > 1024 else f"{kb:.0f} KB"
            print(f"  {p.name:<48} {sz:>8}")
        print(f"\n{'═'*70}\n")


# ══════════════════════════════════════════════════════════════════════════════
# SECTION 11 — CLI  (auto-discovery when run without arguments)
# ══════════════════════════════════════════════════════════════════════════════

def _auto_discover() -> Tuple[Path, Path]:
    """
    When the script is placed next to arabic_pure.xml (or .xml.gz),
    detect both the input file and the output directory automatically.

    Search order for input:
      1. arabic_pure.xml.gz  (preferred — compressed)
      2. arabic_pure.xml     (uncompressed fallback)
    Both are looked up relative to the script's own directory.

    Output directory: <script_dir>/etym_output/
    """
    script_dir = Path(__file__).resolve().parent

    for candidate in ("arabic_pure.xml.gz", "arabic_pure.xml"):
        xml = script_dir / candidate
        if xml.exists():
            out = script_dir / "etym_output"
            return xml, out

    print(
        "ERROR: arabic_pure.xml or arabic_pure.xml.gz not found "
        f"next to this script ({script_dir}).\n"
        "Place the script in the same folder as the XML file, or use:\n"
        "  python wiketym_v1_0_0.py --input <file> --output <dir>",
        file=sys.stderr,
    )
    sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=(
            "Arabic Etymological Dictionary Builder v2.0\n"
            "Lemma-centric · three-layer etymology linkage\n\n"
            "ZERO-ARGUMENT MODE (recommended):\n"
            "  Place this script next to arabic_pure.xml[.gz] and run:\n"
            "    python wiketym_v1_0_0.py\n"
            "  Output is written to ./etym_output/ automatically."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Zero-argument — script auto-detects input next to itself
  python wiketym_v1_0_0.py

  # Quick test (first 3,000 lemmas only)
  python wiketym_v1_0_0.py --sample-only

  # Explicit paths
  python wiketym_v1_0_0.py \\
      --input  arabic_pure.xml.gz \\
      --output ./etym_output

  # Verbose logging
  python wiketym_v1_0_0.py --verbose
""",
    )
    ap.add_argument(
        "--input",
        default=None,
        help="Path to arabic_pure.xml or arabic_pure.xml.gz  "
             "(auto-detected if omitted)",
    )
    ap.add_argument(
        "--output",
        default=None,
        help="Output directory  (default: ./etym_output/ next to script)",
    )
    ap.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug-level logging",
    )
    ap.add_argument(
        "--sample-only",
        action="store_true",
        help="Process first 3,000 lemmas only (quick smoke-test)",
    )
    args = ap.parse_args()

    # ── Resolve input / output paths ──────────────────────────────────────
    if args.input is None and args.output is None:
        # Zero-argument mode: auto-discover
        xml, out = _auto_discover()
    else:
        if args.input is None:
            print("ERROR: --input is required when --output is specified.",
                  file=sys.stderr)
            sys.exit(1)
        xml = Path(args.input)
        out = Path(args.output) if args.output else Path(args.input).parent / "etym_output"

    if not xml.exists():
        print(f"ERROR: input file not found — {xml}", file=sys.stderr)
        sys.exit(1)

    print(f"  Input  : {xml}")
    print(f"  Output : {out}")
    print()

    Pipeline(xml, out, verbose=args.verbose).run(sample_only=args.sample_only)


if __name__ == "__main__":
    main()
