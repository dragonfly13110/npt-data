"""Separate official warnings and per-crop totals from DOAE per-pest areas."""
import hashlib
import io
import json
import re
import ssl
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from pypdf import PdfReader

DOA = 'กรมวิชาการเกษตร'
MOAC = 'กระทรวงเกษตรฯ'
TODAY = datetime.now(timezone(timedelta(hours=7))).date()


def fetch(url, context=None):
    with urlopen(url, timeout=20, context=context) as response:
        body = response.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            raise ValueError('Unexpected bulletin size')
        return body


def warnings():
    url = 'https://at.doa.go.th/ew/'
    export = url + 'json.php?plant_pest_id='
    try:
        body = fetch(export)
    except URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise
        # DOA sometimes omits the intermediate. Keep hostname and root validation.
        cert = fetch('https://secure.globalsign.com/cacert/gsgccr46alphasslca2025.crt')
        if hashlib.sha256(cert).hexdigest() != 'd2ac9dcc7a255029a5f5180d63f1a9ed60e11412a85c148d4b71f6ae1a36695c':
            raise ValueError('Unexpected GlobalSign intermediate')
        context = ssl.create_default_context()
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cadata=cert)
        body = fetch(export, context)
    rows = []
    for item in json.loads(body)['data']:
        start, end = (date.fromisoformat(item[k]) for k in ('start_date', 'end_date'))
        crop = item['plant_name'].split('(เช่น')[0].strip()
        pest = item['pest_name'].split('(')[0].strip()
        stage = ', '.join(r['growth_period_name'].strip() for r in item['growth_period'])
        if end < start or start > TODAY + timedelta(days=14) or not crop or not pest:
            raise ValueError('Invalid warning')
        rows.append(dict(agency=DOA, report_date=start.isoformat(), end_date=end.isoformat(),
                         crop=crop, detail=pest + (' • ' + stage if stage else ''), source_url=url))
    return rows


def crop_totals(text, as_of, url):
    months = 'ม.ค. ก.พ. มี.ค. เม.ย. พ.ค. มิ.ย. ก.ค. ส.ค. ก.ย. ต.ค. พ.ย. ธ.ค.'.split()
    text = re.sub(r'\s+', '', text).replace('ํา', 'ำ')
    stamp = f'{as_of.day}{months[as_of.month-1]}{(as_of.year+543)%100:02}'
    section = text.split('สถานการณ์ศัตรูพืชระบาด(ข้อมูลณวันที่' + stamp + ')', 1)
    if len(section) != 2 or as_of > TODAY:
        raise ValueError('MOAC survey date mismatch')
    count = re.search(r'ระบาดในพืช(\d+)ชนิด', section[1])
    crops = re.findall(r'\d+\.ศัตรู([ก-๙]+?)พื้นที่ปลูก[^-]{1,110}-พื้นที่ระบาด([\d,]+(?:\.\d+)?)ไร่', section[1])
    if not count or len(crops) != int(count[1]) or len(set(c for c, _ in crops)) != len(crops):
        raise ValueError('Incomplete MOAC crop list')
    return [dict(agency=MOAC, report_date=as_of.isoformat(), end_date=None, crop=crop,
                 area_rai=float(area.replace(',', '')), source_url=url)
            for crop, area in crops]


def ministry():
    index = json.loads(fetch('https://nabc.go.th/api/public/agri-disaster/pests'))
    report = max(index['snapshots'], key=lambda r: r['as_of'])
    url = report['pdf_url']
    if not re.fullmatch(r'https://www\.moac\.go\.th/warning-files-\d+/?', url):
        raise ValueError('Invalid MOAC PDF URL')
    pdf = PdfReader(io.BytesIO(fetch(url)))
    if len(pdf.pages) > 50:
        raise ValueError('Unexpected MOAC page count')
    return crop_totals('\n'.join(p.extract_text() for p in pdf.pages), date.fromisoformat(report['as_of']), url)


if __name__ == '__main__':
    if sys.argv[1:] == ['--check']:
        text = 'สถานการณ์ศัตรูพืชระบาด (ข้อมูล ณ วันที่ 25 พ.ย. 69) ระบาดในพืช 1 ชนิด 1. ศัตรูข้าว พื้นที่ปลูก 77 จังหวัด รวมพื้นที่ยืนต้น 900 ไร่ - พื้นที่ระบาด 20.50 ไร่'
        assert crop_totals(text, date(2026, 11, 25), '')[0]['area_rai'] == 20.5
        print('MOAC crop area check passed')
        sys.exit()
    path = Path(sys.argv[1])
    previous = json.loads(path.read_text(encoding='utf8'))['data'] if path.exists() else []
    result = []
    refreshed = False
    for agency, load in [(DOA, warnings), (MOAC, ministry)]:
        old = [r for r in previous if r['agency'] == agency]
        try:
            rows = load()
            if not rows or max(r['report_date'] for r in rows) < max((r['report_date'] for r in old), default=''):
                raise ValueError('No current bulletin')
            refreshed = True
        except Exception as error:
            print(f'::warning::{agency} retained previous bulletin: {error}', file=sys.stderr)
            rows = old
        result.extend(rows)
    if not refreshed:
        sys.exit('Both bulletin sources failed')
    print(json.dumps(result))
