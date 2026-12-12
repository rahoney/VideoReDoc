from __future__ import annotations
import argparse
import json
from pathlib import Path
from .importer import import_results
from .assemble import build

_DOCUMENT_FLAGS = frozenset({
    "--out", "--srt", "--language", "--output-language", "--ocr-language", "--profile",
    "--audio-preset", "--ko-correction", "--use-local-stt", "--stt-python", "--stt-model",
    "--assets", "--synthesis-profile", "--sample-seconds", "--prepare-only",
    "--topic", "--format", "--screen",
})


def _normalize_argv(incoming: list[str], subcommands: set[str]) -> list[str]:
    if not incoming:
        return incoming
    first = incoming[0]
    if first == "run-o":  # Historical command-line alias.
        return ["analyze-document", *incoming[1:]]
    if first in subcommands or first in ("-h", "--help"):
        return incoming
    has_doc_flag = any(
        arg in _DOCUMENT_FLAGS or any(arg.startswith(flag + "=") for flag in _DOCUMENT_FLAGS)
        for arg in incoming
    )
    looks_like_path = (
        not first.startswith("-")
        and ("/" in first or "\\" in first or "." in Path(first).name or Path(first).exists())
    )
    if has_doc_flag or looks_like_path:
        return ["document", *incoming]
    return incoming


