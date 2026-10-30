import json
from .graph import resolve
def read(path):
    with open(path,encoding='utf8') as f: return json.load(f)
def ordered(path): return resolve(read(path))
