from dataclasses import asdict
from typing import List, Optional

from fastapi import FastAPI
from pydantic import BaseModel

from memory import SessionMemory
from orchestrator import run_pipeline

app = FastAPI(title="Agentic Educational AI System")


class StudentInput(BaseModel):
    topic: str
    question: str


class SessionResponse(BaseModel):
    topic: str
    student_question: str
    student_answer: Optional[str] = None
    curriculum_hints: Optional[str] = None
    tutor_output: str
    solver_output: str
    evaluator_output: str
    feedback_output: str
    planner_output: str
    examiner_output: str
    pipeline_log: List[str]
    emergence_positive: List[str]
    emergence_negative: List[str]
    emergence_flags: List[str]


@app.post("/run-session", response_model=SessionResponse)
def run_session(data: StudentInput):
    # Initialize the shared blackboard memory
    memory = SessionMemory(
        topic=data.topic,
        student_question=data.question,
    )

    # Execute the multi-agent pipeline
    final_memory = run_pipeline(memory)

    return asdict(final_memory)