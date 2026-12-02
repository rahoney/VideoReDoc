from __future__ import annotations
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib
from typing import Any

from .storage import atomic_text

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT_MODEL = "gpt-6.2-sol"
DEFAULT_SYNTHESIS = "codex"
SYNTHESIS_MODELS = {
    "codex": ("Codex · GPT-6.2 Sol · Low", "codex", DOCUMENT_MODEL, "low"),
    "codex-terra-medium": ("Codex · GPT-6.1 Terra · Medium", "codex", "gpt-6.1-terra", "medium"),
    "gemini-hydrogen-medium": ("Antigravity · Gemini 4 Hydrogen · Medium", "agy", "gemini-4-hydrogen-medium", "medium"),
    "gemini-neon-low": ("Antigravity · Gemini 4 Neon · Low", "agy", "gemini-4-neon-low", "low"),
    "claude-sonnet": ("Claude · Sonnet 5.5 · Medium", "claude", "claude-sonnet-5-5", "medium"),
    "claude-opus-low": ("Claude · Opus 5.5 · Low", "claude", "claude-opus-5-5", "low"),
    "codex-terra": ("Codex · GPT-6.1 Terra · Low", "codex", "gpt-6.1-terra", "low"),
    "gemini-hydrogen": ("Antigravity · Gemini 4 Hydrogen · Low", "agy", "gemini-4-hydrogen-low", "low"),
    "gemini-argon-low": ("Antigravity · Gemini 4 Argon · Low", "agy", "gemini-4-argon-low", "low"),
    "gemini-argon": ("Antigravity · Gemini 4 Argon · Medium", "agy", "gemini-4-argon-medium", "medium"),
    "claude-sonnet-low": ("Claude · Sonnet 5.5 · Low", "claude", "claude-sonnet-5-5", "low"),
    "claude-opus": ("Claude · Opus 5.5 · Medium", "claude", "claude-opus-5-5", "medium"),
}
# Upgrade the workspace preference while preserving the profile IDs of existing jobs.
SYNTHESIS_PROFILE_UPDATES = {
    "codex-terra": "codex-terra-medium",
    "gemini-hydrogen": "gemini-hydrogen-medium",
    "gemini-argon-low": "gemini-neon-low",
    "gemini-argon": "gemini-neon-low",
    "claude-sonnet-low": "claude-sonnet",
    "claude-opus": "claude-opus-low",
}

DOCUMENT_TAGS = {
    "topics": (
        ("stock", "주식"),
        ("it_dev", "IT 개발"),
        ("ai_tech", "AI 기술"),
        ("humanities", "인문"),
        ("economy", "경제"),
        ("business", "경영·비즈니스"),
        ("real_estate", "부동산"),
        ("automation", "자동화"),
        ("blockchain", "블록체인"),
        ("crypto", "가상화폐"),
        ("tax", "세금"),
    ),
    "formats": (
        ("lecture", "강의"),
        ("hands_on", "실습"),
        ("interview", "인터뷰"),
    ),
    "screens": (
        ("dev_screen", "개발 화면"),
        ("software_ui", "소프트웨어 UI"),
        ("whiteboard", "칠판"),
        ("dynamic_screen", "동적 화면"),
        ("chart", "차트"),
        ("diagram", "다이어그램"),
        ("image", "이미지"),
        ("screen_3d", "3D 화면"),
    ),
}

_FORMAT_HINTS = {
    "lecture": "강의 형식: 근거가 있는 범위에서 개념 → 설명 → 예시를 연결하세요.",
    "hands_on": "실습 형식: 근거가 있는 범위에서 전제 → 조작 → 결과를 연결하세요.",
    "interview": "인터뷰 형식: 근거가 있는 범위에서 질문 → 답변 → 단서를 연결하세요.",
}

_SCREEN_HINTS = {
    "dev_screen": "개발 화면(명령·입력·실행 결과)",
    "software_ui": "소프트웨어 UI(메뉴·설정 값·적용 결과)",
    "whiteboard": "칠판(판서 수식·도식·핵심 관계)",
    "dynamic_screen": "동적 화면(전환 전후 상태 변화·조건)",
    "chart": "차트(축·단위·기간·수치)",
    "diagram": "다이어그램(구성 요소·흐름·관계)",
    "image": "이미지(시각 자료의 핵심 대상·설명)",
    "screen_3d": "3D 화면(공간 구조·시점 변화·핵심 대상)",
}

