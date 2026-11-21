import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from web_build.grader_support import grade

print(json.dumps(grade(sys.argv[1], require_input=True, require_animation=True, input_steps=3, timeout_s=120)))
