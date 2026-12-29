import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from web_build.grader_support import PLAYGROUND_GRADER_TIMEOUT_SECONDS, grade

print(json.dumps(grade(sys.argv[1], require_input=True, require_animation=True, animation_min_fraction=0.01, input_steps=3, timeout_s=PLAYGROUND_GRADER_TIMEOUT_SECONDS, check_after_input=True, startup_wait_ms=2200)))
