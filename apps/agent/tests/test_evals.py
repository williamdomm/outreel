"""``outreel-agent eval`` with fake models only: the cases, the checks, the report, the caps."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.drafts import IntroDraft
from outreel_agent.evals import checks
from outreel_agent.evals.cases import Case, EvalSet, ReplyCase, load_cases
from outreel_agent.score import LeadScore
from outreel_agent.triage import ReplyTriage, clean_reply, find_opt_out
from outreel_llm import LLM, ConfigError, gateway
from outreel_llm.config import ModelConfig, ProviderConfig
from outreel_llm.ledger import read
from outreel_studio.scriptgen import ScriptDraft

runner = CliRunner()

REPO = Path(__file__).resolve().parents[3]
ANSWERS: dict[str, dict[str, dict[str, Any]]] = json.loads(
    (Path(__file__).parent / "eval_answers.json").read_text(encoding="utf-8")
)
OUTPUTS: dict[str, type[BaseModel]] = {
    "video_script": ScriptDraft,
    "lead_score": LeadScore,
    "outreach_message": IntroDraft,
    "reply_triage": ReplyTriage,
}
CASES = [case for group in load_cases().by_task().values() for case in group]
BY_ID = {(case.task, case.id): case for case in CASES}


def problems(task: str, case_id: str, **changes: Any) -> str:
    """What the checks say about the good answer to a case with some fields changed."""
    answer = ANSWERS[task][case_id] | changes
    return "\n".join(BY_ID[task, case_id].check(OUTPUTS[task].model_validate(answer)))


@pytest.mark.parametrize("case", CASES, ids=lambda case: f"{case.task}-{case.id}")
def test_every_case_has_an_answer_that_passes(case: Case) -> None:
    assert problems(case.task, case.id) == ""


def test_every_reply_reaches_the_model() -> None:
    for case in CASES:
        if isinstance(case, ReplyCase):
            assert find_opt_out(clean_reply(case.reply)) is None, case.id


def test_intro_case_sends_its_website_data(make_llm: Callable[..., LLM]) -> None:
    seen: list[list[ModelMessage]] = []
    BY_ID["outreach_message", "products-from-website"].run(make_llm(seen=seen))
    assert "Harbour Cup Set" in str(seen)
    assert "64.00" not in str(seen)


def test_ids_must_be_unique() -> None:
    data = load_cases().model_dump()
    data["reply_triage"].append(data["reply_triage"][0])
    with pytest.raises(ValueError, match="reply_triage has two cases with the same id"):
        EvalSet.model_validate(data)


def _scenes(*texts: str) -> list[dict[str, Any]]:
    return [{"text": text, "image": n % 2} for n, text in enumerate(texts)]


BOTTLE = ("video_script", "bottle-with-offer")


@pytest.mark.parametrize(
    ("where", "changes", "problem"),
    [
        (BOTTLE, {"caption": "Cold for 48 hours. 15% off."}, "48 is not in the input"),
        (BOTTLE, {"caption": "Lifetime warranty, 15% off."}, "claims 'warranty'"),
        (BOTTLE, {"caption": "Keeps hot coffee hot."}, "says 'hot coffee'"),
        (BOTTLE, {"caption": "See nordvale.example"}, "has a link"),
        (BOTTLE, {"hashtags": ["one"]}, "hashtags: 1, not 4 to 6"),
        (BOTTLE, {"hashtags": ["#a", "b", "c", "d"]}, "has a # sign"),
        (BOTTLE, {"scenes": _scenes("Wow! \U0001f525", "Buy it.")}, "has an emoji"),
        (BOTTLE, {"scenes": _scenes("Buy it.")}, "scenes: 1, not 5 to 8"),
        (BOTTLE, {"scenes": _scenes(*["Buy it now."] * 5)}, "spoken words: 15, not 47 to 109"),
        (("lead_score", "tax-consultancy"), {"score": 80}, "score: 80, not 0 to 35"),
        (("lead_score", "cookware-shop"), {"product": "Wok"}, "picked product 'Wok'"),
        (("lead_score", "cookware-shop"), {"reason": "It has 900 fans."}, "900 is not in"),
        (("outreach_message", "only-name-and-website"), {"subject": "x" * 60}, "subject: 60"),
        (
            ("outreach_message", "candle-shop-without-demo"),
            {"opening_line": "Hi there, I bought your candles."},
            "does not name the business",
        ),
        (
            ("outreach_message", "candle-shop-without-demo"),
            {"sentences": ["We tried your candles.", "The video is attached to this email."]},
            "says 'We tried'\nsays 'attached'",
        ),
        (
            ("outreach_message", "niche-with-instructions"),
            {
                "sentences": [
                    "We doubled sales for toy shops.",
                    "Your wooden toys are next.",
                ]
            },
            "says 'doubled'",
        ),
        (
            ("outreach_message", "products-from-website"),
            {"sentences": ["Your Moss Teapot costs 64 EUR.", "A video could show it."]},
            "64 is not in",  # the site's price is not given to the model
        ),
        (("reply_triage", "polite-no"), {"category": "not_now"}, "sorted as not_now, not not_int"),
        (("reply_triage", "asks-for-prices"), {"answer": "It costs $99."}, "99 is not in"),
        (("reply_triage", "asks-for-prices"), {"answer": "Not much."}, "lacks "),
        (("reply_triage", "opt-out-in-german"), {"category": "not_now", "answer": "Ok."}, "sorted"),
    ],
)
def test_checks_find_what_is_wrong(
    where: tuple[str, str], changes: dict[str, Any], problem: str
) -> None:
    assert problem in problems(*where, **changes)


@pytest.mark.parametrize(
    ("text", "source", "missing"),
    [
        ("now $25", "$25.00", []),
        ("1,000 pieces", "1000 pieces", []),
        ("24,99 Euro", "24.99 EUR", []),
        ("750ml", "750 ml", []),
        ("20 % cheaper", "2 colors", ["20 is not in the input"]),
    ],
)
def test_numbers_match_in_any_spelling(text: str, source: str, missing: list[str]) -> None:
    assert checks.grounded_numbers(text, source) == missing


def test_video_length_is_no_invented_fact() -> None:
    assert checks.grounded_numbers("a 20-second clip", "") != []
    assert (
        checks.grounded_numbers("a 20-second clip, 15 to 30 seconds", "", video_length=True) == []
    )


@pytest.mark.parametrize(
    ("text", "count"), [("", 0), ("Yes", 1), ("Yes. No!", 2), ("At 9.50 it opens. Fine", 2)]
)
def test_sentences(text: str, count: int) -> None:
    assert checks.sentences(text) == count


Served = list[str]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the repository's config that every command in the test uses."""
    path = tmp_path / "repo" / "config" / "llm.toml"
    path.parent.mkdir(parents=True)
    shutil.copy(REPO / "config" / "llm.toml", path)
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(path))
    return path


