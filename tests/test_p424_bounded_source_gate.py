import gzip,json,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import p424_bounded_source_gate as b

@pytest.fixture
def capture(tmp_path,monkeypatch):
    monkeypatch.setattr(b,'ROOT',tmp_path)
    out=tmp_path/'phase';out.mkdir();archive=tmp_path/'archive';archive.mkdir()
    b.save(archive/'params.json',{})
    p=dict(input_hashes={},private_parameters=str(archive/'params.json'),max_queries=1,queries=[])
    b.save(out/'protocol.json',p)
    raw=json.dumps(dict(columns=['read_only','statement_timeout'],postgres_type_oids=[25,25],rows=[['on','90s']])).encode();blob=gzip.compress(raw);(archive/'connection.gz').write_bytes(blob)
    q=dict(name='connection',query=b.CONNECTION,max_rows=1,parameters=None,status='captured',path='connection.gz',rows=1,sha256=b.digest(blob),response_sha256=b.digest(raw))
    m=dict(status='captured_pending_qualification',protocol_sha256=b.digest((out/'protocol.json').read_bytes()),files={'params.json':b.digest((archive/'params.json').read_bytes())},queries=[q])
    def commit():
        b.save(archive/'manifest.json',m);b.save(out/'capture.json',dict(archive=str(archive),manifest_sha256=b.digest((archive/'manifest.json').read_bytes())))
    commit();return out,archive,m,commit

def test_valid_policy_receipt(capture):
    out,_,_,_=capture
    assert b.verified(out)['connection']==[dict(read_only='on',statement_timeout='90s')]

def test_modified_payload_is_rejected(capture):
    out,archive,_,_=capture
    (archive/'connection.gz').write_bytes(gzip.compress(b'{}'))
    with pytest.raises(ValueError,match='Changed WRDS source'):b.verified(out)

def test_missing_receipts_are_not_success(capture):
    out,_,m,commit=capture;m['queries']=[];commit()
    with pytest.raises(AssertionError):b.verified(out)

def test_query_substitution_is_rejected(capture):
    out,_,m,commit=capture;m['queries'][0]['query']='SELECT 1';commit()
    with pytest.raises(AssertionError):b.verified(out)

def test_overflow_cannot_be_qualified(capture):
    out,_,m,commit=capture;m['queries'][0]['status']='overflow';commit()
    with pytest.raises(AssertionError):b.verified(out)
