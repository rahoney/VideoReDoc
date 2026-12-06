"""CLI adapter with explicit target, no automatic fallback, and preserved envelopes."""
from __future__ import annotations
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import time
from threading import Lock
import tomllib
import tempfile
from .config import ROOT

LIMIT = re.compile(r'hit your .*limit|usage limit|rate limit|quota|exceeded|\b429\b',re.I)


def execution_settings(spec, lean):
    if lean and spec.backend == 'claude':
        return dict(cli_context='claude-tools-v1')
    return {}


def parse_json(text, *, whole=False):
    if whole:
        # Preserve Markdown fences inside JSON string fields (supports LF and CRLF).
        envelope = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", text.strip(), re.S | re.I)
        return json.loads(envelope.group(1) if envelope else text)

    text=re.sub(r'```(?:json)?','',text).strip()
    try:return json.loads(text)
    except ValueError:
        decoder=json.JSONDecoder()
        for i,c in enumerate(text):
            if c in '{[':
                try:return decoder.raw_decode(text[i:])[0]
                except ValueError:pass
    raise ValueError('JSON 응답 없음')


@dataclass
class Response:
    ok: bool
    text: str
    stdout: str
    stderr: str
    error: str
    seconds: float
    actual_model: dict | None
    identity_source: str


class CLIClient:
    def __init__(self,config=ROOT/'config/vlm.toml',*,experimental_lean=False):
        self.cfg=tomllib.loads(Path(config).read_text())
        self.lean=experimental_lean
        self.calls=0
        self._lock=Lock()

    def ask(self,spec,prompt,images):
        return self._ask(spec,prompt,images,text_only=False)

    def ask_text(self,spec,prompt):
        # Text classification needs no file/tool access or image-reading instruction.
        with tempfile.TemporaryDirectory(prefix='videoknow-text-') as workdir:
            return self._ask(spec,prompt,[],text_only=True,workdir=workdir)

    def _ask(self,spec,prompt,images,*,text_only,workdir=None):
        profile=self.cfg['profiles'][spec.profile.split(':')[0]]
        paths=[str(Path(p).resolve()) for p in images]
        if not text_only and not paths:raise ValueError('이미지 입력이 필요합니다')
        full=prompt if text_only else '다음 이미지 파일을 직접 열어 확인하세요:\n'+'\n'.join(paths)+'\n\n'+prompt
        if spec.backend=='claude':
            cmd=['claude','-p','--model',spec.model,'--effort',spec.effort,'--allowedTools','Read','--output-format','json']
            if text_only:
                cmd=['claude','-p','--model',spec.model,'--effort',spec.effort,'--output-format','json',
                     '--tools','','--strict-mcp-config','--mcp-config','{"mcpServers":{}}','--disable-slash-commands']
            elif self.lean:
                cmd += ['--tools','Read','--strict-mcp-config','--disable-slash-commands']
        elif spec.backend=='agy':
            cmd=['agy','--model',f'{spec.model}-{spec.effort}','--mode','plan','--output-format','json']
            if paths:cmd+=['--add-dir',str(Path(paths[0]).parent)]
            cmd+=['-p',full]
        else:raise ValueError('정식 실제 추출은 현재 claude/agy만 지원합니다')
        with self._lock:self.calls+=1
        t0=time.monotonic()
        try:
            r=subprocess.run(cmd,input=full if spec.backend=='claude' else None,capture_output=True,text=True,
                             timeout=profile.get('timeout',300),cwd=workdir if text_only else str(Path(paths[0]).parent))
        except subprocess.TimeoutExpired:
            return Response(False,'','','','timeout',time.monotonic()-t0,None,'none')
        body=r.stdout.strip();err=r.stderr[-2000:];actual=None;identity='cli_target_only';envelope_failed=False
        try:
            envelope=json.loads(body)
            if isinstance(envelope,dict):
                result=envelope.get('result',envelope.get('text',envelope.get('response')))
                if isinstance(result,str):body=result
                # Provider/CLI metadata only, never model-authored fields inside result text.
                usage=envelope.get('modelUsage',{})
                names=list(usage) if isinstance(usage,dict) else []
                reported=envelope.get('model')
                if isinstance(reported,str):names.append(reported)
                names=sorted(set(names))
                if len(names)==1 and (names[0]==spec.model or names[0].startswith(spec.model+'-')):
                    actual=dict(backend=spec.backend,model=spec.model,reported_name=names[0]);identity='cli_envelope'
                if envelope.get('is_error') or envelope.get('status') in ('ERROR','FAILED','FAILURE'):
                    err=body;envelope_failed=True
        except ValueError:pass
        error=(err or f'CLI failure {r.returncode}') if r.returncode or envelope_failed else ('empty response' if not body else '')
        # Valid source content can discuss API quotas; that is not a transport error.
        try:structured=isinstance(json.loads(body),(dict,list))
        except ValueError:structured=False
        if not structured and LIMIT.search(body[:500]):error=body[:500]
        return Response(not bool(error),body,r.stdout,r.stderr,error,time.monotonic()-t0,actual,identity)
