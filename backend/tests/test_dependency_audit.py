from datetime import date

import pytest

from tools.dependency_audit import audit_passes


def report(**changes):
    package = {
        "name": "pillow",
        "version": "13.0.0",
        "vulns": [{"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": []}],
    }
    package.update(changes)
    return {"dependencies": [package]}


BEFORE = date(2027, 1, 14)


def test_clean_audit_does_not_depend_on_exception():
    assert audit_passes(report(vulns=[]), 0, date(2027, 2, 1))


def test_exception_is_visible_and_expires_at_start_of_january_15(capsys):
    assert audit_passes(report(), 1, BEFORE)
    warning = capsys.readouterr().out
    assert "::warning::" in warning and "GHSA-rr9w-vmjp-9cg9" in warning
    assert not audit_passes(report(), 1, date(2027, 1, 15))


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "other"},
        {"version": "13.0.1"},
        {"skip_reason": "unavailable"},
        {"vulns": [{"id": "OTHER", "fix_versions": []}]},
        {"vulns": [{"id": "GHSA-rr9w-vmjp-9cg9", "fix_versions": ["13.0.1"]}]},
        {"vulns": [{"id": "GHSA-rr9w-vmjp-9cg9"}]},
    ],
)
def test_exception_is_narrow(changes):
    assert not audit_passes(report(**changes), 1, BEFORE)


def test_second_finding_blocks():
    result = report()
    result["dependencies"].append(
        {"name": "another", "version": "1", "vulns": [{"id": "SECOND", "fix_versions": []}]}
    )
    assert not audit_passes(result, 1, BEFORE)


@pytest.mark.parametrize(
    "data, code",
    [
        (report(), 2),
        (report(), 0),
        (report(vulns=[]), 1),
        ({}, 1),
        ({"dependencies": []}, 0),
        ({"dependencies": [{"name": "pillow"}]}, 1),
    ],
)
def test_audit_error_or_inconsistent_report_blocks(data, code):
    assert not audit_passes(data, code, BEFORE)
