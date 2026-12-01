"""Wilderlab WLM workbooks: newer exports (2026-11) name the client sample-ID column
'SampleID' (plus an empty 'SiteID') instead of 'ClientSampleID'. Both must map UID -> ID."""
import sys
from pathlib import Path

import openpyxl
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_mbon_html as b  # noqa: E402
import ingest  # noqa: E402


def _wlm(path, header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'metadata'
    ws.append(['Wilderlab Sample Batch'])
    ws.append([])
    ws.append(['JobID:', '615753'])
    ws.append([])
    ws.append(header)
    for r in rows:
        ws.append(r)
    agg = wb.create_sheet('aggregated')
    agg.append(['ScientificName', 'Rank', 'TaxID'] + [r[0] for r in rows])
    agg.append(['Acartia tonsa', 'species', '136180'] + [5] * len(rows))
    wb.save(path)
    return path


@pytest.mark.parametrize('header', [
    ['UID', 'ClientSampleID', 'CollectionDate', 'Latitude', 'Longitude'],          # up to 2026-11
    ['UID', 'SiteID', 'SampleID', 'CollectionDate', 'Latitude', 'Longitude'],      # newer exports
])
def test_uid_to_client_id(tmp_path, header):
    def row(uid, sid, lat):
        vals = {'UID': uid, 'ClientSampleID': sid, 'SampleID': sid, 'SiteID': None,
                'CollectionDate': '2026-07-27', 'Latitude': lat, 'Longitude': '-75.0200\xa0'}
        return [vals[h] for h in header]
    p = _wlm(tmp_path / 'WLM615753_261107.xlsx', header,
             [row(571200, 'MBON285', '38.3361\xa0'), row(571199, 'MBON286', '38.3361')])
    assert b._wlm_uid_to_sid(p) == {'571200': 'MBON285', '571199': 'MBON286'}
    assert ingest.load_wilder_uid_map(p) == {'571200': 'MBON285', '571199': 'MBON286'}
    assert b._coerce_latlon('38.3361\xa0', '-75.0200\xa0') == (38.3361, -75.02)


def test_no_id_column_warns(tmp_path, caplog):
    p = _wlm(tmp_path / 'WLM1_x.xlsx', ['UID', 'CollectionDate'], [[1, '2026-01-01']])
    with caplog.at_level('WARNING'):
        assert b._wlm_uid_to_sid(p) == {}
    assert 'SampleID' in caplog.text
