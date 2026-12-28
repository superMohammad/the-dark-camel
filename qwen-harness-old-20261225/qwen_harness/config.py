from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Limits:
    """All limits default to None, meaning unlimited. Set any to cap it."""
    max_steps_per_session: Optional[int] = None
    max_tool_calls_per_turn: Optional[int] = None
    max_sessions_per_job: Optional[int] = None
    max_attempts_per_task: int = 3
    max_shrinks_per_session: Optional[int] = None
    request_timeout_seconds: int = 6 * 3600


@dataclass(frozen=True)
class Checkpoint:
    enabled: bool = True
    every_n_steps: int = 1
    keep_last: int = 20


@dataclass(frozen=True)
class Config:
    """Everything the harness needs to run. Immutable so prompt prefix stays stable."""
    model: str = "orcarouter/Qwen3.8-27B-Uncensored:latest"
    base_url: str = "http://localhost:11434"
    context_window: int = 131072
    max_output_tokens: int = 16384
    temperature: float = 0.0
    kv_cache_type: str = "q8_0"
    flash_attention: bool = True

    work_dir: Path = field(default_factory=lambda: Path("runs"))
    state_db: str = "state.db"
    memory_db: str = "memory.db"
    trace_file: str = "trace.jsonl"

    skills_dir: Optional[Path] = None
    plugins_dir: Optional[Path] = None
    use_skills: tuple[str, ...] = ()

    reflect_enabled: bool = True
    reflect_every_n_steps: int = 0
    reflect_on_session_end: bool = True

    structured_output: bool = False
    json_schema: Optional[dict] = None

    context_fill_trigger: float = 0.7
    limits: Limits = field(default_factory=Limits)
    checkpoint: Checkpoint = field(default_factory=Checkpoint)

    def resolved_work_dir(self) -> Path:
        path = Path(self.work_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path