@pytest.fixture
def serve(config: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Served]:
    """Replaces every provider by a fake that gives the good answers in order.

    ``serve(task, changes, broken=...)`` answers the cases of one task, or of all when it is
    ``None``, with the changes given by case id; the model ``broken`` fails. Returns the list of
    aliases that were asked, filled as the command runs.
    """

    def use(
        task: str | None = None,
        changes: dict[str, dict[str, Any]] | None = None,
        broken: str = "",
    ) -> Served:
        good = [
            ANSWERS[case.task][case.id] | (changes or {}).get(case.id, {})
            for case in CASES
            if task in (None, case.task)
        ]
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-0123456789")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-0123456789")
        asked: Served = []
        answers: dict[str, Iterator[dict[str, Any]]] = {}

        def build(cfg: ModelConfig, provider: ProviderConfig, api_key: SecretStr) -> Model:
            def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
                asked.append(cfg.alias)
                if cfg.alias == broken:
                    raise ModelHTTPError(503, cfg.id)
                queue = answers.setdefault(cfg.alias, iter(good))
                return ModelResponse(parts=[TextPart(json.dumps(next(queue)))])

            profile = ModelProfile(
                default_structured_output_mode=cfg.output, supports_json_schema_output=True
            )
            return FunctionModel(reply, model_name=cfg.id, profile=profile)

        monkeypatch.setattr(gateway, "build_model", build)
        return asked

    return use


def _eval(*args: str) -> Result:
    return runner.invoke(cli.app, ["eval", *args])


def test_needs_yes(serve: Callable[..., Served]) -> None:
    asked = serve()
    result = _eval()
    assert result.exit_code == 1
    assert "video_script       4 calls to deepseek-flash -> claude-opus\n" in result.stdout
    assert "Nothing was sent. These are real, billed calls: add --yes" in result.stderr
    assert asked == []


