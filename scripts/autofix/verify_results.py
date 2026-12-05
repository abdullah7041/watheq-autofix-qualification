"""Compare the same Vitest cases across network-isolated verification stages."""
import json
import stat
import sys
from pathlib import Path


def cases(report, test_path):
    path = Path(report)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 2_000_000:
        raise ValueError("Expected a bounded, regular Vitest report")
    suites = json.loads(path.read_bytes())["testResults"]
    [suite] = [item for item in suites if item["name"] == "/work/" + test_path]
    return suite["assertionResults"]


def verify(red, green):
    failed = [case for case in red if case["status"] == "failed"]
    if not failed or any(not case["failureMessages"] or
                         not all(message.startswith("AssertionError:") for message in case["failureMessages"])
                         for case in failed):
        raise ValueError("Expected assertion failures on the original code")
    for case in failed:
        name = case["fullName"]
        if (not name or sum(item["fullName"] == name for item in red) != 1 or
                [item["status"] for item in green if item["fullName"] == name] != ["passed"]):
            raise ValueError("Expected the same uniquely named regression to run and pass")


if __name__ == "__main__":
    red_report, green_report, test = sys.argv[1:]
    verify(cases(red_report, test), cases(green_report, test))
