#!/usr/bin/env python3
"""flow_svg.py: ops-workflow-design's flow kit (SKB-144). One flow text, drawn on a page.

The flow text is a Zynkr Atlas workflow body, unchanged. Its frontmatter holds `steps:` lines,
`"<id> | <kind> | <title>[ | ref=<slug> | by=internal|external | col=N]"`, grouped under
`"## <phase>"` lines, and `flow:` lines, `"a -> b[ | label]"` for the main path (the spine) and
`"a ~> b[ | label]"` for reads and writes (plumbing). This file:

  - parses it exactly as Atlas does (zynkr-atlas src/lib/steps.ts and declarations.ts): the same
    twelve kinds, the same caps (200 steps, 300 lines, titles of 60, phase names of 40), the same
    drops and the same warnings;
  - lays it out exactly as Atlas's canvas does since ATL-147 (D-190): the stacked rule of
    layout_stacked below, at most four backend steps to a column as on Atlas's canvas, and with
    none of the page's `break` lines, which Atlas never reads; `col=` is parsed, as Atlas parses
    it, and moves nothing;
  - draws it as ONE self-contained SVG: lanes FE · BE · DB, each step in its kind's shape and fill,
    lines routed orthogonally around the boxes, every colour inline from references/flow-colours.json,
    the root stamped data-flow-colours="<registry version>", and the same input gives the same bytes;
  - lints it: V4, V5, V6, V9, V12 (label length), overlapping boxes, labels or notes, and anything
    Atlas would drop or cut (`parse`), with validation.md's severities. V14 is a written rule since
    D-190: both drawings stack a column, so lint counts no steps per column.

It also draws three page-only kinds Atlas has no kind for yet: `context` (encoding row 4),
`junction` (row 13) and `ephemeral` (row 15). Atlas would drop those steps, so lint warns, and a
flow that uses one stays a page drawing.

Since SKB-154 a page is drawn in the STACKED layout (references/page-drawing.md): a phase is a run
of columns, its steps stack top to bottom inside them, a store sits under the step that writes it,
a card shows what the frontmatter's `page:` list adds (a note, what runs the step, a link). Since
SKB-158 the page draws the OVERVIEW unless `--register audit` asks for the detail: every spine line,
one read or write line per data box, the rest listed on the boxes' W · R tags; hovering a step
lights its lines and calls out every card it joins. Since ATL-147 Atlas's canvas stacks the same
way, so `--layout canvas` places every step as the page does, less the `break` lines and at four to
a column, and draws it as Atlas draws its cards, every line included; plain `lint` checks the flow
as Atlas will draw it.

Since SKB-208 a page fragment (`--embed`) also carries what each card is about: pressing a card
opens a panel beside the drawing with its Input · Process · Output, the stores and steps it joins,
the reader's part, what it relies on and why. The kit fills it from the step cards under the
frontmatter, the `flow:` lines, `page:`, and one more list, `cards:`, which Atlas never reads.

  python3 flow_svg.py render <flow.md> [--embed [--id NAME] [--no-cards]] [--layout stacked|canvas]
                                       [--stack 2-6] [--out F] [--lang en|zh-TW] [--register audit|clean] [--registry P]
  python3 flow_svg.py table <flow.md> [--lang en|zh-TW] [--out F.html]
  python3 flow_svg.py lint <flow.md> [--layout canvas|stacked] [--register audit|clean] [--stack 2-6]
                                     [--lang en|zh-TW] [--json] [--registry P]
  python3 flow_svg.py --selftest

  dev only, beside the workbench's scripts/flow-golden.ts:
  python3 flow_svg.py compare <flow.md>... --goldens <dir>

render writes the SVG to --out, or to stdout; with --embed it writes an HTML fragment for a page
(legend, fit button, scroll box, the drawing inline, and the panel a pressed card opens; --no-cards
leaves the panel out, and --id names a second drawing on the same page). table writes the steps table that goes under
a drawing. lint prints validation.md's report (or --json) and
exits 1 when any rule is broken; warnings never change the exit. Exit 2 means it could not run.
Python 3.9, standard library only: a Mac's /usr/bin/python3 runs it with nothing to install.
"""

import heapq
import html
import io
import json
import math
import os
import re
import sys
import traceback
from bisect import bisect_left, bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REGISTRY = os.path.normpath(os.path.join(HERE, '..', 'references', 'flow-colours.json'))
FIXTURES = os.path.join(HERE, 'fixtures')


class KitError(Exception):
    """The kit could not run: a missing file or a bad registry. Exit 2, never a pass."""


# ----------------------------------------------------------------------------------------------
# JavaScript string semantics. Atlas's parser is TypeScript, so trimming, `\s` and slicing follow
# JavaScript's rules here, not Python's: the whitespace set differs (JS trims U+FEFF, Python does
# not; Python strips U+001C-U+001F and U+0085, JS does not) and `slice` counts UTF-16 code units.

JS_WS = ('\t\n\x0b\x0c\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009'
         '\u200a\u2028\u2029\u202f\u205f\u3000\ufeff')
_WS = ''.join('\\u%04x' % ord(c) for c in JS_WS)
S = '[' + _WS + ']'            # JS \s
NS = '[^' + _WS + ']'          # JS \S
DOT = '[^\\n\\r\\u2028\\u2029]'  # JS . (no s flag)


def js_trim(s):
    return s.strip(JS_WS)


def js_trim_start(s):
    return s.lstrip(JS_WS)


def js_len(s):
    return sum(2 if ord(c) > 0xFFFF else 1 for c in s)


def js_slice(s, n):
    """`s.slice(0, n)`: the first n UTF-16 code units. A cut through a pair keeps its high half."""
    if n <= 0:
        return ''
    out, units = [], 0
    for ch in s:
        u = 2 if ord(ch) > 0xFFFF else 1
        if units + u > n:
            if u == 2 and units + 1 == n:
                out.append(chr(0xD800 + ((ord(ch) - 0x10000) >> 10)))
            break
        out.append(ch)
        units += u
        if units == n:
            break
    return ''.join(out)


# ----------------------------------------------------------------------------------------------
# Frontmatter: Atlas's YAML subset (declarations.ts parseFrontmatter / splitFrontmatter).

ITEM_RE = re.compile('^' + S + '+-' + S + '+(' + DOT + '*)\\Z')
KEY_RE = re.compile('^([A-Za-z_][A-Za-z0-9_-]*):(?:' + S + '+(' + DOT + '*))?\\Z')
BLOCK_SCALAR_RE = re.compile('^([|>])([-+]?)([0-9]*)\\Z')
COMMENT_RE = re.compile(S + '+#' + DOT + '*\\Z')


def normalise_newlines(md):
    return re.sub('\r\n?', '\n', md)


def split_frontmatter(md):
    text = md[1:] if md.startswith('\ufeff') else md
    lines = text.split('\n')
    if js_trim(lines[0]) != '---':
        return None, text, {'code': 'no_frontmatter', 'field': '', 'detail': ''}
    for i in range(1, len(lines)):
        t = js_trim(lines[i])
        if t == '---' or t == '...':
            return '\n'.join(lines[1:i]), '\n'.join(lines[i + 1:]), None
    return None, text, {'code': 'unterminated_frontmatter', 'field': '', 'detail': ''}


def unquote(raw):
    s = js_trim(raw)
    if js_len(s) >= 2 and s.startswith('"') and s.endswith('"'):
        return s[1:-1].replace('\\"', '"').replace('\\\\', '\\'), None
    if js_len(s) >= 2 and s.startswith("'") and s.endswith("'"):
        return s[1:-1].replace("''", "'"), None
    if len(s) >= 1 and (s.startswith('"') or s.startswith("'")):
        return s, 'unterminated_quote'
    return js_trim(COMMENT_RE.sub('', s, count=1)), None


def split_flow_seq(inner):
    out, cur, quote = [], '', None
    for ch in inner:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur += ch
            continue
        if ch == '"' or ch == "'":
            quote = ch
            continue
        if ch == ',':
            out.append(cur)
            cur = ''
            continue
        cur += ch
    out.append(cur)
    return [t for t in (js_trim(x) for x in out) if t]


def indent_of(line):
    return len(line) - len(js_trim_start(line))


def read_block_scalar(lines, start, key_indent, style, chomp):
    collected = []
    i = start
    while i < len(lines):
        line = lines[i]
        if js_trim(line) == '':
            collected.append('')
            i += 1
            continue
        if indent_of(line) <= key_indent:
            break
        collected.append(line)
        i += 1
    while collected and collected[-1] == '':
        collected.pop()
    if not collected:
        return '', i
    content = min(indent_of(x) for x in collected if js_trim(x))
    dedented = ['' if js_trim(x) == '' else x[content:] for x in collected]
    if style == '|':
        value = '\n'.join(dedented)
    else:
        value, buf, blanks = '', [], 0
        for x in dedented:
            if x == '':
                if buf:
                    value += ' '.join(buf)
                    buf = []
                blanks += 1
                continue
            if blanks:
                value += '\n' * blanks
                blanks = 0
            buf.append(x)
        if buf:
            value += ' '.join(buf)
    if chomp == '+':
        value += '\n'
    return value, i


def parse_frontmatter(block):
    fm, warnings, current = {}, [], None
    lines = block.split('\n')
    i = 0
    while i < len(lines):
        line = lines[i]
        t = js_trim(line)
        if not t or t.startswith('#'):
            i += 1
            continue
        item = ITEM_RE.match(line)
        if item and current is not None:
            value, warning = unquote(item.group(1))
            if warning:
                warnings.append({'code': warning, 'field': current, 'detail': js_trim(item.group(1))})
            if isinstance(fm.get(current), list):
                fm[current].append(value)
            else:
                fm[current] = [value]
            i += 1
            continue
        kv = KEY_RE.match(line)
        if not kv:
            warnings.append({'code': 'unparsed_line', 'field': current if current is not None else '',
                             'detail': js_slice(js_trim(line), 120)})
            i += 1
            continue
        key = kv.group(1)
        rest = js_trim(kv.group(2) or '')
        current = key
        bs = BLOCK_SCALAR_RE.match(rest)
        if bs:
            fm[key], i = read_block_scalar(lines, i + 1, indent_of(line), bs.group(1), bs.group(2))
            continue
        i += 1
        if rest == '':
            fm[key] = []
            continue
        if rest.startswith('['):
            if not rest.endswith(']'):
                warnings.append({'code': 'unparsed_line', 'field': key, 'detail': js_slice(rest, 120)})
                fm[key] = []
                continue
            fm[key] = split_flow_seq(rest[1:-1])
            continue
        value, warning = unquote(rest)
        if warning:
            warnings.append({'code': warning, 'field': key, 'detail': js_slice(rest, 120)})
        fm[key] = value
    return fm, warnings


def read_frontmatter(text):
    """parseArtifact's first half: newlines, the --- block, the YAML subset. (fm, warnings, body)."""
    md = normalise_newlines(text)
    block, body, warning = split_frontmatter(md)
    warnings = [warning] if warning else []
    fm = {}
    if block is not None:
        fm, more = parse_frontmatter(block)
        warnings.extend(more)
    return fm, warnings, body


# ----------------------------------------------------------------------------------------------
# The step block (steps.ts parseStepBlock), with the page-only kinds when page=True.

ATLAS_KINDS = ('start', 'end', 'input', 'output', 'hitl', 'llm', 'deterministic',
               'gate', 'store', 'artifact', 'knowledge', 'offpage')
PAGE_ONLY_KINDS = ('context', 'junction', 'ephemeral')
MODES = ('llm', 'deterministic', 'hitl')
MAX_STEPS, MAX_FLOW, MAX_TITLE, MAX_PHASE_NAME = 200, 300, 60, 40
STEP_ID_RE = re.compile('[a-z][a-z0-9_]{0,31}\\Z')
PHASE_RE = re.compile('##' + S + '*(' + NS + DOT + '*)\\Z')
FLOW_RE = re.compile('(' + NS + '+)' + S + '*(->|~>)' + S + '*(' + NS + '+)\\Z')
COL_RE = re.compile('[0-9]{1,3}\\Z')
OMISSION_CODES = ('too_many_steps', 'step_malformed', 'step_id_invalid', 'step_id_duplicate',
                  'step_kind_unknown', 'step_ref_duplicate', 'flow_malformed', 'flow_unknown_step')


def empty_block():
    return {'steps': [], 'phases': [], 'flow': [], 'feSublane': 0, 'executionMode': None, 'warnings': []}


def as_array(v):
    arr = v if isinstance(v, list) else ([] if v is None else [v])
    return [x for x in arr if isinstance(x, str)]


def parse_step_block(fm, page=False, cuts=None):
    """Atlas cuts a long title or phase name and says nothing. A `cuts` list, when given, collects each
    cut for lint outside the block, so the block stays Atlas's."""
    warnings = []

    def warn(code, field, detail):
        warnings.append({'code': code, 'field': field, 'detail': detail})

    raw_steps, raw_flow = as_array(fm.get('steps')), as_array(fm.get('flow'))
    if not raw_steps and not raw_flow:
        return empty_block()
    eb = js_trim(fm['executed_by']) if isinstance(fm.get('executed_by'), str) else ''
    if eb and eb != 'external-user' and eb != 'internal-user':
        warn('override_unknown', 'executed_by', eb)
    fe_sublane = 1 if eb == 'internal-user' else 0
    em = js_trim(fm['execution_mode']) if isinstance(fm.get('execution_mode'), str) else ''
    if em and em not in MODES:
        warn('override_unknown', 'execution_mode', em)
    mode = em if em in MODES else None

    def is_header(raw):
        return PHASE_RE.match(js_trim(raw)) is not None

    step_lines = len([r for r in raw_steps if not is_header(r)])
    if step_lines > MAX_STEPS:
        warn('too_many_steps', 'steps', '%d > %d' % (step_lines, MAX_STEPS))
    if len(raw_flow) > MAX_FLOW:
        warn('too_many_steps', 'flow', '%d > %d' % (len(raw_flow), MAX_FLOW))
    budget, capped = MAX_STEPS, []
    for raw in raw_steps:
        if not is_header(raw):
            if budget == 0:
                break
            budget -= 1
        capped.append(raw)

    kinds = ATLAS_KINDS + PAGE_ONLY_KINDS if page else ATLAS_KINDS
    steps, phases, phase, ordinal, seen, bound = [], [], None, 0, set(), {}
    for i, raw in enumerate(capped):
        line = i + 1
        head = PHASE_RE.match(js_trim(raw))
        if head:
            whole = js_trim(head.group(1))
            if cuts is not None and js_len(whole) > MAX_PHASE_NAME:
                cuts.append({'what': 'phase', 'id': None, 'length': js_len(whole),
                             'kept': js_slice(whole, MAX_PHASE_NAME)})
            phases.append({'name': js_slice(whole, MAX_PHASE_NAME), 'from': ordinal + 1, 'to': ordinal})
            phase = len(phases) - 1
            continue
        parts = [js_trim(p) for p in raw.split('|')]
        if len(parts) < 3:
            warn('step_malformed', 'steps', js_slice(raw, 120))
            continue
        sid, kind, title, opts = parts[0], parts[1], parts[2], parts[3:]
        if not STEP_ID_RE.match(sid):
            warn('step_id_invalid', 'steps', js_slice(sid, 120))
            continue
        if sid in seen:
            warn('step_id_duplicate', 'steps', sid)
            continue
        if kind not in kinds:
            warn('step_kind_unknown', 'steps', '%s: %s' % (sid, kind))
            continue
        if not title:
            warn('step_malformed', 'steps', '%s: no title' % sid)
            continue
        ref = by = col = None
        for opt in opts:
            eq = opt.find('=')
            if eq < 1:
                warn('step_opt_malformed', 'steps', '%s: %s' % (sid, js_slice(opt, 60)))
                continue
            k, v = js_trim(opt[:eq]), js_trim(opt[eq + 1:])
            if k == 'ref':
                ref = v or None
            elif k == 'by':
                if v == 'internal':
                    by = 1
                elif v == 'external':
                    by = 0
                else:
                    warn('step_opt_malformed', 'steps', '%s: by=%s' % (sid, v))
                    by = None
            elif k == 'col':
                n = int(v) if COL_RE.match(v) else None
                if n is not None and 0 <= n <= MAX_STEPS:
                    col = n
                else:
                    warn('step_opt_malformed', 'steps', '%s: col=%s' % (sid, v))
                    col = None
            else:
                warn('step_opt_unknown', 'steps', '%s: %s' % (sid, k))
        bare = (ref[6:] if ref.startswith('atlas:') else ref) if ref else None
        if bare:
            if bare in bound:
                warn('step_ref_duplicate', 'steps', '%s: %s (%s)' % (sid, ref, bound[bare]))
                continue
            bound[bare] = sid
        seen.add(sid)
        ordinal += 1
        if phase is not None:
            phases[phase]['to'] = ordinal
        if cuts is not None and js_len(title) > MAX_TITLE:
            cuts.append({'what': 'step', 'id': sid, 'length': js_len(title), 'kept': js_slice(title, MAX_TITLE)})
        steps.append({'id': sid, 'kind': kind, 'title': js_slice(title, MAX_TITLE), 'ref': ref, 'by': by,
                      'col': col, 'raw': js_trim(raw), 'line': line, 'phase': phase, 'ordinal': ordinal})

    gates = set(s['id'] for s in steps if s['kind'] == 'gate')
    flow = []
    for raw in raw_flow[:MAX_FLOW]:
        parts = [js_trim(p) for p in raw.split('|')]
        m = FLOW_RE.match(parts[0])
        if not m:
            warn('flow_malformed', 'flow', js_slice(raw, 120))
            continue
        a, arrow, b = m.group(1), m.group(2), m.group(3)
        if a not in seen:
            warn('flow_unknown_step', 'flow', a)
            continue
        if b not in seen:
            warn('flow_unknown_step', 'flow', b)
            continue
        label = js_trim('|'.join(parts[1:])) or None
        if arrow == '->' and a in gates and not label:
            warn('gate_branch_unlabeled', 'flow', js_slice(raw, 120))
        flow.append({'from': a, 'to': b, 'role': 'spine' if arrow == '->' else 'plumbing', 'label': label})
    return {'steps': steps, 'phases': [p for p in phases if p['to'] >= p['from']], 'flow': flow,
            'feSublane': fe_sublane, 'executionMode': mode, 'warnings': warnings}


# ----------------------------------------------------------------------------------------------
# Layout: steps.ts composePicture's columns, frame.ts frameStep, frameGeometry.ts conventionLayout.

# kind -> (lane, fixed sub-row or None, shape). None: the sub-row is `by=`, else the file's executed_by.
STEP_FRAMING = {
    'start': ('fe', None, 'terminal'), 'end': ('fe', None, 'terminal'),
    'input': ('fe', None, 'manualIO'), 'output': ('fe', None, 'manualIO'),
    'hitl': ('be', 0, 'manualOp'), 'llm': ('be', 1, 'process'),
    'deterministic': ('be', 1, 'process'), 'gate': ('be', 1, 'decision'),
    'store': ('db', 0, 'database'), 'artifact': ('db', 0, 'document'),
    'knowledge': ('db', 1, 'document'), 'offpage': ('be', 1, 'offpage'),
    # page-only (encoding rows 4, 13, 15)
    'context': ('fe', None, 'document'), 'junction': ('be', 1, 'junction'),
    'ephemeral': ('db', 0, 'document'),
}


def frame_step(kind, fe_sublane, by):
    lane, sub, shape = STEP_FRAMING.get(kind, STEP_FRAMING['llm'])
    if sub is None:
        sub = by if by is not None else fe_sublane
    return lane, sub, shape


def back_edges_of(spine, order):
    """Indices into `spine` of the edges that return to a step already on the walk (steps.ts)."""
    out, outgoing = set(), {}
    for idx, f in enumerate(spine):
        outgoing.setdefault(f['from'], []).append(idx)
    colour = dict((sid, 0) for sid in order)
    for root in order:
        if colour.get(root) != 0:
            continue
        colour[root] = 1
        stack = [[root, 0]]
        while stack:
            top = stack[-1]
            edges = outgoing.get(top[0], [])
            if top[1] >= len(edges):
                colour[top[0]] = 2
                stack.pop()
                continue
            idx = edges[top[1]]
            top[1] += 1
            c = colour.get(spine[idx]['to'], 0)
            if c == 1:
                out.add(idx)
            elif c == 0:
                colour[spine[idx]['to']] = 1
                stack.append([spine[idx]['to'], 0])
    return out


def atlas_layout(block):
    """Where Atlas's canvas puts each step since ATL-147 (D-190): the page's stacked rule
    (layout_stacked, below) at Atlas's stack of four, with none of the page's `break` lines, which
    Atlas never reads. `col=` moves nothing: Atlas parses it and places by the rule."""
    lay = layout_stacked(block, {'steps': {}}, STACK_MAX)
    lay['kind'] = 'canvas'
    return lay


def band_labels(bands):
    """Each band's name, as the goldens write it: its lane, and its row only where the front end's
    two rows each have a band."""
    return [ln + ('' if sb is None else str(sb)) for ln, sb in bands]


def atlas_view(text):
    """What Atlas keeps and where its canvas puts it, in the shape of the golden files: the bands, the
    column count, and each step's band, column and slot (ATL-147)."""
    fm, fm_warnings, _ = read_frontmatter(text)
    block = parse_step_block(fm, page=False)
    lay = atlas_layout(block)
    columns = {'bands': band_labels(lay['bands']), 'cols': lay['cols'],
               'steps': [{'id': i, 'lane': lay['lane'][i], 'sublane': lay['sub'][i], 'band': lay['band'][i],
                          'col': lay['col'][i], 'slot': lay['slot'][i]} for i in lay['ids']]}
    return {'frontmatterWarnings': fm_warnings, 'block': block}, columns


# ----------------------------------------------------------------------------------------------
# The colour registry.

COLOUR_RE = re.compile('#[0-9A-Fa-f]{6}\\Z')
VERSION_RE = re.compile('[0-9]{4}-[0-9]{2}-[0-9]{2}\\.[0-9]+\\Z')
SHAPES = ('terminal', 'manualIO', 'manualOp', 'process', 'decision', 'database', 'document', 'offpage', 'junction')


def registry_problems(reg):
    out = []
    if not isinstance(reg, dict):
        return ['the registry is not a JSON object']
    if not isinstance(reg.get('version'), str) or not VERSION_RE.match(reg['version']):
        out.append('version must read YYYY-MM-DD.N')

    def walk(v, where):
        if isinstance(v, dict):
            for k in v:
                walk(v[k], where + '.' + k)
        elif isinstance(v, list):
            for n, x in enumerate(v):
                walk(x, '%s[%d]' % (where, n))
        elif isinstance(v, str) and v.startswith('#') and not COLOUR_RE.match(v):
            out.append('%s: %r is not a #RRGGBB colour' % (where, v))
    walk(reg, 'registry')

    def colour(v, where):
        if not isinstance(v, str) or not COLOUR_RE.match(v):
            out.append('%s: missing or not a #RRGGBB colour' % where)

    seen = {}
    for n, r in enumerate(reg.get('roles') or []):
        where = 'roles[%d]' % n
        for k in r.get('kinds') or []:
            if k in seen:
                out.append('%s: kind %s already has a role' % (where, k))
            seen[k] = r
            want = STEP_FRAMING.get(k)
            if want is None:
                out.append('%s: unknown kind %s' % (where, k))
            elif r.get('shape') != want[2]:
                out.append('%s: kind %s is drawn as %s, not %s' % (where, k, want[2], r.get('shape')))
        if r.get('shape') not in SHAPES:
            out.append('%s: shape %r is not one the kit draws' % (where, r.get('shape')))
        colour(r.get('fill'), where + '.fill')
        colour(r.get('stroke'), where + '.stroke')
        if not isinstance(r.get('label'), dict) or not r['label'].get('en') or not r['label'].get('zh-TW'):
            out.append('%s: needs a label in en and zh-TW' % where)
    for k in ATLAS_KINDS + PAGE_ONLY_KINDS:
        if k not in seen:
            out.append('no role draws kind %s' % k)
    edges = reg.get('edges') or {}
    for e in ('spine', 'plumbing'):
        colour((edges.get(e) or {}).get('stroke'), 'edges.%s.stroke' % e)
        if not isinstance((edges.get(e) or {}).get('width'), (int, float)):
            out.append('edges.%s.width must be a number' % e)
    lanes = reg.get('lanes') or {}
    for path in (('header', 'fill'), ('header', 'text'), ('subheader', 'fill'), ('subheader', 'text'),
                 ('fill', 'fe'), ('fill', 'be'), ('fill', 'db')):
        colour((lanes.get(path[0]) or {}).get(path[1]), 'lanes.' + '.'.join(path))
    colour(lanes.get('separator'), 'lanes.separator')
    colour(lanes.get('frame'), 'lanes.frame')
    for lang in ('en', 'zh-TW'):
        for lane in ('fe', 'be', 'db'):
            if not ((lanes.get('titles') or {}).get(lang) or {}).get(lane):
                out.append('lanes.titles.%s.%s is missing' % (lang, lane))
            rows = ((lanes.get('rows') or {}).get(lang) or {}).get(lane)
            if not isinstance(rows, list) or len(rows) != 2:
                out.append('lanes.rows.%s.%s needs two titles' % (lang, lane))
    for k in ('primary', 'secondary', 'muted'):
        colour((reg.get('text') or {}).get(k), 'text.' + k)
    page = reg.get('page') or {}
    colour(page.get('background'), 'page.background')
    colour((page.get('panel') or {}).get('fill'), 'page.panel.fill')
    colour((page.get('panel') or {}).get('stroke'), 'page.panel.stroke')
    for k in ('fill', 'stroke', 'text'):
        colour((page.get('phase') or {}).get(k), 'page.phase.' + k)
    colour((page.get('badge') or {}).get('fill'), 'page.badge.fill')
    colour(page.get('labelHalo'), 'page.labelHalo')
    avoid = reg.get('avoid')
    if not isinstance(avoid, list) or not avoid:
        out.append('avoid must list the colours a drawing never uses')
    else:
        used = set()

        def gather(v):
            if isinstance(v, dict):
                for k in v:
                    if k != 'avoid':
                        gather(v[k])
            elif isinstance(v, list):
                for x in v:
                    gather(x)
            elif isinstance(v, str) and COLOUR_RE.match(v):
                used.add(v.upper())
        gather(dict((k, v) for k, v in reg.items() if k != 'avoid'))
        for a in avoid:
            if isinstance(a, str) and a.upper() in used:
                out.append('%s is on the avoid list but the registry paints it' % a)
    return out


def load_registry(path=None):
    path = path or DEFAULT_REGISTRY
    try:
        with open(path, encoding='utf-8') as fh:
            reg = json.load(fh)
    except (OSError, ValueError) as e:
        raise KitError('cannot read the colour registry %s: %s' % (path, e))
    problems = registry_problems(reg)
    if problems:
        raise KitError('the colour registry %s is not usable:\n  ' % path + '\n  '.join(problems))
    reg['_role'] = {}
    for r in reg['roles']:
        for k in r['kinds']:
            reg['_role'][k] = r
    return reg


# ----------------------------------------------------------------------------------------------
# Text: a rough width (CJK and full-width count as one em), and a balanced greedy wrap.

FONT = "Inter, 'Noto Sans TC', 'PingFang TC', 'Helvetica Neue', Arial, sans-serif"
MONO = "'JetBrains Mono', Menlo, Consolas, monospace"


def tw(s, size):
    return sum(size if ord(c) > 0x2E7F else size * .6 for c in s)


def is_word(c):
    """A letter or digit of a spaced script: breaking between two of these cuts a word in half."""
    return c.isalnum() and ord(c) <= 0x2E7F


