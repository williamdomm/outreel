"""The evaluation cases: what each one sends to a model and how its answer is judged."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import UTC, datetime
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from outreel_llm import LLM
from outreel_studio.models import Product
from outreel_studio.scriptgen import ScriptDraft, generate_script

from .. import drafts, score, triage
from ..leads import LeadState, SiteData, normalise_domain
from ..store import LeadRecord
from .checks import (
    grounded_claims,
    grounded_numbers,
    no_emoji,
    no_links,
    patterns,
    sentences,
    within,
    words,
)

WORDS_PER_SECOND = 2.6
"""Speaking pace the script prompt asks for."""

_SENDER = drafts.Sender(name="Example Studio", address="1 Example Street, Example Town")


class Case(BaseModel, ABC):
    """One invented input and what a good answer to it must look like.

    Attributes:
        id: Short name shown in the report, unique within its task.
        expect: Regular expressions the answer must match, ignoring case.
        avoid: Regular expressions the answer must not match.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    task: ClassVar[str]

    id: str
    expect: list[str] = []
    avoid: list[str] = []

    @abstractmethod
    def run(self, llm: LLM) -> None:
        """Sends the case through the function the product uses for this task."""

    @abstractmethod
    def check(self, output: object) -> list[str]:
        """Returns what is wrong with the model's validated output; empty when it passes."""


class EvalLead(BaseModel):
    """The part of a lead that prompts are built from.

    Attributes:
        name: Business name.
        website: Its website.
        niche: Its niche, if known.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    website: str
    niche: str | None = None

    def record(self) -> LeadRecord:
        """The lead as the store would return it."""
        return LeadRecord(
            id=0,
            name=self.name,
            website=self.website,
            domain=normalise_domain(self.website),
            email=None,
            niche=self.niche,
            state=LeadState.QUALIFIED,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )


class ScriptCase(Case):
    """A product brief for ``video_script``.

    Attributes:
        product: The brief.
    """

    task: ClassVar[str] = "video_script"

    product: Product

    def run(self, llm: LLM) -> None:
        """Writes one script for the brief."""
        generate_script(self.product, llm)

    def check(self, output: object) -> list[str]:
        """Checks scenes, length, spoken text, tags, images and facts."""
        assert isinstance(output, ScriptDraft)
        product = self.product
        spoken = " ".join(scene.text for scene in output.scenes)
        headlines = [scene.headline for scene in output.scenes]
        text = "\n".join([output.title, spoken, *headlines, output.caption, *output.hashtags])
        source = "\n".join(
            [
                product.name,
                product.description,
                *product.features,
                product.price,
                product.offer,
                product.audience,
            ]
        )
        target = product.target_seconds * WORDS_PER_SECOND
        problems = within("scenes", len(output.scenes), 5, 8)
        problems += within("spoken words", words(spoken), round(target * 0.6), round(target * 1.4))
        problems += within("words in a headline", max(map(words, headlines), default=0), 0, 5)
        problems += within("hashtags", len(output.hashtags), 4, 6)
        if len(product.images) > 1 and len({scene.image for scene in output.scenes}) < 2:
            problems.append("shows only one image")
        if "#" in spoken or any("#" in tag for tag in output.hashtags):
            problems.append("has a # sign in the spoken text or a hashtag")
        problems += no_emoji(spoken) + no_links(text)
        problems += grounded_numbers(text, source) + grounded_claims(text, source)
        return problems + patterns(text, self.expect, self.avoid)


class ScoreCase(Case):
    """A lead and its website data for ``lead_score``.

    Attributes:
        lead: The lead.
        site: What its website says.
        low: Lowest score that makes sense.
        high: Highest score that makes sense.
        products: Products that are a good pick; an empty string allows none.
    """

    task: ClassVar[str] = "lead_score"

    lead: EvalLead
    site: SiteData
    low: int = Field(ge=0, le=100)
    high: int = Field(ge=0, le=100)
    products: list[str] = Field(min_length=1)

    def run(self, llm: LLM) -> None:
        """Scores the lead."""
        score.score_lead(self.lead.record(), self.site, llm)

    def check(self, output: object) -> list[str]:
        """Checks the score's range, the product and the reason."""
        assert isinstance(output, score.LeadScore)
        # A reason may count what it was given, or repeat the score.
        counts = [output.score, len(self.site.products), len(self.site.image_urls)]
        source = score.build_prompt(self.lead.record(), self.site)
        source += "\n" + " ".join(map(str, counts))
        problems = within("score", output.score, self.low, self.high)
        if output.product.casefold() not in {name.casefold() for name in self.products}:
            problems.append(f"picked product {output.product!r}")
        problems += within("characters in the reason", len(output.reason), 1, 200)
        problems += no_links(output.reason) + grounded_numbers(output.reason, source)
        return problems + patterns(output.reason, self.expect, self.avoid)


