"""Fail CI unless the BookKeeper.Api assembly reaches 80% line coverage."""

import argparse
from xml.etree import ElementTree

MINIMUM = 80


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", help="Coverlet Cobertura XML report")
    args = parser.parse_args()
    try:
        report = ElementTree.parse(args.report).getroot()
        packages = [package.get("name") for package in report.findall("./packages/package")]
        covered = int(report.attrib["lines-covered"])
        total = int(report.attrib["lines-valid"])
        if report.tag != "coverage" or packages != ["BookKeeper.Api"] or not 0 <= covered <= total or total == 0:
            raise ValueError("expected nonempty coverage for only the BookKeeper.Api assembly")
        branches_covered = int(report.attrib["branches-covered"])
        branches_total = int(report.attrib["branches-valid"])
        if not 0 <= branches_covered <= branches_total or branches_total == 0:
            raise ValueError("expected nonempty branch coverage")
    except (OSError, ElementTree.ParseError, KeyError, ValueError) as error:
        parser.exit(1, f"Invalid API coverage report: {error}\n")

    line_percent = 100 * covered / total
    branch_percent = 100 * branches_covered / branches_total
    print(f"BookKeeper.Api line coverage: {line_percent:.2f}% ({covered}/{total}); minimum {MINIMUM}%.")
    print(f"BookKeeper.Api branch coverage: {branch_percent:.2f}% ({branches_covered}/{branches_total}); informational.")
    if 100 * covered < MINIMUM * total:
        parser.exit(1, f"BookKeeper.Api did not reach {MINIMUM}% line coverage.\n")


if __name__ == "__main__":
    main()