def _wrap(s, size, room):
    """Greedy wrap: break at the last space (or CJK comma) when it lies past a quarter of the line,
    else between two characters. Returns (lines, cuts): cuts counts the words cut in half."""
    lines, cur, cuts = [], '', 0
    for ch in s:
        if cur and tw(cur + ch, size) > room:
            k = max(cur.rfind(' '), cur.rfind('，') + 1 if '，' in cur else -1,
                    cur.rfind('、') + 1 if '、' in cur else -1)
            if k > len(cur) * .25:
                lines.append(cur[:k])
                cur = cur[k:].lstrip() + ch
            else:
                if is_word(cur[-1]) and is_word(ch):
                    cuts += 1
                lines.append(cur)
                cur = ch
        else:
            cur += ch
    if cur.strip():
        lines.append(cur)
    out = []
    for i, x in enumerate(lines):
        x = x.strip()
        if i:
            x = x.lstrip('·').strip()
        if i < len(lines) - 1:
            x = x.rstrip('·').strip()
        if x:
            out.append(x)
    return out, cuts


def wrap(s, size, room):
    """Greedy wrap by measured width, then narrowed while the line count holds and no more words
    are cut, so the lines balance without breaking a word that fitted whole."""
    best, cuts = _wrap(s, size, room)
    if len(best) > 1:
        r = room - 4
        while r > room * .5:
            t, c = _wrap(s, size, r)
            if len(t) != len(best) or c > cuts:
                break
            best = t
            r -= 4
    return best or ['']


def esc(s):
    s = ''.join('\ufffd' if 0xD800 <= ord(c) <= 0xDFFF else c for c in s)
    return html.escape(s, quote=True)


def f(v):
    return ('%.1f' % v).rstrip('0').rstrip('.')


# ----------------------------------------------------------------------------------------------
# The router: orthogonal A* over a sparse grid, from the bootcamp lanes kit (lanes_svg_1118.py).
# x = gutter tracks + port stubs, y = an 8px track grid + port stubs. Obstacles are padded boxes.
# A route pays for length, bends, crossings, touching another route's corner, and (heavily) for
# sharing a segment.

CLEAR, TRACK, RC = 10, 8, 6
BEND, CROSS, TOUCH, OVERLAP = 34, 46, 420, 6000
NEAR = .8
VEC = {0: (1, 0), 1: (-1, 0), 2: (0, 1), 3: (0, -1)}
OPP = {0: 1, 1: 0, 2: 3, 3: 2}
SIDE_DIR = {'L': 1, 'R': 0, 'T': 3, 'B': 2}


class Router(object):
    def __init__(self, xs, ys, obst, box):
        x0, y0, x1, y1 = box
        self.X = X = sorted(set(round(v * 2) / 2 for v in xs if x0 <= v <= x1))
        self.Y = Y = sorted(set(round(v * 2) / 2 for v in ys if y0 <= v <= y1))
        nX, nY = len(X), len(Y)
        self.pt = [[True] * nY for _ in range(nX)]
        self.hs = [[True] * nY for _ in range(max(nX - 1, 0))]
        self.vs = [[True] * max(nY - 1, 0) for _ in range(nX)]
        for (a, b, c, d) in obst:
            i0, i1 = bisect_right(X, a), bisect_left(X, c)
            j0, j1 = bisect_right(Y, b), bisect_left(Y, d)
            for i in range(i0, i1):
                column = self.pt[i]
                for j in range(j0, j1):
                    column[j] = False
            sa, sb = max(i0 - 1, 0), min(i1, nX - 1)
            for j in range(j0, j1):
                for i in range(sa, sb):
                    self.hs[i][j] = False
            ta, tb = max(j0 - 1, 0), min(j1, nY - 1)
            for i in range(i0, i1):
                column = self.vs[i]
                for j in range(ta, tb):
                    column[j] = False
        self.seg = {}
        self.use = {}

    def ij(self, p):
        X, Y = self.X, self.Y
        x, y = round(p[0] * 2) / 2, round(p[1] * 2) / 2
        i, j = bisect_left(X, x), bisect_left(Y, y)
        if i < len(X) and X[i] == x and j < len(Y) and Y[j] == y and self.pt[i][j]:
            return (i, j)
        return None

    def step_cost(self, i, j, d, ni, nj):
        X, Y = self.X, self.Y
        c = abs(X[ni] - X[i]) + abs(Y[nj] - Y[j])
        key = ('h', min(i, ni), j) if d < 2 else ('v', i, min(j, nj))
        if key in self.seg:
            c += OVERLAP
        if d < 2:
            for st in (-1, 1):
                jj = j + st
                while 0 <= jj < len(Y) and abs(Y[jj] - Y[j]) <= TRACK + 1:
                    if ('h', min(i, ni), jj) in self.seg:
                        c += NEAR * abs(X[ni] - X[i])
                        break
                    jj += st
        else:
            for st in (-1, 1):
                ii = i + st
                while 0 <= ii < len(X) and abs(X[ii] - X[i]) <= TRACK + 1:
                    if ('v', ii, min(j, nj)) in self.seg:
                        c += NEAR * abs(Y[nj] - Y[j])
                        break
                    ii += st
        u = self.use.get((ni, nj))
        if u:
            if d < 2:
                if u.get('v'):
                    c += CROSS
                if u.get('h'):
                    c += OVERLAP
            else:
                if u.get('h'):
                    c += CROSS
                if u.get('v'):
                    c += OVERLAP
            if u.get('c'):
                c += TOUCH
        return c

    def search(self, starts, goals, xlim=None):
        """starts: [(i, j, dir_out, cost, tag)]; goals: {(i, j): [(dir_in, cost, tag)]}. Returns
        (path [(i, j)...], start tag, goal tag) or None. xlim bounds the columns a route may use."""
        X, Y = self.X, self.Y
        gl = [(X[i], Y[j]) for (i, j) in goals]

        def hfun(i, j):
            return min(abs(X[i] - gx) + abs(Y[j] - gy) for gx, gy in gl)

        openh, best, parent, tick = [], {}, {}, 0
        for (i, j, d, c0, tag) in starts:
            s = (i, j, d)
            if c0 < best.get(s, 1e18):
                best[s] = c0
                parent[s] = ('start', tag)
                tick += 1
                heapq.heappush(openh, (c0 + hfun(i, j), c0, tick, s))
        nX, nY = len(X), len(Y)
        lo, hi = xlim if xlim else (-1e18, 1e18)
        while openh:
            _, g, _, s = heapq.heappop(openh)
            if s[0] == 'done':
                return s[1], s[2], s[3]
            if g > best.get(s, 1e18):
                continue
            i, j, d = s
            if (i, j) in goals:
                path = None
                for (dn, cg, tag) in goals[(i, j)]:
                    if d == OPP[dn]:
                        continue
                    if path is None:
                        path, st = [], s
                        while True:
                            path.append((st[0], st[1]))
                            pr = parent[st]
                            if pr[0] == 'start':
                                stag = pr[1]
                                break
                            st = pr
                        path = path[::-1]
                    tot = g + cg + (BEND if d != dn else 0)
                    tick += 1
                    heapq.heappush(openh, (tot, tot, tick, ('done', path, stag, tag)))
            for nd in (0, 1, 2, 3):
                if nd == OPP[d]:
                    continue
                dx, dy = VEC[nd]
                ni, nj = i + dx, j + dy
                if not (0 <= ni < nX and 0 <= nj < nY) or not self.pt[ni][nj]:
                    continue
                if not (lo <= X[ni] <= hi):
                    continue
                if nd < 2:
                    if not self.hs[min(i, ni)][j]:
                        continue
                elif not self.vs[i][min(j, nj)]:
                    continue
                c = g + self.step_cost(i, j, nd, ni, nj)
                if nd != d:
                    c += BEND
                    if self.use.get((i, j)):
                        c += TOUCH
                ns = (ni, nj, nd)
                if c < best.get(ns, 1e18):
                    best[ns] = c
                    parent[ns] = s
                    tick += 1
                    heapq.heappush(openh, (c + hfun(ni, nj), c, tick, ns))
        return None

    def mark(self, path):
        for a, b in zip(path, path[1:]):
            key = ('h', min(a[0], b[0]), a[1]) if a[1] == b[1] else ('v', a[0], min(a[1], b[1]))
            self.seg[key] = self.seg.get(key, 0) + 1
        for k, p in enumerate(path):
            u = self.use.setdefault(p, {})
            if k in (0, len(path) - 1):
                u['c'] = u.get('c', 0) + 1
                continue
            a, b = path[k - 1], path[k + 1]
            if a[1] == p[1] == b[1]:
                u['h'] = u.get('h', 0) + 1
            elif a[0] == p[0] == b[0]:
                u['v'] = u.get('v', 0) + 1
            else:
                u['c'] = u.get('c', 0) + 1


def simplify(pts):
    out = []
    for p in pts:
        if out and abs(out[-1][0] - p[0]) < .01 and abs(out[-1][1] - p[1]) < .01:
            continue
        out.append(p)
        while len(out) >= 3:
            (ax, ay), (bx, by), (cx, cy) = out[-3:]
            if (abs(ax - bx) < .01 and abs(bx - cx) < .01) or (abs(ay - by) < .01 and abs(by - cy) < .01):
                del out[-2]
            else:
                break
    return out


def path_d(pts):
    out = ['M%s,%s' % (f(pts[0][0]), f(pts[0][1]))]
    for k in range(1, len(pts) - 1):
        (x0, y0), (x1, y1), (x2, y2) = pts[k - 1], pts[k], pts[k + 1]
        d1, d2 = math.hypot(x1 - x0, y1 - y0), math.hypot(x2 - x1, y2 - y1)
        if d1 < .01 or d2 < .01:
            continue
        r = min(RC, d1 / 2, d2 / 2)
        ax, ay = x1 - (x1 - x0) / d1 * r, y1 - (y1 - y0) / d1 * r
        bx, by = x1 + (x2 - x1) / d2 * r, y1 + (y2 - y1) / d2 * r
        out.append('L%s,%s Q%s,%s %s,%s' % (f(ax), f(ay), f(x1), f(y1), f(bx), f(by)))
    out.append('L%s,%s' % (f(pts[-1][0]), f(pts[-1][1])))
    return ' '.join(out)


# ----------------------------------------------------------------------------------------------
# Geometry.

MARGIN, HEAD_W, NW, COL_W = 20, 158, 176, 268
ROW_PAD, MIN_ROW_H = 26, 100
TITLE_H, PHASE_H, PHASE_GAP = 46, 24, 12
FS_NODE, LH_NODE = 12.5, 16
FS_LABEL, LH_LABEL = 11, 14
FS_BADGE, FS_HEAD, FS_ROW = 10, 11.5, 11
MAX_NODE_LINES, MAX_LABEL_LINES, LABEL_W = 3, 2, 132
SLANT, WAVE, CYL, POINT, TAB = 10, 5, 7, 14, 8
PADS = {'process': (10, 10), 'terminal': (10, 10), 'manualIO': (10 + SLANT, 10), 'manualOp': (10, 10),
        'document': (10, 10 + WAVE * 2), 'database': (2 * CYL + 6, CYL + 6), 'offpage': (10, POINT + 8)}
# A step number at the start of a title: 3 or 1.2 as the step card writes them (process-step-card.md §1),
# or a range such as 2.3–2.6, which Atlas's own flows use for a step that stands for several. No letter
# suffix, so "10x faster" or "24h" keep their first word.
NUM_RE = re.compile('([0-9]{1,2}(?:\\.[0-9]{1,2})*(?:[–-][0-9]{1,2}(?:\\.[0-9]{1,2})*)?)' + S + '+(' + NS + DOT + '*)\\Z')

UI = {
    'en': {'legend': 'Legend', 'how': 'How to read this', 'colours': 'colours',
           'steps': 'steps', 'lines': 'lines', 'audit': 'audit register', 'clean': 'clean register',
           'how_text': 'Read left to right along the solid line: each box is one step, and the number on its tab is '
                       'the step\'s number in the document. The lanes say who does it: a person at the top, the system '
                       'in the middle, data and knowledge at the bottom. A box’s shape and colour say what kind of step '
                       'it is. Dashed grey lines are reads and writes, and the arrow points the way the data moves. '
                       'Only the branches of a decision or a fork carry labels.'},
    'zh-TW': {'legend': '圖例', 'how': '怎麼讀這張圖', 'colours': '配色',
              'steps': '步', 'lines': '條線', 'audit': '稽核版', 'clean': '簡報版',
              'how_text': '沿著實線由左往右讀，每個方塊是一步，方塊上的編號就是文件裡的步驟編號。泳道說明誰做：上面是人，中間是系統，下面是資料和知識。'
                          '方塊的形狀和顏色說明是哪一種步驟。灰色虛線是讀寫資料，箭頭是資料往哪走。只有判斷和分岔的出口有標籤。'},
}


def text_room(shape):
    if shape == 'decision':
        return NW * .56
    if shape in ('terminal', 'manualOp'):
        return NW - 36
    if shape == 'junction':
        return NW - 8
    return NW - 20


def split_number(title):
    m = NUM_RE.match(title)
    return (m.group(1), m.group(2)) if m else (None, title)


def node_height(shape, n):
    n = max(1, n)
    if shape == 'decision':
        return max(72, n * LH_NODE + 44)
    if shape == 'junction':
        return 32 + 6 + n * LH_NODE
    top, bottom = PADS[shape]
    return max(44 if shape == 'terminal' else 50, top + n * LH_NODE + bottom)


def top_at(nd, px):
    """The y of a shape's top edge at x = px."""
    x, y, w = nd['x'], nd['y'], nd['w']
    if nd['shape'] == 'manualIO':
        return y + SLANT * (1 - (px - x) / w)
    if nd['shape'] == 'database':
        dx = px - (x + w / 2)
        return y + CYL - CYL * math.sqrt(max(0, 1 - (dx / (w / 2)) ** 2))
    if nd['shape'] == 'decision':
        cx = x + w / 2
        return y + (nd['h'] / 2) * abs(px - cx) / (w / 2)
    return y


def bottom_at(nd, px):
    x, y, w, h = nd['x'], nd['y'], nd['w'], nd['h']
    cx = x + w / 2
    if nd['shape'] == 'database':
        dx = px - cx
        return y + h + CYL * math.sqrt(max(0, 1 - (dx / (w / 2)) ** 2))
    if nd['shape'] == 'document':
        t = 2 * (1 - (px - x) / w) if px >= cx else 2 * (px - x) / w
        return y + h - 2 * WAVE * (2 * t * (1 - t)) * (1 if px >= cx else -1)
    if nd['shape'] == 'offpage':
        return y + h - POINT * (abs(px - cx) / (w / 2))
    if nd['shape'] == 'decision':
        return y + h - (h / 2) * abs(px - cx) / (w / 2)
    return y + h


def shape_path(shape, x, y, w, h):
    """The outline of one shape in the box (x, y, w, h). Junction is drawn by the caller."""
    if shape == 'terminal':
        r = min(h / 2, w / 2)
        return ('M%s,%s H%s A%s,%s 0 0 1 %s,%s H%s A%s,%s 0 0 1 %s,%s Z'
                % (f(x + r), f(y), f(x + w - r), f(r), f(r), f(x + w - r), f(y + h), f(x + r), f(r), f(r), f(x + r), f(y)))
    if shape == 'manualIO':
        s = min(SLANT, h / 3)
        return 'M%s,%s L%s,%s V%s H%s Z' % (f(x), f(y + s), f(x + w), f(y), f(y + h), f(x))
    if shape == 'manualOp':
        i = min(10, w / 6)
        return 'M%s,%s H%s L%s,%s H%s Z' % (f(x), f(y), f(x + w), f(x + w - i), f(y + h), f(x + i))
    if shape == 'decision':
        cx, cy = x + w / 2, y + h / 2
        return 'M%s,%s L%s,%s L%s,%s L%s,%s Z' % (f(cx), f(y), f(x + w), f(cy), f(cx), f(y + h), f(x), f(cy))
    if shape == 'document':
        wv = min(WAVE, h / 6) * 2
        return ('M%s,%s H%s V%s Q%s,%s %s,%s T%s,%s Z'
                % (f(x), f(y), f(x + w), f(y + h), f(x + w * .75), f(y + h - wv), f(x + w / 2), f(y + h), f(x), f(y + h)))
    if shape == 'database':
        ry = min(CYL, h / 5)
        rx = w / 2
        return ('M%s,%s V%s A%s,%s 0 0 0 %s,%s V%s A%s,%s 0 0 0 %s,%s Z'
                % (f(x), f(y + ry), f(y + h), f(rx), f(ry), f(x + w), f(y + h), f(y + ry), f(rx), f(ry), f(x), f(y + ry)))
    if shape == 'offpage':
        p = min(POINT, h / 3)
        return 'M%s,%s H%s V%s L%s,%s L%s,%s Z' % (f(x), f(y), f(x + w), f(y + h - p), f(x + w / 2), f(y + h), f(x), f(y + h - p))
    return 'M%s,%s H%s V%s H%s Z' % (f(x), f(y), f(x + w), f(y + h), f(x))


def shape_svg(shape, x, y, w, h, fill, stroke, dash=None, sw=1.3):
    extra = ' stroke-dasharray="%s"' % dash if dash else ''
    common = 'fill="%s" stroke="%s" stroke-width="%s"%s' % (fill, stroke, f(sw), extra)
    if shape == 'junction':
        r = min(w, h) / 2
        cx, cy = x + w / 2, y + h / 2
        k = r * .6
        return ('<circle cx="%s" cy="%s" r="%s" %s/>' % (f(cx), f(cy), f(r), common)
                + '<path d="M%s,%s H%s M%s,%s V%s" stroke="%s" stroke-width="%s" fill="none"/>'
                % (f(cx - k), f(cy), f(cx + k), f(cx), f(cy - k), f(cy + k), stroke, f(sw)))
    out = '<path d="%s" %s/>' % (shape_path(shape, x, y, w, h), common)
    if shape == 'database':
        ry = min(CYL, h / 5)
        out += '<ellipse cx="%s" cy="%s" rx="%s" ry="%s" %s/>' % (f(x + w / 2), f(y + ry), f(w / 2), f(ry), common)
    return out


def rects_overlap(a, b, pad=0):
    return a[0] < b[2] - pad and b[0] < a[2] - pad and a[1] < b[3] - pad and b[1] < a[3] - pad


def seg_hits_rect(p, q, r):
    lo_x, hi_x = sorted((p[0], q[0]))
    lo_y, hi_y = sorted((p[1], q[1]))
    return lo_x < r[2] and hi_x > r[0] and lo_y < r[3] and hi_y > r[1]


# ----------------------------------------------------------------------------------------------
# Build: parse, lay out, size, route, label. One model serves render and lint.

def flow_title(fm, path):
    for k in ('originalName', 'name'):
        v = fm.get(k)
        if isinstance(v, str) and js_trim(v):
            return js_trim(v)
    return os.path.splitext(os.path.basename(path or 'flow'))[0]


def build(text, reg, lang='en', register='audit', path=None, layout_kind='canvas', embed=False, stack=None):
    """layout_kind 'canvas' is Atlas's own canvas: since ATL-147 its stacked placement (atlas_layout),
    drawn as Atlas draws its cards, one band per lane; 'stacked' is the standard page drawing (below,
    The stacked layout)."""
    fm, fm_warnings, _ = read_frontmatter(text)
    cuts = []
    block = parse_step_block(fm, page=True, cuts=cuts)
    lay = atlas_layout(block)
    steps, flow = block['steps'], block['flow']
    audit = register == 'audit'
    ui = UI[lang]
    model = {'fm': fm, 'fm_warnings': fm_warnings, 'cuts': cuts, 'block': block, 'layout': lay,
             'title': flow_title(fm, path),
             'nodes': {}, 'routes': [], 'labels': [], 'phases': [], 'overlaps': [], 'long_labels': [],
             'lang': lang, 'register': register, 'page': parse_page(fm, block), 'embed': embed,
             'cards': parse_cards(fm, block, text)}
    if not steps:
        return model
    if layout_kind == 'stacked':
        return build_stacked(model, reg, stack or STACK_MAX)
    bands = lay['bands']

    # node text and sizes
    nodes = model['nodes']
    for s in steps:
        sid = s['id']
        shape = lay['shape'][sid]
        number, name = split_number(s['title'])
        lines = wrap(name, FS_NODE, text_room(shape))
        if len(lines) > MAX_NODE_LINES:
            model['long_labels'].append((sid, 'step', '%d lines' % len(lines)))
        # The tab carries the step number in both registers: a drawing and its document match by
        # step number alone (process-step-card.md §1). A step with no number shows its id in the
        # audit register, and no tab in the clean one.
        badge = number or (sid if audit else None)
        nodes[sid] = {'id': sid, 'kind': s['kind'], 'role': reg['_role'][s['kind']], 'shape': shape,
                      'lines': lines, 'badge': badge, 'number': number, 'w': NW if shape != 'junction' else 32,
                      'h': node_height(shape, len(lines)), 'col': lay['col'][sid],
                      'row': lay['band'][sid], 'slot': lay['slot'][sid], 'lane': lay['lane'][sid],
                      'title': s['title']}

    # lane header text: each lane's title, and under it the caption of every row its band holds. One
    # band holds a lane's rows, as on Atlas's canvas, except where the front end has both of its rows:
    # then each row is a band of its own (ATL-147).
    lane_rows = {}
    for n, (ln, sb) in enumerate(bands):
        lane_rows.setdefault(ln, []).append(n)
    titles, row_titles = reg['lanes']['titles'][lang], reg['lanes']['rows'][lang]
    lane_title_lines = dict((ln, wrap(titles[ln], FS_HEAD, HEAD_W - 18)) for ln in lane_rows)
    held = [sorted(set(lay['sub'][i] for i in lay['ids'] if lay['band'][i] == n)) for n in range(len(bands))]
    row_title_lines = [[line for sb in held[n] for line in wrap(row_titles[ln][sb], FS_ROW, HEAD_W - 18)]
                       for n, (ln, _) in enumerate(bands)]

    # bands: one pitch per slot, tall enough for the band's tallest box (its badge tab and its bottom
    # curve included), and as many slots as the band's tallest stack; tall enough for the header too
    slots = [1] * len(bands)
    for (c, bi), ids in lay['stacks'].items():
        slots[bi] = max(slots[bi], len(ids))
    pitch, row_h = [], []
    for n, (ln, sb) in enumerate(bands):
        need = MIN_ROW_H
        for nd in nodes.values():
            if nd['row'] == n:
                extent = nd['h'] + (TAB if nd['badge'] else 0) + 2 * WAVE + 2
                if nd['shape'] == 'junction':
                    extent = nd['h'] * 2
                need = max(need, extent + 2 * ROW_PAD)
        pitch.append(need)
        head = 14 + 15 * len(row_title_lines[n])
        if lane_rows[ln][0] == n:
            head += 16 + 15 * len(lane_title_lines[ln])
        row_h.append(max(need * slots[n], head))

    has_phases = any(p for p in block['phases'])
    x0 = MARGIN + HEAD_W
    lanes_top = MARGIN + TITLE_H + ((PHASE_H + PHASE_GAP) if has_phases else 0)
    row_top = [lanes_top]
    for h in row_h:
        row_top.append(row_top[-1] + h)
    lanes_bottom = row_top[-1]
    lanes_right = x0 + lay['cols'] * COL_W
    model.update({'x0': x0, 'lanes_top': lanes_top, 'lanes_bottom': lanes_bottom, 'lanes_right': lanes_right,
                  'row_top': row_top, 'row_h': row_h, 'lane_rows': lane_rows,
                  'lane_title_lines': lane_title_lines, 'row_title_lines': row_title_lines})

    # place the boxes: centred in their column, slot 0 at the top of its band and each slot one pitch
    # under the one before, as Atlas stacks its cards
    for nd in nodes.values():
        n = nd['row']
        mid = row_top[n] + (row_h[n] - pitch[n] * slots[n]) / 2 + pitch[n] * (nd['slot'] + .5)
        cx = x0 + nd['col'] * COL_W + COL_W / 2
        if nd['shape'] == 'junction':
            nd['x'], nd['y'] = cx - 16, mid - 16
            nd['h'] = 32
            lw = max(tw(x, FS_NODE) for x in nd['lines']) if nd['lines'] else 0
            nd['label_box'] = (cx - lw / 2 - 2, mid + 20, cx + lw / 2 + 2, mid + 22 + LH_NODE * len(nd['lines']))
        else:
            nd['x'], nd['y'] = cx - NW / 2, mid - nd['h'] / 2
        nd['cx'], nd['cy'] = cx, mid
        x, y, w, h = nd['x'], nd['y'], nd['w'], nd['h']
        top, bottom = y, y + h
        if nd['shape'] in ('database',):
            bottom += CYL
        if nd['shape'] == 'document':
            bottom += WAVE
        left, right = x, x + w
        if nd['shape'] == 'junction':
            lb = nd['label_box']
            left, right, bottom = min(left, lb[0]), max(right, lb[2]), lb[3]
        if nd['badge']:
            bw = len(nd['badge']) * FS_BADGE * .62 + 10
            if nd['shape'] == 'decision':
                bx, by = x, y - 2
            elif nd['shape'] == 'junction':
                bx, by = x - bw - 6, y - 4
            else:
                bx = x + 14
                by = top_at(nd, bx) - TAB
            nd['badge_box'] = (bx, by, bx + bw, by + 16)
            top = min(top, by)
            left = min(left, bx)
        nd['bbox'] = (left, top, right, bottom)

    # phase bands, one per phase over the run of columns its steps take. A store or a knowledge source
    # sits under the step that uses it, maybe in another phase's columns, so it is not counted, as on
    # Atlas's phase strip; and as each phase has a run of its own, two bands never share a column.
    phase_bands = []
    for g in lay['groups']:
        if g['phase'] is None:
            continue
        ph = block['phases'][g['phase']]
        members = [s['id'] for s in steps if ph['from'] <= s['ordinal'] <= ph['to']]
        c0, c1 = g['c0'], g['c1']
        bx0, bx1 = x0 + c0 * COL_W + 6, x0 + (c1 + 1) * COL_W - 6
        by0 = lanes_top - PHASE_GAP - PHASE_H
        room = bx1 - bx0 - 16
        name = ph['name']
        shown = name
        if tw(name, FS_HEAD) > room:
            model['long_labels'].append((members[0], 'phase', ph['name']))
            while shown and tw(shown + '…', FS_HEAD) > room:
                shown = shown[:-1]
            shown += '…'
        phase_bands.append({'name': name, 'shown': shown, 'box': (bx0, by0, bx1, by0 + PHASE_H), 'members': members,
                            'c0': c0, 'c1': c1})
    model['phases'] = phase_bands

    for a in steps:
        for b in steps:
            if a['id'] < b['id'] and rects_overlap(nodes[a['id']]['bbox'], nodes[b['id']]['bbox']):
                model['overlaps'].append({'what': 'box', 'steps': [a['id'], b['id']],
                                          'detail': 'boxes %s and %s overlap' % (a['id'], b['id'])})

    route_edges(model, reg)
    place_labels(model, reg)
    return model


