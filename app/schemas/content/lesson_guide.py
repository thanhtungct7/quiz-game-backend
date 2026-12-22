from pydantic import BaseModel, Field


class GuideExample(BaseModel):
    en: str
    vi: str


class GuideMistake(BaseModel):
    wrong: str
    right: str
    why: str


class GrammarTip(BaseModel):
    title: str
    rule: str
    signal: str = ""
    examples: list[GuideExample] = Field(default_factory=list)
    mistakes: list[GuideMistake] = Field(default_factory=list)


class WordCard(BaseModel):
    """One word or fixed phrase the battle asks about."""

    text: str
    meaning_vi: str
    ipa: str | None = None
    meaning_en: str | None = None
    example: str | None = None
    example_vi: str | None = None
    image_src: str | None = None
    audio_src: str | None = None


class LessonGuideContent(BaseModel):
    tips: list[GrammarTip] = Field(default_factory=list)
    words: list[WordCard] = Field(default_factory=list)


class LessonGuideRead(LessonGuideContent):
    """Both lists empty means there is nothing to teach: go straight to the battle."""

    lesson_id: str
