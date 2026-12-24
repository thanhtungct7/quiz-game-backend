"""Replace the whole question content with the levelled learning path.

The path is authored in ``giao-viec-noi-dung/`` (see HUONG_DAN.md there):
``E_cap_do/lo_trinh.json`` lists the lessons in order, ten question ids each,
and every id is looked up in the file that owns it. Each lesson mixes question
formats -- multiple choice, true/false, word ordering -- around one topic.

``--replace`` deletes every course, unit, lesson, question and reading passage,
and with them (ON DELETE CASCADE) all progress, battles, mistakes and
remediations made in the old lessons. Accounts, levels, gold, items and duo
history stay. Delete and insert share one transaction, so a failure anywhere
leaves the database as it was. Without the flag nothing is written.

``--refresh`` updates the path already in the database without touching its
questions or anyone's progress: what is shown before each battle
(`lesson_guides`), what each question is about (`tags`, `review_key`, `typing_hint`), and the
list of grammar points (`grammar_points`).

Usage:
    python -m scripts.import_learning_path [--content DIR] [--replace | --refresh]
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path
from random import Random
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionFactory, engine
from app.models.content.challenge import Challenge, ChallengeDifficulty, ChallengeType
from app.models.content.challenge_option import ChallengeOption
from app.models.content.course import Course
from app.models.content.lesson import Lesson
from app.models.content.lesson_guide import LessonGuide
from app.models.content.passage import Passage
from app.models.content.topic import Topic
from app.models.content.unit import Unit
from app.models.game.skill import Skill
from app.models.progress.user_lesson_progress import UserLessonProgress
from app.models.pve.lesson_battle import LessonBattle
from app.models.review.grammar import GrammarPoint
from app.schemas.content.lesson_guide import GrammarTip
from app.services.game.catalog import ULTIMATES
from scripts.import_quiz_bank import (
    TOPIC_OF_KIND,
    correct_text_of,
    load_json,
    transform_reading_comprehension,
    transform_sentence_builder,
)
from scripts.import_vocab_deck import TOPIC_NAME as VOCAB_TOPIC
from scripts.import_vocab_deck import Word, build_question, load_words
from scripts.lesson_guides import GuideBuilder
from scripts.typing_hints import letters, typing_hint

CONTENT_DIR = Path(__file__).resolve().parents[2] / "giao-viec-noi-dung"
COURSE_TITLE = "Tiếng Anh từ A1 đến C1"
COURSE_IMAGE = "quiz-bank-cover.svg"
QUESTIONS_PER_LESSON = 10
WORDS_PER_GROUP = 10
BATCH_SIZE = 5000
SEED = 20261222

DIFFICULTY_OF_LEVEL = {
    "A1": ChallengeDifficulty.EASY,
    "A2": ChallengeDifficulty.EASY,
    "B1": ChallengeDifficulty.MEDIUM,
    "B2": ChallengeDifficulty.HARD,
    "C1": ChallengeDifficulty.HARD,
}
# How a multiple-choice id's prefix maps to the topics players already filter by.
KIND_OF_PREFIX = {
    "mc4": "mc4",
    "bs": "mc4",
    "explanations.mcq": "explanations",
    "explanations.common_error": "common_error",
    "explanations.find_error": "find_error",
}
CORRECT_VERSION_SUFFIX = ":dung"
VOCAB_FORMATS = ("picture", "definition", "example")
# Learnt one phrase or one word at a time, never as a grammar point.
LEXICAL_TOPICS = {"prep_dependent", "phrasal_verb", "word_choice"}

Row = dict[str, Any]


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_all(folder: Path) -> list[Row]:
    return [row for path in sorted(folder.glob("*.json")) for row in _load(path)]


def _option(text: str, correct: bool, image: str | None = None, audio: str | None = None) -> Row:
    return {"text": text, "correct": correct, "image_src": image, "audio_src": audio}


def _question(kind: ChallengeType, topic: str, text: str, explanation: str | None,
              options: list[Row], passage: Row | None = None) -> Row:
    return {
        "type": kind,
        "topic": topic,
        "question": text,
        "explanation": explanation,
        "options": options,
        "passage": passage,
    }


class ContentSource:
    """Every authored question, found by the format and id the path names it by."""

    def __init__(self, content: Path) -> None:
        self.lessons: list[Row] = _load(content / "E_cap_do" / "lo_trinh.json")
        self.topic_titles = {
            row["topic"]: row["title"] for row in _load(content / "E_cap_do" / "diem_ngu_phap.json")
        }
        self.multiple_choice = {
            row["id"]: row
            for row in (
                *_load_all(content / "A_phan_loai" / "dau_vao"),
                *_load(content / "F_cau_bo_sung" / "cau_moi.json"),
            )
        }
        for fix in _load(content / "E_cap_do" / "sua_chinh_ta.json"):
            self.multiple_choice[fix["id"]] |= {
                "options": fix["options"],
                "answer": fix["answer"],
            }
        self.true_false = {
            row["id"]: row for row in _load(content / "D_cau_dung_sai" / "ket_qua" / "cau_moi.json")
        }
        self.vietnamese = {
            row["id"]: row for row in _load_all(content / "C_nghia_tu_vung" / "ket_qua")
        }
        self.words = {f"eew:{word['note_id']}": word for word in load_words()}
        self.orders = {
            fields["source_ref"]: (fields, options)
            for fields, options in transform_sentence_builder(
                load_json("quiz_sentence_builder.json")
            )
        }
        self.reading = self._load_reading()
        self.topic_of = {
            row["id"]: row["topic"]
            for path in (
                "E_cap_do/cap_do_cau.json", "F_cau_bo_sung/cau_moi.json",
                "G_dang_bai_khac/ghep_cau.json",
            )
            for row in _load(content / path)
            if row.get("topic")
        }
        self.phrase_of = {
            row["id"]: row["phrase"] for row in _load(content / "H_hoc_truoc_tran" / "cum_tu.json")
        }
        self.guides = GuideBuilder(
            content,
            words=self.words,
            vietnamese=self.vietnamese,
            multiple_choice=self.multiple_choice,
            reading_texts={
                ref: (
                    " ".join([fields["question"], *(option["text"] for option in options)]),
                    passage["content"],
                )
                for ref, (fields, options, passage) in self.reading.items()
            },
        )
        self.grammar_points = _grammar_points(content, self.guides.tips)
        self.rng = Random(SEED)  # noqa: S311 -- laying out quiz options, not security

    def _load_reading(self) -> dict[str, tuple[Row, list[Row], Row]]:
        """Only the questions the path uses; the source files hold 97k of them."""
        wanted = {
            item["id"]
            for lesson in self.lessons
            for item in lesson["questions"]
            if item["format"] == "reading"
        }
        rows = [
            row
            for part in range(1, 6)
            for row in load_json(f"quiz_reading_comprehension_part{part}.json")
            if f"reading:{row['id']}" in wanted
        ]
        return {
            fields["source_ref"]: (fields, options, passage)
            for fields, options, passage in transform_reading_comprehension(rows)
        }

    def resolve(self, item: Row, group: Sequence[Word]) -> Row:
        """The full question behind one entry of a lesson.

        `group` is the ten words of a vocabulary lesson, which its wrong answers
        are drawn from.
        """
        question_id, question_format = item["id"], item["format"]
        if question_format == "multiple_choice":
            return self._multiple_choice(question_id)
        if question_format == "true_false":
            return self._true_false(question_id)
        if question_format == "order":
            fields, options = self.orders[question_id]
            return _question(
                ChallengeType.ORDER, TOPIC_OF_KIND["sentence_builder"],
                fields["question"], fields["explanation"],
                [_option(option["text"], True) for option in options],
            )
        if question_format == "reading":
            fields, options, passage = self.reading[question_id]
            return _question(
                ChallengeType.SELECT, TOPIC_OF_KIND["reading"],
                fields["question"], fields["explanation"],
                [_option(option["text"], option["correct"]) for option in options], passage,
            )
        if question_format in VOCAB_FORMATS:
            return self._vocabulary(question_id, question_format, group)
        raise ValueError(f"unknown format {question_format!r} for {question_id}")

    def subject(self, lesson: Row, item: Row) -> Row:
        """What one question is about: its `tags`, `review_key`, and
        `typing_hint` when its answer can also be typed.

        A review lesson mixes topics, so its questions carry their own; a
        true/false sentence there has none recorded.
        """
        question_id, question_format = item["id"], item["format"]
        if question_format in VOCAB_FORMATS:
            return {
                "tags": [question_format], "review_key": f"word:{question_id.split(':')[1]}",
                "typing_hint": self._word_hint(question_id) if question_format == "definition"
                else None,
            }
        topic = self.topic_of.get(question_id)
        if topic is None and lesson["topics"] and lesson["kind"] != "review":
            topic = lesson["topics"][0]
        key = None
        if question_id in self.phrase_of and topic in LEXICAL_TOPICS:
            key = f"phrase:{self.phrase_of[question_id]}"
        elif topic is not None and topic not in LEXICAL_TOPICS:
            key = f"grammar:{topic}"
        return {
            "tags": [question_format, *([topic] if topic else [])], "review_key": key,
            "typing_hint": self._choice_hint(question_id, key, topic)
            if question_format == "multiple_choice" else None,
        }

    def _word_hint(self, question_id: str) -> Row:
        return {
            "meaning_vi": self.vietnamese[question_id]["meaning_vi"],
            "pattern": letters(self.words[question_id]["word"], first=True),
        }

    def _choice_hint(self, question_id: str, key: str | None, topic: str | None) -> Row | None:
        if key is None or topic is None:
            return None
        row = self.multiple_choice[question_id]
        return typing_hint(
            row["question"], row["answer"], [o for o in row["options"] if o != row["answer"]],
            point=topic if key.startswith("grammar:") else None,
            title=self.topic_titles[topic],
        )

    def _multiple_choice(self, question_id: str) -> Row:
        row = self.multiple_choice[question_id]
        options = [_option(text, text == row["answer"]) for text in row["options"]]
        return _question(
            ChallengeType.SELECT, TOPIC_OF_KIND[KIND_OF_PREFIX[question_id.split(":", 1)[0]]],
            row["question"], row["explanation"] or None, options,
        )

    def _true_false(self, question_id: str) -> Row:
        """A sentence to judge. `tf:123:dung` shows the corrected version of a wrong one."""
        row = self.true_false[question_id.removesuffix(CORRECT_VERSION_SUFFIX)]
        shows_correct = question_id.endswith(CORRECT_VERSION_SUFFIX)
        right = shows_correct or row["error_type"] == "No_Error"
        reason = row["explanation_vi"]
        if not right:
            reason = f"Câu đúng: {row['corrected']} {reason}"
        return _question(
            ChallengeType.SELECT, TOPIC_OF_KIND["true_false"],
            row["corrected"] if right else row["sentence"], reason,
            [
                _option("Câu đúng ngữ pháp", right),
                _option("Câu sai ngữ pháp (có lỗi)", not right),
            ],
        )

    def _vocabulary(self, question_id: str, kind: str, group: Sequence[Word]) -> Row:
        built = build_question(self.words[question_id], kind, group, self.rng)
        meaning = self.vietnamese[question_id]
        return _question(
            ChallengeType.SELECT, VOCAB_TOPIC, built.question,
            f"{built.explanation} — Nghĩa: {meaning['meaning_vi']}. {meaning['example_vi']}",
            [_option(o.text, o.correct, o.image_src, o.audio_src) for o in built.options],
        )


def _check(where: str, question: Row) -> None:
    options = question["options"]
    correct = sum(option["correct"] for option in options)
    texts = {option["text"] for option in options}
    if not question["question"].strip():
        raise ValueError(f"{where}: empty question")
    if question["type"] is ChallengeType.ORDER:
        if len(options) < 2:
            raise ValueError(f"{where}: a sentence needs two words or more")
    elif correct != 1 or len(options) < 2 or len(texts) != len(options):
        raise ValueError(f"{where}: needs distinct options with exactly one correct")


def _unit_description(source: ContentSource, lessons: Sequence[Row]) -> str:
    titles = dict.fromkeys(
        source.topic_titles[topic]
        for lesson in lessons
        if lesson["kind"] == "grammar"
        for topic in lesson["topics"]
    )
    return ", ".join(list(titles)[:3]) or "Từ vựng, cụm từ và đọc hiểu"


def _source_ref(item: Row) -> str:
    is_vocabulary = item["format"] in VOCAB_FORMATS
    return f"{item['id']}:{item['format']}" if is_vocabulary else item["id"]


def _grammar_points(content: Path, tips: dict[str, GrammarTip]) -> list[Row]:
    return [
        {
            "review_key": f"grammar:{row['topic']}", "title": row["title"],
            "cefr_level": row["level"], "order_index": index,
            "tip": tips[row["topic"]].model_dump() if row["topic"] in tips else None,
        }
        for index, row in enumerate(_load(content / "E_cap_do" / "diem_ngu_phap.json"))
        if row["topic"] not in LEXICAL_TOPICS
    ]


def _guide_rows(source: ContentSource, lesson: Row, lesson_id: str) -> list[Row]:
    guide = source.guides.build(lesson)
    return [] if guide is None else [{"lesson_id": lesson_id, "content": guide.model_dump()}]


class Rows:
    """The rows to insert, parents first."""

    def __init__(self, source: ContentSource, topics: dict[str, str]) -> None:
        self.course_id = str(uuid4())
        self.units: list[Row] = []
        self.lessons: list[Row] = []
        self.guides: list[Row] = []
        self.passages: list[Row] = []
        self.challenges: list[Row] = []
        self.options: list[Row] = []
        self._passage_ids: dict[str, str] = {}
        self.formats: Counter[str] = Counter()

        for unit_order, (code, members) in enumerate(
            groupby(source.lessons, key=lambda lesson: lesson["unit"]), start=1
        ):
            lessons = list(members)
            level, number = code.split("-")
            unit_id = str(uuid4())
            self.units.append({
                "id": unit_id, "course_id": self.course_id, "order_index": unit_order,
                "title": f"{level} · Chặng {int(number)}",
                "description": _unit_description(source, lessons),
            })
            for lesson_order, lesson in enumerate(lessons, start=1):
                self._add_lesson(source, topics, unit_id, lesson_order, lesson)

    def _add_lesson(self, source: ContentSource, topics: dict[str, str], unit_id: str,
                    order_index: int, lesson: Row) -> None:
        lesson_id = str(uuid4())
        self.lessons.append({
            "id": lesson_id, "unit_id": unit_id, "title": lesson["title"],
            "order_index": order_index, "is_bank": False,
        })
        self.guides += _guide_rows(source, lesson, lesson_id)
        if len(lesson["questions"]) != QUESTIONS_PER_LESSON:
            raise ValueError(f"lesson {lesson['order']}: not {QUESTIONS_PER_LESSON} questions")
        group = (
            [source.words[item["id"]] for item in lesson["questions"]]
            if lesson["kind"] == "words" else []
        )
        for question_order, item in enumerate(lesson["questions"], start=1):
            question = source.resolve(item, group)
            _check(f"lesson {lesson['order']} / {item['id']}", question)
            self.formats[item["format"]] += 1
            challenge_id = str(uuid4())
            self.challenges.append({
                "id": challenge_id, "lesson_id": lesson_id, "type": question["type"],
                "question": question["question"], "explanation": question["explanation"],
                "difficulty": DIFFICULTY_OF_LEVEL[lesson["level"]], "order_index": question_order,
                "topic_id": topics[question["topic"]],
                "passage_id": self._passage_id(question["passage"]),
                "source_ref": _source_ref(item),
                "correct_text": correct_text_of(question["options"]),
                **source.subject(lesson, item),
                "cefr_level": lesson["level"], "toeic_band": None, "toeic_min_score": None,
            })
            self.options += [
                {"id": str(uuid4()), "challenge_id": challenge_id, "order_index": index, **option}
                for index, option in enumerate(question["options"], start=1)
            ]

    def _passage_id(self, passage: Row | None) -> str | None:
        if passage is None:
            return None
        ref = passage["source_ref"]
        if ref not in self._passage_ids:
            self._passage_ids[ref] = str(uuid4())
            self.passages.append({"id": self._passage_ids[ref], **passage})
        return self._passage_ids[ref]


async def _topic_ids(session: AsyncSession) -> dict[str, str]:
    """Topic rows are kept: duo matches point at them and players filter by them."""
    names = [*TOPIC_OF_KIND.values(), VOCAB_TOPIC]
    found = {row.name: row.id for row in await session.execute(select(Topic.name, Topic.id))}
    missing = [{"id": str(uuid4()), "name": name} for name in names if name not in found]
    if missing:
        await session.execute(insert(Topic), missing)
        found |= {row["name"]: row["id"] for row in missing}
    return found


async def _insert(session: AsyncSession, model: type[Any], rows: list[Row]) -> None:
    for start in range(0, len(rows), BATCH_SIZE):
        await session.execute(insert(model), rows[start : start + BATCH_SIZE])


async def _count(session: AsyncSession, model: type[Any]) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def _write_grammar_points(session: AsyncSession, source: ContentSource) -> None:
    await session.execute(delete(GrammarPoint))
    await _insert(session, GrammarPoint, source.grammar_points)


async def _refresh(session: AsyncSession, source: ContentSource) -> None:
    """Match the authored path to the stored one by position, checking every
    title and every question's source."""
    stored = (
        await session.execute(
            select(Lesson.id, Lesson.title)
            .join(Unit, Lesson.unit_id == Unit.id)
            .where(Lesson.is_bank.is_(False))
            .order_by(Unit.order_index, Lesson.order_index)
        )
    ).all()
    if [row.title for row in stored] != [lesson["title"] for lesson in source.lessons]:
        raise SystemExit("The path in the database is not the authored one. Use --replace.")
    guides = [
        row
        for lesson, target in zip(source.lessons, stored, strict=True)
        for row in _guide_rows(source, lesson, target.id)
    ]
    challenges = {
        (row.lesson_id, row.order_index): row
        for row in await session.execute(
            select(
                Challenge.id, Challenge.lesson_id, Challenge.order_index, Challenge.source_ref
            )
        )
    }
    subjects: list[Row] = []
    for lesson, target in zip(source.lessons, stored, strict=True):
        for order, item in enumerate(lesson["questions"], start=1):
            challenge = challenges[target.id, order]
            if challenge.source_ref != _source_ref(item):
                raise SystemExit(f"{target.title}, question {order} is not the authored one.")
            subjects.append({"id": challenge.id, **source.subject(lesson, item)})
    await session.execute(delete(LessonGuide))
    await _insert(session, LessonGuide, guides)
    await _write_grammar_points(session, source)
    for start in range(0, len(subjects), BATCH_SIZE):
        await session.execute(update(Challenge), subjects[start : start + BATCH_SIZE])
    await session.commit()
    keyed = sum(row["review_key"] is not None for row in subjects)
    print(
        f"Wrote {len(guides)} guides for {len(stored)} lessons; "
        f"{keyed} of {len(subjects)} questions can be reviewed by subject, "
        f"{sum(row['typing_hint'] is not None for row in subjects)} by typing."
    )