def ports_of(nd):
    shape, x, y, w, h = nd['shape'], nd['x'], nd['y'], nd['w'], nd['h']
    cx, cy = nd['cx'], nd['cy']
    bx0, by0, bx1, by1 = nd['bbox']
    out = []

    def add(px, py, side, cost):
        if side == 'L':
            s = (bx0 - CLEAR - 4, py)
        elif side == 'R':
            s = (bx1 + CLEAR + 4, py)
        elif side == 'T':
            s = (px, by0 - CLEAR - 4)
        else:
            s = (px, by1 + CLEAR + 4)
        stub = abs(s[0] - px) + abs(s[1] - py) - (CLEAR + 4)
        out.append({'p': (px, py), 'side': side, 's': s, 'node': nd['id'], 'cost': cost + max(0, stub) * .5})

    if shape == 'junction':
        r = w / 2
        add(cx - r, cy, 'L', 0)
        add(cx + r, cy, 'R', 0)
        add(cx, cy - r, 'T', 0)
        add(cx, cy + r, 'B', 0)
        return out
    if shape == 'decision':
        add(x, cy, 'L', 0)
        add(x + w, cy, 'R', 0)
        add(cx, y, 'T', 0)
        add(cx, y + h, 'B', 0)
        for px, py, sides in ((x + w * .25, y + h * .25, 'LT'), (x + w * .75, y + h * .25, 'RT'),
                              (x + w * .25, y + h * .75, 'LB'), (x + w * .75, y + h * .75, 'RB')):
            add(px, py, sides[0], 14)
            add(px, py, sides[1], 18)
        return out
    for dy in (0, -8, 8, -16, 16, -24, 24):
        py = cy + dy
        if py < y + 8 or py > y + h - 8:
            continue
        inset = 10 * (py - y) / h if shape == 'manualOp' else 0
        add(x + inset, py, 'L', .4 * abs(dy) + (2 if dy else 0))
        add(x + w - inset, py, 'R', .4 * abs(dy) + (2 if dy else 0))
    lim = w / 2 - (24 if shape in ('manualOp', 'terminal') else 14)
    for slot, dx in enumerate((0, -24, 24, -48, 48, -72, 72)):
        if abs(dx) > lim:
            continue
        px = cx + dx
        add(px, top_at(nd, px), 'T', 9 * slot)
        if shape == 'offpage' and dx:
            continue
        add(px, bottom_at(nd, px), 'B', 9 * slot)
    return out


def route_edges(model, reg):
    nodes, flow = model['nodes'], model['block']['flow']
    x0, top, right, bottom = model['x0'], model['lanes_top'], model['lanes_right'], model['lanes_bottom']
    allports = dict((sid, ports_of(nd)) for sid, nd in nodes.items())
    infl = [(a - CLEAR, b - CLEAR, c + CLEAR, d + CLEAR) for (a, b, c, d) in (nd['bbox'] for nd in nodes.values())]
    infl += [(a - 4, b - 4, c + 4, d + 4) for (a, b, c, d) in model.get('obstacles', [])]
    col_w, node_w = model.get('col_w', COL_W), model.get('node_w', NW)
    box = (x0 + 3, top + 3, right - 3, bottom - 3)

    def stub_ok(pt, own):
        (px, py), (sx, sy) = pt['p'], pt['s']
        if not (box[0] <= sx <= box[2] and box[1] <= sy <= box[3]):
            return False
        ob = nodes[own]['bbox']
        mine = (ob[0] - CLEAR, ob[1] - CLEAR, ob[2] + CLEAR, ob[3] + CLEAR)
        for r in infl:
            if r == mine:
                continue
            lo_x, hi_x = sorted((px, sx))
            lo_y, hi_y = sorted((py, sy))
            if lo_x < r[2] and hi_x > r[0] and lo_y < r[3] and hi_y > r[1] \
                    and not (lo_x == hi_x and (lo_x <= r[0] or lo_x >= r[2])) \
                    and not (lo_y == hi_y and (lo_y <= r[1] or lo_y >= r[3])):
                return False
        return True

    xs, ys = [], []
    ncol = model['layout']['cols']
    for i in range(ncol + 1):
        left = x0 + 3 if i == 0 else x0 + col_w * i - (col_w - node_w) / 2 + CLEAR
        rgt = right - 3 if i == ncol else x0 + col_w * i + (col_w - node_w) / 2 - CLEAR
        mid = x0 + col_w * i if 0 < i < ncol else (left + rgt) / 2
        k = 0
        while True:
            a, b = mid - TRACK * (k + .5), mid + TRACK * (k + .5)
            if a < left and b > rgt:
                break
            if a >= left:
                xs.append(a)
            if b <= rgt:
                xs.append(b)
            k += 1
    for pl in allports.values():
        for pt in pl:
            xs.append(pt['s'][0])
            ys.append(pt['s'][1])
    y = top + 3.5
    while y < bottom - 3:
        ys.append(y)
        y += TRACK
    router = Router(xs, ys, infl, box)
    used = set()

    def pkey(pt):
        return (pt['node'], round(pt['p'][0], 1), round(pt['p'][1], 1))

    # The overview (the clean register on a page) routes only the lines it draws (overview_lines).
    drawn = model.get('drawn')
    order = sorted((q for q in range(len(flow)) if drawn is None or q in drawn), key=lambda q: (flow[q]['role'] != 'spine',
                                                    abs(nodes[flow[q]['from']]['col'] - nodes[flow[q]['to']]['col']),
                                                    abs(nodes[flow[q]['from']]['row'] - nodes[flow[q]['to']]['row']),
                                                    abs(nodes[flow[q]['from']]['cy'] - nodes[flow[q]['to']]['cy']), q))
    back = model['layout']['back']

    def ends(e, sides):
        """The free ports of a line's two steps, as A* starts and goals; `sides` limits the sides
        and adds a cost per side."""
        starts, goals = [], {}
        for pt in allports[e['from']]:
            if (sides and pt['side'] not in sides) or pkey(pt) in used or not stub_ok(pt, e['from']):
                continue
            ij = router.ij(pt['s'])
            if ij:
                starts.append((ij[0], ij[1], SIDE_DIR[pt['side']], pt['cost'] + (sides[pt['side']] if sides else 0), pt))
        for pt in allports[e['to']]:
            if (sides and pt['side'] not in sides) or pkey(pt) in used or not stub_ok(pt, e['to']):
                continue
            ij = router.ij(pt['s'])
            if ij:
                goals.setdefault(ij, []).append((OPP[SIDE_DIR[pt['side']]], pt['cost'] + (sides[pt['side']] if sides else 0), pt))
        return starts, goals

    routes = []
    for q in order:
        e = flow[q]
        a, b = nodes[e['from']], nodes[e['to']]
        # A back edge (a retry) runs beside the column, out of a side and into a side, so it reads as a
        # return, not as one more step forward: in a stack the top and the bottom carry the steps' own
        # order. Both layouts stack since ATL-147.
        starts, goals = ends(e, {'R': 0, 'L': 12}) if any(e is x for x in back) else ([], {})
        if not starts or not goals:
            starts, goals = ends(e, None)
        lo = min(a['bbox'][0], b['bbox'][0]) - col_w
        hi = max(a['bbox'][2], b['bbox'][2]) + col_w
        res = router.search(starts, goals, (lo, hi)) if starts and goals else None
        if res is None and starts and goals:
            res = router.search(starts, goals)
        if res:
            path, ps, pd = res
            router.mark(path)
            used.add(pkey(ps))
            used.add(pkey(pd))
            pts = simplify([ps['p']] + [(router.X[i], router.Y[j]) for i, j in path] + [pd['p']])
        else:
            ax, ay = a['bbox'][2], a['cy']
            bx, by = b['bbox'][0], b['cy']
            mx = (ax + bx) / 2
            pts = simplify([(ax, ay), (mx, ay), (mx, by), (bx, by)])
            model['overlaps'].append({'what': 'line', 'steps': [e['from'], e['to']],
                                      'detail': 'the line %s %s %s could not be routed clear of the boxes'
                                                % (e['from'], '->' if e['role'] == 'spine' else '~>', e['to'])})
        routes.append({'q': q, 'edge': e, 'pts': pts})
    routes.sort(key=lambda r: r['q'])
    model['routes'] = routes


def label_shown(model, e):
    if not e['label']:
        return False
    if model['register'] == 'audit':
        return True
    # The clean register keeps the labels of the branches out of a decision or a fork only (a gate or
    # a junction, as place_labels treats them): every other label is left off.
    return e['role'] == 'spine' and model['nodes'][e['from']]['kind'] in ('gate', 'junction')


def label_spot(model, r, lines, blockers, placed, segs, area, gate):
    """The best free rectangle for a label of these lines on route r, or None. Candidates sit on
    the line every 5px and at each run's middle, then beside it; a gate's label prefers the start
    of its line, any other label the middle. Crossing another line costs, overlapping never fits."""
    w = max(tw(x, FS_LABEL) for x in lines) + 8
    h = len(lines) * LH_LABEL + 4
    pts = r['pts']
    lengths = [abs(q[0] - p[0]) + abs(q[1] - p[1]) for p, q in zip(pts, pts[1:])]
    total = sum(lengths) or 1
    best = None
    walked = 0
    for k, (p, q) in enumerate(zip(pts, pts[1:])):
        seg_len = lengths[k]
        n_steps = max(1, int(seg_len // 5))
        alongs = sorted(set([seg_len * t / n_steps for t in range(n_steps + 1)] + [seg_len / 2]))
        vertical = abs(q[0] - p[0]) < .01
        for along in alongs:
            frac = along / seg_len if seg_len else 0
            cx, cy = p[0] + (q[0] - p[0]) * frac, p[1] + (q[1] - p[1]) * frac
            pos = walked + along
            base = pos if gate else abs(pos - total / 2)
            # On the line first; then beside it (right or left of a vertical run, above or below
            # a horizontal one), where a narrow gap leaves no room on the line itself.
            if vertical:
                spots = ((cx - w / 2, cy - h / 2, 0), (cx + 3, cy - h / 2, 30), (cx - 3 - w, cy - h / 2, 30))
            else:
                spots = ((cx - w / 2, cy - h / 2, 0), (cx - w / 2, cy - 3 - h, 30), (cx - w / 2, cy + 3, 30))
            for (lx, ly, extra) in spots:
                score = base + extra
                if best is not None and score >= best[0]:
                    continue
                rect = (lx, ly, lx + w, ly + h)
                if not (area[0] <= rect[0] and rect[2] <= area[2] and area[1] <= rect[1] and rect[3] <= area[3]):
                    continue
                if any(rects_overlap(rect, bb, -2) for bb in blockers):
                    continue
                if any(rects_overlap(rect, pl['box'], -2) for pl in placed):
                    continue
                score += 400 * sum(1 for (rq, a2, b2) in segs if rq != r['q'] and seg_hits_rect(a2, b2, rect))
                if best is None or score < best[0]:
                    best = (score, rect)
        walked += seg_len
    return best[1] if best else None


def place_labels(model, reg):
    nodes = model['nodes']
    blockers = [nd['bbox'] for nd in nodes.values()]
    for nd in nodes.values():
        if nd.get('label_box'):
            blockers.append(nd['label_box'])
    blockers.extend(model.get('obstacles', []))
    placed = []
    area = (model['x0'] + 2, model['lanes_top'] + 2, model['lanes_right'] - 2, model['lanes_bottom'] - 2)
    segs = []
    for r in model['routes']:
        for p, q in zip(r['pts'], r['pts'][1:]):
            segs.append((r['q'], p, q))
    for r in model['routes']:
        e = r['edge']
        if not e['label']:
            continue
        lines = wrap(e['label'], FS_LABEL, LABEL_W)
        if len(lines) > MAX_LABEL_LINES:
            model['long_labels'].append((e['from'], 'line', e['label']))
        if not label_shown(model, e):
            continue
        gate = nodes[e['from']]['kind'] in ('gate', 'junction')
        # The label's own width first; where the line runs through a gap too narrow for it, the
        # same words on more, shorter lines (a gutter between two columns is under 100px).
        tries = [lines]
        for room in (100, 84, 68):
            alt = wrap(e['label'], FS_LABEL, room)
            if len(alt) <= MAX_LABEL_LINES + 1 and alt not in tries:
                tries.append(alt)
        rect = None
        for attempt in tries:
            rect = label_spot(model, r, attempt, blockers, placed, segs, area, gate)
            if rect:
                lines = attempt
                break
        if rect is None:
            w = max(tw(x, FS_LABEL) for x in lines) + 8
            h = len(lines) * LH_LABEL + 4
            mid = r['pts'][len(r['pts']) // 2]
            rect = (mid[0] - w / 2, mid[1] - h / 2, mid[0] + w / 2, mid[1] + h / 2)
            model['overlaps'].append({'what': 'label', 'steps': [e['from'], e['to']],
                                      'detail': 'the label "%s" on %s %s %s has no free place'
                                                % (e['label'], e['from'], '->' if e['role'] == 'spine' else '~>', e['to'])})
        placed.append({'box': rect, 'lines': lines, 'edge': e, 'gate': gate})
    model['labels'] = placed


# ----------------------------------------------------------------------------------------------
# Render.

def legend_items(model, reg):
    present = []
    for s in model['block']['steps']:
        role = reg['_role'][s['kind']]
        if role not in present:
            present.append(role)
    roles = [r for r in reg['roles'] if r in present]
    roles_edges = []
    for role in ('spine', 'plumbing'):
        if any(e['role'] == role for e in model['block']['flow']):
            roles_edges.append(role)
    return roles, roles_edges


def glyph(role, x, y, reg):
    """A small copy of a role's shape for the legend, in a 30 x 18 box."""
    shape = role['shape']
    if shape == 'junction':
        return shape_svg('junction', x + 6, y, 18, 18, role['fill'], role['stroke'], role.get('dash'), 1.1)
    if shape == 'decision':
        return shape_svg('decision', x + 1, y, 28, 18, role['fill'], role['stroke'], role.get('dash'), 1.1)
    hh = 14 if shape in ('database', 'document') else 18
    return shape_svg(shape, x, y, 30, hh, role['fill'], role['stroke'], role.get('dash'), 1.1)


def render_svg(model, reg):
    lang, ui = model['lang'], UI[model['lang']]
    audit = model['register'] == 'audit'
    text = reg['text']
    page = reg['page']
    lanes = reg['lanes']
    nodes = model['nodes']
    steps = model['block']['steps']
    o = []
    if not steps:
        raise KitError('the flow declares no steps')
    lanes_right, x0 = model['lanes_right'], model['x0']
    roles, edge_roles = legend_items(model, reg)

    # legend and panel geometry, below the lanes
    width = max(lanes_right + MARGIN, 720)
    inner = width - 2 * MARGIN - 24
    items = []
    for role in roles:
        items.append(('role', role, role['label'][lang]))
    for er in edge_roles:
        items.append(('edge', er, reg['edges'][er]['label'][lang]))
    lx, ly = 0, 0
    placed_items = []
    for kind, what, label in items:
        iw = 30 + 8 + tw(label, FS_LABEL) + 22
        if lx and lx + iw > inner:
            lx, ly = 0, ly + 26
        placed_items.append((kind, what, label, lx, ly))
        lx += iw
    legend_h = ly + 26
    how_lines = wrap(ui['how_text'], FS_LABEL, inner) if not audit else []
    panel_top = model['lanes_bottom'] + 18
    panel_h = 30 + legend_h + 10 + ((26 + LH_LABEL * len(how_lines) + 6) if how_lines else 0) + 16
    height = panel_top + panel_h + MARGIN

    o.append('<rect x="0" y="0" width="%s" height="%s" fill="%s"/>' % (f(width), f(height), page['background']))
    # title
    o.append('<text x="%s" y="%s" font-family="%s" font-size="16" font-weight="700" fill="%s">%s</text>'
             % (f(MARGIN), f(MARGIN + 16), esc(FONT), text['primary'], esc(model['title'])))
    if audit:
        sub = '%d %s · %d %s · %s · %s %s' % (
            len(steps), ui['steps'], len(model['block']['flow']), ui['lines'], ui['audit'], ui['colours'], reg['version'])
        o.append('<text x="%s" y="%s" font-family="%s" font-size="11" fill="%s">%s</text>'
                 % (f(MARGIN), f(MARGIN + 34), esc(FONT), text['muted'], esc(sub)))
    # phase bands
    ph = page['phase']
    for band in model['phases']:
        a, b, c, d = band['box']
        o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="4" fill="%s" stroke="%s" stroke-width="1"/>'
                 % (f(a), f(b), f(c - a), f(d - b), ph['fill'], ph['stroke']))
        o.append('<text x="%s" y="%s" font-family="%s" font-size="%s" font-weight="600" fill="%s" text-anchor="middle">%s</text>'
                 % (f((a + c) / 2), f(b + PHASE_H / 2 + 4), esc(FONT), f(FS_HEAD), ph['text'], esc(band['shown'])))
    # lanes: a faint fill per layer, a light header column, dark titles
    rows, row_top, row_h = model['layout']['bands'], model['row_top'], model['row_h']
    for n, (ln, sb) in enumerate(rows):
        o.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
                 % (f(x0), f(row_top[n]), f(lanes_right - x0), f(row_h[n]), lanes['fill'][ln]))
    for ln, idxs in model['lane_rows'].items():
        top, bot = row_top[idxs[0]], row_top[idxs[-1]] + row_h[idxs[-1]]
        tl = model['lane_title_lines'][ln]
        band = 16 + 15 * len(tl)
        o.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
                 % (f(MARGIN), f(top), f(HEAD_W), f(bot - top), lanes['subheader']['fill']))
        o.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
                 % (f(MARGIN), f(top), f(HEAD_W), f(band), lanes['header']['fill']))
        for i, line in enumerate(tl):
            o.append('<text x="%s" y="%s" font-family="%s" font-size="%s" font-weight="700" fill="%s">%s</text>'
                     % (f(MARGIN + 9), f(top + 15 + 15 * i), esc(FONT), f(FS_HEAD), lanes['header']['text'], esc(line)))
        for n in idxs:
            rl = model['row_title_lines'][n]
            start = row_top[n] + (band if n == idxs[0] else 0)
            room = row_top[n] + row_h[n] - start
            y0 = start + max(8, (room - 15 * len(rl)) / 2) + 11
            for i, line in enumerate(rl):
                o.append('<text x="%s" y="%s" font-family="%s" font-size="%s" fill="%s">%s</text>'
                         % (f(MARGIN + 9), f(y0 + 15 * i), esc(FONT), f(FS_ROW), lanes['subheader']['text'], esc(line)))
    for n in range(1, len(rows)):
        same = rows[n][0] == rows[n - 1][0]
        o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="%s"%s/>'
                 % (f(MARGIN + (HEAD_W if same else 0)), f(row_top[n]), f(lanes_right), f(row_top[n]),
                    lanes['separator'] if same else lanes['frame'], '1' if same else '1.5',
                    ' stroke-dasharray="3 4"' if same else ''))
    o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1"/>'
             % (f(x0), f(model['lanes_top']), f(x0), f(model['lanes_bottom']), lanes['frame']))
    o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="none" stroke="%s" stroke-width="1.5"/>'
             % (f(MARGIN + .5), f(model['lanes_top'] + .5), f(lanes_right - MARGIN - 1),
                f(model['lanes_bottom'] - model['lanes_top'] - 1), lanes['frame']))
    # lines: plumbing under the spine
    o.append('<defs>' + ''.join(
        '<marker id="mk-%s" viewBox="0 0 8 8" refX="7.6" refY="4" markerWidth="%s" markerHeight="%s" '
        'markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L8,4 L0,8 Z" fill="%s"/></marker>'
        % (er, 8 if er == 'spine' else 7, 8 if er == 'spine' else 7, reg['edges'][er]['stroke'])
        for er in ('spine', 'plumbing')) + '</defs>')
    for role in ('plumbing', 'spine'):
        st = reg['edges'][role]
        dash = ' stroke-dasharray="%s"' % st['dash'] if st.get('dash') else ''
        for r in model['routes']:
            e = r['edge']
            if e['role'] != role:
                continue
            o.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"%s marker-end="url(#mk-%s)" data-line="%s %s %s"/>'
                     % (path_d(r['pts']), st['stroke'], f(st['width']), dash, role, esc(e['from']),
                        '->' if role == 'spine' else '~>', esc(e['to'])))
    # boxes
    for s in steps:
        nd = nodes[s['id']]
        role = nd['role']
        parts = ['<g data-step="%s" data-kind="%s">' % (esc(nd['id']), nd['kind'])]
        parts.append(shape_svg(nd['shape'], nd['x'], nd['y'], nd['w'], nd['h'], role['fill'], role['stroke'], role.get('dash')))
        lines = nd['lines']
        if nd['shape'] == 'junction':
            ty = nd['label_box'][1] + 12
        else:
            top, bottom = PADS.get(nd['shape'], (0, 0)) if nd['shape'] != 'decision' else (0, 0)
            body_top, body_bottom = nd['y'] + top, nd['y'] + nd['h'] - bottom
            if nd['shape'] == 'decision':
                body_top, body_bottom = nd['y'], nd['y'] + nd['h']
            ty = (body_top + body_bottom) / 2 - LH_NODE * len(lines) / 2 + 12
        for i, line in enumerate(lines):
            parts.append('<text x="%s" y="%s" font-family="%s" font-size="%s" fill="%s" text-anchor="middle">%s</text>'
                         % (f(nd['cx']), f(ty + LH_NODE * i), esc(FONT), f(FS_NODE), text['primary'], esc(line)))
        if nd['badge']:
            a, b, c, d = nd['badge_box']
            parts.append('<rect x="%s" y="%s" width="%s" height="%s" rx="8" fill="%s" stroke="%s" stroke-width="1"/>'
                         % (f(a), f(b), f(c - a), f(d - b), page['badge']['fill'], role['stroke']))
            parts.append('<text x="%s" y="%s" font-family="%s" font-size="%s" font-weight="700" fill="%s" text-anchor="middle"%s>%s</text>'
                         % (f((a + c) / 2), f(b + 11.5), esc(MONO), f(FS_BADGE), text['primary'],
                            ' data-number="%s"' % esc(nd['number']) if nd['number'] else '', esc(nd['badge'])))
        parts.append('</g>')
        o.append(''.join(parts))
    # labels, on a halo so the line under them stays readable
    for lab in model['labels']:
        a, b, c, d = lab['box']
        o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="3" fill="%s"/>'
                 % (f(a), f(b), f(c - a), f(d - b), page['labelHalo']))
        for i, line in enumerate(lab['lines']):
            o.append('<text x="%s" y="%s" font-family="%s" font-size="%s"%s fill="%s" text-anchor="middle">%s</text>'
                     % (f((a + c) / 2), f(b + 2 + 10.5 + LH_LABEL * i), esc(FONT), f(FS_LABEL),
                        ' font-weight="700"' if lab['gate'] else '',
                        text['primary'] if lab['gate'] else text['secondary'], esc(line)))
    # the legend panel (and the how-to-read panel in the clean register)
    pn = page['panel']
    o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="%s" stroke="%s" stroke-width="1"/>'
             % (f(MARGIN), f(panel_top), f(width - 2 * MARGIN), f(panel_h), pn['fill'], pn['stroke']))
    o.append('<text x="%s" y="%s" font-family="%s" font-size="12" font-weight="700" fill="%s">%s</text>'
             % (f(MARGIN + 12), f(panel_top + 20), esc(FONT), text['primary'], esc(ui['legend'])))
    o.append('<text x="%s" y="%s" font-family="%s" font-size="10" fill="%s" text-anchor="end">%s</text>'
             % (f(width - MARGIN - 12), f(panel_top + 20), esc(MONO), text['muted'],
                esc('flow-colours %s' % reg['version'])))
    base_y = panel_top + 32
    for kind, what, label, ix, iy in placed_items:
        gx, gy = MARGIN + 12 + ix, base_y + iy
        if kind == 'role':
            o.append(glyph(what, gx, gy, reg))
        else:
            st = reg['edges'][what]
            dash = ' stroke-dasharray="%s"' % st['dash'] if st.get('dash') else ''
            o.append('<path d="M%s,%s H%s" stroke="%s" stroke-width="%s"%s marker-end="url(#mk-%s)"/>'
                     % (f(gx + 1), f(gy + 9), f(gx + 28), st['stroke'], f(st['width']), dash, what))
        o.append('<text x="%s" y="%s" font-family="%s" font-size="%s" fill="%s">%s</text>'
                 % (f(gx + 38), f(gy + 13), esc(FONT), f(FS_LABEL), text['secondary'], esc(label)))
    if how_lines:
        hy = base_y + legend_h + 10
        o.append('<text x="%s" y="%s" font-family="%s" font-size="12" font-weight="700" fill="%s">%s</text>'
                 % (f(MARGIN + 12), f(hy + 12), esc(FONT), text['primary'], esc(ui['how'])))
        for i, line in enumerate(how_lines):
            o.append('<text x="%s" y="%s" font-family="%s" font-size="%s" fill="%s">%s</text>'
                     % (f(MARGIN + 12), f(hy + 30 + LH_LABEL * i), esc(FONT), f(FS_LABEL), text['secondary'], esc(line)))
    aria = '%s: %d %s' % (model['title'], len(steps), ui['steps'])
    head = ('<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" viewBox="0 0 %s %s" role="img" '
            'aria-label="%s" data-flow-colours="%s" data-register="%s">'
            % (f(width), f(height), f(width), f(height), esc(aria), esc(reg['version']), model['register']))
    return head + '\n' + '\n'.join(o) + '\n</svg>\n'


# ----------------------------------------------------------------------------------------------
# The stacked layout (SKB-154): the standard page drawing. A phase is a run of columns, the steps
# of a phase stack top to bottom inside their lane, and a store sits under the step that writes
# it. A card shows more than its title: a note, what runs it, a link, and on a store the numbers
# of the steps that write and read it. Hovering a step lights its own lines and calls out every
# card it joins, by a drawn line or one listed on a store (SKB-158).
#
# What a card shows beyond its title comes from the frontmatter's `page:` list. Atlas reads only
# `steps:` and `flow:`, so the list changes nothing there:
#
#   page:
#     - "## <phase> | <one line on what happens in it>"
#     - "<step id> | note=<a few words> | run=<what runs it> | link=<https://…> | tip=<what opens>"
#     - "<step id> | break"          (this step starts a new column inside its phase)

STACK_MAX = 4
LINK_RE = re.compile('https?://[!-~]+\\Z')
S_GUT, S_NW, S_GAP, S_GW, S_GH = 76, 204, 84, 156, 88
S_PAD = {'fe': (20, 28), 'be': (30, 40), 'db': (26, 30)}
S_GAP_Y = {'fe': 30, 'be': 30, 'db': 22}
FS_NAME, LH_NAME, FS_NOTE, LH_NOTE, FS_RUN, FS_STORE, FS_TAG, LH_TAG = 13, 16, 10.5, 13.5, 10, 12.5, 10, 14
FS_UNDER, LH_UNDER = 11, 15
MAX_NOTE_LINES = 3   # a title keeps the kit's own limit, MAX_NODE_LINES
LANE_SHORT = {'fe': 'FE', 'be': 'BE', 'db': 'DB'}
LEADS = ('start', 'input', 'context')   # front-end steps that lead into the step after them

UI['en'].update({
    'hover': 'Hover a step to light its lines and the cards it connects to.',
    'linked': 'An underlined name opens its source.',
    'tags': 'On a store, W lists the steps that write it and R the steps that read it.',
    'listed': 'A store draws one line: W on it lists every step that writes it, and R every step that reads it.',
    'fit': 'Fit to width', 'actual': 'Actual size', 'scroll': 'Scroll sideways for the rest →',
    'none': 'none', 'table': ('Step', 'Layer', 'What it does · what runs it', 'Reads', 'Writes'),
    'how_stacked': 'Read left to right, one phase at a time; inside a phase, follow the solid line from the top down. '
                   'Each box is one step, and its number is the step\'s number in the document. The lanes say who '
                   'does it: a person at the top, the system in the middle, data and knowledge at the bottom. A '
                   'box’s shape and colour say what kind of step it is. Dashed grey lines are reads and writes, and '
                   'the arrow points the way the data moves.'})
