"""Run pip-audit in CI with one temporary, version-specific exception."""

import json
import subprocess
import sys
from datetime import UTC, date, datetime

ADVISORY = "GHSA-rr9w-vmjp-9cg9"
EXPIRES = date(2027, 1, 15)


def audit_passes(report: dict, returncode: int, today: date) -> bool:
    packages = report.get("dependencies")
    if returncode not in (0, 1) or not isinstance(packages, list) or not packages:
        return False

    findings = []
    for package in packages:
        if "skip_reason" in package or not isinstance(package.get("vulns"), list):
            return False
        for issue in package["vulns"]:
            finding = (package["name"], package["version"], issue["id"], issue.get("fix_versions"))
            findings.append(finding)
            print("Finding:", *finding)

    if not findings:
        return returncode == 0
    if returncode == 1 and today < EXPIRES and findings == [("pillow", "13.0.0", ADVISORY, [])]:
        print(
            f"::warning::Pillow 13.0.0 {ADVISORY} has no listed fix. "
            f"Exception expires {EXPIRES} UTC. See docs/CI_RECOVERY.md."
        )
        return True
    return False


def main(requirements: str) -> int:
    result = subprocess.run(
        [
            "uvx",
            "pip-audit==2.9.0",
            "--strict",
            "--no-deps",
            "--disable-pip",
            "-r",
            requirements,
            "--format",
            "json",
        ],
        stdout=subprocess.PIPE,
        check=False,
    )
    # Invalid JSON or a missing field must stop the job, just like a scanner error.
    report = json.loads(result.stdout)
    return 0 if audit_passes(report, result.returncode, datetime.now(UTC).date()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