async def main(content: Path, replace: bool, refresh: bool) -> None:
    source = ContentSource(content)
    try:
        async with AsyncSessionFactory() as session:
            if refresh:
                await _refresh(session, source)
                return
            topics = await _topic_ids(session)
            rows = Rows(source, topics)
            print("To be deleted: " + ", ".join([
                f"{await _count(session, model)} {model.__tablename__}"
                for model in (Unit, Lesson, Challenge, Passage, UserLessonProgress, LessonBattle)
            ]))
            print(
                f"To be added: {len(rows.units)} units, {len(rows.lessons)} lessons, "
                f"{len(rows.challenges)} challenges, {len(rows.passages)} passages; "
                f"{dict(rows.formats)}"
            )
            if not replace:
                await session.rollback()
                print("Dry run, nothing written. Pass --replace to do it.")
                return

            await session.execute(delete(Course))
            await session.execute(delete(Passage))
            await session.execute(
                insert(Course),
                [{"id": rows.course_id, "title": COURSE_TITLE, "image_src": COURSE_IMAGE}],
            )
            await _insert(session, Unit, rows.units)
            await _insert(session, Lesson, rows.lessons)
            await _insert(session, LessonGuide, rows.guides)
            await _write_grammar_points(session, source)
            await _insert(session, Passage, rows.passages)
            await _insert(session, Challenge, rows.challenges)
            await _insert(session, ChallengeOption, rows.options)
            # The ultimates unlock on the first units, which have just been replaced.
            for ultimate, unit in zip(ULTIMATES, rows.units, strict=False):
                await session.execute(
                    update(Skill)
                    .where(Skill.code == ultimate.code)
                    .values(unlock_unit_id=unit["id"])
                )
            await session.commit()
            print("Done.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--content", type=Path, default=CONTENT_DIR)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--refresh", action="store_true",
        help="Update guides and question subjects only; progress is kept.",
    )
    mode.add_argument(
        "--replace", action="store_true", help="Delete the old content and import the path."
    )
    args = parser.parse_args()
    asyncio.run(main(args.content, args.replace, args.refresh))
