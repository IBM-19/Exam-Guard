import math
from sentence_transformers import CrossEncoder

MODEL_NAME = "cross-encoder/nli-deberta-v3-base"
_MODEL = CrossEncoder(MODEL_NAME, cache_folder=".model_cache")

THRESHOLDS = {
    "easy": 40.0,
    "normal": 70.0,
    "hard": 90.0,
}


def _softmax(logits) -> list[float]:
    max_l = max(float(x) for x in logits)
    exps = [math.exp(float(x) - max_l) for x in logits]
    total = sum(exps)
    return [e / total for e in exps]


def grade_subjective(
    student_answer: str,
    reference_answer: str,
    strictness: str = "normal",
    max_marks: float = 1.0,
) -> dict:
    stu = (student_answer or "").strip()
    ref = (reference_answer or "").strip()
    mode = (strictness or "normal").lower()
    threshold = THRESHOLDS.get(mode, 70.0)

    if not stu or not ref:
        return {
            "model": MODEL_NAME,
            "match_percent": 0.0,
            "threshold_percent": threshold,
            "strictness": mode,
            "awarded_marks": 0.0,
            "max_marks": float(max_marks),
        }

    # DeBERTa-v3 NLI labels: [0: contradiction, 1: entailment, 2: neutral]
    # Pair 1 (ref -> stu): Truthfulness (does student answer follow from reference?)
    # Pair 2 (stu -> ref): Completeness (does student answer cover the full reference?)
    logits = _MODEL.predict([(ref, stu), (stu, ref)])
    p_truth = _softmax(logits[0])
    p_complete = _softmax(logits[1])

    contradiction = max(p_truth[0], p_complete[0])
    bidirectional_entail = (0.60 * p_truth[1]) + (0.40 * p_complete[1])

    raw_score = bidirectional_entail * ((1.0 - contradiction) ** 2)
    match_percent = round(min(max(raw_score * 100.0, 0.0), 100.0), 2)

    if match_percent >= threshold:
        awarded = float(max_marks)
    else:
        awarded = round((match_percent / threshold) * float(max_marks), 2)

    return {
        "model": MODEL_NAME,
        "match_percent": match_percent,
        "threshold_percent": threshold,
        "strictness": mode,
        "awarded_marks": awarded,
        "max_marks": float(max_marks),
    }