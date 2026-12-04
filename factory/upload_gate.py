"""Shared validation for Director reports required by YouTube uploads."""

import math


def director_upload_blockers(
    review,
    minimum_score=80,
    minimum_compliance_score=None,
):
    blockers = []
    if not isinstance(review, dict):
        return ["Director review report is not a JSON object"]

    if (
        not isinstance(minimum_score, (int, float))
        or isinstance(minimum_score, bool)
        or not math.isfinite(minimum_score)
        or not 0 <= minimum_score <= 100
    ):
        blockers.append("upload.minimum_director_score must be between 0 and 100")
        minimum_score = 80
    if minimum_compliance_score is not None and (
        not isinstance(minimum_compliance_score, (int, float))
        or isinstance(minimum_compliance_score, bool)
        or not math.isfinite(minimum_compliance_score)
        or not 0 <= minimum_compliance_score <= 100
    ):
        blockers.append(
            "upload.minimum_compliance_score must be between 0 and 100"
        )
        minimum_compliance_score = None

    scores = review.get("scores")
    score = scores.get("overall") if isinstance(scores, dict) else None
    if (
        not isinstance(score, (int, float))
        or isinstance(score, bool)
        or not math.isfinite(score)
    ):
        blockers.append("Director review has no valid overall score")
    elif not 0 <= score <= 100:
        blockers.append("Director overall score must be between 0 and 100")
    elif score < minimum_score:
        blockers.append(
            f"Director overall score {score:g} is below the required "
            f"{minimum_score:g}"
        )

    summary = review.get("compliance_summary")
    if not isinstance(summary, dict):
        blockers.append("Director review has no valid compliance summary")
    else:
        failures = summary.get("fail_count", summary.get("fail"))
        if not isinstance(failures, int) or isinstance(failures, bool) or failures < 0:
            blockers.append("Director review has no valid compliance failure count")
        elif failures:
            blockers.append(
                f"Director review reports {failures} compliance failure(s)"
            )

        if minimum_compliance_score is not None:
            compliance_score = summary.get("score")
            if (
                not isinstance(compliance_score, (int, float))
                or isinstance(compliance_score, bool)
                or not math.isfinite(compliance_score)
            ):
                blockers.append("Director review has no valid compliance score")
            elif compliance_score < minimum_compliance_score:
                blockers.append(
                    f"Director compliance score {compliance_score:g} is below "
                    f"the required {minimum_compliance_score:g}"
                )

    prediction = review.get("ai_pass5_prediction")
    readiness = (
        prediction.get("readiness_verdict")
        if isinstance(prediction, dict) else None
    )
    readiness_token = (
        str(readiness).strip().upper().replace(" ", "_")
        if readiness is not None else ""
    )
    if readiness_token != "PUBLISH_NOW":
        blockers.append(
            f"Director readiness is {readiness or 'missing'}; PUBLISH_NOW is required"
        )

    return blockers
