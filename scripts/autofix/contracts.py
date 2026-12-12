"""Only these signals have independent, maintainer-owned regressions."""
import os
import sys


def family(signal):
    if signal in ("optimize", "optimizeResume", "optimize-background", "optimize-dispatch"):
        return "optimize"
    if signal in ("feed_load_failed", "job-search"):
        return "feed"
    if signal in ("job_handoff_missing", "job_handoff_mismatch"):
        return "handoff"
    if signal in ("pdf_corrupt", "pdf_blank", "pdf_raster_only", "pdf_text_mismatch", "generate-pdf", "pdf_export_failed"):
        return "pdf"
    return None


def contract(signal):
    repo = os.getenv("GITHUB_REPOSITORY", "")
    group = family(signal)
    if repo == "synthetic/watheq" and group == "feed":
        return ("local", "synthetic listings", "missing synthetic listings")
    if repo == "abdullah7041/watheq-autofix-qualification" and group == "optimize":
        return ("sandbox", "selects the successor and validates its output before charging", "retired provider")
    if group == "optimize":
        return (group, "validates a response through the successor Flash route", "retired provider")
    if group == "pdf":
        return (group, "preserves selectable resume text", "pdf_export_failed" if signal == "generate-pdf" else signal)
    if group in ("feed", "handoff"):
        return (group, "selected synthetic job reaches the editor", group)
    raise ValueError("No trusted regression for this signal")


if __name__ == "__main__":
    print(*contract(os.environ["SIGNAL"]), sep="|")