UI['zh-TW'].update({
    'hover': '滑過任一步，它的線和連到的方塊會亮起來',
    'linked': '名稱有底線的方塊，可以點開它的來源',
    'tags': '資料方塊上的 W 是寫入它的步驟，R 是讀取它的步驟',
    'listed': '資料方塊只畫一條線：方塊上的 W 是所有寫入它的步驟，R 是所有讀取它的步驟',
    'fit': '縮成一頁看全貌', 'actual': '放大看字', 'scroll': '往右捲，看後面的階段 →',
    'none': '無', 'table': ('步驟', '層', '做什麼 · 誰執行', '讀', '寫'),
    'how_stacked': '由左往右，一個階段一個階段讀；階段裡沿著實線由上往下。每個方塊是一步，方塊上的編號就是文件裡的步驟編號。'
                   '泳道說明誰做：上面是人，中間是系統，下面是資料和知識。方塊的形狀和顏色說明是哪一種步驟。'
                   '灰色虛線是讀寫資料，箭頭是資料往哪走。'})


def parse_page(fm, block):
    """The `page:` list. Unknown steps, phases and options are reported and skipped; a link that is
    not http(s) is refused. Nothing here reaches Atlas: its parser never reads the key."""
    out = {'steps': {}, 'gists': {}, 'warnings': []}
    ids = set(s['id'] for s in block['steps'])
    phases = set(p['name'] for p in block['phases'])

    def warn(code, detail):
        out['warnings'].append({'code': code, 'field': 'page', 'detail': detail})

    for raw in as_array(fm.get('page')):
        parts = [js_trim(p) for p in raw.split('|')]
        head = PHASE_RE.match(parts[0])
        if head:
            name = js_slice(js_trim(head.group(1)), MAX_PHASE_NAME)
            gist = js_trim(' | '.join(p for p in parts[1:] if p))
            if name not in phases:
                warn('page_unknown_phase', js_slice(name, 60))
            elif gist:
                out['gists'][name] = gist
            continue
        sid = parts[0]
        if sid not in ids:
            warn('page_unknown_step', js_slice(sid, 60))
            continue
        d = out['steps'].setdefault(sid, {'note': [], 'run': None, 'link': None, 'tip': None, 'break': False})
        for opt in parts[1:]:
            if opt == 'break':
                d['break'] = True
                continue
            eq = opt.find('=')
            k, v = (js_trim(opt[:eq]), js_trim(opt[eq + 1:])) if eq > 0 else (None, '')
            if k == 'note' and v:
                d['note'].append(v)
            elif k == 'run' and v:
                d['run'] = v
            elif k == 'tip' and v:
                d['tip'] = v
            elif k == 'link' and v:
                if LINK_RE.match(v):
                    d['link'] = v
                else:
                    warn('page_link_refused', '%s: %s (a link starts with https:// or http://)' % (sid, js_slice(v, 80)))
            else:
                warn('page_opt_unknown', '%s: %s' % (sid, js_slice(opt, 60)))
    return out


def layout_stacked(block, page, stack_max=STACK_MAX):
    """Columns for the stacked layout.

    - The steps of the front end and the backend keep the file's order. Each phase takes its own
      run of columns; inside a phase the backend steps fill a column top to bottom, at most
      `stack_max` of them. A phase that needs more than one column spreads them as evenly as they
      go, the fuller columns first (ten steps at four to a column are 4, 3 and 3). A `break` in
      `page:` starts a new column at that step.
    - A front-end step sits over the backend step it belongs to: a start, an input or a context
      document over the step after it, anything else over the step before it.
    - A store or an artifact sits in the column of the first step that writes it, or, when no step
      writes it, of the first step that reads it. A knowledge source sits under its first reader:
      steps rely on it from the start, and the step that maintains it usually comes last."""
    steps, flow = block['steps'], block['flow']
    by_id = dict((s['id'], s) for s in steps)
    ids = [s['id'] for s in steps]
    lane, sub, shape = {}, {}, {}
    for s in steps:
        lane[s['id']], sub[s['id']], shape[s['id']] = frame_step(s['kind'], block['feSublane'], s['by'])
    spine = [f for f in flow if f['role'] == 'spine' and f['from'] in by_id and f['to'] in by_id]
    back = back_edges_of(spine, ids)

    fe_subs = sorted(set(sub[i] for i in ids if lane[i] == 'fe'))
    split_fe = len(fe_subs) == 2
    bands = []
    if fe_subs:
        bands += [('fe', sb) for sb in fe_subs] if split_fe else [('fe', None)]
    if any(lane[i] == 'be' for i in ids):
        bands.append(('be', None))
    if any(lane[i] == 'db' for i in ids):
        bands.append(('db', None))
    band = dict((i, bands.index((lane[i], sub[i] if (lane[i] == 'fe' and split_fe) else None))) for i in ids)

    # a step's phase, by the ordinals each phase spans (the block drops a phase that holds no step)
    phase_of = {}
    for pi, ph in enumerate(block['phases']):
        for s in steps:
            if ph['from'] <= s['ordinal'] <= ph['to']:
                phase_of[s['id']] = pi
    primary = [s for s in steps if lane[s['id']] != 'db']
    runs = []
    for s in primary:
        if not runs or runs[-1][0] != phase_of.get(s['id']):
            runs.append((phase_of.get(s['id']), []))
        runs[-1][1].append(s)
    col, groups, c = {}, [], 0
    for ph, members in runs:
        first = c
        parts, cur = [], []
        for s in members:
            if cur and page['steps'].get(s['id'], {}).get('break'):
                parts.append(cur)
                cur = []
            cur.append(s)
        parts.append(cur)
        for part in parts:
            n_be = sum(1 for s in part if lane[s['id']] == 'be')
            n_cols = max(1, -(-n_be // stack_max))
            base, extra = divmod(n_be, n_cols)
            sizes = [base + (1 if k < extra else 0) for k in range(n_cols)]
            here, left, k = 0, n_be, 0
            for s in part:
                sid = s['id']
                is_be = lane[sid] == 'be'
                if (is_be or s['kind'] in LEADS) and n_be and here == sizes[k] and left > 0:
                    c += 1
                    k += 1
                    here = 0
                if is_be:
                    here += 1
                    left -= 1
                col[sid] = c
            c += 1
        name = block['phases'][ph]['name'] if ph is not None else None
        groups.append({'name': name, 'phase': ph, 'c0': first, 'c1': c - 1})
    n_cols = max(1, c)

    placed = dict(col)
    last = 0
    for s in steps:
        sid = s['id']
        if sid in placed:
            last = placed[sid]
            continue
        writers = [placed[e['from']] for e in flow if e['role'] == 'plumbing' and e['to'] == sid and e['from'] in placed]
        readers = [placed[e['to']] for e in flow if e['role'] == 'plumbing' and e['from'] == sid and e['to'] in placed]
        if s['kind'] == 'knowledge' and readers:
            col[sid] = min(readers)
        else:
            col[sid] = min(writers) if writers else (min(readers) if readers else last)

    stacks = {}
    for s in steps:
        if s['kind'] != 'knowledge':
            stacks.setdefault((col[s['id']], band[s['id']]), []).append(s['id'])
    for s in steps:
        if s['kind'] == 'knowledge':
            stacks.setdefault((col[s['id']], band[s['id']]), []).append(s['id'])
    slot = dict((sid, k) for ids_ in stacks.values() for k, sid in enumerate(ids_))
    return {'kind': 'stacked', 'ids': ids, 'lane': lane, 'sub': sub, 'shape': shape, 'col': col, 'tier': dict(col),
            'bands': bands, 'band': band, 'slot': slot, 'stacks': stacks, 'cols': n_cols, 'groups': groups,
            'back': [spine[i] for i in sorted(back)]}


def number_key(n):
    return [int(x) for x in re.findall('[0-9]+', n)]


def store_tags(block, lay):
    """Each store's W and R step numbers, from the plumbing lines, so a tag cannot disagree with a line."""
    by_id = dict((s['id'], s) for s in block['steps'])
    tags = {}
    for e in block['flow']:
        if e['role'] != 'plumbing':
            continue
        a_db, b_db = lay['lane'][e['from']] == 'db', lay['lane'][e['to']] == 'db'
        if a_db == b_db:
            continue
        store, key, step = (e['to'], 'W', e['from']) if b_db else (e['from'], 'R', e['to'])
        n = split_number(by_id[step]['title'])[0]
        if n:
            got = tags.setdefault(store, {'W': [], 'R': []})[key]
            if n not in got:
                got.append(n)
    for t in tags.values():
        t['W'].sort(key=number_key)
        t['R'].sort(key=number_key)
    return tags


def overview_lines(block, lay):
    """The lines the clean register draws on a page, the overview (SKB-158), as indices into the flow.

    - Every spine line.
    - For each data box (a step in the DB lane: a store, an artifact, a knowledge source, or the
      page-only `ephemeral`), the one `~>` line whose step placed it in its column (layout_stacked):
      its leftmost writer, or for a knowledge source, or a box nobody writes, its leftmost reader; the
      first in the file when two share that column. The line is short, and every box stays joined to
      the flow.
    - Every `~>` line that joins no data box to a step, and every one from a step with no number:
      store_tags lists numbers, so no tag could list either.

    A box's other reads and writes are not drawn. Its W · R tag, the steps table and the hover still
    name every one, and the flow text keeps them all, so the page, Atlas and the table never disagree."""
    flow, lane, col = block['flow'], lay['lane'], lay['col']
    kinds = dict((s['id'], s['kind']) for s in block['steps'])
    titles = dict((s['id'], s['title']) for s in block['steps'])
    keep, pools = set(), {}
    for q, e in enumerate(flow):
        if e['from'] not in lane or e['to'] not in lane:
            continue
        a_db, b_db = lane[e['from']] == 'db', lane[e['to']] == 'db'
        if e['role'] != 'plumbing' or a_db == b_db:
            keep.add(q)
            continue
        box, key, step = (e['to'], 'W', e['from']) if b_db else (e['from'], 'R', e['to'])
        pools.setdefault(box, {'W': [], 'R': []})[key].append((q, step))
        if not split_number(titles[step])[0]:
            keep.add(q)  # the same test as store_tags: a step it can't list keeps its line
    for box, p in pools.items():
        pool = p['R'] if (kinds.get(box) == 'knowledge' and p['R']) or not p['W'] else p['W']
        keep.add(min(pool, key=lambda line: (col[line[1]], line[0]))[0])
    return keep


def listed_lines(model):
    """How many flow lines the overview lists on their stores instead of drawing (0 in the audit register)."""
    drawn = model.get('drawn')
    return 0 if drawn is None else len(model['block']['flow']) - len(drawn)


def neighbours(block):
    """Each step's cards at the other end of its flow lines, drawn or listed on a store: the hover's call-outs."""
    near = {}
    for e in block['flow']:
        if e['from'] != e['to']:
            near.setdefault(e['from'], set()).add(e['to'])
            near.setdefault(e['to'], set()).add(e['from'])
    return near


def stacked_node(s, lay, reg, page, tags, model):
    """One step's box in the stacked layout: its size and its text, placed later."""
    sid, kind = s['id'], s['kind']
    shape = lay['shape'][sid]
    in_db = lay['lane'][sid] == 'db'
    number, name = (None, s['title']) if (in_db or shape == 'terminal') else split_number(s['title'])
    d = page['steps'].get(sid, {})
    notes = list(d.get('note') or [])
    run = d.get('run')
    if not run and s['ref']:
        run = s['ref'] if s['ref'].startswith('atlas:') else '/' + s['ref']
    nd = {'id': sid, 'kind': kind, 'role': reg['_role'][kind], 'shape': shape, 'number': number, 'badge': number,
          'title': s['title'], 'col': lay['col'][sid], 'row': lay['band'][sid], 'lane': lay['lane'][sid],
          'link': d.get('link'), 'tip': d.get('tip'), 'texts': [], 'under': [], 'under_h': 0, 'w': S_NW,
          'bulge': 0, 'lines': []}
    texts = nd['texts']   # (what, dx, dy, string, anchor)

    def over(n, limit, what):
        if n > limit:
            model['long_labels'].append((sid, what, '%d lines' % n))

    bw = max(22, len(number) * 6 + 6) if number else 0
    if shape == 'junction':
        nd['w'] = nd['h'] = 32
        nd['under'] = wrap(name, FS_UNDER, S_NW / 2 + 6)
        over(len(nd['under']), MAX_NODE_LINES, 'step')
        nd['under_h'] = 6 + LH_UNDER * len(nd['under'])
    elif shape == 'decision':
        nl = wrap(name, FS_NAME, S_GW * .62)
        over(len(nl), MAX_NODE_LINES, 'step')
        nd['w'], nd['h'] = S_GW, S_GH + 26 * max(0, len(nl) - 2)
        base = nd['h'] / 2 + (6 if number else 0) - 17 * len(nl) / 2 + 12.5
        for i, line in enumerate(nl):
            texts.append(('name', nd['w'] / 2, base + 17 * i, line, 'middle'))
        if number:
            nd['badge_at'] = (nd['w'] / 2 - bw / 2, 8, bw)
        ul = [line for n in notes for line in wrap(n, FS_UNDER, S_NW / 2 + 6)] + ([run] if run else [])
        over(len(ul), MAX_NOTE_LINES, 'note')
        nd['under'] = ul
        nd['under_h'] = (6 + LH_UNDER * len(ul)) if ul else 0
    elif shape == 'terminal':
        head, _, tail = s['title'].partition(' · ')
        hl = wrap(head, FS_NAME, S_NW - 44)
        sl = (wrap(tail, FS_NOTE, S_NW - 44) if tail else []) + [line for n in notes + ([run] if run else [])
                                                                 for line in wrap(n, FS_NOTE, S_NW - 44)]
        over(len(hl), MAX_NODE_LINES, 'step')
        over(len(sl), MAX_NOTE_LINES, 'note')
        nd['h'] = 14 + LH_NAME * len(hl) + LH_NOTE * len(sl) + (3 if sl else 0)
        for i, line in enumerate(hl):
            texts.append(('name', nd['w'] / 2, 19 + LH_NAME * i, line, 'middle'))
        for i, line in enumerate(sl):
            texts.append(('note', nd['w'] / 2, 17 + LH_NAME * len(hl) + LH_NOTE * i, line, 'middle'))
    elif in_db:
        nl = wrap(name, FS_STORE, S_NW - 22)
        over(len(nl), MAX_NODE_LINES, 'step')
        tl = [('note', line) for n in notes for line in wrap(n, FS_NOTE, S_NW - 20)]
        over(len(tl), MAX_NOTE_LINES, 'note')
        if run:
            tl += [('run', line) for line in wrap(run, FS_RUN, S_NW - 20)]
        tg = tags.get(sid)
        if tg:
            parts = [k + ' ' + ' '.join(tg[k]) for k in ('W', 'R') if tg[k]]
            joined = ' · '.join(parts)
            for part in ([joined] if tw(joined, FS_TAG) <= S_NW - 20 else parts):
                tl += [('tag', line) for line in wrap(part, FS_TAG, S_NW - 20)]
        top, tail = (2 * CYL, 11) if shape == 'database' else (7, 17)
        need = top + LH_NAME * len(nl) + LH_TAG * len(tl) + tail
        nd['h'] = max(50, need)
        off = (nd['h'] - need) / 2
        nd['bulge'] = CYL if shape == 'database' else WAVE
        for i, line in enumerate(nl):
            texts.append(('store', nd['w'] / 2, off + top + 14 + LH_NAME * i, line, 'middle'))
        for i, (what, line) in enumerate(tl):
            texts.append((what, nd['w'] / 2, off + top + LH_NAME * len(nl) + 12 + LH_TAG * i, line, 'middle'))
    else:
        tx0 = (6 + bw + 6) if number else 14
        room = S_NW - tx0 - 8 - (6 if shape == 'manualOp' else 0)
        nl = wrap(name, FS_NAME, room)
        over(len(nl), MAX_NODE_LINES, 'step')
        ml = [line for n in notes for line in wrap(n, FS_NOTE, room)]
        over(len(ml), MAX_NOTE_LINES, 'note')
        rl = wrap(run, FS_RUN, room) if run else []
        block_h = LH_NAME * len(nl) + LH_NOTE * (len(ml) + len(rl))
        body = max(54, block_h + 19)
        top = SLANT - 3 if shape == 'manualIO' else 0
        tail = POINT if shape == 'offpage' else (2 * WAVE if shape == 'document' else 0)
        nd['h'] = top + body + tail
        nd['bulge'] = WAVE if shape == 'document' else 0
        ty = top + (body - block_h) / 2
        for i, line in enumerate(nl):
            texts.append(('name', tx0, ty + 12.5 + LH_NAME * i, line, None))
        for i, line in enumerate(ml):
            texts.append(('note', tx0, ty + LH_NAME * len(nl) + 10.5 + LH_NOTE * i, line, None))
        for i, line in enumerate(rl):
            texts.append(('run', tx0, ty + LH_NAME * len(nl) + LH_NOTE * (len(ml) + i) + 10.5, line, None))
        if number:
            nd['badge_at'] = (6 if shape != 'manualOp' else 9, top + body / 2 - 11, bw)
    return nd


def gutter_text(reg, lang, bands):
    """The caption under each lane's FE, BE or DB, and a gutter wide enough for its longest word."""
    titles = [reg['lanes']['titles'][lang][ln] if sb is None else reg['lanes']['rows'][lang][ln][sb] for ln, sb in bands]
    longest = max([tw(word, FS_ROW - .5) for title in titles for word in title.split()] or [0])
    gut = max(S_GUT, min(120, math.ceil(longest) + 30))
    return gut, [wrap(title, FS_ROW - .5, gut - 12) for title in titles]


def build_stacked(model, reg, stack_max=STACK_MAX):
    block, page = model['block'], model['page']
    steps = block['steps']
    lay = layout_stacked(block, page, stack_max)
    model['layout'] = lay
    if model['register'] == 'clean':
        model['drawn'] = overview_lines(block, lay)
    tags = store_tags(block, lay)
    nodes = model['nodes']
    for s in steps:
        nodes[s['id']] = stacked_node(s, lay, reg, page, tags, model)
    for sid, d in sorted(page['steps'].items()):
        nd = nodes[sid]
        unused = (['break'] if d.get('break') and nd['lane'] == 'db' else []) \
            + (['note=', 'run='] if nd['shape'] == 'junction' and (d.get('note') or d.get('run')) else [])
        if unused:
            page['warnings'].append({'code': 'page_opt_unused', 'field': 'page', 'detail': '%s: %s (%s)' % (
                sid, ' and '.join(unused), 'a store follows the step that writes it' if nd['lane'] == 'db'
                else 'a junction shows its name only')})
    headed = set(g['name'] for g in lay['groups'])
    for name in sorted(page['gists']):
        if name not in headed:
            page['warnings'].append({'code': 'page_phase_unused', 'field': 'page', 'detail':
                                     '%s (the phase holds only stores, so it has no column or heading of its own)' % js_slice(name, 60)})
    bands, n_cols = lay['bands'], lay['cols']
    cw = S_NW + S_GAP
    gut, gutters = gutter_text(reg, model['lang'], bands)

    def used(nd):
        return nd['h'] + nd['bulge'] + nd['under_h']

    band_h = []
    for bi, (ln, sb) in enumerate(bands):
        tallest = 0
        for c in range(n_cols):
            ids = lay['stacks'].get((c, bi), [])
            if ids:
                tallest = max(tallest, sum(used(nodes[i]) for i in ids) + S_GAP_Y[ln] * (len(ids) - 1))
        band_h.append(max(tallest + S_PAD[ln][0] + S_PAD[ln][1], 58 + 13 * len(gutters[bi]), 96))

    # the phase heads: a name, one line on what happens there (wrapped to two at most), a bracket
    heads = []
    for g in lay['groups']:
        if not g['name']:
            continue
        room = (g['c1'] - g['c0'] + 1) * cw - 16
        shown = g['name']
        if tw(shown, FS_NAME) * 1.12 > room:
            model['long_labels'].append((lay['stacks'].get((g['c0'], 0), [None])[0] or steps[0]['id'], 'phase', g['name']))
            while shown and tw(shown + '…', FS_NAME) * 1.12 > room:
                shown = shown[:-1]
            shown += '…'
        gist = wrap(page['gists'][g['name']], 12, room) if page['gists'].get(g['name']) else []
        if len(gist) > 2:
            model['long_labels'].append((steps[0]['id'], 'gist', g['name']))
            gist = gist[:2]
        heads.append({'name': g['name'], 'shown': shown, 'gist': gist, 'c0': g['c0'], 'c1': g['c1']})
    head_h = (26 + 15 * max(len(h['gist']) for h in heads) + 14) if heads else 0

    chrome = not model.get('embed')
    x0 = MARGIN + gut
    top0 = MARGIN + (TITLE_H if chrome else 0)
    lanes_top = top0 + head_h
    band_top = [lanes_top]
    for h in band_h:
        band_top.append(band_top[-1] + h)
    model.update({'x0': x0, 'top0': top0, 'lanes_top': lanes_top, 'lanes_bottom': band_top[-1],
                  'lanes_right': x0 + n_cols * cw, 'band_top': band_top, 'band_h': band_h, 'col_w': cw,
                  'node_w': S_NW, 'gut': gut, 'gutters': gutters, 'heads': heads, 'obstacles': []})

    for (c, bi), ids in sorted(lay['stacks'].items()):
        ln = bands[bi][0]
        y = band_top[bi] + S_PAD[ln][0]
        cx = x0 + c * cw + cw / 2
        for sid in ids:
            nd = nodes[sid]
            nd['x'], nd['y'] = cx - nd['w'] / 2, y
            nd['cx'], nd['cy'] = cx, y + nd['h'] / 2
            left, right, bottom = nd['x'], nd['x'] + nd['w'], y + nd['h'] + nd['bulge']
            if nd['under']:
                # a gate's note, or a junction's name, sits right of the bottom corner, so a line can still
                # leave straight down
                lw = max(tw(x, FS_UNDER) for x in nd['under'])
                nd['under_box'] = (cx + 5, y + nd['h'] + 1, cx + 11 + lw, y + nd['h'] + 4 + LH_UNDER * len(nd['under']))
                model['obstacles'].append(nd['under_box'])
            nd['bbox'] = (left, y, right, bottom)
            y += used(nd) + S_GAP_Y[ln]

    ids = [s['id'] for s in steps]
    for a in range(len(ids)):
        for b in range(a + 1, len(ids)):
            if rects_overlap(nodes[ids[a]]['bbox'], nodes[ids[b]]['bbox']):
                model['overlaps'].append({'what': 'box', 'steps': [ids[a], ids[b]],
                                          'detail': 'boxes %s and %s overlap' % (ids[a], ids[b])})
    for nd in nodes.values():
        ub = nd.get('under_box')
        if ub and ub[2] > x0 + (nd['col'] + 1) * cw - 2:
            model['overlaps'].append({'what': 'note', 'steps': [nd['id']],
                                      'detail': 'the text under %s runs past its column' % nd['id']})
    route_edges(model, reg)
    place_labels(model, reg)
    return model


def svg_text(x, y, s, size, fill, weight=None, anchor=None, mono=False, cls=None, extra=''):
    return ('<text x="%s" y="%s" font-family="%s" font-size="%s"%s fill="%s"%s%s%s>%s</text>'
            % (f(x), f(y), esc(MONO if mono else FONT), f(size), ' font-weight="%s"' % weight if weight else '', fill,
               ' text-anchor="%s"' % anchor if anchor else '', ' class="%s"' % cls if cls else '', extra, esc(s)))


def stacked_shape(nd):
    role = nd['role']
    x, y, w, h = nd['x'], nd['y'], nd['w'], nd['h']
    if nd['shape'] == 'process':
        # an AI step's corners are round and a rules step's nearly square, so the two differ by more than colour
        return ('<rect x="%s" y="%s" width="%s" height="%s" rx="%s" fill="%s" stroke="%s" stroke-width="1.2"/>'
                % (f(x), f(y), f(w), f(h), 13 if nd['kind'] == 'llm' else 3, role['fill'], role['stroke']))
    return shape_svg(nd['shape'], x, y, w, h, role['fill'], role['stroke'], role.get('dash'), 1.2)


def stacked_glyph(role, x, y, reg):
    if role['shape'] == 'process':
        return ('<rect x="%s" y="%s" width="30" height="18" rx="%s" fill="%s" stroke="%s" stroke-width="1.1"/>'
                % (f(x), f(y), 7 if role['role'] == 'llm' else 2, role['fill'], role['stroke']))
    return glyph(role, x, y, reg)


def hover_css(ids, near=None):
    """Colour-free. A hovered (or keyboard-focused) step keeps its own lines and fades the rest; the
    cards at the other end of its flow lines, drawn or listed on a store (`near`), stay at full
    strength with a thicker outline, and every other card fades (SKB-158)."""
    near = near or {}
    rules = ['svg.zflow .e,svg.zflow .nd{transition:opacity .15s ease}',
             'svg.zflow:has(.nd:hover) .e,svg.zflow:has(a:focus-visible) .e{opacity:.12}',
             'svg.zflow:has(.nd:hover) .nd,svg.zflow:has(a:focus-visible .nd) .nd{opacity:.3}']
    for i in ids:
        on = 'svg.zflow:has(.nd[data-n="%s"]:hover) %%s,svg.zflow:has(a:focus-visible .nd[data-n="%s"]) %%s' % (i, i)
        rules.append(on % ('.e[data-a~="%s"]' % i, '.e[data-a~="%s"]' % i) + '{opacity:1}')
        others = sorted(near.get(i, ()))
        cards = ':is(%s)' % ','.join('.nd[data-n="%s"]' % n for n in [i] + others)
        rules.append(on % (cards, cards) + '{opacity:1}')
        if others:
            outline = ':is(%s)>:is(:first-child,ellipse)' % ','.join('.nd[data-n="%s"]' % n for n in others)
            rules.append(on % (outline, outline) + '{stroke-width:2.6}')
    rules.append('svg.zflow a{cursor:pointer}')
    rules.append('svg.zflow a .nm{text-decoration:underline}')
    rules.append('@media (prefers-reduced-motion:reduce){svg.zflow .e,svg.zflow .nd{transition:none}}')
    return '<style>' + '\n'.join(rules) + '</style>'


def render_stacked(model, reg):
    lang, ui = model['lang'], UI[model['lang']]
    audit = model['register'] == 'audit'
    embed = bool(model.get('embed'))
    text, page, lanes = reg['text'], reg['page'], reg['lanes']
    nodes, steps = model['nodes'], model['block']['steps']
    if not steps:
        raise KitError('the flow declares no steps')
    lay = model['layout']
    x0, cw, lanes_right = model['x0'], model['col_w'], model['lanes_right']
    lanes_top, lanes_bottom, top0 = model['lanes_top'], model['lanes_bottom'], model['top0']
    band_top, band_h, bands = model['band_top'], model['band_h'], lay['bands']
    roles, edge_roles = legend_items(model, reg)
    linked = any(nd.get('link') for nd in nodes.values())
    tagged = any(t[0] == 'tag' for nd in nodes.values() for t in nd['texts'])
    o = []

    width = lanes_right + MARGIN if embed else max(lanes_right + MARGIN, 720)
    height = lanes_bottom + MARGIN
    placed_items, legend_h, tail_lines, panel_top, panel_h = [], 0, [], 0, 0
    if not embed:
        inner = width - 2 * MARGIN - 24
        lx = ly = 0
        for kind, what, label in ([('role', r, r['label'][lang]) for r in roles]
                                  + [('edge', er, reg['edges'][er]['label'][lang]) for er in edge_roles]):
            iw = 30 + 8 + tw(label, FS_LABEL) + 22
            if lx and lx + iw > inner:
                lx, ly = 0, ly + 26
            placed_items.append((kind, what, label, lx, ly))
            lx += iw
        legend_h = ly + 26
        notes = [ui['hover']] + ([ui['listed'] if listed_lines(model) else ui['tags']] if tagged else []) \
            + ([ui['linked']] if linked else [])
        tips = '；'.join(notes) + '。' if lang == 'zh-TW' else ' '.join(notes)
        tail_lines = wrap((ui['how_stacked'] + ('' if lang == 'zh-TW' else ' ') if not audit else '') + tips, FS_LABEL, inner)
        panel_top = lanes_bottom + 18
        panel_h = 30 + legend_h + 10 + 26 + LH_LABEL * len(tail_lines) + 6 + 16
        height = panel_top + panel_h + MARGIN

    o.append('<rect x="0" y="0" width="%s" height="%s" fill="%s"/>' % (f(width), f(height), page['background']))
    o.append(hover_css(lay['ids'], neighbours(model['block'])))
    if not embed:
        o.append(svg_text(MARGIN, MARGIN + 16, model['title'], 16, text['primary'], 700))
        if audit:
            o.append(svg_text(MARGIN, MARGIN + 34, '%d %s · %d %s · %s · %s %s' % (
                len(steps), ui['steps'], len(model['block']['flow']), ui['lines'], ui['audit'], ui['colours'],
                reg['version']), 11, text['muted']))
    # phase heads
    for h in model['heads']:
        x1, x2 = x0 + h['c0'] * cw + S_GAP / 2, x0 + (h['c1'] + 1) * cw - S_GAP / 2
        mid = (x1 + x2) / 2
        o.append(svg_text(mid, top0 + 16, h['shown'], FS_NAME, text['primary'], 700, 'middle', mono=True,
                          extra=' letter-spacing=".08em" data-phase="%s"' % esc(h['name'])))
        for i, line in enumerate(h['gist']):
            o.append(svg_text(mid, top0 + 35 + 15 * i, line, 12, text['muted'], 500, 'middle'))
        o.append('<path d="M%s,%s V%s H%s V%s" fill="none" stroke="%s" stroke-width="1.5"/>'
                 % (f(x1), f(lanes_top - 8), f(lanes_top - 12), f(x2), f(lanes_top - 8), lanes['frame']))
    # lanes
    gx, gut = MARGIN, model['gut']
    for bi, (ln, sb) in enumerate(bands):
        o.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
                 % (f(x0), f(band_top[bi]), f(lanes_right - x0), f(band_h[bi]), lanes['fill'][ln]))
        o.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s"/>'
                 % (f(gx), f(band_top[bi]), f(gut), f(band_h[bi]), lanes['header']['fill']))
        gl = model['gutters'][bi]
        mid = band_top[bi] + band_h[bi] / 2 - 13 * len(gl) / 2
        o.append(svg_text(gx + gut / 2, mid, LANE_SHORT[ln], 17, lanes['header']['text'], 700, 'middle',
                          extra=' data-lane="%s"' % ln))
        for i, line in enumerate(gl):
            o.append(svg_text(gx + gut / 2, mid + 18 + 13 * i, line, FS_ROW - .5, lanes['subheader']['text'], None, 'middle'))
    bounds = set(g['c0'] for g in lay['groups'])
    for c in range(1, lay['cols']):
        o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1"%s/>'
                 % (f(x0 + c * cw), f(lanes_top - (4 if model['heads'] else 0)), f(x0 + c * cw), f(lanes_bottom),
                    lanes['separator'], '' if c in bounds else ' stroke-dasharray="3 5"'))
    for bi in range(1, len(bands)):
        same = bands[bi][0] == bands[bi - 1][0]
        o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1"%s/>'
                 % (f(gx), f(band_top[bi]), f(lanes_right), f(band_top[bi]), lanes['separator'],
                    ' stroke-dasharray="3 4"' if same else ''))
    o.append('<line x1="%s" y1="%s" x2="%s" y2="%s" stroke="%s" stroke-width="1"/>'
             % (f(x0), f(lanes_top), f(x0), f(lanes_bottom), lanes['separator']))
    o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="10" fill="none" stroke="%s" stroke-width="1"/>'
             % (f(gx + .5), f(lanes_top + .5), f(lanes_right - gx - 1), f(lanes_bottom - lanes_top - 1), lanes['frame']))
    # lines: plumbing under the spine
    o.append('<defs>' + ''.join(
        '<marker id="mk-%s" viewBox="0 0 8 8" refX="7.6" refY="4" markerWidth="%s" markerHeight="%s" '
        'markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L8,4 L0,8 Z" fill="%s"/></marker>'
        % (er, 7 if er == 'spine' else 6, 7 if er == 'spine' else 6, reg['edges'][er]['stroke'])
        for er in ('spine', 'plumbing')) + '</defs>')
    for role in ('plumbing', 'spine'):
        st = reg['edges'][role]
        dash = ' stroke-dasharray="%s"' % st['dash'] if st.get('dash') else ''
        for r in model['routes']:
            e = r['edge']
            if e['role'] != role:
                continue
            o.append('<path class="e" data-a="%s %s" d="%s" fill="none" stroke="%s" stroke-width="%s"%s '
                     'marker-end="url(#mk-%s)" data-line="%s %s %s"/>'
                     % (esc(e['from']), esc(e['to']), path_d(r['pts']), st['stroke'], f(st['width']), dash, role,
                        esc(e['from']), '->' if role == 'spine' else '~>', esc(e['to'])))
    # boxes
    fills = {'name': text['primary'], 'store': text['primary'], 'run': text['primary'], 'tag': text['primary'],
             'note': text['secondary']}
    for s in steps:
        nd = nodes[s['id']]
        role = nd['role']
        parts = ['<g class="nd" data-n="%s" data-step="%s" data-kind="%s">' % (esc(nd['id']), esc(nd['id']), nd['kind'])]
        parts.append(stacked_shape(nd))
        if nd.get('badge_at'):
            bx, by, bw = nd['badge_at']
            parts.append('<rect x="%s" y="%s" width="%s" height="22" rx="11" fill="%s" stroke="%s" stroke-width="1.1"/>'
                         % (f(nd['x'] + bx), f(nd['y'] + by), f(bw), page['badge']['fill'], role['stroke']))
            parts.append(svg_text(nd['x'] + bx + bw / 2, nd['y'] + by + 14.5, nd['number'], FS_BADGE, text['primary'], 700,
                                  'middle', mono=True, extra=' data-number="%s"' % esc(nd['number'])))
        for what, dx, dy, line, anchor in nd['texts']:
            fill = fills[what]
            if what == 'note' and nd['kind'] == 'deterministic':
                fill = text['primary']   # the rules fill is the darkest: the lighter grey would not read on it
            if what in ('name', 'store'):
                parts.append(svg_text(nd['x'] + dx, nd['y'] + dy, line, FS_NAME if what == 'name' else FS_STORE, fill,
                                      600, anchor, cls='nm',
                                      extra=' text-decoration="underline"' if nd.get('link') else ''))
            elif what == 'note':
                parts.append(svg_text(nd['x'] + dx, nd['y'] + dy, line, FS_NOTE, fill, None, anchor))
            else:
                parts.append(svg_text(nd['x'] + dx, nd['y'] + dy, line, FS_RUN if what == 'run' else FS_TAG, fill, 500,
                                      anchor, mono=True, extra=' data-%s=""' % what))
        junction = nd['shape'] == 'junction'
        for i, line in enumerate(nd['under']):
            parts.append(svg_text(nd['cx'] + 8, nd['y'] + nd['h'] + 14 + LH_UNDER * i, line, FS_UNDER,
                                  text['primary'] if junction else text['secondary'], 600 if junction else 500,
                                  cls='nm' if junction else None))
        parts.append('</g>')
        body = ''.join(parts)
        if nd.get('link'):
            body = ('<a href="%s" target="_blank" rel="noopener"><title>%s</title>%s</a>'
                    % (esc(nd['link']), esc(nd.get('tip') or nd['link']), body))
        o.append(body)
    # labels, on a halo, fading with their line
    for lab in model['labels']:
        a, b, c, d = lab['box']
        e = lab['edge']
        inner_svg = '<rect x="%s" y="%s" width="%s" height="%s" rx="3" fill="%s"/>' % (
            f(a), f(b), f(c - a), f(d - b), page['labelHalo'])
        for i, line in enumerate(lab['lines']):
            inner_svg += svg_text((a + c) / 2, b + 2 + 10.5 + LH_LABEL * i, line, FS_LABEL,
                                  text['primary'] if lab['gate'] else text['secondary'], 700 if lab['gate'] else None,
                                  'middle')
        o.append('<g class="e" data-a="%s %s">%s</g>' % (esc(e['from']), esc(e['to']), inner_svg))
    if not embed:
        pn = page['panel']
        o.append('<rect x="%s" y="%s" width="%s" height="%s" rx="6" fill="%s" stroke="%s" stroke-width="1"/>'
                 % (f(MARGIN), f(panel_top), f(width - 2 * MARGIN), f(panel_h), pn['fill'], pn['stroke']))
        o.append(svg_text(MARGIN + 12, panel_top + 20, ui['legend'], 12, text['primary'], 700))
        o.append(svg_text(width - MARGIN - 12, panel_top + 20, 'flow-colours %s' % reg['version'], 10, text['muted'],
                          None, 'end', mono=True))
        base_y = panel_top + 32
        for kind, what, label, ix, iy in placed_items:
            gx2, gy = MARGIN + 12 + ix, base_y + iy
            if kind == 'role':
                o.append(stacked_glyph(what, gx2, gy, reg))
            else:
                st = reg['edges'][what]
                dash = ' stroke-dasharray="%s"' % st['dash'] if st.get('dash') else ''
                o.append('<path d="M%s,%s H%s" stroke="%s" stroke-width="%s"%s marker-end="url(#mk-%s)"/>'
                         % (f(gx2 + 1), f(gy + 9), f(gx2 + 28), st['stroke'], f(st['width']), dash, what))
            o.append(svg_text(gx2 + 38, gy + 13, label, FS_LABEL, text['secondary']))
        hy = base_y + legend_h + 10
        o.append(svg_text(MARGIN + 12, hy + 12, ui['how'], 12, text['primary'], 700))
        for i, line in enumerate(tail_lines):
            o.append(svg_text(MARGIN + 12, hy + 30 + LH_LABEL * i, line, FS_LABEL, text['secondary']))
    described = model['fm'].get('description')
    aria = '%s: %d %s' % (model['title'], len(steps), ui['steps'])
    if isinstance(described, str) and js_trim(described):
        aria += '. ' + js_trim(described)
    head = ('<svg xmlns="http://www.w3.org/2000/svg" class="zflow" width="%s" height="%s" viewBox="0 0 %s %s" '
            'role="group" aria-label="%s" data-flow-colours="%s" data-register="%s" data-layout="stacked">'
            % (f(width), f(height), f(width), f(height), esc(aria), esc(reg['version']), model['register']))
    return head + '\n' + '\n'.join(o) + '\n</svg>\n'


