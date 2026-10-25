import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grader_support import grade

print(json.dumps(grade(sys.argv[1], require_input=False, require_animation=True)))
