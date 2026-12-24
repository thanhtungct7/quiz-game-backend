"""Build what a learner sees before each battle, out of that battle's own questions.

- grammar and review lessons: the tip of every grammar point they ask about;
- word lessons: a card for each of the ten words;
- preposition / phrasal verb lessons: the phrases their questions turn on;
- word-choice lessons: words that appear among the answers offered;
- reading lessons: words that appear in the passages and questions.

A lesson none of this applies to gets None, and the app goes straight to battle.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from random import Random
from typing import Any

from app.schemas.content.lesson_guide import GrammarTip, LessonGuideContent, WordCard

LEVELS = ("A1", "A2", "B1", "B2", "C1")
MAX_WORDS = 8
MIN_LOOSE_WORDS = 2
PHRASE_TOPICS = {"prep_dependent", "phrasal_verb"}
WORD_CHOICE_TOPIC = "word_choice"
MAKE_DO_TOPIC = "make_do"
MAKE_FORMS = {"make", "makes", "made", "making"}
DO_FORMS = {"do", "does", "did", "done", "doing"}

# (ending, what it replaces) for the regular inflections, longest first.
INFLECTIONS = (
    ("ies", "y"), ("ied", "y"), ("ing", ""), ("ing", "e"), ("es", ""), ("ed", ""), ("ed", "e"),
    ("s", ""),
)
MIN_STEM = 3

Row = dict[str, Any]


def _base_forms(token: str) -> list[str]:
    """The token itself, then what it could be a regular inflection of."""
    forms = [token]
    for ending, replacement in INFLECTIONS:
        stem = token.removesuffix(ending)
        if stem == token or len(stem) < MIN_STEM:
            continue
        forms.append(stem + replacement)
    return forms


class GuideBuilder:
    def __init__(
        self,
        content: Path,
        *,
        words: dict[str, Row],
        vietnamese: dict[str, Row],
        multiple_choice: dict[str, Row],
        reading_texts: dict[str, tuple[str, str]],
    ) -> None:
        """`reading_texts` maps a reading id to (question with its options, passage)."""
        folder = content / "H_hoc_truoc_tran"
        levels = json.loads(
            (content / "G_dang_bai_khac" / "tu_vung.json").read_text(encoding="utf-8")
        )
        self.level_of = {row["id"]: LEVELS.index(row["level"]) for row in levels}
        self.words = words
        self.id_of_text: dict[str, str] = {}
        for word_id, word in words.items():
            self.id_of_text.setdefault(word["word"].lower(), word_id)

    def build(self, lesson: Row) -> LessonGuideContent | None:
        kind = lesson["kind"]
        tips = [self.tips[topic] for topic in lesson["topics"] if topic in self.tips]
        words: list[WordCard] = []
        if kind == "words":
            words = [self._card(item["id"]) for item in lesson["questions"]]
        elif kind == "reading":
            words = self._reading_words(lesson)
        if not tips and not words:
            return None
        return LessonGuideContent(tips=tips, words=words)

    def _card(self, word_id: str) -> WordCard:
        word, vietnamese = self.words[word_id], self.vietnamese[word_id]
        return WordCard(
            text=word["word"],
            meaning_vi=vietnamese["meaning_vi"],
            ipa=word["ipa"] or None,
            meaning_en=word["meaning"] or None,
            example=word["example"] or None,
            example_vi=vietnamese["example_vi"] or None,
            image_src=word["image"]["path"] if word["image"] else None,
            audio_src=word["audio_word"]["path"] if word["audio_word"] else None,
        )

    def _phrases(self, lesson: Row) -> list[WordCard]:
        cards = {
            card.text: card
            for item in lesson["questions"]
            if (card := self.phrases.get(item["id"])) is not None
        }
        return list(cards.values())

    def _offered_words(self, lesson: Row) -> list[WordCard]:
        """Words among the options, right and wrong alike and out of question
        order, so the cards explain the choices without marking the answers.
        Words more than one level below the lesson are taken as known."""
        answers: list[str] = []
        others: list[str] = []
        chosen = list(dict.fromkeys([*answers, *others]))[:MAX_WORDS]
        if len(chosen) < MIN_LOOSE_WORDS:
            return []
        Random(lesson["order"]).shuffle(chosen)  # noqa: S311 -- display order
        return [self._card(word_id) for word_id in chosen]

    def _reading_words(self, lesson: Row) -> list[WordCard]:
        """Words at the lesson's level or above, those in the questions first."""
        floor = LEVELS.index(lesson["level"])
        questions, passages = zip(
            *(self.reading_texts[item["id"]] for item in lesson["questions"]), strict=True
        )
        found: list[str] = []
        for text in (" ".join(questions), " ".join(dict.fromkeys(passages))):
            for token in re.findall(r"[A-Za-z]+", text):
                word_id = next(
                    (
                        self.id_of_text[form]
                        for form in _base_forms(token.lower())
                        if form in self.id_of_text
                    ),
                    None,
                )
                if word_id is not None and self._teaches(word_id, "reading", floor):
                    found.append(word_id)
        chosen = list(dict.fromkeys(found))[:MAX_WORDS]
        return [self._card(word_id) for word_id in chosen] if len(chosen) >= MIN_LOOSE_WORDS else []