def steps_table(model, reg):
    """The table that goes under a drawing: one row per work step, numbered as the drawing is, with the
    stores it reads and writes taken from the same `~>` lines the drawing draws."""
    lang = model['lang']
    ui = UI[lang]
    block, page, lay = model['block'], model['page'], model['layout']
    by_id = dict((s['id'], s) for s in block['steps'])
    reads, writes = {}, {}
    for e in block['flow']:
        if e['role'] != 'plumbing':
            continue
        a_db, b_db = lay['lane'][e['from']] == 'db', lay['lane'][e['to']] == 'db'
        if a_db and not b_db:
            reads.setdefault(e['to'], []).append(by_id[e['from']]['title'])
        elif b_db and not a_db:
            writes.setdefault(e['from'], []).append(by_id[e['to']]['title'])
    rows = []
    for s in block['steps']:
        if lay['lane'][s['id']] == 'db' or s['kind'] in ('start', 'end'):
            continue
        number, name = split_number(s['title'])
        d = page['steps'].get(s['id'], {})
        run = d.get('run') or ((s['ref'] if s['ref'].startswith('atlas:') else '/' + s['ref']) if s['ref'] else None)
        does = ' · '.join(d.get('note') or [])
        cells = ['<td class="zflow-step">%s%s</td>' % ('<span class="zflow-num">%s</span> ' % esc(number) if number else '', esc(name)),
                 '<td>%s · %s</td>' % (LANE_SHORT[lay['lane'][s['id']]], esc(reg['_role'][s['kind']]['label'][lang])),
                 '<td>%s%s%s</td>' % (esc(does), '<br>' if does and run else '',
                                      ('<code class="zflow-run">%s</code>' % esc(run)) if run else '')]
        for got in (reads.get(s['id']), writes.get(s['id'])):
            cells.append('<td>%s</td>' % esc(' · '.join(got)) if got else '<td class="zflow-none">%s</td>' % esc(ui['none']))
        rows.append('<tr data-step="%s">%s</tr>' % (esc(s['id']), ''.join(cells)))
    head = ''.join('<th>%s</th>' % esc(x) for x in ui['table'])
    return ('<table class="zflow-steps">\n<thead><tr>%s</tr></thead>\n<tbody>\n%s\n</tbody>\n</table>\n'
            % (head, '\n'.join(rows)))


# ----------------------------------------------------------------------------------------------
# The panel (SKB-208). Pressing a card on a page opens what that step is about beside the drawing:
# what goes in, what happens, what comes out, the reader's own part, what it relies on and why.
# Most of it is already in the file: Input · Process · Output in the step cards under the
# frontmatter (process-step-card.md), and every read, write, branch and source in the `flow:` lines.
# `cards:` adds the rest. Atlas never reads the key:
#
#   cards:
#     - "<step id> | does=<one line> | in=… | do=… | do=… | out=… | eg=<a real example>"
#     - "<step id> | you=<what the reader does> | turn=<the tag beside it> | say=<a reply to copy>"
#     - "<step id> | ref=<step id or name>[ => https://…][ :: what it gives] | why=… | more=<label> => https://…"

UI['en'].update({
    'press': 'Press a card to see what goes in, what happens and what comes out.',
    'panel': 'About this card', 'prev': 'Previous', 'next': 'Next', 'close': 'Close',
    'at_step': 'Step', 'at_box': 'Data', 'ipo': 'Input · Process · Output', 'ico': 'Input · What it holds · Output',
    'in': 'Input', 'do': 'Process', 'holds': 'Holds', 'out': 'Output', 'eg': 'Example: ',
    'reads': 'Reads', 'writes': 'Writes', 'from': 'From', 'to': 'Next', 'by': 'Run by',
    'you': 'Your part', 'turn_yes': 'needs a person', 'turn_no': 'nothing to do', 'say': 'You could answer',
    'why_head': 'What it relies on · why', 'why': 'Why it works this way', 'open': 'Open',
    'more': 'Scroll for “%s” ↓', 'more_any': 'Scroll for the rest ↓'})
UI['zh-TW'].update({
    'press': '按一張卡片，看它的輸入、處理和輸出',
    'panel': '這張卡片的說明', 'prev': '上一張', 'next': '下一張', 'close': '關閉',
    'at_step': '步驟', 'at_box': '資料', 'ipo': '輸入 · 處理 · 輸出', 'ico': '輸入 · 內容 · 輸出',
    'in': '輸入', 'do': '處理', 'holds': '內容', 'out': '輸出', 'eg': '例子：',
    'reads': '讀', 'writes': '寫到', 'from': '來自', 'to': '下一步', 'by': '執行',
    'you': '你的角色', 'turn_yes': '要人回覆', 'turn_no': '不用你做', 'say': '可以這樣回',
    'why_head': '參考依據 · 為什麼', 'why': '為什麼這樣做', 'open': '打開',
    'more': '往下捲，看「%s」 ↓', 'more_any': '往下捲，還有 ↓'})

CARD_MANY = ('in', 'do', 'out', 'eg', 'you', 'say', 'why')
CARD_ONE = ('does', 'turn')
STEP_CARD_RE = re.compile('\\*\\*([0-9]+(?:\\.[0-9]+)*) · (.+?)\\*\\*')
STEP_FIELD_RE = re.compile('- (Input|Process|Output|輸入|處理|輸出)(?::|：)[ ]*(.*)\\Z')
STEP_FIELDS = {'Input': 'in', 'Process': 'do', 'Output': 'out', '輸入': 'in', '處理': 'do', '輸出': 'out'}
STORE_LINE_RE = re.compile('- \\*\\*(.+?)\\*\\*[ ]*(?:\\([^)]*\\)|（[^）]*）)[ ]*(?:—|–|-)[ ]*(.+)\\Z')
NOTHING = ('', 'none', 'None', '無', '—')


def plain_md(s):
    """A line of the step cards as the panel shows it: a link keeps its words, bold loses its stars."""
    s = re.sub('\\[([^\\]]+)\\]\\((?:https?://|#)[^)]*\\)', '\\1', s)
    return js_trim(s.replace('**', ''))


def source_name(title):
    """`[RAG] Extraction schema v1` is `Extraction schema` in the store directory."""
    return re.sub(' v[0-9][0-9.]*\\Z', '', re.sub('\\A\\[RAG\\][ ]*', '', title))


def prose_cards(text):
    """The step cards and the store directory a flow carries under its frontmatter."""
    body = text
    m = re.match('---[ \\t]*\\r?\\n.*?\\n---[ \\t]*(?:\\r?\\n|\\Z)', text, re.S)
    if m:
        body = text[m.end():]
    cards, holds, cur = {}, {}, None
    for raw in body.split('\n'):
        line = raw.rstrip()
        head = STEP_CARD_RE.match(line)
        if head:
            cur = {'in': [], 'do': [], 'out': []}
            cards.setdefault(head.group(1), []).append((js_trim(head.group(2)), cur))
            continue
        field = STEP_FIELD_RE.match(line)
        if field and cur is not None:
            value = plain_md(field.group(2))
            if value not in NOTHING:
                cur[STEP_FIELDS[field.group(1)]].append(value)
            continue
        store = STORE_LINE_RE.match(line)
        if store:
            holds.setdefault(js_trim(store.group(1)), plain_md(store.group(2)))
        if line and not line.startswith((' ', '-')):
            cur = None
    return cards, holds


def parse_cards(fm, block, text):
    """What the panel says about each step: the file's own step cards first, then `cards:`, which
    replaces a field it gives. Unknown steps and options are reported and skipped, and a link that is
    not http(s) is refused, as in `page:`."""
    out = {'steps': {}, 'warnings': []}
    ids = set(s['id'] for s in block['steps'])

    def warn(code, detail):
        out['warnings'].append({'code': code, 'field': 'cards', 'detail': detail})

    def blank():
        d = dict((k, []) for k in CARD_MANY)
        d.update({'does': None, 'turn': None, 'ref': [], 'more': []})
        return d

    prose, holds = prose_cards(text)
    for s in block['steps']:
        d = out['steps'][s['id']] = blank()
        number, name = split_number(s['title'])
        found = prose.get(number) or []
        same = [c for n, c in found if n == name]
        got = same[0] if same else (found[0][1] if len(found) == 1 else None)
        if got:
            for k in ('in', 'do', 'out'):
                d[k] = list(got[k])
        elif s['title'] in holds or source_name(s['title']) in holds:
            d['do'] = [holds.get(s['title']) or holds[source_name(s['title'])]]

    def address(sid, value):
        """`<label> => https://…`: the label, and the address or None when it is refused."""
        if ' => ' not in value:
            return value, None
        label, url = [js_trim(x) for x in value.split(' => ', 1)]
        if LINK_RE.match(url):
            return label, url
        warn('card_link_refused', '%s: %s (a link starts with https:// or http://)' % (sid, js_slice(url, 80)))
        return label, None

    given = set()
    for raw in as_array(fm.get('cards')):
        parts = [js_trim(p) for p in raw.split('|')]
        sid = parts[0]
        if sid not in ids:
            warn('card_unknown_step', js_slice(sid, 60))
            continue
        d = out['steps'][sid]
        for opt in parts[1:]:
            eq = opt.find('=')
            k, v = (js_trim(opt[:eq]), js_trim(opt[eq + 1:])) if eq > 0 else (None, '')
            if not v or not (k in CARD_MANY or k in CARD_ONE or k in ('ref', 'more')):
                warn('card_opt_unknown', '%s: %s' % (sid, js_slice(opt, 60)))
            elif k in CARD_ONE:
                d[k] = v
            elif k in CARD_MANY:
                if (sid, k) not in given:
                    d[k] = []
                    given.add((sid, k))
                d[k].append(v)
            elif k == 'ref':
                head, gives = ([js_trim(x) for x in v.split(' :: ', 1)] + [''])[:2]
                name, url = address(sid, head)
                d['ref'].append((name, url, gives))
            else:
                name, url = address(sid, v)
                if url:
                    d['more'].append((name, url))
                elif ' => ' not in v:
                    warn('card_opt_unknown', '%s: more= needs `<label> => https://…`' % sid)
    return out


def bare_steps(model):
    """The work steps whose panel would hold no Input, Process or Output of its own."""
    return [s['id'] for s in model['block']['steps']
            if model['layout']['lane'][s['id']] != 'db' and s['kind'] not in ('start', 'end', 'junction', 'offpage')
            and not any(model['cards']['steps'][s['id']][k] for k in ('in', 'do', 'out'))]


def rich(s):
    """Escaped, with `code` kept as code."""
    return re.sub('`([^`]+)`', '<code>\\1</code>', esc(s))


def cards_html(model, reg, prefix=''):
    """The panel: a bar, then one <article> per step, the steps first and the data boxes after them.
    With no script the articles stand as a plain list under the drawing."""
    ui, lay = UI[model['lang']], model['layout']
    steps, flow = model['block']['steps'], model['block']['flow']
    by_id = dict((s['id'], s) for s in steps)
    lane, at = lay['lane'], (prefix + '-card-') if prefix else 'card-'

    def is_db(i):
        return lane[i] == 'db'

    def link(url, label, aria=None):
        return '<a href="%s" target="_blank" rel="noopener"%s>%s</a>' % (
            esc(url), ' aria-label="%s"' % esc(aria) if aria else '', esc(label))

    def hop(i, label=''):
        number, name = split_number(by_id[i]['title'])
        return '<button type="button" class="zc-hop" data-go="%s">%s%s%s</button>' % (
            esc(i), '<b>%s</b>' % esc(number) if number else '', esc(name), '<small>%s</small>' % esc(label) if label else '')

    def hops(head, items):
        if not items:
            return ''
        return '<div class="zc-hops">%s%s</div>' % ('<span>%s</span>' % esc(head) if head else '',
                                                    ''.join(hop(i, lab) for i, lab in items))

    def texts(lines):
        if len(lines) > 1:
            return '<ul>%s</ul>' % ''.join('<li>%s</li>' % rich(x) for x in lines)
        return '<p>%s</p>' % rich(lines[0]) if lines else ''

    def part(head, body, cls='', tag=''):
        return '<div class="zc-s%s"><h4>%s%s</h4>%s</div>' % (cls, esc(head), tag, body) if body else ''

    def article(s):
        sid, d, pg = s['id'], model['cards']['steps'][s['id']], model['page']['steps'].get(s['id'], {})
        number, name = split_number(s['title'])
        box = is_db(sid)
        ins = [e for e in flow if e['to'] == sid and e['from'] in by_id]
        outs = [e for e in flow if e['from'] == sid and e['to'] in by_id]

        def ends(lines, end, want):
            return [(e[end], e['label'] or '') for e in lines if want(e)]

        def spine(e):
            return e['role'] == 'spine'
        does = d['does'] or ' · '.join(pg.get('note') or [])
        head = ('<header class="zc-h">%s<h3>%s</h3><span class="zc-chip">%s</span>%s</header>'
                % ('<span class="zc-n">%s</span>' % esc(number) if number else '', esc(name),
                   esc(reg['_role'][s['kind']]['label'][model['lang']]), '<p class="zc-does">%s</p>' % rich(does) if does else ''))
        rows = []
        if box:
            rows.append((ui['in'], texts(d['in']) + hops('', ends(ins, 'from', lambda e: True))))
            rows.append((ui['holds'], texts(d['do'])))
            rows.append((ui['out'], texts(d['out']) + hops('', ends(outs, 'to', lambda e: True))))
        else:
            before = ends(ins, 'from', lambda e: spine(e) or not is_db(e['from']))
            rows.append((ui['in'], texts(d['in']) + ('' if d['in'] else hops(ui['from'], before))
                         + hops(ui['reads'], ends(ins, 'from', lambda e: not spine(e) and is_db(e['from'])
                                                  and by_id[e['from']]['kind'] != 'knowledge'))))
            run = pg.get('run') or (('/' + s['ref']) if s['ref'] and not s['ref'].startswith('atlas:') else None)
            rows.append((ui['do'], texts(d['do']) + ('<p class="zc-by"><span>%s</span><code>%s</code></p>'
                                                     % (esc(ui['by']), esc(run)) if run else '')))
            after = ends(outs, 'to', lambda e: spine(e) or not is_db(e['to']))
            if s['kind'] in ('gate', 'junction') or len([1 for i, lab in after if lab]) > 1:
                nxt = '<ul class="zc-routes">%s</ul>' % ''.join(
                    '<li>%s%s</li>' % ('<span>%s</span>' % esc(lab) if lab else '', hop(i)) for i, lab in after) if after else ''
            else:
                nxt = hops(ui['to'], after)
            rows.append((ui['out'], texts(d['out'])
                         + hops(ui['writes'], ends(outs, 'to', lambda e: not spine(e) and is_db(e['to']))) + nxt))
        eg = ''.join('<p class="zc-eg">%s%s</p>' % (esc(ui['eg']), rich(x)) for x in d['eg'])
        if eg:
            k = 1 if box else 2
            rows[k] = (rows[k][0], rows[k][1] + eg)
        ipo = ''.join('<dt>%s</dt><dd>%s</dd>' % (esc(a), b) for a, b in rows if b)
        body = part(ui['ico'] if box else ui['ipo'], '<dl class="zc-ipo">%s</dl>' % ipo if ipo else '')
        # the reader's own part: written, or a person's step, which always says so
        if d['you'] or d['say'] or d['turn'] or s['kind'] == 'hitl':
            yes = s['kind'] == 'hitl' or bool(d['say'])
            mine = texts(d['you'])
            if d['say']:
                mine += '<div class="zc-say"><span>%s</span>%s</div>' % (esc(ui['say']), ''.join('<p>%s</p>' % rich(x) for x in d['say']))
            tag = '<span class="zc-turn">%s</span>' % esc(d['turn'] or ui['turn_yes' if yes else 'turn_no'])
            body += part(ui['you'], mine or ' ', ' zc-yes' if yes else '', tag)
        # what it relies on: every knowledge source its lines name, then what `cards:` adds
        named = dict((r[0], r) for r in d['ref'])
        refs = []
        for e in ins:
            i = e['from']
            if not box and by_id[i]['kind'] == 'knowledge' and i not in named:
                refs.append((i, None, e['label'] or ''))
        refs += d['ref']
        lis = []
        for name_, url, gives in refs:
            if name_ in by_id:
                far = url or (model['page']['steps'].get(name_) or {}).get('link')
                top = hop(name_) + (link(far, ui['open'], '%s %s' % (ui['open'], split_number(by_id[name_]['title'])[1])) if far else '')
            else:
                top = link(url, name_) if url else '<b>%s</b>' % esc(name_)
            lis.append('<li><div>%s</div>%s</li>' % (top, '<p>%s</p>' % rich(gives) if gives else ''))
        rely = '<ul class="zc-refs">%s</ul>' % ''.join(lis) if lis else ''
        far = list(d['more'])
        if pg.get('link') and pg['link'] not in [u for n, u in far]:
            far.insert(0, (pg.get('tip') or '%s %s' % (ui['open'], name), pg['link']))
        if far:
            rely += '<p class="zc-src">%s</p>' % ' '.join(link(u, n) for n, u in far)
        if d['why']:
            rely += '<div class="zc-why"><span>%s</span>%s</div>' % (esc(ui['why']), texts(d['why']))
        body += part(ui['why_head'], rely)
        return ('<article class="zc-card" id="%s%s" data-card="%s" data-line="%s">%s%s</article>'
                % (esc(at), esc(sid), esc(sid), 'box' if box else 'step', head, body))

    order = [s for s in steps if not is_db(s['id'])] + [s for s in steps if is_db(s['id'])]
    return ('<div class="zc-side"><div class="zc-panel" role="region" aria-label="%s" aria-live="polite">\n'
            '<div class="zc-bar" data-step="%s" data-box="%s" data-more="%s" data-rest="%s"><p class="zc-at"></p>'
            '<button type="button" class="zc-btn zc-back">%s</button><button type="button" class="zc-btn zc-next">%s</button>'
            '<button type="button" class="zc-btn zc-drop">%s</button></div>\n%s\n'
            '<button type="button" class="zc-more" tabindex="-1" hidden></button></div></div>\n'
            % (esc(ui['panel']), esc(ui['at_step']), esc(ui['at_box']), esc(ui['more']), esc(ui['more_any']),
               esc(ui['prev']), esc(ui['next']), esc(ui['close']), '\n'.join(article(s) for s in order)))


