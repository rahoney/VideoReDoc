from __future__ import annotations
from dataclasses import dataclass, field
import math
from pathlib import Path
from .storage import digest, file_hash

SCHEMA_VERSION = 1
ROLES = ("primary", "secondary")


def timestamp(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ValueError("프레임 시각은 숫자여야 합니다")
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("프레임 시각이 유효하지 않습니다")
    # Existing filenames retain one decimal. Never silently round to another frame.
    if round(value, 1) != value:
        raise ValueError("현재 가져오기 형식은 소수 첫째 자리 시각만 지원합니다")
    return value


@dataclass(frozen=True)
class Frame:
    t: float
    path: str
    sha256: str

    @property
    def frame_id(self):
        return f"t{self.t:07.1f}-{self.sha256[:12]}"

    @classmethod
    def from_dir(cls, t, directory):
        t = timestamp(t)
        p = Path(directory) / f"t{t:07.1f}.webp"
        if not p.is_file():
            raise ValueError(f"정확히 일치하는 프레임 파일 없음: {p}")
        return cls(t, str(p.resolve()), file_hash(p))

    def as_dict(self):
        return dict(frame_id=self.frame_id, t=self.t, sha256=self.sha256, path=self.path)


@dataclass
class BatchResult:
    ok: bool
    records: list[dict] = field(default_factory=list)
    error: str = ""

    def validate(self, frames):
        if type(self.ok) is not bool:
            raise ValueError("잘못된 배치 상태")
        if not self.ok:
            return
        expected = [f.frame_id for f in frames]
        actual = [r.get("frame_id") for r in self.records]
        if actual != expected or any(r.get("ok") is not True for r in self.records):
            raise ValueError("배치 응답의 프레임 ID·순서·성공 상태 불일치")


@dataclass(frozen=True)
class BatchTask:
    role: str
    model: dict
    frames: tuple[Frame, ...]
    input_digest: str
    prompt_digest: str
    context_digest: str
    settings: dict
    stage: str = "s7_import"
    version: str = "legacy-import-v1"

    def __post_init__(self):
        if self.role not in ROLES or not self.frames:
            raise ValueError("역할 또는 프레임 목록이 유효하지 않습니다")

    def descriptor(self):
        return dict(schema_version=SCHEMA_VERSION, stage=self.stage, version=self.version,
                    role=self.role, model=self.model,
                    frames=[dict(frame_id=f.frame_id, sha256=f.sha256, t=f.t) for f in self.frames],
                    input_digest=self.input_digest, prompt_digest=self.prompt_digest,
                    context_digest=self.context_digest, settings=self.settings)

    @property
    def key(self):
        return digest(self.descriptor())
