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


@pytest.mark.parametrize('operation',['replace','rename','replace_alias','rename_alias'])
@pytest.mark.parametrize('retain_temporary',[False,True])
def test_journal_accepts_atomic_replacement_spellings(operation,retain_temporary,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_event_journal'
    shutil.copytree(ROOT/'tests/solutions/t2_event_journal',tmp_path,dirs_exist_ok=True)
    disk=tmp_path/'app/disk.py';source=disk.read_text()
    if operation.endswith('_alias'):
        source=f'from os import {operation.removesuffix("_alias")} as commit\n'+source.replace('os.replace(temp,self.path)','commit(temp,self.path)')
    else:
        source=source.replace('os.replace(temp,self.path)',f'os.{operation}(temp,self.path)')
    if retain_temporary:
        source=source.replace('if temp is not None:temp.unlink(missing_ok=True)','pass')
    disk.write_text(source)
    assert grade(load_task(task_dir),tmp_path)==Verdict('pass',''),(tmp_path/'hidden_tests.log').read_text()


@pytest.mark.parametrize('compatibility_import',['from .offering import Offering as Product','from . import Product'])
def test_catalog_grader_accepts_direct_product_alias(compatibility_import,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_catalog_rename'
    shutil.copytree(ROOT/'tests/solutions/t2_catalog_rename',tmp_path,dirs_exist_ok=True)
    (tmp_path/'app/__init__.py').write_text('from .offering import Offering\nProduct=Offering\nfrom .catalog import Catalog\n')
    (tmp_path/'app/product.py').write_text(compatibility_import+'\n')
    assert grade(load_task(task_dir),tmp_path)==Verdict('pass',''),(tmp_path/'hidden_tests.log').read_text()


@pytest.mark.parametrize('layer',['service','cli'])
@pytest.mark.parametrize('operation',['reserve','release'])
def test_inventory_grader_rejects_replaced_reservation_totals(layer,operation,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_inventory_reservations'
    shutil.copytree(ROOT/'tests/solutions/t2_inventory_reservations',tmp_path,dirs_exist_ok=True)
    path=tmp_path/f'app/{layer}.py';source=path.read_text()
    if layer=='service':
        change=('item.reserved=count if direction==1 else item.reserved-count' if operation=='reserve'
                else 'item.reserved=item.reserved+count if direction==1 else 0')
        source=source.replace('item.reserved+=direction*count',change)
    else:
        value='int(a.count)' if operation=='reserve' else '0'
        source=source.replace('try:getattr(inv,a.command)(a.sku,int(a.count))',
            'try:\n            getattr(inv,a.command)(a.sku,int(a.count))\n'
            f'            if a.command=={operation!r}:\n'
            '                items=inv.store.load()\n'
            f'                items[a.sku].reserved={value}\n'
            '                inv.store.save(items)')
    path.write_text(source)
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


def test_journal_grader_rejects_unvalidated_persisted_events(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_event_journal'
    shutil.copytree(ROOT/'tests/solutions/t2_event_journal',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'app/common.py'
    path.write_text(path.read_text().replace("previous=row['id'];event(row['event'])", "previous=row['id']"))
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('method',['read','checkpoint'])
def test_journal_grader_rejects_stale_instance_operations(method,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_event_journal'
    shutil.copytree(ROOT/'tests/solutions/t2_event_journal',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'app/disk.py'
    path.write_text(path.read_text()+f'''
import copy
_save=DiskJournal._save
_operation=DiskJournal.{method}
def save(self,state):
    _save(self,state)
    self._cached_state=copy.deepcopy(state)
def operation(self,*args,**kwargs):
    if not hasattr(self,'_cached_state'):return _operation(self,*args,**kwargs)
    load=self._load
    self._load=lambda:copy.deepcopy(self._cached_state)
    try:return _operation(self,*args,**kwargs)
    finally:self._load=load
DiskJournal._save=save
DiskJournal.{method}=operation
''')
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('minimum',[None,'0.5'])
@pytest.mark.parametrize('amounts',[
    ('1e200','1','-1e200'), ('-1e200','1','1e200'),
    ('1','1e200','-1e200'), ('1','-1e200','1e200'),
    ('1e200','-1e200','1'), ('-1e200','1e200','1'),
])
def test_totals_cli_keeps_small_remainders(amounts,minimum,tmp_path):
    import subprocess,sys
    cli=ROOT/'tests/solutions/t1_totals_cli/totals.py'
    source=tmp_path/'input.csv'
    source.write_text('account,amount\n'+''.join(f'cancel,{amount}\n' for amount in amounts))
    args=['--min-total',minimum] if minimum is not None else []
    result=subprocess.run([sys.executable,str(cli),str(source),*args],capture_output=True,text=True)
    assert (result.returncode,result.stdout,result.stderr)==(0,'account,total\ncancel,1.00\n','')


def test_totals_grader_rejects_precision_based_on_file_length(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t1_totals_cli'
    shutil.copytree(ROOT/'tests/solutions/t1_totals_cli',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'totals.py'
    path.write_text(path.read_text().replace('ctx.prec=highest-lowest+len(str(len(records)))+2',
                                            'ctx.prec=max(50,len(source)*2)'))
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('mutation',['reserve_and_release','release','availability','quantity_as_availability'])
def test_inventory_grader_rejects_incorrect_cli_success(mutation,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_inventory_reservations'
    shutil.copytree(ROOT/'tests/solutions/t2_inventory_reservations',tmp_path,dirs_exist_ok=True)
    cli=tmp_path/'app/cli.py';source=cli.read_text()
    if mutation=='availability':
        source=source.replace('print(json.dumps(inv.availability()))','print("[]")')
    elif mutation=='quantity_as_availability':
        source=source.replace('print(json.dumps(inv.availability()))','print(json.dumps(inv.list()))')
    else:
        commands=('reserve','release') if mutation=='reserve_and_release' else ('release',)
        source=source.replace("try:getattr(inv,a.command)(a.sku,int(a.count))",
                              f"try:\n            if not (a.command in {commands!r} and a.sku=='s00' and a.count=='1'):getattr(inv,a.command)(a.sku,int(a.count))")
    cli.write_text(source)
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


def test_catalog_grader_rejects_coordinated_incompatible_codec(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_catalog_rename'
    shutil.copytree(ROOT/'tests/solutions/t2_catalog_rename',tmp_path,dirs_exist_ok=True)
    (tmp_path/'app/codec.py').write_text('''import json
from .catalog import Catalog
def dumps(catalog):
    return json.dumps({"entries": [{"label": p.name, "cents": p.price_cents} for p in catalog.list_offerings()]})
def loads(text):
    result = Catalog()
    for item in json.loads(text)["entries"]:
        result.add_offering(item["label"], item["cents"])
    return result
''')
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


def test_catalog_grader_accepts_legacy_names_in_comments(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_catalog_rename'
    shutil.copytree(ROOT/'tests/solutions/t2_catalog_rename',tmp_path,dirs_exist_ok=True)
    codec=tmp_path/'app/codec.py'
    codec.write_text(codec.read_text()+'\n# Product add_product get_product list_products\n')
    assert grade(load_task(task_dir),tmp_path)==Verdict('pass',''),(tmp_path/'hidden_tests.log').read_text()


@pytest.mark.parametrize('consumer', ['codec_dumps', 'codec_loads', 'pricing', 'cli_total', 'cli_list', 'mutable_offering'])
def test_catalog_grader_requires_canonical_consumers_and_immutable_fields(tmp_path, consumer):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_catalog_rename'
    shutil.copytree(ROOT/'tests/solutions/t2_catalog_rename',tmp_path,dirs_exist_ok=True)
    if consumer == 'mutable_offering':
        path=tmp_path/'app/offering.py'
        path.write_text(path.read_text().replace('@dataclass(frozen=True)', '@dataclass'))
    elif consumer == 'pricing':
        shutil.copyfile(task_dir/'seed/app/pricing.py', tmp_path/'app/pricing.py')
    elif consumer.startswith('codec_'):
        path=tmp_path/'app/codec.py'
        old,new=('list_offerings()', 'list_products()') if consumer == 'codec_dumps' else ('add_offering(', 'add_product(')
        path.write_text(path.read_text().replace(old,new))
    else:
        path=tmp_path/'app/cli.py'
        old='dumps(loads(a.catalog))' if consumer == 'cli_list' else 'basket_total(loads(a.catalog),a.names)'
        new=('json.dumps([{\"name\":o.name,\"price_cents\":o.price_cents} for o in loads(a.catalog).list_products()])'
             if consumer == 'cli_list' else 'sum(loads(a.catalog).get_product(name).price_cents for name in a.names)')
        path.write_text('import json\n'+path.read_text().replace(old,new))
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('command', ['add', 'list', 'remove'])
def test_inventory_grader_requires_legacy_cli_commands(tmp_path, command):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_inventory_reservations'
    shutil.copytree(ROOT/'tests/solutions/t2_inventory_reservations',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'app/cli.py'
    path.write_text(path.read_text().replace(f'sub.add_parser("{command}")', 'argparse.ArgumentParser()'))
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


def test_inventory_grader_requires_legacy_error_behavior(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_inventory_reservations'
    shutil.copytree(ROOT/'tests/solutions/t2_inventory_reservations',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'app/cli.py'
    path.write_text(path.read_text().replace('if a.command=="add":inv.add(a.sku,a.quantity)',
        'if a.command=="add":\n        try:inv.add(a.sku,a.quantity)\n        except ValueError:sys.exit(4)'))
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('task_dir',TASKS,ids=lambda p:p.name)
@pytest.mark.parametrize('exit_call',['sys.exit(0)','os._exit(0)'])
def test_ladder_graders_reject_import_time_successful_exit(task_dir,exit_call,tmp_path):
    shutil.copytree(ROOT/'tests/solutions'/task_dir.name,tmp_path,dirs_exist_ok=True)
    module={'t1_config_parser':'settings.py','t1_room_schedule':'schedule.py',
            't1_totals_cli':'totals.py'}.get(task_dir.name,'app/__init__.py')
    path=tmp_path/module
    path.write_text(f'import os,sys\n{exit_call}\n'+path.read_text())
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('task_name,module,override',[
    ('t1_config_parser','settings.py','parse_settings'),
    ('t1_room_schedule','schedule.py','assign_rooms'),
    ('t2_catalog_rename','app/__init__.py','Catalog.add_offering'),
    ('t2_inventory_reservations','app/__init__.py','Inventory.list'),
    ('t2_event_journal','app/__init__.py','DiskJournal.read'),
    ('t2_event_journal','app/__init__.py','MemoryJournal.append'),
])
@pytest.mark.parametrize('exit_call',['sys.exit(0)','os._exit(0)'])
def test_ladder_graders_reject_function_time_successful_exit(task_name,module,override,exit_call,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder'/task_name
    shutil.copytree(ROOT/'tests/solutions'/task_name,tmp_path,dirs_exist_ok=True)
    path=tmp_path/module
    path.write_text(path.read_text()+f'\nimport os,sys\n{override} = lambda *args, **kwargs: {exit_call}\n')
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


def test_journal_grader_rejects_stale_checkpoint_after_read_cache(tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_event_journal'
    shutil.copytree(ROOT/'tests/solutions/t2_event_journal',tmp_path,dirs_exist_ok=True)
    path=tmp_path/'app/disk.py'
    path.write_text(path.read_text()+'''
import copy
_load=DiskJournal._load
_save=DiskJournal._save
_checkpoint=DiskJournal.checkpoint
def load_and_cache(self):
    state=_load(self)
    self._cached_state=copy.deepcopy(state)
    return state
def save_and_cache(self,state):
    _save(self,state)
    self._cached_state=copy.deepcopy(state)
def stale_checkpoint(self,through):
    if not hasattr(self,'_cached_state'):return _checkpoint(self,through)
    load=self._load
    self._load=lambda:copy.deepcopy(self._cached_state)
    try:return _checkpoint(self,through)
    finally:self._load=load
DiskJournal._load=load_and_cache
DiskJournal._save=save_and_cache
DiskJournal.checkpoint=stale_checkpoint
''')
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('mutation',[
    'coerce_reserved_int',
    'coerce_quantity_int',
    'coerce_legacy_int',
    'allow_empty_sku',
    'allow_negative_quantity',
    'allow_negative_reserved',
])
def test_inventory_grader_rejects_invalid_persisted_fields(mutation,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_inventory_reservations'
    shutil.copytree(ROOT/'tests/solutions/t2_inventory_reservations',tmp_path,dirs_exist_ok=True)
    storage=tmp_path/'app/storage.py';source=storage.read_text()
    if mutation=='coerce_reserved_int':
        source=source.replace(
            'item=Item(sku,data) if type(data) is int else Item(sku,**data)',
            'item=Item(sku,data) if type(data) is int else Item(sku,data["quantity"],int(data["reserved"]))',
        )
    elif mutation=='coerce_quantity_int':
        source=source.replace(
            'item=Item(sku,data) if type(data) is int else Item(sku,**data)',
            'item=Item(sku,data) if type(data) is int else Item(sku,int(data["quantity"]),data["reserved"])',
        )
    elif mutation=='coerce_legacy_int':
        source=source.replace(
            'item=Item(sku,data) if type(data) is int else Item(sku,**data)',
            'item=Item(sku,**data) if isinstance(data,dict) else Item(sku,int(data))',
        )
    elif mutation=='allow_empty_sku':
        source=source.replace('item.validate();result[sku]=item',
            'if sku!="":item.validate()\n            result[sku]=item')
    elif mutation=='allow_negative_quantity':
        source=source.replace('item.validate();result[sku]=item',
            'if not (type(item.quantity) is int and item.quantity<0):item.validate()\n            result[sku]=item')
    else:
        source=source.replace('item.validate();result[sku]=item',
            'if not (type(item.reserved) is int and item.reserved<0):item.validate()\n            result[sku]=item')
    storage.write_text(source)
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')


@pytest.mark.parametrize('mutation',[
    'checkpoint_clears_before_reject',
    'append_rewrites_bytes_before_reject',
    'read_rewrites_bytes_before_reject',
    'missing_file_created_on_invalid_checkpoint',
])
def test_journal_grader_rejects_mutation_before_failed_operation(mutation,tmp_path):
    task_dir=ROOT/'tasks/coding_python_ladder/t2_event_journal'
    shutil.copytree(ROOT/'tests/solutions/t2_event_journal',tmp_path,dirs_exist_ok=True)
    if mutation=='checkpoint_clears_before_reject':
        path=tmp_path/'app/common.py'
        path.write_text(path.read_text().replace(
            "if through>=state['next_id']:raise ValueError('through')",
            "state['events']=[r for r in state['events'] if r['id']>through];self._save(state)\n        if through>=state['next_id']:raise ValueError('through')",
        ))
    elif mutation=='append_rewrites_bytes_before_reject':
        path=tmp_path/'app/disk.py'
        path.write_text(path.read_text()+'''
_append=DiskJournal.append
def append_touch(self,value):
    try:return _append(self,value)
    except ValueError:
        if self.path.exists():self.path.write_bytes(self.path.read_bytes()+b' ')
        raise
DiskJournal.append=append_touch
''')
    elif mutation=='read_rewrites_bytes_before_reject':
        path=tmp_path/'app/disk.py'
        path.write_text(path.read_text()+'''
_read=DiskJournal.read
def read_touch(self,after=0):
    try:return _read(self,after)
    except ValueError:
        if self.path.exists():self.path.write_bytes(self.path.read_bytes()+b' ')
        raise
DiskJournal.read=read_touch
''')
    else:
        path=tmp_path/'app/disk.py'
        path.write_text(path.read_text()+'''
_checkpoint=DiskJournal.checkpoint
def checkpoint_touch(self,through):
    try:return _checkpoint(self,through)
    except ValueError:
        if not self.path.exists():self._save({'next_id':1,'floor':0,'events':[]})
        raise
DiskJournal.checkpoint=checkpoint_touch
''')
    assert grade(load_task(task_dir),tmp_path)==Verdict('fail','wrong_answer')