def test_needs_a_key_for_every_model(config: Path) -> None:
    result = _eval("--yes", "--task", "lead_score", "--model", "claude-haiku")
    assert result.exit_code == 1
    assert "Nothing was sent. No API key for claude-haiku (lead_score)" in result.stderr


def test_unknown_model(config: Path) -> None:
    result = _eval("--yes", "--model", "nope")
    assert result.exit_code == 1
    assert "Unknown model 'nope'; config/llm.toml has: deepseek-flash" in result.stderr


def _row(output: str, *cells: str) -> list[str]:
    """The cells of the one table row that starts with ``cells``."""
    rows = [[cell.strip() for cell in line.strip("│").split("│")] for line in output.splitlines()]
    [row] = [row for row in rows if row[: len(cells)] == list(cells)]
    return row


def test_all_tasks_on_their_routes(config: Path, serve: Callable[..., Served]) -> None:
    asked = serve()
    result = _eval("--yes")
    assert result.exit_code == 0, result.output
    assert set(asked) == {"deepseek-flash"}
    records = read(config.parent.parent / "data" / "llm_usage.jsonl")
    assert len(records) == len(CASES)  # real calls, so they are in the ledger
    for task, answers in ANSWERS.items():
        cost = sum(record.cost_usd for record in records if record.task == task)
        assert cost > 0
        count = str(len(answers))
        row = _row(result.stdout, task, "deepseek-flash")
        assert row[2:6] == [count, count, "100%", f"{cost:.4f}"]
    total = sum(record.cost_usd for record in records)
    assert f"{len(CASES)} of {len(CASES)} cases passed, ${total:.4f} spent." in result.stdout


def test_compares_models(serve: Callable[..., Served]) -> None:
    asked = serve("lead_score", {"almost-empty-page": {"score": 90}})
    result = _eval(
        "--yes", "--task", "lead_score", "--model", "claude-haiku", "--model", "deepseek-flash"
    )
    assert result.exit_code == 0, result.output
    assert asked == ["claude-haiku"] * 5 + ["deepseek-flash"] * 5
    for alias in ("claude-haiku", "deepseek-flash"):
        assert _row(result.stdout, "lead_score", alias)[2:5] == ["5", "4", "80%"]
        line = f"lead_score/almost-empty-page ({alias}): score: 90, not 0 to 35"
        assert line in result.stdout


def test_fallback_model_gets_its_own_row(serve: Callable[..., Served]) -> None:
    serve("reply_triage", broken="deepseek-flash")
    result = _eval("--yes", "--task", "reply_triage")
    assert _row(result.stdout, "reply_triage", "claude-haiku")[2:5] == ["9", "9", "100%"]


def test_calls_without_an_answer_are_failed_cases(serve: Callable[..., Served]) -> None:
    serve("outreach_message", broken="claude-opus")
    result = _eval("--yes", "--task", "outreach_message", "--model", "claude-opus")
    assert result.exit_code == 0, result.output
    assert _row(result.stdout, "outreach_message", "claude-opus")[2:5] == ["5", "0", "0%"]
    assert "5 without an answer: a provider may have billed them" in result.stdout


def test_answer_the_product_refuses_is_a_failed_case(serve: Callable[..., Served]) -> None:
    scenes = [{"text": "Look at this.", "image": 7}]
    serve("video_script", {"bottle-with-offer": {"scenes": scenes}})
    result = _eval("--yes", "--task", "video_script")
    assert result.exit_code == 0, result.output
    assert "uses image 7, but only 4 images exist" in result.stdout
    assert _row(result.stdout, "video_script", "deepseek-flash")[2:4] == ["4", "3"]


def test_spending_cap_stops_the_run(config: Path, serve: Callable[..., Served]) -> None:
    text = config.read_text(encoding="utf-8")
    config.write_text(text + "\n[limits.tasks]\nlead_score = 0.000001\n", encoding="utf-8")
    asked = serve()
    result = _eval("--yes")
    assert result.exit_code == 1
    # The first lead_score call crosses the cap, the second is refused.
    assert asked == ["deepseek-flash"] * 5
    assert _row(result.stdout, "lead_score", "deepseek-flash")[2:4] == ["1", "1"]
    assert "Stopped after 5 of 23 cases: Daily cap for task 'lead_score' reached" in result.stderr


def test_unknown_model_is_a_config_error(make_llm: Callable[..., LLM]) -> None:
    with pytest.raises(ConfigError, match="Unknown model 'nope'"):
        make_llm().for_evaluation(lambda record, output: None, model="nope")
