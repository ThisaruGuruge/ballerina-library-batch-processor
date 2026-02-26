#!/usr/bin/env python3
"""
Converts the package-list.json output from extract-ballerina-package-details
(https://github.com/ThisaruGuruge/extract-ballerina-package-details)
into the keywords_list.json format expected by batch_pull_requests.py.

Workflow:
  1. Run extract-ballerina-package-details to produce {org}-package-list.json
  2. Run this script to convert it:
       python generate_keywords_list.py \\
           --input results/YYYY-MM-DD/ballerinax-package-list.json \\
           --output inputs/keywords_list.json

Input format (array of packages from Ballerina Central):
  [
    {
      "name": "github",
      "keywords": ["DevOps", "Area/DevOps", "Vendor/GitHub", "Type/Connector", ...]
    },
    ...
  ]

Output format (dict keyed by connector name, for batch_pull_requests.py):
  {
    "github": { "name": "github", "vendor": "GitHub", "area": "DevOps", "type": "Connector" },
    ...
  }

The dict key matches the last segment of the repository name used by batch_pull_requests.py,
e.g. "module-ballerinax-github".split("-")[-1] == "github".
"""

import argparse
import json
import sys


def extract_prefixed_value(keywords: list, prefix: str) -> str:
    """Return the value portion of the first keyword matching 'prefix/value', or ''."""
    for keyword in keywords:
        if keyword.startswith(prefix):
            return keyword[len(prefix):]
    return ""


def convert(package_list: list) -> dict:
    """
    Transform the package-list array into the keywords_list dict.

    Packages missing a Vendor/, Area/, or Type/ keyword will have an empty
    string for that field and will be skipped by update_keywords at runtime.
    """
    result = {}
    for package in package_list:
        name = package.get("name", "").strip()
        if not name:
            continue
        keywords = package.get("keywords", [])
        result[name] = {
            "name": name,
            "vendor": extract_prefixed_value(keywords, "Vendor/"),
            "area": extract_prefixed_value(keywords, "Area/"),
            "type": extract_prefixed_value(keywords, "Type/"),
        }
    return result


def main():
    parser = argparse.ArgumentParser(
        description=(
            "Convert extract-ballerina-package-details output to the "
            "keywords_list.json format used by batch_pull_requests.py."
        )
    )
    parser.add_argument(
        "--input", required=True,
        help="Path to {org}-package-list.json produced by extract-ballerina-package-details."
    )
    parser.add_argument(
        "--output", required=True,
        help="Path where the converted keywords_list.json will be written."
    )
    args = parser.parse_args()

    try:
        with open(args.input, "r", encoding="utf-8") as f:
            package_list = json.load(f)
    except FileNotFoundError:
        print(f"[ERROR] Input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"[ERROR] Failed to parse input JSON: {e}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(package_list, list):
        print(
            "[ERROR] Expected a JSON array at the top level. "
            "Make sure you are passing the package-list.json file, not keywords.json.",
            file=sys.stderr
        )
        sys.exit(1)

    keywords_list = convert(package_list)

    missing = [name for name, kw in keywords_list.items() if not any([kw["vendor"], kw["area"], kw["type"]])]
    if missing:
        print(f"[WARNING] {len(missing)} package(s) have no Vendor/, Area/, or Type/ keywords and will be skipped at runtime:")
        for name in missing:
            print(f"  - {name}")

    try:
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(keywords_list, f, indent=4, ensure_ascii=False)
            f.write("\n")
    except OSError as e:
        print(f"[ERROR] Failed to write output file: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"[SUCCESS] Converted {len(keywords_list)} connectors → {args.output}")


if __name__ == "__main__":
    main()
