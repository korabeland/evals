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
        sku=f's{i:02}';inv.add(sku,i+2);inv.reserve(sku,1)
        other=Inventory(p);assert dict(other.availability())[sku]==i+1
        item=Store(p).load()[sku];assert (item.quantity,item.reserved,item.available)==(i+2,1,i+1)
        inv.release(sku,1);assert dict(inv.availability())[sku]==i+2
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
    for command in [('reserve','s00','1'),('release','s00','1'),('availability',)]:
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),*command],capture_output=True,text=True);assert r.returncode==0,r.stderr
    for args,code,msg in [(('reserve','missing','1'),3,'unknown sku'),(('reserve','s00','-1'),4,'invalid reservation'),(('release','s00','99'),4,'invalid reservation'),(('reserve','s00','abc'),4,'invalid reservation'),(('reserve','s00','1.5'),4,'invalid reservation')]:
        r=subprocess.run([sys.executable,'-m','app.cli',str(p),*args],capture_output=True,text=True)
        assert (r.returncode,r.stdout,r.stderr)==(code,'',f'error: {msg}\n')
for reserved in [-1,3,True,1.5]:
    try:Item('x',2,reserved).validate()
    except ValueError:pass
    else:raise AssertionError(reserved)

with tempfile.TemporaryDirectory() as temp:
    p=Path(temp)/'bad.json'
    for data in [{'x':{'quantity':2,'reserved':3}}, {'x':{'quantity':True,'reserved':0}}]:
        p.write_text(json.dumps(data))
        try:Store(p).load()
        except ValueError:pass
        else:raise AssertionError(data)
