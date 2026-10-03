import sys
from pathlib import Path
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
    text=dumps(c);assert loads(text).list_offerings()==c.list_offerings()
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
text=dumps(c)
for args,expected in [([text,'a','a'],'2\n'),([text,'--list'],text+'\n')]:
    r=subprocess.run([sys.executable,'-m','app.cli',*args],capture_output=True,text=True);assert (r.returncode,r.stdout,r.stderr)==(0,expected,'')
for file in ['codec.py','pricing.py','cli.py','offering.py']:
    source=(Path(sys.argv[1])/'app'/file).read_text()
    assert 'Product' not in source and all(name not in source for name in ['add_product','get_product','list_products'])
