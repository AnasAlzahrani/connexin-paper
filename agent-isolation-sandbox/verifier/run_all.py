import json
import subprocess
import sys


def run_script(path: str) -> str:
    result = subprocess.run([sys.executable, path], check=False)
    return "PASS" if result.returncode == 0 else "FAIL"


def main() -> int:
    connectivity = run_script("verifier/connectivity_test.py")
    isolation = run_script("verifier/isolation_test.py")
    metrics_report = run_script("metrics/report.py")

    summary = {
        "connectivity": connectivity,
        "isolation": isolation,
        "metrics_report": metrics_report,
        "overall": (
            "PASS"
            if connectivity == "PASS"
            and isolation == "PASS"
            and metrics_report == "PASS"
            else "FAIL"
        ),
    }
    print(json.dumps(summary, indent=2))
    return 0 if summary["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
