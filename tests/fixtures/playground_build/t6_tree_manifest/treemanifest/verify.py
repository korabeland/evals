import re
from .manifest import build
def verify(root,manifest):
 if not isinstance(manifest,dict): raise ValueError('manifest must be an object')
 for path,metadata in manifest.items():
  parts=path.split('/') if isinstance(path,str) else []
  if not parts or any(part in ('','.','..') for part in parts): raise ValueError('invalid manifest path')
  if not isinstance(metadata,dict) or set(metadata)!={'size','sha256'}: raise ValueError('invalid manifest entry')
  if type(metadata['size']) is not int or metadata['size']<0: raise ValueError('invalid file size')
  if not isinstance(metadata['sha256'],str) or not re.fullmatch(r'[0-9a-f]{64}',metadata['sha256']): raise ValueError('invalid SHA-256 digest')
 actual=build(root); expected=set(manifest); have=set(actual)
 return {'missing':sorted(expected-have),'changed':sorted(k for k in expected&have if actual[k]!=manifest[k]),'extra':sorted(have-expected)}
