from .manifest import build
def verify(root,manifest):
 actual=build(root); expected=set(manifest); have=set(actual)
 return {'missing':sorted(expected-have),'changed':sorted(k for k in expected&have if actual[k]!=manifest[k]),'extra':sorted(have-expected)}