# Colour-free, as the rest of the fragment. The panel has to be opaque, so its ground is the page's
# `--zflow-surface`, or the browser's own Canvas; `--zflow-accent` colours two rules if the page sets it.
CARDS_CSS = '''<style>
.zflow-fig{--zc-ground:var(--zflow-surface,Canvas);--zc-mark:var(--zflow-accent,currentColor);--zc-line:color-mix(in srgb,currentColor 18%,transparent);--zc-edge:color-mix(in srgb,currentColor 32%,transparent);--zc-tint:color-mix(in srgb,var(--zc-mark) 9%,transparent)}
.zc-js .zflow .nd{cursor:pointer}
.zc-js .zflow .nm{text-decoration:none}
.zflow .nd:focus{outline:none}
.zflow .nd:focus-visible>:first-child{stroke-width:3}
.zflow .zc-ring{fill:none;stroke:currentColor;stroke-width:4.5;stroke-dasharray:none;stroke-linejoin:round;vector-effect:non-scaling-stroke;pointer-events:none}
.zflow .e.zc-on{stroke-width:2.6}
svg.zflow.zc-calm .e,svg.zflow.zc-calm .nd{opacity:1!important}
@media (hover:none){.zc-js svg.zflow .e,.zc-js svg.zflow .nd{opacity:1!important}}
.zc-panel{box-sizing:border-box;max-width:760px;margin:14px auto 0;border:1.5px solid var(--zc-edge);border-radius:14px;background:var(--zc-ground);text-align:left}
.zc-panel *{box-sizing:border-box}
.zc-panel :is(p,ul,dl,dd,h3,h4){margin:0}
.zc-panel :is(h3,h4,dt,b){font-weight:600}
.zc-panel button{font:inherit;color:inherit;cursor:pointer}
.zc-panel :is(button,a):focus-visible{outline:2px solid currentColor;outline-offset:2px}
.zc-panel code{font-size:.9em;overflow-wrap:anywhere}
.zc-js .zc-panel{max-width:none;margin:0;position:sticky;z-index:4;overflow-y:auto;overscroll-behavior:contain}
.zc-bar,.zc-more{display:none}
.zc-js .zc-more:not([hidden]){position:sticky;bottom:0;z-index:2;display:block;width:100%;height:52px;margin-top:-52px;padding:22px 18px 0;text-align:left;font-size:13.5px;line-height:1.5;background:linear-gradient(transparent,var(--zc-ground) 40%);border:0}
.zc-js .zc-bar{position:sticky;top:0;z-index:2;display:flex;align-items:center;gap:6px;padding:8px 12px 8px 18px;background:var(--zc-ground);border-bottom:1px solid var(--zc-line);line-height:1.5}
.zc-panel .zc-at{margin-right:auto;font-size:13.5px;opacity:.78;font-variant-numeric:tabular-nums;white-space:nowrap}
.zc-panel .zc-btn{min-height:40px;padding:5px 13px;font-size:13.5px;font-weight:500;background:transparent;border:1px solid var(--zc-edge);border-radius:999px;white-space:nowrap}
.zc-panel .zc-btn:hover:not(:disabled),.zc-panel .zc-hop:hover{border-color:var(--zc-mark)}
.zc-panel .zc-btn:disabled{opacity:.45;cursor:default}
.zc-card{padding:15px 18px 22px;display:flex;flex-direction:column;gap:12px;font-size:14.5px;line-height:1.65}
.zc-js .zc-card:not(.on){display:none}
.zflow-fig:not(.zc-js) .zc-card+.zc-card{border-top:1px solid var(--zc-line)}
.zc-h{display:flex;align-items:center;flex-wrap:wrap;gap:5px 9px}
.zc-panel .zc-h h3{font-size:20px;line-height:1.35}
.zc-n{display:inline-grid;place-items:center;min-width:27px;height:27px;border-radius:14px;padding:0 7px;background:var(--zc-tint);font-size:13.5px;font-weight:600;font-variant-numeric:tabular-nums}
.zc-chip,.zc-turn{font-size:12px;font-weight:500;line-height:1.6;border:1px solid var(--zc-edge);border-radius:999px;padding:0 9px}
.zc-panel .zc-does{flex-basis:100%;font-size:15.5px;line-height:1.6}
.zc-s{border-top:1px solid var(--zc-line);padding-top:12px;display:flex;flex-direction:column;gap:7px;min-width:0}
.zc-panel .zc-s h4{display:flex;align-items:center;gap:9px;font-size:14.5px;line-height:1.5}
.zc-ipo{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:7px 13px;align-items:baseline}
.zc-panel .zc-ipo dt,.zc-eg,.zc-hops>span,.zc-by span,.zc-why span,.zc-say span{font-weight:400;opacity:.78}
.zc-ipo dd{min-width:0;display:flex;flex-direction:column;gap:6px;overflow-wrap:anywhere}
.zc-panel .zc-s ul{padding-left:1.1em;display:flex;flex-direction:column;gap:2px}
.zc-panel .zc-eg,.zc-by,.zc-hops>span,.zc-why span,.zc-say span{font-size:13.5px;line-height:1.6}
.zc-by span{margin-right:7px}
.zc-panel .zc-s .zc-routes{list-style:none;padding:0;gap:5px}
.zc-routes li,.zc-hops{display:flex;flex-wrap:wrap;align-items:center;gap:5px 8px}
.zc-panel .zc-hop{min-height:40px;text-align:left;font-size:13.5px;line-height:1.5;background:transparent;border:1px solid var(--zc-edge);border-radius:16px;padding:3px 12px}
.zc-hop b{font-size:12.5px;font-variant-numeric:tabular-nums;margin-right:5px}
.zc-hop small{font-size:12.5px;opacity:.78;margin-left:7px}
.zc-yes{border-top:0;border-radius:10px;background:var(--zc-tint);padding:11px 14px 13px}
.zc-say{display:flex;flex-direction:column;align-items:flex-start;gap:6px}
.zc-say p{background:var(--zc-ground);border:1px solid var(--zc-edge);border-radius:13px 13px 13px 3px;padding:5px 12px}
.zc-panel .zc-s .zc-refs{list-style:none;padding:0;gap:8px}
.zc-refs div{display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;margin-bottom:2px}
.zc-refs b{overflow-wrap:anywhere}
.zc-src{display:flex;flex-wrap:wrap;gap:2px 14px}
.zc-why{border-left:3px solid var(--zc-mark);padding-left:12px}
@media (min-width:880px){
.zflow-fig.zc-js{--W:clamp(380px,35vw,480px);--all:calc(var(--zflow-w) + 2px + var(--k,0)*(var(--W) + 14px));width:min(var(--all),calc(100vw - 32px));margin-left:calc(50% - min(calc(var(--all)/2),calc(50vw - 16px)))}
.zflow-fig.zc-js:not(.can-fit) .zflow-bar{display:flex;visibility:hidden}
.zc-js .zc-row{display:flex}
.zc-js .zc-row.zc-open{min-height:min(640px,calc(100vh - 76px))}
.zc-js .zflow-scroll{flex:1 1 0;min-width:0;align-self:flex-start}
.zc-js .zc-side{flex:none;width:calc(var(--k,0)*var(--W));margin-left:calc(var(--k,0)*14px)}
.zc-js .zc-side.zc-move{overflow-x:clip}
.zc-js .zc-panel{top:12px;width:var(--W);box-shadow:0 8px 26px color-mix(in srgb,currentColor 14%,transparent)}
}
@media (max-width:879px){
.zc-js .zc-side:not([hidden]){display:contents}
.zc-js .zc-panel{bottom:max(10px,env(safe-area-inset-bottom,0px));height:52vh;margin-top:14px;box-shadow:0 -10px 30px color-mix(in srgb,currentColor 17%,transparent)}
}
@media (hover:hover){.zc-panel .zc-btn{min-height:34px}.zc-panel .zc-hop{min-height:30px}}
@media (max-width:520px){.zc-js .zc-bar{padding:8px 10px 8px 14px}.zc-card{padding:13px 14px 20px}.zc-panel .zc-btn{padding:5px 12px}}
</style>'''
CARDS_JS = '''<script>
(function(){document.querySelectorAll('.zflow-fig:not([data-cards])').forEach(function(fig){
  var row=fig.querySelector('.zc-row');if(!row)return;fig.setAttribute('data-cards','');
  function one(q){return fig.querySelector(q);}
  var svg=one('svg.zflow'),box=one('.zflow-scroll'),side=one('.zc-side'),panel=one('.zc-panel'),bar=one('.zc-bar'),more=one('.zc-more'),at=one('.zc-at'),back=one('.zc-back'),next=one('.zc-next');
  var sheet=matchMedia('(max-width:879px)'),still=matchMedia('(prefers-reduced-motion:reduce)');
  var text={},cards={},lines={step:[],box:[]},cur,ring=null,below=null,open=false,hit={t:-999},K=0,job=0,ride=0,head;
  fig.querySelectorAll('.zc-card').forEach(function(a){text[a.dataset.card]=a;lines[a.dataset.line].push(a.dataset.card);});
  cur=lines.step[0]||lines.box[0];fig.classList.add('zc-js');side.hidden=true;
  // A card with a source was a link that left the page. Pressing it opens the panel, and the link is in there.
  svg.querySelectorAll('a').forEach(function(a){a.replaceWith(a.querySelector('.nd'));});
  svg.querySelectorAll('.nd').forEach(function(g){
    var id=g.dataset.n;cards[id]=g;
    g.setAttribute('role','button');g.setAttribute('tabindex',id===cur?'0':'-1');g.setAttribute('aria-expanded','false');
    g.setAttribute('aria-label',Array.prototype.map.call(text[id].querySelector('.zc-h').children,function(x){return x.textContent;}).join(' '));
  });
  function line(id){return lines[text[id].dataset.line];}
  // the page's own bar, when one stays at the top of the window
  head=Array.prototype.filter.call(document.querySelectorAll('nav,header'),function(e){return !fig.contains(e)&&/sticky|fixed/.test(getComputedStyle(e).position)&&parseFloat(getComputedStyle(e).top)<8;})[0];
  function under(){return Math.max(0,head?head.getBoundingClientRect().bottom:0)+12;}
  function room(k){K=k;fig.style.setProperty('--k',k);}
  function fit(){   // at the right, never taller than the part of the drawing on the screen
    if(!open||sheet.matches){panel.style.top=panel.style.maxHeight='';rest();return;}
    var r=row.getBoundingClientRect(),t=under();
    panel.style.top=t+'px';panel.style.maxHeight=Math.max(280,Math.min(innerHeight-12,r.bottom)-Math.max(t,r.top))+'px';rest();
  }
  function rest(){   // a Mac hides the scrollbar: name the part still below
    var low=panel.getBoundingClientRect().bottom-34;below=null;
    more.hidden=!open||panel.scrollHeight-panel.scrollTop-panel.clientHeight<22;if(more.hidden)return;
    text[cur].querySelectorAll('h4').forEach(function(h){if(!below&&h.getBoundingClientRect().bottom>low)below=h;});
    more.textContent=below?bar.dataset.more.replace('%s',below.firstChild.textContent):bar.dataset.rest;
  }
  function place(g,middle){   // where the drawing and the page end up, measured as if the panel were open already
    var k=K,x0=box.scrollLeft,d;room(1);
    var b=g.firstElementChild.getBoundingClientRect(),o=box.getBoundingClientRect(),r=row.getBoundingClientRect(),view=box.clientWidth;
    var t=under(),low=innerHeight-(sheet.matches?panel.offsetHeight+26:12),left=box.scrollLeft+b.left-o.left,right=left+b.width,x=x0,dy=0;
    if(left<x0+16||right>x0+view-16)x=middle?left-(view-b.width)/2:left<x0+16?left-28:right+28-view;
    x=Math.max(0,Math.min(box.scrollWidth-view,x));
    if(b.top<t||b.bottom>low)dy=b.top-Math.max(t,(t+low-b.height)/2);
    if(!sheet.matches){
      var need=Math.min(panel.scrollHeight+3,low-t),up=r.top-dy,end=r.bottom-dy;
      if(up>t&&(d=Math.min(need-low+up,up-t,b.top-dy-t))>0)dy+=d;
      else if(end<low&&(d=Math.min(need-end+t,low-end,low-b.bottom+dy))>0)dy-=d;
    }
    room(k);box.scrollLeft=x0;return [x,scrollY+dy];
  }
  function move(x,y,k,done){   // the drawing makes room and brings the card along in one movement
    var me=++ride,mine=++job,k0=K,x0=box.scrollLeft,y0=scrollY,t0=performance.now(),quick=still.matches||(x===x0&&Math.abs(y-y0)<1&&k===k0);
    side.classList.add('zc-move');
    (function step(t){
      if(mine!==job)return;
      var p=quick?1:Math.min(1,Math.max(0,t-t0)/300),e=1-Math.pow(1-p,3);
      room(k0+(k-k0)*e);
      if(me===ride){box.scrollLeft=x0+(x-x0)*e;if(y!==y0)scrollTo({left:scrollX,top:y0+(y-y0)*e,behavior:'instant'});}
      fit();
      if(p<1)requestAnimationFrame(step);else{side.classList.remove('zc-move');if(done)done();}
    })(t0);
  }
  ['wheel','touchstart'].forEach(function(n){addEventListener(n,function(){ride++;},{passive:true});});   // the reader's own scrolling wins
  function unmark(){
    if(ring)ring.remove();ring=null;cards[cur].removeAttribute('aria-current');cards[cur].setAttribute('aria-expanded','false');text[cur].classList.remove('on');
    svg.querySelectorAll('.zc-on').forEach(function(e){e.classList.remove('zc-on');});
  }
  function pick(id,middle){
    var g=cards[id];if(!g)return;
    unmark();cards[cur].setAttribute('tabindex','-1');cur=id;
    g.setAttribute('tabindex','0');g.setAttribute('aria-current','true');g.setAttribute('aria-expanded','true');text[id].classList.add('on');
    ring=g.firstElementChild.cloneNode(false);ring.removeAttribute('style');ring.setAttribute('class','zc-ring');svg.appendChild(ring);
    svg.querySelectorAll('.e').forEach(function(e){if(e.dataset.a.split(' ').indexOf(id)>=0)e.classList.add('zc-on');});
    svg.classList.add('zc-calm');
    var L=line(id),i=L.indexOf(id);
    at.textContent=bar.dataset[text[id].dataset.line]+' '+(i+1)+' / '+L.length;back.disabled=i===0;next.disabled=i===L.length-1;
    open=true;side.hidden=false;row.classList.add('zc-open');panel.scrollTop=0;
    var to=place(g,middle);move(to[0],to[1],1);
  }
  function drop(){
    if(!open)return;
    var end=function(){open=false;side.hidden=true;row.classList.remove('zc-open');fit();};
    unmark();text[cur].classList.add('on');
    if(sheet.matches){job++;room(0);end();}else move(box.scrollLeft,scrollY,0,end);
    cards[cur].focus({preventScroll:true});
  }
  function press(id){if(open&&id===cur)drop();else pick(id);}
  function turn(d){var L=line(cur),id=L[L.indexOf(cur)+d];if(id)pick(id,true);return id;}
  row.addEventListener('click',function(e){   // the second half of a double click on a card doesn't count
    var g=e.target.closest('.nd'),again=e.detail&&e.timeStamp-hit.t<500&&Math.abs(e.clientX-hit.x)+Math.abs(e.clientY-hit.y)<12;
    if(!g&&!again)return;
    hit=again?{t:-999}:{t:e.timeStamp,x:e.clientX,y:e.clientY};
    e.preventDefault();e.stopPropagation();if(!again)press(g.dataset.n);
    cards[cur].focus({preventScroll:true});
  },true);
  svg.addEventListener('keydown',function(e){
    var g=e.target.closest('.nd'),d={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[e.key];if(!g)return;
    if(e.key==='Enter'||e.key===' '){e.preventDefault();if(!e.repeat)press(g.dataset.n);}
    else if(d){e.preventDefault();if(turn(d))cards[cur].focus({preventScroll:true});}
  });
  panel.addEventListener('click',function(e){var b=e.target.closest('[data-go]');if(b)pick(b.dataset.go,true);});
  document.addEventListener('keydown',function(e){if(e.key==='Escape')drop();});
  document.addEventListener('mousemove',function(e){if(e.movementX||e.movementY)svg.classList.remove('zc-calm');},{passive:true});
  more.addEventListener('click',function(){
    var y=below?below.getBoundingClientRect().top-bar.getBoundingClientRect().bottom-12:panel.clientHeight*.7;
    panel.scrollBy({top:y,behavior:still.matches?'auto':'smooth'});
  });
  panel.addEventListener('scroll',rest,{passive:true});
  back.addEventListener('click',function(){turn(-1);});next.addEventListener('click',function(){turn(1);});
  one('.zc-drop').addEventListener('click',drop);
  addEventListener('scroll',fit,{passive:true});addEventListener('resize',fit);
  function fromHash(){var a=location.hash.length>1&&document.getElementById(location.hash.slice(1));if(a&&a.dataset&&text[a.dataset.card]===a)pick(a.dataset.card,true);}
  fromHash();addEventListener('hashchange',fromHash);addEventListener('load',fromHash);
});})();
</script>'''


EMBED_CSS = '''<style>
.zflow-fig{margin:0 0 0 calc(50% - min(calc(var(--zflow-w) / 2 + 1px),calc(50vw - 16px)));width:min(calc(var(--zflow-w) + 2px),calc(100vw - 32px));display:flex;flex-direction:column;gap:10px}
.zflow-legend{display:flex;flex-wrap:wrap;gap:6px 16px;align-items:center;font-size:13px;line-height:1.5}
.zflow-legend span{display:inline-flex;align-items:center;gap:7px}
.zflow-legend svg{flex:none;overflow:visible}
.zflow-tip,.zflow-hint{opacity:.72}
.zflow-bar{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px}
.zflow-hint{margin:0;font-size:12px}
.zflow-fit{font:inherit;font-size:13px;font-weight:500;cursor:pointer;color:inherit;background:transparent;border:1px solid;border-color:color-mix(in srgb,currentColor 32%,transparent);border-radius:999px;padding:5px 14px}
.zflow-fit:hover{border-color:currentColor}
.zflow-scroll{overflow-x:auto;border:1px solid;border-color:color-mix(in srgb,currentColor 24%,transparent);border-radius:14px}
.zflow-scroll svg{display:block;width:var(--zflow-w);max-width:none;height:auto}
.zflow-fig.is-fit .zflow-scroll svg{width:100%}
.zflow-fig.is-fit .zflow-hint{visibility:hidden}
.zflow-fig:not(.can-fit) .zflow-bar{display:none}
@media (hover:none){.zflow-tip{display:none}}
</style>'''
EMBED_JS = '''<script>
(function(){document.querySelectorAll('.zflow-fig:not([data-ready])').forEach(function(fig){
fig.setAttribute('data-ready','');var box=fig.querySelector('.zflow-scroll'),btn=fig.querySelector('.zflow-fit');
function fits(){if(!fig.classList.contains('is-fit'))fig.classList.toggle('can-fit',box.scrollWidth>box.clientWidth+1);}
btn.addEventListener('click',function(){var on=fig.classList.toggle('is-fit');btn.setAttribute('aria-pressed',on?'true':'false');
btn.textContent=on?btn.getAttribute('data-actual'):btn.getAttribute('data-fit');});
fits();window.addEventListener('resize',fits);if(window.ResizeObserver)new ResizeObserver(fits).observe(box);});})();
</script>'''


def embed_html(model, reg, svg, cards=True, prefix=''):
    """The drawing as one HTML fragment for a page: a legend that stays readable at any zoom, a
    fit-to-width button, the SVG inline in a box that scrolls sideways, and beside it the panel a
    pressed card opens (SKB-208; `cards=False` leaves it out). The fragment writes no colour of its
    own: its text and borders take the host page's."""
    lang, ui = model['lang'], UI[model['lang']]
    nodes = model['nodes']
    roles, edge_roles = legend_items(model, reg)
    spans = []
    for role in roles:
        spans.append('<span><svg viewBox="0 0 30 18" width="30" height="18" aria-hidden="true">%s</svg>%s</span>'
                     % (stacked_glyph(role, 0, 0, reg), esc(role['label'][lang])))
    for er in edge_roles:
        st = reg['edges'][er]
        dash = ' stroke-dasharray="%s"' % st['dash'] if st.get('dash') else ''
        spans.append('<span><svg viewBox="0 0 30 18" width="30" height="18" aria-hidden="true">'
                     '<path d="M1,9 H22" stroke="%s" stroke-width="%s"%s/><path d="M21,5 L29,9 L21,13 Z" fill="%s"/></svg>%s</span>'
                     % (st['stroke'], f(st['width']), dash, st['stroke'], esc(st['label'][lang])))
    if cards:
        spans.append('<span class="zflow-press">%s</span>' % esc(ui['press']))
    tips = [ui['hover']]
    if any(t[0] == 'tag' for nd in nodes.values() for t in nd['texts']):
        tips.append(ui['listed'] if listed_lines(model) else ui['tags'])
    if any(nd.get('link') for nd in nodes.values()) and not cards:
        tips.append(ui['linked'])
    spans.extend('<span class="zflow-tip">%s</span>' % esc(t) for t in tips)
    width = re.search('<svg [^>]*width="([0-9.]+)"', svg).group(1)
    return ('<figure class="zflow-fig" style="--zflow-w:%spx" data-flow-colours="%s">\n'
            '<div class="zflow-legend" aria-label="%s">\n%s\n</div>\n'
            '<div class="zflow-bar"><p class="zflow-hint">%s</p>'
            '<button type="button" class="zflow-fit" aria-pressed="false" data-fit="%s" data-actual="%s">%s</button></div>\n'
            '%s<div class="zflow-scroll" tabindex="0" role="region" aria-label="%s">\n%s</div>\n%s'
            '</figure>\n%s\n%s\n'
            % (width, esc(reg['version']), esc(ui['legend']), '\n'.join(spans), esc(ui['scroll']), esc(ui['fit']),
               esc(ui['actual']), esc(ui['fit']), '<div class="zc-row">\n' if cards else '', esc(model['title']), svg,
               cards_html(model, reg, prefix) + '</div>\n' if cards else '',
               EMBED_CSS + ('\n' + CARDS_CSS if cards else ''), EMBED_JS + ('\n' + CARDS_JS if cards else '')))


# ----------------------------------------------------------------------------------------------
# Lint.

RULES = {
    'parse': ('hard', 'fix the line so Atlas reads it: a step is "<id> | <kind> | <title>", a flow line "a -> b" '
                      'or "a ~> b" between two steps the file declares'),
    'V4': ('hard', 'write the decision down: `<hitl step> ~> <decision log>`, with the log as a store step '
                   '(`Decision log (new)` when it does not exist yet)'),
    'V5': ('soft', 'add a gate downstream that checks confidence or validity, a hitl step that reviews the output, '
                   'or an error or retry line: a labelled branch out of the AI step beside its main line, or a line '
                   'back to an earlier step'),
    'V6': ('hard', 'label it: `big -> review | Yes`, or the outcome\'s name'),
    'V9': ('soft', 'one start that only leads out, and an end (or more than one) that only takes lines in'),
    'V12': ('soft', 'shorten it: a title is its number and at most four words, a label a word or two; '
                    'the detail goes on the step card'),
    'overlap': ('hard', 'shorten the title or the label; where the steps crowd, start a new phase with a '
                        '`## <phase>` line (each phase stacks in columns of its own, in the file\'s order)'),
}
RULE_ORDER = ('parse', 'V4', 'V5', 'V6', 'V9', 'V12', 'overlap')


