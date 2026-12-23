"""The pre-battle guide: built from the lesson's own questions, empty when there is nothing."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException, status

from app.api.routes.content.lessons import get_lesson_guide
from app.services.content.course_content_service import CourseContentService
from scripts.lesson_guides import GuideBuilder


def _word(text: str) -> dict[str, Any]:
    return {
        "word": text, "ipa": "x", "meaning": f"{text} means", "example": f"A {text}.",
        "image": {"path": f"{text}.jpg"}, "audio_word": None,
    }


@pytest.fixture
def builder(tmp_path: Path) -> GuideBuilder:
    folder = tmp_path / "H_hoc_truoc_tran"
    folder.mkdir()
    (tmp_path / "G_dang_bai_khac").mkdir()
    tip = {"title": "t", "rule": "r", "signal": "", "examples": [], "mistakes": []}
    (folder / "meo.json").write_text(
        json.dumps([{**tip, "topic": t, "title": t} for t in ("can", "prep_dependent", "make_do")]),
        encoding="utf-8",
    )
    (folder / "cum_tu.json").write_text(
        json.dumps([
            {"id": "q1", "phrase": "good at", "meaning_vi": "giỏi về"},
            {"id": "q2", "phrase": "good at", "meaning_vi": "giỏi về"},
            {"id": "elsewhere", "phrase": "fond of", "meaning_vi": "thích"},
        ]),
        encoding="utf-8",
    )
    (folder / "tu_khong_hien.json").write_text(
        json.dumps({"reading": ["lead"], "word_choice": ["lead"]}), encoding="utf-8"
    )
    names = {
        "w1": ("leg", "A2"), "w2": ("fine", "B1"), "w3": ("river", "B2"),
        "w4": ("lead", "B2"), "w5": ("red", "A1"),
    }
    (tmp_path / "G_dang_bai_khac" / "tu_vung.json").write_text(
        json.dumps([{"id": key, "level": level} for key, (_, level) in names.items()]),
        encoding="utf-8",
    )
    return GuideBuilder(
        tmp_path,
        words={key: _word(text) for key, (text, _) in names.items()},
        vietnamese={key: {"meaning_vi": f"vi {key}", "example_vi": ""} for key in names},
        multiple_choice={
            "q1": {"options": ["leg", "fine", "lead", "red"], "answer": "leg"},
            "q2": {"options": ["make", "do"], "answer": "do"},
            "q3": {"options": ["made", "did"], "answer": "made"},
        },
        reading_texts={"r1": ("Which one?", "A fine leg by the rivers of lead.")},
    )


def _lesson(
    kind: str, topics: list[str], ids: list[str], fmt: str = "multiple_choice"
) -> dict[str, Any]:
    return {
        "kind": kind, "topics": topics, "level": "B1", "order": 1,
        "questions": [{"id": question_id, "format": fmt} for question_id in ids],
    }


def test_grammar_lesson_gets_the_tip_of_its_own_topic(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("grammar", ["can"], ["q1"]))
    assert guide is not None
    assert [tip.title for tip in guide.tips] == ["can"]
    assert guide.words == []


def test_word_lesson_cards_are_exactly_its_words(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("words", [], ["w2", "w1"], "picture"))
    assert guide is not None
    assert [card.text for card in guide.words] == ["fine", "leg"]


def test_phrases_come_only_from_the_lesson_and_are_not_repeated(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("vocabulary", ["prep_dependent"], ["q1", "q2"]))
    assert guide is not None
    assert [card.text for card in guide.words] == ["good at"]


def test_word_choice_shows_offered_words_worth_teaching_and_make_do(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("vocabulary", ["word_choice"], ["q1", "q2", "q3"]))
    assert guide is not None
    assert {card.text for card in guide.words} == {"leg", "fine"}
    assert [tip.title for tip in guide.tips] == ["make_do"]


def test_reading_words_are_in_the_text_and_not_below_the_level(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("reading", [], ["r1"], "reading"))
    assert guide is not None
    assert [card.text for card in guide.words] == ["fine", "river"]


def test_nothing_to_teach_means_no_guide(builder: GuideBuilder) -> None:
    assert builder.build(_lesson("vocabulary", ["word_choice"], ["q2"])) is None


class _Lessons:
    def __init__(self, exists: bool, content: dict[str, Any] | None = None) -> None:
        self.exists, self.content = exists, content

    async def get_by_id(self, lesson_id: str) -> object | None:
        return SimpleNamespace(id=lesson_id) if self.exists else None

    async def get_guide(self, _: str) -> object | None:
        return None if self.content is None else SimpleNamespace(content=self.content)


def _service(lessons: _Lessons) -> CourseContentService:
    return CourseContentService(None, None, lessons, None, None, None)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_route_returns_an_empty_guide_when_the_lesson_has_none() -> None:
    guide = await get_lesson_guide("l1", _service(_Lessons(exists=True)))
    assert (guide.lesson_id, guide.tips, guide.words) == ("l1", [], [])


@pytest.mark.asyncio
async def test_route_returns_the_stored_guide() -> None:
    content = {"tips": [], "words": [{"text": "leg", "meaning_vi": "chân"}]}
    guide = await get_lesson_guide("l1", _service(_Lessons(exists=True, content=content)))
    assert guide.words[0].meaning_vi == "chân"


@pytest.mark.asyncio
async def test_route_maps_a_missing_lesson_to_404() -> None:
    with pytest.raises(HTTPException) as raised:
        await get_lesson_guide("nope", _service(_Lessons(exists=False)))
    assert raised.value.status_code == status.HTTP_404_NOT_FOUND
