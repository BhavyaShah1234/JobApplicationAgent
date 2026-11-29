"""Unavailable scans retain version-bound reasons without manufacturing a mean."""
import json

from jobagent.tools import ats_result, ats_sites
from test_ats_result import make, add, SITES, OTHER_PDF


def fail(conn,d,site,status,**kw):
    add(conn,d,site,3,None,**kw)
    row=conn.execute('SELECT id,raw FROM ats_runs ORDER BY id DESC LIMIT 1').fetchone()
    raw=json.loads(row['raw']);raw['breakdown']['status']=status
    conn.execute('UPDATE ats_runs SET raw=? WHERE id=?',(json.dumps(raw),row['id']));conn.commit()
    return row['id']


def test_a_missing_site_reports_its_recorded_quota_reason_and_keeps_average_null(tmp_path):
    d,c=make(tmp_path)
    for site in SITES[:-1]:add(c,d,site,0,88)
    row=fail(c,d,SITES[-1],'quota_exhausted')
    g=ats_sites.write_summary(d,{},conn=c)
    assert g['average'] is None and not g['complete']
    assert g['missing_reasons']=={SITES[-1]:{'status':'quota_exhausted','row':row,'round':3}}
    assert f'{SITES[-1]} (quota_exhausted)' in ats_result.line(d,c)
    assert json.loads((d/'ats_summary.json').read_text())['missing_reasons']==g['missing_reasons']


def test_failed_other_pdf_or_posting_does_not_supply_the_reason(tmp_path):
    d,c=make(tmp_path)
    fail(c,d,SITES[0],'challenge',pdf=OTHER_PDF)
    fail(c,d,SITES[1],'sign_in_required',jd_text='other posting')
    g=ats_result.gather(d,conn=c)
    assert g['average'] is None
    assert all(r=={'status':'not_scored'} for r in g['missing_reasons'].values())


def test_latest_matching_failure_reason_wins(tmp_path):
    d,c=make(tmp_path)
    fail(c,d,SITES[0],'sign_in_required')
    row=fail(c,d,SITES[0],'challenge')
    g=ats_result.gather(d,conn=c)
    assert g['missing_reasons'][SITES[0]]=={'status':'challenge','row':row,'round':3}
    assert 'challenge' in ats_result.line(d,c)


def test_typed_failure_diagnostic_reference_survives_in_the_authoritative_summary(tmp_path):
    d,c=make(tmp_path);row=fail(c,d,SITES[0],'report_timeout')
    raw=json.loads(c.execute('SELECT raw FROM ats_runs WHERE id=?',(row,)).fetchone()['raw'])
    raw['breakdown'].update(observed_at='2026-11-29T00:00:00Z',evidence={'path':'state/logs/ats/attempt'},
                            error='No completed report for owner@example.test at https://example.test/start?token=private')
    c.execute('UPDATE ats_runs SET raw=? WHERE id=?',(json.dumps(raw),row));c.commit()
    reason=ats_result.gather(d,conn=c)['missing_reasons'][SITES[0]]
    assert reason['evidence']=='state/logs/ats/attempt' and reason['observed_at']=='2026-11-29T00:00:00Z'
    assert 'private' not in reason['error'] and 'owner@example.test' not in reason['error']


def test_a_later_quota_failure_does_not_erase_a_valid_exact_version_measurement(tmp_path):
    d,c=make(tmp_path)
    for site in SITES:add(c,d,site,0,88)
    fail(c,d,SITES[0],'quota_exhausted')
    g=ats_result.gather(d,conn=c)
    assert g['average']==88 and g['complete'] and not g['missing_reasons']


def test_a_successful_rescan_or_fresh_score_clears_only_its_missing_reason(tmp_path):
    d,c=make(tmp_path)
    fail(c,d,SITES[0],'quota_exhausted');fail(c,d,SITES[1],'challenge')
    add(c,d,SITES[0],4,82)
    g=ats_result.gather(d,conn=c,fresh={SITES[1]:90})
    assert SITES[0] not in g['missing_reasons'] and SITES[1] not in g['missing_reasons']
    assert g['average'] is None and len(g['scores'])==2


def test_complete_below_target_is_a_real_measurement_not_an_incomplete_average(tmp_path):
    d,c=make(tmp_path)
    for site in SITES:add(c,d,site,0,88)
    g=ats_result.gather(d,conn=c)
    assert g['average']==88 and g['complete']
    assert not g['missing_reasons']