def lint_model(model):
    """(violations, warnings, notes). Every violation is a rule lint checks, and every one fails lint
    (validation.md). Warnings are page-only kinds: drawn here, dropped by Atlas. Notes are parser
    warnings that drop nothing (an unknown option, an unknown executed_by)."""
    block = model['block']
    steps, flow = block['steps'], block['flow']
    by_id = dict((s['id'], s) for s in steps)
    found, warnings, notes = [], [], []

    def hit(rule, ids, message, fix=None):
        found.append({'rule': rule, 'severity': RULES[rule][0], 'steps': ids, 'message': message,
                      'fix': fix or RULES[rule][1]})

    for w in model['fm_warnings']:
        if w['code'] == 'no_frontmatter':
            hit('parse', [], 'the file does not open with a --- line, so Atlas reads no frontmatter and no steps',
                'start the file at the flow text\'s --- line: drop anything above it, such as the header '
                'get_artifact_body puts over the fenced body')
        elif w['code'] == 'unterminated_frontmatter':
            hit('parse', [], 'the frontmatter never closes, so Atlas reads no steps',
                'close it with a --- line after the last flow: line')
        elif w['field'] in ('steps', 'flow'):
            hit('parse', [], '%s in %s: %s' % (w['code'], w['field'], w['detail']))
        else:
            notes.append({'code': w['code'], 'field': w['field'], 'message': w['detail']})
    for w in block['warnings']:
        if w['code'] == 'gate_branch_unlabeled':
            continue  # V6 names it
        if w['code'] in OMISSION_CODES:
            hit('parse', [], '%s: %s' % (w['code'], w['detail']))
        else:
            notes.append({'code': w['code'], 'field': w['field'], 'message': w['detail']})
    for w in model['page']['warnings'] + model['cards']['warnings']:
        notes.append({'code': w['code'], 'field': w['field'], 'message': w['detail']})
    # col= is parsed, as Atlas parses it, and moves nothing: Atlas's canvas and the page both place a
    # step by the stacked rule (ATL-147, D-190)
    for s in steps:
        if s['col'] is not None:
            notes.append({'code': 'col_ignored', 'field': 'steps',
                          'message': '%s: col=%d moves nothing: Atlas and the page place every step by the stacked '
                                     'rule, each phase in columns of its own, in the file\'s order' % (s['id'], s['col'])})
    page_drawing = model['layout'].get('kind') == 'stacked'
    if page_drawing:
        bare = bare_steps(model)
        if bare:
            notes.append({'code': 'card_bare', 'field': 'cards',
                          'message': 'no Input · Process · Output to show when these are pressed: %s. Write their step '
                                     'cards below the frontmatter, or a `cards:` line' % ', '.join(bare)})
    if not steps and not any(h['rule'] == 'parse' for h in found):
        hit('parse', [], 'the file declares no steps')
    # a title or a phase name Atlas cuts: the parser keeps the first 60 or 40 characters, as Atlas's
    # does, and says nothing. A phase with no steps is dropped, not cut.
    phase_names = set(p['name'] for p in block['phases'])
    for c in model['cuts']:
        if c['what'] == 'step':
            hit('parse', [c['id']], 'the title has %d characters and Atlas keeps the first %d, "%s"'
                % (c['length'], MAX_TITLE, c['kept']),
                'shorten the title to %d characters or fewer; the detail goes on the step card' % MAX_TITLE)
        elif c['kept'] in phase_names:
            hit('parse', [], 'a phase name has %d characters and Atlas keeps the first %d, "%s"'
                % (c['length'], MAX_PHASE_NAME, c['kept']),
                'shorten the phase name to %d characters or fewer' % MAX_PHASE_NAME)
    for s in steps:
        if s['kind'] in PAGE_ONLY_KINDS:
            warnings.append({'code': 'page_only_kind', 'steps': [s['id']],
                             'message': 'kind %s is page-only: the kit draws it, Atlas has no kind for it and would '
                                        'drop the step, so this flow stays a page drawing' % s['kind']})
    spine_out, spine_in, plumb_out = {}, {}, {}
    for e in flow:
        if e['role'] == 'spine':
            spine_out.setdefault(e['from'], []).append(e)
            spine_in.setdefault(e['to'], []).append(e)
        else:
            plumb_out.setdefault(e['from'], []).append(e)
    back = model['layout']['back']
    # V4: a hitl step with no ~> line to a store or artifact
    for s in steps:
        if s['kind'] == 'hitl':
            if not any(by_id[e['to']]['kind'] in ('store', 'artifact') for e in plumb_out.get(s['id'], [])):
                hit('V4', [s['id']], 'a human step with no ~> line to a store or artifact, so its decision leaves '
                                     'no record')
    # V5: an llm step with no gate, hitl step or error path after it. Its own error path is a line
    # back to an earlier step (a retry), or a labelled branch beside its main line, the line out with
    # no label. A label on its only line out names the next step, and a step whose every line out is
    # labelled sorts its result: neither is an error path. Otherwise every path out must pass a gate
    # or a hitl step before it reaches an output, an end or another flow.
    for s in steps:
        if s['kind'] != 'llm':
            continue
        outs = spine_out.get(s['id'], [])
        main_line = any(not e['label'] for e in outs)
        if any(any(e is b for b in back) for e in outs) or (main_line and any(e['label'] for e in outs)):
            continue
        seen, queue, checked, unchecked = set([s['id']]), [e['to'] for e in outs], False, []
        while queue:
            n = queue.pop(0)
            if n in seen:
                continue
            seen.add(n)
            kind = by_id[n]['kind']
            if kind in ('gate', 'hitl'):
                checked = True  # this path is checked: don't walk past it
            elif kind in ('output', 'end', 'offpage'):
                unchecked.append(n)
            else:
                queue.extend(e['to'] for e in spine_out.get(n, []))
        if not checked:
            hit('V5', [s['id']], 'an AI step whose result no gate or person checks, and with no error or retry line')
        elif unchecked:
            hit('V5', [s['id']], 'an AI step whose result reaches %s with no gate or person checking it on the way, '
                                 'and with no error or retry line' % ', '.join(unchecked))
    # V6: a -> line out of a gate with no label
    for e in flow:
        if e['role'] == 'spine' and by_id[e['from']]['kind'] == 'gate' and not e['label']:
            hit('V6', [e['from']], 'the branch %s -> %s has no label' % (e['from'], e['to']))
    # V9: a start with a -> line into it, or an end with a -> line out of it
    for s in steps:
        if s['kind'] == 'start' and spine_in.get(s['id']):
            hit('V9', [s['id']], 'the start has a -> line into it (from %s)'
                % ', '.join(e['from'] for e in spine_in[s['id']]))
        if s['kind'] == 'end' and spine_out.get(s['id']):
            hit('V9', [s['id']], 'the end has a -> line out of it (to %s)'
                % ', '.join(e['to'] for e in spine_out[s['id']]))
    # V12: a label over its length
    for sid, what, detail in model['long_labels']:
        if what == 'step':
            hit('V12', [sid], 'the title takes %s in its box, more than %d' % (detail, MAX_NODE_LINES))
        elif what == 'line':
            hit('V12', [sid], 'the line label "%s" takes more than %d lines' % (detail, MAX_LABEL_LINES))
        elif what == 'note':
            hit('V12', [sid], 'the note takes %s on its card, more than %d' % (detail, MAX_NOTE_LINES),
                'shorten the note in `page:` to a few words; the detail goes on the step card')
        elif what == 'gist':
            hit('V12', [], 'the line under the phase "%s" takes more than two lines' % detail,
                'shorten the phase\'s line in `page:`')
        else:
            hit('V12', [sid], 'the phase name "%s" is wider than its phase\'s columns' % detail)
    # V14 is a written rule since D-190 (validation.md): both drawings stack a column, so nothing here
    # counts its steps.
    # two boxes or labels that overlap (and a line no route keeps off the boxes)
    for ov in model['overlaps']:
        hit('overlap', ov['steps'], ov['detail'],
            'shorten the title, the note or the label, or start a new column at a step with `<id> | break` '
            'in `page:`' if page_drawing else None)
    found.sort(key=lambda h: RULE_ORDER.index(h['rule']))
    return found, warnings, notes


def lint_report(path, model):
    found, warnings, notes = lint_model(model)
    hard = [h for h in found if h['severity'] == 'hard']
    soft = [h for h in found if h['severity'] == 'soft']
    # where each step landed, so an overlap can be traced to the step that moved: its column, and its
    # band, column and slot (ATL-147)
    lay = model['layout']
    labels = band_labels(lay['bands'])
    columns = dict((s['id'], lay['col'][s['id']]) for s in model['block']['steps'])
    cells = dict((s['id'], {'band': labels[lay['band'][s['id']]], 'col': lay['col'][s['id']], 'slot': lay['slot'][s['id']]})
                 for s in model['block']['steps'])
    return {'file': path, 'title': model['title'], 'steps': len(model['block']['steps']),
            'lines': len(model['block']['flow']),
            # the drawing it measured: Atlas's canvas or the page, the detail (audit) or the overview (clean)
            'layout': model['layout'].get('kind', 'canvas'), 'register': model['register'],
            'violations': found, 'warnings': warnings, 'notes': notes,
            'columns': columns, 'cells': cells,
            'summary': {'hard': len(hard), 'soft': len(soft), 'warnings': len(warnings), 'notes': len(notes)},
            'exit': 1 if found else 0}


def lint_text(report, model):
    """validation.md's report: rule · step ids (titles) · what is wrong · fix."""
    titles = dict((s['id'], s['title']) for s in model['block']['steps'])

    def who(ids):
        if not ids:
            return 'the flow'
        out = ', '.join('%s (%s)' % (i, titles.get(i, '')) for i in ids[:5])
        return out + (', …' if len(ids) > 5 else '')

    def full_stop(s):
        return s if s.endswith('.') else s + '.'

    def line(h):
        return '- %s — %s: %s Fix: %s' % (h['rule'], who(h['steps']), full_stop(h['message']), full_stop(h['fix']))

    out = ['Lint of %s · %s' % (report['file'], report['title'])]
    hard = [h for h in report['violations'] if h['severity'] == 'hard']
    soft = [h for h in report['violations'] if h['severity'] == 'soft']
    if hard:
        out.append('Hard rule violations (ship-blockers):')
        out.extend(line(h) for h in hard)
    if soft:
        out.append('Soft observations:')
        out.extend(line(h) for h in soft)
    # validation.md's one Warnings group: what Atlas would drop (a page-only kind), then an option or
    # a frontmatter line it can't read, which drops nothing
    if report['warnings'] or report['notes']:
        out.append('Warnings:')
        out.extend('- %s — %s: %s' % (w['code'], who(w['steps']), w['message']) for w in report['warnings'])
        out.extend('- %s — %s: %s' % (n['code'], n['field'] or 'frontmatter', n['message']) for n in report['notes'])
    if report['violations']:
        out.append('Total: %d hard, %d soft.' % (len(hard), len(soft)))
    else:
        out.append('Clean — no convention violations.')
    return '\n'.join(out)


# ----------------------------------------------------------------------------------------------
# CLI.

def whole_chars(s):
    """U+FFFD for half a surrogate pair: the half js_slice keeps when Atlas's cut (60, or 40 for a phase
    name) goes through an emoji."""
    return ''.join('\ufffd' if 0xD800 <= ord(c) <= 0xDFFF else c for c in s)


def read_text(path):
    try:
        with open(path, 'rb') as fh:
            return fh.read().decode('utf-8', errors='replace')
    except OSError as e:
        raise KitError('cannot read %s: %s' % (path, e))


def option(args, name, default=None, choices=None):
    if name in args:
        at = args.index(name)
        if at + 1 >= len(args):
            raise KitError('%s needs a value' % name)
        value = args[at + 1]
        del args[at:at + 2]
        if choices and value not in choices:
            raise KitError('%s must be one of %s' % (name, ', '.join(choices)))
        return value
    return default


def stack_option(args, layout_kind):
    """--stack sets the page drawing's stack. Atlas's canvas always stacks up to four (ATL-147), so
    the flag is refused there rather than drawn as a canvas Atlas would not draw."""
    stack = option(args, '--stack', None, ('2', '3', '4', '5', '6'))
    if stack is not None and layout_kind == 'canvas':
        raise KitError('--stack sets the page drawing\'s stack; Atlas\'s canvas always stacks %d backend steps to a '
                       'column, so --layout canvas takes no --stack' % STACK_MAX)
    return stack or str(STACK_MAX)


def default_register(layout_kind):
    """The view a command draws when no --register is given (SKB-158): a page drawing, the stacked
    layout, is the overview (clean); Atlas's canvas is the detail (audit), every line, as Atlas draws it."""
    return 'clean' if layout_kind == 'stacked' else 'audit'


