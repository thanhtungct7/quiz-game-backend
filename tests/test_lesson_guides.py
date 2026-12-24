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

def test_grammar_lesson_gets_the_tip_of_its_own_topic(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("grammar", ["can"], ["q1"]))
    assert guide is not None
    assert [tip.title for tip in guide.tips] == ["can"]
    assert guide.words == []
def test_word_choice_shows_offered_words_worth_teaching_and_make_do(builder: GuideBuilder) -> None:
    guide = builder.build(_lesson("vocabulary", ["word_choice"], ["q1", "q2", "q3"]))
    assert guide is not None
    assert {card.text for card in guide.words} == {"leg", "fine"}
    assert [tip.title for tip in guide.tips] == ["make_do"]


class _Lessons:
    def __init__(self, exists: bool, content: dict[str, Any] | None = None) -> None:
        self.exists, self.content = exists, content

    async def get_by_id(self, lesson_id: str) -> object | None:
        return SimpleNamespace(id=lesson_id) if self.exists else None

    async def get_guide(self, _: str) -> object | None:
        return None if self.content is None else SimpleNamespace(content=self.content)


@pytest.mark.asyncio
async def test_route_returns_the_stored_guide() -> None:
    content = {"tips": [], "words": [{"text": "leg", "meaning_vi": "chân"}]}
    guide = await get_lesson_guide("l1", _service(_Lessons(exists=True, content=content)))
    assert guide.words[0].meaning_vi == "chân"
