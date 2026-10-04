import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

import random
from schedule import assign_rooms
rng=random.Random(103)
for size in range(70):
    items=[(rng.randrange(-20,30),rng.randrange(1,10)) for _ in range(size)]
    items=[(a,a+b) for a,b in items]
    expected=[None]*size; ends=[]
    for index in sorted(range(size),key=lambda i:(*items[i],i)):
        a,b=items[index]
        free=next((i for i,end in enumerate(ends) if end<=a),len(ends))
        if free==len(ends): ends.append(b)
        else: ends[free]=b
        expected[index]=free
    original=items.copy()
    assert assign_rooms(items)==expected
    assert items==original
assert assign_rooms([(2,3),(0,2),(0,1),(1,2)]) == [0,1,0,0]
for bad in [[(1,1)],[(3,1)],[(True,4)],[(1,False)],[(1.5,2)],[(1,2,3)],[(1,)],[None]]:
    try: assign_rooms(bad)
    except ValueError: pass
    else: raise AssertionError(bad)
