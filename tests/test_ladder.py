"""Every original task accepts a full solution and rejects an unfinished seed."""
import shutil
from pathlib import Path
import pytest
from grading import load_task,grade,Verdict

ROOT=Path(__file__).resolve().parent.parent
TASKS=sorted((ROOT/'tasks/coding_python_ladder').glob('t[12]_*'))

@pytest.mark.parametrize('task_dir',TASKS,ids=lambda p:p.name)
def test_correct_solution_and_unchanged_seed(task_dir,tmp_path):
    task=load_task(task_dir)
    shutil.copytree(ROOT/'tests/solutions'/task_dir.name,tmp_path,dirs_exist_ok=True)
    assert grade(task,tmp_path)==Verdict('pass',''),(tmp_path/'hidden_tests.log').read_text()
    shutil.rmtree(tmp_path);tmp_path.mkdir()
    if (task_dir/'seed').exists():
        shutil.copytree(task_dir/'seed',tmp_path,dirs_exist_ok=True)
        assert grade(task,tmp_path).status=='fail'
    else:
        for artifact in task.artifacts:(tmp_path/artifact).write_text('')
        assert grade(task,tmp_path)==Verdict('fail','wrong_answer')
