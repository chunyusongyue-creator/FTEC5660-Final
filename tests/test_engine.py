from src.data_engine import DataEngine,calculate_ratios

def test_cutoff(tmp_path):
    e=DataEngine(tmp_path/'test.db')
    with e.db:e.db.execute('INSERT INTO filings VALUES(?,?,?,?,?,?,?)',('a','X',2023,'annual','2024-04-01','a.pdf','a'))
    assert e.search_filings('X','2024-03-31')==[]
    assert len(e.search_filings('X','2024-04-01'))==1

def test_rules():
    r=calculate_ratios({'revenue':100,'receivables':100},{'revenue':110,'receivables':150})
    assert r[1]['triggered'] is True
    assert r[0]['triggered'] is None
