import runpy

import pytest


def test_native_cli_does_not_require_a_container_image(tmp_path,monkeypatch):
    main=runpy.run_path('scripts/run_lean_backtest.py')['main']
    calls=[]
    monkeypatch.setitem(main.__globals__,'run_bundle',lambda **kwargs: calls.append(kwargs))
    monkeypatch.setenv('ST_LEAN_RUNTIME_BACKEND','native')
    monkeypatch.setattr('sys.argv',['run_lean_backtest.py','--bundle',str(tmp_path/'inputs'),
                                  '--output',str(tmp_path/'outputs')])
    main()
    assert calls[0]['runtime']=='native' and calls[0]['image'] is None


@pytest.mark.parametrize('script,args',[
    ('run_lean_backtest.py',['--bundle','unused','--output','unused']),
    ('validate_lean_integration.py',['--root','unused']),
])
def test_legacy_cli_still_requires_pinned_image(script,args,monkeypatch):
    main=runpy.run_path('scripts/'+script)['main']
    monkeypatch.setattr('sys.argv',[script,*args,'--runtime','docker'])
    with pytest.raises(SystemExit) as error:main()
    assert error.value.code==2


@pytest.mark.parametrize('memory',[None,'1g'])
def test_native_runner_has_no_implicit_docker_quota(tmp_path,monkeypatch,memory):
    from systematic_trading.lean import runner,native_runner
    calls=[]
    monkeypatch.setattr(native_runner,'run_native_bundle',lambda **kwargs:calls.append(kwargs))
    runner.run_bundle(bundle=tmp_path/'bundle',output=tmp_path/'output',runtime='native',memory=memory)
    assert calls[0]['memory']==memory


def test_run_native_bundle_executes_oracle_and_lean_in_parallel(tmp_path, monkeypatch):
    import json
    from threading import Barrier, Lock
    from types import SimpleNamespace
    from systematic_trading.lean import native_runner as module, runner as runner_module

    engine_dir = tmp_path / 'engine'; engine_dir.mkdir()
    python_dir = tmp_path / 'py'; python_dir.mkdir()
    dotnet_dir = tmp_path / 'dotnet'; dotnet_dir.mkdir()
    data_dir = tmp_path / 'data'; data_dir.mkdir()
    bundle = tmp_path / 'bundle'; bundle.mkdir()
    (bundle / 'manifest.json').write_text('{}', encoding='utf8')
    output = tmp_path / 'output'

    monkeypatch.setattr(module, 'runtime', lambda **kw: (
        dict(engine_root=str(engine_dir), python_root=str(python_dir), dotnet_root=str(dotnet_dir),
             data_root=str(data_dir), manifest_sha256='abc'),
        dict(source_commit='deadbeef', patches=[]),
    ))
    monkeypatch.setattr(module, 'verify_bundle', lambda p: {'spec': SimpleNamespace(limitations=[])})
    monkeypatch.setattr(runner_module, 'compare_outputs', lambda ref, act, spec: {'passed': True, 'differences': [], 'economic_sha256': 'e' * 64})

    barrier = Barrier(2)
    lock = Lock()
    active = 0
    peak = 0

    def fake_isolated(command, *, output, read_roots, write_roots=(), environment=None, memory_bytes=None, cpus=2, timeout=900):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        barrier.wait(timeout=5)
        with lock:
            active -= 1
        output.mkdir(parents=True, exist_ok=True)
        (output / 'worker.log').write_text('ok', encoding='utf8')
        if output.name == 'oracle':
            (output / 'reference.json').write_text(json.dumps({'complete': True}), encoding='utf8')
        else:
            (output / 'economic.json').write_text(json.dumps({'complete': True}), encoding='utf8')
            (output / 'resources.json').write_text(json.dumps({'cpu_seconds': 0.1}), encoding='utf8')
        return {'exit_code': 0}

    monkeypatch.setattr(module, 'isolated_run', fake_isolated)
    receipt = module.run_native_bundle(bundle=bundle, output=output, cpus='3')
    assert peak == 2
    assert receipt['status'] == 'succeeded'
    assert receipt['resources']['engines'] == 'parallel'
    assert receipt['reference_wall_seconds'] >= 0
    assert receipt['lean_wall_seconds'] >= 0
