"""Frozen Markdown exporters for verifying unversioned completed bundles.

These implementations are used only against saved manifests during recovery.
"""

import re
from urllib.parse import quote


FORMAT_V6 = "legacy-6"
FORMAT_V7 = "legacy-7"
_ASCII_PUNCT = frozenset(r"""!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~""")
_MD_TITLE_RE = r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))"""
_MD_INLINE_TAIL_RE = re.compile(
    r"\((\s*)"
    r"(?:<(?:\./)?(knowledge\.md|data\.json|evidence\.jsonl)(#[^>\r\n\s]*)?>|"
    r"(?:\./)?(knowledge\.md|data\.json|evidence\.jsonl)(#[^)\s]*)?)"
    rf"((?:\s+{_MD_TITLE_RE})?\s*)\)"
)
_MD_ANY_TAIL_RE = re.compile(
    r"\(\s*(?:<[^>\r\n]*>|[^)\s]+)"
    rf"(?:\s+{_MD_TITLE_RE})?\s*\)"
)
_MD_REF_FULL_RE = re.compile(
    r"^([ ]{0,3}\[(?:\\.|[^\]\\])+\]:[ \t]*(?:\r?\n[ \t]*)?)"
    r"(?:<(?:\./)?(knowledge\.md|data\.json|evidence\.jsonl)(#[^>\r\n\s]*)?>|"
    r"(?:\./)?(knowledge\.md|data\.json|evidence\.jsonl)(#[^\s]*)?)"
    rf"((?:[ \t]+|[ \t]*\r?\n[ \t]*){_MD_TITLE_RE})?([ \t]*(?:\r?\n|$))"
)
_MD_ANY_REF_FULL_RE = re.compile(
    r"^[ ]{0,3}\[(?:\\.|[^\]\\])+\]:[ \t]*(?:\r?\n[ \t]*)?"
    r"(?:<[^>\r\n]*>|[^\s<>]+)"
    rf"(?:(?:[ \t]+|[ \t]*\r?\n[ \t]*){_MD_TITLE_RE})?[ \t]*(?:\r?\n|$)"
)
_BQ_RE = re.compile(r"^[ ]{0,3}>[ ]?")
_LIST_MARKER_RE = re.compile(r"^([ ]{0,3})([-+*]|\d{1,9}[.)])([ \t]+|$)")
_ATX_HEADING_RE = re.compile(r"^[ ]{0,3}#{1,6}(?:[ \t]|$)")
_THEMATIC_BREAK_RE = re.compile(r"^[ ]{0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_SETEXT_UNDERLINE_RE = re.compile(r"^[ ]{0,3}(?:=+|-+)[ \t]*$")
_GFM_DELIM_CELL_RE = re.compile(r"^[ \t]*:?-{1,}:?[ \t]*$")
_HTML_BLOCK_1_RE = re.compile(r"^[ ]{0,3}<(?:pre|script|style|textarea)(?:[\s>]|$)", re.IGNORECASE)
_HTML_BLOCK_1_END_RE = re.compile(r"</(?:pre|script|style|textarea)>", re.IGNORECASE)
_HTML_BLOCK_2_RE = re.compile(r"^[ ]{0,3}<!--")
_HTML_BLOCK_3_RE = re.compile(r"^[ ]{0,3}<\?")
_HTML_BLOCK_4_RE = re.compile(r"^[ ]{0,3}<![A-Za-z]")
_HTML_BLOCK_5_RE = re.compile(r"^[ ]{0,3}<!\[CDATA\[")
_HTML_BLOCK_6_RE = re.compile(
    r"^[ ]{0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    r"dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|"
    r"h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|"
    r"ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul)"
    r"(?:[\s/>]|$)",
    re.IGNORECASE,
)
_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")


def _try_consume_ref_def(entries, start, renamed, version):
    """If a CommonMark link reference definition starts at entries[start], return (rewritten, next_idx)."""
    if not re.match(r"^[ ]{0,3}\[", entries[start][0]):
        return None
    end = start
    n = len(entries)
    while end < n and not entries[end][1] and entries[end][0].strip():
        end += 1
    chunk = "".join(entries[k][0] for k in range(start, end))
    # Try matching our target files first, then any generic CommonMark ref def
    match = _MD_REF_FULL_RE.match(chunk)
    if match:
        consumed_lines = chunk[: match.end()].splitlines(keepends=True)
        return _replace_ref_def(match, renamed, version), start + len(consumed_lines)
    any_match = _MD_ANY_REF_FULL_RE.match(chunk)
    if any_match:
        consumed_lines = chunk[: any_match.end()].splitlines(keepends=True)
        return chunk[: any_match.end()], start + len(consumed_lines)
    return None


def _replace_ref_def(match, renamed, version):
    prefix, angle_target, angle_anchor, bare_target, bare_anchor, title, suffix = match.groups()
    destination = _renamed_markdown_destination(angle_target, angle_anchor, bare_target, bare_anchor, renamed, version)
    return match[0] if destination is None else f"{prefix}{destination}{title or ''}{suffix}"


def _renamed_markdown_destination(angle_target, angle_anchor, bare_target, bare_anchor, renamed, version):
    target = angle_target or bare_target
    name = renamed.get(target, target if version == FORMAT_V6 else None)
    if name is None:
        return None
    anchor = angle_anchor or bare_anchor or ""
    destination = quote(name, safe="-_.~") + anchor
    # Angle destinations allow literal parentheses that could terminate a bare destination.
    if version == FORMAT_V7 and angle_target and any(char in anchor for char in "()"):
        return f"<{destination}>"
    return destination


def _leading_indent(line):
    col = 0
    for ch in line:
        if ch == " ":
            col += 1
        elif ch == "\t":
            col += 4 - (col % 4)
        else:
            break
    return col


def _strip_columns(line, width):
    col = 0
    idx = 0
    n = len(line)
    while idx < n and col < width:
        ch = line[idx]
        if ch == " ":
            col += 1
            idx += 1
        elif ch == "\t":
            step = 4 - (col % 4)
            if col + step > width:
                break
            col += step
            idx += 1
        else:
            break
    return line[:idx], line[idx:]


def _scan_code_span(text, pos):
    """If a valid CommonMark inline code span starts at pos, return end index; else None."""
    length = len(text)
    end_ticks = pos
    while end_ticks < length and text[end_ticks] == "`":
        end_ticks += 1
    delim = text[pos:end_ticks]
    close = text.find(delim, end_ticks)
    while close != -1 and (
        (close > 0 and text[close - 1] == "`")
        or (close + len(delim) < length and text[close + len(delim)] == "`")
    ):
        close = text.find(delim, close + len(delim))
    return None if close == -1 else close + len(delim)


def _find_closing_bracket(text, start):
    """Find matching unescaped ']' for '[' at start, skipping code spans and nested brackets."""
    pos = start + 1
    length = len(text)
    depth = 0
    while pos < length:
        ch = text[pos]
        if ch == "\\" and pos + 1 < length and text[pos + 1] in _ASCII_PUNCT:
            pos += 2
            continue
        if ch == "`":
            span_end = _scan_code_span(text, pos)
            if span_end is not None:
                pos = span_end
                continue
            while pos < length and text[pos] == "`":
                pos += 1
            continue
        if ch == "[":
            depth += 1
            pos += 1
            continue
        if ch == "]":
            if depth == 0:
                return pos
            depth -= 1
            pos += 1
            continue
        pos += 1
    return -1


def _rewrite_markdown_inline(text, renamed, version):
    """Rewrite Markdown inline links across a paragraph/heading outside escapes and code spans."""
    out = []
    pos = 0
    length = len(text)
    while pos < length:
        ch = text[pos]
        if ch == "\\" and pos + 1 < length and text[pos + 1] in _ASCII_PUNCT:
            out.append(text[pos : pos + 2])
            pos += 2
            continue
        if ch == "`":
            span_end = _scan_code_span(text, pos)
            if span_end is not None:
                out.append(text[pos:span_end])
                pos = span_end
            else:
                end_ticks = pos
                while end_ticks < length and text[end_ticks] == "`":
                    end_ticks += 1
                out.append(text[pos:end_ticks])
                pos = end_ticks
            continue
        if ch == "[":
            close_b = _find_closing_bracket(text, pos)
            if close_b != -1 and close_b + 1 < length and text[close_b + 1] == "(":
                match = _MD_INLINE_TAIL_RE.match(text, close_b + 1)
                if match:
                    ws_before, angle_target, angle_anchor, bare_target, bare_anchor, rest = match.groups()
                    destination = _renamed_markdown_destination(
                        angle_target, angle_anchor, bare_target, bare_anchor, renamed, version,
                    )
                    if destination is None:
                        out.append(text[pos:match.end()])
                    else:
                        out.append(text[pos : close_b + 1])
                        out.append(f"({ws_before}{destination}{rest})")
                    pos = match.end()
                    continue
                other = _MD_ANY_TAIL_RE.match(text, close_b + 1)
                if other:
                    out.append(text[pos : other.end()])
                    pos = other.end()
                    continue
        out.append(ch)
        pos += 1
    return "".join(out)


def _list_interrupts_paragraph(stripped, match):
    marker = match.group(2)
    rest = stripped[match.end():].strip()
    if not rest:
        return False
    if marker[-1] in ".)":
        return marker[:-1] == "1"
    return True


def _unescaped_pipe_positions(text):
    positions = []
    bs = 0
    for idx, ch in enumerate(text):
        if ch == "\\":
            bs += 1
        else:
            if ch == "|" and bs % 2 == 0:
                positions.append(idx)
            bs = 0
    return positions


def _gfm_cell_count(stripped):
    s = stripped.strip(" \t")
    if not s:
        return 0
    pipes = _unescaped_pipe_positions(s)
    if not pipes:
        return 0
    start = 1 if pipes[0] == 0 else 0
    end = len(s) - 1 if pipes[-1] == len(s) - 1 and len(s) > 1 else len(s)
    inner = s[start:end]
    return len(_unescaped_pipe_positions(inner)) + 1


def _gfm_delimiter_cols(stripped):
    s = stripped.strip(" \t")
    if "|" not in s or "\\" in s:
        return 0
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    cells = s.split("|")
    if not cells or not all(_GFM_DELIM_CELL_RE.match(cell) for cell in cells):
        return 0
    return len(cells)


def _html_block_kind(stripped):
    if _HTML_BLOCK_1_RE.match(stripped):
        return 1
    if _HTML_BLOCK_2_RE.match(stripped):
        return 2
    if _HTML_BLOCK_3_RE.match(stripped):
        return 3
    if _HTML_BLOCK_4_RE.match(stripped):
        return 4
    if _HTML_BLOCK_5_RE.match(stripped):
        return 5
    if _HTML_BLOCK_6_RE.match(stripped):
        return 6
    return 0


def _html_block_ends(kind, stripped):
    if kind == 1:
        return bool(_HTML_BLOCK_1_END_RE.search(stripped))
    if kind == 2:
        return "-->" in stripped
    if kind == 3:
        return "?>" in stripped
    if kind == 4:
        return ">" in stripped
    if kind == 5:
        return "]]>" in stripped
    return False


def _is_gfm_table_start(entries, idx):
    if idx + 1 >= len(entries):
        return False
    line0, lazy0 = entries[idx]
    line1, lazy1 = entries[idx + 1]
    if lazy0 or lazy1:
        return False
    delim_cols = _gfm_delimiter_cols(line1.rstrip("\r\n"))
    if not delim_cols:
        return False
    return _gfm_cell_count(line0.rstrip("\r\n")) == delim_cols


def _rewrite_gfm_table_row(line, renamed, version):
    """Rewrite inline Markdown links independently inside each unescaped-pipe GFM table cell."""
    pipes = _unescaped_pipe_positions(line)
    if not pipes:
        return _rewrite_markdown_inline(line, renamed, version)
    parts = []
    start = 0
    for pos in pipes:
        parts.append(_rewrite_markdown_inline(line[start:pos], renamed, version))
        parts.append("|")
        start = pos + 1
    parts.append(_rewrite_markdown_inline(line[start:], renamed, version))
    return "".join(parts)


def _is_valid_fence_open(stripped):
    fence = _FENCE_OPEN_RE.match(stripped)
    if not fence:
        return None
    token = fence.group(1)
    if token[0] == "~" or "`" not in stripped[fence.end():]:
        return token[0], len(token)
    return None


def _is_lazy_continuation_candidate(line):
    stripped = line.rstrip("\r\n")
    if not stripped.strip():
        return False
    if _BQ_RE.match(line):
        return False
    if _ATX_HEADING_RE.match(stripped) or _THEMATIC_BREAK_RE.match(stripped):
        return False
    if _is_valid_fence_open(stripped):
        return False
    if _html_block_kind(stripped):
        return False
    if _LIST_MARKER_RE.match(stripped):
        return False
    return True


def _is_gfm_table_body_stop(entry, version):
    line, is_lazy = entry
    if is_lazy:
        return True
    stripped = line.rstrip("\r\n")
    if not stripped.strip():
        return True
    if _BQ_RE.match(line) or _ATX_HEADING_RE.match(stripped) or _THEMATIC_BREAK_RE.match(stripped):
        return True
    if _is_valid_fence_open(stripped) or _html_block_kind(stripped):
        return True
    # A table is a block boundary. A following list can start at any number.
    marker = _LIST_MARKER_RE.match(stripped)
    return bool(marker and (version == FORMAT_V7 or _list_interrupts_paragraph(stripped, marker)))


def _rewrite_blocks(entries, renamed, version):
    """Rewrite Markdown block/inline links on [(line, is_lazy), ...] and return (text, ends_open_para)."""
    result = []
    para_lines = []
    n = len(entries)
    i = 0
    last_open_para = False

    def flush_para():
        nonlocal last_open_para
        if para_lines:
            result.append(_rewrite_markdown_inline("".join(para_lines), renamed, version))
            para_lines.clear()
        last_open_para = False

    while i < n:
        line, is_lazy = entries[i]
        stripped = line.rstrip("\r\n")

        # Lazy continuation lines ONLY continue an open paragraph (never start Setext/table/blocks)
        if is_lazy:
            para_lines.append(line)
            last_open_para = True
            i += 1
            continue

        # 1. Blank line terminates paragraph
        if not stripped.strip():
            flush_para()
            result.append(line)
            i += 1
            continue

        # 2. Setext heading underline terminates current paragraph (non-lazy only)
        if para_lines and _SETEXT_UNDERLINE_RE.match(stripped):
            flush_para()
            result.append(line)
            i += 1
            continue

        # 3. Fenced code block (can interrupt paragraph)
        fence = _is_valid_fence_open(stripped)
        if fence:
            flush_para()
            fence_char, fence_len = fence
            close_re = re.compile(rf"^[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$")
            result.append(line)
            i += 1
            while i < n:
                f_line, f_lazy = entries[i]
                if f_lazy:
                    break
                result.append(f_line)
                if close_re.match(f_line.rstrip("\r\n")):
                    i += 1
                    break
                i += 1
            continue

        # 4. HTML block types 1-6 (can interrupt paragraph; verbatim)
        html_kind = _html_block_kind(stripped)
        if html_kind:
            flush_para()
            result.append(line)
            i += 1
            if html_kind == 6:
                while i < n and not entries[i][1] and entries[i][0].strip():
                    result.append(entries[i][0])
                    i += 1
            elif not _html_block_ends(html_kind, stripped):
                while i < n and not entries[i][1]:
                    h_line = entries[i][0]
                    result.append(h_line)
                    i += 1
                    if _html_block_ends(html_kind, h_line.rstrip("\r\n")):
                        break
            continue

        # 5. Blockquote container (recursive, including CommonMark lazy continuations)
        if _BQ_RE.match(line):
            flush_para()
            prefixes, inners = [], []
            while i < n:
                cur_line, cur_lazy = entries[i]
                if cur_lazy:
                    if _rewrite_blocks(inners, {}, version)[1]:
                        prefixes.append("")
                        inners.append((cur_line, True))
                        i += 1
                        continue
                    break
                bq = _BQ_RE.match(cur_line)
                if bq:
                    prefixes.append(cur_line[: bq.end()])
                    inners.append((cur_line[bq.end() :], False))
                    i += 1
                    continue
                if (
                    _rewrite_blocks(inners, {}, version)[1]
                    and _is_lazy_continuation_candidate(cur_line)
                ):
                    prefixes.append("")
                    inners.append((cur_line, True))
                    i += 1
                    continue
                break
            rewritten_inner, inner_open = _rewrite_blocks(inners, renamed, version)
            out_lines = rewritten_inner.splitlines(keepends=True)
            if len(out_lines) != len(prefixes):
                result.append("".join(p + s for p, (s, _) in zip(prefixes, inners)))
            else:
                result.append("".join(p + s for p, s in zip(prefixes, out_lines)))
            last_open_para = inner_open
            continue

        # 6. ATX heading
        if _ATX_HEADING_RE.match(stripped):
            flush_para()
            result.append(_rewrite_markdown_inline(line, renamed, version))
            i += 1
            continue

        # 7. Thematic break
        if _THEMATIC_BREAK_RE.match(stripped):
            flush_para()
            result.append(line)
            i += 1
            continue

        # 8. Indented code block (only when not in a paragraph)
        if not para_lines and _leading_indent(line) >= 4:
            last_open_para = False
            result.append(line)
            i += 1
            while i < n and not entries[i][1]:
                if not entries[i][0].strip():
                    j = i
                    while j < n and not entries[j][1] and not entries[j][0].strip():
                        j += 1
                    if j < n and not entries[j][1] and _leading_indent(entries[j][0]) >= 4:
                        result.extend(e[0] for e in entries[i:j])
                        i = j
                        continue
                    break
                if _leading_indent(entries[i][0]) >= 4:
                    result.append(entries[i][0])
                    i += 1
                    continue
                break
            continue

        # 9. List item container (recursive, including CommonMark lazy continuations)
        lm = _LIST_MARKER_RE.match(stripped)
        if lm and (not para_lines or _list_interrupts_paragraph(stripped, lm)):
            flush_para()
            lead_spaces, marker, after_ws = lm.groups()
            after_cols = _leading_indent(after_ws)
            base_cols = len(lead_spaces) + len(marker)
            if not stripped[lm.end():].strip():
                content_indent = base_cols + 1
                first_prefix = line[: base_cols + (1 if len(after_ws) >= 1 else 0)]
                first_inner = line[len(first_prefix) :]
            elif after_cols >= 5:
                content_indent = base_cols + 1
                first_prefix = line[: base_cols + 1]
                first_inner = line[base_cols + 1 :]
            else:
                content_indent = base_cols + after_cols
                first_prefix = line[: lm.end()]
                first_inner = line[lm.end() :]
            prefixes = [first_prefix]
            inners = [(first_inner, False)]
            i += 1
            while i < n:
                cur_line, cur_lazy = entries[i]
                if cur_lazy:
                    if _rewrite_blocks(inners, {}, version)[1]:
                        prefixes.append("")
                        inners.append((cur_line, True))
                        i += 1
                        continue
                    break
                if not cur_line.strip():
                    j = i
                    while j < n and not entries[j][1] and not entries[j][0].strip():
                        j += 1
                    if j < n and not entries[j][1] and _leading_indent(entries[j][0]) >= content_indent:
                        for k in range(i, j):
                            prefixes.append("")
                            inners.append((entries[k][0], False))
                        i = j
                        continue
                    break
                if _leading_indent(cur_line) >= content_indent:
                    p_str, inner_str = _strip_columns(cur_line, content_indent)
                    prefixes.append(p_str)
                    inners.append((inner_str, False))
                    i += 1
                    continue
                if (
                    _rewrite_blocks(inners, {}, version)[1]
                    and _is_lazy_continuation_candidate(cur_line)
                ):
                    prefixes.append("")
                    inners.append((cur_line, True))
                    i += 1
                    continue
                break
            rewritten_inner, inner_open = _rewrite_blocks(inners, renamed, version)
            out_lines = rewritten_inner.splitlines(keepends=True)
            if len(out_lines) != len(prefixes):
                result.append("".join(p + s for p, (s, _) in zip(prefixes, inners)))
            else:
                result.append("".join(p + s for p, s in zip(prefixes, out_lines)))
            last_open_para = inner_open
            continue

        # 10. GFM table (can interrupt a non-lazy paragraph; rewritten independently per cell)
        if _is_gfm_table_start(entries, i):
            flush_para()
            result.append(_rewrite_gfm_table_row(entries[i][0], renamed, version))
            result.append(entries[i + 1][0])
            i += 2
            while i < n and not _is_gfm_table_body_stop(entries[i], version):
                result.append(_rewrite_gfm_table_row(entries[i][0], renamed, version))
                i += 1
            continue

        # 11. Link reference definitions (only when not continuing a paragraph)
        if not para_lines:
            consumed = _try_consume_ref_def(entries, i, renamed, version)
            if consumed is not None:
                last_open_para = False
                rewritten_ref, i = consumed
                result.append(rewritten_ref)
                continue

        # 12. Paragraph line
        para_lines.append(line)
        last_open_para = True
        i += 1

    if para_lines:
        result.append(_rewrite_markdown_inline("".join(para_lines), renamed, version))
        return "".join(result), True
    return "".join(result), last_open_para


def rewrite_markdown_links(text, renamed, version):
    """Rewrite relative inline and reference Markdown links following CommonMark & GFM rules."""
    entries = [(line, False) for line in text.splitlines(keepends=True)]
    return _rewrite_blocks(entries, renamed, version)[0]
