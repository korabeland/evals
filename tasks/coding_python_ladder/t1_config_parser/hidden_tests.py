import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])

from settings import parse_settings as parse
assert parse("") == {}
assert parse("[empty]") == {"empty": {}}
for i in range(50):
    text = f"  # note\\nx = {i}\\n[alpha]\\nx = old\\nx = {i+1}\\n[alpha]\\ny = a=b#c;d\\n[other]\\nx =   ".replace("\\n", "\n")
    assert parse(text) == {"default":{"x":str(i)},"alpha":{"x":str(i+1),"y":"a=b#c;d"},"other":{"x":""}}
    assert parse(f"[ s{i} ]\nx=' a={i} '") == {f"s{i}":{"x":f" a={i} "}}
assert parse('x="a\\\\b"') == {"default":{"x":"a\\b"}}
assert parse("x='it\\'s'") == {"default":{"x":"it's"}}
assert parse("[s]\nx=hello\\\n   world") == {"s":{"x":"helloworld"}}
assert parse("x=two\\\\") == {"default":{"x":"two\\\\"}}
for bad in ["oops", "[bad name]", "[]", "[s]junk", "9x=y", "x='no", "x='a'b'", 'x="a"junk', 'x="a\\q"', "x=last\\", "[s", "=value"]:
    try: parse(bad)
    except ValueError: pass
    else: raise AssertionError(bad)
