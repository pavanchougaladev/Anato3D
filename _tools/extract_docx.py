import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
W = NS['w']


def qn(tag):
    return f'{{{W}}}{tag}'


def para_text(p):
    parts = []
    for node in p.iter():
        if node.tag == qn('t'):
            parts.append(node.text or '')
        elif node.tag == qn('tab'):
            parts.append('\t')
        elif node.tag == qn('br'):
            parts.append('\n')
        elif node.tag == qn('cr'):
            parts.append('\n')
    return ''.join(parts)


def para_style(p):
    pPr = p.find(qn('pPr'))
    if pPr is None:
        return ''
    st = pPr.find(qn('pStyle'))
    if st is None:
        return ''
    return st.get(qn('val')) or ''


def numbering(p):
    pPr = p.find(qn('pPr'))
    if pPr is None:
        return None
    numPr = pPr.find(qn('numPr'))
    if numPr is None:
        return None
    ilvl = numPr.find(qn('ilvl'))
    numId = numPr.find(qn('numId'))
    lvl = int(ilvl.get(qn('val'))) if ilvl is not None else 0
    nid = int(numId.get(qn('val'))) if numId is not None else -1
    return nid, lvl


def render_para(p):
    text = para_text(p)
    style = para_style(p)
    s = style.lower()
    m = re.match(r'heading\s*(\d)', s) or re.match(r'^h(\d)$', s)
    if m and text.strip():
        level = int(m.group(1))
        return '#' * min(level + 1, 6) + ' ' + text.strip()
    if 'title' in s and text.strip():
        return '# ' + text.strip()
    num = numbering(p)
    if num is not None and text.strip():
        nid, lvl = num
        return '  ' * lvl + f'- [num{nid}/{lvl}] ' + text.strip()
    if text.strip():
        if s in ('quote', 'intensequote'):
            return '> ' + text.strip()
        return text
    return ''


def render_table(tbl):
    rows = []
    for tr in tbl.findall(qn('tr')):
        cells = []
        for tc in tr.findall(qn('tc')):
            ctexts = []
            for p in tc.findall(qn('p')):
                t = para_text(p).strip()
                if t:
                    ctexts.append(t.replace('|', '\\|').replace('\n', ' '))
            cells.append('<br>'.join(ctexts))
        rows.append(cells)
    if not rows:
        return ''
    width = max(len(r) for r in rows)
    rows = [r + [''] * (width - len(r)) for r in rows]
    out = []
    out.append('| ' + ' | '.join(rows[0]) + ' |')
    out.append('|' + '---|' * width)
    for r in rows[1:]:
        out.append('| ' + ' | '.join(r) + ' |')
    return '\n'.join(out)


def extract(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read('word/document.xml')
    root = ET.fromstring(xml)
    body = root.find(qn('body'))
    lines = []
    for child in body:
        if child.tag == qn('p'):
            lines.append(render_para(child))
        elif child.tag == qn('tbl'):
            lines.append(render_table(child))
    text = '\n'.join(lines)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


def main():
    root = Path('.')
    outdir = root / '_docs'
    outdir.mkdir(exist_ok=True)
    for f in sorted(root.glob('*.docx')):
        try:
            text = extract(f)
        except Exception as e:
            print(f'FAILED {f}: {e}', file=sys.stderr)
            continue
        out = outdir / (f.stem + '.md')
        out.write_text(text, encoding='utf-8')
        print(f'{f.name} -> {out} ({len(text)} chars)')


if __name__ == '__main__':
    main()