def cmd_render(args):
    reg_path = option(args, '--registry')
    out = option(args, '--out')
    lang = option(args, '--lang', 'en', ('en', 'zh-TW'))
    register = option(args, '--register', None, ('audit', 'clean'))
    layout_kind = option(args, '--layout', 'stacked', ('stacked', 'canvas'))
    stack = stack_option(args, layout_kind)
    # A page drawing is the overview unless asked otherwise; Atlas's canvas is the detail (SKB-158).
    register = register or default_register(layout_kind)
    embed = '--embed' in args
    if embed:
        args.remove('--embed')
    cards = '--no-cards' not in args
    if not cards:
        args.remove('--no-cards')
    prefix = option(args, '--id', '')
    if prefix and not re.match('[a-z][a-z0-9-]{0,23}\\Z', prefix):
        raise KitError('--id takes lowercase letters, digits and dashes, starting with a letter')
    if (prefix or not cards) and not embed:
        raise KitError('--id and --no-cards belong to --embed')
    if len(args) != 1 or (embed and layout_kind != 'stacked'):
        raise KitError('usage: flow_svg.py render <flow.md> [--layout stacked|canvas] [--embed [--id NAME] [--no-cards]] [--stack 2-6] '
                       '[--registry P] [--out F] [--lang en|zh-TW] [--register audit|clean]; --embed needs the stacked layout')
    reg = load_registry(reg_path)
    model = build(read_text(args[0]), reg, lang, register, args[0], layout_kind, embed, int(stack))
    if layout_kind == 'stacked':
        svg = render_stacked(model, reg)
        if embed:
            svg = embed_html(model, reg, svg, cards, prefix)
    else:
        svg = render_svg(model, reg)
    for ov in model['overlaps']:
        sys.stderr.write('flow_svg: %s (lint --layout %s names the fix)\n' % (ov['detail'], layout_kind))
    if out:
        with open(out, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(svg)
        listed = listed_lines(model)
        sys.stderr.write('drew %d steps and %d lines%s in %d columns into %s (flow-colours %s, %s register, %s layout%s)\n'
                         % (len(model['block']['steps']), len(model['routes']),
                            ' (%d more reads and writes listed on their stores)' % listed if listed else '',
                            model['layout']['cols'], out, reg['version'], register, layout_kind,
                            ', as a page fragment' if embed else ''))
    else:
        sys.stdout.write(svg)
    return 0


def cmd_table(args):
    reg = load_registry(option(args, '--registry'))
    out = option(args, '--out')
    lang = option(args, '--lang', 'en', ('en', 'zh-TW'))
    if len(args) != 1:
        raise KitError('usage: flow_svg.py table <flow.md> [--lang en|zh-TW] [--out F.html]')
    model = build(read_text(args[0]), reg, lang, 'clean', args[0], 'stacked')
    if not model['block']['steps']:
        raise KitError('the flow declares no steps')
    table = steps_table(model, reg)
    if out:
        with open(out, 'w', encoding='utf-8', newline='\n') as fh:
            fh.write(table)
        sys.stderr.write('wrote %d rows into %s\n' % (table.count('<tr data-step='), out))
    else:
        sys.stdout.write(whole_chars(table))
    return 0


def cmd_lint(args):
    as_json = '--json' in args
    if as_json:
        args.remove('--json')
    reg = load_registry(option(args, '--registry'))
    layout_kind = option(args, '--layout', 'canvas', ('stacked', 'canvas'))
    stack = stack_option(args, layout_kind)
    register = option(args, '--register', None, ('audit', 'clean')) or default_register(layout_kind)
    lang = option(args, '--lang', 'en', ('en', 'zh-TW'))
    if len(args) != 1:
        raise KitError('usage: flow_svg.py lint <flow.md> [--layout canvas|stacked] [--register audit|clean] '
                       '[--stack 2-6] [--lang en|zh-TW] [--json]')
    model = build(read_text(args[0]), reg, lang, register, args[0], layout_kind, False, int(stack))
    report = lint_report(args[0], model)
    print(whole_chars(json.dumps(report, ensure_ascii=False, indent=2) if as_json else lint_text(report, model)))
    return report['exit']


def golden_diff(path, goldens):
    name = os.path.splitext(os.path.basename(path))[0]
    parsed, columns = atlas_view(read_text(path))
    out = {}
    for what, mine in (('parsed', parsed), ('columns', columns)):
        g = os.path.join(goldens, '%s.%s.json' % (name, what))
        if not os.path.exists(g):
            out[what] = 'no golden'
            continue
        with open(g, encoding='utf-8') as fh:
            want = json.load(fh)
        out[what] = 'match' if want == mine else first_difference(want, mine)
    return out, parsed


def first_difference(want, have, where='$'):
    if type(want) != type(have):
        return '%s: Atlas %r, kit %r' % (where, want, have)
    if isinstance(want, dict):
        for k in list(want) + [k for k in have if k not in want]:
            if k not in want or k not in have:
                return '%s.%s: only in %s' % (where, k, 'Atlas' if k in want else 'the kit')
            d = first_difference(want[k], have[k], '%s.%s' % (where, k))
            if d:
                return d
        return None
    if isinstance(want, list):
        for i in range(min(len(want), len(have))):
            d = first_difference(want[i], have[i], '%s[%d]' % (where, i))
            if d:
                return d
        if len(want) != len(have):
            return '%s: Atlas has %d items, the kit %d' % (where, len(want), len(have))
        return None
    return None if want == have else '%s: Atlas %r, kit %r' % (where, want, have)


def cmd_compare(args):
    goldens = option(args, '--goldens')
    if not goldens or not args:
        raise KitError('usage: flow_svg.py compare <flow.md>... --goldens <dir>')
    bad = 0
    total_steps = total_lines = 0
    for path in args:
        res, parsed = golden_diff(path, goldens)
        total_steps += len(parsed['block']['steps'])
        total_lines += len(parsed['block']['flow'])
        ok = res['parsed'] == 'match' and res['columns'] == 'match'
        bad += 0 if ok else 1
        print('%s %s: %d steps · %d lines · parse %s · layout %s' % (
            'ok  ' if ok else 'DIFF', os.path.basename(path), len(parsed['block']['steps']), len(parsed['block']['flow']),
            res['parsed'], res['columns']))
    print('%d file(s): %d steps · %d lines · %d differ from Atlas' % (len(args), total_steps, total_lines, bad))
    return 1 if bad else 0


# ----------------------------------------------------------------------------------------------
# Selftest.

# Each bad fixture breaks one rule, linted as the drawing it names: plain lint measures Atlas's
# canvas, `lint --layout stacked` the page drawing. The overlap fixture is the page's: a script named
# under a gate is written on one line, and since ATL-147 the canvas stacks each phase in columns of its
# own, so the old fixture (two phases sharing columns) has nothing left to overlap there.
BAD_FIXTURES = (('bad-v4.md', 'V4', 'canvas'), ('bad-v5.md', 'V5', 'canvas'), ('bad-v6.md', 'V6', 'canvas'),
                ('bad-v9.md', 'V9', 'canvas'), ('bad-v12.md', 'V12', 'canvas'), ('bad-overlap.md', 'overlap', 'stacked'))
CLEAN_FIXTURES = ('example-2.md', 'page-only-kinds.md')
# Fixtures a later version retired (bad-v14 with ATL-147: lint counts no column since D-190). An update that keeps
# the files it did not write (`/skill-sync` without `--force`) leaves them behind with goldens in an older shape,
# so the selftest skips them, their goldens with them, and lists every file it skipped.
RETIRED_FIXTURES = ('bad-v14',)


def selftest():
    failures = []

    def check(cond, message):
        if not cond:
            failures.append(message)
        return cond

    reg = load_registry()
    # A fixture whose frontmatter is not valid YAML on purpose is a .txt: the workbench's ingest
    # reads every .md under skills/ as YAML and stops on the first it cannot parse.
    listed = sorted(os.listdir(FIXTURES))
    retired = [n for n in listed if n.split('.', 1)[0] in RETIRED_FIXTURES]
    names = [n for n in listed if n.endswith(('.md', '.txt')) and n not in retired]
    if retired:
        print('note: left by an older version, retired and not checked, safe to delete: %s' % ', '.join(retired))
    # 1. the parser and the layout against Atlas's own answers
    n_parse = ok_parse = n_layout = ok_layout = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        res, _ = golden_diff(path, FIXTURES)
        check(res['parsed'] != 'no golden' and res['columns'] != 'no golden', '%s has no golden files' % name)
        if res['parsed'] != 'no golden':
            n_parse += 1
            ok_parse += res['parsed'] == 'match'
            check(res['parsed'] == 'match', '%s parse: %s' % (name, res['parsed']))
        if res['columns'] != 'no golden':
            n_layout += 1
            ok_layout += res['columns'] == 'match'
            check(res['columns'] == 'match', '%s layout: %s' % (name, res['columns']))
    check(n_parse > 0, 'no fixtures with goldens')
    print('parse: %d/%d fixtures match Atlas' % (ok_parse, n_parse))
    print('layout: %d/%d fixtures match Atlas' % (ok_layout, n_layout))
    # ...and `--layout canvas` draws each step in the cell atlas_view gives it (ATL-147: one placement rule
    # for Atlas and the kit). A fixture with a page-only kind is left out: the kit draws steps Atlas drops.
    n_canvas = ok_canvas = own = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        text = read_text(path)
        want = dict((x['id'], (x['band'], x['col'], x['slot'])) for x in atlas_view(text)[1]['steps'])
        lay = build(text, reg, 'en', 'audit', path)['layout']
        drawn = dict((i, (lay['band'][i], lay['col'][i], lay['slot'][i])) for i in lay['ids'])
        if set(drawn) != set(want):
            own += 1
            continue
        n_canvas += 1
        ok_canvas += drawn == want
        check(drawn == want, '%s: the canvas drawing puts %s outside the cell Atlas gives it'
              % (name, sorted(i for i in want if drawn[i] != want[i])))
    check(n_canvas > 0, 'no fixture checks the canvas drawing')
    print('canvas: %d/%d fixtures draw each step in the cell Atlas gives it (left out: %d with page-only steps, '
          'which Atlas drops)' % (ok_canvas, n_canvas, own))

    # 2. one bad fixture per lint rule fails with that rule, and the clean ones pass
    ok_bad = 0
    for name, rule, kind in BAD_FIXTURES:
        path = os.path.join(FIXTURES, name)
        if not check(os.path.exists(path), 'missing fixture %s' % name):
            continue
        model = build(read_text(path), reg, 'en', default_register(kind), path, kind)
        report = lint_report(path, model)
        rules = sorted(set(h['rule'] for h in report['violations']))
        good = report['exit'] == 1 and rule in rules
        ok_bad += good
        check(good, '%s: expected exit 1 with %s, got exit %d with %s' % (name, rule, report['exit'], rules))
    print('lint: %d/%d bad fixtures fail with their rule' % (ok_bad, len(BAD_FIXTURES)))
    for name in CLEAN_FIXTURES:
        path = os.path.join(FIXTURES, name)
        model = build(read_text(path), reg, 'en', 'audit', path)
        report = lint_report(path, model)
        check(report['exit'] == 0, '%s should lint clean: %s' % (name, [h['message'] for h in report['violations']]))
    print('lint: %s exit 0' % ' and '.join(CLEAN_FIXTURES))

    # 3. the page-only kinds: drawn in their row's fill, and a warning that Atlas would drop each one
    path = os.path.join(FIXTURES, 'page-only-kinds.md')
    model = build(read_text(path), reg, 'en', 'audit', path)
    svg = render_svg(model, reg)
    report = lint_report(path, model)
    drawn = 0
    for kind in PAGE_ONLY_KINDS:
        ids = [s['id'] for s in model['block']['steps'] if s['kind'] == kind]
        if not check(len(ids) == 1, 'page-only-kinds.md should hold one %s step' % kind):
            continue
        m = re.search('<g data-step="%s" data-kind="%s"><(?:path|circle)[^>]*fill="([^"]+)"' % (ids[0], kind), svg)
        good = bool(m) and m.group(1) == reg['_role'][kind]['fill']
        drawn += good
        check(good, '%s is not drawn in its role fill' % kind)
    warned = [w for w in report['warnings'] if w['code'] == 'page_only_kind']
    check(len(warned) == len(PAGE_ONLY_KINDS), 'expected %d page-only warnings, got %d' % (len(PAGE_ONLY_KINDS), len(warned)))
    atlas_parsed, _ = atlas_view(read_text(path))
    dropped = [w for w in atlas_parsed['block']['warnings'] if w['code'] == 'step_kind_unknown']
    check(len(dropped) == len(PAGE_ONLY_KINDS), 'Atlas should drop the %d page-only steps' % len(PAGE_ONLY_KINDS))
    print('page-only: %d/%d kinds drawn in their fill, %d warnings, Atlas drops %d' % (
        drawn, len(PAGE_ONLY_KINDS), len(warned), len(dropped)))

    # 4. one deterministic, self-contained SVG, stamped with the registry's version
    path = os.path.join(FIXTURES, 'example-2.md')
    text = read_text(path)
    for register in ('audit', 'clean'):
        for lang in ('en', 'zh-TW'):
            a = render_svg(build(text, reg, lang, register, path), reg)
            b = render_svg(build(text, reg, lang, register, path), reg)
            check(a == b, 'example-2 (%s, %s) renders differently twice' % (register, lang))
            check('var(--' not in a and '<style' not in a and '@import' not in a and 'href=' not in a
                  and 'prefers-color-scheme' not in a, 'example-2 (%s, %s) is not self-contained' % (register, lang))
            check('data-flow-colours="%s"' % reg['version'] in a, 'example-2 SVG is not stamped with the registry version')
            urls = re.findall('https?://[^"\\s]+', a)
            check(urls == ['http://www.w3.org/2000/svg'], 'example-2 SVG names an outside address: %s' % urls)
            painted = set(c.upper() for c in re.findall('#[0-9A-Fa-f]{6}', a))
            check(painted <= registry_colours(reg), 'example-2 paints colours the registry does not hold: %s'
                  % sorted(painted - registry_colours(reg)))
            check(not (painted & set(c.upper() for c in reg['avoid'])), 'example-2 paints an avoided colour')
    print('render: deterministic, self-contained, stamped flow-colours %s' % reg['version'])

    # 5. every fixture renders in both registers. Both keep every step's number on its tab (a drawing
    # and its document match by step number alone); clean shows only the labels on the branches out
    # of a gate or a junction.
    numbered = kept = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        for register in ('audit', 'clean'):
            try:
                model = build(read_text(path), reg, 'en', register, path)
                svg = render_svg(model, reg)
            except Exception as e:  # noqa: BLE001 - a crash is a failure, whatever it is
                check(False, '%s (%s) does not render: %r' % (name, register, e))
                continue
            for s in model['block']['steps']:
                number = split_number(s['title'])[0]
                if not number:
                    continue
                numbered += 1
                group = re.search('<g data-step="%s" [^>]*>(.*?)</g>' % re.escape(esc(s['id'])), svg)
                good = bool(group) and ('data-number="%s">%s</text>' % (esc(number), esc(number))) in group.group(1)
                kept += good
                check(good, '%s (%s): step %s does not show its number %s' % (name, register, s['id'], number))
            branch = [e for e in model['block']['flow'] if e['role'] == 'spine' and e['label']
                      and model['nodes'][e['from']]['kind'] in ('gate', 'junction')]
            for e in branch:
                check(any(lab['edge'] is e for lab in model['labels']),
                      '%s (%s): the branch %s -> %s lost its label' % (name, register, e['from'], e['to']))
            if register == 'clean':
                for lab in model['labels']:
                    check(any(lab['edge'] is e for e in branch), '%s (clean): the label on %s %s %s should be left off'
                          % (name, lab['edge']['from'], '->' if lab['edge']['role'] == 'spine' else '~>', lab['edge']['to']))
    print('render: %d fixtures draw in both registers; %d/%d numbered steps keep their number in each'
          % (len(names), kept, numbered))

    # 6. JavaScript string rules the parser depends on
    lf = '---\nsteps:\n  - "a | start | A"\n  - "b | end | B"\nflow:\n  - "a -> b"\n---\n'
    check(atlas_view(lf.replace('\n', '\r\n')) == atlas_view(lf), 'CRLF parses differently from LF')
    check(js_slice('ab\U0001F600', 3) == 'ab\ud83d', 'js_slice must keep the high half of a cut pair')
    check(js_trim('\ufeff x \x1c') == 'x \x1c', 'js_trim must follow JavaScript’s whitespace')

    # 7. what the two reviews of SKB-144 fixed, one sentence of validation.md or scaffold.md each
    def text_of(steps, lines, head=''):
        return head + '---\nexecuted_by: internal-user\nsteps:\n%s\nflow:\n%s\n---\n' % (
            '\n'.join('  - "%s"' % s for s in steps), '\n'.join('  - "%s"' % x for x in lines))

    def model_of(steps, lines, register='audit', head=''):
        return build(text_of(steps, lines, head), reg, 'en', register, 'inline')

    def exit_of(text, crash=False):
        """main's exit for `lint` on `text`, its stdout as strict as a real one's; crash: cmd_lint raises."""
        import io
        import tempfile
        fd, path = tempfile.mkstemp(suffix='.md')
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(text)
        saved = sys.stdout, sys.stderr, globals()['cmd_lint']
        sys.stdout, sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding='utf-8'), io.StringIO()
        if crash:
            globals()['cmd_lint'] = lambda args: 1 // 0
        try:
            return main(['flow_svg.py', 'lint', path])
        except Exception as e:
            return type(e).__name__
        finally:
            sys.stdout, sys.stderr, globals()['cmd_lint'] = saved
            os.remove(path)

    def found(steps, lines, severity=None, head=''):
        report = lint_report('inline', model_of(steps, lines, head=head))
        return [h for h in report['violations'] if severity in (None, h['severity'])]

    st, en = 'start | start | Start', 'end | end | End'
    ai = ['draft | llm | 1 Draft', 'send | output | 2 Send', 'fix | hitl | 3 Fix']
    # col= moves nothing on either drawing (ATL-147, D-190), and lint says so
    moved = text_of([st, 'a | deterministic | 1 A | col=3', 'b | deterministic | 2 B', en], ['start -> a', 'a -> b', 'b -> end'])
    unmoved = moved.replace(' | col=3', '')
    col_same = atlas_view(moved)[1] == atlas_view(unmoved)[1] and all(
        build(moved, reg, 'en', 'clean', None, 'stacked')['layout'][k] == build(unmoved, reg, 'en', 'clean', None, 'stacked')['layout'][k]
        for k in ('band', 'col', 'slot'))
    col_noted = [n['code'] for n in lint_report('inline', build(moved, reg, 'en', 'audit', 'inline'))['notes']] == ['col_ignored']
    fork = model_of([st, 'j | junction | Fork', 'a | deterministic | 1 A', 'b | deterministic | 2 B', en],
                    ['start -> j', 'j -> a | Path A', 'j -> b | Path B', 'a -> end', 'b -> end'], 'clean')
    review = [
        ('V5: a label on an AI step\'s only line out is no error path, and V5 is soft',
         [h['rule'] for h in found([st] + ai[:2] + [en], ['start -> draft', 'draft -> send | Ready', 'send -> end'],
                                   'soft')] == ['V5']),
        ('V5: a labelled branch beside the main line is an error path',
         not [h for h in found([st] + ai + [en], ['start -> draft', 'draft -> send', 'draft -> fix | Error',
                                                  'send -> end', 'fix -> end']) if h['rule'] == 'V5']),
        ('V5: a line back to an earlier step is an error path',
         not found([st, 'prep | deterministic | 1 Prep', 'draft | llm | 2 Draft', 'send | output | 3 Send', en],
                   ['start -> prep', 'prep -> draft', 'draft -> prep', 'draft -> send', 'send -> end'])),
        ('V9 and V12 are soft', RULES['V9'][0] == RULES['V12'][0] == 'soft'),
        ('col= moves nothing on Atlas\'s canvas or the page, and lint notes it', col_same and col_noted),
        ('V14 is a written rule since D-190: lint counts no column', 'V14' not in RULES and 'V14' not in RULE_ORDER),
        ('a header above the --- is named as the cause',
         any('does not open with a --- line' in h['message']
             for h in found([st, en], ['start -> end'], head='# A workflow\n\n```markdown\n'))),
        ('a title Atlas cuts at 60 characters is named',
         any('Atlas keeps the first 60' in h['message']
             for h in found([st, 'w | deterministic | 1 ' + 'w' * 70, en], ['start -> w', 'w -> end']))),
        ('a step number has no letter suffix, and a range is one number',
         split_number('10x faster review') == (None, '10x faster review')
         and split_number('2.3–2.6 Footprint check') == ('2.3–2.6', 'Footprint check')),
        ('the clean register keeps a fork\'s branch labels',
         sorted(lab['edge']['label'] for lab in fork['labels']) == ['Path A', 'Path B']),
    ]
    # the second review; half_text puts half an emoji where Atlas cuts a phase name (40) and a title (60)
    half_text = text_of(['## ' + 'p' * 39 + '\U0001F600 phase', st, 'w | deterministic | 1 ' + 'x' * 57 + '\U0001F600 y',
                         en], ['start -> w', 'w -> end'])
    half = build(half_text, reg, 'en', 'audit', 'inline')
    dots = model_of([st, en], ['start -> end', 'start => end...'])
    review += [
        ('V5: every path out of an AI step passes a check',
         [h['message'] for h in found([st, 'draft | llm | 1 Draft', 'check | gate | 2 Check', 'send | output | 3 Send',
                                       'post | output | 4 Post', en],
                                      ['start -> draft', 'draft -> check', 'draft -> post', 'check -> send | OK',
                                       'check -> end | No', 'send -> end', 'post -> end']) if h['rule'] == 'V5']
         == ['an AI step whose result reaches post with no gate or person checking it on the way, and with no error '
             'or retry line']),
        ('V5: a step whose every line out is labelled sorts its result, and each path needs its check',
         [h['rule'] for h in found([st, 'sort | llm | 1 Sort', 'a | output | 2 Billing reply',
                                    'b | output | 3 Tech reply', en],
                                   ['start -> sort', 'sort -> a | Billing', 'sort -> b | Tech', 'a -> end',
                                    'b -> end'])] == ['V5']),
        ('V5: a labelled branch beside the main line is an error path, also when it ends in a notice',
         not [h for h in found([st, 'decide | llm | 1 Decide', 'check | gate | 2 Check', 'fail | output | Failure mail',
                                'done | output | 3 Done', en],
                               ['start -> decide', 'decide -> check', 'decide -> fail | Gave up', 'check -> done | OK',
                                'check -> end | No', 'fail -> end', 'done -> end']) if h['rule'] == 'V5']),
        ('a phase name Atlas cuts at 40 characters is named',
         any('Atlas keeps the first 40' in h['message'] for h in lint_model(half)[0])),
        ('half a character at the cut reaches no output: lint exits 1, its findings', exit_of(half_text) == 1),
        ('a crash exits 2, never lint\'s 1', exit_of(half_text, crash=True) == 2),
        ('a report line keeps the full stops the file wrote',
         'start => end... Fix:' in lint_text(lint_report('inline', dots), dots)),
    ]
    for what, good in review:
        check(good, 'review: ' + what)
    print('review: %d/%d checks hold (V5 per path, severity, col=, header, cuts, numbers, fork labels, '
          'half characters, exit 2, full stops)' % (sum(1 for _, good in review if good), len(review)))

    # 8. the stacked layout (SKB-154), the standard page drawing: every fixture draws in it, each step
    # once and each line once, with its number; the drawing's own style holds no colour; `page:` puts
    # the note, what runs the step and a link on the card, and refuses a link that is not http(s).
    stacked_steps = stacked_lines = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        for register in ('audit', 'clean'):
            try:
                model = build(read_text(path), reg, 'en', register, path, 'stacked')
                svg = render_stacked(model, reg)
            except Exception as e:  # noqa: BLE001 - a crash is a failure, whatever it is
                check(False, '%s (stacked, %s) does not render: %r' % (name, register, e))
                continue
            for s in model['block']['steps']:
                group = re.findall('<g class="nd" data-n="%s" [^>]*>(.*?)</g>' % re.escape(esc(s['id'])), svg)
                check(len(group) == 1, '%s (stacked, %s): step %s is drawn %d times' % (name, register, s['id'], len(group)))
                number = split_number(s['title'])[0]
                if number and group and model['layout']['lane'][s['id']] != 'db' and model['nodes'][s['id']]['shape'] != 'terminal':
                    check('data-number="%s">%s</text>' % (esc(number), esc(number)) in group[0],
                          '%s (stacked, %s): step %s does not show its number %s' % (name, register, s['id'], number))
                stacked_steps += register == 'clean'
            known = set(s['id'] for s in model['block']['steps'])
            drawn = model.get('drawn')
            check((drawn is None) == (register == 'audit'), '%s (stacked, %s): only the clean register is the overview'
                  % (name, register))
            for q, e in enumerate(model['block']['flow']):
                if e['from'] not in known or e['to'] not in known:
                    continue
                n = svg.count('<path class="e" data-a="%s %s" ' % (esc(e['from']), esc(e['to'])))
                # the audit register (the detail) draws every line; the clean one (the overview) the lines overview_lines keeps
                want = sum(1 for k, x in enumerate(model['block']['flow'])
                           if (x['from'], x['to']) == (e['from'], e['to']) and (drawn is None or k in drawn))
                check(n == want, '%s (stacked, %s): the line %s to %s is drawn %d times, not %d'
                      % (name, register, e['from'], e['to'], n, want))
                stacked_lines += register == 'clean' and (drawn is None or q in drawn)
            per = {}
            for (c, bi), ids in model['layout']['stacks'].items():
                if model['layout']['bands'][bi][0] == 'be':
                    per[c] = len(ids)
            check(all(n <= STACK_MAX for n in per.values()), '%s (stacked): a backend stack holds more than %d steps' % (name, STACK_MAX))
            if name in CLEAN_FIXTURES:
                check(not model['overlaps'], '%s (stacked, %s): %s' % (name, register, [o['detail'] for o in model['overlaps']]))
    path = os.path.join(FIXTURES, 'example-2.md')
    text = read_text(path)
    for lang in ('en', 'zh-TW'):
        model = build(text, reg, lang, 'clean', path, 'stacked')
        a = render_stacked(model, reg)
        check(a == render_stacked(build(text, reg, lang, 'clean', path, 'stacked'), reg), 'example-2 (stacked, %s) renders differently twice' % lang)
        check('data-flow-colours="%s"' % reg['version'] in a and 'data-layout="stacked"' in a, 'example-2 (stacked) is not stamped')
        style = re.search('<style>(.*?)</style>', a, re.S)
        check(bool(style) and '#' not in style.group(1) and 'rgb' not in style.group(1) and 'url(' not in style.group(1)
              and '@import' not in style.group(1), 'the stacked drawing\'s style must hold no colour and load nothing')
        check('var(--' not in a and 'prefers-color-scheme' not in a, 'example-2 (stacked, %s) follows a theme' % lang)
        painted = set(c.upper() for c in re.findall('#[0-9A-Fa-f]{6}', a))
        check(painted <= registry_colours(reg), 'example-2 (stacked) paints colours the registry does not hold: %s'
              % sorted(painted - registry_colours(reg)))
        urls = sorted(set(re.findall('https?://[^"\\s<]+', a)))
        check(urls == ['http://www.w3.org/2000/svg', 'https://example.com/extraction-schema'],
              'example-2 (stacked) names an address its `page:` list does not: %s' % urls)
        check('<a href="https://example.com/extraction-schema" target="_blank" rel="noopener"><title>Opens the extraction schema</title>' in a,
              'example-2 (stacked): the schema\'s link is not on its card')
        canvas = build(text, reg)['layout']
        check(len(model['layout']['groups']) == 2 and all(
            (model['layout']['band'][i], model['layout']['col'][i], model['layout']['slot'][i])
            == (canvas['band'][i], canvas['col'][i], canvas['slot'][i]) for i in canvas['ids']),
            'example-2: Atlas\'s canvas should put every step where the page does (ATL-147; the file has no `break`)')
        check('data-tag="">R 2<' in a and 'W 4 5 · R 6' in a, 'example-2 (stacked): the stores\' W and R tags do not follow the dashed lines')
        whole = embed_html(build(text, reg, lang, 'clean', path, 'stacked', True), reg,
                           render_stacked(build(text, reg, lang, 'clean', path, 'stacked', True), reg))
        check('<figure class="zflow-fig"' in whole and 'class="zflow-fit"' in whole and whole.count('<svg xmlns') == 1,
              'the page fragment lost its figure, its fit button or its drawing')
        check(not (set(c.upper() for c in re.findall('#[0-9A-Fa-f]{6}', whole)) - registry_colours(reg)),
              'the page fragment paints a colour the registry does not hold')
        table = steps_table(model, reg)
        check(table.count('<tr data-step=') == 6 and 'Invoice log' in table, 'the steps table should hold the six numbered steps')
    canvas_before = render_svg(build(text, reg), reg)
    check('note=' not in canvas_before and 'example.com' not in canvas_before, 'Atlas\'s canvas layout must not draw `page:`')
    pg = ('---\nsteps:\n  - "## One"\n  - "a | start | Start"\n  - "b | deterministic | 1 First"\n  - "c | deterministic | 2 Second"\n'
          '  - "d | llm | 3 Third | ref=some-skill"\n  - "s | store | Records"\n  - "z | end | End"\n'
          'flow:\n  - "a -> b"\n  - "b -> c"\n  - "c -> d"\n  - "d -> z"\n  - "c ~> s"\n'
          'page:\n  - "## One | What happens here"\n  - "## Nowhere | x"\n  - "b | note=Rules | run=tool.py | link=javascript:alert(1)"\n'
          '  - "c | break | link=https://example.com/c | colour=red"\n  - "ghost | note=x"\n---\n')
    m = build(pg, reg, 'en', 'clean', None, 'stacked')
    svg = render_stacked(m, reg)
    codes = sorted(w['code'] for w in m['page']['warnings'])
    check(codes == ['page_link_refused', 'page_opt_unknown', 'page_unknown_phase', 'page_unknown_step'],
          '`page:` should report its four mistakes, got %s' % codes)
    check('javascript' not in svg and svg.count('<a href=') == 1, 'a link that is not http(s) must never reach the drawing')
    check(m['layout']['col']['c'] == m['layout']['col']['b'] + 1 and m['layout']['col']['s'] == m['layout']['col']['c'],
          '`break` starts a new column, and a store sits under the step that writes it')
    mc = build(pg, reg)['layout']
    check(mc['col']['c'] == mc['col']['b'] and mc['col']['s'] == mc['col']['c'],
          'Atlas\'s canvas ignores `break` (it reads no `page:`), and its store still sits under its writer')
    check('>tool.py<' in svg and '>/some-skill<' in svg and '>What happens here<' in svg and '>W 2<' in svg,
          'the card should show what runs the step, the ref, the phase line and the store\'s tag')
    rep = lint_report('inline', m)
    check(not [h for h in rep['violations'] if h['severity'] == 'hard']
          and sorted(n['code'] for n in rep['notes'] if n['code'].startswith('page_')) == codes,
          'a mistake in `page:` is a note in lint, never a violation')
    many = '---\nsteps:\n  - "a | start | Start"\n' + ''.join('  - "s%d | deterministic | %d Step"\n' % (i, i) for i in range(1, 10)) \
        + '  - "z | end | End"\nflow:\n  - "a -> s1"\n' + ''.join('  - "s%d -> s%d"\n' % (i, i + 1) for i in range(1, 9)) + '  - "s9 -> z"\n---\n'
    m9 = build(many, reg, 'en', 'clean', None, 'stacked')

    def split_of(m):
        return [len(ids) for (c, bi), ids in sorted(m['layout']['stacks'].items()) if m['layout']['bands'][bi][0] == 'be']
    check(split_of(m9) == [3, 3, 3] and not m9['overlaps'], 'nine backend steps in one phase split into three columns of three')
    ten = many.replace('  - "z | end | End"\n', '  - "s10 | deterministic | 10 Step"\n  - "z | end | End"\n') \
        .replace('  - "s9 -> z"\n', '  - "s9 -> s10"\n  - "s10 -> z"\n')
    check(split_of(build(ten, reg, 'en', 'clean', None, 'stacked')) == [4, 3, 3], 'ten backend steps split 4, 3 and 3')
    check(split_of(build(ten, reg, 'en', 'clean', None, 'stacked', False, 3)) == [3, 3, 2, 2], 'ten steps at three to a column split 3, 3, 2 and 2')
    quiet = ('---\nsteps:\n  - "## Work"\n  - "a | start | Start · a very long trigger sentence that keeps going and going on"\n'
             '  - "b | deterministic | 1 Do"\n  - "j | junction | Join"\n  - "z | end | End"\n  - "## Data"\n  - "s | store | Records"\n'
             'flow:\n  - "a -> b"\n  - "b -> j"\n  - "j -> z"\n  - "b ~> s"\n'
             'page:\n  - "## Data | Where it sits"\n  - "j | note=never drawn"\n  - "s | break"\n'
             '  - "a | note=one long note that wraps | note=two long note that wraps | note=three long note that wraps | note=four"\n---\n')
    mq = build(quiet, reg, 'en', 'clean', None, 'stacked')
    check(sorted(w['code'] for w in mq['page']['warnings']) == ['page_opt_unused', 'page_opt_unused', 'page_phase_unused'],
          'an option the drawing has no place for must be said: %s' % [w['code'] for w in mq['page']['warnings']])
    check(any(h['rule'] == 'V12' and h['steps'] == ['a'] for h in lint_report('inline', mq)['violations']),
          'a start card with too many lines is a V12 in the stacked lint')
    gate3 = '---\nsteps:\n  - "a | start | Start"\n  - "g | gate | 1 Confidence above threshold?"\n  - "y | end | End · yes"\n  - "n | end | End · no"\n' \
        'flow:\n  - "a -> g"\n  - "g -> y | Yes"\n  - "g -> n | No"\n---\n'
    check(not lint_report('inline', build(gate3, reg, 'en', 'clean', None, 'stacked'))['violations'],
          'a gate title of three words is clean in the stacked lint, as it is in the plain one')
    m9c = build(many, reg)
    check(split_of(m9c) == [3, 3, 3] and not lint_report('inline', m9c)['violations'],
          'Atlas\'s canvas splits nine backend steps 3, 3 and 3 as the page does, and lints clean')
    print('stacked: %d fixtures draw in both registers (%d steps, %d lines); `page:` cards, links, tags and the page fragment hold'
          % (len(names), stacked_steps, stacked_lines))

    # 9. the overview (SKB-158): the clean register on a page draws every spine line and one line per
    # data box, the one that placed it in its column; every other read and write stays on the box's tag,
    # and the hover still calls out every card a step joins, drawn or listed.
    n_boxes = n_listed = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        try:
            model = build(read_text(path), reg, 'en', 'clean', path, 'stacked')
        except Exception as e:  # noqa: BLE001 - a crash is a failure, whatever it is
            check(False, '%s (overview) does not build: %r' % (name, e))
            continue
        lay, flow, drawn = model['layout'], model['block']['flow'], model.get('drawn') or set()
        tags = store_tags(model['block'], lay)
        joins = {}
        for q, e in enumerate(flow):
            if e['from'] not in lay['lane'] or e['to'] not in lay['lane']:
                continue
            a_db, b_db = lay['lane'][e['from']] == 'db', lay['lane'][e['to']] == 'db'
            if e['role'] == 'spine' or a_db == b_db:
                check(q in drawn, '%s (overview): the line %s to %s must be drawn' % (name, e['from'], e['to']))
                continue
            box, step, key = (e['to'], e['from'], 'W') if b_db else (e['from'], e['to'], 'R')
            joins.setdefault(box, []).append((q, step, key))
        for box, lines in sorted(joins.items()):
            n_boxes += 1
            shown = [(q, step) for q, step, key in lines if q in drawn]
            # a step with no number keeps its line (no tag can list it), so only numbered lines count to one
            numbered = [(q, step) for q, step in shown if split_number(model['nodes'][step]['title'])[0]]
            check(bool(shown) and len(numbered) <= 1, '%s (overview): the box %s draws %d lines, not 1'
                  % (name, box, len(numbered) or len(shown)))
            if shown:
                check(any(lay['col'][step] == lay['col'][box] for q, step in shown), '%s (overview): the line drawn '
                      'for %s comes from %s, outside its column' % (name, box, shown[0][1]))
            for q, step, key in lines:
                if q in drawn:
                    continue
                n_listed += 1
                number = split_number(model['nodes'][step]['title'])[0]
                if number:
                    check(number in tags.get(box, {}).get(key, []), '%s (overview): %s %s of %s is neither drawn nor on its tag'
                          % (name, step, key, box))
                else:
                    check(False, '%s (overview): %s %s of %s is hidden, but %s has no number for a tag to list'
                          % (name, step, key, box, step))
    path = os.path.join(FIXTURES, 'example-2.md')
    text = read_text(path)
    numbered_post = '"post | deterministic | 5 Auto-post"'
    check(numbered_post in text, 'example-2.md should number its auto-post step 5')
    bare = build(text.replace(numbered_post, '"post | deterministic | Auto-post"'), reg, 'en', 'clean', path, 'stacked')
    check(any(e['from'] == 'post' and e['to'] == 'log' for q, e in enumerate(bare['block']['flow']) if q in bare['drawn']),
          'example-2 (overview): with no number, the auto-post step must keep its line to the invoice log')
    model = build(text, reg, 'en', 'clean', path, 'stacked')
    svg = render_stacked(model, reg)
    style = re.search('<style>(.*?)</style>', svg, re.S).group(1)
    folded = [e for q, e in enumerate(model['block']['flow']) if q not in model['drawn']]
    check(bool(folded), 'example-2 (overview) should list at least one read or write on its store')
    for e in folded:
        rule = re.search('svg\\.zflow:has\\(\\.nd\\[data-n="%s"\\]:hover\\) :is\\(([^)]*)\\)' % re.escape(e['to']), style)
        check(bool(rule) and 'data-n="%s"' % e['from'] in rule.group(1),
              'example-2 (overview): hovering %s must call out %s, whose line is listed, not drawn' % (e['to'], e['from']))
    check('svg.zflow:has(.nd:hover) .nd' in style and 'stroke-width:2.6' in style, 'the hover must fade the other cards and outline the joined ones')
    whole = embed_html(build(text, reg, 'en', 'clean', path, 'stacked', True), reg, svg)
    detail = build(text, reg, 'en', 'audit', path, 'stacked', True)
    check(UI['en']['listed'] in whole and UI['en']['listed'] not in embed_html(detail, reg, render_stacked(detail, reg)),
          'the overview, and only the overview, says a store draws one line')
    check(default_register('stacked') == 'clean' and default_register('canvas') == 'audit',
          'a page drawing defaults to the overview, Atlas\'s canvas to the detail')

    def cli(cmd, argv):
        """A command's stdout, run as the command line runs it, flags and defaults included."""
        out, sys.stdout = sys.stdout, io.StringIO()
        try:
            cmd(list(argv))
            return sys.stdout.getvalue()
        finally:
            sys.stdout = out
    check('data-register="clean"' in cli(cmd_render, [path]) and 'data-register="audit"' in cli(cmd_render, [path, '--layout', 'canvas']),
          'render draws the overview on a page and the detail on Atlas\'s canvas')
    check(json.loads(cli(cmd_lint, [path, '--json']))['register'] == 'audit'
          and json.loads(cli(cmd_lint, [path, '--layout', 'stacked', '--json']))['register'] == 'clean',
          'plain lint checks the detail, as Atlas draws it, and lint --layout stacked the overview, as the page does')
    print('overview: %d fixtures draw one line per data box (%d boxes; %d reads and writes listed on their stores); '
          'hover calls out every card a step joins' % (len(names), n_boxes, n_listed))

    # 10. the panel (SKB-208): one card per step, filled from the file, colour-free, and nothing a
    # `cards:` line says can reach the page as markup or as an address that is not http(s).
    n_cards = 0
    for name in names:
        path = os.path.join(FIXTURES, name)
        for lang in ('en', 'zh-TW'):
            model = build(read_text(path), reg, lang, 'clean', path, 'stacked', True)
            whole = embed_html(model, reg, render_stacked(model, reg))
            got = re.findall('<article class="zc-card" id="card-([a-z0-9_]+)" data-card="([a-z0-9_]+)" data-line="(step|box)">', whole)
            want = [s['id'] for s in model['block']['steps']]
            check(sorted(g[0] for g in got) == sorted(want) and all(a == b for a, b, c in got),
                  '%s (panel, %s): every step needs one card' % (name, lang))
            check(all((c == 'box') == (model['layout']['lane'][a] == 'db') for a, b, c in got),
                  '%s (panel, %s): a data box belongs to the data cards' % (name, lang))
            check(set(re.findall('data-go="([^"]+)"', whole)) <= set(want), '%s (panel, %s): a button leads to a step that '
                  'is not there' % (name, lang))
            n_cards += len(got) if lang == 'en' else 0
    path = os.path.join(FIXTURES, 'example-2.md')
    model = build(read_text(path), reg, 'en', 'clean', path, 'stacked', True)
    svg = render_stacked(model, reg)
    whole = embed_html(model, reg, svg)

    def card_of(html_, sid):
        return re.search('<article [^>]*data-card="%s"[^>]*>.*?</article>' % sid, html_, re.S).group(0)
    big, review, log, schema = [card_of(whole, i) for i in ('big', 'review', 'log', 'extract')]
    check('compare each total to $10k' in big and '<span>Yes</span><button type="button" class="zc-hop" data-go="review">' in big,
          'a gate\'s card shows its step card and each branch by name')
    check('zc-yes' in review and 'needs a person' in review and '<p>Approve</p>' in review and 'data-go="log"' in review,
          'a person\'s step shows their part, the replies to copy and the store it writes')
    check('data-go="post"' in log and 'data-go="notify"' in log and 'every approved or posted invoice' in log,
          'a store\'s card shows who writes it, who reads it and what the store directory says it holds')
    check('Which fields to pull' in schema and 'href="https://example.com/extraction-schema"' in schema
          and schema.count('data-go="schema"') == 1, 'a source shows once, with what it gives and its link')
    check(not bare_steps(model), 'example-2 carries a step card for every work step: %s' % bare_steps(model))
    style = CARDS_CSS + CARDS_JS
    check(not re.search('#[0-9A-Fa-f]{3,8}[;},)]|rgba?\\(|https?:', style), 'the panel\'s style and script hold no colour and no address')
    plain = embed_html(model, reg, svg, False)
    check('zc-' not in plain and UI['en']['press'] not in plain and UI['en']['linked'] in plain, '--no-cards leaves the panel out')
    check('id="two-card-big"' in embed_html(model, reg, svg, True, 'two'), '--id keeps two drawings\' cards apart')
    evil = pg.replace('page:\n', 'cards:\n  - "b | does=<img src=x onerror=alert(1)> | in=`a<b` | more=Go => javascript:alert(1) | '
                      'ref=X => data:text/html,1 :: why | size=3"\n  - "ghost | in=x"\npage:\n')
    m = build(evil, reg, 'en', 'clean', None, 'stacked', True)
    codes = sorted(w['code'] for w in m['cards']['warnings'])
    check(codes == ['card_link_refused', 'card_link_refused', 'card_opt_unknown', 'card_unknown_step'],
          '`cards:` should report its four mistakes, got %s' % codes)
    whole = embed_html(m, reg, render_stacked(m, reg))
    check('<img' not in whole and 'href="javascript' not in whole and 'href="data' not in whole and '<code>a&lt;b</code>' in whole,
          'text from `cards:` is escaped, and an address that is not http(s) never becomes a link')
    rep = lint_report('inline', m)
    check(rep['exit'] == lint_report('inline', build(pg, reg, 'en', 'clean', None, 'stacked'))['exit']
          and [n['message'] for n in rep['notes'] if n['code'] == 'card_bare'][0].endswith('c, d. Write their step cards '
          'below the frontmatter, or a `cards:` line'), 'lint names the steps with nothing to show, as a note')
    print('panel: %d cards over %d fixtures, one per step; step cards, `cards:`, links and escaping hold' % (n_cards, len(names)))

    if failures:
        print('selftest FAILED:')
        for m in failures:
            print('  - ' + m)
        return 1
    print('selftest passed')
    return 0


def registry_colours(reg):
    out = set()

    def gather(v):
        if isinstance(v, dict):
            for k in v:
                if not k.startswith('_'):
                    gather(v[k])
        elif isinstance(v, list):
            for x in v:
                gather(x)
        elif isinstance(v, str) and COLOUR_RE.match(v):
            out.add(v.upper())
    gather(reg)
    return out


def main(argv):
    args = list(argv[1:])
    try:
        if args == ['--selftest']:
            return selftest()
        if not args:
            raise KitError('usage: flow_svg.py render|lint|table|compare ... | --selftest (see the docstring)')
        cmd = args.pop(0)
        if cmd == 'render':
            return cmd_render(args)
        if cmd == 'lint':
            return cmd_lint(args)
        if cmd == 'table':
            return cmd_table(args)
        if cmd == 'compare':
            return cmd_compare(args)
        raise KitError('unknown command %r: use render, lint, table, compare or --selftest' % cmd)
    except KitError as e:
        sys.stderr.write('flow_svg: %s\n' % e)
        return 2
    except Exception:
        # exit 1 means lint found something, so a crash must not end with it
        traceback.print_exc()
        sys.stderr.write('flow_svg: the kit stopped on an error it does not expect (above)\n')
        return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
