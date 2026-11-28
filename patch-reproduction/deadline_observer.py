"""Record the first unexpected test-call failure in a mounted run directory."""
from pathlib import Path

marker = Path("/results/first-failure")


def pytest_runtest_logreport(report):
    if report.when == "call" and report.failed and not hasattr(report, "wasxfail"):
        if not marker.exists():
            marker.touch()
