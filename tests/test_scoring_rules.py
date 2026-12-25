"""Tests for the deterministic rules applied on top of the model's scores.

A December 2026 review of 20 live jobs found three ways the final score
misrepresented fit: senior roles with no stated years got the junior bonus
(a Senior Research Programmer reached 69), non-engineering roles scored as
matches on seniority defaults (a maintenance technician reached 41), and the
model's own total sometimes disagreed with its components (0 vs a sum of 28).

Run: python -m pytest tests/test_scoring_rules.py -q
"""

import importlib.util
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

os.environ.setdefault("SUPABASE_URL", "https://stub.supabase.co")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "stub-key")
os.environ.setdefault("OPENROUTER_API_KEY", "stub-key")
for name, attrs in (
    ("boto3", {"client": lambda *a, **k: None}),
    ("httpx", {"Client": object, "post": lambda *a, **k: None}),
    ("supabase", {"create_client": lambda *a, **k: None}),
):
    if name not in sys.modules:
        mod = types.ModuleType(name)
        for attr, value in attrs.items():
            setattr(mod, attr, value)
        sys.modules[name] = mod

if "scoring_handler" in sys.modules:
    handler = sys.modules["scoring_handler"]
else:
    _spec = importlib.util.spec_from_file_location(
        "scoring_handler", ROOT / "lambdas" / "scoring" / "handler.py"
    )
    handler = importlib.util.module_from_spec(_spec)
    sys.modules["scoring_handler"] = handler
    _spec.loader.exec_module(handler)

JOB = {"id": "j1", "title": "Software Engineer", "description": ""}


def result(**overrides):
    base = {
        "job_id": "j1",
        "score": 70,
        "role_fit": 30,
        "seniority_fit": 20,
        "stack_overlap": 12,
        "requirements_coverage": 8,
        "category": "Software & Engineering",
        "level": "mid",
        "min_years_experience": 3,  # adjustment 0, so sums read directly
    }
    base.update(overrides)
    return base


def test_total_comes_from_the_components_not_the_models_arithmetic():
    score, _, _ = handler.final_score(result(score=0), JOB)
    assert score == 70


def test_location_deduction_is_subtracted_from_the_components():
    score, _, _ = handler.final_score(result(location_deduction=30), JOB)
    assert score == 40


def test_components_are_clamped_to_their_rubric_ranges():
    score, _, _ = handler.final_score(
        result(role_fit=50, seniority_fit=-5, stack_overlap=20, requirements_coverage=15), JOB
    )
    assert score == 35 + 0 + 20 + 15


def test_falls_back_to_the_models_score_without_components():
    r = result(score=64)
    for key in ("role_fit", "seniority_fit", "stack_overlap", "requirements_coverage"):
        r.pop(key)
    score, _, _ = handler.final_score(r, JOB)
    assert score == 64


def test_returns_none_when_nothing_is_scorable():
    assert handler.final_score({"job_id": "j1", "score": "high"}, JOB) is None


def test_senior_roles_never_get_the_junior_bonus():
    score, min_years, adjustment = handler.final_score(
        result(level="senior", min_years_experience=0), JOB
    )
    assert (min_years, adjustment, score) == (0, 0, 70)


def test_senior_roles_keep_the_experience_penalty():
    _, _, adjustment = handler.final_score(result(level="senior", min_years_experience=5), JOB)
    assert adjustment == -18


def test_junior_roles_keep_the_bonus():
    score, _, adjustment = handler.final_score(result(level="entry", min_years_experience=0), JOB)
    assert (adjustment, score) == (3, 73)


def test_roles_outside_engineering_and_data_are_capped_below_a_match():
    score, _, _ = handler.final_score(
        result(category="Skilled Trades & Labor", role_fit=2, seniority_fit=30,
               stack_overlap=10, requirements_coverage=10, min_years_experience=0), JOB
    )
    assert score == handler.NON_TARGET_SCORE_CAP
    assert score < handler.MATCH_THRESHOLD


def test_data_and_analytics_roles_are_not_capped():
    score, _, _ = handler.final_score(result(category="Data & Analytics"), JOB)
    assert score == 70


def test_missing_category_is_not_capped():
    score, _, _ = handler.final_score(result(category=None), JOB)
    assert score == 70


def test_three_year_roles_sit_slightly_below_junior_roles():
    # About 2.5 years of experience: a 3-year ask is a small stretch, not a
    # mismatch, while 4+ years drops away quickly.
    adjust = handler.experience_adjustment
    assert adjust(0) > adjust(3) >= adjust(0) - 5
    assert adjust(3) - adjust(4) >= 5
    assert adjust(3) == 0


def test_low_role_fit_is_capped_below_the_matches():
    # AI code-evaluation contract: perfect stack and seniority, unwanted role.
    score, _, _ = handler.final_score(
        result(role_fit=14, seniority_fit=30, stack_overlap=19, requirements_coverage=14,
               min_years_experience=2), JOB
    )
    assert score == handler.LOW_ROLE_FIT_CAP


def test_role_fit_at_the_floor_is_not_capped():
    score, _, _ = handler.final_score(
        result(role_fit=15, seniority_fit=30, stack_overlap=19, requirements_coverage=14,
               min_years_experience=3), JOB
    )
    assert score == 78


def test_description_text_strips_html_and_keeps_structure():
    raw = ("<h2>About</h2><p>We build&nbsp;payments.</p>"
           "<h3>Requirements</h3><ul><li>3+ years of Python</li><li>SQL &amp; ETL</li></ul>"
           "<script>track()</script><p>Must be eligible to work in Canada.</p>")
    text = handler.description_text(raw)
    assert "<" not in text and "track()" not in text
    assert "- 3+ years of Python\n- SQL & ETL" in text
    assert "We build payments." in text
    assert text.endswith("Must be eligible to work in Canada.")


def test_description_text_decodes_double_encoded_html():
    assert handler.description_text("&lt;p&gt;Ab Initio &amp;amp; PL/SQL&lt;/p&gt;") == "Ab Initio & PL/SQL"


def test_description_text_keeps_plain_text_comparisons():
    assert handler.description_text("Experience: < 3 years or > 1 year") == "Experience: < 3 years or > 1 year"


def test_long_html_reaches_the_model_past_the_old_cut():
    filler = "<p class=\"posting-body-paragraph\" style=\"margin:0\">" + "x" * 80 + "</p>"
    raw = filler * 80 + "<p>Must be authorized to work in the US.</p>"
    block = handler.build_jobs_block([{"id": "j1", "title": "T", "company_name": "C", "description": raw}])
    assert len(raw) > 6000
    assert "Must be authorized to work in the US." in block


def test_years_fallback_reads_through_markup():
    job = {"description": "<li>At least <strong>4</strong> years of professional experience</li>"}
    assert handler.resolve_min_years({}, job) == 4