EMPTY_DOCUMENT_TAGS: dict[str, Any] = {"topics": [], "format": None, "screens": []}


def document_tag_catalog():
    return {
        group: [{"id": tag_id, "label": label} for tag_id, label in items]
        for group, items in DOCUMENT_TAGS.items()
    }


def normalize_document_tags(raw, *, allow_unknown=False):
    if raw is None:
        return {"topics": [], "format": None, "screens": []}
    if not isinstance(raw, dict) or set(raw) - {"topics", "format", "screens"}:
        raise ValueError("지원하지 않는 문서화 태그 형식입니다")
    allowed = {
        group: [tag_id for tag_id, _ in items]
        for group, items in DOCUMENT_TAGS.items()
    }
    topics = raw.get("topics") or []
    screens = raw.get("screens") or []
    fmt = raw.get("format")
    if not isinstance(topics, list) or any(not isinstance(x, str) or not x for x in topics):
        raise ValueError("지원하지 않는 주제 태그입니다")
    if not isinstance(screens, list) or any(not isinstance(x, str) or not x for x in screens):
        raise ValueError("지원하지 않는 주요 화면 태그입니다")
    if fmt is not None and (not isinstance(fmt, str) or not fmt):
        raise ValueError("지원하지 않는 형식 태그입니다")
    if allow_unknown:
        return {
            "topics": list(dict.fromkeys(topics)),
            "format": fmt,
            "screens": list(dict.fromkeys(screens)),
        }
    if any(x not in allowed["topics"] for x in topics):
        raise ValueError("지원하지 않는 주제 태그입니다")
    if any(x not in allowed["screens"] for x in screens):
        raise ValueError("지원하지 않는 주요 화면 태그입니다")
    if fmt is not None and fmt not in allowed["formats"]:
        raise ValueError("지원하지 않는 형식 태그입니다")
    return {
        "topics": [x for x in allowed["topics"] if x in topics],
        "format": fmt,
        "screens": [x for x in allowed["screens"] if x in screens],
    }


def has_document_tags(tags):
    if not tags:
        return False
    return bool(tags.get("topics") or tags.get("format") or tags.get("screens"))


def document_tag_prompt_hint(tags):
    normalized = normalize_document_tags(tags)
    if not has_document_tags(normalized):
        return ""
    topic_labels = dict(DOCUMENT_TAGS["topics"])
    lines = ["문서화 태그 안내(없는 내용을 추측해 채우지 말고 근거 범위에서만 반영):"]
    if normalized["format"]:
        lines.append("- " + _FORMAT_HINTS[normalized["format"]])
    if normalized["topics"]:
        names = ", ".join(topic_labels[x] for x in normalized["topics"])
        lines.append(f"- 주제({names}): 해당 분야의 핵심 용어·수치·조건·예외를 근거 범위에서 정확히 보존하세요.")
    if normalized["screens"]:
        details = ", ".join(_SCREEN_HINTS[x] for x in normalized["screens"])
        lines.append(f"- 주요 화면 주목 근거: {details}.")
    return "\n".join(lines)


def synthesis_model(profile):
    try:
        return SYNTHESIS_MODELS[profile]
    except (KeyError, TypeError) as exc:
        raise ValueError("지원하지 않는 최종 정리 모델입니다") from exc


