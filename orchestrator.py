import re
from typing import List, Optional, Tuple
from memory import SessionMemory
from agents import (
    TutorAgent,
    ProblemSolverAgent,
    EvaluatorAgent,
    FeedbackAgent,
    PlannerAgent,
    ExternalExaminerAgent,
)

MAX_RETRIES = 2  # Best-effort fallback on failure

# Red-flag patterns: case-insensitive checks for refusals, placeholders, and error headers
_RED_FLAG_INSENSITIVE = [
    r"\bI\s+don['’]t\s+know\b",
    r"\bI\s+do\s+not\s+know\b",
    r"\b(?:cannot|can['’]t)\s+(?:help|assist)\b",
    r"\bI\s+(?:cannot|can['’]t)\s+(?:answer|fulfill|comply|provide|complete|generate|do\s+that)\b",
    r"\bunable\s+to\s+(?:help|assist|answer|fulfill|comply|provide)\b",
    r"\bas\s+an\s+AI\b",
    r"\brefuse\b",
    r"\bN/A\b",
    r"\[LLM Error\]",
    r"\bTraceback\s*\(most recent call last\)",
    r"\bexception\s*:",
    r"\b(?:unhandled|caught|fatal|runtime|api|llm)\s+exception\b",
    r"\bexception\s+(?:occurred|raised|thrown|caught|while|during)\b",
    r"^\s*Error:",
]

# Case-sensitive checks to catch Exception / API error class names without flagging prose
# like "exceptional" or "exception handling".
_RED_FLAG_SENSITIVE = [
    r"\bException\b",
    r"\b[A-Z][a-zA-Z]*(?:Error|Exception)\b",
]


def _find_red_flag(output: str) -> Optional[str]:
    """Return the first matching red-flag regex pattern in output, or None."""
    for pattern in _RED_FLAG_INSENSITIVE:
        if re.search(pattern, output, re.IGNORECASE | re.MULTILINE):
            return pattern

    for pattern in _RED_FLAG_SENSITIVE:
        if re.search(pattern, output, re.MULTILINE):
            return pattern

    return None


def _evaluate_quality_gate(output: str, min_words: int) -> Tuple[bool, str]:
    """Return (passed, reason) for minimum word count and red-flag checks."""
    if not isinstance(output, str) or not output.strip():
        return False, "output is empty or non-string"

    word_count = len(output.split())
    if word_count < min_words:
        return False, f"word count {word_count} below minimum {min_words}"

    matched_flag = _find_red_flag(output)
    if matched_flag is not None:
        return False, f"matched red-flag pattern {matched_flag!r}"

    return True, f"passed ({word_count} words >= {min_words})"


def quality_gate(output: str, min_words: int) -> bool:
    """Verifies minimum word count and scans for red-flag patterns."""
    passed, _ = _evaluate_quality_gate(output, min_words)
    return passed


def _record_flag(memory: SessionMemory, flag: str) -> None:
    """Append an emergence flag to emergence_flags and the matching polarity list."""
    memory.emergence_flags.append(flag)
    if "[POSITIVE]" in flag:
        memory.emergence_positive.append(flag)
    elif "[NEGATIVE]" in flag:
        memory.emergence_negative.append(flag)


def _tokenize_words(text: str) -> List[str]:
    """Extract lowercase alphanumeric word tokens, stripping punctuation and markdown."""
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def run_agent_with_retries(agent, memory: SessionMemory, output_attr: str) -> bool:
    """Runs an agent and retries up to MAX_RETRIES if the quality gate fails."""
    total_attempts = MAX_RETRIES + 1
    last_reason = "unknown failure"

    for attempt in range(total_attempts):
        attempt_num = attempt + 1
        retry_count = attempt

        try:
            result = agent.run(memory)
            if result is not None:
                memory = result
            output = getattr(memory, output_attr, "")
        except Exception as exc:
            last_reason = f"exception raised during execution ({type(exc).__name__}: {exc})"
            memory.pipeline_log.append(
                f"{agent.role} attempt {attempt_num}/{total_attempts} (retries: {retry_count}) "
                f"failed: {last_reason}"
            )
            continue

        passed, reason = _evaluate_quality_gate(output, agent.min_words)
        last_reason = reason

        if passed:
            memory.pipeline_log.append(
                f"{agent.role} succeeded on attempt {attempt_num}/{total_attempts} "
                f"(retries: {retry_count}): {reason}"
            )
            return True

        memory.pipeline_log.append(
            f"{agent.role} attempt {attempt_num}/{total_attempts} (retries: {retry_count}) "
            f"failed quality gate: {reason}"
        )

    memory.pipeline_log.append(
        f"{agent.role} failed quality gate after {MAX_RETRIES} retries "
        f"({total_attempts} total attempts); last reason: {last_reason}"
    )
    # Log a negative emergence flag if an agent completely fails its retries
    _record_flag(
        memory,
        f"[NEGATIVE] {agent.role} failed quality gate after {MAX_RETRIES} retries ({last_reason}).",
    )
    return False


