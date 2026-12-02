from __future__ import annotations
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from .config import load_models
from .engine import BatchRunner
from .schema import BatchResult, BatchTask, Frame, timestamp
from .storage import atomic_text, digest, file_hash, output_lock, write_json


def read_legacy(path, profile):
    path = Path(path).resolve()
    if path.name.startswith("detail_") and path.name.endswith("_v3.jsonl"):
        expected = f"detail_{profile.replace(':', '-')}_v3.jsonl"
        if path.name != expected:
            raise ValueError(f"파일의 모델과 선언 프로필 불일치: {path.name} / {profile}")
    data = path.read_bytes()
    records = {}
    for index, line in enumerate(data.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if not isinstance(r, dict) or type(r.get("ok")) is not bool:
            raise ValueError(f"잘못된 레코드: {path}:{index}")
        t = timestamp(r.get("t"))
        if t in records:
            raise ValueError(f"중복 시각: {path}:{t}")
        records[t] = dict(payload=r, original_line=line, line_number=index)
    return path, data, records


def write_meta(root, video_id, status, models, fingerprint):
    # Small fixed TOML contract; JSON string syntax is compatible with TOML strings.
    q = lambda x: json.dumps(x, ensure_ascii=False)
    lines = ["schema_version = 1", 'implementation = "offline-import-v1"',
             f"video_id = {q(video_id)}", f"status = {q(status)}",
             f"updated_at = {q(datetime.now(timezone.utc).isoformat())}",
             f"input_digest = {q(fingerprint)}"]
    for role, spec in models.items():
        lines += [f"\n[roles.{role}]", f"requested_profile = {q(spec.profile)}",
                  f"declared_model = {q(spec.model)}", "actual_model_verified = false"]
    atomic_text(root / "meta.toml", "\n".join(lines) + "\n")


def import_results(primary, secondary, frames, out, *, pipeline=None, vlm=None,
                   primary_profile=None, secondary_profile=None, srt=None,
                   times=None, video_id=None):
    kwargs = {k:v for k,v in (("pipeline",pipeline),("vlm",vlm)) if v is not None}
    cfg, models = load_models(**kwargs, primary=primary_profile, secondary=secondary_profile)
    inputs = {role:read_legacy(path, models[role].profile)
              for role,path in (("primary",primary),("secondary",secondary))}
    frame_dir, root = Path(frames).resolve(), Path(out).resolve()
    # Never overwrite input evidence through an ill-chosen output location.
    for path, _, _ in inputs.values():
        if path == root or root in path.parents:
            raise ValueError("입력 결과 파일을 출력 폴더 내부에 둘 수 없습니다")
    if frame_dir == root or root in frame_dir.parents:
        raise ValueError("입력 프레임 폴더를 출력 폴더 내부에 둘 수 없습니다")
    observed = set().union(*(set(v[2]) for v in inputs.values()))
    expected = sorted({timestamp(t) for t in times}) if times is not None else sorted(observed)
    if not expected or observed - set(expected):
        raise ValueError("기대 시각 목록이 비었거나 입력 레코드의 시각이 빠졌습니다")
    fs = {t:Frame.from_dir(t, frame_dir) for t in expected}
    context = Path(srt).read_bytes() if srt else b""
    context_hash = digest(context.hex())
    video_id = video_id or frame_dir.parent.parent.name
    fingerprint = digest(dict(video_id=video_id, frames=[f.as_dict() for f in fs.values()],
                              sources={r:digest(v[1].hex()) for r,v in inputs.items()},
                              models={r:s.as_dict() for r,s in models.items()}, context=context_hash))
    with output_lock(root):
        meta = root / "meta.toml"
        if meta.exists():
            import tomllib
            old = tomllib.loads(meta.read_text())
            if old.get("implementation") != "offline-import-v1" or old.get("video_id") != video_id:
                raise ValueError("다른 데이터셋/실행기의 출력 폴더입니다")
        elif any(p.name != ".writer.lock" for p in root.iterdir()):
            raise ValueError("관리되지 않은 비어 있지 않은 출력 폴더입니다")
        write_meta(root, video_id, "running", models, fingerprint)
        write_json(root / "checks.json", dict(stage="s7_import", status="running",
                                             ready_for_review=False, input_digest=fingerprint))
        try:
            runner = BatchRunner(root / "work/cache")
            archives = {}
            for role,(path,data,_) in inputs.items():
                sha = hashlib.sha256(data).hexdigest()
                rel = Path("raw/inputs") / f"{role}-{sha}.jsonl"
                # Preserve exact bytes, not a reconstructed JSON serialization.
                atomic_text(root / rel, data.decode("utf-8"))
                archives[role] = dict(path=str(rel), sha256=sha, original_path=str(path))
            images = {}
            for t,f in fs.items():
                rel = Path("frames") / f"t{t:07.1f}-{f.sha256[:12]}.webp"
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or file_hash(target) != f.sha256:
                    # Binary-safe atomic write via a temporary image next to the target.
                    from tempfile import NamedTemporaryFile
                    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                        temp = Path(tmp.name)
                    try:
                        shutil.copyfile(f.path, temp)
                        if file_hash(temp) != f.sha256:
                            raise ValueError("복사 중 입력 프레임이 변경되었습니다")
                        temp.replace(target)
                    finally:
                        temp.unlink(missing_ok=True)
                images[t] = str(rel)
            if srt:
                # The importer does not correct subtitles. Keep the supplied name honest.
                atomic_text(root / "speech.ko.supplied.srt", context.decode("utf-8-sig"))
            counts = {}
            for role,spec in models.items():
                snapshots = []
                for t in expected:
                    source = inputs[role][2].get(t)
                    payload = source["payload"] if source else dict(t=t,ok=False,error="missing_record")
                    task = BatchTask(role, spec.as_dict(), (fs[t],),
                                     digest(source["original_line"] if source else payload),
                                     digest("legacy prompt unavailable"), context_hash,
                                     dict(width=cfg["detail"]["width"], quality=cfg["detail"]["quality"]))
                    def execute(task):
                        if not payload["ok"]:
                            return BatchResult(False, error=str(payload.get("error") or "legacy_failed"))
                        return BatchResult(True, [dict(frame_id=fs[t].frame_id, ok=True,
                                                       original_line=source["original_line"], payload=payload)])
                    result = runner.run(task, execute)
                    snapshots.append(dict(schema_version=1, frame_id=fs[t].frame_id, t=t,
                                          frame_sha256=fs[t].sha256, image=images[t], role=role,
                                          requested_profile=spec.profile, declared_model=spec.as_dict(),
                                          actual_model=None, actual_model_verified=False,
                                          provenance="legacy_parsed_export", raw_response_available=False,
                                          prompt_available=False, context_at_extraction_verified=False,
                                          source=archives[role], source_line=source["line_number"] if source else None,
                                          cache_key=task.key, attempt_id=runner.last_attempt_id, ok=result.ok, error=result.error,
                                          records=result.records))
                atomic_text(root / f"raw/detail_{role}.jsonl",
                            "".join(json.dumps(r,ensure_ascii=False)+"\n" for r in snapshots))
                counts[role] = dict(expected=len(expected), succeeded=sum(r["ok"] for r in snapshots),
                                    failed=sum(not r["ok"] for r in snapshots))
            complete = all(c["failed"] == 0 for c in counts.values())
            checks = dict(schema_version=1, stage="s7_import", status="complete" if complete else "partial",
                          ready_for_review=False, roles=counts, cache_hits=runner.hits,
                          executed_batches=runner.executed, model_calls=0, expected_times=expected,
                          expected_scope="explicit_times" if times is not None else "union_of_imported_records",
                          independence="different_declared_models_actual_identity_unverified",
                          warnings=["legacy model identity/prompt not verified", "reconciliation and assembly not implemented"],
                          input_digest=fingerprint)
            write_json(root / "checks.json", checks)
            write_meta(root, video_id, checks["status"], models, fingerprint)
            return checks
        except BaseException:
            write_json(root / "checks.json", dict(stage="s7_import", status="interrupted_or_failed",
                                                 ready_for_review=False, input_digest=fingerprint))
            write_meta(root, video_id, "interrupted_or_failed", models, fingerprint)
            raise
