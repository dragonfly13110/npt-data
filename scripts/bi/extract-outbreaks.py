"""Read reported national totals from DOAE PDFs; never allocate totals to provinces."""
import json
import re
import sys
from pathlib import Path
from pypdf import PdfReader

MONTHS = ['มกราคม','กุมภาพันธ์','มีนาคม','เมษายน','พฤษภาคม','มิถุนายน','กรกฎาคม','สิงหาคม','กันยายน','ตุลาคม','พฤศจิกายน','ธันวาคม']


def label(text):
    text = re.sub(r'\s+', '', text.replace(' า', 'ำ')).replace('ํา', 'ำ')
    return text.removesuffix('(Fallarmyworm)').replace('ข้ำวโพดลำยจุด', 'ข้าวโพดลายจุด')


def parse_summary(text, rice=False):
    # A wrapped change in area can start a line with "2.50 ไร่" or "3.00 ไร่".
    text = re.split(r'(?m)^\s*3\.\d*\s+การ', text, maxsplit=1)[0]
    text = re.sub(r'(?m)^(\s*2\.\d+\.)\s+(\d+)', r'\1\2', text)
    headings = dict(re.findall(r'^\s*2\.(\d+)\s+ศัตรู([^\n]+)', text, re.M))
    pattern = r'^\s*(2\.\d+(?:\.\d+)?)[ \t]+(?!ไร่)([ก-๙][^\n]*)'
    sections = [m for m in re.finditer(pattern, text, re.M) if rice or m[1].count('.') == 2 or not m[2].startswith('ศัตรู') or 'พบ' in m[2]]
    result = []
    for i, match in enumerate(sections):
        block = text[match.start():sections[i + 1].start() if i + 1 < len(sections) else len(text)]
        compact = re.sub(r'\s+', '', block).replace('\u0e4d\u0e32', 'ำ')
        amount = re.search(r'(?:รวม)?จำนวน([\d,]+(?:\.\d+)?)ไร่', compact)
        if not amount:
            raise ValueError('No unambiguous reported area in section ' + match[1])
        provinces = re.search(r'(\d+)จังหวัด', compact[:amount.start()])
        past = re.search(r'(?:ที่ผ่านมา|ที่ผ่ำนมำ)([\d,]+(?:\.\d+)?)ไร่', compact)
        pest = re.split(r'พบ|พื้นที่', match[2], maxsplit=1)[0]
        pest = label(pest).removeprefix('ของ')
        crop = 'ข้าว' if rice else label(headings.get(match[1].split('.')[1], ''))
        if not rice and match[1].count('.') == 1:
            detail = re.match(r'(.+?)พบ.+?ของ\s*(.+?)(?:ในพื้นที่|พื้นที่|พบ)', match[2])
            if not detail:
                raise ValueError('Unrecognized flat crop/pest section ' + match[1])
            crop = label(detail[1]).removeprefix('ศัตรู')
            pest = label(detail[2])
        if not crop or not pest or len(pest) > 100:
            raise ValueError('Unrecognized crop/pest heading')
        result.append({
            'source_section': match[1], 'crop': crop, 'pest_name': pest,
            'reported_area_rai': float(amount[1].replace(',', '')),
            'previous_area_rai': float(past[1].replace(',', '')) if past else None,
            'reported_province_count': int(provinces[1]) if provinces else None,
            'npt_mention': 'ระบุชื่อ' if 'นครปฐม' in compact[:amount.start()] else 'ไม่พบชื่อในหัวข้อ',
        })
    if not result:
        raise ValueError('No readable outbreak summary; retain previous snapshot')
    # Some official PDFs repeat a section number for different pests; keep the printed number.
    if len({(r['crop'], r['pest_name']) for r in result}) != len(result):
        raise ValueError('Duplicate crop/pest rows')
    return result


def read_report(job):
    reader = PdfReader(job['file'])
    if len(reader.pages) > 40:
        raise ValueError('Unexpectedly large report')
    text = '\n'.join(page.extract_text() or '' for page in reader.pages)
    year, month, day = map(int, job['report_date'].split('-'))
    # Thai legacy PDF fonts can extract า as ำ; normalize only for date comparison.
    date_text = re.sub(r'\s+', '', text).replace('ำ', 'า')
    expected = f'วันที่0?{day}{MONTHS[month-1]}{year+543}'
    if not re.search(expected, date_text):
        raise ValueError('PDF date does not match the official article title')
    return parse_summary(text, rice=job['group_id'] == 10)


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        row = parse_summary('2.1 เพลี้ยไฟ พื้นที่ระบาด 2 จังหวัด ได้แก่ นครปฐม รวมจำนวน 120.50 ไร่ (สัปดาห์ที่ผ่านมา 100.00 ไร่)\n3. การควบคุม', rice=True)[0]
        assert row['reported_area_rai'] == 120.5 and row['previous_area_rai'] == 100
        assert row['reported_province_count'] == 2 and row['npt_mention'].startswith('ระบุชื่อ')
        rows = parse_summary('2.1 ศัตรูปาล์มน้ำมัน\n2.1.1 โรคทะลายเน่า จำนวน 1,088.75 ไร่ เพิ่มขึ้น\n2.50 ไร่ (สัปดาห์ที่ผ่านมา 1,086.25 ไร่)\n3.00 ไร่\n2.2 ศัตรูข้าวโพด พบการระบาดของหนอนกระทู้ข้าวโพดลายจุด ในพื้นที่ 10 จังหวัด นครปฐม จำนวน 298.30 ไร่\n3. การควบคุม\n2.1 คำแนะนำ')
        assert len(rows) == 2 and rows[0]['previous_area_rai'] == 1086.25
        assert rows[1]['crop'] == 'ข้าวโพด' and rows[1]['reported_area_rai'] == 298.3
        print('Outbreak parser checks passed')
    else:
        jobs = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
        output = []
        for job in jobs:
            try:
                rows = read_report(job)
            except Exception as error:
                print(f"::warning::DOAE PDF {job['report_id']} ({job['report_date']}): {error}", file=sys.stderr)
                continue
            for row in rows:
                output.append({**row, 'report_id': str(job['report_id'])})
        print(json.dumps(output, ensure_ascii=True))
