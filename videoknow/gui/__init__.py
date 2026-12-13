"""Local web interface for the existing video document pipeline."""

from pathlib import Path
import sys

from ..config import ROOT

DEFAULT_STATE = ROOT / "library" / ("gui-macos" if sys.platform == "darwin" else "gui")


def configure(commands):
    parser = commands.add_parser("gui", help="로컬 브라우저에서 영상 작업과 결과 열기")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--config", type=Path, default=ROOT / "config/pipeline.toml")
