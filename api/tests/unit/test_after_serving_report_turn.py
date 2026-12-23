"""R5-07: the supplementary report and a main report build take the one core lock, so each gets its own version number."""

from app.core.contracts import served
from app.features.after_serving import jobs as after_jobs
from app.features.after_serving import routes_questions
from app.features.report import jobs as report_jobs


def test_after_serving_and_report_builds_take_the_same_turn() -> None:
    for module in (after_jobs, routes_questions, report_jobs):
        assert module.take_report_turn is served.take_report_turn, module.__name__