@lru_cache(maxsize=1)
def downloads_directory():
    powershell = shutil.which("powershell.exe")
    if powershell and shutil.which("wslpath"):
        try:
            profile = subprocess.check_output(
                [powershell, "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                 "[Environment]::GetFolderPath('UserProfile')"],
                encoding="utf-8", stderr=subprocess.DEVNULL, timeout=5,
            ).strip()
            if profile:
                local = subprocess.check_output(
                    ["wslpath", "-u", profile], encoding="utf-8",
                    stderr=subprocess.DEVNULL, timeout=5,
                ).strip()
                if local and Path(local).is_absolute():
                    return Path(local) / "Downloads"
        except (OSError, subprocess.SubprocessError):
            pass
    return Path.home() / "Downloads"


def export_directory(config_path=ROOT / "config/pipeline.toml", *, create_default=False):
    config_path = Path(config_path).resolve()
    settings = tomllib.loads(config_path.read_text(encoding="utf-8")).get("export", {})
    directory = settings.get("directory") if isinstance(settings, dict) else None
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError(f"내보내기 경로는 {config_path}의 export.directory에 지정하세요")
    if directory == "@downloads":
        default = downloads_directory() / "VideoReDoc_Result_Extract"
        if create_default:
            default.mkdir(parents=True, exist_ok=True)
        return default
    return (config_path.parent / Path(directory).expanduser()).resolve()


def set_export_directory(config_path, directory):
    """Update the path while preserving the rest of the pipeline TOML."""
    config_path = Path(config_path).resolve()
    original = config_path.read_text(encoding="utf-8")
    settings = tomllib.loads(original)
    export = re.search(r"(?m)^\s*\[export\][ \t]*(?:#[^\n]*)?$", original)
    if export is None:
        raise ValueError("설정 파일의 [export] 항목을 확인하세요")
    next_table = re.search(r"(?m)^[ \t]*\[", original[export.end():])
    end = export.end() + next_table.start() if next_table else len(original)
    section = original[export.end():end]
    line = re.compile(r"""(?m)^([ \t]*directory[ \t]*=[ \t]*)(?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')([ \t]*(?:#[^\n]*)?)$""")
    new_section, count = line.subn(lambda match: match[1] + json.dumps(str(directory), ensure_ascii=False) + match[2], section)
    updated = original[:export.end()] + new_section + original[end:]
    settings["export"]["directory"] = str(directory)
    if count != 1 or tomllib.loads(updated) != settings:
        raise ValueError("설정 파일의 export.directory 한 줄을 확인하세요")
    atomic_text(config_path, updated)


@dataclass(frozen=True)
class ModelSpec:
    profile: str
    backend: str
    model: str
    effort: str

    @property
    def identity(self):
        # Different efforts/aliases of the same model are not two independent models.
        return self.backend, self.model

    def as_dict(self):
        return dict(profile=self.profile, backend=self.backend, model=self.model, effort=self.effort)


def resolve_profile(name: str, profiles: dict) -> ModelSpec:
    if not isinstance(name, str) or not name:
        raise ValueError("프로필은 비어 있지 않은 문자열이어야 합니다")
    base, _, effort = name.partition(":")
    if base not in profiles:
        raise ValueError(f"알 수 없는 모델 프로필: {base}")
    p = profiles[base]
    effort = effort or p.get("effort", "")
    if effort not in p.get("efforts", [effort]):
        raise ValueError(f"지원하지 않는 effort: {name}")
    return ModelSpec(f"{base}:{effort}", p["backend"], p["model"], effort)


def load_models(pipeline=ROOT / "config/pipeline.toml", vlm=ROOT / "config/vlm.toml",
                primary=None, secondary=None):
    cfg = tomllib.loads(Path(pipeline).read_text())
    if type(cfg.get("schema_version")) is not int or cfg["schema_version"] != 1:
        raise ValueError("지원하지 않는 pipeline 설정 버전")
    detail = cfg.get("detail", {})
    for key in ("batch_size", "width", "quality"):
        if type(detail.get(key)) is not int or detail[key] <= 0:
            raise ValueError(f"detail.{key}는 양의 정수여야 합니다")
    if detail["quality"] > 100:
        raise ValueError("detail.quality는 100 이하여야 합니다")
    profiles = tomllib.loads(Path(vlm).read_text())["profiles"]
    models = {role: resolve_profile(override or cfg["detail"][role], profiles)
              for role, override in (("primary", primary), ("secondary", secondary))}
    if models["primary"].identity == models["secondary"].identity:
        raise ValueError("기본·보완 역할은 서로 다른 실제 모델이어야 합니다")
    return cfg, models