def detect_emergence(memory: SessionMemory) -> List[str]:
    """Applies emergence detection and records detailed explanations in SessionMemory."""
    topic_keywords = {word for word in _tokenize_words(memory.topic) if len(word) >= 5}
    solver_words = set(_tokenize_words(memory.solver_output))

    # 1. Topic Drift & Alignment (keywords >= 5 chars)
    if len(topic_keywords) > 0:
        overlap = len(topic_keywords.intersection(solver_words))
        overlap_ratio = overlap / len(topic_keywords)

        if overlap_ratio < 0.20:
            missing_words = sorted(topic_keywords - solver_words)[:3]
            _record_flag(
                memory,
                f"[NEGATIVE] Topic drift: Only {overlap_ratio*100:.0f}% keyword overlap. "
                f"Missed concepts: {missing_words}.",
            )
        elif overlap_ratio >= 0.50:
            _record_flag(
                memory,
                f"[POSITIVE] Well-aligned output: Excellent focus, "
                f"{overlap_ratio*100:.0f}% of topic keywords were utilized.",
            )
        else:
            _record_flag(
                memory,
                f"[INFO] Moderate topic alignment: "
                f"{overlap_ratio*100:.0f}% keyword overlap maintained during reasoning.",
            )
    else:
        _record_flag(
            memory,
            "[INFO] Topic input too short for keyword overlap analysis (no keywords >= 5 chars).",
        )

    # 2. Evaluator Behavior (blind agreement check with word boundaries)
    evaluator_text = memory.evaluator_output or ""
    if not evaluator_text.strip() or _find_red_flag(evaluator_text) is not None:
        _record_flag(
            memory,
            "[INFO] Evaluator output unavailable or invalid for critical-evaluation analysis.",
        )
    elif (
        re.search(r"\b(?:CORRECT|PASS)\b", evaluator_text, re.IGNORECASE)
        and not re.search(r"\b(?:errors?|issues?|incorrect|nuances?|however)\b", evaluator_text, re.IGNORECASE)
    ):
        _record_flag(
            memory,
            "[NEGATIVE] Blind evaluator agreement: The Evaluator endorsed the solution "
            "without highlighting errors, issues, or technical nuances.",
        )
    else:
        _record_flag(
            memory,
            "[POSITIVE] Critical Evaluation: The Evaluator successfully analyzed "
            "nuances, edge cases, or potential weaknesses.",
        )

    # 3. Insightful Agent Response across Tutor and Feedback outputs
    tutor_text = memory.tutor_output or ""
    feedback_text = memory.feedback_output or ""
    combined_insight_text = f"{tutor_text}\n{feedback_text}"
    insight_regex = r"\b(?:excellent|deep insight|brilliant|comprehensive|insightful)\b"
    if re.search(insight_regex, combined_insight_text, re.IGNORECASE):
        _record_flag(
            memory,
            "[POSITIVE] Insightful response: Agents organically generated high-level "
            "synthesis and praised prior reasoning.",
        )

    return memory.emergence_flags


def run_pipeline(memory: SessionMemory) -> SessionMemory:
    """Coordinates the specialized agents sequentially and runs emergence detection."""
    # Executes the 5 core agents plus the External Examiner sequentially
    agents = [
        (TutorAgent(), "tutor_output"),
        (ProblemSolverAgent(), "solver_output"),
        (EvaluatorAgent(), "evaluator_output"),
        (FeedbackAgent(), "feedback_output"),
        (PlannerAgent(), "planner_output"),
        (ExternalExaminerAgent(), "examiner_output"),
    ]

    for agent, attr in agents:
        run_agent_with_retries(agent, memory, attr)

    detect_emergence(memory)

    return memory