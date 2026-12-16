"""Sandboxed scoring expressions. BUILD_PLAN §5.4.

Framework authors are trusted staff, but the sandbox stops an authoring mistake
becoming remote code execution.
"""

import pytest

from apps.scoring.evaluator import ExpressionError, evaluate, evaluate_bool, render_template

PAYLOAD = {
    "coverage_pct": 39.0,
    "total_users": 250,
    "admins_without_mfa": 3,
    "organization": {"country_code": "KE"},
    "accounts": [{"name": "a"}, {"name": "b"}],
}


def test_simple_comparison():
    assert evaluate_bool("coverage_pct < 50", PAYLOAD) is True
    assert evaluate_bool("coverage_pct > 50", PAYLOAD) is False


def test_boolean_composition():
    assert evaluate_bool("coverage_pct < 50 and admins_without_mfa > 0", PAYLOAD) is True


def test_nested_access_via_flattening():
    assert evaluate("organization_country_code", PAYLOAD) == "KE"


def test_nested_access_via_get():
    assert evaluate('get(payload, "organization.country_code")', PAYLOAD) == "KE"


def test_whitelisted_helpers():
    assert evaluate("len(accounts)", PAYLOAD) == 2
    assert evaluate("pct(admins_without_mfa, total_users)", PAYLOAD) == 1.2


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo pwned')",
        "open('/etc/passwd').read()",
        "().__class__.__bases__[0].__subclasses__()",
        "eval('1+1')",
        "exec('x=1')",
        "globals()",
        "getattr(payload, 'items')",
    ],
)
def test_dangerous_expressions_are_refused(expression):
    with pytest.raises(ExpressionError):
        evaluate(expression, PAYLOAD)


def test_missing_key_raises_rather_than_silently_passing():
    """A skipped collector must not be scored as a pass."""
    with pytest.raises(ExpressionError):
        evaluate("nonexistent_key > 0", PAYLOAD)


def test_empty_expression_is_refused():
    with pytest.raises(ExpressionError):
        evaluate("", PAYLOAD)


def test_render_template_substitutes_payload_values():
    rendered = render_template("Only {coverage_pct}% of {total_users} users are enrolled.", PAYLOAD)
    assert rendered == "Only 39.0% of 250 users are enrolled."


def test_render_template_leaves_unknown_placeholders_intact():
    """Better a visible placeholder in review than a silently wrong number."""
    assert render_template("{unknown_key} users", PAYLOAD) == "{unknown_key} users"
