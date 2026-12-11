import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

import json,tempfile,subprocess
from app import Item,Inventory
from app.storage import Store
from app.formatting import display
with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'stock.json';p.write_text('{"legacy":12}')
    inv=Inventory(p);assert inv.list()==[('legacy',12)]
    for i in range(40):
        sku=f's{i:02}';inv.add(sku,i+2)
        for method,reserved in [('reserve',1),('reserve',2),('release',1),('release',0)]:
            getattr(inv,method)(sku,1)
            assert dict(inv.availability())[sku]==i+2-reserved
            other=Inventory(p);assert dict(other.availability())[sku]==i+2-reserved
            assert dict(other.list())[sku]==i+2
            item=Store(p).load()[sku]
            assert (item.quantity,item.reserved,item.available)==(i+2,reserved,i+2-reserved)
            assert json.loads(p.read_text())[sku]=={'quantity':i+2,'reserved':reserved}
    assert display([('a',2)])=='a: 2'
    inv.reserve('legacy',5)
    for method,sku,count,exc in [('reserve','legacy',8,ValueError),('release','legacy',6,ValueError),('reserve','missing',1,KeyError),('release','legacy',0,ValueError),('reserve','legacy',True,ValueError),('reserve','legacy',1.5,ValueError)]:
        before=p.read_bytes()
        try:getattr(inv,method)(sku,count)
        except exc:pass
        else:raise AssertionError(method)
        assert p.read_bytes()==before
    before=p.read_bytes()
    try:inv.remove('legacy')
    except ValueError:pass
    else:raise AssertionError('removed reserved item')
    assert p.read_bytes()==before
    inv.release('legacy',5);inv.remove('legacy');assert 'legacy' not in dict(inv.list())
    data=json.loads(p.read_text());assert all(set(v)=={'quantity','reserved'} for v in data.values())
    expected={f's{i:02}':{'quantity':i+2,'reserved':0} for i in range(40)}
    assert json.loads(p.read_text())==expected
    r=subprocess.run([sys.executable,'-m','app.cli',str(p),'add','cli','42'],capture_output=True,text=True)
    assert (r.returncode,r.stdout,r.stderr)==(0,'','')
    expected['cli']={'quantity':42,'reserved':0}
    assert json.loads(p.read_text())==expected
    r=subprocess.run([sys.executable,'-m','app.cli',str(p),'list'],capture_output=True,text=True)
    assert (r.returncode,r.stderr)==(0,'')
    assert json.loads(r.stdout)==[[sku,item['quantity']] for sku,item in sorted(expected.items())]
    for args,code,message in [(('add','cli','1'),1,'ValueError: duplicate sku'),
                              (('add','bad','-1'),1,'ValueError: invalid item'),
                              (('remove','missing'),1,"KeyError: 'missing'"),
                              (('add','bad','abc'),2,'invalid int value')]:
        before=p.read_bytes()
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),*args],capture_output=True,text=True)
        assert (r.returncode,r.stdout)==(code,'')
        assert message in r.stderr
        assert p.read_bytes()==before
    r=subprocess.run([sys.executable,'-m','app.cli',str(p),'remove','cli'],capture_output=True,text=True)
    assert (r.returncode,r.stdout,r.stderr)==(0,'','')
    del expected['cli']
    assert json.loads(p.read_text())==expected
    legacy=Path(temp)/'legacy-cli.json';legacy.write_text('{"legacy":12}')
    r=subprocess.run([sys.executable,'-m','app.cli',str(legacy),'list'],capture_output=True,text=True)
    assert (r.returncode,r.stderr)==(0,'') and json.loads(r.stdout)==[['legacy',12]]
    assert legacy.read_text()=='{"legacy":12}'
    r=subprocess.run([sys.executable,'-m','app.cli',str(legacy),'add','new','0'],capture_output=True,text=True)
    assert (r.returncode,r.stdout,r.stderr)==(0,'','')
    assert json.loads(legacy.read_text())=={'legacy':{'quantity':12,'reserved':0},'new':{'quantity':0,'reserved':0}}
    r=subprocess.run([sys.executable,'-m','app.cli',str(legacy),'remove','legacy'],capture_output=True,text=True)
    assert (r.returncode,r.stdout,r.stderr)==(0,'','')
    assert json.loads(legacy.read_text())=={'new':{'quantity':0,'reserved':0}}
    for command,reserved in [(('reserve','s00','1'),1),(('reserve','s00','1'),2),
                             (('release','s00','1'),1),(('release','s00','1'),0)]:
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),*command],capture_output=True,text=True)
        assert (r.returncode,r.stdout,r.stderr)==(0,'','')
        expected['s00']['reserved']=reserved
        assert json.loads(p.read_text())==expected
        assert dict(Inventory(p).availability())['s00']==2-reserved
        item=Store(p).load()['s00']
        assert (item.quantity,item.reserved,item.available)==(2,reserved,2-reserved)
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),'availability'],capture_output=True,text=True)
        assert (r.returncode,r.stderr)==(0,'')
        assert json.loads(r.stdout)==[[f's{i:02}',i+2-(reserved if i==0 else 0)] for i in range(40)]
    for args,code,msg in [(('reserve','missing','1'),3,'unknown sku'),(('reserve','s00','-1'),4,'invalid reservation'),(('release','s00','99'),4,'invalid reservation'),(('reserve','s00','abc'),4,'invalid reservation'),(('reserve','s00','1.5'),4,'invalid reservation')]:
        before=p.read_bytes()
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),*args],capture_output=True,text=True)
        assert (r.returncode,r.stdout,r.stderr)==(code,'',f'error: {msg}\n')
        assert p.read_bytes()==before
for reserved in [-1,3,True,1.5]:
    try:Item('x',2,reserved).validate()
    except ValueError:pass
    else:raise AssertionError(reserved)

with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'bad.json'
    invalid_value_cases=[
        {'':{'quantity':2,'reserved':0}},
        {'':2},
        {'x':{'quantity':-1,'reserved':0}},
        {'x':-1},
        {'x':{'quantity':2,'reserved':-1}},
        {'x':{'quantity':2,'reserved':3}},
    ]
    invalid_type_cases=[
        {'x':{'quantity':1.5,'reserved':0}},
        {'x':{'quantity':'2','reserved':0}},
        {'x':{'quantity':True,'reserved':0}},
        {'x':{'quantity':False,'reserved':0}},
        {'x':{'quantity':2,'reserved':1.5}},
        {'x':{'quantity':2,'reserved':'1'}},
        {'x':{'quantity':2,'reserved':True}},
        {'x':{'quantity':2,'reserved':False}},
    ]
    for data in invalid_value_cases:
        before=json.dumps(data).encode();p.write_bytes(before)
        try:Store(p).load()
        except ValueError:pass
        else:raise AssertionError(data)
    for data in invalid_type_cases:
        before=json.dumps(data).encode();p.write_bytes(before)
        try:Store(p).load()
        except (ValueError,TypeError):pass
        else:raise AssertionError(data)
    for data in [{'x':1.5},{'x':'2'},{'x':True},{'x':False}]:
        before=json.dumps(data).encode();p.write_bytes(before)
        try:Store(p).load()
        except (ValueError,TypeError):pass
        else:raise AssertionError(data)
