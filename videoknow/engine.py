from __future__ import annotations
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import uuid
from .schema import BatchResult, BatchTask
from .storage import digest, write_json


class BatchRunner:
    """One immutable attempt per batch. Only validated success is reused.

    Caller holds the output lock. execute(task) is injected; importing this module
    neither loads an API client nor launches a model command.
    """
    def __init__(self, directory):
        self.directory = Path(directory)
        self.hits = 0
        self.executed = 0
        self.last_attempt_id = None

    def run(self, task: BatchTask, execute, *, validate=None):
        folder = self.directory / task.role / task.key
        for p in sorted(folder.glob("*.json"), reverse=True):
            try:
                entry = json.loads(p.read_text())
                if entry["descriptor"] != task.descriptor():
                    continue
                if digest(entry["result"]) != entry["result_sha256"]:
                    continue
                result = BatchResult(**entry["result"])
                result.validate(task.frames)
                if result.ok and validate is not None:validate(result,task)
                if result.ok:
                    self.last_attempt_id = entry["attempt_id"]
                    self.hits += 1
                    return result
            except (ValueError, TypeError, KeyError):
                continue  # Damaged/incomplete cache never counts as a completed batch.
        self.executed += 1
        try:
            result = execute(task)
            if not isinstance(result, BatchResult):
                raise ValueError("실행기가 BatchResult를 반환하지 않았습니다")
            result.validate(task.frames)
            if result.ok and validate is not None:validate(result,task)
        except Exception as e:
            result = BatchResult(False, error=f"{type(e).__name__}: {e}")
        body = asdict(result)
        entry = dict(attempt_id=uuid.uuid4().hex, timestamp=datetime.now(timezone.utc).isoformat(),
                     descriptor=task.descriptor(), result=body, result_sha256=digest(body))
        self.last_attempt_id = entry["attempt_id"]
        write_json(folder / f"{entry['attempt_id']}.json", entry)
        return result
