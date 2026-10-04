import sys
sys.path.insert(0, sys.argv[1])

import json,subprocess
from app import Offering,Product,Catalog
from app.offering import Offering as Canonical
from app.product import Product as Legacy
from app.codec import dumps,loads
from app.pricing import basket_total
assert Offering is Product is Canonical is Legacy
for i in range(50):
    c=Catalog();c.add_offering('z',i);c.add_product('a',i+1)
    assert c.products is c.offerings
    assert c.get_product('z') is c.get_offering('z')
    assert c.list_products()==c.list_offerings()==[Offering('a',i+1),Offering('z',i)]
    assert basket_total(c,['a','z','a'])==3*i+2
    expected=[{'name':'a','price_cents':i+1},{'name':'z','price_cents':i}]
    assert json.loads(dumps(c))==expected
    assert loads(json.dumps(expected)).list_offerings()==[Offering('a',i+1),Offering('z',i)]
    c.products={'q':Offering('q',2)};assert c.offerings is c.products and c.get_offering('q').price_cents==2
    c.offerings={'r':Offering('r',3)};assert c.products is c.offerings and c.get_product('r').price_cents==3
for constructor in [Product,Offering]:
    for args in [('',1),('x',-1),('x',True),('x',1.2)]:
        try:constructor(*args)
        except ValueError:pass
        else:raise AssertionError(args)
c=Catalog();c.add_product('a',1)
try:c.add_offering('a',2)
except ValueError:pass
else:raise AssertionError('duplicate')
expected=[{'name':'a','price_cents':1}];text=json.dumps(expected)
r=subprocess.run([sys.executable,'-m','app.cli',text,'a','a'],capture_output=True,text=True)
assert (r.returncode,r.stdout,r.stderr)==(0,'2\n','')
r=subprocess.run([sys.executable,'-m','app.cli',text,'--list'],capture_output=True,text=True)
assert (r.returncode,r.stderr)==(0,'') and json.loads(r.stdout)==expected