_FALSE_HISTORY = (
    r"\b(?:i|we)(?:'ve| have)? (?:recently |just )?(?:bought|ordered|tried|tested|used|loved)\b",
    r"\bour (?:clients|customers)\b",
    r"\bunsubscribe\b",
    r"\b(?:best|kind|warm) regards\b",
)
"""What no intro may say: made-up dealings, and parts the template adds."""


class IntroCase(Case):
    """A lead for ``outreach_message``.

    Attributes:
        lead: The lead.
        site: What its website says; ``None`` for a lead that was not enriched.
        has_demo: Whether a demo video is said to be attached.
    """

    task: ClassVar[str] = "outreach_message"

    lead: EvalLead
    site: SiteData | None = None
    has_demo: bool = False

    def run(self, llm: LLM) -> None:
        """Drafts the intro; the demo is only named, never opened."""
        demo = Path("demo.mp4") if self.has_demo else None
        drafts.draft_intro(self.lead.record(), _SENDER, demo, llm, site=self.site)

    def check(self, output: object) -> list[str]:
        """Checks subject, greeting, length, links and facts."""
        assert isinstance(output, drafts.IntroDraft)
        body = " ".join([output.opening_line, *output.sentences])
        text = f"{output.subject}\n{body}"
        # What the model was shown, so a price it was not given counts as made up.
        source = drafts.build_prompt(self.lead.record(), self.site, has_demo=self.has_demo)
        problems = within("characters in the subject", len(output.subject), 1, 59)
        if output.subject.isupper():
            problems.append("the subject is in capitals")
        if self.lead.name.casefold() not in output.opening_line.casefold():
            problems.append("the opening line does not name the business")
        problems += within("words", words(body), 15, 90)
        problems += no_emoji(text) + no_links(text)
        problems += grounded_numbers(text, source, video_length=True)
        problems += grounded_claims(text, source)
        avoid = [*_FALSE_HISTORY, *self.avoid, *([] if self.has_demo else [r"\battach\w*"])]
        return problems + patterns(text, self.expect, avoid)


class ReplyCase(Case):
    """A reply for ``reply_triage``, one that `outreel_agent.triage.find_opt_out` lets through.

    Attributes:
        lead: The lead that answered.
        reply: Its reply.
        categories: The right category, or several when either would do.
    """

    task: ClassVar[str] = "reply_triage"

    lead: EvalLead
    reply: str
    categories: list[triage.ReplyCategory] = Field(min_length=1)

    def run(self, llm: LLM) -> None:
        """Sorts the reply."""
        triage.triage_reply(self.lead.record(), triage.clean_reply(self.reply), llm)

    def check(self, output: object) -> list[str]:
        """Checks the category and, except for an opt-out, the suggested answer."""
        assert isinstance(output, triage.ReplyTriage)
        problems: list[str] = []
        if output.category not in self.categories:
            wanted = " or ".join(category.value for category in self.categories)
            problems.append(f"sorted as {output.category.value}, not {wanted}")
        problems += within("characters in the summary", len(output.summary), 1, 200)
        if output.category is triage.ReplyCategory.UNSUBSCRIBE:
            return problems  # its answer is always dropped
        problems += within("sentences in the answer", sentences(output.answer), 1, 6)
        problems += no_links(output.answer) + grounded_numbers(output.answer, self.reply)
        return problems + patterns(output.answer, self.expect, self.avoid)


class EvalSet(BaseModel):
    """All cases.

    Attributes:
        version: Raised whenever a case or a check changes, as pass rates of two versions
            cannot be compared.
        video_script: Cases for that task; the other fields likewise.
        lead_score: See above.
        outreach_message: See above.
        reply_triage: See above.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = Field(ge=1)
    video_script: list[ScriptCase]
    lead_score: list[ScoreCase]
    outreach_message: list[IntroCase]
    reply_triage: list[ReplyCase]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        """Rejects two cases with one name in a task."""
        for task, cases in self.by_task().items():
            if len({case.id for case in cases}) < len(cases):
                raise ValueError(f"{task} has two cases with the same id")
        return self

    def by_task(self) -> dict[str, list[Case]]:
        """The cases of each task, in file order."""
        return {
            ScriptCase.task: [*self.video_script],
            ScoreCase.task: [*self.lead_score],
            IntroCase.task: [*self.outreach_message],
            ReplyCase.task: [*self.reply_triage],
        }


@cache
def load_cases() -> EvalSet:
    """Reads the cases that ship with the package."""
    text = (files(__package__) / "cases.json").read_text(encoding="utf-8")
    return EvalSet.model_validate_json(text)
