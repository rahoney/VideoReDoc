"""영상 지식 폴더 파이프라인. 음성 전사와 화면 관측을 출처가 있는 독자 문서로 조립한다."""

import tomllib
from pathlib import Path


def _project_version() -> str:
    # A source checkout can be updated without reinstalling the package.
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    try:
        with project.open("rb") as stream:
            metadata = tomllib.load(stream).get("project", {})
        if metadata.get("name") == "videoredoc" and metadata.get("version"):
            return metadata["version"]
    except (OSError, tomllib.TOMLDecodeError):
        pass

    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("videoredoc")
    except PackageNotFoundError:
        return ""


__version__ = _project_version()