def main(argv: list[str] | None = None):
    ap = argparse.ArgumentParser(
        description="VideoReDoc · Convert videos into self-contained knowledge documents",
        epilog="Shorthand: vrd <video> --out <dir> (same as `vrd document`) · GUI: vrd gui --port 8766",
    )
    commands = ap.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("import-results", help="기존 두 모델 결과를 보존·검증·캐시(모델 호출 없음)")
    for name in ("primary", "secondary", "frames", "out"):
        cmd.add_argument(f"--{name}", required=True, type=Path)
    for name in ("pipeline", "vlm", "srt", "times"):
        cmd.add_argument(f"--{name}", type=Path)
    cmd.add_argument("--primary-profile")
    cmd.add_argument("--secondary-profile")
    cmd.add_argument("--video-id")
    cmd = commands.add_parser("build", help="저장 결과의 주장 대조·문서 조립(모델 호출 없음)")
    cmd.add_argument("folder", type=Path)
    cmd.add_argument("--pipeline", type=Path)
    cmd = commands.add_parser("run", help="기존 전체 화면 추출(회귀/비교용); 설명 중심 처리는 run-focused")
    cmd.add_argument("video",type=Path)
    cmd.add_argument("--srt",required=True,type=Path)
    cmd.add_argument("--out",required=True,type=Path)
    cmd.add_argument("--times",help="시험 시각 쉼표 목록, 생략하면 전체 영상 후보 검출")
    cmd=commands.add_parser('segment-speech',help='기존 STT를 의미 단위로 묶고 분류(화면/영상 재추출 없음)')
    cmd.add_argument('video',type=Path)
    cmd.add_argument('--srt',required=True,type=Path)
    cmd.add_argument('--out',required=True,type=Path)
    cmd.add_argument('--start',type=float,default=0.)
    cmd.add_argument('--end',type=float)
    cmd.add_argument('--profile')
    cmd.add_argument('--prepare-only',action='store_true',help='외부 호출 없이 원문 범위와 전송 예정 요청만 준비')
    for name in ('pipeline','vlm'):cmd.add_argument('--'+name,type=Path)
    cmd=commands.add_parser('finish-focused',help='검증한 선별 결과를 유지하며 상세 읽기만 실행/재개')
    cmd.add_argument('folder',type=Path)
    for name in ('pipeline','vlm'):cmd.add_argument('--'+name,type=Path)
    cmd=commands.add_parser('run-focused',help='STT 의미 단위 → 화면 영역 선별 → 두 모델 crop 상세 추출')
    cmd.add_argument('video',type=Path)
    cmd.add_argument('--speech',required=True,type=Path)
    cmd.add_argument('--out',required=True,type=Path)
    cmd.add_argument('--times',help='기능 시험 시각 쉼표 목록; 생략하면 처리 범위의 자동 후보')
    cmd.add_argument('--prepare-only',action='store_true')
    cmd.add_argument('--select-only',action='store_true',help='화면 선별만 실행하고 상세 추출 요청은 준비만 수행')
    cmd.add_argument('--selection-overrides',type=Path,help='원본 대조 후 기록한 선택 ROI 보정 파일')
    for name in ('pipeline','vlm'):cmd.add_argument('--'+name,type=Path)
    for name in ('review','check-final'):
        cmd=commands.add_parser(name,help="원본 확인/최종 검수 상태 계산(모델 호출 없음)")
        cmd.add_argument('folder',type=Path)
    cmd=commands.add_parser('resolve',help="원본 확인·보류·예외·철회 기록 추가")
    cmd.add_argument('folder',type=Path)
    cmd.add_argument('--target',required=True,dest='target_id')
    cmd.add_argument('--decision',required=True,choices=['verify','acknowledge','exception','defer','revoke'])
    cmd.add_argument('--reviewer',required=True)
    cmd.add_argument('--reviewer-kind',default='human',choices=['human','agent'])
    cmd.add_argument('--reason',required=True)
    for name in ('value','unit','entity','region','label','data-time'):
        cmd.add_argument('--'+name)
    cmd.add_argument('--value-type',choices=['number','date','number_list'])
    cmd=commands.add_parser('finalize',help="남은 검토가 없는 현재 자료의 명시적 최종 승인/철회")
    cmd.add_argument('folder',type=Path)
    cmd.add_argument('--decision',required=True,choices=['approve','revoke'])
    cmd.add_argument('--reviewer',required=True)
    cmd.add_argument('--reason',required=True)
    cmd=commands.add_parser('search',help='저장된 화면 기록과 자막 검색')
    cmd.add_argument('folder',type=Path)
    cmd.add_argument('query')
    cmd=commands.add_parser('export',help='근거를 포함한 결과 폴더 복사')
    cmd.add_argument('folder',type=Path)
    cmd.add_argument('--out',type=Path,dest='destination',help='내보내기 대상 경로. 생략 시 설정의 내보내기 경로 사용')
    cmd.add_argument('--config',type=Path,help='내보내기 경로를 읽을 TOML 설정')
    cmd.add_argument('--partial',action='store_true',help='미검수 부분 결과로 명시')
    from .pipeline.cli import configure as configure_analysis
    configure_analysis(commands)
    from .document import configure as configure_document, document
    configure_document(commands)
    from .subtitles import configure as configure_subtitle, run_subtitle_cli
    configure_subtitle(commands)
    from .gui import configure as configure_gui
    configure_gui(commands)
    import sys
    incoming = list(sys.argv[1:] if argv is None else argv)
    incoming = _normalize_argv(incoming, set(commands.choices))
    args = vars(ap.parse_args(incoming))
    command = args.pop("command")
    try:
        if command == "gui":
            from .gui.server import serve
            serve(**args)
            return 0
        if command == "document":
            topics = args.pop("topics", None) or []
            doc_format = args.pop("doc_format", None)
            screens = args.pop("screens", None) or []
            if topics or doc_format or screens:
                args["document_tags"] = {"topics": topics, "format": doc_format, "screens": screens}
            entry = document(**args, progress=lambda s: print(s, file=sys.stderr, flush=True))
            checks = {"status": "prepared" if args["prepare_only"] else "complete", "entry": str(entry)}
        elif command == "subtitle":
            checks = run_subtitle_cli(**args, progress=lambda s: print(s, file=sys.stderr, flush=True))
        elif command == "analyze-document":
            from .pipeline.cli import run as analyze_document
            checks = analyze_document(**args)
        elif command in ('search','export'):
            from .delivery import search, export
            checks=(search if command=='search' else export)(**args)
        elif command in ('review','check-final'):
            checks=build(args['folder'])
            if command=='check-final':checks={**checks,'status':'complete' if checks['final_review_passed'] else 'blocked'}
        elif command in ('resolve','finalize'):
            from .review import record
            if command=='resolve':
                mapping={'value':'raw_value','unit':'unit_kind','entity':'entity','region':'region','label':'label_key','data_time':'data_time','value_type':'value_type'}
                chosen={dest:args.pop(src) for src,dest in mapping.items() if args.get(src) is not None}
                for src in mapping:args.pop(src,None)
                args['chosen']=chosen or None
            else:args['target_id']='final'
            checks=record(**args)
        elif command=='finish-focused':
            from .focused import finish_focused
            for name in ('pipeline','vlm'):
                if args[name] is None:args.pop(name)
            checks=finish_focused(**args)
        elif command=='run-focused':
            from .focused import run_focused
            for name in ('pipeline','vlm'):
                if args[name] is None:args.pop(name)
            if args['times'] is not None:args['times']=[float(t) for t in args['times'].split(',')]
            checks=run_focused(**args)
        elif command=='segment-speech':
            from .speech import segment_speech
            for name in ('pipeline','vlm'):
                if args[name] is None:args.pop(name)
            checks=segment_speech(**args)
        elif command == "run":
            from .run import run_video
            if args["times"] is not None:args["times"]=[float(t) for t in args["times"].split(",")]
            checks=run_video(**args)
            checks={**checks,"status":checks["assembly"]["status"]}
        elif command == "build":
            if args["pipeline"] is None: args.pop("pipeline")
            checks = build(**args)
        else:
            checks = _import(args)
    except (ValueError, OSError, KeyError, RuntimeError) as e:
        ap.exit(1, f"오류: {e}\n")
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 0 if checks["status"] == "complete" or (command in ('segment-speech','run-focused','analyze-document','document') and checks['status']=='prepared') else 2


def _import(args):
    if args["times"]:
        args["times"] = json.loads(args["times"].read_text())
    return import_results(**args)


if __name__ == "__main__":
    raise SystemExit(main())
